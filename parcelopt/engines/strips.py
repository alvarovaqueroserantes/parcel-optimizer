"""Strip engine: each home on a complete kavel (own roodkavel, farming, green, water and driveway).

The parcel is cut into strips perpendicular to the access side (bottom of the local frame) that run to the back, and the
position of the cuts is optimised. Interpretations (cfg):
  edge       strict: 2 m public on each side of an inner boundary | shared: one 2 m path (R09)
  farm_edge  share of the side public strip that may be walkable farming land (R09, R28)
  balance    strict: each kavel meets 13.6 | neighbours: the whole meets 13.6 (13.6.3, R05)
  road_strip counted / excluded (existing carriageway inside the parcel, R34)
"""
import math

from shapely.geometry import box
from shapely.ops import unary_union

from .geom import INF, strip_y, solve, y_front, empty
from . import economics as E


def _home(ctx):
    c = ctx.asm['home']
    return dict(min_width=c['home_min_width_m']['value'], depth=c['home_depth_m']['value'],
                min_depth=c['home_min_depth_m']['value'], front=c['front_red_strip_m']['value'])


def kavel(ctx, a, b, cfg, bays, frac, red_factor=1.0):
    """Lay out a kavel [a, b] and return metrics and polygons (no economics). Cached per context."""
    key = ('kavel', a, b, cfg, bays, frac, red_factor)
    if key in ctx.cache:
        return ctx.cache[key]
    r = _kavel(ctx, a, b, cfg, bays, frac, red_factor)
    ctx.cache[key] = r
    return r


def _kavel(ctx, a, b, cfg, bays, frac, red_factor):
    edge, farm_edge, balance, road_strip, _ = cfg
    f = ctx.frame
    ps = ctx.profile.public_strip_m
    base = f.parcel.difference(f.road) if road_strip == 'excluded' else f.parcel
    L = base.intersection(box(a, -INF, b, INF))
    A = L.area
    road = L.intersection(f.road) if road_strip == 'counted' else empty()
    side = ps / 2 if edge == 'shared' else ps
    e_l = 0.0 if a <= f.xmin + 1e-6 else side
    e_r = 0.0 if b >= f.xmax - 1e-6 else side
    inner = L.intersection(base.buffer(-ps)).intersection(box(a + e_l, -INF, b - e_r, INF)).difference(f.road)
    if inner.is_empty or inner.area < 50:
        return dict(ok=False, reason='kavel too narrow', A=A)
    ix0, iy0, ix1, iy1 = inner.bounds
    yf = y_front(inner, ix0 + 0.2, ix1 - 0.2)
    best, failure = None, None
    for placement in ('beside', 'in_front'):
        r = _distribute(ctx, L, A, road, inner, ix0, ix1, iy1, yf, placement, bays, cfg, frac, red_factor)
        if r.get('ok'):
            if best is None or r['living'] > best['living']:
                best = r
        elif failure is None or 'does not fit' not in r['reason']:
            failure = r
    return best or failure


