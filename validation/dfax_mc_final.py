"""Monte Carlo of line-parameter uncertainty on the *final* DFAX definition.

Same definition as dfax_system_contingency.py (used for Fig. 11 and Table X):
  DC, generation-proportional sink, per circuit, worst system contingency k* of each facility
  (k* identified on the base model and kept fixed, as in a utility study).
Perturbations per sample (same as dfax_montecarlo.py):
  systematic per tower type : phase spacing x U(1-s, 1+s); with prob. p_cal the conductor moves
                              one standard ACSR size up or down
  individual per line       : phase spacing x U(1-l, 1+l); with prob. p_b the bundle changes by +-1

    python validation/dfax_mc_final.py --samples 1000
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from dfax_montecarlo import DCModel, ReactanceModel
from dfax_regenerate import MONITORED, POI, bus_node

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "validation" / "results"
DUKE = ROOT / "validation" / "benchmark" / "Line_cluster_DFAX.csv"


def solve(model, x, rhs):
    m = model.active & model.in_island[model.f] & model.in_island[model.t]
    f, t, b = model.f[m], model.t[m], 1.0 / x[m]
    keep = np.where(model.in_island & (np.arange(model.n) != model.slack))[0]
    B = sp.coo_matrix((np.r_[b, b, -b, -b], (np.r_[f, t, f, t], np.r_[f, t, t, f])),
                      shape=(model.n, model.n)).tocsc()[keep][:, keep]
    th = np.zeros_like(rhs)
    th[keep] = spla.splu(B.tocsc()).solve(np.ascontiguousarray(rhs[keep]))
    bb = np.where(m, 1.0 / x, 0.0)
    return bb[:, None] * (th[model.f] - th[model.t])          # branch flows per unit injection


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=1000)
    ap.add_argument("--sys-spacing", type=float, default=0.20)
    ap.add_argument("--line-spacing", type=float, default=0.10)
    ap.add_argument("--p-calibre", type=float, default=0.5)
    ap.add_argument("--p-bundle", type=float, default=0.05)
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)

    model = DCModel(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export")
    model.set_slack(model.inj[model.inj.kind == "ElmXnet"].sort_values("P_MW").iloc[-1])
    br = model.br
    ncir = br["circuits"].fillna(1).clip(lower=1).to_numpy()
    idx = {n: i for i, n in enumerate(br["name"])}
    conts = pd.read_csv(RES / "dfax_system_contingency_list.csv")
    duke = pd.read_csv(DUKE, encoding="utf-8-sig")

    gids = list(POI)
    gnode = [bus_node(model, *POI[g]["assumed"]) for g in gids]
    gen = model.inj[(model.inj.kind != "ElmLod") & (model.inj.P_MW > 0)]
    w = (gen.P_MW / gen.P_MW.sum()).to_numpy()
    mon = [(fac, seg, idx[seg], int(conts.loc[conts.segment == seg, "worst_contingency_idx"].iloc[0]))
           for fac, _ol, seg, _n in MONITORED]
    kstar = sorted({k for *_, k in mon})

    rhs = np.zeros((model.n, len(gids) + len(kstar)))
    for j, nd in enumerate(gnode):
        rhs[nd, j] += 1.0
    for bus, wi in zip(gen.bus, w):                             # generation-proportional sink
        rhs[model.node(bus), :len(gids)] -= wi
    for j, k in enumerate(kstar):                               # transfer across k* (LODF)
        rhs[model.f[k], len(gids) + j] += 1.0
        rhs[model.t[k], len(gids) + j] -= 1.0

    def dfax(x):
        F = solve(model, x, rhs)
        d, T = F[:, :len(gids)], F[:, len(gids):]
        out = {}
        for fac, seg, l, k in mon:
            jk = kstar.index(k)
            pkk = T[k, jk]
            if l == k:                                          # other circuit of the same element
                lodf = (pkk / ncir[l]) / (1 - pkk / ncir[l]) if ncir[l] > 1 else 0.0
            else:
                lodf = (T[l, jk] / ncir[l]) / (1 - pkk / ncir[k])
            for j, g in enumerate(gids):
                out[(fac, seg, g)] = 100 * (d[l, j] / ncir[l] + lodf * d[k, j] / ncir[k])
        return out

    base = dfax(model.x0)
    ref = pd.read_csv(RES / "dfax_system_contingency_table.csv")
    chk = max(abs(abs(base[(r.facility, r.segment, str(r.generator))]) - r.otg_worst_cont) for r in ref.itertuples())
    print(f"base case vs dfax_system_contingency.py: max |diff| = {chk:.4f} pp")

    rx = ReactanceModel()
    types = br["type"].fillna("").to_numpy()
    is_line = (br["kind"] == "line").to_numpy()
    utypes = [t for t in sorted(set(types[is_line])) if t in rx.tw.index]
    keys = list(base)
    S = np.empty((a.samples, len(keys)))
    for s in range(a.samples):
        x = model.x0.copy()
        for t in utypes:
            sel = np.where(is_line & (types == t))[0]
            k_sys = rng.uniform(1 - a.sys_spacing, 1 + a.sys_spacing)
            area = rx.calibre_step(t, rng.choice([-1, 1]) if rng.random() < a.p_calibre else 0)
            k_line = k_sys * rng.uniform(1 - a.line_spacing, 1 + a.line_spacing, len(sel))
            n0 = int(rx.tw.loc[t, "n_sub"])
            nsub = np.where(rng.random(len(sel)) < a.p_bundle, np.clip(n0 + rng.choice([-1, 1], len(sel)), 1, 4), n0)
            x[sel] *= rx.ratio(t, k_line, area, nsub)
        v = dfax(x)
        S[s] = [abs(v[k]) for k in keys]

    rows = []
    for j, (fac, seg, g) in enumerate(keys):
        drow = duke[duke.Line_NAME_OSM == seg].iloc[0]
        if g not in duke.columns or pd.isna(drow[g]):
            continue
        p05, p50, p95 = np.percentile(S[:, j], [5, 50, 95])
        rows.append({"facility": fac, "segment": seg, "generator": g, "duke": drow[g],
                     "otg_base": abs(base[(fac, seg, g)]), "p05": p05, "p50": p50, "p95": p95,
                     "band_pp": p95 - p05, "max_dev_pp": np.abs(S[:, j] - abs(base[(fac, seg, g)])).max()})
    r = pd.DataFrame(rows)
    r.to_csv(RES / "dfax_mc_final.csv", index=False)
    lil = r[r.segment == MONITORED[0][2]]
    print(r.round(2).to_string(index=False))
    print(f"\nall pairs ({len(r)}): band 5-95 % median {r.band_pp.median():.2f} pp, max {r.band_pp.max():.2f} pp")
    print(f"Lilesville Fig. 11 segment: band median {lil.band_pp.median():.2f} pp, max {lil.band_pp.max():.2f} pp; "
          f"Duke inside band {((lil.duke >= lil.p05) & (lil.duke <= lil.p95)).sum()}/{len(lil)}")


if __name__ == "__main__":
    main()
