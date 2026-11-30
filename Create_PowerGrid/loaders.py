"""Loader that translates the CSV network exported by the OSM pipeline
(opensource_transmission_network.openstreetmaps.export) into the common
schema defined in schema.py.

Besides the required schema columns, the raw OSM fields used to build the
lines (VOLTAGE, circuits, cables, wires) are kept, because build_lines()
derives the number of circuits and the bundle of each line from them.
"""
import numpy as np
import pandas as pd

from Create_PowerGrid.schema import parse_voltage_kv, validate_schema

DEFAULT_POWER_FACTOR = 0.95


def _to_volts(value):
    """OSM transformer voltages are given in volts ('230000'); keep the first value."""
    if pd.isna(value):
        return np.nan
    try:
        return float(str(value).split(";")[0])
    except ValueError:
        return np.nan


def osm_loader(nodes_path, lines_path, transformers_path, generators_path, demand_path=None,
               area_column: str = "PUMA_ID", demand_column: str = "PUMA_ID", demand_hour=None) -> dict:
    """Load an OSM network export (nodes/lines/transformers/generators/demand CSV).

    Loads: the demand of each area (column of demand.csv) at `demand_hour` is
    distributed among its nodes with the node LOAD_PERCENT (Eq. 1 of the OTG
    paper). `area_column` is the PowerFactory area of each node (e.g. PUMA or
    PJM zone); `demand_column` is the node column that matches the columns of
    demand.csv (PUMA). With demand_hour=None the hour of maximum total demand is used.
    Nodes outside the balancing authority (area 'BOUNDARY') get no load.
    """
    nodes_raw = pd.read_csv(nodes_path, low_memory=False)
    nodes = nodes_raw.copy()
    nodes["VOLTAGE_KV"] = nodes["VOLTAGE"].apply(parse_voltage_kv)
    nodes["AREA"] = nodes[area_column] if area_column in nodes.columns else pd.NA
    if "geometry" not in nodes.columns:
        nodes["geometry"] = nodes.get("geometry_centroid", pd.NA)
    validate_schema(nodes, "nodes")

    lines = pd.read_csv(lines_path, low_memory=False)
    lines["NAME"] = lines["NAME"].fillna(lines["LINE_ID"]).astype(str)
    lines["VOLTAGE_KV"] = lines["VOLTAGE"].apply(parse_voltage_kv)
    lines["LENGTH_M"] = lines["length_m"]
    lines["OWNER"] = lines.get("operator", pd.Series(index=lines.index, dtype=object)).fillna("Not Available")
    lines["STATUS"] = "in service"
    for col in ("circuits", "cables", "wires"):
        if col not in lines.columns:
            lines[col] = np.nan
    validate_schema(lines, "lines")

    tr = pd.read_csv(transformers_path, low_memory=False)
    transformers = pd.DataFrame({
        "TRANSFORMER_ID": tr["TRANSFORMER_ID"],
        "NODE_ID": tr["NODE_ID"],
        "MVA": pd.to_numeric(tr.get("rating"), errors="coerce") if "rating" in tr.columns else np.nan,
        "VOLTAGE_PRIMARY": tr["voltage:primary"].apply(_to_volts),
        "VOLTAGE_SECONDARY": tr["voltage:secondary"].apply(_to_volts),
        "VOLTAGE_TERTIARY": tr["voltage:tertiary"].apply(_to_volts) if "voltage:tertiary" in tr.columns else np.nan,
    })
    validate_schema(transformers, "transformers")

    gen = pd.read_csv(generators_path, low_memory=False)
    gen_id = gen["GENID"].astype(str) if "GENID" in gen.columns else gen.index.astype(str)
    generators = pd.DataFrame({
        "NODE_ID": gen["NODE_ID"],
        "NAME": gen["PNAME_PLANT"].astype(str) + "_" + gen_id,
        "FUEL_TYPE": gen["PLFUELCT"],
        "CAPACITY_MW": pd.to_numeric(gen["NAMEPCAP_GEN"], errors="coerce").fillna(0.0),
        "LAT": gen["LAT"],
        "LON": gen["LON"],
        "geometry": gen.get("geometry", pd.Series(index=gen.index, dtype=object)),
    })
    validate_schema(generators, "generators")

    if demand_path is not None and "LOAD_PERCENT" in nodes.columns:
        demand = pd.read_csv(demand_path, index_col=0)
        hour = demand.sum(axis=1).idxmax() if demand_hour is None else demand_hour
        area_demand = demand.loc[hour]
        p = nodes["LOAD_PERCENT"].fillna(0.0) * nodes[demand_column].map(area_demand).fillna(0.0)
        loads = pd.DataFrame({"NODE_ID": nodes["NODE_ID"], "CAPACITY_MW": p, "POWER_FACTOR": DEFAULT_POWER_FACTOR})
        loads = loads[loads["CAPACITY_MW"] > 0].reset_index(drop=True)
        loads.attrs["demand_hour"] = str(hour)
    else:
        loads = pd.DataFrame(columns=["NODE_ID", "CAPACITY_MW", "POWER_FACTOR"])
    validate_schema(loads, "loads")

    return {"nodes": nodes, "lines": lines, "transformers": transformers, "generators": generators, "loads": loads}
