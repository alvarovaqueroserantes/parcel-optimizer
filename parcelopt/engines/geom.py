"""Geometric helpers in the local frame (access street at the bottom)."""
from shapely.geometry import LineString, box

INF = 1.0e4      # 'infinite' limit for clipping boxes


def strip_y(g, y0, y1):
    return g.intersection(box(-INF, y0, INF, y1))


def strip_x(g, x0, x1):
    return g.intersection(box(x0, -INF, x1, INF))


def solve(f, target, lo, hi, it=60, tol_f=1e-4, tol_t=1e-6):
    """Smallest t in [lo, hi] with f(t) >= target (f increasing; here always an area against a coordinate).

    False position alternating with bisection: areas are almost linear in t, so it converges in a few steps, and the
    bisection every other step guarantees the interval shrinks. Returns a t with f(t) >= target and within tol_f (m2)
    of it, or the end of the interval once it is narrower than tol_t.
    """
    fh = f(hi)
    if fh < target:
        return hi
    fl = f(lo)
    if fl >= target:
        return lo
    for k in range(it):
        if fh - target <= tol_f or hi - lo <= tol_t:
            break
        m = lo + (target - fl) * (hi - lo) / (fh - fl) if k % 2 == 0 else (lo + hi) / 2
        if not lo < m < hi:
            m = (lo + hi) / 2
        fm = f(m)
        if fm < target:
            lo, fl = m, fm
        else:
            hi, fh = m, fm
    return hi


def y_front(inner, xa, xb, robust=False):
    """Straight front line: the maximum of the minimum y of the interior between xa and xb.

    With robust=True the ends are dropped when an oblique side pushes up the minimum at the edge of the lot.
    """
    ys = []
    for k in range(9):
        x = xa + (xb - xa) * k / 8
        s = inner.intersection(LineString([(x, -INF), (x, INF)]))
        if not s.is_empty:
            ys.append(s.bounds[1])
    if not ys:
        return None
    median = sorted(ys)[len(ys) // 2]
    if robust and len(ys) > 4 and max(ys) > median + 3.0:
        return max(ys[1:-1]) if max(ys[1:-1]) <= median + 3.0 else max(ys[2:-2])
    return max(ys)


def empty():
    return box(0, 0, 0, 0)
