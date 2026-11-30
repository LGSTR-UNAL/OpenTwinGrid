"""Sensitivity of per-unit-length line parameters to tower-geometry and conductor errors.

Answers Energies review comments R1.1 and R2.2: how much do |R|/l, |X|/l and B/l change when
the tower dimensions estimated from street-level imagery (phase spacing, conductor height) or
the assumed conductor (calibre, number of sub-conductors) are wrong?

The calculation uses the same inputs PowerFactory receives in Create_grid.py
(data/elements/TypTow.csv and TypCon.csv) and the classical positive-sequence expressions for a
transposed line:

    x1 = omega * mu0/(2 pi) * ln(GMD / GMR_b)                 [ohm/km]
    b1 = omega * 2 pi eps0 / (ln(GMD / r_b) - ln(Hm / Hs))      [uS/km]   (earth images)
    r1 = r_sub / n                                              [ohm/km]

GMR_b and r_b are the bundle equivalents of the sub-conductor GMR (TypCon.erpha) and outer
radius (TypCon.diaco/2). Positive-sequence x1 and r1 do not depend on conductor height; b1 does
only through the earth images, so the height sweep is reported for b1.

Usage (from the repository root):
    python validation/sensitivity_line_geometry.py [--out validation/results]
"""
from __future__ import annotations

import argparse
import math
import re
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ELEMENTS = ROOT / "data" / "elements"
F_HZ = 60.0
OMEGA = 2 * math.pi * F_HZ
MU0_2PI = 2e-7 * 1e3          # H/km
EPS0 = 8.854e-12 * 1e3         # F/km (per km of line)
USETEX = False                 # set by --usetex

# Standard ACSR sizes (kcmil) used for the "one calibre up / down" check.
ACSR_KCMIL = {"Linnet": 336.4, "Ibis": 397.5, "Hawk": 477.0, "Flicker": 477.0,
              "Parakeet": 556.5, "Dove": 556.5, "Peacock": 605.0, "Grosbeak": 636.0,
              "Drake": 795.0, "Cardinal": 954.0}
CALIBRE_LADDER = [336.4, 397.5, 477.0, 556.5, 605.0, 636.0, 795.0, 954.0]


# --------------------------------------------------------------------------- input parsing
def _floats(text: str) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+\.?\d*", text)]


def load_towers() -> pd.DataFrame:
    tow = pd.read_csv(ELEMENTS / "TypTow.csv")
    tow["loc_name"] = tow["loc_name"].str.strip()
    rows = []
    for _, t in tow.iterrows():
        circuits = str(t["xy_c"]).split(";")
        conds = str(t["pcond_c"]).strip("[]").split(";")
        # first circuit only: x1..x3, y1..y3
        v = _floats(circuits[0])
        phases = list(zip(v[0:3], v[3:6]))
        rows.append({"tower": t["loc_name"], "circuits": int(t["nlcir"]),
                     "conductor": conds[0].strip(), "phases": phases})
    return pd.DataFrame(rows)


def load_conductors() -> pd.DataFrame:
    con = pd.read_csv(ELEMENTS / "TypCon.csv")
    con["loc_name"] = con["loc_name"].str.strip()
    return con.set_index("loc_name")


def kcmil_of(desc: str) -> float | None:
    for name, kc in ACSR_KCMIL.items():
        if name.lower() in str(desc).lower():
            return kc
    m = re.search(r"(\d{3})\s*MCM", str(desc))
    return float(m.group(1)) if m else None


# --------------------------------------------------------------------------- physics
def bundle_equivalent(radius_m: float, n: int, spacing_m: float) -> float:
    """Equivalent radius of a symmetric bundle of n sub-conductors with spacing s."""
    if n <= 1:
        return radius_m
    rb = spacing_m / (2 * math.sin(math.pi / n))     # bundle circle radius
    return (n * radius_m * rb ** (n - 1)) ** (1.0 / n)


