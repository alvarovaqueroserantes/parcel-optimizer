import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures'      # saved data: the tests do not use the network
sys.path.insert(0, str(ROOT))

from parcelopt.parcel import Parcel          # noqa: E402
from parcelopt.context import Context        # noqa: E402

ANGLE_C4396 = -35.0    # south-east side (Titus Brandsmalaan) at the bottom, as in the original study (tag 'c4396-study-v1')


@pytest.fixture(scope='session')
def golden():
    return json.loads((ROOT / 'tests/golden_c4396.json').read_text(encoding='utf8'))


@pytest.fixture(scope='session')
def parcel_c4396():
    return Parcel.from_files('AMR04-C-4396', FIXTURES / 'c4396_original/parcel_rd.geojson',
                             FIXTURES / 'c4396_original/agencyq_2026-10-06.geojson', cadastral_area=3870.0)


@pytest.fixture(scope='session')
def ctx_c4396(parcel_c4396):
    return Context.create(parcel_c4396, ANGLE_C4396, price='hedonic', build_factor=1.0)
