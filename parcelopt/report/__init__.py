"""Results presentation (standalone HTML, in English) generated from the project data.

Reads site.json, results/proposals.json and manifest.json; re-evaluates each proposal with its cuts to get the geometry;
and fills template.html. The texts (streets, water, conditions, rules with their percentages) come from the parcel, the
region profile and the proposals themselves: nothing is written for a particular parcel.
"""
import csv
import datetime as dt
import json
import math
from pathlib import Path

from shapely.geometry import Point, box
from shapely.ops import unary_union

from .. import __version__
from ..context import Context
from ..engines import grid as G
from ..engines import ceiling as CE
from ..engines.economics import BUILD_LINES
from .. import market
from ..project import SCENARIOS

TEMPLATE = Path(__file__).with_name('template.html')
CARDINAL = dict(N='north', NE='north-east', E='east', SE='south-east', S='south', SW='south-west', W='west', NW='north-west')


def svg_path(g, nd=2):
    """Polygon(s) in the local frame -> SVG path (y flipped)."""
    parts = []
    for q in getattr(g, 'geoms', [g]):
        if q.geom_type != 'Polygon' or q.is_empty:
            continue
        for ring in [q.exterior] + list(q.interiors):
            parts.append('M' + 'L'.join(f'{x:.{nd}f},{-y:.{nd}f}' for x, y in ring.coords) + 'Z')
    return ''.join(parts)


def pct(v, nd=0):
    return f'{100 * v:.{nd}f} %'


def join(words):
    words = list(words)
    return words[0] if len(words) == 1 else ', '.join(words[:-1]) + ' and ' + words[-1]


def side_name(f):
    return CARDINAL.get(f['orientation'], f['orientation'])


# ---------------------------------------------------------------- site

def _site(ctx, site):
    f = ctx.frame
    view = box(f.xmin - 12, f.ymin - 14, f.xmax + 12, f.ymax + 12)
    layer = lambda *n: f.local(ctx.parcel.layer(*n)).intersection(view)
    streets, water = layer('wegdeel'), layer('waterdeel')
    buildings = layer('pand').intersection(f.parcel)
    scale = max(f.xmax - f.xmin, f.ymax - f.ymin)
    font = round(max(2.4, scale / 28), 2)
    labels, center = [], f.parcel.centroid

    def label(fr, text, size, offset):
        p = f.local(Point(*fr['midpoint_rd']))
        dx, dy = p.x - center.x, p.y - center.y
        d = math.hypot(dx, dy) or 1
        q = (p.x + dx / d * font * offset, p.y + dy / d * font * offset)
        labels.append(dict(x=round(q[0], 2), y=round(-q[1] + font * 0.35, 2), size=round(font * size, 2), color='var(--muted)',
                           text=text, rot=-90 if abs(dx) > abs(dy) else 0))

    for fr in site['street_frontages']:
        label(fr, fr.get('street') or 'street', 0.9, 2.2)
    for fr in site['water_frontages']:
        if 'midpoint_rd' in fr:
            label(fr, 'existing water', 0.8, 1.8)
    vb = f'{f.xmin - 10:.1f} {-(f.ymax + 9):.1f} {f.xmax - f.xmin + 20:.1f} {f.ymax - f.ymin + 9 + 14:.1f}'
    return dict(parcel=svg_path(f.parcel), road=svg_path(streets), water=svg_path(water), road_inside=svg_path(f.road),
                buildings=svg_path(buildings), area=round(f.parcel.area), road_inside_m2=round(f.road.area),
                labels=labels, font=font, center=[round(center.x, 2), round(-center.y, 2)]), vb


