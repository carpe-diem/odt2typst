from odt2typst.utils import (
    dedupe_identifier,
    escape_typst,
    odf_length_to_typst,
    slugify_identifier,
    typst_string,
)
from odt2typst.variables import VariableRegistry, VarKind


def test_escape_typst_basic():
    assert escape_typst("Hello *world*") == "Hello \\*world\\*"
    assert escape_typst("50% #done") == "50% \\#done"
    assert escape_typst("") == ""


def test_typst_string_quotes_and_escapes():
    assert typst_string('He said "hi"') == '"He said \\"hi\\""'


def test_odf_length_to_typst():
    assert odf_length_to_typst("0.5in") == "0.5in"
    assert odf_length_to_typst("21cm") == "21cm"
    assert odf_length_to_typst(None) is None
    assert odf_length_to_typst("garbage") is None


def test_slugify_identifier():
    assert slugify_identifier("$description_of_property") == "description_of_property"
    assert slugify_identifier("@policy_number") == "policy_number"
    assert slugify_identifier("Loss Payee Name") == "loss_payee_name"
    assert slugify_identifier("2nd Insured").startswith("v_")


def test_dedupe_identifier():
    used = {"foo"}
    assert dedupe_identifier("foo", used) == "foo_2"
    assert "foo_2" in used
    assert dedupe_identifier("bar", used) == "bar"


def test_variable_registry_checkbox_detection():
    reg = VariableRegistry()
    v1 = reg.declare("$is_loss_payable", "\u2610")  # unchecked ballot box
    assert v1.kind is VarKind.BOOLEAN
    assert v1.default_value is False

    v2 = reg.declare("$policy_number", "[Policy Number]")
    assert v2.kind is VarKind.STRING
    assert v2.default_value == "[Policy Number]"


def test_variable_registry_dedupe_by_odf_name():
    reg = VariableRegistry()
    v1 = reg.declare("@policy_number", "[Policy Number]")
    v2 = reg.declare("@policy_number", "some other value seen later in the body")
    assert v1 is v2
    assert len(reg.all()) == 1


def test_variable_registry_overrides_by_identifier_or_odf_name():
    reg = VariableRegistry()
    reg.declare("@policy_number", "[Policy Number]")
    reg.declare("$is_loss_payable", "\u2610")

    reg.apply_overrides({"policy_number": "POL-123", "$is_loss_payable": "true"})

    by_name = {v.odf_name: v for v in reg.all()}
    assert by_name["@policy_number"].default_value == "POL-123"
    assert by_name["$is_loss_payable"].default_value is True
