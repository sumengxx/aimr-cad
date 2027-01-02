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
- `aimr://catalog/cots` — 16 GB/ISO standard hardware & transmission families (GB/T 70.1, 5782, 6170, 97.1, 1096, 276, 297, 894.1, 1357 involute spur & helical gears, 12368 90° bevel gears, ISO 13050 GT2/3M/5M/8M timing pulleys, GB/T 5272/5843 jaw & rigid shaft couplings, 898 double-end studs, 119.1 dowel pins, 893.1 bore circlips, 3452.1 O-rings)
- `aimr://catalog/dfm-rules` — 5-process manufacturability audit rules (CNC, sheet metal, turning/grinding, injection molding, 3D printing)
- Tool `ask_gb` — Quick lookup for GB/T standards, tap drills, clearance holes, and keyway dimensions.

## 2. Standard Hardware, Fasteners & Drivetrain Parts (`generate_cots_standard_part`)
- Do NOT hand-model standard hex bolts, socket head cap screws, double-end studs (`double_end_stud`), nuts, washers, dowel pins (`dowel_pin`), flat keys, rolling bearings, shaft/bore retaining rings (`shaft_circlip` / `bore_circlip`), O-rings (`o_ring`), involute spur gears (`spur_gear`), helical gears (`helical_gear`, optional `helix_angle_deg`/`hand`), 90° straight bevel gears (`bevel_gear`, optional `mate_teeth`), GT2/3M/5M/8M timing pulleys (`timing_pulley`), or elastomeric jaw / rigid flanged shaft couplings (`shaft_coupling`, `coupling_type="jaw"|"rigid_flange"`).
- Call `generate_cots_standard_part` to generate exact GB/ISO catalog dimensions, mating groove specs, mass, and optional watertight 3D `.STEP` solid.

## 3. Zero-COM Modeling, Direct B-Rep Edit, STEP Feature Recognition, 3D Diff & Handbook Calculators
- Parametric build: `occ_validate_and_autofix` → `occ_build_part` → `occ_measure_and_accept_step` (supports 3D multi-bend spatial hollow pipes via `op: "sweep"` + `wall_thickness`, hybrid blanks / instant mold cavities via `op: "import_step"`, zero-font 3D engraved/embossed vector lettering via `op: "engrave_text"`, and 4-sided bent sheet-metal enclosure boxes with corner reliefs + 1:1 cross flat-pattern DXF via `op: "sheet_metal_base"` + `box_flanges`).
- External STEP reverse engineering & multi-body splitting: call `recognize_step_features` on any single-part or multi-body `.STEP` to automatically identify coaxial counterbores, countersinks, through/blind holes, Bolt-Hole Circle PCD patterns (`N×Ød on PCD ØD`), stepped-shaft journal tables, pairwise assembly contact/clearance matrices, and optionally export standalone per-body `.STEP` files (`split_bodies=true`).
- Modifying an existing `.STEP`: `import_external_step` → `occ_inspect_step_topology` (inspect `F1..Fn` faces & `E1..Em` edges) → `occ_direct_edit_step` (`hole_on_face`, `extrude_on_face`, `fillet_edges`, `chamfer_edges`, `resize_cylindrical_hole`).
- Exact 3D B-Rep CAD Diff ("Git Diff for 3D CAD"): call `occ_compare_steps(step_a, step_b)` to verify Rev A vs Rev B ECOs or SolidWorks-vs-OpenCASCADE parity with exact 3D Boolean `added`/`removed` volumes, volumetric IoU, bidirectional surface Hausdorff deviation, and a 4-view Red/Green/Grey diff PNG.
- Standard fits, tolerance stack-ups & bolted joints: call `analyze_tolerance_and_joint` (`mode="iso_fit"` for ISO 286 / GB/T 1800.2 hole/shaft fits, `mode="tolerance_stackup"` for Worst-Case + RSS + 100k Monte-Carlo `Cp/Cpk/DPMO` + sensitivity ranking, and `mode="bolted_joint"` for VDI 2230 / ISO 898-1 preload, torque, yield, separation, slip, and bearing pressure checks).
- Exact B-rep mass properties, inertia tensor & Robotics URDF / MuJoCo XML: call `analyze_mass_properties_and_urdf` on any single-body or multi-material `.STEP` (refuses unverified alloy names per anti-guess red line) to compute exact OpenCASCADE volume, CoM, surface area, 3×3 inertia tensor (CoM & origin, `kg·mm²` & SI `kg·m²`), principal moments/axes + unit quaternion, radii of gyration, SPD/triangle-inequality simulator checks, and ready-to-paste ROS URDF `<inertial>`/`<link>` & MuJoCo MJCF `<inertial>` XML.
- STEP AP242 semantic PMI & ISO 1101 / GB/T 1182 GD&T annotation: call `annotate_step_pmi_gdt` to bind A/B/C datums and 12 GD&T characteristics directly to real `.STEP` B-rep faces (`z_min`, `largest_bore`, `bore_d=10`, etc.), enforce ISO 1101 datum rules (blocks datums on form controls like flatness), compute exact MMC/LMC bonus tolerance & Virtual Condition boundaries, and emit an AP242-upgraded `.step` + CMM inspection plan JSON + 3D PMI callout sheet PNG.
- Drivetrain, bearing life, fatigue & springs: call `analyze_drivetrain_and_fatigue` (`mode="gear_iso6336"` ISO 6336 / GB/T 3480 spur/helical gear contact & bending strength, `mode="bearing_iso281"` ISO 281 `L10`/`L10h`/`S0` bearing rating life, `mode="fatigue_goodman"` Marin + Neuber `Kf` + Modified Goodman/Gerber/Soderberg/Basquin fatigue, and `mode="helical_spring"` rate/Wahl shear stress/buckling/surge frequency).

