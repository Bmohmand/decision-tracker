# Appendix: the sample checks of PR-sourced reasons (2026-12-09)

Belongs to "Reasons from PR threads" in [results.md](results.md). **Checked by Claude, not yet
by a person.** Issue #91 asks for a human hand check, and that is still open: these verdicts are
an AI reviewer's reading, written down row by row so a person can redo them.

## Run 1 (before tightening)

- **Pool:** every pin whose reason came from a PR, a PR review or an issue in the three
  `--github` runs: 42 pins (httpx 15, requests 3, fastapi 24). No reason came from an issue.
- **Draw:** `PYTHONPATH=src python scripts/bench/replay.py --sample 30 --seed 91 --sample-from httpx.json
  requests.json fastapi.json`. Seed 91, without replacement. 30 of 42 is most of the pool.
- **Question:** does the text actually say why this line exists? *yes* / *partly* / *no*.
  When unsure the stricter answer was chosen.
- **Unit:** a pin, not a passage. One passage can be the reason of several pins (rows 9 and 29,
  15 and 16, the four rows from fastapi PR #4803: 10, 11, 13, 24), and each row is judged for its own pin.
- The text column is the first line of the stored reason, cut to 110 characters (`…` marks
  more). The full text is in the run's JSON (`thread_reason_list`) or on the PR itself.

**Result: 6 yes, 4 partly, 20 no (67% no).** A second Claude reviewer read the same rows and
would label rows 4 and 23 "no", not "partly" (22 of 30 "no" on that reading). The labels below
are the first reading; the conclusion is the same either way.

| # | Repo | Commit | Pin | Source | Reason text (start) | Verdict | Why |
|---|---|---|---|---|---|---|---|
| 1 | httpx | `45b7cfaa` | `"click==8.*",` | PR #2334 | ched trio_typing-0.7.0-py3-none-any.whl (40 kB)… | **no** | A pasted pip install log; it names click and says nothing about the pin. |
| 2 | fastapi | `ad263df5` | `"ruff >=0.14.14,<0.16.0",` | PR #16285 review | Ruff 0.16.0 starts linting code inside markdown files.… | **yes** | Says ruff 0.16.0 starts linting markdown and the cap holds until that is decided. |
| 3 | httpx | `b351a44f` | `twine==5.1.1` | PR #3246 | Update 'twine' to resolve build failures. | **partly** | Gives a cause (build failures) but not what failed or why this version. |
| 4 | httpx | `b07fe7b0` | `uvicorn==0.17.6` | PR #2163 | I guess we can accept this… ? Uvicorn is used as a testing server here. | **partly** | Says what uvicorn is for here (test server), not why this version. |
| 5 | fastapi | `3611c3fc` | `sqlmodel==0.0.27` | PR #14165 | - [x] A non-rc runner becomes available… | **partly** | A merge checklist; one item says a sqlmodel release fixes Python 3.14 mypy errors, the rest is unrelated. |
| 6 | fastapi | `46cf92c5` | `"jinja2 >=2.11.2,<4.0.0",` | PR #4016 | * "jinja2 >=2.11.2,<4.0.0"… | **no** | A list of pins copied from the diff; no why. |
| 7 | fastapi | `46cf92c5` | `"itsdangerous >=1.1.0,<3.0.0",` | PR #4016 | * "jinja2 >=2.11.2,<4.0.0"… | **no** | The same list of pins; no why. |
| 8 | fastapi | `97d8d401` | `"mkdocs-material >=7.1.9,<8.0.0",` | PR #3429 | ⬆ Upgrade docs development dependency on 'typer-cli' to >=0.0.12 to fix conflicts with MkDocs. | **no** | The PR title, about typer-cli; it matched on the word MkDocs. |
| 9 | fastapi | `8c102814` | `"types-orjson ==3.6.0",` | PR #3350 | 1. Update 'mypy' dependency to 0.901 from 0.812… | **yes** | Says the types-* packages were added because mypy moved to modular typeshed. |
| 10 | fastapi | `02fae6a3` | `"types-orjson ==3.6.2",` | PR #4803 | * requests… | **no** | A bare list of package names. |
| 11 | fastapi | `02fae6a3` | `"pyyaml >=5.3.1,<7.0.0",` | PR #4803 | * requests… | **no** | A bare list of package names. |
| 12 | httpx | `45b7cfaa` | `build==0.8.0` | PR #2334 | Hello there! The Python packaging ecosystem has standardized on the interface for build backends ([PEP 517](ht… | **no** | Boilerplate about PEP 517; it matched on the word 'build' and is not about the build package's pin. |
| 13 | fastapi | `02fae6a3` | `"uvicorn[standard] >=0.12.0,<0.18.0",` | PR #4803 | * requests… | **no** | A bare list of package names. |
| 14 | fastapi | `3b8b310e` | `"flask>=3.0.0,<4.0.0",` | PR #14846 | 'ujson >=5.8.0' (in 'fastapi[all]')… | **no** | A list of new minimum versions; 'only in tests' is where, not why. |
| 15 | requests | `3eed0512` | `Flask>1.0,<2.0` | PR #6069 | Fix for build issue in #6068. The release of 'markupsafe==2.1' broke older versions of Jinja2 (specifically <3… | **yes** | Says Flask stays below 2.0 because the test suite broke on 2.0 and was never fixed. |
| 16 | requests | `3eed0512` | `markupsafe<2.1` | PR #6069 | Fix for build issue in #6068. The release of 'markupsafe==2.1' broke older versions of Jinja2 (specifically <3… | **yes** | Says markupsafe 2.1 broke Jinja2 below 3.0, hence the cap. |
| 17 | fastapi | `5c9c088a` | `"starlette >=0.9.11,<=0.10.1",` | PR #17 | Starlette up version | **no** | The PR title, 'Starlette up version'. |
| 18 | fastapi | `5aacc7b6` | `"coverage[toml] >=7.13,<8.0",` | PR #14992 | **Note:** I added 'test-cov.sh' script and moved '--cov --cov-context=test' to it. This way when we run just '… | **no** | About a new test-cov.sh script; it matched on the word 'coverage'. |
| 19 | fastapi | `3063ada7` | `strawberry-graphql >=0.200.0,< 1.0.0` | PR #14569 | I renamed 'dataclasses' and 'graphql' directories inside 'docs_src' to 'dataclasses_' and 'graphql_' (added un… | **no** | About renaming docs_src directories; it matched on the word 'graphql'. |
| 20 | httpx | `ead8010a` | `mkdocs-material==9.0.15` | PR #2610 | While I fixed CI, I did not check if the site is correct. Since this is a major version change, someone more f… | **no** | Says the bump is a major version nobody checked; no reason for the version. |
| 21 | httpx | `344e01e9` | `mypy==0.961` | PR #2269 | Anyone want to take a look at resolving the following 'mypy' failure after this upgrade?...… | **no** | Reports a mypy error after the upgrade; a consequence, not a reason. |
| 22 | fastapi | `0cd844d3` | `mkdocstrings[python]==0.25.1` | PR #11953 | '''Python… | **no** | The first lines of a pasted Python script. |
| 23 | httpx | `f11eff45` | `"httpcore>=0.15.0,<0.17.0",` | PR #2442 | * Support for Python 3.11. (#2420)… | **partly** | Pasted release notes; the last bullet (connection upgrades in httpcore) hints at why the range moved. |
| 24 | fastapi | `02fae6a3` | `"types-ujson ==4.2.1",` | PR #4803 | * requests… | **no** | A bare list of package names. |
| 25 | httpx | `7cff5f79` | `uvicorn==0.38.0` | PR #3836 | Fixes the Python 3.14 stalling issue from #3832 by upgrading Uvicorn. | **yes** | Says the upgrade fixes the Python 3.14 stalling issue. |
| 26 | fastapi | `11d0a08a` | `"starlette ==0.15.0",` | PR #3372 | see also https://github.com/encode/starlette/pull/1157 | **no** | Only a link to another PR. |
| 27 | fastapi | `46cf92c5` | `"flask >=1.1.2,<3.0.0",` | PR #4016 | * "flask >=1.1.2,<3.0.0" | **no** | The pin itself, copied from the diff. |
| 28 | fastapi | `2a446f71` | `PyJWT==2.9.0` | PR #13960 review | '''suggestion… | **no** | A review suggestion block that contains only the pin. |
| 29 | fastapi | `8c102814` | `"types-ujson ==0.1.1",` | PR #3350 | 1. Update 'mypy' dependency to 0.901 from 0.812… | **yes** | Same passage as row 9: the types-* packages exist because of modular typeshed. |
| 30 | fastapi | `60343161` | `pre-commit >=2.17.0,<4.0.0` | PR #9251 | 📝 Docs preview for commit 91bae191f37e6f981d1dd6a970f0d2df0da10d85 at: https://649482840559fb515507e8d9--fasta… | **no** | An automated docs-preview comment; it matched on the word 'commit' in pre-commit. |

## Run 2 (after tightening)

The same repos and commits, after the stricter passage rules (`_thread_says_why`). Those rules
were written after reading run 1's rows above, so this is an in-sample check: it shows the
rules remove what they were written to remove, not that they work on other repos.

- **Pool:** 11 pins (httpx 4, requests 2, fastapi 5); two reasons now come from an issue.
- **Draw:** `--sample 30 --seed 912` on run 2's JSON. The pool is smaller than 30, so the
  sample is all 11, in the order the seed gives.
- **Not a fresh read for most rows:** 7 of the 11 carry the same text as a row of run 1, which
  the same reviewer had already judged (noted per row). Only 4 texts are new: 2 yes, 1 partly,
  1 no.

**Result: 8 yes, 2 partly, 1 no (9% no).** Checked by Claude, not yet by a person.

| # | Repo | Commit | Pin | Source | Reason text (start) | Verdict | Why |
|---|---|---|---|---|---|---|---|
| 1 | fastapi | `ad263df5` | `"ruff >=0.14.14,<0.16.0",` | PR #16285 review | Ruff 0.16.0 starts linting code inside markdown files.… | **yes** | Seen in run 1 (row 2). Says ruff 0.16.0 starts linting markdown and the cap holds until that is decided. |
| 2 | fastapi | `11d0a08a` | `"starlette ==0.15.0",` | PR #3372 | Thanks for all the work @graingert! :clap: :cake:… | **yes** | New text. Says Starlette is pinned to the lowest version that supports AnyIO, so others can migrate step by step. |
| 3 | httpx | `f11eff45` | `"httpcore>=0.15.0,<0.17.0",` | issue #2443 via PR #2442 | Now the problem is, that 'httpx' requires 'httpcore', which since version '0.16.0' allows for 'h11==0.14.0', b… | **yes** | New text, from the issue. Says the old httpcore range blocks h11 0.14, which httpcore 0.16 allows; hence the wider range. |
| 4 | fastapi | `8c102814` | `"types-orjson ==3.6.0",` | PR #3350 | 1. Update 'mypy' dependency to 0.901 from 0.812… | **yes** | Seen in run 1 (row 9). The types-* packages were added because mypy moved to modular typeshed. |
| 5 | fastapi | `5c9c088a` | `"starlette >=0.9.11,<=0.10.1",` | issue #10 via PR #17 | [starlette 0.9.11](https://pypi.org/project/starlette/0.9.11/) breaks fastapi routing… | **partly** | New text, from the issue. Says starlette 0.9.11 broke routing, which is why the PR touched the pin; it does not explain the new range or its cap. |
| 6 | httpx | `7cff5f79` | `uvicorn==0.38.0` | PR #3836 | Fixes the Python 3.14 stalling issue from #3832 by upgrading Uvicorn. | **yes** | Seen in run 1 (row 25). The upgrade fixes the Python 3.14 stalling issue. |
| 7 | requests | `3eed0512` | `Flask>1.0,<2.0` | PR #6069 | Fix for build issue in #6068. The release of 'markupsafe==2.1' broke older versions of Jinja2 (specifically <3… | **yes** | Seen in run 1 (row 15). Flask stays below 2.0 because the test suite broke on 2.0. |
| 8 | httpx | `b351a44f` | `twine==5.1.1` | PR #3246 | Update 'twine' to resolve build failures. | **partly** | Seen in run 1 (row 3). Gives a cause (build failures) but not what failed or why this version. |
| 9 | httpx | `1c33a285` | `types-chardet==4.0.4` | PR #2165 | ent-Type… | **no** | New text. A slice of documentation about character set detection that names chardet; nothing about the types-chardet pin. |
| 10 | requests | `3eed0512` | `markupsafe<2.1` | PR #6069 | Fix for build issue in #6068. The release of 'markupsafe==2.1' broke older versions of Jinja2 (specifically <3… | **yes** | Seen in run 1 (row 16). markupsafe 2.1 broke Jinja2 below 3.0, hence the cap. |
| 11 | fastapi | `8c102814` | `"types-ujson ==0.1.1",` | PR #3350 | 1. Update 'mypy' dependency to 0.901 from 0.812… | **yes** | Seen in run 1 (row 29). Same passage as row 4. |
