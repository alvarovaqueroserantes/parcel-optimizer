"""Local review app: a small HTTP server (standard library) with a JSON API over the scout data store.

  GET  /                          the single-page app (static/index.html)
  GET  /api/meta                  region, snapshots, filters and order keys
  GET  /api/map?snapshot=         parcels and plan zones as GeoJSON in WGS84 (for the map)
  GET  /api/parcels?snapshot=&filters=&order=   ranked and excluded parcels (no geometry)
  GET  /api/parcel/<id>?snapshot= all parameters, AGENCYT buildings, decisions, notes and runs of one parcel
  GET  /api/parcel/<id>/plan      SVG drawing of the parcel's chosen proposals (from its last quick or full run)
  GET  /api/field-suggestions/<id> adjacent cadastral parts (geometric leads only)
  GET  /api/fields?parcel=<id>     user-confirmed development fields involving this part
  POST /api/fields                confirm two parts, housing parts and sources for a field
  GET  /api/field/<id>/plan        drawing of a field quick run
  GET  /api/history/meta          temporal archive coverage and source imports
  GET  /api/history/map?date=     observed cadastral outlines at the end of a day (coverage not guaranteed)
  GET  /api/history/events?year=  observed splits, shape changes and boundary transfers
  GET  /api/history/parcel/<id>   versions and immediate geometric predecessors/successors
  GET  /api/insights?from=&to=&min_area=   chart-ready descriptive geometry analysis
  POST /api/decide                {id, decision, reason, answers}
  POST /api/manual                {id, for_sale, woz_eur, owner_type, note}
  GET  /api/jobs                  jobs started from the app;  GET /api/jobs/<id>/log  its log
  POST /api/jobs                  {kind, args}: runs `python -m parcelopt scout <kind> ...` in the background

Every action is the same command line the user (or Claude Code) can run by hand. Nothing runs on its own.
"""
import json
import mimetypes
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ... import ROOT
from .. import rank as R
from .. import decide as D
from ..geo import geojson_wgs84
from ..store import Store, now

STATIC = Path(__file__).with_name('static')
JOBS = {   # kind -> scout sub-command and the arguments the app may pass
    'extract': ('extract', ()),
    'history-import': ('history-import', ('snapshot',)),
    'history-export': ('history-export', ('date',)),
    'analyse': ('analyse', ('snapshot',)),
    'diff': ('diff', ('old', 'new')),
    'quick': ('quick', ('parcel', 'top')),
    'field-quick': ('quick', ('field',)),
    'launch': ('launch', ('parcel', 'base')),
    'ask': ('ask', ('parcel', 'question')),
}


