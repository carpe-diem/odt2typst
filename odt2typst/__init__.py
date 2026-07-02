"""odt2typst: convert OpenDocument Text (.odt) files into Typst source.

Preserves ODF "user-defined" document-field variables (the mechanism
LibreOffice uses for fill-in-the-blank templates) as editable `#let`
bindings in the generated Typst code, instead of flattening them into
plain text.
"""
from __future__ import annotations

import json
from pathlib import Path

from .converter import ConvertOptions, ImageAsset
from .emitter import ConversionResult, convert_package
from .odt_reader import load_odt
from .variables import VarKind

__all__ = [
    "ConvertOptions",
    "ConversionResult",
    "convert_file",
    "load_variable_overrides",
]

__version__ = "0.1.0"


def load_variable_overrides(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def convert_file(
    input_path: str | Path,
    *,
    options: ConvertOptions | None = None,
    variable_overrides: dict | None = None,
) -> ConversionResult:
    """Convert a single .odt file into Typst source.

    Returns a ConversionResult with the generated source, the list of
    detected variables (for writing a sidecar JSON file) and any embedded
    images that need to be written to disk alongside the .typ output.
    """
    pkg = load_odt(input_path)
    return convert_package(pkg, options, variable_overrides)
