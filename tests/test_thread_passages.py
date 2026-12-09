"""Which PR and issue passages may count as a reason (spec 04, tightened after the benchmark's
first sample check, docs/bench/results.md). The cases are the failure classes that check found,
and the passages it judged good, with names changed."""

from __future__ import annotations

import pytest

from decision_tracker import reasons

PIP_LOG = """Collecting acme==0.9.0
  Using cached acme-0.9.0-py3-none-any.whl (16 kB)
Collecting widget>=7.0
  Using cached widget-8.1.3-py3-none-any.whl (96 kB)
Successfully installed acme-0.9.0 widget-8.1.3"""
DIFF = """@@ -1,3 +1,3 @@
-widget==1.0
+widget==2.0 because the old one fails
 acme==0.9.0"""

NOT_A_REASON = [
    # pasted output and code
    ("widget==8.*", PIP_LOG),
    ("widget==2.0", DIFF),
    ("widget==2.9.0", "```suggestion\nwidget==2.9.0\n```"),
    ("widget==0.25.1", "```Python\nimport widget  # fails because of the pin\nimport re\n```"),
    ("widget==0.25.1", "~~~\nwidget breaks because it requires acme, pinned to 1\n~~~"),
    ("widget==0.961", "> error: widget fails because the type is incompatible  [misc]"),
    # lists of names or pins, with no sentence
    ("widget >=5.3.1,<7.0.0", "* acme\n* widget\n* gadget\n* python\n* sprocket"),
    ('"widget >=2.11.2,<4.0.0",', '* "widget >=2.11.2,<4.0.0"\n* "acme >=1.1.0,<3.0.0"'),
    ("widget>=3.0.0,<4.0.0", "`acme >=5.8.0` (in `all`)\n`widget>=3.0.0,<4.0.0` (only in tests)"),
    ("widget==1.0", "| package | version |\n|---|---|\n| widget | 1.0 |"),
    # a word that happens to be on the line
    ("build==0.8.0", "Running setup.py is deprecated since build backends took over."),
    ("coverage[toml] >=7.13,<8.0", "It runs faster because it doesn't store coverage data."),
    ("pre-commit >=2.17.0,<4.0.0", "Docs preview for commit 91bae19 is up since CI was fixed."),
    ("acme-graphql >=0.200.0", "The graphql directory broke discovery until I renamed it."),
    ("mkdocs-widget >=7.1.9,<8.0.0", "Upgrade `acme-cli` to >=0.12 to fix conflicts with MkDocs."),
    ("widget==1.2.3", "Bump widget-extras to 8.0.2 because the old theme is broken there."),
    ("commitlint==1.0", "I committed this because recommitting fails on the hook otherwise."),
    # only a link names it
    (
        "widget==9.0.15",
        "I fixed CI but did not check the site: https://example.com/acme/widget/up.md",
    ),
    # titles, one-liners and questions
    ("widget >=0.9.11,<=0.10.1", "Widget up version"),
    ("widget ==0.15.0", "see also https://example.com/acme/widget/pull/1157"),
    ("widget==0.17.6", "I guess we can accept this… ? Widget is used as a testing server here."),
    ("widget==0.961", "Anyone want to look at resolving the `widget` failure after this?..."),
    ("widget==1.0", "Does widget 2 break the upload client because of the new API?"),
    ("widget==1.0", "widget 2 breaks it"),
    # the name and the cause are in different sentences
    ("widget<2", "I love `widget`… CI failed because my battery died on the train."),
    ("widget<2", "This touches widget.\n\nSeparately, the build broke since the runner moved."),
    ("widget<2", "- widget\n- gadget fails on the new runner because of its C extension"),
    # a fix that is about text, not about the thing on the line
    ("requests>=2.31", "This PR fixes a typo in the `requests` docs"),
    ("widget==1.0", "Fixed the wording of the widget section in the README file."),
]

