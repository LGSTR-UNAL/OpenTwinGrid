import ast
from pathlib import Path

import typer
from loguru import logger
from tqdm import tqdm

from opensource_transmission_network.config import EXTERNAL_DATA_DIR, PROCESSED_DATA_DIR
from opensource_transmission_network.filter_network import filter_lines_and_buses, manual_overrides
from opensource_transmission_network.api_interface.nrel_end_use_load_profiles import parse_pumas

from shapely.geometry import Point, LineString
import geopandas as gpd
import pandas as pd
import numpy as np
import requests
import zipfile
from scipy.spatial import cKDTree
import networkx as nx
import os

app = typer.Typer()

def parse_control_areas(
    control_areas_path: Path = EXTERNAL_DATA_DIR / "Control__Areas.geojson",
    ba: str = "Duke Energy"
):
    if not control_areas_path.exists():
        logger.error(f"Control areas file not found: {control_areas_path}")
        logger.error("Please, manually download the GeoJSON file from the following URL:")
        logger.error("  https://hifld-geoplatform.hub.arcgis.com/datasets/geoplatform::control-areas/about")
        logger.error("and add it to the 'data/external' directory.")
        
        raise FileNotFoundError(f"Control areas file not found: {control_areas_path}")
    
    logger.info(f"Loading the control areas data from file: {control_areas_path}")
    gdf = gpd.read_file(control_areas_path)

    if ba == "Duke Energy":
        gdf = gdf[ gdf.NAME.str.contains('DUKE ENERGY') & ~(gdf.NAME.str.contains('FLORIDA')) ]
    elif ba == "PJM":
        gdf = gdf[ gdf.NAME.str.contains('PJM') ]
    elif ba == "CAISO":
        gdf = gdf[ gdf.NAME.str.contains('CALIFORNIA INDEPENDENT SYSTEM OPERATOR') ]
    else: 
        raise ValueError(f"Unknown BA: {ba}")

    logger.success(f"Control areas data loaded with {len(gdf)} areas")

    return gdf


def load_raw_transmission_network(
    net_path: Path = EXTERNAL_DATA_DIR / "Electric__Power_Transmission_Lines.geojson",
    states_path: Path = EXTERNAL_DATA_DIR / "cb_2018_us_state_500k.shp",
    states: list[str] = ["NC", "SC"],
    gdf_ba: gpd.GeoDataFrame = None,
):
    # Load GeoJSON file
    transmission_network_file = net_path
    us_states_file = states_path

    logger.info(f"""Loading the transmission network data from
  - Transmission network: {transmission_network_file}""")

    gdf_transmission_network = gpd.read_file(transmission_network_file)

    if gdf_ba is None:

        logger.info(f"""Loading the US states data from 
  - {us_states_file}""")

        gdf_us_states = gpd.read_file(us_states_file)

        # only keep rows for 'NC' and 'SC' states
        # TODO - we can update this to use the Duke Energy territories explicitly
        # from another source
        gdf_carolinas = gdf_us_states[gdf_us_states["STUSPS"].isin(states)].reset_index(drop=True)

        gdf_net_de = gdf_transmission_network[
            gdf_transmission_network.intersects(gdf_carolinas.union_all())
        ].reset_index(drop=True)
    elif states is None:
        
        logger.info("Filtering the transmission network data based on the provided BA data")

        gdf_net_de = gdf_transmission_network[
            gdf_transmission_network.intersects(gdf_ba.union_all())
        ]

    else:
        raise ValueError("Either states or gdf_ba must be provided")


    gdf_net_de.loc[gdf_net_de["VOLT_CLASS"] == "UNDER 100", "VOLTAGE"] = 99

    # change all VOLTAGE values of 232 to 230
    gdf_net_de.loc[gdf_net_de["VOLTAGE"] == 232, "VOLTAGE"] = 230

    # prepare data for visualization and cleanup
    gdf_net_de["VOLTAGE_CAT"] = gdf_net_de["VOLTAGE"].astype("category")
    # rename value "-9999" to "UNAVAILABLE"
    gdf_net_de["VOLTAGE_CAT"] = gdf_net_de["VOLTAGE_CAT"].cat.rename_categories(
        {-999999.0: "UNAVAILABLE"}
    )
    # add category "<100"
    gdf_net_de["VOLTAGE_CAT"] = gdf_net_de["VOLTAGE_CAT"].cat.add_categories("<100")
    # create a column for controlling the visualized line width
    gdf_net_de["LINEWIDTH_VIS"] = np.log(np.clip(gdf_net_de["VOLTAGE"] / 10, 5, None))

    # find the coordinates of the first (SUB_1) and last (SUB_2) points of each line
    gdf_net_de["SUB_2_LATLNG"] = gdf_net_de["geometry"].apply(
        lambda geom: geom.geoms[0].coords[-1]
    )
    gdf_net_de["SUB_1_LATLNG"] = gdf_net_de["geometry"].apply(lambda geom: geom.geoms[0].coords[0])

    # for rows that SUB_2 is NOT AVAILABLE, replace it with "UNAVAIL (SUB_2_LATLNG)"
    # SUB_1 does not have any "NOT AVAILABLE" values
    idx = gdf_net_de["SUB_2"] == "NOT AVAILABLE"
    gdf_net_de.loc[idx, "SUB_2"] = "UNAVAIL " + gdf_net_de.loc[idx, "OBJECTID"].apply(str)

    compute_line_length_inplace(gdf_net_de)

    gdf_net_de.index.name = 'LINE_ID'

    logger.success(f"Transmission network data loaded with {len(gdf_net_de)} lines")

    return gdf_net_de


