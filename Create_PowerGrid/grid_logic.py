"""Pure, PowerFactory-independent helpers used while building a PowerFactory
network from Create_grid.py: line-feature parsing (circuits/cables/wires),
name cleanup, and voltage-based wire-count corrections.

Extracted from Create_PowerGrid/Create_grid.py during the
case_study refactor. No `import powerfactory` here on purpose - so this
module (and its tests) never need a live PowerFactory session. check_cables()
was deliberately not ported: verified dead code (never called anywhere in
Create_grid.py) with a pre-existing bug (always returned an empty list, even
on its success path).
"""
import re

import pandas as pd
from loguru import logger


def clean_str(name: str) -> str:
    """PowerFactory-safe object name: only letters/digits/underscore/&,
    and never starting with a digit."""
    name = re.sub(r'[^a-zA-Z0-9_&]', '_', name)
    if name and name[0].isdigit():
        name = "N_" + name
    return name


def parse_numbers(row) -> list:
    """Numeric values found in row, deduplicated and sorted descending."""
    if row is not None and row != '' and row != [] and pd.notna(row):
        numbers = re.findall(r"[-+]?\d*\.\d+|\d+", row)
        values = [float(num) for num in numbers]
    else:
        values = []
    unique_values = list(dict.fromkeys(values))
    unique_values.sort(reverse=True)
    return unique_values


def parse_numbers_all(row) -> list:
    """Numeric values found in row, sorted descending, duplicates kept."""
    if row is not None and row != '' and row != [] and pd.notna(row):
        numbers = re.findall(r"[-+]?\d*\.\d+|\d+", row)
        values = [float(num) for num in numbers]
    else:
        values = []
    values = list(values)
    values.sort(reverse=True)
    return values


def check_field(value) -> str:
    """Classify a raw field value as 'NaN'/'Empty'/'Number'/'String'/'Other'."""
    if pd.isna(value):
        return 'NaN'
    elif isinstance(value, str) and value.strip() == '':
        return 'Empty'
    elif isinstance(value, str):
        try:
            int(value)
            return 'Number'
        except ValueError:
            return 'String'
    elif isinstance(value, (int, float)):
        return 'Number'
    else:
        return 'Other'


def check_wires(value) -> tuple:
    """Split a ';'-separated wires field into (wire_nums, values). Returns
    [] for missing/non-string input."""
    if pd.isna(value) or not isinstance(value, str):
        return []
    values = [item.strip() for item in value.split(';') if item.strip()]
    wire_nums = []
    for v in values:
        match v:
            case 'single':
                wire_nums.append(1)
            case 'double':
                wire_nums.append(2)
            case 'triple':
                wire_nums.append(3)
            case 'quad':
                wire_nums.append(4)
            case _:
                wire_nums.append(1)
                logger.warning(f"Wires set to single: {v}")
    return wire_nums, values


def wire2num(wire) -> int:
    """Convert a wire descriptor to a wire count, defaulting to 1."""
    match wire:
        case 'single' | 'Single' | 'singles':
            return 1
        case 'double':
            return 2
        case 'triple':
            return 3
        case 'quad':
            return 4
        case _:
            logger.warning(f"Wires set to 1, current value for wires: {wire}")
            return 1


def wires_check_vs_V(wires: list, voltage_per_circuit: list) -> list:
    """Force at least quad wires at 765kV and at least triple at 500kV -
    physical minimums for those voltage classes."""
    for i in range(len(wires)):
        if voltage_per_circuit[i] == 765:
            wires[i] = 'quad'
        elif voltage_per_circuit[i] == 500:
            if wires[i] not in ['double', 'triple', 'quad']:
                wires[i] = 'triple'
    return wires


