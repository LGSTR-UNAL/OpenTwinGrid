"""DFAX under the *system* worst contingency of each monitored facility.

Duke defines DFAX as the share of a generator's output flowing on a facility "under the worst
contingency". The worst contingency is a property of the facility in the system study (the
outage that produces the highest post-contingency loading of that facility), and the same
contingency applies to every generator. Procedure (DC, per circuit):

  1. base flows f with the model dispatch (PowerFactory DC load flow, reproduced exactly);
  2. for every credible single outage k (one circuit of a branch >= --min-kv, transformers
     included, radial outages skipped) the post-contingency flow on one circuit of facility l
         f_l|k = f_l/n_l + LODF_lk * f_k/n_k ,  LODF_lk = [PTDF_l(k)/n_l] / (1 - p_kk/n_k)
  3. k* = argmax_k |f_l|k|  (system worst contingency of facility l)
  4. DFAX_l|k*(g) = d_l(g)/n_l + LODF_lk* * d_k*(g)/n_k*   for every generator g,
     with the generation-proportional sink.
For reference the script also reports the single contingency that best fits Duke ("fit") -- this
is a diagnostic only, not a validation.

    python validation/dfax_system_contingency.py
"""
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from dfax_contingency import solver
from dfax_montecarlo import DCModel
from dfax_regenerate import MONITORED, POI, TAPPED_ON_MONITORED, bus_node

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "validation" / "results"
DUKE = ROOT / "validation" / "benchmark" / "Line_cluster_DFAX.csv"


