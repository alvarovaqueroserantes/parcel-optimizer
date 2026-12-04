"""Launch the full machine on an approved parcel: its own branch from main, in a git worktree, with the snapshot data.

  branch     <section><number>-example_district (a numbered suffix if it already exists, nothing is overwritten)
  worktree   ../parcelopt-worktrees/<branch>
  data       projects/<id>/data written from the snapshot (same sources and date as the analysis)
  run        python -m parcelopt optimise + present with the reviewer's answers
  commit     local commit of projects/<id>; pushing is a separate, confirmed step (publish branches)
"""
import json
import subprocess
import sys
import time

from .. import ROOT
from .snapshot_parcel import parcel_and_options, snapshot_files
from .store import now


def _git(repo, *args, check=True):
    return subprocess.run(['git', *args], cwd=repo, capture_output=True, text=True, check=check)


def branch_name(repo, f):
    section, number = f['ref'].split()[-2:]
    base = f'{section.lower()}{number}-example_district'
    existing = set(_git(repo, 'branch', '-a', '--format=%(refname:short)').stdout.split())
    existing |= {b.split('/', 1)[1] for b in existing if b.startswith('origin/')}
    name, k = base, 2
    while name in existing:
        name, k = f'{base}-{k}', k + 1
    return name


def launch(store, ref, snapshot=None, repo=ROOT, base='main', workers=18, run_machine=True, quick=False, log=print):
    f, parcel, opts = parcel_and_options(store, ref, snapshot)
    if f.get('decision') != 'approve':
        raise ValueError(f"{f['ref']} is not approved: record an approval (with its answers) before launching")
    if f.get('access') == 'unknown':
        raise ValueError(f"{f['ref']}: no access found in the AGENCYQ, the machine cannot place the homes' access")
    repo = repo.resolve() if hasattr(repo, 'resolve') else repo
    branch = branch_name(repo, f)
    wt = repo.parent / 'parcelopt-worktrees' / branch
    _git(repo, 'worktree', 'add', '-q', '-b', branch, str(wt), base)
    db = store.db
    cur = db.execute('INSERT INTO runs (parcel_id, ref, kind, branch, status, summary, started, log) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                     (f['id'], f['ref'], 'full', branch, 'running', json.dumps(dict(options=opts)), now(), str(wt)))
    run_id = cur.lastrowid
    db.commit()
    t0 = time.time()
    proj = wt / 'projects' / f['project_id']
    snapshot_files(store, f, proj / 'data')
    log(f"{f['ref']}: branch {branch} in {wt}")
    status, summary = 'prepared', dict(options=opts)
    if run_machine:
        argv = [sys.executable, '-m', 'parcelopt', 'optimise', '--parcel', f['ref'], '--kavel-type', opts['kavel_type'],
                '--n', opts['n'], '--homes', opts['homes'], '--road-strip', opts['road_strip'], '--workers', str(workers)]
        argv += ['--bopa-landbouw'] if opts['bopa_landbouw'] else []
        argv += ['--driveway-access'] if opts['driveway_access'] else []
        argv += ['--quick'] if quick else []
        with open(proj / 'optimise.log', 'w', encoding='utf8') as fh:
            code = subprocess.run(argv, cwd=wt, stdout=fh, stderr=subprocess.STDOUT).returncode
            if code == 0:
                code = subprocess.run([sys.executable, '-m', 'parcelopt', 'present', '--parcel', f['ref']], cwd=wt,
                                      stdout=fh, stderr=subprocess.STDOUT).returncode
        if code == 0:
            props = json.loads((proj / 'results' / 'proposals.json').read_text(encoding='utf8'))
            summary['proposals'] = [dict(n=p['standard']['n'], living=round(p['standard']['living'], 1),
                                         margin=round(p['standard']['margin']), road_strip=p['key'][4]) for p in props]
            try:                                    # drawing payload for the review app, from the same proposals
                from ..report import plan
                store.write_plan(f['id'], plan(parcel, [dict(p) for p in props], opts, snapshot=f['snapshot'],
                                               kind='full', run_id=run_id))
            except Exception as e:
                log(f"  plan not drawn: {type(e).__name__}: {e}")
            notes = [f'Reviewer answers: {json.dumps({k: v for k, v in opts.items() if v})}'] if opts.get('permits') else []
            (proj / 'decisions.md').write_text('\n'.join([f"# {f['ref']}", '', f"Approved in the scout review (snapshot {f['snapshot']}).",
                                                          f"Reason: {f.get('decision_reason') or '-'}", '',
                                                          f"Machine options: {json.dumps(opts)}", *notes, '']), encoding='utf8')
            _git(wt, 'add', f'projects/{f["project_id"]}')
            _git(wt, 'commit', '-q', '-m', f"{f['ref']}: study launched from the scout review\n\n"
                 f"Snapshot {f['snapshot']}; options {json.dumps(opts)}.\n\nCo-Authored-By: Claude Opus 5.5 <user-b64709@example.com>")
            status = 'committed'
        else:
            status = f'failed ({code}), see {proj / "optimise.log"}'
    summary['seconds'] = round(time.time() - t0)
    db.execute('UPDATE runs SET status = ?, summary = ?, finished = ? WHERE id = ?', (status, json.dumps(summary), now(), run_id))
    db.commit()
    for p in summary.get('proposals', []):
        log(f"  {p['n']} homes of {p['living']} m2: margin EUR {p['margin'] / 1e6:.2f} M ({p['road_strip']})")
    log(f"{f['ref']}: {status} on branch {branch} ({summary['seconds']} s)")
    return branch, status, summary
