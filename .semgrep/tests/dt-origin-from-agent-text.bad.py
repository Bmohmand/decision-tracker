# Positive cases for dt-origin-from-agent-text: identity taken from text an agent wrote.


def approve_from_comment(row, comment_body):
    # ruleid: dt-origin-from-agent-text
    row.approved_by = comment_body


def approve_from_payload(row, payload: dict):
    # ruleid: dt-origin-from-agent-text
    row.approved_by = payload["approved_by"]


def origin_from_payload(row, payload: dict):
    # ruleid: dt-origin-from-agent-text
    row.origin_login = payload.get("login")


def build(statement: str, text: str = ""):
    # ruleid: dt-origin-from-agent-text
    first = Assumption(statement=statement, approved_by=statement)
    # ruleid: dt-origin-from-agent-text
    second = Decision(origin_login=text.strip())
    return first, second
