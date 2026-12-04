"""Descriptive analysis of observed cadastral changes, with explicit coverage limits.

The archive is subject to survivorship bias before its first recorded expiry. These
figures describe geometry and registration events, never permits or approvals.
"""
import datetime as dt
import math
import statistics
from collections import Counter

from shapely import wkb

from .geo import geojson_wgs84, rd_to_wgs84
from .history import shape_profile

AREA_BINS = ((0, 250, '<250'), (250, 500, '250–499'), (500, 1000, '500–999'),
             (1000, 2000, '1,000–1,999'), (2000, 5000, '2,000–4,999'), (5000, math.inf, '5,000+'))
BALANCE_BINS = ((0, .25, '0–.24'), (.25, .5, '.25–.49'), (.5, .75, '.50–.74'), (.75, 1.01, '.75–1'))


def _median(values):
    return round(statistics.median(values), 2) if values else None


def _histogram(values, bins):
    return [dict(label=label, min=lo, max=None if math.isinf(hi) else hi,
                 count=sum(lo <= value < hi for value in values)) for lo, hi, label in bins]


def study(history, first=2024, last=2025, min_parent_area=0):
    """Return chart-ready yearly context and a drill-down cohort of substantive splits.

    One extinguished parent is counted once. Children are *significant intersections*
    (>= 50 m² and >= 5% of the parent), so tiny boundary slivers are excluded from
    size and balance distributions. A child of several parents may be a merger; this
    is not counted as several newly independent plots.
    """
    meta = history.meta()
    if not meta.get('ready'):
        return dict(ready=False)
    first, last = int(first), int(last)
    min_parent_area = float(min_parent_area)
    current_year = dt.date.today().year
    if not 2016 <= first <= last <= current_year or not 0 <= min_parent_area <= 1e8:
        raise ValueError('invalid study years or minimum parent area')

    yearly = []
    events_by_year = {}
    imported_dates = [r['snapshot'][:10] for r in meta['imports'] if len(r['snapshot']) >= 10
                      and r['snapshot'][4:5] == '-' and r['snapshot'][7:8] == '-']
    archive_through = max(imported_dates, default=meta['last_observed'])
    for row in meta['timeline']:
        year = row['year']
        events = history.events(year)
        events_by_year[year] = events
        counts = Counter(e['type'] for e in events)
        first_expiry = meta['first_expiry_in_archive']
        complete = bool(first_expiry and first_expiry <= f'{year}-01-01' and
                        year < current_year and archive_through >= f'{year}-12-31')
        coverage = (row['coverage'] if row['coverage'] == 'fragmentary' else
                    'partial-start' if first_expiry and year == int(first_expiry[:4]) else
                    'year-to-date' if year == current_year else 'unverified')
        yearly.append(dict(year=year, date=row['date'], observed=row['observed'], coverage=coverage,
                           calendar_complete=complete,
                           splits=counts['split'], shape_changes=counts['shape_change'],
                           boundary_transfers=counts['boundary_transfer'], successors=counts['successor'],
                           unresolved=counts['partial'] + counts['unresolved']))

    cases, child_versions = [], {}
    area = history.area()
    with history.connect() as db:
        for year in range(first, last + 1):
            for event in events_by_year.get(year, []):
                if event['type'] != 'split':
                    continue
                parent = db.execute('SELECT * FROM versions WHERE id = ? AND end = ?',
                                    (event['id'], event['date'])).fetchone()
                if parent is None:
                    continue
                parent_geom = wkb.loads(parent['geom'])
                if parent['area_m2'] < min_parent_area or not parent_geom.representative_point().within(area):
                    continue
                significant = [c for c in event['children'] if c['overlap_m2'] >= 50
                               and c['overlap_m2'] / parent['area_m2'] >= .05]
                children = []
                for child in significant:
                    row = db.execute('SELECT * FROM versions WHERE id = ? AND start = ?',
                                     (child['id'], event['date'])).fetchone()
                    if row is None:
                        continue
                    geom = wkb.loads(row['geom'])
                    children.append(dict(id=child['id'], ref=child['ref'], overlap_m2=child['overlap_m2'],
                                         area_m2=round(geom.area, 1), compactness=shape_profile(geom)['compactness']))
                if len(children) < 2:
                    continue
                overlaps = [c['overlap_m2'] for c in children]
                total = sum(overlaps)
                weights = [a / total for a in overlaps]
                balance = -sum(p * math.log(p) for p in weights) / math.log(len(weights))
                parent_shape = shape_profile(parent_geom)
                after_shape = sum(p * c['compactness'] for p, c in zip(weights, children))
                center = parent_geom.representative_point()
                for child in children:
                    child_versions.setdefault((child['id'], event['date']), child)
                cases.append(dict(id=event['id'], ref=event['ref'], year=year, date=event['date'],
                                  center_wgs84=[round(x, 6) for x in rd_to_wgs84(center.x, center.y)],
                                  parent_area_m2=parent_shape['area_m2'], children=children, n_children=len(children),
                                  median_child_area_m2=_median([c['area_m2'] for c in children]),
                                  balance=round(balance, 3), largest_share=round(max(weights), 3),
                                  parent_compactness=parent_shape['compactness'],
                                  child_compactness_weighted=round(after_shape, 3),
                                  compactness_delta=round(after_shape - parent_shape['compactness'], 3),
                                  coverage=event['coverage']))

    balances = [c['balance'] for c in cases]
    child_areas = [c['area_m2'] for c in child_versions.values()]
    summary = dict(split_families=len(cases), significant_children=len(child_versions),
                   median_parent_area_m2=_median([c['parent_area_m2'] for c in cases]),
                   median_child_area_m2=_median(child_areas), median_balance=_median(balances),
                   median_compactness_delta=_median([c['compactness_delta'] for c in cases]),
                   median_children_per_split=_median([c['n_children'] for c in cases]))
    warnings = ['Geometric splits are not municipal approvals or evidence of new homes.',
                'Cadastral outlines and derived areas are approximate cartographic measurements.',
                'Early maps omit many vanished parcels; observed counts are not historical totals.']
    if meta['first_expiry_in_archive'] and first <= int(meta['first_expiry_in_archive'][:4]):
        warnings.append('The archive begins recording expiries during 2023; pre-2024 annual comparisons are not reliable.')
    if last == current_year:
        warnings.append(f"{current_year} is year-to-date through {meta['last_observed']}, not a full calendar year.")
    return dict(ready=True, period=dict(first=first, last=last, min_parent_area_m2=min_parent_area),
                archive=dict(versions=meta['versions'], first_expiry=meta['first_expiry_in_archive'],
                             last_observed=meta['last_observed']), yearly=yearly, summary=summary,
                child_area_bins=_histogram(child_areas, AREA_BINS), balance_bins=_histogram(balances, BALANCE_BINS),
                outline_wgs84=geojson_wgs84(area, simplify=12),
                cases=sorted(cases, key=lambda c: (-c['n_children'], -c['parent_area_m2'], c['id'])),
                warnings=warnings,
                methodology=dict(split='>=2 children each overlapping >=50 m² and >=5% of parent; union covers >=98% of parent',
                                 balance='normalised Shannon entropy of child/parent intersection shares; 1 = equal shares',
                                 compactness='4π·area/perimeter²; change compares parent with overlap-weighted children',
                                 size='area in m² of distinct child parcel versions, not authorised building area',
                                 scope='parents with representative point inside the current Example District plan boundary'))
