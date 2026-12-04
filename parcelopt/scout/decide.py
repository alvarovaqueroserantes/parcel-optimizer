"""Human decisions and manual fields per parcel. Decisions are never overwritten: the history is kept."""
import json

from .store import now

DECISIONS = ('approve', 'reject', 'hold')
OWNER_TYPES = ('private', 'municipality', 'state', 'unknown')


def decide(store, parcel, decision, reason='', answers=None, snapshot=None):
    """Record a decision on a parcel (dict from rank.find/load). `answers`: kavel type, permits, road strip, homes range..."""
    if decision not in DECISIONS:
        raise ValueError(f'decision must be one of {DECISIONS}')
    if decision == 'reject' and not reason:
        raise ValueError('a rejection needs a reason')
    store.db.execute('INSERT INTO decisions (parcel_id, ref, decision, reason, answers, snapshot, created) VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (parcel['id'], parcel['ref'], decision, reason, json.dumps(answers or {}), snapshot or parcel.get('snapshot'), now()))
    store.db.commit()


def history(store, parcel_id):
    rows = store.db.execute('SELECT * FROM decisions WHERE parcel_id = ? ORDER BY id', (parcel_id,))
    return [dict(r, answers=json.loads(r['answers'] or '{}')) for r in rows]


def latest_answers(store, parcel_id):
    h = [d for d in history(store, parcel_id) if d['decision'] == 'approve']
    return h[-1]['answers'] if h else None


def set_manual(store, parcel, for_sale=None, woz_eur=None, owner_type=None):
    if owner_type is not None and owner_type not in OWNER_TYPES:
        raise ValueError(f'owner type must be one of {OWNER_TYPES}')
    cur = store.db.execute('SELECT * FROM manual WHERE parcel_id = ?', (parcel['id'],)).fetchone()
    cur = dict(cur) if cur else {}
    vals = dict(for_sale=cur.get('for_sale') if for_sale is None else int(bool(for_sale)),
                woz_eur=cur.get('woz_eur') if woz_eur is None else float(woz_eur),
                owner_type=cur.get('owner_type') if owner_type is None else owner_type)
    store.db.execute('INSERT OR REPLACE INTO manual VALUES (?, ?, ?, ?, ?, ?)',
                     (parcel['id'], parcel['ref'], vals['for_sale'], vals['woz_eur'], vals['owner_type'], now()))
    store.db.commit()
    return vals


def add_note(store, parcel, text, source='user'):
    store.db.execute('INSERT INTO notes (parcel_id, ref, source, text, created) VALUES (?, ?, ?, ?, ?)',
                     (parcel['id'], parcel['ref'], source, text, now()))
    store.db.commit()


def notes(store, parcel_id):
    return [dict(r) for r in store.db.execute('SELECT * FROM notes WHERE parcel_id = ? ORDER BY id', (parcel_id,))]
