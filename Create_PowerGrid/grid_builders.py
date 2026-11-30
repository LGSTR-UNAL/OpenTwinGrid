"""PowerFactory-object-creation functions for building a network from the
common Nodes/Lines/Transformers/Generators/Loads schema (see
Create_PowerGrid/schema.py), one function per element phase.

No unconditional `import powerfactory` here - every PowerFactory context
object (app/Net/library/Owner_folder/Area_folder) is passed in as a plain
parameter, so this module can be imported (and each function's pure
sub-logic, factored into grid_logic.py, unit-tested) without a live
PowerFactory session. The PowerFactory-calling code in each function reuses
the exact CreateObject/SetAttribute/GetChildren calls already working in the
pre-refactor Create_grid.py (verified by reading the full original file
before writing this module) - manual verification against a live session is
still required (see Create_PowerGrid/pf_smoke_test.py).
"""
import numpy as np
import pandas as pd
from loguru import logger

from Create_PowerGrid.grid_logic import clean_str, compute_line_circuit_features, parse_numbers, select_substation_voltage_levels


def build_sites(Net, Area_folder, nodes_df: pd.DataFrame, vmin: float, geo_flag: bool = True) -> pd.DataFrame:
    """Create one ElmSite per node, one ElmSubstat+ElmTerm bus per voltage
    level >= vmin. Returns Nodes_data_find (indexed by 'ST_<NODE_ID>'),
    reused by every later build_* phase to look a node's Site back up.
    """
    nodes_data_find = pd.DataFrame(columns=['NAME', 'GROUP_ID', 'SITE_OBJ'])
    for _, row in nodes_df.iterrows():
        site_name = 'SS_' + clean_str(str(row['NAME']))
        site = Net.CreateObject('ElmSite', site_name)
        site.for_name = 'ST_' + str(row['NODE_ID'])
        if geo_flag:
            site.GPSlat = float(row['LAT'])
            site.GPSlon = float(row['LON'])
        nodes_data_find.loc[site.for_name] = {'NAME': site.loc_name, 'GROUP_ID': site.for_name, 'SITE_OBJ': site}

        v_levels = select_substation_voltage_levels(row.get('VOLTAGE', row.get('VOLTAGE_KV')), vmin)
        if not v_levels:
            logger.warning(f"No voltage level >= {vmin} kV in substation {row['NAME']} (NODE_ID {row['NODE_ID']})")
            continue

        puma_area = Area_folder.GetContents(row.get('AREA', ''))
        for v_nom in v_levels:
            term_name = f"{clean_str(str(row['NAME']))}_{site.for_name}_{v_nom}"
            sub = site.CreateObject('ElmSubstat', term_name)
            if geo_flag:
                sub.GPSlat = float(row['LAT'])
                sub.GPSlon = float(row['LON'])
            if puma_area:
                sub.pArea = puma_area[0]
            bus = sub.CreateObject('ElmTerm', term_name)
            bus.uknom = v_nom if v_nom != 0 else 1
    return nodes_data_find


from Create_PowerGrid.grid_logic import count_matching_transformers


def build_transformers(Site, bus_hv, bus_lv, transformers_df: pd.DataFrame, node_id, tr2w, create2WTransformer) -> None:
    """Create one 2W transformer between bus_hv/bus_lv (via the existing
    create2WTransformer(), unchanged), set ntnum to however many real
    transformers actually connect those two voltage levels at this node - 0
    if none are found (logged, not created with a fabricated count).
    """
    trf = create2WTransformer(Site, bus_hv, bus_lv, tr2w)
    transformers_at_node = transformers_df[transformers_df['NODE_ID'] == node_id]
    n_real = count_matching_transformers(transformers_at_node, bus_hv.uknom, bus_lv.uknom)
    if n_real == 0:
        logger.warning(f"No matching transformer count found for {Site.loc_name} ({bus_hv.uknom}/{bus_lv.uknom} kV)")
    else:
        trf.ntnum = n_real


