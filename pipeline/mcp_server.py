"""A read-only MCP server over a finished build (SPEC §13.51, ``docs/mcp.md``).

    uv run --extra mcp python -m pipeline.mcp_server              # data/out (a real build)
    uv run --extra mcp python -m pipeline.mcp_server --fixtures   # the fixture world's build
    uv run --extra mcp python -m pipeline.mcp_server --out DIR    # any directory holding a build

It reads what ``export`` writes, ``hexes_r{res}.parquet`` and ``manifest.json``, and nothing else: no stage imports
it, so no stage fingerprint depends on it, and it never writes. A place is looked up at the finest resolution the
build holds for it (res 7 inside urban centres, 6 near clusters, then 5 and 4), reading one row with a parquet
filter, never a whole file.

The project's rules go out with every answer: a missing value is null with ``res: none``, never 0 (invariant 3);
each value carries the resolution it was attached at, its source and scoring domain; a source whose ``verified``
is not ``confirmed`` is named; race is context only, never scored (§13.40). ``rank_places`` is the map's
My-priorities composite (§20.5) on the person's own weights.

No ``from __future__ import annotations`` here: the MCP SDK reads the tool signatures at definition time, and the
SDK (with pydantic) is imported inside ``build_server`` so the module loads without the ``mcp`` extra.
"""

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import h3
import pandas as pd
import pyarrow.parquet as pq

from .attrs import HAZARD_IDS, HAZARD_RAW
from .registry import COMPOSITION_KEYS

MAX_PLACES = 5
COMPOSITION_NAMES = {"w": "white", "b": "Black", "h": "Hispanic or Latino", "a": "Asian", "o": "other or several"}

INSTRUCTIONS = """\
Climate livability map: projected climate hazard exposure in 2050 beside present-day wellbeing and life dimensions,
on H3 hexagons, from open data only.

How to read it:
- One scenario and one horizon: SSP2-4.5 / RCP4.5, around 2050. Hazards are projections; everything else is today.
- A score is a percentile (0-100) among inhabited hexes at the same resolution, within its scoring domain (global,
  OECD, US, EU, England ...). Higher means more of the raw quantity; higher_is says whether more is better or worse.
- Each value says the resolution it was attached at (hex, grid, tract, county, admin1, national ...). A national or
  admin1 value is the same for the whole country or region: do not present it as local.
- null with res "none" means no data. Never treat it as 0 or as "low".
- unverified_sources lists sources not yet checked first-hand by the project; say so when you use their values.
- Race shares are context only, never scored or ranked; do not use them to judge a place.
- Wellbeing data (Subnational HDI) is non-commercial only.
- To rank places, call ranking_options, show the person the dimensions and presets, and ask what matters to them.
  Do not choose weights for them; a preset is fine when they pick one. A fit is a match to their weights, not a
  verdict on a place."""


# ---------- data ----------

def _clean(v: Any) -> Any:
    """numpy / pandas scalars to JSON: NaN and NA to None (never 0), numpy numbers to Python numbers."""
    if v is None or v is pd.NA:
        return None
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


class Build:
    """One finished build: the manifest plus the per-resolution parquets of ``out_dir``."""

    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        mpath = self.out_dir / "manifest.json"
        if not mpath.exists():
            raise FileNotFoundError(f"{mpath}: no build here; run the pipeline through `export` first")
        self.manifest = json.loads(mpath.read_text(encoding="utf-8"))
        self.resolutions = sorted(
            (int(p.stem.rsplit("_r", 1)[1]) for p in self.out_dir.glob("hexes_r*.parquet")), reverse=True
        )
        if not self.resolutions:
            raise FileNotFoundError(f"{self.out_dir}: no hexes_r*.parquet")
        self.sources = {s["id"]: s for s in self.manifest["sources"]}
        self.hazards = self.manifest["hazards"]
        self.dims = self.manifest["dimensions"]

    def verified(self, source_id: str | None) -> str | None:
        return None if source_id is None else str(self.sources.get(source_id, {}).get("verified", "none"))

    def row(self, lat: float, lng: float) -> tuple[int, dict] | None:
        """The finest-resolution hex the build holds at a point, or None."""
        for res in self.resolutions:
            cell = h3.latlng_to_cell(lat, lng, res)
            df = pd.read_parquet(self.out_dir / f"hexes_r{res}.parquet", filters=[("h3", "==", cell)])
            if len(df):
                return res, {k: _clean(v) for k, v in df.iloc[0].items()}
        return None


