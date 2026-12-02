# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A global climate-livability map: projected climate hazard exposure (5 hazards, one scenario, 2050)
beside present-day wellbeing and user-weighted "life dimensions" on H3 hexes, built only from
open-licensed data. `SPEC.md` is the source of truth; build prompts and code comments cite its
section numbers (§5 architecture, §6 data model, §8 scoring, §13 decisions, §15 verification log,
§16 session plan, §20 life dimensions). Read it before changing anything structural, and update the
§5 ASCII diagram (mirrored in `README.md`) in the same change when the pipeline shape changes.

Two-language repo: `pipeline/` (Python 3.11+, Sessions 1-5) and `web/` (TypeScript, Sessions 6-7).
Status (2026-09-24): every stage and the map app run end to end on real data at H3 res 4 and 5
everywhere, res 6 across the US/EU/UK/EFTA and urban clusters, res 7 inside urban centres (Session
8, three PMTiles archives: hexes 191 MB, hexes_nbhd 264 MB, hexes_city 152 MB), with 29 dimensions
(4 hazard, 1 wellbeing, 19 life, 5 env) incl. the Eurostat 1 km grid and England IoD 2025.
Humid heat (`humid`, CCKP `hi35`, `verified: search`) is a fifth hazard beside dry heat, so heat
counts twice in `exposure` and `coverage` runs 0-5 (SPEC §13.47); fixture world VERSION 16.
Country small-area / grid sources for DE, NL, FR, CA and AU are wired too (SPEC §13.35).
US tract layers from FEMA NRI (`nri`) and CDC PLACES (`phealth`) are wired but `verified: search`
until fetched first-hand (SPEC §13.38; PLACES is a manual download).
Release safety (2026-10-19, SPEC §13.39-43): code-aware stage caches, a `validate` gate,
content-addressed R2 publish, a per-page CSP, a Playwright e2e job, race as context only, a
private raw-input mirror, and the public-repo / MIT decision. The first run after §13.39
rebuilds every stage once (new fingerprints).
Hardening (2026-11-11, SPEC §13.44): atomic output writes, a `min_nonnull` guard on mostly-empty
sources in `dims`, lazy per-dimension layers and array accumulators / chunked point joiners (memory
gain unproven until a res-6 `dims` run on the laptop), per-dimension crash resume, the NRI cross-check
tool (`pipeline/nri_check.py`), and tests for `rawfiles`, `timing` and the GSAP / SHDI loaders. The first
real run after §13.44 rebuilds every stage once more.
Review pass (2026-11-14, SPEC §13.45): single-country joiner domains stay in their country
(`Settings.domain_countries`), prep and unzip caches keyed on what they read, tie-safe terciles,
inhabited min-max bounds, `point_density` removed; Climate TRACE `industry` env layer (§13.46,
manual download, `verified: search`), NO2 `no2`, Overture `amen` and GEM plants in `industry`
(§13.49, all manual and `verified: search`); web UX honesty fixes (match vs rank labels,
selection reducer `lib/selection.ts`, compare picking banner, a11y, plain-language /methodology).
Design redesign (2026-11-19, SPEC §13.50, `docs/design-redesign-plan.md`): the default view is one
variable (`exp`, combined exposure); bivariate is one step in and gives no wellbeing colour to a
hex whose wellbeing is a national figure (ochre exposure-only steps, basemap country borders drawn
above the hexes); two doors ("Climate in 2050" / "What matters to you"); the place panel leads
with at most five lines (`lib/lead.ts`) and names the priorities fit as a band (`fitBand`); docked
rails, a plate title, a docked key, a scale bar and our own basemap style (`lib/basemap.ts`); a
share card; old links keep their meaning (a position without `view=` is `bivar`). Not yet checked
on real data (manual-steps item 23).
Outstanding: the R2/Pages publish (needs `.env` credentials and the private raw bucket) and the
manual downloads and first-hand checks in `docs/manual-steps.md` (GDL SHDI, MEDSL county returns, HUD
FMR workbook, CDC PLACES, Climate TRACE, the CCKP hi35 check, the NO2 Earth Engine export, the
Overture extract, the EU cities survey + GISCO boundaries, the Opportunity Atlas; GEM optional). SPEC §13 records the
decisions taken; open, unscheduled work is the "Next steps" list in SPEC §16. A full res-6/7
rebuild takes ~8 hours.

