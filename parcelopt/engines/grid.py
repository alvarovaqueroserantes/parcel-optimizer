"""Grid engine: N homes on their own sub-plots (columns and rows) with internal lanes.

Regime: own plan (landschapsplan, R06): the percentages of 13.6 are met by the whole; there is no public strip between
sub-plots; each home has its sub-plot with a contiguous roodkavel (R10, R19), its double driveway (R25) and its private
farming land behind. Shared: internal lanes (infra, accessible), perimeter public strip, pond.

Levers: two-storey core that uses the FAR + equal ground-floor annex outside the FAR (R20, R22); lanes on inner
boundaries or on the edges (overlapping the public strip); mirrored semi-detached pairs; driveways on infra or on the
roodkavel (R13); existing carriageway inside the parcel counted or excluded (R34); grouped parking (R37); optionally
two home types.

Everything is in the context's local frame (access side at the bottom). Legal numbers come from ctx.profile and design
numbers from ctx.asm['design'].
"""
import itertools
import math
from collections import Counter

from shapely.geometry import box
from shapely.ops import unary_union

from .geom import INF, strip_y, solve, y_front, empty
from . import economics as E


class Pattern:
    """Discrete pattern: rows per column and lanes on column boundaries (0 = left edge, K = right edge)."""

    def __init__(self, rows, lanes, typology, entrances, road_strip, mix=None):
        self.rows, self.lanes = tuple(rows), tuple(sorted(lanes))
        self.typology, self.entrances, self.road_strip = typology, entrances, road_strip
        self.mix = tuple(mix) if mix else None      # (GFA ratio of type B / type A, number of type B homes)
        self.K, self.n = len(rows), sum(rows)

    def key(self):
        base = (self.rows, self.lanes, self.typology, self.entrances, self.road_strip)
        return base + (self.mix,) if self.mix else base

    @property
    def shared(self):
        return self.entrances.startswith('shared')

    def valid(self):
        if self.shared:
            return not self.lanes
        for k, r in enumerate(self.rows):
            if r == 2 and k not in self.lanes and k + 1 not in self.lanes:
                return False
        return True


def _d(ctx):
    return ctx.asm['design']


def court_spaces(ctx, n):
    """Spaces of the grouped parking court: residents (home < 75 m2 in the permit) + visitors (R24)."""
    z = ctx.profile.parking['zones'][ctx.parking_zone]
    return math.ceil((z['residents'][0][1] + z['visitors']) * n - 1e-9)


def base_area(ctx, road_strip):
    f = ctx.frame
    return f.parcel.difference(f.road) if road_strip == 'excluded' else f.parcel


def housing_area(ctx, base):
    """Keep residential plots on the assigned subarea; balance quotas on the full field."""
    return base.intersection(ctx.housing_mask) if ctx.housing_mask is not None else base


