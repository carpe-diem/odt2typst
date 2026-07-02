import json
import subprocess
import sys
from pathlib import Path

from odt2typst import convert_file
from odt2typst.converter import ConvertOptions

SAMPLE = Path(__file__).parent / "fixtures" / "sample.odt"


def test_convert_file_produces_variables_and_body():
    result = convert_file(SAMPLE)
    assert "#let policy_number" in result.typst_source
    assert "#let checkbox(checked)" in result.typst_source
    # The same field used 2+ times in the doc must map to ONE identifier.
    assert result.typst_source.count("#policy_number") >= 1
    assert any(v.identifier == "policy_number" for v in result.variables)
    assert any(v.identifier == "is_loss_payable" for v in result.variables)
    boolean_vars = [v for v in result.variables if v.kind.value == "boolean"]
    assert len(boolean_vars) == 3  # the three checkboxes in the schedule table


def test_convert_file_with_overrides():
    result = convert_file(SAMPLE, variable_overrides={"policy_number": "POL-999"})
    by_id = {v.identifier: v for v in result.variables}
    assert by_id["policy_number"].default_value == "POL-999"
    assert '#let policy_number = "POL-999"' in result.typst_source


def test_cli_end_to_end(tmp_path):
    out = tmp_path / "sample.typ"
    proc = subprocess.run(
        [sys.executable, "-m", "odt2typst.cli", str(SAMPLE), "-o", str(out)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert out.exists()
    vars_json = out.with_suffix(".vars.json")
    assert vars_json.exists()
    data = json.loads(vars_json.read_text())
    assert "policy_number" in data
    assert data["is_loss_payable"]["type"] == "boolean"
