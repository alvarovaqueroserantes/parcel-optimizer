"""The machine must reproduce the results of the original study (model_v2, tag 'c4396-study-v1') for C4396."""
import pytest

from parcelopt.engines import grid as G

TOL_REL = 1e-4      # the plan allows 1 %; practically identical results are required


def compare(r, g):
    assert r['ok'] == g['ok']
    assert r['n'] == g['n']
    assert r['living'] == pytest.approx(g['living'], rel=TOL_REL)
    assert r['annex'] == pytest.approx(g['annex'], rel=TOL_REL, abs=1e-3)
    assert r['roodkavel'] == pytest.approx(g['roodkavel'], rel=TOL_REL)
    assert r['infra'] == pytest.approx(g['infra'], rel=TOL_REL)
    assert r['farming'] == pytest.approx(g['farming'], rel=TOL_REL)
    assert [l['area'] for l in r['lots']] == pytest.approx(g['plots'], rel=TOL_REL)
    assert r['margin'] == pytest.approx(g['margin'], rel=TOL_REL)
    assert [c['ok'] for c in r['checks']] == list(g['checks'].values())


def test_strips(golden, ctx_c4396):
    from parcelopt.engines import strips as F
    g = golden['strips']
    ctx = ctx_c4396.with_scenario(price='curve', build_factor=1.0)     # model_v2 valued the strips with the old curve
    r = F.evaluate(ctx, g['cuts'], tuple(g['cfg']), g['frac'])
    assert r['ok'] == g['ok'] and r['n'] == g['n']
    assert [l['A'] for l in r['lots']] == pytest.approx(g['plots'], rel=TOL_REL)
    assert [l['living'] for l in r['lots']] == pytest.approx(g['living'], rel=TOL_REL)
    assert r['margin'] == pytest.approx(g['margin'], rel=TOL_REL)


def test_screening_levels_1_2(golden, ctx_c4396):
    """Levels 1-2: the carriageway inside is now measured as in the grid engine (238 m2 against 231): 1 % tolerance."""
    from parcelopt.engines import screening as SC
    g = golden['screening']
    r = SC.evaluate(ctx_c4396, dict(g['scenario']))
    assert r['viable'] == g['ok']
    assert r['economics']['margin'] == pytest.approx(g['margin'], rel=0.01)
    assert r['programme']['living_total'] == pytest.approx(g['living_total'], rel=0.01)


def test_ceiling(golden, ctx_c4396):
    from parcelopt.engines import ceiling as CE
    for c in CE.table(ctx_c4396, range(6, 11)):
        g = golden['ceiling'][str(c['n'])]
        assert c['living'] == pytest.approx(g['living'], rel=TOL_REL)
        assert (c['mode'], c['road_strip']) == (g['mode'], g['road_strip'])


@pytest.mark.parametrize('scenario,build_factor', [('standard', 1.0), ('series', 0.8)])
def test_grid_proposals(golden, ctx_c4396, scenario, build_factor):
    ctx = ctx_c4396.with_scenario(price='hedonic', build_factor=build_factor)
    for prop in golden['proposals']:
        key = (tuple(prop['key'][0]), tuple(prop['key'][1]), *prop['key'][2:])
        r = G.evaluate(ctx, G.Pattern(*key), prop['xs'], prop['ys'], 1.0, 0.0)
        compare(r, prop[scenario])
