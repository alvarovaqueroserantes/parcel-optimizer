"""Local data store of the scout layer (outside git).

  <data>/<region>/snapshots/<YYYY-MM-DD>/   one dated snapshot of the region (plan, cadastre, AGENCYT, AGENCYQ, features)
  <data>/<region>/pipeline.sqlite           working state: parameters per parcel, decisions, runs, jobs, notes

<data> defaults to a folder `parcelopt-data` next to the repository; override it with PARCELOPT_DATA or `data=`.
"""
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

from .. import ROOT

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    date TEXT PRIMARY KEY, created TEXT, manifest TEXT);
CREATE TABLE IF NOT EXISTS parcels (
    snapshot TEXT, id TEXT, ref TEXT, area REAL, in_development INTEGER, in_scope INTEGER, kavel_type TEXT,
    homes_max INTEGER, margin_max REAL, homes_uplift INTEGER, dwellings INTEGER, excluded TEXT, features TEXT,
    PRIMARY KEY (snapshot, id));
CREATE INDEX IF NOT EXISTS parcels_ref ON parcels (ref);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, parcel_id TEXT, ref TEXT, decision TEXT, reason TEXT, answers TEXT,
    snapshot TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS manual (
    parcel_id TEXT PRIMARY KEY, ref TEXT, for_sale INTEGER, woz_eur REAL, owner_type TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, parcel_id TEXT, ref TEXT, kind TEXT, branch TEXT, status TEXT, summary TEXT,
    started TEXT, finished TEXT, log TEXT);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, args TEXT, status TEXT, log_path TEXT, started TEXT, finished TEXT);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, parcel_id TEXT, ref TEXT, source TEXT, text TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS development_fields (
    id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, parts TEXT NOT NULL, residential_parts TEXT NOT NULL,
    evidence TEXT NOT NULL, residential_source TEXT NOT NULL, options TEXT NOT NULL, created TEXT NOT NULL);
"""


def now():
    return dt.datetime.now().replace(microsecond=0).isoformat()


class Store:
    def __init__(self, region='example_region', data=None):
        base = Path(data or os.environ.get('PARCELOPT_DATA') or ROOT.parent / 'parcelopt-data')
        self.region = region
        self.root = base / region
        self.root.mkdir(parents=True, exist_ok=True)
        self._db = None

    # --- snapshots -------------------------------------------------------------------------------------------------

    def snapshot_dir(self, date, create=False):
        d = self.root / 'snapshots' / str(date)
        if create:
            d.mkdir(parents=True, exist_ok=True)
        return d

    def snapshots(self):
        folder = self.root / 'snapshots'
        return sorted(p.name for p in folder.iterdir() if (p / 'manifest.json').exists()) if folder.exists() else []

    def latest(self):
        s = self.snapshots()
        if not s:
            raise LookupError(f'no snapshot in {self.root}: run `python -m parcelopt scout extract` first')
        return s[-1]

    def read_json(self, date, name):
        return json.loads((self.snapshot_dir(date) / name).read_text(encoding='utf8'))

    def write_json(self, date, name, data):
        f = self.snapshot_dir(date, create=True) / name
        f.write_text(json.dumps(data, ensure_ascii=False, default=float), encoding='utf8')
        return f

    # --- plans (drawing payload of the machine's chosen proposals, for the review app) ------------------------------

    def plans_dir(self, create=False):
        d = self.root / 'plans'
        if create:
            d.mkdir(parents=True, exist_ok=True)
        return d

    def write_plan(self, parcel_id, data):
        f = self.plans_dir(True) / f'{parcel_id}.json'
        f.write_text(json.dumps(data, ensure_ascii=False, default=float), encoding='utf8')
        return f

    def read_plan(self, parcel_id):
        f = self.plans_dir() / f'{parcel_id}.json'
        return json.loads(f.read_text(encoding='utf8')) if f.exists() else None

    # --- database --------------------------------------------------------------------------------------------------

    @property
    def db(self):
        if self._db is None:
            self._db = sqlite3.connect(self.root / 'pipeline.sqlite', check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.executescript(SCHEMA)
        return self._db

    def register_snapshot(self, date, manifest):
        self.db.execute('INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?)', (str(date), now(), json.dumps(manifest)))
        self.db.commit()

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None