def group_points_by_rnn(gdf, radius = 600, csr="ESRI:102003"):
    # Ensure CRS is in a metric projection
    gdf_proj = gdf.to_crs(csr)

    # Extract coordinates from the GeoDataFrame
    coords = np.array(list(zip(gdf_proj.geometry.x, gdf_proj.geometry.y)))

    # Build a KDTree for fast range queries
    tree = cKDTree(coords)

    # Perform range search to find neighbors within the specified radius
    pairs = tree.query_pairs(radius)

    # Build a graph from the pairs
    G = nx.Graph()
    G.add_nodes_from(range(len(gdf_proj)))
    G.add_edges_from(pairs)

    # Find connected components
    components = list(nx.connected_components(G))

    # Assign group IDs to each point
    group_mapping = {}
    for group_id, component in enumerate(components, start=1):
        for idx in component:
            group_mapping[idx] = group_id

    # Add group IDs to the GeoDataFrame
    gdf['group'] = gdf.index.map(group_mapping)

    return gdf


def find_correct_location(group):
    gl = group.sort_index()

    # find the unique values of VOLTAGE
    unique_voltage = gl["VOLTAGE"].unique()

    # drop the "NOT AVAILABLE" values from the unique_voltage, unless it is the only value
    if len(unique_voltage) > 1:
        unique_voltage = unique_voltage[unique_voltage != -999999.0]

    # found which BUS_ID value appears 4 times in the group rows
    vc = gl["LINE_ID"].value_counts()
    self_loops = vc[vc == 4].index

    # drop all rows that are in the self_loops list
    gl = gl[~gl["LINE_ID"].isin(self_loops)]

    # if any row is resolved
    if gl["RESOLVED"].any():
        x = gl["NAME"].unique()
        x = ", ".join(x[x != ""])
        gl["NAME"] = x
        gl["RESOLVED"] = True

        return gl
    
    # if number of rows > 2, continue
    if len(gl) <= 2:
        return gl

    vc = gl['SUB'].value_counts()

    if vc.values[0] == len(gl) // 2:
        gl['RESOLVED'] = True
        gl['NAME'] = vc.index[0]

    # # if gl is empty, return None
    # if gl.empty:
    #     return None
    # stats = pd.Series(
    #     {
    #         "COUNT": gl["group"].count(),
    #         "SUB": gl["SUB"].value_counts().index[0],
    #         "LAT": gl["LAT"].mean(),
    #         "LON": gl["LON"].mean(),
    #         "BUS_ID": list(set(gl["BUS_ID"])),
    #         "voltage": unique_voltage,
    #     }
    # )

    # return stats

    return gl


def update_names_in_substations(gdf_buses: gpd.GeoDataFrame, gdf_lines: gpd.GeoDataFrame):
    gdf_temp = gdf_lines[["SUB_L_NAME", "SUB_R_NAME", "SUB_L_RESOLVED", "SUB_R_RESOLVED"]]

    # convert into long format with columns: LINE_ID | NAME | RESOLVED | ENDPOINT
    # by melting columns SUB_L_NAME SUB_R_NAME and SUB_L_RESOLVED SUB_R_RESOLVED
    # and keeping the L and R as the ENDPOINT column

    # first create a multilevel column index to separate L R in one level and NAME RESOLVED in the other
    gdf_temp.columns = pd.MultiIndex.from_tuples([col.split("_") for col in gdf_temp.columns]).droplevel(0)
    gdf_temp = gdf_temp.stack(level=0, future_stack=True)
    gdf_temp.index.names = ["LINE_ID", "ENDPOINT"]

    gdf_buses_updated = gdf_buses.reset_index().drop(columns=["RESOLVED", "NAME"]).merge(
        gdf_temp, on=["LINE_ID", "ENDPOINT"], how="left"
    )

    return gdf_buses_updated


def update_resolved_inplace(gdf_net: gpd.GeoDataFrame):
    """
    Updates the GeoDataFrame in place by resolving the names of substations.
    This function iterates over the rows of the provided GeoDataFrame and updates
    the names of substations that are not resolved based on the resolved substation names.
    It operates under the assumption that if one of the two substations (left or right) is resolved,
    the other can be inferred.
    Parameters:
    gdf_net (gpd.GeoDataFrame): A GeoDataFrame containing the network data with columns
                                'SUB_L_RESOLVED', 'SUB_R_RESOLVED', 'SUB_L_NAME', 'SUB_R_NAME',
                                'SUB_1', and 'SUB_2'.
    Returns:
    None: The function modifies the GeoDataFrame in place.
    """

    
    # iterate over the rows
    for idx, row in gdf_net.iterrows():
        # if only one of the two substations is resolved operate
        # otherwise continue
        if not row["SUB_L_RESOLVED"] ^ row["SUB_R_RESOLVED"]:
            continue

        # extract the name of SUB_L_NAME or SUB_R_NAME, depending on which one is resolved
        colname = "SUB_L_NAME" if row["SUB_L_RESOLVED"] else "SUB_R_NAME"
        name = row[colname]

        other_colname = "SUB_R_NAME" if row["SUB_L_RESOLVED"] else "SUB_L_NAME"

        # find also the column name that is not resolved
        other_colname_resolved = "SUB_R_RESOLVED" if row["SUB_L_RESOLVED"] else "SUB_L_RESOLVED"

        # find the the name in columns SUB_1 and SUB_2 that does not match the name
        # assign the name to the other column
        if row["SUB_1"] != name:
            gdf_net.at[idx, other_colname] = row["SUB_1"]
        else:
            gdf_net.at[idx, other_colname] = row["SUB_2"]
            
        gdf_net.at[idx, other_colname_resolved] = True


