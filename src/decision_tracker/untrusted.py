"""Untrusted text on its way into an LLM prompt (commit messages, code, PR and issue threads).

The text goes inside a data block whose tag is random per call, so nothing written before the
call can name it. `sealed` also removes the tag from the text and defuses anything shaped like
a data tag, so a forged closing tag can't end the block early. Plain code: no LLM call here.
"""

from __future__ import annotations

import re
import secrets

_TAG_OPEN = re.compile(r"<(?=\s*/?\s*data-)", re.I)


def data_tag() -> str:
    """A fresh tag name for one prompt's data block."""
    return f"data-{secrets.token_hex(6)}"


def sealed(text: str, tag: str) -> str:
    """`text` with no occurrence of `tag` and no `<data-...>` or `</data-...>` left as a tag."""
    while tag in text:
        text = text.replace(tag, "")
    return _TAG_OPEN.sub("&lt;", text)
