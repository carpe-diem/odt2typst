# odt2typst

Converts **OpenDocument Text (.odt)** documents to **Typst** source code
(`.typ`), preserving **document variables** (ODF fields
`meta:user-defined` / `text:user-defined`, typical of forms and
endorsements built in LibreOffice/OpenOffice) as editable `#let` bindings,
instead of flattening them to fixed text.

```
$ odt2typst endoso.odt -o endoso.typ
OK: endoso.odt -> endoso.typ
  variables detected: 14
  default values:     endoso.vars.json
  warnings (1):
    - The document defines 2 master pages...
```

## Why this exists

ODT is a ZIP with documented XML (OASIS/ISO 26300), so "reading" it isn't
the problem. What's interesting — and what this project actually solves —
is that many ODT documents built as form templates (policies, contracts,
letters) don't have hardcoded text: they use **user-defined document
fields** (`meta:user-defined` in `meta.xml`, inserted in the body as
`<text:user-defined text:name="...">`) so that the same value (a policy
number, an address, a checkbox) can be updated in one place and reflected
throughout the document.

Converting that to plain text loses the template. `odt2typst` instead:

1. Reads `meta:user-defined` from `meta.xml` → declares each field as a variable.
2. Detects fields that are actually checkboxes (☐/☑/☒ glyphs typical in
   LibreOffice) and exposes them as **booleans** with a `checkbox()` helper.
3. Each occurrence of a field in the body (even if it repeats across
   multiple places in the document) resolves to the **same Typst identifier**.
4. Emits a `#let` block at the top of the `.typ` with the current values
   as defaults, and a `sample.vars.json` with that same data for
   integration into a pipeline (fill in and recompile with `typst
   compile` or with the `typst` library in Python/Rust).

## Installation

### With [uv](https://docs.astral.sh/uv/) (recommended)

The project already ships with `pyproject.toml` + `uv.lock`, so just:

```bash
uv sync              # creates .venv and installs odt2typst + lxml
uv run odt2typst endoso.odt
```

`uv run` activates the virtual environment automatically; no need to
activate it manually. If you also want to run the tests (installs `pytest`
via the `dev` group):

```bash
uv sync --group dev
uv run pytest
```

To have the `odt2typst` command available anywhere without activating a
project venv:

```bash
uv tool install .
odt2typst endoso.odt
```

### With pip

```bash
pip install -e .
# or, for development:
pip install -e ".[dev]"
```

Requires Python 3.10+ and [`lxml`](https://lxml.de/). To generate the
final PDF you also need the [`typst`](https://github.com/typst/typst)
binary (not a Python dependency — not managed by uv or pip).

## Usage

```bash
# Simple conversion: generates endoso.typ + endoso.vars.json
odt2typst endoso.odt              # or: uv run odt2typst endoso.odt

# Choose output file and assets folder
odt2typst endoso.odt -o out/endoso.typ --assets-dir img

# Fill in variables at conversion time (useful for generating
# many different PDFs from the same template)
odt2typst endoso.odt -o out/endoso.typ --data client_data.json

# Convert and compile to PDF in one step (requires `typst` on PATH)
odt2typst endoso.odt --compile
```

`client_data.json` accepts both the original ODF name and the
already-sanitized identifier:

```json
{
  "policy_number": "POL-2026-00123",
  "$name_of_loss_payee": "First National Bank",
  "is_loss_payable": true
}
```

### Library usage

```python
from odt2typst import convert_file

result = convert_file("endoso.odt", variable_overrides={"policy_number": "POL-999"})
print(result.typst_source)
for v in result.variables:
    print(v.identifier, v.kind, v.default_value)
```

## What gets converted

| ODF | Typst |
|---|---|
| Paragraphs, bold/italic/underline/strikethrough/small-caps | `#text(...)`, `#underline`, `#strike`, `#smallcaps` |
| Alignment (`fo:text-align`) | `#align(...)` / `#par(justify: true)` |
| Font size, color, and family (resolved via `office:font-face-decls`) | `size:`, `fill: rgb(...)`, `font:` |
| Tables with `colspan`/`rowspan` and cell background color | `#table(...)`, `table.cell(colspan:, rowspan:, fill:)` |
| Bulleted lists | `- item` (nested with indentation) |
| Page size and margins (`style:page-layout`) | `#set page(width:, height:, margin:)` |
| Headers/footers from the dominant master page | `#set page(header:, footer:)` |
| `text:page-number` / `text:page-count` | `counter(page).display()` / `.final()` |
| **`meta:user-defined` + `text:user-defined`** (variables/checkboxes) | **`#let name = ...`** + references `#name` / `#checkbox(name)` |
| `text:user-field-get`, `text:variable-get/set` | Treated the same as `user-defined`, as variables |
| Hyperlinks (`text:a`) | `#link(...)` |
| Images embedded in `Pictures/` | Extracted to `assets/` and referenced with `#image(...)` |

## Known limitations

This does **not** produce a byte-identical or pixel-perfect PDF from the
original — see the discussion of why that's generally impossible between
two different layout engines (line-breaking, hyphenation, font shaping,
etc.). What it does offer is a structurally faithful, human-editable
translation. Specific points to keep in mind:

- **Fonts**: the family name is preserved (resolving internal aliases like
  `Arial1`/`Arial2` that LibreOffice generates), but if that font isn't
  installed where you compile, Typst falls back — same as what would happen
  opening the ODT on a machine without that font.
- **Table borders**: ODF allows different borders per side of each cell;
  they collapse to a single `stroke` for the whole table. Cell background
  color is preserved.
- **Headers/footers with lots of content**: Typst reserves a fixed height
  (the margin) for header/footer. If the original footer has multiple
  paragraphs + a table (common in forms with "Page X of Y"), it may not
  fit and be cut off — the converter warns about this so you can manually
  adjust the margin.
- **Multiple master pages** (e.g. different cover page): the dominant
  master page is used for the entire document; the layout change between
  the first page and the rest is not replicated.
- **Automatic list numbering** (`text:list` with `text:list-style`):
  converted to bullets (`-`); numbering with specific ODF styles (Roman,
  letters, counter reset) is not reproduced.
- **Character style cascading**: a `<text:span>` inherits the context
  of its containing paragraph, but if there are several levels of nested
  spans with partial styles, some inherited attribute may be lost in edge
  cases.
- **Embedded OLE objects, footnotes/endnotes, tracked changes, comments**:
  not supported in this version; logged as a warning and skipped
  (doesn't break conversion of the rest of the document).

## Project structure

```
odt2typst/
  ns.py          # ODF XML namespace constants
  odt_reader.py  # opens the .zip, parses content.xml/styles.xml/meta.xml
  styles.py      # style resolution with inheritance (paragraph/text/page)
  variables.py   # detection and registration of variables/checkboxes
  converter.py   # conversion of paragraphs, spans, fields, lists
  tables.py      # table conversion
  page.py        # page size, margins, headers/footers
  emitter.py     # assembles the final .typ
  utils.py       # escaping, units, identifier slugs
  cli.py         # `odt2typst` command-line entry point
tests/
examples/
```

## Tests

```bash
uv run pytest
# or, without uv:
pytest
```

Includes an end-to-end test that runs the full conversion on a sample ODT
(an insurance endorsement with 14 variables, 3 of them checkboxes) and
validates that variables are detected, deduplicated, and overrideable.
