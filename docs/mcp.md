# The MCP server (SPEC §13.51, 2026-12-02)

`pipeline/mcp_server.py` is a read-only [Model Context Protocol](https://modelcontextprotocol.io) server over a
finished build, so an assistant such as Claude can answer "what does 2050 look like here, and how sure are we?" from
the same numbers the map draws. It runs on your own machine over stdio; nothing is hosted.

```bash
uv sync --locked --extra dev --extra mcp
uv run --extra mcp python -m pipeline.mcp_server              # data/out: a real build on the laptop
uv run --extra mcp python -m pipeline.mcp_server --fixtures   # the fixture world (run the pipeline first)
uv run --extra mcp python -m pipeline.mcp_server --out DIR    # any directory holding a build
```

It reads `hexes_r{res}.parquet` and `manifest.json` from the build directory and nothing else. No stage imports it,
so stage fingerprints do not change, and it never writes. Until the R2 publish is done it serves a local build only.

## Connecting it

Claude Code:

```bash
claude mcp add livability-map -- uv run --directory /path/to/livability-map --extra mcp python -m pipeline.mcp_server
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "livability-map": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/livability-map", "--extra", "mcp", "python", "-m", "pipeline.mcp_server"]
    }
  }
}
```

On the Windows laptop, give `uv`'s full path (`~/.local/bin/uv.exe`) if Claude Desktop does not find it.

## Tools

| Tool | What it answers |
|---|---|
| `place_profile(lat, lng)` | The hex at a point at the finest resolution the build holds there (7, 6, 5, then 4): the five hazards (value in its unit, score, whether there is data), combined exposure and how many hazards fed it, wellbeing, and every life and environment dimension with its resolution tag, source, scoring domain and direction. |
| `compare_places(places)` | Up to five profiles side by side, each under its label. |
| `list_dimensions()` | Every hazard and dimension: what it measures, whether higher is better, its sources and each source's `verified` state. |
| `methodology()` | Scenario, horizon, resolution plan, the manifest's processing notes and coverage summary, the build date. |
| `ranking_options()` | Every parameter `rank_places` takes: the 36 dimensions a person can weight (id, direction, scoring domains, unconfirmed sources), the five presets, the political-lean pick, the filters, and how the fit is read. |
| `rank_places(weights, preset, pol, countries, bbox, min_population, min_weight_share, group_by, res, limit)` | Places ranked by the person's own weights, best fit first: admin1 regions (population-weighted, with the range inside and the best hex) or single hexes. Each result shows every weighted dimension's match and which have no data there. |

### Ranking by your priorities

`rank_places` uses the map's My-priorities formula (§20.5), so a rank here and a colour on the map agree:

- Each weighted dimension gives a 0-100 match: its percentile score, flipped when higher is worse (a hazard's
  match is 100 minus its score); political lean matches the pick (left, right or competitive).
- The fit is `sum(weight x match) / sum(weight)` over the dimensions the place has data for. Missing leaves the mean;
  it is never 0. Bands: weak under 40, partial 40 to 60, strong over 60.
- Weights are 0 to 5 per dimension, merged over a preset (`early`, `kids`, `queer`, `retiring`, `climate`, the
  twins of `web/src/presets.ts`; a test keeps them equal). Race cannot be weighted.
- A place where less than half the total weight has data is left out by default and counted
  (`min_weight_share`), so a hex that scores 100 on the one layer it has does not top the list.
- The answer names dimensions whose matches come from different sources in different places (a US tract value and
  an EU grid value rank a place against different neighbours), and every unconfirmed source it used.
- The server's instructions tell the assistant to show the options and ask what matters before ranking, never to
  choose the weights itself.

A place name has to be geocoded by the assistant first: the server takes coordinates only, and keeps no gazetteer.

## The project's rules, carried into the answers

- A missing value is `null` with `res: "none"` and `note: "no data"`, never 0 (invariant 3). A hazard without data
  says `has_data: false`.
- Every value carries the resolution it was attached at, so a national or admin1 figure is not read as local.
- `unverified_sources` names every source behind the answer whose `verified` is not `confirmed`, and each such value
  carries `source_verified`.
- Race shares are returned as `context_only` with no score (§13.40).
- The server's instructions repeat these, plus the single scenario (SSP2-4.5 / RCP4.5, 2050) and that wellbeing data
  is non-commercial.

## Not done

- No hosted server, and no ranking without the person's weights: "find the best places" with no priorities given is
  answered with the options, not a list.
- No reading from R2 or the published PMTiles: that waits on the publish.

Tests: `tests/test_mcp_server.py` builds the fixture world at res 4 once and checks the tools against the manifest's
spot checks, the ranking against the formula worked by hand and the presets against `web/src/presets.ts`; the MCP listing test runs only with the `mcp` extra installed.