def _distribute(ctx, L, A, road, inner, ix0, ix1, iy1, yf, placement, bays, cfg, frac, red_factor=1.0):
    edge, farm_edge, balance, road_strip, _ = cfg
    profile, asm, f = ctx.profile, ctx.asm, ctx.frame
    dw_w, dw_len = profile.driveway['width_m'], profile.driveway['length_m']
    fire = asm['design']['fire_separation_m']
    margin, rear_line = profile.annex['public_margin_m'], profile.annex['rear_yard_line_m']
    hab_zone = profile.annex['habitable_zone_m']
    garden_min = asm['home']['min_garden_after_annex_m2']['value']
    c = _home(ctx)
    xd = ix0                                          # driveway on the left side of the kavel
    pad = box(xd, yf, xd + dw_w, yf + dw_len).intersection(L)
    crossing = box(xd, -INF, xd + dw_w, yf).intersection(L).difference(road)
    bay = box(xd + dw_w, yf, xd + dw_w + 2.5 * bays, yf + dw_len).intersection(L) if bays else empty()
    infra_geom = unary_union([road, pad, crossing, bay])
    infra = infra_geom.area
    if balance == 'neighbours':
        red_target = profile.red_max * A * red_factor
    else:
        red_target = min(profile.red_max * A, profile.red_infra_max * A - infra)        # R03
    y_r0 = yf if placement == 'beside' else yf + dw_len
    zone = inner.difference(box(xd - 1, yf - 1, xd + dw_w + 2.5 * bays, yf + dw_len))
    x_home0 = xd + dw_w + 2.5 * bays + 0.5 if placement == 'beside' else None
    red_f = lambda t: strip_y(zone, y_r0, t)
    y_r1 = solve(lambda t: red_f(t).area, red_target, y_r0, iy1)
    red = red_f(y_r1)
    if red.geom_type != 'Polygon':           # R10: a single continuous building field
        parts = sorted(getattr(red, 'geoms', [red]), key=lambda g: -g.area)
        red = parts[0] if parts else red
    R = red.area
    gfa = profile.far * R                                # R16
    footprint = gfa / 2.0
    rx0, ry0, rx1, ry1 = red.bounds
    lim_left = max(rx0, L.bounds[0] + fire, (x_home0 or -1e9))
    lim_right = min(rx1, L.bounds[2] - fire)
    avail = lim_right - lim_left
    w = min(max(c['min_width'], footprint / c['depth']), avail)
    h = footprint / w if w > 0 else 99
    if h < c['min_depth']:
        w = footprint / c['min_depth']
        h = c['min_depth']
    out = dict(ok=False, A=A, placement=placement, reason='', roodkavel=R, infra=infra)
    if w < c['min_width'] - 1e-6 or w > avail + 1e-6:
        out['reason'] = f'home of {footprint:.0f} m2 does not fit in {avail:.1f} m of usable width'
        return out
    yh0 = (yf + c['front']) if placement == 'beside' else (y_r0 + c['front'])
    home = box(lim_left, yh0, lim_left + w, yh0 + h)
    if not red.buffer(1e-6).contains(home):
        out['reason'] = 'home outside the roodkavel'
        return out
    rear = strip_y(red, yh0 + rear_line, INF).difference(home)        # achtererfgebied (R19, R20)
    Eb = rear.area
    allowed = red.intersection(box(rx0 + margin, -INF, rx1 - margin, ry1 + 1))
    band = home.buffer(hab_zone, join_style=2).intersection(rear).intersection(allowed)
    xmax = max(0.0, min(profile.annex_allowance(Eb), band.area, Eb - garden_min))
    X = xmax * frac
    yb = yh0 + h
    behind = strip_y(band, yb, INF)
    if X <= behind.area:
        t = solve(lambda t: strip_y(behind, yb, yb + t).area, X, 0, hab_zone)
        annex = strip_y(behind, yb, yb + t)
    else:
        beside = strip_y(band, -INF, yb)
        s = solve(lambda s: strip_y(beside, yb - s, yb).area, X - behind.area, 0, h)
        annex = behind.union(strip_y(beside, yb - s, yb))
    X = annex.area
    impervious = footprint + X + pad.area + crossing.area + bay.area
    ditch = L.intersection(f.water)
    free = L.difference(red).difference(infra_geom).difference(ditch)
    pond_target = max(E.pond_area(ctx, impervious), profile.water_min * A - ditch.area)      # R27, R02
    yp = solve(lambda t: strip_y(free, f.ymax - t, INF).area, pond_target, 0, 30)
    pond = strip_y(free, f.ymax - yp, INF)
    water_geom = ditch.union(pond)
    water = water_geom.area
    public = L.difference(inner).difference(infra_geom).difference(water_geom)
    green = max((1 - farm_edge) * public.area, profile.green_water_min * A - water)      # R02
    farming = A - R - infra - water - green
    farming_geom = L.difference(red).difference(infra_geom).difference(water_geom)
    half = profile.farming['min_width_m'] / 2
    farming_usable = farming_geom.buffer(-half).buffer(half).area
    living = asm['home']['living_per_gfa']['value']['2'] * gfa + asm['home']['living_per_gfa_annex']['value'] * X
    out.update(ok=True, R=R, gfa=gfa, footprint=footprint, home_width=w, home_depth=h, E=Eb, annex=X, annex_max=xmax,
               garden=Eb - X, water=water, pond=pond.area, green=green, public=public.area, farming=farming,
               farming_usable=farming_usable, impervious=impervious, living=living, paving=pad.area + crossing.area + bay.area,
               frontage=L.boundary.intersection(f.road.buffer(1.0)).length if not f.road.is_empty else 0,
               geom=dict(kavel=L, red=red, home=home, annex=annex, infra=infra_geom, water=water_geom, public=public))
    return out


def check(ctx, lots, cfg):
    """Checks per kavel (strict balance) or for the whole (13.6.3)."""
    edge, farm_edge, balance, road_strip, _ = cfg
    profile = ctx.profile
    chk = []
    units = [lots] if balance == 'neighbours' else [[l] for l in lots]
    for u in units:
        A = sum(l['A'] for l in u)
        name = 'whole' if balance == 'neighbours' else f"kavel {u[0]['i']}"
        val = lambda k: sum(l[k] for l in u)
        chk.append(dict(rule='R01', unit=name, ok=val('R') <= profile.red_max * A + 0.5,
                        detail=f"roodkavel {val('R'):.0f} <= {profile.red_max * A:.0f}"))
        chk.append(dict(rule='R03', unit=name, ok=val('R') + val('infra') <= profile.red_infra_max * A + 0.5,
                        detail=f"roodkavel + infra {val('R') + val('infra'):.0f} <= {profile.red_infra_max * A:.0f}"))
        chk.append(dict(rule='R02', unit=name,
                        ok=val('water') >= profile.water_min * A - 0.5 and val('water') + val('green') >= profile.green_water_min * A - 0.5,
                        detail=f"water {val('water'):.0f} + green {val('green'):.0f} >= {profile.green_water_min * A:.0f}"))
        chk.append(dict(rule='R01', unit=name, ok=val('farming') >= profile.farming_min * A - 0.5,
                        detail=f"farming {val('farming'):.0f} >= {profile.farming_min * A:.0f}"))
    prod = profile.farming['productive_min']
    for l in lots:
        chk.append(dict(rule='R12', unit=f"kavel {l['i']}", ok=l['water'] > 0 and l['pond'] >= 0,
                        detail='pond next to the existing water or at the back'))
        chk.append(dict(rule='R28', unit=f"kavel {l['i']}", ok=l['farming_usable'] >= prod * max(0.0, l['farming']) - 1,
                        detail=f"usable farming: {l['farming_usable']:.0f} of {l['farming']:.0f} m2"))
    return chk