def resolve_within_groups(gdf_buses: gpd.GeoDataFrame, gdf_lines: gpd.GeoDataFrame):

    gdf_buses = gdf_buses.groupby("group")
    gdf_buses = gdf_buses.apply(find_correct_location).reset_index(level=0, drop=True)

    # built also the line and endpoint dataframe with the first pass of elements
    gdf_line_names = gdf_buses.groupby(["LINE_ID", "ENDPOINT"]).agg(
        {"NAME": lambda x: x.value_counts().index[0], "RESOLVED": lambda x: x.value_counts().index[0]}
    )

    # transform into wide format, so that NAME becomes NAME_L and NAME_R by ENDPOINT column
    gdf_line_names_wide = gdf_line_names.unstack(level=1)
    # combine names of the two levels for the columns to get NAME_L NAME_R, etc. with prefix 'BUS_'
    gdf_line_names_wide.columns = [f"SUB_{col[1]}_{col[0]}" for col in gdf_line_names_wide.columns]

    # drop all rows from gdf_net_de where the LINE_ID (index) does not appear in the gdf_line_names_wide
    if "SUB_L_NAME" in gdf_lines.columns:
        gdf_net_de_sub = gdf_lines.drop(
          columns=["SUB_L_NAME", "SUB_R_NAME", "SUB_L_RESOLVED", "SUB_R_RESOLVED"]
        )
        n_res_prev = ( gdf_buses.RESOLVED ).sum()
    else:
        gdf_net_de_sub = gdf_lines[gdf_lines.index.isin(gdf_line_names_wide.index)]
        n_res_prev = 0


    # merge the gdf_line_names and gdf_net_de on LINE_ID and assign ENDPOINT = R to the SUB_R_NAME and ENDPOINT = L to the SUB_L_NAME
    gdf_lines_new = gdf_net_de_sub.merge(gdf_line_names_wide, how="left", on="LINE_ID")

    # return gdf_lines_new, gdf_net_de_sub, gdf_line_names_wide

    update_resolved_inplace(gdf_lines_new)

    gdf_buses = update_names_in_substations(gdf_buses, gdf_lines_new)

    # make column BUS_ID the index
    gdf_buses = gdf_buses.set_index("BUS_ID")

    n_more_res =  ( gdf_buses.RESOLVED ).sum() - n_res_prev

    return gdf_buses, gdf_lines_new, n_more_res


def parse_unique_substations(gdf_net: gpd.GeoDataFrame, radius: float = 600):

    gdf_buses = (
        pd.concat(
            [
                gdf_net[["SUB_1", "SUB_1_LATLNG", "SUB_2_LATLNG", "VOLTAGE"]].rename(
                    columns={"SUB_1": "SUB"}
                ),
                gdf_net[["SUB_2", "SUB_1_LATLNG", "SUB_2_LATLNG", "VOLTAGE"]].rename(
                    columns={"SUB_2": "SUB"}
                ),
            ]
        )
        # .drop_duplicates()
        # .reset_index(drop=True)
    )

    gdf_buses = pd.concat(
        [
            gdf_buses[["SUB", "SUB_1_LATLNG", "VOLTAGE"]].rename(
                columns={"SUB_1_LATLNG": "SUB_LATLNG"}
            ).assign(ENDPOINT='L'),
            gdf_buses[["SUB", "SUB_2_LATLNG", "VOLTAGE"]].rename(
                columns={"SUB_2_LATLNG": "SUB_LATLNG"}
            ).assign(ENDPOINT='R'),
        ]
    )

    # extract LAT and LON
    gdf_buses['LAT'] = gdf_buses['SUB_LATLNG'].apply(lambda x: x[1])
    gdf_buses['LON'] = gdf_buses['SUB_LATLNG'].apply(lambda x: x[0])

    # make gdf a GeoDataFrame with geometry from the SUB_LATLNG column
    gdf_buses["geometry"] = gdf_buses["SUB_LATLNG"].apply(Point)
    gdf_buses = gpd.GeoDataFrame(gdf_buses, geometry="geometry", crs="EPSG:4326")

    gdf_buses.reset_index(inplace=True)

    gdf_buses.index.name = 'BUS_ID'

    # add two columns NAME and RESOLVED, the first empty string, the second False
    gdf_buses['NAME'] = ''
    gdf_buses['RESOLVED'] = False

    # cluster the points into groups, so that all points within a group are within 500 meters of each other
    gdf_buses = group_points_by_rnn(gdf_buses, radius=radius)

    gdf_buses, gdf_lines, n_more_res = resolve_within_groups(gdf_buses, gdf_net)

    return gdf_buses, gdf_lines, n_more_res

def _mfun(x: pd.Series) -> pd.Series:
    # find value-counts
    vc = x.value_counts()
    # assert vc length is 1
    assert len(vc) == 1
    # return the index
    return vc.index[0]

def aggregate_substations(group):
    gl = group.sort_index()

    # find the unique values of VOLTAGE
    unique_voltage = gl["VOLTAGE"].unique()

    # drop the "NOT AVAILABLE" values from the unique_voltage, unless it is the only value
    if len(unique_voltage) > 1:
        unique_voltage = unique_voltage[unique_voltage != -999999.0]

    stats = pd.Series(
        {
            "NUM_POINTS": gl["NAME"].count() // 2,
            "NAME": gl["NAME"].value_counts().index[0],
            "LAT": gl["LAT"].mean(),
            "LON": gl["LON"].mean(),
            "LINE_ID": list(set(gl["LINE_ID"])),
            "VOLTAGE": unique_voltage,
        }
    )

    stats["geometry"] = Point(stats["LON"], stats["LAT"])

    return stats


