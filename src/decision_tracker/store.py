"""Event log + decision store.

SQLite by default so `dt` works with zero setup; set DATABASE_URL to Postgres
(docker compose up) for the real deployment. Every write goes to the append-only
event log first; the decisions table is a projection we could rebuild by replay.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from decision_tracker.models import Approval, Decision


class Base(DeclarativeBase):
    pass


class EventRow(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    repo: Mapped[str] = mapped_column(String(200), index=True)
    type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class DecisionRow(Base):
    __tablename__ = "decisions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    repo: Mapped[str] = mapped_column(String(200), index=True)
    path: Mapped[str] = mapped_column(String(500), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class Store:
    def __init__(self, url: str | None = None) -> None:
        url = url or os.environ.get("DATABASE_URL", "sqlite:///decisions.db")
        self.engine = create_engine(url)
        Base.metadata.create_all(self.engine)
        self._session = sessionmaker(self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self._session()

    # --- event log (append-only) ---
    def append_event(self, repo: str, type_: str, payload: dict[str, Any]) -> int:
        with self.session() as s, s.begin():
            row = EventRow(received_at=datetime.now(UTC), repo=repo, type=type_, payload=payload)
            s.add(row)
            s.flush()
            return row.id

    def events(self, repo: str) -> list[EventRow]:
        with self.session() as s:
            return list(s.scalars(select(EventRow).where(EventRow.repo == repo)))

    # --- decisions ---
    def upsert_decisions(self, repo: str, decisions: list[Decision]) -> None:
        with self.session() as s, s.begin():
            for d in decisions:
                existing = s.get(DecisionRow, d.id)
                if existing:
                    # keep human approval across rescans
                    old = Decision.model_validate(existing.data)
                    d.approval, d.approved_by = old.approval, old.approved_by
                    existing.data = d.model_dump(mode="json")
                    existing.path = d.path
                else:
                    s.add(
                        DecisionRow(id=d.id, repo=repo, path=d.path, data=d.model_dump(mode="json"))
                    )

    def list_decisions(self, repo: str | None = None) -> list[Decision]:
        with self.session() as s:
            q = select(DecisionRow)
            if repo:
                q = q.where(DecisionRow.repo == repo)
            return [Decision.model_validate(r.data) for r in s.scalars(q)]

    def get(self, decision_id: str) -> Decision | None:
        with self.session() as s:
            row = s.get(DecisionRow, decision_id)
            return Decision.model_validate(row.data) if row else None

    def set_approval(self, decision_id: str, login: str, approval: Approval) -> Decision | None:
        with self.session() as s, s.begin():
            row = s.get(DecisionRow, decision_id)
            if not row:
                return None
            d = Decision.model_validate(row.data)
            d.approval, d.approved_by = approval, login
            row.data = d.model_dump(mode="json")
            s.add(
                EventRow(
                    received_at=datetime.now(UTC),
                    repo=row.repo,
                    type="decision.approval",
                    payload={"id": decision_id, "login": login, "approval": approval.value},
                )
            )
            return d
