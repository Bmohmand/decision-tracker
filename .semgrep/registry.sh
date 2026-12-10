#!/usr/bin/env bash
# Registry rulesets (p/python, p/github-actions) on the whole repo; error severity fails.
#
# Semgrep exit codes, as this script reads them (seen on 1.188.0):
#   0        no error-severity finding                          -> pass
#   1        error-severity findings                            -> fail
#   2 or 7   and the log shows a network error (registry down,  -> warning only, so an outage
#            proxy refused): the rulesets could not be fetched       cannot block every PR
#   anything else, including 2 or 7 for any other reason (a crash, a flag an upgrade broke,
#   a ruleset that does not parse)                              -> fail
# Our own rules run in an earlier step, so a warning here never hides a failure of ours.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
SEMGREP="${SEMGREP:-semgrep}"
NETWORK_ERRORS='ConnectionError|ProxyError|HTTPSConnectionPool|Failed to download'

log=$(mktemp)
trap 'rm -f "$log"' EXIT

code=0
"$SEMGREP" scan --config p/python --config p/github-actions \
  --severity ERROR --error --metrics=off \
  --exclude .semgrep/tests \
  --exclude src/decision_tracker/migrations/env.py \
  --exclude-rule python.lang.security.audit.dangerous-subprocess-use-tainted-env-args.dangerous-subprocess-use-tainted-env-args \
  . 2>"$log" || code=$?
cat "$log" >&2

case "$code" in
  0) exit 0 ;;
  1) exit 1 ;;
  2 | 7)
    if grep -Eq "$NETWORK_ERRORS" "$log"; then
      echo "::warning::Semgrep registry unreachable (exit $code); our own rules still ran"
      exit 0
    fi
    ;;
esac
echo "::error::Semgrep registry scan failed (exit $code) and it is not a network error"
exit 1
