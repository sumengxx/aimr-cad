# S3 Playbook: Dual-Sided Cast Lids, Multi-Arc Tangent Contours & Lightening Pockets

Use this playbook whenever reconstructing gearbox covers, pump lids, flanged housings, or dual-sided cast plates that combine **multi-lobe tangent outer/inner contours**, **stepped Z-tiers**, **front + back opposing blind pockets**, **pitch-circle tapped/dowel holes**, and **cast/machined edge transitions**.

---

## 1. Drawing Reading & Zero-Guess Closure Rules

### 1.1 Front vs Back View Handedness & Asymmetric Holes
When a drawing shows **both `FRONT VIEW` and `BACK VIEW`** (plus a central section `A-A`):
- Remember `FRONT VIEW` and `BACK VIEW` are **left-right mirrors** of each other! Always pick one canonical world `+Z` axis (e.g., `Z = 0` at the machined Front rim face, `+Z` toward the Back hub/spigot) and map every asymmetric hole into that single frame before writing features.
- **Count every hole against its multiplier callout**: e.g., 5 perimeter ears with `4×Ø6.5` in Front View + `Ø8H7` in Back View means **4 bolt holes (`Ø6.5`) + 1 asymmetric dowel alignment hole (`Ø8H7`)** — verify which ear carries the dowel in BOTH views and BOTH isometric views!

### 1.2 Constant-Wall Offset Verification on Cast Rim Contours
On recessed cast covers, always cross-check outer vs inner concentric radii and widths:
- Example check: `W_out = 90` vs `W_in = 82` (`4 mm`), `R50` vs `R46` (`4 mm`), `R45` vs `R41` (`4 mm`), `R20` vs `R16` (`4 mm`) confirms an exact uniform `4.0 mm` perimeter rim wall.
- Check ear tangency algebraically (e.g., side ear center `X = 77/2 = 38.5` with `R6.5` gives `38.5 + 6.5 = 45.0 = 90/2`, exact tangency to the straight side wall!).
- Check whether **every** back-side lobe shares the base flange height (`Z = 10`) or steps up individually (e.g., only the top ear steps to `Z = 15`, the eccentric dome hood steps to `Z = 20`, the central square pad steps to `Z = 28`, and the precision spigot steps to `Z = 30`). Never assume an entire upper flange is `Z = 15` without zoom-cropping the isometric views!

### 1.3 Opposing Blind Pockets & Blind Tapped Holes Web Budget
Before cutting dual-sided pockets or blind tapped holes, compute the **exact remaining solid web**:
- **Front vs back pockets**: `Z_front_end = Z_recess + depth_front` (e.g., `6.5 + 8.0 = 14.5 mm`) vs `Z_back_start = Z_pad - depth_back` (e.g., `28.0 - 8.0 = 20.0 mm`) → **`5.5 mm` solid internal web**.
- **Blind tapped holes vs opposite recess**: `Z_tap_bottom = Z_pad - tap_depth` (e.g., `28.0 - 15.0 = 13.0 mm`) vs `Z_recess = 6.5 mm` → **`6.5 mm` solid clearance** (verify radially that the pitch circle falls outside the opposing pocket cut zone!).
- **Stepped closed bores**: `Z_bore_end = Z_recess + d1 + d2` (e.g., `6.5 + 9.0 + 0.5 = 16.0 mm`) vs `Z_hood = 20.0 mm` → exact **`4.0 mm` closed dome back wall**.

---

## 2. Canonical Modeling Sequence (Kernel Superpowers)

### 2.1 Zero-Trig Multi-Arc Contours with Native `path` + `fillet_r`
**NEVER hand-solve dozens of quadratic tangent-arc equations** for rounded pockets or multi-lobe cast flanges!
- In Schema v2, any `line` or `arc` segment inside `profile: {type: "path"}` accepts an optional **`"fillet_r": r`** specifying the exact 2D corner fillet at vertex `seg[i].end → seg[i+1].start`.
- `profile_geometry.normalize_path()` analytically solves **all four junction pairs** (`line-line`, `line-arc`, `arc-line`, `arc-arc`) via exact offset-locus intersection to float64 precision (`1e-12 mm`), automatically trimming adjacent segments and inserting $G^1$-tangent arcs for BOTH OpenCASCADE and SolidWorks!
- **Best use cases**:
  1. **Multi-lobe cast outer flanges**: trace the unfilleted circle-circle / line-circle intersection loop and tag each concave/convex vertex with `"fillet_r": 5 / 10 / 15`.
  2. **Arc-bounded lightening pockets**: write the 4 raw boundaries (`line → line → line → arc(R_collar)`) with `"fillet_r": 2.0` on all 4 segments — solves all `line-line` and `line-arc` corner fillets automatically!
  3. **Boss-to-pad blends**: when blending a circular hood (e.g., `R17` straight legs `X = ±17`) into a rounded square pad (`R10` corner at `(±20, 20)`), anchor the blend arc directly on the pad's `R10` corner (`fillet_r: 5.0`) instead of extending a flat shoulder past `X = ±20` (which creates tiny `< 0.5 mm` slivers that break 3D fillets!).

### 2.2 Four-Phase Feature Order
1. **Phase 1 — Stepped Additive Casting Tiers (`Z = 0 → Z_max`)**:
   - Extrude `F1_OUTER_FLANGE` (`Z = 0..10`), then fuse each raised back tier (`F2_TOP_EAR`, `F3_UPPER_HOOD`, `F4_BACK_PAD`, `F5_BACK_SPIGOT`) with **`1.5–2.0 mm` root embed** into the lower tier (`start_offset = Z_tier - 2.0`) so Boolean fuse never leaves coplanar slivers.
