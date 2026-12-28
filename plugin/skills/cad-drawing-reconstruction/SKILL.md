---
name: cad-drawing-reconstruction
description: >-
  Reconstruct editable 3D CAD parts (native SolidWorks .SLDPRT or pure OpenCASCADE .STEP)
  from mechanical engineering drawings (images, PDFs, DXF) with mandatory zoom-cropping,
  zero-guess dimension closure, preflight fingerprinting, and independent B-rep verification.
  Use whenever the user asks to model a part from a drawing, photo, PDF, or DXF.
---

# Engineering Drawing → Verified Editable 3D CAD

Follow this deterministic 7-step workflow so your first native CAD commit has minimal errors and verifiable B-rep accuracy.

## Step 1: Triage & Zoom-Crop the Drawing First
- If the source is a vector **DXF or vector PDF**, call `vector_read_drawing` first to extract deterministic 2D geometry (`0` vision guessing).
- If the source is a **raster image, scanned PDF, or dense multi-part sheet**, ALWAYS call `cad_crop_drawing_region` first:
  1. Start with `mode="grid"` (`rows=2, cols=2, overlap_pct=12`) or zoom specific BOM regions with `mode="box"` (`scale=2.0..3.0`).
  2. Read the title block (units, projection angle, general tolerance) AND every BOM row before deciding which parts are fully defined.
  3. **Never assume a title block label like "Sheet 3 of 3" means parts are missing** — check every detail view on the page first!
  4. Separate **custom machined/cast parts** from **standard COTS fasteners/bearings** (which can be generated directly with `generate_cots_standard_part`).

## Step 2: Build an Independent Dimension & Feature Ledger
Before writing CAD instructions, classify every dimension into one of three buckets:
1. **Explicitly dimensioned**: value + exact source view (e.g. `Ø21`, Front Detail 6).
2. **Uniquely derived**: exact formula from explicit dimensions + visible geometric relation (e.g. step height `36 - 23 = 13 mm`, concentric/tangent/symmetric).
3. **Unconfirmed / Conflicting**: unclear callout, missing depth, or conflict between detail view and BOM (e.g. `57/25` vs `55/22`). Keep BOTH values recorded and mark `status: "ambiguous"` or `manual` + `critical: true` so preflight blocks until the user clarifies.

### Mandatory Extra Gate for Castings, Ribs & Compound Sections
Whenever the drawing has **ribs/stiffeners, mounting ears, internal flow passages, or compound/offset sections (`A-A`, `B-B`)**, read [references/rib_and_section_reading.md](references/rib_and_section_reading.md) BEFORE modeling and enforce all 5 rules:
- **GB/T 4458.6 Longitudinal Rib Rule**: unhatched regions in a longitudinal section can be *solid ribs*, not cavities; never 360°-revolve an asymmetric compound section (`A-A` cutting rib on one side and ear/lug on another).
- **Section-Plane Scope Binding (`section_scopes`)**: locate the cutting line on the parent view first; bind section dimensions strictly to the cut segment (`provenance: "section_direct"`). Never silently propagate a radial-rib or adjacent-section dimension onto an uncut sloped segment (if trialed in a `reference_subset`, declare `provenance: "assumption"`).
- **Pre-Build Local Section Topology Card (`junction_continuity`)**: declare `must_be_solid_check_ids` and `must_be_void_check_ids` across every rib-to-shell/ear/passage junction so through-gaps and hidden back-face voids cannot slip past preflight.
- **Cast Rib "Up-To-Body + Cavity Trim" Rule**: extrude external stiffening ribs solidly into the parent shell/nozzle/ear wall and trim internal cavities/flow passages afterward — NEVER use a fixed blind depth that leaves an uncastable back-face air pocket behind the rib.
- **Post-Build Two-Section Audit (`occ_slice_section`)**: slice any `.STEP` solid along longitudinal + transverse rib planes to verify zero `RIB_BACK_VOID`, zero `UNINTENDED_THROUGH_GAP`, and zero `CAVITY_INTRUSION`, and inspect the rendered section PNG visually.

## Step 3: Scaffold the v3 Reconstruction Contract
- Read `aimr://solidworks/v3-batch-contract` and `aimr://solidworks/minimal-v3-example` if you need exact JSON fields (or consult [references/v3_contract_cheatsheet.md](references/v3_contract_cheatsheet.md)).
- Call `solidworks_init_reconstruction_draft` with `source_path`, `part_id`, `part_name`, and `known_dimensions`. It automatically computes `source_sha256` and creates valid linked v3 files (`batch.json`, `requirements.json`, `drawing_audit.json`, `task_requirements.json`).
- Populate the modeling features in dependency order:
  1. Main body / datum base (`extrude` or `revolve`)
  2. Secondary bosses / ribs / flanges (prefer semantic face references `on: "F1.top"`)
  3. Internal cavities / blind cuts / stepped holes / `cut_revolve` / `cut_sweep`
  4. Threads (`cosmetic_thread`), chamfers, and edge fillets last.
- Populate `requirements.json` with **independent checks** transcribed from the drawing (`dims_mm`, `body_count`, `cylinder`, `ray_group` with origins strictly OUTSIDE the solid envelope, analytical `volume_mm3`, `thread` / `edge_blend_group`).

## Step 4: Offline Zero-COM Preflight (Mandatory Gate)
- For **native SolidWorks**: call `solidworks_preflight_reconstruction(batch_path=...)`.
  - Fix every reported issue (`DRAWING_AUDIT_INCOMPLETE`, `TASK_REQUIREMENTS_NOT_CLOSED`, `AMBIGUOUS_DIMENSIONS`, `FEATURE_PLAN_INVALID`, `RAY_ORIGIN_IN_ESTIMATED_BODY_ENVELOPE`).
  - Only when `status == "ready_for_native"` do you receive the cryptographic `preflight_sha256`. Any edit to the drawing, recipe, audit, or requirements invalidates the digest — re-run preflight after every edit!
