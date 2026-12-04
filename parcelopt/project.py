"""Project of one parcel: folder projects/<id>/ with data, site analysis, results and manifest."""
import datetime as dt
import json
import subprocess
from pathlib import Path

from shapely.geometry import mapping

from . import ROOT, __version__
from .parcel import Parcel
from .region import Region
from . import market

SCENARIOS = {'standard': dict(price='hedonic', build_factor=1.0), 'series': dict(price='hedonic', build_factor=0.8)}


def _commit():
    try:
        return subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return None


class Project:
    def __init__(self, ref, root=None, driveway_access=False):
        self.ref = ref
        self.root = Path(root or ROOT / 'projects')
        self.driveway_access = driveway_access          # accept AGENCYQ access driveways (inrit) as the access
        self._parcel = None

    @property
    def parcel(self):
        if self._parcel is None:
            ident = self._identify()
            self._parcel = Parcel.from_reference(self.ref, self.root / ident / 'data', date=str(dt.date.today()))
            self._parcel.driveway_access = self.driveway_access
        return self._parcel

    def _identify(self):
        from . import sources
        # existing cache folder for this reference, or the official identification from the Locatieserver
        gem, section, number = sources.normalise_reference(self.ref)
        for c in self.root.glob(f'*-{section}-{number}'):
            doc = c / 'data' / 'locatieserver.json'
            if doc.exists():
                d = json.loads(doc.read_text(encoding='utf8'))
                if gem.lower() in (d.get('kadastrale_gemeentenaam', '').lower(), d.get('kadastrale_gemeentecode', '').lower()):
                    return c.name
        return sources.find_parcel(self.ref)['identificatie']

    @property
    def folder(self):
        return self.root / self.parcel.id

    def write(self, name, data):
        f = self.folder / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=float), encoding='utf8')
        return f

    def read(self, name):
        return json.loads((self.folder / name).read_text(encoding='utf8'))

    def site(self):
        """Site summary to review before optimising."""
        p = self.parcel
        from . import sources
        frontages = p.frontages('street')
        for f in frontages:
            f['street'] = sources.nearest_street(*f['midpoint_rd'])
        water = p.frontages('water', min_m=5)
        road = p.carriageway().intersection(p.polygon).area
        data = dict(id=p.id, reference=self.ref, cadastral_area=p.cadastral_area, geometric_area=round(p.polygon.area, 2),
                    street_frontages=frontages, water_frontages=water, road_inside_m2=round(road, 1),
                    water_inside_m2=round(p.layer('waterdeel').intersection(p.polygon).area, 1),
                    buildings_inside_m2=round(p.layer('pand').intersection(p.polygon).area, 1),
                    neighbours=len(p.neighbours()), warnings=self._warnings(frontages, p))
        self.write('site.json', data)
        return data

    @staticmethod
    def _warnings(frontages, p):
        warnings = []
        if not frontages:
            warnings.append('The parcel does not touch any carriageway: it needs access through an easement or a neighbouring parcel.')
        if p.polygon.area > 6500:
            warnings.append('Parcel larger than ~6,000 m2: outside the scope of version 1 (it may need an internal street network).')
        if p.polygon.area < 600:
            warnings.append('Very small parcel: probably only one home fits.')
        rect = p.polygon.minimum_rotated_rectangle
        if p.polygon.area / rect.area < 0.8:
            warnings.append('Irregular shape (fills less than 80 % of its bounding rectangle): review the plans carefully.')
        return warnings

    def manifest(self, **extra):
        region = Region.load(extra.get('region', 'example_region'))
        model = market.model(region)
        data = dict(reference=self.ref, id=self.parcel.id, date=str(dt.datetime.now().replace(microsecond=0)),
                    parcelopt=__version__, commit=_commit(), region=region.name, profile_version=region.profile_data.get('version'),
                    price_model=dict(source=model.get('source'), date=model.get('data_date'), R2=model.get('R2')),
                    market_warning=market.staleness_warning(model), **extra)
        self.write('manifest.json', data)
        return data


def geo_to_geojson(frame, geo):
    """Layers of a proposal (local frame) as GeoJSON in RD."""
    feats = []
    for layer, g, k, row in geo:
        if g.is_empty:
            continue
        feats.append(dict(type='Feature', geometry=mapping(frame.rd(g)), properties=dict(layer=layer, column=str(k), row=row)))
    return dict(type='FeatureCollection', crs='EPSG:28992', features=feats)
