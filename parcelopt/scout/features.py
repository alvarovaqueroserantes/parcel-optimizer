"""Parameters per parcel of a snapshot, by family.

  identity   reference, ids, areas, date the parcel was created in the cadastre
  fit        machine fit: development zone, size scope, shape, access (street, driveway or unknown), frontages, corner,
             water, carriageway inside
  rules      plan zones touched, kavel types allowed (from region.json), roodkavel allowed, warnings
  potential  theoretical ceiling per number of homes (engines.ceiling) and an upper-bound margin estimate
  current    AGENCYT: units and dwellings, buildings, footprint and its share of the allowed red, years, status
  time       parcel age, newest building, construction in progress, versions the parcel was scored with
  friction   demolition, irregular shape, no street access, out of the machine's size scope, kavel type to confirm

The potential is an upper bound: rules budgets plus the internal lanes that back homes need, without a geometric
search. The machine usually reaches 80-90 % of it.
"""
import datetime as dt
import math
import os
from concurrent.futures import ProcessPoolExecutor

from shapely import STRtree
from shapely.geometry import shape

from ..context import Context
from ..engines import ceiling as CE
from ..engines import economics as E
from ..parcel import Parcel
from ..region import Region
from . import region_config
from .store import Store

MIN_LIVING_M2 = 50.0          # smallest home considered sellable
MAX_HOMES = 20
HOME_FRONTAGE_M = 10.0      # street frontage a detached home needs (plot width)
COLUMN_M = 12.0             # width of a column of plots in the machine's grid
TWO_ROWS_DEPTH_M = 50.0     # depth needed for homes in front and behind
DRIVEWAY_MIN_M = 3.0        # an access driveway (inrit) is narrow: 3 m of contact is enough

_W = {}                       # per-process cache of the snapshot


def _load(store_root, region, date):
    if _W.get('key') == (str(store_root), date):
        return _W
    from pathlib import Path
    st = Store(region, data=Path(store_root).parent)
    rd = lambda n: st.read_json(date, n)['features']
    cfg = region_config(region)
    zones = {}
    dev = None
    area = None
    for f in rd('plan.geojson'):
        name, kind = f['properties']['name'], f['properties']['kind']
        g = shape(f['geometry'])
        if kind == cfg['plan']['area_object']:
            area = g
        elif name == cfg['plan']['development_zone']:
            dev = g if dev is None else dev.union(g)
        elif name in cfg['zones']:
            zones[name] = g if name not in zones else zones[name].union(g)
    agencyq = rd('agencyq.geojson')
    agencyq_geoms = [shape(f['geometry']) for f in agencyq]
    buildings = rd('agencyt_buildings.geojson')
    b_geoms = [shape(f['geometry']) for f in buildings]
    units = rd('agencyt_dwellings.geojson')
    u_geoms = [shape(f['geometry']) for f in units]
    reg = Region.load(region)
    _W.clear()
    _W.update(key=(str(store_root), date), cfg=cfg, zones=zones, dev=dev, area=area, date=date, region=reg,
              agencyq=agencyq, agencyq_tree=STRtree(agencyq_geoms), agencyq_geoms=agencyq_geoms,
              buildings=buildings, b_tree=STRtree(b_geoms), b_geoms=b_geoms,
              units=units, u_tree=STRtree(u_geoms), u_geoms=u_geoms)
    return _W


def _rules(W, poly):
    cfg = W['cfg']
    touched, allowed, red_allowed, warnings, articles = {}, None, True, [], []
    for name, z in W['zones'].items():
        share = poly.intersection(z).area / poly.area
        if share < cfg['zone_overlap_min']:
            continue
        rule = cfg['zones'][name]
        touched[name] = round(share, 3)
        articles.append(f"{name}: art. {rule['article']}")
        if 'kavel_types' in rule:
            allowed = set(rule['kavel_types']) if allowed is None else allowed & set(rule['kavel_types'])
        if rule.get('red_allowed') is False:
            red_allowed = False
        if rule.get('warning'):
            warnings.append(rule['warning'])
    allowed = sorted(allowed) if allowed is not None else ['standaard', 'landbouw', 'landschap']
    if len(allowed) == 1:
        kavel, certainty = allowed[0], 'set by zone'
    elif 'standaard' in allowed:
        kavel, certainty = 'standaard', 'assumed, to confirm'
    else:
        kavel, certainty = allowed[0], 'assumed, to confirm'
    return dict(zones=touched, kavel_types_allowed=allowed, kavel_type=kavel, kavel_certainty=certainty,
                red_allowed=red_allowed, warnings=warnings, rule_articles=articles)


def _estimate(ctx, n, c, A, nature):
    """Upper-bound margin for n equal homes from the ceiling (no lanes, plots split evenly)."""
    asm = ctx.asm
    dw = ctx.profile.driveway
    paving = n * dw['width_m'] * dw['length_m']
    plot = (c['roodkavel'] / n + dw['width_m'] * dw['length_m']) if nature else 0.85 * A / n
    gross = n * E.price(ctx, c['living'], plot, 'detached')
    net = E.net_of_vat(ctx, gross)
    impervious = n * (c['gfa'] / 2 + c['annex']) + paving
    pond = E.pond_area(ctx, impervious)
    cost = sum(E.budget(asm, n, n * c['gfa'], n * c['gfa'] / 2, n * c['annex'], 0.0, paving,
                        max(0.0, A - c['roodkavel'] - paving - pond), pond, net).values())
    return net - cost