- For **zero-SolidWorks / cross-platform OpenCASCADE**: call `occ_build_and_audit_reconstruction` (runs the full anti-guess `drawing_audit.preflight` → OpenCASCADE build → independent read-only STEP reopen B-rep & 3D ray-section verification → 3D cutaway visual preview in one closed loop!), or manually chain `occ_validate_and_autofix` → `occ_build_part` → `occ_measure_and_accept_step` → `occ_render_step_preview`.
- **Visual Self-Check (Mandatory for Complex Castings / Assemblies)**: after building any complex part or assembly `.STEP`, call `occ_render_step_preview(step_path=..., section_plane='y'|'x'|'z')` and visually inspect the rendered 3D multi-view + cutaway PNG against the source drawing to catch orientation, rib-termination, or flow-passage mistakes immediately (optionally pass `export_glb=true` / `export_3mf=true` for interactive web/3D-print handover).

## Step 5: Guarded Native Build (With Async Support for Complex Parts)
1. Call `solidworks_get_native_host` (zero COM). Verify:
   - Exactly **one** idle SolidWorks PID (`len(solidworks_pids) == 1`),
   - `solver_processes == []`,
   - `pending_guards == []`.
2. Call `solidworks_build_reconstruction` with `batch_path`, `preflight_sha256`, `native_pid`, and a fresh `run_id`.
   - For simple parts (< 40 s), synchronous call (`async_mode=false`) returns directly.
   - For complex multi-feature castings/housings (60–150 s), pass `async_mode=true` to avoid MCP client timeouts, then poll `solidworks_read_reconstruction_result(run_id=...)` until `status != "running"`.
   - If modifying an already-verified `.SLDPRT` (e.g., adjusting a blind cut depth, tweaking a named dimension `D1@Sketch2`, or appending finishing fillets/chamfers without rebuilding the whole tree), use `solidworks_edit_part` (`mode="preflight"` → `mode="inspect"` to read exact feature/dimension/sharp-edge coordinates → `mode="apply"` with `preflight_sha256` & live `native_pid`; see `aimr://solidworks/edit-guide`).
- If resuming from a verified checkpoint, pass the same `resume_checkpoint` to BOTH preflight and build.

## Step 6: Independent Verification & Read-Only Reopen Audit
- Inspect `solidworks_read_reconstruction_result(run_id=...)`:
  - Confirm `native_geometry_verified == true`, `read_only_reopen_verified == true`, and all critical checks passed on BOTH `observed` and `reopened` phases.
  - Visually inspect the generated `preview.png` if available.
  - If any critical check fails (`drawing_mismatch` / `needs_review`), diagnose the exact geometric delta from `observed.actual` and `critical_checks` — NEVER relax tolerances or fabricate expected values to force a pass!

## Step 7: Honest Handover
Report to the user:
- Delivered `.SLDPRT` / `.STEP` path + SHA-256 + preview image,
- Verified nominal scope (number of critical checks passed, reopen status),
- Explicit list of any remaining unconfirmed dimensions, conflicts, or out-of-scope details.

For hard-won CAD traps (plane coordinate signs, blind cut depths, C1 seam rays, sub-feature threads, revolved half-profiles), read [references/pitfalls_r1_r12.md](references/pitfalls_r1_r12.md).

### Shape-Family Modeling Playbooks (Load On Demand)
- **Castings, Ribs & Compound Sections**: [references/rib_and_section_reading.md](references/rib_and_section_reading.md)
- **Dual-Sided Cast Lids, Multi-Arc Tangent Contours & Pockets (S3)**: [references/shape_playbooks/03_dual_sided_lids_and_tangent_contours.md](references/shape_playbooks/03_dual_sided_lids_and_tangent_contours.md)
- **Multi-Thickness Shells, Hollow Domes, Internal Ribs & Angled Arch Holes (S4)**: [references/shape_playbooks/04_multithickness_shell_and_ribs.md](references/shape_playbooks/04_multithickness_shell_and_ribs.md)
- **Swept Elbows, Multi-Port Manifolds & Internal Passages (S5)**: [references/shape_playbooks/05_swept_elbows_and_passages.md](references/shape_playbooks/05_swept_elbows_and_passages.md)
- **Variable-Section 3D Lofts, Curved Centerlines & Spatial Transitions (S6)**: [references/shape_playbooks/06_variable_lofts_and_spatial_curves.md](references/shape_playbooks/06_variable_lofts_and_spatial_curves.md)
- **Oblique Valve Bodies, Sloped Cast Arms & Swept Obround Passages (S7)**: [references/shape_playbooks/07_oblique_passages_and_valve_bodies.md](references/shape_playbooks/07_oblique_passages_and_valve_bodies.md)
- **Helical Compression Springs, 3D Solid Screw Threads & GB/T 6403.5 Turned Shafts (S10)**: [references/shape_playbooks/08_helical_springs_threads_and_turned_shafts.md](references/shape_playbooks/08_helical_springs_threads_and_turned_shafts.md)
- **6-Face Multi-Axis Cast Enclosures, Datum Frames & Non-GB DIN/ISO Chamfers (S11)**: [references/shape_playbooks/09_multi_face_cast_enclosures_and_datum_frames.md](references/shape_playbooks/09_multi_face_cast_enclosures_and_datum_frames.md)
- **Centrifugal Pump Volute Casings, Variable-Section Spiral Lofts & Curved-Wall Ribs (S14)**: [references/shape_playbooks/10_volute_spiral_casings_and_curved_ribs.md](references/shape_playbooks/10_volute_spiral_casings_and_curved_ribs.md)
