"""Shared-boundary access: consecutive housing plots, one path, drawn bays and water.

The topology is generated from the development field's residential mask, not from
one parcel's coordinates. Rotation/reflection puts the common edge on the left of
the housing and the street at the bottom. Only near-linear shared edges are in scope.
Passing geometric checks do not certify parking manoeuvres, hydraulics or rights.
"""
import math
from dataclasses import asdict, dataclass

from shapely import affinity
from shapely.geometry import box
from shapely.ops import unary_union

from . import economics as E


@dataclass(frozen=True)
class Pattern:
    homes: int
    path_width_m: float
    house_width_m: float = 6.0
    house_depth_m: float = 8.0
    gross_storey_factor: float = 1.5
    parking: str = 'path_bays'  # or individual_double
    berm_width_m: float = 1.5
    wadi_width_m: float = 1.0
    cut_weights: tuple = ()
    flexible_sizes: bool = True


def patterns(ctx, counts, budget=24):
    """Bounded diverse screening, rather than a parcel-specific hard-coded design."""
    if ctx.housing_mask is None or ctx.profile.kavel_type != 'standaard':
        return
    produced = 0
    for house in ((6, 8), (7, 9)):
        for parking in ('path_bays', 'individual_double'):
            for width in (2.75, 3.5, 4.5):
                for n in counts:
                    if produced >= budget:
                        return
                    produced += 1
                    yield Pattern(n, width, *house, parking=parking)


def _canonical(ctx):
    site, housing, road = ctx.frame.parcel, ctx.housing_mask, ctx.frame.road
    farm = site.difference(housing)
    boundary = housing.boundary.intersection(farm.boundary)
    lines = [g for g in getattr(boundary, 'geoms', [boundary]) if g.geom_type == 'LineString' and g.length >= 10]
    if not lines:
        return None
    edge = max(lines, key=lambda g: g.length)
    x0, y0 = edge.coords[0]
    x1, y1 = edge.coords[-1]
    if math.hypot(x1 - x0, y1 - y0) < 8:
        return None
    angle = 90 - math.degrees(math.atan2(y1 - y0, x1 - x0))
    origin = (site.centroid.x, site.centroid.y)
    rotate = lambda g: affinity.rotate(g, angle, origin=origin)
    sh, sf, sr, sb = map(rotate, (housing, farm, road, boundary))
    flip_x = sf.centroid.x > sh.centroid.x
    if flip_x:
        mirror = lambda g: affinity.scale(g, xfact=-1, origin=origin)
        sh, sf, sr, sb = map(mirror, (sh, sf, sr, sb))
    left, bottom, right, top = sb.bounds
    if right - left > max(4, .35 * (top - bottom)):
        return None  # a strongly bent boundary needs a network rather than this strip topology
    bottom_end = box(left - 3, bottom - 2, right + 3, bottom + 2)
    top_end = box(left - 3, top - 2, right + 3, top + 2)
    flip_y = sr.distance(top_end) < sr.distance(bottom_end)

    def forward(g):
        g = rotate(g)
        if flip_x:
            g = affinity.scale(g, xfact=-1, origin=origin)
        return affinity.scale(g, yfact=-1, origin=origin) if flip_y else g

    def inverse(g):
        if flip_y:
            g = affinity.scale(g, yfact=-1, origin=origin)
        if flip_x:
            g = affinity.scale(g, xfact=-1, origin=origin)
        return affinity.rotate(g, -angle, origin=origin)

    return forward, inverse, forward(boundary)


def _red_zone(home, free, target):
    lo, hi = 0.0, 14.0
    if home.buffer(hi, join_style=2).intersection(free).area + .1 < target:
        return None
    for _ in range(17):
        mid = (lo + hi) / 2
        if home.buffer(mid, join_style=2).intersection(free).area >= target:
            hi = mid
        else:
            lo = mid
    zone = home.buffer(hi + .01, join_style=2).intersection(free)
    pieces = getattr(zone, 'geoms', [zone])
    return next((g for g in pieces if g.buffer(.001).covers(home) and g.area + .5 >= target), None)


