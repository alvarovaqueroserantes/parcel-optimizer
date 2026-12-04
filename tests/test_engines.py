"""General engine: corners, kavel types, mixed homes and oblique sides on synthetic parcels."""
import pytest
from shapely.geometry import Polygon, box

from parcelopt.parcel import Parcel
from parcelopt.context import Context
from parcelopt.engines import grid as G
from test_site import feat

STREET_SOUTH = feat(box(-10, -8, 80, 0), 'wegdeel', 'rijbaan lokale weg')
STREET_WEST = feat(box(-8, -10, 0, 65), 'wegdeel', 'rijbaan lokale weg')
WATER_NORTH = feat(box(-5, 57, 80, 60), 'waterdeel')


def synthetic_ctx(*layers, **kw):
    p = Parcel(id='synthetic', polygon=box(0, 0, 70, 55), agencyq=list(layers))
    return Context.create(p, p.frontages('street')[0]['angle'], **kw)


def test_corner_uses_the_side_street():
    ctx = synthetic_ctx(STREET_SOUTH, STREET_WEST, WATER_NORTH)
    assert ctx.side_streets == {'left': pytest.approx((0.0, 55.0), abs=0.5)} and ctx.water_side == 'top'
    virtual = G.optimise(ctx, G.Pattern((2, 1, 1, 1, 1), (0,), 'detached', 'red', 'counted'), steps=(3.0,))
    inner = G.optimise(ctx, G.Pattern((2, 1, 1, 1, 1), (1,), 'detached', 'red', 'counted'), steps=(3.0,))
    assert virtual['ok'] and inner['ok'] and virtual['n'] == 6
    assert virtual['lanes_m2'] == 0 and inner['lanes_m2'] > 0
    assert virtual['margin'] > inner['margin']


def test_landscape_kavel_public_nature():
    r = G.optimise(synthetic_ctx(STREET_SOUTH, WATER_NORTH, kavel_type='landschap'),
                   G.Pattern((1, 1), (), 'detached', 'infra', 'counted'))
    assert r['ok'] and r['rest_type'] == 'nature'
    assert r['roodkavel'] <= 0.06 * r['A'] + 0.5
    assert all(l['private'] < 0.1 * l['area'] for l in r['lots'])        # only roodkavel + driveway is private


@pytest.mark.parametrize('bopa,share', [(False, 1 / 3), (True, 2 / 3)])
def test_farming_kavel_housing_share(bopa, share):
    ctx = synthetic_ctx(STREET_SOUTH, WATER_NORTH, kavel_type='landbouw', bopa_landbouw=bopa)
    r = G.optimise(ctx, G.Pattern((1,), (), 'detached', 'infra', 'counted'), farm_edge=1.0)
    if r.get('n') and 'roodkavel_housing' in r:
        assert r['roodkavel_housing'] == pytest.approx(r['roodkavel'] * share, rel=1e-3)
    else:                                     # with 1/3 the minimum core may not fit: the rule prevents it
        assert not bopa


def test_mixed_option():
    ctx = synthetic_ctx(STREET_SOUTH, WATER_NORTH)
    r = G.optimise(ctx, G.Pattern((1, 1, 1, 1, 1, 1), (), 'detached', 'infra', 'counted', (1.5, 3)))
    assert r['ok'] and set(r['types']) == {'A', 'B'}
    a, b = r['types']['A'], r['types']['B']
    assert a['n'] == 3 and b['n'] == 3
    assert b['gfa'] == pytest.approx(1.5 * a['gfa'], rel=1e-6) and b['living'] > a['living']
    assert sum(l['gfa'] for l in r['lots']) == pytest.approx(0.5 * r['roodkavel_housing'], rel=1e-6)   # FAR of the whole


def test_patterns_for():
    ctx = synthetic_ctx(STREET_SOUTH, WATER_NORTH)            # no carriageway inside: only 'counted'
    keys = [p.key() for p in G.patterns_for(ctx, range(6, 7), homes='mixed')]
    assert all(k[4] == 'counted' for k in keys)
    assert any(len(k) == 6 for k in keys)


def test_oblique_side_does_not_push_the_home_back():
    # like C4998: the left side is oblique and lifts the front line at the edge of the lot
    pol = Polygon([(2.7, 0), (36.6, 0), (34.0, 41.0), (0, 41.0), (0, 31.2), (2.2, 5.2)])
    p = Parcel(id='oblique', polygon=pol, agencyq=[feat(box(-10, -8, 50, 0), 'wegdeel', 'rijbaan lokale weg')])
    ctx = Context.create(p, p.frontages('street')[0]['angle'])
    r = G.optimise(ctx, G.Pattern((1,), (), 'detached', 'red', 'counted'), steps=(3.0,))
    assert r.get('n') == 1 and 'roodkavel' in r and not r.get('reason')