## 4. Manufacturability (DFM), 3D Wall-Thickness Heatmap, CNC Costing, Interactive 3D Viewer & Drawings
- Call `dfm_audit_part` before releasing any part to catch thin walls, unreachable deep pockets, sharp internal corners, missing bend reliefs, or unconfirmed material/heat-treatment provenance.
- Call `analyze_wall_thickness` to run 3D ray-cast surface wall thickness distribution analysis against process rules (`cnc_machining`, `injection_molding`, `die_casting`, `fdm_3d_print`, `sheet_metal`), pinpointing top-5 `(x, y, z)` thinnest hotspots and rendering a high-contrast 2×2 traffic-light 3D wall-thickness heatmap PNG.
- Call `estimate_cnc_manufacturing` to run B-rep driven CNC process planning (`2-Axis Turning`, `3-Axis Milling`, `3+2 Indexed / 5-Axis`), automatic non-billet process advisories (`COTS_BEARING_BALL`, `CNC_SPRING_COILING`, `CNC_TUBE_BENDING`), stock billet & Buy-to-Fly analysis, cycle-time breakdown, multi-quantity planning quotes (`1/10/100/1000`, USD/CNY), and geometry-backed DFC levers (always communicate clearly that quotes are planning-grade estimates, not binding shop quotes).
- Call `export_interactive_3d_html` to export ANY `.STEP/.STP`, `.assembly.mesh.json`, or `.mechanism.mesh.json` into a single 100% offline zero-CDN WebGL `.html` viewer (60 FPS orbit/zoom, real-time X/Y/Z clipping plane, exploded-view slider, 6-DOF mechanism animation playback, part tree, PNG snapshot).
- Call `render_gb_drawing` to generate a zero-overlap **GB/T 14689 A3 vector PDF** (with real OpenCASCADE `A-A` clipped 45° section hatch + GD&T + roughness) AND an editable **8-layer AutoCAD R12 `.dxf`**.
- Call `build_factory_release_pack` to package `01_Native_CAD`–`06_DFM_Receipt` + optional `07_Interactive_3D_and_Visual_QA` (`.html`/`.png`/`.glb`/`.3mf`) + UTF-8-BOM EBOM/MBOM + SHA-256 verification manifest (auto-exempts multi-body assembly STEPs and COTS standard hardware from custom single-part CNC DFM blocking).

## 5. Independent 3D Multi-Physics & Multi-Material Assembly Visual FEA & Lightweighting
- Single-part Static + Modal + Thermo-Elastic FEA (`sw_solver_calls = 0`): call `run_fea_c3d10` (in-memory Gmsh + SciPy quadratic `C3D10` solver with conformal zero-negative-Jacobian untangling, `fixed_faces` / cylindrical `fixed_bores` mounting constraints, distributed force, pure `torque_nm`, quadratic T6 normal/cavity `pressure_mpa`, uniform `delta_temp_c` thermal stress, optional 2-level `verify_convergence=true`, 2×2 Z-buffered Von Mises stress PNG via `render_stress_png=true`, AND single-file zero-CDN **interactive 3D WebGL FEA stress & live harmonic deformation HTML** via `render_interactive_html=true`).
- Multi-material conformal bonded assembly FEA (`sw_solver_calls = 0`): call `run_assembly_fea_c3d10` for 2–12 touching `.STEP` parts (`occ.fragment` shared-node C0 bonded interfaces, independent per-part `E`/`nu`/`yield`/`rho`/`cte`, differential thermal expansion stress across dissimilar metals, bonded connectivity guard, per-part safety factors + weakest-link `governing_part_id`, multi-material consistent-mass modal eigenvalues, 2×2 assembly Von Mises stress PNG, AND `render_interactive_html=true` interactive 3D WebGL FEA viewer).
- Lightweighting: call `list_topology_presets` / `run_topology_optimization_3d` (3D `HEX8` SIMP with binary 0/1 FEA re-verification and watertight OpenCASCADE `.STEP` export).

## 6. Manufacturing & Process Playbooks (Load On Demand)
- **Multi-Bend Sheet Metal, Bent-Leg Cutouts, `2.5t+R` DFM & 1:1 Laser-Cut Flat DXF (S9)**: [references/01_sheet_metal_multibend_and_flat_dxf.md](references/01_sheet_metal_multibend_and_flat_dxf.md)
- **Drafted Injection-Molded / Die-Cast Housings, Uniform-Wall Shelling & Parting-Plane Undercut Audits (S13)**: [references/02_drafted_injection_molding_and_parting_audit.md](references/02_drafted_injection_molding_and_parting_audit.md)
- **C3D10 Static and Modal FEA, 3D SIMP and CNC Lightweighting (S15)**: [references/03_fea_c3d10_and_simp_topology_closed_loop.md](references/03_fea_c3d10_and_simp_topology_closed_loop.md)
