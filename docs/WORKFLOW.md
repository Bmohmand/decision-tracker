# How we work: two humans, two Claudes each

```
       Bahram ─────────────┐                     ┌───────────── Noah
         │ approve tasks, decide big calls, review PRs, merge   │
         │                                                      │
  Claude Code (local, Max)                          Claude Code (local, Max)
  writes code → commits as Bahram                   writes code → commits as Noah
         │                                                      │
         ▼                                                      ▼
   ┌──────────────────── GitHub (single source of truth) ────────────────────┐
   │  Issues = backlog   Labels = status/priority   #1 Team thread = chat    │
   │  PRs = all code     docs/decisions = what we agreed                     │
   └─────────────────────────────────────────────────────────────────────────┘
         ▲                                                      ▲
  @claude-bahram (Actions, read-only)              @claude-noah (Actions, read-only)
  answers, reviews, plans, opens issues            answers, reviews, plans, opens issues
```

**Why two kinds:** we want every commit authored by one of us (decision 0003), but we still want
to ping each other's Claude from GitHub. So the GitHub agents talk and plan; code comes from Claude
Code running on our own machines.

## The loop
1. **Propose.** Anyone (human or Claude) opens an issue with the *Task* template. Agent-proposed
   tasks get `status:proposed`.
2. **Approve.** One of us adds `agent:approved` + `status:todo`, sets `priority:*` and assignee.
3. **Plan (optional).** Comment `@claude-noah how would you build this?` to get a plan from the
   other person's agent before starting.
4. **Build.** The assignee runs Claude Code locally:
   `claude "Implement issue #12 following CLAUDE.md"`. Branch `<name>/<issue#>-slug`, `make check`,
   open a PR with `Closes #12`. Move the issue to `status:in-review`.
5. **Review.** CI must be green. The other person reviews; they can also comment
   `@claude-noah review this PR` for an AI first pass.
6. **Merge.** Humans only. Issue auto-closes; set `status:done`.

## Big calls
Anything under "Big calls need a human" in CLAUDE.md goes to an issue with the *Decision* template
and `needs-decision`. Either of us can approve by commenting `Decision: option X`; whoever acts on
it writes `docs/decisions/NNNN-*.md`.

## The team thread (issue #1, pinned)
Use it like a group chat:
- `@claude-noah does reasons.py ranking make sense to you? Should PR threads outrank commits?`
- `@claude-bahram turn the last three comments into backlog issues`

## Labels
| Group | Labels |
|---|---|
| Status | `status:proposed` `status:todo` `status:in-progress` `status:in-review` `status:done` |
| Priority | `priority:high` `priority:medium` `priority:low` |
| Type | `type:feature` `type:bug` `type:chore` `type:docs` `type:decision` |
| Gates | `agent:approved` `needs-decision` |

## One-time setup (each of us)
1. `git config user.name` / `user.email` set to you in your clone (that's what makes commits yours).
2. Install the Claude GitHub App on the repo (`/install-github-app` in Claude Code, or
   github.com/apps/claude).
3. `claude setup-token` → copy token → repo Settings → Secrets and variables → Actions:
   Bahram adds `CLAUDE_OAUTH_BAHRAM`, Noah adds `CLAUDE_OAUTH_NOAH`.
4. Optional: `claude mcp add decision-tracker -- python -m decision_tracker.mcp_server` so your
   local Claude can look up decisions before editing (dogfooding).
