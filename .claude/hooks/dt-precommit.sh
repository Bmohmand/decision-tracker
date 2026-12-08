#!/usr/bin/env bash
# Claude Code PreToolUse hook: before an agent runs `git commit`, check the change against the
# stored decisions (`dt check --staged`). If the commit would undo a decision or make one stale,
# the commit is blocked and the agent is told which decision, and why it was made.
#
# Setup: README.md, "Stop an agent before it commits". Rules this follows (Claude Code hooks
# reference, checked 2026-12-08):
#   - the tool call arrives as JSON on stdin: .tool_input.command, .cwd
#   - exit 2 blocks the call and stderr is shown to the agent as the reason
#   - exit 0 with {"hookSpecificOutput": {"permissionDecision": "ask", ...}} on stdout asks the
#     human instead; any other exit code does not block
#
# It fails open: if `dt` isn't installed, the repo was never scanned, or the check itself
# errors, the commit goes ahead. A broken hook must not stop all work.
set -u

input=$(cat)
field() {  # field <dotted.path>: one string out of the hook's JSON input
  printf '%s' "$input" | python3 -c '
import json, sys
try:
    v = json.load(sys.stdin)
    for k in sys.argv[1].split("."):
        v = v[k]
    print(v if isinstance(v, str) else "")
except Exception:
    pass' "$1"
}

cmd=$(field tool_input.command)
# only real commits: "git commit ..." as a command word, not "git commit-tree" or a file name
printf '%s' "$cmd" | grep -Eq '(^|[;&|[:space:]])git([[:space:]]+-[^[:space:]]+([[:space:]]+[^-][^[:space:]]*)?)*[[:space:]]+commit([[:space:]]|$)' || exit 0

cwd=$(field cwd)
root=$(git -C "${cwd:-.}" rev-parse --show-toplevel 2>/dev/null) || exit 0

dt_bin=${DT_BIN:-}
if [ -z "$dt_bin" ]; then
  if command -v dt >/dev/null 2>&1; then dt_bin=dt
  elif [ -x "$root/.venv/bin/dt" ]; then dt_bin="$root/.venv/bin/dt"
  else exit 0
  fi
fi

# `git add ... && git commit` and `git commit -a` stage files only when the command runs, so
# the index doesn't hold the change yet. Check the working tree instead.
mode=--staged
if printf '%s' "$cmd" | grep -Eq 'git([[:space:]]+-[^[:space:]]+)*[[:space:]]+add([[:space:]]|$)|[[:space:]]-[a-zA-Z]*a[a-zA-Z]*([[:space:]]|$)|[[:space:]]--all([[:space:]]|$)'; then
  mode=--worktree
fi

db_args=()
[ -n "${DT_DB:-}" ] && db_args=(--db "$DT_DB")
report=$(cd "$root" && "$dt_bin" ${db_args[@]+"${db_args[@]}"} check "$root" "$mode" --fail-on-break 2>/dev/null)
[ $? -eq 1 ] || exit 0  # 0 = nothing flagged, 2 = not scanned / unreadable: let it through

if printf '%s' "$cmd" | grep -Eq '(^|[;&|[:space:]])DT_ACK=1[[:space:]]'; then
  # the agent says the human has seen the flags. Don't take its word for it: ask the human.
  REPORT="$report" python3 -c '
import json, os
print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "ask",
    "permissionDecisionReason": "decision-tracker: this commit undoes or makes stale a past "
        "decision. Allow it only if that is intended.\n\n" + os.environ["REPORT"],
}}))'
  exit 0
fi

{
  echo "decision-tracker blocked this commit: it would undo a past decision or make one stale."
  echo
  printf '%s\n' "$report"
  echo
  echo "What to do: stop and tell the user which decision is affected and why it was made."
  echo "A STALE decision may simply no longer be needed (for example a pin that only existed"
  echo "because of the thing this commit changes): suggest removing or updating it."
  echo "If the user confirms the change is intended, run the same commit prefixed with"
  echo "DT_ACK=1 (DT_ACK=1 git commit ...). The user will be asked to allow it."
} >&2
exit 2
