"""Variable handling.

LibreOffice/OpenOffice documents that are meant to be filled in like a form
(insurance endorsements, contracts, letters...) commonly use *user-defined
document fields*: a custom document property (declared once in meta.xml as
<meta:user-defined>) that gets inserted in the body as a
<text:user-defined text:name="...">current value</text:user-defined> field.

That's exactly the kind of "variable" this project needs to preserve: the
same field can appear several times in the body (e.g. a policy number in a
header and a footer) and it must map to a single Typst variable so editing
it once updates every occurrence.

We also recognize the other ODF field types that behave like variables:
  * text:user-field-get / text:user-field-decls   (older/alternate mechanism)
  * text:variable-set / text:variable-get          (simple content variables)

Checkboxes are a common special case: LibreOffice has no native checkbox
field, so form authors reuse a user-defined field whose value is a glyph
such as U+2610 (BALLOT BOX, "☐") or U+2611/2612 (checked). We detect that
pattern and expose it as a boolean Typst variable plus a small
`checkbox(..)` helper, instead of a raw string.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from lxml import etree

from .ns import NS, q
from .utils import dedupe_identifier, slugify_identifier

CHECKBOX_UNCHECKED = {"\u2610", "\u2b1c", "[ ]", "[]"}
CHECKBOX_CHECKED = {"\u2611", "\u2612", "\u2b1b", "[x]", "[X]"}
CHECKBOX_GLYPHS = CHECKBOX_UNCHECKED | CHECKBOX_CHECKED


class VarKind(str, Enum):
    STRING = "string"
    BOOLEAN = "boolean"


@dataclass
class Variable:
    odf_name: str            # original ODF field name, e.g. "$policy_number"
    identifier: str          # sanitized Typst identifier, e.g. "policy_number"
    kind: VarKind
    default_value: object    # str or bool
    source: str = "user-defined"  # where it came from, for diagnostics


class VariableRegistry:
    """Collects variable declarations and hands out stable Typst identifiers."""

    def __init__(self) -> None:
        self._by_odf_name: dict[str, Variable] = {}
        self._order: list[str] = []
        self._used_identifiers: set[str] = set()

    def declare(self, odf_name: str, raw_value: str, source: str = "user-defined") -> Variable:
        if odf_name in self._by_odf_name:
            return self._by_odf_name[odf_name]

        kind, default_value = self._classify(raw_value)
        identifier = dedupe_identifier(slugify_identifier(odf_name), self._used_identifiers)
        var = Variable(
            odf_name=odf_name,
            identifier=identifier,
            kind=kind,
            default_value=default_value,
            source=source,
        )
        self._by_odf_name[odf_name] = var
        self._order.append(odf_name)
        return var

    def get(self, odf_name: str) -> Variable | None:
        return self._by_odf_name.get(odf_name)

    def declare_placeholder(self, bracket_text: str) -> Variable:
        """Declare a variable for a literal `[bracket text]` placeholder
        found in plain document text (no backing ODF field). Keyed by the
        bracket text itself so repeated occurrences of the same
        placeholder resolve to one variable, same as a real field would.
        """
        key = f"[{bracket_text}]"
        return self.declare(key, key, source="literal-placeholder")

    def all(self) -> list[Variable]:
        return [self._by_odf_name[name] for name in self._order]

    @staticmethod
    def _classify(raw_value: str) -> tuple[VarKind, object]:
        stripped = (raw_value or "").strip()
        if stripped in CHECKBOX_GLYPHS:
            return VarKind.BOOLEAN, stripped in CHECKBOX_CHECKED
        return VarKind.STRING, raw_value or ""

    def apply_overrides(self, overrides: dict[str, object]) -> None:
        """Override default values, e.g. from a --data vars.json file.

        Keys may be either the original ODF name ("$policy_number") or the
        sanitized Typst identifier ("policy_number").
        """
        by_identifier = {v.identifier: v for v in self.all()}
        for key, value in overrides.items():
            var = self._by_odf_name.get(key) or by_identifier.get(key)
            if var is None:
                continue
            if var.kind is VarKind.BOOLEAN and isinstance(value, str):
                value = value.strip().lower() in {"true", "1", "yes", "x", "checked"}
            var.default_value = value


def collect_variables_from_meta(meta_root: etree._Element | None, registry: VariableRegistry) -> None:
    """Pre-declare every <meta:user-defined> found in meta.xml.

    Doing this first (before walking the body) means variable order in the
    generated Typst file follows the document's own declaration order,
    which tends to read better than "order of first use in the body".
    """
    if meta_root is None:
        return
    for el in meta_root.iter(q("meta", "user-defined")):
        name = el.get(q("meta", "name"))
        if not name:
            continue
        value = "".join(el.itertext())
        registry.declare(name, value, source="meta:user-defined")


def collect_variable_declarations_from_content(content_root: etree._Element, registry: VariableRegistry) -> None:
    """Fallback: some documents declare fields only via text:user-field-decls
    (no meta:user-defined counterpart). Pick those up too.
    """
    for decls in content_root.iter(q("text", "user-field-decls")):
        for decl in decls.findall(q("text", "user-field-decl")):
            name = decl.get(q("text", "name"))
            if not name:
                continue
            value = decl.get(q("office", "string-value")) or decl.get(q("office", "value")) or ""
            registry.declare(name, value, source="text:user-field-decl")

    for decls in content_root.iter(q("text", "variable-decls")):
        for decl in decls.findall(q("text", "variable-decl")):
            name = decl.get(q("text", "name"))
            if not name:
                continue
            registry.declare(name, "", source="text:variable-decl")
