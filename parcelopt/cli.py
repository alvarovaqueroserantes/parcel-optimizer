"""Command line of parcelopt.

  python -m parcelopt analyse   --parcel "Example City C 4399"
  python -m parcelopt optimise  --parcel "Example City C 4399" [--kavel-type standaard] [--n 6-10] [--homes equal|mixed]
                                [--frontage auto|all|SE] [--zone D] [--workers 18] [--interpretation strict|both]
                                [--bopa-landbouw] [--costs quote.json] [--quick]
  python -m parcelopt present   --parcel "Example City C 4399"
  python -m parcelopt all       --parcel "Example City C 4399"   (analyse + optimise + present)
  python -m parcelopt market    [--file comparables_YYYY-MM-DD.csv]   (refits the price model)
  python -m parcelopt scout ...  region layers before the machine (see parcelopt/scout)
"""
import argparse
import json
import sys
import time
from pathlib import Path

from .context import Context
from .project import Project, SCENARIOS, geo_to_geojson
from . import search as S


def _range(text):
    a, _, b = text.partition('-')
    return range(int(a), int(b or a) + 1)


def cmd_analyse(a):
    pr = Project(a.parcel, driveway_access=getattr(a, 'driveway_access', False))
    d = pr.site()
    print(f"{d['id']}: {d['geometric_area']:.0f} m2 (cadastral {d['cadastral_area']})")
    for f in d['street_frontages']:
        print(f"  frontage {f['orientation']:>2} on {f.get('street') or 'unnamed street'}: {f['contact_m']:.0f} m of contact, rotation {f['angle']}")
    for f in d['water_frontages']:
        print(f"  water {f['orientation']:>2}: {f['contact_m']:.0f} m")
    print(f"  inside: carriageway {d['road_inside_m2']:.0f} m2, water {d['water_inside_m2']:.0f} m2, "
          f"buildings {d['buildings_inside_m2']:.0f} m2")
    for w in d['warnings']:
        print('  WARNING:', w)
    return d


def _kwargs(a):
    kw = dict(kavel_type=a.kavel_type, zone=a.zone)
    if a.bopa_landbouw:
        kw['bopa_landbouw'] = True
    if a.costs:
        kw['costs'] = json.loads(Path(a.costs).read_text(encoding='utf8'))
    return kw


def cmd_optimise(a):
    pr = Project(a.parcel, driveway_access=a.driveway_access)
    site = pr.site()
    frontages = site['street_frontages']
    if not frontages:
        sys.exit('The parcel does not touch any carriageway: there is no access to optimise (see site.json).')
    if a.frontage == 'auto':
        frontages = frontages[:1]
    elif a.frontage != 'all':
        frontages = [f for f in frontages if f['orientation'] == a.frontage] or sys.exit(f'frontage {a.frontage} not found')
    kw = _kwargs(a)
    t0 = time.time()
    interpretations = (0.0,) if a.interpretation == 'strict' else (0.0, 1.0)
    steps, per_n = ((3.0,), 4) if a.quick else ((2.0, 1.0), 8)
    results, patterns = [], 0
    for f in frontages:
        res, n_pat = S.search_frontage(pr.parcel, f, kw, _range(a.n), a.homes, interpretations, per_n, a.workers, steps,
                                       road_strip=a.road_strip)
        results += res
        patterns += n_pat
    pr.write('results/search.json', results)
    chosen = S.select(results)
    proposals = []
    for i, r in enumerate(chosen, 1):
        val = S.revalue(pr.parcel, r, kw, SCENARIOS)
        base = val['standard']
        frame = Context.create(pr.parcel, r['frontage']['angle'], **kw).frame
        pr.write(f'results/proposal_{i}.geojson', geo_to_geojson(frame, base['geo']))
        proposals.append(dict(id=f'p{i}', key=r['key'], xs=r['xs'], ys=r['ys'], frontage=r['frontage'],
                              farming_in_strip=r['farming_in_strip'], red_fraction=r.get('red_fraction', 1.0),
                              best_without_condition=r.get('best_without_condition', False),
                              **{k: {kk: vv for kk, vv in v.items() if kk != 'geo'} for k, v in val.items()}))
    pr.write('results/proposals.json', proposals)
    parameters = {k: v for k, v in vars(a).items() if k != 'cmd'}
    pr.manifest(command='optimise', parameters=parameters, frontages=[f['orientation'] for f in frontages],
                patterns=patterns, evaluated=len(results), proposals=len(proposals), seconds=round(time.time() - t0))
    print(f'{len(proposals)} proposals in {time.time() - t0:.0f} s:')
    for p in proposals:
        s, e = p['standard'], p['series']
        cond = 'carriageway excluded' if p['key'][4] == 'excluded' else 'no condition on the carriageway'
        print(f"  {p['id']}: {s['n']} home{'s' if s['n'] != 1 else ''} of {s['living']:.0f} m2, frontage {p['frontage']['orientation']}, {cond}: "
              f"margin EUR {s['margin'] / 1e6:.2f} M (series {e['margin'] / 1e6:.2f})")
    return proposals


