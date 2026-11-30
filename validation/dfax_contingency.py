"""Per-circuit, worst-contingency DFAX (definition used in the Duke DEP cluster study reports).

Duke: "Distribution Factor (DFAX): the proportion of a generator's MW Output that flows on a
transmission facility under the worst contingency."  The OTG model represents a double-circuit
corridor as one ElmLne with nlnum = 2, so the DFAX of one circuit is computed as follows (DC):

  base (N-0) per circuit      d_l(g) / n_l
  after outage of one circuit c of element k (n_k circuits, PTDF of the k transfer p_kk):
      LODF_lc   = [PTDF_l(k transfer) / n_l] / (1 - p_kk / n_k)
      d_l|c(g)  = d_l(g)/n_l + LODF_lc * d_k(g)/n_k
  worst contingency           argmax_c |d_l|c(g)|   (radial outages, 1 - p_kk/n_k < 1e-4, skipped)

d_l(g) is the N-0 DFAX of element l for an injection at the POI of g withdrawn at the sink.
Sinks: 'slack' (one machine) or 'gen' (all dispatched generators pro-rata).

    python validation/dfax_contingency.py --slack-name "Ggas_Belews Creek" --sink slack
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from dfax_montecarlo import DCModel, cluster_nodes, load_reference

ROOT = Path(__file__).resolve().parents[1]


def solver(model):
    m = model.active & model.in_island[model.f] & model.in_island[model.t]
    f, t, b = model.f[m], model.t[m], 1.0 / model.x0[m]
    keep = np.where(model.in_island & (np.arange(model.n) != model.slack))[0]
    pos = -np.ones(model.n, int)
    pos[keep] = np.arange(len(keep))
    B = sp.coo_matrix((np.r_[b, b, -b, -b], (np.r_[f, t, f, t], np.r_[f, t, t, f])),
                      shape=(model.n, model.n)).tocsc()[keep][:, keep]
    lu = spla.splu(B.tocsc())

    def theta(rhs_full):            # rhs_full: (n, k) injections -> (n, k) angles, slack = 0
        out = np.zeros_like(rhs_full, dtype=float)
        out[keep] = lu.solve(np.ascontiguousarray(rhs_full[keep]))
        return out
    return theta, m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", default=str(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export"))
    ap.add_argument("--slack-name", default=None, help="reference machine; default: PF balancing machine")
    ap.add_argument("--sink", choices=["slack", "gen"], default="slack")
    ap.add_argument("--min-kv", type=float, default=100.0, help="contingencies on branches >= this kV")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--out", default=str(ROOT / "validation" / "results"))
    a = ap.parse_args()

    model = DCModel(Path(a.export))
    if a.slack_name:
        model.set_slack(model.inj[model.inj["name"] == a.slack_name].iloc[0])
    else:
        xn = model.inj[model.inj["kind"] == "ElmXnet"].sort_values("P_MW")
        model.set_slack(xn.iloc[-1])
    br = model.br
    theta, act = solver(model)
    n_br = len(br)
    b = np.where(act, 1.0 / model.x0, 0.0)
    ncir = br["circuits"].fillna(1).clip(lower=1).to_numpy()

    gens, _pf, duke = load_reference()
    clusters = cluster_nodes(model, gens)
    names = list(clusters)

    # injections: clusters (+ sink generators for the distributed sink)
    rhs = np.zeros((model.n, len(names)))
    for j, c in enumerate(names):
        rhs[clusters[c], j] = 1.0
    if a.sink == "gen":
        g = model.inj[(model.inj["kind"] != "ElmLod") & (model.inj["P_MW"] > 0)]
        w = g["P_MW"].to_numpy(float) / g["P_MW"].sum()
        for bus, wi in zip(g["bus"], w):
            rhs[model.node(bus), :] -= wi
    th = theta(rhs)
    d = b[:, None] * (th[model.f] - th[model.t])          # N-0 DFAX of every element (pu/pu)

    # monitored elements: OSM segments mapped to Duke facilities
    mon_names = duke["Line_NAME_OSM"].unique()
    mon = [i for i, nm in enumerate(br["name"]) if nm in set(mon_names)]
    # adjoint rows: PTDF_l(transfer between any two nodes) = r_l[from] - r_l[to]
    R = np.zeros((model.n, len(mon)))
    for j, l in enumerate(mon):
        R[model.f[l], j] += b[l]
        R[model.t[l], j] -= b[l]
    r = theta(R)                                            # (n, n_mon), B symmetric
    ptdf_tr = r[model.f] - r[model.t]                       # (n_br, n_mon): PTDF_l of k transfer

    # p_kk for every candidate contingency (diagonal of the branch-transfer PTDF)
    cand = np.where(act & (br["kV"].fillna(0).to_numpy() >= a.min_kv) | (act & (br["kind"] != "line").to_numpy()))[0]
    pkk = np.zeros(n_br)
    for chunk in np.array_split(cand, max(1, len(cand) // 400)):
        E = np.zeros((model.n, len(chunk)))
        E[model.f[chunk], np.arange(len(chunk))] += 1
        E[model.t[chunk], np.arange(len(chunk))] -= 1
        T = theta(E)
        pkk[chunk] = b[chunk] * (T[model.f[chunk], np.arange(len(chunk))] - T[model.t[chunk], np.arange(len(chunk))])
    denom = 1 - pkk / ncir
    ok = cand[denom[cand] > 1e-4]

    rows = []
    for j, l in enumerate(mon):
        base_c = d[l] / ncir[l]                              # per circuit, all clusters
        lodf = (ptdf_tr[ok, j] / ncir[l]) / denom[ok]        # (n_ok,)
        post = base_c[None, :] + lodf[:, None] * (d[ok] / ncir[ok, None])
        worst = np.abs(post).argmax(axis=0)
        for jc, c in enumerate(names):
            rows.append({"line": br.loc[l, "name"], "circuits": ncir[l], "cluster": c,
                         "dfax_n0_element": 100 * d[l, jc], "dfax_n0_circuit": 100 * base_c[jc],
                         "dfax_n1_circuit": 100 * post[worst[jc], jc],
                         "worst_contingency": br.loc[ok[worst[jc]], "name"]})
    res = pd.DataFrame(rows)

    comp = []
    for _, rw in duke.iterrows():
        for c in names:
            gid = c.replace("PV_cluster_", "")
            if gid in duke.columns and pd.notna(rw[gid]):
                m = res[(res.line == rw["Line_NAME_OSM"]) & (res.cluster == c)]
                if len(m):
                    comp.append({"facility": rw["Line"].strip(), **m.iloc[0].to_dict(), "duke": rw[gid]})
    comp = pd.DataFrame(comp)
    tag = a.tag or f"{a.sink}_{(a.slack_name or 'pfslack').replace(' ', '')}"
    comp.to_csv(Path(a.out) / f"dfax_contingency_{tag}.csv", index=False)

    print(f"sink = {a.sink}, slack = {model.slack_name}, contingencies evaluated = {len(ok)}")
    for col in ("dfax_n0_element", "dfax_n0_circuit", "dfax_n1_circuit"):
        # one value per facility and cluster: the OSM segment with the largest |DFAX|
        u = comp.assign(v=comp[col].abs()).groupby(["facility", "cluster"]).agg(duke=("duke", "first"), v=("v", "max"))
        e = u.v - u.duke
        lil = u.loc[u.index.get_level_values(0).str.startswith("Lilesville")]
        el = lil.v - lil.duke
        print(f"{col:17s} all: MAE {e.abs().mean():5.2f} pp  RMSE {np.sqrt((e**2).mean()):5.2f}  "
              f"r {np.corrcoef(u.v, u.duke)[0, 1]:.2f} | Lilesville: MAE {el.abs().mean():.2f}  "
              f"r {np.corrcoef(lil.v, lil.duke)[0, 1]:.2f}")


if __name__ == "__main__":
    main()
