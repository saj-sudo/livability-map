# livability-map

A free, global, explorable map that puts **projected climate hazard exposure** (five hazards:
dry heat, humid heat, riverine flood, coastal flood, water stress; one moderate scenario, 2050;
heat counts twice in the combined exposure, SPEC §13.47) beside **present-day wellbeing**
and a set of **life dimensions** you can weight yourself (jobs, transit, schools, LGBTQ+
presence, political lean, income mix, housing cost burden, healthcare, cost
of living, rent, travel time to healthcare and to a city, walking time to healthcare, internet
speed, relative wealth, armed conflict nearby, working water points, in about 83 European cities
how welcoming to immigrants and how safe at night residents say their city is, and in the US
natural hazard losses today (FEMA NRI), adults in fair or poor health (CDC PLACES) and the adult
incomes of children who grew up there (Opportunity Atlas: all families, and kids from low-income
families); racial composition is
shown per place as context, never weighted, SPEC §13.40) plus the **present-day
environment** (air quality, traffic and combustion pollution (NO2), tree cover, wildfire, drought
risk, heavy industry nearby) and everyday amenities nearby (groceries, pharmacies, clinics,
schools, parks), on H3 hexagons from about
1,770 km² on all land down to about 5 km² inside urban centres, built only from open-licensed
data.

LGBTQ+ presence is a proxy in the US: same-sex couple households per 1,000 households from the
Census ACS, by tract. In about 83 European cities it is a perception instead: the share of residents
who agree their city is a good place for gay or lesbian people (2023 survey, SPEC §13.48). The two
are different measures, labelled and ranked separately. LGBTQ+ protection (state and national policy) is not on the map yet; the
usable sources are waiting on permission from their publishers (SPEC §20.6).

It does **not** recommend where to live. It shows evidence, shows its sources, and shows its
gaps. Every number on the map is traceable to a dataset, a vintage and a license. Missing data
renders as missing, never as zero.

**Status (2026-11-14):** the pipeline runs end to end on real data on a laptop, and the map app
runs locally against its output. Release safety (validate gate, content-addressed publish, CSP,
e2e) and hardening are done (SPEC §13.39-45). The map is not deployed yet: publishing to Cloudflare R2 /
Pages needs credentials in `.env` (see [`docs/manual-steps.md`](docs/manual-steps.md)).

The current build has H3 res 4 and 5 on all land, res 6 across the US, EU, UK, EFTA and urban
clusters, and res 7 inside urban centres, with 29 dimensions (4 hazards, wellbeing, 19 life
dimensions, 5 environment layers) in three tile archives (`hexes` 191 MB, `hexes_nbhd` 264 MB,
`hexes_city` 152 MB). Heavy industry nearby, humid heat (the fifth hazard), NO2, everyday
amenities, the two EU city survey layers and the two Opportunity Atlas layers were added after
that build, making 37 dimensions (5 hazards, wellbeing, 24 life, 7 environment). Several
inputs wait on a manual download, and until they arrive these layers
are empty or coarser than designed:

- **Political lean** (MIT Election Lab county returns): empty. It has no other source.
- **Rent in the US** (HUD Fair Market Rents): empty in the US. Germany, the Netherlands and
  Australia are populated from their national statistics offices.
- **Regional wellbeing** (Global Data Lab Subnational HDI): wellbeing falls back to the national
  World Happiness Report value wherever that report has one.
- **Adults in fair or poor health** (CDC PLACES, US tracts): empty until the CSV is saved by hand;
  FEMA NRI and PLACES also need a first-hand licence check before `publish` includes them.
- **Heavy industry nearby** (Climate TRACE sector downloads, optionally GEM plants), **NO2**
  (an Earth Engine export) and **everyday amenities** (an Overture extract): empty until the files
  are saved and checked (`docs/manual-steps.md` items 15, 18-20).