def build_lines(Net, library, Nodes_data_find, lines_df: pd.DataFrame, owners_df, owner_folder, cond_df, tow_df,
                vmin: float, create_line, find_sub, find_bus, create_cubSW, find_owner, tol_node: float = 0.02) -> None:
    """Create one ElmLne per voltage level on each line (via the existing
    create_line(), unchanged - tower/conductor lookup already lives inside
    it), wiring both ends to the nearest-voltage bus at each endpoint site.

    v_line (the per-line list of distinct voltage levels above vmin) is
    derived the same way as the original Create_grid.py loop (Create_grid.py
    ~line 1004-1005: `parse_numbers(Lines.iloc[i]['VOLTAGE'])` filtered by
    Vmin) and the same way compute_line_circuit_features() derives it
    internally - not from the common schema's single-valued VOLTAGE_KV
    column, which only carries one nominal voltage per row and would silently
    drop every line whose VOLTAGE field lists multiple circuit voltage
    levels.
    """
    for _, row in lines_df.iterrows():
        if row['FROM_NODE'] == row['TO_NODE']:
            logger.warning(f"Line with same source and sink: {row['NAME']}")
            continue

        circuits, cables, wires = compute_line_circuit_features(
            voltage_field=row['VOLTAGE'], circuits_field=row.get('circuits'),
            cables_field=row.get('cables'), wires_field=row.get('wires'), vmin=vmin,
        )
        v_line = [v for v in parse_numbers(row['VOLTAGE']) if v > vmin]
        if not v_line:
            continue

        owner_l = find_owner(row['OWNER'], owners_df, owner_folder)
        owner = owner_l[0] if owner_l else []

        coord_str = str(row['geometry']).replace("LINESTRING (", "").replace(")", "")
        coords_pairs = coord_str.split(", ")
        # create_line() (unchanged) calls coordinates.tolist() - needs a
        # numpy array, not a plain list, matching the original Create_grid.py
        # loop's own `coordinates = np.array(coordinates)` right before the
        # create_line() call.
        coordinates = np.array([tuple(map(float, pair.split()))[::-1] for pair in coords_pairs])

        src_subs = find_sub(row, 'FROM_NODE', Nodes_data_find)
        sink_subs = find_sub(row, 'TO_NODE', Nodes_data_find)

        for k, v_nom in enumerate(v_line):
            lname = f"L_{clean_str(str(row['NAME']))}_{row['LINE_ID']}_{int(v_nom)}"
            line_feature = [circuits[k], cables[k], wires[k]]
            line = create_line(Net, library, lname, f"L{row['LINE_ID']}_{k}", coordinates, row['LENGTH_M'] / 1000,
                                line_feature, v_nom, tow_df, owner)
            bus_src = find_bus(src_subs, v_nom, tol_node)
            bus_sink = find_bus(sink_subs, v_nom, tol_node)
            if bus_src is None or bus_sink is None:
                logger.warning(f"Endpoint bus not found for line {lname}, skipping cubicle wiring")
                continue
            line.bus1 = create_cubSW(bus_src, line.loc_name)
            line.bus2 = create_cubSW(bus_sink, line.loc_name)


def build_generators(Net, Nodes_data_find, generators_df: pd.DataFrame, sym_df, vgen: float, create_gen,
                     tr2w=None, create2WTransformer=None) -> list:
    """Create one generator per row of generators_df (common schema:
    NODE_ID/NAME/FUEL_TYPE/CAPACITY_MW/LAT/LON/geometry).

    Each unit gets its own terminal at vgen (new ElmSubstat 'G_SS_<vgen>' in its
    site) and, when create2WTransformer is given, a step-up transformer from the
    lowest-voltage network bus of the site to that terminal, with as many parallel
    units as needed for the generator rating (same scheme as the model of the OTG
    paper). Without a step-up transformer the generator would be islanded.
    """
    created = []
    gen_subs = {}
    for _, row in generators_df.iterrows():
        site_key = 'ST_' + str(row['NODE_ID'])
        if site_key not in Nodes_data_find.index:
            logger.warning(f"Generator node not found: {row['NODE_ID']} ({row['NAME']})")
            continue
        site = Nodes_data_find.loc[site_key, 'SITE_OBJ']
        net_buses = []
        for sub in site.GetChildren(0, '*.ElmSubstat'):
            terms = sub.GetChildren(0, '*.ElmTerm')
            if terms and terms[0].uknom != vgen:
                net_buses.append(terms[0])
        if site_key not in gen_subs:
            gen_subs[site_key] = [site.CreateObject('ElmSubstat', f'G_SS_{vgen}'), 0]
        sub_gen, k = gen_subs[site_key]
        bus_gen = sub_gen.CreateObject('ElmTerm', f'G_SS_{vgen}_{k}')
        bus_gen.uknom = vgen
        gen_subs[site_key][1] += 1
        gen = create_gen(Net, bus_gen, pd.DataFrame(row).T, sym_df, vgen)
        created.append(gen)
        if create2WTransformer is None:
            continue
        if not net_buses:
            logger.warning(f"No network bus at site {site.loc_name}: generator {row['NAME']} not connected")
            continue
        bus_hv = min(net_buses, key=lambda t: t.uknom)
        trf = create2WTransformer(site, bus_hv, bus_gen, tr2w, gen.loc_name)
        typ = getattr(trf, 'typ_id', None)
        strn = float(getattr(typ, 'strn', 0) or 0) if typ else 0
        s_gen = float(row['CAPACITY_MW'] or 0)
        trf.ntnum = int(max(1, np.ceil(s_gen / strn))) if strn > 0 else 1
    logger.info(f"Generators created: {len(created)}/{len(generators_df)}")
    return created