def update_lines_buses_by_clusters(gdf_buses: gpd.GeoDataFrame, gdf_lines: gpd.GeoDataFrame):

    logger.info("Updating/aggregating the substations and lines based on the clusters...")

    # built also the line and endpoint dataframe with the first pass of elements
    gdf_line_groups = gdf_buses.groupby(["LINE_ID", "ENDPOINT"]).agg(
        {"group": _mfun}
    ).rename(columns={"group": "BUS_GROUP_ID"})

    # transform into wide format, so that NAME becomes NAME_L and NAME_R by ENDPOINT column
    gdf_line_groups_wide = gdf_line_groups.unstack(level=1)
    # combine names of the two levels for the columns to get NAME_L NAME_R, etc. with prefix 'BUS_'
    gdf_line_groups_wide.columns = [f"{col[1]}_{col[0]}" for col in gdf_line_groups_wide.columns]

    gdf_lines_new = gdf_lines.merge(gdf_line_groups_wide, how="left", on="LINE_ID")

    gdf_lines_new.drop(columns=["SUB_L_RESOLVED", "SUB_R_RESOLVED", "SUB_1_LATLNG", "SUB_2_LATLNG", "SUB_1", "SUB_2"], inplace=True)

    gdf_buses_agg = gdf_buses.groupby("group").apply(aggregate_substations)
    gdf_buses_agg = gpd.GeoDataFrame(gdf_buses_agg, geometry="geometry", crs="EPSG:4326")

    gdf_buses_agg.index.name = 'BUS_GROUP_ID'

    # find the degree of bus by counting how many times it appears in the gdf_lines_new,
    # either in the L_BUS_GROUP_ID or R_BUS_GROUP_ID
    deg_l = gdf_lines_new.groupby("L_BUS_GROUP_ID").agg({"ID": "count"}).rename(columns={"ID": "DEGREE"})
    deg_r = gdf_lines_new.groupby("R_BUS_GROUP_ID").agg({"ID": "count"}).rename(columns={"ID": "DEGREE"})

    gdf_deg = deg_l.add(deg_r, fill_value=0).astype(int)
    gdf_deg.index.name = 'BUS_GROUP_ID'
    gdf_buses_agg = gdf_buses_agg.merge(gdf_deg, how="left", on="BUS_GROUP_ID")

    logger.success( f"Substations are now aggregated into {len(gdf_buses_agg)} distinct stations")

    return gdf_buses_agg, gdf_lines_new


def compute_line_length_inplace(gdf_lines: gpd.GeoDataFrame, csr="ESRI:102003"):

    logger.info("Computing the length of the lines in meters...")

    gdf_meters = gdf_lines.to_crs(csr)
    gdf_lines['LENGTH_METERS'] = gdf_meters['geometry'].apply(lambda x: x.geoms[0].length)

    logger.success("Line lengths are now computed")

    return None


def process_lines_and_substations(gdf_net: gpd.GeoDataFrame, radius: float = 600):

    gdf_buses, gdf_lines, n_more_res = parse_unique_substations(gdf_net, radius = radius)

    while n_more_res > 0:
        logger.info(f"Resolved {n_more_res} more substations; continuing")
        gdf_buses, gdf_lines, n_more_res = resolve_within_groups(gdf_buses, gdf_lines)

    logger.info("Resolved all substations possible from iteration")

    n_rest = ( ~gdf_buses.RESOLVED ).sum()

    # for all the rows in gdf_buses that are False in RESOLVED, copy the SUB to NAME column and set RESOLVED to True
    gdf_buses.loc[~gdf_buses.RESOLVED, 'NAME']     = gdf_buses.loc[~gdf_buses.RESOLVED, 'SUB']
    gdf_buses.loc[~gdf_buses.RESOLVED, 'RESOLVED'] = True

    gdf_buses, gdf_lines, n_more_res = resolve_within_groups(gdf_buses, gdf_lines)

    logger.success( f"Assigned the rest ({n_rest}) substations also")

    return gdf_buses, gdf_lines


def export_network_to_csv(gdf_buses: gpd.GeoDataFrame, gdf_lines: gpd.GeoDataFrame, 
                          buses_path: Path = PROCESSED_DATA_DIR / "Nodes.csv",
                          lines_path: Path = PROCESSED_DATA_DIR / "Lines.csv"):
    
    logger.info(f"""Exporting the processed network data to CSV files:
    - Substations: {buses_path}
    - Lines: {lines_path} """)
    
    gdf_buses.to_csv(buses_path)
    gdf_lines.to_csv(lines_path)

    logger.success("Processed network data exported to CSV files")


@app.command()
def pkl2csv(
    data_dir: Path = PROCESSED_DATA_DIR
):

    logger.info("Converting pickle files to CSV files")

    # read pickle file (gzip) of GeoDataFrame
    gdf_buses_agg = pd.read_pickle( data_dir / "Nodes.tar.gz" )
    gdf_lines_agg = pd.read_pickle( data_dir / "Lines.tar.gz" )

    # export to csv
    export_network_to_csv(gdf_buses_agg, gdf_lines_agg, data_dir / "Nodes.csv", data_dir / "Lines.csv")

    gdf_generators = pd.read_pickle( data_dir / "Generators.tar.gz" )
    gdf_solar_de = pd.read_pickle( data_dir / "SolarPlants.tar.gz" )
    gdf_nuclear = pd.read_pickle( data_dir / "NuclearPlants.tar.gz" )
    gdf_storage = pd.read_pickle( data_dir / "Storage.tar.gz" )
    gdf_hydro = pd.read_pickle( data_dir / "HydroPlants.tar.gz" )

    # export to csv
    export_egrid_to_csv(
        gdf_generators, gdf_solar_de, gdf_nuclear, gdf_storage, gdf_hydro,
        data_dir / "Generators.csv", data_dir / "SolarPlants.csv", 
        data_dir / "NuclearPlants.csv", data_dir / "Storage.csv", 
        data_dir / "HydroPlants.csv"
    )

    logger.success("Pickle files converted to CSV files")


