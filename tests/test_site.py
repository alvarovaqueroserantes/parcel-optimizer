"""Site detection: street and water frontages and local frames, on synthetic parcels and on C4396."""
import pytest
from shapely import affinity
from shapely.geometry import box, mapping, shape

from parcelopt.parcel import Parcel
from parcelopt.context import Context
from parcelopt.engines import grid as G
from conftest import FIXTURES


def feat(g, layer, functie=None):
    return dict(type='Feature', geometry=mapping(g), properties=dict(layer=layer, functie=functie))


def synthetic_parcel(streets=(), water=None, rotation=0.0):
    """60 x 40 m rectangle with 8 m streets on the given sides ('S', 'N', 'E', 'W'), rotated `rotation` degrees."""
    P = box(0, 0, 60, 40)
    bands = dict(S=box(-10, -8, 70, 0), N=box(-10, 40, 70, 48), W=box(-8, -10, 0, 50), E=box(60, -10, 68, 50))
    feats = [feat(bands[c], 'wegdeel', 'rijbaan lokale weg') for c in streets]
    if water:
        feats.append(feat(bands[water].buffer(-2), 'waterdeel'))
    if rotation:
        P = affinity.rotate(P, rotation, origin=(30, 20))
        for f in feats:
            f['geometry'] = mapping(affinity.rotate(shape(f['geometry']), rotation, origin=(30, 20)))
    return Parcel(id='synthetic', polygon=P, agencyq=feats)


@pytest.mark.parametrize('side,bearing,angle', [('S', 180, 0.0), ('W', 270, 90.0), ('E', 90, -90.0), ('N', 0, -180.0)])
def test_one_frontage(side, bearing, angle):
    p = synthetic_parcel(streets=(side,))
    fs = p.frontages('street')
    assert len(fs) == 1
    assert fs[0]['bearing'] == pytest.approx(bearing, abs=0.1)
    assert fs[0]['angle'] == pytest.approx(angle)
    f = p.frame(fs[0]['angle'])
    street_local = f.local(p.carriageway())
    assert street_local.bounds[3] <= f.ymin + 0.5          # the street ends up at the bottom of the local frame


def test_corner_and_rotation():
    p = synthetic_parcel(streets=('S', 'E'), water='N', rotation=30.0)
    fs = p.frontages('street')
    assert len(fs) == 2
    assert {round(f['angle']) for f in fs} == {-30, -120}
    water = p.frontages('water', min_m=5)
    # a 30 degree counter-clockwise rotation turns the north normal (bearing 0) into bearing 330 (bearings run clockwise)
    assert len(water) == 1 and water[0]['bearing'] == pytest.approx(330.0, abs=0.5)


def test_no_street():
    assert synthetic_parcel(streets=()).frontages('street') == []


def test_c4396_from_reference(golden):
    """With the cache in tests/fixtures: the cadastral reference gives the same parcel, angle -35 and the same results."""
    folder = FIXTURES / 'projects/AMR04-C-4396/data'
    p = Parcel.from_reference('Example City C 4396', folder)
    frontage = p.frontages('street')[0]
    assert frontage['orientation'] == 'SE' and frontage['angle'] == -35.0
    ctx = Context.create(p, frontage['angle'])
    prop = golden['proposals'][1]                        # 9 homes
    key = (tuple(prop['key'][0]), tuple(prop['key'][1]), *prop['key'][2:])
    r = G.evaluate(ctx, G.Pattern(*key), prop['xs'], prop['ys'], 1.0, 0.0)
    assert r['ok'] and r['n'] == 9
    assert r['margin'] == pytest.approx(prop['standard']['margin'], rel=0.01)
