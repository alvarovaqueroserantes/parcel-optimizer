"""Scout phase 4: the local app's JSON API, served from a thread over the mini-region."""
import json
import shutil
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from parcelopt.scout import features as F
from parcelopt.scout import rank as R
from parcelopt.scout.app.server import App, make_handler
from parcelopt.scout.geo import rd_to_wgs84
from parcelopt.scout.store import Store
from conftest import FIXTURES

DATE = '2026-10-07'


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    data = tmp_path_factory.mktemp('data')
    st = Store('example_region', data=data)
    shutil.copytree(FIXTURES / 'scout/mini_snapshot', st.snapshot_dir(DATE))
    F._W.clear()
    F.analyse('example_region', DATE, data=data, workers=2, log=lambda *a: None)
    c4399 = R.find(st, 'C4399', DATE)['id']
    st.write_plan(c4399, {'kind': 'quick', 'viewbox': '0 0 10 10', 'site': {'parcel': 'M0,0L1,0L1,1L0,1Z'},
                          'proposals': [{'id': 'p1', 'title': '4 homes', 'plots': []}]})
    app = App('example_region', data)
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{httpd.server_address[1]}'
    httpd.shutdown()


def get(base, path):
    with urllib.request.urlopen(base + path) as r:
        return json.load(r)


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def test_rd_to_wgs84_matches_agencyp():
    lon, lat = rd_to_wgs84(149896.558, 485322.142)           # centroid of C4396 as given by the AGENCYP Locatieserver
    assert lon == pytest.approx(5.31229282, abs=1e-5) and lat == pytest.approx(52.35577486, abs=1e-5)


def test_meta_map_and_index(server):
    m = get(server, '/api/meta')
    assert m['latest'] == DATE and m['snapshots'] == [DATE]
    assert get(server, '/api/insights')['ready'] is False
    mp = get(server, '/api/map')
    assert len(mp['parcels']['features']) == 99
    lon, lat = mp['parcels']['features'][0]['geometry']['coordinates'][0][0]
    assert 5.2 < lon < 5.4 and 52.3 < lat < 52.4
    with urllib.request.urlopen(server + '/') as r:
        assert b'parcelopt scout' in r.read()
    with urllib.request.urlopen(server + '/static/insights.js') as r:
        assert b'function renderInsights' in r.read()


def test_inline_javascript_syntax():
    if not shutil.which('node'):
        pytest.skip('Node is not installed')
    static = Path(__file__).resolve().parents[1] / 'parcelopt/scout/app/static'
    html = (static / 'index.html').read_text(encoding='utf8')
    script = html.split('<script>', 1)[1].split('</script>', 1)[0]
    for name, source in [('inline', script), ('insights.js', (static / 'insights.js').read_text(encoding='utf8'))]:
        result = subprocess.run(['node', '--check'], input=source, text=True, encoding='utf-8', capture_output=True)
        assert result.returncode == 0, f'{name}: {result.stderr}'


def test_parcels_filters_and_detail(server):
    q = urllib.parse.quote(json.dumps({'in_scope': False}))
    allp = get(server, f'/api/parcels?filters={q}')
    inscope = get(server, '/api/parcels')
    assert len(allp['ranked']) > len(inscope['ranked']) > 0
    c4399 = next(p for p in inscope['ranked'] if p['ref'] == 'Example City C 4399')
    d = get(server, f"/api/parcel/{c4399['id']}")
    assert d['ref'] == 'Example City C 4399' and d['history'] == [] and 'homes' in d['explanation']
    plan = get(server, f"/api/parcel/{c4399['id']}/plan")                          # the drawing written above
    assert plan['kind'] == 'quick' and plan['site']['parcel'] and plan['proposals']


def test_decide_and_manual(server):
    c4396 = next(p for p in get(server, '/api/parcels')['ranked'] if p['ref'] == 'Example City C 4396')
    code, body = post(server, '/api/decide', {'id': c4396['id'], 'decision': 'reject'})
    assert code == 400 and 'reason' in body['error']
    code, _ = post(server, '/api/decide', {'id': c4396['id'], 'decision': 'approve', 'reason': 'test',
                                           'answers': {'kavel_type': 'standaard', 'n': '6-10'}})
    assert code == 200
    code, body = post(server, '/api/manual', {'id': c4396['id'], 'for_sale': True, 'owner_type': 'private', 'note': 'seen on funda'})
    assert code == 200 and body['manual']['for_sale'] == 1
    d = get(server, f"/api/parcel/{c4396['id']}")
    assert d['decision'] == 'approve' and d['history'][-1]['answers']['n'] == '6-10' and d['notes'][0]['text'] == 'seen on funda'


def test_unknown_routes_and_jobs(server):
    with pytest.raises(urllib.error.HTTPError):
        get(server, '/api/nothing')
    code, body = post(server, '/api/jobs', {'kind': 'format-disk'})
    assert code == 400
    assert get(server, '/api/jobs') == []
