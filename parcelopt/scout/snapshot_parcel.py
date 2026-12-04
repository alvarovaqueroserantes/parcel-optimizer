"""A machine Parcel built from a snapshot (no network): outline, AGENCYQ around it and the decision's options."""
import json

from shapely.geometry import shape

from ..parcel import Parcel
from .decide import latest_answers
from .rank import find


def _range(text):
    a, _, b = str(text).partition('-')
    return range(int(a), int(b or a) + 1)


def parcel_and_options(store, ref, snapshot=None):
    """(feature row, Parcel, machine options) for a parcel; the options come from the latest approval if any."""
    f = find(store, ref, snapshot)
    date = f['snapshot']
    geom = next(x for x in store.read_json(date, 'parcels.geojson')['features'] if x['properties']['id'] == f['id'])
    poly = shape(geom['geometry'])
    near = [b for b in store.read_json(date, 'agencyq.geojson')['features'] if shape(b['geometry']).distance(poly) <= 60]
    parcel = Parcel(id=f['project_id'], polygon=poly, agencyq=near, cadastral_area=f.get('cadastral_area'),
                    driveway_access=f.get('access') == 'driveway')
    ans = latest_answers(store, f['id']) or {}
    hb = f.get('homes_best') or 3
    opts = dict(kavel_type=ans.get('kavel_type') or f['kavel_type'], n=ans.get('n') or f'{max(1, hb // 2)}-{hb}',
                homes=ans.get('homes') or 'equal', bopa_landbouw=bool(ans.get('bopa_landbouw')),
                road_strip='counted' if ans.get('road_strip') == 'counted' else 'both',
                driveway_access=f.get('access') == 'driveway', permits=ans.get('permits'))
    return f, parcel, opts


def snapshot_files(store, f, folder):
    """Write the snapshot data of a parcel in the layout of a machine project (projects/<id>/data)."""
    date = f['snapshot']
    folder.mkdir(parents=True, exist_ok=True)
    feats = store.read_json(date, 'parcels.geojson')['features']
    own = next(x for x in feats if x['properties']['id'] == f['id'])
    poly = shape(own['geometry'])
    neighbours = [x for x in feats if x['properties']['id'] != f['id'] and shape(x['geometry']).distance(poly) <= 1.0]
    agencyq = store.read_json(date, 'agencyq.geojson')
    agencyq = dict(agencyq, features=[b for b in agencyq['features'] if shape(b['geometry']).distance(poly) <= 60])
    p = own['properties']
    doc = dict(identificatie=f['project_id'], kadastrale_grootte=p.get('cadastral_area'), kadastrale_gemeentenaam=p.get('municipality'),
               kadastrale_gemeentecode=p.get('akr'), kadastrale_sectie=p.get('section'), perceelnummer=p.get('number'),
               weergavenaam=p['ref'], source=f'parcelopt scout snapshot {date}')
    fc = lambda x: dict(type='FeatureCollection', crs='EPSG:28992', features=x)
    (folder / 'locatieserver.json').write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding='utf8')
    (folder / 'parcel.geojson').write_text(json.dumps(fc([own]), ensure_ascii=False), encoding='utf8')
    (folder / 'neighbours.geojson').write_text(json.dumps(fc(neighbours), ensure_ascii=False), encoding='utf8')
    (folder / 'agencyq.geojson').write_text(json.dumps(agencyq, ensure_ascii=False), encoding='utf8')
    return folder
