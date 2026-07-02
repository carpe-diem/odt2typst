from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .converter import ConvertOptions
from .emitter import convert_package
from .odt_reader import load_odt
from .variables import VarKind


def _variables_to_json(variables) -> dict:
    out = {}
    for v in variables:
        out[v.identifier] = {
            "odf_name": v.odf_name,
            "type": v.kind.value,
            "value": v.default_value,
            "source": v.source,
        }
    return out


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="odt2typst",
        description=(
            "Converts an OpenDocument Text (.odt) file into Typst source "
            "code (.typ), preserving the document's variables/fields "
            "(meta:user-defined / text:user-defined) as editable #let "
            "bindings instead of flattening them into fixed text."
        ),
    )
    parser.add_argument("input", type=Path, help="Input .odt file")
    parser.add_argument(
        "-o", "--output", type=Path, default=None,
        help="Output .typ file (default: same name as the .odt)",
    )
    parser.add_argument(
        "--assets-dir", default="assets",
        help="Folder (relative to the .typ) where embedded images are saved [default: assets]",
    )
    parser.add_argument(
        "--data", type=Path, default=None,
        help="JSON file with values to override the detected variables' defaults",
    )
    parser.add_argument(
        "--vars-json", type=Path, default=None,
        help="Where to save a JSON file with the detected variables (default: <output>.vars.json)",
    )
    parser.add_argument(
        "--no-vars-json", action="store_true",
        help="Don't generate the .vars.json file",
    )
    parser.add_argument(
        "--compile", action="store_true",
        help="If the 'typst' binary is available, compile the generated .typ to PDF",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true", help="Don't print conversion warnings",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if not args.input.exists():
        print(f"error: file '{args.input}' does not exist", file=sys.stderr)
        return 1

    output_path = args.output or args.input.with_suffix(".typ")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    assets_dir_abs = output_path.parent / args.assets_dir

    overrides = None
    if args.data:
        if not args.data.exists():
            print(f"error: data file '{args.data}' does not exist", file=sys.stderr)
            return 1
        with open(args.data, "r", encoding="utf-8") as fh:
            overrides = json.load(fh)

    try:
        pkg = load_odt(args.input)
        options = ConvertOptions(assets_dir=args.assets_dir)
        result = convert_package(pkg, options, overrides)
    except Exception as exc:  # noqa: BLE001 - CLI boundary, want a clean message
        print(f"error: could not convert '{args.input}': {exc}", file=sys.stderr)
        return 1

    output_path.write_text(result.typst_source, encoding="utf-8")

    if result.images:
        assets_dir_abs.mkdir(parents=True, exist_ok=True)
        for img in result.images:
            (output_path.parent / img.href).write_bytes(img.data)

    if not args.no_vars_json:
        vars_json_path = args.vars_json or output_path.with_suffix(".vars.json")
        vars_json_path.write_text(
            json.dumps(_variables_to_json(result.variables), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    print(f"OK: {args.input} -> {output_path}")
    if result.variables:
        print(f"  variables detected: {len(result.variables)}")
        if not args.no_vars_json:
            print(f"  default values:     {vars_json_path}")
    if result.images:
        print(f"  images extracted:   {len(result.images)} -> {assets_dir_abs}")

    if not args.quiet and result.warnings:
        print(f"  warnings ({len(result.warnings)}):", file=sys.stderr)
        for w in sorted(set(result.warnings)):
            print(f"    - {w}", file=sys.stderr)

    if args.compile:
        _try_compile(output_path)

    return 0


def _try_compile(typ_path: Path) -> None:
    try:
        proc = subprocess.run(
            ["typst", "compile", str(typ_path)],
            capture_output=True, text=True, timeout=120,
        )
    except FileNotFoundError:
        print(
            "  (--compile) could not find the 'typst' binary in PATH; "
            "install it from https://github.com/typst/typst to generate the PDF.",
            file=sys.stderr,
        )
        return
    except Exception as exc:  # noqa: BLE001
        print(f"  (--compile) error running typst: {exc}", file=sys.stderr)
        return

    if proc.returncode == 0:
        pdf_path = typ_path.with_suffix(".pdf")
        print(f"  PDF generated: {pdf_path}")
    else:
        print("  (--compile) typst reported errors while compiling:", file=sys.stderr)
        print(proc.stderr or proc.stdout, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
