"""A planning field is not inferred merely from adjacent cadastral polygons."""
import pytest
from shapely.geometry import box, mapping

from parcelopt.context import Context
from parcelopt.engines import grid as G
from parcelopt.engines.spatial import audit
from parcelopt.field import DevelopmentField, FieldPart, suggest_neighbors
from parcelopt.parcel import Parcel
from parcelopt.search import search_frontage


def field_parts():
    return (FieldPart('housing', box(0, 0, 23, 51), 'cadastre', '2026-10-07'),
            FieldPart('farming', box(23, 0, 70, 51), 'cadastre', '2026-10-07'))


def street():
    return dict(type='Feature', geometry=mapping(box(-2, -3, 72, 2)),
                properties=dict(layer='wegdeel', functie='rijbaan lokale weg'))


def test_proposed_field_cannot_combine_land_budgets():
    parts = field_parts()
    proposed = DevelopmentField('shared', parts, residential_area=parts[0].polygon,
                                residential_source='owner sketch')
    assert proposed.status == 'proposed'
    with pytest.raises(ValueError, match='confirm'):
        proposed.as_parcel([street()])
    with pytest.raises(ValueError, match='confirm'):
        Context.create(Parcel('shared', proposed.polygon), 0, development_field=proposed)
    with pytest.raises(ValueError, match='evidence'):
        DevelopmentField('shared', parts, residential_area=parts[0].polygon,
                         residential_source='owner sketch', status='confirmed')
    with pytest.raises(ValueError, match='explicit residential'):
        DevelopmentField('shared', parts, status='confirmed', evidence='owner plan')
    with pytest.raises(ValueError, match='needs a source'):
        DevelopmentField('shared', parts, residential_area=parts[0].polygon,
                         status='confirmed', evidence='owner plan')


def test_confirmed_field_places_houses_in_mask_but_counts_full_area():
    parts = field_parts()
    field = DevelopmentField('shared', parts, residential_area=parts[0].polygon,
                             residential_source='owner sketch',
                             status='confirmed', evidence='owner plan I-968')
    parcel = field.as_parcel([street()])
    frontage = parcel.frontages('street')[0]
    ctx = Context.create(parcel, frontage['angle'], development_field=field)
    assert ctx.frame.parcel.area == pytest.approx(70 * 51)
    assert ctx.housing_mask.area == pytest.approx(23 * 51)
    assert ctx.with_scenario(red_fraction=.7).development_field is field
    p = G.Pattern((2, 2), (0, 2), 'semi', 'infra', 'counted')
    xs, ys = G.starts(ctx, p)[1]
    lots, _, _, base = G.geometry(ctx, p, xs, ys)
    assert base.area == pytest.approx(field.polygon.area)
    assert len(lots) == 4
    assert all(ctx.frame.rd(lot['geom']).difference(parts[0].polygon).area < .01 for lot in lots)
    result = G.evaluate(ctx.with_scenario(red_fraction=.7), p, xs, ys, detail=True)
    assert result['ok'] and result['n'] == 4
    assert all(ctx.frame.rd(g).difference(parts[0].polygon).area < .01 for layer, g, _, _ in result['geo']
               if layer in ('core', 'annex', 'roodkavel'))
    with pytest.raises(ValueError, match='match'):
        Context.create(Parcel('wrong', parts[0].polygon), frontage['angle'], development_field=field)


def test_single_parcel_keeps_its_original_unrestricted_layout():
    part = field_parts()[0]
    parcel = Parcel('housing', part.polygon, agencyq=[street()])
    field = DevelopmentField('housing', (part,), status='confirmed')
    original = Context.create(parcel, parcel.frontages('street')[0]['angle'])
    with_field = Context.create(parcel, parcel.frontages('street')[0]['angle'], development_field=field)
    assert original.housing_mask is None and with_field.housing_mask is None
    p = G.Pattern((1, 1), (), 'detached', 'infra', 'counted')
    assert [lot['geom'].area for lot in G.geometry(original, p, *G.starts(original, p)[0])[0]] == [
        lot['geom'].area for lot in G.geometry(with_field, p, *G.starts(with_field, p)[0])[0]]


def test_field_validation_rejects_duplicate_overlap_and_mask_outside():
    parts = field_parts()
    with pytest.raises(ValueError, match='same cadastral'):
        DevelopmentField('x', (parts[0], parts[0]), residential_area=parts[0].polygon,
                         residential_source='owner sketch')
    overlap = FieldPart('other', box(20, 0, 40, 51), 'cadastre', '2026-10-07')
    with pytest.raises(ValueError, match='overlap'):
        DevelopmentField('x', (parts[0], overlap), residential_area=parts[0].polygon,
                         residential_source='owner sketch')
    with pytest.raises(ValueError, match='within'):
        DevelopmentField('x', parts, residential_area=box(0, 0, 80, 51), residential_source='owner sketch')


def test_neighbor_discovery_proposes_without_assigning_rights():
    parts = (*field_parts(), FieldPart('corner', box(70, 51, 75, 56), 'cadastre', '2026-10-07'),
             FieldPart('remote', box(90, 0, 110, 51), 'cadastre', '2026-10-07'))
    suggestions = suggest_neighbors(parts, 'housing')
    assert [s.parts[1].ref for s in suggestions] == ['farming']
    assert suggestions[0].shared_edge_m == 51
    proposal = suggestions[0].propose(parts[0].polygon, 'owner sketch')
    assert proposal.status == 'proposed'
    with pytest.raises(ValueError, match='confirm'):
        proposal.as_parcel()


def test_search_marks_field_provenance_and_rejects_invalid_fraction():
    parts = field_parts()
    field = DevelopmentField('shared', parts, residential_area=parts[0].polygon,
                             residential_source='owner sketch',
                             status='confirmed', evidence='owner plan I-968')
    parcel = field.as_parcel([street()])
    frontage = parcel.frontages('street')[0]
    with pytest.raises(ValueError, match='red_fractions'):
        search_frontage(parcel, frontage, dict(development_field=field), [4], red_fractions=(0,))
    results, count = search_frontage(parcel, frontage, dict(development_field=field), [4], per_n=1,
                                     workers=1, steps=(3.0,), red_fractions=(1.0, .7), log=lambda _: None)
    assert count > 0 and results
    assert all(r['development_field']['id'] == 'shared' and r['development_field']['status'] == 'confirmed'
               and r['development_field']['parts'] == ['housing', 'farming']
               and r['development_field']['residential_source'] == 'owner sketch' for r in results)


def test_spatial_auditor_catches_building_outside_mask_and_lane_collision():
    parts = field_parts()
    field = DevelopmentField('shared', parts, residential_area=parts[0].polygon,
                             residential_source='owner sketch', status='confirmed', evidence='owner plan')
    parcel = field.as_parcel([street()])
    ctx = Context.create(parcel, parcel.frontages('street')[0]['angle'], development_field=field)
    footprint = ctx.frame.local(box(21, 10, 26, 16))  # across the housing/farming boundary
    lane = ctx.frame.local(box(22, 10, 28, 16))       # also overlaps the building
    result = audit(ctx, [('core', footprint, 0, ''), ('roodkavel', footprint, 0, ''),
                         ('lane', lane, 0, '')])
    by_rule = {item['rule']: item for item in result}
    assert by_rule['residential_subarea']['status'] == 'fail'
    assert by_rule['building_access_overlap']['status'] == 'fail'
    assert by_rule['visitor_bay_location']['status'] == 'unknown'
    assert by_rule['parking_manoeuvres']['status'] == 'unknown'
    assert by_rule['water_location']['status'] == 'unknown'
