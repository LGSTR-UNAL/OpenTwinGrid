from Create_PowerGrid import case_study


def test_de_case_points_at_paper_network_and_duke_tables():
    r = case_study.resolve_case_study_inputs("DE")
    assert r["data_dir"].name == "DE-merge-towers-lwcc"
    assert r["loader_args"]["nodes_path"].name == "nodes.csv"
    assert r["loader_args"]["area_column"] == "PUMA_ID"
    assert r["tow_file"].name == "TypTow.csv" and r["con_file"].name == "TypCon.csv"
    assert r["areas_file"] == case_study.ELEMENTS_DIR / "Areas_PUMA_DE.csv"
    assert r["vgen"] == 16.5


def test_pjm_case_uses_pjm_tables_and_zones():
    r = case_study.resolve_case_study_inputs("PJM")
    assert r["tow_file"].name == "TypTowPJM.csv"
    assert r["loader_args"]["area_column"] == "PJM_Zone_with_Boundary"


def test_all_equipment_tables_exist():
    for case in case_study.CASES:
        r = case_study.resolve_case_study_inputs(case)
        for key in ("tr2w_file", "tr3w_file", "tow_file", "con_file", "sym_file", "lod_file", "lne_file", "owner_file", "areas_file"):
            assert r[key].exists(), r[key]


def test_unknown_case_study_is_rejected():
    try:
        case_study.resolve_case_study_inputs("Wakanda")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "Wakanda" in str(e)