def compute_line_circuit_features(voltage_field, circuits_field, cables_field, wires_field, vmin: float) -> tuple:
    """Circuits/cables/wires per voltage level (above vmin) for one line row,
    from OSM-style 'circuits'/'cables'/'wires' fields (each either
    missing, a bare number, or a ';'-separated descriptor string) plus the
    line's own VOLTAGE field. One entry per distinct voltage level in
    voltage_field that is > vmin (repeated voltage levels count as separate
    parallel circuits at that level).

    Ported from Create_grid.py's inline `match (circuits_status, cables_status,
    wires_status)` cascade (verified against the full original file before
    extraction) - same priority order (circuits-per-voltage first, then
    cables, then wires), same defaults (1 circuit / 3 cables per circuit /
    single wire) when every field is missing.
    """
    voltage_per_circuit = parse_numbers_all(voltage_field)
    voltage_per_circuit = [v for v in voltage_per_circuit if v > vmin]
    v_line = parse_numbers(voltage_field)
    v_line = [v for v in v_line if v > vmin]
    num_voltages = len(v_line)
    num_circuits_v = len(voltage_per_circuit)

    circuits_status = check_field(circuits_field)
    cables_status = check_field(cables_field)
    wires_status = check_field(wires_field)

    circuits = [0] * num_voltages
    wires = [''] * num_voltages
    cables = [0] * num_voltages

    if circuits_status == 'String':
        circuit_values = parse_numbers_all(circuits_field)
        for i_v in range(num_voltages):
            circuits[i_v] = max(int(circuit_values[i_v]), 1) if i_v < len(circuit_values) else 1
    elif circuits_status == 'Number':
        for i_v in range(num_voltages):
            if num_voltages == 1:
                circuits[i_v] = int(circuits_field)
            else:
                circuits[i_v] = len([v for v in voltage_per_circuit if v == v_line[i_v]])

    match (circuits_status, cables_status, wires_status):
        case ('NaN', 'NaN', 'NaN'):
            for i_v in range(num_voltages):
                if num_circuits_v > 1 and num_voltages == 1:
                    circuits[i_v] = int(num_circuits_v)
                elif num_circuits_v > 1 and num_voltages > 1:
                    circuits[i_v] = len([v for v in voltage_per_circuit if v == v_line[i_v]])
                else:
                    circuits[i_v] = 1
                wires[i_v] = 'single'
                cables[i_v] = circuits[i_v] * 3
        case ('NaN', 'Number', 'String'):
            cables_p = int(cables_field)
            wire_nums, wires_p = check_wires(wires_field)
            num_circ_wires = len(wire_nums)
            num_circ_cables = int(cables_p / (3 * wire_nums[0]))
            for i_v in range(num_voltages):
                if num_circuits_v > 1 and num_voltages == 1:
                    circuits[i_v] = int(num_circuits_v)
                elif num_circuits_v > 1 and num_voltages > 1:
                    circuits[i_v] = len([v for v in voltage_per_circuit if v == v_line[i_v]])
                elif num_circ_cables >= 1:
                    circuits[i_v] = num_circ_cables
                elif num_circ_wires >= 1:
                    circuits[i_v] = num_circ_wires
                else:
                    circuits[i_v] = 1
                wires[i_v] = wires_p[i_v] if i_v < num_circ_wires else wires_p[0]
                cables[i_v] = circuits[i_v] * 3
        case ('NaN', 'NaN', 'String'):
            wire_nums, wires_p = check_wires(wires_field)
            for i_v in range(num_voltages):
                if num_circuits_v > 1 and num_voltages == 1:
                    circuits[i_v] = int(num_circuits_v)
                elif num_circuits_v > 1 and num_voltages > 1:
                    circuits[i_v] = len([v for v in voltage_per_circuit if v == v_line[i_v]])
                else:
                    circuits[i_v] = 1
                wires[i_v] = wires_p[i_v] if i_v < len(wire_nums) else wires_p[0]
                cables[i_v] = circuits[i_v] * 3
        case ('Number', 'NaN', 'String'):
            wire_nums, wires_p = check_wires(wires_field)
            for i_v in range(num_voltages):
                wires[i_v] = wires_p[i_v] if i_v < len(wire_nums) else wires_p[0]
                cables[i_v] = circuits[i_v] * 3 * (wire_nums[i_v] if i_v < len(wire_nums) else wire_nums[0])
        case ('Number', 'Number', 'NaN') | ('Number', 'Number', 'String'):
            cables_p = int(cables_field)
            for i_v in range(num_voltages):
                cables[i_v] = cables_p
                if wires_status == 'String':
                    wire_nums, wires_p = check_wires(wires_field)
                    wires[i_v] = wires_p[i_v] if i_v < len(wire_nums) else wires_p[0]
                else:
                    wires[i_v] = 'single'
        case ('Number', 'NaN', 'NaN'):
            for i_v in range(num_voltages):
                cables[i_v] = circuits[i_v] * 3
                wires[i_v] = 'single'
        case ('NaN', 'Number', 'NaN'):
            cables_p = int(cables_field)
            for i_v in range(num_voltages):
                if num_circuits_v > 1 and num_voltages == 1:
                    circuits[i_v] = int(num_circuits_v)
                elif num_circuits_v > 1 and num_voltages > 1:
                    circuits[i_v] = len([v for v in voltage_per_circuit if v == v_line[i_v]])
                else:
                    circuits[i_v] = 1
                cables[i_v] = cables_p
                wires[i_v] = 'single'
        case _:
            circuits[0] = circuits[0] or 1
            for i_v in range(num_voltages):
                cables[i_v] = cables[i_v] or circuits[i_v] * 3
                wires[i_v] = wires[i_v] or 'single'
            logger.warning(
                f"Unhandled circuits/cables/wires combination: {circuits_status}/{cables_status}/{wires_status}"
            )

    if not voltage_per_circuit and not v_line:
        return [1], [3], ['single']

    wires = wires_check_vs_V(wires, v_line)
    return circuits, cables, wires