Manual steps only Saj can do (registrations, browser-only downloads, credentials, permission
requests) live in `docs/manual-steps.md`: add an item there whenever a session hits one, and move
it to Done when it is handled.

## Commands

```bash
uv sync --locked --extra dev                     # setup with the exact versions in uv.lock (Python 3.11+, uv)
uv run python -m pipeline --fixtures --res 4 all # full pipeline on the synthetic fixture world
uv run python -m pipeline --fixtures grid        # one stage; global options go BEFORE the stage name
uv run python -m pipeline --fixtures sanity      # SPEC §8.5 counts and spot checks
uv run pytest                                    # all tests (fixtures only, ~4 min in the cloud container)
uv run pytest tests/test_joiners.py -k overlay   # one test
uv run ruff check .                              # lint (line length 100, E501 ignored)
uv run python -m pipeline.fixtures.make_fixtures # regenerate fixtures (also happens lazily)
uv run python -m pipeline --res 4 all            # real data: fetch -> ... -> tiles -> publish (~35 min, 6 GB RAM)
uv run python -m pipeline --res 4 --bbox 89.5,23,91.5,25 hazards   # subregion run (own interim/out dirs)
uv run python -m pipeline --res 5 dims --only care --only net     # add layers without redoing the tract overlays
uv run python -m pipeline urban                                  # GHS-SMOD -> urban centre/cluster polygons
uv run python -m pipeline --res 6 --res 7 grid                   # derived resolutions from the plan (needs res 5 + urban)
uv run python -m pipeline tiles --archive hexes_nbhd             # one archive of the resolution plan
uv run python -m pipeline mirror                                 # copy recorded raw files to the private R2 raw mirror (§13.42)
uv run python -m pipeline.nri_check --fixtures --res 4         # NRI cross-check table (after a build with `nri`)
uv run python -m pipeline --fixtures --res 4 validate              # release gate without uploading (--release, --max-drop)
uv run python -m pipeline --fixtures --res 4 publish --target local  # -> web/public/data/
uv run --extra mcp python -m pipeline.mcp_server --fixtures   # read-only MCP server over a build (docs/mcp.md, SPEC §13.51)
cd web && npm run dev | npm test | npm run lint | npm run build | npm run deploy
cd web && npm run build && node scripts/headers.mjs out && npm run e2e   # Playwright smoke test (needs a fixture publish --target local)
```

On this laptop `uv` lives in `~/.local/bin` (Git Bash: `export PATH="$HOME/.local/bin:$PATH"`)
and every script that writes repo files must use UTF-8 explicitly (`PYTHONUTF8=1`); the pipeline
code does.

CLI options (`--fixtures`, `--res`, `--bbox minlng,minlat,maxlng,maxlat`, `--force`) are typer
callback options and must precede the stage name. `--res` picks resolutions from the plan
(default: all of them). `all` runs stages in order and stops cleanly
at the first stage that is still planned (the `PLANNED` dict in `pipeline/stages/__init__.py`
maps stage to session; empty today).

## Environment constraint

The Claude Code cloud container blocks outbound HTTPS except to package registries and GitHub.
Real data sources cannot be fetched or verified first-hand here. Develop against the fixture world
(`--fixtures`); real fetches and the global build run on Saj's laptop. Every §15 entry marked
`search` still needs first-hand confirmation before `verified: confirmed` is set in
`pipeline/sources.yaml`.

## Architecture (the parts that span files)

**Settings flow.** `pipeline/__main__.py` builds one `config.Settings` and passes it to every
stage. Paths depend on `fixtures`: real runs use `data/{raw,interim,out}` and
`pipeline/sources.yaml`; fixture runs use `pipeline/fixtures/_run/` and
`pipeline/fixtures/sources.yaml`. Fixture sources reuse the real source ids
(`natural_earth_land`, `ghsl_pop`, `geoboundaries_adm0/1`, `cckp_hd35`, ...) so stages and
`dimensions.yaml` work unchanged in both modes.

