"""Presentation generated from the saved results of C4399 (no network, no optimisation)."""
import json
import re

from parcelopt.project import Project
from parcelopt.report import generate, plan
from conftest import FIXTURES


def test_presentation_c4399(tmp_path):
    dest = generate(Project('Example City C 4399', root=FIXTURES / 'projects'), dest=tmp_path / 'c4399.html')
    html = dest.read_text(encoding='utf8')
    assert '__' not in re.sub(r'<script.*?</script>', '', html, flags=re.S)       # no placeholders left
    data = json.loads(re.search(r'const DATA = (\{.*?\});\n', html, re.S).group(1))
    t, props = data['text'], data['proposals']
    assert 'C4399' in t['h1'] and 'Titus Brandsmalaan' in t['lead']
    assert 'north-west side' in t['site'] and 'road surface' not in t['site']      # water behind, no carriageway inside
    assert props and all(p['badges'][0][0].startswith('✓') for p in props)
    assert not any('road strip' in h.lower() for h, _ in t['agree'])                # no condition on the carriageway
    assert all(len(p['plots']) == p['n'] for p in props)


def test_plan_drawing_payload():
    """The review app's drawing payload: same geometry as the presentation, from an in-memory Parcel."""
    pr = Project('Example City C 4399', root=FIXTURES / 'projects')
    proposals = pr.read('results/proposals.json')
    payload = plan(pr.parcel, proposals, dict(kavel_type='standaard', zone='D'), snapshot='2026-10-07', kind='quick')
    assert payload['viewbox'] and payload['site']['parcel']
    assert [p['id'] for p in payload['proposals']] == [p['id'] for p in proposals]
    for p in payload['proposals']:
        assert p['title'] and p['layers']['roodkavel'] and len(p['plots']) == p['n']
        assert all(plot['d'].startswith('M') for plot in p['plots'])
