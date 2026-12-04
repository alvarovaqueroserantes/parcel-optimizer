"""Shortlist of a snapshot: hard filters, configurable ordering and a textual explanation per parcel.

There is no single mandatory score. Each parcel keeps its parameters by family; the ordering is a list of keys (default:
estimated margin of the new homes, then new homes, then fewer friction flags) and every key can be changed.
"""
import json
import re

from .store import Store

DEFAULT_ORDER = ('-margin_uplift', '-homes_uplift', 'friction_count')
FRICTION_FLAGS = ('friction_irregular', 'friction_access_unknown', 'friction_driveway_access', 'friction_below_scope',
                  'friction_above_scope',
                  'friction_kavel_to_confirm', 'under_construction')


def parse_ref(text):
    """'C4399', 'C 4399', 'Example City C 4399', 'AMR04-C-4399' -> ('C', 4399)."""
    m = re.search(r'([A-Z]{1,2})[\s\-]*(\d+)\s*$', text.strip().upper())
    if not m:
        raise ValueError(f'parcel reference not recognised: {text!r} (example: "Example City C 4399" or "C4399")')
    return m.group(1), int(m.group(2))


def derived(f):
    """Indicators computed from the parameters (kept separate so the stored parameters stay raw)."""
    homes, uplift, margin = f.get('homes_best'), f.get('homes_uplift'), f.get('margin_best')
    share = (max(0, uplift) / homes) if homes and uplift is not None else None
    friction = sum(1 for k in FRICTION_FLAGS if f.get(k)) + len(f.get('warnings') or [])
    return dict(margin_uplift=round(margin * share) if margin is not None and share is not None else None, friction_count=friction)


def exclusion(f, filters):
    """Reason why a parcel is filtered out, or None."""
    if not f['in_development']:
        return 'outside the development zone (art. 13 does not apply)'
    if not f['red_allowed']:
        return 'plan zone does not allow a roodkavel'
    if filters.get('require_access') and f.get('access') == 'unknown':
        return 'access not found in the AGENCYQ'
    if filters.get('in_scope', True) and not f['in_scope']:
        return 'outside the machine size scope'
    if f.get('homes_best') is None:
        return 'no potential computed'
    if filters.get('min_uplift') is not None and (f.get('homes_uplift') or 0) < filters['min_uplift']:
        return f"fewer than {filters['min_uplift']} new homes"
    if filters.get('min_area') and f['area'] < filters['min_area']:
        return f"smaller than {filters['min_area']} m2"
    if filters.get('max_area') and f['area'] > filters['max_area']:
        return f"larger than {filters['max_area']} m2"
    if filters.get('hide_rejected', True) and f.get('decision') == 'reject':
        return 'rejected by the reviewer'
    if filters.get('exclude_under_construction') and f.get('under_construction'):
        return 'construction in progress'
    return None


def explain(f):
    parts = []
    if f.get('homes_best'):
        parts.append(f"up to {f['homes_best']} homes of ~{f['living_best']:.0f} m2 "
                     f"({f['dwellings']} existing, +{f.get('homes_uplift')})")
    if f.get('margin_best') is not None:
        parts.append(f"margin up to EUR {f['margin_best'] / 1e6:.2f} M (new homes ~{(f.get('margin_uplift') or 0) / 1e6:.2f} M)")
    if f.get('machine_margin') is not None:
        parts.append(f"machine ({f['machine_run']} run): {f['machine_homes']} homes, EUR {f['machine_margin'] / 1e6:.2f} M")
    elif f.get('last_run') and f['last_run']['status'] not in ('running',):
        parts.append(f"machine ({f['last_run']['kind']} run): {f['last_run']['status']}")
    if f.get('access') == 'unknown':
        parts.append(f"{f['area']:,.0f} m2, access not found in the AGENCYQ (check)"
                     + (', water' if f.get('water_contact_m') else ''))
    else:
        via = 'driveway (check right of way)' if f.get('access') == 'driveway' else 'street'
        parts.append(f"{f['area']:,.0f} m2, {f['street_contact_m']:.0f} m of {via} on {f['street_orientation'] or '-'}"
                     + (', corner' if f.get('corner') else '') + (', water' if f.get('water_contact_m') else ''))
    if f.get('road_inside_m2', 0) >= 1:
        parts.append(f"carriageway inside {f['road_inside_m2']:.0f} m2")
    if f.get('footprint_m2'):
        parts.append(f"{f['footprint_m2']:.0f} m2 built" + (' (construction in progress)' if f.get('under_construction') else ''))
    parts.append(f"kavel {f['kavel_type']} ({f['kavel_certainty']})")
    parts += f.get('warnings') or []
    return '; '.join(parts)


