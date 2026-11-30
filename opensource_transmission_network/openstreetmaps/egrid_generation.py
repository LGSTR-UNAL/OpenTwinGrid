import ast
from pathlib import Path

import typer
from tqdm import tqdm
import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union

from opensource_transmission_network.config import EXTERNAL_DATA_DIR, PROCESSED_DATA_DIR

def parse_egrid(
    egrid_path: Path = EXTERNAL_DATA_DIR / "egrid2022.xlsx"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Load eGRID plant and generator tables.
    """
    df_plants = pd.read_excel(
        egrid_path,
        sheet_name="PLNT22",
        skiprows=1,
        keep_default_na=False
    )
    df_gens = pd.read_excel(
        egrid_path,
        sheet_name="GEN22",
        skiprows=1,
        keep_default_na=False
    )
    return df_plants, df_gens

def generator_data(
    gdf_nodes: gpd.GeoDataFrame,
    gdf_ba: gpd.GeoDataFrame,
    df_plants: pd.DataFrame,
    df_gens: pd.DataFrame,
    bacode_list: list = None
) -> gpd.GeoDataFrame:
    """
    Assign each eGRID generator to the nearest grid node within a BA region.
    """

    projected_crs = "ESRI:102003"

    # 1. Verify matching CRS to prevent reprojection errors
    if gdf_nodes.crs != gdf_ba.crs:
        raise ValueError("CRS of nodes and BA geometries must match")

    # 2. Optional BA filter on plant table
    if bacode_list:
        df_plants = df_plants[df_plants['BACODE'].isin(bacode_list)]

    # 3. Ensure required coordinates exist and drop invalid rows
    for col in ('LAT', 'LON'):
        if col not in df_plants.columns:
            raise KeyError(f"Missing column '{col}' in plant data")
    df_plants = df_plants.dropna(subset=['LAT', 'LON'])

    # 4. Create unified BA polygon for spatial clipping
    ba_union = unary_union(gdf_ba.geometry)

    # 5. Convert plants to GeoDataFrame
    gdf_plants = gpd.GeoDataFrame(
        df_plants,
        geometry=gpd.points_from_xy(df_plants.LON, df_plants.LAT),
        crs="EPSG:4326"
    )

    # 6. Filter plants to those inside the BA region
    #    Leverages spatial index for speed if available
    gdf_plants = gdf_plants[gdf_plants.within(ba_union)]

    # 7. Merge plant and generator tables on ORISPL code
    if 'ORISPL' not in df_gens.columns:
        raise KeyError("GEN22 missing 'ORISPL' column for merge")

    gdf_gens = gdf_plants.merge(
        df_gens,
        on='ORISPL',
        how='inner',
        suffixes=('_PLANT', '_GEN')
    )
    gdf_gens = gpd.GeoDataFrame(gdf_gens, geometry="geometry", crs=gdf_plants.crs)

    # 8. Direct match via EIA reference
    df_match = gdf_nodes.rename(columns={"ref:US:EIA": "ORISPL"})[["ORISPL", "geometry"]]

    # drop missing or empty PLANT_IDs
    df_match = df_match.dropna(subset=['ORISPL'])
    df_match = df_match[df_match['ORISPL'].astype(str).str.strip() != '']
    df_match = df_match.loc[~df_match.index.duplicated(keep='first')]

    # 1. Split the ORISPL string into lists
    df_match['ORISPL_list'] = df_match['ORISPL'].str.split(';')
    # 2. Explode the lists so that each element gets its own row
    df_match = df_match.explode('ORISPL_list')
    # 3. Convert the exploded values to int and rename
    df_match['ORISPL'] = df_match['ORISPL_list'].astype(int)
    df_match = df_match.drop(columns='ORISPL_list')

    # ensure ORISPL is integer
    df_match['NODE_ID'] = df_match.index
    df_match['DISTANCE_TO_SUBSTATION'] = 0.0

    gdf_assigned = gdf_gens.merge(
            df_match[['NODE_ID','ORISPL','DISTANCE_TO_SUBSTATION']],
            on='ORISPL',
            how='left'
        )
    # compute distance only for unmatched
    unmatched = gdf_assigned['NODE_ID'].isna()

    # 8. Spatial nearest assignment for any generators not matched by Ref:EIA
    if unmatched.any():
        df_unmatched = gdf_nodes[['geometry_centroid']].copy()
        df_unmatched.rename(columns={'geometry_centroid': 'geometry'}, inplace=True)
        df_unmatched = df_unmatched.loc[~df_unmatched.index.duplicated(keep='first')]
        df_unmatched['NODE_ID'] = df_unmatched.index
        nearest = gpd.sjoin_nearest(
            gdf_assigned[unmatched].to_crs(projected_crs),
            df_unmatched.to_crs(projected_crs),
            how='left',
            distance_col='DISTANCE_TO_SUBSTATION'
        )
        # combine back
        gdf_assigned.loc[unmatched, 'NODE_ID']   = nearest['NODE_ID_right'].values
        gdf_assigned.loc[unmatched, 'DISTANCE_TO_SUBSTATION']  = nearest['DISTANCE_TO_SUBSTATION'].values

    # 9. We consider very large hydro as pumped-hydro
    gdf_assigned.loc[gdf_assigned.PSFLAG == "Yes", "PLFUELCT"] = "PUMPHYDRO"

    # 10. Drop rows that have 0 NAMEPCAP_GEN
    gdf_assigned = gdf_assigned[gdf_assigned.NAMEPCAP_GEN > 0]

    return gdf_assigned