class App:
    def __init__(self, region='example_region', data=None):
        self.region, self.data = region, data
        self.store = Store(region, data)
        self._maps = {}
        self._history = None
        self.lock = threading.Lock()

    # --- data ------------------------------------------------------------------------------------------------------

    def meta(self):
        snaps = self.store.snapshots()
        return dict(region=self.region, snapshots=snaps, latest=snaps[-1] if snaps else None, order=list(R.DEFAULT_ORDER),
                    order_keys=['margin_uplift', 'machine_margin', 'margin_best', 'homes_uplift', 'homes_best', 'living_best', 'area',
                                'friction_count', 'dwellings', 'parcel_age_years', 'street_contact_m'],
                    data_root=str(self.store.root))

    def map(self, snapshot):
        if snapshot not in self._maps:
            st = self.store
            parcels = [dict(type='Feature', geometry=geojson_wgs84(f['geometry']), properties=dict(id=f['properties']['id'],
                            ref=f['properties']['ref'])) for f in st.read_json(snapshot, 'parcels.geojson')['features']]
            zones = [dict(type='Feature', geometry=geojson_wgs84(f['geometry'], simplify=1.0), properties=f['properties'])
                     for f in st.read_json(snapshot, 'plan.geojson')['features']]
            self._maps[snapshot] = dict(parcels=dict(type='FeatureCollection', features=parcels),
                                        zones=dict(type='FeatureCollection', features=zones))
        return self._maps[snapshot]

    def parcels(self, snapshot, filters, order):
        ranked, excluded = R.rank(self.store, snapshot, filters, tuple(order) if order else R.DEFAULT_ORDER)
        keep = ('id', 'ref', 'project_id', 'rank', 'area', 'access', 'homes_best', 'homes_max', 'living_best', 'dwellings',
                'homes_uplift', 'margin_best', 'margin_uplift', 'friction_count', 'kavel_type', 'kavel_certainty', 'decision',
                'under_construction', 'corner', 'water_contact_m', 'road_inside_m2', 'explanation', 'excluded', 'warnings',
                'last_run', 'manual', 'in_scope', 'machine_homes', 'machine_margin', 'machine_run')
        slim = lambda f: {k: f.get(k) for k in keep}
        return dict(ranked=[slim(f) for f in ranked], excluded=[slim(f) for f in excluded])

    def parcel(self, snapshot, pid):
        f = next((x for x in R.load(self.store, snapshot) if x['id'] == pid), None)
        if f is None:
            raise LookupError(pid)
        f['explanation'] = R.explain(f)
        f['history'] = D.history(self.store, pid)
        f['notes'] = D.notes(self.store, pid)
        f['runs'] = [dict(r) for r in self.store.db.execute('SELECT * FROM runs WHERE parcel_id = ? ORDER BY id', (pid,))]
        return f

    def plan(self, pid):
        """Drawing payload of the parcel's chosen proposals (from the last quick or full run), or None."""
        return self.store.read_plan(pid)

    def field_suggestions(self, pid, snapshot):
        from ..fields import suggestions
        return suggestions(self.store, pid, snapshot)

    def fields_for(self, pid, snapshot):
        from ..fields import for_parcel
        return for_parcel(self.store, pid, snapshot)

    def confirm_field(self, body):
        from ..fields import confirm
        with self.lock:
            return confirm(self.store, body.get('snapshot'), body['parts'], body['residential_parts'],
                           body['evidence'], body['residential_source'], body.get('options'))

    def history(self):
        from ..history import History
        if self._history is None:
            self._history = History(self.store)
        return self._history

    def decide(self, body):
        f = self.parcel(body.get('snapshot') or self.store.latest(), body['id'])
        with self.lock:
            D.decide(self.store, f, body['decision'], body.get('reason', ''), body.get('answers') or {}, f.get('snapshot'))
        return dict(ok=True)

    def manual(self, body):
        f = self.parcel(body.get('snapshot') or self.store.latest(), body['id'])
        with self.lock:
            vals = D.set_manual(self.store, f, body.get('for_sale'), body.get('woz_eur'), body.get('owner_type'))
            if body.get('note'):
                D.add_note(self.store, f, body['note'])
        return dict(ok=True, manual=vals)

    # --- jobs ------------------------------------------------------------------------------------------------------

    def start_job(self, body):
        kind = body['kind']
        if kind not in JOBS:
            raise ValueError(f'unknown job {kind}')
        cmd, allowed = JOBS[kind]
        args = body.get('args') or {}
        argv = [sys.executable, '-m', 'parcelopt', 'scout', '--region', self.region]
        if self.data:
            argv += ['--data', str(self.data)]
        argv.append(cmd)
        for k in allowed:
            v = args.get(k)
            if v in (None, '', False):
                continue
            argv += [str(v)] if k in ('parcel', 'old', 'new', 'question') else [f'--{k}', str(v)]
        logs = self.store.root / 'logs'
        logs.mkdir(exist_ok=True)
        with self.lock:
            cur = self.store.db.execute('INSERT INTO jobs (kind, args, status, log_path, started) VALUES (?, ?, ?, ?, ?)',
                                        (kind, json.dumps(args), 'running', '', now()))
            jid = cur.lastrowid
            log = logs / f'job_{jid}_{kind}.log'
            self.store.db.execute('UPDATE jobs SET log_path = ? WHERE id = ?', (str(log), jid))
            self.store.db.commit()
        fh = open(log, 'w', encoding='utf8')
        fh.write('$ ' + ' '.join(argv[1:]) + '\n')
        fh.flush()
        proc = subprocess.Popen(argv, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env={**__import__('os').environ, 'PYTHONUNBUFFERED': '1'})

        def wait():
            code = proc.wait()
            fh.close()
            with self.lock:
                self.store.db.execute('UPDATE jobs SET status = ?, finished = ? WHERE id = ?',
                                      ('done' if code == 0 else f'failed ({code})', now(), jid))
                self.store.db.commit()
            self._maps.clear()
        threading.Thread(target=wait, daemon=True).start()
        return dict(id=jid, argv=argv[3:])

    def jobs(self):
        return [dict(r) for r in self.store.db.execute('SELECT * FROM jobs ORDER BY id DESC LIMIT 30')]

    def job_log(self, jid):
        r = self.store.db.execute('SELECT log_path FROM jobs WHERE id = ?', (jid,)).fetchone()
        p = Path(r['log_path']) if r else None
        return p.read_text(encoding='utf8', errors='replace')[-20000:] if p and p.exists() else ''


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype='application/json'):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode('utf8')
            self.send_response(code)
            self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith(('application/json', 'text')) else ''))
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def _query(self):
            u = urllib.parse.urlparse(self.path)
            return u.path, {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}

        def do_GET(self):
            path, q = self._query()
            try:
                needs_snapshot = path in ('/api/map', '/api/parcels') or (path.startswith('/api/parcel/') and not path.endswith('/plan'))
                snap = (q.get('snapshot') or app.store.latest()) if needs_snapshot else None
                if path in ('/', '/index.html'):
                    return self._send(200, (STATIC / 'index.html').read_bytes(), 'text/html')
                if path.startswith('/static/'):
                    f = (STATIC / path[len('/static/'):]).resolve()
                    if STATIC.resolve() not in f.parents or not f.exists():
                        return self._send(404, {'error': 'not found'})
                    return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or 'application/octet-stream')
                if path == '/api/meta':
                    return self._send(200, app.meta())
                if path == '/api/history/meta':
                    return self._send(200, app.history().meta())
                if path == '/api/history/map':
                    return self._send(200, app.history().state(q.get('date') or now()[:10]))
                if path == '/api/history/events':
                    return self._send(200, app.history().events(q.get('year') or now()[:4]))
                if path.startswith('/api/history/parcel/'):
                    return self._send(200, app.history().parcel(urllib.parse.unquote(path.rsplit('/', 1)[1])))
                if path == '/api/insights':
                    from ..insights import study
                    return self._send(200, study(app.history(), q.get('from') or 2024, q.get('to') or 2025,
                                                 q.get('min_area') or 0))
                if path == '/api/map':
                    return self._send(200, app.map(snap))
                if path == '/api/parcels':
                    filters = json.loads(q.get('filters') or '{}')
                    order = [k for k in (q.get('order') or '').split(',') if k]
                    return self._send(200, app.parcels(snap, filters, order))
                if path.startswith('/api/field-suggestions/'):
                    return self._send(200, app.field_suggestions(urllib.parse.unquote(path.rsplit('/', 1)[1]),
                                                                  q.get('snapshot') or app.store.latest()))
                if path == '/api/fields':
                    if not q.get('parcel'):
                        raise ValueError('parcel id is required')
                    return self._send(200, app.fields_for(q['parcel'], q.get('snapshot') or app.store.latest()))
                if path.startswith('/api/field/') and path.endswith('/plan'):
                    return self._send(200, app.plan(urllib.parse.unquote(path.split('/')[-2])) or {})
                if path.startswith('/api/parcel/') and path.endswith('/plan'):
                    return self._send(200, app.plan(urllib.parse.unquote(path.split('/')[-2])) or {})
                if path.startswith('/api/parcel/'):
                    return self._send(200, app.parcel(snap, urllib.parse.unquote(path.rsplit('/', 1)[1])))
                if path == '/api/jobs':
                    return self._send(200, app.jobs())
                if path.startswith('/api/jobs/') and path.endswith('/log'):
                    return self._send(200, {'log': app.job_log(int(path.split('/')[3]))})
                return self._send(404, {'error': 'not found'})
            except LookupError as e:
                return self._send(404, {'error': str(e)})
            except ValueError as e:
                return self._send(400, {'error': str(e)})
            except Exception as e:                       # report errors to the page instead of dropping the connection
                return self._send(500, {'error': f'{type(e).__name__}: {e}'})

        def do_POST(self):
            path, _ = self._query()
            try:
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                if path == '/api/decide':
                    return self._send(200, app.decide(body))
                if path == '/api/manual':
                    return self._send(200, app.manual(body))
                if path == '/api/fields':
                    return self._send(200, app.confirm_field(body))
                if path == '/api/jobs':
                    return self._send(200, app.start_job(body))
                return self._send(404, {'error': 'not found'})
            except (ValueError, KeyError) as e:
                return self._send(400, {'error': str(e)})
            except Exception as e:
                return self._send(500, {'error': f'{type(e).__name__}: {e}'})
    return Handler


def serve(region='example_region', data=None, port=8765, open_browser=True):
    app = App(region, data)
    httpd = ThreadingHTTPServer(('127.0.0.1', port), make_handler(app))
    url = f'http://127.0.0.1:{port}/'
    print(f'parcelopt scout app on {url} (data: {app.store.root}); Ctrl+C to stop')
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return app
