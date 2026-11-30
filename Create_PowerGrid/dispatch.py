"""Generation dispatch of a built OTG model (port of the original Set_gen_secenario scripts).

Rule (same as the scenario script used for the DEC&DEP model of the paper):
  * nuclear units at a fixed capacity factor (default 0.9);
  * solar / wind / storage (static generators) at a fixed capacity factor (default 0.2 / 0.3 / 0);
  * the remaining synchronous units cover the rest of the load:
      - mode 'proportional' (default, reproducible): the same loading factor for every unit;
      - mode 'random': a random loading factor per unit, as in the original script
        (uniform in [0, 2f] or [2f-1, 1] around the mean factor f), with a seed for reproducibility.
The pure part (compute_dispatch) has no PowerFactory dependency; apply_dispatch() sets pgini.

    py -3.10 Create_PowerGrid/dispatch.py <ProjectName> [--mode proportional|random] [--seed 0]
"""
from __future__ import annotations

import numpy as np
import pandas as pd

NUCLEAR = {"nuc", "nuclear"}
FIXED_CF_DEFAULT = {"pv": 0.2, "wgen": 0.3, "stor": 0.0, "othg": 0.0}
# PowerFactory reports full category names; map them to the short codes used by Create_grid
CATEGORY_ALIASES = {"photovoltaic": "pv", "solar": "pv", "wind": "wgen", "storage": "stor",
                    "others": "othg", "other": "othg", "nuclear": "nuc"}


def compute_dispatch(units: pd.DataFrame, total_load_mw: float, nuclear_cf: float = 0.9,
                     fixed_cf: dict | None = None, mode: str = "proportional", seed: int | None = 0) -> pd.Series:
    """Active-power set-point (MW, whole plant) of each unit.

    units: DataFrame with columns CAPACITY_MW (rating of the plant = sgn * ngnum),
    CATEGORY (PowerFactory cCategory: gas, coal, oil, nuc, hydr, bgas, pv, wgen, stor, othg)
    and STATIC (True for ElmGenstat).
    """
    fixed_cf = {**FIXED_CF_DEFAULT, **(fixed_cf or {})}
    cap = units["CAPACITY_MW"].astype(float)
    cat = units["CATEGORY"].astype(str).str.lower().map(lambda c: CATEGORY_ALIASES.get(c, c))
    p = pd.Series(0.0, index=units.index)

    nuc = cat.isin(NUCLEAR)
    p[nuc] = nuclear_cf * cap[nuc]
    static = units["STATIC"].astype(bool) & ~nuc
    p[static] = cap[static] * cat[static].map(lambda c: fixed_cf.get(c, 0.0))

    flex = ~nuc & ~static
    residual = total_load_mw - p.sum()
    cap_flex = cap[flex].sum()
    if cap_flex <= 0 or residual <= 0:
        return p
    f = min(residual / cap_flex, 1.0)
    if mode == "proportional":
        p[flex] = f * cap[flex]
    elif mode == "random":
        rng = np.random.default_rng(seed)
        lo, hi = (0.0, 2 * f) if f <= 0.5 else (2 * f - 1, 1.0)
        r = rng.uniform(lo, hi, flex.sum())
        p[flex] = r * cap[flex]
    else:
        raise ValueError(f"Unknown mode '{mode}'")
    return p


def apply_dispatch(app, mode: str = "proportional", seed: int | None = 0, nuclear_cf: float = 0.9,
                   fixed_cf: dict | None = None) -> pd.DataFrame:
    """Read generators and loads of the active PowerFactory project and set pgini (per machine)."""
    syms = app.GetCalcRelevantObjects("*.ElmSym")
    stats = app.GetCalcRelevantObjects("*.ElmGenstat")
    loads = app.GetCalcRelevantObjects("*.ElmLod")
    total_load = sum(ld.plini * (ld.scale0 or 1) for ld in loads if not ld.outserv)
    rows = []
    for g in syms:
        sgn = g.typ_id.sgn if g.typ_id is not None else 0.0
        rows.append({"OBJ": g, "CAPACITY_MW": sgn * g.ngnum, "CATEGORY": g.cCategory, "STATIC": False, "N": g.ngnum})
    for g in stats:
        rows.append({"OBJ": g, "CAPACITY_MW": g.sgn * g.ngnum, "CATEGORY": g.cCategory, "STATIC": True, "N": g.ngnum})
    units = pd.DataFrame(rows)
    units["P_MW"] = compute_dispatch(units, total_load, nuclear_cf, fixed_cf, mode, seed)
    for _, u in units.iterrows():
        u["OBJ"].pgini = float(u["P_MW"]) / max(int(u["N"]), 1)
        u["OBJ"].qgini = 0.0
    app.PrintInfo(f"Dispatch ({mode}): load {total_load:.0f} MW, generation {units.P_MW.sum():.0f} MW")
    return units.drop(columns="OBJ")


if __name__ == "__main__":
    import argparse
    import os
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from opensource_transmission_network.config import POWERFACTORY_INSTALL_PATH, POWERFACTORY_PYTHON_VERSION

    sys.path.append(os.path.join(POWERFACTORY_INSTALL_PATH, "Python", POWERFACTORY_PYTHON_VERSION))
    import powerfactory as pf

    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--mode", choices=["proportional", "random"], default="proportional")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--nuclear-cf", type=float, default=0.9)
    ap.add_argument("--solar-cf", type=float, default=0.2)
    a = ap.parse_args()
    app = pf.GetApplicationExt()
    if app is None or app.ActivateProject(a.project) != 0:
        raise SystemExit(f"Cannot open project {a.project}")
    if app.GetActiveStudyCase() is None:
        cases = app.GetProjectFolder("study").GetContents("*.IntCase", 1)
        if cases:
            cases[0].Activate()
    out = apply_dispatch(app, a.mode, a.seed, a.nuclear_cf, {"pv": a.solar_cf})
    ldf = app.GetFromStudyCase("ComLdf")
    ldf.iopt_net = 2
    print(out.groupby("CATEGORY").P_MW.sum().round(0).to_string())
    print("DC load flow:", "ok" if ldf.Execute() == 0 else "failed")
