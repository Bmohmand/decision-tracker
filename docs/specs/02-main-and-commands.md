# Spec 02: push to main, stale-on-main issues, PR comment commands (#36)

Status: **proposed, revision 2** (after Noah's review on #63), for review before code. Builds on
spec 01 ("On a push to main") and the GitHub Action (#34, merged as #60).

## Why
Today only PRs are checked. A STALE flag on an open PR says "if this merges, decision X may no
longer be needed". After the merge nothing happens: the decision never becomes `stale`, the
dashboard's "Stale on main" group is always empty, and pending assumptions that a human approved
are never promoted. Approving also needs the dashboard; nobody can do it from the PR where the
comment is.

## 1. Push to main

Same composite action, now also on `push` to the default branch. Runs one at a time and never
cancels a queued run (`concurrency: decision-tracker-main`, `cancel-in-progress: false`), so two
quick merges can't drop a sync. Steps, in order:

0. **Range.** `from` is the last commit this job synced (event `main.synced`, written in step
   7), not `github.event.before`: a push run that was skipped (schema behind), failed or got
   cancelled would otherwise lose its flip for good, and `before` is unrelated after a force
   push. First run: `github.event.before`, or the first commit if that is all zeros. `to` is
   `github.sha`. If `from` isn't an ancestor of `to` (history rewritten), compare against the
   last saved evaluation of each assumption instead of `from`.
1. **Schema check** (`dt db-status`), as for PRs: behind means skip with a warning, and the next
   run picks up from the last synced commit.
2. **Record what the push added.** Decisions in the changed files that aren't stored yet are
   detected at `to` and saved as `pending` (the changed paths only, not a full rescan).
   Without this, decisions merged after the first scan never exist.
   - **An anchor the push removed or changed** (a merged UNDO). The old decision is marked
     `superseded` by the new decision on the same path and package/name if step 2 recorded one,
     otherwise `retired`. The event carries the push's sender login (from the event, hard
     rule 2) and the merged PR number. Merging the PR is the human's answer, so the next PR
     touching that file doesn't raise the same UNDO again. (Open question 3.)
3. **Promote.** A pending assumption becomes `approved` (event `assumption.promoted`) when a
   human approved it (`approved_by` set) **and** its check is true at `to` **and** it belongs
   here: `branch` is empty (LLM proposals from a scan of main) or is the head branch of a PR
   this push merged (`GET /repos/{o}/{r}/commits/{sha}/pulls`). An approved proposal from a
   branch that never merged stays pending. Prose-only assumptions are promoted on approval
   alone, under the same branch rule: they have no check and never flag.
4. **Funnel.** For approved assumptions whose `reads` meet the changed paths in `from..to`:
   evaluate at `to` and save it (upsert on (assumption, commit), qa-log row 8). Compare with
   the assumption's evaluation at `from` (computed now if not saved), or with its last saved
   evaluation when `from` isn't usable. **true → false** makes the decision `stale` (event
   `decision.stale` with the assumption, the commit, before/after details). Unknown on either
   side, or already false: nothing.
5. **Close the merged PRs' flags.** Open flags of the PRs this push merged are marked
   `resolved` (no `resolved_by`: the merge closed them, event `pr.merged`). Otherwise the
   dashboard shows "STALE in PR #N" next to "stale on main" for the same decision.
6. **Issue.** For each decision that became stale: open one GitHub issue labelled
   `decision:stale`, unless one is already open for that decision (found by a
   `<!-- decision-tracker:stale <decision id> -->` marker in the body, by the bot). The body has
   the decision, file and line, why it was made, the broken assumption with before/after, the
   commit, the three answers as commands, and one line saying that an answer given in the
   dashboard closes the issue on the next push to main. Creating the label is idempotent.
7. **Sync marker.** Event `main.synced` with `to`. Also: issues whose decision is no longer
   `stale` (answered in the dashboard) get a comment saying who answered and how, and are closed.

Permissions for the push job: `contents: read`, `issues: write`, `pull-requests: read`.

What a push does **not** do: re-scan the whole repo, touch decisions outside the changed paths,
run the LLM compiler (no API key in this job; `dt scan` covers it), or create PR comments.

## 2. PR comment commands

On `issue_comment` (created), for comments on a PR or on a `decision:stale` issue whose first
line starts with `/`:

| Command | Effect | API equivalent |
|---|---|---|
| `/approve <decision id>` | approve a pending decision | `POST /decisions/{id}/approve` |
| `/approve-assumption <n>` | a human approves a pending assumption (it still waits for main, step 3) | `POST /assumptions/{n}/approve` |
| `/still-valid <decision id>` | keep it (see below) | `resolve still_valid` |
| `/retire <decision id>` | answer a stale decision: remove it | `resolve retire` |
| `/supersede <decision id> <by id>` | replaced by another decision | `resolve supersede` |
| `/assume <decision id> "<statement>" [--check <type>:<params>]` | pin an assumption, human path: approved, must be true at the PR's merge commit (or `main` on an issue) | `dt assume` |