def line_params(phases, gmr_m, rad_m, r_sub, n_sub, s_sub):
    """Positive-sequence r1 [ohm/km], x1 [ohm/km], b1 [uS/km] for one transposed circuit."""
    p = [np.array(xy, dtype=float) for xy in phases]
    pairs = [(0, 1), (1, 2), (0, 2)]
    gmd = np.prod([np.linalg.norm(p[i] - p[j]) for i, j in pairs]) ** (1 / 3)
    gmr_b = bundle_equivalent(gmr_m, n_sub, s_sub)
    rad_b = bundle_equivalent(rad_m, n_sub, s_sub)
    x1 = OMEGA * MU0_2PI * math.log(gmd / gmr_b)
    # earth images (perfect conductor): Hm mutual, Hs self
    img = [np.array([xy[0], -xy[1]]) for xy in p]
    hm = np.prod([np.linalg.norm(p[i] - img[j]) for i, j in pairs]) ** (1 / 3)
    hs = np.prod([2 * xy[1] for xy in p]) ** (1 / 3)
    c1 = 2 * math.pi * EPS0 / (math.log(gmd / rad_b) - math.log(hm / hs))
    b1 = OMEGA * c1 * 1e6
    return r_sub / n_sub, x1, b1, gmd


def scale_spacing(phases, k):
    """Scale phase-to-phase distances by k about the phase centroid (height of centroid kept)."""
    c = np.mean(np.array(phases, dtype=float), axis=0)
    return [tuple(c + k * (np.array(xy) - c)) for xy in phases]


def shift_height(phases, dh):
    return [(x, y + dh) for x, y in phases]


# --------------------------------------------------------------------------- analysis
def base_case(towers, cons):
    out = []
    for _, t in towers.iterrows():
        if t["conductor"] not in cons.index:
            continue
        c = cons.loc[t["conductor"]]
        args = dict(gmr_m=c["erpha"] / 1e3, rad_m=c["diaco"] / 2e3, r_sub=c["rpha"],
                    n_sub=int(c["e:ncsub"]), s_sub=c["dsubc"])
        r1, x1, b1, gmd = line_params(t["phases"], **args)
        out.append({**t.to_dict(), **args, "kV": c["uline"], "kcmil": kcmil_of(c["desc"]),
                    "r1": r1, "x1": x1, "b1": b1, "GMD": gmd})
    return pd.DataFrame(out)


def sweeps(base: pd.DataFrame) -> pd.DataFrame:
    rec = []
    keys = ["gmr_m", "rad_m", "r_sub", "n_sub", "s_sub"]
    for _, b in base.iterrows():
        a0 = {k: b[k] for k in keys}

        def add(kind, value, phases=b["phases"], **over):
            r1, x1, b1, _ = line_params(phases, **{**a0, **over})
            rec.append({"tower": b["tower"], "kV": b["kV"], "circuits": b["circuits"],
                        "kind": kind, "value": value,
                        "dr_pct": 100 * (r1 / b["r1"] - 1), "dx_pct": 100 * (x1 / b["x1"] - 1),
                        "db_pct": 100 * (b1 / b["b1"] - 1)})

        for k in np.round(np.arange(0.70, 1.301, 0.05), 2):
            add("spacing_factor", k, phases=scale_spacing(b["phases"], k))
        for dh in np.arange(-6, 6.1, 1.0):
            add("height_offset_m", dh, phases=shift_height(b["phases"], dh))
        for k in np.round(np.arange(0.70, 1.301, 0.05), 2):   # conductor radius only (geometry)
            add("radius_factor", k, gmr_m=a0["gmr_m"] * k, rad_m=a0["rad_m"] * k)
        for n in sorted({1, 2, 3, 4} - {int(a0["n_sub"])}):
            add("n_subconductors", n, n_sub=n)
        if b["kcmil"]:                                        # one standard calibre up/down
            i = int(np.argmin([abs(v - b["kcmil"]) for v in CALIBRE_LADDER]))
            for j in (i - 1, i + 1):
                if 0 <= j < len(CALIBRE_LADDER):
                    ratio = CALIBRE_LADDER[j] / b["kcmil"]   # area ratio
                    add("calibre_kcmil", CALIBRE_LADDER[j], r_sub=a0["r_sub"] / ratio,
                        gmr_m=a0["gmr_m"] * math.sqrt(ratio), rad_m=a0["rad_m"] * math.sqrt(ratio))
    return pd.DataFrame(rec)


