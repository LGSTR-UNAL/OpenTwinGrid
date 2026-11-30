import json
import networkx as nx
import geopandas as gpd
import numpy as np
import pandas as pd
import re
import os

import requests
from shapely import points

from opensource_transmission_network.config import EXTERNAL_DATA_DIR, INTERIM_DATA_DIR, logger, Path, tqdm
from opensource_transmission_network.nodal_load_profiles import _find_relative_factors_per_ba

URL_DEMAND_EIA_API = "https://api.eia.gov/v2/electricity/rto/region-data/data/"

EIA_HEADERS = {
    "frequency": "hourly",
    "data": ["value"],
    "facets": {
        "respondent": [
            "CPLE",
            "CPLW",
            "DUK"
        ],
        "type": [
            "D"
        ]
    },
    "start": None,
    "end": None,
    "sort": [
        {
            "column": "period",
            "direction": "desc"
        }
    ],
    "offset": 0,
    "length": 5000
}

def assign_pumas_to_ba_regions(gdf_ba: gpd.GeoDataFrame, gdf_pumas: gpd.GeoDataFrame):
    gdf_ba = gdf_ba.copy()
    gdf_pumas = gdf_pumas.copy()
    gdf_ba.geometry = gdf_ba.buffer(0)
    gdf_pumas.geometry = gdf_pumas.buffer(0)

    gdf_ba["PUMA"] = gdf_ba.apply(lambda row: gdf_pumas[gdf_pumas.intersects(row.geometry)].PUMA_ID.tolist(), axis=1)

    dict_name_ba = {
        'DUKE ENERGY PROGRESS EAST': 'CPLE',
        'DUKE ENERGY PROGRESS WEST': 'CPLW',
        'DUKE ENERGY CAROLINAS': 'DUK', 
        'PJM INTERCONNECTION, LLC': 'PJM',
    }

    gdf_ba['BACODE'] = gdf_ba.NAME.map(dict_name_ba)

    return gdf_ba

def population_based_load_disaggregation(
    gdf_ba: gpd.GeoDataFrame,
    gdf_pumas: gpd.GeoDataFrame,
    df_demand_agg: pd.DataFrame,
    # gdf_lines: gpd.GeoDataFrame,
    # population_df: pd.DataFrame,
    # population_col: str = "population",
    # load_col: str = "load",
    # voltage_col: str = "VOLTAGE",
    # rename_map: dict = None
) -> gpd.GeoDataFrame:
    """
    Disaggregate load based on population data.

    """

    df_rel_factors = _find_relative_factors_per_ba(gdf_ba, gdf_pumas, colname='PUMA_ID')

    # get total aggregate demand for the same time period
    df_total = df_demand_agg.copy()
    df_total.index.rename('timestamp', inplace=True)
    df_total = df_total.fillna(0.0)

    # prepare a dummy dataframe for 2022
    df_demand = pd.DataFrame(
        index=df_total.index,
        columns=df_rel_factors.columns,
    )

    # read the cencus data
    df_census = pd.read_csv( EXTERNAL_DATA_DIR / 'census' / 'usa_pd_2020_1km_ASCII_XYZ.csv')

    un = gdf_pumas.union_all()
    x_min, y_min, x_max, y_max = un.bounds

    # make df_census a GeoDataFrame using X as latitude and Y as longitude
    gdf_census = gpd.GeoDataFrame(
        df_census,
        geometry=gpd.points_from_xy(df_census.X, df_census.Y),
        crs="EPSG:4326"
    ).cx[x_min:x_max, y_min:y_max]

    convex_hull = un.convex_hull  # Get the convex hull of the union
    points_within_hull = gdf_census[gdf_census.geometry.within(convex_hull)]

    # Ensure geometries are valid
    gdf_pumas['geometry'] = gdf_pumas.geometry.buffer(0)

    # Spatial join: add PUMA index to each point that falls within a PUMA
    joined = gpd.sjoin(
        points_within_hull,
        gdf_pumas[["geometry"]].to_crs(points_within_hull.crs),
        how="inner",
        predicate="intersects",
    )

    # Aggregate population by PUMA index
    population_by_puma = joined.groupby('index_right')['Z'].sum()

    # Assign the population values back to gdf_pumas
    gdf_pumas['population'] = gdf_pumas.index.map(population_by_puma).fillna(0)

    # Normalize the population to be relative
    gdf_pumas['population'] = gdf_pumas['population'] / gdf_pumas['population'].sum()

    # return gdf_pumas, df_rel_factors, df_demand

    # gdf_pumas = gdf_pumas.copy()
    # for idx, row in tqdm(gdf_pumas.iterrows()):
    #     puma_geom = row.geometry.buffer(0)
    #     # find the points_within_hull that are within the puma_geom
    #     puma_points = points_within_hull[points_within_hull.intersects(puma_geom)]
    #     # get the total population within the puma_geom
    #     total_population = puma_points['Z'].sum()
    #     # assign the total population to the PUMA
    #     gdf_pumas.at[idx, 'population'] = total_population

    # # make the population relative to the total population
    # gdf_pumas['population'] = gdf_pumas['population'] / gdf_pumas['population'].sum()

    # assign the demand to each PUMA
    pop_weights = gdf_pumas.rename(columns={'PUMA_ID': 'PUMA'}).set_index('PUMA')['population']
    df_nodal_simple = None
    for idx, row in df_rel_factors.iterrows():
        _relfac = df_rel_factors.loc[idx].astype(float) * pop_weights
        _relfac = _relfac / _relfac.sum()
        _df = pd.DataFrame({col: df_total[idx] for col in df_demand.columns}).mul( _relfac, axis = 1 ).round(2)
        if df_nodal_simple is None:
            df_nodal_simple = _df
        else:
            df_nodal_simple = df_nodal_simple.add(_df)

    return df_nodal_simple


def eia_data_load(
    start: str = "2021-12-20T00",
    end: str = "2023-01-10T00",
    bacode: list = ["DUK", "CPLW", "CPLE"],
):
    
    params = {
        "api_key": os.getenv("API_KEY"),
    }

    # Pagination settings
    length = 5000  # Number of records per request
    offset = 0     # Start from the first record
    all_data = []  # List to store all results

    with tqdm(desc="Fetching EIA data") as pbar:
        while True:
            # Update X-Params with current offset and length
            header = EIA_HEADERS.copy()
            header["offset"] = offset
            header["length"] = length
            header["start"] = start
            header["end"] = end
            header['facets']['respondent'] = bacode

            # Make the request
            response = requests.get(URL_DEMAND_EIA_API, params=params, headers={"X-Params": json.dumps(header)})

            if response.status_code != 200:
                print(f"Error: {response.status_code} - {response.text}")
                break

            # Parse the response JSON
            data = response.json()
            
            # Check if data exists
            if "response" not in data or "data" not in data["response"] or not data["response"]["data"]:
                print("No more data to fetch.")
                break

            # Append data to all_data
            all_data.extend(data["response"]["data"])
            
            # Update progress bar
            pbar.update(len(data["response"]["data"]))

            # Update offset for next page
            offset += length

    df = pd.DataFrame(all_data)

    df.drop(columns=["respondent-name", "type", "type-name", "value-units"], inplace=True)
    df.rename(columns={"respondent": "BA", "value": "DEMAND", "period": "DS"}, inplace=True)

    df['DS'] = pd.to_datetime(df['DS'])
    df.set_index('DS', inplace=True)
    df = df.sort_index()
    df = df.fillna(0.0)
    df.DEMAND = df.DEMAND.astype(float)
    df = df.pivot(columns='BA', values='DEMAND')

    return df