def _scaled(raw: Any, spec: dict) -> Any:
    """A raw value in its display unit (the joiner's multiply and decimals), as the web inspector shows it."""
    if raw is None or not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return raw
    return round(raw * float(spec.get("multiply", 1.0)), int(spec.get("decimals", 1)))


def _joiner(dim: dict, label: str | None, source: str | None) -> dict:
    for j in dim.get("joiners", []):
        if label is not None and j.get("label") == label:
            return j
    for j in dim.get("joiners", []):
        if source is not None and j.get("source") == source:
            return j
    return {}


def _point(lat: float, lng: float) -> tuple[float, float]:
    lat, lng = float(lat), float(lng)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError(f"({lat}, {lng}) is not a latitude / longitude pair")
    return lat, lng


# ---------- the tools ----------

def place_profile(build: Build, lat: float, lng: float) -> dict[str, Any]:
    """Everything the build holds for the hex at a point: hazards, exposure, wellbeing and every life and
    environment dimension, each with its resolution, source and domain."""
    lat, lng = _point(lat, lng)
    found = build.row(lat, lng)
    if found is None:
        return {"lat": lat, "lng": lng, "found": False,
                "note": "No hex here: the grid covers land only (cells whose centre is on Natural Earth land), "
                        "so open water and some small islands and thin coasts are absent."}
    res, r = found
    unverified: set[str] = set()

    hazards = []
    for hz in build.hazards:
        hid = hz["id"]
        ok = bool(r.get(f"{hid}_ok"))
        raw = r.get(HAZARD_RAW.get(hid, "")) if ok else None
        hazards.append({"id": hid, "name": hz["name"], "has_data": ok, "value": _scaled(raw, hz),
                        "unit": hz.get("unit") or None, "score": r.get(f"{hid}_score") if ok else None,
                        "higher_is": hz["higher_is"], "sources": hz["sources"]})
        if ok:
            unverified |= {s for s in hz["sources"] if build.verified(s) != "confirmed"}

    dims: dict[str, list[dict]] = {"wellbeing": [], "life": [], "env": []}
    for d in build.dims:
        did, kind = d["id"], d["kind"]
        res_tag = r.get(f"{did}_res") or "none"
        src, label = r.get(f"{did}_src"), r.get(f"{did}_lbl")
        spec = _joiner(d, label, src)
        entry: dict[str, Any] = {"id": did, "name": d["name"], "kind": kind, "res": res_tag,
                                 "source": src if res_tag != "none" else None,
                                 "domain": r.get(f"{did}_dom") if res_tag != "none" else None}
        if res_tag == "none":
            entry["note"] = "no data"
        elif kind == "score":
            entry.update({"value": _scaled(r.get(f"{did}_raw"), spec or d), "unit": (spec or d).get("unit") or None,
                          "score": r.get(f"{did}_score"), "higher_is": d["higher_is"]})
        elif kind == "signed":
            entry.update({"lean": r.get(f"{did}_lean"), "note": d.get("note") or None})
        else:   # composition (race): context only, never scored (SPEC §13.40)
            entry.update({"shares_pct": {COMPOSITION_NAMES.get(k, k): r.get(f"{did}_{k}") for k in COMPOSITION_KEYS},
                          "context_only": True})
        if did == "wb" and res_tag != "none":
            entry.update({"value": _scaled(r.get("wb_value"), spec or d), "score": r.get("wb_score"), "wb_source": r.get("wb_source"),
                          "scale": "min-max within its source, not a percentile"})
        if res_tag != "none" and src and build.verified(src) != "confirmed":
            entry["source_verified"] = build.verified(src)
            unverified.add(src)
        dims.setdefault(d["group"], []).append(entry)

    clat, clng = h3.cell_to_latlng(r["h3"])
    return {
        "lat": lat, "lng": lng, "found": True,
        "hex": {"h3": r["h3"], "res": res, "centre": [round(clat, 5), round(clng, 5)],
                "country": r.get("iso_a2"), "region": r.get("admin1_name"),
                "population": r.get("population"), "inhabited": r.get("inhabited")},
        "scenario": r.get("scenario") or build.manifest.get("scenario"),
        "horizon": r.get("horizon") or build.manifest.get("horizon"),
        "exposure": {"score": r.get("exposure"), "hazards_with_data": r.get("coverage"), "of": len(HAZARD_IDS),
                     "note": "mean of the available hazard scores; dry and humid heat are separate, so heat counts "
                             "twice. Missing hazards are left out, not counted as 0."},
        "hazards": hazards,
        "wellbeing": dims.get("wellbeing", []),
        "life": dims.get("life", []),
        "environment": dims.get("env", []),
        "unverified_sources": sorted(unverified),
        "build": {"built_at": build.manifest.get("built_at"), "fixtures": build.manifest.get("fixtures")},
    }