def plot(sw: pd.DataFrame, base: pd.DataFrame, out: Path):
    style = ROOT / "plot_styles" / "paper.mplstyle"
    if style.exists():
        plt.style.use(style)
    plt.rcParams["text.usetex"] = USETEX
    pct = r"(\%)" if USETEX else "(%)"
    single = base[base["circuits"] == 1].copy()
    single["kV_tower"] = single["tower"].str.extract(r"(\d+)kV")[0].astype(float)
    # towers 100-161 kV share geometry and conductor: plot them as one curve
    single["group"] = np.where(single["kV_tower"] <= 161, "100-161 kV",
                               single["kV_tower"].map(lambda v: f"{v:.0f} kV"))
    single = single.sort_values("kV_tower").drop_duplicates("group")
    fig, ax = plt.subplots(1, 3, figsize=(11, 3.4), sharey=False)
    panels = [("spacing_factor", "dx_pct", "Phase-spacing factor (-)", r"$\Delta X/X$ " + pct),
              ("radius_factor", "dx_pct", "Conductor-radius factor (-)", r"$\Delta X/X$ " + pct),
              ("height_offset_m", "db_pct", "Conductor-height offset (m)", r"$\Delta B/B$ " + pct)]
    for a, (kind, col, xl, yl) in zip(ax, panels):
        for _, t in single.iterrows():
            d = sw[(sw.tower == t.tower) & (sw.kind == kind)]
            a.plot(d["value"], d[col], marker="o", ms=3, label=t.group)
        a.axhline(0, color="k", lw=0.5)
        a.tick_params(direction="out", pad=3)
        a.set_xlabel(xl)
        a.set_ylabel(yl)
        a.grid(alpha=0.3)
    ax[0].legend(fontsize=8)
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(out / f"sensitivity_line_params.{ext}", dpi=300)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "validation" / "results"))
    ap.add_argument("--usetex", action="store_true", help="render text with LaTeX (paper style)")
    args = ap.parse_args()
    global USETEX
    USETEX = args.usetex
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    base = base_case(load_towers(), load_conductors())
    sw = sweeps(base)
    base.drop(columns=["phases"]).to_csv(out / "line_params_base.csv", index=False)
    sw.to_csv(out / "sensitivity_line_params.csv", index=False)
    plot(sw, base, out)

    # compact summary table for the response letter
    pick = {"spacing_factor": [0.8, 1.2], "radius_factor": [0.8, 1.2], "height_offset_m": [-5.0, 5.0]}
    rows = []
    for _, b in base.iterrows():
        d = sw[sw.tower == b.tower]
        row = {"tower": b.tower, "x1 [ohm/km]": round(b.x1, 3), "r1 [ohm/km]": round(b.r1, 3),
               "b1 [uS/km]": round(b.b1, 2)}
        for kind, vals in pick.items():
            for v in vals:
                s = d[(d.kind == kind) & np.isclose(d.value, v)].iloc[0]
                col = "db_pct" if kind == "height_offset_m" else "dx_pct"
                row[f"{kind}={v:+g}: {col}"] = round(s[col], 1)
        for _, s in d[d.kind == "calibre_kcmil"].iterrows():
            row[f"calibre {s.value:g} kcmil: dr/dx %"] = f"{s.dr_pct:+.0f}/{s.dx_pct:+.1f}"
        for _, s in d[d.kind == "n_subconductors"].iterrows():
            row[f"n_sub={int(s.value)}: dx %"] = round(s.dx_pct, 1)
        rows.append(row)
    summary = pd.DataFrame(rows)
    summary.to_csv(out / "sensitivity_summary.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 40):
        print(summary.to_string(index=False))
    print(f"\nResults written to {out}")


if __name__ == "__main__":
    main()
