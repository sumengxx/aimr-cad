---
name: cad-editable-assembly
description: >-
  Assemble verified 3D CAD components into editable SolidWorks (.SLDASM) or OpenCASCADE
  multi-part assemblies with real coaxial/coincident/distance mates, zero double-fixed locks,
  3D Boolean clash detection, and closed-loop kinematic verification. Use whenever assembling
  multiple parts or auditing assembly interference and motion.
---

# Editable Mechanical Assemblies & Interference Verification

Engineers reject AI-built assemblies that lock every component as `Fixed` and discard mates. Use this workflow so the delivered `.SLDASM` / `.STEP` stays 100% editable and interference-free.

## Core Rules for Editable Mates
1. **Fix ONLY the Base Component**: Exactly one top-level base/frame component is fixed. Every other static or moving component must be positioned via real geometric mates (`coaxial`, `coincident`, `distance`, `parallel`, `concentric`, `gear_ratio`).
2. **No Silent Fixed Fallback**: If a mating cylindrical bore or planar face cannot be matched, STOP and report the missing mate reference rather than silently setting the part `Fixed`.
3. **Preserve Static Mates**: Static components (end caps, covers, pedestals, fasteners) do NOT need fake motion sampling — they must retain their real editable mates in the SolidWorks mate tree!

## Workflow A: Native Editable SolidWorks Assembly (`solidworks_assemble_editable`)
1. Verify every child `.SLDPRT` exists and passed its own geometry verification.
2. Prepare a declarative assembly plan JSON listing `components` (with explicit `fixed: true` ONLY on the base) and explicit `mates` (`coaxial` / `coincident` / `distance` with face/axis references).
3. Run **offline preflight**:
   ```
   solidworks_assemble_editable(mode="preflight", plan_path="<plan.json>")
   ```
   - Checks component existence, blocks double-fixed non-base components, checks mate completeness, and returns `preflight_sha256`.
4. Query `solidworks_get_native_host` (confirm single idle PID, no active solvers, no pending guards).
5. Run **guarded native assembly build**:
   ```
   solidworks_assemble_editable(
     mode="build",
     plan_path="<plan.json>",
     preflight_sha256="<digest>",
     native_pid=<pid>,
     run_id="<unique_run_id>"
   )
   ```
6. Verify the returned evidence:
   - `editable_mates_verified == true`
   - `mate_count >= expected` and zero mate errors after read-only reopen
   - `interference_count == 0` (excluding explicitly declared nominal thread-envelope pairs if any).

## Workflow B: Pure Open-Source Zero-COM Assembly & Kinematics (Cross-Platform)
When SolidWorks is unavailable or you need fast cross-platform clash & kinematic sweeps:
1. Call `occ_assemble_and_check_clash` with `.STEP` or Schema v2 parts + mate specs (`axis_align`, `face_coincident`, `bolt_circle_align`, `on_top`, etc.) to compute exact OpenCASCADE `occ.intersect` interference volumes (`mm³`), exact 3D B-rep minimum clearances (`clearance_summary.min_positive_clearance_mm` via `occ.getDistance`), single-part `helical` screw motion joints (`pitch_mm` + `drive_unit`), and combined `.STEP` + WebGL `assembly.mesh.json` (with red 3D clash overlay meshes if collisions exist).
2. For closed-loop linkages or geared mechanisms (crank-slider, 4-bar, gear trains), call `solve_mechanism_gcs` (SE(3) Rodrigues solver with branch continuity and dead-point detection) and `build_mechanism_simulation` for full-cycle 3D swept collision checks!
3. Generate a shop-floor A3 assembly drawing (balloons + GB/T 10609.2 BOM) directly from any custom `out_dir` or authorized workspace via `render_gb_drawing(mode="assembly", assembly_id=..., step_path=...)` (or `assembly_report_path`), or build a 6-folder SHA-256 factory archive via `build_factory_release_pack`.

### Assembly Playbooks (Load On Demand)
- **Single-Sheet Multi-Part Assemblies, Fastener Grids & Coupled Geared Motion (S8)**: [references/01_single_sheet_multipart_and_coupled_motion.md](references/01_single_sheet_multipart_and_coupled_motion.md)
- **Eccentric Slider Pumps, Cardan-Circle Kinematics & 360° Dynamic Clash Sweeps (S12)**: [references/02_eccentric_slider_mechanisms_and_dynamic_clash.md](references/02_eccentric_slider_mechanisms_and_dynamic_clash.md)
- **Complete Industrial Systems Playbook (Coupled Helical/Geared Sweeps, Datum Matrix, Non-Billet DFC & 7-Folder Release, v1.7.1)**: [references/03_industrial_system_trilogy_playbook.md](references/03_industrial_system_trilogy_playbook.md)