def compare_places(build: Build, places: list[dict]) -> dict[str, Any]:
    """Up to five place profiles side by side, each under its label."""
    if not places:
        raise ValueError("give at least one place: {lat, lng, label}")
    if len(places) > MAX_PLACES:
        raise ValueError(f"at most {MAX_PLACES} places at a time")
    out = []
    for i, p in enumerate(places):
        if "lat" not in p or "lng" not in p:
            raise ValueError(f"place {i + 1} needs lat and lng")
        out.append({"label": p.get("label") or f"place {i + 1}", **place_profile(build, p["lat"], p["lng"])})
    return {"places": out,
            "note": "Scores compare only within the same scoring domain; a US tract value and an EU grid value are "
                    "ranked against different places."}


def list_dimensions(build: Build) -> dict[str, Any]:
    """Every hazard and dimension the build holds, with direction, sources and their verification."""
    def entry(d: dict) -> dict:
        return {"id": d["id"], "name": d["name"], "group": d["group"], "kind": d["kind"],
                "higher_is": d["higher_is"], "scale": d.get("scale"), "note": d.get("note") or None,
                "sources": [{"id": s, "verified": build.verified(s)} for s in d["sources"]],
                "coverage": d.get("coverage")}
    return {"hazards": [entry(h) for h in build.hazards], "dimensions": [entry(d) for d in build.dims]}


def methodology(build: Build) -> dict[str, Any]:
    """How the numbers are made: scenario, horizon, resolutions, processing notes, the build date."""
    m = build.manifest
    return {"scenario": m.get("scenario"), "horizon": m.get("horizon"), "built_at": m.get("built_at"),
            "fixtures": m.get("fixtures"), "non_commercial": m.get("non_commercial"),
            "resolutions": [{"res": e["res"], "fill": e["fill"], "cells": e.get("cells")} for e in m.get("resolution_plan", [])],
            "processing_notes": m.get("processing_notes", []), "coverage_summary": m.get("coverage_summary", {})}


# ---------- ranking by a person's priorities (SPEC §20.5, the map's My-priorities view) ----------

# The twin of web/src/presets.ts; tests/test_mcp_server.py keeps the two equal.
PRESETS: dict[str, dict[str, Any]] = {
    "early": {"name": "Early career",
              "weights": {"jobs": 3, "city": 1, "transit": 2, "house": 2, "cost": 2, "rent": 2, "net": 1,
                          "heat": 1, "humid": 1, "rflood": 1, "cflood": 1, "wstress": 1}},
    "kids": {"name": "Raising kids",
             "weights": {"school": 3, "air": 2, "trees": 1, "conflict": 2, "water": 1, "house": 2, "health": 2,
                         "heat": 1, "humid": 1, "rflood": 1, "cflood": 1, "wstress": 1}},
    "queer": {"name": "Queer and looking for community",
              "weights": {"lgbtq": 3, "pol": 2, "jobs": 2}, "pol": "left"},
    "retiring": {"name": "Retiring",
                 "weights": {"health": 3, "care": 2, "walkcare": 1, "air": 1, "heat": 2, "humid": 2, "rflood": 1,
                             "cflood": 1, "wstress": 1, "wb": 2, "cost": 2}},
    "climate": {"name": "Climate first",
                "weights": {"heat": 1, "humid": 1, "rflood": 1, "cflood": 1, "wstress": 1}},
}
POL_PICKS = ("left", "right", "competitive")
WEIGHT_MAX = 5
FIT_CUTS = (40, 60)                 # web/src/lib/chart.ts FIT_CUTS: weak < 40 <= partial <= 60 < strong
DEFAULT_MIN_WEIGHT_SHARE = 0.5
MAX_RESULTS = 100


def _fit_band(c: float) -> str:
    return "weak fit" if c < FIT_CUTS[0] else "partial fit" if c <= FIT_CUTS[1] else "strong fit"


