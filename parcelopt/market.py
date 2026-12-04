"""Price model of the region: dated comparables and hedonic regression.

  ln(P_asking) = a + b ln(living) + c ln(plot) + d detached

Comparables live in regions/<region>/market/comparables_<date>.csv (columns: asking_price_eur, living_m2, plot_m2, type,
included). `fit` re-estimates the model and `update` stores it in market/model.json, which is what the engines use.
Coefficients are rounded to 3 decimals so the model is stable between runs.
"""
import csv
import datetime as dt
import json
import math
import re

import numpy as np

MAX_AGE_DAYS = 90


def comparables_files(region):
    folder = region.folder / 'market'
    return sorted(folder.glob('comparables_*.csv'), key=lambda f: _date(f.name) or dt.date.min)


def _date(name):
    m = re.search(r'(\d{4}-\d{2}-\d{2})', name)
    return dt.date.fromisoformat(m.group(1)) if m else None


def load_comparables(region, file=None):
    file = file or comparables_files(region)[-1]
    with open(file, encoding='utf8') as f:
        rows = [r for r in csv.DictReader(f) if r.get('included', 'yes') == 'yes']
    return file, rows


def fit(rows):
    y = np.log([float(r['asking_price_eur']) for r in rows])
    X = np.c_[np.ones(len(rows)), np.log([float(r['living_m2']) for r in rows]), np.log([float(r['plot_m2']) for r in rows]),
              [1.0 if r['type'] == 'detached' else 0.0 for r in rows]]
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    yh = X @ b
    r2 = 1 - ((y - yh) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    se = math.sqrt(((y - yh) ** 2).sum() / (len(y) - X.shape[1]))
    a, bb, c, d = (round(float(v), 3) for v in b)
    return dict(a=a, b=bb, c=c, d=d, n=len(rows), R2=round(float(r2), 3), typical_error=round(se, 3))


def update(region, file=None, semi_detached=0.5, transaction_factor=0.95):
    file, rows = load_comparables(region, file)
    m = fit(rows)
    m.update(semi_detached=semi_detached, transaction_factor=transaction_factor, source=file.name,
             data_date=str(_date(file.name)), formula='ln(P_asking) = a + b ln(living) + c ln(plot) + d detached')
    (region.folder / 'market' / 'model.json').write_text(json.dumps(m, indent=1, ensure_ascii=False) + '\n', encoding='utf8')
    return m


def model(region):
    """Current model: market/model.json if present; otherwise the one in assumptions.json."""
    f = region.folder / 'market' / 'model.json'
    if f.exists():
        return json.loads(f.read_text(encoding='utf8'))
    return region.assumptions['market']['hedonic_model']


def staleness_warning(m, today=None):
    today = today or dt.date.today()
    date = m.get('data_date')
    if not date:
        return 'the price model has no data date'
    days = (today - dt.date.fromisoformat(date)).days
    return f'the comparables are {days} days old: they should be refreshed' if days > MAX_AGE_DAYS else None
