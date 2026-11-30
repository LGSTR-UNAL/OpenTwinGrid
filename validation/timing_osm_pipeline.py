"""Wall-clock timing of the OpenTwinGrid public-data pipeline (code as on branch `main`).

Answers Energies review comment R2.4 (runtime / scalability evidence). It runs the same calls as
notebooks/1.05.df-open-street-maps-data-duke-energy.ipynb, stage by stage, and times each one
with time.perf_counter(). The package itself is NOT modified:

  * functions decorated with joblib `@memory.cache` are called through `.func`, so the timing
    is the real computation and not a cache hit;
  * the OSM download (Overpass, through osmnx) is timed separately and its result is stored in
    a pickle, so later repetitions (`--reuse-osm`) time only the processing. This mirrors the
    paper's statement that OSM data are downloaded once and then filtered for the zone.

Stages
  0 load_ba              parse_control_areas()                       (HIFLD control areas)
  1 osm_download         osm_query()                                 (Overpass API, network bound)
  2 osm_preprocess       endpoints, crossovers, node grouping
  3 osm_cleanup          duplicate removal / snapping
  4 merge_poles          osm_merge_poles_to_substations()
  5 keep_lwcc            osm_keep_lwcc()  (largest connected components)
  6 pumas                osm_intersect_pumas()   (TIGER PUMAs via pygris + load weights)
  7 egrid_generation     osm_egrid_generation()  (eGRID 2022 plants/generators)
  8 load_disaggregation  population_based_load_disaggregation()  (only with --demand-csv)

Usage (repository root, Python env with requirements.txt):
    python validation/timing_osm_pipeline.py --ba "Duke Energy" --repeats 3
    python validation/timing_osm_pipeline.py --ba "Duke Energy" --subset "CAROLINAS" --reuse-osm
    python validation/timing_osm_pipeline.py --ba PJM --bacodes PJM --repeats 1

Output: validation/results/timing_osm_<case>.csv (one row per stage and repetition, with
node/line counts) and timing_env_<case>.json (CPU, RAM, OS, Python and package versions).
"""
from __future__ import annotations

import argparse
import json
import pickle
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from opensource_transmission_network.config import EXTERNAL_DATA_DIR, INTERIM_DATA_DIR  # noqa: E402

REQUIRED_INPUTS = {
    EXTERNAL_DATA_DIR / "Control__Areas.geojson":
        "https://hifld-geoplatform.hub.arcgis.com/datasets/geoplatform::control-areas",
    EXTERNAL_DATA_DIR / "cb_2018_us_state_500k.shp":
        "https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_us_state_500k.zip",
}
EGRID = EXTERNAL_DATA_DIR / "egrid2022.xlsx"   # optional: stage skipped if absent
EGRID_URL = "https://www.epa.gov/egrid/download-data (eGRID2022 data file)"
DEMAND_INPUTS = {
    EXTERNAL_DATA_DIR / "census" / "usa_pd_2020_1km_ASCII_XYZ.csv":
        "https://hub.worldpop.org (USA population density 2020, 1 km, ASCII XYZ)",
}


def check_inputs(with_demand: bool) -> bool:
    need = dict(REQUIRED_INPUTS)
    if with_demand:
        need.update(DEMAND_INPUTS)
    missing = {p: url for p, url in need.items() if not p.exists()}
    for p, url in missing.items():
        print(f"MISSING  {p.relative_to(ROOT)}\n         source: {url}")
    if not EGRID.exists():
        print(f"OPTIONAL {EGRID.relative_to(ROOT)} not found -> egrid_generation stage skipped\n"
              f"         source: {EGRID_URL}")
    if missing:
        print("PUMA polygons are downloaded on the fly by pygris (internet access required).")
    return not missing


