import numpy as np
import pandas as pd
import pytest

from Create_PowerGrid import grid_builders


class _FakeBus:
    def __init__(self, name):
        self.loc_name = name
        self.uknom = None


class _FakeSubstat:
    def __init__(self, name):
        self.loc_name = name
        self.GPSlat = None
        self.GPSlon = None
        self.pArea = None
        self._children = []

    def CreateObject(self, cls, name):
        assert cls == 'ElmTerm'
        bus = _FakeBus(name)
        self._children.append(bus)
        return bus

    def GetChildren(self, _flag, _pattern):
        return self._children


class _FakeSite:
    def __init__(self, name):
        self.loc_name = name
        self.for_name = None
        self.GPSlat = None
        self.GPSlon = None
        self._children = []

    def CreateObject(self, cls, name):
        assert cls == 'ElmSubstat'
        sub = _FakeSubstat(name)
        self._children.append(sub)
        return sub

    def GetChildren(self, _flag, _pattern):
        return self._children


class _FakeNet:
    def __init__(self):
        self.created = []

    def CreateObject(self, cls, name):
        assert cls == 'ElmSite'
        site = _FakeSite(name)
        self.created.append(site)
        return site


class _FakeAreaFolder:
    def GetContents(self, _name):
        return []


def test_build_sites_creates_one_bus_per_voltage_level_above_vmin():
    nodes_df = pd.DataFrame(
        [
            {
                "NODE_ID": "node_1", "NAME": "Aguablanca", "LAT": 3.4, "LON": -76.5,
                "VOLTAGE_KV": 115.0, "VOLTAGE": "[230.0, 115.0, 34.5]", "DEGREE": 2, "AREA": "Valle",
            }
        ]
    )
    Net = _FakeNet()

    nodes_data_find = grid_builders.build_sites(Net, _FakeAreaFolder(), nodes_df, vmin=99.0)

    assert len(Net.created) == 1
    site = Net.created[0]
    assert site.for_name == "ST_node_1"
    assert len(site._children) == 2  # 230 and 115 kV, 34.5 dropped (< vmin)
    assert nodes_data_find.loc["ST_node_1", "SITE_OBJ"] is site


def test_build_sites_skips_substation_with_no_voltage_above_vmin():
    nodes_df = pd.DataFrame(
        [{"NODE_ID": "node_2", "NAME": "Sin Nivel", "LAT": 1.0, "LON": -75.0, "VOLTAGE_KV": 34.5, "VOLTAGE": "[34.5]", "DEGREE": 1, "AREA": "X"}]
    )
    Net = _FakeNet()

    nodes_data_find = grid_builders.build_sites(Net, _FakeAreaFolder(), nodes_df, vmin=99.0)

    assert len(Net.created) == 1  # site itself still created, just no voltage-level buses
    assert len(Net.created[0]._children) == 0
    assert nodes_data_find.loc["ST_node_2", "SITE_OBJ"] is Net.created[0]


class _FakeTerminal:
    def __init__(self, name, uknom):
        self.loc_name = name
        self.uknom = uknom

    def CreateObject(self, cls, name):
        assert cls == 'StaCubic'
        return _FakeCubicle(name)


class _FakeCubicle:
    def __init__(self, name):
        self.loc_name = name


class _FakeTrf:
    def __init__(self, name):
        self.loc_name = name
        self.bushv = None
        self.buslv = None
        self.ntnum = None
        self.typ_id = object()  # stands in for a resolved TypTr2


class _FakeSiteForTrf:
    def __init__(self):
        self.created_trf = []

    def CreateObject(self, cls, name):
        assert cls == 'ElmTr2'
        trf = _FakeTrf(name)
        self.created_trf.append(trf)
        return trf


