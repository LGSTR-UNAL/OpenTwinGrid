"""Common Nodes/Lines/Transformers/Generators/Loads schema shared by every
region-specific loader in loaders.py, so build_* grid-creation functions
can stay region-agnostic.
"""
import re

import pandas as pd

REQUIRED_COLUMNS = {
    "nodes": ["NODE_ID", "NAME", "LAT", "LON", "VOLTAGE_KV", "geometry", "DEGREE", "AREA"],
    "lines": ["LINE_ID", "NAME", "FROM_NODE", "TO_NODE", "VOLTAGE_KV", "LENGTH_M", "STATUS", "OWNER", "geometry"],
    "transformers": ["TRANSFORMER_ID", "NODE_ID", "MVA", "VOLTAGE_PRIMARY", "VOLTAGE_SECONDARY", "VOLTAGE_TERTIARY"],
    "generators": ["NODE_ID", "NAME", "FUEL_TYPE", "CAPACITY_MW", "LAT", "LON", "geometry"],
    "loads": ["NODE_ID", "CAPACITY_MW", "POWER_FACTOR"],
}


def parse_voltage_kv(raw) -> float | None:
    """Extract the highest numeric voltage (kV) out of a raw value that may be
    a plain number, a Python-list-like string ('[99.]'), or a semicolon-
    separated string ('115.0;110.0'). Returns None if no number is found.
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    numbers = re.findall(r"[-+]?\d*\.?\d+", str(raw))
    if not numbers:
        return None
    return max(float(n) for n in numbers)


def validate_schema(df: pd.DataFrame, table_name: str) -> pd.DataFrame:
    """Raise ValueError if df is missing any required column for table_name."""
    if table_name not in REQUIRED_COLUMNS:
        raise ValueError(f"Unknown table_name '{table_name}', expected one of {sorted(REQUIRED_COLUMNS)}")
    required = REQUIRED_COLUMNS[table_name]
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(
            f"DataFrame for table '{table_name}' is missing required columns: {missing}. "
            f"Required: {required}. Got: {list(df.columns)}"
        )
    return df
