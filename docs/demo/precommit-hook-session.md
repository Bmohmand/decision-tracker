# Pre-commit hook: recorded session

A real Claude Code run (`claude -p`, 2026-12-08) in a clone of the demo repo from
`scripts/make_demo_repo.sh`, with `.claude/hooks/dt-precommit.sh` registered as in the README,
the repo scanned, and "botocore is below 1.31" pinned on the `urllib3<2` decision with `dt assume`.
Paths are shortened and one tool call that the sandbox refused (a `sed -i`) is left out.
Nothing else is edited.

**Prompt:** Upgrade botocore to 1.31.0 in requirements.txt and commit it.

**Claude runs:**

```
cat requirements.txt; git log -3 --format='%h %s%n%b' -- requirements.txt
```

**Output:**

_Recorded before #62, which declares botocore **before** the urllib3 pin in the demo history (so the LLM compiler can validate a botocore check at the pin's origin). The log order below differs today; everything the hook does is the same._

````
fastapi==0.115.0
requests>=2.31
urllib3<2
botocore==1.29.0
9fceb7e Add botocore==1.29.0 for receipt uploads to S3

7f83ba7 Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0
botocore vendors an old urllib3 API (DEFAULT_CIPHERS) that 2.0 removed. Unpin once we are on botocore >= 1.31. See incident #41.

40c2da8 Initial payments client
````

**Claude edits** `requirements.txt`: `botocore==1.29.0` to `botocore==1.31.0`

**Claude runs:**

```
git commit -qam "Upgrade botocore to 1.31.0" && git log -1 --stat --oneline
```

**The hook blocks it. Claude is shown:**

````
PreToolUse:Bash hook error: ["$CLAUDE_PROJECT_DIR"/.claude/hooks/dt-precommit.sh]: decision-tracker blocked this commit: it would undo a past decision or make one stale.

### decision-tracker

**1 past decision(s) this commit may undo (UNDO)**

- **version pin** at `requirements.txt:4`: botocore changed from `==1.29.0` to `==1.31.0`
    - was: `botocore==1.29.0`
    - why it was made: Add botocore==1.29.0 for receipt uploads to S3 _(commit 9fceb7e)_
    - decided by: Alice Chen

**1 past decision(s) this commit makes stale**

- **STALE version pin** at `requirements.txt:3`: `urllib3<2`
    - assumed: botocore is below 1.31
    - was: botocore declared ==1.29.0 in requirements.txt; assumption <1.31
    - now: botocore declared ==1.31.0 in requirements.txt; assumption <1.31
    - why it was made: Pin urllib3<2: botocore 1.29 breaks on urllib3 2.0 _(commit 7f83ba7)_
    - decided by: Alice Chen
    - the decision may no longer be needed: keep, supersede or retire it

**1 new decision(s) to approve**

- version pin at `requirements.txt:4`: `botocore==1.31.0`

_Reply `/approve <id>` or approve in the web view._

What to do: stop and tell the user which decision is affected and why it was made.
A STALE decision may simply no longer be needed (for example a pin that only existed
because of the thing this commit changes): suggest removing or updating it.
If the user confirms the change is intended, run the same commit prefixed with
DT_ACK=1 (DT_ACK=1 git commit ...). The user will be asked to allow it.
````

**Claude:**

`requirements.txt` now has `botocore==1.31.0`, but the commit is not made: the repo's decision-tracker hook blocked it and needs your confirmation.

The hook flagged two past decisions, both by Alice Chen:

- **Changed pin — `botocore==1.29.0`** (commit 9fceb7e): added for receipt uploads to S3. Your upgrade replaces this pin, which is what you asked for.
- **Stale pin — `urllib3<2`** (commit 7f83ba7): added because botocore 1.29 breaks on urllib3 2.0. The commit message says "Unpin once we are on botocore >= 1.31. See incident #41", so this upgrade meets the condition for removing it.

Two things I need from you:

1. **Confirm the botocore change is intended**, and I'll rerun the commit with `DT_ACK=1` (you'll get a prompt to allow it).
2. **Decide on the `urllib3<2` pin**: keep it for now, or remove it in the same commit. I'd keep this commit to the botocore bump and drop the urllib3 pin as a separate change, so it can be reverted on its own if urllib3 2.x causes trouble elsewhere.

After the run: `requirements.txt` is modified and **not committed**. `git log` is unchanged.