def geometry(ctx, p, xs, ys):
    """Lots, lanes and metadata for column cuts xs (K-1) and depths ys (one per two-row column)."""
    f, d = ctx.frame, _d(ctx)
    dw_len, lane_w = ctx.profile.driveway['length_m'], d['private_lane_width_m']
    base = base_area(ctx, p.road_strip)
    layout = housing_area(ctx, base)
    if layout.is_empty:
        raise ValueError('no residential land left after accounting for the existing road')
    lx0, _, lx1, _ = layout.bounds
    edges = [lx0] + list(xs) + [lx1]
    yk = {}
    it = iter(ys)
    for k, r in enumerate(p.rows):
        if r == 2:
            yk[k] = next(it)
    lanes = {}
    for j in p.lanes:
        served = [k for k in (j - 1, j) if 0 <= k < p.K and p.rows[k] == 2]
        side = 'left' if j == 0 else ('right' if j == p.K else None)
        if side in ctx.side_streets:
            # corner: the existing side street acts as the lane (no new infra) along the stretch where it touches the parcel
            y0c, y1c = ctx.side_streets[side]
            xv = f.xmin if side == 'left' else f.xmax
            lanes[j] = dict(geom=empty(), x0=xv, x1=xv, y_end=y1c, y_start=y0c, served=served, virtual=True)
            continue
        y_end = max([yk[k] + dw_len for k in served] + [8.0])
        x = edges[j]
        x0, x1 = (x, x + lane_w) if j == 0 else ((x - lane_w, x) if j == p.K else (x - lane_w / 2, x + lane_w / 2))
        lanes[j] = dict(geom=box(x0, -INF, x1, y_end).intersection(base), x0=x0, x1=x1, y_end=y_end, served=served)
    if p.shared:
        # grouped parking next to the street (R24-R26, R37); footpaths <= 1.5 m (BOPA 5.3)
        depth = court_spaces(ctx, p.n) / 2 * d['court_space_depth_m'] + 2.0
        x0, x1 = (f.xmin, f.xmin + d['court_width_m']) if p.entrances.endswith('left') else (f.xmax - d['court_width_m'], f.xmax)
        lanes['court'] = dict(geom=box(x0, -INF, x1, 6.0 + depth).intersection(base), x0=x0, x1=x1, y_end=6.0 + depth, served=[])
    all_lanes = unary_union([c['geom'] for c in lanes.values()]) if lanes else empty()
    public = unary_union([f.edge, f.road, all_lanes])
    lots = []
    for k, r in enumerate(p.rows):
        a, b = edges[k], edges[k + 1]
        band = layout.intersection(box(a, -INF, b, INF)).difference(all_lanes)
        rows = [('front', -INF, yk[k]), ('back', yk[k], INF)] if r == 2 else [('single', -INF, INF)]
        for row, y0, y1 in rows:
            g = band.intersection(box(a, y0, b, y1))
            lane_side = None
            if row == 'back' and not p.shared:
                lane_side = 'left' if k in p.lanes else 'right'
            lots.append(dict(k=k, row=row, a=a, b=b, y0=y0, y1=y1, geom=g, lane_side=lane_side,
                             lane=lanes.get(k if lane_side == 'left' else k + 1) if lane_side else None))
    if p.typology == 'semi':
        by_row = {}
        for i, l in enumerate(lots):
            by_row.setdefault(l['row'] if l['row'] != 'single' else 'front', []).append(i)
        for idx in by_row.values():
            idx.sort(key=lambda i: lots[i]['a'])
            j = 0
            while j + 1 < len(idx):
                L1, L2 = lots[idx[j]], lots[idx[j + 1]]
                if L1['k'] + 1 == L2['k'] and L2['k'] not in p.lanes:
                    L1['wall'], L2['wall'] = 'right', 'left'
                    j += 2
                else:
                    j += 1
    return lots, lanes, public, base


def lot_layout(ctx, l, p, public, red_target, core, X_target):
    """Driveway, roodkavel, core and annex of one sub-plot. Returns a dict or a failure reason.

    If it fails and the lot has an oblique side that lifts the front line, it is retried with the robust front line.
    """
    r = _lot_layout(ctx, l, p, public, red_target, core, X_target)
    if not r.get('ok'):
        r2 = _lot_layout(ctx, l, p, public, red_target, core, X_target, robust=True)
        if r2.get('ok'):
            return r2
    return r