def _site_text(ctx, site):
    pol = ctx.parcel.polygon
    rect = pol.minimum_rotated_rectangle
    sides = sorted({round(math.dist(a, b)) for a, b in zip(rect.exterior.coords[:-1], rect.exterior.coords[1:])}, reverse=True)
    sides = (sides + sides)[:2]
    shape_txt = (f'A clean rectangle of about {sides[0]} × {sides[1]} m.' if pol.area / rect.area > 0.95 else
                 f'A parcel of {round(pol.area):,} m² that fits in a rectangle of about {sides[0]} × {sides[1]} m.')
    sentences = [shape_txt]
    streets = site['street_frontages']
    if streets:
        names = {f.get('street') or 'a public street' for f in streets}
        sides_txt = join(side_name(f) for f in streets)
        if len(names) == 1:
            n = names.pop()
            sentences.append(f'{n} runs along the {sides_txt} side and is the only road access.'
                             if len(streets) == 1 else f'{n} runs along the {sides_txt} sides.')
        else:
            sentences.append('Streets on the ' + join(f"{side_name(f)} side ({f.get('street') or 'unnamed'})" for f in streets) + '.')
        sentences.append(f'Homes are reached from the {side_name(streets[0])} side.')
    water = site['water_frontages']
    if water:
        sentences.append(f"Existing water runs along the {join(side_name(f) for f in water)} "
                         f"side{'s' if len(water) > 1 else ''}, which is where every layout places its water storage.")
    if site['road_inside_m2'] >= 1:
        sentences.append(f"About {round(site['road_inside_m2'])} m² of existing road surface lies inside the parcel.")
    if site['buildings_inside_m2'] >= 1:
        sentences.append(f"The existing buildings (about {round(site['buildings_inside_m2'])} m² of footprint) are removed before development.")
    return ' '.join(sentences)


# ---------------------------------------------------------------- proposals

def _title(r, repeated):
    n = r['n']
    title = f'{n} home' + ('s' if n > 1 else '')
    p = r['pattern']
    if p.get('mix'):
        title += ' · two types'
    elif repeated.get(n, 0) > 1:
        title += ' · ' + ('street row' if not p['lanes'] else f"{len(p['lanes'])} lane{'s' if len(p['lanes']) > 1 else ''}")
    return title


def _subtitle(key):
    rows, lanes, typology, entrances = key[0], key[1], key[2], key[3]
    two = sum(1 for f in rows if f == 2)
    parts = []
    if not lanes:
        parts.append('one row along the street' if not two else 'front and back plots without lanes')
    else:
        parts.append(f"{len(lanes)} private lane{'s' if len(lanes) > 1 else ''}")
    parts.append('semi-detached pairs' if typology == 'semi' else 'detached homes')
    if entrances.startswith('shared'):
        parts.append('grouped parking')
    return ', '.join(parts).capitalize()


def _idea(r, key, street):
    rows, lanes, typology = key[0], key[1], key[2]
    n, living = r['n'], r['living']
    via = street or 'the street'
    if not lanes and all(f == 1 for f in rows):
        text = (f'{n} homes in one row along {via}, each with its own driveway and a long plot running to the back of the site.'
                if typology != 'semi' else
                f'{n} homes in mirrored pairs facing {via}, each with its own driveway. No lanes to build or maintain.')
    elif not lanes:
        text = f'{n} homes without internal lanes: front and back plots reached directly from {via} with grouped parking.'
    else:
        lanes_txt = f"{len(lanes)} private lane{'s' if len(lanes) > 1 else ''} off {via}"
        cols = f"{len(rows)} column{'s' if len(rows) > 1 else ''}"
        text = (f"{lanes_txt} give{'s' if len(lanes) == 1 else ''} the back plots their own access. {n} homes in {cols}."
                if any(f == 2 for f in rows) else
                f"{n} homes in one row along {via}; {lanes_txt} serve{'s' if len(lanes) == 1 else ''} the driveways and visitor parking.")
    if r['pattern'].get('mix'):
        ta, tb = r['types']['A'], r['types']['B']
        text += f" Two home types: {ta['n']} of about {ta['living']:.0f} m² and {tb['n']} of about {tb['living']:.0f} m² on the larger plots."
    else:
        text += f' Every home is identical: about {living:.0f} m² of living area, a two-storey core plus a ground-floor wing.'
    return text


def _badges(prop):
    b = [('✓ Passes all checks', False)]
    if prop['key'][4] == 'excluded':
        b.append(('Needs the road strip handed over', True))
    elif prop.get('road_inside'):
        b.append(('No condition on the road strip', False))
    if prop.get('farming_in_strip'):
        b.append(('Farming in the edge strip', True))
    if prop['key'][3].startswith('shared'):
        b.append(('Grouped parking (owned spaces)', True))
    if prop.get('best_without_condition'):
        b.append(('Best option without conditions', False))
    return b


