"""Changes between two snapshots: parcels created, split, merged or removed, changed outlines, new buildings and
dwellings, and changed versions of the plan, the rules profile or the market model (which call for re-scoring)."""
import json

from shapely.geometry import shape

from .store import Store


def _parcels(store, date):
    return {f['properties']['id']: f for f in store.read_json(date, 'parcels.geojson')['features']}


def _features(store, date):
    return {r['id']: json.loads(r['features']) for r in store.db.execute('SELECT id, features FROM parcels WHERE snapshot = ?', (date,))}


def diff(store, old, new):
    a, b = _parcels(store, old), _parcels(store, new)
    gone, born = set(a) - set(b), set(b) - set(a)
    born_geoms = {i: shape(b[i]['geometry']) for i in born}
    splits, removed = [], []
    used = set()
    for i in sorted(gone):
        g = shape(a[i]['geometry'])
        parts = [j for j, h in born_geoms.items() if h.representative_point().within(g)]
        if parts:
            splits.append(dict(old=a[i]['properties']['ref'], new=sorted(b[j]['properties']['ref'] for j in parts)))
            used.update(parts)
        else:
            removed.append(a[i]['properties']['ref'])
    created = sorted(b[j]['properties']['ref'] for j in born - used)
    reshaped = sorted(b[i]['properties']['ref'] for i in set(a) & set(b)
                      if abs(shape(a[i]['geometry']).area - shape(b[i]['geometry']).area) > 1.0)
    fa, fb = _features(store, old), _features(store, new)
    built = sorted((fb[i]['ref'], fa[i]['dwellings'], fb[i]['dwellings']) for i in set(fa) & set(fb)
                   if fb[i]['dwellings'] != fa[i]['dwellings'] or fb[i]['buildings'] != fa[i]['buildings'])
    ma, mb = store.read_json(old, 'manifest.json'), store.read_json(new, 'manifest.json')
    versions = {k: (va, vb) for k, va, vb in (
        ('plan', ma['plan'].get('sha256'), mb['plan'].get('sha256')),
        ('profile', ma.get('profile_version'), mb.get('profile_version')),
        ('market', ma.get('market_model', {}).get('date'), mb.get('market_model', {}).get('date'))) if va != vb}
    return dict(old=old, new=new, splits=splits, removed=removed, created=created, reshaped=reshaped,
                buildings_changed=[dict(ref=r, dwellings_before=x, dwellings_after=y) for r, x, y in built],
                versions_changed=versions, rescore=bool(versions))
