# parcelopt — parcel optimisation for Example District (Example City)

A rules-first machine that takes any parcel of Example District Example City (deel 1) up to about 6,000 m², starting from its
cadastral reference, and finds how to split it into plots with homes that use the planning rules to the maximum,
legally, and maximise the estimated development margin.

For each parcel it:

1. downloads the cadastral outline (Agency R), the neighbouring parcels and the topographic map (Agency Q) from Agency P, and
   detects the sides that touch a street or water, existing road surface and buildings inside the parcel;
2. searches thousands of layout families (columns, rows, private lanes, parking options, house types) on the real
   outline, checking every rule of the Example District rulebook, and fine-tunes the plot lines of the best ones in parallel;
3. values every home with a hedonic price model fitted on current Example District listings, and costs it in two scenarios
   (standard and series/prefab build);
4. writes the proposals (figures, GeoJSON plans in RD) and a standalone English presentation.

All money figures are estimates for comparing options; margins exclude land value and profit tax.

## Use

```powershell
python -m venv .venv; .venv/Scripts/pip install -r requirements.txt

.venv/Scripts/python.exe -m parcelopt analyse  --parcel "Example City C 4399"     # site summary, street and water sides
.venv/Scripts/python.exe -m parcelopt optimise --parcel "Example City C 4399" --kavel-type standaard --n 1-5
.venv/Scripts/python.exe -m parcelopt present  --parcel "Example City C 4399"     # projects/<id>/presentation/*.html
.venv/Scripts/python.exe -m parcelopt market                                # refit the price model from comparables
```

Options for `optimise`: `--kavel-type standaard|landbouw|landschap`, `--bopa-landbouw` (two thirds of the red zone for
housing on a farming plot), `--n 6-10` (number of homes), `--homes equal|mixed` (two home types), `--frontage
auto|all|<orientation>` (access side), `--interpretation strict|both` (farming in the public edge strip),
`--costs quote.json` (supplier quote replacing the cost assumptions), `--road-strip both|counted` (whether the
existing carriageway inside may be handed over), `--driveway-access` (accept an access driveway, Agency Q `inrit`, as the
access), `--workers 18`, `--quick`.

The agent skill `.claude/skills/optimise-parcel/SKILL.md` guides a study end to end: it asks what the map cannot
answer (kavel type, prior permits, existing road strip, number and type of homes), runs the machine, reviews the results
and produces the presentation.

## Region scout: finding the parcels

Before the machine there is a pipeline to find candidate parcels in the whole region, with a human decision in the
middle. Every step is started by hand, from the command line or from a local app:

```powershell
.venv/Scripts/python.exe -m parcelopt scout extract          # dated snapshot: plan zones, cadastre, Agency T, Agency Q (~3 min)
.venv/Scripts/python.exe -m parcelopt scout history-import   # historical Agency P parcel geometries (independent archive)
.venv/Scripts/python.exe -m parcelopt scout history-status   # recorded dates, versions and imports
.venv/Scripts/python.exe -m parcelopt scout history-export --date 2016-12-31  # observed RD GeoJSON + shape profiles
.venv/Scripts/python.exe -m parcelopt scout analyse          # parameters of every parcel (~30 s)
.venv/Scripts/python.exe -m parcelopt scout rank --top 30    # shortlist with an explanation per parcel
.venv/Scripts/python.exe -m parcelopt scout app              # local review app: map, shortlist, parcel card, decisions
.venv/Scripts/python.exe -m parcelopt scout decide C4399 approve --reason "..." --kavel-type standaard --n 2-5
.venv/Scripts/python.exe -m parcelopt scout quick C4399      # quick machine run on the snapshot data
.venv/Scripts/python.exe -m parcelopt scout launch C4399     # branch c4399-example_district + full machine run, local commit
.venv/Scripts/python.exe -m parcelopt scout publish snapshot --confirm   # latest snapshot as a GitHub release
```

- The region is defined in `parcelopt/regions/<region>/region.json`. For Example District Example City: the official plan GML, the
  development zone where art. 13 applies, and what each plan zone allows (kavel types, roodkavel, warnings).
- The data store lives outside git, in `../parcelopt-data/<region>/` (or `PARCELOPT_DATA`). It holds the dated
  `snapshots/`, `pipeline.sqlite` (parameters, decisions with history, manual fields, runs, jobs, notes) and the
  separate `historical/` archive of cadastral versions and original Agency P deliveries. The app's **Evolution** tab
  draws observed outlines by date, yearly geometric changes, and each parcel's previous shapes, area and successors.
  It uses the current plan boundary as a fixed geographic study area. Older parcels that have disappeared may be
  absent from Agency P's initial delivery: early maps are explicitly partial. Shape measures are cartographic estimates.
  Historical source ZIPs, the polygon archive and yearly exports are published as dated GitHub release assets
  (`history-<region>-<date>`), instead of adding large generated datasets to Git history.
- The app's **Insights** tab analyses observed geometric splits: yearly recorded events, sizes of distinct child parcels,
  balance of division, compactness before/after and case-level drill-down into Evolution. The default comparison uses
  full calendar years 2024–2025; 2016–2022 are fragmentary, 2023 starts in August, and 2026 is year-to-date.
  These are descriptive cadastral patterns, not approval rates, legal boundaries or an estimate of permitted homes.
- Parameters per parcel, by family:
  - **fit with the machine:** size, shape, access by street, driveway or unknown, frontages, water, carriageway inside;
  - **rules:** plan zones, kavel type allowed and how certain it is;
  - **potential:** upper bound of homes and margin, new homes;
  - **current use:** Agency T dwellings and buildings, years, construction;
  - **time and friction.**