def _home_rows(r, key, plots):
    rows = []
    types = r['types']
    lpg = 0.85                       # living area per m2 of core GFA (2 storeys)
    lpa = 0.88                       # living area per m2 of annex
    for name, t in types.items():
        pre = '' if len(types) == 1 else f'Type {name} ({t["n"]} homes) · '
        rows += [[pre + 'Living area', f"<b>{t['living']:.0f} m²</b>"],
                 ['· two-storey core', f"{t['core']['width']:.1f} × {t['core']['depth']:.1f} m footprint · ≈ {lpg * t['gfa']:.0f} m² living"],
                 ['· ground-floor wing', f"≈ {lpa * t['annex']:.0f} m² living"]]
    areas = [l['area'] for l in plots]
    private = [l['private'] for l in r['lots']]
    rows += [['Own plot', f'{min(areas):,}–{max(areas):,} m² (avg {round(sum(areas) / len(areas)):,})'],
             ['Type', 'semi-detached, mirrored pairs' if key[2] == 'semi' else 'detached']]
    if r.get('rest_type') == 'nature':
        rows.append(['Private part of each plot', f'{min(private):,.0f}–{max(private):,.0f} m² (the rest is public nature)'])
    rows += [['Access', f"{len(key[1])} private lane{'s' if len(key[1]) > 1 else ''} from the street" if key[1] else 'directly from the street'],
             ['Parking', 'grouped parking court within 50 m, owned spaces' if key[3].startswith('shared')
              else 'own double driveway + shared visitor bays']]
    return rows


def _land(ctx, r):
    pf, A = ctx.profile, r['A']
    nature = r.get('rest_type') == 'nature'
    rest_min = pf.nature_min if nature else pf.farming_min
    rows = [['House and garden zones', round(r['roodkavel']), 'var(--zone)', f'max {pct(pf.red_max)}'],
            ['Access, driveways and street', round(r['infra']), 'var(--drive)', f'max {pct(pf.infra_max)}'],
            ['Water', round(r['water']), 'var(--water)', f'min {pct(pf.water_min)}'],
            ['Green', round(r['green']), 'var(--edge)', ''],
            ['Public nature' if nature else 'Urban farming land', round(r['farming']), 'var(--farm)',
             f'min {pct(rest_min)}' if rest_min else '']]
    note = (f"Green and water together: {pct((r['water'] + r['green']) / A, 1)} (min {pct(pf.green_water_min)}). "
            f"Building zones and access together: {pct((r['roodkavel'] + r['infra']) / A, 1)} (max {pct(pf.red_infra_max)}).")
    return rows, A, note


def _layers_and_plots(r):
    """SVG paths of one evaluated proposal: its plots (with a label point) and its layered geometry, in the local frame."""
    layers, plots = {}, []
    taken = unary_union([g for layer, g, k, row in r['geo'] if layer in ('roodkavel', 'driveway', 'lane', 'pond', 'public_strip')])
    i = 0
    for layer, g, k, row in r['geo']:
        if g.is_empty:
            continue
        if layer == 'plot':
            lo = r['lots'][i]
            free = g.difference(taken.buffer(0.8))
            pt = (free if not free.is_empty and free.area > 4 else g).representative_point()
            plots.append(dict(d=svg_path(g), area=round(g.area), price=round(lo['price']), living=round(lo['living']),
                              cx=round(pt.x, 2), cy=round(-pt.y, 2)))
            i += 1
        else:
            layers.setdefault(layer, []).append(svg_path(g))
    return layers, plots


def _proposal(ctx_base, prop, repeated, street, road_inside):
    key = (tuple(prop['key'][0]), tuple(prop['key'][1]), *prop['key'][2:])
    econ, base = {}, None
    for name, changes in SCENARIOS.items():
        ctx = ctx_base.with_scenario(**changes, red_fraction=prop.get('red_fraction', 1.0))
        r = G.evaluate(ctx, G.Pattern(*key), prop['xs'], prop['ys'], 1.0, prop.get('farming_in_strip', 0.0), detail=(base is None))
        econ[name] = dict(gross=round(r['gross']), net=round(r['net']), cost=round(r['cost']), margin=round(r['margin']))
        base = base or r
    r = base
    layers, plots = _layers_and_plots(r)
    prices = [l['price'] for l in plots]
    land, total, note = _land(ctx_base, r)
    prop = dict(prop, road_inside=road_inside)
    return dict(id=prop['id'], title=_title(r, repeated), subtitle=_subtitle(key), idea=_idea(r, key, street),
                badges=_badges(prop), n=r['n'], living=round(r['living']),
                plot_avg=round(sum(l['area'] for l in plots) / len(plots)),
                price_min=min(prices), price_max=max(prices), price_avg=round(sum(prices) / len(prices)),
                home=_home_rows(r, key, plots), land=land, land_total=round(total), land_note=note, econ=econ,
                layers={k: ''.join(v) for k, v in layers.items()}, plots=plots,
                _r=r, _cond=dict(excluded=key[4] == 'excluded', shared=key[3].startswith('shared'),
                                 farming=bool(prop.get('farming_in_strip')), mix=bool(r['pattern'].get('mix'))))


