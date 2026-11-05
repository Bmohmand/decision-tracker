# 0003: Humans author every commit; GitHub agents are read-only

- Status: superseded by 0004 (same day)
- Decided by: Bmohmand
- Date: 2026-11-05

## Context
We each want AI help, plus a way to ping the other person's Claude from GitHub. claude-code-action
commits as a bot account, but we want the history to show who owns each change.

## Decision
- Code is written with Claude Code running locally, so commits use our own git identity. No AI
  co-author trailers.
- `@claude-bahram` / `@claude-noah` run in GitHub Actions with `contents: read`. They answer,
  review, plan and open issues, but cannot commit.

## Assumptions (revisit if any stop being true)
- Local Claude Code is fast enough that we don't need agents coding unattended in CI.
- We can describe our AI use in the course reflection from PR descriptions and saved prompts.

## Alternatives considered
- Agents commit in Actions, humans squash-merge: GitHub still credits the bot as PR author.
- Spoof the bot's git identity as ours: hides which commits an agent wrote, which contradicts our
  own "origin comes from the source" rule.
