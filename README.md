# Derivation service

Python 服务端:turns an intent record into geometry and production data, one
HTTP call at a time. The browser never computes geometry — it renders the GLB this
service exports (ADR-0013).

```
web/      three.js viewer         (renders only)
server/   FastAPI + deriver       (all geometry, via the engine subprocess)
generators/  solidcraft-generator/2 template packages
```

## Run it

```sh
# once
uv venv .venv
uv pip install -p .venv/bin/python -e "server[dev]"
(cd web && npm install && npm run build)

# every time
set -a; . ./.env; set +a
.venv/bin/python -m uvicorn app.main:app --app-dir server --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000/
```

For frontend iteration, run `npm run dev` in `web/` (port 5173, `/api` proxied to
8000) alongside the server.

## Tests

```sh
set -a; . ./.env; set +a
.venv/bin/python -m pytest        # whole repo: 120 tests
.venv/bin/python -m pytest server/tests   # just the derivation service (88 tests)
cd web && npx vitest run          # panel state, log, history, DFM, RFQ view (74 tests)
cd web && npx tsc --noEmit        # type check
```

Two suites live side by side, deliberately:

* `tests/contract/` — the engine contract guard (ticket #3). It pins the
  command-ID set, the command count and the parameter schema text of the
  commands we use. This is the one sanctioned instance of testing an
  implementation detail, because the engine *is* an external contract.
* `server/tests/` — the derivation service (ticket #2), tested at seam A.

**Nothing is mocked.** The backend tests start the real binary named by
`SOLIDCRAFT_CLI` and assert against the numbers recorded in
`docs/research/generator-packages-verification.md`. If `SOLIDCRAFT_CLI` is unset
or missing, the engine-backed tests skip with that reason rather than silently
passing.

One deliberate asymmetry: `engine_contract.cli.resolve_engine_cli` (test-side)
will resolve a relative path for convenience, while `Settings.from_env`
(application) refuses anything but an absolute path. The application is the side
that must not drift, so it is the strict one.


## Where the money is

`server/app/deriver.py` is seam A, the only place geometry is produced. It is
driven by `generator.insert` from the template package — there is no hand-written
command sequence, because the template already is one (ADR-0012).

`server/app/engine.py` is the child process. Everything the parent sees is JSON;
the solid model never enters the Python process (ADR-0009).

## Engine facts this code depends on

Measured against `solidcraft-cli` 0.56.0 on 2026-12-06. Each one costs an hour to
rediscover, so they are repeated here and at the call site.

1. **`generator.*` only exists over MCP.** Put `generator.insert` in a CLI `run`
   script and the CLI *silently skips it*, answering with an empty measurement
   and exit code 0. A wrong answer, not an error. Hence
   `solidcraft-cli mcp --headless --allow-path <dir>` over stdio JSON-RPC.
2. **The tool is `call_command {id, params}`**, not `execute` (that alias works
   but is undocumented).
3. **`generator.insert` takes bare numbers.** `{"length": "120 mm"}` is refused
   with `` `length`: must be a number``; pass `120`. Units live in
   `generator.toml`, and the record keeps them as human-readable strings.
4. **`generator.insert` takes *all* declared parameters.** A partial set fails
   with ```width`: has no value``, so the template's defaults fill the rest.
5. **`code` and `parameters` are mutually exclusive** — ```give `code` or
   `parameters`, not both``. This skeleton inserts with `parameters`, because the
   intent record is the source of truth and the order code is derived from it
   (the engine still reports one back, e.g. `BRK-240-60-30-W2.5-D1.5`).
6. **Range checks only run on insert.** `component.set_link_parameters` accepts
   `length: 9999 mm` happily, so the template schema is validated in
   `parameters.py` before the engine is asked anything.
7. **Exports must land inside an `--allow-path`.** The session is started with the
   repo root and the record's `derived/` directory allowed.
8. **GLB bytes are deterministic but not byte-identical across filenames**: the
   glTF JSON chunk contains the file stem. Same content, same geometry, different
   name → different hash. Determinism is therefore tested on the binary chunk and
   on volume/envelope, which is what "same record, same geometry" actually means.

## Known template gaps (not silently worked around)

`generators/bracket/bracket.sc` declares `hole_inset`, and it appears in
`generator.toml`, but **changing it does not change the geometry**: volume and
face count are identical for `hole_inset` 12 → 40. The `Hole1` feature stores
both an expression `at` (which would follow the parameter) and a hard-coded
`position` snapshot `[12, 12, 30]`; the engine rebuilds from `position`, so the
first hole never moves and the pattern shifts with it. The pattern's `spacing1`
/ `spacing2` expressions do re-evaluate, but they cannot compensate for a fixed
anchor.

> **Correction (2026-12-06).** An earlier version of this note also listed
> `hole_diameter` as inert. That is wrong: `hole_diameter` 6 → 20 mm changes the
> volume from 41717.63 to 38743.7 mm³ and the face count from 15 to 27, so it
> takes effect. Only `hole_inset` is inert. Measured per-parameter results for
> both templates are in `docs/research/template-parameter-audit.md`.

Removing the `position` key, or writing expressions into it, both fail: the
engine rejects the design with `missing field 'position'`, so `position` is a
required fixed point and expressions belong only in `at`. Fixing this needs the
template rebuilt around a hole feature that can follow a face or edge (the
engine documents a `references` option for `solid.hole`), not a hand edit of the
JSON.

The order code does not include `hole_inset` either, so this is invisible from
the outside. It is recorded here rather than hidden because the parameter panel
promises these fields are meaningful: until the template is rebuilt, they are
not. `length`, `width`, `height`, `wall_thickness`, `draft_angle` and
`hole_diameter` all change geometry correctly and are covered by tests.

## Guardrails, and where they live

| Requirement | Where |
| --- | --- |
| Engine pinned by absolute path, no PATH fallback | `settings.py` |
| Refuses a binary whose `--version` disagrees | `Settings.assert_engine_version_matches` |
| Derivation timeout | `engine.py` (`select` on the child's stdout) |
| Timeout/failure never returns stale geometry | `deriver.py` raises; `previewState.ts` renders nothing |
| One log line per change, with channel, time, engine and template version | `intent.py`, `main.py` |
| Replay is deterministic | `test_derivation_flow.py` |
| Every change carries the mass it produced, so a change's cost is readable from the file | `main.py` `_with_quality`, `test_history_api.py` |
| A position replays to its own parameters *and* quality attributes | `test_record_history.py` |
| The record is byte-prefix stable: no line is ever rewritten | `intent.append_entry` (one `O_APPEND` write), `test_history_api.py` |
| Undo/redo are appended reverse changes; the stacks are recovered from the log | `intent.undo_target` / `redo_target`, `test_history_api.py` |
| A design-option marker is a line with no parameter change | `intent.KIND_MILESTONE`, `test_history_api.py` |
| Every parameter is listed with its label, meaning, range and unit | `template.py` (`parameters.zh.toml`), `parameterPanel.ts`, `test_parameter_panel.py` |
| An out-of-range value is refused with the legal range, before a build | `parameterPanel.refuseLocally`, `parameters.validate`, `test_parameter_panel.py` |
| One edit is one log line: no duplicate commit from re-render/blur | `parameterPanel.shouldSend`, `web/src/parameterPanel.test.ts` |
| Opening a part family never fails on the customer's name being blank | `POST /api/records` (no `customer` claim), `openTemplate`, `test_rfq_container.py` |
| Frontend has no geometry maths | `viewer.ts` only loads and frames |
| Wall thickness below the suggestion is reported with actual value and threshold | `dfm.py` `check_wall_thickness`, `test_dfm_wall_thickness.py` |
| A wall violation is highlighted in the preview and matches a list row | `deriver.py` `_paint_highlights`, `dfmPresentation.ts` |
| A wall violation never withholds the model (ADR-0007) | `test_dfm_wall_thickness.py`, `test_dfm_api.py` |
| Geometry-tier check's latency is visible | `geometryCheck()` in `dfmPresentation.ts` |
| `inspect.thickness`'s `min` semantics | `docs/research/thickness-min-semantics.md` |