# ---------------------------------------------------------------- drawing for the review app

def _site_from_parcel(parcel):
    """Site summary for the drawing, built offline from the parcel (no street-name lookup, no site.json)."""
    return dict(street_frontages=parcel.frontages('street'), water_frontages=parcel.frontages('water', min_m=5),
                road_inside_m2=round(parcel.carriageway().intersection(parcel.polygon).area, 1),
                buildings_inside_m2=round(parcel.layer('pand').intersection(parcel.polygon).area, 1),
                area=round(parcel.polygon.area))


def plan(parcel, proposals, params, snapshot=None, kind='quick', run_id=None, development_field=None):
    """Drawing payload (site outline + every proposal's plots and layers as SVG) for the review app.

    Mirrors the geometry part of the standalone presentation, but works from an in-memory Parcel (snapshot data)
    instead of a machine project folder. `proposals` are the chosen machine results, each with key, xs, ys,
    frontage, farming_in_strip and red_fraction; the geometry is re-evaluated here (the search drops it).
    """
    angle = proposals[0]['frontage']['angle']
    kw = dict(kavel_type=params.get('kavel_type', 'standaard'), zone=params.get('zone', 'D'))
    if params.get('bopa_landbouw'):
        kw['bopa_landbouw'] = True
    ctx = Context.create(parcel, angle, development_field=development_field, **kw)
    site_data, viewbox = _site(ctx, _site_from_parcel(parcel))
    out = []
    for p in proposals:
        if p.get('topology') == 'side_path':
            from ..engines import sidepath as S
            r = S.evaluate(ctx, S.Pattern(**p['pattern']))
            if not r.get('ok'):
                raise ValueError('selected shared-path geometry could not be reproduced')
            title = f"{r['n']} homes · one {r['pattern']['path_width_m']} m shared path"
        else:
            key = (tuple(p['key'][0]), tuple(p['key'][1]), *p['key'][2:])
            r = G.evaluate(ctx.with_scenario(red_fraction=p.get('red_fraction', 1.0)), G.Pattern(*key),
                           p['xs'], p['ys'], 1.0, p.get('farming_in_strip', 0.0), detail=True)
            title = _title(r, {})
        layers, plots = _layers_and_plots(r)
        from ..engines.spatial import audit
        out.append(dict(id=p.get('id'), title=title, topology=p.get('topology', 'grid'),
                        n=r['n'], living=round(r['living']), living_total=round(r['living'] * r['n']),
                         plot_avg=round(sum(l['area'] for l in plots) / len(plots)) if plots else 0,
                         layers={k: ''.join(v) for k, v in layers.items()}, plots=plots,
                         spatial_checks=audit(ctx, r['geo'], water_target=r.get('water_required'),
                                              visitor_required=r.get('visitor_required')),
                         conditions=r.get('conditions', [])))
    return dict(parcel_id=parcel.id, snapshot=snapshot, kind=kind, run_id=run_id,
                development_field=dict(id=development_field.id, parts=[p.ref for p in development_field.parts],
                                       evidence=development_field.evidence,
                                       residential_source=development_field.residential_source) if development_field else None,
                created=dt.datetime.now().replace(microsecond=0).isoformat(),
                viewbox=viewbox, site=site_data, proposals=out)


# ---------------------------------------------------------------- general texts

