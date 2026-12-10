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
from collections import Counter
from typing import Any, cast

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from decision_tracker import assumption_checks as ac
from decision_tracker import db
from decision_tracker.models import (
    Approval,
    Assumption,
    AssumptionCheck,
    Check,
    Decision,
    DecisionKind,
    EventRecord,
    FlagDetail,
    FlagRecord,
    Level,
    PRReport,
)


def _db(value: str) -> Any:
    """A value from a CHECK-constrained column; the API models' Literal types list the same
    values (pydantic still validates them at runtime)."""
    return cast(Any, value)


# spec 01: resolving a stale decision (human only) -> the decision's new status
RESOLUTIONS = {"still_valid": "approved", "supersede": "superseded", "retire": "retired"}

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


_TEXT_IN_EVENT = 200  # chars of reason or snippet text a `decision.rescanned` payload keeps


def _short(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _TEXT_IN_EVENT:
        return value[:_TEXT_IN_EVENT] + "…"
    return value


NOTE_PREFIX = "note by "


def _is_note(source: str | None) -> bool:
    """A reason a person wrote (`write_reason`), as opposed to one the scan found."""
    return bool(source and source.startswith(NOTE_PREFIX))


def _scanned(row: db.Decision) -> dict[str, Any]:
    """The stored fields a re-scan can overwrite, keyed as in `decision.rescanned`. The
    anchor is flattened (`anchor.line`, `anchor.check`, ...), so a payload carries only the
    parts that changed, not the whole anchor twice."""
    return {
        "level": row.level,
        "symbol": row.symbol,
        **{f"anchor.{k}": v for k, v in row.anchor.items()},
        "reason": row.reason,
        "reason_source": row.reason_source,
        "origin_login": row.origin_login,
        "origin_commit": row.origin_commit,
    }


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
        status=_db(row.status),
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
            q = (
                select(db.Event)
                .join(db.Repo)
                .where(db.Repo.full_name == repo)
                .order_by(db.Event.id)
            )
            return list(s.scalars(q))

    # --- decisions ---
    def upsert_decisions(self, repo: str, decisions: list[Decision]) -> None:
        with self.session() as s, s.begin():
            repo_id = self._repo_id(s, repo)
            first: dict[str, Decision] = {}
            for d in decisions:
                if d.id in first:
                    # two identical lines in one file share an id: the first one is the stored
                    # one (as in main_sync), or every re-scan would flip the line back and forth
                    d.approval, d.approved_by = first[d.id].approval, first[d.id].approved_by
                    continue
                first[d.id] = d
                existing = s.get(db.Decision, d.id)
                if existing:
                    # keep what humans decided across rescans. Carry the stored status, not
                    # the alpha Approval, so a stale/superseded row isn't reset to pending.
                    status, approved_by = existing.status, existing.approved_by
                    if d.reason is None and _is_note(existing.reason_source):
                        # a reason a person wrote in the dashboard stays until the scan finds one
                        d.reason, d.reason_source = existing.reason, existing.reason_source
                    before = _scanned(existing)
                    after = _scanned(_to_row(d, existing.repo_id))  # never added to the session
                    changed = {
                        k: [_short(before.get(k)), _short(after.get(k))]
                        for k in before | after
                        if before.get(k) != after.get(k)
                    }
                    if changed:
                        # event first (hard rule 3), then the projection
                        s.add(
                            db.Event(
                                repo_id=existing.repo_id,
                                type="decision.rescanned",
                                payload={"id": d.id, "changed": changed},
                            )
                        )
                        s.flush()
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

    def repo_of(self, decision_id: str) -> str | None:
        """The full name of the repo a decision belongs to."""
        with self.session() as s:
            row = s.get(db.Decision, decision_id)
            if not row:
                return None
            repo = s.get(db.Repo, row.repo_id)
            return repo.full_name if repo else None

    def get(self, decision_id: str) -> Decision | None:
        with self.session() as s:
            row = s.get(db.Decision, decision_id)
            return _from_row(row) if row else None

    def write_reason(self, decision_id: str, login: str, reason: str) -> Decision | None:
        """A person records why a decision exists (from the dashboard). Event first, then the
        projection; the source names who wrote it, so it is never mistaken for a scanned one."""
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if not row:
                return None
            source = f"{NOTE_PREFIX}{login}"
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.reason_written",
                    payload={
                        "id": decision_id,
                        "reason": reason,
                        "before": _short(row.reason),
                        "source": source,
                    },
                    actor_login=login,
                )
            )
            row.reason, row.reason_source = reason, source
            return _from_row(row)

    def update_reason(self, decision_id: str, reason: str, source: str | None) -> bool:
        """A refreshed reason for a stored decision (spec 04). False, and nothing written, if
        it is the reason already stored. Only the reason and its source change."""
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if row is None or (row.reason, row.reason_source) == (reason, source):
                return False
            # event first (hard rule 3), then the projection
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.reason_updated",
                    payload={
                        "id": decision_id,
                        "before_source": row.reason_source,
                        "source": source,
                        "reason_chars": len(reason),
                    },
                )
            )
            s.flush()
            row.reason, row.reason_source = reason, source
            return True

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
            d.status = _db(row.status)
            return d

    # --- assumptions ---
    def add_assumption(
        self,
        decision_id: str,
        statement: str,
        *,
        check_type: AssumptionCheck | None,
        check_params: dict[str, Any] | None,
        reads: list[str] | None,
        provenance: str,
        status: str,
        actor_login: str | None,
        commit: str | None,
        value: str | None,
        detail: str | None,
        forced: bool = False,
        branch: str | None = None,
        approved_by: str | None = None,
    ) -> Assumption | None:
        """Pin an assumption (and its evaluation at `commit`). Event first, then projections.
        `approved_by` records a person's approval of an assumption that is still pending (one
        added from the dashboard with a check, #127); an approved one is approved by its actor."""
        if status == "approved":
            approved_by = actor_login
        with self.session() as s, s.begin():
            decision = s.get(db.Decision, decision_id)
            if not decision:
                return None
            payload: dict[str, Any] = {
                "decision_id": decision_id,
                "statement": statement,
                "check_type": check_type,
                "check_params": check_params,
                "reads": reads,
                "provenance": provenance,
                "status": status,
                "commit": commit,
                "value": value,
                "detail": detail,
                "forced": forced,
                "branch": branch,
                "approved_by": approved_by,
            }
            s.add(
                db.Event(
                    repo_id=decision.repo_id,
                    type="assumption.pinned",
                    payload=payload,
                    actor_login=actor_login,
                )
            )
            row = db.Assumption(
                decision_id=decision_id,
                statement=statement,
                check_type=check_type,
                check_params=check_params,
                reads=reads,
                provenance=provenance,
                status=status,
                branch=branch,
                approved_by=approved_by,
            )
            s.add(row)
            s.flush()
            ev = None
            if commit and value:
                ev = db.Evaluation(assumption_id=row.id, commit=commit, value=value, detail=detail)
                s.add(ev)
            return _assumption(row, ev)

    # --- push to main (spec 02) ---
    def last_synced(self, repo: str) -> str | None:
        """The main commit the last push sync finished at (event `main.synced`)."""
        synced = [e for e in self.events(repo) if e.type == "main.synced"]
        return synced[-1].payload.get("to") if synced else None

    def save_evaluation(self, assumption_id: int, commit: str, value: str, detail: str) -> None:
        """Upsert one evaluation; the same assumption at the same commit is evaluated again
        when a sync re-runs (qa-log row 8). Evaluations are derived data, not decisions, so they
        carry no event of their own: the sync's events record why they were computed."""
        with self.session() as s, s.begin():
            row = s.get(db.Evaluation, {"assumption_id": assumption_id, "commit": commit})
            if row is None:
                s.add(
                    db.Evaluation(
                        assumption_id=assumption_id, commit=commit, value=value, detail=detail
                    )
                )
            else:
                row.value, row.detail, row.evaluated_at = value, detail, db._now()

    def promote_assumption(self, assumption_id: int, commit: str) -> None:
        """A human-approved pending assumption that holds on main becomes approved."""
        with self.session() as s, s.begin():
            row = s.get(db.Assumption, assumption_id)
            decision = s.get(db.Decision, row.decision_id) if row else None
            if row is None or decision is None or row.status != "pending":
                return
            s.add(
                db.Event(
                    repo_id=decision.repo_id,
                    type="assumption.promoted",
                    payload={
                        "assumption_id": assumption_id,
                        "decision_id": row.decision_id,
                        "commit": commit,
                        "approved_by": row.approved_by,
                    },
                )
            )
            row.status = "approved"

    def mark_stale(
        self, decision_id: str, assumption_id: int, commit: str, before: str, after: str
    ) -> bool:
        """An approved assumption went true -> false on main: the decision is stale. False if
        it already was (or is gone)."""
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if row is None or row.status in ("stale", "superseded", "retired"):
                return False
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.stale",
                    payload={
                        "id": decision_id,
                        "assumption_id": assumption_id,
                        "commit": commit,
                        "before": before,
                        "after": after,
                    },
                )
            )
            row.status = "stale"
            return True

    def update_lines(self, repo: str, commit: str, lines: dict[str, int]) -> list[str]:
        """A push moved these decisions' lines without changing them: store the new line
        numbers, with one `main.lines` event for the whole push. Returns the ids updated."""
        if not lines:
            return []
        with self.session() as s, s.begin():
            repo_id = self._repo_id(s, repo)
            rows = [r for r in (s.get(db.Decision, i) for i in lines) if r is not None]
            s.add(
                db.Event(
                    repo_id=repo_id,
                    type="main.lines",
                    payload={"to": commit, "lines": {r.id: lines[r.id] for r in rows}},
                )
            )
            for r in rows:
                r.anchor = {**r.anchor, "line": lines[r.id]}
            return [r.id for r in rows]

    def rejected_ids(self, repo: str) -> set[str]:
        """Decisions a person marked "not a decision": retired, and the last event that closed
        or reopened them is a rejection. Their line never left the code, so finding it there
        is not a revert (#75).

        Replayed from the event log rather than read from a column: the projection keeps
        `status`/`approved_by` (which `move_decision` copies) but not *how* it was closed, and a
        rejection looks like any other retire there. O(events in the repo) per sync, fine at
        this size. TODO: if syncs get slow, project an `approval` column and copy it on move
        (a schema change, so a `needs-decision` issue first)."""
        last: dict[str, bool] = {}
        for e in self.events(repo):
            if e.type == "decision.approval":
                last[e.payload["id"]] = e.payload.get("approval") == Approval.REJECTED.value
            elif e.type == "decision.moved":  # a rename carries the rejection to the new id
                last[e.payload["superseded_by"]] = last.get(e.payload["id"], False)
                last[e.payload["id"]] = False
            elif e.type in ("decision.resolved", "decision.reactivated"):
                last[e.payload["id"]] = False
        retired = {d.id for d in self.list_decisions(repo) if d.status == "retired"}
        return {i for i, rejected in last.items() if rejected} & retired

    def reactivate(self, decision_id: str, commit: str) -> bool:
        """A superseded or retired decision whose line is back on main (a revert): pending
        again, so it is checked and can be approved."""
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if row is None or row.status not in ("superseded", "retired"):
                return False
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.reactivated",
                    payload={"id": decision_id, "commit": commit, "was": row.status},
                )
            )
            row.status = "pending"
            return True

    def move_decision(
        self, old_id: str, new_id: str, commit: str, carried: Check | None = None
    ) -> bool:
        """The file was renamed on main, so the same line has a new id (ids include the path).
        The new decision takes over the old one's status, approval, assumptions and open flags,
        and the old one is closed as superseded by it. `decision` assumptions that point at
        the old id (spec 03 section 3) are re-pointed at the new one, path and `reads`
        included, or a later change on the new path would never flag them. Events first."""
        with self.session() as s, s.begin():
            old, new = s.get(db.Decision, old_id), s.get(db.Decision, new_id)
            if old is None or new is None or old_id == new_id:
                return False
            # the new id's check was validated at the line's origin commit, where the new path
            # didn't exist yet, so it was dropped (#105). `carried` is the old check with the
            # path rewritten, which the caller has found true at `commit` (hard rule 4)
            check = new.anchor.get("check")
            if check is None and carried is not None:
                check = carried.model_dump(mode="json")
            s.add(
                db.Event(
                    repo_id=old.repo_id,
                    type="decision.moved",
                    payload={
                        "id": old_id,
                        "superseded_by": new_id,
                        "commit": commit,
                        "from": old.scope_path,
                        "to": new.scope_path,
                        "status": old.status,
                        "approved_by": old.approved_by,
                        "check": check,
                    },
                )
            )
            edges = [
                a
                for a in s.scalars(
                    select(db.Assumption)
                    .where(db.Assumption.check_type == ac.CheckKind.DECISION.value)
                    .order_by(db.Assumption.id)
                )
                if (a.check_params or {}).get("decision_id") == old_id
            ]
            for a in edges:
                # bookkeeping like the move itself, so no login
                s.add(
                    db.Event(
                        repo_id=old.repo_id,
                        type="assumption.retargeted",
                        payload={"assumption_id": a.id, "from": old_id, "to": new_id},
                    )
                )
            new.status, new.approved_by = old.status, old.approved_by
            if check is not None and new.anchor.get("check") is None:
                new.anchor = {**new.anchor, "check": check}
            for a in s.scalars(select(db.Assumption).where(db.Assumption.decision_id == old_id)):
                a.decision_id = new_id
            for a in edges:
                params = {**(a.check_params or {}), "decision_id": new_id}
                anchor = params.get("anchor")
                if isinstance(anchor, dict):
                    params["anchor"] = {**anchor, "path": new.scope_path}
                # new objects, not edits in place: a JSON column only saves a reassignment
                a.check_params = params
                a.reads = ac.reads(ac.CheckKind.DECISION, params)
            for f in s.scalars(
                select(db.Flag).where(db.Flag.decision_id == old_id, db.Flag.state == "open")
            ):
                f.decision_id = new_id
            old.status = "superseded"
            return True

    def answer_pr_stale(self, decision_id: str, pr_number: int, login: str) -> int:
        """ "Still valid" on a STALE flag that only an open PR raised: close that PR's STALE flags
        on this decision, by this login. The decision on main stays as it is (spec 02)."""
        with self.session() as s, s.begin():
            rows = list(
                s.scalars(
                    select(db.Flag).where(
                        db.Flag.decision_id == decision_id,
                        db.Flag.pr_number == pr_number,
                        db.Flag.kind == "stale",
                        db.Flag.state == "open",
                    )
                )
            )
            if not rows:
                return 0
            s.add(
                db.Event(
                    repo_id=rows[0].repo_id,
                    type="flag.answered",
                    payload={
                        "decision_id": decision_id,
                        "pr_number": pr_number,
                        "answer": "still_valid",
                        "flags": [f.id for f in rows],
                    },
                    actor_login=login,
                )
            )
            for f in rows:
                f.state, f.resolved_by = "resolved", login
            return len(rows)

    def answer_still_valid(self, decision_id: str, login: str) -> Decision | None:
        """ "Still valid" on a decision stale on main, in one transaction: the decision is
        approved again and each approved assumption that is false now is set aside, so it
        doesn't keep the decision stale (spec 01: "update the assumption"). Events first."""
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if row is None or row.status != "stale":
                return None
            retired = []
            for a in s.scalars(
                select(db.Assumption).where(db.Assumption.decision_id == decision_id)
            ):
                ev = _latest_eval(s, a.id)
                if a.status == "approved" and ev is not None and ev.value == "false":
                    retired.append(a)
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.resolved",
                    payload={
                        "id": decision_id,
                        "action": "still_valid",
                        "superseded_by": None,
                        "retired_assumptions": [a.id for a in retired],
                    },
                    actor_login=login,
                )
            )
            for a in retired:
                s.add(
                    db.Event(
                        repo_id=row.repo_id,
                        type="assumption.retired_by_answer",
                        payload={"assumption_id": a.id, "decision_id": decision_id},
                        actor_login=login,
                    )
                )
                a.status = "rejected"
            row.status, row.approved_by = "approved", login
            for f in s.scalars(
                select(db.Flag).where(
                    db.Flag.decision_id == decision_id,
                    db.Flag.kind == "stale",
                    db.Flag.state == "open",
                )
            ):
                f.state, f.resolved_by = "resolved", login
            return _from_row(row)

    def close_pr_flags(self, repo: str, pr_number: int, commit: str) -> int:
        """The PR merged: its open flags are resolved by the merge (no resolved_by)."""
        with self.session() as s, s.begin():
            repo_id = self._repo_id(s, repo)
            rows = list(
                s.scalars(
                    select(db.Flag).where(
                        db.Flag.repo_id == repo_id,
                        db.Flag.pr_number == pr_number,
                        db.Flag.state == "open",
                    )
                )
            )
            if not rows:
                return 0
            s.add(
                db.Event(
                    repo_id=repo_id,
                    type="pr.merged",
                    payload={"pr_number": pr_number, "commit": commit, "flags": len(rows)},
                )
            )
            for f in rows:
                f.state = "resolved"
            return len(rows)

    def record_sync(self, repo: str, payload: dict[str, Any]) -> None:
        self.append_event(repo, "main.synced", payload)

    def list_assumptions(self, decision_id: str | None = None) -> list[Assumption]:
        with self.session() as s:
            q = select(db.Assumption).order_by(db.Assumption.id)
            if decision_id:
                q = q.where(db.Assumption.decision_id == decision_id)
            out = []
            for row in s.scalars(q):
                out.append(_assumption(row, _latest_eval(s, row.id)))
            return out

    def dependents_of(self, decision_id: str) -> list[tuple[Assumption, Decision]]:
        """Who relies on this decision (spec 03): approved and pending `decision` assumptions
        pointing at it, each with the live decision it is pinned on. Only that decision's own
        repo is looked at. One query, and no evaluations are loaded: the assumptions come
        back without their latest value."""
        with self.session() as s:
            own_repo = (
                select(db.Decision.repo_id).where(db.Decision.id == decision_id).scalar_subquery()
            )
            q = (
                select(db.Assumption, db.Decision)
                .join(db.Decision, db.Assumption.decision_id == db.Decision.id)
                .where(
                    db.Decision.repo_id == own_repo,
                    db.Decision.id != decision_id,
                    db.Decision.status.not_in(("superseded", "retired")),
                    db.Assumption.check_type == "decision",
                    db.Assumption.status.in_(("pending", "approved")),
                )
                .order_by(db.Assumption.id)
            )
            # the target id sits in a JSON column: matched here, so SQLite and Postgres agree
            return [
                (_assumption(a, None), _from_row(d))
                for a, d in s.execute(q)
                if (a.check_params or {}).get("decision_id") == decision_id
            ]

    def list_repos(self) -> list[str]:
        with self.session() as s:
            return list(s.scalars(select(db.Repo.full_name).order_by(db.Repo.full_name)))

    def decision_events(self, decision_id: str) -> list[EventRecord]:
        """Events about one decision, oldest first. Small tables, so filtered in Python."""
        with self.session() as s:
            row = s.get(db.Decision, decision_id)
            if not row:
                return []
            q = select(db.Event).where(db.Event.repo_id == row.repo_id).order_by(db.Event.id)
            return [
                EventRecord(
                    id=e.id,
                    type=e.type,
                    actor_login=e.actor_login,
                    received_at=e.received_at,
                    payload=e.payload,
                )
                for e in s.scalars(q)
                if decision_id
                in (
                    e.payload.get("id"),
                    e.payload.get("decision_id"),
                    e.payload.get("superseded_by"),
                )
                or decision_id in e.payload.get("decision_ids", [])
            ]

    def resolve(
        self,
        decision_id: str,
        action: str,
        login: str,
        superseded_by: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> Decision | None:
        """Still valid / supersede / retire (spec 01). Also closes the decision's open STALE
        flags. Raises ValueError for a bad action or a missing/unknown replacement."""
        if action not in RESOLUTIONS:
            raise ValueError(f"action must be one of {sorted(RESOLUTIONS)}")
        if (action == "supersede") != (superseded_by is not None):
            raise ValueError("superseded_by is required for supersede, and only for supersede")
        with self.session() as s, s.begin():
            row = s.get(db.Decision, decision_id)
            if not row:
                return None
            if superseded_by is not None and (
                superseded_by == decision_id or not s.get(db.Decision, superseded_by)
            ):
                raise ValueError(f"no other decision {superseded_by} to supersede with")
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="decision.resolved",
                    payload={
                        "id": decision_id,
                        "action": action,
                        "superseded_by": superseded_by,
                        **(context or {}),
                    },
                    actor_login=login,
                )
            )
            row.status = RESOLUTIONS[action]
            row.approved_by = login if action == "still_valid" else row.approved_by
            for f in s.scalars(
                select(db.Flag).where(
                    db.Flag.decision_id == decision_id,
                    db.Flag.kind == "stale",
                    db.Flag.state == "open",
                )
            ):
                f.state, f.resolved_by = "resolved", login
            return _from_row(row)

    def review_assumption(self, assumption_id: int, login: str, approve: bool) -> Assumption | None:
        """A human answers a pending (agent/LLM) assumption. Approving records who approved it;
        it stays pending, and so never flags, until a push to main finds it true there and
        promotes it (spec 01). Rejecting ends it. Raises ValueError if it isn't pending."""
        with self.session() as s, s.begin():
            row = s.get(db.Assumption, assumption_id)
            if not row:
                return None
            if row.status != "pending":
                raise ValueError(f"assumption #{assumption_id} is {row.status}, not pending")
            decision = s.get(db.Decision, row.decision_id)
            assert decision is not None  # foreign key
            s.add(
                db.Event(
                    repo_id=decision.repo_id,
                    type="assumption.reviewed",
                    payload={
                        "assumption_id": assumption_id,
                        "decision_id": row.decision_id,
                        "approve": approve,
                    },
                    actor_login=login,
                )
            )
            if approve:
                row.approved_by = login
            else:
                row.status, row.approved_by = "rejected", None
            return _assumption(row, _latest_eval(s, row.id))

    # --- flags ---
    def record_flags(
        self, repo: str, pr_number: int, report: PRReport, pr_title: str | None = None
    ) -> list[FlagRecord]:
        """Save one PR check's UNDO/STALE flags. Re-running on the same PR updates the rows:
        a flag the PR no longer raises is marked resolved (resolved_by stays empty) and reopens if
        a later run raises it again; a flag a human resolved or dismissed stays that way. An open
        STALE flag whose assumption this run could not judge (`report.unknown`: Semgrep missing,
        a dependency no longer declared, ...) is left as it is: unknown is no answer, so it
        closes nothing (spec 05 §2)."""
        # built through FlagDetail, so a renamed field is a type error here, not an empty column
        pr = {"pr_title": pr_title, "base": report.base, "head": report.head, "merge": report.merge}
        found: dict[tuple[str, str, int | None], dict[str, Any]] = {}
        for f in report.broken:
            found[("undo", f.decision.id, None)] = FlagDetail(
                **pr, detail=f.result.detail
            ).model_dump(exclude_none=True)
        for st in report.stale:
            found[("stale", st.decision.id, st.assumption.id)] = FlagDetail(
                **pr, before=st.before, after=st.after
            ).model_dump(exclude_none=True)
        common: dict[str, Any] = {k: v for k, v in pr.items() if v is not None}
        unknown = set(report.unknown)
        if unknown:
            common["unknown"] = sorted(unknown)  # the log says why a flag was not closed
        with self.session() as s, s.begin():
            repo_id = self._repo_id(s, repo)
            s.add(
                db.Event(
                    repo_id=repo_id,
                    type="pr.flags",
                    payload={
                        "pr_number": pr_number,
                        **common,
                        "decision_ids": sorted({k[1] for k in found}),
                        "flags": [[k[0], k[1], k[2]] for k in found],
                    },
                )
            )
            existing = s.scalars(
                select(db.Flag).where(db.Flag.repo_id == repo_id, db.Flag.pr_number == pr_number)
            )
            seen = set()
            for row in existing:
                key = (row.kind, row.decision_id, row.assumption_id)
                if key in found:
                    row.detail, seen = found[key], seen | {key}
                    # reopen only what a re-run closed; a human's answer (resolved_by) stands
                    if row.state == "resolved" and row.resolved_by is None:
                        row.state = "open"
                elif row.state == "open" and not (
                    row.kind == "stale" and row.assumption_id in unknown
                ):
                    row.state = "resolved"
            for key, detail in found.items():
                if key not in seen:
                    s.add(
                        db.Flag(
                            repo_id=repo_id,
                            pr_number=pr_number,
                            kind=key[0],
                            decision_id=key[1],
                            assumption_id=key[2],
                            detail=detail,
                        )
                    )
        return self.list_flags(repo, pr_number=pr_number)

    def list_flags(
        self,
        repo: str | None = None,
        state: str | None = None,
        pr_number: int | None = None,
        decision_id: str | None = None,
    ) -> list[FlagRecord]:
        """Newest first."""
        with self.session() as s:
            q = select(db.Flag, db.Repo.full_name).join(db.Repo)
            if repo:
                q = q.where(db.Repo.full_name == repo)
            if state:
                q = q.where(db.Flag.state == state)
            if pr_number is not None:
                q = q.where(db.Flag.pr_number == pr_number)
            if decision_id is not None:
                q = q.where(db.Flag.decision_id == decision_id)
            q = q.order_by(db.Flag.created_at.desc(), db.Flag.id.desc())
            return [_flag(s, f, name) for f, name in s.execute(q)]

    def dismiss_flag(self, flag_id: int, login: str) -> FlagRecord | None:
        """Dismiss an open UNDO flag (an intended change). A STALE flag is answered by resolving
        its decision instead. Raises ValueError otherwise."""
        with self.session() as s, s.begin():
            row = s.get(db.Flag, flag_id)
            if not row:
                return None
            if row.kind != "undo" or row.state != "open":
                raise ValueError("only an open UNDO flag can be dismissed; resolve STALE ones")
            s.add(
                db.Event(
                    repo_id=row.repo_id,
                    type="flag.dismissed",
                    payload={"flag_id": flag_id, "decision_id": row.decision_id},
                    actor_login=login,
                )
            )
            row.state, row.resolved_by = "dismissed", login
            repo = s.get(db.Repo, row.repo_id)
            assert repo is not None
            return _flag(s, row, repo.full_name)

    def stats(self, repo: str) -> dict[str, Any]:
        ds = self.list_decisions(repo)
        ids = {d.id for d in ds}
        assumptions = [a for a in self.list_assumptions() if a.decision_id in ids]
        approved = [a for a in assumptions if a.status == "approved"]
        values = Counter(a.value or "unknown" for a in approved)
        flags = self.list_flags(repo, state="open")
        return {
            "decisions": len(ds),
            "with_reason": sum(1 for d in ds if d.reason),
            "by_kind": dict(Counter(d.kind.value for d in ds)),
            "by_status": dict(Counter(d.status for d in ds)),
            "assumptions": {
                "holding": values["true"],
                "broken": values["false"],
                "unknown": values["unknown"],
                "pending": sum(1 for a in assumptions if a.status == "pending"),
            },
            "open_flags": {
                "undo": sum(1 for f in flags if f.kind == "undo"),
                "stale": sum(1 for f in flags if f.kind == "stale"),
            },
        }


