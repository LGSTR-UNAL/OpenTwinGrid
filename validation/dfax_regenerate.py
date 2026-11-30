"""Regenerate the DFAX validation (Fig. 11 + corridor table) on the current OTG model.

Explicit, reproducible definition (all DC, PowerFactory DC load flow reproduced exactly):
  * sink        : generation-proportional (all dispatched generators, pro-rata to P), so the
                  result does not depend on the choice of a single reference machine;
  * per circuit : DFAX of the OSM element divided by its number of circuits (Duke reports one
                  circuit, e.g. Lilesville - DPC Oakboro 230 kV *White*);
  * base case   : N-0 (the contingency used by Duke for each facility is not published);
  * monitored   : OSM segments checked against the Duke facility description (MONITORED);
  * POI band    : Duke lists each request as a tap on the line Sub1 - Sub2
                  (Cluster_Generator_analysis.xlsx). In DC, a tap at fraction a of that line
                  is seen by any *other* branch as (1-a) injection at Sub1 + a at Sub2, so the
                  DFAX on other branches spans the interval between the two end-bus values.
                  When the monitored facility is the tapped line itself, the band is not defined.

    python validation/dfax_regenerate.py
"""
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from dfax_montecarlo import DCModel

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "validation" / "results"
DUKE = ROOT / "validation" / "benchmark" / "Line_cluster_DFAX.csv"

# Duke facility -> OSM segment(s) (checked by geography in the OTG node/line tables)
MONITORED = [
    # facility (Duke)                         Duke OL code  OSM element (PF loc_name, 40 chars)            note
    ("Lilesville - DPC Oakboro 230 kV White", "OL085-1", "L_TAPt_UNKNOWN(243)_TAPt_UNKNOWN(244)_wa", "Lilesville (34.97,-79.92) - tower 35.03,-80.05; segment of Fig. 11"),
    ("Lilesville - DPC Oakboro 230 kV White", "OL085-1", "L_TAPt_UNKNOWN(241)_TAPt_UNKNOWN(242)_wa", "35.03,-80.05 - Burnsville sub (35.09,-80.16)"),
    ("Lilesville - DPC Oakboro 230 kV White", "OL085-2", "L_TAPt_UNKNOWN(334)_TAPt_UNKNOWN(240)_wa", "Burnsville sub - Oakboro Tie (35.22,-80.34)"),
    ("Laurinburg - Raeford 115", "OL", "L_SS_Scotland Acres Substation_SS_Laurin", "Scotland Acres - Laurinburg 115"),
    ("Laurinburg - Raeford 115", "OL", "L_TAPt_UNKNOWN(908)_SS_Laurinburg Substa", "tap 34.83,-79.37 - Laurinburg"),
    ("Laurinburg - Raeford 115", "OL", "L_SS_UNKNOWN(1012)_SS_Buffalo Springs Su", "Raeford side (34.96,-79.21) - Buffalo Springs"),
    ("Richmond - Rockingham 230 East", "OL116", "L_SS_Rockingham Substation_SS_Richmond S", "entire line"),
    ("Weatherspoon - Fayetteville 230", "OL", "L_Weatherspoon Plant - Fayetteville 230k", "Weatherspoon - 34.84,-78.87"),
    ("Weatherspoon - Fayetteville 230", "OL", "L_Weatherspoon Plant - Fayettevill(231)", "34.84,-78.87 - 35.01,-78.91 (Fayetteville side)"),
]
# excluded from the original mapping: Lway_185805502 (Lilesville - Rockingham), Lway_755178317 and
# Lsub_way_638 (230 kV towards Blewett Hydro); they are not part of OL085.

