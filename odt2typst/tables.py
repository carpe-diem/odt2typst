"""ODF tables -> Typst tables.

We keep this intentionally simple: column widths and column/row spans are
preserved (they affect the document's structure and are cheap to get
right), but fine-grained per-cell borders are collapsed to a single
`stroke` for the whole table. ODF lets every cell edge have its own
width/color/style independently, which Typst's table model doesn't mirror
1:1 — reproducing that exactly would need per-cell `table.hline`/`table.vline`
overlays. That's a reasonable follow-up once the structural conversion is
solid; see the README's "Known limitations" section.
"""
from __future__ import annotations

from lxml import etree

from .ns import q


def _column_widths(table_el: etree._Element, converter) -> list[str | None]:
    widths: list[str | None] = []
    for col in table_el.findall(q("table", "table-column")):
        repeat = int(col.get(q("table", "number-columns-repeated"), "1"))
        width = converter.styles.table_column_width(col.get(q("table", "style-name")))
        widths.extend([width] * repeat)
    return widths


def _cell_content(converter, cell: etree._Element) -> str:
    parts = [converter._convert_block(child) for child in cell]
    return "\n\n".join(p for p in parts if p.strip())


def convert_table(converter, table_el: etree._Element) -> str:
    widths = _column_widths(table_el, converter)
    n_cols = len(widths) if widths else None

    rows = table_el.findall(q("table", "table-row"))
    cell_calls: list[str] = []
    max_seen_cols = 0

    for row in rows:
        col_index = 0
        for cell in row:
            tag = etree.QName(cell).localname
            if tag == "covered-table-cell":
                col_index += 1
                continue
            if tag != "table-cell":
                continue

            colspan = int(cell.get(q("table", "number-columns-spanned"), "1"))
            rowspan = int(cell.get(q("table", "number-rows-spanned"), "1"))
            content = _cell_content(converter, cell)
            fill = converter.styles.table_cell_fill(cell.get(q("table", "style-name")))

            cell_opts = []
            if colspan > 1:
                cell_opts.append(f"colspan: {colspan}")
            if rowspan > 1:
                cell_opts.append(f"rowspan: {rowspan}")
            if fill and fill.lower() not in ("transparent", "none"):
                cell_opts.append(f'fill: rgb("{fill}")')

            if cell_opts:
                cell_calls.append(f"table.cell({', '.join(cell_opts)})[{content}]")
            else:
                cell_calls.append(f"[{content}]")

            col_index += colspan
        max_seen_cols = max(max_seen_cols, col_index)

    if n_cols is None:
        n_cols = max_seen_cols or 1

    if all(w for w in widths) and widths:
        columns_arg = "(" + ", ".join(widths) + ")"
    else:
        columns_arg = str(n_cols)

    body = ",\n  ".join(cell_calls)
    return (
        f"#table(\n"
        f"  columns: {columns_arg},\n"
        f"  stroke: 0.5pt,\n"
        f"  {body}\n"
        f")"
    )
