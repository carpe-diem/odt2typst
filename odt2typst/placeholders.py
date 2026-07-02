"""Fallback placeholder detection for literal `[Field Name]`-style text.

Real ODF form templates usually wrap fill-in values in an actual field
element (`text:user-defined`, `text:placeholder`, etc.), which `variables.py`
handles directly. But some documents — or some specific fields within an
otherwise well-formed document — just have the placeholder *typed as plain
text*, with no field wrapping it at all (e.g. "[Coverage Form[].Name]").

If we don't do anything special, that text goes through unchanged (escaped
brackets), and the compiled PDF shows the literal placeholder forever
instead of something the user can fill in from Typst. This module gives
that literal text the same treatment as a real field: turn each unique
bracketed run into a Typst variable.

The regex allows *one level* of nested empty brackets (`[...[]...]`) since
that's a common pattern for array/list placeholders like
"[Coverage Form[].Name]" coming out of merge-field tooling.
"""
from __future__ import annotations

import re

PLACEHOLDER_RE = re.compile(r"\[(?:[^\[\]]|\[\])+\]")


def find_placeholders(text: str):
    """Yield (is_placeholder, chunk) pairs covering the whole input string.

    For non-placeholder chunks, `chunk` is the literal text.
    For placeholder chunks, `chunk` is the inner text *without* the
    surrounding brackets (e.g. "Policy Number" for "[Policy Number]").
    """
    pos = 0
    for m in PLACEHOLDER_RE.finditer(text):
        if m.start() > pos:
            yield False, text[pos:m.start()]
        yield True, m.group(0)[1:-1]
        pos = m.end()
    if pos < len(text):
        yield False, text[pos:]
