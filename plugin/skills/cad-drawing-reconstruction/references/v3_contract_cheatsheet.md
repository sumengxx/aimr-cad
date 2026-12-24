# v3 Reconstruction Contract Cheatsheet

Always scaffold these 4 linked files via `solidworks_init_reconstruction_draft` instead of writing them from scratch.

## 1. `batch.json` (`schema_version: 3`)
Required exact top-level keys:
- `schema_version`: `3`
- `id`: batch slug (`[A-Za-z][A-Za-z0-9_-]{0,63}`)
- `scope`: `"nominal_drawing_geometry"`
- `assessment`: `"unseen_drawing_trial"` (or `"known_reference_transfer"`)
- `items`: list of 1 reference item (for single-part MCP):
  - `id`: part ID (`P01_Pin`)
  - `role`: `"reference"`
  - `requirements_file`: path to `requirements.json`
  - `drawing_audit_file`: path to `drawing_audit.json`
  - `task_requirements_file`: path to `task_requirements.json`
  - `instruction`: AIMR Schema v2 dict (`version: "2.0"`, `name`, `units: "mm"`, `features: [...]`)

## 2. `requirements.json` (Independent Metrology Table)
- `sources`: `[{"path": "...", "sha256": "<64-hex>", "page": 1}]` — must match actual file SHA!
- `checks`: independent measurements derived from the drawing (NOT from the CAD script):
  - `body_count`: expected solid body count (`1`)
  - `dims_mm`: `[dx, dy, dz]` bounding box envelope with `tol_mm`
  - `cylinder`: exact `axis`, `radius_mm`, `center_mm`, `tol_mm`
  - `ray_group`: list of 3D probes `{origin_mm, dir, expected_intervals_mm}` — **every `origin_mm` MUST lie strictly outside the solid bounding box!**
  - `volume`: analytical nominal volume (`mm³`) computed from drawing geometry formulas
  - `manual`: critical unknown/unmodeled item that intentionally blocks native execution until resolved
- Rule for `cut_sweep` and `cut_revolve`: MUST bind at least one critical `ray_group` check in `feature.verification_checks`.

## 3. `drawing_audit.json` (Rational Linear Closure + Coverage)
- `scope`: `"complete_part"` (required for native MCP release)
- `views`: every relevant view checked (`status: "reviewed"`)
- `dimensions`: explicit drawing dimensions + derived linear equations solved via exact rational Gaussian elimination (`SOLVED_UNIQUE`)
- `requirements`: maps every drawing requirement → planned `feature_ids` → `check_ids` + `check_bindings` (verifying numeric consistency across audit and metrology table!)

## 4. `task_requirements.json` (Source Unit & Anti-Ambiguity Contract)
- Declares `source_unit` (`"mm"` or `"inch"`), explicit source provenance, and dimension statuses (`"confirmed"` vs `"ambiguous"`).
- Any `"ambiguous"` dimension automatically blocks preflight (`AMBIGUOUS_DIMENSIONS`) before any SolidWorks COM call is made.