def _lanes_m2(ctx, n, street_m, depth, lane_w):
    """Internal lanes needed when not every home fits along the street: one lane per 4 back homes (R31: <= 40 m)."""
    front = max(1, int(street_m / HOME_FRONTAGE_M))
    back = max(0, n - front)
    return math.ceil(back / 4) * lane_w * min(ctx.profile.fire_access_m, 0.6 * depth) if back else 0.0


def _best_ceiling(ctx, n, lanes_m2):
    strips = ('counted', 'excluded') if ctx.frame.road.area >= 1.0 else ('counted',)
    return max((CE.ceiling(ctx, n, m, s, lanes_m2) for m in ('red', 'infra', 'shared') for s in strips), key=lambda c: c['living'])


def _potential(W, parcel, frontage, kavel_type, street_m):
    ctx = Context.create(parcel, frontage['angle'], region=W['region'], kavel_type=kavel_type)
    f = ctx.frame
    A = f.parcel.area
    depth = f.ymax - f.ymin
    lane_w = ctx.asm['design']['private_lane_width_m']
    nature = ctx.profile.nature_min > 0
    # what the machine can lay out: columns of ~12 m along the street, two rows only if the parcel is deep enough
    width = f.xmax - f.xmin
    cap = 2 * max(1, int(width / COLUMN_M)) if depth >= TWO_ROWS_DEPTH_M else max(1, int(width / HOME_FRONTAGE_M))
    rows, best = [], None
    for n in range(1, min(MAX_HOMES, cap) + 1):
        c = _best_ceiling(ctx, n, _lanes_m2(ctx, n, street_m, depth, lane_w))
        if c['living'] < MIN_LIVING_M2 or c['roodkavel'] <= 0:
            break
        m = _estimate(ctx, n, c, A, nature)
        rows.append((n, c['living'], m))
        if best is None or m > best[2]:
            best = (n, c['living'], m)
    if not rows:
        return dict(homes_max=0, homes_best=0, living_best=None, margin_best=None)
    return dict(homes_max=rows[-1][0], homes_best=best[0], living_best=round(best[1], 1), margin_best=round(best[2]),
                living_at_max=round(rows[-1][1], 1))


def _long_side_angle(rect):
    """Frame rotation that puts the long side of the bounding rectangle at the bottom."""
    c = list(rect.exterior.coords)
    (x0, y0), (x1, y1) = max(zip(c, c[1:]), key=lambda e: math.dist(*e))
    return round(-math.degrees(math.atan2(y1 - y0, x1 - x0)) * 2) / 2


def _current(W, poly, allowed_red):
    b_idx = [i for i in W['b_tree'].query(poly) if W['b_geoms'][i].representative_point().within(poly)]
    u_idx = [i for i in W['u_tree'].query(poly) if W['u_geoms'][i].within(poly)]
    bs = [W['buildings'][i]['properties'] for i in b_idx]
    us = [W['units'][i]['properties'] for i in u_idx]
    footprint = sum(W['b_geoms'][i].intersection(poly).area for i in b_idx)
    homes = [u for u in us if 'woonfunctie' in (u.get('gebruiksdoel') or '')]
    years = [b['bouwjaar'] for b in bs if b.get('bouwjaar')]
    status = sorted({b.get('status') for b in bs if b.get('status')})
    building_now = any(s in ('Bouw gestart', 'Bouwvergunning verleend') for s in status) or \
        any(u.get('status') == 'Verblijfsobject gevormd' for u in us)
    return dict(units=len(us), dwellings=len(homes), buildings=len(bs), footprint_m2=round(footprint, 1),
                footprint_share_of_red=round(footprint / allowed_red, 3) if allowed_red > 0 else None,
                living_existing_m2=round(sum(u.get('oppervlakte') or 0 for u in homes), 1),
                year_min=min(years) if years else None, year_max=max(years) if years else None,
                building_status=status, under_construction=building_now, empty=not bs,
                addresses=sorted({f"{u.get('openbare_ruimte')} {u.get('huisnummer')}{u.get('huisletter') or ''}" for u in homes})[:6])


