# Negative cases for dt-origin-from-agent-text: identity comes from the source.


def approve(row, login: str):
    # ok: dt-origin-from-agent-text
    row.approved_by = login


def approve_with_note(row, actor_login: str, body: str):
    # the agent's text is stored as text, the login comes from GitHub
    row.note = body
    # ok: dt-origin-from-agent-text
    row.approved_by = actor_login


def from_blame(row, statement: str, author: str):
    # ok: dt-origin-from-agent-text
    row.origin_login = author
    # ok: dt-origin-from-agent-text
    return Assumption(statement=statement, approved_by=None)


def copy(new, old, payload: dict):
    # ok: dt-origin-from-agent-text
    new.approved_by = old.approved_by