2. **Phase 2 — Opposing Recesses & Blind Lightening Pockets**:
   - Cut Front recess (`from_plane: true, start_offset: -1.0, reverse: true, depth: Z_recess + 1.0`).
   - Cut Front blind pockets (`start_offset: Z_recess - 0.5, reverse: true, depth: d_front + 0.5`).
   - Cut Back blind pockets (`start_offset: Z_pad + 0.5, reverse: false, depth: d_back + 0.5`).
3. **Phase 3 — Precision Bores, `C1` Bore Chamfers & Mounting/Tapped Holes**:
   - Cut stepped bores & through bores cleanly from the recessed floor (`start_offset = Z_recess - 0.5`).
   - For **`C1` chamfers on internal recessed bore mouths** (e.g., `Z = 6.5` where pocket rims share the same plane), prefer **`op: "cut_revolve"`** triangular chamfer cuts on `plane: "right"` — 100% selective with zero collateral pocket-edge chamfering!
   - For through-holes on `Z = 0` outer rim ears, use **`on: "F1_OUTER_FLANGE.bottom"`** (drills along `+Z` cleanly through all flange thicknesses!).
   - For back blind tapped holes (`M6 ↧ 15`), use **`on: "F4_BACK_PAD.top"`**, `type: "threaded"`, `spec: "M6"`, `tap_drill: 5.0`, `depth: 15.0`.
4. **Phase 4 — Selective 3D Casting Fillets (`outer_top_edges`)**:
   - **CRITICAL**: Never target raw `.z=28` or `.top_edges` on a pad that contains blind pockets, tapped holes, and a central spigot on the same plane — that matches 40+ conflicting internal edges!
   - Always use **`target: "<FEATURE_ID>.outer_top_edges"`** (or `.outer_bottom_edges`), which filters live solid boundary edges by **exact curve-midpoint distance to the feature's outer 2D profile** — selecting ONLY the outer perimeter rim and excluding all internal pockets, holes, and spigots.

---

## 3. Mandatory `occ_slice_section` Verification Checklist

Verify every dual-sided lid across **5 diagnostic slices** (`finding_count == 0`):

| # | Diagnostic Slice | Zones to Assert (`occ_slice_section`) | Failure Mode Caught |
|---|---|---|---|
| 1 | **Symmetry Section (`A-A`, `X = 0`)** | `must_be_solid_zones` on bottom flange web (`Z = 6.5..10`), bottom rim (`0..10`), closed upper dome wall (`4 mm`), main bore back wall (`4 mm`), top ear (`15 mm`); `must_be_void_zones` on front recess, `Ø26K7`, `Ø42K7`, `Ø23`, back pocket | Wrong `Z` tier height, wrong bore depth or wall thickness, missing undercut step |
| 2 | **Off-Center Pocket Web (`X = 10`)** | `continuity_zones` + `must_be_solid_zones` on internal middle web (`Z = 14.5..20.0`, `5.5 mm`); `must_be_void_zones` on both front & back blind pockets | Opposing blind pockets accidentally breaking through each other! |
| 3 | **Front Pocket Mid-Plane (`Z = 10.5`)** | `must_be_solid_zones` on `8 mm` dividing cross ribs; `must_be_void_zones` on front pocket pairs | Missing dividing rib or pocket depth short of `Z = 14.5` |
| 4 | **Back Pocket Mid-Plane (`Z = 24.0`)** | `must_be_void_zones` across `X = 0` inside continuous back pocket + on `M6` tap drills | Accidental rib copied onto back side, missing/misplaced `M6` holes |
| 5 | **45° Pitch-Circle Diagonal** | `must_be_solid_zones` behind blind `M6 ↧ 15` bottom (`Z = 6.5..13.0`); `must_be_void_zones` inside `M6` bore (`13..28`) and `Ø8H7` dowel through-hole | Blind tapped hole breaking through into front recess, wrong dowel handedness |

---

## 4. Common Failure Modes & Quick Fixes

| Symptom | Root Cause | Fix |
|---|---|---|
| `fillet` on `z=28` hangs or fails across 40+ edges | Matched internal pocket rims, tapped holes & spigot root at same `Z` | Switch target to `F4_BACK_PAD.outer_top_edges` |
| Tiny `< 0.5 mm` sliver where raised hood meets rounded pad | Hood shoulder extended wider than pad's flat top (`±(W/2 - R_corner)`) | Terminate hood shoulder on pad's corner arc with `fillet_r` |
| Front-plane `hole` rejected by L1 (`DATUM_HOLE_NO_INTERSECTION`) | `plane="front", start_offset=0, reverse=False` cuts `-Z` into air | Use `on: "<BASE_FLANGE>.bottom"` (or `reverse: true`) |
| `Ø8H7` dowel ends up on wrong side in Back View | Forgot Front View & Back View are horizontal mirrors | Anchor both views in one world frame (`+Z` Front→Back) and verify diagonal slice |
| Pocket `R2` arc-line tangents fail `normalize_path` | Hand-rounded tangent coordinates violate `1e-6 mm` closure tolerance | Use unfilleted `line`/`arc` corners + native `"fillet_r": 2.0` |