- **EU cities survey** (Eurostat QoL in European cities + GISCO city boundaries): `immig`, `safe`
  and the EU part of LGBTQ+ presence are empty until both files are saved (item 21).
- **Kids' adult income** (Opportunity Atlas, both measures): empty until the tract CSV is saved
  (item 22).

See [`SPEC.md`](SPEC.md) for the full spec; section numbers below refer to it.

## Why this and not something that exists

Global future-climate maps (Probable Futures, Climate Impact Explorer, Aqueduct) carry no
wellbeing and no weighting. Weighted "where should I live" tools (Movemap, Dwellics, WhereNext)
use present-day climate only. US climate-plus-social tools (FEMA NRI, Climate Vulnerability
Index) are framed as "who needs help", not "where would I live", and are politically fragile.
The only global hybrid, AlphaGeo, is proprietary and enterprise-priced. Details in SPEC §18.

## Architecture (SPEC §5)

```
  OPEN DATA SOURCES  (fetched once per refresh, cached under data/raw/, never committed)

  HAZARD (raster / vector)                 WELLBEING + LIFE DIMENSIONS (tabular + polygons)   REFERENCE
  - WB CCKP CMIP6 hd35: hot days > 35C     - Global Data Lab Subnational HDI (admin1)         - geoBoundaries CGAZ admin0 + admin1
  - WB CCKP CMIP6 hi35: heat index > 35C   - World Happiness Report ladder (national)         - Natural Earth 10m land polygons
  - WRI Aqueduct Floods riverine 1-in-100  - World Bank GSAP poverty (admin1)                 - JRC GHSL GHS-POP 1 km
  - WRI Aqueduct Floods coastal 1-in-100   - OECD Regional Well-Being (TL2), ILOSTAT (nat.)   - JRC GHSL GHS-SMOD 1 km (urban)
  - WRI Aqueduct 4.0 future water stress   - US: Census ACS, MEDSL, EPA SLD, Urban Inst., HRSA
                                           - EU: Eurostat 1 km census grid; England: IoD 2025 (LSOA)
                                           - DE Zensus, NL CBS, FR IRIS, CA DAs, AU SA2 (§13.35)
                                           - EU cities: QoL perception survey on GISCO city polygons
                                           - hex-level: MAP travel times, ACAG PM2.5, tree cover, Ookla,
                                             GFED5 fire, Meta RWI, UCDP, WPdx, Climate TRACE + GEM
                                             plants, Sentinel-5P NO2, Overture places;
                                             US tracts: FEMA NRI, CDC PLACES, Opportunity Atlas
        |                                          |                                                |
        v                                          v                                                v
  +--------------------------------------------------------------------------------------------------------+
  |               pipeline/  (Python CLI:  python -m pipeline [--fixtures] [--res 6] [--bbox ...] <stage>)  |
  |                                                                                                        |
  |  fetch     download + sha256 each source per pipeline/sources.yaml -> data/raw/<id>/                  |
  |            manual sources (registration, browser-only) are checked for presence, recipe printed       |
  |  urban     GHS-SMOD classes -> urban centre / cluster polygons with ids -> data/interim/urban.parquet |
  |  grid      resolution plan (pipeline/resolution_plan.yaml, §9.1): res 4 + 5 from Natural Earth land,  |
  |            res 6 = children of res-5 cells in US/EU/UK/EFTA or touching urban clusters, res 7 =       |
  |            children inside urban centres -> data/interim/hexes_r{res}.parquet (one per resolution)   |
  |  pop       GHSL 1 km -> sum per hex -> population, inhabited flag (pop >= POP_MIN)                    |
  |  admin     hex centroid -> geoBoundaries admin0/admin1 -> iso_a2, admin1_id, admin1_name              |
  |  hazards   for each raster: windowed read of the hexes' cells -> aggregate per hex (§8.1)            |
  |            -> per-hazard 0-100 percentile score + *_ok flag (res 6/7 ranked against res 5, §13.32)    |
  |  dims      prep/<source>.py turns each raw source into a joinable layer; for each dimension in       |
  |            dimensions.yaml run its joiners (§20.3): polygon_centroid | iso_lookup |                   |
  |            area_weighted_overlay | raster_mean | point_mean | point_radius; single-country domains   |
  |            fill only their own country's hexes (§13.45)                                               |
  |            -> {id}_raw, {id}_res (hex|grid|basin|admin1|county|tract|area|city|national|none)        |
  |  score     exposure = mean(available hazard scores), coverage = count(*_ok) 0-5,                      |
  |            dry and humid heat are separate hazards, so heat counts twice (§13.47)                     |
  |            {id}_score = percentile within the dimension's coverage domain (§8.2, §20.4)               |
  |            wb_score, bivar class 1-9 (§8.4); res 6/7 use res-5 distributions (§13.32)                |
  |  export    data/out/hexes_r{res}.parquet (+ ref on refined parents) + manifest.json with the plan    |
  |  tiles     python tiler (tippecanoe optional), one archive per plan archive, zooms from the manifest: |
  |            hexes.pmtiles (hex4 z2-4, slim at z2; hex5 z5-7, overzoomed) + hexes_nbhd.pmtiles (hex6     |
  |            z8-9) + hexes_city.pmtiles (hex7 z10-11), where built (§9.1, §13.18, §13.33)               |
  |  validate  archives match the manifest and are fresh; no hazard / dimension came out empty;           |
  |            no coverage drop > 5% against the live build (§13.39); publish runs it again               |
  |  publish   local: every archive + manifest.json -> web/public/data. r2 (boto3, .env): real            |
  |            whole-world builds only; archives under content-addressed keys (immutable),                |
  |            range + CORS check, then manifest.json switched last (§13.24, §13.39)                      |
  +-----------------------------------------------+--------------------------------------------------------+
                                                  |  static files only
                                                  v
  +----------------------------------------+    range      +------------------------------------------+
  |  web/  Next.js 16 static export        | <--requests-- |  Cloudflare R2 (public, custom domain)   |
  |  on Cloudflare Pages                   |               |  <archive>.<sha12>.pmtiles (immutable)   |
  |  MapLibre GL JS v6 + pmtiles protocol  |               |  manifest.json (no-cache, switched last) |
  |  one source per archive; refined       |               |  (basemap: OpenFreeMap, §13.5)           |
  |  parents (ref) hidden under finer hexes|               +------------------------------------------+
  |  views: exposure | per hazard |        |
  |   bivariate | wellbeing | priorities   |
  |  presets + sliders (§20.5), legend,    |
  |  click -> inspector (feature props)    |
  |  URL state  ?lat&lng&z&view&w=         |
  |  /methodology rendered from manifest   |
  +----------------------------------------+
```