def _lot_layout(ctx, l, p, public, red_target, core, X_target, robust=False):
    profile, d = ctx.profile, _d(ctx)
    dw_w, dw_len = profile.driveway['width_m'], profile.driveway['length_m']
    fire, margin = d['fire_separation_m'], profile.annex['public_margin_m']
    hab_zone, rear_line = profile.annex['habitable_zone_m'], profile.annex['rear_yard_line_m']
    garden_min = ctx.asm['home']['min_garden_after_annex_m2']['value']
    g = l['geom']
    if g.is_empty or g.area < 60:
        return dict(ok=False, reason='empty lot')
    inner = g.difference(public)
    if inner.is_empty:
        return dict(ok=False, reason='lot without interior')
    ix0, iy0, ix1, iy1 = inner.bounds
    if robust and y_front(inner, ix0 + 0.2, ix1 - 0.2, True) == y_front(inner, ix0 + 0.2, ix1 - 0.2):
        return dict(ok=False, reason='no oblique side')
    w_c, d_c = core
    wall = l.get('wall')
    shared = p.shared
    if shared:
        y_pad = l['y0'] if l['row'] == 'back' else y_front(inner, ix0 + 0.2, ix1 - 0.2, robust)
        if y_pad is None:
            return dict(ok=False, reason='no frontage')
        x_pad0 = ix0 - 50.0
    elif l['lane_side']:
        lane = l['lane']
        y_pad = l['y0']
        x_pad0 = lane['x1'] if l['lane_side'] == 'left' else lane['x0'] - dw_w
        if lane['y_end'] < y_pad + dw_len - 1e-6:
            return dict(ok=False, reason='lane too short')
        if lane.get('virtual') and y_pad < lane['y_start'] - 1e-6:
            return dict(ok=False, reason='the side street does not reach the lot')
    else:
        y_pad = y_front(inner, ix0 + 0.2, ix1 - 0.2, robust)
        if y_pad is None:
            return dict(ok=False, reason='no frontage')
        side = 'right' if wall == 'left' else 'left'
        x_pad0 = ix0 if side == 'left' else ix1 - dw_w
    pad = box(x_pad0, y_pad, x_pad0 + dw_w, y_pad + dw_len).intersection(g) if not shared else empty()
    crossing = empty() if shared else box(x_pad0, -INF, x_pad0 + dw_w, y_pad).intersection(g).difference(ctx.frame.road).difference(
        l['lane']['geom'] if l['lane_side'] else empty())
    pad_left = x_pad0 < (ix0 + ix1) / 2
    best = None
    reasons = []
    inner_width = ix1 - ix0
    for placement in (('free',) if shared else ('beside', 'in_front')):
        y_r0 = y_pad if placement in ('beside', 'free') else y_pad + dw_len
        for extra in (1.5, 4.0, 9.0, 99.0):
            w_r = w_c + extra + (dw_w + 0.3 if placement == 'beside' and p.entrances == 'red' else 0.0)
            w_r = min(w_r, inner_width)
            if placement == 'beside':
                if p.entrances == 'red':
                    x0 = x_pad0 if pad_left else x_pad0 + dw_w - w_r
                else:
                    x0 = x_pad0 + dw_w + 0.3 if pad_left else x_pad0 - 0.3 - w_r
            elif placement == 'in_front':
                x0 = x_pad0 + dw_w / 2 - w_r / 2
            else:
                x0 = ix0 if wall != 'right' else ix1 - w_r
            x0 = min(max(x0, ix0), ix1 - w_r)
            zone = inner.intersection(box(x0, -INF, x0 + w_r, INF))
            if not shared and (p.entrances == 'infra' or placement == 'in_front'):
                zone = zone.difference(box(x_pad0 - 0.01, y_pad - 1, x_pad0 + dw_w + 0.01, y_pad + dw_len))
            y_r1 = solve(lambda t: strip_y(zone, y_r0, t).area, red_target, y_r0, iy1 + 1)
            red = strip_y(zone, y_r0, y_r1)
            if red.geom_type != 'Polygon' or red.area < red_target - 1.0:
                reasons.append('roodkavel does not fit')
                continue
            rx0, ry0, rx1, ry1 = red.bounds
            left = l['a'] + (0 if wall == 'left' else fire)
            right = l['b'] - (0 if wall == 'right' else fire)
            free = red.difference(public.buffer(margin))
            if not shared and (placement == 'beside' or p.entrances == 'red'):
                free = free.difference(box(x_pad0 - 0.3, y_pad - 1, x_pad0 + dw_w + 0.3, y_pad + dw_len))
            if free.is_empty:
                reasons.append('no free space')
                continue
            lx0, ly0, lx1, ly1 = free.bounds
            left, right = max(left, lx0), min(right, lx1)
            y_home = max(ly0 if placement == 'in_front' or p.entrances == 'infra' else ry0,
                         ry0 + (fire if l['row'] == 'back' else margin))
            if right - left < w_c - 1e-6:
                reasons.append(f'width {right - left:.1f} < core {w_c:.1f}')
                continue
            x_home = right - w_c if (wall == 'right' or (not wall and pad_left)) else left
            home = box(x_home, y_home, x_home + w_c, y_home + d_c)
            if not free.buffer(1e-6).contains(home):
                reasons.append('core outside the free roodkavel')
                continue
            rear = strip_y(red, y_home + rear_line, INF).difference(home)
            Eb = rear.area
            allowed = free.intersection(
                box(l['a'] + (0 if wall == 'left' else margin), -INF, l['b'] - (0 if wall == 'right' else margin), INF))
            band = home.buffer(hab_zone, join_style=2).intersection(rear).intersection(allowed)
            xmax = max(0.0, min(profile.annex_allowance(Eb), band.area, Eb - garden_min))
            r = dict(ok=True, placement=placement, red=red, home=home, band=band, E=Eb, X_max=xmax, pad=pad, crossing=crossing,
                     y_home=y_home, red_width=w_r)
            if best is None or xmax > best['X_max']:
                best = r
    if best is None:
        return dict(ok=False, reason='; '.join(f'{m} x{c}' for m, c in Counter(reasons).most_common(2)) or 'no placement')
    if best['X_max'] + 1e-6 < X_target:
        best['ok'] = False
        best['reason'] = f"maximum annex {best['X_max']:.0f} < {X_target:.0f}"
    return best