def load(store, snapshot=None):
    """Parameters of every parcel of a snapshot, joined with the latest decision, manual fields and last run."""
    snapshot = snapshot or store.latest()
    db = store.db
    decisions = {r['parcel_id']: dict(r) for r in db.execute(
        'SELECT * FROM decisions WHERE id IN (SELECT MAX(id) FROM decisions GROUP BY parcel_id)')}
    manual = {r['parcel_id']: dict(r) for r in db.execute('SELECT * FROM manual')}
    runs = {r['parcel_id']: dict(r) for r in db.execute('SELECT * FROM runs WHERE id IN (SELECT MAX(id) FROM runs GROUP BY parcel_id)')}
    checked = {}                                     # best machine result per parcel (quick or full runs)
    for r in db.execute("SELECT parcel_id, kind, summary FROM runs WHERE status IN ('done', 'committed', 'pushed')"):
        for p in json.loads(r['summary'] or '{}').get('proposals', []):
            if r['parcel_id'] not in checked or p['margin'] > checked[r['parcel_id']]['margin']:
                checked[r['parcel_id']] = dict(p, kind=r['kind'])
    out = []
    for row in db.execute('SELECT features FROM parcels WHERE snapshot = ?', (snapshot,)):
        f = json.loads(row['features'])
        f.update(derived(f))
        d = decisions.get(f['id'])
        f['decision'] = d['decision'] if d else None
        f['decision_reason'] = d['reason'] if d else None
        f['manual'] = {k: v for k, v in (manual.get(f['id']) or {}).items() if k not in ('parcel_id', 'ref')}
        r = runs.get(f['id'])
        f['last_run'] = dict(kind=r['kind'], status=r['status'], branch=r['branch'], finished=r['finished']) if r else None
        c = checked.get(f['id'])
        f['machine_homes'], f['machine_margin'], f['machine_run'] = (c['n'], c['margin'], c['kind']) if c else (None, None, None)
        out.append(f)
    if not out:
        raise LookupError(f'snapshot {snapshot} has no parameters: run `python -m parcelopt scout analyse` first')
    return out


def _key(order):
    def k(f):
        out = []
        for key in order:
            desc = key.startswith('-')
            v = f.get(key.lstrip('-'))
            missing = v is None
            v = 0 if missing else (float(v) if isinstance(v, (int, float, bool)) else 0)
            out += [missing, -v if desc else v]
        return out
    return k


def rank(store, snapshot=None, filters=None, order=DEFAULT_ORDER):
    """(ranked, excluded): ranked parcels with position and explanation, and the filtered-out ones with the reason."""
    filters = filters or {}
    ranked, excluded = [], []
    for f in load(store, snapshot):
        reason = exclusion(f, filters)
        if reason:
            f['excluded'] = reason
            excluded.append(f)
        else:
            ranked.append(f)
    ranked.sort(key=_key(order))
    for i, f in enumerate(ranked, 1):
        f['rank'] = i
        f['explanation'] = explain(f)
    return ranked, excluded


def find(store, text, snapshot=None):
    section, number = parse_ref(text)
    for f in load(store, snapshot):
        if f['ref'].split()[-2:] == [section, str(number)]:
            f['explanation'] = explain(f)
            return f
    raise LookupError(f'{text} is not in the snapshot')
