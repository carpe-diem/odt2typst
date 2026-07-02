"""Reads an .odt (or .odt-compatible .fodt-less) file: it's just a ZIP of XML.

We keep this module dumb on purpose: it only knows how to get bytes/XML trees
out of the archive. Interpretation of the XML lives in the other modules.
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree


@dataclass
class OdtPackage:
    path: Path
    content_tree: etree._ElementTree
    styles_tree: etree._ElementTree
    meta_tree: etree._ElementTree | None
    settings_tree: etree._ElementTree | None
    media: dict[str, bytes] = field(default_factory=dict)
    media_types: dict[str, str] = field(default_factory=dict)

    @property
    def content_root(self) -> etree._Element:
        return self.content_tree.getroot()

    @property
    def styles_root(self) -> etree._Element:
        return self.styles_tree.getroot()

    @property
    def meta_root(self) -> etree._Element | None:
        return self.meta_tree.getroot() if self.meta_tree is not None else None


def _parse_xml(zf: zipfile.ZipFile, name: str) -> etree._ElementTree | None:
    try:
        data = zf.read(name)
    except KeyError:
        return None
    parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False)
    return etree.ElementTree(etree.fromstring(data, parser=parser))


def load_odt(path: str | Path) -> OdtPackage:
    """Open an .odt file and parse its XML parts.

    Raises FileNotFoundError / zipfile.BadZipFile / etree.XMLSyntaxError on
    malformed input, which the CLI turns into friendly error messages.
    """
    path = Path(path)
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "mimetype" in names:
            mimetype = zf.read("mimetype").decode("ascii", errors="replace")
            if "opendocument.text" not in mimetype:
                raise ValueError(
                    f"'{path}' does not look like an ODT file (mimetype={mimetype!r})"
                )

        content_tree = _parse_xml(zf, "content.xml")
        if content_tree is None:
            raise ValueError(f"'{path}' has no content.xml — is it a valid ODT?")
        styles_tree = _parse_xml(zf, "styles.xml")
        if styles_tree is None:
            # Some minimal producers omit styles.xml entirely.
            styles_tree = etree.ElementTree(
                etree.fromstring(
                    b'<office:document-styles xmlns:office='
                    b'"urn:oasis:names:tc:opendocument:xmlns:office:1.0"/>'
                )
            )
        meta_tree = _parse_xml(zf, "meta.xml")
        settings_tree = _parse_xml(zf, "settings.xml")

        media: dict[str, bytes] = {}
        for name in names:
            if name.startswith("Pictures/") and not name.endswith("/"):
                media[name] = zf.read(name)

        media_types: dict[str, str] = {}
        manifest_tree = _parse_xml(zf, "META-INF/manifest.xml")
        if manifest_tree is not None:
            ns = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
            for entry in manifest_tree.getroot().iter(f"{{{ns}}}file-entry"):
                full_path = entry.get(f"{{{ns}}}full-path")
                media_type = entry.get(f"{{{ns}}}media-type")
                if full_path and media_type:
                    media_types[full_path] = media_type

    return OdtPackage(
        path=path,
        content_tree=content_tree,
        styles_tree=styles_tree,
        meta_tree=meta_tree,
        settings_tree=settings_tree,
        media=media,
        media_types=media_types,
    )