def select_substation_voltage_levels(voltage_field, vmin: float) -> list:
    """Voltage levels (kV) in a substation's VOLTAGE field that are >= vmin,
    one PowerFactory bus per level (duplicates preserved - see parse_numbers'
    docstring: they represent distinct physical levels sharing a voltage)."""
    return [v for v in parse_numbers(voltage_field) if v >= vmin]


def count_matching_transformers(transformers_at_node, v_prim: float, v_sec: float) -> int:
    """How many rows of transformers_at_node (VOLTAGE_PRIMARY/VOLTAGE_SECONDARY,
    in volts) match a given primary/secondary voltage pair (in kV, converted
    to volts for comparison) - the transformer count backing a
    2W bus pair, used to set an ElmTr2's ntnum (number in parallel)."""
    v_prim_v = v_prim * 1000
    v_sec_v = v_sec * 1000
    matches = transformers_at_node[
        (transformers_at_node['VOLTAGE_PRIMARY'] == v_prim_v) & (transformers_at_node['VOLTAGE_SECONDARY'] == v_sec_v)
    ]
    return len(matches)


def select_generator_model(fuel_type: str, gen_models: pd.DataFrame) -> tuple:
    """(TypeModel, gtype) for a generator's fuel type, defaulting to
    ('ElmSym', 'othg') - a generic synchronous machine - for an
    unrecognized fuel type, instead of raising."""
    match = gen_models.loc[gen_models['fuel_type'] == fuel_type]
    if match.empty:
        logger.warning(f"No generator model found for fuel type {fuel_type}, defaulting to ElmSym/othg")
        return 'ElmSym', 'othg'
    return match['TypeModel'].values[0], match['gtype'].values[0]


def select_line_type(cond_df: pd.DataFrame, tow_df: pd.DataFrame, v_nom: float, circuits: int, wires_num: int) -> tuple:
    """Tower type (TypTow loc_name) for a line of nominal voltage v_nom with
    `circuits` circuits and `wires_num` conductors per phase (OSM `wires` tag).

    1. Conductor: a phase conductor of that voltage whose bundle size
       (TypCon 'e:ncsub') equals wires_num; if the table has no such variant,
       the typical conductor of the voltage level (its first phase conductor),
       i.e. the representative bundle assumed for that voltage level.
    2. Tower: a tower of that voltage and number of circuits (at most 2) that
       carries that conductor; otherwise any tower of that voltage and number
       of circuits (its own typical conductor).

    Returns (tower_name or None, conductor_name or None, used_typical: bool).
    """
    v = str(int(v_nom))
    if cond_df is None or cond_df.empty or tow_df is None or tow_df.empty:
        return None, None, True
    names = cond_df['loc_name'].astype(str).str.strip()
    phase = cond_df[names.str.contains(f"_{v}kV", regex=False) & ~cond_df['desc'].astype(str).str.contains('OPGW')]
    phase_names = phase['loc_name'].astype(str).str.strip()
    exact = phase_names[phase['e:ncsub'] == wires_num].tolist()
    used_typical = not exact
    cond_name = exact[0] if exact else (phase_names.iloc[0] if len(phase_names) else None)

    n_cir = min(max(int(circuits), 1), 2)
    tow_names = tow_df['loc_name'].astype(str).str.strip()
    by_v_c = tow_df[tow_names.str.contains(f"_{v}kV", regex=False) & (tow_df['nlcir'] == n_cir)]
    if cond_name is not None:
        with_cond = by_v_c[by_v_c['pcond_c'].astype(str).str.contains(cond_name, regex=False)]
        if not with_cond.empty:
            return str(with_cond['loc_name'].iloc[0]).strip(), cond_name, used_typical
    if not by_v_c.empty:
        return str(by_v_c['loc_name'].iloc[0]).strip(), cond_name, True
    return None, cond_name, True
