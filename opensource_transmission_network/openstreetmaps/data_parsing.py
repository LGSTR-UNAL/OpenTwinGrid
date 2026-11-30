import re
import networkx as nx

import geopandas as gpd
import pandas as pd
from shapely import GeometryCollection, MultiPoint, MultiPolygon, Point, shortest_line
from shapely.ops import unary_union, split, linemerge
from shapely.geometry import Polygon
from shapely.geometry import LineString
import osmnx as ox

def merge_overlaps(gdf_subs):
    # Build a graph where each node is an index in gdf_subs,
    # and edges connect geometries that intersect
    G = nx.Graph()
    G.add_nodes_from(gdf_subs.index)

    # Use spatial index to speed up intersection queries
    sindex = gdf_subs.sindex
    for idx, geom in gdf_subs.geometry.items():
        # Find possible intersections via bounding box
        possible_positions = list(sindex.intersection(geom.bounds))
        for pos in possible_positions:
            j = gdf_subs.index[pos]
            # skip self and already-added edges
            if G.has_edge(idx, j):
                continue
            if geom.intersects(gdf_subs.geometry.loc[j]):
                G.add_edge(idx, j)

    # Find connected components (groups of overlapping features)
    components = list(nx.connected_components(G))

    merged_rows = []
    for comp in components:
        comp_indices = list(comp)
        # Union all geometries in this component
        merged_geom = unary_union(gdf_subs.loc[comp_indices, 'geometry'].tolist())
        # Collect original attribute records for later reference
        orig_attrs = gdf_subs.loc[comp_indices].drop(columns='geometry').to_dict('records')
        merged_rows.append({
            'geometry': merged_geom,
            'members': comp_indices,
            'orig_attributes': orig_attrs
        })

    # Create a new GeoDataFrame from the merged results
    gdf_merged = gpd.GeoDataFrame(merged_rows, crs=gdf_subs.crs)
    tuples = [
        members[0] if len(members) == 1
        else ('combined', members[0][1])
        for members in gdf_merged['members']
    ]
    gdf_merged.index = pd.MultiIndex.from_tuples(
        tuples,
        names=['element','id']
    )
    return gdf_merged


def unpack_merged(gdf_merged):
    """
    Create a DataFrame with one row per merged-member link.

    Output columns:
      - merged_id: index of gdf_merged
      - member_id: original member index
      - all original attribute columns expanded
    """
    records = []
    for merged_id, row in gdf_merged.iterrows():
        for member_idx, attrs in zip(row['members'], row['orig_attributes']):
            rec = {'merged_id': merged_id, 'member_id': member_idx, 'geometry': row.geometry}
            rec.update(attrs)
            records.append(rec)
    df_unpacked = pd.DataFrame(records)
    df_unpacked = df_unpacked.set_index(
        pd.MultiIndex.from_tuples(df_unpacked.merged_id)
    ).drop(columns='merged_id')
    return df_unpacked


def query_osm_lines(geom):
    
    # pull everything tagged power=line|cable|substation|transformer
    tags = {"power": ["line"]}
    gdf = ox.features_from_polygon(geom, tags)

    # drop any duplicate rows
    gdf = gdf.loc[~gdf.index.duplicated(keep='first')]

    return gdf

def query_osm_nodes(gdf):

    geom_lines = unary_union(gdf.geometry)
    hull: Polygon = geom_lines.convex_hull
    buffer_dist = 0.05  # e.g. degrees if EPSG:4326; change to meters if projected
    buffered_hull = hull.buffer(buffer_dist)

    tags = {"power": ["substation","transformer","tower","pole","plant"]}
    gdf_nodes = ox.features_from_polygon(buffered_hull, tags)

    gdf_nodes = gdf_nodes.loc[~gdf_nodes.index.duplicated(keep='first')]

    return gdf_nodes, buffered_hull