# POI: assumed bus (used in the paper) and the two ends of the line named by Duke (site for_name, kV)
POI = {
    "920609": dict(assumed=("ST_way_181301315", 230), ends=[("ST_way_181301315", 230), ("ST_way_426044668", 230)], line="Wommack - Wayne 230"),
    "920637": dict(assumed=("ST_way_1092445069", 115), ends=[("ST_way_184547601", 115), ("ST_way_428933688", 115)], line="Laurinburg - Raeford 115"),
    "920653": dict(assumed=("ST_way_159455338", 230), ends=[("ST_way_159455338", 230), ("ST_way_167930675", 230)], line="Weatherspoon - Fayetteville 230"),
    "920659": dict(assumed=("ST_way_159455262", 230), ends=[("ST_way_159455262", 230), ("ST_way_181301315", 230)], line="Lee - Wommack 230"),
    "920663": dict(assumed=("ST_way_67757520", 230), ends=[("ST_way_159559238", 230), ("ST_way_67757520", 230)], line="Asheboro - Pleasant Garden 230"),
    "921335": dict(assumed=("ST_way_732806092", 115), ends=[("ST_way_732806092", 115), ("ST_way_184696358", 115)], line="Tri-County EMC - Mt Olive POD 115"),
    "923973": dict(assumed=("ST_way_159455260", 230), ends=[("ST_way_184544533", 230), ("ST_way_159455260", 230)], line="Laurinburg - Richmond 230"),
}
TAPPED_ON_MONITORED = {("920637", "Laurinburg - Raeford 115"), ("920653", "Weatherspoon - Fayetteville 230")}


def bus_node(model, site_for_name, kv):
    b = model.buses[(model.buses.site_for_name == site_for_name) & np.isclose(model.buses.kV, kv, rtol=0.03)]
    return None if b.empty else model.node(b.iloc[0]["bus"])


