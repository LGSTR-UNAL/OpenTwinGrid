from pathlib import Path
import re

import typer
from loguru import logger
from tqdm.notebook import tqdm

from opensource_transmission_network.config import INTERIM_DATA_DIR, PROCESSED_DATA_DIR, EXTERNAL_DATA_DIR

import io
import pandas as pd
import geopandas as gpd

import boto3
from botocore import UNSIGNED
from botocore.client import Config

import pygris

BUCKET_NAME = "oedi-data-lake"
PREFIX = Path( "nrel-pds-building-stock/end-use-load-profiles-for-us-building-stock" )

def find_unique_states(
    gdf_ba: gpd.GeoDataFrame,
    states_path: Path = EXTERNAL_DATA_DIR / "cb_2018_us_state_500k.shp",
):

    us_states_file = states_path

    logger.info(f"""Loading the US states data from 
  - {us_states_file}""")
    
    gdf_us_states = gpd.read_file(us_states_file).to_crs("EPSG:4326")

    # intersect the BA data with the US states data and find the unique states
    gdf_ba_states = gdf_us_states[
        gdf_us_states.intersects( gdf_ba.union_all() )
    ].reset_index(drop=True)

    return gdf_ba_states.STUSPS.to_list()


# --- Custom per-BUS_ID weighting logic ---
def _compute_bus_weight(group: pd.DataFrame) -> float:
    # Example logic: weight by sum of LOAD_PERCENT
    if ( group["power"] == 'plant' ).any():
        # small weight in this case
        return 0.1 / len(group)
    elif  group.power.isin( ['pole', 'tower'] ).all():
        return 0.001 / len(group)
    elif  ( group.substation.isin( ['distribution', 'switching', 'industrial', 'compensation'] ) ).any():
        return 1.0 / len(group)
    else:
        return 0.5 / len(group)


def assign_pumas_to_buses(
    gdf_buses: gpd.GeoDataFrame, gdf_pumas: gpd.GeoDataFrame, gdf_ba: gpd.GeoDataFrame
):
    logger.info("Assigning PUMAs to the substations...")

    # Save original CRS and convert to projected CRS for spatial operations
    crs = "ESRI:102003"
    crs_prior = gdf_buses.crs

    # Save original shape and compute centroids
    gdf_buses = gdf_buses.copy()
    gdf_buses["geometry_original_shape"] = gdf_buses.geometry
    gdf_buses["geometry"] = gdf_buses.geometry.centroid

    # Identify boundary buses: those not spatially within the balancing authority area
    gdf_buses_proj = gdf_buses.to_crs(crs)
    gdf_ba_proj = gdf_ba.to_crs(crs)
    within_mask = gdf_buses_proj.geometry.within(gdf_ba_proj.unary_union)

    # Split into internal and boundary buses
    gdf_buses_internal = gdf_buses_proj[within_mask].copy()
    gdf_buses_boundary = gdf_buses_proj[~within_mask].copy()

    # Assign nearest PUMA_ID to internal buses
    gdf_buses_internal = gpd.sjoin_nearest(
        gdf_buses_internal,
        gdf_pumas[["geometry", "GEOID10"]].to_crs(crs),
        how="left",
    )
    gdf_buses_internal.rename(columns={"GEOID10": "PUMA_ID"}, inplace=True)
    gdf_buses_internal.drop(columns=["index_right"], inplace=True)

    # Rename PUMA_ID by adding G as a prefix and 0 after the first two digits
    gdf_buses_internal["PUMA_ID"] = gdf_buses_internal["PUMA_ID"].apply(
        lambda x: re.sub(r"^(\d{2})(\d{5})$", r"G\g<1>0\g<2>", x)
    )

    # Assign boundary label to external buses
    gdf_buses_boundary["PUMA_ID"] = "BOUNDARY"
    gdf_buses_boundary["LOAD_PERCENT"] = 0.00

    # Re-project both back to original CRS
    gdf_buses_internal = gdf_buses_internal.to_crs(crs_prior)
    gdf_buses_boundary = gdf_buses_boundary.to_crs(crs_prior)

    # Assign LOAD_PERCENT to internal buses such that sum within each PUMA is 1.0
    gdf_buses_internal['BUS_ID'] = gdf_buses_internal.index
    gdf_buses_internal['WEIGHT'] = gdf_buses_internal.groupby("BUS_ID").apply(_compute_bus_weight)
    gdf_buses_internal["LOAD_PERCENT"] = gdf_buses_internal.groupby("PUMA_ID")['WEIGHT'].transform(
        lambda x: x / x.sum()
    )
    gdf_buses_internal.drop(columns=['BUS_ID'], inplace=True)

    # Combine back
    gdf_buses_final = pd.concat([gdf_buses_internal, gdf_buses_boundary], ignore_index=False)

    # Rename geometry to geometry_centroid, restore original shape as geometry
    gdf_buses_final.rename(columns={"geometry": "geometry_centroid"}, inplace=True)
    gdf_buses_final.rename(columns={"geometry_original_shape": "geometry"}, inplace=True)
    gdf_buses_final.set_geometry("geometry", inplace=True)

    logger.success("PUMAs are now assigned to the substations")
    return gdf_buses_final

def parse_pumas(
    year: int = 2021,
    region: str = "3_south",
    states: list[str] = ["NC", "SC"],
    gdf_ba: gpd.GeoDataFrame = None,
    threshold_overlap: float = 0.02,
):

    if gdf_ba is not None:
        states = find_unique_states(gdf_ba)

    pumas = []
    for state in states:
        pumas_state = pygris.pumas(state, year=2020)
        pumas.append(pumas_state)

    pumas = pd.concat(pumas, ignore_index=True)
    # convert to GeoDataFrame
    df = gpd.GeoDataFrame(pumas)

    # ----- OLD WAY -----
    # s3_client = boto3.client("s3", config=Config(signature_version=UNSIGNED))

    # prefix_res = PREFIX / f"{year}" / "resstock_amy2018_release_1" / "geographic_information" / f"map_of_pumas_in_census_region_{region}.geojson"
    # prefix_res = str(prefix_res)
    # paginator = s3_client.get_paginator("list_objects_v2")
    # pages = paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefix_res)

    
    # for page in pages:
    #     assert( len(page.get("Contents", [])) == 1 )    
    #     for obj in page.get("Contents", []):
    #         key = obj["Key"]
    #         # s3_client.download_file(BUCKET_NAME, key, local_path)
    #         response = s3_client.get_object(Bucket=BUCKET_NAME, Key=key)

    #         body = response["Body"]
    #         # Read into memory
    #         csv_data = body.read()

    #         # Convert bytes into a file-like object
    #         csv_buffer = io.BytesIO(csv_data)

    #         # Now parse with pandas
    #         df = gpd.read_file(csv_buffer)

    #         break
    #     break

    # # keep only states in the list from column State
    # df = df[df['state_abbr'].isin(states)].reset_index(drop=True).to_crs("EPSG:4326")
    # df.geometry = df.make_valid()
    # ----- ------- -----

    if gdf_ba is not None:
        # intersect to only keep PUMAs from df that intersect with the BA
        # df = df[
        #     df.intersects( gdf_ba.union_all() )
        # ].reset_index(drop=True)

        # also drop areas with very small intersection
        union_geom = gdf_ba.union_all()
        df["area"] = df.geometry.area
        df["int_area"] = df.intersection(union_geom).area
        df["overlap"] = df["int_area"] / df["area"]

        df = df[ df["overlap"] >= threshold_overlap ].reset_index(drop=True)


    return df