def generator_data(
    generators_path: Path = EXTERNAL_DATA_DIR / "data_thermal.csv",
    storage_path: Path = EXTERNAL_DATA_DIR / "data_storage.csv",
    egrid_path: Path = EXTERNAL_DATA_DIR / "egrid2022.xlsx",
    buses_path_pkl: Path = PROCESSED_DATA_DIR / "Nodes.tar.gz",
):
    # Load the processed network data
    gdf_buses_agg = pd.read_pickle(buses_path_pkl)

    # Load the thermal generators data
    df_generators = pd.read_csv(generators_path)

    # Load the eGRID data
    df_egrid_all = pd.read_excel(egrid_path, sheet_name="PLNT22", skiprows=1, keep_default_na=False)
    df_egrid_unit = pd.read_excel(EXTERNAL_DATA_DIR / "egrid2022.xlsx", sheet_name="UNT22", skiprows=1, keep_default_na=False)
    df_egrid_gen  = pd.read_excel(EXTERNAL_DATA_DIR / "egrid2022.xlsx", sheet_name="GEN22", skiprows=1, keep_default_na=False)

    # get only solar plants
    df_solar_de = df_egrid_all[
        (df_egrid_all["PLFUELCT"] == "SOLAR")
        & (df_egrid_all["BACODE"].isin(["CPLE", "CPLW", "DUK"]))
    ]

    df_solar_de = df_solar_de.loc[:, :"NAMEPCAP"].copy()

    df_egrid = df_egrid_all[["ORISPL", "LAT", "LON"]].copy()

    # make column ORISPL from df_egrid integer
    df_egrid["ORISPL"] = df_egrid["ORISPL"].astype(int)

    # from the df_generators split Unit_ID, which looks like "XXXX_ORISPL_XX" and extract the ORISPL
    df_generators["ORISPL"] = df_generators["Unit_ID"].str.split("_").str[1].astype(int)

    # Merge the thermal generators data with the eGRID data
    df_generator = df_generators.merge(df_egrid, left_on="ORISPL", right_on="ORISPL", how="left")
    df_generator.drop(columns=["Node"], inplace=True)

    gdf_generators = gpd.GeoDataFrame(
        df_generator,
        geometry=gpd.points_from_xy(df_generator.LON, df_generator.LAT),
        crs="EPSG:4326",
    )

    gdf_solar_de = gpd.GeoDataFrame(
        df_solar_de,
        geometry=gpd.points_from_xy(df_solar_de.LON, df_solar_de.LAT),
        crs="EPSG:4326",
    )

    # nuclear
    df_nuclear_de = df_egrid_all[
        (df_egrid_all["PLFUELCT"] == "NUCLEAR")
        & ( (df_egrid_all["BACODE"].isin(["CPLE", "CPLW", "DUK"])) | (df_egrid_all['ORISPL'] == 6127) )
    ].loc[:, :"NAMEPCAP"].drop(columns=['NAMEPCAP', 'CAPFAC']).copy()

    df_nuclear_gen = df_nuclear_de.merge(
        df_egrid_gen[ ['ORISPL', 'GENID', 'NAMEPCAP', 'CFACT', 'GENYRONL'] ],
        left_on="ORISPL",
        right_on="ORISPL",
        how="inner"
    )

    gdf_nuclear = gpd.GeoDataFrame(
        df_nuclear_gen,
        geometry=gpd.points_from_xy(df_nuclear_gen.LON, df_nuclear_gen.LAT),
        crs="EPSG:4326",
    )

    # hydro
    df_hydro_de = df_egrid_all[
        (df_egrid_all["PLFUELCT"] == "HYDRO")
        & ( (df_egrid_all["BACODE"].isin(["CPLE", "CPLW", "DUK"])) )
    ].loc[:, :"NAMEPCAP"].drop(columns=['NAMEPCAP', 'CAPFAC']).copy()

    df_hydro_gen = df_hydro_de.merge(
        df_egrid_gen[ ['ORISPL', 'GENID', 'NAMEPCAP', 'CFACT', 'GENYRONL'] ],
        left_on="ORISPL",
        right_on="ORISPL",
        how="inner"
    )

    df_storage_egrid = df_hydro_gen[ df_hydro_gen.NAMEPCAP > 100 ]
    df_hydro_gen = df_hydro_gen[ df_hydro_gen.NAMEPCAP <= 100 ]

    gdf_hydro = gpd.GeoDataFrame(
        df_hydro_gen,
        geometry=gpd.points_from_xy(df_hydro_gen.LON, df_hydro_gen.LAT),
        crs="EPSG:4326",
    )

    # storage
    df_storage = pd.read_csv(storage_path)

    # if UNIT_ID starts with BADC, then use LAT and LON hardcoded values
    assert( df_storage_egrid.shape[0] == 8 )
    df_storage["LON"] = np.where(df_storage["UNIT_ID"].str.startswith("BADC"), -82.99750000, -82.91470000)
    df_storage["LAT"] = np.where(df_storage["UNIT_ID"].str.startswith("BADC"), 35.00750000, 34.95940000)

    gdf_storage = gpd.GeoDataFrame(
        df_storage,
        geometry=gpd.points_from_xy(df_storage.LON, df_storage.LAT),
        crs="EPSG:4326",
    )

    # Ensure both GeoDataFrames use the same CRS
    assert gdf_generators.crs == gdf_buses_agg.crs
    assert gdf_solar_de.crs == gdf_buses_agg.crs
    assert gdf_storage.crs == gdf_buses_agg.crs
    assert gdf_nuclear.crs == gdf_buses_agg.crs

    # Perform the spatial join to find the nearest point
    crs = "ESRI:102003"
    crs_prior = gdf_generators.crs
    gdf_generators = gpd.sjoin_nearest(
        gdf_generators.to_crs(crs), gdf_buses_agg[["geometry"]].to_crs(crs), how="left",
        distance_col="DISTANCE_TO_SUBSTATION"
    ).to_crs(crs_prior)

    crs_prior = gdf_solar_de.crs
    gdf_solar_de = gpd.sjoin_nearest(
        gdf_solar_de.to_crs(crs), gdf_buses_agg[["geometry"]].to_crs(crs), how="left",
        distance_col="DISTANCE_TO_SUBSTATION"
    ).to_crs(crs_prior)

    crs_prior = gdf_storage.crs
    gdf_storage = gpd.sjoin_nearest(
        gdf_storage.to_crs(crs), gdf_buses_agg[["geometry"]].to_crs(crs), how="left",
        distance_col="DISTANCE_TO_SUBSTATION"
    ).to_crs(crs_prior)

    crs_prior = gdf_nuclear.crs
    gdf_nuclear = gpd.sjoin_nearest(
        gdf_nuclear.to_crs(crs), gdf_buses_agg[["geometry"]].to_crs(crs), how="left",
        distance_col="DISTANCE_TO_SUBSTATION"
    ).to_crs(crs_prior)

    crs_prior = gdf_hydro.crs
    gdf_hydro = gpd.sjoin_nearest(
        gdf_hydro.to_crs(crs), gdf_buses_agg[["geometry"]].to_crs(crs), how="left",
        distance_col="DISTANCE_TO_SUBSTATION"
    ).to_crs(crs_prior)

    return gdf_generators, gdf_solar_de, gdf_storage, gdf_nuclear, gdf_hydro