**Resolution plan** (`pipeline/resolution_plan.yaml`, fixtures: `pipeline/fixtures/resolution_plan.yaml`,
`resplan.py`, SPEC §9.1, §13.31-34). `land` entries (res 4, 5) cover every land cell; `children`
entries (res 6: US/EU/UK/EFTA or near urban clusters; res 7: urban centres) are H3 children of
matching parents from `urban.parquet` (the `urban` stage, GHS-SMOD) and adm0. Each entry names its
zooms and PMTiles archive (`hexes`, `hexes_nbhd`, `hexes_city`); the tiler and web read them via the manifest.
Derived resolutions are scored against res-5 distributions (`reference.py`); `export` sets `ref`
on refined parents so the web hides them under the finer layer. Raster aggregation takes a cell
set (`h3util.CellSet`) so derived resolutions cost what their cells cost.

**Stage contract.** Each `pipeline/stages/<name>.py` exposes `run(settings)`. Stages write one
parquet per resolution (`hexes_r{res}.parquet` from `grid`; `pop_r{res}`, `admin_r{res}`,
`hazards_r{res}`, `dims_r{res}`, `score_r{res}`) keyed on `h3`, and `sanity.load_merged` joins
whatever exists. Idempotency is via `stage_cache.is_fresh/record` (a `.meta.json` sidecar
fingerprinting inputs + params + code: the AST digest of the stage module and every `pipeline`
module it imports, incl. lazily registered prep loaders, docstrings and comments ignored, §13.39);
`--force` bypasses it. `dims` keeps one fingerprint per dimension and recomputes only stale ones.
Every output file is written through `stage_cache.atomic_path` (temp file, then rename; a plain
`to_parquet(out)` would leave a torn file after a crash). `dims` loads prepared layers lazily through
`LayerStore`, frees each after its last dimension, and `check_nonnull` stops the run when a layer is
empty or a joiner field is under 10% filled (override with `min_nonnull:` on the source). Each finished
dimension is also checkpointed to `dims_r{res}.parts/`, so a crashed run resumes instead of restarting.
`--bbox` runs write to `interim/bbox_*/` and `out/bbox_*/`; `Settings.cache_dir` (extracted
archives, prepared layers) is shared. `timing.timed` wraps every stage (`timings.json`).

**Prep layer.** `pipeline/prep/<source>.py` turns one raw source into the joinable table whose
columns `dimensions.yaml` names (`LOADERS` in `prep/__init__.py`, cached as (Geo)Parquet under
`interim/prep/`, `PREP_VERSION` invalidates). Fixture sources pass through unchanged, so fixture
files carry the final column names. A missing real download is skipped with its recipe printed
and the next joiner (e.g. WHR for SHDI) takes over.

**Scores, export, tiles, publish.** `scoring.py` (midrank percentile per domain, min-max within
source, bivariate class); `hazards` scores itself, `score` does composites and life dims;
`export` writes `data/out/hexes_r{res}.parquet` + `manifest.json` (`manifest.py`, §6.3);
`tiles` uses `tiler.py` (pure Python, hex4 z2-4 slim at z2, hex5 z5-7; tippecanoe optional);
`validate` (between `tiles` and `publish`, and re-run inside `publish`) checks archive sha256 and
freshness, empty hazards / dimensions and coverage drops against the live build (§13.39);
`publish` targets `local` (web/public/data) or `r2` (boto3, `.env`) and refuses sources whose
`verified` is not `confirmed` (only sources actually used count). R2 gets real whole-world builds
only, archives under content-addressed keys, `manifest.json` switched last; `npm run deploy`
builds the web app against that live manifest (`LIVABILITY_MANIFEST`).

