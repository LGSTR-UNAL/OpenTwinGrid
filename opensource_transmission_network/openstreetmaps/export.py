from pathlib import Path

from exceptiongroup import catch
import typer
import geopandas as gpd
import pandas as pd

from opensource_transmission_network.config import logger

def _convert_voltage_to_kv(
    df: pd.DataFrame,
    col: str = "VOLTAGE"
) -> pd.DataFrame:
    """
    Convert a semicolon-delimited string of voltages (in volts) in `col`
    into kilovolts, and store the result in `new_col` (or overwrite `col`).

    Example entry: "230000;100000;500000" → "230;100;500"

    Parameters
    ----------
    df : pd.DataFrame
        The DataFrame containing the voltage column.
    col : str, default "VOLTAGE"
        Name of the column with semicolon‑delimited voltages (as strings).
    
    Returns
    -------
    pd.DataFrame
        The same DataFrame, with the converted column added/overwritten.
    """
    
    def _to_kv_list(s: str) -> str:
        # split the string, convert each to int, divide by 1000, then back to string
        kv_vals = []
        for part in s.split(";"):
            try:
                v = int(part)
                if v <= 10:
                    # if the voltage is less than or equal to 10, skip it
                    continue
            except ValueError:
                # if conversion fails, keep the original value
                # kv_vals.append(part)
                continue
            kv = v / 1000
            # if it's an integer number of kV, drop the decimal; else keep as float
            if kv.is_integer():
                kv_vals.append(str(int(kv)))
            else:
                kv_vals.append(str(kv))
        return ";".join(kv_vals)

    df[col] = df[col].apply(_to_kv_list)
    return df