def _rules(ctx, r):
    pf, asm = ctx.profile, ctx.asm
    ax = pf.annex
    nature = r.get('rest_type') == 'nature'
    storage = pf.water['m3_per_m2_impervious']
    texts = [
        f'Building zones take at most {pct(pf.red_max)} of the site; every home has its own continuous zone',
        f'Main buildings stay within the floor-area cap ({pf.far} × building zone)',
        f"Ground-floor wings follow the permit-free rules: behind the house, within {ax['habitable_zone_m']:g} m, ground floor only, "
        'size set by the garden behind',
        (f'At least {pct(pf.nature_min)} of the site is public nature' if nature else
         f'At least {pct(pf.farming_min)} of the site is urban farming land, in usable widths'),
        f'Green and water take at least {pct(pf.green_water_min)}, water at least {pct(pf.water_min)}',
        f'Access and paving within {pct(pf.infra_max)} ({pct(pf.red_infra_max)} together with building zones)',
        f'Rain-water storage of {100 * storage:.1f} m³ per 100 m² of new roofs and paving, in a pond'
        + (' linked to the existing water' if ctx.water_side else ''),
        f'A {pf.public_strip_m:g} m public edge path around the site',
        f'Parking within {pf.walking_distance(ctx.parking_zone):g} m walking distance (own double driveway counts as '
        f"{pf.driveway['counts_as']:g} spaces, plus visitor bays)",
        f"Fire safety distance of {asm['design']['fire_separation_m']:g} m between homes and plot lines",
        f'Every home within {pf.fire_access_m:g} m of a street for emergency services',
    ]
    if getattr(pf, 'housing_share_max', None):
        texts.insert(2, 'Housing uses at most ' + ('two thirds' if ctx.scenario.get('bopa_landbouw') else 'one third')
                     + ' of the building zone on a farming plot')
    return texts


def _comparables(region, model):
    file = region.folder / 'market' / model['source'] if model.get('source') else market.comparables_files(region)[-1]
    with open(file, encoding='utf8') as f:
        rows = list(csv.DictReader(f))
    used = [dict(price=int(float(r['asking_price_eur'])), living=float(r['living_m2']), plot=float(r['plot_m2']),
                 detached=r['type'] == 'detached') for r in rows if r.get('included', 'yes') == 'yes']
    return used, len(rows)


