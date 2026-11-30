# Validation of the OTG paper

Scripts that reproduce the electrical validation of the DEC&DEP model. Except where noted, they
run without PowerFactory, on the DC model exported from the PowerFactory project of the paper
(`data/processed/OSM/DE-merge-towers-lwcc/dc_export/`, included in the Zenodo dataset).
Results are written to `validation/results/`.

| Script | Paper | Needs PowerFactory |
|---|---|---|
| `sensitivity_line_geometry.py` | Sensitivity of the per-unit-length line parameters to phase spacing, conductor radius, height, conductor size and bundle (Section 4.2.3) | no |
| `dfax_system_contingency.py` | DFAX under the worst system contingency of each monitored facility; Table 2 and Fig. 11 (Section 4.2.4) | no |
| `dfax_regenerate.py` | Base-case and per-circuit DFAX, monitored facilities, point-of-interconnection (POI) bands | no |
| `dfax_mc_final.py` | Monte Carlo of line-parameter uncertainty on the final DFAX (Section 4.2.3); run after `dfax_system_contingency.py` | no |
| `dfax_poi_sensitivity.py` | DFAX range when the POI is moved to nearby buses | no |
| `dfax_montecarlo.py`, `dfax_contingency.py` | DC model (PTDF/LODF) and helpers used by the scripts above | no |
| `timing_osm_pipeline.py` | Run time of the OSM pipeline (Section 4.3) | no |
| `dfax_export_pf.py` | Exports the DC model (buses, branches, injections) of a PowerFactory project | yes |
| `dfax_pf_recompute.py` | Recomputes the DFAX in PowerFactory (finite injections, DC load flow) to check the DC model | yes |

```bash
python validation/sensitivity_line_geometry.py
python validation/dfax_system_contingency.py
python validation/dfax_regenerate.py
python validation/dfax_mc_final.py --samples 1000
```

## Definitions

- **DFAX** (as in the DEP cluster study): share of a generator's output that flows on a facility
  under the worst contingency. Computed with a DC power flow; for each facility the worst single
  outage (≥100 kV branch, one circuit at a time, or transformer) is found once at system level
  and applied to all generators through LODFs. Double-circuit corridors are evaluated per circuit.
- **Sink**: each injection is balanced by all dispatched generators in proportion to their output.
- **POI uncertainty**: the study only identifies each request as a tap on the line between two
  substations; the band is the DFAX range between connecting the generator at either end.

## Benchmark data (`benchmark/`)

Values published in the Duke Energy Progress 2023 Resource Solicitation Cluster (Phase 1) Study
Report and the mapping used in the paper:

| File | Content |
|---|---|
| `Line_cluster_DFAX.csv` | Reported DFAX (%) per monitored facility and request, mapped to OSM line segments |
| `Cluster_gen.csv` | Modelled requests (PV clusters): assumed POI site and voltage |
| `Cluster_lin.csv` | Monitored OSM segments |
| `interconnection_requests_DEP_RSC2023.csv` | Requests of the study: capacity, county, line on which they tap (Sub 1 – Sub 2), voltage |

The facility-to-segment mapping actually used is defined in `dfax_regenerate.py` (`MONITORED`);
three segments of the original mapping that do not belong to Lilesville – DPC Oakboro (OL085) are
excluded there.