**Registries.** `pipeline/registry.py` loads `sources.yaml` (one entry per dataset; `access` is
`direct | manual | fixture`; `verified` is `confirmed | search | none`) and `dimensions.yaml`
(everything a person can weight, incl. hazards and wellbeing; `kind` is `score | signed |
composition`; each has ordered `joiners`). `fetch` refuses any source whose `license` or direct
`url` is `VERIFY` (invariant 4). With `R2_RAW_BUCKET` set, `fetch` restores any file with a recorded checksum from the private raw
mirror (`pipeline/mirror.py`, keyed by sha256) before going upstream; `mirror` uploads them.
Checksum helpers live in `pipeline/checksums.py` and `.env` reading in `pipeline/envfile.py`
(leaf modules, so stage code fingerprints do not depend on fetch or publish code).
`manual` sources (Aqueduct Floods via Earth Engine, see
`docs/gee-export.md`; GDL SHDI via registration; HUD FMR because huduser.gov's WAF answers
non-browser clients with an empty 202) are checked for presence, not downloaded. A present file
with no CHECKSUMS entry is recorded, not re-downloaded; an empty body is an error.

**Raster to H3.** `pipeline/h3util.aggregate_raster` rasterizes hex ids into each raster window
and groups pixels with `np.bincount` (exact sums/means/fraction-above). h3ronpy was evaluated and
rejected because it samples at cell centres rather than aggregating pixels (§15.11). Rasters
coarser than the hex (0.25° CCKP) use `sample_at_centroids` instead. Rasters must already be
EPSG:4326.

