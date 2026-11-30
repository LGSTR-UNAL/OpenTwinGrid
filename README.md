# OpenTwinGrid

**OpenTwinGrid (OTG)** is a protocol and code base to build geographically realistic
transmission-network models from public data only (OpenStreetMap, openly licensed street-level
imagery, EPA eGRID, EIA and U.S. Census data), without Critical Energy Infrastructure Information
(CEII). The resulting model is a georeferenced, steady-state network model that provides the
power-flow layer of a power-system digital twin.

It accompanies the paper:

> E. Perez, D. Floros, T. H. Norris, D. Patino-Echeverri, "OpenTwinGrid: Constructing Realistic
> Power Transmission Network Models from Public Sources," *Energies* (under review).

## Workflow

```
1. Public data  ──►  2. OSM pipeline (Python)  ──►  3. Network CSVs  ──►  4. PowerFactory model  ──►  5. Validation
   OSM, eGRID,          opensource_transmission_     nodes, lines,          Create_PowerGrid/          validation/
   EIA, Census          network/, notebooks/1.05     transformers,          Create_grid.py             DFAX, sensitivity,
                                                     generators, demand                                run times
```

| Step | What it does | Where |
|---|---|---|
| 1–2 | Queries OSM power features for a balancing-authority footprint, cleans and merges the topology, assigns PUMAs and load shares, matches eGRID generators, disaggregates EIA demand | `opensource_transmission_network/openstreetmaps/`, `notebooks/1.05.*` |
| 3 | CSV export of the network (`data/processed/OSM/<case>/`) | `openstreetmaps/export.py` |
| 4 | Builds the PowerFactory model: substations, transformers, lines from tower geometry and conductor tables, loads, generators with step-up transformers | `Create_PowerGrid/` |
| 5 | Reproduces the validation of the paper | `validation/` |

## Installation

```bash
python -m venv .venv && .venv\Scripts\activate      # or: make create_environment (conda)
pip install -r requirements.txt
python -m pytest -q tests                            # unit tests (no PowerFactory needed)
```

Create a `.env` file in the repository root:

```env
API_KEY=                                   # EIA API key (demand download)
POWERFACTORY_INSTALL_PATH=C:\Program Files\DIgSILENT\PowerFactory 2023 SP3
POWERFACTORY_PYTHON_VERSION=3.10
```

Step 4 needs a licensed installation of DIgSILENT PowerFactory (commercial software) and the
Python version supported by it (for PowerFactory 2023 SP3, Python 3.10 with the packages in
`requirements.txt`). Steps 1–3 and 5 run without PowerFactory.

## Data

The repository contains only the equipment tables (`data/elements/`) and the public benchmark
of the validation (`validation/benchmark/`). The DEC&DEP network of the paper is archived on Zenodo,
**https://doi.org/10.5281/zenodo.24698770**: unzip it and place `DE-merge-towers-lwcc/` in
`data/processed/OSM/`. It includes `dc_export/`, the DC model used for the validation.

The PJM network is not published yet; it can be generated with `notebooks/1.05.df-open-street-maps-data-pjm.ipynb`.

They can also be regenerated with `notebooks/1.05.*`. Inputs that the pipeline downloads or that
must be placed in `data/external/`:

| Input | Source |
|---|---|
| OSM power features | Overpass API (downloaded by `osm_query`; a local OSM extract is recommended for large regions) |
| Control areas (`Control__Areas.geojson`) | HIFLD, https://hifld-geoplatform.hub.arcgis.com/datasets/geoplatform::control-areas |
| U.S. states (`cb_2018_us_state_500k.shp`) | U.S. Census Bureau, https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_us_state_500k.zip |
| eGRID 2022 (`egrid2022.xlsx`) | U.S. EPA, https://www.epa.gov/egrid/historical-egrid-data |
| PUMA polygons | U.S. Census Bureau (downloaded with `pygris`) |
| Population density (`census/usa_pd_2020_1km_ASCII_XYZ.csv`) | WorldPop |
| Hourly BA demand | EIA API (`make eia`) |

See `DATA_LICENSE.md` for the licenses of the data.

## Building a PowerFactory model

```bash
py -3.10 Create_PowerGrid/Create_grid.py DE OTG_DE      # case DE or PJM; project name (re-created!)
py -3.10 Create_PowerGrid/dispatch.py OTG_DE             # generation dispatch that balances the load
```

Line parameters are computed by PowerFactory from the tower geometry (`data/elements/TypTow*.csv`)
and conductor (`TypCon*.csv`) tables. Each line uses the tower of its voltage level and number of
circuits (OSM `circuits` tag); the OSM `wires` tag selects the bundle when the conductor table has
that variant, otherwise the typical bundle of the voltage level is used. Loads are the PUMA demand
at the peak hour distributed by node load share. Optional manual topology fixes and boundary
external grids are read from `data/elements/ManualLines_<case>.csv` and `ExternalGrids_<case>.csv`.
See `Create_PowerGrid/README.md`.

## Reproducing the validation of the paper

```bash
make validation           # or run the scripts in validation/ (see validation/README.md)
```

## Repository layout

```
opensource_transmission_network/   data pipeline (OSM, eGRID, EIA, PUMA, load allocation; HIFLD legacy code)
Create_PowerGrid/                  PowerFactory model construction
validation/                        DFAX validation, line-parameter sensitivity, run times
notebooks/                         OSM pipeline (DEC&DEP, PJM) and figures of the paper
data/elements/                     equipment tables (towers, conductors, transformers, machines, areas)
docs/                              additional documentation
tests/                             unit tests
```

## Citation

See `CITATION.cff`.

## License

Code: BSD 3-Clause License (`LICENSE`). Data derived from OpenStreetMap: Open Database License
(ODbL), see `DATA_LICENSE.md`.