def evaluate(ctx, cuts, cfg, frac=1.0, premium=0.0):
    profile, f = ctx.profile, ctx.frame
    edges = [f.xmin] + list(cuts) + [f.xmax]
    n = len(edges) - 1
    nb = math.ceil(profile.visitor_norm(ctx.parking_zone) * n - 1e-9)   # R24, joint permit
    widths = [b - a for a, b in zip(edges, edges[1:])]
    with_bay = set(sorted(range(n), key=lambda i: -widths[i])[:nb])
    factor = 1.0
    if cfg[2] == 'neighbours':
        # 13.6.3 + R03: the roodkavel of the whole is reduced if the joint infra exceeds its maximum
        prev = [kavel(ctx, round(a, 3), round(b, 3), cfg, 1 if i in with_bay else 0, frac)
                for i, (a, b) in enumerate(zip(edges, edges[1:]))]
        if all(x and 'infra' in x and 'A' in x for x in prev):
            At, It = sum(x['A'] for x in prev), sum(x['infra'] for x in prev)
            factor = round(min(1.0, (profile.red_infra_max * At - It) / (profile.red_max * At)) - 0.0005, 3)
    lots = []
    for i, (a, b) in enumerate(zip(edges, edges[1:])):
        r = kavel(ctx, round(a, 3), round(b, 3), cfg, 1 if i in with_bay else 0, frac, factor)
        if not r or not r.get('ok'):
            return dict(ok=False, reason=f"kavel {i + 1}: {r.get('reason') if r else 'no data'}", cuts=cuts, n=n)
        lots.append({**{k: v for k, v in r.items() if k != 'geom'}, 'i': i + 1, 'a': a, 'b': b, 'geom': r['geom']})
    chk = check(ctx, lots, cfg)
    violations = sum(1 for c in chk if not c['ok'])
    for l in lots:
        l['price'] = E.price(ctx, l['living'], l['A'], 'detached') + premium * max(0.0, l['A'] - l['R'])
    gross = sum(l['price'] for l in lots)
    net = E.net_of_vat(ctx, gross)
    L = E.budget(ctx.asm, n, sum(l['gfa'] for l in lots), sum(l['footprint'] for l in lots), sum(l['annex'] for l in lots),
                 0.0, sum(l['paving'] for l in lots), sum(max(0, l['farming']) + l['green'] for l in lots),
                 sum(l['pond'] for l in lots), net, build_factor=ctx.scenario.get('build_factor', 1.0), costs=ctx.costs)
    cost = sum(L.values())
    return dict(ok=violations == 0, violations=violations, cuts=list(cuts), n=n, lots=lots, checks=chk, gross=gross,
                net=net, cost=cost, margin=net - cost, cost_lines=L)


def score(ctx, r):
    if 'lots' not in r:
        return -1e9
    if not r['ok']:
        p = ctx.profile
        deficit = sum(max(0, p.farming_min * l['A'] - l['farming']) + max(0, l['R'] + l['infra'] - p.red_infra_max * l['A'])
                      for l in r['lots'])
        return -1e7 - 1e3 * r['violations'] - deficit
    return r['margin']


def optimise(ctx, n, cfg, frac=1.0):
    """Coordinate search over the position of the cuts, from several starts."""
    f = ctx.frame
    total = f.parcel.area
    cuts = [solve(lambda x: f.parcel.intersection(box(-INF, -INF, x, INF)).area, total * k / n, f.xmin, f.xmax, 30)
            for k in range(1, n)]
    starts = [cuts, [f.xmin + (f.xmax - f.xmin) * k / n for k in range(1, n)],
              [c + 3.0 * (1 - 2 * (k % 2)) for k, c in enumerate(cuts)]]
    best = None
    for c0 in starts:
        cur = list(c0)
        rc = evaluate(ctx, cur, cfg, frac)
        for step in (4.0, 2.0, 1.0, 0.5):
            improved = True
            while improved:
                improved = False
                for j in range(len(cur)):
                    for dlt in (-step, step):
                        cand = list(cur)
                        cand[j] += dlt
                        lo = (cand[j - 1] if j else f.xmin) + 6
                        hi = (cand[j + 1] if j + 1 < len(cand) else f.xmax) - 6
                        if not lo <= cand[j] <= hi:
                            continue
                        rr = evaluate(ctx, cand, cfg, frac)
                        if score(ctx, rr) > score(ctx, rc) + 1:
                            cur, rc, improved = cand, rr, True
        if best is None or score(ctx, rc) > score(ctx, best):
            best = rc
    return best