SAYS_WHY = [
    (
        '"widget >=0.14.14,<0.16.0",',
        "Widget 0.16.0 starts linting code inside markdown files.\n"
        "Waiting for Sam to decide what to do with it. Pinned it to `<0.16.0` until then",
    ),
    (
        '"types-widget ==3.6.0",',
        "1. Update `acme` dependency to 0.901 from 0.812\n"
        "2. Addition of 'types' dependencies due to update to Typeshed (http://example.com/post)\n"
        "3. Removal of acme.ini and inclusion of it inside of pyproject.toml.",
    ),
    (
        '"types-gadget ==0.1.1",',
        "2. Addition of 'types' dependencies due to the update to Typeshed last month",
    ),
    (
        "Widget>1.0,<2.0",
        "Fix for the build issue in #68. The release of `gadget==2.1` broke older versions of "
        "Acme (specifically <3.0). We're still stuck on Widget<2.0 because our test suite broke "
        "when it was released and never got fixed.",
    ),
    (
        "gadget<2.1",
        "Fix for the build issue in #68. The release of `gadget==2.1` broke older versions of "
        "Acme (specifically <3.0).",
    ),
    ("widget==0.38.0", "Fixes the Python 3.14 stalling issue from #32 by upgrading Widget."),
    # names that are everyday words count where they are written as code
    ("build==0.8.0", "`build` 0.9 fails on our sdist, so it stays here until that is fixed."),
    ("coverage[toml] >=7.13,<8.0", "Capped because coverage>=8 requires a config we do not have."),
    ("pre-commit >=2.17.0,<4.0.0", "Capped below 4 because pre-commit 4 breaks our old hooks."),
    ("pre_commit.thing >=2", "Capped below 4 because pre-commit-thing 4 breaks our old hooks."),
]


@pytest.mark.parametrize(("snippet", "text"), NOT_A_REASON)
def test_passages_that_name_the_line_without_saying_why(snippet: str, text: str) -> None:
    assert not reasons._thread_says_why(snippet, text)


@pytest.mark.parametrize(("snippet", "text"), SAYS_WHY)
def test_passages_that_say_why_still_count(snippet: str, text: str) -> None:
    assert reasons._thread_says_why(snippet, text)


def test_a_fix_about_docs_still_counts_with_another_cue() -> None:
    text = "Fixes the docs build, which broke because widget 2 dropped the old theme."
    assert reasons._thread_says_why("widget<2", text)


def test_the_stored_reason_holds_the_clause_that_says_why() -> None:
    why = "It stays below 2 because widget 2 breaks the upload client we use."
    text = "`widget` is nice. " + "filler words " * 200 + "end. " + why + " trailing" * 300
    assert reasons._why_clause("widget<2", text) == why
    assert why not in reasons._window("widget<2", text)  # centred on the first mention
    stored = reasons._thread_window("widget<2", text)
    assert why in stored and len(stored) <= reasons.REASON_CHARS
    # the clause is found again when a link was cut out of the middle of it
    linked = "x " * 900 + "widget 2 breaks https://example.com/a the upload client we use."
    assert "widget 2 breaks" in reasons._thread_window("widget<2", linked)
    # a run-on passage with no sentence ends: still around the cue, not the passage's start
    run_on = "widget and " + "filler " * 400 + "it breaks the upload client" + " more" * 300
    assert "it breaks the upload client" in reasons._thread_window("widget<2", run_on)
    assert reasons._thread_window("widget<2", why) == why


def test_the_thread_rule_only_takes_passages_away() -> None:
    # never looser than the rule it adds to, and the commit path's rule is not the thread's
    for snippet, text in [*NOT_A_REASON, *SAYS_WHY]:
        assert reasons._says_why(snippet, text) or not reasons._thread_says_why(snippet, text)
    assert reasons._mentions_snippet("pre-commit >=2.17.0", "Docs preview for commit 91bae19")
    assert reasons._says_why("widget==1.0", "widget 2 breaks it")


def test_pasted_material_is_taken_out_before_the_passage_is_read() -> None:
    text = f"The pin stays.\n\n```\nwidget fails because of acme\n```\n{PIP_LOG}\n{DIFF}"
    assert reasons._prose(text).split() == ["The", "pin", "stays.", "acme==0.9.0"]
    mixed = f"widget stays below 2 because the upload client breaks on it.\n```\n{PIP_LOG}\n```"
    assert reasons._thread_says_why("widget<2", mixed)
    assert list(reasons._clauses("One. Two three?\n- item a. item b\nlast\nline")) == [
        "One.",
        "Two three?",
        "item a.",
        "item b",
        "last line",
    ]
