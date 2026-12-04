"""Dated snapshot of a region: plan zones, every cadastral parcel, AGENCYT buildings and dwellings, and AGENCYQ roads and water.

Sources (all open, no API key):
  plan      IMRO GML of the zoning plan (ruimtelijkeplannen.nl)
  cadastre  AGENCYP WFS Kadastrale Kaart v5 (kadastralekaartv5:Perceel), in tiles with paging
  AGENCYT       AGENCYP WFS AGENCYT v2 (agencyt:pand, agencyt:verblijfsobject), in tiles with paging
  AGENCYQ       AGENCYP OGC API AGENCYQ (roads and water), for the whole plan area
"""
import datetime as dt
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from shapely.geometry import box, shape
from shapely.ops import unary_union

from .. import __version__
from .. import market, sources
from ..project import _commit
from ..region import Region
from . import plan_gml, region_config
from .store import Store, now

WFS_AGENCYT = 'https://service.agencyp.nl/lv/agencyt/wfs/v2_0'


def _download(url, timeout=120):
    req = urllib.request.Request(url, headers={'User-Agent': 'parcelopt/0.2'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def wfs_features(base, type_name, bbox, page=1000):
    """All features of a WFS 2.0 layer inside a bbox (RD), paging with startIndex."""
    x0, y0, x1, y1 = bbox
    feats, start = [], 0
    while True:
        url = (f'{base}?service=WFS&version=2.0.0&request=GetFeature&typeNames={type_name}&outputFormat=application/json'
               f'&srsName=EPSG:28992&bbox={x0},{y0},{x1},{y1},EPSG:28992&count={page}&startIndex={start}')
        batch = sources._json(url, timeout=120)['features']
        feats += batch
        if len(batch) < page:
            return feats
        start += page


def tiles(area, step):
    x0, y0, x1, y1 = area.bounds
    return [(x, y, x + step, y + step) for x in range(int(x0), int(x1) + 1, step) for y in range(int(y0), int(y1) + 1, step)
            if box(x, y, x + step, y + step).intersects(area)]


def _by_tiles(base, type_name, area, step, key, workers=6):
    """Features of a layer over the tiles that cover the area, without duplicates."""
    with ThreadPoolExecutor(workers) as ex:
        batches = list(ex.map(lambda b: wfs_features(base, type_name, b), tiles(area, step)))
    out = {}
    for batch in batches:
        for f in batch:
            out[key(f)] = f
    return list(out.values())


def _parcel(f):
    p = f['properties']
    akr, section, number = p.get('AKRKadastraleGemeenteCodeWaarde'), p.get('sectie'), p.get('perceelnummer')
    props = dict(id=p.get('identificatieLokaalID'), project_id=f'{akr}-{section}-{number}',
                 ref=f"{p.get('kadastraleGemeenteWaarde')} {section} {number}", municipality=p.get('kadastraleGemeenteWaarde'),
                 akr=akr, section=section, number=number, cadastral_area=p.get('kadastraleGrootteWaarde'),
                 area_kind=p.get('soortGrootteWaarde'), valid_from=p.get('beginGeldigheid'), registered=p.get('tijdstipRegistratie'),
                 status=p.get('statusHistorieWaarde'))
    return dict(type='Feature', geometry=f['geometry'], properties=props)


def _clean(f):
    p = {k: v for k, v in f['properties'].items() if k != 'rdf_seealso'}
    return dict(type='Feature', geometry=f['geometry'], properties=p)


def extract(region='example_region', date=None, data=None, log=print):
    """Create the snapshot <data>/<region>/snapshots/<date>/ and register it. Returns the manifest."""
    t0 = time.time()
    cfg = region_config(region)
    store = Store(region, data)
    date = str(date or dt.date.today())
    folder = store.snapshot_dir(date, create=True)
    fc = lambda feats: dict(type='FeatureCollection', crs='EPSG:28992', features=feats)

    # plan: area and zones
    gml = _download(cfg['plan']['gml_url'])
    (folder / 'plan.gml').write_bytes(gml)
    meta, zones = plan_gml.parse(gml)
    meta.update(plan_id=cfg['plan']['id'], url=cfg['plan']['gml_url'])
    store.write_json(date, 'plan.geojson', fc(zones))
    store.write_json(date, 'plan_manifest.json', meta)
    area = unary_union([shape(z['geometry']) for z in zones if z['properties']['kind'] == cfg['plan']['area_object']])
    log(f"plan {meta.get('name')} ({meta.get('status')}, {meta.get('date')}): {area.area / 1e4:.0f} ha, {len(zones)} objects")

    # cadastre: parcels whose representative point is inside the plan area
    raw = _by_tiles(sources.WFS_AGENCYU, 'kadastralekaartv5:Perceel', area, cfg['tile_m'],
                    key=lambda f: f['properties'].get('identificatieLokaalID'))
    parcels = [_parcel(f) for f in raw if shape(f['geometry']).representative_point().within(area)]
    store.write_json(date, 'parcels.geojson', fc(parcels))
    log(f'cadastre: {len(parcels)} parcels in the plan area ({len(raw)} in the tiles)')

    # AGENCYT: buildings that touch the area and dwellings (points) inside it
    agencyt = cfg['agencyt_layers']
    buildings = [_clean(f) for f in _by_tiles(WFS_AGENCYT, agencyt['buildings'], area, cfg['tile_m'], key=lambda f: f['properties']['identificatie'])
                 if shape(f['geometry']).intersects(area)]
    dwellings = [_clean(f) for f in _by_tiles(WFS_AGENCYT, agencyt['dwellings'], area, cfg['tile_m'], key=lambda f: f['properties']['identificatie'])
                 if shape(f['geometry']).within(area)]
    store.write_json(date, 'agencyt_buildings.geojson', fc(buildings))
    store.write_json(date, 'agencyt_dwellings.geojson', fc(dwellings))
    log(f'AGENCYT: {len(buildings)} buildings, {len(dwellings)} units')

    # AGENCYQ: roads and water around and inside the area
    agencyq = sources.agencyq(area, margin=60.0, date=date, layers=tuple(cfg['agencyq_layers']))
    store.write_json(date, 'agencyq.geojson', agencyq)
    log(f"AGENCYQ: {len(agencyq['features'])} objects")

    reg = Region.load(region)
    model = market.model(reg)
    manifest = dict(region=region, date=date, created=now(), parcelopt=__version__, commit=_commit(), plan=meta,
                    counts=dict(plan_objects=len(zones), parcels=len(parcels), agencyt_buildings=len(buildings),
                                agencyt_units=len(dwellings), agencyq=len(agencyq['features'])),
                    plan_area_ha=round(area.area / 1e4, 1), profile_version=reg.profile_data.get('version'),
                    market_model=dict(source=model.get('source'), date=model.get('data_date')),
                    sources=dict(plan=cfg['plan']['gml_url'], cadastre=sources.WFS_AGENCYU, agencyt=WFS_AGENCYT, agencyq=sources.AGENCYQ_API.split('{')[0]),
                    seconds=round(time.time() - t0))
    store.write_json(date, 'manifest.json', manifest)
    store.register_snapshot(date, manifest)
    log(f'snapshot {date} in {folder} ({manifest["seconds"]} s)')
    return manifest
