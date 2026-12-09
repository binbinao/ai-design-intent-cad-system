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
.venv/bin/python -m pytest        # whole repo: 250 tests
.venv/bin/python -m pytest server/tests   # just the derivation service (218 tests)
cd web && npx vitest run          # panel state, log, history, DFM, RFQ view, family picker, deliverable (159 tests)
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

## Two part families, and where each one's numbers come from

`generators/bracket` and `generators/housing` are both `solidcraft-generator/2`
packages, offered side by side by `GET /api/templates`. Nothing in
`server/app/` names either family: the parameter schema, the ordering code and
the minimum draft angle all come from the family's own `generator.toml`, so a
third family is a new folder.

| | 支架 `bracket` | 外壳 `housing` |
|---|---|---|
| Parameters | 7 | 9 |
| Minimum draft angle | `x-min-draft-deg = 1.0` | `x-min-draft-deg = 1.5` |
| Order code | `BRK-{length}-{width}-{height}-W{wall_thickness}-D{draft_angle}-H{hole_diameter}-I{hole_inset}` | `ENC-{cavity_length}-{cavity_width}-{cavity_depth}-W{wall_thickness}-D{draft_angle}-B{boss_diameter}-H{boss_hole_diameter}-T{boss_height}` |

The threshold is per family on purpose. A bracket and an enclosure are released
by different tools and draw to different depths; one shared constant would apply
one part's process assumption to the other and produce a verdict that looks
authoritative while being about the wrong part. `load_template` **refuses** a
manifest without `x-min-draft-deg` rather than falling back to anything — and a
test (`test_each_family_declares_its_own_minimum_draft_threshold`) pins that the
two numbers stay distinct.

The difference is observable without touching a default: at 1.2° of draft the
bracket is compliant and the enclosure is not, each measured against its own
number (`test_the_same_draft_value_can_pass_one_family_and_fail_the_other`).

## Every declared parameter must move geometry

`server/tests/test_parameter_effectiveness.py` is the standing version of the
audit below: for each family it changes one declared parameter at a time,
rebuilds through the real engine, and asserts the volume or envelope moved. A
parameter that is accepted, recorded, shown on the panel and does nothing is a
lie to the user, so it is a test failure. Parameters that legitimately do
nothing are listed in `INERT_BY_DESIGN` with a reason; parameters that *should*
work and do not are listed in `KNOWN_TEMPLATE_DEFECTS` with the measurement that
proves it and the fix that is out of scope.

**The rule behind most of this** (measured on 0.56.0): `generator.insert
{parameters}` only applies the parameters the template's ordering-code `pattern`
mentions. Anything else in the override map is dropped **without a warning**.
So a parameter is live only if the order code names it, and both families now
name every geometry parameter in their pattern. That is what makes the housing
`boss_*` parameters work:

```
before  (boss_* not in the pattern)
  boss_diameter      6 → 10   46011.98 → 46011.98
  boss_hole_diameter 3 → 5    46011.98 → 46011.98
  boss_height        8 → 14   46011.98 → 46011.98
after   (-B{boss_diameter}-H{boss_hole_diameter}-T{boss_height})
  boss_diameter      6 → 10   46011.98 → 46414.10
  boss_hole_diameter 3 → 5    46011.98 → 45911.44
  boss_height        8 → 14   46011.98 → 46139.21
```

`closure_type` is deliberately **not** in the housing pattern: it selects a lid
interface, the MVP model is a one-piece open box, and no feature reads it. It
stays declared and recorded so the choice is part of the RFQ's story, and it is
exempted in `INERT_BY_DESIGN` with that reason.

## Known template gaps (not silently worked around)

### `bracket.hole_inset` — a model defect, not a wiring defect

The bracket's `Hole1` feature drills at `z = height`, i.e. into the opening the
top-side shell leaves, so the hole passes through empty space and removes
nothing. Changing `hole_inset` from 12 to 40 mm leaves the volume at 41717.63 mm³
and the face count at 15.

This is **not** the parameter being disconnected. Two measurements show it:

* through `component.set_link_parameters` the value is applied and the holes
  move; the volume still does not change, because they are still above the void;
* rebuilding `Hole1` with `solid.hole`'s `references` (`{edge, distance}`) makes
  the hole follow the parameter properly — and at `hole_inset = 5 mm` the hole
  lands on a side wall and *does* cut: 41717.63 → 41655.74 mm³, 15 → 27 faces.

