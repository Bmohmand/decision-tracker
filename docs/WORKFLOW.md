# How we work: two humans, two Claudes

```
          Bahram ──┐                          ┌── Noah
                   │ approve tasks,           │
                   │ decide big calls,        │
                   │ review PRs               │
                   ▼                          ▼
   ┌──────────────────── GitHub (single source of truth) ────────────────────┐
   │  Issues = backlog   Labels = status/priority   #1 Team thread = chat    │
   │  PRs = all code     docs/decisions = what we agreed                     │
   └─────────────────────────────────────────────────────────────────────────┘
                   ▲                          ▲
     @claude-bahram│ runs on Bahram's Max     │@claude-noah  runs on Noah's Max
                   │ (CLAUDE_OAUTH_BAHRAM)    │(CLAUDE_OAUTH_NOAH)
            claude-code-action in GitHub Actions, reading CLAUDE.md
```

## The loop
1. **Propose.** Anyone (human or Claude) opens an issue with the *Task* template. Claude-proposed
   tasks get `status:proposed`.
2. **Approve.** One of us reviews and adds `agent:approved` (agent may build it) or just
   `status:todo` (a human will). Set `priority:*` and an assignee.
3. **Build.** Comment `@claude-bahram implement this` (or `@claude-noah`) on the issue. The agent
   branches `agent/<issue#>-slug`, writes code + tests, opens a PR that says `Closes #N`.
4. **Review.** CI must be green. The other human reviews when possible; CODEOWNERS requests both
   of us. Ask the agent for changes by commenting `@claude-… <change>` on the PR.
5. **Merge.** Humans only. The issue closes automatically; move status to `status:done`.

## Big calls
Anything listed under "Big calls need a human" in CLAUDE.md goes to an issue with the *Decision*
template and `needs-decision`. Either of us can approve; leave a comment `Decision: option X` and
whoever acts on it writes `docs/decisions/NNNN-*.md`.

## The team thread (issue #1, pinned)
Use it like a group chat. Examples:
- `@claude-noah can you look at how reasons.py ranks sources and tell me if PR threads should
  outrank commit messages?` → Noah's Claude replies in the thread.
- `@claude-bahram turn the last three comments into backlog issues` → Bahram's Claude opens issues
  with `status:proposed` for us to approve.

## Labels
| Group | Labels |
|---|---|
| Status | `status:proposed` `status:todo` `status:in-progress` `status:in-review` `status:done` |
| Priority | `priority:high` `priority:medium` `priority:low` |
| Type | `type:feature` `type:bug` `type:chore` `type:docs` `type:decision` |
| Gates | `agent:approved` `needs-decision` |

## One-time setup (each of us)
1. Install the Claude GitHub App on the repo: run `/install-github-app` in Claude Code, or install
   it from github.com/apps/claude.
2. Run `claude setup-token` locally (uses your Pro/Max login) and copy the token.
3. Repo → Settings → Secrets and variables → Actions → New secret:
   Bahram adds `CLAUDE_OAUTH_BAHRAM`, Noah adds `CLAUDE_OAUTH_NOAH`.
4. That's it. Only comments from `Bmohmand` or `NoahSabb` can trigger either agent.