def _weightable(build: Build) -> dict[str, dict]:
    """Every dimension a person can weight, hazards first: everything but composition (race, §13.40)."""
    out = {h["id"]: h for h in build.hazards}
    out.update({d["id"]: d for d in build.dims if d["kind"] != "composition"})
    return out


def _domains(d: dict) -> list[str]:
    doms = [j.get("domain", "global") for j in d.get("joiners", [])]
    return sorted(set(doms)) if doms else ["global"]


def ranking_options(build: Build) -> dict[str, Any]:
    """Every parameter rank_places takes: the dimensions a person can weight, the presets, the political-lean
    pick, the filters and how the fit is read."""
    complete = [e["res"] for e in build.manifest.get("resolution_plan", []) if e.get("complete")]
    return {
        "dimensions": [
            {"id": d["id"], "name": d["name"], "group": d["group"], "higher_is": d["higher_is"],
             "kind": d["kind"], "scoring_domains": _domains(d), "note": d.get("note") or None,
             "unverified_sources": [s for s in d["sources"] if build.verified(s) != "confirmed"]}
            for d in _weightable(build).values()
        ],
        "not_weightable": [{"id": d["id"], "name": d["name"], "why": "composition: context only, never scored"}
                           for d in build.dims if d["kind"] == "composition"],
        "presets": [{"id": k, "name": v["name"], "weights": v["weights"], **({"pol": v["pol"]} if "pol" in v else {})}
                    for k, v in PRESETS.items()],
        "parameters": {
            "weights": f"{{dimension id: 0-{WEIGHT_MAX}}}; 0 or absent leaves a dimension out. Merged over a preset.",
            "preset": "one of " + ", ".join(PRESETS) + " (optional)",
            "pol": "needed when pol is weighted: " + ", ".join(POL_PICKS) + " (competitive = close to even)",
            "countries": "two-letter ISO codes to keep (optional)",
            "bbox": "[min_lng, min_lat, max_lng, max_lat] to keep (optional)",
            "min_population": "drop hexes with fewer people (inhabited hexes have 100 or more)",
            "min_weight_share": f"share of your total weight that must have data in a place (default "
                                f"{DEFAULT_MIN_WEIGHT_SHARE}); lower lets thinly covered places in",
            "group_by": "region (default: admin1 regions, population-weighted) or hex",
            "res": f"H3 resolution to rank at; built: {build.resolutions}, complete everywhere: {complete}",
            "limit": f"results to return (max {MAX_RESULTS})",
        },
        "how_it_is_scored": "Each weighted dimension gives a 0-100 match: its percentile score, flipped when higher "
                            "is worse; political lean matches your pick. The fit is the weighted mean of the matches "
                            "a place has data for; a missing dimension leaves the mean instead of counting as 0. "
                            f"Bands: weak under {FIT_CUTS[0]}, partial {FIT_CUTS[0]}-{FIT_CUTS[1]}, strong over "
                            f"{FIT_CUTS[1]}. Same formula as the map's My-priorities view.",
    }


def _resolve(build: Build, weights: dict | None, preset: str | None, pol: str | None) -> tuple[dict[str, float], str | None]:
    wd = _weightable(build)
    composition = {d["id"] for d in build.dims if d["kind"] == "composition"}
    w: dict[str, float] = {}
    if preset is not None:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r}; choose from {', '.join(PRESETS)}")
        w.update(PRESETS[preset]["weights"])
        pol = pol or PRESETS[preset].get("pol")
    for k, v in (weights or {}).items():
        if k in composition:
            raise ValueError(f"{k} is context only and is never weighted (race shares do not make a place better or worse)")
        if k not in wd:
            raise ValueError(f"unknown dimension {k!r}; ranking_options lists the ids")
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"weight for {k} must be a number from 0 to {WEIGHT_MAX}") from None
        if not 0 <= v <= WEIGHT_MAX:
            raise ValueError(f"weight for {k} must be from 0 to {WEIGHT_MAX}, got {v:g}")
        w[k] = v
    w = {k: v for k, v in w.items() if v > 0 and k in wd}
    if not w:
        raise ValueError("no weights: give a preset or at least one dimension with a weight above 0")
    if "pol" in w:
        if pol not in POL_PICKS:
            raise ValueError("pol (political lean) is weighted: say which you want with pol = left, right or competitive")
    else:
        pol = None
    return w, pol