So the parameter reaches the model; the hole is in the wrong place. Fixing it
means rebuilding the template with the holes on a wall (or adding a boss to
drill into), which is template work outside ticket #13. It is pinned by
`test_the_known_bracket_defect_behaves_as_documented` and listed in
`KNOWN_TEMPLATE_DEFECTS`, so it cannot be forgotten and cannot drift unnoticed.

> **Correction (2026-12-06).** An earlier version of this note also listed
> `hole_diameter` as inert. That is wrong — at the time it was measured through
> the link path, where it does work; and since `hole_diameter` joined the order
> code it works through `insert` too (6 → 20 mm: 41717.63 → 38743.7 mm³, 15 → 27
> faces). Only `hole_inset` is a defect.

Per-parameter measurements for both families are in
`docs/research/template-parameter-audit.md`.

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
| Every declared parameter changes the geometry it claims to | `test_parameter_effectiveness.py` (real engine, one parameter at a time) |
| A live parameter is named in the family's order code | `test_each_live_parameter_is_named_in_the_order_code` |
| An inert parameter is written down with a reason, not left silent | `INERT_BY_DESIGN` / `KNOWN_TEMPLATE_DEFECTS` in `test_parameter_effectiveness.py` |
| Each part family's minimum draft comes from its own manifest | `template.py` `_min_draft_deg`, `test_part_families.py` |
| Adding a family does not require editing the deriver | `test_the_deriver_never_branches_on_a_family_id` (AST scan for family literals) |
| Both families are offered side by side with their own facts | `familyPicker.ts`, `familyPicker.test.ts` |
| Switching family carries no parameter or threshold across | `openTemplate` reset, `isSwitch`, `test_switching_family_uses_the_new_familys_parameter_set_and_threshold` |
| An out-of-range value is refused with the legal range, before a build | `parameterPanel.refuseLocally`, `parameters.validate`, `test_parameter_panel.py` |
| One edit is one log line: no duplicate commit from re-render/blur | `parameterPanel.shouldSend`, `web/src/parameterPanel.test.ts` |
| Opening a part family never fails on the customer's name being blank | `POST /api/records` (no `customer` claim), `openTemplate`, `test_rfq_container.py` |
| Frontend has no geometry maths | `viewer.ts` only loads and frames |
| Wall thickness below the suggestion is reported with actual value and threshold | `dfm.py` `check_wall_thickness`, `test_dfm_wall_thickness.py` |
| A wall violation is highlighted in the preview and matches a list row | `deriver.py` `_paint_highlights`, `dfmPresentation.ts` |
| A wall violation never withholds the model (ADR-0007) | `test_dfm_wall_thickness.py`, `test_dfm_api.py` |
| Geometry-tier check's latency is visible | `geometryCheck()` in `dfmPresentation.ts` |
| `inspect.thickness`'s `min` semantics | `docs/research/thickness-min-semantics.md` |
| The deliverable ships the STEP file, the BOM, the unmet requirements and the design note | `deliverable.py`, `test_deliverable_export.py` |
| DFM detail is framed as 「设计说明」, never as 不合格 (ADR-0021) | `deliverable.DESIGN_NOTE_LEAD` / `DESIGN_NOTE_SCOPE`, `test_the_design_note_states_the_count_and_points_at_the_detail` |
| 「是否随附违规明细」 switch, default on; off changes nothing else | `GET /deliverable?include_violations=false`, `deliverableExport.ts`, `test_switching_the_detail_off_removes_the_design_note_and_nothing_else` |
| Deliverable wording is deterministic code, never an LLM call | `deliverable.py` constants, `test_the_wording_is_assembled_by_deterministic_code_not_a_model` |
| No deliverable while the density is unfilled (ADR-0018) | `main.deliverable` refusal, `deliverableExport.canExport`, `test_export_is_refused_while_the_density_is_unfilled` |
| The deliverable names the engine and template versions that built it | `deliverable._model_html`, `test_the_deliverable_names_the_engine_and_template_versions_that_made_it` |
| Exporting never rebuilds or rewrites the geometry it ships | `main._settle_for_delivery` + `record_tier.read`, `test_exporting_does_not_rewrite_the_geometry_it_ships` |
