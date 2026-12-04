"""Publish to GitHub: the latest region snapshot as a release (replacing the previous one).

Nothing is sent without `confirm=True`: the active gh account and the target repository are shown first.
"""
import shutil
import subprocess

from .. import ROOT
from .store import Store


def _gh(*args, check=True):
    return subprocess.run(['gh', *args], cwd=ROOT, capture_output=True, text=True, check=check)


def github_target():
    """(active gh account, repository 'owner/name') as gh sees them from the repository folder."""
    user = _gh('api', 'user', '-q', '.login', check=False).stdout.strip() or None
    repo = _gh('repo', 'view', '--json', 'nameWithOwner', '-q', '.nameWithOwner', check=False).stdout.strip() or None
    return user, repo


def release_tag(region):
    return f'scout-{region}-latest'


def publish_snapshot(region='example_region', date=None, data=None, confirm=False, log=print):
    store = Store(region, data)
    date = date or store.latest()
    folder = store.snapshot_dir(date)
    user, repo = github_target()
    tag = release_tag(region)
    log(f'snapshot {date} of {region} -> release {tag} in {repo} as {user}')
    if not confirm:
        log('nothing sent: repeat with --confirm to publish')
        return None
    out = store.root / 'releases'
    out.mkdir(exist_ok=True)
    archive = shutil.make_archive(str(out / f'{region}_{date}'), 'zip', folder)
    if _gh('release', 'view', tag, check=False).returncode == 0:
        _gh('release', 'delete', tag, '--yes', '--cleanup-tag')
    _gh('release', 'create', tag, archive, '--title', f'Region snapshot {region} {date}',
        '--notes', f'Latest scout snapshot of {region} taken on {date}: plan zones, cadastral parcels, AGENCYT and AGENCYQ '
                   f'(see manifest.json inside). Replaced by the next published snapshot.')
    log(f'published {archive}')
    return archive


def publish_branches(store, confirm=False, log=print):
    """Push the parcel branches created by `launch` that are committed and not pushed yet."""
    from .launch import _git
    rows = store.db.execute("SELECT id, ref, branch FROM runs WHERE kind = 'full' AND status = 'committed'").fetchall()
    user, repo = github_target()
    log(f"{len(rows)} branch(es) to push to {repo} as {user}: " + ', '.join(r['branch'] for r in rows))
    if not confirm or not rows:
        log('nothing sent' + (': repeat with --confirm to push' if rows else ''))
        return []
    pushed = []
    for r in rows:
        _git(ROOT, 'push', '-q', '-u', 'origin', r['branch'])
        store.db.execute("UPDATE runs SET status = 'pushed' WHERE id = ?", (r['id'],))
        store.db.commit()
        pushed.append(r['branch'])
        log(f"pushed {r['branch']}")
    return pushed
