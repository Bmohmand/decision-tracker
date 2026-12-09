#!/usr/bin/env bash
# Builds a small git repo with real history that encodes deliberate decisions,
# plus a branch that quietly undoes one. Used by the demo and the tests.
#   scripts/make_demo_repo.sh /tmp/demo-repo
set -euo pipefail
# edits use perl -pi, not sed -i: GNU sed and BSD sed (macOS) disagree on -i, perl is on all three
DEST="${1:-/tmp/dt-demo-repo}"
rm -rf "$DEST" && mkdir -p "$DEST" && cd "$DEST"
git init -q -b main
# LF in the work tree on every OS: with Git for Windows' default core.autocrlf=true, checking main
# out again rewrites files with CRLF, and the `^...$` edits below then silently match nothing
git config core.autocrlf false
git config user.email "alice@example.com"; git config user.name "Alice Chen"

mkdir -p payments tests
cat > requirements.txt <<'EOF'
fastapi==0.115.0
requests>=2.31
EOF
cat > payments/client.py <<'EOF'
import requests

RETRY_TIMEOUT_S = 10


def charge(amount_cents: int) -> dict:
    resp = requests.post("https://api.example-pay.com/charge", json={"amount": amount_cents},
                         timeout=RETRY_TIMEOUT_S)
    return resp.json()
EOF
cat > tests/test_client.py <<'EOF'
def test_charge_shape():
    assert True
EOF
git add -A && git commit -q -m "Initial payments client"

# botocore first: the urllib3 pin below exists because of it, so botocore is declared at the
# pin's origin commit and an assumption about its version can be checked there (spec 01)
echo "botocore==1.29.0" >> requirements.txt
git add -A && git commit -q -m "Add botocore==1.29.0 for receipt uploads to S3"

# Decision 1: pin urllib3 below 2 (reason lives in the commit message). Inserted above botocore,
# so the pin is line 3 and botocore line 4, and blame still gives each line its own commit.
perl -pi -e 'print "urllib3<2\n" if /^botocore==/' requirements.txt
git add -A && git commit -q -m "Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0" \
  -m "botocore vendors an old urllib3 API (DEFAULT_CIPHERS) that 2.0 removed. Unpin once we are on botocore >= 1.31. See incident #41."

# Decision 2: tuning constant (reason inline)
git config user.name "Bob Okafor"; git config user.email "bob@example.com"
perl -pi -e 's/^RETRY_TIMEOUT_S = 10$/RETRY_TIMEOUT_S = 37  # NOTE: example-pay p99 latency is 30s during settlement windows/' payments/client.py
git add -A && git commit -q -m "Raise payment timeout"

# Decision 3: skipped test + suppression (reason in commit message)
cat >> tests/test_client.py <<'EOF'

import pytest


@pytest.mark.skip(reason="sandbox returns 500 for refunds until example-pay fixes ticket EP-2231")
def test_refund_roundtrip():
    from payments.client import charge  # noqa: F401
    assert False
EOF
git add -A && git commit -q -m "Skip refund roundtrip test while example-pay sandbox is broken" \
  -m "Their sandbox returns 500 on every refund (vendor ticket EP-2231). Re-enable when it is fixed."

# Decision 4: HACK marker
cat >> payments/client.py <<'EOF'


def refund(charge_id: str) -> dict:
    # HACK: example-pay rejects refunds sent in the same second as the charge, so wait 1s
    import time
    time.sleep(1)
    return requests.post(f"https://api.example-pay.com/refund/{charge_id}",
                         timeout=RETRY_TIMEOUT_S).json()
EOF
git add -A && git commit -q -m "Add refund"

# A PR branch that "cleans up" deps and the timeout without knowing why they exist
git config user.name "coding-agent"; git config user.email "agent@example.com"
git checkout -q -b agent/dependency-cleanup
perl -pi -e 's/^urllib3<2$/urllib3==2.2.3/' requirements.txt
perl -pi -e 's/^RETRY_TIMEOUT_S = 37 .*/RETRY_TIMEOUT_S = 5  # fail fast/' payments/client.py
cat >> payments/client.py <<'EOF'

MAX_BATCH_SIZE = 500  # type: ignore[assignment]
EOF
git add -A && git commit -q -m "Bump urllib3 to latest and tighten timeouts"
git checkout -q main

# A PR branch that bumps botocore and never touches the urllib3 pin: the pin goes stale (spec 01)
git checkout -q -b deps/bump-botocore
perl -pi -e 's/^botocore==1.29.0$/botocore==1.31.0/' requirements.txt
git add -A && git commit -q -m "Bump botocore to 1.31.0"
git checkout -q main
echo "$DEST"
