"""Snapshot-backed suggestions and user-confirmed development-field inputs.

Confirmation records the user's evidence and drawing assignment; it is not an
independent verification of planning rights or of a building permit.
"""
import hashlib
import json

from shapely.geometry import shape
from shapely.ops import unary_union

from ..field import DevelopmentField, FieldPart, suggest_neighbors
from .store import now


def _parts(store, snapshot):
    return {f['properties']['id']: FieldPart(ref=f['properties']['ref'], polygon=shape(f['geometry']),
                                             source=f'scout cadastral snapshot {snapshot}', snapshot=snapshot)
            for f in store.read_json(snapshot, 'parcels.geojson')['features']}


def suggestions(store, selected_id, snapshot=None):
    snapshot = snapshot or store.latest()
    parts = _parts(store, snapshot)
    if selected_id not in parts:
        raise LookupError(selected_id)
    by_ref = {p.ref: pid for pid, p in parts.items()}
    return [dict(id=by_ref[s.parts[1].ref], ref=s.parts[1].ref,
                 shared_edge_m=s.shared_edge_m, area_m2=round(s.parts[1].polygon.area))
            for s in suggest_neighbors(parts.values(), parts[selected_id].ref)]


def _field_id(snapshot, ids, residential_ids, evidence, residential_source, options):
    # A changed designation or assumption is a NEW field version. Never overwrite an
    # earlier field's runs or make its saved drawing refer to different inputs.
    key = json.dumps([snapshot, sorted(ids), sorted(residential_ids), evidence, residential_source, options],
                     sort_keys=True, separators=(',', ':'))
    return 'field-' + hashlib.sha256(key.encode('utf8')).hexdigest()[:16]


def confirm(store, snapshot, ids, residential_ids, evidence, residential_source, options=None):
    """Record one explicitly sourced field made from a suggested adjacent pair."""
    snapshot = snapshot or store.latest()
    if snapshot not in store.snapshots():
        raise ValueError('unknown snapshot')
    ids = tuple(ids)
    residential_ids = tuple(residential_ids)
    if len(ids) != 2 or len(set(ids)) != 2:
        raise ValueError('select exactly two different parcel ids')
    if not residential_ids or len(set(residential_ids)) != len(residential_ids) or not set(residential_ids) <= set(ids):
        raise ValueError('choose residential parcel ids from this field')
    evidence, residential_source = str(evidence).strip(), str(residential_source).strip()
    if not evidence or not residential_source:
        raise ValueError('field evidence and residential-area source are required')
    parts = _parts(store, snapshot)
    if any(pid not in parts for pid in ids):
        raise ValueError('a selected parcel is missing from the snapshot')
    if not any(s.parts[1].ref == parts[ids[1]].ref for s in suggest_neighbors(parts.values(), parts[ids[0]].ref)):
        raise ValueError('the selected parcels do not share a usable boundary')
    options = options or {}
    if options.get('kavel_type') not in ('standaard', 'landbouw', 'landschap'):
        raise ValueError('select an explicit kavel type for this field')
    if options.get('homes', 'equal') not in ('equal', 'mixed'):
        raise ValueError('unknown home mix')
    n = options.get('n', '2-5')
    lo, sep, hi = str(n).partition('-')
    if not lo.isdecimal() or sep and not hi.isdecimal() or not 1 <= int(lo) <= int(hi or lo) <= 12:
        raise ValueError('homes range must be between 1 and 12')
    normalized = dict(kavel_type=options['kavel_type'], n=str(n),
                      homes=options.get('homes', 'equal'))
    field_id = _field_id(snapshot, ids, residential_ids, evidence, residential_source, normalized)
    field = DevelopmentField(id=field_id, parts=tuple(parts[pid] for pid in ids),
                             residential_area=unary_union([parts[pid].polygon for pid in residential_ids]),
                             residential_source=residential_source, status='confirmed', evidence=evidence)
    values = dict(id=field.id, snapshot=snapshot, parts=list(ids), residential_parts=list(residential_ids),
                  evidence=evidence, residential_source=residential_source,
                  options=normalized, created=now())
    with store.db:
        store.db.execute('INSERT OR IGNORE INTO development_fields '
                         '(id, snapshot, parts, residential_parts, evidence, residential_source, options, created) '
                         'VALUES (:id, :snapshot, :parts, :residential_parts, :evidence, :residential_source, :options, :created)',
                         {**values, 'parts': json.dumps(values['parts']),
                          'residential_parts': json.dumps(values['residential_parts']),
                          'options': json.dumps(values['options'])})
    return get(store, field_id)


def get(store, field_id):
    row = store.db.execute('SELECT * FROM development_fields WHERE id = ?', (field_id,)).fetchone()
    if row is None:
        raise LookupError(field_id)
    return {**dict(row), **{name: json.loads(row[name]) for name in ('parts', 'residential_parts', 'options')}}


def for_parcel(store, parcel_id, snapshot=None):
    snapshot = snapshot or store.latest()
    rows = store.db.execute('SELECT id FROM development_fields WHERE snapshot = ? ORDER BY created DESC',
                            (snapshot,)).fetchall()
    out = [get(store, r['id']) for r in rows]
    return [dict(f, last_run=_last_run(store, f['id'])) for f in out if parcel_id in f['parts']]


def _last_run(store, field_id):
    row = store.db.execute('SELECT id, kind, status, summary, started FROM runs '
                           'WHERE parcel_id = ? ORDER BY id DESC LIMIT 1', (field_id,)).fetchone()
    return {**dict(row), 'summary': json.loads(row['summary'])} if row else None


def load(store, field_id):
    record = get(store, field_id)
    parts = _parts(store, record['snapshot'])
    if any(pid not in parts for pid in record['parts']):
        raise ValueError('a confirmed field has missing cadastral source data')
    field = DevelopmentField(id=field_id, parts=tuple(parts[pid] for pid in record['parts']),
                             residential_area=unary_union([parts[pid].polygon for pid in record['residential_parts']]),
                             residential_source=record['residential_source'], status='confirmed',
                             evidence=record['evidence'])
    agencyq = [f for f in store.read_json(record['snapshot'], 'agencyq.geojson')['features']
           if shape(f['geometry']).distance(field.polygon) <= 60]
    return record, field, field.as_parcel(agencyq)
