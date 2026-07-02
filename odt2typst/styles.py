"""Style resolution.

ODF styles form an inheritance chain: a style:style may declare
style:parent-style-name, and family-specific "default styles" sit at the
root. We flatten that into a single dict of merged properties per style
name/family, which is all the converter needs to decide things like
"is this paragraph bold/centered/14pt".

We deliberately resolve into a small, converter-friendly shape (bold,
italic, underline, align, font_size, ...) rather than exposing raw ODF
property dicts everywhere else in the codebase.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from lxml import etree

from .ns import q
from .utils import odf_length_to_typst


@dataclass
class TextProps:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    small_caps: bool = False
    font_size: str | None = None   # Typst-ready length, e.g. "12pt"
    color: str | None = None       # "#rrggbb"
    font_family: str | None = None


@dataclass
class TabStop:
    position: str    # Typst-ready length, e.g. "3.25in" (absolute, from left margin)
    type: str        # "left" | "center" | "right" | "char"


@dataclass
class ParaProps:
    align: str | None = None       # "left" | "center" | "right" | "justify"
    keep_with_next: bool = False
    break_before: bool = False
    tab_stops: list[TabStop] | None = None
    default_tab_stop_distance: str | None = None


@dataclass
class ResolvedStyle:
    text: TextProps = field(default_factory=TextProps)
    para: ParaProps = field(default_factory=ParaProps)
    master_page: str | None = None


_ALIGN_MAP = {
    "start": "left",
    "left": "left",
    "end": "right",
    "right": "right",
    "center": "center",
    "justify": "justify",
}


class StyleResolver:
    def __init__(self, content_root: etree._Element, styles_root: etree._Element) -> None:
        self._raw: dict[str, etree._Element] = {}
        self._resolved_cache: dict[str, ResolvedStyle] = {}
        self.default_text = TextProps()
        self.default_para = ParaProps(align="left")
        self.page_layouts: dict[str, dict] = {}
        self.master_pages: dict[str, dict] = {}
        self._font_faces: dict[str, str] = {}

        for root in (styles_root, content_root):
            for el in root.iter(q("style", "font-face")):
                name = el.get(q("style", "name"))
                family = el.get("{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}font-family")
                if name and family:
                    self._font_faces[name] = family.strip("'\"")

        for root in (styles_root, content_root):
            for el in root.iter(q("style", "style")):
                name = el.get(q("style", "name"))
                if name:
                    self._raw[name] = el

        self._load_default_styles(styles_root)
        self._load_page_layouts(styles_root)
        self._load_master_pages(styles_root)

    # -- default styles (style:default-style, family=paragraph/text) -----
    def _load_default_styles(self, styles_root: etree._Element) -> None:
        for el in styles_root.iter(q("style", "default-style")):
            fam = el.get(q("style", "family"))
            if fam == "paragraph":
                self.default_para = self._extract_para(el, self.default_para)
                self.default_text = self._extract_text(el, self.default_text)
            elif fam == "text":
                self.default_text = self._extract_text(el, self.default_text)

    def _load_page_layouts(self, styles_root: etree._Element) -> None:
        for el in styles_root.iter(q("style", "page-layout")):
            name = el.get(q("style", "name"))
            props = el.find(q("style", "page-layout-properties"))
            if name is None or props is None:
                continue
            width = odf_length_to_typst(props.get(q("fo", "page-width")))
            height = odf_length_to_typst(props.get(q("fo", "page-height")))
            margin = {
                "top": odf_length_to_typst(props.get(q("fo", "margin-top"))),
                "bottom": odf_length_to_typst(props.get(q("fo", "margin-bottom"))),
                "left": odf_length_to_typst(props.get(q("fo", "margin-left"))),
                "right": odf_length_to_typst(props.get(q("fo", "margin-right"))),
            }
            self.page_layouts[name] = {"width": width, "height": height, "margin": margin}

    def _load_master_pages(self, styles_root: etree._Element) -> None:
        for el in styles_root.iter(q("style", "master-page")):
            name = el.get(q("style", "name"))
            if not name:
                continue
            layout_name = el.get(q("style", "page-layout-name"))
            header_el = el.find(q("style", "header"))
            footer_el = el.find(q("style", "footer"))
            self.master_pages[name] = {
                "layout": self.page_layouts.get(layout_name, {}),
                "header": header_el,
                "footer": footer_el,
            }

    # -- per-node property extraction -------------------------------------
    def _extract_text(self, style_el: etree._Element, base: TextProps) -> TextProps:
        tp = style_el.find(q("style", "text-properties"))
        if tp is None:
            return base
        out = TextProps(**vars(base))
        weight = tp.get(q("fo", "font-weight"))
        if weight:
            out.bold = weight not in ("normal", None)
        style_attr = tp.get(q("fo", "font-style"))
        if style_attr:
            out.italic = style_attr not in ("normal", None)
        underline = tp.get(q("style", "text-underline-style"))
        if underline:
            out.underline = underline not in ("none", None)
        strike = tp.get(q("style", "text-line-through-style"))
        if strike:
            out.strike = strike not in ("none", None)
        variant = tp.get(q("fo", "font-variant"))
        if variant:
            out.small_caps = variant == "small-caps"
        size = tp.get(q("fo", "font-size"))
        if size:
            out.font_size = odf_length_to_typst(size) or size
        color = tp.get(q("fo", "color"))
        if color:
            out.color = color
        family = tp.get(q("style", "font-name"))
        if family:
            out.font_family = self._font_faces.get(family, family)
        return out

    @staticmethod
    def _extract_para(style_el: etree._Element, base: ParaProps) -> ParaProps:
        pp = style_el.find(q("style", "paragraph-properties"))
        if pp is None:
            return base
        out = ParaProps(**vars(base))
        align = pp.get(q("fo", "text-align"))
        if align:
            out.align = _ALIGN_MAP.get(align, out.align)
        keep = pp.get(q("fo", "keep-with-next"))
        if keep:
            out.keep_with_next = keep != "auto"
        brk = pp.get(q("fo", "break-before"))
        if brk and brk != "auto":
            out.break_before = True
        distance = pp.get(q("style", "tab-stop-distance"))
        if distance:
            out.default_tab_stop_distance = odf_length_to_typst(distance) or distance
        tab_stops_el = pp.find(q("style", "tab-stops"))
        if tab_stops_el is not None:
            # An explicit <style:tab-stops> list fully replaces the
            # inherited one, per the ODF cascade rules for this property.
            stops: list[TabStop] = []
            for stop_el in tab_stops_el.findall(q("style", "tab-stop")):
                pos = odf_length_to_typst(stop_el.get(q("style", "position")))
                if not pos:
                    continue
                stop_type = stop_el.get(q("style", "type"), "left")
                stops.append(TabStop(position=pos, type=stop_type))
            out.tab_stops = stops
        return out

    # -- public resolution --------------------------------------------------
    def resolve(
        self,
        style_name: str | None,
        base_text: TextProps | None = None,
        base_para: ParaProps | None = None,
    ) -> ResolvedStyle:
        """Resolve a style name to concrete properties.

        `base_text`/`base_para` let callers resolve *on top of* an existing
        context instead of the document-wide default — this is how a
        <text:span> inherits its surrounding paragraph's formatting and only
        overrides what it explicitly changes, instead of resetting
        bold/italic/etc. back to "off" for every span.
        """
        base_text = base_text if base_text is not None else self.default_text
        base_para = base_para if base_para is not None else self.default_para

        if style_name is None:
            return ResolvedStyle(text=base_text, para=base_para)

        cache_key = (style_name, id(base_text), id(base_para))
        if cache_key in self._resolved_cache:
            return self._resolved_cache[cache_key]

        chain: list[etree._Element] = []
        seen: set[str] = set()
        current = style_name
        while current and current not in seen and current in self._raw:
            seen.add(current)
            el = self._raw[current]
            chain.append(el)
            current = el.get(q("style", "parent-style-name"))
        chain.reverse()  # root-most parent first, requested style last

        text = base_text
        para = base_para
        master_page = None
        for el in chain:
            text = self._extract_text(el, text)
            para = self._extract_para(el, para)
            mp = el.get(q("style", "master-page-name"))
            if mp:
                master_page = mp

        resolved = ResolvedStyle(text=text, para=para, master_page=master_page)
        self._resolved_cache[cache_key] = resolved
        return resolved

    def table_column_width(self, style_name: str | None) -> str | None:
        if not style_name or style_name not in self._raw:
            return None
        el = self._raw[style_name]
        props = el.find(q("style", "table-column-properties"))
        if props is None:
            return None
        return odf_length_to_typst(props.get(q("style", "column-width")))

    def table_cell_fill(self, style_name: str | None) -> str | None:
        if not style_name or style_name not in self._raw:
            return None
        el = self._raw[style_name]
        props = el.find(q("style", "table-cell-properties"))
        if props is None:
            return None
        return props.get(q("fo", "background-color"))

    def frame_position(self, style_name: str | None) -> dict:
        """Best-effort horizontal/vertical placement hints for a draw:frame's
        graphic style, used to place floating images (e.g. a letterhead
        logo) with Typst's #place() when the frame isn't anchored as-char.
        """
        if not style_name or style_name not in self._raw:
            return {}
        el = self._raw[style_name]
        props = el.find(q("style", "graphic-properties"))
        if props is None:
            return {}
        return {
            "horizontal_pos": props.get(q("style", "horizontal-pos")),
            "vertical_pos": props.get(q("style", "vertical-pos")),
        }
