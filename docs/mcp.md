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

- No hosted server and no ranking or search tool ("find the best places for me"): the composite of §20.5 depends on
  weights a person sets on the map, and a ranking over 29 dimensions with mixed domains is easy to misread.
- No reading from R2 or the published PMTiles: that waits on the publish.

Tests: `tests/test_mcp_server.py` builds the fixture world at res 4 once and checks the tools against the manifest's
spot checks; the MCP listing test runs only with the `mcp` extra installed.
