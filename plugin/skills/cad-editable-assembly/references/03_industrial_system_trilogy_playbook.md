# Complete Industrial Mechanical Systems Playbook (v1.7.1 · 125-Instance Trilogy Lessons)

Distilled from end-to-end engineering, modeling, clash sweeping, multi-physics C3D10 FEA, CNC costing, and factory release packaging across three complete industrial systems (**40-pc Crank-Slider Stamping Press**, **33-pc 16 MPa External Gear Hydraulic Pump**, and **52-pc Dual-Rail 1610 Leadscrew Linear Stage**).

## 1. Schema v2 Datum-Plane Coordinate Matrix (Zero Sign Mistakes)
Always verify `(u, v, w)` world mapping before placing datum features:
- `plane: "front"` → `extrude`: `(u, v, w) = (X, Y, Z)` | `hole` & `cut(from_plane=True)`: `(u, v, w) = (X, Y, Z)`
- `plane: "top"` → `extrude`: `(u, v, w) = (X, -Z, Y)` | `hole` & `cut(from_plane=True)`: `(u, v, w) = (X, +Z, Y)`
- `plane: "right"` → `extrude`: `(u, v, w) = (-Z, Y, X)` | `hole` & `cut(from_plane=True)`: `(u, v, w) = (Y, +Z, X)`
- Signed `start_offset < 0` is natively supported on `extrude`, `hole` (since v1.7.1), `cut(from_plane=True)`, `helix`, `sweep`, `rib`, `sphere`, and `angled`.
- Multi-boss parts bridged by a connecting shank (e.g., `BIG_END` + `SMALL_END` + `SHANK_BEAM`) are audited via complete **connected-component graph connectivity** (v1.7.1), eliminating ordering false positives while still catching genuinely floating `merge: true` bodies.

## 2. Real 3D Helical Threads, Circlip Grooves & Fastener Tap Hygiene
- **Exact-OD Ground Leadscrews (`op: "helix", mode: "cut"`)**: Start from an analytical ground shaft bar (`r = d_nom / 2 - 0.1 mm`) and cut the helical ball-race / trapezoidal groove inward (`mode: "cut"`). OpenCASCADE automatically applies the S10 single-seam rotated analytical cylinder (`+0.42 rad`) for BOTH `mode="cut"` and `mode="add"` (v1.7.1), guaranteeing zero OD overshoot and clean meshing. Keep continuous loft turns `<= 12` for snappy assembly clash sweeps (`< 30 s`), and model turned `GB/T 894` circlip grooves (`d_groove < circlip_id`) so retaining rings sit with zero B-rep interference.
- **Zero-False-Clash Tapped Holes in 3D Assemblies**: When assembling smooth-shank COTS bolts (`GB/T 70.1` / `5782` nominal diameter `d`) into tapped bores, size the 3D CAD nominal bore to `d + 0.2 mm` so exact B-rep `occ.intersect` returns `0` clashes without exemptions, while calling out `M{d}-6H` thread specs on drawings and VDI 2230 calculations.
- **Compact Double-Flat Nut Flanges & Wrench Bays**: Always check radial bolt-head clearance (`r_bc + r_head`) against adjacent linear rails, saddle relief bays, and top worktable undersides before building; truncate nut flanges top/bottom (HIWIN/THK double-flat style) when axial height is tight.

## 3. Coupled Multi-DOF Motion Sweeps & Animated Offline 3D HTML
- **Counter-Rotating Gear Trains (1:1 or N1:N2)**: Use `occ_assemble_and_check_clash` with `motion_joints` (`type: "revolute"`, `min_val: 0, max_val: 360, steps: 11`) + `coupled_drives` (`ratio: -z1/z2`, opposing `pivot_mm`).
- **Leadscrew Coupled Linear-Helical Stroke**: Drive the carriage group with `type: "prismatic"` (`min_val: -stroke/2, max_val: +stroke/2, steps: 11`) coupled via `coupled_drives` (`type: "revolute"`, `ratio: 360.0 / lead_mm` deg/mm) on the leadscrew + coupling + shaft circlips!
- **Synchronized 3D WebGL Player**: Assemble 24–25 stations of column-major 4×4 transforms (`m.T.reshape(16)`) in `.mechanism.mesh.json` (`mechanism_stations` + `poses`) and pass to `export_interactive_3d_html` for a single-file offline interactive viewer.

## 4. Multi-Physics FEA, Non-Billet Costing & 7-Folder Release Packaging
- **Conservative ISO `d3` Root-Shaft Modal FEA**: For long multi-turn threaded leadscrews, run static thrust + torsion + 4-mode eigenvalue FEA (`run_fea_c3d10`) on the exact minor-diameter (`d3`) stepped root shaft — strictly conservative (lower natural frequency, higher stress) and solves cleanly in `< 3 s` with `negative_jacobians = 0`. Disclose the `d3` structural-equivalent modeling scope transparently per Red Line #6.
- **Thermo-Hydraulic & Bore-Supported FEA**: Always apply `fixed_bores` (real mounting/bushing bore walls) instead of clamping flat exterior faces, and test operating thermal delta (`delta_temp_c`) alongside internal cavity pressure (`pressure_mpa`) to catch brittle cast-iron limits early (e.g., `HT250 → 45_QT` remediation).
- **Non-Billet DFC Awareness (v1.7.1)**: `estimate_cnc_manufacturing` flags non-billet geometries (`COTS_BEARING_BALL`, `CNC_SPRING_COILING`, `CNC_TUBE_BENDING`) automatically so engineers never budget solid-billet 5-axis milling for bent hydraulic tubes, helical springs, or standard balls.
- **Complete 7-Folder Factory Release Pack (v1.7.1)**: Pass STEP + DXF + GB A3 PDF PLUS optional `.html` / `.png` / `.glb` / `.3mf` visual QA files into `build_factory_release_pack`; multi-body assembly `.STEP` files and COTS hardware (`GB*`, `Bearing_*`, `NEMA*`) are automatically exempted from single-part CNC DFM blocking while visual QA assets are SHA-256 checksummed inside `07_Interactive_3D_and_Visual_QA/`.
