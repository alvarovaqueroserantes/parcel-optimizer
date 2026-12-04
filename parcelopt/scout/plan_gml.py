"""Reader for IMRO plan GML (ruimtelijkeplannen.nl): plan area, land uses and area designations as polygons.

IMRO surfaces are gml:Surface / gml:PolygonPatch whose rings are gml:Ring made of gml:LineStringSegment and gml:Arc
(three points per arc); arcs are densified into points.
"""
import hashlib
import math
import xml.etree.ElementTree as ET

from shapely.geometry import Polygon, mapping
from shapely.ops import unary_union


def _arc(p1, p2, p3, step_deg=5.0):
    """Points along the circular arc through p1, p2, p3 (from p1 to p3)."""
    (x1, y1), (x2, y2), (x3, y3) = p1, p2, p3
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-9:
        return [p1, p2, p3]
    ux = ((x1 ** 2 + y1 ** 2) * (y2 - y3) + (x2 ** 2 + y2 ** 2) * (y3 - y1) + (x3 ** 2 + y3 ** 2) * (y1 - y2)) / d
    uy = ((x1 ** 2 + y1 ** 2) * (x3 - x2) + (x2 ** 2 + y2 ** 2) * (x1 - x3) + (x3 ** 2 + y3 ** 2) * (x2 - x1)) / d
    r = math.hypot(x1 - ux, y1 - uy)
    a1 = math.atan2(y1 - uy, x1 - ux)
    a3 = math.atan2(y3 - uy, x3 - ux)
    ccw = ((x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1)) > 0
    sweep = (a3 - a1) % (2 * math.pi) if ccw else -((a1 - a3) % (2 * math.pi))
    n = max(2, int(abs(math.degrees(sweep)) / step_deg))
    return [(ux + r * math.cos(a1 + sweep * k / n), uy + r * math.sin(a1 + sweep * k / n)) for k in range(n + 1)]


def _coords(el):
    pl = el.find('{*}posList')
    if pl is not None:
        v = list(map(float, pl.text.split()))
        return list(zip(v[0::2], v[1::2]))
    return [tuple(map(float, p.text.split()[:2])) for p in el.findall('{*}pos')]


def _ring(el):
    segments = [s for s in el.iter() if s.tag.endswith('}LineStringSegment') or s.tag.endswith('}Arc')]
    if not segments:
        lr = next((s for s in el.iter() if s.tag.endswith('}LinearRing')), el)
        return _coords(lr)
    pts = []
    for s in segments:
        c = _coords(s)
        if s.tag.endswith('}Arc'):
            c = [q for i in range(0, len(c) - 2, 2) for q in _arc(c[i], c[i + 1], c[i + 2])]
        pts += c if not pts else c[1:]
    return pts


def _polygons(geom):
    out = []
    for p in geom.iter():
        if p.tag.endswith('}Polygon') or p.tag.endswith('}PolygonPatch'):
            ext = p.find('{*}exterior')
            if ext is None:
                continue
            out.append(Polygon(_ring(ext), [_ring(i) for i in p.findall('{*}interior')]).buffer(0))
    return out


def _text(obj, tag):
    el = obj.find(f'.//{{*}}{tag}')
    return el.text.strip() if el is not None and el.text else None


def parse(gml_bytes):
    """(meta, features): meta of the plan and one GeoJSON feature (RD) per planning object with a surface."""
    root = ET.fromstring(gml_bytes)
    meta = dict(sha256=hashlib.sha256(gml_bytes).hexdigest())
    feats = []
    for member in root.iter():
        if not member.tag.endswith('featureMember'):
            continue
        obj = list(member)[0]
        kind = obj.tag.split('}')[1]
        name = _text(obj, 'naam') or ''
        if kind == 'Bestemmingsplangebied':
            meta.update(gml_id=_text(obj, 'lokaalID'), name=name,
                        status=_text(obj, 'planstatus'), date=_text(obj, 'datum'), type=_text(obj, 'typePlan'))
        g = obj.find('{*}geometrie')
        if g is None:
            continue
        polys = _polygons(g)
        if not polys:
            continue
        geom = unary_union(polys)
        feats.append(dict(type='Feature', geometry=mapping(geom),
                          properties=dict(kind=kind, name=name, area_ha=round(geom.area / 1e4, 3))))
    return meta, feats