def _rename_ensure_reorder_nodes(
    gdf: gpd.GeoDataFrame,
    gdf_lines: gpd.GeoDataFrame,
    rename_map: dict
) -> gpd.GeoDataFrame:
    """
    Rename columns, enforce node-specific checks, and reorder columns for nodes.
    """
    df = gdf.copy()
    # Rename
    df = df.rename(columns=rename_map)

    # Ensure unique IDs and required fields
    df.insert(0, 'NODE_ID', df.index)
    df['NODE_ID'] = df['NODE_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    df['OSM_ID'] = df['OSM_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    df['LAT'] = df.geometry_centroid.map(lambda x: x.coords[0][1])
    df['LON'] = df.geometry_centroid.map(lambda x: x.coords[0][0])
    df['NAME'] = df['NAME'].fillna("UNKNOWN")

    # Reorder based on desired_node_order
    desired_node_order = [
        'NODE_ID', 'NAME', 'LAT', 'LON', 'LINE_ID',
        'VOLTAGE', 'DEGREE', 'PUMA_ID', 'LOAD_PERCENT',
        'OSM_ID', 'power'
    ]

    # Ensure the columns are ordered correctly
    ordered = [col for col in desired_node_order if col in df.columns]
    leftover = [col for col in df.columns if col not in ordered and col != '_priority']
    df = df[ordered + leftover]

    # Process the VOLTAGE column from Volts to kV
    df = _convert_voltage_to_kv(df, col='VOLTAGE')

    # Replace in the column NAME every character '/', ',', ';' with '_'
    df['NAME'] = df['NAME'].str.replace(r'[\/\,;\?]', '_', regex=True)

    return df


def _rename_ensure_reorder_lines(
    gdf: gpd.GeoDataFrame,
    rename_map: dict
) -> gpd.GeoDataFrame:
    """
    Rename columns and reorder for lines.
    """
    df = gdf.copy()
    # Rename
    df = df.rename(columns=rename_map)

    df.insert(0, 'LINE_ID', df.index)
    df['LINE_ID'] = df['LINE_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    df['OSM_ID'] = df['OSM_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    df['FROM_NODE'] = df['FROM_NODE'].map(lambda x: f"{x[0]}_{x[1]}")
    df['TO_NODE'] = df['TO_NODE'].map(lambda x: f"{x[0]}_{x[1]}")

    # Define desired column order for lines
    desired_line_order = [
        'LINE_ID', 'NAME', 'VOLTAGE', 'FROM_NODE', 'TO_NODE', 'OSM_ID', 'geometry', ...
    ]
    ordered = [col for col in desired_line_order if col in df.columns]
    leftover = [col for col in df.columns if col not in ordered]
    df = df[ordered + leftover]

    # Process the VOLTAGE column from Volts to kV
    df = _convert_voltage_to_kv(df, col='VOLTAGE')

    # Replace in the column NAME every character '/', ',', ';' with '_'
    df['NAME'] = df['NAME'].str.replace(r'[\/,;=]', '_', regex=True)

    return df


def _rename_ensure_reorder_transformers(
    gdf: gpd.GeoDataFrame,
    rename_map: dict
) -> gpd.GeoDataFrame:
    """
    Rename columns and reorder for transformers.
    """
    df = gdf.copy()
    # Rename
    df = df.rename(columns=rename_map)

    df.insert(0, 'TRANSFORMER_ID', df.index)

    df['NODE_ID'] = df['NODE_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    df['TRANSFORMER_ID'] = df['TRANSFORMER_ID'].map(lambda x: f"{x[0]}_{x[1]}")

    # Define desired column order for transformers
    desired_transformer_order = [
        'TRANSFORMER_ID', 'NODE_ID'
    ]
    ordered = [col for col in desired_transformer_order if col in df.columns]
    leftover = [col for col in df.columns if col not in ordered]
    df = df[ordered + leftover]

    return df


def _rename_ensure_reorder_generators(
    gdf: gpd.GeoDataFrame,
    rename_map: dict
) -> gpd.GeoDataFrame:
    """
    Rename columns and reorder for generators.
    """
    df = gdf.copy()
    # Rename
    df = df.rename(columns=rename_map)

    df['NODE_ID'] = df['NODE_ID'].map(lambda x: f"{x[0]}_{x[1]}")

    # Define desired column order for generators
    desired_generator_order = [
        'NODE_ID', 'ORISPL', 'PLFUELCT', 'NAMEPCAP_GEN', 'NAMEPCAP_PLANT', 'YEAR_GEN', 'YEAR_PLANT',
        'GENYRONL', 'GENYRRET', 'DISTANCE_TO_SUBSTATION'
    ]
    ordered = [col for col in desired_generator_order if col in df.columns]
    leftover = [col for col in df.columns if col not in ordered]
    df = df[ordered + leftover]

    return df



def export_osm_power_network(
    outpath: Path,
    gdf_nodes: gpd.GeoDataFrame,
    gdf_lines: gpd.GeoDataFrame,
    gdf_transformers: gpd.GeoDataFrame,
    gdf_generators: gpd.GeoDataFrame,
    df_demand: pd.DataFrame,
):
    """
    Export power network dataframes to separate CSV files under `outpath`.

    Columns will be renamed to match existing format using provided mappings.
    """
    logger.info(f"Exporting dataframes to {outpath}")
    outpath.mkdir(parents=True, exist_ok=True)

    # Column rename mappings
    node_rename_map = {
        'member_id': 'OSM_ID',
        'name': 'NAME',
        'voltage': 'VOLTAGE',
    }
    line_rename_map = {
        'member_id': 'OSM_ID',
        'name': 'NAME',
        'voltage': 'VOLTAGE',
        'start': 'FROM_NODE',
        'end': 'TO_NODE'
    }
    transformer_rename_map = {
        'node_id': 'NODE_ID'
    }
    generator_rename_map = {}

    # Remove lines that have the same start and end node
    gdf_lines_filtered = gdf_lines[ gdf_lines['start'] != gdf_lines['end'] ]

    # Process each DataFrame
    gdf_nodes_out = _rename_ensure_reorder_nodes(
        gdf=gdf_nodes,
        gdf_lines=gdf_lines_filtered,
        rename_map=node_rename_map
    )
    
    gdf_lines_out = _rename_ensure_reorder_lines(
        gdf=gdf_lines_filtered,
        rename_map=line_rename_map
    )
    gdf_transformers_out = _rename_ensure_reorder_transformers(
        gdf=gdf_transformers,
        rename_map=transformer_rename_map
    )
    gdf_generators_out = _rename_ensure_reorder_generators(
        gdf=gdf_generators,
        rename_map=generator_rename_map
    )

    df_demand_out = df_demand.copy()
    df_demand_out.reset_index(inplace=True)

    # Export to CSV
    outputs = {
        'nodes.csv': gdf_nodes_out,
        'lines.csv': gdf_lines_out,
        'transformers.csv': gdf_transformers_out,
        'generators.csv': gdf_generators_out,
        'demand.csv': df_demand_out
    }


    for fname, df in outputs.items():
        target = outpath / fname
        logger.info(f"Writing {fname} ({len(df)} records)")
        df_clean = df.replace(r'\r?\n', ' ', regex=True)
        df_clean.to_csv(target, index=False)

    logger.success(f"Export complete. Files written to {outpath}")