def _place(lot, usable, edge, pattern, width, depth, ctx, earlier):
    if usable.is_empty or usable.area < 50:
        return None
    pads = [None]
    if pattern.parking == 'individual_double':
        pads = []
        x0, y0, _, y1 = lot.bounds
        for y in (y0 + 1, (y0 + y1 - 4.5) / 2, y1 - 5.5):
            for x in (x0 + .1, x0 + 1, x0 + 2, x0 + 3):
                pad = box(x, y, x + 5, y + 4.5)
                if usable.buffer(.01).covers(pad) and pad.distance(edge) <= 3:
                    pads.append(pad)
    candidates = []
    for pad in pads:
        free = usable.difference(pad.buffer(.2)) if pad is not None else usable
        if free.is_empty:
            continue
        x0, y0, x1, y1 = free.bounds
        for i in range(max(0, int((x1 - x0 - width) / .75) + 1)):
            for j in range(max(0, int((y1 - y0 - depth) / .75) + 1)):
                home = box(x0 + i * .75, y0 + j * .75, x0 + i * .75 + width, y0 + j * .75 + depth)
                if not free.buffer(.001).covers(home) or home.distance(edge) > 12:
                    continue
                if any(home.distance(other) + .01 < ctx.asm['design']['fire_separation_m'] for other in earlier):
                    continue
                score = -home.distance(edge) - .04 * abs(home.centroid.y - lot.centroid.y)
                candidates.append((score, home, pad, free))
    for score, home, pad, free in sorted(candidates, key=lambda item: -item[0])[:12]:
        gfa = home.area * pattern.gross_storey_factor
        red = _red_zone(home, free, max(gfa / ctx.profile.far,
                                        home.area + ctx.asm['home']['min_garden_after_annex_m2']['value']))
        if red is not None:
            return dict(home=home, red=red, pad=pad, gfa=gfa, plot=lot, score=score)
    return None


def _bays(path, farm, road, occupied, y, width):
    strip = path.intersection(box(farm.bounds[0] - 1, y - width / 2, farm.bounds[2] + 1, y + width / 2))
    if strip.is_empty:
        return []
    found = []
    for setback in (.05, .2, .5, .7):
        right = strip.bounds[0] - setback
        bay = box(right - 5, y - width / 2, right, y + width / 2)
        if (farm.buffer(.01).covers(bay) and bay.distance(path) <= .75 and
                bay.intersection(path).area < .01 and bay.intersection(road).area < .01 and
                all(bay.intersection(other).area < .01 for other in occupied)):
            found.append(bay)
    return found


def _resident_bays(homes, path, farm, road):
    pads = []
    for h in homes:
        lot = h['plot']
        cy = (lot.bounds[1] + lot.bounds[3]) / 2
        candidates = [bay for offset in (0, -1.5, 1.5, -3, 3, -4.5, 4.5, -6, 6, -8, 8)
                      for bay in _bays(path, farm, road, pads, cy + offset, 4.5)]
        if not candidates:
            return None
        pads.append(min(candidates, key=lambda bay: bay.distance(h['home'])))
    return pads


def _visitor_bays(count, path, farm, road, occupied):
    pads = []
    y0, y1 = path.bounds[1], path.bounds[3]
    for _ in range(count):
        candidates = [bay for k in range(max(0, int((y1 - y0 - 2.5) / .75)))
                      for bay in _bays(path, farm, road, [*occupied, *pads], y0 + 1.25 + k * .75, 2.5)]
        if not candidates:
            return None
        pads.append(min(candidates, key=lambda bay: bay.centroid.y))
    return pads


def _site_water(wadi, free, target):
    """Grow the drawn wadi into the unused farm, rather than inventing numeric water."""
    if wadi.area >= target - .5:
        return wadi
    if wadi.is_empty:
        return None
    grow = lambda t: unary_union([wadi, wadi.buffer(t).intersection(free)])
    if grow(40).area < target - .5:
        return None
    lo, hi = 0.0, 40.0
    for _ in range(18):
        mid = (lo + hi) / 2
        if grow(mid).area < target:
            lo = mid
        else:
            hi = mid
    return grow(hi + .01)