## Quickstart (pipeline, fixture world)

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --locked --extra dev               # exact versions from uv.lock
uv run python -m pipeline --help
uv run python -m pipeline --fixtures all   # synthetic 4x4 degree world, runs in seconds
uv run pytest
uv run ruff check .
```

`--fixtures` generates a deterministic synthetic region under `pipeline/fixtures/data/` (two
countries, five admin1 regions, four towns, a desert, a coast, an island) and runs every
implemented stage against it, printing the SPEC §8.5 counts and spot checks. Real data never
enters the repo.

## MCP server (read-only, local)

An assistant can read a finished build through a small read-only MCP server that runs beside it:
`uv run --extra mcp python -m pipeline.mcp_server [--fixtures]` (place profile, compare places, list dimensions,
methodology, and a ranking on your own weights or a preset; every value keeps its resolution tag and source). Setup for Claude Code and Desktop: `docs/mcp.md`.

## Web app

```bash
uv run python -m pipeline --fixtures --res 4 all   # publishes fixture tiles to web/public/data/
cd web && npm install && npm run dev               # http://localhost:3000
npm test && npm run lint && npm run build           # vitest, eslint, static export to web/out/
npm run deploy                                     # Cloudflare Pages via wrangler (needs .env, see docs/deploy.md)
```

## Running on real data (laptop)

1. Confirm each source in `pipeline/sources.yaml` first-hand and log it in SPEC §15. The
   `fetch` stage refuses any source whose license or URL is still `VERIFY`.
2. Some sources need a person: the registration, browser-check and permission items in
   [`docs/manual-steps.md`](docs/manual-steps.md) (Global Data Lab SHDI, HUD Fair Market Rents,
   MIT Election Lab county returns, CDC PLACES, among others). Aqueduct Floods now download
   directly (SPEC §13.19); [`docs/gee-export.md`](docs/gee-export.md) is the fallback recipe.
3. `python -m pipeline fetch` then `python -m pipeline --res 4 all` for a first global pass
   (about 35 minutes and 6 GB of RAM on a laptop); use `--bbox minlng,minlat,maxlng,maxlat` to
   iterate on a region (Dhaka, Phoenix, Reykjavik, the Sahel are the spot checks; bbox runs get
   their own `data/interim/bbox_*/` directories).
4. Global 1 km rasters are tens of GB and need laptop RAM; GitHub Actions only runs lint and
   tests on fixtures.

## Repo layout

```
SPEC.md                 the spec; build prompts cite its section numbers
pipeline/               Python pipeline package (python -m pipeline <stage>)
  sources.yaml          every dataset: url, format, license, vintage, attribution (§6.2)
  dimensions.yaml       everything a person can weight, with joiners (§20.2)
  stages/               fetch urban grid pop admin hazards dims score export tiles validate publish
  prep/                 one loader per real source -> the columns dimensions.yaml names
  joiners/              polygon_centroid iso_lookup area_weighted_overlay raster_mean point_mean
                        point_radius (§20.3)
  crosswalks/           manual OECD TL2 -> geoBoundaries ADM1 overrides (§13.21)
  h3util.py             polygon -> cells, raster -> H3 aggregation (rasterize + bincount)
  scoring.py            percentile / min-max / bivariate class (§8)
  tiler.py              pure-Python PMTiles builder (§13.18)
  manifest.py           manifest.json (§6.3)
  fixtures/             synthetic world generator and fixture sources.yaml (§11.1)