def cmd_present(a):
    import json as _json
    from .report import generate
    pr = Project(a.parcel)
    manifest = pr.folder / 'manifest.json'
    if getattr(a, 'driveway_access', False) or (manifest.exists() and _json.loads(manifest.read_text(encoding='utf8'))
                                               .get('parameters', {}).get('driveway_access')):
        pr = Project(a.parcel, driveway_access=True)
    f = generate(pr)
    print(f)
    return f


def cmd_market(a):
    from .region import Region
    from . import market
    reg = Region.load(a.region)
    m = market.update(reg, Path(a.file) if a.file else None)
    print(json.dumps(m, indent=1, ensure_ascii=False))


def main(argv=None):
    ap = argparse.ArgumentParser(prog='parcelopt', description='Parcel optimisation for Example District (Example City)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('analyse', 'optimise', 'present', 'all'):
        s = sub.add_parser(name)
        s.add_argument('--parcel', required=True, help='cadastral reference, e.g. "Example City C 4399"')
        if name in ('optimise', 'all'):
            s.add_argument('--kavel-type', default='standaard', choices=['standaard', 'landbouw', 'landschap'])
            s.add_argument('--zone', default='D', choices=['C', 'D'], help='parking zone of the Example City parking norms')
            s.add_argument('--n', default='6-10', help='number of homes, e.g. 6-10')
            s.add_argument('--homes', default='equal', choices=['equal', 'mixed'], help='identical homes or also two home types')
            s.add_argument('--frontage', default='auto', help="'auto' (main frontage), 'all' or an orientation (SE, N...)")
            s.add_argument('--interpretation', default='strict', choices=['strict', 'both'],
                           help="'both' also tries farming in the public edge strip")
            s.add_argument('--bopa-landbouw', action='store_true', help='farming kavel with 2/3 housing (BOPA 2026)')
            s.add_argument('--costs', help='JSON with cost lines that replace the assumptions')
            s.add_argument('--workers', type=int, default=18)
            s.add_argument('--quick', action='store_true', help='fewer patterns and a single optimisation step')
            s.add_argument('--road-strip', default='both', choices=['both', 'counted'],
                           help="'counted' if the existing carriageway inside cannot be handed over")
        s.add_argument('--driveway-access', action='store_true', help='accept a AGENCYQ access driveway (inrit) as the access')
    s = sub.add_parser('market')
    s.add_argument('--region', default='example_region')
    s.add_argument('--file')
    from .scout import cli as scout_cli
    scout_cli.add_parser(sub)
    a = ap.parse_args(argv)
    if a.cmd == 'analyse':
        cmd_analyse(a)
    elif a.cmd == 'optimise':
        cmd_optimise(a)
    elif a.cmd == 'present':
        cmd_present(a)
    elif a.cmd == 'all':
        cmd_analyse(a)
        cmd_optimise(a)
        cmd_present(a)
    elif a.cmd == 'market':
        cmd_market(a)
    elif a.cmd == 'scout':
        scout_cli.run(a)
