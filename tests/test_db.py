"""Alembic migration for the spec 01 tables, run on SQLite (no Postgres in tests)."""

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from decision_tracker import db
from decision_tracker.store import Store

ROOT = Path(__file__).resolve().parents[1]
SPEC_TABLES = {"repos", "decisions", "assumptions", "evaluations", "flags", "events"}


def _upgrade(url: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")


def test_upgrade_head_creates_spec_tables(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    _upgrade(url)
    tables = set(inspect(create_engine(url)).get_table_names())
    assert SPEC_TABLES <= tables
    assert "alembic_version" in tables


def test_migration_matches_models(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    _upgrade(url)
    with create_engine(url).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), db.Base.metadata)
    assert diff == []


def test_target_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DT_SCHEMA", raising=False)
    assert db.target_schema() == "dt_dev"
    monkeypatch.setenv("DT_SCHEMA", "dt")
    assert db.target_schema() == "dt"
    monkeypatch.setenv("DT_SCHEMA", "public")
    with pytest.raises(ValueError):
        db.target_schema()


def test_alpha_store_still_works(tmp_path: Path) -> None:
    store = Store(f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    store.append_event("r", "scan", {"n": 0})
    assert len(store.events("r")) == 1
