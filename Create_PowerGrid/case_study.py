"""Inputs of each case study: where the OSM network export and the equipment
tables live. No PowerFactory dependency.

Case studies
  DE   Duke Energy Carolinas & Duke Energy Progress (DEC&DEP) - network of the OTG paper
  PJM  PJM Interconnection

The network CSVs are produced by notebooks/1.05.* (OSM pipeline) or downloaded
from Zenodo (see README) into data/processed/OSM/<folder>/.
"""
from opensource_transmission_network.config import PROJ_ROOT

ELEMENTS_DIR = PROJ_ROOT / "data" / "elements"
OSM_DIR = PROJ_ROOT / "data" / "processed" / "OSM"

CASES = {
    "DE": {
        "folder": "DE-merge-towers-lwcc",
        "area_column": "PUMA_ID",
        "tow_file": "TypTow.csv",
        "con_file": "TypCon.csv",
        "areas_file": "Areas_PUMA_DE.csv",
    },
    "PJM": {
        "folder": "PJM",
        "area_column": "PJM_Zone_with_Boundary",
        "tow_file": "TypTowPJM.csv",
        "con_file": "TypConPJM.csv",
        "areas_file": "PJM_Area_20.csv",
    },
}


def resolve_case_study_inputs(case_study: str) -> dict:
    """Paths and options that Create_grid.py needs for a case study."""
    if case_study not in CASES:
        raise ValueError(f"Unknown case_study '{case_study}', expected one of {sorted(CASES)}")
    c = CASES[case_study]
    data_dir = OSM_DIR / c["folder"]
    return {
        "data_dir": data_dir,
        "loader_args": {
            "nodes_path": data_dir / "nodes.csv",
            "lines_path": data_dir / "lines.csv",
            "transformers_path": data_dir / "transformers.csv",
            "generators_path": data_dir / "generators.csv",
            "demand_path": data_dir / "demand.csv",
            "area_column": c["area_column"],
        },
        "tr2w_file": ELEMENTS_DIR / "TypTr2.csv",
        "tr3w_file": ELEMENTS_DIR / "TypTr3.csv",
        "tow_file": ELEMENTS_DIR / c["tow_file"],
        "con_file": ELEMENTS_DIR / c["con_file"],
        "sym_file": ELEMENTS_DIR / "TypSym.csv",
        "lod_file": ELEMENTS_DIR / "TypLod.csv",
        "lne_file": ELEMENTS_DIR / "TypLne.csv",
        "owner_file": ELEMENTS_DIR / "Owners.csv",
        "areas_file": ELEMENTS_DIR / c["areas_file"],
        "manual_lines_file": ELEMENTS_DIR / f"ManualLines_{case_study}.csv",
        "external_grids_file": ELEMENTS_DIR / f"ExternalGrids_{case_study}.csv",
        "vgen": 16.5,
    }