def export_egrid_to_csv(gdf_generator: gpd.GeoDataFrame, gdf_solar: gpd.GeoDataFrame, 
                        gdf_nuclear: gpd.GeoDataFrame, gdf_storage: gpd.GeoDataFrame,
                        gdf_hydro: gpd.GeoDataFrame,
                        generator_path: Path = PROCESSED_DATA_DIR / "Generators.csv",
                        solar_path: Path = PROCESSED_DATA_DIR / "SolarPlants.csv",
                        nuclear_path: Path = PROCESSED_DATA_DIR / "NuclearPlants.csv",
                        storage_path: Path = PROCESSED_DATA_DIR / "Storage.csv",
                        hydro_path: Path = PROCESSED_DATA_DIR / "HydroPlants.csv"):
    
    logger.info(f"""Exporting the processed eGRID data to CSV files:
    - Generators: {generator_path}
    - Solar plants: {solar_path} 
    - Storage: {storage_path}
    - Nuclear plants: {nuclear_path} 
    - Hydro plants: {hydro_path} """)
    
    gdf_generator.to_csv(generator_path)
    gdf_solar.to_csv(solar_path)
    gdf_storage.to_csv(storage_path)
    gdf_nuclear.to_csv(nuclear_path)
    gdf_hydro.to_csv(hydro_path)

    logger.success("Processed eGRID data exported to CSV files")