def preprocess_osm_dataframes(gdf_osm_lines, gdf_osm_nodes, filter_voltage = True):

    # copy all the geometries that are power lines separately, and keep them as a single LineString from the start to end
    gdf_lines = gdf_osm_lines[gdf_osm_lines["power"] == "line"].copy()
    gdf_subs = gdf_osm_nodes[gdf_osm_nodes["power"].isin(["substation","plant"])].copy()
    gdf_poles = gdf_osm_nodes[gdf_osm_nodes["power"].isin(["pole","tower"])].copy()

    if filter_voltage:
        # keep only the voltage levels we are interested in
        # valid_voltage_levels = ['100000', '115000', '138000', '161000', '230000', '345000', '500000']
        lst = gdf_lines.voltage.unique().astype(str).tolist()
        valid_voltage_levels = sorted(
            set(
                str(int(num))
                for s in lst
                for x in s.split(';')
                if (num := re.sub(r'\D', '', x)) and num != '0' and int(num) >= 100000 and int(num) < 1000000
            )
        )

        # 1) build regex: (^|;)(100000|115000|...|500000)($|;)
        pattern = (
            r"(^|;)"
            + "(" + "|".join(valid_voltage_levels) + ")"
            + r"($|;)"
        )

        # 2) check if any of the valid voltage levels are in the voltage column
        gdf_lines = gdf_lines[
            gdf_lines["voltage"]
            .astype(str)  # convert NA→"nan"
            .str.contains(pattern, regex=True, na=False)  # look for any valid level
        ]

    # 3) merge overlapping substations/plants into a super-group with a separate "combined" id
    gdf_subs_merged = merge_overlaps(gdf_subs)
    gdf_subs_merged['sub_id'] = gdf_subs_merged.index
    gdf_subs_unpacked = unpack_merged(gdf_subs_merged)

    _gdf_poles = gdf_poles.copy()
    _gdf_poles['member_id'] = _gdf_poles.index

    gdf_nodes_all = pd.concat( [gdf_subs_unpacked, _gdf_poles], axis = 0 )
    gdf_nodes_all = gpd.GeoDataFrame(
        gdf_nodes_all, crs=gdf_lines.crs, geometry=gdf_nodes_all.geometry
    )

    gdf_poles['pole_id'] = gdf_poles.index
    gdf_transformers = gdf_osm_nodes[ gdf_osm_nodes.power == 'transformer' ].copy()
    gdf_transformers['transformer_id'] = gdf_transformers.index

    return gdf_lines, gdf_subs_merged, gdf_poles, gdf_nodes_all, gdf_transformers


def _straight_segment(geom):
    # get the first and last coordinate
    start, end = geom.coords[0], geom.coords[-1]
    return LineString([start, end])

def _endpoint_coords(geom):
    # if it’s a MultiLineString, stitch all the parts together
    coords = list(geom.coords)
    start_pt, end_pt = Point(coords[0]), Point(coords[-1])
    return pd.Series({
        'END_LON':   end_pt.x,
        'END_LAT':   end_pt.y,
        'START_LON': start_pt.x,
        'START_LAT': start_pt.y,
    })

