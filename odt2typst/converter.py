"""Walks the ODF document body and emits Typst markup.

Design notes
------------
* We resolve style *cascades* (paragraph -> span) rather than resetting
  formatting at each level, see styles.StyleResolver.resolve().
* Character-level formatting is emitted as an explicit `#text(...)[...]`
  call carrying only the attributes that differ from Typst's own defaults
  (bold/italic/etc. all False, no explicit size/color/font). This keeps the
  output readable instead of wrapping every single paragraph in boilerplate.
* Any ODF construct we don't specifically handle falls back to plain text
  (its own text content, still run through placeholder detection) instead
  of silently dropping content — a best-effort tool that keeps everything
  visible is more useful than one that quietly deletes what it can't fully
  understand. Every fallback is also recorded in `self.warnings`.
* Paragraphs that rely on explicit ODF tab stops (`style:tab-stops`) are
  rendered as a Typst `#grid(...)` with column widths matching the tab
  stop positions, instead of approximating every tab as a fixed `#h(...)`
  — this is what makes things like right-aligned running headers
  ("FORM 123 ... Page X of Y") land in the right place.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from .ns import q
from .placeholders import find_placeholders
from .styles import ParaProps, ResolvedStyle, StyleResolver, TextProps
from .utils import escape_typst, odf_length_to_typst, typst_string
from .variables import VariableRegistry, VarKind

_TAB_TYPE_TO_ALIGN = {
    "left": "left",
    "right": "right",
    "center": "center",
    "char": "left",  # decimal-alignment tabs aren't supported; fall back to left
}

# Media types Typst can't embed directly (vector metafiles need re-export).
_UNSUPPORTED_IMAGE_MIME = {"image/x-emf", "image/x-wmf"}
_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
}


@dataclass
class ConvertOptions:
    assets_dir: str = "assets"
    tab_width: str = "1em"  # fallback spacing when a tab has no resolvable stop


@dataclass
class ImageAsset:
    href: str          # path written to disk, relative to the .typ file
    data: bytes


class BodyConverter:
    def __init__(
        self,
        style_resolver: StyleResolver,
        variables: VariableRegistry,
        media: dict[str, bytes],
        options: ConvertOptions | None = None,
        media_types: dict[str, str] | None = None,
    ) -> None:
        self.styles = style_resolver
        self.variables = variables
        self.media = media
        self.media_types = media_types or {}
        self.options = options or ConvertOptions()
        self.warnings: list[str] = []
        self.images: list[ImageAsset] = []
        self._seen_media: dict[str, str] = {}

    # ------------------------------------------------------------------ #
    # Top-level entry point
    # ------------------------------------------------------------------ #
    def convert_body(self, office_text: etree._Element) -> str:
        parts: list[str] = []
        for child in office_text:
            rendered = self._convert_block(child)
            if rendered:
                parts.append(rendered)
        return "\n\n".join(p for p in parts if p.strip() != "")

    # ------------------------------------------------------------------ #
    # Block-level dispatch
    # ------------------------------------------------------------------ #
    def _convert_block(self, el: etree._Element) -> str:
        tag = etree.QName(el).localname
        handler = {
            "p": self._convert_paragraph,
            "h": self._convert_heading,
            "table": self._convert_table,
            "list": self._convert_list,
            "section": self._convert_section,
            "frame": self._convert_frame,
            "sequence-decls": lambda e: "",
            "tracked-changes": lambda e: "",
            "soft-page-break": lambda e: "",
        }.get(tag)
        if handler is None:
            self.warnings.append(f"Unsupported block element <{tag}> — its content was skipped.")
            return ""
        return handler(el)

    def _convert_section(self, el: etree._Element) -> str:
        parts = [self._convert_block(child) for child in el]
        return "\n\n".join(p for p in parts if p.strip())

    def _convert_heading(self, el: etree._Element) -> str:
        level_raw = el.get(q("text", "outline-level")) or "1"
        try:
            level = max(1, min(6, int(level_raw)))
        except ValueError:
            level = 1
        style_name = el.get(q("text", "style-name"))
        resolved = self.styles.resolve(style_name)
        inline = self._render_mixed(el, resolved.text, resolved.para)
        marker = "=" * level
        return f"{marker} {inline}".rstrip()

    def _convert_paragraph(self, el: etree._Element) -> str:
        style_name = el.get(q("text", "style-name"))
        resolved = self.styles.resolve(style_name)

        if self._has_tab(el) and resolved.para.tab_stops:
            inline = self._convert_tabbed_paragraph(el, resolved)
            if inline.strip() == "":
                return ""
            # Tab stops encode absolute horizontal positions, which is a
            # stronger signal than the paragraph's own text-align — trust
            # the grid layout instead of also wrapping it in #align(...).
            return self._wrap_text_only(inline, resolved.text)

        inline = self._render_mixed(el, resolved.text, resolved.para)
        if inline.strip() == "":
            # Empty paragraphs in ODT are meaningful vertical spacing.
            return ""
        return self._wrap_paragraph(inline, resolved)

    @staticmethod
    def _has_tab(el: etree._Element) -> bool:
        return el.find(f".//{q('text', 'tab')}") is not None

    def _wrap_paragraph(self, inline: str, resolved: ResolvedStyle) -> str:
        out = self._wrap_text_only(inline, resolved.text)
        align = resolved.para.align
        if align == "justify":
            out = f"#par(justify: true)[{out}]"
        elif align in ("center", "right"):
            out = f"#align({align})[{out}]"
        return out

    def _wrap_text_only(self, inline: str, text_props: TextProps) -> str:
        out = self._apply_decorations(inline, text_props, TextProps())
        text_attrs = self._text_attrs(text_props, TextProps())
        if text_attrs:
            out = f"#text({', '.join(text_attrs)})[{out}]"
        return out

    @staticmethod
    def _apply_decorations(inline: str, resolved: TextProps, base: TextProps) -> str:
        out = inline
        if resolved.underline and not base.underline:
            out = f"#underline[{out}]"
        if resolved.strike and not base.strike:
            out = f"#strike[{out}]"
        if resolved.small_caps and not base.small_caps:
            out = f"#smallcaps[{out}]"
        return out

    # ------------------------------------------------------------------ #
    # Tab-stop-governed paragraphs -> #grid(...) / #align(...)
    # ------------------------------------------------------------------ #
    def _convert_tabbed_paragraph(self, el: etree._Element, resolved: ResolvedStyle) -> str:
        """Render a paragraph whose layout depends on explicit ODF tab
        stops (`style:tab-stops`), instead of approximating every tab as a
        fixed-width space.

        Getting *arbitrary* combinations of left/center/right tab stops
        exactly right requires a real line-layout engine (a word
        processor's job, not a document converter's). Instead we
        special-case the two patterns that cover the overwhelming
        majority of real documents:

          A) exactly one tab, e.g. "Left text<TAB>Right text" with a
             right-stop at the margin — a #grid with a flexible first
             column reproduces this regardless of the stop's exact
             position, since the remaining space is filled with 1fr.
          B) several tabs but only the *last* segment has content, e.g.
             "<TAB><TAB>FORM 438BFU" — skipping empty stops to land text
             at one final position. Here we DO use the stop's absolute
             position, since it's the only content on the line.

        Anything else falls back to simple fixed spacing between segments
        (the pre-tab-stop-aware behavior) rather than risk an incorrect
        absolute layout that could overflow the page.
        """
        segments = self._split_by_tabs(el, resolved.text, resolved.para)
        stops = resolved.para.tab_stops or []
        n_tabs = len(segments) - 1
        non_empty = [i for i, s in enumerate(segments) if s.strip() != ""]

        if not non_empty:
            return ""

        if n_tabs == 1 and stops:
            stop = stops[0]
            left, right = segments[0], segments[1]
            if stop.type == "right" and right.strip():
                return (
                    "#grid(columns: (1fr, auto), column-gutter: 0pt, "
                    f"[{left}], [#align(right)[{right}]])"
                )
            if stop.type == "center" and left.strip() == "" and right.strip():
                return f"#align(center)[{right}]"

        if stops and len(non_empty) == 1:
            idx = non_empty[0]
            if idx == 0:
                return segments[0]
            stop_idx = idx - 1
            if 0 <= stop_idx < len(stops):
                stop = stops[stop_idx]
                content = segments[idx]
                align = _TAB_TYPE_TO_ALIGN.get(stop.type, "left")
                if align == "left":
                    return f"#h({stop.position}){content}"
                return (
                    f"#grid(columns: ({stop.position}), column-gutter: 0pt, "
                    f"[#align({align})[{content}]])"
                )

        # Fallback: no safe exact model for this combination of tabs and
        # content — degrade to simple fixed spacing instead of risking an
        # overflowing or visually wrong absolute layout.
        return f"#h({self.options.tab_width})".join(segments)

    def _split_by_tabs(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> list[str]:
        segments: list[str] = []
        current: list[str] = []
        self._walk_split(el, base_text, base_para, segments, current)
        segments.append("".join(current))
        return segments

    def _walk_split(
        self,
        el: etree._Element,
        base_text: TextProps,
        base_para: ParaProps,
        segments: list[str],
        current: list[str],
    ) -> None:
        if el.text:
            current.append(self._render_text(el.text))
        for child in el:
            tag = etree.QName(child).localname
            if tag == "tab":
                segments.append("".join(current))
                current.clear()
            else:
                current.append(self._convert_inline(child, base_text, base_para))
            if child.tail:
                current.append(self._render_text(child.tail))

    # ------------------------------------------------------------------ #
    # Plain text -> Typst, with literal `[bracket placeholder]` detection
    # ------------------------------------------------------------------ #
    def _render_text(self, raw_text: str | None) -> str:
        """Escape plain text for Typst markup, turning any literal
        `[Field Name]`-style placeholder into a variable reference.

        This covers documents (or individual fields within one) that type
        the placeholder directly as text instead of using a real ODF field
        — otherwise the fixed hint text would show up unchanged forever in
        every compiled PDF instead of being fillable from Typst.
        """
        if not raw_text:
            return ""
        out: list[str] = []
        for is_placeholder, chunk in find_placeholders(raw_text):
            if is_placeholder:
                var = self.variables.declare_placeholder(chunk)
                out.append(self._variable_reference(var))
            else:
                out.append(escape_typst(chunk))
        return "".join(out)

    # ------------------------------------------------------------------ #
    # Inline (mixed text/element) content
    # ------------------------------------------------------------------ #
    def _render_mixed(
        self,
        el: etree._Element,
        base_text: TextProps,
        base_para: ParaProps,
    ) -> str:
        out: list[str] = []
        if el.text:
            out.append(self._render_text(el.text))
        for child in el:
            out.append(self._convert_inline(child, base_text, base_para))
            if child.tail:
                out.append(self._render_text(child.tail))
        return "".join(out)

    def _convert_inline(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        tag = etree.QName(el).localname
        handler = getattr(self, f"_inline_{tag.replace('-', '_')}", None)
        if handler is None:
            self.warnings.append(
                f"Unsupported inline element <{tag}> — kept its text content, "
                "dropped any field/formatting behavior specific to it."
            )
            return self._render_text("".join(el.itertext()))
        return handler(el, base_text, base_para)

    def _inline_span(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        style_name = el.get(q("text", "style-name"))
        resolved = self.styles.resolve(style_name, base_text=base_text, base_para=base_para)
        inline = self._render_mixed(el, resolved.text, base_para)
        if inline.strip() == "":
            return inline
        inline = self._apply_decorations(inline, resolved.text, base_text)
        attrs = self._text_attrs(resolved.text, base_text)
        if attrs:
            inline = f"#text({', '.join(attrs)})[{inline}]"
        return inline

    def _inline_a(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        href = el.get("{http://www.w3.org/1999/xlink}href", "")
        inline = self._render_mixed(el, base_text, base_para)
        if not href:
            return inline
        return f"#link({typst_string(href)})[{inline}]"

    def _inline_s(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        count_raw = el.get(q("text", "c"), "1")
        try:
            count = max(1, int(count_raw))
        except ValueError:
            count = 1
        return " " * count

    def _inline_tab(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        # Only reached when the paragraph has no resolvable tab stops
        # (see _convert_paragraph / _convert_tabbed_paragraph for the
        # accurate, position-based rendering).
        return f"#h({self.options.tab_width})"

    def _inline_line_break(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        return "#linebreak()\n"

    def _inline_bookmark(self, el, base_text, base_para) -> str:
        return ""

    def _inline_bookmark_start(self, el, base_text, base_para) -> str:
        return ""

    def _inline_bookmark_end(self, el, base_text, base_para) -> str:
        return ""

    def _inline_soft_page_break(self, el, base_text, base_para) -> str:
        return ""

    def _inline_page_number(self, el, base_text, base_para) -> str:
        return "#context counter(page).display()"

    def _inline_page_count(self, el, base_text, base_para) -> str:
        return "#context counter(page).final().first()"

    def _inline_date(self, el, base_text, base_para) -> str:
        value = "".join(el.itertext())
        return self._render_text(value)

    def _inline_time(self, el, base_text, base_para) -> str:
        value = "".join(el.itertext())
        return self._render_text(value)

    # -- variables --------------------------------------------------------
    def _inline_user_defined(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        name = el.get(q("text", "name"))
        current_value = "".join(el.itertext())
        var = self.variables.get(name) if name else None
        if var is None and name:
            # Not declared in meta.xml (unusual, but be defensive) — declare
            # it on the fly using the value found in the body.
            var = self.variables.declare(name, current_value, source="text:user-defined (body)")
        if var is None:
            return self._render_text(current_value)
        return self._variable_reference(var)

    def _inline_user_field_get(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        name = el.get(q("text", "name"))
        current_value = el.get(q("office", "string-value")) or "".join(el.itertext())
        var = self.variables.get(name) if name else None
        if var is None and name:
            var = self.variables.declare(name, current_value, source="text:user-field-get (body)")
        if var is None:
            return self._render_text(current_value)
        return self._variable_reference(var)

    def _inline_variable_get(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        name = el.get(q("text", "name"))
        current_value = "".join(el.itertext())
        var = self.variables.get(name) if name else None
        if var is None and name:
            var = self.variables.declare(name, current_value, source="text:variable-get (body)")
        if var is None:
            return self._render_text(current_value)
        return self._variable_reference(var)

    def _inline_variable_set(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        # A variable-set both declares/updates a value AND displays it inline.
        return self._inline_variable_get(el, base_text, base_para)

    def _inline_placeholder(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        # ODF's own "click here to enter text" placeholder field
        # (<text:placeholder>), as opposed to a literal typed "[...]".
        content = "".join(el.itertext()).strip()
        if not content:
            content = el.get(q("text", "description")) or "Placeholder"
        var = self.variables.declare_placeholder(content.strip("[]"))
        return self._variable_reference(var)

    def _variable_reference(self, var) -> str:
        if var.kind is VarKind.BOOLEAN:
            return f"#checkbox({var.identifier})"
        return f"#{var.identifier}"

    # ------------------------------------------------------------------ #
    # Text attribute diffing (for #text(...) wrappers)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _text_attrs(resolved: TextProps, base: TextProps) -> list[str]:
        attrs: list[str] = []
        if resolved.bold and not base.bold:
            attrs.append('weight: "bold"')
        elif base.bold and not resolved.bold:
            attrs.append('weight: "regular"')
        if resolved.italic and not base.italic:
            attrs.append('style: "italic"')
        elif base.italic and not resolved.italic:
            attrs.append('style: "normal"')
        if resolved.font_size and resolved.font_size != base.font_size:
            attrs.append(f'size: {resolved.font_size}')
        if resolved.color and resolved.color != base.color:
            attrs.append(f'fill: rgb("{resolved.color}")')
        if resolved.font_family and resolved.font_family != base.font_family:
            attrs.append(f'font: "{resolved.font_family}"')
        return attrs

    # ------------------------------------------------------------------ #
    # Lists
    # ------------------------------------------------------------------ #
    def _convert_list(self, el: etree._Element, ordered_hint: bool | None = None) -> str:
        items = []
        for item in el.findall(q("text", "list-item")):
            sub_parts = []
            for child in item:
                tag = etree.QName(child).localname
                if tag == "list":
                    sub_parts.append(self._indent(self._convert_list(child)))
                else:
                    sub_parts.append(self._convert_block(child))
            items.append("\n".join(p for p in sub_parts if p != ""))
        marker = "-"  # Typst bullet list; numbering style resolution is out of scope for v1
        return "\n".join(f"{marker} {i}" for i in items if i.strip())

    @staticmethod
    def _indent(text: str, spaces: int = 2) -> str:
        pad = " " * spaces
        return "\n".join(pad + line for line in text.splitlines())

    # ------------------------------------------------------------------ #
    # Tables
    # ------------------------------------------------------------------ #
    def _convert_table(self, el: etree._Element) -> str:
        from .tables import convert_table
        return convert_table(self, el)

    # ------------------------------------------------------------------ #
    # Images
    # ------------------------------------------------------------------ #
    def _convert_frame(self, el: etree._Element) -> str:
        return self._frame_to_typst(el)

    def _inline_frame(self, el: etree._Element, base_text: TextProps, base_para: ParaProps) -> str:
        return self._frame_to_typst(el)

    def _frame_to_typst(self, el: etree._Element) -> str:
        image_el = el.find(q("draw", "image"))
        if image_el is None:
            self.warnings.append(
                "Unsupported <draw:frame> without an embedded raster image "
                "(e.g. an embedded chart, OLE object, or text box) — skipped."
            )
            return ""
        href = image_el.get("{http://www.w3.org/1999/xlink}href")
        if not href:
            return ""
        asset_path = self.register_image(href)
        if asset_path is None:
            return ""

        width = odf_length_to_typst(el.get(q("svg", "width")))
        height = odf_length_to_typst(el.get(q("svg", "height")))
        args = [typst_string(asset_path)]
        if width:
            args.append(f"width: {width}")
        if height:
            args.append(f"height: {height}")
        image_call = f"#image({', '.join(args)})"

        anchor = el.get(q("text", "anchor-type"), "paragraph")
        if anchor == "as-char":
            # Inline with the surrounding text — no floating needed.
            return image_call

        # Anchored to paragraph/page/character: floats independently of
        # text flow in the original document (typical for a letterhead
        # logo). We approximate that with #place(), best-effort mapping
        # the ODF horizontal-pos hint to a Typst alignment; defaulting to
        # top-right since that's overwhelmingly the common case for logos
        # in form letterheads.
        pos = self.styles.frame_position(el.get(q("draw", "style-name")))
        horizontal = (pos.get("horizontal_pos") or "").lower()
        if "left" in horizontal:
            alignment = "top + left"
        elif "center" in horizontal:
            alignment = "top + center"
        else:
            alignment = "top + right"
        return f"#place({alignment})[{image_call}]"

    def register_image(self, href: str) -> str | None:
        """Copy an embedded Pictures/... entry out and return its Typst path."""
        if href in self._seen_media:
            return self._seen_media[href]
        data = self.media.get(href)
        if data is None:
            self.warnings.append(f"Embedded image '{href}' was not found inside the .odt package.")
            return None

        mime = self.media_types.get(href, "")
        if mime in _UNSUPPORTED_IMAGE_MIME:
            self.warnings.append(
                f"Embedded image '{href}' is a {mime} vector metafile, which Typst "
                "can't render directly — skipped. Re-export it as PNG/SVG in the "
                "source document and re-run the conversion."
            )
            return None

        filename = Path(href).name
        if "." not in filename and mime in _EXT_BY_MIME:
            filename += _EXT_BY_MIME[mime]

        out_rel = f"{self.options.assets_dir}/{filename}"
        self._seen_media[href] = out_rel
        self.images.append(ImageAsset(href=out_rel, data=data))
        return out_rel