def trim_annex(ctx, band, home, X):
    yb = home.bounds[3]
    hab_zone = ctx.profile.annex['habitable_zone_m']
    behind = strip_y(band, yb, INF)
    if X <= behind.area:
        t = solve(lambda t: strip_y(behind, yb, yb + t).area, X, 0, hab_zone)
        return strip_y(behind, yb, yb + t)
    beside = strip_y(band, -INF, yb)
    s = solve(lambda s: strip_y(beside, yb - s, yb).area, X - behind.area, 0, 20)
    return behind.union(strip_y(beside, yb - s, yb))


def evaluate(ctx, p, xs, ys, frac=1.0, farm_edge=0.0, detail=False):
    profile, d = ctx.profile, _d(ctx)
    lots, lanes, public, base = geometry(ctx, p, xs, ys)
    A = base.area
    n = len(lots)
    if n != p.n:
        return dict(ok=False, reason='lots')
    road = ctx.frame.road.area if p.road_strip == 'counted' else 0.0
    lanes_m2 = sum(c['geom'].area for c in lanes.values())
    n_bays = 0 if p.shared else math.ceil(profile.visitor_norm(ctx.parking_zone) * n - 1e-9)
    pads_area = 0.0 if p.shared else n * profile.driveway['width_m'] * profile.driveway['length_m']
    infra_fixed = road + lanes_m2 + n_bays * d['visitor_bay_m2'] + (pads_area if p.entrances == 'infra' else 0.0)
    crossings = 0.0
    for _ in range(3):   # each driveway's crossing depends on the placement: the roodkavel is readjusted (R03)
        best = _programme(ctx, p, lots, public, A, infra_fixed + crossings, frac)
        if not best.get('ok'):
            return dict(ok=False, reason=best.get('reason', 'core'), n=n)
        new = sum(r['crossing'].area for r in best['res'])
        if abs(new - crossings) < 0.5:
            break
        crossings = new
    return _close(ctx, p, xs, ys, lots, lanes, public, base, A, n, road, lanes_m2, n_bays, pads_area, infra_fixed, best,
                  farm_edge, detail)


