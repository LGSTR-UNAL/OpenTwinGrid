from pathlib import Path
import re

import typer
from loguru import logger
from tqdm.notebook import tqdm

from opensource_transmission_network.config import INTERIM_DATA_DIR, PROCESSED_DATA_DIR, EXTERNAL_DATA_DIR

import requests
import io
import pandas as pd
import geopandas as gpd
import json
import os

import boto3
from botocore import UNSIGNED
from botocore.client import Config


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


def parse_nrel_load_profile_from_s3(local_path, state, type):
   
    # Now parse with pandas
    df = pd.read_csv(local_path, parse_dates=['timestamp'])

    # rename a column
    if 'in.geometry_building_type_recs' in df.columns:
        df.rename(columns={'in.geometry_building_type_recs': 'geometry_building'}, inplace=True)
        scale = 1
    elif 'in.building_type' in df.columns:
        df.rename(columns={'in.building_type': 'geometry_building'}, inplace=True)
        df.rename(columns={'puma': 'in.puma'}, inplace=True)
        scale = 1e3
    else:
        raise ValueError("No column found for building type")

    # keep only the columns that start with out.electricity and end with .energy_consumption
    # also keep timestamp, in.county, in.geometry_building
    df = df.filter(regex=r'^(timestamp|in.puma|geometry_building|out.electricity.total.energy_consumption)$').copy()
    
    # sum together all the columns that end with .energy_consumption
    df.rename(columns={'out.electricity.total.energy_consumption': 'total_energy_consumption'}, inplace=True)

    df.rename(columns={'in.puma': 'puma'}, inplace=True)

    # make timestamp the index
    df = df.set_index('timestamp')

    resampled = df[ ['total_energy_consumption'] ].resample('h').sum()
    unchanged = df[ ['puma', 'geometry_building'] ].resample('h').first()

    df = unchanged.join(resampled)

    # keep only dates where the year is 2018
    df = df[df.index.year == 2018]

    # add the state also
    df['state'] = state
    df['type'] = type

    # pivot the table
    df = df.pivot( columns = ['state', 'puma', 'type', 'geometry_building'], values = 'total_energy_consumption' )

    # scale down the values
    df = df / scale

    return df


BUCKET_NAME = "oedi-data-lake"
PREFIX = Path( "nrel-pds-building-stock/end-use-load-profiles-for-us-building-stock" )


def parse_pumas(
    basepath: Path = PROCESSED_DATA_DIR,
    year: int = 2021,
    region: str = "3_south",
    states: list[str] = ["NC", "SC"],
    gdf_ba: gpd.GeoDataFrame = None,
    threshold_overlap: float = 0.02,
    force: bool = False,
):
    filename: Path = basepath / "pumas.tar.gz"

    if filename.exists() and not force:
        logger.success(f"File already exists at {filename}; loading")
        df = pd.read_pickle( filename )
        return df
        
    if gdf_ba is not None:
        states = find_unique_states(gdf_ba)


    s3_client = boto3.client("s3", config=Config(signature_version=UNSIGNED))

    prefix_res = PREFIX / f"{year}" / "resstock_amy2018_release_1" / "geographic_information" / f"map_of_pumas_in_census_region_{region}.geojson"
    prefix_res = str(prefix_res)
    paginator = s3_client.get_paginator("list_objects_v2")
    pages = paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefix_res)

    
    for page in pages:
        assert( len(page.get("Contents", [])) == 1 )    
        for obj in page.get("Contents", []):
            key = obj["Key"]
            # s3_client.download_file(BUCKET_NAME, key, local_path)
            response = s3_client.get_object(Bucket=BUCKET_NAME, Key=key)

            body = response["Body"]
            # Read into memory
            csv_data = body.read()

            # Convert bytes into a file-like object
            csv_buffer = io.BytesIO(csv_data)

            # Now parse with pandas
            df = gpd.read_file(csv_buffer)

            break
        break

    # keep only states in the list from column State
    df = df[df['state_abbr'].isin(states)].reset_index(drop=True).to_crs("EPSG:4326")
    df.geometry = df.make_valid()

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

    # save the file
    df.to_pickle(filename)
    logger.success(f"Saved file to {filename}")

    return df
            

app = typer.Typer()

@app.command()
def loadresprofiles(
    interim_files_path: Path = INTERIM_DATA_DIR / "NREL-PDS-LOAD-PROFILES",
    filename: Path = INTERIM_DATA_DIR / "NREL-PDS-LOAD-PROFILES" / "rescom-profiles.tar.gz", # local folder name
    year: int = 2021,
    states: list[str] = None,
    gdf_puma: gpd.GeoDataFrame = None,
    force: bool = False,
):
    
    if filename.exists() and not force:
        logger.success(f"File already exists at {filename}; loading")
        df = pd.read_pickle( filename )
        return df
    
    s3_client = boto3.client("s3", config=Config(signature_version=UNSIGNED))

    df_all = None
    
    for type in ["comstock", "resstock"]:

        prefix_res = PREFIX / f"{year}" / f"{type}_amy2018_release_1" / "timeseries_aggregates" / "by_puma"
        
        if gdf_puma is not None:
            states = gdf_puma.state_abbr.unique().tolist()

        for state in states:
            prefix_res_state = prefix_res / f"state={state}"
            prefix_res_state = str(prefix_res_state)

            logger.info(f"Downloading files with prefix {prefix_res_state}")

            paginator = s3_client.get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefix_res_state)

            for page in pages:

                pbar_inner = tqdm(total=len(page.get("Contents", [])), desc="Object processing", leave=False)
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    # Remove the prefix from the key to create a relative path
                    relative_path = key[len(prefix_res_state)+1:]
                    local_path = interim_files_path / state / relative_path

                    # extract the first 9 characters of the relative path
                    puma = relative_path[:9]

                    # check if the PUMA is in the gdf_puma.GISJOIN (make sure to convert the column to lowercase)
                    if gdf_puma is not None:
                        if puma.lower() not in gdf_puma.GISJOIN.str.lower().to_list():
                            pbar_inner.update(1)
                            continue

                    pbar_inner.set_description(f"Processing {relative_path}")

                    os.makedirs(local_path.parent, exist_ok=True)

                    if not local_path.exists():
                        s3_client.download_file(BUCKET_NAME, key, local_path)
                    
                    # parse the response into the final dataframe format
                    df = parse_nrel_load_profile_from_s3(local_path, state, type)

                    if df_all is None:
                        df_all = df
                    else:
                        df_all = df_all.join(df)

                    pbar_inner.update(1)
    
    df_all.to_pickle(filename)
    logger.success(f"Saved file to {filename}")

    return df_all


if __name__ == "__main__":
    app()
