"""Export the DC-relevant network of a PowerFactory project to CSV (for dfax_montecarlo.py).

Runs inside the PowerFactory Python API (PowerFactory 2023 SP3, standalone Python 3.10).
It activates the project, runs a DC load flow (same command DFAX.py uses) and writes:

  dc_buses.csv     terminal id, name, site name/for_name, nominal kV, in-service flag
  dc_branches.csv  lines and transformers: from/to terminal, x [pu on 100 MVA], kind,
                   tower type, nominal kV, length, circuits, and the DC-flow P (MW) at bus1
  dc_couplers.csv  closed switches/couplers (their terminals are merged in the DC model)
  dc_injections.csv generators and loads: terminal, P (MW), reference-machine flag

The P flows let dfax_montecarlo.py check that its own DC solution reproduces PowerFactory's.

Usage:
    py -3.10 validation/dfax_export_pf.py --project "<PF project name>" [--out DIR]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PF_PYTHON = r"C:\Program Files\DIgSILENT\PowerFactory 2023 SP3\Python\3.10"
SBASE = 100.0


def _get(obj, *names, default=None):
    for n in names:
        try:
            v = obj.GetAttribute(n)
            if v is not None:
                return v
        except Exception:  # noqa: BLE001 - attribute not available in this object/version
            continue
    return default


def term_of(cub):
    if cub is None:
        return None
    return cub.cterm if hasattr(cub, "cterm") else _get(cub, "cterm")


def site_of(term):
    p = term.GetParent()            # ElmSubstat
    s = p.GetParent() if p is not None else None
    if s is not None and s.GetClassName() == "ElmSite":
        return s
    return p


def line_x_pu(line):
    """Positive-sequence reactance of an ElmLne in pu (all circuits in parallel)."""
    unom = _get(line, "Unom", "uknom") or term_of(line.bus1).uknom
    x_ohm = _get(line, "X1", "c:X1")
    src = "ElmLne.X1"
    if x_ohm is None:
        typ = line.typ_id
        if typ is not None and typ.GetClassName() == "TypLne":
            x_ohm = typ.xline * line.dline / max(line.nlnum, 1)
            src = "TypLne.xline"
    if x_ohm is None:
        return None, src, unom
    return x_ohm / (unom ** 2 / SBASE), src, unom


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", default=str(ROOT / "data" / "processed" / "OSM" / "DE-merge-towers-lwcc" / "dc_export"))
    args = ap.parse_args()
    sys.path.insert(0, PF_PYTHON)
    import pandas as pd
    import powerfactory as pf

    app = pf.GetApplication()
    if app is None:
        raise SystemExit("PowerFactory not available")
    if app.ActivateProject(args.project) != 0:
        raise SystemExit(f"Project not found: {args.project}")
    if app.GetActiveStudyCase() is None:  # a freshly activated project may have no active study case
        cases = app.GetProjectFolder('study').GetContents('*.IntCase', 1)
        if cases:
            cases[0].Activate()
    for net in app.GetProjectFolder('netdat').GetContents('*.ElmNet', 1):
        net.Activate()
    ldf = app.GetFromStudyCase("ComLdf")
    ldf.iopt_net = 2                     # DC load flow, as in Create_PowerGrid/DFAX.py
    if ldf.Execute() != 0:
        raise SystemExit("DC load flow failed")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tid = {}

    def term_id(t):
        return tid.setdefault(t.GetFullName(), len(tid))

    buses = []
    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        s = site_of(t)
        buses.append({"bus": term_id(t), "name": t.loc_name, "site": s.loc_name if s else "",
                      "site_for_name": getattr(s, "for_name", "") if s else "",
                      "kV": t.uknom, "outserv": int(t.outserv)})

    br = []
    for l in app.GetCalcRelevantObjects("*.ElmLne"):
        a, b = term_of(l.bus1), term_of(l.bus2)
        if a is None or b is None or l.outserv:
            continue
        x, src, unom = line_x_pu(l)
        typ = l.typ_id
        br.append({"kind": "line", "name": l.loc_name, "for_name": l.for_name,
                   "from": term_id(a), "to": term_id(b), "x_pu": x, "x_source": src, "kV": unom,
                   "type": typ.loc_name if typ else "", "length_km": l.dline, "circuits": l.nlnum,
                   "P_bus1_MW": _get(l, "m:P:bus1")})
    for t in app.GetCalcRelevantObjects("*.ElmTr2"):
        a, b = term_of(t.bushv), term_of(t.buslv)
        typ = t.typ_id
        if a is None or b is None or t.outserv or typ is None:
            continue
        x = typ.uktr / 100 * SBASE / typ.strn / max(t.ntnum, 1)
        br.append({"kind": "tr2", "name": t.loc_name, "from": term_id(a), "to": term_id(b),
                   "x_pu": x, "x_source": "TypTr2.uktr", "type": typ.loc_name,
                   "P_bus1_MW": _get(t, "m:P:bushv")})
    for t in app.GetCalcRelevantObjects("*.ElmTr3"):
        typ = t.typ_id
        hv, mv, lv = term_of(t.bushv), term_of(t.busmv), term_of(t.buslv)
        if typ is None or t.outserv or None in (hv, mv, lv):
            continue
        s = min(typ.strn3_h, typ.strn3_m, typ.strn3_l)
        xhm, xml, xlh = (typ.uktr3_h / 100 * SBASE / s, typ.uktr3_m / 100 * SBASE / s,
                         typ.uktr3_l / 100 * SBASE / s)
        star = term_id(t)               # fictitious star point
        buses.append({"bus": star, "name": t.loc_name + "_star", "site": "", "site_for_name": "",
                      "kV": 0, "outserv": 0})
        for term, xs in ((hv, (xhm + xlh - xml) / 2), (mv, (xhm + xml - xlh) / 2),
                         (lv, (xml + xlh - xhm) / 2)):
            br.append({"kind": "tr3", "name": t.loc_name, "from": term_id(term), "to": star,
                       "x_pu": max(xs, 1e-4), "x_source": "TypTr3 star", "type": typ.loc_name})

    cps = []
    for c in app.GetCalcRelevantObjects("*.ElmCoup"):
        a, b = term_of(c.bus1), term_of(c.bus2)
        if a is not None and b is not None and c.on_off and not c.outserv:
            cps.append({"from": term_id(a), "to": term_id(b), "name": c.loc_name})

    inj = []
    for g in app.GetCalcRelevantObjects("*.ElmSym") + app.GetCalcRelevantObjects("*.ElmGenstat"):
        t = term_of(g.bus1)
        if t is None or g.outserv:
            continue
        inj.append({"kind": g.GetClassName(), "name": g.loc_name, "bus": term_id(t),
                    "P_MW": _get(g, "m:P:bus1", "pgini"), "ip_ctrl": int(_get(g, "ip_ctrl", default=0) or 0)})
    for g in app.GetCalcRelevantObjects("*.ElmXnet"):
        t = term_of(g.bus1)
        if t is None or g.outserv:
            continue
        inj.append({"kind": "ElmXnet", "name": g.loc_name, "bus": term_id(t),
                    "P_MW": _get(g, "m:P:bus1", "pgini"),
                    "ip_ctrl": int(str(_get(g, "bustp", default="")).strip() == "SL")})
    for d in app.GetCalcRelevantObjects("*.ElmLod"):
        t = term_of(d.bus1)
        if t is None or d.outserv:
            continue
        inj.append({"kind": "ElmLod", "name": d.loc_name, "bus": term_id(t),
                    "P_MW": -abs(_get(d, "m:P:bus1", "plini") or 0.0), "ip_ctrl": 0})

    pd.DataFrame(buses).to_csv(out / "dc_buses.csv", index=False)
    pd.DataFrame(br).to_csv(out / "dc_branches.csv", index=False)
    pd.DataFrame(cps).to_csv(out / "dc_couplers.csv", index=False)
    pd.DataFrame(inj).to_csv(out / "dc_injections.csv", index=False)
    nx = sum(1 for b in br if b["x_pu"] is None)
    print(f"Exported {len(buses)} buses, {len(br)} branches ({nx} without x), {len(cps)} couplers, "
          f"{len(inj)} injections to {out}")


if __name__ == "__main__":
    main()
