"""`python -m parcelopt scout <command>`: the region layers before the machine. Every command is run by hand."""
import json


def add_parser(sub):
    s = sub.add_parser('scout', help='region pipeline: extract, analyse, rank, decide, launch')
    s.add_argument('--region', default='example_region')
    s.add_argument('--data', help='data store folder (default: ../parcelopt-data or PARCELOPT_DATA)')
    sc = s.add_subparsers(dest='scout_cmd', required=True)
    e = sc.add_parser('extract', help='new dated snapshot of the region (plan, cadastre, AGENCYT, AGENCYQ)')
    e.add_argument('--date', help='snapshot name (default: today)')
    hi = sc.add_parser('history-import', help='import historical AGENCYP parcel polygons separately from scout snapshots')
    hi.add_argument('--snapshot', help='snapshot providing the Example District plan area (default: latest)')
    hi.add_argument('--zip', help='previously downloaded AGENCYP delta/custom initial ZIP (offline import)')
    sc.add_parser('history-status', help='show temporal geometry coverage and archive imports')
    he = sc.add_parser('history-export', help='export observed parcels for a date as unsimplified RD GeoJSON')
    he.add_argument('--date', required=True, help='YYYY-MM-DD (end-of-day state)')
    he.add_argument('--output', help='default: <data>/<region>/historical/exports/parcels_<date>.geojson')
    p = sc.add_parser('publish', help='publish to GitHub (asks for --confirm)')
    p.add_argument('what', choices=['snapshot', 'branches'])
    p.add_argument('--snapshot', help='default: latest')
    p.add_argument('--confirm', action='store_true')
    sc.add_parser('snapshots', help='list the snapshots in the data store')
    an = sc.add_parser('analyse', help='parameters of every parcel of a snapshot')
    an.add_argument('--snapshot', help='default: latest')
    an.add_argument('--workers', type=int)
    rk = sc.add_parser('rank', help='shortlist with explanation')
    rk.add_argument('--snapshot')
    rk.add_argument('--top', type=int, default=30)
    rk.add_argument('--all-sizes', action='store_true', help='include parcels outside the machine size scope')
    rk.add_argument('--min-area', type=float)
    rk.add_argument('--max-area', type=float)
    rk.add_argument('--min-uplift', type=int, help='minimum number of new homes')
    rk.add_argument('--exclude-under-construction', action='store_true')
    rk.add_argument('--require-access', action='store_true', help='hide parcels whose access is not found in the AGENCYQ')
    rk.add_argument('--show-rejected', action='store_true')
    rk.add_argument('--order', help="comma-separated keys, '-' for descending (default: -margin_uplift,-homes_uplift,friction_count)")
    rk.add_argument('--csv', help='also write the shortlist to this CSV file')
    sh = sc.add_parser('show', help='all parameters, decisions and notes of a parcel')
    sh.add_argument('parcel', help='e.g. "Example City C 4399" or C4399')
    sh.add_argument('--snapshot')
    de = sc.add_parser('decide', help='record a decision on a parcel')
    de.add_argument('parcel')
    de.add_argument('decision', choices=['approve', 'reject', 'hold'])
    de.add_argument('--reason', default='')
    de.add_argument('--kavel-type', choices=['standaard', 'landbouw', 'landschap'])
    de.add_argument('--bopa-landbouw', action='store_true')
    de.add_argument('--n', help='number of homes to explore, e.g. 6-10')
    de.add_argument('--homes', choices=['equal', 'mixed'])
    de.add_argument('--road-strip', choices=['counted', 'can-be-excluded'], help='existing carriageway inside')
    de.add_argument('--permits', help='prior permits, easements or deeds that limit the parcel')
    de.add_argument('--snapshot')
    ma = sc.add_parser('manual', help='set manual fields (for sale, WOZ value, owner type)')
    ma.add_argument('parcel')
    ma.add_argument('--for-sale', choices=['yes', 'no'])
    ma.add_argument('--woz', type=float)
    ma.add_argument('--owner', choices=['private', 'municipality', 'state', 'unknown'])
    ma.add_argument('--note')
    ap_ = sc.add_parser('app', help='open the local review app')
    ap_.add_argument('--port', type=int, default=8765)
    ap_.add_argument('--no-browser', action='store_true')
    qk = sc.add_parser('quick', help='quick machine run on a parcel (or the top N of the shortlist)')
    qk.add_argument('parcel', nargs='?')
    qk.add_argument('--field', help='id of a user-confirmed development field (instead of one parcel)')
    qk.add_argument('--top', type=int)
    qk.add_argument('--snapshot')
    qk.add_argument('--workers', type=int, default=18)
    la = sc.add_parser('launch', help='own branch + full machine run on an approved parcel (or all approved)')
    la.add_argument('parcel', nargs='?')
    la.add_argument('--approved', action='store_true', help='every approved parcel without a full run yet')
    la.add_argument('--base', default='main', help='branch the parcel branch starts from')
    la.add_argument('--snapshot')
    la.add_argument('--workers', type=int, default=18)
    la.add_argument('--quick-machine', action='store_true', help='run the machine in --quick mode')
    la.add_argument('--dry-run', action='store_true', help='create the branch and the data, do not run the machine')
    ak = sc.add_parser('ask', help='ask the AI assistant (opencode, default model) about a parcel; the answer is stored as a note')
    ak.add_argument('parcel')
    ak.add_argument('question')
    df = sc.add_parser('diff', help='changes between two snapshots')
    df.add_argument('old')
    df.add_argument('new')
    return s


