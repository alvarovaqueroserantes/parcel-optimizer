"""Historical cadastral outlines from AGENCYP's initial Kadastrale Kaart delta delivery.

This is an independent, append-only (by parcel ID and validity start) archive in the scout
data folder. An initial delivery contains many past versions, but is NOT guaranteed to
contain every vanished parcel. No old map is presented as a complete reconstruction.
"""
import datetime as dt
import hashlib
import json
import math
import sqlite3
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path

from shapely import wkb
from shapely.geometry import Polygon, box, mapping, shape
from shapely.ops import unary_union
from shapely.prepared import prep

from . import region_config
from .geo import geojson_wgs84
from .store import Store, now

API = 'https://api.agencyp.nl/agencyr/agencyu-kadastrale-kaart/download/v5_0'
SCHEMA = """
CREATE TABLE IF NOT EXISTS versions (
    id TEXT NOT NULL, start TEXT NOT NULL, end TEXT, section TEXT NOT NULL, number INTEGER NOT NULL,
    area_m2 REAL NOT NULL, geom BLOB NOT NULL, PRIMARY KEY (id, start));
CREATE INDEX IF NOT EXISTS versions_time ON versions(start, end);
CREATE INDEX IF NOT EXISTS versions_end ON versions(end);
CREATE TABLE IF NOT EXISTS imports (
    sha256 TEXT PRIMARY KEY, imported TEXT NOT NULL, source TEXT NOT NULL, snapshot TEXT NOT NULL,
    records INTEGER NOT NULL, in_region INTEGER NOT NULL, ignored INTEGER NOT NULL);
"""


def _utc(text):
    return dt.datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(dt.timezone.utc).isoformat(timespec='seconds')


def _text(element, name):
    found = element.find(f'.//{{*}}{name}')
    return found.text if found is not None else None


def _ring(element):
    values = [float(n) for n in element.text.split()]
    return list(zip(values[::2], values[1::2]))


def _geometry(element):
    polygon = element.find('.//{*}Polygon')
    if polygon is None:
        return None
    outer = polygon.find('./{*}exterior/{*}LinearRing/{*}posList')
    if outer is None:
        return None
    holes = polygon.findall('./{*}interior/{*}LinearRing/{*}posList')
    geom = Polygon(_ring(outer), [_ring(h) for h in holes])
    return geom if geom.is_valid else geom.buffer(0)


def shape_profile(geom):
    """Comparable shape indicators in metres; descriptive, not a legal boundary measurement."""
    perimeter = geom.length
    rect = geom.minimum_rotated_rectangle
    sides = [math.dist(a, b) for a, b in zip(list(rect.exterior.coords)[:-1], list(rect.exterior.coords)[1:])]
    return dict(area_m2=round(geom.area, 1), perimeter_m=round(perimeter, 1),
                compactness=round(4 * math.pi * geom.area / perimeter ** 2, 3) if perimeter else 0,
                elongation=round(max(sides) / min(sides), 2) if sides and min(sides) else None)


def _request(url, payload=None):
    body = json.dumps(payload).encode('utf8') if payload is not None else None
    req = urllib.request.Request(url, data=body, headers={'User-Agent': 'parcelopt/0.2',
                                   **({'Content-Type': 'application/json'} if body else {})})
    with urllib.request.urlopen(req, timeout=120) as response:
        return json.load(response)


def download(area, target, log=print):
    """Request one area-bounded initial delivery; wait for it, then archive the original ZIP."""
    request = _request(API + '/delta/custom', dict(featuretypes=['perceel'], format='gml',
                                                   geofilter=box(*area.bounds).wkt))
    status_url = 'https://api.agencyp.nl' + request['_links']['status']['href']
    for _ in range(120):
        state = _request(status_url)
        if state['status'] == 'COMPLETED':
            break
        if state['status'] in ('FAILED', 'CANCELLED'):
            raise RuntimeError(f"AGENCYP download: {state['status']}")
        time.sleep(3)
    else:
        raise TimeoutError('AGENCYP historical download did not finish in 6 minutes')
    url = 'https://api.agencyp.nl' + state['_links']['download']['href']
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'parcelopt/0.2'}), timeout=180) as response:
        with target.open('wb') as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
    log(f'AGENCYP initial historical delivery: {target} ({target.stat().st_size:,} bytes)')
    return target


