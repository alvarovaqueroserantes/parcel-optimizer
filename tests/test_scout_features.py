"""Scout phase 2: parameters per parcel on the mini-region (C4396, C4399 and their neighbours)."""
import json
import shutil

import pytest
from shapely.geometry import shape

from parcelopt.scout import features as F
from parcelopt.scout.store import Store
from conftest import FIXTURES

DATE = '2026-10-07'


@pytest.fixture(scope='module')
def mini(tmp_path_factory):
    st = Store('example_region', data=tmp_path_factory.mktemp('data'))
    shutil.copytree(FIXTURES / 'scout/mini_snapshot', st.snapshot_dir(DATE))
    F._W.clear()
    F._load(str(st.root), 'example_region', DATE)
    feats = {f['properties']['ref']: f for f in st.read_json(DATE, 'parcels.geojson')['features']}
    return st, feats


def test_known_parcels(mini):
    _, feats = mini
    c4396 = F.parcel_features(feats['Example City C 4396'])
    assert c4396['in_scope'] and c4396['street_orientation'] == 'SE' and c4396['street_angle'] == -35.0
    assert c4396['water_contact_m'] > 60 and c4396['road_inside_m2'] == pytest.approx(185, abs=5)
    assert c4396['dwellings'] == 3 and c4396['buildings'] == 2 and not c4396['empty']
    assert 10 <= c4396['homes_best'] <= 12 and c4396['margin_best'] > 1.06e6            # upper bound above the machine
    c4399 = F.parcel_features(feats['Example City C 4399'])
    assert c4399['street_frontages'] == 1 and not c4399['corner'] and c4399['road_inside_m2'] == 0
    assert c4399['homes_uplift'] == c4399['homes_best'] - c4399['dwellings']
    assert c4396['margin_best'] > c4399['margin_best']                                  # same order as the machine


def test_zone_without_red_has_no_potential(mini):
    _, feats = mini
    r = F.parcel_features(feats['Example City C 5636'])                                       # 82 % in the public transport zone
    assert r['zones'] == {'openbaar vervoer': pytest.approx(0.823, abs=0.01)}
    assert r['red_allowed'] is False and r['homes_best'] is None


@pytest.mark.parametrize('zone,kavel,certainty,red', [
    ('specifieke vorm van bos - 1', 'landschap', 'set by zone', False),
    ('specifieke vorm van bos - 2', 'landschap', 'set by zone', True),
    ('overige zone - eemvallei - 2', 'standaard', 'assumed, to confirm', True)])
def test_kavel_type_from_zones(mini, zone, kavel, certainty, red):
    _, feats = mini
    f = feats['Example City C 4399']
    saved = dict(F._W['zones'])
    try:
        F._W['zones'] = {zone: shape(f['geometry']).buffer(5)}
        r = F.parcel_features(f)
    finally:
        F._W['zones'] = saved
    assert (r['kavel_type'], r['kavel_certainty'], r['red_allowed']) == (kavel, certainty, red)
    assert r['rule_articles'] and r['friction_kavel_to_confirm'] == (certainty != 'set by zone')


def test_analyse_writes_table_and_csv(mini):
    st, feats = mini
    rows = F.analyse('example_region', DATE, data=st.root.parent, workers=2, log=lambda *a: None)
    assert len(rows) == len(feats)
    n = st.db.execute('SELECT COUNT(*) FROM parcels WHERE snapshot = ?', (DATE,)).fetchone()[0]
    assert n == len(feats)
    row = json.loads(st.db.execute("SELECT features FROM parcels WHERE ref = 'Example City C 4396'").fetchone()[0])
    assert row['scored_with']['plan'] == '2016-09-29' and row['scored_with']['market'] == '2026-10-06'
    assert (st.snapshot_dir(DATE) / 'features.csv').read_text(encoding='utf8').startswith('id,project_id,ref')
