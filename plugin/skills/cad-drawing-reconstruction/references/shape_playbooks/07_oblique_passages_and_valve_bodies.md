# Shape Playbook S7: Oblique Multi-Axis Valve Bodies, Sloped Cast Arms & Swept Obround Passages

Use this playbook whenever reconstructing cast valve bodies, hydraulic blocks, pump housings, or manifolds that combine:
- A thick rectangular baseplate with mixed-pitch counterbored mounting holes,
- A main cylindrical barrel with **stepped coaxial bores**, internal thread relief undercuts, and an **oblique 2-ear front flange** (e.g. `50°`),
- A **sloped lateral cast arm** (e.g. `-18°`) blended with concave casting fillets,
- **Non-circular (obround / stadium) internal fluid passages** (`cut_sweep`) bending from vertical bottom outlets through circular elbows into the main chamber, and
- **Rear wrench/pipe clearance troughs** cut into the baseplate behind the barrel end face.

---

## 1. Drawing Reading & Closure Checklist (Zero Guessing)

### 1.1 Compound Multi-Plane Sections (`A-A`, `B-B`, `C-C`)
Before authoring features, align every section view to one unified 3D world frame (typical valve body: `X` = left-to-right, `Y` = vertical up from baseplate bottom `Y=0`, `Z` = barrel axis with `Z=0` at symmetry section `A-A`):
1. **Cross-check stepped coaxial bore order from BOTH `B-B` and Front/Rear views**:
   - Never assume the front bore is smaller than the central chamber! Check the Front View concentric circles: if TWO bore circles are visible from the front (`Ø56` outer + `Ø50` inner), the front `35 mm` bore is **larger** (`Ø56`) than the `70 mm` central chamber (`Ø50`).
   - Verify the axial stack closes to the total barrel length: e.g., `35 + 70 + 6 (thread relief undercut) + 13 (M54×2) + 4 (Ø66 counterbore) = 128.0 mm`.
   - Verify thread relief undercut diameter strictly exceeds the internal thread major diameter (e.g. `Ø56 > M54×2` major `Ø54`, tap drill `Ø52`).
2. **Verify passage-to-chamber intersection before building**:
   - For an oblique passage leaving `(0, Y_axis)` at angle `θ` and bending via arc `R_b` to a vertical bottom outlet at `X_out`:
     - Arc center `X_c = X_out ± R_b` (inward toward barrel axis).
     - Exact tangency height `Y_c` so the circle `(X_c, Y_c, R_b)` is strictly `G1`-tangent to the ray from `(0, Y_axis)` at angle `θ`:
       - For right-down ray `(-α)` below `+X` (`X_c > 0`): `Y_c = Y_axis - (X_c * sin(α) + R_b) / cos(α)`.
       - For left-down ray `(-180° + β)` below `-X` (`X_c < 0`, `|X_c| = d`): `Y_c = Y_axis - (d * sin(β) + R_b) / cos(β)`.
     - Always verify the tangent-point distance `t` from `(0, Y_axis)` vs chamber radius `R_ch`: if `t > R_ch` (e.g. `26.95 mm > 25.0 mm`), there is a genuine straight oblique segment before the bend!
3. **Distinguish rear cylindrical clearance troughs from protruding bosses**:
   - When a Top View shows a narrow `20 mm` tab (`width = 2 * sqrt(R_barrel² - (Y_axis - t_base)²)` — e.g. `2 * sqrt(40² - 32²) = 48 mm`) between the barrel rear face (`Z = +54`) and baseplate rear edge (`Z = +74`), cross-check the **Rear View**!
   - If the Rear View shows the **full `360°` barrel outer circle dipping below `Y = t_base`** (down to `Y = Y_axis - R_barrel`), that feature is a **cylindrical clearance trough cut into the baseplate** (`op: "cut"`, circle `(0, Y_axis, R_barrel)` from `Z_barrel_end` through `Z_base_end`), NOT an upward boss.
4. **Verify outer arm concave blend analytically in 2D**:
   - Build the concave casting blend (`R_fillet`, e.g. `R12`) between the main barrel (`R_b = 40`) and the sloped arm top plane (offset `h_top` above the ray through `(0, Y_axis)`) directly into the 2D `path` profile:
     - In the sloped-ray `(u, v)` frame: `v_c = h_top + R_fillet`, `u_c = sqrt((R_b + R_fillet)² - v_c²)`.
     - Exact tangency points on the barrel and slope eliminate fragile 3D cylinder-to-plane concave filleting.
5. **Check mixed mounting-hole pitches**:
   - Never assume all mounting hole pairs share one spacing! On asymmetric valve bases, the end pair under a narrower flank often steps inward (e.g., left/mid pairs at `Z = ±58` = `116 mm` vs right pair at `Z = ±48` = `96 mm`).

---

## 2. Canonical Feature Build Order (Zero Notch, Zero Membrane, Clean Fillets)