**`/still-valid`, exactly:**
- Decision only flagged STALE by an open PR: closes that PR's STALE flags, decision stays as it
  is on main (the dashboard's rule, #57).
- Decision `stale` on main: status back to `approved`, and the assumption that went false is
  set `rejected` (event `assumption.retired_by_answer`) so it doesn't keep the decision stale.
  This is spec 01's "update the assumption": the person can pin the corrected one with
  `/assume` in the same thread.

### Security: the comment job never runs PR code
An `issue_comment` run uses the workflow from the default branch and **does** get the repo's
secrets and a write token, also for a comment on a fork's PR. So:
- The job checks out the **default branch** and installs the tool from there. For a PR it only
  fetches `refs/pull/N/merge` as data (`git fetch origin refs/pull/N/merge`), read with
  `git show` / `GitTree`. It never checks out, installs or imports code from the PR.
- Commands therefore also work on fork PRs, on purpose: a collaborator's `/approve` on a fork's
  PR reaches the store, and nothing from the fork runs.
- The login is `github.event.comment.user.login`, never text in the comment (hard rule 2). A
  command can't name someone else.
- Only `author_association` OWNER, MEMBER or COLLABORATOR. Anyone can comment on a public repo's
  PR, and a stranger's `/retire` must do nothing. Others get no reaction and no reply.
- Parsing: one command per comment, first line only, `shlex` rules, nothing passed through a
  shell, every value through `env:`. Ids are the 12-hex decision id or the assumption number.

### Other rules
- **Spec 01's rule on stale:** `/retire` and `/supersede` only work on a decision whose status is
  `stale`. On a PR where the STALE is still only a flag, the reply says to answer after the merge
  or with `/still-valid` (same rule as the dashboard, #57).
- **Feedback:** 👍 reaction on success. On failure: 😕 plus a one-line reply saying why
  (unknown id, not stale, check false at the merge commit). After a successful command on a PR,
  the PR's decision-tracker comment is re-rendered.
- Permissions for the comment job: `contents: read`, `pull-requests: write`, `issues: write`.

The PR comment also gets what spec 01 already asked for and the alpha never showed: **pending
assumptions to approve** on this PR's decisions, each with its `/approve-assumption <n>` line.

## 3. What changes where

| Piece | Change |
|---|---|
| `action.yml` | a `mode` from the event: `pull_request` (today), `push` (section 1), `issue_comment` (section 2, installing from the default branch only) |
| CLI | `dt main-sync --to <sha> [--merged-pr N ...]` (steps 0–5 and 7, JSON out for step 6); `dt command --login <l> --association <a> --text <first line> [--pr N --merge-ref <sha>]` |
| `store.py` | `promote_assumption`, `mark_stale`, `retire_assumption`, `close_pr_flags` (each event first), evaluation upsert, last synced commit |
| `pipeline.py` | the comment's "assumptions to approve" section; record-the-push and anchor-removed logic |
| workflow | `.github/workflows/decision-tracker.yml` gains `push: branches: [main]` (own concurrency group, no cancel) and `issue_comment: types: [created]` |

Tests (scripted demo repo):
- merging `deps/bump-botocore` into main opens exactly one issue (the #36 done-when), closes PR
  #2's flags, and a second sync doesn't open another;
- a skipped push run is caught up by the next one (the flip isn't lost);
- an approved pending assumption from an unmerged branch is not promoted; from the merged one it is;
- `/approve` by a collaborator is an event with that login; by an outsider, nothing;
- **the comment job never runs PR code:** a PR whose `action.yml`/`src` is replaced by a payload
  that writes a marker file; running a command on it leaves no marker.

Evaluations are saved without an event of their own (an exception to hard rule 3): they are
derived data, recomputable from git at any time, and the sync's own events (`main.synced`,
`decision.stale`, `assumption.promoted`) record why they were computed.

No new table or column: `decision.stale`, `main.synced` and the issue link live in the event
log, which the dashboard already reads for a decision's history. Exposing the stale cause on the
API (`stale_commit`, `stale_issue_url`) is the item left to #36 in decision 0007; it is a
separate, additive API change with its own PR.

## 4. Cut line (from #36)
If time runs short: section 1 stays (the stale issue is the demo). Comment commands go in this
order: `/approve`, `/retire`, `/still-valid`, then the rest.

## Open questions (with the reviewer's recommendation)
1. Promote prose-only assumptions on approval alone? **Proposed: yes** (they never flag, and
   otherwise they sit under "to approve" forever).
2. Run the LLM compiler on a push to main? **Proposed: no** (no key in the push job, stays
   deterministic; `dt scan` covers it).
3. A merged UNDO marks the old decision superseded/retired automatically (step 2), with the
   merger's login. **Proposed: yes**, since the merge is the human answer. The alternative is to
   leave it and accept the repeated UNDO.
