"""DFAX error and uncertainty analysis for the DEC&DEP OTG model (review comments R1.1, R1.3, R2.1, R2.2).

Inputs
  * DC network exported from PowerFactory by dfax_export_pf.py (dc_*.csv);
  * data/processed/OSM/DE-merge-towers-lwcc/DFAX/
        Cluster_gen.csv        PV clusters (site for_name, voltage, MW) used in the paper
        DFAX_matrix.csv        DFAX computed by Create_PowerGrid/DFAX.py in PowerFactory  [%]
        Line_cluster_DFAX.csv  DFAX reported by Duke (2023 RSC Phase 1 report) per facility [%]

What it does
  1. Builds the DC power-flow model (B matrix) from the export, merging terminals joined by closed
     couplers, and checks it against PowerFactory: DC branch flows and the PF DFAX matrix.
  2. Base DFAX for every (monitored line, PV cluster) pair with two sink definitions:
       slack      - injection absorbed by the reference machine (what DFAX.py does);
       gen        - injection absorbed pro-rata by all dispatched generators (closer to the
                    utility practice of scaling area generation; answers R1.3).
  3. Error metrics against the Duke values (|DFAX|): MAE, RMSE, Pearson r, share within +-5 pp.
  4. Monte Carlo on line reactances using the same geometry model as sensitivity_line_geometry.py:
       - systematic error per tower type (phase spacing, conductor calibre),
       - independent error per line (phase spacing, number of sub-conductors from OSM).
     Reports the 5-50-95 % band of every DFAX and whether the Duke value falls inside it.

Usage
    python validation/dfax_montecarlo.py --export data/processed/OSM/DE-merge-towers-lwcc/dc_export --samples 1000
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from sensitivity_line_geometry import (CALIBRE_LADDER, base_case, bundle_equivalent, load_conductors,
                                       load_towers)

ROOT = Path(__file__).resolve().parents[1]
DFAX_DIR = ROOT / "validation" / "benchmark"


# --------------------------------------------------------------------------- DC model
class DCModel:
    def __init__(self, exp: Path):
        self.buses = pd.read_csv(exp / "dc_buses.csv")
        br = pd.read_csv(exp / "dc_branches.csv")
        cp = pd.read_csv(exp / "dc_couplers.csv") if (exp / "dc_couplers.csv").stat().st_size > 2 else pd.DataFrame()
        self.inj = pd.read_csv(exp / "dc_injections.csv")
        missing = br["x_pu"].isna() | (br["x_pu"] <= 0)
        if missing.any():
            print(f"WARNING {missing.sum()} branches without reactance are dropped")
        self.br = br[~missing].reset_index(drop=True)

        # merge terminals joined by closed couplers (union-find)
        parent = {b: b for b in self.buses["bus"]}

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        for _, c in cp.iterrows():
            parent[find(c["from"])] = find(c["to"])
        rep = {b: find(b) for b in parent}
        self.node_of = rep
        nodes = sorted(set(rep.values()))
        self.idx = {n: i for i, n in enumerate(nodes)}
        self.n = len(nodes)
        self.f = np.array([self.idx[rep[b]] for b in self.br["from"]])
        self.t = np.array([self.idx[rep[b]] for b in self.br["to"]])
        self.x0 = self.br["x_pu"].to_numpy(float)
        keep = self.f != self.t
        if (~keep).any():
            print(f"INFO {(~keep).sum()} branches inside merged nodes ignored")
        self.active = keep

        # reference node: reference machine, else largest generator
        gens = self.inj[self.inj["kind"] != "ElmLod"]
        ref = gens[gens["ip_ctrl"] == 1]
        # candidates when the project has no explicit reference machine: external grids and the
        # largest generators; main() picks the one that reproduces PowerFactory's DFAX matrix
        self.slack_candidates = pd.concat([gens[gens["kind"] == "ElmXnet"],
                                           gens.sort_values("P_MW", ascending=False).head(15)]
                                          ).drop_duplicates("name")
        ref = ref if len(ref) else self.slack_candidates.head(1)
        self.set_slack(ref.iloc[0])

    def set_slack(self, row):
        self.slack = self.idx[self.node_of[int(row["bus"])]]
        self.slack_name = row["name"]
        self._island()

    def _island(self):
        """Keep only the island that contains the slack node."""
        a = sp.coo_matrix((np.ones(self.active.sum()), (self.f[self.active], self.t[self.active])),
                          shape=(self.n, self.n))
        _, lab = sp.csgraph.connected_components(a, directed=False)
        self.in_island = lab == lab[self.slack]

    def node(self, bus_id):
        return self.idx[self.node_of[int(bus_id)]]

    def ptdf(self, x, inj_nodes):
        """Flows (pu per pu) on all branches for 1 pu injected at each node, withdrawn at slack."""
        m = self.active & self.in_island[self.f] & self.in_island[self.t]
        f, t, b = self.f[m], self.t[m], 1.0 / x[m]
        keep_nodes = np.where(self.in_island)[0]
        keep_nodes = keep_nodes[keep_nodes != self.slack]
        pos = -np.ones(self.n, int)
        pos[keep_nodes] = np.arange(len(keep_nodes))
        B = sp.coo_matrix((np.r_[b, b, -b, -b], (np.r_[f, t, f, t], np.r_[f, t, t, f])),
                          shape=(self.n, self.n)).tocsc()[keep_nodes][:, keep_nodes]
        lu = spla.splu(B.tocsc())
        rhs = np.zeros((len(keep_nodes), len(inj_nodes)))
        for j, k in enumerate(inj_nodes):
            if k != self.slack and pos[k] >= 0:
                rhs[pos[k], j] = 1.0
        th = np.zeros((self.n, len(inj_nodes)))
        th[keep_nodes] = lu.solve(rhs)
        out = np.full((len(x), len(inj_nodes)), np.nan)
        out[m] = (th[f] - th[t]) * b[:, None]
        return out

    def dc_flows(self, x):
        """DC flows (MW) for the exported injections, to compare with PowerFactory."""
        p = np.zeros(self.n)
        for _, r in self.inj.iterrows():
            p[self.node(r["bus"])] += (r["P_MW"] or 0.0)
        nodes = np.where(self.in_island & (np.arange(self.n) != self.slack))[0]
        ptdf = self.ptdf(x, list(nodes))
        return ptdf @ p[nodes]


# --------------------------------------------------------------------------- geometry model
class ReactanceModel:
    """x ratio of a line for perturbed spacing / calibre / bundle, per tower type."""

    def __init__(self):
        base = base_case(load_towers(), load_conductors())
        self.tw = base.set_index("tower")

    def ratio(self, tower, k_space, k_area, n_sub=None):
        if tower not in self.tw.index:
            return np.ones_like(np.asarray(k_space, float))
        t = self.tw.loc[tower]
        n = t["n_sub"] if n_sub is None else n_sub
        gmr_b0 = bundle_equivalent(t["gmr_m"], int(t["n_sub"]), t["s_sub"])
        gmr = t["gmr_m"] * np.sqrt(k_area)
        gmr_b = np.vectorize(lambda g, nn: bundle_equivalent(g, int(nn), t["s_sub"]))(gmr, n)
        return np.log(t["GMD"] * np.asarray(k_space) / gmr_b) / math.log(t["GMD"] / gmr_b0)

    def calibre_step(self, tower, step):
        """Area ratio for moving `step` sizes along the ACSR ladder."""
        kc = self.tw.loc[tower, "kcmil"] if tower in self.tw.index else None
        if not kc or (isinstance(kc, float) and math.isnan(kc)):
            return np.ones_like(step, float)
        i = int(np.argmin([abs(v - kc) for v in CALIBRE_LADDER]))
        j = np.clip(i + np.asarray(step), 0, len(CALIBRE_LADDER) - 1)
        return np.array(CALIBRE_LADDER)[j] / kc


# --------------------------------------------------------------------------- main analysis
def load_reference():
    gens = pd.read_csv(DFAX_DIR / "Cluster_gen.csv")
    pf = pd.read_csv(DFAX_DIR / "DFAX_matrix.csv", index_col=0)
    duke = pd.read_csv(DFAX_DIR / "Line_cluster_DFAX.csv", encoding="utf-8-sig")
    duke["Line"] = duke["Line"].str.strip()
    return gens, pf, duke


def cluster_nodes(model, gens):
    b = model.buses
    out = {}
    for _, g in gens.iterrows():
        cand = b[(b["site_for_name"] == g["for_name"]) & (np.isclose(b["kV"], g["Voltage"], rtol=0.03))]
        if cand.empty:
            print(f"WARNING cluster {g['loc_name']}: bus not found ({g['for_name']}, {g['Voltage']} kV)")
            continue
        out[g["loc_name"]] = model.node(cand.iloc[0]["bus"])
    return out


def dfax_table(model, x, clusters, mon_idx, sink):
    names = list(clusters)
    nodes = [clusters[c] for c in names]
    if sink == "slack":
        p = model.ptdf(x, nodes)[mon_idx]
    else:  # pro-rata to dispatched generators
        g = model.inj[(model.inj["kind"] != "ElmLod") & (model.inj["P_MW"] > 0)]
        gn = [model.node(bi) for bi in g["bus"]]
        w = g["P_MW"].to_numpy(float)
        w = w / w.sum()
        allp = model.ptdf(x, nodes + gn)[mon_idx]
        p = allp[:, :len(nodes)] - (allp[:, len(nodes):] @ w)[:, None]
    return pd.DataFrame(100 * p, index=model.br.loc[mon_idx, "name"].to_numpy(), columns=names)


def metrics(comp: pd.DataFrame, col: str) -> dict:
    e = comp[col].abs() - comp["duke"]
    return {"n": int(len(comp)), "MAE_pp": float(e.abs().mean()), "RMSE_pp": float(np.sqrt((e ** 2).mean())),
            "bias_pp": float(e.mean()), "pearson_r": float(np.corrcoef(comp[col].abs(), comp["duke"])[0, 1]),
            "share_within_5pp": float((e.abs() <= 5).mean())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--export", default=str(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export"))
    ap.add_argument("--samples", type=int, default=1000)
    ap.add_argument("--sys-spacing", type=float, default=0.20, help="+- uniform, per tower type")
    ap.add_argument("--line-spacing", type=float, default=0.10, help="+- uniform, per line")
    ap.add_argument("--p-calibre", type=float, default=0.5, help="prob. of a one-size calibre error per tower type")
    ap.add_argument("--p-bundle", type=float, default=0.05, help="prob. of a +-1 sub-conductor error per line")
    ap.add_argument("--sink", choices=["slack", "gen"], default="slack")
    ap.add_argument("--slack", default=None, help="name of the reference machine (default: auto)")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", default=str(ROOT / "validation" / "results"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)

    model = DCModel(Path(args.export))
    br = model.br
    gens, pf_dfax, duke = load_reference()
    clusters = cluster_nodes(model, gens)
    mon = [i for i, n in enumerate(br["name"]) if n in pf_dfax.index]
    print(f"monitored branches found: {len(mon)} / {len(pf_dfax)}; clusters found: {len(clusters)} / {len(gens)}")

    def pf_diff():
        tab = dfax_table(model, model.x0, clusters, mon, "slack")
        common = tab.loc[tab.index.intersection(pf_dfax.index)]
        return np.nanmax((common - pf_dfax.loc[common.index, common.columns]).abs().to_numpy())

    # pick the sink (reference node) that reproduces PowerFactory's DFAX.py results
    if args.slack:
        model.set_slack(model.inj[model.inj["name"] == args.slack].iloc[0])
    elif (model.inj["ip_ctrl"] == 1).sum() == 0:
        # the PowerFactory DC load flow puts the whole imbalance on one machine: use it as slack
        bal = model.slack_candidates.assign(dev=(model.slack_candidates["P_MW"]).abs())
        xn = bal[bal["kind"] == "ElmXnet"].sort_values("dev", ascending=False)
        ref_row = xn.iloc[0] if len(xn) and xn.iloc[0]["dev"] > 0 else bal.iloc[0]
        fits = []
        for _, c in model.slack_candidates.iterrows():
            model.set_slack(c)
            fits.append((pf_diff(), f"{c['name']} (bus {c['bus']})"))
        print("fit of stored DFAX_matrix.csv by slack candidate (max |dDFAX|, pp):",
              [(n, round(v, 2)) for v, n in sorted(fits)[:3]])
        model.set_slack(ref_row)
    print(f"DC model: {model.n} nodes, {model.active.sum()} branches, slack = {model.slack_name}, "
          f"island = {model.in_island.sum()} nodes")

    # 1a. check DC flows against PowerFactory
    flows = model.dc_flows(model.x0) * 1.0
    chk = pd.DataFrame({"pf": br["P_bus1_MW"], "py": flows}).dropna()
    err = (chk.pf - chk.py).abs()
    print(f"DC-flow check vs PowerFactory: max |err| = {err.max():.2f} MW, "
          f"95th pct = {err.quantile(.95):.2f} MW over {len(chk)} branches")

    # 1b. check the base DFAX against DFAX.py (PowerFactory, slack sink)
    base = {s: dfax_table(model, model.x0, clusters, mon, s) for s in ("slack", "gen")}
    print(f"DFAX vs stored DFAX_matrix.csv (May 2025): max |diff| = {pf_diff():.2f} pp")
    recomputed = Path(args.out) / "dfax_pf_recomputed.csv"     # from dfax_pf_recompute.py
    if recomputed.exists():
        r = pd.read_csv(recomputed, index_col=0)
        t = base["slack"].groupby(level=0).first()
        print(f"DFAX vs PowerFactory recomputed now: max |diff| = "
              f"{np.nanmax((t.loc[r.index, r.columns] - r).abs().to_numpy()):.3f} pp")

    # 2-3. base error metrics against Duke
    rows = []
    for _, r in duke.iterrows():
        ln = r["Line_NAME_OSM"]
        for c in clusters:
            cid = c.replace("PV_cluster_", "")
            if cid in duke.columns and pd.notna(r[cid]) and ln in base["slack"].index:
                rows.append({"facility": r["Line"], "line": ln, "cluster": c, "duke": float(r[cid]),
                             "pf_dfaxpy": pf_dfax.loc[ln, c] if ln in pf_dfax.index else np.nan,
                             "otg_slack": base["slack"].loc[ln, c], "otg_gen": base["gen"].loc[ln, c]})
    comp = pd.DataFrame(rows)

    # 4. Monte Carlo
    rx = ReactanceModel()
    types = br["type"].fillna("").to_numpy()
    is_line = (br["kind"] == "line").to_numpy()
    utypes = sorted(set(types[is_line]))
    samples = np.empty((args.samples, len(comp)))
    key = [(comp.line[i], comp.cluster[i]) for i in range(len(comp))]
    for s in range(args.samples):
        x = model.x0.copy()
        k_sys = {t: rng.uniform(1 - args.sys_spacing, 1 + args.sys_spacing) for t in utypes}
        a_sys = {t: rx.calibre_step(t, rng.choice([-1, 1]) if rng.random() < args.p_calibre else 0) for t in utypes}
        for t in utypes:
            sel = np.where(is_line & (types == t))[0]
            if t not in rx.tw.index or len(sel) == 0:
                continue
            k_line = k_sys[t] * rng.uniform(1 - args.line_spacing, 1 + args.line_spacing, len(sel))
            n0 = int(rx.tw.loc[t, "n_sub"])
            n_sub = np.where(rng.random(len(sel)) < args.p_bundle,
                             np.clip(n0 + rng.choice([-1, 1], len(sel)), 1, 4), n0)
            x[sel] *= rx.ratio(t, k_line, a_sys[t], n_sub)
        tab = dfax_table(model, x, clusters, mon, args.sink)
        samples[s] = [tab.loc[l, c] for l, c in key]
    col = f"otg_{args.sink}"
    comp["p05"], comp["p50"], comp["p95"] = np.percentile(np.abs(samples), [5, 50, 95], axis=0)
    comp["duke_in_band"] = (comp["duke"] >= comp["p05"]) & (comp["duke"] <= comp["p95"])
    comp["band_width_pp"] = comp["p95"] - comp["p05"]

    res = {"settings": vars(args), "slack": model.slack_name,
           "metrics_slack_sink": metrics(comp, "otg_slack"), "metrics_gen_sink": metrics(comp, "otg_gen"),
           "mc_share_duke_in_band": float(comp["duke_in_band"].mean()),
           "mc_median_band_width_pp": float(comp["band_width_pp"].median())}
    comp.to_csv(out / f"dfax_mc_{args.sink}.csv", index=False)
    (out / f"dfax_mc_{args.sink}.json").write_text(json.dumps(res, indent=2, default=str))
    print(json.dumps({k: v for k, v in res.items() if k != "settings"}, indent=2))

    fig, ax = plt.subplots(figsize=(4.2, 4.0))
    yerr = np.vstack([comp[col].abs() - comp["p05"], comp["p95"] - comp[col].abs()]).clip(min=0)
    ax.errorbar(comp["duke"], comp[col].abs(), yerr=yerr, fmt="o", ms=4, capsize=2, alpha=0.8)
    lim = max(comp["duke"].max(), comp["p95"].max()) * 1.1
    ax.plot([0, lim], [0, lim], "k--", lw=0.8)
    ax.set_xlabel("DFAX reported by Duke (%)")
    ax.set_ylabel("DFAX OTG model (%)")
    ax.set_xlim(0, lim)
    ax.set_ylim(0, lim)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(out / f"dfax_scatter_{args.sink}.{ext}", dpi=300)


if __name__ == "__main__":
    main()
