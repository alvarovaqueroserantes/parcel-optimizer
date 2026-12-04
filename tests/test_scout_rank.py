"""Scout phase 3: ranking, decisions, manual fields and snapshot diff on the mini-region."""
import json
import shutil

import pytest

from parcelopt.scout import decide as D
from parcelopt.scout import features as F
from parcelopt.scout import rank as R
from parcelopt.scout.diff import diff
from parcelopt.scout.store import Store
from conftest import FIXTURES

DATE = '2026-10-07'


@pytest.fixture()
def store(tmp_path):
    st = Store('example_region', data=tmp_path)
    shutil.copytree(FIXTURES / 'scout/mini_snapshot', st.snapshot_dir(DATE))
    F._W.clear()
    F.analyse('example_region', DATE, data=tmp_path, workers=2, log=lambda *a: None)
    return st


def test_parse_ref():
    assert R.parse_ref('Example City C 4399') == R.parse_ref('C4399') == R.parse_ref('AMR04-C-4399') == ('C', 4399)
    with pytest.raises(ValueError):
        R.parse_ref('nonsense')


def test_rank_filters_order_and_explanation(store):
    ranked, excluded = R.rank(store, DATE)
    refs = [f['ref'] for f in ranked]
    assert 'Example City C 4396' in refs and 'Example City C 4399' in refs
    assert refs.index('Example City C 4396') < refs.index('Example City C 4399')          # more margin from new homes
    assert all(f['in_scope'] and f['in_development'] and f['red_allowed'] for f in ranked)
    reasons = {f['ref']: f['excluded'] for f in excluded}
    assert reasons['Example City C 5636'] == 'plan zone does not allow a roodkavel'
    margins = [f['margin_uplift'] for f in ranked if f['margin_uplift'] is not None]
    assert margins == sorted(margins, reverse=True)
    top = ranked[0]
    assert top['rank'] == 1 and 'homes' in top['explanation'] and 'kavel' in top['explanation']
    all_sizes, _ = R.rank(store, DATE, dict(in_scope=False))
    assert len(all_sizes) > len(ranked)
    by_uplift, _ = R.rank(store, DATE, order=('-homes_uplift',))
    ups = [f['homes_uplift'] for f in by_uplift]
    assert ups == sorted(ups, reverse=True)


def test_decisions_keep_history_and_hide_rejected(store):
    f = R.find(store, 'C4399', DATE)
    with pytest.raises(ValueError):
        D.decide(store, f, 'reject')                                             # a rejection needs a reason
    D.decide(store, f, 'hold', 'ask the owner first')
    D.decide(store, f, 'approve', 'good frontage', dict(kavel_type='standaard', n='1-5'))
    h = D.history(store, f['id'])
    assert [d['decision'] for d in h] == ['hold', 'approve'] and h[-1]['answers']['n'] == '1-5'
    assert D.latest_answers(store, f['id']) == dict(kavel_type='standaard', n='1-5')
    assert R.find(store, 'C4399', DATE)['decision'] == 'approve'
    D.decide(store, f, 'reject', 'owner not interested')
    ranked, excluded = R.rank(store, DATE)
    assert 'Example City C 4399' not in [x['ref'] for x in ranked]
    assert R.rank(store, DATE, dict(hide_rejected=False))[0]


def test_manual_fields_and_notes(store):
    f = R.find(store, 'Example City C 4396', DATE)
    D.set_manual(store, f, for_sale=True, woz_eur=950000)
    vals = D.set_manual(store, f, owner_type='private')
    assert vals == dict(for_sale=1, woz_eur=950000.0, owner_type='private')
    with pytest.raises(ValueError):
        D.set_manual(store, f, owner_type='alien')
    D.add_note(store, f, 'listed on funda', source='user')
    assert D.notes(store, f['id'])[0]['text'] == 'listed on funda'
    assert R.find(store, 'C4396', DATE)['manual']['for_sale'] == 1


def test_diff_detects_split_and_new_buildings(store):
    new = '2026-11-07'
    shutil.copytree(store.snapshot_dir(DATE), store.snapshot_dir(new))
    parcels = store.read_json(new, 'parcels.geojson')
    from shapely.geometry import shape, box, mapping
    target = next(f for f in parcels['features'] if f['properties']['ref'] == 'Example City C 4399')
    g = shape(target['geometry'])
    x0, y0, x1, y1 = g.bounds
    halves = [g.intersection(box(x0, y0, (x0 + x1) / 2, y1)), g.intersection(box((x0 + x1) / 2, y0, x1, y1))]
    parcels['features'].remove(target)
    for k, h in enumerate(halves):
        props = dict(target['properties'], id=f'split{k}', ref=f'Example City C 99{k}', project_id=f'AMR04-C-99{k}')
        parcels['features'].append(dict(type='Feature', geometry=mapping(h), properties=props))
    store.write_json(new, 'parcels.geojson', parcels)
    m = store.read_json(new, 'manifest.json')
    m['market_model']['date'] = '2026-11-01'
    store.write_json(new, 'manifest.json', m)
    F._W.clear()
    F.analyse('example_region', new, data=store.root.parent, workers=2, log=lambda *a: None)
    d = diff(store, DATE, new)
    assert d['splits'] == [dict(old='Example City C 4399', new=['Example City C 990', 'Example City C 991'])]
    assert d['removed'] == [] and d['created'] == []
    assert d['versions_changed'] == {'market': ('2026-10-06', '2026-11-01')} and d['rescore']


def test_ask_uses_opencode_default_model(store, monkeypatch):
    import subprocess
    from parcelopt.scout import ask as A
    seen = {}

    def fake_run(argv, cwd, **kw):
        seen.update(argv=argv, cwd=cwd, card=open(argv[argv.index('-f') + 1], encoding='utf8').read())
        out = '\n'.join(json.dumps(e) for e in (
            {'type': 'step_start', 'part': {}}, {'type': 'text', 'part': {'type': 'text', 'text': 'Check the access first.'}},
            {'type': 'step_finish', 'part': {'reason': 'stop'}}))
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr='')

    monkeypatch.delenv('PARCELOPT_ASSISTANT', raising=False)
    monkeypatch.delenv('PARCELOPT_ASSISTANT_MODEL', raising=False)
    monkeypatch.setattr(A.shutil, 'which', lambda name: f'/bin/{name}')
    monkeypatch.setattr(A.subprocess, 'run', fake_run)
    answer = A.ask(store, 'C4396', 'What would you check first?', DATE)
    assert answer == 'Check the access first.'
    assert seen['argv'][:2] == ['/bin/opencode', 'run'] and '-m' not in seen['argv']          # opencode's default model
    assert 'Example City C 4396' in seen['card'] and 'What would you check first?' in seen['card']
    note = D.notes(store, R.find(store, 'C4396', DATE)['id'])[-1]
    assert note['source'] == 'opencode' and note['text'].endswith('Check the access first.')
    monkeypatch.setenv('PARCELOPT_ASSISTANT_MODEL', 'anthropic/claude-sonnet-5-5')
    A.ask(store, 'C4396', 'Again?', DATE)
    assert seen['argv'][-2:] == ['-m', 'anthropic/claude-sonnet-5-5']