- `scout diff <old> <new>` reports split or new parcels, new buildings and changed plan, rules or market versions.
- `scout ask C4399 "question"` (or the box in the app) asks opencode, with its default model, about a parcel and
  stores the answer as a note (`PARCELOPT_ASSISTANT_MODEL=provider/model` to choose another model).
- The agent skill `.claude/skills/region-scout/SKILL.md` describes how Claude Code works the pipeline with the user.

## Experimental development fields (Python API)

`parcelopt/field.py` separates a *development field* from the cadastral parts that
compose it. `suggest_neighbors(parts, selected_ref)` uses a spatial index to propose
parcels with a meaningful shared boundary; this is a geometric lead, **not** evidence
of joint planning rights. Each `FieldPart` carries its cadastral reference, source and
snapshot. A multi-parcel `DevelopmentField` also requires an explicit residential area
and the source of that area. It cannot be passed to the engine until the shared field
has been confirmed with a recorded evidence reference.

Once confirmed, `DevelopmentField.as_parcel(agency_q)` yields the union for the existing
engine; pass `development_field=field` in `Context.create` or `search_frontage` options.
Whole-field rule budgets then use the union, while the grid engine keeps residential
lots on the specified subarea. `search_frontage(..., red_fractions=(1.0, .7))` can
screen a lower red-zone fraction; the ordinary single-parcel default remains unchanged.
`engines/sidepath.py` adds one shared access route along a near-linear border between
housing and other land, regardless of parcel orientation or which side contains the
residential part. It divides successive plots and draws resident and visitor parking,
green, a water area meeting the assumed area budget, and the remaining farm polygon.
The field quick run compares grid and side-path options, retaining both margin- and
area-oriented side-path examples per home count. It is a bounded search, **not** a
global optimum or a complete Pareto frontier. More network topologies and full
multiobjective search remain separate milestones. Confirmation of a shared field records
the user's evidence; it is **not** an independent verification of a building permit.

The local app proposes neighboring cadastral parts from the selected snapshot. The
reviewer supplies a shared-field evidence reference, identifies the housing part(s) and
cites the source of that designation. These assumptions are versioned in the local
`pipeline.sqlite`; changing them creates a new field id without overwriting earlier
runs. A **Quick field study** then screens grid and shared-path layouts against the confirmed input
and draws the resulting geometry in the app. An independent spatial auditor checks
building/red-zone placement and building/road overlaps on the drawn candidate;
it also checks the *location and area* of side-path water and parking bays. Hydraulic
capacity/outlet, parking manoeuvres, productive use, emergency access and legal rights
remain **not verified**, not silently passed. An equivalent CLI call is
`python -m parcelopt scout quick --field <field-id>`.

## Way of working: one branch per parcel

`main` holds only the machine. Each parcel study lives on its own branch taken from `main`, named after the parcel:

```powershell
git switch main; git pull
git switch -c c4399-example_district
# analyse / optimise / present as above
git add projects/AMR04-C-4399; git commit -m "C4399: study"; git push -u origin c4399-example_district
```

Results go to `projects/<id>/` on the parcel branch: cached source data (`data/`), `site.json`, `results/` (all
optimised layouts, the selected proposals, GeoJSON plans), `presentation/` and `manifest.json` (inputs, code version,
market-model date). Fixes to the machine are made on `main` and then merged into the parcel branch.
The original C4396 study from which the machine was built (model_v2, in Spanish) is kept under the tag `c4396-study-v1`.

## Layout

```text
parcelopt/
  cli.py, project.py, search.py      command line, project folder, parallel search and proposal selection
  parcel.py, field.py, sources.py    parcel geometry, evidenced development fields and Agency P sources
  context.py, region.py              what an engine needs: local frame, side streets, water, region profile
  engines/grid.py                    homes on own sub-plots: any access side, corners, kavel types, two home types
  engines/strips.py, screening.py    full kavels in strips; level 1-2 screening
  engines/ceiling.py, economics.py   theoretical ceiling per number of homes; prices and costs
  market.py                          dated comparables and hedonic refit
  report/                            presentation template and generator
  scout/                             region pipeline: extract, features, rank, decide, quick, launch, diff, publish, app/
  regions/example_region/         the rules as data:
    region.json                        plan source, development zone and what each plan zone allows
    profile.json                       percentages per kavel type, FAR, annex tiers, parking, water storage
    rulebook.json                      rulebook (37 rules with source and evidence status)
    assumptions.json                   cost, design and market assumptions
    market/                            comparables_<date>.csv and the fitted model.json
tests/                               C4396 golden regression, synthetic parcels, kavel types, market, presentation
```

Dutch planning terms are kept where they are the legal names: kavel (standaard, landbouw, landschap), roodkavel
(the red building zone), BVO/GFA (gross floor area), GO (usable living area), BOPA (deviation permit), Agency Q.

## Tests

```powershell
.venv/Scripts/python.exe -m pytest tests/
```

They run offline on saved data (`tests/fixtures/`). The golden regression checks that the machine reproduces the
original C4396 study (tag `c4396-study-v1`).

## Known limits

- The kavel type is an input (it is not on the map); zones that restrict it are checked by hand against the plan.
- The price model covers all of Example District and has no location variable; comparables older than 90 days raise a warning.
- Strong L-shapes and parcels over ~6,000 m² that need an internal street network are out of scope.
- Large parcels (~5,000 m²) take around 20-25 minutes on 18 threads.
