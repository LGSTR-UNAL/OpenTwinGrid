import networkx as nx
import geopandas as gpd
import numpy as np
import pandas as pd
import re

from joblib import Memory

from opensource_transmission_network.config import INTERIM_DATA_DIR, logger, Path
from opensource_transmission_network.pumas import (
    assign_pumas_to_buses,
    parse_pumas
)
from opensource_transmission_network.openstreetmaps.region_load import population_based_load_disaggregation
from opensource_transmission_network.openstreetmaps.egrid_generation import generator_data, parse_egrid
from opensource_transmission_network.openstreetmaps.data_parsing import (
    query_osm_lines,
    query_osm_nodes,
    preprocess_osm_dataframes,
    identify_line_endpoints,
    identify_line_crossovers,
    filter_nodes,
    filter_transformers
)

def create_network_graph(gdf_lines_final, gdf_nodes_final):
    """
    Create a NetworkX graph using only node and line indices.
    
    Parameters:
    -----------
    gdf_lines_final : GeoDataFrame
        Lines GeoDataFrame with 'start' and 'end' columns representing node IDs
    gdf_nodes_final : GeoDataFrame
        Nodes GeoDataFrame
        
    Returns:
    --------
    G : NetworkX Graph
        Simple graph with nodes and edges from the input GeoDataFrames
    """

    # Create an empty graph
    G = nx.MultiGraph()
    
    # Add nodes (just the node IDs, no attributes)
    G.add_nodes_from(gdf_nodes_final.index)
    
    # Add edges (just the connections, no attributes)
    edges = []
    for idx, line in gdf_lines_final.iterrows():
        start_id = line['start']
        end_id = line['end']
        
        # Check if both nodes exist in the nodes dataframe
        if start_id in gdf_nodes_final.index and end_id in gdf_nodes_final.index:
            # Use the line index as the key for the multiedge
            G.add_edge(start_id, end_id, key=idx)
        else:
            raise ValueError(f"Node IDs {start_id} or {end_id} not found in nodes dataframe.")
     
    G.add_edges_from(edges)
    
    return G

# Helper to merge existing node‑voltage with newly found voltages
def _merge_voltages(agg, idx, orig_volt):
    orig_set = set(orig_volt.split(';')) if pd.notna(orig_volt) else set()
    new_volt = agg.at[idx, 'VOLTAGE'] if idx in agg.index else ''
    new_set = set(new_volt.split(';')) if new_volt else set()
    combined = sorted((orig_set | new_set) - {''})
    return ';'.join(combined)


# Custom aggregation function to get row with highest priority power
def _get_priority_row(group, power_priority):
    # Add a priority column for sorting
    group['_priority'] = group['power'].apply(
        lambda x: power_priority.index(x) if x in power_priority else len(power_priority)
    )
    # Sort by priority and get the first row (highest priority)
    sorted_group = group.sort_values('_priority')
    # For OSM_ID, we still want to combine all values
    osm_ids = ';'.join(sorted(set(group['OSM_ID'])))
    # For voltage, we want to combine all values
    voltage = ';'.join(sorted(set(group['voltage'].fillna('').astype(str))))
    # Get the highest priority row for all other values
    priority_row = sorted_group.iloc[0].copy()
    # Replace OSM_ID with the combined value
    priority_row['OSM_ID'] = osm_ids
    # Replace voltage with the combined value
    priority_row['voltage'] = voltage
    return priority_row


def _update_node_info(gdf_nodes_out, gdf_lines_out):
    # 1. Make sure your lines DF has a unique ID column. 
    #    If you want to use its index, cast it to string (or whatever you prefer):
    gdf_lines = gdf_lines_out.copy()
    gdf_lines['line_id'] = gdf_lines.index

    # 2. Build a “long” table where each line contributes two rows: one for its start node, one for its end node
    lines_long = pd.concat([
        gdf_lines[['start', 'line_id', 'voltage']].rename(columns={'start':'node'}),
        gdf_lines[['end',   'line_id', 'voltage']].rename(columns={'end':  'node'}),
    ], ignore_index=True)

    lines_long['line_id'] = lines_long['line_id'].map(lambda x: f"{x[0]}_{x[1]}")

    # 3. Aggregate by node: collect unique voltages, list of line IDs, and line‐count
    agg = lines_long.groupby('node').agg(
        VOLTAGE   = ('voltage', lambda vs: ';'.join(sorted({v for v in vs if pd.notna(v)}))),
        LINE_ID   = ('line_id', lambda ids: ';'.join(sorted(ids))),
        DEGREE = ('line_id', 'count')
    )
    
    # 4. Map those aggregates onto your nodes DataFrame
    nodes = gdf_nodes_out.copy()

    # Apply to every row (duplicate indexes will all pick up the same combined list)
    nodes['voltage']    = [_merge_voltages(agg, idx, v) for idx, v in zip(nodes.index, nodes['voltage'].fillna(''))]
    nodes['LINE_ID']   = [agg.at[idx, 'LINE_ID']   if idx in agg.index else ''  for idx in nodes.index]
    nodes['DEGREE'] = [agg.at[idx, 'DEGREE'] if idx in agg.index else 0   for idx in nodes.index]


    return nodes

