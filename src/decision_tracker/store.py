"""Event log + decision store, on the spec 01 tables in `db.py` (decision 0006).

SQLite by default so `dt` works with zero setup (tables are created on open). On Postgres the
tables come from Alembic (`alembic upgrade head`) and live in the schema named by `DT_SCHEMA`
(decision 0005). Every write goes to the append-only event log first; the decisions table is a
projection we could rebuild by replay.

The alpha `Decision` model is mapped onto the spec columns: path -> scope_path, commit ->
origin_commit, origin -> origin_login, approval -> status, and the line-level anchor (path, line,
snippet, undo check) goes in `anchor`.
"""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from decision_tracker import db
from decision_tracker.models import Approval, Check, Decision, DecisionKind, Level

# alpha approval <-> spec 01 decision status. A rejected decision is one a human removed
# ("retire" in spec 01); stale/superseded don't exist yet in the alpha flow.
_STATUS = {
    Approval.PENDING: "pending",
    Approval.APPROVED: "approved",
    Approval.REJECTED: "retired",
}
_APPROVAL = {v: k for k, v in _STATUS.items()}


def _to_row(d: Decision, repo_id: int) -> db.Decision:
    row = db.Decision(id=d.id, repo_id=repo_id)
    _fill(row, d)
    return row


def _fill(row: db.Decision, d: Decision) -> None:
    row.kind = d.kind.value
    row.scope_path = d.path
    row.symbol = d.symbol
    row.level = d.level.value
    row.anchor = {
        "path": d.path,
        "line": d.line,
        "snippet": d.snippet,
        "check": d.check.model_dump(mode="json") if d.check else None,
    }
    row.reason = d.reason
    row.reason_source = d.reason_source
    row.origin_login = d.origin
    row.origin_commit = d.commit
    row.status = _STATUS[d.approval]
    row.approved_by = d.approved_by


def _from_row(row: db.Decision) -> Decision:
    anchor = row.anchor
    check = anchor.get("check")
    return Decision(
        id=row.id,
        kind=DecisionKind(row.kind),
        path=row.scope_path,
        line=anchor["line"],
        snippet=anchor["snippet"],
        symbol=row.symbol,
        level=Level(row.level),
        reason=row.reason,
        reason_source=row.reason_source,
        commit=row.origin_commit,
        origin=row.origin_login,
        check=Check.model_validate(check) if check else None,
        approval=_APPROVAL.get(row.status, Approval.PENDING),
        approved_by=row.approved_by,
    )


class Store:
    def __init__(self, url: str | None = None) -> None:
        url = url or os.environ.get("DATABASE_URL", "sqlite:///decisions.db")
        self.engine = create_engine(url)
        schema = db.schema_for(self.engine.dialect)
        if schema is None:
            db.Base.metadata.create_all(self.engine)
        else:
            # Postgres: Alembic owns the tables; the models carry no schema, DT_SCHEMA picks it
            self.engine = self.engine.execution_options(schema_translate_map={None: schema})
        self._session = sessionmaker(self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self._session()

    def _repo_id(self, s: Session, full_name: str) -> int:
        repo = s.scalar(select(db.Repo).where(db.Repo.full_name == full_name))
        if repo is None:
            repo = db.Repo(full_name=full_name)
            s.add(repo)
            s.flush()
        return repo.id

    # --- event log (append-only) ---
    def append_event(self, repo: str, type_: str, payload: dict[str, Any]) -> int:
        with self.session() as s, s.begin():
            row = db.Event(repo_id=self._repo_id(s, repo), type=type_, payload=payload)
            s.add(row)
            s.flush()
            return row.id

    def events(self, repo: str) -> list[db.Event]:
        with self.session() as s:
            q = select(db.Event).join(db.Repo).where(db.Repo.full_name == repo)
            return list(s.scalars(q))

    # --- decisions ---
    def upsert_decisions(self, repo: str, decisions: list[Decision]) -> None:
        with self.session() as s, s.begin():
            repo_id = self._repo_id(s, repo)
            for d in decisions:
                existing = s.get(db.Decision, d.id)
                if existing:
                    # keep what humans decided across rescans. Carry the stored status, not
                    # the alpha Approval, so a stale/superseded row isn't reset to pending.
                    status, approved_by = existing.status, existing.approved_by
                    _fill(existing, d)
                    existing.status, existing.approved_by = status, approved_by
                    d.approval = _APPROVAL.get(status, Approval.PENDING)
                    d.approved_by = approved_by
                else:
                    s.add(_to_row(d, repo_id))

    def list_decisions(self, repo: str | None = None) -> list[Decision]:
        with self.session() as s:
            q = select(db.Decision)
            if repo:
                q = q.join(db.Repo).where(db.Repo.full_name == repo)
            return [_from_row(r) for r in s.scalars(q)]

    def get(self, decision_id: str) -> Decision | None:
        with self.session() as s:
            row = s.get(db.Decision, decision_id)
            return _from_row(row) if row else None

    def set_approval(self, decision_id: str, login: str, approval: Approval) -> Decision | None:
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if not row:
                return None
            # event first (hard rule 3), then the projection
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.approval",
                    payload={"id": decision_id, "login": login, "approval": approval.value},
                    actor_login=login,
                )
            )
            d = _from_row(row)
            d.approval, d.approved_by = approval, login
            _fill(row, d)
            return d
