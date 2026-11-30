from pathlib import Path

from shapely import LineString
import typer
from loguru import logger
from tqdm import tqdm

from opensource_transmission_network.config import EXTERNAL_DATA_DIR, PROCESSED_DATA_DIR

from shapely.geometry import Point
import geopandas as gpd
import pandas as pd
import numpy as np
import requests
import zipfile
from scipy.spatial import cKDTree
import networkx as nx
import os

def filter_lines_and_buses(
    gdf_buses: gpd.GeoDataFrame,
    gdf_lines: gpd.GeoDataFrame,
    above_115: bool = True,
):
    
    logger.info("Filtering lines and buses")
    # from undirected graph using gdf_lines_agg
    # Create a graph from the edge-pair dataframe
    G = nx.from_pandas_edgelist(
        gdf_lines,
        source='L_BUS_GROUP_ID',
        target='R_BUS_GROUP_ID',
        edge_attr=True
    )

    # find the largest connected component
    largest_cc = max(nx.connected_components(G), key=len)
    logger.info(f"Number of buses in the largest connected component: {len(largest_cc)} out of {len(G.nodes)}")

    # filter the lines dataframe to only include the largest connected component
    gdf_lines_filtered = gdf_lines[
        (gdf_lines['L_BUS_GROUP_ID'].isin(largest_cc)) &
        (gdf_lines['R_BUS_GROUP_ID'].isin(largest_cc))
    ]
    
    logger.info(f"Number of lines in the largest connected component: {len(gdf_lines_filtered)} out of {len(gdf_lines)}")

    Glwcc = nx.from_pandas_edgelist(
        gdf_lines_filtered,
        source='L_BUS_GROUP_ID',
        target='R_BUS_GROUP_ID',
        edge_attr=True
    )

    assert nx.is_connected(Glwcc)

    if above_115:
        # now filter further to only include lines with voltage >= 115 kV
        gdf_lines_voltage = gdf_lines_filtered[gdf_lines_filtered['VOLTAGE'] >= 115]

        logger.info(f"Number of lines in the largest connected component with voltage >= 115 kV: {len(gdf_lines_voltage)} out of {len(gdf_lines)}")

        # count again number of components
        Glwcc_voltage = nx.from_pandas_edgelist(
            gdf_lines_voltage,
            source='L_BUS_GROUP_ID',
            target='R_BUS_GROUP_ID',
            edge_attr=True
        )

        while not nx.is_connected(Glwcc_voltage):

            components = list(nx.connected_components(Glwcc_voltage))
            largest_cc = max(components, key=len)
            logger.info(f"Number of components in the filtered network: {len(components)}")

            # for every component, find the edges from Glwcc that can connect them together to the largest component
            # this is done by finding the edges that have one node in the component and the other in the largest component
            # then we add these edges to the filtered network
            for component in components:
                # find the nodes that are in the component
                nodes = list(component)
                # find the edges that connect the component to the largest component
                edges = [
                    (u, v) for u, v, d in Glwcc.edges(data=True)
                    if ( (u in nodes and v in largest_cc) or (u in largest_cc and v in nodes) ) and d['VOLTAGE'] > 0
                ]

                # if edges is empty, then connect to any other component
                if len(edges) == 0:
                    edges = [
                        (u, v) for u, v, d in Glwcc.edges(data=True)
                        if ( (u in nodes and v not in nodes) or (u not in nodes and v in nodes) ) and d['VOLTAGE'] > 0
                    ]

                if len(edges) == 0:
                    edges = [
                        (u, v) for u, v, d in Glwcc.edges(data=True)
                        if ( (u in nodes and v in largest_cc) or (u in largest_cc and v in nodes) )
                    ]

                if len(edges) == 0:
                    edges = [
                        (u, v) for u, v, d in Glwcc.edges(data=True)
                        if ( (u in nodes and v not in nodes) or (u not in nodes and v in nodes) )
                    ]

                # add the first edge to the filtered network
                Glwcc_voltage.add_edge(*edges[0])

    else:
        Glwcc_voltage = Glwcc

    gdf_lines_filtered = gdf_lines_filtered[
        (gdf_lines_filtered['L_BUS_GROUP_ID'].isin(Glwcc_voltage.nodes)) &
        (gdf_lines_filtered['R_BUS_GROUP_ID'].isin(Glwcc_voltage.nodes))
    ]

    # find unique L_BUS_GROUP_ID and R_BUS_GROUP_ID from the filtered lines
    unique_bus_group_ids = np.unique(
        np.concatenate(
            [
                gdf_lines_filtered['L_BUS_GROUP_ID'].unique(),
                gdf_lines_filtered['R_BUS_GROUP_ID'].unique(),
            ]
        )
    )

    # filter buses
    gdf_buses_filtered = gdf_buses[gdf_buses.index.isin(unique_bus_group_ids)]
    
    logger.success(f"Number of lines in the filtered network: {len(gdf_lines_filtered)} out of {len(gdf_lines)}")
    logger.success(f"Number of buses in the filtered network: {len(gdf_buses_filtered)} out of {len(gdf_buses)}")

    return gdf_buses_filtered, gdf_lines_filtered

def manual_overrides(
    gdf_buses: gpd.GeoDataFrame,
    gdf_lines: gpd.GeoDataFrame,
):

    logger.info("Applying manual overrides")

    loop_endpoints = gdf_buses.index[ gdf_buses.NAME.isin(["UNKNOWN110867", "MCDOWELL"]) ].tolist()

    # assert only 2 elements in list
    assert len(loop_endpoints) == 2

    # add one more line in gdf_lines that connects the two loop endpoints
    gdf_lines_override = gdf_lines.copy()
    new_line = gpd.GeoDataFrame(
        {
            'L_BUS_GROUP_ID': [loop_endpoints[0]],
            'R_BUS_GROUP_ID': [loop_endpoints[1]],
            'VOLTAGE': 115,
            'VOLT_CLASS': '100-161',
            'VOLTAGE_CAT': '115',
            'LINEWIDTH_VIS': np.log(np.clip(115 / 10, 5, None)),
            'geometry': [LineString(
                [
                    gdf_buses.loc[loop_endpoints[0], 'geometry'],
                    gdf_buses.loc[loop_endpoints[1], 'geometry'],
                ]
            )]
        },
        crs = gdf_lines.crs
    )
    gdf_meters = new_line.to_crs("ESRI:102003")
    new_line['LENGTH_METERS'] = gdf_meters['geometry'].apply(lambda x: x.length)

    gdf_lines_override = pd.concat([gdf_lines_override, new_line], ignore_index=True)

    # each element in the VOLTAGE column is a list of floats; change all values <100 to 100
    gdf_buses_override = gdf_buses.copy()

    logger.success("Manual fixes applied.")

    return gdf_buses_override, gdf_lines_override
