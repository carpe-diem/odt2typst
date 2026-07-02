import zipfile
from pathlib import Path

import pytest

from odt2typst import convert_file
from odt2typst.converter import ConvertOptions
from odt2typst.placeholders import find_placeholders

SAMPLE = Path(__file__).parent / "fixtures" / "sample.odt"


def _make_minimal_png() -> bytes:
    import struct
    import zlib

    width, height = 2, 2
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit RGB
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    idat = zlib.compress(raw)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def test_placeholder_splitter_handles_nested_empty_brackets():
    chunks = list(find_placeholders("See [Coverage Form[].Name] for details"))
    assert chunks == [
        (False, "See "),
        (True, "Coverage Form[].Name"),
        (False, " for details"),
    ]


def test_placeholder_splitter_no_brackets():
    assert list(find_placeholders("plain text")) == [(False, "plain text")]


def test_real_header_tab_stop_becomes_right_aligned_grid():
    """Regression test for the actual bug report: a header line with two
    tabs landing on a right-type tab stop must render as a fixed-width,
    right-aligned grid cell — NOT the paragraph's own (wrong) alignment,
    and NOT an overflowing multi-column grid that double-counts widths.

    The sample document's *dominant* master page ("First_20_Page") has a
    plain, tab-free header, so we exercise the "Standard" master page's
    header directly — that's the one with the real tab stops.
    """
    from odt2typst.converter import BodyConverter
    from odt2typst.ns import q
    from odt2typst.odt_reader import load_odt
    from odt2typst.styles import StyleResolver
    from odt2typst.variables import VariableRegistry, collect_variables_from_meta

    pkg = load_odt(SAMPLE)
    style_resolver = StyleResolver(pkg.content_root, pkg.styles_root)
    registry = VariableRegistry()
    collect_variables_from_meta(pkg.meta_root, registry)
    converter = BodyConverter(style_resolver, registry, pkg.media, ConvertOptions(), pkg.media_types)

    standard_header = None
    for master in pkg.styles_root.iter(q("style", "master-page")):
        if master.get(q("style", "name")) == "Standard":
            standard_header = master.find(q("style", "header"))
    assert standard_header is not None

    rendered = converter.convert_body(standard_header).replace("\n", " ")
    assert "#grid(columns: (6.5in), column-gutter: 0pt, [#align(right)[FORM 438BFU]])" in rendered


@pytest.fixture()
def synthetic_odt_with_image(tmp_path) -> Path:
    """Build a minimal .odt with an embedded PNG and a literal
    `[bracket]`-style placeholder typed directly as text (no ODF field).
    """
    root = tmp_path / "src"
    (root / "Pictures").mkdir(parents=True)
    (root / "META-INF").mkdir()

    (root / "mimetype").write_text("application/vnd.oasis.opendocument.text")
    (root / "Pictures" / "logo.png").write_bytes(_make_minimal_png())
    (root / "META-INF" / "manifest.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.3">'
        '<manifest:file-entry manifest:full-path="/" manifest:version="1.3" '
        'manifest:media-type="application/vnd.oasis.opendocument.text"/>'
        '<manifest:file-entry manifest:full-path="Pictures/logo.png" manifest:media-type="image/png"/>'
        "</manifest:manifest>"
    )
    (root / "styles.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-styles xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0">'
        '<office:master-styles>'
        '<style:master-page style:name="Standard" style:page-layout-name="Mpm1"/>'
        "</office:master-styles></office:document-styles>"
    )
    (root / "content.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
        'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
        'xmlns:xlink="http://www.w3.org/1999/xlink">'
        "<office:body><office:text>"
        "<text:p>Hello with a logo below</text:p>"
        '<draw:frame svg:width="1in" svg:height="1in" text:anchor-type="paragraph">'
        '<draw:image xlink:href="Pictures/logo.png"/>'
        "</draw:frame>"
        "<text:p>A placeholder written directly as text: [Coverage Form[].Name]</text:p>"
        "</office:text></office:body></office:document-content>"
    )

    odt_path = tmp_path / "synthetic.odt"
    with zipfile.ZipFile(odt_path, "w") as zf:
        for f in root.rglob("*"):
            if f.is_file():
                zf.write(f, f.relative_to(root))
    return odt_path


def test_embedded_image_is_extracted_and_referenced(synthetic_odt_with_image):
    result = convert_file(synthetic_odt_with_image)
    assert len(result.images) == 1
    assert result.images[0].href == "assets/logo.png"
    assert '#image("assets/logo.png"' in result.typst_source
    # Anchored (not as-char) frames float via #place(...).
    assert "#place(" in result.typst_source


def test_literal_bracket_placeholder_becomes_a_variable(synthetic_odt_with_image):
    result = convert_file(synthetic_odt_with_image)
    by_id = {v.identifier: v for v in result.variables}
    assert "coverage_form_name" in by_id
    assert by_id["coverage_form_name"].source == "literal-placeholder"
    assert "#coverage_form_name" in result.typst_source

    # The body itself should reference the variable, not repeat the raw
    # placeholder text as dead literal content (it's fine for the `#let`
    # default value to contain it — that's the whole point).
    body_only = result.typst_source.rsplit("#let", 1)[-1]
    body_only = body_only.split("\n", 1)[-1]  # drop the #let line itself
    assert "[Coverage Form[].Name]" not in body_only


def test_literal_placeholder_override_resolves_before_rendering(synthetic_odt_with_image):
    result = convert_file(
        synthetic_odt_with_image,
        variable_overrides={"coverage_form_name": "General Liability Coverage Form"},
    )
    assert '#let coverage_form_name = "General Liability Coverage Form"' in result.typst_source
