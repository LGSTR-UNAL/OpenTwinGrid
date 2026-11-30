import pandas as pd
import pytest

from Create_PowerGrid import grid_logic


def test_clean_str_replaces_invalid_characters_and_prefixes_leading_digit():
    assert grid_logic.clean_str("115-KV Sub, A&B") == "N_115_KV_Sub__A&B"
    assert grid_logic.clean_str("1ST_SUB") == "N_1ST_SUB"


def test_parse_numbers_returns_unique_sorted_descending():
    assert grid_logic.parse_numbers("[115.0, 115.0, 230.0]") == [230.0, 115.0]


def test_parse_numbers_returns_empty_for_missing_input():
    assert grid_logic.parse_numbers(None) == []
    assert grid_logic.parse_numbers("") == []


def test_parse_numbers_all_keeps_duplicates_sorted_descending():
    assert grid_logic.parse_numbers_all("115.0;115.0;230.0") == [230.0, 115.0, 115.0]


def test_check_field_classifies_value_kind():
    assert grid_logic.check_field(None) == "NaN"
    assert grid_logic.check_field("") == "Empty"
    assert grid_logic.check_field("3") == "Number"
    assert grid_logic.check_field("abc") == "String"
    assert grid_logic.check_field(3.0) == "Number"


def test_check_wires_splits_and_maps_known_values():
    wire_nums, values = grid_logic.check_wires("single;double;triple;quad")
    assert wire_nums == [1, 2, 3, 4]
    assert values == ["single", "double", "triple", "quad"]


def test_check_wires_defaults_unknown_value_to_single():
    wire_nums, values = grid_logic.check_wires("mystery")
    assert wire_nums == [1]
    assert values == ["mystery"]


def test_check_wires_returns_empty_for_missing_input():
    assert grid_logic.check_wires(None) == []
    assert grid_logic.check_wires(3.0) == []


@pytest.mark.parametrize(
    "wire,expected",
    [("single", 1), ("double", 2), ("triple", 3), ("quad", 4), ("mystery", 1)],
)
def test_wire2num_maps_descriptor_to_count(wire, expected):
    assert grid_logic.wire2num(wire) == expected


def test_wires_check_vs_v_forces_quad_at_765kv():
    assert grid_logic.wires_check_vs_V(["single"], [765]) == ["quad"]


def test_wires_check_vs_v_forces_at_least_triple_at_500kv():
    assert grid_logic.wires_check_vs_V(["single"], [500]) == ["triple"]
    assert grid_logic.wires_check_vs_V(["quad"], [500]) == ["quad"]


def test_wires_check_vs_v_leaves_other_voltages_unchanged():
    assert grid_logic.wires_check_vs_V(["single"], [230]) == ["single"]


def test_compute_line_circuit_features_defaults_when_all_fields_missing():
    circuits, cables, wires = grid_logic.compute_line_circuit_features(
        voltage_field="230", circuits_field=None, cables_field=None, wires_field=None, vmin=99.0
    )
    assert circuits == [1]
    assert cables == [3]
    assert wires == ["single"]


def test_compute_line_circuit_features_uses_numeric_circuits_and_cables():
    circuits, cables, wires = grid_logic.compute_line_circuit_features(
        voltage_field="230", circuits_field="2", cables_field="6", wires_field=None, vmin=99.0
    )
    assert circuits == [2]
    assert cables == [6]


def test_compute_line_circuit_features_uses_wire_descriptor_string():
    circuits, cables, wires = grid_logic.compute_line_circuit_features(
        voltage_field="230", circuits_field="1", cables_field=None, wires_field="double", vmin=99.0
    )
    assert wires == ["double"]
    assert cables == [circuits[0] * 3 * 2]


def test_compute_line_circuit_features_splits_across_multiple_voltage_levels():
    circuits, cables, wires = grid_logic.compute_line_circuit_features(
        voltage_field="230;230;115", circuits_field=None, cables_field=None, wires_field=None, vmin=99.0
    )
    assert len(circuits) == 2  # two distinct voltage levels above vmin: 230, 115
    assert circuits[0] == 2  # two 230kV circuits sharing the same voltage
    assert circuits[1] == 1


def test_compute_line_circuit_features_forces_wires_for_500kv():
    circuits, cables, wires = grid_logic.compute_line_circuit_features(
        voltage_field="500", circuits_field=None, cables_field=None, wires_field=None, vmin=99.0
    )
    assert wires == ["triple"]


def test_select_substation_voltage_levels_drops_levels_below_vmin():
    assert grid_logic.select_substation_voltage_levels("[230.0, 115.0, 34.5]", vmin=99.0) == [230.0, 115.0]


def test_select_substation_voltage_levels_returns_empty_when_all_below_vmin():
    assert grid_logic.select_substation_voltage_levels("[34.5]", vmin=99.0) == []


def test_count_matching_transformers_counts_rows_at_voltage_pair():
    transformers_at_node = pd.DataFrame(
        {"VOLTAGE_PRIMARY": [110000.0, 110000.0, 230000.0], "VOLTAGE_SECONDARY": [13200.0, 13200.0, 110000.0]}
    )
    assert grid_logic.count_matching_transformers(transformers_at_node, 110.0, 13.2) == 2


def test_count_matching_transformers_returns_zero_without_a_match():
    transformers_at_node = pd.DataFrame({"VOLTAGE_PRIMARY": [230000.0], "VOLTAGE_SECONDARY": [110000.0]})
    assert grid_logic.count_matching_transformers(transformers_at_node, 110.0, 13.2) == 0


def test_count_matching_transformers_returns_zero_for_empty_dataframe():
    transformers_at_node = pd.DataFrame({"VOLTAGE_PRIMARY": [], "VOLTAGE_SECONDARY": []})
    assert grid_logic.count_matching_transformers(transformers_at_node, 110.0, 13.2) == 0


def test_select_generator_model_maps_known_fuel_type():
    gen_models = pd.DataFrame(
        {"fuel_type": ["HYDRO", "SOLAR"], "TypeModel": ["ElmSym", "ElmGenStat"], "gtype": ["hydr", "pv"]}
    )
    assert grid_logic.select_generator_model("HYDRO", gen_models) == ("ElmSym", "hydr")


def test_select_generator_model_defaults_unknown_fuel_type_to_elmsym():
    gen_models = pd.DataFrame({"fuel_type": ["HYDRO"], "TypeModel": ["ElmSym"], "gtype": ["hydr"]})
    assert grid_logic.select_generator_model("UNKNOWN_FUEL", gen_models) == ("ElmSym", "othg")
