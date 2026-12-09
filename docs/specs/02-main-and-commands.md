# Spec 02: push to main, stale-on-main issues, PR comment commands (#36)

Status: **proposed**, for review before code. Builds on spec 01 ("On a push to main") and the
GitHub Action (#34 / #60).

## Why
Today only PRs are checked. A STALE flag on an open PR says "if this merges, decision X may no
longer be needed". After the merge nothing happens: the decision never becomes `stale`, the
dashboard's "Stale on main" group is always empty, and pending assumptions that a human approved
are never promoted. Approving also needs the dashboard; nobody can do it from the PR where the
comment is.

## 1. Push to main

Same composite action, now also on `push` to the default branch (`github.event.before` →
`github.sha`). Steps, in order:

1. **Schema check** (`dt db-status`), as for PRs.
2. **Record what the push added.** Decisions in the changed files that aren't stored yet are
   detected at the new commit and saved as `pending` (a scan of the changed paths only, not the
   whole repo). Without this, decisions merged after the first scan never exist.
3. **Promote.** For each pending assumption with `approved_by` set (a human approved it) whose
   check is **true** at the new commit: status becomes `approved` (event
   `assumption.promoted`). False or unknown: stays pending. Prose-only assumptions are promoted
   on approval alone (they have no check and never flag).
4. **Funnel.** For approved assumptions whose `reads` meet the push's changed paths: evaluate at
   `before` and at `sha`. Every evaluation is saved to `evaluations` (upsert on
   (assumption, commit), the open item in qa-log row 8). **true → false** makes the decision
   `stale` (event `decision.stale` with the assumption, the commit, before/after details).
   Unknown on either side, or already false at `before`: nothing.
5. **Issue.** For each decision that became stale: open one GitHub issue labelled
   `decision:stale`, unless one is already open for that decision (found by a
   `<!-- decision-tracker:stale <decision id> -->` marker in the body, by the bot). The body has
   the decision, file and line, why it was made, the broken assumption with before/after, the
   commit, and the three answers. Creating the label is idempotent.
6. **Close the loop.** When a stale decision is resolved (`/retire`, `/still-valid`,
   `/supersede`, or the dashboard), its open issue gets a comment saying who resolved it and how,
   and is closed. That happens in the comment-command run (section 2). For the dashboard it
   happens on the next push to main, which closes issues whose decision is no longer `stale`.

Permissions for the push job: `contents: read`, `issues: write`.

What a push does **not** do: re-scan the whole repo, change decisions that weren't touched, or
create PR comments.

## 2. PR comment commands

On `issue_comment` (created), for comments on a PR or on a `decision:stale` issue whose first
line starts with `/`:

| Command | Effect | API equivalent |
|---|---|---|
| `/approve <decision id>` | approve a pending decision | `POST /decisions/{id}/approve` |
| `/approve-assumption <n>` | a human approves a pending assumption (it still waits for main, step 3) | `POST /assumptions/{n}/approve` |
| `/still-valid <decision id>` | answer a stale decision: keep it | `resolve still_valid` |
| `/retire <decision id>` | answer a stale decision: remove it | `resolve retire` |
| `/supersede <decision id> <by id>` | replaced by another decision | `resolve supersede` |
| `/assume <decision id> "<statement>" [--check <type>:<params>]` | pin an assumption, human path: approved, must be true at the PR's merge commit (or the default branch on an issue) | `dt assume` |

Rules:
- **Login from the event, never the text:** `github.event.comment.user.login` is the actor (hard
  rule 2). A command can't name someone else.
- **Who may run them:** only `author_association` OWNER, MEMBER or COLLABORATOR. Anyone can
  comment on a public repo's PR, and a stranger's `/retire` must do nothing. Others get no
  reaction and no reply.
- **Spec 01's rule on stale:** `/retire` and `/supersede` only work on a decision whose status is
  `stale`. On a PR whose STALE flag is still only a flag, the reply says to answer it after the
  merge or with `/still-valid` (the same rule as the dashboard, #57).
- **Feedback:** 👍 reaction on success; on failure 😕 plus a one-line reply saying why (unknown
  id, not stale, check false at the merge commit). The PR's decision-tracker comment is
  re-rendered after a successful command.
- **Parsing:** one command per comment, first line only, `shlex` rules, nothing executed through
  a shell. Ids are the 12-hex decision id shown in the comment and dashboard.
- Permissions for the comment job: `contents: read`, `pull-requests: write`, `issues: write`.
- Fork PRs: no secrets, so commands can't reach the store. The job notes that in the summary.

The PR comment also gets what spec 01 already asked for and the alpha never showed: **pending
assumptions to approve** on this PR's decisions, each with its `/approve-assumption <n>` line.

## 3. What changes where

| Piece | Change |
|---|---|
| `action.yml` | a `mode` derived from the event: `pull_request` (today), `push` (section 1), `issue_comment` (section 2) |
| CLI | `dt main-sync --before <sha> --after <sha>` (steps 2–4, JSON out for step 5); `dt command --login <l> --association <a> --text <first line> [--pr N]` |
| `store.py` | `promote_assumption`, `mark_stale` (event first), evaluation upsert |
| `pipeline.py` | the comment's "assumptions to approve" section |
| workflow | `.github/workflows/decision-tracker.yml` gains `push: branches: [main]` and `issue_comment: types: [created]` |
| tests | scripted demo repo: merging `deps/bump-botocore` into main opens exactly one issue (the #36 done-when); `/approve` by a collaborator is an event with that login; by an outsider, nothing |

No new table or column: `decision.stale` and the issue link live in the event log, which the
dashboard already reads for a decision's history. Exposing the stale cause on the API
(`stale_commit`, `stale_issue_url`) is the item left to #36 in decision 0007; it is a separate,
additive API change and will come with its own PR.

## 4. Cut line (from #36)
If time runs short: sections 1.1–1.5 stay (the stale issue is the demo). Comment commands go in
this order: `/approve`, `/retire`, `/still-valid`, then the rest.

## Open questions
1. Promote prose-only assumptions on approval alone (proposed above), or never promote prose?
2. Should a push to main also run the LLM compiler (#40) on the decisions it records in step 2?
   Proposed: no, to keep the push job fast and offline; `dt scan` covers it.