def environment() -> dict:
    env = {"timestamp": datetime.now().isoformat(timespec="seconds"),
           "os": platform.platform(), "python": sys.version.split()[0],
           "processor": platform.processor(), "machine": platform.machine()}
    try:
        import psutil
        env["cpu_physical_cores"] = psutil.cpu_count(logical=False)
        env["cpu_logical_cores"] = psutil.cpu_count(logical=True)
        env["cpu_max_mhz"] = getattr(psutil.cpu_freq(), "max", None)
        env["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
    except ImportError:
        pass
    for mod in ("geopandas", "shapely", "osmnx", "networkx", "pandas", "numpy", "pygris"):
        try:
            env[mod] = __import__(mod).__version__
        except Exception:  # noqa: BLE001
            env[mod] = None
    return env


def _size(obj) -> dict:
    """Rows of each (geo)dataframe in the stage output, for the scaling plot."""
    objs = obj if isinstance(obj, tuple) else (obj,)
    return {f"rows_{i}": len(o) for i, o in enumerate(objs) if hasattr(o, "__len__") and hasattr(o, "columns")}


def timed(records, rep, stage, fn, *a, **kw):
    t0 = time.perf_counter()
    out = fn(*a, **kw)
    dt = time.perf_counter() - t0
    records.append({"repeat": rep, "stage": stage, "seconds": dt, **_size(out)})
    print(f"  rep {rep}  {stage:<20s} {dt:9.2f} s  {_size(out)}")
    return out


def download_with_retry(records, rep, query, gdf_ba, max_retries):
    """Overpass often answers 429/502/504 when busy: retry with exponential backoff.
    Only the successful attempt is timed; the number of failed attempts is recorded."""
    wait = 30
    for attempt in range(max_retries + 1):
        try:
            t0 = time.perf_counter()
            out = query(gdf_ba)
            dt = time.perf_counter() - t0
            records.append({"repeat": rep, "stage": "osm_download", "seconds": dt,
                            "failed_attempts": attempt, **_size(out)})
            print(f"  rep {rep}  {'osm_download':<20s} {dt:9.2f} s  (failed attempts: {attempt})")
            return out
        except Exception as exc:  # noqa: BLE001 - osmnx raises several HTTP error types
            if attempt == max_retries:
                raise
            print(f"  Overpass error ({type(exc).__name__}); retry in {wait} s")
            time.sleep(wait)
            wait = min(wait * 2, 900)


def run(args):
    from opensource_transmission_network.dataset import parse_control_areas
    from opensource_transmission_network.openstreetmaps import main as otg
    import osmnx as ox
    ox.settings.requests_timeout = 900
    if args.overpass_url:
        ox.settings.overpass_url = args.overpass_url

    case = (args.ba + ("_" + args.subset if args.subset else "")).replace(" ", "_")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    osm_pickle = INTERIM_DATA_DIR / "timing" / f"osm_raw_{case}.pkl"
    osm_pickle.parent.mkdir(parents=True, exist_ok=True)
    unwrap = lambda f: getattr(f, "func", f)  # bypass joblib cache  # noqa: E731

    records = []
    for rep in range(1, args.repeats + 1):
        gdf_ba = timed(records, rep, "load_ba", parse_control_areas, ba=args.ba)
        if args.subset:
            gdf_ba = gdf_ba[gdf_ba.NAME.str.contains(args.subset.upper())]

        if args.reuse_osm and osm_pickle.exists():
            with open(osm_pickle, "rb") as fh:
                lines, nodes, _hull = pickle.load(fh)
        else:
            lines, nodes, _hull = download_with_retry(records, rep, unwrap(otg.osm_query), gdf_ba,
                                                      args.max_retries)
            with open(osm_pickle, "wb") as fh:
                pickle.dump((lines, nodes, _hull), fh)

        n, l, tr = timed(records, rep, "osm_preprocess", unwrap(otg.osm_preprocess), lines, nodes)
        n, l, tr = timed(records, rep, "osm_cleanup", unwrap(otg.osm_cleanup), n, l, tr)
        if not args.no_merge:
            n, l = timed(records, rep, "merge_poles", unwrap(otg.osm_merge_poles_to_substations), n, l)
        n, l, tr = timed(records, rep, "keep_lwcc", otg.osm_keep_lwcc, n, l, tr, numnodes=args.lwcc_nodes)
        n_p, gdf_pumas = timed(records, rep, "pumas", unwrap(otg.osm_intersect_pumas), n, gdf_ba)
        if EGRID.exists():
            timed(records, rep, "egrid_generation", unwrap(otg.osm_egrid_generation), n_p, gdf_ba,
                  bacode_list=args.bacodes)
        if args.demand_csv:
            from opensource_transmission_network.openstreetmaps.region_load import (
                population_based_load_disaggregation)
            df_dem = pd.read_csv(args.demand_csv, index_col=0, parse_dates=True)
            timed(records, rep, "load_disaggregation", population_based_load_disaggregation,
                  gdf_ba, gdf_pumas, df_dem)
        records.append({"repeat": rep, "stage": "final_size", "seconds": float("nan"),
                        "rows_0": len(n_p), "rows_1": len(l), "rows_2": len(tr)})
        args.reuse_osm = True    # download only in the first repetition

    df = pd.DataFrame(records)
    df.to_csv(out_dir / f"timing_osm_{case}.csv", index=False)
    (out_dir / f"timing_env_{case}.json").write_text(json.dumps(environment(), indent=2))
    summ = df[df.stage != "final_size"].groupby("stage", sort=False)["seconds"].agg(["median", "min", "max", "count"])
    print("\n", summ.round(2).to_string())
    print(f"\nTotal (median, excluding download): "
          f"{summ.drop(index='osm_download', errors='ignore')['median'].sum():.1f} s")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ba", default="Duke Energy", help='"Duke Energy", "PJM" or "CAISO"')
    ap.add_argument("--subset", default=None, help="keep control areas whose NAME contains this text")
    ap.add_argument("--bacodes", nargs="+", default=["DUK", "CPLE", "CPLW"])
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--reuse-osm", action="store_true", help="skip download if a stored OSM pickle exists")
    ap.add_argument("--no-merge", action="store_true", help="skip osm_merge_poles_to_substations")
    ap.add_argument("--lwcc-nodes", type=int, default=500)
    ap.add_argument("--demand-csv", default=None, help="hourly BA demand (index=timestamp) to time load disaggregation")
    ap.add_argument("--max-retries", type=int, default=6)
    ap.add_argument("--overpass-url", default=None,
                    help="alternative Overpass endpoint, e.g. https://overpass.kumi.systems/api")
    ap.add_argument("--out", default=str(ROOT / "validation" / "results"))
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()
    ok = check_inputs(bool(args.demand_csv))
    if args.check_only or not ok:
        sys.exit(0 if ok else 1)
    run(args)


if __name__ == "__main__":
    main()