@app.command()
def egrid(
    # ---- REPLACE DEFAULT PATHS AS APPROPRIATE ----
    basepath: Path = PROCESSED_DATA_DIR,
    egrid_path: Path = EXTERNAL_DATA_DIR / "egrid2022.xlsx",
    generators_path: Path = EXTERNAL_DATA_DIR / "data_thermal.csv",
    storages_data_path: Path = EXTERNAL_DATA_DIR / "data_storage.csv",
    force: bool = False
    ):

    buses_path_pkl = basepath / "Nodes.tar.gz"
    generator_path = basepath / "Generators.tar.gz"
    storage_path = basepath / "Storage.tar.gz"
    nuclear_path = basepath / "NuclearPlants.tar.gz"
    solar_path = basepath / "SolarPlants.tar.gz"
    hydro_path = basepath / "HydroPlants.tar.gz"

    if generator_path.exists() and solar_path.exists() and storage_path.exists() and nuclear_path.exists() and not force:
        logger.success(f"""Data already exists at:
    - Generators: {generator_path}
    - Solar plants: {solar_path} 
    - Storage: {storage_path}
    - Nuclear plants: {nuclear_path} """)
        gdf_generator = pd.read_pickle(generator_path)
        gdf_solar = pd.read_pickle(solar_path)
        gdf_storage = pd.read_pickle(storage_path)
        gdf_nuclear = pd.read_pickle(nuclear_path)
        gdf_hydro = pd.read_pickle(hydro_path)

        return gdf_generator, gdf_solar, gdf_storage, gdf_nuclear, gdf_hydro


    # ---- DOWNLOAD DATASETS ----
    if egrid_path.exists():
        logger.success(f"eGrid data already exists at {egrid_path}")
    else:
        logger.warning("The dataset file does not exist. Downloading")
        # download dataset from URL
        url = "https://www.epa.gov/system/files/documents/2024-01/egrid2022_data.xlsx"
        response = requests.get(url)

        with open(egrid_path, 'wb') as f:
            f.write(response.content)
        logger.info(f"Dataset downloaded to {egrid_path}")

    # ---- DOWNLOAD GENERATORS AFTER PROTOCOL ----
    if generators_path.exists() and storages_data_path.exists():
        logger.success(f"Generation data already exists at {generators_path} and {storages_data_path}")
    else:
        logger.warning("The dataset file does not exist.")
        logger.warning("Please, manually download the data files from the following URL:")
        logger.warning("  https://gitlab.oit.duke.edu/grace/T2/metaems.jl/-/tree/e1dc58b1a2b4ffe95a5c1ff2cbd58fde74aae60b/data/de-public-2022")
        logger.warning("and add it to the 'data/external' directory.")
        raise FileNotFoundError(f"Generation data not found: {generators_path} or {storage_path}")
    # -----------------------------------------

    # ---- PROCESS eGRID DATA ----
    gdf_generator, gdf_solar, gdf_storage, gdf_nuclear, gdf_hydro = generator_data(
        generators_path=generators_path, egrid_path=egrid_path, buses_path_pkl=buses_path_pkl,
        storage_path=storages_data_path
    )
    # -----------------------------------------

    # ---- EXPORT PROCESSED DATA ----
    logger.info(f"""Exporting the processed eGRID data to pickle files:
    - Generators: {generator_path}
    - Solar plants: {solar_path} 
    - Storage: {storage_path}
    - Nuclear plants: {nuclear_path} """)
    
    gdf_generator.to_pickle(generator_path)
    gdf_solar.to_pickle(solar_path)
    gdf_storage.to_pickle(storage_path)
    gdf_nuclear.to_pickle(nuclear_path)
    gdf_hydro.to_pickle(hydro_path)

    logger.success("Processed eGRID data exported to pickle files")
    # -----------------------------------------

    return gdf_generator, gdf_solar, gdf_storage, gdf_nuclear, gdf_hydro

def assign_pumas_to_buses(
    gdf_buses: gpd.GeoDataFrame, gdf_pumas: gpd.GeoDataFrame
):

    logger.info("Assigning PUMAs to the substations...")

    # Perform the spatial join to find the nearest point
    crs = "ESRI:102003"
    crs_prior = gdf_buses.crs
    gdf_buses = gpd.sjoin_nearest(
        gdf_buses.to_crs(crs), gdf_pumas[["geometry", "GISJOIN"]].to_crs(crs), how="left"
    ).to_crs(crs_prior)

    gdf_buses.drop(columns=["index_right"], inplace=True)
    gdf_buses.rename(columns={"GISJOIN": "PUMA_ID"}, inplace=True)

    # assign nodes a percentage so that the sum of all nodes in a PUMA is 1
    gdf_buses["LOAD_PERCENT"] = gdf_buses.groupby("PUMA_ID")["PUMA_ID"].transform(lambda x: 1 / len(x))

    logger.success("PUMAs are now assigned to the substations")

    return gdf_buses


def apply_patches_to_network(
    gdf_buses_filtered: pd.DataFrame,
    gdf_lines_filtered: pd.DataFrame,
    basepath: Path,
    change_100_to_115: bool,
):

    logger.info("Applying patches to the network data...")
    # read the patches
    lines_new = pd.read_csv(basepath / "Lines_new.csv", index_col = 0)

    lines_new["geometry"] = [
        LineString(
            [
                Point(
                    gdf_buses_filtered.loc[lines_new.loc[i, "L_BUS_GROUP_ID"]]["geometry"].x,
                    gdf_buses_filtered.loc[lines_new.loc[i, "L_BUS_GROUP_ID"]]["geometry"].y,
                ),
                Point(
                    gdf_buses_filtered.loc[lines_new.loc[i, "R_BUS_GROUP_ID"]]["geometry"].x,
                    gdf_buses_filtered.loc[lines_new.loc[i, "R_BUS_GROUP_ID"]]["geometry"].y,
                ),
            ]
        )
        for i in lines_new.index
    ]

    lines_new["LINEWIDTH_VIS"] = np.log(np.clip(lines_new["VOLTAGE"] / 10, 5, None))

    if change_100_to_115:
        lines_new["VOLTAGE"] = lines_new["VOLTAGE"].apply(lambda x: 115.0 if x == 100.0 else x)

    # transform lines_new to GeoDataFrame
    lines_new = gpd.GeoDataFrame(lines_new, crs = gdf_buses_filtered.crs, geometry = 'geometry')

    gdf_lines_new = pd.concat( [gdf_lines_filtered, lines_new] )

    # nodes
    nodes_mod = pd.read_csv(basepath / "Nodes_mod.csv", index_col = 0)
    nodes_mod = nodes_mod[~nodes_mod.duplicated(keep='first')]

    nodes_mod["VOLTAGE"] = (
        nodes_mod["VOLTAGE"]
        .apply(lambda x: x.replace(" ", ", "))
        .apply(ast.literal_eval)
    )

    if change_100_to_115:
        nodes_mod["VOLTAGE"] = nodes_mod["VOLTAGE"].apply(
            lambda x: np.unique([115.0 if i == 100.0 else i for i in x])
        )

    nodes_mod["LINE_ID"] = nodes_mod["LINE_ID"].apply(ast.literal_eval)

    gdf_buses_patch = gdf_buses_filtered.copy()

    for col in ["VOLTAGE"]:
        s = nodes_mod[col]
        s.name = col
        s = s.to_frame()
        gdf_buses_patch.update(s)

    return gdf_buses_patch, gdf_lines_new


