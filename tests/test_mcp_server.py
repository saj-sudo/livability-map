"""The MCP server's tool functions (pipeline/mcp_server.py) on a real fixture build at res 4 (SPEC §13.51)."""

from __future__ import annotations

import importlib.util
import json
import re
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


# ---------- ranking (SPEC §20.5) ----------

def test_presets_match_the_web_app():
    """PRESETS is the twin of web/src/presets.ts: same ids, weights and political pick."""
    ts = (ROOT / "web" / "src" / "presets.ts").read_text(encoding="utf-8")
    web = {}
    for block in re.findall(r"\{\s*id: \"(\w+)\",.*?weights: \{([^}]*)\}(?:,\s*pol: \"(\w+)\")?", ts, re.S):
        pid, body, pol = block
        web[pid] = ({k: int(v) for k, v in re.findall(r"(\w+): (\d+)", body)}, pol or None)
    assert web == {k: (v["weights"], v.get("pol")) for k, v in mcp_server.PRESETS.items()}


def test_ranking_options_lists_every_weightable_dimension(build):
    o = mcp_server.ranking_options(build)
    ids = [d["id"] for d in o["dimensions"]]
    assert ids[:5] == ["heat", "humid", "rflood", "cflood", "wstress"] and "wb" in ids and "pol" in ids
    assert "race" not in ids and o["not_weightable"][0]["id"] == "race"
    assert {p["id"] for p in o["presets"]} == set(mcp_server.PRESETS)


def test_fit_is_the_maps_weighted_mean(build, out_dir):
    """One hex by hand: sum(w * match) / sum(w over dimensions it has), match = 100 - score for worse-is-higher."""
    w = {"heat": 2, "jobs": 3, "school": 1}
    r = mcp_server.rank_places(build, weights=w, group_by="hex", res=4, limit=100, min_weight_share=0)
    df = pd.read_parquet(out_dir / "hexes_r4.parquet").set_index("h3")
    for res_row in r["results"][:10]:
        row = df.loc[res_row["h3"]]
        parts = []
        if row["heat_ok"] and pd.notna(row["heat_score"]):
            parts.append((2, 100 - float(row["heat_score"])))
        for k, wt in (("jobs", 3), ("school", 1)):
            if pd.notna(row[f"{k}_score"]):
                parts.append((wt, float(row[f"{k}_score"])))
        expect = sum(a * b for a, b in parts) / sum(a for a, _ in parts)
        assert res_row["fit"] == pytest.approx(expect, abs=0.06)
        assert res_row["no_data_for"] == [k for k, v in res_row["matches"].items() if v is None]
    fits = [x["fit"] for x in r["results"]]
    assert fits == sorted(fits, reverse=True)


def test_political_lean_follows_the_pick(build, out_dir):
    df = pd.read_parquet(out_dir / "hexes_r4.parquet")
    row = df[df["inhabited"] & df["pol_lean"].notna()].iloc[0]
    lean = float(row["pol_lean"])
    for pick, expect in (("left", (lean + 100) / 2), ("right", (100 - lean) / 2), ("competitive", 100 - abs(lean))):
        r = mcp_server.rank_places(build, weights={"pol": 1}, pol=pick, group_by="hex", res=4, limit=100)
        hit = next(x for x in r["results"] if x["h3"] == row["h3"])
        assert hit["fit"] == pytest.approx(expect, abs=0.06)


def test_thin_data_is_left_out_and_said(build):
    # lgbtq has no data outside the US-like country and the surveyed cities: weighted alone against heat,
    # places without it hold a third of the weight with data, under a 0.5 floor
    strict = mcp_server.rank_places(build, weights={"lgbtq": 2, "heat": 1}, group_by="hex", res=4, limit=100)
    loose = mcp_server.rank_places(build, weights={"lgbtq": 2, "heat": 1}, group_by="hex", res=4, limit=100,
                                   min_weight_share=0)
    assert strict["excluded_low_data"] > 0 and any("min_weight_share" in n for n in strict["notes"])
    assert loose["returned"] > strict["returned"]
    assert all(x["weight_with_data"] >= 0.5 for x in strict["results"])


def test_regions_and_filters(build):
    r = mcp_server.rank_places(build, preset="climate", limit=50)
    assert r["group_by"] == "region" and r["res"] == 4           # the finest built everywhere (this build: res 4)
    assert all(x["fit_range"][0] <= x["fit"] <= x["fit_range"][1] for x in r["results"])
    assert len({(x["country"], x["region"]) for x in r["results"]}) == len(r["results"])
    only_xb = mcp_server.rank_places(build, preset="climate", countries=["xb"], limit=50)
    assert only_xb["results"] and {x["country"] for x in only_xb["results"]} == {"XB"}
    assert mcp_server.rank_places(build, preset="climate", bbox=[-180, 80, 180, 90])["results"] == []


@pytest.mark.parametrize("kw, msg", [
    ({"weights": {"race": 1}}, "context only"),
    ({"weights": {"pol": 1}}, "left, right or competitive"),
    ({"weights": {"jobs": 9}}, "from 0 to 5"),
    ({"weights": {"nope": 1}}, "unknown dimension"),
    ({"preset": "beach"}, "unknown preset"),
    ({}, "no weights"),
    ({"preset": "climate", "res": 9}, "not in this build"),
])
def test_rank_places_rejects_what_it_cannot_honour(build, kw, msg):
    with pytest.raises(ValueError, match=msg):
        mcp_server.rank_places(build, **kw)


@pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="the mcp extra is not installed")
def test_server_lists_the_six_read_only_tools(out_dir):
    import anyio

    tools = anyio.run(mcp_server.build_server(out_dir).list_tools)
    assert {t.name for t in tools} == {"place_profile", "compare_places", "list_dimensions", "methodology",
                                       "ranking_options", "rank_places"}
    assert all(t.annotations.read_only_hint for t in tools)