def _weights(p, lots):
    """GFA weight of each home: 1 (type A) or the type B ratio on the largest plots (mixed option)."""
    if not p.mix:
        return [1.0] * len(lots), ['A'] * len(lots)
    ratio, n_b = p.mix
    largest = set(sorted(range(len(lots)), key=lambda i: -lots[i]['geom'].area)[:int(n_b)])
    return [ratio if i in largest else 1.0 for i in range(len(lots))], ['B' if i in largest else 'A' for i in range(len(lots))]


def housing_share(ctx):
    """Share of the roodkavel that may be housing (farming kavel: 1/3, or 2/3 with the BOPA deviation)."""
    k = ctx.profile.kavel
    if ctx.scenario.get('bopa_landbouw') and 'housing_share_max_bopa' in k:
        return k['housing_share_max_bopa']
    return k.get('housing_share_max', 1.0)


def _programme(ctx, p, lots, public, A, infra_prev, frac):
    profile, d = ctx.profile, _d(ctx)
    n = len(lots)
    red_total = min(profile.red_max * A, profile.red_infra_max * A - infra_prev)     # R01, R03
    red_total *= ctx.scenario.get('red_fraction', 1.0)          # less red to meet the minimums on small parcels
    if red_total <= 0:
        return dict(ok=False, reason='too much infra')
    red_housing = red_total * housing_share(ctx)
    weights, types = _weights(p, lots)
    S = sum(weights)
    red_l = [red_housing * w / S for w in weights]
    gfa_l = [profile.far * r for r in red_l]                                         # R16, FAR over the roodkavel
    footprint_l = [b / 2.0 for b in gfa_l]
    best = None
    for d_c in d['core_depths_m']:
        # the larger type grows in width and depth (depth x square root of the ratio); with equal homes, depth = d_c
        f_l = [d_c * math.sqrt(w) for w in weights]
        w_l = [h / f for h, f in zip(footprint_l, f_l)]
        if min(w_l) < d['core_min_width_m'] or max(w_l) > d['core_max_width_m']:
            continue
        res = [lot_layout(ctx, l, p, public, red_l[i], (w_l[i], f_l[i]), 0.0) for i, l in enumerate(lots)]
        if not all(r['ok'] for r in res):
            reason = next(r['reason'] for r in res if not r['ok'])
            if best is None:
                best = dict(ok=False, reason=reason)
            continue
        # equal homes within each type: a type's annex is the smallest its plots allow
        x_type = {t: frac * min(r['X_max'] for r, tt in zip(res, types) if tt == t) for t in set(types)}
        X_l = [x_type[t] for t in types]
        cand = dict(ok=True, core=(w_l[0], f_l[0]), cores=list(zip(w_l, f_l)), res=res, X=X_l[0], X_l=X_l,
                    red_total=red_total, red_housing=red_housing, red_l=red_l, gfa=gfa_l[0], gfa_l=gfa_l,
                    footprint=footprint_l[0], footprint_l=footprint_l, types=types)
        if best is None or not best.get('ok') or sum(X_l) > sum(best['X_l']):
            best = cand
    return best or dict(ok=False, reason='core')


