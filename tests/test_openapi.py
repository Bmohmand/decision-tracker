"""The API contract is frozen (#33): docs/api/openapi.json must match what the app serves."""

import json

from decision_tracker import openapi

ROUTES = {
    ("get", "/repos"),
    ("get", "/repos/{owner}/{name}/tree"),
    ("get", "/repos/{owner}/{name}/stats"),
    ("post", "/repos/{owner}/{name}/rules/{rule_id}/answer"),
    ("get", "/repos/{owner}/{name}/rules"),
    ("post", "/repos/{owner}/{name}/rules"),
    ("post", "/repos/{owner}/{name}/rules/check"),
    ("post", "/repos/{owner}/{name}/rules/{rule_id}/reviews"),
    ("post", "/repos/{owner}/{name}/scan"),
    ("get", "/decisions"),
    ("get", "/decisions/{decision_id}"),
    ("post", "/decisions/{decision_id}/approve"),
    ("post", "/decisions/{decision_id}/resolve"),
    # #127 (needs-decision): a person writes a reason or adds an assumption from the dashboard
    ("post", "/decisions/{decision_id}/reason"),
    ("post", "/decisions/{decision_id}/assumptions"),
    ("post", "/assumptions/{assumption_id}/approve"),
    ("get", "/flags"),
    ("post", "/flags/{flag_id}/dismiss"),
}


def test_openapi_file_matches_the_app():
    # compared as JSON, so a CRLF checkout on Windows doesn't fail it
    on_disk = json.loads(openapi.PATH.read_text(encoding="utf-8"))
    assert on_disk == openapi.schema(), "API changed: run `make openapi` and commit the file"


def test_contract_has_exactly_the_frozen_routes():
    paths = openapi.schema()["paths"]
    served = {(m, p) for p, ops in paths.items() for m in ops}
    assert served == ROUTES