1. **L1 Solid Cast Envelope (Continuous Pedestals — Zero Spurious Notches)**:
   - `F1_BASEPLATE`: `op: "extrude"` on `plane: "top"` (`Y = 0..18`) with `fillet_r` on all 4 outer corners (`R16`).
   - `F2_MAIN_BARREL`: Extrude as a **continuous arched pedestal** (`R40` semicircular crown + straight vertical side walls `X = ±40` buried cleanly into the baseplate down to `Y = 10`) across the full barrel length (`Z = -74..+54`).
     - *Trap avoided*: If you extrude a bare round cylinder and separate front flange (`Z = -74..-34`) + central arm (`Z = -30..+30`), a narrow `4 mm` side notch forms at `Z = -34..-30` that makes `R5` cast fillets geometrically impossible (`2 × 5 > 4 mm`)!
   - `F3_FRONT_FLANGE`: Extrude the `50°` 2-ear flange hull (`Z = -74..-34`, `40 mm`) with exact circle-to-circle outer common tangents (`cos(α) = (R_barrel - R_ear) / D_center`).
   - `F4_CENTER_ARM`: Extrude the `60 mm` (`Z = -30..+30`) sloped arm with exact 2D `R12` concave fillet & `R40` nose buried into `Y = 10`.
   - `F5_REAR_TROUGH`: Cut the `20 mm` rear `R40` cylindrical clearance groove (`Z = +54..+78`) into the baseplate.
2. **External Cast Fillets BEFORE Internal Bores & Counterbored Holes**:
   - Use `op: "fillet"` with **explicit 3D `bbox: [xmin, ymin, zmin, xmax, ymax, zmax]`** plus `target: "F1_BASEPLATE.y=18"` to fillet the exact arm-to-baseplate seams (`Z = -30`, `X = 100`, `Z = +30`) symmetrically first, then the remaining outer baseplate top rim — keeping `after: [...]` dependencies explicit so `feature_layering` executes cast fillets **before** machined bores and holes.
3. **L2 Stepped Axial Bores + `cosmetic_thread`**:
   - Cut each coaxial step with `op: "cut"`, `plane: "front"`, `from_plane: True`, `reverse: True` (`+Z` direction), over-extending entry/exit ends by `2 mm` (`start_offset: -76` for `Z=-74` face, `depth: 6` for `4 mm` rear counterbore) so zero zero-thickness face skins remain.
   - Use exact ISO tap drill diameter (`Ø52.0` for `M54×2`) + `op: "cosmetic_thread"` for metadata.
4. **L2b Swept Obround/Stadium Internal Passages (`op: "cut_sweep"`)**:
   - Define the `36 × 12 mm` obround/stadium profile as a 4-segment `path` (`2 lines + 2 R6 semicircles`) on `plane: "top"` with **`start_offset: -4.0`** (`4 mm` below `Y = 0` bottom face so outlet punches cleanly with zero membrane!).
   - Specify **`trihedron: "CorrectedFrenet"`** so the wide `36 mm` stadium stays strictly untwisted parallel to `Z` through the `72°` / `48°` `R12` planar bends (`R_bend = 12 mm > half_thickness = 6 mm` guarantees zero self-intersection).
   - Over-extend the inner straight segment deep into the `Ø50` central chamber (`r ≈ 10..12 mm < R_chamber = 25 mm`) so **zero seal membrane** remains at the chamber mouth!
5. **L3 Machined Holes (Watch World-Frame Face Reference Names!)**:
   - **Critical `references.py` rule**: Face names `top/bottom/left/right/front/back` are always in **world XYZ** (`top = +Z`, `bottom = -Z`, `back = +Y`, `front = -Y`, `right = +X`, `left = -X`), regardless of which sketch plane created the feature!
   - Therefore, on a horizontal baseplate extruded along `+Y` (`plane: "top"`, `Y = 0..18`), its upper horizontal face (`Y = +18`, normal `+Y`, local `(u, v) = (X, Z)`) is **`F1_BASEPLATE.back`** (NOT `.top`, which points to `Z = +74`!).
   - On the front flange extruded along `+Z` (`plane: "front"`, `Z = -74..-34`), its front face (`Z = -74`, normal `-Z`, drilling along `+Z`) is **`F3_FRONT_FLANGE.bottom`**.

---

## 3. Mandatory 5-Plane Independent Section Audit (`occ_slice_section`)

Never declare a multi-passage valve body PASS from bounding box or volume alone. Slice and verify all 5 diagnostic planes:
1. **`A-A` (`Z = 0`, `u = X`, `v = Y`)**: Must verify `Ø50` chamber void, unobstructed left & right passage mouths (**zero seal membrane**), both `R12` elbows, bottom exits at exact span (`X = -24` & `X = +72`, `96 mm`), and wall thicknesses.
2. **`B-B` (Oblique `50°` axial plane, `u = Z`, `v = (-cos 50°, sin 50°, 0)`)**: Must verify every stepped bore diameter (`Ø56×35`, `Ø50×70`, `Ø56×6` undercut, `Ø52×13` tap drill, `Ø66×4`), BOTH blind `Ø12↧30` tapped ear holes AND solid `10 mm` blind-bottom back wall (`Z = -42..-36`), plus the `20 mm` rear baseplate extension (`Z = +54..+74`).
3. **`C-C` (Oblique transverse plane perpendicular to `-18°` arm, `u = Z`, `v = (sin 18°, cos 18°, 0)`)**: Choose origin mid-arm clear of the main barrel wall (e.g. `s = 48 mm`) and verify exact `60 mm` outer width (`Z ∈ [-30, +30]`), **untwisted `36 × 12 mm` obround stadium** (`Z ∈ [-18, +18]`, `±6 mm` normal), `12 mm` side walls, and `22 mm` top wall.
4. **Horizontal Bottom Slice (`Y = 4`)**: Must verify all `6 × Ø18` mounting holes (catching any wrong face reference immediately!) AND both `36 × 12` bottom outlet ports.
5. **Rear Trough Slice (`Z = +64`)**: Must verify the `R40` cylindrical trough cuts down cleanly to `Y = 10` (`10 mm` solid floor, full `18 mm` baseplate outside `|X| > 24`).