def main(min_kv=100.0):
    model = DCModel(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export")
    model.set_slack(model.inj[model.inj.kind == "ElmXnet"].sort_values("P_MW").iloc[-1])
    theta, act = solver(model)
    br = model.br
    b = np.where(act, 1.0 / model.x0, 0.0)
    ncir = br["circuits"].fillna(1).clip(lower=1).to_numpy()
    idx = {n: i for i, n in enumerate(br["name"])}
    mon = [idx[m[2]] for m in MONITORED]

    # base flows with the model dispatch
    p = np.zeros((model.n, 1))
    for _, r in model.inj.iterrows():
        p[model.node(r["bus"]), 0] += r["P_MW"] or 0.0
    th = theta(p)
    f = (b * (th[model.f, 0] - th[model.t, 0]))
    chk = np.abs(f - br["P_bus1_MW"].to_numpy()).max()

    # generator injections (assumed POI and line ends), generation-proportional sink
    keys, rhs = [], []
    for gid, pp in POI.items():
        for role, (sfn, kv) in [("assumed", pp["assumed"]), ("end1", pp["ends"][0]), ("end2", pp["ends"][1])]:
            nd = bus_node(model, sfn, kv)
            if nd is not None:
                keys.append((gid, role))
                rhs.append(nd)
    g = model.inj[(model.inj.kind != "ElmLod") & (model.inj.P_MW > 0)]
    w = (g.P_MW / g.P_MW.sum()).to_numpy()
    R = np.zeros((model.n, len(rhs)))
    for j, nd in enumerate(rhs):
        R[nd, j] += 1.0
    for bus, wi in zip(g.bus, w):
        R[model.node(bus), :] -= wi
    TH = theta(R)
    d = b[:, None] * (TH[model.f] - TH[model.t])            # element DFAX, (n_br, n_inj)

    # LODF data
    A = np.zeros((model.n, len(mon)))
    for j, l in enumerate(mon):
        A[model.f[l], j] += b[l]
        A[model.t[l], j] -= b[l]
    ra = theta(A)
    ptdf_tr = ra[model.f] - ra[model.t]                     # (n_br, n_mon)
    kv = br["kV"].fillna(0).to_numpy()
    cand = np.where(act & ((kv >= min_kv) | (br["kind"] != "line").to_numpy()))[0]
    pkk = np.zeros(len(br))
    for chunk in np.array_split(cand, max(1, len(cand) // 400)):
        E = np.zeros((model.n, len(chunk)))
        E[model.f[chunk], np.arange(len(chunk))] += 1
        E[model.t[chunk], np.arange(len(chunk))] -= 1
        T = theta(E)
        pkk[chunk] = b[chunk] * (T[model.f[chunk], np.arange(len(chunk))] - T[model.t[chunk], np.arange(len(chunk))])
    denom = 1 - pkk / ncir
    ok = cand[denom[cand] > 1e-3]

    duke = pd.read_csv(DUKE, encoding="utf-8-sig")
    rows, cont = [], []
    for j, (l, (fac, ol, seg, note)) in enumerate(zip(mon, MONITORED)):
        lodf = (ptdf_tr[ok, j] / ncir[l]) / denom[ok]
        lodf[ok == l] = (pkk[l] / ncir[l]) / denom[l] if ncir[l] > 1 else 0.0   # other circuit of l
        if ncir[l] == 1:
            lodf[ok == l] = 0.0                                                   # facility itself out
        post_flow = f[l] / ncir[l] + lodf * f[ok] / ncir[ok]
        ks = int(np.argmax(np.abs(post_flow)))
        k = ok[ks]
        drow = duke[duke.Line_NAME_OSM == seg].iloc[0]
        gids = [gid for gid in POI if pd.notna(drow.get(gid)) and (gid, "assumed") in keys]
        # DFAX of every generator with k*
        dfx = {key: 100 * (d[l, i] / ncir[l] + lodf[ks] * d[k, i] / ncir[k]) for i, key in enumerate(keys)}
        # diagnostic: contingency that best fits Duke for this facility (same k for all gens)
        if gids:
            ia = [keys.index((gid, "assumed")) for gid in gids]
            post_d = 100 * (d[l, ia][None, :] / ncir[l] + lodf[:, None] * d[ok][:, ia] / ncir[ok][:, None])
            mae = np.abs(np.abs(post_d) - drow[gids].to_numpy(float)[None, :]).mean(axis=1)
            kf = ok[int(np.argmin(mae))]
        cont.append({"facility": fac, "segment": seg, "base_flow_MW_per_circuit": f[l] / ncir[l],
                     "worst_contingency": br.loc[k, "name"], "worst_contingency_idx": int(k), "worst_cont_kV": kv[k],
                     "post_flow_MW_per_circuit": post_flow[ks], "LODF": lodf[ks],
                     "best_fit_contingency": br.loc[kf, "name"] if gids else None})
        for gid in gids:
            a = abs(dfx[(gid, "assumed")])
            ends = [abs(dfx[(gid, r)]) for r in ("end1", "end2") if (gid, r) in dfx]
            tapped = any(gid == tg and fac.startswith(tl.split(" ")[0]) for tg, tl in TAPPED_ON_MONITORED)
            if tapped:                       # POI on the monitored line itself: band undefined
                ends = [np.nan, np.nan]
            rows.append({"facility": fac, "OL": ol, "segment": seg, "generator": gid, "duke": drow[gid],
                         "otg_n0": abs(100 * d[l, keys.index((gid, "assumed"))] / ncir[l]),
                         "otg_worst_cont": a, "band_lo": np.nanmin(ends) if not tapped else np.nan,
                         "band_hi": np.nanmax(ends) if not tapped else np.nan, "poi_on_monitored_line": tapped,
                         "worst_contingency": br.loc[k, "name"]})
    t = pd.DataFrame(rows)
    c = pd.DataFrame(cont)
    t.to_csv(RES / "dfax_system_contingency_table.csv", index=False)
    c.to_csv(RES / "dfax_system_contingency_list.csv", index=False)
    print(f"DC base-flow check vs PowerFactory: {chk:.3f} MW; contingencies evaluated: {len(ok)}\n")
    print(c.round(2).to_string(index=False))

    # one segment per Duke facility row-set: Lilesville uses the Fig. 11 segment, others the max
    def pick(df):
        if df.facility.iloc[0].startswith("Lilesville"):
            return df[df.segment == MONITORED[0][2]].iloc[0]
        return df.loc[df.otg_worst_cont.idxmax()]
    u = t.groupby(["facility", "generator"], group_keys=False)[t.columns].apply(pick).reset_index(drop=True)
    u.to_csv(RES / "dfax_system_contingency_by_facility.csv", index=False)
    print("\n", u[["facility", "generator", "duke", "otg_n0", "otg_worst_cont", "band_lo", "band_hi"]].round(2).to_string(index=False))
    for name, s in [("all facilities", u), ("excl. POI on line", u[~u.poi_on_monitored_line]),
                    ("Lilesville", u[u.facility.str.startswith("Lilesville")])]:
        for col in ("otg_n0", "otg_worst_cont"):
            e = s[col] - s.duke
            sb = s[s.band_lo.notna()]
            inb = ((sb.duke >= sb.band_lo) & (sb.duke <= sb.band_hi)).mean()
            print(f"{name:15s} {col:15s} MAE {e.abs().mean():5.2f} pp  rel {(e.abs() / s.duke).mean() * 100:5.1f} %  "
                  f"r {np.corrcoef(s[col], s.duke)[0, 1]:.3f}" + (f"  Duke in POI band {inb:.0%}" if col == "otg_worst_cont" else ""))

    lil = u[u.facility.str.startswith("Lilesville")].sort_values("generator")
    x = np.arange(len(lil))
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.bar(x - 0.2, lil.duke, 0.4, label="DEP Cluster Study", color="#1f77b4", edgecolor="black")
    ax.bar(x + 0.2, lil.otg_worst_cont, 0.4, label="OTG model (worst system contingency)", color="#ff7f0e", edgecolor="black")
    err = np.vstack([lil.otg_worst_cont - lil.band_lo, lil.band_hi - lil.otg_worst_cont]).clip(min=0)
    ax.errorbar(x + 0.2, lil.otg_worst_cont, yerr=err, fmt="none", ecolor="black", capsize=3,
                label="POI uncertainty (tap on Sub1-Sub2)")
    ax.set_xticks(x, lil.generator, rotation=90)
    ax.set_xlabel("Generator ID")
    ax.set_ylabel("DFAX [%]")
    ax.set_title("DFAX for line Lilesville – DPC Oakboro 230 kV White")
    ax.legend(fontsize=8)
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(RES / f"fig11_system_contingency.{ext}", dpi=300)


if __name__ == "__main__":
    main()
