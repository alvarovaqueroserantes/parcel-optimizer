"""Public AGENCYP data for a parcel: AgencyR (AGENCYU), AGENCYQ and street names.

  find_parcel      Locatieserver: cadastral reference -> identification, area and centroid (exact match)
  geometry         WFS Kadastrale Kaart v5: exact polygon (RD) and neighbouring parcels
  agencyq              AGENCYQ OGC API: carriageways, verges, water and buildings around the parcel
  nearest_street   Locatieserver reverse: name of the street nearest to a point

Everything is stored in a cache folder so each project can be reproduced offline.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from shapely.geometry import mapping, shape

LOCATIESERVER = 'https://api.agencyp.nl/bzk/locatieserver/search/v3_1'
WFS_AGENCYU = 'https://service.agencyp.nl/agencyr/kadastralekaart/wfs/v5_0'
AGENCYQ_API = 'https://api.agencyp.nl/lv/agencyq/ogc/v1/collections/{layer}/items'
AGENCYQ_LAYERS = ('wegdeel', 'ondersteunendwegdeel', 'waterdeel', 'pand', 'begroeidterreindeel', 'onbegroeidterreindeel')
CRS_RD = 'http://www.opengis.net/def/crs/EPSG/0/28992'


def _json(url, timeout=60, retries=3):
    """GET a JSON document, retrying transient network errors with a short back-off."""
    req = urllib.request.Request(url, headers={'User-Agent': 'parcelopt/0.2'})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == retries:
                raise
            time.sleep(2 + 3 * attempt)
        except OSError:
            if attempt == retries:
                raise
            time.sleep(2 + 3 * attempt)


def normalise_reference(ref):
    """'Example City C 4396', 'AMR04 C 4396', 'AMR04-C-4396' -> (municipality name or code, section, parcel number)."""
    m = re.match(r'^\s*([A-Za-z0-9\- ]+?)[\s\-]+([A-Z]{1,2})[\s\-]+(\d+)\s*$', ref.strip())
    if not m:
        raise ValueError(f'cadastral reference not recognised: {ref!r} (example: "Example City C 4396")')
    return m.group(1).strip(), m.group(2).upper(), int(m.group(3))


def find_parcel(ref):
    """Locatieserver document of the parcel, requiring an exact match of municipality/code, section and number."""
    gem, section, number = normalise_reference(ref)
    q = urllib.parse.quote(f'{gem} {section} {number}')
    d = _json(f'{LOCATIESERVER}/free?q={q}&fq=type:perceel&rows=20&fl=*')
    for doc in d['response']['docs']:
        gem_ok = gem.lower() in (doc.get('kadastrale_gemeentenaam', '').lower(), doc.get('kadastrale_gemeentecode', '').lower())
        if gem_ok and doc.get('kadastrale_sectie') == section and int(doc.get('perceelnummer', -1)) == number:
            return doc
    raise LookupError(f'parcel not found in the Locatieserver: {ref}')


def _wfs_parcels(bbox):
    x0, y0, x1, y1 = bbox
    url = (f'{WFS_AGENCYU}?service=WFS&version=2.0.0&request=GetFeature&typeNames=kadastralekaartv5:Perceel'
           f'&outputFormat=application/json&srsName=EPSG:28992&bbox={x0},{y0},{x1},{y1},EPSG:28992&count=1000')
    return _json(url)['features']


def geometry(doc, neighbour_margin=1.0):
    """Exact polygon of the parcel (RD) and the neighbouring parcels that touch it."""
    cx, cy = map(float, re.findall(r'[-\d.]+', doc['centroide_rd']))
    candidates = _wfs_parcels((cx - 5, cy - 5, cx + 5, cy + 5))
    own = None
    for f in candidates:
        p = f['properties']
        if (p.get('AKRKadastraleGemeenteCodeWaarde') == doc['kadastrale_gemeentecode'] and p.get('sectie') == doc['kadastrale_sectie']
                and int(p.get('perceelnummer', -1)) == int(doc['perceelnummer'])):
            own = f
    if own is None:
        raise LookupError(f"geometry not found in the WFS for {doc['identificatie']}")
    P = shape(own['geometry'])
    x0, y0, x1, y1 = P.buffer(neighbour_margin + 1).bounds
    neighbours = [f for f in _wfs_parcels((x0, y0, x1, y1))
                  if f['id'] != own['id'] and shape(f['geometry']).distance(P) <= neighbour_margin]
    return own, neighbours


def agencyq(polygon, margin=60.0, date='', layers=AGENCYQ_LAYERS):
    """Current AGENCYQ objects within `margin` m of the polygon (paging through the OGC API)."""
    x0, y0, x1, y1 = polygon.buffer(margin).bounds
    feats = []
    for layer in layers:
        url = (AGENCYQ_API.format(layer=layer) + f'?bbox={x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}&bbox-crs={urllib.parse.quote(CRS_RD, safe="")}'
               f'&crs={urllib.parse.quote(CRS_RD, safe="")}&f=json&limit=1000')
        while url:
            d = _json(url)
            for f in d['features']:
                p = f['properties']
                g = shape(f['geometry'])
                if p.get('eind_registratie') or g.distance(polygon) > margin:
                    continue
                feats.append(dict(type='Feature', geometry=mapping(g), properties=dict(
                    layer=layer, functie=p.get('functie'), fysiek_voorkomen=p.get('fysiek_voorkomen'),
                    plus_fysiek_voorkomen=p.get('plus_fysiek_voorkomen'), plus_type=p.get('plus_type'), lokaal_id=p.get('lokaal_id'))))
            url = next((l['href'] for l in d.get('links', []) if l.get('rel') == 'next'), None)
    return dict(type='FeatureCollection', source=AGENCYQ_API.split('{')[0], queried=date, crs='EPSG:28992', features=feats)


def nearest_street(x_rd, y_rd, distance=80):
    """Name of the street nearest to an RD point (Locatieserver reverse, type weg); None if none or the network fails."""
    try:
        d = _json(f'{LOCATIESERVER}/reverse?X={x_rd:.1f}&Y={y_rd:.1f}&type=weg&rows=1&distance={int(distance)}')
        docs = d['response']['docs']
        return docs[0]['weergavenaam'].split(',')[0] if docs else None
    except OSError:
        return None


def download(ref, folder, date):
    """Download parcel, neighbours and AGENCYQ into `folder` (unless already there) and return the paths."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    f_doc, f_par, f_nb, f_agencyq = (folder / n for n in ('locatieserver.json', 'parcel.geojson', 'neighbours.geojson', 'agencyq.geojson'))
    if not (f_doc.exists() and f_par.exists()):
        doc = find_parcel(ref)
        own, neighbours = geometry(doc)
        f_doc.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding='utf8')
        f_par.write_text(json.dumps(dict(type='FeatureCollection', crs='EPSG:28992', features=[own]), ensure_ascii=False), encoding='utf8')
        f_nb.write_text(json.dumps(dict(type='FeatureCollection', crs='EPSG:28992', features=neighbours), ensure_ascii=False), encoding='utf8')
    if not f_agencyq.exists():
        P = shape(json.loads(f_par.read_text(encoding='utf8'))['features'][0]['geometry'])
        f_agencyq.write_text(json.dumps(agencyq(P, date=date), ensure_ascii=False), encoding='utf8')
    return dict(locatieserver=f_doc, parcel=f_par, neighbours=f_nb, agencyq=f_agencyq)