def parcel_features(f):
    """All parameters of one parcel feature of the snapshot (W must be loaded)."""
    W = _W
    cfg, p = W['cfg'], f['properties']
    poly = shape(f['geometry'])
    A = poly.area
    lo, hi = cfg['machine_scope_m2']
    in_dev = W['dev'] is not None and poly.representative_point().within(W['dev'])
    rect = poly.minimum_rotated_rectangle
    edges = [math.dist(a, b) for a, b in zip(rect.exterior.coords[:-1], rect.exterior.coords[1:])] or [0.0]
    sides = (max(edges), min(edges))
    near = [W['agencyq'][i] for i in W['agencyq_tree'].query(poly.buffer(60))]
    parcel = Parcel(id=p['project_id'], polygon=poly, agencyq=near, cadastral_area=p.get('cadastral_area'))
    streets = parcel.frontages('street')
    access = 'street' if streets else 'none'
    if not streets:                                  # Example District kavels are often reached by an access driveway (AGENCYQ inrit)
        parcel.driveway_access = True
        streets = parcel.frontages('street', min_m=DRIVEWAY_MIN_M)
        access = 'driveway' if streets else 'unknown'
    waters = parcel.frontages('water', min_m=5)
    road_inside = parcel.carriageway().intersection(poly).area
    water_inside = parcel.layer('waterdeel').intersection(poly).area
    rules = _rules(W, poly)
    prof = W['region'].profile(rules['kavel_type'])
    current = _current(W, poly, prof.red_max * A)
    potential = dict(homes_max=None, homes_best=None, living_best=None, margin_best=None, living_at_max=None)
    if in_dev and rules['red_allowed'] and A >= 600:
        # without a detected access the long side of the parcel is put at the bottom and every home needs a lane
        frontage = streets[0] if streets else dict(angle=_long_side_angle(rect))
        try:
            potential = _potential(W, parcel, frontage, rules['kavel_type'], sum(s['contact_m'] for s in streets))
        except Exception as e:                       # a degenerate geometry must not stop the whole snapshot
            potential['error'] = str(e)[:120]
    snap = dt.date.fromisoformat(W['date'])
    valid_from = (p.get('valid_from') or '')[:10]
    age = round((snap - dt.date.fromisoformat(valid_from)).days / 365.25, 1) if valid_from else None
    uplift = (potential['homes_best'] - current['dwellings']) if potential.get('homes_best') is not None else None
    friction = dict(demolition_m2=current['footprint_m2'], irregular=A / rect.area < 0.8 if rect.area else True,
                    access_unknown=access == 'unknown', driveway_access=access == 'driveway', below_scope=A < lo, above_scope=A > hi,
                    kavel_to_confirm=rules['kavel_certainty'] != 'set by zone', warnings=rules['warnings'])
    return dict(
        id=p['id'], project_id=p['project_id'], ref=p['ref'], snapshot=W['date'],
        area=round(A, 1), cadastral_area=p.get('cadastral_area'), valid_from=valid_from,
        in_development=in_dev, in_scope=in_dev and lo <= A <= hi, compactness=round(A / rect.area, 3) if rect.area else 0,
        length_m=round(sides[0], 1), width_m=round(sides[1], 1),
        access=access, street_frontages=len(streets), street_contact_m=round(sum(s['contact_m'] for s in streets), 1),
        street_orientation=streets[0]['orientation'] if streets else None, street_angle=streets[0]['angle'] if streets else None,
        corner=len(streets) > 1, water_contact_m=round(sum(w['contact_m'] for w in waters), 1),
        road_inside_m2=round(road_inside, 1), water_inside_m2=round(water_inside, 1),
        **rules, **{k: v for k, v in potential.items()}, homes_uplift=uplift,
        **current, parcel_age_years=age, newest_building_age=(snap.year - current['year_max']) if current['year_max'] else None,
        **{f'friction_{k}': v for k, v in friction.items() if k != 'warnings'})


def _init(store_root, region, date):
    _load(store_root, region, date)


def _chunk(feats):
    return [parcel_features(f) for f in feats]


def analyse(region='example_region', date=None, data=None, workers=None, log=print):
    """Compute the parameters of every parcel of a snapshot; write features.csv and the parcels table."""
    import csv
    import json
    import time
    t0 = time.time()
    st = Store(region, data)
    date = date or st.latest()
    feats = st.read_json(date, 'parcels.geojson')['features']
    workers = workers or min(18, os.cpu_count() or 4)
    chunks = [feats[i::workers * 4] for i in range(workers * 4)]
    with ProcessPoolExecutor(workers, initializer=_init, initargs=(str(st.root), region, date)) as ex:
        rows = [r for part in ex.map(_chunk, chunks) for r in part]
    rows.sort(key=lambda r: r['ref'])
    manifest = st.read_json(date, 'manifest.json')
    scored_with = dict(profile=manifest.get('profile_version'), market=manifest.get('market_model', {}).get('date'),
                       plan=manifest.get('plan', {}).get('date'))
    st.db.execute('DELETE FROM parcels WHERE snapshot = ?', (date,))
    st.db.executemany('INSERT INTO parcels VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        (date, r['id'], r['ref'], r['area'], int(r['in_development']), int(r['in_scope']), r['kavel_type'], r.get('homes_max'),
         r.get('margin_best'), r.get('homes_uplift'), r['dwellings'], None, json.dumps(dict(r, scored_with=scored_with), default=str))
        for r in rows])
    st.db.commit()
    cols = list(rows[0].keys())
    with open(st.snapshot_dir(date) / 'features.csv', 'w', encoding='utf8', newline='') as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})
    log(f'{len(rows)} parcels analysed in {time.time() - t0:.0f} s ({sum(r["in_scope"] for r in rows)} in the machine scope)')
    return rows
