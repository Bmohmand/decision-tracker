# 0002: A commit message only counts as a reason if it names something on the line

- Status: **proposed** (agent-drafted)
- Decided by: —
- Date: 2026-11-05

## Context
`git blame` often lands on a broad commit ("Initial payments client") that says nothing about a
specific pin. Using it as the reason inflates our "60% get a reason" metric with wrong reasons.

## Decision
`reasons._mentions_snippet` requires an identifier from the line (package name, constant name, …)
to appear in the commit message. Otherwise the reason stays unknown and is asked for at
challenge time.

## Assumptions
- Precision of reasons matters more than coverage for trust in the PR comment.

## Alternatives considered
- Always trust blame (higher coverage, more wrong reasons).
- Ask the LLM to judge relevance (better, costs a call per decision; good follow-up).