tests/                  pytest, runs on fixtures only
docs/                   manual steps, deploy and rollback, source candidates, GEE fallback, screenshots
web/                    Next.js 16 static export: MapLibre map, inspector, priorities, /methodology, /about
data/                   gitignored raw / interim / out; data/raw/CHECKSUMS is committed
```

## Licensing

Non-commercial for the foreseeable future (SPEC §13.13). Most sources are CC BY 4.0, public
domain, ODC-BY, CC0 or an open reuse licence from a public publisher (UK OGL, Etalab, Statistics
Canada, dl-de/by, Eurostat, OECD). The exceptions, which the manifest and `/methodology` state plainly:

- Global Data Lab SHDI: free with citation, non-commercial only.
- Ookla open data (internet speed): CC BY-NC-SA 4.0, so the derived `net_*` attributes are
  redistributed under the same licence.
- Meta Data for Good Relative Wealth Index (relative wealth): CC BY-NC 4.0.
- WPdx+ water points: recorded as CC BY-SA 4.0 and labelled share-alike, pending the publisher's
  confirmation (see [`docs/manual-steps.md`](docs/manual-steps.md)).

Sources with non-redistributable terms (Walk Score, Cook PVI, NHGIS, IPUMS, GreatSchools, Numbeo,
SEDA without permission) are excluded.

Code: MIT, see [`LICENSE`](LICENSE); the repository is public (SPEC §13.43). The MIT licence
covers the code in this repository only; data derived from the sources keeps each source's
terms, listed per source in `pipeline/sources.yaml`. Raw downloads are never committed, and the
private raw-input mirror (SPEC §13.42) is for rebuilding, not redistribution.
