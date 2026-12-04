"""Historical shapes: timed versions, vanished parents, and real geometry-based lineage."""
import json
import threading
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

import pytest
from shapely.geometry import box

from parcelopt.scout.history import History
from parcelopt.scout.insights import study
from parcelopt.scout.app.server import App, make_handler
from parcelopt.scout.store import Store


def _parcel(ident, number, start, end, x0, x1, status='Geldig'):
    ring = f'{x0} 485300 {x1} 485300 {x1} 485340 {x0} 485340 {x0} 485300'
    return f'''<m:mutatieGroep><m:toevoeging><p:Perceel>
      <p:identificatie>{ident}</p:identificatie>
      <p:historie><h:beginGeldigheid>{start}</h:beginGeldigheid>
      {f'<h:eindGeldigheid>{end}</h:eindGeldigheid>' if end else ''}
      <h:statusHistorie><h:StatusHistorie><h:waarde>{status}</h:waarde></h:StatusHistorie></h:statusHistorie></p:historie>
      <p:kadastraleAanduiding><p:sectie>C</p:sectie><p:perceelnummer>{number}</p:perceelnummer></p:kadastraleAanduiding>
      <p:begrenzingPerceel><g:Polygon><g:exterior><g:LinearRing><g:posList>{ring}</g:posList></g:LinearRing></g:exterior></g:Polygon></p:begrenzingPerceel>
    </p:Perceel></m:toevoeging></m:mutatieGroep>'''


def test_historical_split_and_shape_profile(tmp_path):
    archive = tmp_path / 'initial.zip'
    old = '2020-01-01T12:00:00+01:00'
    split = '2024-06-01T12:00:00+02:00'
    content = ('<m:delivery xmlns:m="urn:m" xmlns:p="urn:p" xmlns:h="urn:h" xmlns:g="http://www.opengis.net/gml/3.2">'
               + _parcel('parent', 10, old, split, 149880, 149920)
               + _parcel('parent', 10, split, split, 149880, 149920, 'Audit')
               + _parcel('left', 11, split, None, 149880, 149900)
               + _parcel('right', 12, split, None, 149900, 149920) + '</m:delivery>')
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('kadastralekaart_perceel.gml', content)
    history = History(Store(data=tmp_path))
    history.area = lambda snapshot=None: box(149800, 485200, 150000, 485450)
    result = history.ingest(archive, snapshot='fixture', log=lambda _: None)
    assert result['records'] == 4 and result['in_region'] == 3 and result['ignored'] == 1
    assert history.ingest(archive, snapshot='fixture')['already_imported']
    assert history.meta()['versions'] == 3
    timeline = {row['year']: row for row in history.meta()['timeline']}
    assert timeline[2016]['observed'] == 0 and timeline[2016]['coverage'] == 'fragmentary'
    assert timeline[2023]['observed'] == 1 and timeline[2025]['observed'] == 2
    before = history.state('2023-01-01', area=history.area())['features']
    after = history.state('2025-01-01', area=history.area())['features']
    assert [f['properties']['id'] for f in before] == ['parent']
    assert {f['properties']['id'] for f in after} == {'left', 'right'}
    assert before[0]['properties']['area_m2'] == 1600
    assert before[0]['properties']['elongation'] == 1
    assert {p['id'] for p in history.parcel('parent')['successors']} == {'left', 'right'}
    assert history.parcel('left')['predecessors'][0]['id'] == 'parent'
    changes = history.events(2024)
    assert len(changes) == 1 and changes[0]['type'] == 'split'
    assert {c['id'] for c in changes[0]['children']} == {'left', 'right'}
    insight = study(history, 2024, 2024)
    assert insight['summary']['split_families'] == 1
    assert insight['summary']['significant_children'] == 2
    assert insight['summary']['median_child_area_m2'] == 800
    assert insight['cases'][0]['balance'] == 1
    assert len(insight['cases'][0]['center_wgs84']) == 2 and insight['outline_wgs84']['type'] == 'Polygon'
    assert next(row for row in insight['yearly'] if row['year'] == 2024)['splits'] == 1
    assert next(row for row in insight['yearly'] if row['year'] == 2024)['coverage'] == 'partial-start'
    assert not next(row for row in insight['yearly'] if row['year'] == 2024)['calendar_complete']
    assert next(row for row in insight['child_area_bins'] if row['label'] == '500–999')['count'] == 2
    assert study(history, 2024, 2024, min_parent_area=2000)['summary']['split_families'] == 0
    exported = json.loads(history.export('2023-01-01', tmp_path / 'observed.geojson', area=history.area()).read_text(encoding='utf8'))
    assert exported['crs'] == 'EPSG:28992' and exported['coverage'].startswith('partial')
    assert len(exported['features']) == 1 and exported['features'][0]['geometry']['coordinates'][0][0][0] == 149880

    # A subsequent AGENCYP initial delivery may omit older vanished parcels; refreshing retains them.
    later_archive = tmp_path / 'later.zip'
    later_content = ('<m:delivery xmlns:m="urn:m" xmlns:p="urn:p" xmlns:h="urn:h" xmlns:g="http://www.opengis.net/gml/3.2">'
                     + _parcel('later', 13, '2026-01-01T12:00:00+01:00', None, 149920, 149940) + '</m:delivery>')
    with zipfile.ZipFile(later_archive, 'w') as z:
        z.writestr('kadastralekaart_perceel.gml', later_content)
    history.ingest(later_archive, snapshot='fixture', log=lambda _: None)
    assert history.meta()['versions'] == 4 and history.parcel('parent')['versions']

    app = App(data=tmp_path)
    app.history = lambda: history
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f'http://127.0.0.1:{server.server_address[1]}'
        def get(path):
            with urllib.request.urlopen(base + path) as response:
                return json.load(response)
        assert get('/api/history/meta')['versions'] == 4
        assert get('/api/history/meta')['timeline'][4]['year'] == 2020
        assert len(get('/api/history/map?date=2025-01-01')['features']) == 2
        assert get('/api/history/events?year=2024')[0]['type'] == 'split'
        assert get('/api/insights?from=2024&to=2024')['summary']['split_families'] == 1
        assert get('/api/insights?from=2024&to=2024&min_area=2000')['summary']['split_families'] == 0
        with pytest.raises(urllib.error.HTTPError) as error:
            get('/api/insights?from=2025&to=2024')
        assert error.value.code == 400
        assert get('/api/history/parcel/left')['predecessors'][0]['id'] == 'parent'
    finally:
        server.shutdown()
        server.server_close()


def test_small_boundary_sliver_is_not_a_split(tmp_path):
    instant = '2024-05-01T10:00:00+02:00'
    content = ('<m:delivery xmlns:m="urn:m" xmlns:p="urn:p" xmlns:h="urn:h" xmlns:g="http://www.opengis.net/gml/3.2">'
               + _parcel('old', 20, '2020-01-01T10:00:00+01:00', instant, 149880, 149905)
               + _parcel('new-large', 21, instant, None, 149880, 149904.75)
               + _parcel('new-sliver', 22, instant, None, 149904.75, 149905) + '</m:delivery>')
    archive = tmp_path / 'sliver.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('kadastralekaart_perceel.gml', content)
    history = History(Store(data=tmp_path))
    history.area = lambda snapshot=None: box(149800, 485200, 150000, 485450)
    history.ingest(archive, snapshot='fixture', log=lambda _: None)
    assert history.events(2024)[0]['type'] == 'boundary_transfer'
    assert study(history, 2024, 2024)['summary']['split_families'] == 0
