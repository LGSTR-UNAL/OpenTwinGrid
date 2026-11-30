from pathlib import Path

import typer
from loguru import logger
from tqdm import tqdm

from opensource_transmission_network.config import EXTERNAL_DATA_DIR, PROCESSED_DATA_DIR

import geopandas as gpd
import pandas as pd
import numpy as np
from typeguard import typechecked

def _find_relative_factors_per_ba(
    gdf_ba: gpd.GeoDataFrame,
    gdf_pumas: gpd.GeoDataFrame,
    colname: str = "GISJOIN",
):
    
    gdf_pumas = gdf_pumas.set_index(colname)
    gdf_pumas.index.rename("PUMA", inplace=True)

    # Initialize an empty DataFrame with columns equal to the row-indices of gdf_pumas and rows for each BA
    df_relative_factors = pd.DataFrame(index=gdf_ba["BACODE"], columns=gdf_pumas.index)

    # Loop through the rows of gdf_ba and calculate intersection areas
    for idx, row in gdf_ba.iterrows():
        ba_geom = row.geometry.buffer(0)
        intersection_area = gdf_pumas.geometry.intersection(ba_geom).area
        df_relative_factors.loc[row["BACODE"]] = intersection_area

    # Make sure the DataFrame is column-stochastic
    df_relative_factors = df_relative_factors.div(df_relative_factors.sum(axis=0), axis=1)

    return df_relative_factors

def _prepare_df_nrel_ba(df_nrel: pd.DataFrame, df_rel_factors_ba: pd.Series):

    df_nrel_ba = df_nrel.copy()
    
    # group multi-index column levels 1 and 2 and aggregate by sum
    df_nrel_ba = df_nrel_ba.groupby(level=[1, 2], axis=1).sum()

    # get unique PUMA codes
    puma_codes = df_nrel_ba.columns.levels[0]

    for puma in puma_codes:
        # Create (puma, "indstoc") column with value 1.0
        df_nrel_ba[(puma, "indstock")] = 1.0

    # (Optional) Sort columns by the MultiIndex for a cleaner layout
    df_nrel_ba = df_nrel_ba.sort_index(axis=1, level=[0,1])

    # Scale the PUMAs by the relative factors
    df_nrel_ba = df_nrel_ba.mul(df_rel_factors_ba, level=0)
    
    return df_nrel_ba


@typechecked
def _build_nodal_load_profiles_per_ba(
    df_rel_factors_ba: pd.Series, df_nrel: pd.DataFrame, df_demand_agg: pd.Series,
    fac_res = 0.28, fac_com = 0.30, fac_ind = 0.42
):

    # prepare df_nrel_ba dataframe
    df_nrel_ba = _prepare_df_nrel_ba(df_nrel, df_rel_factors_ba)

    # get total demands for the whole timeperiod
    df_demand_total = df_demand_agg.sum()

    # build Series with the factors
    type_factors = pd.Series({
        'comstock': fac_com * df_demand_total / df_nrel_ba.loc[:, (slice(None), 'comstock')].sum().sum(),
        'indstock': fac_ind * df_demand_total / df_nrel_ba.loc[:, (slice(None), 'indstock')].sum().sum(),
        'resstock': fac_res * df_demand_total / df_nrel_ba.loc[:, (slice(None), 'resstock')].sum().sum(),
    })

    # scale to match factors
    df_nrel_ba = df_nrel_ba.mul(type_factors, level=1)

    # make sure hourly timeseries also agrees
    hourly_ratios = df_demand_agg.div(df_nrel_ba.sum(axis=1))
    df_nrel_ba = df_nrel_ba.mul(hourly_ratios, axis=0)

    # add one more column level with the BA name
    old_cols = df_nrel_ba.columns  # This is a MultiIndex
    new_tuples = [(df_rel_factors_ba.name,) + col for col in old_cols]
    new_index = pd.MultiIndex.from_tuples(new_tuples, names=["bacode"] + list(old_cols.names))

    new_index = new_index.reorder_levels(["puma", "type", "bacode"])

    df_nrel_ba.columns = new_index

    return df_nrel_ba



@typechecked
def build_nodal_load_profiles(
    gdf_ba: gpd.GeoDataFrame,
    gdf_pumas: gpd.GeoDataFrame,
    df_nrel: pd.DataFrame,
    df_demand_agg: pd.DataFrame,
    basepath: Path,
):

    # find the list of PUMAs that intersect each BA row
    dict_name_ba = {
        "DUKE ENERGY PROGRESS EAST": "CPLE",
        "DUKE ENERGY PROGRESS WEST": "CPLW",
        "DUKE ENERGY CAROLINAS": "DUK",
    }

    gdf_ba["BACODE"] = gdf_ba.NAME.map(dict_name_ba)

    # get table of relative factors for each BA/PUMA
    df_rel_factors = _find_relative_factors_per_ba(gdf_ba, gdf_pumas)

    # get total aggregate demand for the same time period
    df_total = df_demand_agg.set_index('DS')
    df_total.index.rename('timestamp', inplace=True)
    df_total = df_total.loc[df_nrel.index]

    # loop through the rows of gdf_ba and run separate function for each BA
    df_nrel_ba = None
    for idx, row in df_rel_factors.iterrows():
        logger.info(f"Building nodal load profiles for {row.name}")
        # pick the correct row from df_rel_factors
        _df = _build_nodal_load_profiles_per_ba(row, df_nrel, df_total[row.name])
        if df_nrel_ba is None:
            df_nrel_ba = _df
        else:
            df_nrel_ba = pd.concat([df_nrel_ba, _df], axis=1)

    # (Optional) Sort columns by the MultiIndex for a cleaner layout
    df_nrel_ba = df_nrel_ba.sort_index(axis=1, level=[0,1,2])

    df_nrel_ba.to_pickle( basepath / "nodal_load_profiles_per_ba.tar.gz" )
    df_nrel_ba_agg = df_nrel_ba.groupby(level=[0], axis=1).sum()

    # round all to 2 decimal places
    df_nrel_ba_agg = df_nrel_ba_agg.round(2)

    df_nrel_ba_agg.to_csv( basepath / "nodal_load_profiles.csv" )

    return df_nrel_ba, df_total
