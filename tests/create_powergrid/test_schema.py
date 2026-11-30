import math

import pandas as pd
import pytest

from Create_PowerGrid.schema import parse_voltage_kv, validate_schema


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("[99.]", 99.0),
        ("115.0;110.0", 115.0),
        ("[115]", 115.0),
        (99.0, 99.0),
        (None, None),
        ("", None),
    ],
)
def test_parse_voltage_kv(raw, expected):
    result = parse_voltage_kv(raw)
    if expected is None:
        assert result is None
    else:
        assert math.isclose(result, expected)


def test_validate_schema_passes_with_required_columns():
    df = pd.DataFrame(
        {
            "NODE_ID": [1],
            "NAME": ["a"],
            "LAT": [0.0],
            "LON": [0.0],
            "VOLTAGE_KV": [99.0],
            "geometry": ["POINT (0 0)"],
            "DEGREE": [1],
            "AREA": ["x"],
        }
    )
    assert validate_schema(df, "nodes") is df


def test_validate_schema_raises_on_missing_columns():
    df = pd.DataFrame({"NODE_ID": [1]})
    with pytest.raises(ValueError, match="missing required columns"):
        validate_schema(df, "nodes")


def test_validate_schema_raises_on_unknown_table():
    df = pd.DataFrame({"NODE_ID": [1]})
    with pytest.raises(ValueError, match="Unknown table_name"):
        validate_schema(df, "not_a_table")
