"""One-off, manual smoke test for the OTG PowerFactory
plumbing (grid_builders.py's build_sites/build_transformers/build_lines/
build_generators), run against a real, licensed PowerFactory session.

NOT part of the pytest suite - like Create_PowerGrid/test_line_gpscoord.py,
this needs a live PowerFactory install + license and imports the real
`powerfactory` COM module, which only exists inside a PowerFactory
installation's own Python (3.10) environment. Run manually with:

    py -3.10 Create_PowerGrid/pf_smoke_test.py

(run from the repository root, so the relative sys.path entries below
resolve correctly)

What it does: creates a throwaway PowerFactory project ('SmokeTest_Network')
with a tiny synthetic 3-substation / 1-line / 1-transformer / 1-generator
network - plus a real Area and a real Owner assigned, to exercise that path
too - using the DE case equipment type library
(TypTr2/TypSym/TypTowPJM/TypConPJM/Owners/PJM_Area_20 already on disk under
data/elements/, resolved via Create_PowerGrid.case_study so this always
matches what Create_grid.py itself loads for case_study='DE').
Then reads every created object back and prints counts/names to confirm
build_*() actually works end to end against a live PowerFactory session.

The project is deliberately left in place (not deleted, not closed) at the
end, specifically so it can be opened and reviewed afterward from the
normal PowerFactory GUI (Project 'SmokeTest_Network').

Known wrinkle, not fixed here (pre-existing in Create_grid.py, predates
this test): create2WTransformer()/create_gen() read a module-level
`library` global instead of receiving it as a parameter (create_line()
does receive `library` as a parameter, but reads `cond` as a global
instead), and log_info()/log_warn()/log_error() read a module-level `app`
global. These globals are only ever assigned inside Create_grid.py's own
`if __name__ == "__main__":` block, so when Create_grid.py is *imported*
(as this script does, via Step 0's refactor) rather than run directly,
they're never set automatically. `app` ends up set anyway, as a side
effect of `from functions_grid import *` (functions_grid.py connects to
PowerFactory at its own import time). `library`/`cond` are patched onto
the imported Create_grid module explicitly below, right after they're
created - the minimal fix that doesn't require touching Create_grid.py
again beyond Step 0's mechanical wrap.
"""
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CREATE_POWERGRID_DIR = Path(__file__).resolve().parent

sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(CREATE_POWERGRID_DIR))

from opensource_transmission_network.config import POWERFACTORY_INSTALL_PATH  # noqa: E402

sys.path.append(os.path.join(POWERFACTORY_INSTALL_PATH, "Python", "3.10"))
os.environ['PATH'] = POWERFACTORY_INSTALL_PATH + ';' + os.environ['PATH']

import pandas as pd  # noqa: E402
import powerfactory as pf  # noqa: E402

from Create_PowerGrid.case_study import resolve_case_study_inputs  # noqa: E402
from Create_PowerGrid.grid_builders import (  # noqa: E402
    build_generators,
    build_lines,
    build_sites,
    build_transformers,
)

PRJ_NAME = "SmokeTest_Network"
GRD_NAME = "SmokeTest_Grid"
VMIN = 1.0  # kV - low threshold so 16.5kV isn't filtered out
VGEN = 16.5  # matches TypSym.csv entries (ugn=16.5)
TOL_NODE = 0.02

# A real Area (PJM_Area_20.csv) and a real Owner (Owners.csv, matched by
# substring against its 'desc' column) - both already on disk -
# so pArea/pOwner get genuinely resolved, not just warned-and-skipped.
TEST_AREA = "AE"
TEST_OWNER_DESC = "Duke Energy Carolinas"  # substring of DEC's desc in Owners.csv


