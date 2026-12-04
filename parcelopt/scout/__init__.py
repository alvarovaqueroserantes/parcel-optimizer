"""Region scout: the layers before the machine.

  extract   dated snapshot of the region (plan zones, cadastre, AGENCYT, AGENCYQ) in a local data store
  analyse   parameters per parcel (fit with the machine, rules, potential, current use, time, friction)
  rank      hard filters, ordering and a textual explanation per parcel
  decide    human decisions with their answers (kavel type, permits, number of homes...)
  launch    one branch per approved parcel and a full machine run

Every step is started by hand, from the command line (`python -m parcelopt scout ...`) or from the local app.
"""
import json

from .. import REGIONS


def region_config(region='example_region'):
    return json.loads((REGIONS / region / 'region.json').read_text(encoding='utf8'))
