"""Scout phase 1: plan GML reader, data store and extraction (network replaced by the mini-region fixture)."""
import json
import math

import pytest
from shapely.geometry import shape

from parcelopt.scout import extract as X
from parcelopt.scout import plan_gml
from parcelopt.scout.store import Store
from conftest import FIXTURES

MINI = FIXTURES / 'scout/mini_snapshot'
NS = 'xmlns:imro="http://www.geonovum.nl/imro/2008" xmlns:gml="http://www.opengis.net/gml"'


def _surface(exterior, interiors=()):
    def ring(parts):
        segs = ''.join(f'<gml:{kind}><gml:posList>{" ".join(f"{x} {y}" for x, y in pts)}</gml:posList></gml:{kind}>'
                       for kind, pts in parts)
        return f'<gml:Ring><gml:curveMember><gml:Curve><gml:segments>{segs}</gml:segments></gml:Curve></gml:curveMember></gml:Ring>'
    ints = ''.join(f'<gml:interior>{ring(i)}</gml:interior>' for i in interiors)
    return (f'<gml:Surface><gml:patches><gml:PolygonPatch><gml:exterior>{ring(exterior)}</gml:exterior>{ints}'
            f'</gml:PolygonPatch></gml:patches></gml:Surface>')


def synthetic_gml(x0, y0, x1, y1):
    """Plan area = rectangle; development zone = same rectangle; a zone with a half-disc made of an arc and a hole."""
    rect = [('LineStringSegment', [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])]
    cx, r = (x0 + x1) / 2, 50.0
    half_disc = [('LineStringSegment', [(cx - r, y0), (cx + r, y0)]), ('Arc', [(cx + r, y0), (cx, y0 + r), (cx - r, y0)])]
    hole = [('LineStringSegment', [(cx - 5, y0 + 5), (cx + 5, y0 + 5), (cx + 5, y0 + 15), (cx - 5, y0 + 15), (cx - 5, y0 + 5)])]
    obj = lambda kind, name, surf, extra='': (f'<imro:featureMember><imro:{kind}><imro:naam>{name}</imro:naam>{extra}'
                                              f'<imro:geometrie>{surf}</imro:geometrie></imro:{kind}></imro:featureMember>')
    body = (obj('Bestemmingsplangebied', 'Test plan', _surface(rect),
                '<imro:planstatusInfo><imro:planstatus>vastgesteld</imro:planstatus><imro:datum>2016-09-29</imro:datum></imro:planstatusInfo>')
            + obj('Gebiedsaanduiding', 'overige zone - ontwikkelregels', _surface(rect))
            + obj('Gebiedsaanduiding', 'overige zone - eemvallei - 1', _surface(half_disc, [hole])))
    return f'<imro:FeatureCollectionIMRO {NS}>{body}</imro:FeatureCollectionIMRO>'.encode()


def test_plan_gml_arcs_and_holes():
    meta, feats = plan_gml.parse(synthetic_gml(0, 0, 400, 300))
    assert meta['status'] == 'vastgesteld' and meta['date'] == '2016-09-29' and len(meta['sha256']) == 64
    areas = {f['properties']['name']: shape(f['geometry']).area for f in feats}
    assert areas['Test plan'] == pytest.approx(400 * 300)
    assert areas['overige zone - eemvallei - 1'] == pytest.approx(math.pi * 50 ** 2 / 2 - 100, rel=2e-3)   # arc densified


def test_store_snapshots_and_schema(tmp_path):
    st = Store('test_region', data=tmp_path)
    with pytest.raises(LookupError):
        st.latest()
    st.write_json('2026-01-01', 'manifest.json', {'counts': {}})
    st.write_json('2026-02-01', 'manifest.json', {'counts': {}})
    assert st.snapshots() == ['2026-01-01', '2026-02-01'] and st.latest() == '2026-02-01'
    tables = {r[0] for r in st.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {'snapshots', 'parcels', 'decisions', 'manual', 'runs', 'jobs', 'notes'} <= tables
    st.register_snapshot('2026-02-01', {'counts': {'parcels': 3}})
    assert json.loads(st.db.execute('SELECT manifest FROM snapshots').fetchone()[0])['counts']['parcels'] == 3


def _raw(f):
    """Mini-snapshot parcel back to the AGENCYP WFS format."""
    p = f['properties']
    return dict(type='Feature', id=f"Perceel.{p['id']}", geometry=f['geometry'], properties=dict(
        identificatieLokaalID=p['id'], kadastraleGemeenteWaarde=p['municipality'], sectie=p['section'],
        perceelnummer=p['number'], AKRKadastraleGemeenteCodeWaarde=p['akr'], kadastraleGrootteWaarde=p['cadastral_area'],
        soortGrootteWaarde=p['area_kind'], beginGeldigheid=p['valid_from'], tijdstipRegistratie=p['registered'],
        statusHistorieWaarde=p['status']))


def test_extract_offline(tmp_path, monkeypatch):
    load = lambda n: json.loads((MINI / n).read_text(encoding='utf8'))
    plan_box = shape(next(f for f in load('plan.geojson')['features'] if f['properties']['kind'] == 'Bestemmingsplangebied')['geometry'])
    gml = synthetic_gml(*plan_box.bounds)
    layers = {'kadastralekaartv5:Perceel': [_raw(f) for f in load('parcels.geojson')['features']],
              'agencyt:pand': load('agencyt_buildings.geojson')['features'], 'agencyt:verblijfsobject': load('agencyt_dwellings.geojson')['features']}

    def fake_wfs(base, type_name, bbox, page=1000):
        from shapely.geometry import box
        b = box(*bbox)
        return [f for f in layers[type_name] if shape(f['geometry']).intersects(b)]

    monkeypatch.setattr(X, '_download', lambda url, timeout=120: gml)
    monkeypatch.setattr(X, 'wfs_features', fake_wfs)
    monkeypatch.setattr(X.sources, 'agencyq', lambda poly, margin=60.0, date='', layers=(): load('agencyq.geojson'))
    m = X.extract('example_region', '2026-10-07', data=tmp_path, log=lambda *a: None)
    assert m['counts']['parcels'] == len(layers['kadastralekaartv5:Perceel'])          # every mini parcel is inside the plan
    assert m['plan']['status'] == 'vastgesteld' and m['profile_version'] and m['market_model']['date']
    st = Store('example_region', data=tmp_path)
    assert st.snapshots() == ['2026-10-07']
    parcels = st.read_json('2026-10-07', 'parcels.geojson')['features']
    c4396 = next(f['properties'] for f in parcels if f['properties']['ref'] == 'Example City C 4396')
    assert c4396['project_id'] == 'AMR04-C-4396' and c4396['cadastral_area'] == 3870.0