def build_synthetic_data():
    """3 nodes / 1 line / 1 transformer(-pair site) / 1 generator, all at
    115kV except node C's second, 16.5kV generator-hosting bus."""
    nodes = pd.DataFrame([
        {
            "NODE_ID": "SMK_A", "NAME": "Smoke Sub A", "LAT": 35.50, "LON": -78.60,
            "VOLTAGE": "115", "VOLTAGE_KV": 115.0, "DEGREE": 1, "AREA": TEST_AREA,
        },
        {
            "NODE_ID": "SMK_B", "NAME": "Smoke Sub B", "LAT": 35.55, "LON": -78.55,
            "VOLTAGE": "115", "VOLTAGE_KV": 115.0, "DEGREE": 1, "AREA": TEST_AREA,
        },
        {
            "NODE_ID": "SMK_C", "NAME": "Smoke Sub C", "LAT": 35.52, "LON": -78.65,
            "VOLTAGE": "115;16.5", "VOLTAGE_KV": 115.0, "DEGREE": 2, "AREA": TEST_AREA,
        },
    ])

    lines = pd.DataFrame([
        {
            "LINE_ID": "SMK_L1", "NAME": "Smoke Line A-B", "FROM_NODE": "SMK_A", "TO_NODE": "SMK_B",
            "VOLTAGE": "115", "LENGTH_M": 5000.0, "STATUS": "IN SERVICE",
            "OWNER": TEST_OWNER_DESC,
            "geometry": "LINESTRING (-78.60 35.50, -78.55 35.55)",
        },
    ])

    generators = pd.DataFrame([
        {
            "NODE_ID": "SMK_C", "NAME": "Smoke Hydro Gen", "FUEL_TYPE": "HYDRO",
            "CAPACITY_MW": 1.0, "LAT": 35.52, "LON": -78.65,
            "geometry": "POINT (-78.65 35.52)",
        },
    ])

    return nodes, lines, generators