**Joiners** (`pipeline/joiners/`): `polygon_centroid`, `iso_lookup`, `area_weighted_overlay`
(population-weighted via `weight_field`, equal-area CRS 6933, `min_coverage` guard),
and the hex-level pair `raster_mean` (tag `hex`; `decimate` block-averages 100 m
rasters to 1 km first, `sample: centroid` for rasters coarser than the hex) and `point_mean`
(weighted mean of points per hex) and `point_radius` (mean or sum of points within a radius of
the centre; `domain_by_country` ranks such values within each country; `per_km2` turns a sum
into a density). `raster_mean` `sample: auto` averages where a hex covers two or more pixels and
samples the centroid where it is smaller (§13.49). A source's `also_uses:` lists optional
companions whose files count only when present (GEM inside Climate TRACE). All return a Series aligned to the hexes index with NaN for
missing, never 0. The `dims` stage drives them from `dimensions.yaml`; raster sources reach it
through `prep.load_raster` (`RASTER_LOADERS` in `prep/__init__.py` build NetCDF / multi-file
sources into one GeoTIFF under `interim/prep/`). Resolution tags: `hex`, `grid` (Eurostat 1 km
census cells), `basin`, `admin1`, `county`, `tract`, `area` (small areas outside the US, England
LSOA), `city` (a whole city's survey figure, EU QoL survey, §13.48), `national`, `none`; dimension groups: `hazard`, `wellbeing`, `life`, `env`
(present-day environment, never part of `exposure`, SPEC §13.28).

**Fixture world** (`pipeline/fixtures/make_fixtures.py`, VERSION 20): a 4°x4° synthetic region
(countries XKA/XKB with user-assigned ISO2 `XA`/`XB` via `Settings.iso_overrides`; the US-like
stand-ins sit in XB and the UK/EU ones in XA, `make_fixtures.apply` sets both overrides, five admin1
regions, four towns, a zero-population desert, a coast, an island), heat/flood/water-stress
inputs, tabular wellbeing, and stand-ins for every life-dimension source (GSAP, OECD TL2,
ILOSTAT, ACS-like tracts, SLD block groups, districts, counties, BEA-like states, ICP / WDI
price levels, HUD-like rents) and rasters / point sets for the hex-level layers (travel time,
PM2.5, 0.002° tree cover, 0.25° burned area, Ookla-like speed points). Regeneration is
content-deterministic; bump `VERSION` when the world changes (a regenerated fixture file is
re-copied by `fetch` even when `_run/` has an older copy). Tests get a temp run dir from
`tests/conftest.py`.

**Web** (`web/`, Next.js 16 static export): `src/lib/` holds pure, vitest-covered logic (URL
state, MapLibre expressions incl. the §20.5 composite, layer stack, palette per theme, inspector
model, `chart.ts` as the TypeScript twin of the match expression, tooltip, summary, compare,
search ranking, sheet snaps, theme and intro flags, the place panel's lead lines `lead.ts`, the
plate title `plate.ts`, the share card `share.ts`, the basemap style `basemap.ts` and its ground
colours `ground.ts`; `colorMath.ts` is test support for the palette guards); components are thin.
View ids (`VIEWS` in `lib/url.ts`) are append-only like the `w=` order, and `view=` is always written. `page.tsx` reads
`public/data/manifest.json` at build time. MapLibre v6 needs `setWorkerUrl("/maplibre-gl-worker.mjs")`;
`scripts/copy-worker.mjs` copies the worker and its shared chunk into `public/` before dev/build.
The map container needs an explicit size (MapLibre's CSS overrides `position`). Design tokens are
CSS variables in `globals.css` exposed to Tailwind via `@theme inline`; `data-theme` on `<html>`
(set before paint by `THEME_BOOT_SCRIPT`, remembered in localStorage) swaps them, and the map swaps
between our two basemap styles with `setStyle(style, { transformStyle })` so the hex source and layers survive
(hexes are inserted before the `country-top` layer: above every basemap line, below its labels)
(the hatch image is re-added on `styleimagemissing`). Fonts come from `@fontsource-variable`
packages, so no request leaves the origin. `MapView` registers map handlers once and reads state
and callbacks through refs. Place search reads `public/gazetteer.json` (committed; rebuild with
`uv run python web/scripts/build_gazetteer.py` after `python -m pipeline fetch --only
natural_earth_places`). Below 640px the panels live in a bottom sheet whose peek carries the two doors and the one-line key.
The root font size is 15px, so Tailwind's `h-11` is 41px: write `[44px]` for touch targets. Composition dimensions
(race) are context only: no slider, never in the composite (`weightable()`, SPEC §13.40). Map
failure states (no WebGL 2, basemap down -> plain background style, unreachable archive) live in
`lib/mapHealth.ts`; hex layers go in on `style.load`, not `load` (§13.41). `scripts/headers.mjs`
writes `out/_headers` with a per-page hash CSP (deploy runs it); `scripts/serve.mjs` serves `out/`
with those headers and Range support for `web/e2e/` (Playwright 1.56.1; the CI `e2e` job installs
its own browser; `e2e/redesign.spec.ts` holds the redesign's measures of success and the axe scan,
`@axe-core/playwright`). `scripts/serve.mjs` reads `out/_headers` once at start: restart it after a
rebuild or every page fails its CSP. The cloud container's Chromium has moved on (1243 in Nov 2026), so run e2e there
with `PW_CHROMIUM_PATH=/opt/pw-browsers/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell`. Playwright screenshots go under
`.playwright-mcp/` (ignored).

## Rules that are easy to break

- Missing data is never 0: hazard/dimension values stay NaN with `_ok = false` / `_res = none`.
  The one documented exception is `population` (a count) in the `pop` stage.
- Keep tile attribute names short (they ship in every vector tile) and follow §6.1 naming:
  `{id}_raw / {id}_score / {id}_res`, `{id}_lean` for signed, `{id}_w/b/h/a/o/maj` for composition.
- Never percentile a US-only value against the world; scoring domains are per joiner (§20.4), and a
  joiner whose domain is one country (`config.DOMAIN_COUNTRIES`) only fills that country's hexes
  (§13.45). A new single-country domain needs an entry there and in `make_fixtures.DOMAIN_COUNTRIES`.
- No paid or non-redistributable data (Walk Score, Cook PVI, NHGIS, IPUMS, GreatSchools, Numbeo,
  SEDA without permission). SHDI is non-commercial only and the project is non-commercial (§13.13).
- `data/raw/`, `data/interim/`, `data/out/`, `pipeline/fixtures/{data,_run}/`, `web/public/data/`
  and `.env` are gitignored; only `data/raw/CHECKSUMS` is committed. GitHub Actions runs lint,
  tests, the fixture pipeline and the web build only; never data pulls.
- Bash on this laptop truncates commands beyond ~8k characters and `pytest | tail` hides pytest's
  exit code: write long files with the Write tool and check pytest's status before committing.
- Never hand-write this file from scratch; regenerate with `/init` and edit, and update it at the
  end of every session along with the §17 checkboxes in `SPEC.md`.