def build_loads(Nodes_data_find, loads_df: pd.DataFrame, create_cubSW) -> list:
    """Create one ElmLod per row of loads_df (NODE_ID/CAPACITY_MW/
    POWER_FACTOR), at the lowest-voltage bus of that node's site.

    Fixes a pre-existing bug: the original create_loads() hardcoded
    P_load=0 for every load regardless of input data - it never read a
    capacity value from anywhere. This reads CAPACITY_MW/POWER_FACTOR per
    NODE_ID from the common Loads schema osm_loader produces.
    """
    created = []
    for _, row in loads_df.iterrows():
        site_key = 'ST_' + str(row['NODE_ID'])
        if site_key not in Nodes_data_find.index:
            logger.warning(f"Load node not found: {row['NODE_ID']}")
            continue
        site = Nodes_data_find.loc[site_key, 'SITE_OBJ']
        subs = site.GetChildren(0, '*.ElmSubStat')
        if not subs:
            logger.warning(f"No bus found in Substation {site.loc_name} for load {row['NODE_ID']}")
            continue

        voltages = [sub.GetChildren(0, '*.ElmTerm')[0].uknom for sub in subs if sub.GetChildren(0, '*.ElmTerm')]
        if not voltages:
            logger.warning(f"No bus found in Substation {site.loc_name} for load {row['NODE_ID']}")
            continue
        idx_min = voltages.index(min(voltages))
        bus_ld = subs[idx_min].GetChildren(0, '*.ElmTerm')[0]

        p_load = float(row['CAPACITY_MW'])
        fp_load = float(row['POWER_FACTOR'])
        load = subs[idx_min].CreateObject('ElmLod', 'Ld_' + site.loc_name)
        load.for_name = str(site.for_name).replace('ST', 'LD')
        load.plini = p_load
        load.qlini = p_load * np.tan(np.arccos(fp_load))
        load.bus1 = create_cubSW(bus_ld, load.loc_name)
        created.append(load)
    logger.info(f"Loads created: {len(created)}")
    return created


def build_manual_lines(Net, library, Nodes_data_find, manual_df: pd.DataFrame, find_bus, create_cubSW, tol_node: float = 0.02) -> list:
    """Lines added by hand to close gaps of the OSM topology (data/elements/ManualLines_<case>.csv:
    NAME, FROM_NODE, TO_NODE, VOLTAGE_KV, LENGTH_KM, TOWER_TYPE)."""
    created = []
    for _, r in manual_df.iterrows():
        ends = []
        for node in (r['FROM_NODE'], r['TO_NODE']):
            key = 'ST_' + str(node)
            if key not in Nodes_data_find.index:
                break
            subs = Nodes_data_find.loc[key, 'SITE_OBJ'].GetChildren(0, '*.ElmSubstat')
            ends.append(find_bus(subs, float(r['VOLTAGE_KV']), tol_node))
        if len(ends) != 2 or None in ends:
            logger.warning(f"Manual line {r['NAME']}: endpoint not found")
            continue
        line = Net.CreateObject('ElmLne', 'LM_' + str(r['NAME']))
        line.for_name = 'LM_' + str(r['NAME'])
        typ = library.GetContents(str(r['TOWER_TYPE']), True)
        if typ:
            line.typ_id = typ[0]
            line.nlnum = int(getattr(typ[0], 'nlcir', 1) or 1)
        line.uknom = float(r['VOLTAGE_KV'])
        line.dline = float(r['LENGTH_KM'])
        line.bus1 = create_cubSW(ends[0], line.loc_name)
        line.bus2 = create_cubSW(ends[1], line.loc_name)
        created.append(line)
    logger.info(f"Manual lines created: {len(created)}/{len(manual_df)}")
    return created


def build_external_grids(Nodes_data_find, xnet_df: pd.DataFrame, find_bus, create_cubSW, tol_node: float = 0.02) -> list:
    """External grids at boundary nodes (data/elements/ExternalGrids_<case>.csv: NODE_ID, VOLTAGE_KV, NAME),
    voltage-controlled (PV) with zero scheduled interchange; PowerFactory selects the reference."""
    created = []
    for _, r in xnet_df.iterrows():
        key = 'ST_' + str(r['NODE_ID'])
        if key not in Nodes_data_find.index:
            logger.warning(f"External grid node not found: {r['NODE_ID']}")
            continue
        site = Nodes_data_find.loc[key, 'SITE_OBJ']
        bus = find_bus(site.GetChildren(0, '*.ElmSubstat'), float(r['VOLTAGE_KV']), tol_node)
        if bus is None:
            logger.warning(f"External grid {r['NAME']}: bus at {r['VOLTAGE_KV']} kV not found")
            continue
        xnet = bus.GetParent().CreateObject('ElmXnet', 'External Grid')
        xnet.bustp = 'PV'
        xnet.pgini = 0.0
        xnet.bus1 = create_cubSW(bus, xnet.loc_name)
        created.append(xnet)
    logger.info(f"External grids created: {len(created)}/{len(xnet_df)}")
    return created
