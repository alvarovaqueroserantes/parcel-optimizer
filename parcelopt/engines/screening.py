"""Levels 1-2: fast screening of regime, land budget and programme with approximate geometry.

The parcel is approximated as a rectangle (depth x length) in the local frame, with the access street at the bottom.
It discards programmes before the grid engine (level 3), which works on the real geometry.
"""
import itertools
import math

from . import economics as E

ACCESS = ['row', 'shared_lane', 'pairs', 'stems', 'court']
BASE = dict(zone='D', vat='price_includes_vat', annex_in_far=False)


def facts(ctx):
    """Site measures in the local frame."""
    f = ctx.frame
    P = f.parcel
    c = list(P.exterior.coords)
    ccw = P.exterior.is_ccw
    frontage = 0.0
    for (x1, y1), (x2, y2) in zip(c, c[1:]):
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 3:
            continue
        dx, dy = (x2 - x1) / L, (y2 - y1) / L
        nx, ny = (dy, -dx) if ccw else (-dy, dx)            # outward normal
        if ny < -math.cos(math.radians(22.5)):               # side facing down (access street)
            frontage += L
    return dict(geometric_area_m2=P.area, road_inside_m2=f.road.area, water_inside_m2=f.water.area,
                depth_from_street_m=f.ymax - f.ymin, length_along_street_m=f.xmax - f.xmin,
                access_frontage_m=frontage)


def lot(ctx, red_i, lot_width, e, storeys, gfa_home):
    """Home, annex and garden inside the roodkavel of a lot of a given width."""
    profile, asm = ctx.profile, ctx.asm
    ind = e['regime'] == 'IND'
    red_width = lot_width - (2 * profile.public_strip_m if ind else 0.0)       # R09: public ring
    if red_width <= 0:
        return None
    red_depth = red_i / red_width
    footprint = gfa_home / storeys
    c = asm['home']
    home_width = max(c['home_min_width_m']['value'], footprint / c['home_depth_m']['value'])
    home_depth = footprint / home_width
    if home_depth < c['home_min_depth_m']['value'] - 1e-9:
        return dict(lot_width=lot_width, red_width=red_width, red_depth=red_depth, footprint=footprint,
                    home_width=home_width, home_depth=home_depth, error='footprint_too_small')
    left, right = E.TYPOLOGIES[e['typology']]['gaps']
    public_margin = profile.annex['public_margin_m'] if ind else 0.0
    rear_line = profile.annex['rear_yard_line_m']
    hab_zone = profile.annex['habitable_zone_m']
    front = c['front_red_strip_m']['value']
    behind = red_depth - front - home_depth
    r = dict(lot_width=lot_width, red_width=red_width, red_depth=red_depth, footprint=footprint,
             home_width=home_width, home_depth=home_depth, depth_behind_home=behind)
    if home_width + left + right > red_width + 1e-9 or behind < 2.0:
        r['error'] = 'home_does_not_fit'
        return r
    E_ = red_i - red_width * (front + rear_line) - (footprint - home_width * rear_line)
    annex_depth = max(0.0, min(hab_zone, behind - public_margin - 1.0))
    annex_width = max(0.0, red_width - 2 * public_margin - (0.0 if left == 0 else 1.0) - (0.0 if right == 0 else 1.0))
    side = max(0.0, (red_width - home_width) - (0.0 if left == 0 else 1.0) - (0.0 if right == 0 else 1.0) - 2 * public_margin)
    geom = annex_depth * annex_width + min(side, hab_zone) * max(0.0, home_depth - 1.0)
    garden_min = c['min_garden_after_annex_m2']['value']
    X = max(0.0, min(e['annex'], profile.annex_allowance(E_), geom, E_ - garden_min))
    r.update(E=E_, annex_max_tier=profile.annex_allowance(E_), annex_max_geometry=geom, annex=X, garden=E_ - X)
    return r


