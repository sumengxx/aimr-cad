# S13 Playbook: Drafted Injection-Molded / Die-Cast Housings, Uniform-Wall Shelling & Parting-Plane Undercut Audits

> **When to load**: Plastic injection-molded enclosures (`ABS`, `PC`, `PA66`, `POM`), aluminum/zinc die castings (`ADC12`, `ZL102`), or any part requiring **real B-rep `draft_angle` taper**, **uniform-wall `shell`**, **anti-sink-mark cored bosses & `0.6t` drafted ribs**, and **2-plate mold A/B-side die-lock undercut verification**.

## 1. Exact OpenCASCADE `draft_angle` Sign & Surface Rules

In Schema v2 (`src/core/occ_builder.py`), `draft_angle` (degrees) matches SolidWorks sign convention:
- **`draft_angle > 0` = Draft INWARD**: cross-section shrinks inward by `depth * tan(draft_angle)` along the extrusion/cut direction (`normal` for `extrude`, `reverse ? +normal : -normal` for `cut`).
  - `circle` → exact analytical **`occ.addCone`** (`Cone` B-rep face).
  - `rect` / `polygon` → exact analytical **planar polyhedron** (`N + 2` true `Plane` faces, zero B-splines!).
  - `path` (lines + tangent corner arcs) → exact parallel-offset ruled loft (`addThruSections(..., makeSolid=True, makeRuled=True)`).
  - `rib` → exact analytical **planar tapered polyhedron** narrowing from root thickness `t` to `t - 2 * h * tan(draft_angle)`.
- **`draft_angle < 0` = Draft OUTWARD**: expands outward along the feature direction — use with extreme caution as it creates die-lock undercuts unless placed on the opposite side of a parting plane.

## 2. Mandatory Mold Feature Order (Fillet-Before-Shell + Embedment)

1. **Always draft & corner-fillet BEFORE `op="shell"`**:
   - Build the outer drafted prism (`rect`/`polygon` with `draft_angle = 1.5°–3.0°`) first → apply vertical corner fillets (`F01.vertical_corners`, `R_out >= 1.5 * t` so `R_in = R_out - t >= 0.5 * t`) → THEN run `op="shell"` (`open_faces: ["F01.bottom"]`, `thickness = t`).
   - `feature_layering.py` preserves pre-shell fillets ahead of `shell`, so `occ.addThickSolid` automatically propagates BOTH uniform wall thickness `t` AND exact `draft_angle` onto every interior cavity wall and inner corner fillet!
   - **Never call `addThickSolid` directly on a `path`-lofted solid with B-spline corner faces or compound 3-edge spherical roof-to-corner fillets** — put corner fillets pre-shell (`R_out >= 1.5t`) and exterior roof perimeter fillets (`R < t`) post-shell.
2. **Embed internal bosses & ribs into the roof (`>= 0.5–1.0 mm`)**:
   - Never start internal hanging bosses or ribs exactly coplanar with the interior ceiling (`Z = H - t`), or OpenCASCADE `occ.fuse` can leave kissing separate bodies!
   - Start internal bosses/ribs `0.8–1.0 mm` inside the roof thickness (`Z = H - t + 1.0`, `reverse: True`, `draft_angle: 1.0–1.5°`) so every internal feature fuses cleanly into a single watertight solid (`bodies == 1`).
3. **Anti-Sink-Mark Wall Proportions (Injection Molding DFM)**:
   - Nominal shell wall `t`: `1.5–3.5 mm` (`ABS` typical `2.5 mm`).
   - Internal stiffening ribs: root thickness **`0.5t – 0.6t`** (`1.5 mm` for `2.5 mm` wall), height `<= 3t – 7t`, draft **`>= 0.5° – 1.0°` per side** widening toward the roof so the B-side core pulls straight out cleanly.
   - Cored screw bosses: outer draft **`1.0° – 1.5°`** narrowing toward the free tip, cored hole draft **`0.5° – 1.0°`** widening toward the open mouth (`cut` starting at boss tip into roof with `draft_angle > 0`!).
4. **Parting-Plane Mating Lip / Rabbet Step**:
   - Never overlap an external parting flange with the inner cavity wall at a zero-clearance boundary (even a `0.015 mm` mismatch leaves a horizontal `+Z` sliver ledge inside the cavity that traps the mold!).
   - Instead, step the inner opening outward by `0.5–1.0 mm` over the parting-flange height (`Z = 0..3 mm`) so the horizontal rabbet shoulder faces **`-Z` (B-side)** — zero die-lock AND functional lid alignment!

## 3. Automated 2-Plate Mold Die-Lock & Undercut Verification (`dfm_audit_part`)

Run `dfm_audit_part(step_path=..., process="casting_molding", material="ABS", pull_axis="Z")`:
1. **Signed A/B Mold-Half Classification**:
   - Side walls (`|n · pull| < 0.707`) with `|draft| < 0.5°` (plastic) / `< 1.0°` (casting) trigger **`DFM-BREP-ZERODRAFT` (`FAIL`)**.
   - Faces with `n · pull > 0` are assigned to **A-side (cavity, pulls `+pull`)**; faces with `n · pull < 0` to **B-side (core, pulls `-pull`)**.
2. **Vectorized 3D Ray-Occlusion Die-Lock Audit**:
   - Fires Möller–Trumbore visibility rays from each face's exposed surface triangles along its assigned mold opening direction (`+pull` or `-pull`).
   - Any face blocked by solid geometry along its opening path (reverse-draft pockets, internal overhangs, cross-holes, snap hooks, or sliver ledges) triggers **`DFM-BREP-UNDERCUT` (`FAIL`)** with exact `undercut_face_count`, `undercut_area_mm2`, and `mold_half`.
3. **Independent Section Metrology (`occ_slice_section`)**:
   - Verify actual measured wall taper `atan2(u_bot - u_top, dz) == draft_angle ± 0.05°`, normal wall thickness `(u_out - u_in) * cos(draft) == t ± 0.03 mm`, boss taper, and rib tip thickness directly from independent B-rep scanlines.
