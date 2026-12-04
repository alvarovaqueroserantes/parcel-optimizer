# Parcel Optimizer

> Rules-first engine that splits a land parcel into legal building plots and house layouts that maximise estimated development margin.

![domain](https://img.shields.io/badge/domain-Geospatial-0A66C2)
![status](https://img.shields.io/badge/status-portfolio-555)
![license](https://img.shields.io/badge/license-MIT-blue)

**Domain:** Geospatial · Optimisation · Real Estate  ·  **Topics:** `optimization` `geospatial` `real-estate` `urban-planning` `python`

---

## 1. Problem

Subdividing a parcel under a planning rulebook is a combinatorial puzzle: access sides, setbacks, lanes, parking and house types interact, and every option needs a price and a cost before it can be compared.

## 2. Approach

Pull the cadastral outline and topography from public geodata, search thousands of layout families on the real geometry while checking every rule, refine the best candidates in parallel, value homes with a hedonic price model and cost them under two build scenarios, then emit GeoJSON plans and a standalone presentation.

## 3. Architecture

```mermaid
flowchart LR
  C[Cadastral ID] --> G[Fetch outline + neighbours + topography]
  G --> S[Detect street / water sides, existing assets]
  S --> L[Layout search: columns, rows, lanes, parking, house types]
  L --> R{Rulebook checks}
  R --> O[Parallel fine-tuning]
  O --> V[Hedonic pricing + cost scenarios]
  V --> P[GeoJSON plans + HTML presentation]
```

## 4. Key capabilities

- Region rulebooks as pluggable modules (example region included)
- Exhaustive layout-family search with rule validation
- Hedonic price model refit from comparables
- Standard vs prefab cost scenarios
- CLI: analyse · optimise · present · market

## 5. Tech stack

Python · Shapely/GeoPandas · NumPy · public cadastral/topographic APIs

## 6. Quickstart

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m parcelopt analyse  --parcel "<cadastral-id>"
python -m parcelopt optimise --parcel "<cadastral-id>" --n 1-5
python -m parcelopt present  --parcel "<cadastral-id>"
```

## 7. Project structure

| Path | Purpose |
|---|---|
| `parcelopt/` | Engine, rulebooks, pricing, presentation |
| `parcelopt/regions/` | Region packs (rules + market model) |
| `tests/` | Tests |

## 8. Design decisions

- Rules are explicit code, not learned: every proposal must be legally defensible.
- Money figures are comparative estimates, never valuations.

## 9. Status & data policy

Working CLI. Market comparables are not included; provide your own CSV to fit the price model.

This repository is **data-agnostic**: it contains no client data, personal data, credentials or proprietary
datasets. Inputs are supplied by the user at runtime and are never committed.

## 10. Author & license

Built by **[Álvaro Vaquero Serantes](https://github.com/alvarovaqueroserantes)** — physicist turned AI solutions
engineer (AI FDE · AI Engineer · AI Solutions Architect).

License: MIT. See [LICENSE](LICENSE). Detailed legacy documentation: [`docs/overview.md`](docs/overview.md).
