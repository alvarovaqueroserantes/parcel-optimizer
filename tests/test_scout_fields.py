"""Confirm a snapshot-backed field through the app and run the field-aware machine."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from shapely.geometry import box, mapping

from parcelopt.scout.app.server import App, make_handler
from parcelopt.scout.fields import get, load
from parcelopt.scout.quick import quick_field
from parcelopt.scout.store import Store

DATE = '2026-10-07'


@pytest.fixture
def field_app(tmp_path):
    store = Store(data=tmp_path)
    features = [dict(type='Feature', geometry=mapping(geom), properties=dict(id=pid, ref=ref))
                for pid, ref, geom in [('housing', 'Example City C 7713', box(0, 0, 23, 51)),
                                       ('farm', 'Example City C 7714', box(23, 0, 70, 51)),
                                       ('remote', 'Example City C 9999', box(90, 0, 110, 51))]]
    road = dict(type='Feature', geometry=mapping(box(-2, -3, 72, 2)),
                properties=dict(layer='wegdeel', functie='rijbaan lokale weg'))
    store.write_json(DATE, 'manifest.json', {})
    store.write_json(DATE, 'parcels.geojson', dict(type='FeatureCollection', features=features))
    store.write_json(DATE, 'agencyq.geojson', dict(type='FeatureCollection', features=[road]))
    app = App(data=tmp_path)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield store, f'http://127.0.0.1:{server.server_address[1]}'
    server.shutdown()


def get_api(base, path):
    with urllib.request.urlopen(base + path) as response:
        return json.load(response)


def post_api(base, path, body):
    request = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def test_field_suggestion_confirmation_and_quick_run(field_app):
    store, base = field_app
    near = get_api(base, f'/api/field-suggestions/housing?snapshot={DATE}')
    assert [(p['id'], p['shared_edge_m']) for p in near] == [('farm', 51)]
    assert get_api(base, '/api/fields?parcel=housing') == []
    body = dict(snapshot=DATE, parts=['housing', 'farm'], residential_parts=['housing'],
                evidence='Owner-supplied shared plan I-968', residential_source='Owner drawing dated 2024-10-28',
                options=dict(kavel_type='standaard', n='4', homes='equal'))
    code, error = post_api(base, '/api/fields', dict(body, evidence=''))
    assert code == 400 and 'evidence' in error['error']
    code, confirmed = post_api(base, '/api/fields', body)
    assert code == 200 and confirmed['id'].startswith('field-')
    assert post_api(base, '/api/fields', body)[1]['id'] == confirmed['id']
    changed = post_api(base, '/api/fields', dict(body, residential_parts=['farm']))[1]
    assert changed['id'] != confirmed['id']
    assert get_api(base, '/api/fields?parcel=housing')[0]['residential_parts'] == ['housing']
    record, field, parcel = load(store, confirmed['id'])
    assert record['evidence'] == body['evidence'] and field.polygon.area == pytest.approx(3570)
    assert parcel.sources['residential_source'] == body['residential_source']
    status, summary = quick_field(store, field.id, workers=1, log=lambda _: None)
    assert status == 'screened' and summary['proposals']
    assert summary['field_id'] == field.id and summary['limitations'] and summary['rejected_spatial'] >= 0
    assert summary['sidepath_screened'] > 0 and summary['sidepath_passed'] > 0
    assert {'grid', 'side_path'} <= {proposal['topology'] for proposal in summary['proposals']}
    plan = get_api(base, f'/api/field/{field.id}/plan')
    assert plan['run_id'] and plan['development_field']['residential_source'] == body['residential_source']
    assert plan['proposals'] and plan['site']['parcel']
    assert any(c['status'] == 'unknown' for c in plan['proposals'][0]['spatial_checks'])
    assert all(c['status'] != 'fail' for c in plan['proposals'][0]['spatial_checks'])
    side = next(p for p in plan['proposals'] if p['topology'] == 'side_path')
    assert side['layers']['visitor_bay'] and side['layers']['pond'] and side['layers']['farming']
    assert next(c for c in side['spatial_checks'] if c['rule'] == 'water_location')['status'] == 'pass'
    assert next(c for c in side['spatial_checks'] if c['rule'] == 'parking_manoeuvres')['status'] == 'unknown'
    assert get_api(base, '/api/fields?parcel=farm')[0]['last_run']['status'] == 'screened'
    assert get(store, field.id)['parts'] == ['housing', 'farm']


def test_field_requires_adjacent_parts_and_explicit_housing_source(field_app):
    _, base = field_app
    body = dict(snapshot=DATE, parts=['housing', 'remote'], residential_parts=['housing'],
                evidence='test', residential_source='drawing')
    code, error = post_api(base, '/api/fields', body)
    assert code == 400 and 'usable boundary' in error['error']
    code, error = post_api(base, '/api/fields', dict(body, parts=['housing', 'farm'], residential_source=''))
    assert code == 400 and 'source' in error['error']
    code, error = post_api(base, '/api/fields', dict(body, parts=['housing', 'farm'], residential_parts=['remote']))
    assert code == 400 and 'residential parcel ids' in error['error']
    code, error = post_api(base, '/api/fields', dict(body, parts=['housing', 'farm']))
    assert code == 400 and 'kavel type' in error['error']