def test_build_transformers_sets_ntnum_from_real_transformer_count():
    bus_hv = _FakeTerminal('bus_hv', 110.0)
    bus_lv = _FakeTerminal('bus_lv', 13.2)
    site = _FakeSiteForTrf()
    transformers_df = pd.DataFrame(
        {"NODE_ID": ["node_1", "node_1", "node_2"], "VOLTAGE_PRIMARY": [110000.0, 110000.0, 230000.0], "VOLTAGE_SECONDARY": [13200.0, 13200.0, 110000.0]}
    )

    def _fake_create_2w(Site, Bushv, Buslv, tr2w):
        return Site.CreateObject('ElmTr2', 'Tr2_test')

    grid_builders.build_transformers(site, bus_hv, bus_lv, transformers_df, 'node_1', tr2w=None, create2WTransformer=_fake_create_2w)

    assert len(site.created_trf) == 1
    assert site.created_trf[0].ntnum == 2


class _FakeLine:
    def __init__(self, name):
        self.loc_name = name
        self.bus1 = None
        self.bus2 = None


def test_build_lines_creates_one_line_per_voltage_level_and_wires_buses():
    lines_df = pd.DataFrame(
        [
            {
                "LINE_ID": "way_1", "NAME": "A - B", "FROM_NODE": "node_1", "TO_NODE": "node_2",
                "VOLTAGE": "115.0", "LENGTH_M": 5000.0, "STATUS": "IN SERVICE", "OWNER": "CELSIA",
                "geometry": "LINESTRING (-76.0 3.0, -75.0 5.0)",
            }
        ]
    )
    created_lines = []
    received_coordinates = []

    def _fake_create_line(Net, library, Lname, for_name, coordinates, length, line_feature, v_nom, tow, owner):
        line = _FakeLine(Lname)
        created_lines.append(line)
        received_coordinates.append(coordinates)
        return line

    def _fake_find_sub(row, from_id, nodes_data_find):
        return ['sub']

    def _fake_find_bus(subs, uknom, tol_node):
        return _FakeTerminal('bus', uknom)

    def _fake_create_cubSW(terminal, name):
        return _FakeCubicle(name)

    received_owner_folders = []

    def _fake_find_owner(owner_desc, owners_df, owner_folder):
        received_owner_folders.append(owner_folder)
        return []

    sentinel_owner_folder = object()

    grid_builders.build_lines(
        Net=None, library=None, Nodes_data_find=pd.DataFrame(), lines_df=lines_df, owners_df=pd.DataFrame(),
        owner_folder=sentinel_owner_folder, cond_df=None, tow_df=None, vmin=99.0, create_line=_fake_create_line,
        find_sub=_fake_find_sub, find_bus=_fake_find_bus, create_cubSW=_fake_create_cubSW, find_owner=_fake_find_owner,
    )

    assert len(created_lines) == 1
    assert created_lines[0].bus1 is not None
    assert created_lines[0].bus2 is not None
    # build_lines() must forward its own owner_folder param through to find_owner(),
    # not hardcode None - a live-PowerFactory run surfaced this bug (find_owner()
    # crashed calling .GetContents() on None), which the fake owner_folder=None
    # default this test used before couldn't catch.
    assert received_owner_folders == [sentinel_owner_folder]
    # create_line() (unchanged) calls coordinates.tolist() - a live-PowerFactory
    # run surfaced that build_lines() passed a plain list of tuples instead of
    # a numpy array, which this fake (not calling .tolist()) couldn't catch.
    assert isinstance(received_coordinates[0], np.ndarray)


class _FakeGen:
    def __init__(self, name):
        self.loc_name = name
        self.typ_id = None
        self.ngnum = None


class _FakeNetForGen:
    def __init__(self):
        self.created_gen = []

    def CreateObject(self, cls, name):
        gen = _FakeGen(name)
        self.created_gen.append(gen)
        return gen


class _FakeTrf:
    def __init__(self, strn):
        self.typ_id = type("T", (), {"strn": strn})()
        self.ntnum = 1


def _gen_case():
    generators_df = pd.DataFrame(
        [{"NODE_ID": "node_1", "NAME": "PLANT 1", "FUEL_TYPE": "GAS", "CAPACITY_MW": 250.0, "LAT": 35.0, "LON": -80.0},
         {"NODE_ID": "node_1", "NAME": "PLANT 2", "FUEL_TYPE": "GAS", "CAPACITY_MW": 50.0, "LAT": 35.0, "LON": -80.0}]
    )
    site = _FakeSite('SS_test')
    for v in (230.0, 115.0):
        sub = site.CreateObject('ElmSubstat', f'sub_{v}')
        sub.CreateObject('ElmTerm', f'bus_{v}').uknom = v
    nodes_data_find = pd.DataFrame({"SITE_OBJ": [site]}, index=["ST_node_1"])
    return generators_df, site, nodes_data_find


