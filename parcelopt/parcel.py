"""Parcel: geometry (RD, EPSG:28992), AGENCYQ surroundings and local frames.

A local frame rotates the parcel so that the chosen access side is at the bottom (minimum y) and moves its lower-left
corner to (0, 0). All engines work in that frame; `rd()` takes geometry back to RD.
"""
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from shapely import affinity
from shapely.geometry import LineString, box, shape
from shapely.ops import unary_union

ROAD_LAYERS = ('wegdeel', 'ondersteunendwegdeel')


def _cardinal(bearing):
    return ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][int((bearing + 22.5) // 45) % 8]


@dataclass
class Frame:
    """Parcel and surroundings in a local system with the access side at the bottom."""
    angle: float
    center: tuple
    x0: float
    y0: float
    parcel: object           # local polygon
    road: object             # existing carriageway and verge inside the parcel (local)
    water: object            # existing water inside the parcel (local)
    public_strip_m: float = 2.0
    edge: object = field(init=False)

    def __post_init__(self):
        self.xmin, self.ymin, self.xmax, self.ymax = self.parcel.bounds
        self.edge = self.parcel.difference(self.parcel.buffer(-self.public_strip_m))

    def local(self, g):
        return affinity.translate(affinity.rotate(g, self.angle, origin=self.center), -self.x0, -self.y0)

    def rd(self, g):
        return affinity.rotate(affinity.translate(g, self.x0, self.y0), -self.angle, origin=self.center)


@dataclass
class Parcel:
    id: str
    polygon: object                           # RD
    agencyq: list = field(default_factory=list, repr=False)
    cadastral_area: float = None
    sources: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict, repr=False)
    driveway_access: bool = False             # also accept AGENCYQ 'inrit' (access driveways) as the access carriageway

    @classmethod
    def from_files(cls, id, parcel_geojson, agencyq_geojson=None, cadastral_area=None):
        P = shape(json.loads(Path(parcel_geojson).read_text(encoding='utf8'))['features'][0]['geometry'])
        agencyq = json.loads(Path(agencyq_geojson).read_text(encoding='utf8'))['features'] if agencyq_geojson else []
        return cls(id=id, polygon=P, agencyq=agencyq, cadastral_area=cadastral_area,
                   sources=dict(parcel=str(parcel_geojson), agencyq=str(agencyq_geojson) if agencyq_geojson else None))

    def layer(self, *names, cond=None):
        geoms = [shape(f['geometry']) for f in self.agencyq if f['properties'].get('layer') in names
                 and (cond is None or cond(f['properties']))]
        return unary_union(geoms) if geoms else box(0, 0, 0, 0)

    def frame(self, angle, public_strip_m=2.0):
        """Local frame rotating `angle` degrees (counter-clockwise) around the centroid."""
        C = self.polygon.centroid
        rot = affinity.rotate(self.polygon, angle, origin=C)
        x0, y0 = rot.bounds[:2]
        loc = lambda g: affinity.translate(affinity.rotate(g, angle, origin=C), -x0, -y0)
        P = loc(self.polygon)
        road = loc(self.layer(*ROAD_LAYERS)).intersection(P)
        water = loc(self.layer('waterdeel')).intersection(P)
        return Frame(angle=angle, center=(C.x, C.y), x0=x0, y0=y0, parcel=P, road=road, water=water,
                     public_strip_m=public_strip_m)

    @classmethod
    def from_reference(cls, ref, folder, date=''):
        """Download (or read from the cache in `folder`) the parcel, its neighbours and the AGENCYQ from the cadastral reference."""
        from . import sources
        paths = sources.download(ref, folder, date)
        doc = json.loads(Path(paths['locatieserver']).read_text(encoding='utf8'))
        p = cls.from_files(doc['identificatie'], paths['parcel'], paths['agencyq'],
                           cadastral_area=float(doc.get('kadastrale_grootte') or 0) or None)
        p.sources.update(locatieserver=str(paths['locatieserver']), neighbours=str(paths['neighbours']), reference=ref)
        p.meta = doc
        return p

    def neighbours(self):
        f = self.sources.get('neighbours')
        return json.loads(Path(f).read_text(encoding='utf8'))['features'] if f else []

    # --- site analysis --------------------------------------------------------------------------------------------

    def carriageway(self):
        """Carriageways used by cars (AGENCYQ wegdeel 'rijbaan ...' or 'woonerf', plus 'inrit' with driveway_access)."""
        kinds = ('woonerf', 'inrit') if self.driveway_access else ('woonerf',)
        return self.layer('wegdeel', cond=lambda p: (p.get('functie') or '').startswith('rijbaan') or p.get('functie') in kinds)

    def sides(self, contact_m=1.0, water_contact_m=3.0):
        """Boundary segments with their outward normal and their contact with carriageway (<= 1 m) and water (<= 3 m, past the bank)."""
        P = self.polygon
        c = list(P.exterior.coords)
        ccw = P.exterior.is_ccw
        street = self.carriageway().buffer(contact_m)
        water = self.layer('waterdeel').buffer(water_contact_m)
        out = []
        for a, b in zip(c, c[1:]):
            L = math.dist(a, b)
            if L < 1e-6:
                continue
            dx, dy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            nx, ny = (dy, -dx) if ccw else (-dy, dx)
            seg = LineString([a, b])
            out.append(dict(a=a, b=b, length=L, normal=(nx, ny), bearing=(math.degrees(math.atan2(nx, ny)) + 360) % 360,
                            street=seg.intersection(street).length, water=seg.intersection(water).length))
        return out

    def frontages(self, kind='street', tolerance=30.0, min_m=8.0):
        """Frontages with contact (street or water): segments grouped by orientation, by descending contact.

        Each frontage: mean bearing of the outward normal, metres of contact, frame angle that puts it at the bottom and
        midpoint (RD).
        """
        segments = [s for s in self.sides() if s[kind] > 0.05]
        groups = []
        for t in sorted(segments, key=lambda t: -t[kind]):
            for g in groups:
                diff = abs((t['bearing'] - g['bearing'] + 180) % 360 - 180)
                if diff <= tolerance:
                    g['segments'].append(t)
                    w = sum(x[kind] for x in g['segments'])
                    sx = sum(x[kind] * math.sin(math.radians(x['bearing'])) for x in g['segments'])
                    cx = sum(x[kind] * math.cos(math.radians(x['bearing'])) for x in g['segments'])
                    g['bearing'] = (math.degrees(math.atan2(sx, cx)) + 360) % 360
                    g['contact_m'] = w
                    break
            else:
                groups.append(dict(bearing=t['bearing'], contact_m=t[kind], segments=[t]))
        out = []
        for g in groups:
            if g['contact_m'] < min_m:
                continue
            longest = max(g['segments'], key=lambda t: t['length'])
            mid = ((longest['a'][0] + longest['b'][0]) / 2, (longest['a'][1] + longest['b'][1]) / 2)
            # frame orientation: straight segments (>= 5 m) weighted by length, so bends do not bias it
            straight = [t for t in g['segments'] if t['length'] >= 5.0] or g['segments']
            sx = sum(t['length'] * math.sin(math.radians(t['bearing'])) for t in straight)
            cx = sum(t['length'] * math.cos(math.radians(t['bearing'])) for t in straight)
            bearing = (math.degrees(math.atan2(sx, cx)) + 360) % 360
            out.append(dict(bearing=round(bearing, 1), contact_m=round(g['contact_m'], 1),
                            length_m=round(sum(t['length'] for t in g['segments']), 1),
                            angle=self.angle_for_side(bearing), midpoint_rd=mid, orientation=_cardinal(bearing)))
        return sorted(out, key=lambda f: -f['contact_m'])

    @staticmethod
    def angle_for_side(normal_bearing, step=0.5):
        """Rotation that puts at the bottom a side whose outward normal has this bearing (degrees from north, clockwise).

        Rounded to `step` degrees so the orientation is stable between runs.
        """
        math_angle = 90.0 - normal_bearing                    # mathematical angle of the normal
        rotation = -90.0 - math_angle
        rotation = (rotation + 180.0) % 360.0 - 180.0
        return round(rotation / step) * step
