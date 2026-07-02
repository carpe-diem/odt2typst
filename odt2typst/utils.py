"""Small, self-contained helpers shared by the rest of the converter."""
from __future__ import annotations

import re

# Characters that are syntactically meaningful in Typst *markup* mode and
# need escaping when they appear as literal text.
_ESCAPE_MAP = {
    "\\": "\\\\",
    "*": "\\*",
    "_": "\\_",
    "#": "\\#",
    "$": "\\$",
    "`": "\\`",
    "<": "\\<",
    ">": "\\>",
    "@": "\\@",
    "[": "\\[",
    "]": "\\]",
    "~": "\\~",
}
_ESCAPE_RE = re.compile("|".join(re.escape(c) for c in _ESCAPE_MAP))


def escape_typst(text: str) -> str:
    """Escape a plain-text run so it's safe inside Typst markup mode."""
    if not text:
        return ""
    return _ESCAPE_RE.sub(lambda m: _ESCAPE_MAP[m.group(0)], text)


def typst_string(text: str) -> str:
    """Render a Python string as a Typst string literal: "like this"."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n")
    return f'"{escaped}"'


# ODF and Typst both accept plain CSS-like length units (in, cm, mm, pt) so
# most of the time we can pass a length straight through. We just normalize
# whitespace and make sure it's something Typst will accept.
_LENGTH_RE = re.compile(r"^\s*(-?[0-9.]+)\s*(in|cm|mm|pt|em)\s*$", re.IGNORECASE)


def odf_length_to_typst(value: str | None) -> str | None:
    if not value:
        return None
    m = _LENGTH_RE.match(value)
    if not m:
        return None
    num, unit = m.groups()
    return f"{num}{unit.lower()}"


def parse_length(value: str | None) -> tuple[float, str] | None:
    """Parse a Typst-ready length string like "3.25in" into (3.25, "in")."""
    if not value:
        return None
    m = _LENGTH_RE.match(value)
    if not m:
        return None
    num, unit = m.groups()
    return float(num), unit.lower()


def slugify_identifier(name: str, *, prefix_if_numeric: str = "v_") -> str:
    """Turn an arbitrary ODF variable/field name into a valid Typst identifier.

    Examples:
        "$description_of_property" -> "description_of_property"
        "@policy_number"           -> "policy_number"
        "Loss Payee Name"          -> "loss_payee_name"
        "2nd Insured"              -> "v_2nd_insured"
    """
    cleaned = name.strip().lstrip("$@")
    cleaned = re.sub(r"[^0-9a-zA-Z_]+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    cleaned = cleaned.lower()
    if not cleaned:
        cleaned = "var"
    if cleaned[0].isdigit():
        cleaned = prefix_if_numeric + cleaned
    return cleaned


def dedupe_identifier(name: str, used: set[str]) -> str:
    """Ensure `name` is unique within `used`, appending _2, _3, ... if needed."""
    if name not in used:
        used.add(name)
        return name
    i = 2
    while f"{name}_{i}" in used:
        i += 1
    unique = f"{name}_{i}"
    used.add(unique)
    return unique