def run(a):
    if a.scout_cmd == 'extract':
        from .extract import extract
        extract(a.region, a.date, a.data)
    elif a.scout_cmd == 'history-import':
        from .history import import_history
        print(json.dumps(import_history(_store(a), snapshot=a.snapshot, archive=a.zip), indent=1))
    elif a.scout_cmd == 'history-status':
        from .history import History
        print(json.dumps(History(_store(a)).meta(), indent=1))
    elif a.scout_cmd == 'history-export':
        from .history import History
        history = History(_store(a))
        if not history.meta()['ready']:
            raise ValueError('import historical polygons first (`scout history-import`)')
        dest = a.output or history.folder / 'exports' / f'parcels_{a.date}.geojson'
        print(history.export(a.date, dest))
    elif a.scout_cmd == 'publish':
        if a.what == 'snapshot':
            from .publish import publish_snapshot
            publish_snapshot(a.region, a.snapshot, a.data, confirm=a.confirm)
        else:
            from .publish import publish_branches
            publish_branches(_store(a), confirm=a.confirm)
    elif a.scout_cmd == 'analyse':
        from .features import analyse
        analyse(a.region, a.snapshot, a.data, a.workers)
    elif a.scout_cmd == 'rank':
        cmd_rank(a)
    elif a.scout_cmd == 'show':
        cmd_show(a)
    elif a.scout_cmd == 'decide':
        cmd_decide(a)
    elif a.scout_cmd == 'manual':
        cmd_manual(a)
    elif a.scout_cmd == 'diff':
        from .diff import diff
        from .store import Store
        print(json.dumps(diff(Store(a.region, a.data), a.old, a.new), indent=1, ensure_ascii=False))
    elif a.scout_cmd == 'quick':
        cmd_quick(a)
    elif a.scout_cmd == 'launch':
        cmd_launch(a)
    elif a.scout_cmd == 'ask':
        from .ask import ask
        print(ask(_store(a), a.parcel, a.question))
    elif a.scout_cmd == 'app':
        from .app.server import serve
        serve(a.region, a.data, a.port, open_browser=not a.no_browser)
    elif a.scout_cmd == 'snapshots':
        from .store import Store
        st = Store(a.region, a.data)
        for d in st.snapshots():
            m = st.read_json(d, 'manifest.json')
            print(d, json.dumps(m['counts']), f"plan {m['plan'].get('date')}", f"market {m['market_model'].get('date')}")


def _store(a):
    from .store import Store
    return Store(a.region, a.data)