def evaluate(ctx, pattern):
    """Evaluate one topology. A rejected/unsupported pattern returns a reason."""
    if ctx.housing_mask is None or ctx.profile.kavel_type != 'standaard':
        return dict(ok=False, reason='requires a standard development field with a residential mask')
    if pattern.homes < 1 or pattern.parking not in ('individual_double', 'path_bays'):
        raise ValueError('invalid side-path pattern')
    transform = _canonical(ctx)
    if transform is None:
        return dict(ok=False, reason='no sufficiently straight shared residential boundary')
    forward, inverse, edge = transform
    frame, profile = ctx.frame, ctx.profile
    site, housing, road = map(forward, (frame.parcel, ctx.housing_mask, frame.road))
    farm = site.difference(housing)
    path = edge.buffer(pattern.path_width_m, cap_style=2, join_style=2).intersection(farm)
    if path.geom_type == 'MultiPolygon':
        path = path.buffer(.15, join_style=2).buffer(-.15, join_style=2).intersection(farm)
    if path.is_empty or path.geom_type != 'Polygon' or path.distance(road) > 1:
        return dict(ok=False, reason='shared vehicle path does not connect to the mapped street')
    berm = edge.buffer(pattern.path_width_m + pattern.berm_width_m, cap_style=2, join_style=2).intersection(farm).difference(path.union(road))
    wadi = edge.buffer(pattern.path_width_m + pattern.berm_width_m + pattern.wadi_width_m,
                       cap_style=2, join_style=2).intersection(farm).difference(unary_union([path, berm, road]))
    x0, y0, x1, y1 = housing.bounds
    weights = pattern.cut_weights or (1,) * pattern.homes
    if len(weights) != pattern.homes or min(weights) <= 0:
        raise ValueError('cut weights must match the number of homes and be positive')
    limits = [y0]
    for weight in weights[:-1]:
        limits.append(limits[-1] + (y1 - y0) * weight / sum(weights))
    limits.append(y1)
    homes = []
    edge_strip = forward(frame.edge)
    for bottom, top in zip(limits[:-1], limits[1:]):
        lot = housing.intersection(box(x0 - 1, bottom, x1 + 1, top))
        usable = lot.difference(edge_strip).difference(road)
        sizes = [(pattern.house_width_m, pattern.house_depth_m)]
        if pattern.flexible_sizes:
            sizes += [(max(5.4, pattern.house_width_m - 1), max(6, pattern.house_depth_m - 1)), (5.4, 6)]
        built = [_place(lot, usable, edge, pattern, w, d, ctx, [h['home'] for h in homes]) for w, d in sizes]
        chosen = max((b for b in built if b), key=lambda b: b['gfa'] + b['score'], default=None)
        if chosen is None:
            return dict(ok=False, reason='house, red zone or individual parking does not fit a consecutive plot')
        homes.append(chosen)
    roofs = [h['home'] for h in homes]
    pads = [h['pad'] for h in homes if h['pad'] is not None]
    if pattern.parking == 'path_bays':
        pads = _resident_bays(homes, path, farm, road)
        if pads is None:
            return dict(ok=False, reason='assigned parking does not fit beside the path')
    visitor_count = math.ceil(pattern.homes * profile.visitor_norm(ctx.parking_zone) - 1e-9)
    visitors = _visitor_bays(visitor_count, path, farm, road, pads)
    if visitors is None:
        return dict(ok=False, reason='visitor bays do not fit beside the path')
    parked = unary_union([*pads, *visitors])
    berm, wadi = berm.difference(parked), wadi.difference(parked)
    red = unary_union([h['red'] for h in homes])
    infra_geom = unary_union([road, path, *pads, *visitors])
    impervious = sum(h['home'].area for h in homes) + parked.area + path.area
    water_target = max(profile.water_min * site.area, E.pond_area(ctx, impervious))
    free_water = farm.difference(unary_union([infra_geom, berm, edge_strip, red]))
    water = _site_water(wadi, free_water, water_target)
    if water is None:
        return dict(ok=False, reason='required water cannot be located without overlapping the access')
    if not water.is_valid:
        water = water.buffer(0)
    if water.area + .5 < water_target or water.difference(farm).area > .01:
        return dict(ok=False, reason='required water cannot be located without overlapping the access')
    drawn_water = inverse(water)
    if not drawn_water.is_valid:
        drawn_water = drawn_water.buffer(0)
    if drawn_water.area + .5 < water_target:
        return dict(ok=False, reason='drawn water geometry is invalid after transformation')
    green = edge_strip.union(berm).difference(unary_union([infra_geom, red, water]))
    cultivated = site.difference(unary_union([red, infra_geom, water, green]))
    bvo = sum(h['gfa'] for h in homes)
    norm = sum(profile.resident_norm(h['gfa'] * .85, ctx.parking_zone) for h in homes)
    parked_spaces = len(pads) * profile.driveway['counts_as'] + len(visitors)
    required_spaces = math.ceil(norm + visitor_count - 1e-9)
    checks = [
        dict(rule='red share', ok=red.area <= profile.red_max * site.area + .5),
        dict(rule='red + infra share', ok=red.area + infra_geom.area <= profile.red_infra_max * site.area + .5),
        dict(rule='located farming area', ok=cultivated.area >= profile.farming_min * site.area - .5),
        dict(rule='located green + water', ok=green.area + water.area >= profile.green_water_min * site.area - .5),
        dict(rule='located scattered green', ok=green.area >= profile.green_spread_min * site.area - .5),
        dict(rule='located minimum water', ok=water.area >= water_target - .5),
        dict(rule='FAR', ok=bvo <= profile.far * red.area + .5),
        dict(rule='resident + visitor parking footprints', ok=parked_spaces >= required_spaces),
        dict(rule='unobstructed path', ok=all(p.intersection(path).area < .01 for p in [*pads, *visitors])),
        dict(rule='residential compartment', ok=red.difference(housing).area < .01),
    ]
    if not all(c['ok'] for c in checks):
        return dict(ok=False, reason=', '.join(c['rule'] for c in checks if not c['ok']), checks=checks)
    living = [round(h['gfa'] * .85, 1) for h in homes]
    prices = [E.price(ctx, liv, h['plot'].area, 'detached') for h, liv in zip(homes, living)]
    gross = sum(prices)
    net = E.net_of_vat(ctx, gross)
    costs = E.budget(ctx.asm, pattern.homes, bvo, sum(h.area for h in roofs), 0, path.area,
                     parked.area, cultivated.area + green.area, water.area, net,
                     build_factor=ctx.scenario.get('build_factor', 1.0), costs=ctx.costs)
    geo = []
    for i, h in enumerate(homes):
        for name, geom in (('plot', h['plot']), ('roodkavel', h['red']), ('core', h['home'])):
            geo.append((name, inverse(geom), i, ''))
    for name, geom in [('lane', path), ('berm', berm), ('public_strip', edge_strip),
                       ('farming', cultivated)]:
        geo.append((name, inverse(geom), -1, ''))
    geo.append(('pond', drawn_water, -1, ''))
    for i, bay in enumerate(pads):
        geo.append(('driveway', inverse(bay), i, ''))
    for i, bay in enumerate(visitors):
        geo.append(('visitor_bay', inverse(bay), i, ''))
    emergency_width = ctx.asm['access']['emergency_lane_width_m']['value']
    fire_condition = (f'{pattern.path_width_m:g} m path is narrower than the assumed {emergency_width:g} m emergency lane; '
                      'a site-specific accepted fire solution is required.' if pattern.path_width_m < emergency_width else
                      'Fire-service turning, stopping and bearing capacity remain unverified.')
    return dict(ok=True, topology='side_path', n=pattern.homes, pattern=asdict(pattern),
                living=sum(living) / pattern.homes, living_m2=living, margin=net - sum(costs.values()),
                gross=gross, net=net, cost=sum(costs.values()), A=site.area, roodkavel=red.area,
                infra=infra_geom.area, water=water.area, water_required=water_target,
                green=green.area, farming=cultivated.area, parking_spaces=parked_spaces,
                required_parking_spaces=required_spaces, visitor_required=visitor_count, checks=checks, geo=geo,
                lots=[dict(living=liv, price=price, area=h['plot'].area) for h, liv, price in zip(homes, living, prices)],
                conditions=['Parking footprints are drawn; turning and reversing remain untested.',
                            'Water area is drawn; capacity, outlet and authority approval remain unverified.',
                            fire_condition, 'Access rights and maintenance of the shared path remain unverified.',
                            'Productive farming and the partial upper floor require confirmation.'])