def main():
    case_inputs = resolve_case_study_inputs("DE")

    tr2w = pd.read_csv(case_inputs["tr2w_file"])
    tow = pd.read_csv(case_inputs["tow_file"])
    cond = pd.read_csv(case_inputs["con_file"])
    sym = pd.read_csv(case_inputs["sym_file"])
    lne = pd.read_csv(case_inputs["lne_file"])
    owners = pd.read_csv(case_inputs["owner_file"])
    areas = pd.read_csv(case_inputs["areas_file"])

    print("=== Connecting to PowerFactory ===")
    app = pf.GetApplication()
    app.ClearOutputWindow()
    print(f"Connected: {app}")

    # Import Create_grid AFTER connecting, so its own (redundant but
    # harmless) sys.path/GetApplication() setup has a live app to reuse -
    # this is also what makes `Create_grid.app` end up set (via
    # `from functions_grid import *`, since functions_grid.py calls
    # pf.GetApplication() itself at import time).
    import Create_grid

    result = app.ActivateProject(PRJ_NAME)
    if result:
        proj = app.CreateProject(PRJ_NAME, GRD_NAME)
        print(f"Project created: {proj.loc_name}")
    else:
        proj = app.GetActiveProject()
        proj.Delete()
        proj = app.CreateProject(PRJ_NAME, GRD_NAME)
        print(f"Existing project replaced: {proj.loc_name}")

    library = app.GetProjectFolder("equip")
    net_data = app.GetProjectFolder("netdat")
    net = net_data.GetChildren(0, GRD_NAME)[0]
    owner_folder = net_data.GetChildren(0, "Owners")[0]
    area_folder = net_data.GetChildren(0, "Areas")[0]

    # See module docstring: create2WTransformer()/create_gen() read
    # `library` as a module-level global (not a parameter); create_line()
    # reads `cond` the same way. Only set here, since Create_grid.py is
    # imported (not run as __main__), where they'd normally be assigned.
    Create_grid.library = library
    Create_grid.cond = cond

    from functions_grid import set_parameters_elm
    set_parameters_elm("TypTr2", tr2w)
    set_parameters_elm("TypCon", cond)
    set_parameters_elm("TypTow", tow)
    set_parameters_elm("TypSym", sym)
    set_parameters_elm("TypLne", lne)
    set_parameters_elm("ElmOwner", owners, "netdat", "Owners")
    set_parameters_elm("ElmArea", areas, "netdat", "Areas")
    print("Equipment/Owners/Areas registered")

    nodes_df, lines_df, generators_df = build_synthetic_data()

    print("\n=== Creating Sites ===")
    nodes_data_find = build_sites(net, area_folder, nodes_df, VMIN, geo_flag=True)
    print(f"Sites created: {len(nodes_data_find)} -> {list(nodes_data_find['NAME'])}")

    print("\n=== Creating Transformer(s) ===")
    # Empty on purpose (no real PARATEC/HFLDI transformer records for this
    # synthetic node) - but count_matching_transformers() still needs these
    # columns to exist so build_transformers() can filter/compare on them.
    empty_transformers = pd.DataFrame(columns=["NODE_ID", "VOLTAGE_PRIMARY", "VOLTAGE_SECONDARY"])
    num_tr = 0
    for site_key, site_row in nodes_data_find.iterrows():
        site = site_row["SITE_OBJ"]
        node_id = site_key.replace("ST_", "", 1)
        subs = site.GetChildren(0, "*.ElmSubstat")
        if len(subs) == 2:
            bus1 = subs[0].GetChildren(0, "*.ElmTerm")[0]
            bus2 = subs[1].GetChildren(0, "*.ElmTerm")[0]
            if bus1.uknom > bus2.uknom:
                build_transformers(site, bus1, bus2, empty_transformers, node_id, tr2w, Create_grid.create2WTransformer)
            else:
                build_transformers(site, bus2, bus1, empty_transformers, node_id, tr2w, Create_grid.create2WTransformer)
            num_tr += 1
    print(f"Transformer-hosting sites processed: {num_tr}")

    print("\n=== Creating Line(s) ===")
    build_lines(net, library, nodes_data_find, lines_df, owners, owner_folder, cond, tow, VMIN,
                Create_grid.create_line, Create_grid.find_sub, Create_grid.find_bus,
                Create_grid.create_cubSW, Create_grid.find_owner, TOL_NODE)

    print("\n=== Creating Generator(s) ===")
    build_generators(net, nodes_data_find, generators_df, sym, VGEN, Create_grid.create_gen, tr2w, Create_grid.create2WTransformer)

    print("\n=== Verification ===")
    sites = net.GetContents("*.ElmSite", 1)
    substats = net.GetContents("*.ElmSubstat", 1)
    buses = net.GetContents("*.ElmTerm", 1)
    lines_created = net.GetContents("*.ElmLne", 1)
    trafos = net.GetContents("*.ElmTr2", 1)
    gens = net.GetContents("*.ElmSym", 1) + net.GetContents("*.ElmGenStat", 1)

    print(f"ElmSite:    {len(sites)} -> {[s.loc_name for s in sites]}")
    print(f"ElmSubstat: {len(substats)} -> {[s.loc_name for s in substats]}")
    print(f"ElmTerm:    {len(buses)} -> {[(b.loc_name, b.uknom) for b in buses]}")
    print(f"ElmLne:     {len(lines_created)} -> {[l.loc_name for l in lines_created]}")
    for l in lines_created:
        print(f"  {l.loc_name}: bus1={l.bus1}, bus2={l.bus2}, pOwner={l.GetAttribute('pOwner')}, typ_id={l.typ_id}")
    print(f"ElmTr2:     {len(trafos)} -> {[t.loc_name for t in trafos]}")
    for t in trafos:
        print(f"  {t.loc_name}: typ_id={t.typ_id}, ntnum={t.ntnum}")
    print(f"Generators: {len(gens)} -> {[g.loc_name for g in gens]}")
    for g in gens:
        print(f"  {g.loc_name}: typ_id={g.typ_id}, bus1={g.bus1}")

    areas_assigned = [s.loc_name for s in substats if s.pArea]
    print(f"\nSubstations with pArea assigned: {len(areas_assigned)} -> {areas_assigned}")

    ok = (
        len(sites) == 3 and len(buses) == 4 and len(lines_created) == 1
        and len(trafos) == 1 and len(gens) == 1 and len(areas_assigned) > 0
        and all(l.GetAttribute('pOwner') for l in lines_created)
    )
    print("\n=== RESULT:", "PASS" if ok else "FAIL - see counts above", "===")
    print(f"Project '{PRJ_NAME}' left open in PowerFactory's project database for manual review.")


if __name__ == "__main__":
    main()