def identify_line_endpoints(gdf_osm_lines, gdf_subs_merged, gdf_poles, max_distance=60):

    # 0. make all lines straight points
    gdf_lines = gdf_osm_lines.copy()
    gdf_lines['geometry'] = gdf_lines.geometry.apply(_straight_segment)

    # 1. extract start/end points
    rows = []
    for line_idx, row in gdf_lines.iterrows():
        coords = list(row.geometry.coords)
        rows.append({
            "line_id": line_idx,
            "pos": "start",
            "geometry": Point(coords[0])
        })
        rows.append({
            "line_id": line_idx,
            "pos": "end",
            "geometry": Point(coords[-1])
        })

    endpts = gpd.GeoDataFrame(rows, crs=gdf_lines.crs)

    # 2. join endpoints to substations (within the polygon, or equal if points)
    endpts_sub = gpd.sjoin(
        endpts,
        gdf_subs_merged[['sub_id','geometry']].reset_index(drop=True),
        how="left",
        predicate="within"    # or "intersects" if your subs_gdf are points
    ).drop(columns="index_right")

    # 3. join endpoints to poles/towers (nearest within a small tolerance)
    #    GeoPandas 0.10+ provides sjoin_nearest; if yours is older, you can do a buffer+within
    crs = "ESRI:102003"
    endpts_pole = gpd.sjoin_nearest(
        endpts.to_crs(crs),
        gdf_poles[['pole_id','geometry']].reset_index(drop=True).to_crs(crs),
        how="left",
        max_distance=max_distance       # in CRS units (e.g. meters) to avoid wild matches
    ).drop(columns=["index_right"])

    # 4. merge the two joins so each endpoint row has both substation_id and pole_id (one will be null)
    endpts_merged = (
        endpts_sub
        .merge(
            endpts_pole[["line_id","pos","pole_id"]],
            on=["line_id","pos"],
            how="left"
        )
    )

    # Keep also a list of poles that lines at end
    gdf_pole_intersections = gdf_poles.loc[ endpts_pole['pole_id'].dropna().unique() ]
    gdf_subs_intersections = gdf_subs_merged.loc[ endpts_sub['sub_id'].dropna().unique() ]

    # 4a. identify lines without endpoints (for removal)
    lines_not_found = endpts_merged[
        (endpts_merged.sub_id.isna()) & (endpts_merged.pole_id.isna())
    ].line_id.unique()

    # 4b. keep only lines with identified endpoints
    endpts_merged = endpts_merged[ ~endpts_merged.line_id.isin(lines_not_found) ]

    # 4c. obj_id should have either a susbstation/plant id or a pole/tower id
    endpts_merged["obj_id"] = endpts_merged["sub_id"].fillna(endpts_merged["pole_id"])
    endpts_merged.drop(columns={'sub_id', 'pole_id'}, inplace=True)

    # 4d. remove from gdf_pole_intersections any poles that are not in the obj_id column
    gdf_pole_intersections = gdf_pole_intersections.loc[
        gdf_pole_intersections.index.isin(endpts_merged.obj_id.unique())
    ]

    # 4e. remove from gdf_subs_intersections any substations that are not in the obj_id column
    gdf_subs_intersections = gdf_subs_intersections.loc[
        gdf_subs_intersections.index.isin(endpts_merged.obj_id.unique())
    ]

    # 4f. remove duplicated lines/poles
    endpts_merged = endpts_merged[
        ~endpts_merged.duplicated(subset=["line_id", "pos"], keep="first")
    ]

    # 5. pivot or group to see, for each line_id, which substation and which pole it hits
    #    for example, a wide table:
    connections = endpts_merged.pivot(
        index=["line_id"], columns="pos", values=["obj_id"]
    )
    # swap the levels of the columns
    connections.columns = connections.columns.swaplevel(0, 1)
    connections.index = pd.MultiIndex.from_tuples(
        connections.index,
        names=['element','id']
    )
    connections = connections.droplevel(level=1,axis=1)

    # 6. augment the lines dataframe from OSM with the identified connections
    #    drop lines with no identified endpoints
    gdf_lines_augmented = gdf_osm_lines.merge(
        connections, left_index=True, right_index=True, how='inner'
    )
    gdf_lines_augmented = gdf_lines_augmented.join(gdf_lines_augmented.geometry.apply(_endpoint_coords))

    return gdf_lines_augmented, gdf_pole_intersections, gdf_subs_intersections