def _close(ctx, p, xs, ys, lots, lanes, public, base, A, n, road, lanes_m2, n_bays, pads_area, infra_fixed, prog,
           farm_edge, detail):
    profile, d, f, asm = ctx.profile, _d(ctx), ctx.frame, ctx.asm
    red_total, res = prog['red_total'], prog['res']
    gfa_l, footprint_l, X_l, red_l, types = prog['gfa_l'], prog['footprint_l'], prog['X_l'], prog['red_l'], prog['types']
    crossings = sum(r['crossing'].area for r in res)
    impervious = sum(footprint_l) + sum(X_l) + pads_area + lanes_m2 + n_bays * d['visitor_bay_m2'] + crossings
    pond = max(E.pond_area(ctx, impervious), profile.water_min * A - f.water.area)              # R27, R02
    water = f.water.intersection(base).area + pond
    perimeter = f.edge.intersection(base).difference(f.road).area
    nature = profile.nature_min > 0
    if nature:
        # landscape kavel: the public strip is part of the public nature; scattered green is the minimum
        green = max(0.0, profile.green_water_min * A - water)
    else:
        green = max((1 - farm_edge) * max(0.0, perimeter - pond * 0.3), profile.green_water_min * A - water)
    infra = infra_fixed + crossings
    rest = A - red_total - infra - water - green        # farming (standard, farming kavel) or public nature (landscape)
    rest_min = (profile.nature_min if nature else profile.farming_min) * A
    chk = [
        dict(rule='R01', ok=red_total <= profile.red_max * A + 0.5,
             detail=f'roodkavel {red_total:.0f} <= {profile.red_max:.0%} ({profile.red_max * A:.0f})'),
        dict(rule='R03', ok=red_total + infra <= profile.red_infra_max * A + 0.5,
             detail=f'roodkavel + infra {red_total + infra:.0f} <= {profile.red_infra_max:.0%} ({profile.red_infra_max * A:.0f})'),
        dict(rule='R02', ok=water + green >= profile.green_water_min * A - 0.5,
             detail=f'water {water:.0f} + green {green:.0f} >= {profile.green_water_min:.0%} ({profile.green_water_min * A:.0f})'),
        dict(rule='R01', ok=rest >= rest_min - 0.5,
             detail=f"{'public nature' if nature else 'farming'} {rest:.0f} >= {rest_min:.0f}"),
    ]
    far_ends = [c['y_end'] for c in lanes.values() if not c.get('virtual')]
    if far_ends and max(far_ends) > profile.fire_access_m:
        chk.append(dict(rule='R31', ok=False, detail=f'lane of {max(far_ends):.0f} m: home more than {profile.fire_access_m:.0f} m from the street'))
    else:
        chk.append(dict(rule='R31', ok=True, detail=f"lanes of {max(far_ends) if far_ends else 0:.0f} m (<= {profile.fire_access_m:.0f} m)"))
    if p.shared:
        court = lanes['court']['geom']
        dist = max(1.2 * r['home'].distance(court) + 2.0 for r in res)
        lim = profile.walking_distance(ctx.parking_zone)
        chk.append(dict(rule='R26', ok=dist <= lim, detail=f'farthest home ~{dist:.0f} m walk from the parking (<= {lim:.0f} m)'))
    ok = all(c['ok'] for c in chk)
    home = asm['home']
    living_l = [home['living_per_gfa']['value']['2'] * b + home['living_per_gfa_annex']['value'] * x for b, x in zip(gfa_l, X_l)]
    # private plot valued by the market: the whole sub-plot, or only roodkavel + driveway if the rest is public nature
    private = [(red_l[i] + r['pad'].area) if nature else l['geom'].area for i, (l, r) in enumerate(zip(lots, res))]
    prices = [E.price(ctx, g, a, p.typology) for g, a in zip(living_l, private)]
    gross = sum(prices)
    net = E.net_of_vat(ctx, gross)
    L = E.budget(asm, n, sum(gfa_l), sum(footprint_l), sum(X_l), lanes_m2, pads_area + n_bays * d['visitor_bay_m2'] + crossings,
                 max(0, rest) + green, pond, net, build_factor=ctx.scenario.get('build_factor', 1.0), costs=ctx.costs)
    cost = sum(L.values())
    w_c, d_c = prog['core']
    types_out = {t: dict(n=types.count(t), living=living_l[types.index(t)], gfa=gfa_l[types.index(t)], annex=X_l[types.index(t)],
                         core=dict(width=prog['cores'][types.index(t)][0], depth=prog['cores'][types.index(t)][1],
                                   footprint=footprint_l[types.index(t)]))
                 for t in sorted(set(types))}
    out = dict(ok=ok, n=n, pattern=dict(rows=p.rows, lanes=p.lanes, typology=p.typology, entrances=p.entrances,
                                        road_strip=p.road_strip, mix=p.mix),
               xs=list(xs), ys=list(ys), A=A, roodkavel=red_total, roodkavel_housing=prog['red_housing'],
               roodkavel_home=prog['red_housing'] / n, infra=infra, lanes_m2=lanes_m2, bays=n_bays, water=water, pond=pond,
               green=green, farming=rest, rest_type='nature' if nature else 'farming',
               gfa_home=sum(gfa_l) / n, core=dict(width=w_c, depth=d_c, footprint=prog['footprint']), annex=sum(X_l) / n,
               living=sum(living_l) / n, types=types_out, price=gross / n, gross=gross, net=net, cost=cost, margin=net - cost,
               checks=chk, cost_lines={k: round(v) for k, v in L.items()},
               lots=[dict(k=l['k'], row=l['row'], area=l['geom'].area, private=pa, width=l['b'] - l['a'], E=r['E'],
                          X_max=r['X_max'], placement=r['placement'], type=t, living=g, annex=x, gfa=b,
                          private_outside_red=l['geom'].area - red_l[i] - r['pad'].area, price=pr)
                     for i, (l, r, pr, pa, t, g, x, b) in enumerate(zip(lots, res, prices, private, types, living_l, X_l, gfa_l))],
               scenario=dict(ctx.scenario))
    if detail:
        geo = []
        for l, r, x in zip(lots, res, X_l):
            annex = trim_annex(ctx, r['band'], r['home'], x)
            for layer, g in (('plot', l['geom']), ('roodkavel', r['red']), ('core', r['home']), ('annex', annex),
                             ('driveway', r['pad'].union(r['crossing']))):
                geo.append((layer, g, l['k'], l['row']))
        for j, c in lanes.items():
            if not c['geom'].is_empty:
                geo.append(('lane', c['geom'], j, ''))
        geo.append(('pond', _pond_geom(ctx, base, lanes, pond), -1, ''))
        geo.append(('public_strip', f.edge.intersection(base), -1, ''))
        out['geo'] = geo
    return out


