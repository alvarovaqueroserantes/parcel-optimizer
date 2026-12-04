"""Price model and selection of proposals."""
import datetime as dt

import pytest

from parcelopt import market
from parcelopt.search import select
from parcelopt.region import Region


def test_refit_reproduces_the_assumed_model():
    reg = Region.load()
    _, rows = market.load_comparables(reg)
    m = market.fit(rows)
    h = reg.assumptions['market']['hedonic_model']
    assert {k: m[k] for k in 'abcd'} == {k: h[k] for k in 'abcd'}
    assert m['n'] == 34 and m['R2'] == pytest.approx(0.898, abs=1e-3)


def test_current_model_and_staleness():
    m = market.model(Region.load())
    assert m['data_date'] == '2026-10-06'
    assert market.staleness_warning(m, today=dt.date(2026, 11, 1)) is None
    assert 'days' in market.staleness_warning(m, today=dt.date(2027, 3, 1))


def _r(n, margin, road_strip='counted', ok=True):
    return dict(ok=ok, n=n, margin=margin, pattern=dict(road_strip=road_strip))


def test_select_one_per_number_of_homes():
    rs = [_r(9, 900), _r(9, 950), _r(8, 800), _r(10, 1000, ok=False), _r(7, 700)]
    assert [(r['n'], r['margin']) for r in select(rs)] == [(9, 950), (8, 800), (7, 700)]


def test_select_adds_best_without_condition():
    rs = [_r(9, 950, 'excluded'), _r(8, 800, 'excluded'), _r(8, 600, 'counted')]
    chosen = select(rs, max_proposals=2)
    assert [r['margin'] for r in chosen] == [950, 600] and chosen[-1]['best_without_condition']