def main():
    model = DCModel(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export")
    br = model.br
    ncir = br["circuits"].fillna(1).clip(lower=1).to_numpy()
    idx = {n: i for i, n in enumerate(br["name"])}
    mon = [idx[m[2]] for m in MONITORED]

    # injection nodes
    nodes, keys = [], []
    for gid, p in POI.items():
        for role, (sfn, kv) in [("assumed", p["assumed"]), ("end1", p["ends"][0]), ("end2", p["ends"][1])]:
            n = bus_node(model, sfn, kv)
            if n is None:
                print(f"WARNING {gid} {role}: bus {sfn} {kv} kV not found")
            nodes.append(n)
            keys.append((gid, role))
    valid = [n for n in nodes if n is not None]
    pt = model.ptdf(model.x0, valid)[mon]                    # injection -> slack
    g = model.inj[(model.inj.kind != "ElmLod") & (model.inj.P_MW > 0)]
    w = (g.P_MW / g.P_MW.sum()).to_numpy()
    gsink = model.ptdf(model.x0, [model.node(b) for b in g.bus])[mon] @ w   # sink: generation pro-rata
    col = {}
    j = 0
    for k, n in zip(keys, nodes):
        if n is not None:
            col[k] = 100 * (pt[:, j] - gsink) / ncir[mon]
            j += 1

    # N-1 "loss of the parallel circuit" for multi-circuit elements: the remaining circuit of
    # element l picks up  LODF = (p_ll/n)/(1 - p_ll/n)  of the outaged circuit's flow (d_l/n)
    ends = sorted({model.f[l] for l in mon} | {model.t[l] for l in mon})
    pe = model.ptdf(model.x0, ends)[mon]
    pos = {nd: k for k, nd in enumerate(ends)}
    p_ll = np.array([pe[i, pos[model.f[l]]] - pe[i, pos[model.t[l]]] for i, l in enumerate(mon)])
    n_l = ncir[mon]
    lodf_par = np.where(n_l > 1, (p_ll / n_l) / (1 - p_ll / n_l), 0.0)
    col_n1 = {k: v * (1 + lodf_par) for k, v in col.items()}   # d/n + LODF * d/n

    duke = pd.read_csv(DUKE, encoding="utf-8-sig")
    duke["seg"] = duke["Line_NAME_OSM"]
    rows = []
    for (fac, ol, seg, note), i in zip(MONITORED, range(len(mon))):
        drow = duke[duke.seg == seg].iloc[0]
        for gid, p in POI.items():
            if pd.isna(drow.get(gid)) or (gid, "assumed") not in col:
                continue
            a = abs(col[(gid, "assumed")][i])
            e1, e2 = (abs(col[(gid, r)][i]) if (gid, r) in col else np.nan for r in ("end1", "end2"))
            tapped = (gid, fac.split(" 2")[0].split(" 1")[0] if False else fac) in TAPPED_ON_MONITORED or \
                any(gid == t[0] and fac.startswith(t[1].split(" ")[0]) for t in TAPPED_ON_MONITORED)
            lo, hi = (np.nan, np.nan) if tapped else (np.nanmin([e1, e2]), np.nanmax([e1, e2]))
            rows.append({"facility": fac, "OL": ol, "segment": seg, "circuits": int(ncir[mon[i]]),
                         "generator": gid, "POI_line": p["line"], "duke": drow[gid], "otg_assumed_poi": a,
                         "otg_n1_parallel": abs(col_n1[(gid, "assumed")][i]),
                         "n1_band_lo": lo * (1 + lodf_par[i]), "n1_band_hi": hi * (1 + lodf_par[i]),
                         "poi_band_lo": lo, "poi_band_hi": hi, "poi_on_monitored_line": tapped,
                         "abs_err_pp": abs(a - drow[gid]),
                         "err_to_band_pp": np.nan if tapped else (0.0 if lo <= drow[gid] <= hi else min(abs(drow[gid] - lo), abs(drow[gid] - hi)))})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "dfax_regenerated_table.csv", index=False)
    pd.DataFrame(MONITORED, columns=["facility", "duke_OL", "osm_segment", "note"]).to_csv(RES / "monitored_facilities.csv", index=False)

    # one value per facility/generator: Duke reports one value per facility; use the Duke segment of Fig. 11
    # for Lilesville and the segment with the largest |DFAX| elsewhere
    def pick(df):
        if df.facility.iloc[0].startswith("Lilesville"):
            return df[df.segment == MONITORED[0][2]].iloc[0]
        return df.loc[df.otg_assumed_poi.idxmax()]
    u = t.groupby(["facility", "generator"], group_keys=False).apply(pick).reset_index(drop=True)
    u.to_csv(RES / "dfax_regenerated_by_facility.csv", index=False)
    e = u.otg_assumed_poi - u.duke
    lil = u[u.facility.str.startswith("Lilesville")]
    el = lil.otg_assumed_poi - lil.duke
    print(u[["facility", "generator", "duke", "otg_assumed_poi", "poi_band_lo", "poi_band_hi", "abs_err_pp", "err_to_band_pp"]].round(2).to_string(index=False))
    en1 = lil.otg_n1_parallel - lil.duke
    print(f"\nLilesville N-1 (loss of parallel circuit): MAE {en1.abs().mean():.2f} pp, max {en1.abs().max():.2f} pp, "
          f"mean rel {(en1.abs() / lil.duke).mean() * 100:.1f} %, r {np.corrcoef(lil.otg_n1_parallel, lil.duke)[0, 1]:.3f}")
    print(f"Lilesville N-0 per circuit: MAE {el.abs().mean():.2f} pp, max {el.abs().max():.2f} pp, "
          f"mean rel {(el.abs() / lil.duke).mean() * 100:.1f} %, r {np.corrcoef(lil.otg_assumed_poi, lil.duke)[0, 1]:.3f}")
    print(f"4 facilities ({len(u)} pairs): MAE {e.abs().mean():.2f} pp, RMSE {np.sqrt((e ** 2).mean()):.2f} pp, "
          f"r {np.corrcoef(u.otg_assumed_poi, u.duke)[0, 1]:.2f}; within POI band "
          f"{(u.err_to_band_pp == 0).sum()}/{u.err_to_band_pp.notna().sum()}, "
          f"MAE to band {u.err_to_band_pp.mean():.2f} pp")

    # Fig. 11 regenerated
    lil = lil.sort_values("generator")
    x = np.arange(len(lil))
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.bar(x - 0.2, lil.duke, 0.4, label="DEP Cluster Study", color="#1f77b4", edgecolor="black")
    ax.bar(x + 0.2, lil.otg_n1_parallel, 0.4, label="OTG model (loss of parallel circuit)",
           color="#ff7f0e", edgecolor="black")
    err = np.vstack([lil.otg_n1_parallel - lil.n1_band_lo, lil.n1_band_hi - lil.otg_n1_parallel]).clip(min=0)
    ax.errorbar(x + 0.2, lil.otg_n1_parallel, yerr=err, fmt="none", ecolor="black", capsize=3,
                label="POI uncertainty (tap on Sub1-Sub2)")
    ax.set_xticks(x, lil.generator, rotation=90)
    ax.set_xlabel("Generator ID")
    ax.set_ylabel("DFAX [%]")
    ax.set_title("DFAX for line Lilesville – DPC Oakboro 230 kV White")
    ax.legend(fontsize=8)
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(RES / f"fig11_regenerated.{ext}", dpi=300)


if __name__ == "__main__":
    main()
