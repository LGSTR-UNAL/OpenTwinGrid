import pandas as pd

from Create_PowerGrid.grid_logic import select_line_type

COND = pd.DataFrame({
    "loc_name": ["C_p_230kV_parakeet ", "SW_230kV_OPGW", "C_p_115kV_flicker", "C_p_115kV_flicker_2w", "C_p_500kV_peackoc"],
    "e:ncsub": [2, 1, 1, 2, 4],
    "desc": ["Parakeet", "OPGW", "Flicker", "Flicker 2w", "Peacock"],
})
TOW = pd.DataFrame({
    "loc_name": ["T_230kV", "T_230kV_2cir", "T_115kV", "T_115kV_2cir", "T_115kV_2cir_2wire", "T_500kV"],
    "nlcir": [1, 2, 1, 2, 2, 1],
    "pcond_c": ["C_p_230kV_parakeet", "[C_p_230kV_parakeet;C_p_230kV_parakeet]", "C_p_115kV_flicker",
                "[C_p_115kV_flicker;C_p_115kV_flicker]", "[C_p_115kV_flicker_2w;C_p_115kV_flicker_2w]", "C_p_500kV_peackoc"],
})


def test_typical_bundle_used_when_table_has_no_variant():
    # OSM tags 230 kV as 'single' but the table only has the 2-conductor bundle
    tow, cond, typical = select_line_type(COND, TOW, 230, 1, 1)
    assert (tow, cond, typical) == ("T_230kV", "C_p_230kV_parakeet", True)


def test_tagged_bundle_used_when_table_has_variant():
    tow, cond, typical = select_line_type(COND, TOW, 115, 2, 2)
    assert (tow, cond, typical) == ("T_115kV_2cir_2wire", "C_p_115kV_flicker_2w", False)


def test_falls_back_to_tower_by_voltage_and_circuits():
    # 2-conductor variant exists, but no single-circuit tower carries it
    tow, cond, typical = select_line_type(COND, TOW, 115, 1, 2)
    assert tow == "T_115kV" and typical


def test_more_than_two_circuits_use_double_circuit_tower():
    tow, _, _ = select_line_type(COND, TOW, 230, 4, 1)
    assert tow == "T_230kV_2cir"


def test_unknown_voltage_returns_none():
    assert select_line_type(COND, TOW, 345, 1, 1)[0] is None
