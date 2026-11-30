# Create_PowerGrid — PowerFactory model construction

Builds a DIgSILENT PowerFactory model from the CSV network exported by the OSM pipeline.

```bash
py -3.10 Create_PowerGrid/Create_grid.py DE OTG_DE     # <case: DE | PJM> <project name>
```

**Warning:** a PowerFactory project with the given name is deleted and re-created.

## Modules

| Module | Role | Needs PowerFactory |
|---|---|---|
| `Create_grid.py` | Entry point: opens PowerFactory, creates the equipment library and all elements | yes |
| `case_study.py` | Paths and options of each case study (`DE`, `PJM`) | no |
| `loaders.py` | `osm_loader`: reads the OSM export into the common schema; computes loads | no |
| `schema.py` | Common schema of nodes, lines, transformers, generators and loads | no |
| `grid_logic.py` | Pure logic: circuits/cables/wires parsing, line-type selection, voltage levels | no |
| `grid_builders.py` | Element creation (sites, transformers, lines, loads, generators) | yes (objects passed in) |
| `functions_grid.py` | Creation of the equipment library from the tables in `data/elements/` | yes |
| `dispatch.py` | Generation dispatch that balances the load (`compute_dispatch` is pure Python) | yes, to apply it |
| `pf_smoke_test.py` | Manual end-to-end check with a small synthetic network | yes |

## Inputs

`data/processed/OSM/<case>/`: `nodes.csv`, `lines.csv`, `transformers.csv`, `generators.csv`,
`demand.csv` (Zenodo or `notebooks/1.05.*`).

`data/elements/`: `TypTow*.csv` (tower geometries), `TypCon*.csv` (conductors), `TypTr2.csv`,
`TypTr3.csv`, `TypSym.csv`, `TypLod.csv`, `TypLne.csv`, `Owners.csv`, area tables.

## Modeling assumptions

- **Substations**: one PowerFactory site per OSM node, one busbar per voltage level ≥ 99 kV.
  Sites with two or three voltage levels get two-winding transformers between them, with
  typical parameters (`TypTr2.csv`).
- **Lines**: tower of the voltage level and number of circuits (OSM `circuits`; one circuit if
  untagged; at most double-circuit towers). The OSM `wires` tag selects the conductor bundle when
  `TypCon` has that variant; otherwise the typical bundle of the voltage level is used
  (100–161 kV: 1×Flicker 477 kcmil; 230 kV: 2×Parakeet 556.5 kcmil; 500 kV: 4×Peacock 605 kcmil,
  0.40 m bundle spacing, in the DE tables). PowerFactory computes R, X and B from the geometry.
  The log reports how many lines used the typical bundle and how many had no type.
- **Generators**: one unit per eGRID generator, connected to its own 16.5 kV terminal and a
  step-up transformer from the lowest-voltage busbar of the site (parallel units according to
  the rating). Synchronous-machine types are generated from the eGRID capacities
  (`data/interim/TypSym_<case>.csv`); solar, wind and storage are static generators.
- **Loads**: PUMA demand of the peak hour of `demand.csv` distributed by node load share
  (`LOAD_PERCENT`), power factor 0.95. Boundary nodes outside the balancing authority get no load.
- **Manual topology fixes** (optional, per case): `data/elements/ManualLines_<case>.csv` adds lines
  missing in OSM (for DE: a 230 kV gap in the Lilesville corridor, the tower–substation link at
  Rockingham and two 500 kV lines that close the northern ring), and
  `data/elements/ExternalGrids_<case>.csv` places external grids (PV, zero scheduled interchange)
  at boundary nodes. With them the DE build reproduces the network of the paper (DFAX of the
  monitored lines within 0.08 percentage points for the same sink).
- **Dispatch**: generators are created with zero set-point. `dispatch.py` sets a dispatch that
  balances the load (port of the scenario script used for the paper): nuclear at 0.9 of its
  rating, solar at 0.2, wind at 0.3, and the remaining synchronous units at a common loading factor
  (`--mode proportional`, reproducible) or at random factors around it (`--mode random --seed N`,
  as in the original script):

      py -3.10 Create_PowerGrid/dispatch.py OTG_DE
