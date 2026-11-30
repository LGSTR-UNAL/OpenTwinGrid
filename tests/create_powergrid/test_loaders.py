import pandas as pd

from Create_PowerGrid.loaders import osm_loader
from Create_PowerGrid.schema import REQUIRED_COLUMNS


def _write(tmp_path):
    nodes = pd.DataFrame({
        "NODE_ID": ["n1", "n2", "n3"], "NAME": ["A", "B", "C"], "LAT": [35.0, 35.1, 35.2], "LON": [-80.0, -80.1, -80.2],
        "VOLTAGE": ["230;115", "230", "115"], "DEGREE": [2, 1, 1], "PUMA_ID": ["P1", "P1", "BOUNDARY"],
        "LOAD_PERCENT": [0.75, 0.25, 0.5], "geometry_centroid": ["POINT (-80 35)", "POINT (-80.1 35.1)", "POINT (-80.2 35.2)"],
    })
    lines = pd.DataFrame({
        "LINE_ID": ["l1", "l2"], "NAME": [None, "L2"], "VOLTAGE": ["230", "115"], "FROM_NODE": ["n1", "n1"], "TO_NODE": ["n2", "n3"],
        "geometry": ["LINESTRING (-80 35, -80.1 35.1)", "LINESTRING (-80 35, -80.2 35.2)"], "length_m": [1000.0, 2000.0],
        "operator": ["Duke", None], "circuits": [2, None], "wires": ["single", None],
    })
    tr = pd.DataFrame({"TRANSFORMER_ID": ["t1"], "NODE_ID": ["n1"], "voltage:primary": ["230000"], "voltage:secondary": ["115000"]})
    gen = pd.DataFrame({"NODE_ID": ["n1"], "PNAME_PLANT": ["Plant"], "GENID": ["G1"], "PLFUELCT": ["GAS"], "NAMEPCAP_GEN": [100.0],
                        "LAT": [35.0], "LON": [-80.0], "geometry": ["POINT (-80 35)"]})
    demand = pd.DataFrame({"timestamp": ["2022-01-01 00:00", "2022-01-01 01:00"], "P1": [100.0, 200.0]})
    paths = {}
    for name, df in (("nodes", nodes), ("lines", lines), ("transformers", tr), ("generators", gen), ("demand", demand)):
        paths[name] = tmp_path / f"{name}.csv"
        df.to_csv(paths[name], index=False)
    return paths


def test_osm_loader_produces_common_schema_and_keeps_line_fields(tmp_path):
    p = _write(tmp_path)
    r = osm_loader(p["nodes"], p["lines"], p["transformers"], p["generators"], p["demand"])
    for table, cols in REQUIRED_COLUMNS.items():
        assert set(cols) <= set(r[table].columns), table
    assert {"VOLTAGE", "circuits", "cables", "wires"} <= set(r["lines"].columns)
    assert r["lines"].loc[0, "NAME"] == "l1"
    assert r["transformers"].loc[0, "VOLTAGE_PRIMARY"] == 230000.0
    assert r["generators"].loc[0, "NAME"] == "Plant_G1"


def test_osm_loader_allocates_peak_hour_demand_by_load_percent(tmp_path):
    p = _write(tmp_path)
    loads = osm_loader(p["nodes"], p["lines"], p["transformers"], p["generators"], p["demand"])["loads"]
    assert loads.attrs["demand_hour"] == "2022-01-01 01:00"
    assert dict(zip(loads.NODE_ID, loads.CAPACITY_MW)) == {"n1": 150.0, "n2": 50.0}   # boundary node gets no load


def test_osm_loader_without_demand_returns_no_loads(tmp_path):
    p = _write(tmp_path)
    assert osm_loader(p["nodes"], p["lines"], p["transformers"], p["generators"])["loads"].empty
