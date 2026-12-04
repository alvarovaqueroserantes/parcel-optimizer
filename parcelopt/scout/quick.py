"""Quick machine run on a parcel of a snapshot (fewer patterns, one optimisation step): a first real check of the
estimated potential, recorded in the runs table. No branch, no files in the repository."""
import json
import time

from ..search import search_frontage, select
from .snapshot_parcel import parcel_and_options, _range
from .store import now


def quick(store, ref, snapshot=None, workers=18, log=print):
    f, parcel, opts = parcel_and_options(store, ref, snapshot)
    db = store.db
    cur = db.execute('INSERT INTO runs (parcel_id, ref, kind, branch, status, summary, started) VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (f['id'], f['ref'], 'quick', None, 'running', '{}', now()))
    run_id = cur.lastrowid
    db.commit()
    t0 = time.time()
    fronts = parcel.frontages('street', min_m=3.0 if parcel.driveway_access else 8.0)
    if not fronts:
        status, summary = 'no access', dict(message='no street or driveway frontage found: the machine cannot place an access')
    else:
        kw = dict(kavel_type=opts['kavel_type'], **({'bopa_landbouw': True} if opts['bopa_landbouw'] else {}))
        results, n_pat = search_frontage(parcel, fronts[0], kw, _range(opts['n']), opts['homes'], (0.0,), 4, workers, (3.0,),
                                         log=log, road_strip=opts['road_strip'])
        chosen = select(results)
        status = 'done' if chosen else 'no compliant layout'
        summary = dict(options=opts, patterns=n_pat, evaluated=len(results), seconds=round(time.time() - t0),
                       proposals=[dict(n=r['n'], living=round(r['living'], 1), margin=round(r['margin']),
                                       road_strip=r['pattern']['road_strip']) for r in chosen])
        if chosen:
            try:
                from ..report import plan
                store.write_plan(f['id'], plan(parcel, chosen, opts, snapshot=f['snapshot'], kind='quick', run_id=run_id))
            except Exception as e:
                log(f"  plan not drawn: {type(e).__name__}: {e}")
    db.execute('UPDATE runs SET status = ?, summary = ?, finished = ? WHERE id = ?', (status, json.dumps(summary), now(), run_id))
    db.commit()
    for p in summary.get('proposals', []):
        log(f"  {p['n']} homes of {p['living']} m2: margin EUR {p['margin'] / 1e6:.2f} M ({p['road_strip']})")
    log(f"{f['ref']}: quick run {status} in {time.time() - t0:.0f} s (estimate was up to {f.get('homes_best')} homes, "
        f"EUR {(f.get('margin_best') or 0) / 1e6:.2f} M)")
    return status, summary


def quick_field(store, field_id, workers=18, log=print):
    """Compare grid and shared-path geometries on a user-confirmed two-part field."""
    from ..context import Context
    from ..engines import grid as G
    from ..engines import sidepath as S
    from ..engines.spatial import audit
    from .fields import load

    record, field, parcel = load(store, field_id)
    opts = record['options']
    db = store.db
    refs = ' + '.join(p.ref for p in field.parts)
    cur = db.execute('INSERT INTO runs (parcel_id, ref, kind, branch, status, summary, started) '
                     'VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (field.id, refs, 'field_quick', None, 'running', '{}', now()))
    run_id = cur.lastrowid
    db.commit()
    t0 = time.time()
    try:
        frontages = parcel.frontages('street')
        if not frontages:
            status, summary = 'no access', dict(message='no mapped street frontage on the confirmed field')
        else:
            kw = dict(kavel_type=opts['kavel_type'], development_field=field)
            results, n_pat = search_frontage(parcel, frontages[0], kw, _range(opts['n']), opts['homes'],
                                             (0.0,), 4, workers, (3.0,), log=log, road_strip='counted',
                                             red_fractions=(1.0, .7, .5))
            rejected_spatial = 0
            for result in results:
                if not result.get('ok'):
                    continue
                frame = Context.create(parcel, result['frontage']['angle'], **kw).with_scenario(
                    red_fraction=result['red_fraction'])
                key = (tuple(result['key'][0]), tuple(result['key'][1]), *result['key'][2:])
                detailed = G.evaluate(frame, G.Pattern(*key), result['xs'], result['ys'],
                                      farm_edge=result['farming_in_strip'], detail=True)
                failed = ([check['rule'] for check in audit(frame, detailed['geo']) if check['status'] == 'fail']
                          if detailed.get('ok') and 'geo' in detailed else ['geometry_not_reproducible'])
                if failed:
                    result['ok'] = False
                    result['reason'] = 'spatial audit failed: ' + ', '.join(failed)
                    rejected_spatial += 1
            side_results, rejected_side = [], 0
            ctx = Context.create(parcel, frontages[0]['angle'], **kw)
            for candidate in S.patterns(ctx, _range(opts['n']), budget=32):
                result = S.evaluate(ctx, candidate)
                if not result.get('ok'):
                    rejected_side += 1
                    continue
                diagnostic = audit(ctx, result['geo'], water_target=result['water_required'],
                                   visitor_required=result['visitor_required'])
                if any(check['status'] == 'fail' for check in diagnostic):
                    rejected_side += 1
                    continue
                side_results.append(result)
            chosen = select(results)
            for n in sorted({r['n'] for r in side_results}):
                group = [r for r in side_results if r['n'] == n]
                best_margin = max(group, key=lambda r: r['margin'])
                best_area = max(group, key=lambda r: sum(r['living_m2']))
                chosen.append(best_margin)
                if best_area is not best_margin:
                    chosen.append(best_area)
            status = 'screened' if chosen else 'no passing layout in the tested topologies'
            summary = dict(field_id=field.id, evidence=record['evidence'], snapshot=record['snapshot'],
                           options=opts, patterns=n_pat, evaluated=len(results),
                           sidepath_screened=len(side_results) + rejected_side, sidepath_passed=len(side_results),
                           rejected_spatial=rejected_spatial, rejected_sidepath=rejected_side,
                           seconds=round(time.time() - t0),
                           limitations=['Grid water and visitor bays are not located; side-path water and bays are drawn but hydraulics and manoeuvres remain unverified.',
                                        'Shared-path prices assume detached homes and a partial upper floor; grid and path products need like-for-like cost comparison.',
                                        'User-supplied shared-field evidence is not a legal determination.'],
                           proposals=[dict(n=r['n'], living=round(r['living'], 1), margin=round(r['margin']),
                                           topology=r.get('topology', 'grid'), living_total=round(r['living'] * r['n']),
                                           road_strip=r['pattern'].get('road_strip', 'counted')) for r in chosen])
            if chosen:
                from ..report import plan
                drawing = plan(parcel, chosen, opts, snapshot=record['snapshot'], kind='field_quick',
                               run_id=run_id, development_field=field)
                store.write_plan(field.id, drawing)
        with db:
            db.execute('UPDATE runs SET status = ?, summary = ?, finished = ? WHERE id = ?',
                       (status, json.dumps(summary), now(), run_id))
    except Exception as e:
        with db:
            db.execute('UPDATE runs SET status = ?, summary = ?, finished = ? WHERE id = ?',
                       ('failed', json.dumps(dict(error=f'{type(e).__name__}: {e}')), now(), run_id))
        raise
    log(f'{refs}: field quick run {status} in {time.time() - t0:.0f} s')
    return status, summary
