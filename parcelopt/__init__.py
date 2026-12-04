"""parcelopt: rules-first optimisation of how parcels in Example District (Example City) are split into plots and built on.

Modules:
  region     rules (profile.json, rulebook.json) and assumptions (assumptions.json) of a region
  parcel     parcel geometry, AGENCYQ surroundings and local frames
  context    everything an engine needs to evaluate a layout
  engines/   search engines (grid, strips, level 1-2 screening, theoretical ceiling) and economics
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGIONS = Path(__file__).resolve().parent / 'regions'
__version__ = '0.2.0'
