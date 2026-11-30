import pandas as pd
import pytest

from Create_PowerGrid.dispatch import compute_dispatch

UNITS = pd.DataFrame({
    "CAPACITY_MW": [1000.0, 500.0, 300.0, 200.0, 100.0],
    "CATEGORY": ["nuc", "gas", "coal", "pv", "hydr"],
    "STATIC": [False, False, False, True, False],
})


def test_proportional_dispatch_balances_load():
    p = compute_dispatch(UNITS, total_load_mw=1500.0)
    assert p[0] == pytest.approx(900.0)            # nuclear at 0.9
    assert p[3] == pytest.approx(40.0)             # solar at 0.2
    assert p.sum() == pytest.approx(1500.0)
    flex = p[[1, 2, 4]] / UNITS.CAPACITY_MW[[1, 2, 4]]
    assert flex.nunique() == 1                     # same loading factor for every flexible unit


def test_random_dispatch_is_reproducible_with_seed():
    a = compute_dispatch(UNITS, 1500.0, mode="random", seed=3)
    b = compute_dispatch(UNITS, 1500.0, mode="random", seed=3)
    assert a.equals(b)
    assert (a >= 0).all() and (a <= UNITS.CAPACITY_MW + 1e-9).all()


def test_flexible_units_capped_at_rating():
    p = compute_dispatch(UNITS, total_load_mw=10_000.0)
    assert (p <= UNITS.CAPACITY_MW + 1e-9).all()


def test_powerfactory_category_names_are_recognised():
    units = UNITS.assign(CATEGORY=["Nuclear", "Gas", "Coal", "Photovoltaic", "Hydro"])
    p = compute_dispatch(units, 1500.0)
    assert p[0] == pytest.approx(900.0) and p[3] == pytest.approx(40.0)