# choose a folder under your control
memory = Memory( INTERIM_DATA_DIR / "OSM_FUNCTIONS_CACHE", verbose=0)

@memory.cache
def osm_query(gdf_ba : gpd.GeoDataFrame):
    gdf_osm_lines = query_osm_lines( gdf_ba.union_all().buffer(0) )
    gdf_osm_nodes, buffered_hull = query_osm_nodes( gdf_osm_lines )

    return gdf_osm_lines, gdf_osm_nodes, buffered_hull

@memory.cache
def osm_preprocess(gdf_osm_lines, gdf_osm_nodes, max_distance=60):

    gdf_osm_lines_filtered, gdf_subs_merged, gdf_poles, gdf_nodes_all, gdf_transformers = (
        preprocess_osm_dataframes(gdf_osm_lines, gdf_osm_nodes, filter_voltage=True)
    )
    gdf_lines_augmented, gdf_pole_intersections, gdf_subs_intersections = identify_line_endpoints(
        gdf_osm_lines_filtered, gdf_subs_merged, gdf_poles, max_distance=max_distance
    )
    gdf_lines_final = identify_line_crossovers(gdf_lines_augmented, gdf_pole_intersections, gdf_subs_intersections)
    gdf_nodes_final = filter_nodes(gdf_lines_final, gdf_nodes_all)

    # Define the priority order for the power column
    power_priority = ['plant', 'substation', 'tower', 'pole']

    # Group nodes together by their NODE_ID. Keep a list separated by semicolon
    # for the OSM_ID column; for every other column, keep the row with the following
    # priority on the "power" column: "plant", "substation", "tower", "pole"
    gdf_nodes_final.insert(0, 'NODE_ID', gdf_nodes_final.index)
    gdf_nodes_final['NODE_ID'] = gdf_nodes_final['NODE_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    gdf_nodes_final['OSM_ID'] = gdf_nodes_final['member_id'].map(lambda x: f"{x[0]}_{x[1]}")
    grouped_dfs = []
    for _, group in gdf_nodes_final.groupby('NODE_ID'):
        grouped_dfs.append(_get_priority_row(group, power_priority))

    gdf_nodes_final = gpd.GeoDataFrame(grouped_dfs, crs=gdf_nodes_final.crs)
    gdf_nodes_final = gdf_nodes_final.drop(columns=['NODE_ID', 'member_id', '_priority'])

    return gdf_nodes_final, gdf_lines_final, gdf_transformers

@memory.cache
def osm_cleanup(gdf_nodes_in, gdf_lines_in, gdf_transformers, max_distance=40):

    gdf_nodes, gdf_lines = osm_merge_poles_to_substations(
        gdf_nodes_in, gdf_lines_in, max_distance=max_distance
    )

    # Make a copy
    gdf_nodes = gdf_nodes_in.copy()
    # Remove lines that have the same start and end node
    gdf_lines_filtered = gdf_lines[ gdf_lines['start'] != gdf_lines['end'] ]
    # Define the priority order for the power column
    # power_priority = ['plant', 'substation', 'tower', 'pole']

    # # Group nodes together by their NODE_ID. Keep a list separated by semicolon
    # # for the OSM_ID column; for every other column, keep the row with the following
    # # priority on the "power" column: "plant", "substation", "tower", "pole"
    # gdf_nodes.insert(0, 'NODE_ID', gdf_nodes.index)
    # gdf_nodes['NODE_ID'] = gdf_nodes['NODE_ID'].map(lambda x: f"{x[0]}_{x[1]}")
    # gdf_nodes['OSM_ID'] = gdf_nodes['member_id'].map(lambda x: f"{x[0]}_{x[1]}")
    # grouped_dfs = []
    # for _, group in gdf_nodes.groupby('NODE_ID'):
    #     grouped_dfs.append(_get_priority_row(group, power_priority))

    # gdf_nodes = gpd.GeoDataFrame(grouped_dfs, crs=gdf_nodes.crs)

    gdf_nodes = _update_node_info(gdf_nodes, gdf_lines_filtered)

    # Remove nodes that have 0 degree
    gdf_nodes = gdf_nodes[gdf_nodes['DEGREE'] > 0]

    # gdf_nodes = gdf_nodes.drop(columns=['NODE_ID', 'member_id', '_priority'])

    gdf_transformers = filter_transformers(gdf_nodes, gdf_transformers)

    return gdf_nodes, gdf_lines_filtered, gdf_transformers


def osm_merge_poles_to_substations(gdf_nodes, gdf_lines, max_distance=40):
    crs = "ESRI:102003"

    # Flatten MultiIndex to single-level tuple
    gdf_nodes = gdf_nodes.copy()
    gdf_nodes.index = gdf_nodes.index.to_flat_index()

    # Split nodes into poles/towers and other nodes
    gdf_poles_towers = gdf_nodes[gdf_nodes.power.isin(['tower', 'pole'])].copy()
    gdf_other_nodes = gdf_nodes[~gdf_nodes.power.isin(['tower', 'pole'])].copy()

    # Perform nearest join to find substations (or other) within max_distance
    df_sn = gpd.sjoin_nearest(
        gdf_poles_towers.to_crs(crs),
        gdf_other_nodes[['geometry']].to_crs(crs),
        how='left',
        distance_col='distance',
        max_distance=max_distance
    )

    # Nodes to merge (with their nearest substation index)
    to_merge = df_sn.dropna(subset=['index_right'])[['index_right']]

    # Create mapping from pole/tower index to substation index
    merge_map = to_merge['index_right'].to_dict()

    # Merge OSM_IDs
    for pole_idx, substation_idx in merge_map.items():
        osm_ids_pole = set(gdf_nodes.at[pole_idx, 'OSM_ID'].split(';'))
        osm_ids_substation = set(gdf_nodes.at[substation_idx, 'OSM_ID'].split(';'))
        merged_osm_ids = osm_ids_pole.union(osm_ids_substation)
        gdf_nodes.at[substation_idx, 'OSM_ID'] = ';'.join(sorted(merged_osm_ids))

    # Function to selectively replace based on merge_map
    def replace_if_in_merge_map(val):
        return merge_map.get(val, val)

    # Update gdf_lines start/end IDs
    gdf_lines['start'] = gdf_lines['start'].map(replace_if_in_merge_map)
    gdf_lines['end'] = gdf_lines['end'].map(replace_if_in_merge_map)

    # Drop merged poles/towers
    merged_indices = set(merge_map.keys())
    gdf_nodes_merged = gdf_nodes.drop(index=merged_indices)
    gdf_nodes_merged.index = pd.MultiIndex.from_tuples(gdf_nodes_merged.index)

    return gdf_nodes_merged, gdf_lines

def osm_keep_active_pumas(gdf_nodes, gdf_pumas):
    un_pumas = gdf_nodes.PUMA_ID.unique()
    # remove BOUNDARY from unique list
    un_pumas = un_pumas[un_pumas != 'BOUNDARY']
    # keep only the rows in gdf_pumas that are in un_pumas
    gdf_pumas['PUMA_ID'] = gdf_pumas.GEOID10.apply(
        lambda x: re.sub(r"^(\d{2})(\d{5})$", r"G\g<1>0\g<2>", x)
    )
    gdf_pumas_active = gdf_pumas[gdf_pumas.PUMA_ID.isin(un_pumas)]
    return gdf_pumas_active

def osm_keep_lwcc(gdf_nodes_in, gdf_lines_in, gdf_transformers_in, numnodes=500):

    # 1. Form the Graph from the input nodes & lines
    G = create_network_graph(gdf_lines_in, gdf_nodes_in)

    # 2. Find the connected components
    components = list(sorted(nx.connected_components(G), key=len, reverse=True))
    
    # 3. Find all nodes that are in components with more than numnodes
    large_components = [comp for comp in components if len(comp) > numnodes]
    if len(large_components) == 0:
        logger.warning(f"No components larger than {numnodes} nodes found.")
        return gdf_nodes_in, gdf_lines_in, gdf_transformers_in
    # 4. Concatenate the nodes from the large components
    largest_component = set()
    for comp in large_components:
        largest_component = largest_component.union(comp)
    logger.info(f"Found {len(largest_component)} nodes in the largest components.")

    # 4. Filter the nodes and lines to keep only those in the largest component
    gdf_nodes = gdf_nodes_in[gdf_nodes_in.index.isin(largest_component)]
    gdf_lines = gdf_lines_in[
        gdf_lines_in["start"].isin(largest_component) & gdf_lines_in["end"].isin(largest_component)
    ]
    gdf_transformers = gdf_transformers_in[gdf_transformers_in["node_id"].isin(largest_component)]

    return gdf_nodes, gdf_lines, gdf_transformers


@memory.cache
def osm_intersect_pumas(gdf_nodes, gdf_ba):

    gdf_pumas = parse_pumas(
        gdf_ba=gdf_ba,
        threshold_overlap = 0.02,
    )

    gdf_nodes_with_pumas = assign_pumas_to_buses(gdf_nodes, gdf_pumas, gdf_ba)

    return gdf_nodes_with_pumas, gdf_pumas

@memory.cache
def osm_egrid_generation(gdf_nodes, gdf_ba, bacode_list = ['DUK', 'CPLE', 'CPLW']):

    df_plants, df_gens = parse_egrid()

    gdf_generators_final = generator_data(
        gdf_nodes=gdf_nodes,
        gdf_ba=gdf_ba,
        df_plants=df_plants,
        df_gens=df_gens,
        bacode_list=bacode_list
    )

    return gdf_generators_final
