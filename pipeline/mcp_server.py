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
is not ``confirmed`` is named; race is context only, never scored (§13.40).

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
- Wellbeing data (Subnational HDI) is non-commercial only."""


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