def test_build_generators_creates_unit_bus_and_step_up_transformer():
    generators_df, site, nodes_data_find = _gen_case()
    Net = _FakeNetForGen()
    received_bus_gen, trfs = [], []

    def _fake_create_gen(net, bus_gen, unit_row, sym_df, vgen):
        received_bus_gen.append(bus_gen)
        return net.CreateObject('ElmSym', 'G' + str(unit_row['NAME'].values[0]))

    def _fake_trf(site_, bus_hv, bus_lv, tr2w, name):
        trf = _FakeTrf(100.0)
        trfs.append((bus_hv, bus_lv, trf))
        return trf

    grid_builders.build_generators(Net, nodes_data_find, generators_df, pd.DataFrame(), 16.5,
                                   _fake_create_gen, tr2w=pd.DataFrame(), create2WTransformer=_fake_trf)

    assert len(Net.created_gen) == 2
    assert all(b.uknom == 16.5 for b in received_bus_gen)
    assert received_bus_gen[0] is not received_bus_gen[1]          # one terminal per unit
    assert [t[0].uknom for t in trfs] == [115.0, 115.0]            # from the lowest-voltage network bus
    assert [t[2].ntnum for t in trfs] == [3, 1]                    # ceil(250/100), ceil(50/100)


def test_build_generators_without_transformer_function_only_creates_units():
    generators_df, site, nodes_data_find = _gen_case()
    Net = _FakeNetForGen()

    def _fake_create_gen(net, bus_gen, unit_row, sym_df, vgen):
        return net.CreateObject('ElmSym', 'G')

    grid_builders.build_generators(Net, nodes_data_find, generators_df, pd.DataFrame(), 16.5, _fake_create_gen)
    assert len(Net.created_gen) == 2


class _FakeLoad:
    def __init__(self, name):
        self.loc_name = name
        self.for_name = None
        self.plini = None
        self.qlini = None
        self.bus1 = None
        self.typ_id = None


class _FakeSubstatForLoad:
    def __init__(self, uknom):
        self._bus = _FakeTerminal('bus', uknom)

    def GetChildren(self, _flag, _pattern):
        return [self._bus]

    def CreateObject(self, cls, name):
        assert cls == 'ElmLod'
        return _FakeLoad(name)


class _FakeSiteForLoad:
    def __init__(self, subs):
        self.loc_name = 'SS_test'
        self.for_name = 'ST_node_1'
        self._subs = subs

    def GetChildren(self, _flag, _pattern):
        return self._subs


def test_build_loads_reads_capacity_and_power_factor_from_common_schema():
    subs = [_FakeSubstatForLoad(115.0)]
    site = _FakeSiteForLoad(subs)
    nodes_data_find = pd.DataFrame({"SITE_OBJ": [site]}, index=["ST_node_1"])
    loads_df = pd.DataFrame([{"NODE_ID": "node_1", "CAPACITY_MW": 25.0, "POWER_FACTOR": 0.95}])

    created_loads = grid_builders.build_loads(nodes_data_find, loads_df, create_cubSW=lambda term, name: _FakeCubicle(name))

    assert len(created_loads) == 1
    assert created_loads[0].plini == 25.0
    assert created_loads[0].qlini == pytest.approx(25.0 * (0.95 ** -1 * (1 - 0.95 ** 2) ** 0.5), rel=1e-6)


class _FakeShunt:
    def __init__(self, name):
        self.loc_name = name
        self.bus1 = None
        self.shtype = None
        self.ushnm = None
        self.qcapn = None


class _FakeSubstatForShunt:
    def __init__(self, uknom):
        self._bus = _FakeTerminal('bus', uknom)

    def GetChildren(self, _flag, _pattern):
        return [self._bus]

    def CreateObject(self, cls, name):
        assert cls == 'ElmShnt'
        return _FakeShunt(name)