def identify_line_crossovers(gdf_lines_augmented, gdf_pole_intersections, gdf_subs_intersections):

    # Choose a suitable projected CRS for distance in meters (e.g., Web Mercator)
    projected_crs = 'EPSG:3857'

    # Step 1: Rename pole geometry column for clarity
    gdf_poles_simple = (
        gdf_pole_intersections[['pole_id', 'geometry']].rename(columns={'pole_id': 'node_id'})
    ).copy()
    gdf_poles_simple['pole_geom'] = gdf_poles_simple.geometry

    gdf_subs_simple = (
        gdf_subs_intersections[['sub_id', 'geometry']].rename(columns={'sub_id': 'node_id'})
    ).copy()
    gdf_subs_simple['pole_geom'] = gdf_subs_simple.geometry

    gdf_simple = pd.concat([gdf_poles_simple, gdf_subs_simple], axis = 0)

    # Step 2: Spatial join to get all line–pole intersection candidates
    joined = gpd.sjoin(
        gdf_lines_augmented[['geometry', 'start', 'end']],
        gdf_simple.reset_index(drop=True),
        how='inner',
        predicate='intersects'
    ).drop(columns='index_right')

    # Step 3: Define a helper to detect endpoint matches
    def is_endpoint(start, end, node_id):
        return start == node_id or end == node_id

    # Step 4: Flag and filter out endpoint intersections
    joined['is_endpoint'] = joined.apply(
        lambda row: is_endpoint(row.start, row.end, row.node_id),
        axis=1
    )


    # Lines passing through poles in their interior
    lines_through_poles = joined.loc[~joined['is_endpoint']].copy()

    # Step 5: Summarize which poles lie along each line
    crossing_summary = (
        lines_through_poles
        .groupby(level=[0,1])['node_id']
        .agg(list)
        .rename('interior_poles')
        .to_frame()
    )

    # Step 6: Split lines at interior pole points into subpaths
    # Prepare a lookup of pole geometries by ID
    pole_geom_dict = gdf_simple.set_index('node_id')['pole_geom'].to_dict()
    # reverse lookup by WKT for quick matching
    wkt_to_pid = {geom.wkt: pid for pid, geom in pole_geom_dict.items()}

    split_records = []
    subway_id = 1
    for idx, row in crossing_summary.iterrows():
        orig = gdf_lines_augmented.loc[idx]
        line_geom = orig.geometry
        orig_start_pt, orig_end_pt = line_geom.boundary.geoms
        orig_start_id = orig['start']
        orig_end_id = orig['end']
        pts = []
        for pid in row['interior_poles']:
            geom = pole_geom_dict[pid]
            if isinstance(geom, Point):
                pts.append(geom)
            elif isinstance(geom, (Polygon, MultiPolygon)):
                # use polygon centroid and snap to nearest point on line
                centroid = geom.centroid
                sl = shortest_line(centroid, line_geom)
                result = split(line_geom, sl)
                segments = [g for g in result.geoms if g.geom_type in ('LineString', 'MultiLineString')]
                line_geom = linemerge( segments )

                pts.append(segments[0].boundary.geoms[0])
                pts.append(segments[0].boundary.geoms[1])
                wkt_to_pid[segments[0].boundary.geoms[0].wkt] = pid
                wkt_to_pid[segments[0].boundary.geoms[1].wkt] = pid
                

        splitter = MultiPoint(pts)
        result = split(line_geom, splitter)

        # Normalize to iterable of LineString segments
        if isinstance(result, GeometryCollection):
            segments = [geom for geom in result.geoms if geom.geom_type in ('LineString', 'MultiLineString')]
        else:
            segments = list(result)
        # replicate attributes for each segment
        attrs = orig.drop('geometry')

        for seg in segments:
            rec = attrs.copy()
            rec['geometry'] = seg
            # determine new start/end points of subsegment
            seg_start, seg_end = seg.boundary.geoms
            # assign start ID
            if seg_start.equals(orig_start_pt):
                rec['start'] = orig_start_id
            else:
                rec['start'] = wkt_to_pid.get(seg_start.wkt, -1)
            # assign end ID
            if seg_end.equals(orig_end_pt):
                rec['end'] = orig_end_id
            else:
                rec['end'] = wkt_to_pid.get(seg_end.wkt, -1)
            lvl0, _ = rec.name
            rec['member_id'] = rec.name
            rec.name = ( 'sub_' + lvl0, subway_id)
            subway_id += 1
            split_records.append(rec)

    # Build GeoDataFrame of split segments
    if split_records:
        gdf_lines_split = gpd.GeoDataFrame(split_records, crs=gdf_lines_augmented.crs)
    else:
        gdf_lines_split = gpd.GeoDataFrame(columns=gdf_lines_augmented.columns, crs=gdf_lines_augmented.crs)


    # Step 7: Combine split segments with lines that had no interior poles
    lines_to_split_idx = list(crossing_summary.index)
    # Drop using original index (before prefix), ensure alignment
    gdf_non_split = gdf_lines_augmented.drop(index=lines_to_split_idx)
    gdf_non_split['member_id'] = gdf_non_split.index

    # Final GeoDataFrame: each subpath or untouched line as separate row
    gdf_lines_final = pd.concat([gdf_non_split, gdf_lines_split], ignore_index=False)

    # Step 8.0: Compute length of each subsegment in meters
    # Ensure geometry is in projected CRS (meters)
    # Choose a suitable projected CRS for distance in meters (e.g., Web Mercator)
    tmp = gdf_lines_final.to_crs(projected_crs)
    gdf_lines_final['length_m'] = tmp.geometry.length

    return gdf_lines_final

def filter_nodes(gdf_lines_final, gdf_nodes_all):

    # 1. Get unique IDs from 'start' and 'end' columns
    unique_ids = pd.Index(
        pd.concat([gdf_lines_final['start'], gdf_lines_final['end']])
        .unique()
    )
    # --- assume unique_ids is your Index of 2‐tuples ---
    # if it isn’t already a MultiIndex, make it one:
    if not isinstance(unique_ids, pd.MultiIndex):
        unique_ids = pd.MultiIndex.from_tuples(
            unique_ids,
            names=['element','id']
        )

    gdf_nodes_final = gdf_nodes_all[ gdf_nodes_all.index.isin(unique_ids) ]
    return gdf_nodes_final

def filter_transformers(gdf_nodes_final, gdf_transformers):
    _gdf = gdf_nodes_final.copy()
    _gdf['node_id'] = _gdf.index
    _gdf = _gdf.reset_index(drop=True)
    gdf_transformers_final = (
        gpd.sjoin(gdf_transformers, _gdf[["node_id", "geometry"]], how="inner", predicate="within")
        .drop(columns="index_right")
        .drop_duplicates(subset=["transformer_id", "node_id"])
        .drop(columns="transformer_id")
    )
    return gdf_transformers_final