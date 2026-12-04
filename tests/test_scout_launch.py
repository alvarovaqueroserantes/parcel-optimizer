"""Scout phase 5: quick machine run from a snapshot and launch of a parcel branch (dry run, temporary clone, no push)."""
import json
import shutil
import subprocess

import pytest

from parcelopt import ROOT
from parcelopt.scout import decide as D
from parcelopt.scout import features as F
from parcelopt.scout import rank as R
from parcelopt.scout.launch import branch_name, launch
from parcelopt.scout.quick import quick
from parcelopt.scout.snapshot_parcel import parcel_and_options
from parcelopt.scout.store import Store
from conftest import FIXTURES

DATE = '2026-10-07'


@pytest.fixture(scope='module')
def store(tmp_path_factory):
    data = tmp_path_factory.mktemp('data')
    st = Store('example_region', data=data)
    shutil.copytree(FIXTURES / 'scout/mini_snapshot', st.snapshot_dir(DATE))
    F._W.clear()
    F.analyse('example_region', DATE, data=data, workers=2, log=lambda *a: None)
    return st


def test_options_follow_the_approval(store):
    f, parcel, opts = parcel_and_options(store, 'C4399', DATE)
    assert parcel.id == 'AMR04-C-4399' and parcel.agencyq and not parcel.driveway_access
    assert opts['kavel_type'] == 'standaard' and opts['road_strip'] == 'both'
    D.decide(store, f, 'approve', 'test', dict(kavel_type='standaard', n='2-3', road_strip='counted', homes='equal'))
    _, _, opts = parcel_and_options(store, 'C4399', DATE)
    assert opts['n'] == '2-3' and opts['road_strip'] == 'counted'


def test_quick_run_records_proposals(store):
    status, summary = quick(store, 'C4399', DATE, workers=2, log=lambda *a: None)
    assert status == 'done' and summary['proposals']
    assert {p['n'] for p in summary['proposals']} <= {2, 3}
    run = store.db.execute("SELECT * FROM runs WHERE kind = 'quick'").fetchone()
    assert run['status'] == 'done' and json.loads(run['summary'])['options']['n'] == '2-3'
    plan = store.read_plan(R.find(store, 'C4399', DATE)['id'])                      # the app's drawing payload
    assert plan and plan['kind'] == 'quick' and plan['proposals'] and plan['site']['parcel']


def test_launch_requires_approval(store):
    with pytest.raises(ValueError):
        launch(store, 'C4396', DATE, run_machine=False)


def test_launch_dry_run_in_a_clone(store, tmp_path):
    repo = tmp_path / 'repo'
    subprocess.run(['git', 'clone', '-q', '--no-hardlinks', str(ROOT), str(repo)], check=True)
    head = subprocess.run(['git', 'rev-parse', '--abbrev-ref', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    subprocess.run(['git', 'branch', '-q', 'c4399-example_district'], cwd=repo, check=True)        # an existing branch is never reused
    f = R.find(store, 'C4399', DATE)
    assert branch_name(repo, f) == 'c4399-example_district-2'
    branch, status, _ = launch(store, 'C4399', DATE, repo=repo, base=f'origin/{head}', run_machine=False, log=lambda *a: None)
    assert (branch, status) == ('c4399-example_district-2', 'prepared')
    wt = repo.parent / 'parcelopt-worktrees' / branch
    data = wt / 'projects' / 'AMR04-C-4399' / 'data'
    assert {p.name for p in data.iterdir()} == {'locatieserver.json', 'parcel.geojson', 'neighbours.geojson', 'agencyq.geojson'}
    from parcelopt.parcel import Parcel
    p = Parcel.from_reference('Example City C 4399', data)                                           # readable by the machine, offline
    assert p.id == 'AMR04-C-4399' and p.frontages('street')[0]['orientation'] == 'SE'
    run = store.db.execute("SELECT * FROM runs WHERE kind = 'full'").fetchone()
    assert run['branch'] == branch and run['status'] == 'prepared'
