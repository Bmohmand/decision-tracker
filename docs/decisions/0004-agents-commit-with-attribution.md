# 0004: Agents may commit autonomously, with Claude attribution

- Status: accepted (supersedes 0003)
- Decided by: Bmohmand
- Date: 2026-11-05

## Context
0003 made the GitHub agents read-only so every commit was human-authored. That gives up the main
speedup we wanted: assign an approved issue and get a PR back without someone at a laptop.

## Decision
- `@claude-bahram` / `@claude-noah` (Actions, `contents: write`) implement `agent:approved` issues
  on `agent/<issue>-…` branches and open PRs. Their commits are authored by the Claude bot.
- Humans keep the gates: approving issues (`agent:approved`), deciding `needs-decision` calls,
  reviewing and merging. Agents never merge, push to `main`, or approve PRs.
- Attribution stays honest both ways: AI-written commits show Claude; hand-written ones don't.
  This is also what our own product claims to do ("origin comes from the source").

## Assumptions (revisit if any stop being true)
- Review load stays manageable (PRs < 400 lines, CI green before review).
- Claude attribution on commits is fine for the course; the AI reflection uses it as evidence.
- Max subscription usage limits are enough for agent runs alongside our local use.

## Alternatives considered
- 0003 (read-only agents, humans author everything): cleaner history, much slower.