# this function download all raw data and also produces processed dat
@app.command()
def hifld_network(
    # ---- REPLACE DEFAULT PATHS AS APPROPRIATE ----
    states_path_shp: Path = EXTERNAL_DATA_DIR / "cb_2018_us_state_500k.shp",
    states_path_zip: Path = EXTERNAL_DATA_DIR / "cb_2018_us_state_500k.zip",
    net_path: Path = EXTERNAL_DATA_DIR / "Electric__Power_Transmission_Lines.geojson",
    gdf_ba: gpd.GeoDataFrame = parse_control_areas(),
    states: list[str] = None,
    radius: float = 200,
    force: bool = False,
    basepath: Path = PROCESSED_DATA_DIR,
    above_115: bool = False,
    manual_override_dukeenergy: bool = False,
    change_100_to_115: bool = True,
    fix_unavailable_kv: bool = True,
    apply_patches: bool = True
    # -----------------------------------------
):

    # build a filename of the parameters radius, above_115, manual_override, remove_unavailable_kv
    subpath = f"radius-{radius}"
    if above_115:
        subpath += "_above-115"
    if manual_override_dukeenergy:
        subpath += "_manual-fixes"
    if fix_unavailable_kv:
        subpath += "_unavail-to-100kV"
    basepath = basepath / subpath

    buses_path: Path = basepath / "Nodes.tar.gz"
    lines_path: Path = basepath / "Lines.tar.gz"

    # read the PUMAs
    gdf_pumas = parse_pumas(
        gdf_ba=gdf_ba,
        threshold_overlap = 0.02,
        basepath = basepath
    )

    if buses_path.exists() and lines_path.exists() and not force:
        logger.success(f"Processed network data already exists at {buses_path} and {lines_path}")
        gdf_buses_agg = pd.read_pickle( buses_path )
        gdf_lines_agg = pd.read_pickle( lines_path )

        return gdf_buses_agg, gdf_lines_agg, gdf_pumas, basepath

    # ---- DOWNLOAD DATASETS ----
    if states_path_shp.exists():
        logger.success(f"US States data already exists at {states_path_shp}")
    else:
        logger.info("Downloading the US States dataset...")
        # download dataset from URL
        url = "https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_us_state_500k.zip"
        response = requests.get(url)
        response.raise_for_status()  # Check if the request was successful

        with open(states_path_zip, 'wb') as f:
            f.write(response.content)
        logger.info(f"Dataset downloaded to {states_path_zip}")

        # extract the downloaded zip file
        with zipfile.ZipFile(states_path_zip, 'r') as zip_ref:
            zip_ref.extractall(states_path_zip.parent)

        logger.success("US States data downloaded.")

    # check if the file net_path exists
    if net_path.exists():
        logger.success(f"HIFLD transmission dataset already exists at {net_path}")
    else:
        logger.warning("The dataset file does not exist.")
        logger.warning("Please, manually download the GeoJSON file from the following URL:")
        logger.warning("  https://hifld-geoplatform.hub.arcgis.com/datasets/geoplatform::transmission-lines/about")
        logger.warning("and add it to the 'data/external' directory.")
        # exit here
        return
    # -----------------------------------------

    # ---- PROCESS NETWORK DATA ----
    gdf_net_de = load_raw_transmission_network(
        net_path=net_path, states_path=states_path_shp, gdf_ba=gdf_ba, states=states
    )

    if fix_unavailable_kv:
        # any VOLTAGE less than 100 is converted to 100
        gdf_net_de.loc[gdf_net_de["VOLTAGE"] < 100, "VOLTAGE"] = 100

    if change_100_to_115:
        # any VOLTAGE equal to 100 is converted to 115
        gdf_net_de.loc[gdf_net_de["VOLTAGE"] == 100, "VOLTAGE"] = 115

    gdf_buses, gdf_lines = process_lines_and_substations(gdf_net_de, radius = radius)
    gdf_buses_agg, gdf_lines_agg = update_lines_buses_by_clusters(gdf_buses, gdf_lines)
    gdf_buses_filtered, gdf_lines_filtered = filter_lines_and_buses(gdf_buses_agg, gdf_lines_agg,above_115=above_115)
    if manual_override_dukeenergy:
        gdf_buses_filtered, gdf_lines_filtered = manual_overrides(gdf_buses_filtered, gdf_lines_filtered)
    # -----------------------------------------

    # ---- ASSIGN THE PUMA THAT EACH BUS BELONGS TO ----
    gdf_buses_filtered = assign_pumas_to_buses(gdf_buses_filtered, gdf_pumas)

    # ---- APPLY PATCHES ----
    if apply_patches:
        gdf_buses_filtered, gdf_lines_filtered = apply_patches_to_network(
            gdf_buses_filtered, gdf_lines_filtered, basepath, change_100_to_115
        )

    # ---- EXPORT PROCESSED DATA ----
    logger.info(f"""Exporting the processed network data to pickle files:
    - Substations: {buses_path}
    - Lines: {lines_path} """)

    os.makedirs(buses_path.parent, exist_ok=True)
    os.makedirs(lines_path.parent, exist_ok=True)
    gdf_buses_filtered.to_pickle(buses_path)
    gdf_lines_filtered.to_pickle(lines_path)

    logger.success("Processed network data exported to pickle files")

    # -----------------------------------------

    return gdf_buses_filtered, gdf_lines_filtered, gdf_pumas, basepath

if __name__ == "__main__":
    app()
