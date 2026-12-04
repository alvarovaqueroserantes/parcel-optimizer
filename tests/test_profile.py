"""The legal profile returns the numbers of the Example District plan and of the Example City parking norms."""
import pytest

from parcelopt.region import Region, KAVEL_TYPES


@pytest.fixture(scope='module')
def region():
    return Region.load('example_region')


@pytest.mark.parametrize('E,expected', [(0, 0), (80, 40), (100, 50), (200, 70), (300, 90), (500, 110), (2000, 150)])
def test_annex_tiers(region, E, expected):
    assert region.profile().annex_allowance(E) == pytest.approx(expected)


@pytest.mark.parametrize('living,zone,expected', [(60, 'D', 1.50), (80, 'D', 1.60), (110, 'D', 1.65), (130, 'D', 1.95),
                                                  (60, 'C', 1.30), (130, 'C', 1.85)])
def test_parking(region, living, zone, expected):
    p = region.profile()
    assert p.resident_norm(living, zone) == pytest.approx(expected)
    assert p.visitor_norm('D') == pytest.approx(0.30)
    assert p.driveway['counts_as'] == pytest.approx(1.7)


@pytest.mark.parametrize('kavel_type,red,infra,combined,farming,green_water', [
    ('standaard', 0.25, 0.11, 0.36, 0.50, 0.09),
    ('landbouw', 0.07, 0.05, 0.12, 0.80, 0.03),
    ('landschap', 0.06, 0.05, 0.11, 0.0, 0.038)])
def test_shares_per_kavel_type(region, kavel_type, red, infra, combined, farming, green_water):
    p = region.profile(kavel_type)
    assert (p.red_max, p.infra_max, p.red_infra_max, p.farming_min, p.green_water_min) == \
           pytest.approx((red, infra, combined, farming, green_water))
    assert p.far == pytest.approx(0.5)


def test_kavel_types_and_rulebook(region):
    assert set(KAVEL_TYPES) == set(region.profile_data['kavel'])
    assert len(region.rules) >= 37
    with pytest.raises(ValueError):
        region.profile('unknown')
