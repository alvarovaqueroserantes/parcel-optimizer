"""Finding cuts by area."""
import pytest
from shapely.geometry import Polygon, box

from parcelopt.engines.geom import solve, strip_y


@pytest.mark.parametrize('target', [1.0, 250.0, 1234.5, 2999.0])
def test_solve_area_in_trapezoid(target):
    trapezoid = Polygon([(0, 0), (60, 0), (40, 60), (10, 60)])
    f = lambda t: strip_y(trapezoid, 0, t).area
    target = min(target, trapezoid.area - 1)
    t = solve(f, target, 0, 60)
    assert f(t) >= target and f(t) - target <= 1e-3


def test_solve_ends():
    f = lambda t: strip_y(box(0, 0, 10, 10), 0, t).area
    assert solve(f, 500, 0, 10) == 10          # unreachable target: the upper end
    assert solve(f, 0, 2, 10) == 2             # already met at the lower end
