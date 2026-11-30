"""Sensitivity of DFAX to the assumed point of interconnection (POI) of each PV cluster.

The exact POI of the interconnection requests is not public; the OTG study assigned each cluster
to a bus inferred from the substation names in the Duke report (Cluster_Generator_analysis.xlsx).
Here every bus within --hops branches of the assumed POI (>= --min-kv) is tried as POI, and the
range of the per-circuit N-0 DFAX on the monitored facilities is reported.

    python validation/dfax_poi_sensitivity.py --slack-name "Ggas_Belews Creek" --hops 2
"""
import argparse
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd

from dfax_montecarlo import DCModel, cluster_nodes, load_reference

ROOT = Path(__file__).resolve().parents[1]


def neighbours(model, start, hops, min_kv, node_kv):
    adj = {}
    for f, t, ok in zip(model.f, model.t, model.active):
        if ok:
            adj.setdefault(f, []).append(t)
            adj.setdefault(t, []).append(f)
    seen, q = {start: 0}, deque([start])
    while q:
        u = q.popleft()
        if seen[u] == hops:
            continue
        for v in adj.get(u, []):
            if v not in seen:
                seen[v] = seen[u] + 1
                q.append(v)
    return [v for v in seen if node_kv.get(v, 0) >= min_kv]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", default=str(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export"))
    ap.add_argument("--slack-name", default=None)
    ap.add_argument("--hops", type=int, default=2)
    ap.add_argument("--min-kv", type=float, default=100)
    ap.add_argument("--out", default=str(ROOT / "validation" / "results"))
    a = ap.parse_args()
    model = DCModel(Path(a.export))
    if a.slack_name:
        model.set_slack(model.inj[model.inj["name"] == a.slack_name].iloc[0])
    else:
        model.set_slack(model.inj[model.inj["kind"] == "ElmXnet"].sort_values("P_MW").iloc[-1])
    gens, _pf, duke = load_reference()
    clusters = cluster_nodes(model, gens)
    node_kv = {model.node(b): kv for b, kv in zip(model.buses["bus"], model.buses["kV"])}
    br = model.br
    ncir = br["circuits"].fillna(1).clip(lower=1).to_numpy()
    mon = {n: i for i, n in enumerate(br["name"]) if n in set(duke["Line_NAME_OSM"])}

    rows = []
    for c, poi in clusters.items():
        cand = neighbours(model, poi, a.hops, a.min_kv, node_kv)
        p = model.ptdf(model.x0, cand)                    # (n_br, n_cand)
        gid = c.replace("PV_cluster_", "")
        for _, rw in duke.iterrows():
            if gid not in duke.columns or pd.isna(rw[gid]) or rw["Line_NAME_OSM"] not in mon:
                continue
            l = mon[rw["Line_NAME_OSM"]]
            v = np.abs(100 * p[l] / ncir[l])
            v0 = v[cand.index(poi)]
            rows.append({"facility": rw["Line"].strip(), "line": rw["Line_NAME_OSM"], "cluster": c,
                         "duke": rw[gid], "assumed_poi": v0, "min": v.min(), "max": v.max(),
                         "n_candidates": len(cand)})
    t = pd.DataFrame(rows)
    u = t.groupby(["facility", "cluster"]).agg(duke=("duke", "first"), assumed=("assumed_poi", "max"),
                                                lo=("min", "max"), hi=("max", "max"), n=("n_candidates", "first"))
    u["duke_in_range"] = (u.duke >= u.lo) & (u.duke <= u.hi)
    u["best_err"] = np.where(u.duke_in_range, 0, np.minimum((u.duke - u.lo).abs(), (u.duke - u.hi).abs()))
    tag = (a.slack_name or "pfslack").replace(" ", "")
    u.round(2).to_csv(Path(a.out) / f"dfax_poi_{tag}_h{a.hops}.csv")
    print(u.round(2).to_string())
    e = u.assumed - u.duke
    print(f"\nassumed POI : MAE {e.abs().mean():.2f} pp | Duke inside POI range: {u.duke_in_range.mean():.0%} "
          f"| MAE to nearest end of range: {u.best_err.mean():.2f} pp")


if __name__ == "__main__":
    main()
