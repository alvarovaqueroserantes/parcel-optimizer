"""RD New (EPSG:28992) to WGS84 for the web map, with the published polynomial approximation (better than 1 m in the
Netherlands; Schreutelkamp & Strang van Hees). Enough to draw parcels on a map; all analysis stays in RD."""
from shapely.geometry import mapping, shape
from shapely.ops import transform

X0, Y0, PHI0, LAM0 = 155000.0, 463000.0, 52.15517440, 5.38720621
K = {(0, 1): 3235.65389, (2, 0): -32.58297, (0, 2): -0.24750, (2, 1): -0.84978, (0, 3): -0.06550, (2, 2): -0.01709,
     (1, 0): -0.00738, (4, 0): 0.00530, (2, 3): -0.00039, (4, 1): 0.00033, (1, 1): -0.00012}
L = {(1, 0): 5260.52916, (1, 1): 105.94684, (1, 2): 2.45656, (3, 0): -0.81885, (1, 3): 0.05594, (3, 1): -0.05607,
     (0, 1): 0.01199, (3, 2): -0.00256, (1, 4): 0.00128, (0, 2): 0.00022, (2, 0): -0.00022, (5, 0): 0.00026}


def rd_to_wgs84(x, y):
    """(lon, lat) in degrees for an RD point."""
    dx, dy = (x - X0) * 1e-5, (y - Y0) * 1e-5
    lat = PHI0 + sum(k * dx ** p * dy ** q for (p, q), k in K.items()) / 3600.0
    lon = LAM0 + sum(v * dx ** p * dy ** q for (p, q), v in L.items()) / 3600.0
    return lon, lat


def _xy(x, y, z=None):
    import numpy as np
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    lon, lat = rd_to_wgs84(x, y)
    return np.round(lon, 7), np.round(lat, 7)


def geojson_wgs84(geom_rd, simplify=0.2):
    """GeoJSON geometry in WGS84 for a shapely geometry or GeoJSON dict in RD (slightly simplified, in metres)."""
    g = shape(geom_rd) if isinstance(geom_rd, dict) else geom_rd
    if simplify:
        g = g.simplify(simplify, preserve_topology=True)
    return mapping(transform(_xy, g))