def evaluate(ctx, e):
    profile, asm = ctx.profile, ctx.asm
    s, a, wa = facts(ctx), asm['access'], asm['water']
    road = s['road_inside_m2']
    A = s['geometric_area_m2'] - (road if e['road_strip'] == 'excluded' else 0.0)
    existing_infra = road if e['road_strip'] == 'counted' else 0.0
    n, nb = e['n'], e['n_back']
    nf = n - nb
    chk = []

    def check(rule, ok, detail):
        chk.append(dict(rule=rule, ok=bool(ok), detail=detail))
        return ok

    depth, length = s['depth_from_street_m'], s['length_along_street_m']
    frontage = s['access_frontage_m'] - a['corner_frontage_deduction_m']['value']
    lane_w = a['private_lane_width_m']['value']
    acc = e['access']
    if acc == 'row':
        loss, n_lanes = 0.0, 0
    elif acc in ('shared_lane', 'court'):
        n_lanes = 1
        loss = (a['emergency_lane_width_m']['value'] if acc == 'court' else lane_w) + 2.0
    elif acc == 'pairs':
        n_lanes = math.ceil(nb / 2)
        loss = n_lanes * (lane_w + 2.0)
    else:
        n_lanes = nb
        loss = nb * (3.0 + 1.0)
    front_frontage = frontage - loss

    red_max, infra_max = e.get('red_pct', profile.red_max) * A, e.get('infra_pct', profile.infra_max) * A
    dw = profile.driveway
    driveway_area = dw['width_m'] * dw['length_m']
    red = red_max
    driveways_on_red = e['entrances'] == 'red'
    for _ in range(30):
        gfa_total = profile.far * red                                   # R16
        gfa_home = gfa_total / n
        living_home = asm['home']['living_per_gfa']['value'][str(e['storeys'])] * gfa_home
        zone = e['zone']
        res = profile.resident_norm(living_home, zone)
        vis = profile.visitor_norm(zone)
        extra = n * max(0.0, res - dw['counts_as'])
        shared_spaces = math.ceil(n * vis + extra - 1e-9)          # R24: rounded at the end
        shared_area = shared_spaces * asm['parking']['visitor_space_m2']['value']
        red_homes = red - (n * driveway_area if driveways_on_red else 0.0)
        red_i = red_homes / n
        width_f = front_frontage / nf if nf else 0
        lf = lot(ctx, red_i, width_f, e, e['storeys'], gfa_home) if nf else None
        front_depth = dw['length_m'] + (lf['red_depth'] if lf else 0) + (profile.public_strip_m if e['regime'] == 'IND' else 0.0)
        lane_length = front_depth + 1.0 if nb else 0.0
        if nb and lane_length + dw['length_m'] + 3 > profile.fire_access_m:
            lane_w_eff = a['emergency_lane_width_m']['value']
        else:
            lane_w_eff = lane_w
        length_back = length - 2 * profile.public_strip_m
        width_b = min(length_back / nb, 20.0) if nb else 0
        if acc == 'shared_lane':
            lanes = lane_w_eff * (lane_length + max(0.0, nb * width_b - width_b))
        elif acc == 'pairs':
            lanes = n_lanes * lane_w_eff * lane_length
        elif acc == 'stems':
            lanes = nb * (lane_w_eff if lane_w_eff > lane_w else 3.0) * lane_length
        elif acc == 'court':
            lanes = a['emergency_lane_width_m']['value'] * lane_length + a['turning_court_m2']['value'] + 30 * max(0, nb - 4)
        else:
            lanes = 0.0
        infra = existing_infra + lanes + shared_area + (0.0 if driveways_on_red else n * driveway_area)
        excess = infra - infra_max
        new_red = min(red_max, red_max + infra_max - infra) if excess > 0 else red_max   # R03
        if abs(new_red - red) < 0.01:
            break
        red = new_red
    lb = lot(ctx, red_i, width_b, e, e['storeys'], gfa_home) if nb else None

    check('R03', red + infra <= red_max + infra_max + 1e-6, f'red {red:.0f} + infra {infra:.0f} <= {red_max + infra_max:.0f}')
    check('R01', red <= red_max + 1e-6, f'roodkavel {red:.0f} <= {red_max:.0f}')
    check('R11', front_frontage > 0 and (nf == 0 or width_f > 0), f'usable front frontage {front_frontage:.1f} m')
    lots = [x for x in (lf, lb) if x]
    for name, l in (('front', lf), ('back', lb)):
        if l:
            check('R10', 'error' not in l, f"{name} lot: red width {l['red_width']:.1f} m, red depth {l['red_depth']:.1f} m"
                  + (f" ({l['error']})" if 'error' in l else ''))
    if any('error' in l for l in lots):
        return dict(scenario=dict(e), viable=False, checks=chk, reason='home_does_not_fit')

    ind_extra = profile.public_strip_m if e['regime'] == 'IND' else 0.0
    annexes = [lf['annex']] * nf + ([lb['annex']] * nb if lb else [])
    if e['annex_in_far']:
        annexes = [min(x, gfa_home - 30.0) for x in annexes]
    footprints = sum(l['footprint'] for l in [lf] * nf + ([lb] * nb if lb else []))
    paving = lanes + shared_area + n * driveway_area
    impervious = footprints + sum(annexes) + paving * wa['permeable_paving_factor']['value']
    volume = profile.water['m3_per_m2_impervious'] * impervious           # R27
    pond = volume / wa['active_depth_m']['value'] * wa['slope_factor']['value']
    water = max(profile.water_min * A, s['water_inside_m2'] + pond)        # R02
    green = max(0.0, profile.green_water_min * A - water)
    farming = A - red - infra - water - green
    check('R27', True, f'impervious {impervious:.0f} m2 -> {volume:.0f} m3 -> pond {pond:.0f} m2')
    check('R02', water + green >= profile.green_water_min * A - 1e-6 and water >= profile.water_min * A - 1e-6,
          f'water {water:.0f} + green {green:.0f} >= {profile.green_water_min * A:.0f}')
    check('R01', farming >= profile.farming_min * A - 1e-6, f'farming {farming:.0f} >= {profile.farming_min * A:.0f}')
    water_depth = (water - s['water_inside_m2']) / length_back
    used = (dw['length_m'] + lf['red_depth'] + ind_extra if nf else 0)
    if nb:
        used += {'shared_lane': lane_w_eff, 'court': math.sqrt(a['turning_court_m2']['value'])}.get(acc, 0.0)
        used += dw['length_m'] + lb['red_depth'] + ind_extra
    used += profile.public_strip_m + water_depth
    check('R09', used <= depth + 1e-6, f'depth used {used:.1f} m of {depth:.1f} m')
    if nb:
        lim = profile.walking_distance(e['zone'])
        check('R26', lane_length + 10 <= lim, f'back home ~{lane_length + 10:.0f} m from the spaces (<= {lim:.0f} m)')
        check('R31', True, f'internal lane {lane_length:.0f} m, width {lane_w_eff:.1f} m')
    check('R25', True, f'double driveway per home on {"roodkavel" if driveways_on_red else "infra"}; '
          f'norm {res + vis:.2f}/home; {shared_spaces} shared spaces')
    reached = all(x >= e['annex'] - 1e-6 for x in annexes)
    check('R20', True, f'annex per home: front {lf["annex"]:.1f} m2' + (f', back {lb["annex"]:.1f} m2' if lb else ''))
    viable = all(c['ok'] for c in chk)

    lg = asm['home']['living_per_gfa']['value'][str(e['storeys'])]
    la = asm['home']['living_per_gfa_annex']['value']
    homes = []
    for i, x in enumerate(annexes):
        gfa_i = gfa_home - (x if e['annex_in_far'] else 0.0)
        living = lg * gfa_i + la * x
        homes.append(dict(row='front' if i < nf else 'back', gfa_home=gfa_i, annex=x, living=living,
                          price=E.price_curve(asm, living, E.TYPOLOGIES[e['typology']]['price_factor'])))
    living_min = e.get('living_min', 0)
    if living_min:
        ok_min = min(h['living'] for h in homes) >= living_min
        chk.append(dict(rule='PRODUCT', ok=ok_min, detail=f"minimum home {living_min} m2 GO"))
        viable = viable and ok_min
    gross = sum(h['price'] for h in homes) * e.get('price_factor', 1.0)
    net = E.net_of_vat(ctx, gross) if e['vat'] == 'price_includes_vat' else gross
    gfa_main = sum(h['gfa_home'] for h in homes)
    L = E.budget(asm, n, gfa_main, footprints, sum(annexes), lanes, n * driveway_area + shared_area,
                 farming + green, pond, net, e.get('cost_factor', 1.0), costs=ctx.costs)
    cost = sum(L.values())
    return dict(
        scenario=dict(e), viable=viable, annex_target_reached=reached, checks=chk,
        land=dict(A=A, roodkavel=red, infra=infra, existing_infra=existing_infra, lanes=lanes, shared_spaces=shared_spaces,
                  water=water, pond=pond, green=green, farming=farming,
                  farming_slack=farming - profile.farming_min * A, depth_used=used,
                  lane_length=lane_length, lane_width=lane_w_eff if nb else 0.0),
        programme=dict(gfa_main=gfa_main, annexes=sum(annexes), living_total=sum(h['living'] for h in homes),
                       homes=homes, front_lot=lf, back_lot=lb),
        economics=dict(gross=gross, net=net, cost=cost, margin=net - cost, cost_lines=L))


def scenarios(ctx, fixed=None, ns=range(2, 13), storeys=None):
    asm = ctx.asm
    fixed = {**BASE, **(fixed or {})}
    storeys = storeys or asm['home']['storeys']['base']
    for reg, rs, acc, n, st, typ, annex, ent in itertools.product(
            ['PLAN', 'IND'], ['counted', 'excluded'], ACCESS, ns, storeys,
            list(E.TYPOLOGIES), asm['home']['target_annex_m2']['values'], ['infra', 'red']):
        backs = [0] if acc == 'row' else range(1, n)
        for nb in backs:
            yield dict(regime=reg, road_strip=rs, access=acc, n=n, n_back=nb, storeys=st, typology=typ,
                       annex=annex, entrances=ent, **fixed)
