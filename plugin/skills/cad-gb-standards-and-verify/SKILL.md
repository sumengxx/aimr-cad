---
name: cad-gb-standards-and-verify
description: >-
  Apply GB/T & ISO mechanical engineering standards (tolerances/fits, flat keys, fasteners,
  undercuts), run 5-process DFM audits, generate GB/T 14689 A3 PDF + 8-layer AutoCAD DXF
  drawings, run 3D quadratic C3D10 static/modal FEA, and execute 3D SIMP topology optimization.
  Use when designing from text specs, auditing manufacturability, checking strength, or producing
  factory release packages.
---

# GB/T Engineering Standards, DFM, Drawings & 3D FEA

Use AIMR's deterministic engineering calculators and open-source CAE solvers instead of guessing handbook tables or hand-waving structural safety.

## 1. Read Authoritative Catalogs First (Zero Guessing)
Query these built-in MCP resources before choosing materials, fits, fasteners, or tolerances:
- `aimr://spec/schema-v2` — Complete Schema v2 parametric modeling grammar
- `aimr://catalog/materials` — Standard grades (`Q235B`, `45_QT`, `40Cr_QT`, `304`, `6061_T6`, `HT250`) with elastic/yield/density constants
- `aimr://catalog/gdt-fits` — Computable GB/T 1800.1/2-2020 hole/shaft fit presets (`H7/g6`, `H7/h6`, `H7/js6`, `H7/k6`, `H7/n6`, `H7/s6`, etc.)
- `aimr://catalog/cots` — 12 GB/ISO standard hardware & transmission families (GB/T 70.1, 5782, 6170, 97.1, 1096, 276, 297, 894.1, 1357 involute spur gears, 898 double-end studs, 119.1 dowel pins, 893.1 bore circlips, 3452.1 O-rings)
- `aimr://catalog/dfm-rules` — 5-process manufacturability audit rules (CNC, sheet metal, turning/grinding, injection molding, 3D printing)
- Tool `ask_gb` — Quick lookup for GB/T standards, tap drills, clearance holes, and keyway dimensions.

## 2. Standard Hardware, Fasteners & Transmission Parts (`generate_cots_standard_part`)
- Do NOT hand-model standard hex bolts, socket head cap screws, double-end studs (`double_end_stud`), nuts, washers, dowel pins (`dowel_pin`), flat keys, rolling bearings, shaft/bore retaining rings (`shaft_circlip` / `bore_circlip`), O-rings (`o_ring`), or standard involute spur gears (`spur_gear` with optional GB/T 1096 `keyway`).
- Call `generate_cots_standard_part` to generate exact GB/ISO catalog dimensions, mating groove specs, mass, and optional 3D `.STEP` solid.

## 3. Zero-COM Modeling, Direct B-Rep Edit & Independent Acceptance
- Parametric build: `occ_validate_and_autofix` → `occ_build_part` → `occ_measure_and_accept_step`.
- Modifying an existing `.STEP`: `import_external_step` → `occ_inspect_step_topology` (inspect `F1..Fn` faces & `E1..Em` edges) → `occ_direct_edit_step` (`hole_on_face`, `extrude_on_face`, `fillet_edges`, `chamfer_edges`, `resize_cylindrical_hole`).

## 4. Manufacturability (DFM), Drawings & Factory Release
- Call `dfm_audit_part` before releasing any part to catch thin walls, unreachable deep pockets, sharp internal corners, missing bend reliefs, or unconfirmed material/heat-treatment provenance.
- Call `render_gb_drawing` to generate a zero-overlap **GB/T 14689 A3 vector PDF** (with real OpenCASCADE `A-A` clipped 45° section hatch + GD&T + roughness) AND an editable **8-layer AutoCAD R12 `.dxf`**.
- Call `build_factory_release_pack` to package `01_Native_CAD`–`06_DFM_Receipt` + UTF-8-BOM EBOM/MBOM + SHA-256 verification manifest.

## 5. Independent 3D Structural FEA & Lightweighting
- Static + Modal verification (`sw_solver_calls = 0`): call `run_fea_c3d10` (in-memory Gmsh + SciPy quadratic `C3D10` solver with equilibrium residual check `< 1e-4`, consistent-mass modal frequencies, and exact quadratic T6 normal surface/hydraulic pressure loads via `pressure_mpa` + `pressure_region="face" | "internal_cavities" | "radial_bore"`).
- Lightweighting: call `list_topology_presets` / `run_topology_optimization_3d` (3D `HEX8` SIMP with binary 0/1 FEA re-verification and watertight OpenCASCADE `.STEP` export).

## 6. Manufacturing & Process Playbooks (Load On Demand)
- **Multi-Bend Sheet Metal, Bent-Leg Cutouts, `2.5t+R` DFM & 1:1 Laser-Cut Flat DXF (S9)**: [references/01_sheet_metal_multibend_and_flat_dxf.md](references/01_sheet_metal_multibend_and_flat_dxf.md)
- **Drafted Injection-Molded / Die-Cast Housings, Uniform-Wall Shelling & Parting-Plane Undercut Audits (S13)**: [references/02_drafted_injection_molding_and_parting_audit.md](references/02_drafted_injection_molding_and_parting_audit.md)
- **C3D10 Static and Modal FEA, 3D SIMP and CNC Lightweighting (S15)**: [references/03_fea_c3d10_and_simp_topology_closed_loop.md](references/03_fea_c3d10_and_simp_topology_closed_loop.md)
