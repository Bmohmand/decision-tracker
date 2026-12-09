# Stop an agent before it commits
The PR comment arrives after the work is done. The hook and the MCP server tell a coding agent
the same thing while it can still change course.

**Hook.** `.claude/hooks/dt-precommit.sh` is a Claude Code `PreToolUse` hook. When Claude is
about to run `git commit`, it runs `dt check --staged` (or `--worktree` when the same command
also stages files). If the commit would undo a decision or make one stale, the commit is blocked
and Claude is told which decision, why it was made and who made it.

1. Install `dt` and scan the repo once: `dt scan .`
2. Copy `.claude/hooks/dt-precommit.sh` into the repo and `chmod +x` it.
3. Register it in the repo's `.claude/settings.json`, then restart Claude Code:
   ```json
   {
     "hooks": {
       "PreToolUse": [
         {
           "matcher": "Bash",
           "hooks": [
             {
               "type": "command",
               "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/dt-precommit.sh",
               "timeout": 60
             }
           ]
         }
       ]
     }
   }
   ```

When the change is intended, Claude reruns the commit as `DT_ACK=1 git commit ...`. The hook
then asks *you* to allow it, with the flags in the prompt, so the acknowledgement alone doesn't
let Claude through. In headless runs (`claude -p`, the GitHub agents) there is no one to ask, so
an acknowledged commit is denied there.

The hook is a guardrail for a cooperating agent, not a security boundary. It reads the command
with `shlex` and recognises `git commit` (also `/usr/bin/git`, `git -C <dir>`, inside `( )`, after
`&&`), and checks the working tree instead of the index for `-a`, `-i`/`-o`, a pathspec or an
earlier `git add`. It doesn't see a commit run through `sh -c`, a git alias or a script.

The hook fails open: no Python, no `dt`, no scan, or a crash in the check (a bad `DT_DB`, the
database unreachable) lets the commit proceed. A hook that times out (`timeout: 60`) doesn't
block either, so keep it that way. Set `DT_DB` if the store isn't `decisions.db` in the repo root
(or `DATABASE_URL`). It looks for `dt` on `PATH`, then `.venv/bin/dt`, then
`.venv/Scripts/dt.exe` (Windows); set `DT_BIN` to override.

**MCP server.** `claude mcp add decision-tracker -- python -m decision_tracker.mcp_server`

| Tool | What it does |
|---|---|
| `get_decisions(path)` | decisions on a file plus repo-level ones, with their assumptions |
| `explain_decision(id)` | the full record: reason, source, origin, check, assumptions |
| `check_change(diff)` | the UNDO / STALE flags a diff against HEAD would raise. Applied to a scratch index, never to the checkout |
| `propose_assumption(decision_id, statement, check)` | saves a pending assumption on the current branch. Refused if the check isn't true at the branch head. Never flags until a human approves it and a push to main finds it true |
