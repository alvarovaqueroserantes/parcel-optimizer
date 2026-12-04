"""Upper bound of saleable area per home (N equal homes), independent of the geometry.

Uses only the rule budgets: roodkavel and infra (R01, R03), FAR (R16), annex by tiers and minimum garden (R20), parking
(R24, R25). The gap between this ceiling and the engine's result measures what a better geometric search could still gain.
"""
import math


def ceiling(ctx, n, mode, road_strip, lanes_m2=0.0):
    """mode: 'red' (driveway inside the roodkavel), 'infra' or 'shared' (grouped parking)."""
    profile, asm, f = ctx.profile, ctx.asm, ctx.frame
    road = f.road.area
    A = f.parcel.area - (road if road_strip == 'excluded' else 0.0)
    infra = (road if road_strip == 'counted' else 0.0) + lanes_m2
    dw = profile.driveway
    driveway_area = dw['width_m'] * dw['length_m']
    z = profile.parking['zones'][ctx.parking_zone]
    if mode == 'shared':
        infra += math.ceil((z['residents'][0][1] + z['visitors']) * n - 1e-9) * 25.0 * 0.85   # ~21 m2 per space with aisle
    else:
        infra += math.ceil(z['visitors'] * n - 1e-9) * asm['design']['visitor_bay_m2'] + (driveway_area * n if mode == 'infra' else 0.0)
    R = min(profile.red_max * A, profile.red_infra_max * A - infra)
    gfa = profile.far * R / n
    fp = gfa / 2
    E = R / n - fp - asm['design']['core_min_width_m'] * profile.annex['rear_yard_line_m'] - (driveway_area if mode == 'red' else 0.0)
    garden = asm['home']['min_garden_after_annex_m2']['value']
    X = max(0.0, min(profile.annex_allowance(E), E - garden))
    lg = asm['home']['living_per_gfa']['value']['2']
    la = asm['home']['living_per_gfa_annex']['value']
    return dict(n=n, mode=mode, road_strip=road_strip, A=A, roodkavel=R, gfa=gfa, E=E, annex=X, living=lg * gfa + la * X)


def table(ctx, ns=range(6, 11)):
    strips = ('counted', 'excluded') if ctx.frame.road.area >= 1.0 else ('counted',)
    return [max((ceiling(ctx, n, m, s) for m in ('red', 'infra', 'shared') for s in strips), key=lambda c: c['living']) for n in ns]
