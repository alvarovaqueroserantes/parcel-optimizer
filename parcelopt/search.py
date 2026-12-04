"""Full layout search for a parcel: screening, parallel optimisation and selection of proposals.

For each candidate street frontage a context (frame with that frontage at the bottom) is built in every worker process.
Screening evaluates all patterns with initial cuts; the best of each number of homes are optimised; then the proposals
are chosen (the best for each number of homes and, if the best ones depend on excluding the existing carriageway, also
the best without that condition) and valued in the cost scenarios with the same cuts.
"""
import time
from concurrent.futures import ProcessPoolExecutor

from .context import Context
from .engines import grid as G

_CTX = None


def _init(parcel, angle, kwargs):
    global _CTX
    _CTX = Context.create(parcel, angle, **kwargs)


def _screen(args):
    key, fractions = args
    p = G.Pattern(*key)
    r = max((G.evaluate(_CTX.with_scenario(red_fraction=fraction), p, xs, ys)
             for fraction in fractions for xs, ys in G.starts(_CTX, p)), key=G.score)
    return key, G.score(r), r.get('reason', '')


def _deficit(ctx, r):
    """m2 of red that would have to be freed to meet the farming (or nature) and green-and-water minimums."""
    if r.get('ok') or 'roodkavel' not in r or 'reason' in r and r['reason']:
        return 0.0
    failing = {c['rule'] for c in r.get('checks', []) if not c['ok']}
    if not failing or not failing <= {'R01', 'R02'}:
        return 0.0
    pf, A = ctx.profile, r['A']
    rest_min = pf.nature_min if r.get('rest_type') == 'nature' else pf.farming_min
    return max((rest_min or 0) * A - r['farming'], pf.green_water_min * A - r['green'] - r['water'], 0.0)


def _optimise(args):
    """Optimise a pattern; if it only fails on the land-use shares, retry it with less red."""
    key, farm_edge, steps, fractions = args
    p, best = G.Pattern(*key), None
    for start in fractions:
        ctx, red_fraction = _CTX.with_scenario(red_fraction=start), start
        r = G.optimise(ctx, p, 1.0, farm_edge, steps)
        for _ in range(3):
            deficit = _deficit(ctx, r)
            if not deficit:
                break
            red_fraction *= max(0.5, 1 - (deficit + 5.0) / r['roodkavel'])
            ctx = _CTX.with_scenario(red_fraction=red_fraction)
            r = G.optimise(ctx, p, 1.0, farm_edge, steps)
        r['red_fraction'] = round(red_fraction, 4)
        if best is None or G.score(r) > G.score(best):
            best = r
    return key, farm_edge, {k: v for k, v in best.items() if k != 'geo'}


def search_frontage(parcel, frontage, kwargs, ns, homes='equal', interpretations=(0.0,), per_n=8, workers=18,
                     steps=(2.0, 1.0), log=print, road_strip='both', red_fractions=(1.0,)):
    """Screening and optimisation for one frontage. Returns (optimised results, number of patterns screened)."""
    t0 = time.time()
    red_fractions = tuple(dict.fromkeys(red_fractions))
    if not red_fractions or any(not 0 < fraction <= 1 for fraction in red_fractions):
        raise ValueError('red_fractions must be within (0, 1]')
    ctx = Context.create(parcel, frontage['angle'], **kwargs)
    keys = [p.key() for p in G.patterns_for(ctx, ns, homes, road_strip=road_strip)]
    log(f"frontage {frontage['orientation']} (rotation {frontage['angle']}): {len(keys)} patterns")
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(parcel, frontage['angle'], kwargs)) as pool:
        screened = list(pool.map(_screen, ((key, red_fractions) for key in keys), chunksize=16))
        screened.sort(key=lambda x: -x[1])
        # the best of each number of homes and, in addition, the best that do not depend on the existing carriageway
        chosen, unconditional = {}, {}
        for key, _score, _ in screened:
            n = sum(key[0])
            if len(chosen.setdefault(n, [])) < per_n:
                chosen[n].append(key)
            elif key[4] == 'counted' and unconditional.get(n, 0) < 2:
                chosen[n].append(key)
            if key[4] == 'counted' and key in chosen[n]:
                unconditional[n] = unconditional.get(n, 0) + 1
        jobs = [(c, fe, steps, red_fractions) for cs in chosen.values() for c in cs for fe in interpretations]
        log(f'  screening in {time.time() - t0:.0f} s; {len(jobs)} optimisations')
        results = list(pool.map(_optimise, jobs))
    out = []
    for key, fe, r in results:
        r['frontage'] = dict(orientation=frontage['orientation'], angle=frontage['angle'], contact_m=frontage['contact_m'])
        if ctx.development_field is not None:
            r['development_field'] = dict(id=ctx.development_field.id, status=ctx.development_field.status,
                                          evidence=ctx.development_field.evidence,
                                          residential_source=ctx.development_field.residential_source,
                                          parts=[p.ref for p in ctx.development_field.parts])
        r['farming_in_strip'] = fe
        r['key'] = [list(key[0]), list(key[1]), *key[2:]]
        out.append(r)
    log(f'  frontage {frontage["orientation"]} done in {time.time() - t0:.0f} s')
    return out, len(keys)


def select(results, max_proposals=6):
    """The best compliant layout for each number of homes, and the best without a condition on the existing carriageway."""
    ok = [r for r in results if r.get('ok')]
    ok.sort(key=lambda r: -r['margin'])
    by_n, unconditional = {}, {}
    for r in ok:
        by_n.setdefault(r['n'], r)
        if r['pattern']['road_strip'] == 'counted':
            unconditional.setdefault(r['n'], r)
    chosen = sorted(by_n.values(), key=lambda r: -r['margin'])[:max_proposals]
    # if every chosen layout needs the carriageway excluded, the best one that does not is added
    if chosen and all(r['pattern']['road_strip'] == 'excluded' for r in chosen) and unconditional:
        alternative = max(unconditional.values(), key=lambda r: r['margin'])
        alternative = dict(alternative, best_without_condition=True)
        chosen = chosen[:max_proposals - 1] + [alternative]
    return chosen


def revalue(parcel, proposal, kwargs, scenarios):
    """Evaluate a proposal (same cuts) in several cost scenarios and return the result + geometry."""
    key = (tuple(proposal['key'][0]), tuple(proposal['key'][1]), *proposal['key'][2:])
    out = {}
    for name, changes in scenarios.items():
        ctx = Context.create(parcel, proposal['frontage']['angle'],
                             **{**kwargs, **changes, 'red_fraction': proposal.get('red_fraction', 1.0)})
        r = G.evaluate(ctx, G.Pattern(*key), proposal['xs'], proposal['ys'], 1.0, proposal.get('farming_in_strip', 0.0),
                       detail=(name == next(iter(scenarios))))
        out[name] = r
    return out
