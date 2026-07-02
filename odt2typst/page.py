"""Translates ODF page geometry and headers/footers into a Typst `#set page`.

ODF documents can define multiple master pages (e.g. a distinct "First Page"
master with no header, falling back to "Standard" afterwards). Typst's page
model doesn't have a direct "first page is special" switch outside of
`context`-based header/footer functions, so for v1 we take the most common
master page in the document (usually "Standard") as *the* page setup and
leave a comment noting that alternate first-page layouts were simplified.
"""
from __future__ import annotations

from collections import Counter

from lxml import etree

from .converter import BodyConverter
from .ns import q


def _pick_dominant_master_page(content_root: etree._Element, style_resolver) -> str | None:
    counts: Counter = Counter()
    for p in content_root.iter(q("text", "p")):
        style_name = p.get(q("text", "style-name"))
        resolved = style_resolver.resolve(style_name)
        if resolved.master_page:
            counts[resolved.master_page] += 1
    if counts:
        return counts.most_common(1)[0][0]
    if "Standard" in style_resolver.master_pages:
        return "Standard"
    return next(iter(style_resolver.master_pages), None)


def build_page_setup(content_root: etree._Element, converter: BodyConverter) -> tuple[str, list[str]]:
    """Returns (typst_code, warnings)."""
    resolver = converter.styles
    warnings: list[str] = []
    master_name = _pick_dominant_master_page(content_root, resolver)
    if not master_name or master_name not in resolver.master_pages:
        return "", warnings

    master = resolver.master_pages[master_name]
    layout = master.get("layout") or {}
    args: list[str] = []

    if layout.get("width") and layout.get("height"):
        args.append(f'width: {layout["width"]}')
        args.append(f'height: {layout["height"]}')
    margin = layout.get("margin") or {}
    if any(margin.values()):
        margin_parts = [f'{side}: {val}' for side, val in margin.items() if val]
        args.append("margin: (" + ", ".join(margin_parts) + ")")

    header_el = master.get("header")
    if header_el is not None:
        header_code = converter.convert_body(header_el)
        if header_code.strip():
            args.append(f"header: [{header_code}]")
            if header_el.find(q("table", "table")) is not None:
                warnings.append(
                    "The header includes a table; in Typst the header occupies a "
                    "fixed height (the top margin), so if the content doesn't fit "
                    "it may get cut off — you may need to increase the margin."
                )

    footer_el = master.get("footer")
    if footer_el is not None:
        footer_code = converter.convert_body(footer_el)
        if footer_code.strip():
            args.append(f"footer: [{footer_code}]")
            if footer_el.find(q("table", "table")) is not None:
                warnings.append(
                    "The footer includes a table; in Typst the footer occupies a "
                    "fixed height (the bottom margin), so if the content doesn't fit "
                    "it may get cut off — you may need to increase the margin."
                )

    if len(resolver.master_pages) > 1:
        warnings.append(
            f"The document defines {len(resolver.master_pages)} master pages "
            f"(e.g. a distinct first page); '{master_name}' was used for the "
            "whole document."
        )

    if not args:
        return "", warnings
    return "#set page(\n  " + ",\n  ".join(args) + "\n)", warnings