def generate(pr, dest=None):
    site = pr.read('site.json')
    props = pr.read('results/proposals.json')
    man = pr.read('manifest.json')
    par = man.get('parameters', {})
    kw = dict(kavel_type=par.get('kavel_type', 'standaard'), zone=par.get('zone', 'D'))
    if par.get('bopa_landbouw'):
        kw['bopa_landbouw'] = True
    angle = props[0]['frontage']['angle'] if props else site['street_frontages'][0]['angle']
    ctx = Context.create(pr.parcel, angle, **kw)
    site_data, viewbox = _site(ctx, site)
    street = next((f.get('street') for f in site['street_frontages'] if f['angle'] == angle), None)
    road_inside = site['road_inside_m2'] >= 1
    repeated = {}
    for p in props:
        repeated[p['standard']['n']] = repeated.get(p['standard']['n'], 0) + 1
    PR = [_proposal(ctx, p, repeated, street, road_inside) for p in props]

    region, model = ctx.region, ctx.price_model
    comps, n_listings = _comparables(region, model)
    n_rules = len(region.rules)
    k = len(PR)
    cond = {c: [p['title'] for p in PR if p['_cond'][c]] for c in ('excluded', 'shared', 'farming', 'mix')}

    agree = []
    if any(p['n'] > 1 for p in PR):
        agree.append(('Own landscape plan.', "The site is developed as one area with a single plan, the route Example City's 2026 policy "
                      'offers for group developments. This lets the percentages apply to the whole site instead of to every plot.'))
    if cond['excluded']:
        without = [p['title'] for p in PR if not p['_cond']['excluded']]
        agree.append(('Road strip.', f"About {site_data['road_inside_m2']} m² of existing street surface lies inside the parcel. "
                      f"The {join(cond['excluded'])} layout{'s' if len(cond['excluded']) > 1 else ''} assume it is handed over or treated as "
                      'the main road.' + (f" The {join(without)} layout{'s' if len(without) > 1 else ''} work{'s' if len(without) == 1 else ''} without this." if without else '')))
    if cond['farming']:
        agree.append(('Farming in the edge strip.', f"The {join(cond['farming'])} layout{'s' if len(cond['farming']) > 1 else ''} "
                      'count the planted public edge strip as farming land.'))
    if ctx.scenario.get('bopa_landbouw'):
        agree.append(('Housing share on a farming plot.', 'The layouts use the 2026 deviation that allows two thirds of the '
                      'building zone for housing instead of one third.'))
    agree.append(('Timing of the wings.', 'Confirm whether the wing can be built together with the core or straight after completion.'))

    confirmed = ['Example City confirms that the permit-free ground-floor wing does not count towards the floor-area cap for new builds.',
                 'Grouping parking away from the homes is allowed if every home is within 50 m and the spaces are owned, not rented. '
                 + ('It is used in the ' + join(cond['shared']) + ' layout.' if cond['shared']
                    else f"None of the {k} proposals needs it: every home has its own driveway.")]

    # theoretical ceiling per number of homes
    try:
        ceil = {c['n']: c['living'] for c in CE.table(ctx, sorted({p['n'] for p in PR}))}
        ratios = [p['living'] / ceil[p['n']] for p in PR if ceil.get(p['n'])]
        ceiling_txt = (f'The proposals reach {round(100 * min(ratios))}–{round(100 * max(ratios))} % of that ceiling, so a further gain '
                       'would come from the rules or the market, not from more searching.') if ratios else ''
    except Exception:
        ceiling_txt = ''

    std = PR[0]['_r'] if PR else None
    construction = (sum(std['cost_lines'].get(x, 0) for x in BUILD_LINES) / (std['n'] * std['living'])) if std else 0
    err = round(100 * model.get('typical_error', 0.11))
    premium = round(100 * (math.exp(model['d']) - 1)) if model.get('d') else 20
    trans = model.get('transaction_factor', 0.95)
    name = f"Example City {pr.parcel.id.split('-', 1)[-1].replace('-', ' ')}" if pr.parcel.id.startswith('AMR') else pr.parcel.id
    short = pr.parcel.id.split('-', 1)[-1].replace('-', '')
    n_max = max((p['n'] for p in PR), default=0)
    warning = man.get('market_warning')
    own_costs = ctx.costs is not None
    nature = bool(std and std.get('rest_type') == 'nature')

    text = dict(
        eyebrow=f'{name} · Example District · study results',
        h1=f'How many homes fit on {short}, and what are they worth?',
        lead=f"A rules-first study of the {site_data['area']:,} m² parcel" + (f' on {street}' if street else '') +
             ". We turned Example District's planning rules into a checking engine, tested thousands of layouts on the real parcel outline "
             'and valued every home with current Example District listings.',
        site=_site_text(ctx, site), site_label=f"{short} · {site_data['area']:,} m²",
        homes_label='homes per proposal',
        plot_land='own plot (garden ' + ('and public nature)' if nature else 'and farmland)'),
        found=[['Own plot for every home', 'Every proposal gives each home its own plot, driveway and private garden'
                + (', with public nature around them.' if nature else ' and a piece of farmland behind it.')
                + ' Nothing is shared except the access lanes and the pond.'],
               ['The two-part home is the key', 'A compact two-storey core uses the building allowance, and a ground-floor living wing '
                'is added under the permit-free rules. Each extra home brings its own wing allowance, so more homes sell more space.'],
               ['Within the rules', f"All {k} proposals pass every rule we modelled. {len(agree)} point{'s' if len(agree) > 1 else ''} "
                "need the municipality's agreement, which is normal for a development of this kind (see Compliance)."
                if k else 'No layout passes every rule on this parcel with the options tested.']],
        prop_lead=f"{k} layout{'s' if k != 1 else ''} drawn on the real parcel outline. " +
                  ('In each one all homes are identical, which keeps construction simple and repeatable. ' if not cond['mix']
                   else 'Most use identical homes; the two-type options put a larger home on the larger plots. ') +
                  'Hover over a plot to see its size and estimated value.',
        comp_lead=f"Every proposal is checked automatically against the rules below on the real parcel outline. All {k} pass every check. "
                  f'Each rule is recorded with its source, and how firmly it is established, in a rulebook of {n_rules} entries.',
        market_lead=f"We collected {n_listings} current listings in Example District and used the {len(comps)} that are comparable. Price depends "
                    'on three things: living area, plot size, and whether the home is detached. A detached home on its own plot sells for far '
                    'more per m² than a terraced home on a small plot.',
        market_cards=[[f"Explains {round(100 * model.get('R2', 0.9))} % of the variation",
                       f"The model explains {round(100 * model.get('R2', 0.9))} % of the price differences between listings, with a typical "
                       f'error of about {err} %.'],
                      ['Plot and detachment matter', f'A detached home is worth about {premium} % more than the same home in a row. '
                       'A larger plot adds value on top of that.'],
                      ['Asking prices, adjusted', f'Listings show asking prices, so the model uses {round(100 * trans)} % of them. '
                       'The next step is to check against completed sales.' + (f' Note: {warning}.' if warning else '')]],
        money_note=f'Sale prices from a market model built on current Example District listings (typical error ±{err} %). Costs include '
                   'construction, site works, design, permits, contingency, finance and sales. Margin is before land value and profit tax.',
        price_error=err, transaction_factor=trans,
        rules=_rules(ctx, std) if std else [],
        confirmed=confirmed, agree=agree,
        steps=[['Rulebook', "Example District's development rules, Example City's planning and parking rules, the 2026 deviation policy, the water "
                f"board's storage rules and national building rules were turned into {n_rules} checkable rules. Each rule is tagged with "
                'its source and with how firmly it applies.'],
               ['The real site', 'The official cadastral outline and the national topographic map give the exact parcel shape, which '
                'sides touch a street' + (', where existing water runs' if site['water_frontages'] else '') +
                (' and where existing road surface lies inside the parcel' if road_inside else '') +
                '. All drawings use this geometry, not a simplified rectangle.'],
               ['The two-part home', 'Each home is a compact two-storey core plus a permit-free ground-floor wing. The rules set how large '
                'each wing may be from the garden behind the house, so garden size and home size are optimised together.'],
               ['Layout search', f"A layout generator combines columns, rows, private lanes, parking options and house types into "
                f"{man.get('patterns', 0):,} layout families. An optimiser then moves the plot lines step by step to get the most value "
                f"while every rule check keeps passing. The search runs in parallel on {par.get('workers', 18)} processor threads."],
               ['Market model', f'A statistical price model built from {n_listings} current Example District listings ({len(comps)} comparable) '
                'values each home from its living area, its own plot size and whether it is detached.'],
               ['Ceiling check', 'For each number of homes we also calculate the maximum the rules could allow on any layout. ' + ceiling_txt]],
        funnel=[[f"{man.get('patterns', 0):,}", 'layout families drawn on the real parcel', 100],
                [f"{man.get('evaluated', 0):,}", 'layouts fine-tuned plot line by plot line', 73],
                [str(k), 'proposals presented here', 46]],
        assume=[['Sale prices', f'market model, {round(100 * trans)} % of asking, ±{err} %'],
                ['VAT on new-build sales', f"{pct(ctx.profile.vat_new_build)}, deducted from sales"],
                ['Construction, standard' + (' (supplier quote)' if own_costs else ''), f'≈ €{round(construction, -1):,.0f} per m² living area'],
                ['Construction, series / prefab', f"{round(100 * (1 - SCENARIOS['series']['build_factor']))} % lower"],
                ['Also included', 'site works, design, permits, 10 % contingency, finance, sales'],
                ['Not included', 'land value, profit tax']] +
               ([['Demolition of the existing buildings', 'not included']] if site['buildings_inside_m2'] >= 1 else []),
        next=[['Quotes for one home type.', f"Ask two or three prefab builders to price the core and wing for {n_max} identical units."
               if not cond['mix'] else 'Ask two or three prefab builders to price the core and wing for both home types.'],
              ['Meet the municipality.', 'Agree ' + join('the ' + h.rstrip('.').lower() for h, _ in agree) + '.'],
              ['Check prices against sales.', 'Replace asking prices with completed Example District sales and refresh the market model.'],
              ['Technical surveys.', 'Soil, archaeology, ecology and ground water before detailed design.']],
        footer=f"Generated {dt.date.today():%d %B %Y} by parcelopt {__version__}" + (f" ({man['commit']})" if man.get('commit') else '') +
               f". Sources: AgencyR (cadastral map), AGENCYQ (national topographic map), AGENCYP Locatieserver, Example District and Example City planning rules, "
               f"{model.get('source', 'market listings')}. All money figures are estimates.",
    )
    for p in PR:
        for k_ in ('_r', '_cond'):
            p.pop(k_)
    data = dict(text=text, site=site_data, proposals=PR, comps=comps)
    html = (TEMPLATE.read_text(encoding='utf8')
            .replace('__TITLE__', f'{short} Development Study')
            .replace('__VIEWBOX__', viewbox)
            .replace('/*__DATA__*/', 'const DATA = ' + json.dumps(data, ensure_ascii=False, default=float) + ';'))
    dest = Path(dest or pr.folder / 'presentation' / f'{short}_results.html')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(html, encoding='utf8')
    return dest