class History:
    def __init__(self, store):
        self.store = store
        self.folder = store.root / 'historical'
        self.path = self.folder / 'history.sqlite'
        self._areas = {}

    def connect(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        return db

    def area(self, snapshot=None):
        snapshot = snapshot or self.store.latest()
        if snapshot in self._areas:
            return self._areas[snapshot]
        kind = region_config(self.store.region)['plan']['area_object']
        features = self.store.read_json(snapshot, 'plan.geojson')['features']
        area = unary_union([shape(f['geometry']) for f in features if f['properties']['kind'] == kind])
        self._areas[snapshot] = area
        return area

    def ingest(self, archive, snapshot=None, source='AGENCYP initial delta', log=print):
        """Stream GML into the temporal archive. Re-imports update ended versions; older versions are retained."""
        archive = Path(archive)
        snapshot = snapshot or self.store.latest()
        with archive.open('rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
        area = self.area(snapshot)
        intersects = prep(area)
        counts = Counter()
        db = self.connect()
        try:
            if db.execute('SELECT 1 FROM imports WHERE sha256 = ?', (checksum,)).fetchone():
                return dict(already_imported=True, sha256=checksum)
            with zipfile.ZipFile(archive) as z:
                names = [n for n in z.namelist() if n.lower().endswith('perceel.gml')]
                if len(names) != 1:
                    raise ValueError(f'expected one perceel.gml in AGENCYP delivery: {names}')
                with z.open(names[0]) as stream, db:
                    parser = ET.iterparse(stream, events=('start', 'end'))
                    _, root = next(parser)
                    for event, element in parser:
                        if event == 'end' and element.tag.endswith('}Perceel'):
                            counts['records'] += 1
                            hist = element.find('./{*}historie')
                            begin, end = _text(hist, 'beginGeldigheid'), _text(hist, 'eindGeldigheid')
                            if _text(hist, 'waarde') != 'Geldig' or not begin or (end and _utc(end) <= _utc(begin)):
                                counts['ignored'] += 1
                                continue
                            geom = _geometry(element)
                            if geom is None:
                                counts['unsupported'] += 1
                                continue
                            if geom.is_empty or not intersects.intersects(geom) or geom.intersection(area).area <= 1:
                                continue
                            ident, section, number = _text(element, 'identificatie'), _text(element, 'sectie'), _text(element, 'perceelnummer')
                            db.execute('''INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(id, start) DO UPDATE SET end=excluded.end, section=excluded.section,
                                number=excluded.number, area_m2=excluded.area_m2, geom=excluded.geom''',
                                (ident, _utc(begin), _utc(end) if end else None, section, int(number),
                                 round(geom.area, 2), sqlite3.Binary(wkb.dumps(geom))))
                            counts['in_region'] += 1
                        elif event == 'end' and element.tag.endswith('}mutatieGroep'):
                            root.clear()           # release streamed GML; each mutation group has one parcel
                    db.execute('INSERT INTO imports VALUES (?, ?, ?, ?, ?, ?, ?)',
                               (checksum, now(), source, snapshot, counts['records'], counts['in_region'], counts['ignored']))
            log(f"historical: {counts['in_region']:,} versions in Example District; {counts['ignored']:,} audit/zero-duration records skipped")
            return dict(counts, sha256=checksum, snapshot=snapshot)
        finally:
            db.close()

    def meta(self):
        if not self.path.exists():
            return dict(ready=False)
        with self.connect() as db:
            lo, hi, n = db.execute('SELECT MIN(start), MAX(start), COUNT(*) FROM versions').fetchone()
            earliest_end = db.execute('SELECT MIN(end) FROM versions WHERE end IS NOT NULL').fetchone()[0]
            imports = [dict(r) for r in db.execute('SELECT * FROM imports ORDER BY imported DESC')]
            timeline = []
            if n:
                for year in range(2016, dt.date.today().year + 1):
                    day = min(dt.date(year, 12, 31), dt.date.today())
                    at = (dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=dt.timezone.utc)
                          - dt.timedelta(seconds=1)).isoformat(timespec='seconds')
                    observed = db.execute('SELECT COUNT(*) FROM versions WHERE start <= ? AND (end IS NULL OR end > ?)',
                                          (at, at)).fetchone()[0]
                    ended = db.execute('SELECT COUNT(*) FROM versions WHERE end >= ? AND end < ?',
                                       (f'{year}-01-01', f'{year + 1}-01-01')).fetchone()[0]
                    timeline.append(dict(year=year, date=day.isoformat(), observed=observed, ended=ended,
                                         coverage='fragmentary' if not earliest_end or year < int(earliest_end[:4]) else 'unverified'))
            return dict(ready=bool(n), versions=n, first_observed=lo[:10] if lo else None,
                        last_observed=hi[:10] if hi else None, first_expiry_in_archive=earliest_end[:10] if earliest_end else None,
                        coverage='unverified: older absent parcels may be missing', imports=imports, timeline=timeline)

    def state(self, date, area=None):
        """Observed outlines valid at the end of a day. Not an assertion of complete coverage."""
        day = dt.date.fromisoformat(date)
        at = dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=dt.timezone.utc) - dt.timedelta(microseconds=1)
        timestamp = at.isoformat(timespec='seconds')
        scope = area if area is not None else self.area()
        features = []
        with self.connect() as db:
            for row in db.execute('SELECT * FROM versions WHERE start <= ? AND (end IS NULL OR end > ?)', (timestamp, timestamp)):
                g = wkb.loads(row['geom']).intersection(scope)
                if g.is_empty or g.area <= 1:
                    continue
                features.append(dict(type='Feature', geometry=geojson_wgs84(g, simplify=0.6),
                                     properties=dict(id=row['id'], ref=f'Example City {row["section"]} {row["number"]}',
                                                     **shape_profile(wkb.loads(row['geom'])), start=row['start'][:10])))
        return dict(type='FeatureCollection', features=features)

    def export(self, date, dest, area=None):
        """Write observed polygons and shape profiles in RD (EPSG:28992), without map simplification."""
        day = dt.date.fromisoformat(date)
        at = (dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=dt.timezone.utc)
              - dt.timedelta(seconds=1)).isoformat(timespec='seconds')
        scope = area if area is not None else self.area()
        features = []
        with self.connect() as db:
            for row in db.execute('SELECT * FROM versions WHERE start <= ? AND (end IS NULL OR end > ?)', (at, at)):
                original = wkb.loads(row['geom'])
                clipped = original.intersection(scope)
                if clipped.is_empty or clipped.area <= 1:
                    continue
                features.append(dict(type='Feature', geometry=mapping(clipped),
                                     properties=dict(id=row['id'], ref=f'Example City {row["section"]} {row["number"]}',
                                                     start=row['start'], end=row['end'], **shape_profile(original))))
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(dict(type='FeatureCollection', crs='EPSG:28992', observed_date=date,
                                        coverage='partial/unverified: absent historical parcels may be missing',
                                        source='AGENCYP Kadastrale Kaart initial delta archive', features=features),
                                   ensure_ascii=False), encoding='utf8')
        return dest

    def parcel(self, ident):
        """All observed versions and immediate spatial/temporal neighbours of a cadastral ID."""
        with self.connect() as db:
            rows = list(db.execute('SELECT * FROM versions WHERE id = ? ORDER BY start', (ident,)))
            if not rows:
                return dict(id=ident, versions=[], predecessors=[], successors=[])

            def overlaps(when, column, geom):
                if not when:
                    return []
                found = []
                for r in db.execute(f'SELECT * FROM versions WHERE {column} = ? AND id != ?', (when, ident)):
                    a = wkb.loads(r['geom']).intersection(geom).area
                    if a > 1:
                        found.append(dict(id=r['id'], ref=f'Example City {r["section"]} {r["number"]}', overlap_m2=round(a, 1)))
                return sorted(found, key=lambda x: -x['overlap_m2'])

            first, last = rows[0], rows[-1]
            versions = [dict(start=r['start'], end=r['end'], **shape_profile(wkb.loads(r['geom'])),
                             geometry=geojson_wgs84(wkb.loads(r['geom']), simplify=0.4)) for r in rows]
            return dict(id=ident, ref=f'Example City {first["section"]} {first["number"]}', versions=versions,
                        predecessors=overlaps(first['start'], 'end', wkb.loads(first['geom'])),
                        successors=overlaps(last['end'], 'start', wkb.loads(last['geom'])))

    def events(self, year):
        """Geometric changes observed during one year; not administrative approvals.

        Distinguish a meaningful split from a narrow boundary transfer. A new ID with one
        predecessor may be a renumbering OR part of a merger, so it remains 'successor'.
        """
        year = int(year)
        if not 1900 <= year <= dt.date.today().year:
            raise ValueError('year outside the cadastral archive')
        events = []
        with self.connect() as db:
            ended = db.execute('SELECT * FROM versions WHERE end >= ? AND end < ? ORDER BY end',
                               (f'{year}-01-01', f'{year + 1}-01-01')).fetchall()
            births = {}
            for old in ended:
                g = wkb.loads(old['geom'])
                instant = old['end']
                if instant not in births:
                    births[instant] = db.execute('SELECT * FROM versions WHERE start = ?', (instant,)).fetchall()
                same_id = next((r for r in births[instant] if r['id'] == old['id']), None)
                if same_id:
                    if g.symmetric_difference(wkb.loads(same_id['geom'])).area > 1:
                        events.append(dict(type='shape_change', date=instant, id=old['id'],
                                           ref=f'Example City {old["section"]} {old["number"]}', children=[], coverage=None))
                    continue
                matches = [(r, g.intersection(wkb.loads(r['geom'])).area) for r in births[instant]
                           if r['id'] != old['id'] and g.intersects(wkb.loads(r['geom']))]
                matches = [(r, a) for r, a in matches if a > 1]
                covered = unary_union([wkb.loads(r['geom']) for r, _ in matches]).intersection(g).area / g.area if matches else 0
                significant = sum(a >= 50 and a / g.area >= 0.05 for _, a in matches)
                kind = ('unresolved' if not matches else 'partial' if covered < 0.98 else
                        'split' if significant >= 2 else 'boundary_transfer' if len(matches) > 1 else 'successor')
                events.append(dict(type=kind, date=instant, id=old['id'],
                                   ref=f'Example City {old["section"]} {old["number"]}', coverage=round(covered, 3),
                                   children=[dict(id=r['id'], ref=f'Example City {r["section"]} {r["number"]}',
                                                  overlap_m2=round(a, 1)) for r, a in sorted(matches, key=lambda x: -x[1])]))
        return events


def import_history(store, snapshot=None, archive=None, log=print):
    """Fetch one initial historical delivery or re-use a local AGENCYP ZIP, then ingest it."""
    history = History(store)
    snapshot = snapshot or store.latest()
    if archive is None:
        target = history.folder / 'sources' / f'agencyp-initial-{dt.date.today()}.zip'
        if not target.exists():
            download(history.area(snapshot), target, log=log)
        archive = target
    return history.ingest(archive, snapshot=snapshot, log=log)