def _pond_geom(ctx, base, lanes, area):
    """Pond strip along the existing water (or at the back if there is none): for drawing only."""
    from .geom import strip_x
    f = ctx.frame
    free = base.difference(unary_union([c['geom'] for c in lanes.values()] or [empty()]))
    if ctx.water_side == 'left':
        t = solve(lambda t: strip_x(free, f.xmin, f.xmin + t).area, area, 0, 20)
        return strip_x(base, f.xmin, f.xmin + t)
    if ctx.water_side == 'right':
        t = solve(lambda t: strip_x(free, f.xmax - t, f.xmax).area, area, 0, 20)
        return strip_x(base, f.xmax - t, f.xmax)
    t = solve(lambda t: strip_y(free, f.ymax - t, INF).area, area, 0, 20)
    return strip_y(base, f.ymax - t, INF)


def score(r):
    if not r.get('ok'):
        return -1e9 if 'margin' not in r else -1e8 + r['margin'] * 1e-3
    return r['margin']


DEPTH_STARTS = (0.435, 0.545)     # initial depth of the cut between rows, as a fraction of the depth
DEPTH_LIMITS = (0.25, 0.76)
MIN_COLUMN_WIDTH = 6.0


def starts(ctx, p):
    """Several initial cuts: equal widths and, with a parking court, columns that leave room for it."""
    f, d = ctx.frame, _d(ctx)
    layout = housing_area(ctx, f.parcel)
    xmin, ymin, xmax, ymax = layout.bounds
    depth = ymax - ymin
    n2 = sum(1 for r in p.rows if r == 2)
    out = []
    for fr in DEPTH_STARTS:
        y = ymin + fr * depth
        w = (xmax - xmin) / p.K
        out.append(([xmin + w * k for k in range(1, p.K)], [y] * n2))
        if p.shared and p.K > 1:
            if p.entrances.endswith('left'):
                x0 = xmin + d['court_width_m'] + 1.0
                w = (xmax - x0) / (p.K - 1)
                out.append(([x0 + w * k for k in range(0, p.K - 1)], [y] * n2))
            else:
                x1 = xmax - d['court_width_m'] - 1.0
                w = (x1 - xmin) / (p.K - 1)
                out.append(([xmin + w * k for k in range(1, p.K)], [y] * n2))
    return out