def _assumption(row: db.Assumption, ev: db.Evaluation | None) -> Assumption:
    return Assumption(
        id=row.id,
        decision_id=row.decision_id,
        statement=row.statement,
        check_type=_db(row.check_type) if row.check_type else None,
        check_params=row.check_params,
        reads=row.reads,
        provenance=_db(row.provenance),
        status=_db(row.status),
        branch=row.branch,
        approved_by=row.approved_by,
        commit=ev.commit if ev else None,
        value=_db(ev.value) if ev else None,
        detail=ev.detail if ev else None,
    )


def _latest_eval(s: Session, assumption_id: int) -> db.Evaluation | None:
    return s.scalars(
        select(db.Evaluation)
        .where(db.Evaluation.assumption_id == assumption_id)
        .order_by(db.Evaluation.evaluated_at.desc())
    ).first()


def _flag(s: Session, row: db.Flag, repo: str) -> FlagRecord:
    decision = s.get(db.Decision, row.decision_id)
    assert decision is not None  # foreign key
    assumption = s.get(db.Assumption, row.assumption_id) if row.assumption_id else None
    return FlagRecord(
        id=row.id,
        repo=repo,
        pr_number=row.pr_number,
        kind=_db(row.kind),
        state=_db(row.state),
        resolved_by=row.resolved_by,
        created_at=row.created_at,
        decision=_from_row(decision),
        assumption=_assumption(assumption, _latest_eval(s, assumption.id)) if assumption else None,
        detail=FlagDetail.model_validate(row.detail or {}),
    )
