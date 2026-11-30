"""Recompute DFAX in PowerFactory with the method of Create_PowerGrid/DFAX.py (DC load flow,
finite injection at each PV cluster, absorbed by the load-flow balancing machine).

Used to check that dfax_montecarlo.py reproduces PowerFactory on the *current* state of the
project. Output: results/dfax_pf_recomputed.csv (lines x clusters, in %).

    py -3.10 validation/dfax_pf_recompute.py --project DukeEnergy_OSM_MT_lwcc
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DFAX_DIR = ROOT / "validation" / "benchmark"
PF_PYTHON = r"C:\Program Files\DIgSILENT\PowerFactory 2023 SP3\Python\3.10"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", default=str(ROOT / "validation" / "results" / "dfax_pf_recomputed.csv"))
    args = ap.parse_args()
    sys.path.insert(0, PF_PYTHON)
    import pandas as pd
    import powerfactory as pf

    app = pf.GetApplicationExt()
    if app.ActivateProject(args.project) != 0:
        raise SystemExit(f"Project not found: {args.project}")
    if app.GetActiveStudyCase() is None:  # a freshly activated project may have no active study case
        cases = app.GetProjectFolder('study').GetContents('*.IntCase', 1)
        if cases:
            cases[0].Activate()
    for net in app.GetProjectFolder('netdat').GetContents('*.ElmNet', 1):
        net.Activate()
    gens = pd.read_csv(DFAX_DIR / "Cluster_gen.csv")
    lines_df = pd.read_csv(DFAX_DIR / "Cluster_lin.csv")
    all_lines = {l.loc_name: l for l in app.GetCalcRelevantObjects("*.ElmLne")}
    lines = [all_lines[n] for n in lines_df["loc_name"] if n in all_lines]
    ldf = app.GetFromStudyCase("ComLdf")
    ldf.iopt_net = 2
    ldf.Execute()
    p0 = {l.loc_name: l.GetAttribute("m:P:bus1") for l in lines}
    out = pd.DataFrame(index=[l.loc_name for l in lines], dtype=float)
    for _, g in gens.iterrows():
        objs = app.GetCalcRelevantObjects(g["loc_name"] + ".ElmGenstat") or \
            app.GetCalcRelevantObjects(g["loc_name"] + ".ElmSym")
        if not objs:
            print("not found:", g["loc_name"])
            continue
        gen, dp = objs[0], float(g["Power"])
        gen.pgini += dp
        ldf.Execute()
        out[g["loc_name"]] = [(l.GetAttribute("m:P:bus1") - p0[l.loc_name]) / dp * 100 for l in lines]
        gen.pgini -= dp
    ldf.Execute()
    out.index.name = "Line_ID"
    out.to_csv(args.out)
    print(out.round(2).to_string())


if __name__ == "__main__":
    main()