def initial_cuts(ctx, p):
    return max(starts(ctx, p), key=lambda c: score(evaluate(ctx, p, *c)))


def optimise(ctx, p, frac=1.0, farm_edge=0.0, steps=(2.0, 1.0)):
    """Coordinate search over column cuts and row depths."""
    layout = housing_area(ctx, ctx.frame.parcel)
    xmin, ymin, xmax, ymax = layout.bounds
    depth = ymax - ymin
    y_lo, y_hi = ymin + DEPTH_LIMITS[0] * depth, ymin + DEPTH_LIMITS[1] * depth
    xs, ys = initial_cuts(ctx, p)
    best = evaluate(ctx, p, xs, ys, frac, farm_edge)
    for step in steps:
        improved = True
        while improved:
            improved = False
            for var in range(len(xs) + len(ys)):
                for dlt in (-step, step):
                    nx, ny = list(xs), list(ys)
                    if var < len(xs):
                        nx[var] += dlt
                        lo = (nx[var - 1] if var else xmin) + MIN_COLUMN_WIDTH
                        hi = (nx[var + 1] if var + 1 < len(nx) else xmax) - MIN_COLUMN_WIDTH
                        if not lo <= nx[var] <= hi:
                            continue
                    else:
                        ny[var - len(xs)] += dlt
                        if not y_lo <= ny[var - len(xs)] <= y_hi:
                            continue
                    r = evaluate(ctx, p, nx, ny, frac, farm_edge)
                    if score(r) > score(best) + 1:
                        xs, ys, best, improved = nx, ny, r, True
    return best


def patterns_for(ctx, ns=range(6, 11), homes='equal', mixed_ratio=1.5, road_strip='both'):
    """Patterns adapted to the parcel: the road-strip option only if there is existing carriageway inside (and the
    reviewer did not rule it out with road_strip='counted'), and mixed variants (type B on a third and on half of the
    homes) if homes == 'mixed'."""
    strips = ('counted', 'excluded') if ctx.frame.road.area >= 1.0 and road_strip != 'counted' else ('counted',)
    layout = housing_area(ctx, ctx.frame.parcel)
    width = layout.bounds[2] - layout.bounds[0]
    # columns that fit along the frontage: ~8 m per home in one row, ~12 m per column with homes in front and behind
    k_max = max(2, min(10, int(width / 8.0)))
    k_two = max(2, min(k_max, int(width / 12.0)))
    for p in patterns(ns, road_strips=strips, k_max_two_rows=k_two, k_max=k_max):
        yield p
        if homes == 'mixed' and p.n >= 3:
            for n_b in sorted({max(1, p.n // 3), p.n // 2}):
                yield Pattern(*p.key(), (mixed_ratio, n_b))


ENTRANCES = ('infra', 'red', 'shared_left', 'shared_right')


def patterns(ns=range(6, 11), entrances=ENTRANCES, typologies=('detached', 'semi'), road_strips=('counted', 'excluded'),
             k_max_two_rows=5, k_max=10):
    """Layout families: columns of 1 or 2 rows, up to 2 lanes, typology, parking and road strip."""
    seen = set()
    for K in range(1, k_max + 1):
        row_options = itertools.product((1, 2), repeat=K) if K <= k_max_two_rows else [(1,) * K]
        for rows in row_options:
            if sum(rows) not in ns:
                continue
            for mm in range(0, 3):
                for lanes in itertools.combinations(range(K + 1), mm):
                    for typ, ent, rs in itertools.product(typologies, entrances, road_strips):
                        p = Pattern(rows, lanes, typ, ent, rs)
                        if p.valid() and p.key() not in seen:
                            seen.add(p.key())
                            yield p
