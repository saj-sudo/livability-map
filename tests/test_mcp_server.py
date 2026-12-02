"""The MCP server's tool functions (pipeline/mcp_server.py) on a real fixture build at res 4 (SPEC §13.51)."""

from __future__ import annotations

import importlib.util
import json
import shutil

import h3
import pandas as pd
import pytest

from pipeline import mcp_server
from pipeline.config import Settings, find_root
from pipeline.fixtures import make_fixtures
from pipeline.stages import admin, dims, export, fetch, grid, hazards, pop, score, urban

ROOT = find_root()


@pytest.fixture(scope="module")
def out_dir(tmp_path_factory, fixture_dir):
    """One fixture build through export, shared by the module (the conftest `settings` fixture, module-scoped)."""
    run_dir = tmp_path_factory.mktemp("mcp") / "_run"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Settings, "data_dir", property(lambda self: run_dir))
        s = Settings(root=ROOT, fixtures=True, res=[4])
        make_fixtures.apply(s)
        s.ensure_dirs()
        for stage in (fetch, urban, grid, pop, admin, hazards, dims, score, export):
            stage.run(s)
        return s.out_dir


@pytest.fixture(scope="module")
def build(out_dir):
    return mcp_server.Build(out_dir)


def spot(build, name="Alder"):
    s = next(x for x in build.manifest["spot_checks"]["4"] if x["name"].startswith(name))
    return s, h3.cell_to_latlng(s["h3"])


def test_profile_matches_the_manifest_spot_check(build):
    s, (lat, lng) = spot(build)
    p = mcp_server.place_profile(build, lat, lng)
    assert p["found"] and p["hex"]["h3"] == s["h3"] and p["hex"]["res"] == 4
    assert p["hex"]["region"] == "A-North" and p["hex"]["inhabited"] is True
    assert p["exposure"]["score"] == s["exposure"] and p["exposure"]["hazards_with_data"] == s["coverage"]
    heat = next(h for h in p["hazards"] if h["id"] == "heat")
    assert heat["score"] == s["heat_score"] and heat["higher_is"] == "worse"
    wb = p["wellbeing"][0]
    assert wb["wb_source"] == s["wb_source"] and wb["res"] == s["wb_res"] and wb["score"] == s["wb_score"]
    json.dumps(p)                                                   # plain JSON, no numpy or NA left


def test_missing_values_stay_null_never_zero(build, out_dir):
    df = pd.read_parquet(out_dir / "hexes_r4.parquet")
    row = df[df["inhabited"] & ~df["wstress_ok"]].iloc[0]           # a hex with no water-stress value
    lat, lng = h3.cell_to_latlng(row["h3"])
    p = mcp_server.place_profile(build, lat, lng)
    ws = next(h for h in p["hazards"] if h["id"] == "wstress")
    assert ws["has_data"] is False and ws["value"] is None and ws["score"] is None
    empty = [d for d in p["life"] + p["environment"] if d["res"] == "none"]
    assert empty and all(d.get("value") is None and d.get("score") is None and d["note"] == "no data" for d in empty)


def test_race_is_context_only(build):
    _, (lat, lng) = spot(build)
    p = mcp_server.place_profile(build, lat, lng)
    race = next(d for d in p["life"] if d["id"] == "race")
    assert "score" not in race and (race["res"] == "none" or race["context_only"] is True)


def test_unverified_sources_are_named(build, out_dir, tmp_path):
    shutil.copytree(out_dir, tmp_path / "out")
    m = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    s, (lat, lng) = spot(build)
    wb_src = mcp_server.place_profile(build, lat, lng)["wellbeing"][0]["source"]
    for src in m["sources"]:
        if src["id"] in (wb_src, "cckp_hd35"):
            src["verified"] = "search"
    (tmp_path / "out" / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    p = mcp_server.place_profile(mcp_server.Build(tmp_path / "out"), lat, lng)
    assert {wb_src, "cckp_hd35"} <= set(p["unverified_sources"])
    assert p["wellbeing"][0]["source_verified"] == "search"


def test_the_finest_resolution_wins(build, out_dir, tmp_path):
    shutil.copytree(out_dir, tmp_path / "out")
    s, (lat, lng) = spot(build)
    df = pd.read_parquet(out_dir / "hexes_r4.parquet")
    row = df[df["h3"] == s["h3"]].copy()
    row["h3"], row["res"] = h3.latlng_to_cell(lat, lng, 5), 5
    row.to_parquet(tmp_path / "out" / "hexes_r5.parquet")
    finer = mcp_server.Build(tmp_path / "out")
    assert finer.resolutions == [5, 4]
    assert mcp_server.place_profile(finer, lat, lng)["hex"]["res"] == 5
    far = h3.cell_to_latlng(df[df["h3"] != s["h3"]].iloc[0]["h3"])   # no res-5 cell there: falls back to res 4
    assert mcp_server.place_profile(finer, *far)["hex"]["res"] == 4


def test_off_the_grid_and_bad_input(build):
    assert mcp_server.place_profile(build, 0.0, -150.0)["found"] is False
    with pytest.raises(ValueError):
        mcp_server.place_profile(build, 95, 0)
    with pytest.raises(ValueError):
        mcp_server.compare_places(build, [])
    with pytest.raises(ValueError):
        mcp_server.compare_places(build, [{"lat": 0, "lng": 0}] * 6)


def test_compare_list_and_methodology(build):
    _, (lat, lng) = spot(build)
    two = mcp_server.compare_places(build, [{"lat": lat, "lng": lng, "label": "Alder"}, {"lat": 0, "lng": -150}])
    assert [p["label"] for p in two["places"]] == ["Alder", "place 2"] and two["places"][1]["found"] is False
    listed = mcp_server.list_dimensions(build)
    assert [h["id"] for h in listed["hazards"]] == ["heat", "humid", "rflood", "cflood", "wstress"]
    race = next(d for d in listed["dimensions"] if d["id"] == "race")
    assert race["kind"] == "composition" and all("verified" in s for s in race["sources"])
    meth = mcp_server.methodology(build)
    assert meth["scenario"] == "rcp45_ssp245" and meth["processing_notes"]


def test_missing_build_is_a_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="run the pipeline through `export`"):
        mcp_server.Build(tmp_path)


@pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="the mcp extra is not installed")
def test_server_lists_the_four_read_only_tools(out_dir):
    import anyio

    tools = anyio.run(mcp_server.build_server(out_dir).list_tools)
    assert {t.name for t in tools} == {"place_profile", "compare_places", "list_dimensions", "methodology"}
    assert all(t.annotations.read_only_hint for t in tools)
