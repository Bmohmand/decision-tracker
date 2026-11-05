import pytest


def test_mcp_server_imports(tmp_path, monkeypatch):
    pytest.importorskip("fastmcp")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'mcp.db'}")
    import decision_tracker.mcp_server as m

    assert m.mcp.name == "decision-tracker"