def cmd_rank(a):
    import csv
    from .rank import rank, DEFAULT_ORDER
    filters = dict(in_scope=not a.all_sizes, min_area=a.min_area, max_area=a.max_area, min_uplift=a.min_uplift,
                   exclude_under_construction=a.exclude_under_construction, hide_rejected=not a.show_rejected,
                   require_access=a.require_access)
    order = tuple(a.order.split(',')) if a.order else DEFAULT_ORDER
    ranked, excluded = rank(_store(a), a.snapshot, filters, order)
    for f in ranked[:a.top]:
        mark = {'approve': '[approved] ', 'hold': '[on hold] '}.get(f.get('decision'), '')
        print(f"{f['rank']:>4}. {f['ref']:<16} {mark}{f['explanation']}")
    reasons = {}
    for f in excluded:
        reasons[f['excluded']] = reasons.get(f['excluded'], 0) + 1
    print()
    print(f"{len(ranked)} parcels ranked; excluded: " + ', '.join(f'{v} {k}' for k, v in sorted(reasons.items(), key=lambda x: -x[1])))
    if a.csv:
        cols = ['rank', 'ref', 'project_id', 'area', 'homes_best', 'dwellings', 'homes_uplift', 'living_best', 'margin_best',
                'margin_uplift', 'friction_count', 'kavel_type', 'kavel_certainty', 'decision', 'explanation']
        with open(a.csv, 'w', encoding='utf8', newline='') as fh:
            w = csv.DictWriter(fh, cols, extrasaction='ignore')
            w.writeheader()
            w.writerows(ranked)
        print(f'written {a.csv}')


def cmd_show(a):
    from .rank import find
    from .decide import history, notes
    st = _store(a)
    f = find(st, a.parcel, a.snapshot)
    print(json.dumps({k: v for k, v in f.items() if k != 'explanation'}, indent=1, ensure_ascii=False, default=str))
    print()
    print(f['explanation'])
    for d in history(st, f['id']):
        print(f"decision {d['created']}: {d['decision']} - {d['reason']} {json.dumps(d['answers'])}")
    for n in notes(st, f['id']):
        print(f"note {n['created']} ({n['source']}): {n['text']}")


def cmd_decide(a):
    from .rank import find
    from .decide import decide
    st = _store(a)
    f = find(st, a.parcel, a.snapshot)
    answers = {k: v for k, v in dict(kavel_type=a.kavel_type, bopa_landbouw=a.bopa_landbouw or None, n=a.n, homes=a.homes,
                                     road_strip=a.road_strip, permits=a.permits).items() if v is not None}
    decide(st, f, a.decision, a.reason, answers, a.snapshot)
    print(f"{f['ref']}: {a.decision} recorded" + (f' with {answers}' if answers else ''))


def cmd_manual(a):
    from .rank import find
    from .decide import set_manual, add_note
    st = _store(a)
    f = find(st, a.parcel)
    vals = set_manual(st, f, None if a.for_sale is None else a.for_sale == 'yes', a.woz, a.owner)
    if a.note:
        add_note(st, f, a.note)
    print(f"{f['ref']}: {vals}")


def cmd_quick(a):
    from .quick import quick, quick_field
    from .rank import rank
    st = _store(a)
    if a.field:
        if a.parcel:
            raise ValueError('choose either a parcel or a confirmed field')
        return quick_field(st, a.field, workers=a.workers)
    refs = [a.parcel] if a.parcel else [f['ref'] for f in rank(st, a.snapshot)[0][:a.top or 5]]
    for ref in refs:
        quick(st, ref, a.snapshot, a.workers)


def cmd_launch(a):
    from .launch import launch
    from .rank import load
    st = _store(a)
    if a.approved:
        done = {r['parcel_id'] for r in st.db.execute("SELECT parcel_id FROM runs WHERE kind = 'full'")}
        refs = [f['ref'] for f in load(st, a.snapshot) if f.get('decision') == 'approve' and f['id'] not in done]
    else:
        refs = [a.parcel]
    for ref in refs:
        launch(st, ref, a.snapshot, base=a.base, workers=a.workers, run_machine=not a.dry_run, quick=a.quick_machine)
