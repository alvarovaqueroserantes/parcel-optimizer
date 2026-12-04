"""Independent spatial diagnostics for layouts produced by any topology engine.

An unknown item is NOT a pass. These checks do not substitute for the planning
profile or certify building, parking manoeuvres, water storage or access rights.
"""
from shapely.ops import unary_union


def audit(ctx, geometry, water_target=None, visitor_required=None):
    """Audit [(layer, local-frame geometry, ...)] without changing candidate scores."""
    layers = {}
    for layer, geom, *_ in geometry:
        layers.setdefault(layer, []).append(geom)
    invalid = [name for name, geoms in layers.items() if any(not g.is_valid for g in geoms)]
    if invalid:
        return [dict(rule='geometry_valid', status='fail',
                     detail='Invalid geometry in: ' + ', '.join(invalid))]
    merged = {layer: unary_union(geoms) for layer, geoms in layers.items()}
    site = ctx.frame.parcel
    homes = unary_union([merged[name] for name in ('core', 'annex') if name in merged])
    red = merged.get('roodkavel')
    infra = unary_union([ctx.frame.road, *[merged[name] for name in ('lane', 'driveway') if name in merged]])
    mask = ctx.housing_mask if ctx.housing_mask is not None else site

    def check(rule, status, detail, measured_m2=None):
        return dict(rule=rule, status=status, detail=detail,
                    **({'measured_m2': round(measured_m2, 2)} if measured_m2 is not None else {}))

    results = []
    results.append(check('geometry_valid', 'pass', 'All supplied geometry is valid.'))
    results.append(check('required_geometry', 'pass' if 'core' in merged and red is not None else 'fail',
                         'At least one home footprint and a red zone must be drawn.'))
    residential = unary_union([homes, red]) if red is not None else homes
    outside = residential.difference(mask).area
    results.append(check('residential_subarea', 'fail' if outside > .01 else 'pass',
                         'Homes and red zones must remain in the designated residential area.', outside))
    overlap = homes.intersection(infra).area
    results.append(check('building_access_overlap', 'fail' if overlap > .01 else 'pass',
                         'Building footprints must not intersect drawn roads, lanes or parking.', overlap))
    water = merged.get('pond')
    if water_target is None:
        results.append(check('water_location', 'unknown',
                             'The grid pond is an illustrative drawing, not checked water storage and connection.'))
    else:
        bad = (water is None or water.area + .5 < water_target or
               water.difference(site).area > .01 or water.intersection(infra.union(homes)).area > .01)
        results.append(check('water_location', 'fail' if bad else 'pass',
                             'Drawn water must fit on site without occupying buildings or access.',
                             water.area if water is not None else 0))
        results.append(check('water_hydraulics', 'unknown',
                             'Area is drawn; active depth, storage capacity, outlet and authority approval are unverified.'))
    bays = layers.get('visitor_bay', [])
    if visitor_required is None:
        results.append(check('visitor_bay_location', 'unknown',
                             'The grid counts visitor spaces numerically without locating their bays.'))
    else:
        bad = len(bays) < visitor_required or any(b.difference(site).area > .01 or
                                                   b.intersection(infra).area > .01 for b in bays)
        results.append(check('visitor_bay_location', 'fail' if bad else 'pass',
                             'Visitor-bay footprints must be drawn outside the vehicle corridor.'))
    results.append(check('parking_manoeuvres', 'unknown',
                         'Turning, reversing and usable approach width are not checked.'))
    if 'farming' in merged:
        results.append(check('farming_location',
                             'pass' if merged['farming'].area >= ctx.profile.farming_min * site.area - .5 else 'fail',
                             'A non-overlapping farm remainder is drawn.', merged['farming'].area))
    else:
        results.append(check('farming_location', 'unknown', 'The numeric farming remainder has no located polygon.'))
    results.append(check('productive_land', 'unknown',
                         'Crop use, workable access and the public landscape plan are unverified.'))
    results.append(check('access_rights', 'unknown',
                         'Road ownership, easements and fire-service manoeuvres require separate evidence.'))
    return results
