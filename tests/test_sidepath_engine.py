"""Shared-path topology is driven by geometry, not by C7713 coordinates or side."""
import pytest
from shapely import affinity
from shapely.geometry import LineString, Polygon, box, mapping
from shapely.ops import unary_union

from parcelopt.context import Context
from parcelopt.engines.sidepath import Pattern, evaluate, patterns
from parcelopt.engines.spatial import audit
from parcelopt.field import DevelopmentField, FieldPart


def field_context(angle, mirrored=False, farm_width=47):
    move = lambda g: affinity.rotate(affinity.scale(g, xfact=-1 if mirrored else 1, origin=(35, 25)),
                                      angle, origin=(35, 25))
    house = FieldPart('A', move(box(0, 0, 23, 51)), 'synthetic archive', '2026-10-07')
    farm = FieldPart('B', move(box(23, 0, 23 + farm_width, 51)), 'synthetic archive', '2026-10-07')
    field = DevelopmentField('two-parcel-field', (house, farm), residential_area=house.polygon,
                             residential_source='owner drawing', status='confirmed', evidence='shared plan')
    street = dict(type='Feature', geometry=mapping(move(box(-3, -3, 23 + farm_width + 2, 2))),
                  properties=dict(layer='wegdeel', functie='rijbaan lokale weg'))
    parcel = field.as_parcel([street])
    return Context.create(parcel, parcel.frontages('street')[0]['angle'], development_field=field)


@pytest.mark.parametrize('angle,mirrored', [(0, False), (37, False), (0, True), (-63, True)])
def test_rotated_shared_path_locates_parking_water_and_arable_area(angle, mirrored):
    ctx = field_context(angle, mirrored)
    result = evaluate(ctx, Pattern(5, 2.75))
    assert result['ok'], result.get('reason')
    assert result['n'] == len(result['living_m2']) == 5
    assert result['water'] >= result['water_required'] - .5
    assert result['farming'] >= ctx.profile.farming_min * ctx.frame.parcel.area - .5
    layers = {}
    for layer, geom, *_ in result['geo']:
        layers.setdefault(layer, []).append(geom)
    path = layers['lane'][0]
    assert len(layers['driveway']) == 5 and len(layers['visitor_bay']) == 2
    assert all(b.intersection(path).area < .01 for b in layers['driveway'] + layers['visitor_bay'])
    assert all(g.difference(ctx.housing_mask).area < .01 for g in layers['core'] + layers['roodkavel'])
    assert unary_union(layers['pond']).intersection(path).area < .01
    checks = audit(ctx, result['geo'], water_target=result['water_required'],
                   visitor_required=result['visitor_required'])
    assert not [check for check in checks if check['status'] == 'fail']
    assert {check['rule'] for check in checks if check['status'] == 'unknown'} >= {
        'parking_manoeuvres', 'water_hydraulics', 'productive_land', 'access_rights'}


def test_sidepath_pattern_budget_covers_each_requested_home_count():
    ctx = field_context(0)
    candidates = list(patterns(ctx, range(2, 6), budget=32))
    assert len(candidates) == 32
    assert {n: sum(p.homes == n for p in candidates) for n in range(2, 6)} == dict.fromkeys(range(2, 6), 8)


def test_narrow_farmland_cannot_steal_path_area_for_parking_or_water():
    result = evaluate(field_context(0, farm_width=6), Pattern(4, 2.75))
    assert not result['ok']


def test_c7713_shaped_field_does_not_depend_on_rectangular_parts():
    """Rounded historical outline as a topology regression; street is synthetic, not a permit drawing."""
    site = Polygon([(149865.403, 485239.501), (149865.415, 485239.509),
                    (149875.940, 485222.613), (149871.658, 485220.013),
                    (149820.054, 485202.668), (149799.595, 485235.283),
                    (149792.717, 485246.261), (149838.914, 485282.096),
                    (149843.779, 485274.296), (149851.054, 485262.600),
                    (149851.061, 485262.588)])
    housing = Polygon([(149838.914, 485282.096), (149843.779, 485274.296),
                       (149851.054, 485262.600), (149851.061, 485262.588),
                       (149838.829, 485252.171), (149828.720, 485245.721),
                       (149799.595, 485235.283), (149792.717, 485246.261)])
    assert site.is_valid and housing.is_valid and site.area == pytest.approx(3558, abs=3)
    part_a = FieldPart('Example City C 7713', housing, 'rounded archived polygon', '2026-10-07')
    part_b = FieldPart('Example City C 7714', site.difference(housing), 'rounded archived polygon', '2026-10-07')
    field = DevelopmentField('I-968', (part_a, part_b), residential_area=housing,
                             residential_source='2022 concept allocation', status='confirmed', evidence='I-968')
    street = dict(type='Feature', geometry=mapping(LineString([(149785, 485250), (149810, 485224)]).buffer(3)),
                  properties=dict(layer='wegdeel', functie='rijbaan lokale weg'))
    parcel = field.as_parcel([street])
    ctx = Context.create(parcel, parcel.frontages('street')[0]['angle'], development_field=field)
    results = [evaluate(ctx, p) for p in (Pattern(4, 2.75), Pattern(4, 2.75, 7, 9, 1.35),
                                         Pattern(5, 2.75))]
    assert any(r['ok'] for r in results[:2]), [r.get('reason') for r in results]
    assert all(r.get('water', 0) >= r.get('water_required', 1) - .5 for r in results if r['ok'])
    for result in (r for r in results if r['ok']):
        checks = audit(ctx, result['geo'], water_target=result['water_required'],
                       visitor_required=result['visitor_required'])
        assert all(c['status'] != 'fail' for c in checks), checks