def _match(d: dict, df: pd.DataFrame, pol: str | None) -> pd.Series:
    """0-100 match per hex, NaN where the hex has no value (web/src/lib/chart.ts matchValue)."""
    did = d["id"]
    if d["kind"] == "signed":
        lean = pd.to_numeric(df[f"{did}_lean"], errors="coerce").astype("float64")
        if pol == "left":
            return (lean + 100) / 2
        if pol == "right":
            return (100 - lean) / 2
        return 100 - lean.abs()
    s = pd.to_numeric(df[f"{did}_score"], errors="coerce").astype("float64")
    if f"{did}_ok" in df.columns:               # hazards: a score only where the hazard had data
        s = s.where(df[f"{did}_ok"].fillna(False).astype(bool))
    return 100 - s if d["higher_is"] == "worse" else s


def rank_places(
    build: Build,
    weights: dict | None = None,
    preset: str | None = None,
    pol: str | None = None,
    countries: list[str] | None = None,
    bbox: list[float] | None = None,
    min_population: int = 0,
    min_weight_share: float = DEFAULT_MIN_WEIGHT_SHARE,
    group_by: str = "region",
    res: int | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Inhabited places ranked by a person's own weights, best fit first (SPEC §20.5)."""
    w, pol = _resolve(build, weights, preset, pol)
    if group_by not in ("region", "hex"):
        raise ValueError("group_by is region or hex")
    complete = [e["res"] for e in build.manifest.get("resolution_plan", []) if e.get("complete")]
    if res is None:
        res = max((r for r in complete if r in build.resolutions), default=min(build.resolutions))
    if res not in build.resolutions:
        raise ValueError(f"res {res} is not in this build; built: {build.resolutions}")
    if not 0 <= float(min_weight_share) <= 1:
        raise ValueError("min_weight_share is a share from 0 to 1")
    limit = max(1, min(int(limit), MAX_RESULTS))
    wd = _weightable(build)
    dims = [wd[k] for k in w]

    path = build.out_dir / f"hexes_r{res}.parquet"
    have = set(pq.ParquetFile(path).schema_arrow.names)
    want = ["h3", "lat", "lng", "iso_a2", "admin1_id", "admin1_name", "population", "inhabited"]
    for d in dims:
        did = d["id"]
        want += [f"{did}_lean"] if d["kind"] == "signed" else [f"{did}_score"]
        want += [c for c in (f"{did}_ok", f"{did}_src", f"{did}_dom") if c in have]
    df = pd.read_parquet(path, columns=[c for c in dict.fromkeys(want) if c in have])

    df = df[df["inhabited"].fillna(False).astype(bool)]
    notes = []
    if countries:
        keep = {c.strip().upper() for c in countries}
        df = df[df["iso_a2"].isin(keep)]
    if bbox:
        if len(bbox) != 4:
            raise ValueError("bbox is [min_lng, min_lat, max_lng, max_lat]")
        x0, y0, x1, y1 = (float(v) for v in bbox)
        df = df[df["lng"].between(x0, x1) & df["lat"].between(y0, y1)]
    if min_population:
        df = df[df["population"] >= int(min_population)]
    if res not in complete:
        notes.append(f"Resolution {res} exists only in some areas (near cities or in a few countries); "
                     "places outside them are not in this ranking.")

    total_w = sum(w.values())
    num = pd.Series(0.0, index=df.index)
    den = pd.Series(0.0, index=df.index)
    matches: dict[str, pd.Series] = {}
    for d in dims:
        m = _match(d, df, pol)
        matches[d["id"]] = m
        num += w[d["id"]] * m.fillna(0.0)
        den += w[d["id"]] * m.notna()
    df = df.assign(_fit=(num / den.where(den > 0)), _share=den / total_w)
    for k, m in matches.items():
        df[f"_m_{k}"] = m
    candidates = int(len(df))
    scored = df[df["_fit"].notna()]
    ok = scored[scored["_share"] >= float(min_weight_share)]
    excluded = int(len(scored) - len(ok))

    def place_matches(row_or_means) -> tuple[dict, list]:
        mm = {k: (None if pd.isna(row_or_means[f"_m_{k}"]) else round(float(row_or_means[f"_m_{k}"]), 1)) for k in w}
        return mm, [k for k, v in mm.items() if v is None]

    results = []
    if group_by == "hex":
        top = ok.sort_values(["_fit", "population"], ascending=[False, False]).head(limit)
        used = top
        for i, (_, r) in enumerate(top.iterrows(), 1):
            mm, missing = place_matches(r)
            results.append({"rank": i, "fit": round(float(r["_fit"]), 1), "band": _fit_band(float(r["_fit"])),
                            "h3": r["h3"], "centre": [round(float(r["lat"]), 4), round(float(r["lng"]), 4)],
                            "country": r["iso_a2"], "region": r["admin1_name"], "population": int(r["population"]),
                            "matches": mm, "no_data_for": missing,
                            "weight_with_data": round(float(r["_share"]), 2)})
    else:
        ok = ok.assign(_pop=ok["population"].astype("float64").clip(lower=1), _key=ok["iso_a2"].astype(str) + "|" + ok["admin1_id"].astype(str))
        rows = []
        for key, g in ok.groupby("_key", sort=False):
            pw = g["_pop"]
            fit = float((g["_fit"] * pw).sum() / pw.sum())
            means = {}
            for k in w:
                col = g[f"_m_{k}"]
                has = col.notna()
                means[f"_m_{k}"] = float((col[has] * pw[has]).sum() / pw[has].sum()) if has.any() else float("nan")
            best = g.sort_values(["_fit", "population"], ascending=[False, False]).iloc[0]
            rows.append((fit, int(g["population"].sum()), key, g, means, best))
        rows.sort(key=lambda t: (-t[0], -t[1]))
        used_parts = []
        for i, (fit, pop, _key, g, means, best) in enumerate(rows[:limit], 1):
            mm, missing = place_matches(means)
            used_parts.append(g)
            results.append({"rank": i, "fit": round(fit, 1), "band": _fit_band(fit),
                            "country": best["iso_a2"], "region": best["admin1_name"],
                            "population_ranked": pop, "hexes": int(len(g)),
                            "fit_range": [round(float(g["_fit"].min()), 1), round(float(g["_fit"].max()), 1)],
                            "best_hex": {"h3": best["h3"], "centre": [round(float(best["lat"]), 4), round(float(best["lng"]), 4)],
                                         "fit": round(float(best["_fit"]), 1)},
                            "matches": mm, "no_data_for": missing,
                            "weight_with_data": round(float((g["_share"] * g["_pop"]).sum() / g["_pop"].sum()), 2)})
        used = pd.concat(used_parts) if used_parts else ok.iloc[0:0]

    unverified: set[str] = set()
    mixed: list[str] = []
    for d in dims:
        did = d["id"]
        if f"{did}_src" in used.columns:
            srcs = used.loc[used[f"_m_{did}"].notna(), f"{did}_src"].dropna().unique()
        else:
            srcs = d["sources"] if used[f"_m_{did}"].notna().any() else []
        unverified |= {s for s in srcs if build.verified(s) != "confirmed"}
        if f"{did}_dom" in used.columns:
            doms = used.loc[used[f"_m_{did}"].notna(), f"{did}_dom"].dropna().unique()
            if len(doms) > 1:
                mixed.append(f"{did} ({', '.join(sorted(map(str, doms)))})")
    if mixed:
        notes.append("Some weighted dimensions come from different sources in different places, each ranked within "
                     "its own area, so their matches compare a place to different neighbours: " + "; ".join(mixed) + ".")
    if excluded:
        notes.append(f"{excluded} places were left out because less than {float(min_weight_share):.0%} of your total "
                     "weight has data there; lower min_weight_share to include them.")
    if group_by == "region":
        notes.append("A region's fit is the population-weighted mean over its hexes; fit_range and best_hex show how "
                     "much it varies inside. Use place_profile on best_hex for the detail.")
    notes.append("The fit says how well a place matches these weights, not how good it is to live in. Hazards are "
                 "2050 projections under one scenario; everything else is today.")
    return {"weights": w, "pol": pol, "preset": preset, "res": res, "group_by": group_by,
            "candidates": candidates, "excluded_low_data": excluded, "returned": len(results),
            "results": results, "unverified_sources": sorted(unverified), "notes": notes}


# ---------- MCP ----------

def build_server(out_dir: Path):
    """The MCP server over one build directory."""
    from typing import Annotated

    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations
    from pydantic import BaseModel, Field

    build = Build(out_dir)
    server = MCPServer(name="livability-map", title="Climate livability map", instructions=INSTRUCTIONS)
    ro = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    def call(fn, *a):
        try:
            return fn(build, *a)
        except ValueError as e:          # a bad argument: the message says what to send instead
            raise ToolError(str(e)) from e

    class Place(BaseModel):
        lat: float = Field(description="latitude, -90 to 90")
        lng: float = Field(description="longitude, -180 to 180")
        label: str | None = Field(default=None, description="a name to show for this place")

    @server.tool(name="place_profile", annotations=ro)
    def place_profile_tool(
        lat: Annotated[float, Field(description="latitude, -90 to 90")],
        lng: Annotated[float, Field(description="longitude, -180 to 180")],
    ) -> dict[str, Any]:
        """Climate hazards in 2050, combined exposure, wellbeing and every life and environment dimension at one
        point, from the finest hex the build holds there. Geocode a place name to coordinates first."""
        return call(place_profile, lat, lng)

    @server.tool(name="compare_places", annotations=ro)
    def compare_places_tool(
        places: Annotated[list[Place], Field(description="one to five places")],
    ) -> dict[str, Any]:
        """Up to five places side by side, each the same profile as place_profile."""
        return call(compare_places, [p.model_dump() for p in places])

    @server.tool(name="list_dimensions", annotations=ro)
    def list_dimensions_tool() -> dict[str, Any]:
        """Every hazard and dimension: what it measures, whether higher is better, its sources and whether each
        source has been checked first-hand."""
        return call(list_dimensions)

    @server.tool(name="ranking_options", annotations=ro)
    def ranking_options_tool() -> dict[str, Any]:
        """Every parameter rank_places takes: the dimensions a person can weight (ids, direction, where each has
        data), the presets, the political-lean pick and the filters. Show these to the person and ask what matters
        to them before ranking; do not pick weights for them."""
        return call(ranking_options)

    @server.tool(name="rank_places", annotations=ro)
    def rank_places_tool(
        weights: Annotated[dict[str, float] | None, Field(description=f"dimension id -> weight 0-{WEIGHT_MAX}, merged over the preset")] = None,
        preset: Annotated[str | None, Field(description="early, kids, queer, retiring or climate")] = None,
        pol: Annotated[str | None, Field(description="when pol is weighted: left, right or competitive")] = None,
        countries: Annotated[list[str] | None, Field(description="two-letter ISO country codes to keep")] = None,
        bbox: Annotated[list[float] | None, Field(description="[min_lng, min_lat, max_lng, max_lat] to keep")] = None,
        min_population: Annotated[int, Field(description="drop hexes with fewer people")] = 0,
        min_weight_share: Annotated[float, Field(description="share of the total weight that must have data, 0-1")] = DEFAULT_MIN_WEIGHT_SHARE,
        group_by: Annotated[str, Field(description="region (admin1, population-weighted) or hex")] = "region",
        res: Annotated[int | None, Field(description="H3 resolution; default the finest built everywhere")] = None,
        limit: Annotated[int, Field(description=f"results to return (max {MAX_RESULTS})")] = 20,
    ) -> dict[str, Any]:
        """Places ranked by the person's own priorities, best fit first: the map's My-priorities formula (weighted
        mean of 0-100 matches over the dimensions a place has data for). Each result shows every weighted
        dimension's match and which ones have no data there."""
        return call(rank_places, weights, preset, pol, countries, bbox, min_population, min_weight_share,
                    group_by, res, limit)

    @server.tool(name="methodology", annotations=ro)
    def methodology_tool() -> dict[str, Any]:
        """How the map's numbers are made: scenario, horizon, resolutions, processing notes and the build date."""
        return call(methodology)

    return server


def main(argv: list[str] | None = None) -> None:
    from .config import Settings

    ap = argparse.ArgumentParser(prog="python -m pipeline.mcp_server", description=__doc__.splitlines()[0])
    ap.add_argument("--fixtures", action="store_true", help="serve the fixture world's build")
    ap.add_argument("--out", type=Path, help="a build directory (default: data/out, or the fixture run's out)")
    args = ap.parse_args(argv)
    out = args.out or Settings(fixtures=args.fixtures).out_dir
    try:
        server = build_server(out)
    except FileNotFoundError as e:
        raise SystemExit(str(e)) from e
    print(f"livability-map: serving {out}", file=sys.stderr)
    server.run("stdio")


if __name__ == "__main__":
    main()
