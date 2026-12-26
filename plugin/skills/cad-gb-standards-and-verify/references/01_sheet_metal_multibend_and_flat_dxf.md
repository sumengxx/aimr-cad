# Playbook: Multi-Bend Sheet Metal, Bent-Leg Cutouts & 1:1 Laser-Cut Flat DXF (S9)

Use this playbook when designing or reconstructing **bent sheet-metal brackets, Z-channels, U-channels, hat-channels (`Ω`), and oblique-angle (`30°`/`45°`/`60°`) brackets** with **cutouts punched on horizontal, vertical, or sloped bent legs**, **K-factor neutral-axis unfolding**, **hole-to-bend DFM checks**, and **shop-floor 1:1 laser-cut `.dxf` flat patterns**.

---

## 1. Alternating-Sign Multi-Bend `bend_points` Geometry (`op: "sheet_metal_base"`)

The OpenCASCADE kernel constructs open bent strips directly from an ordered 2D centerline/inner-side polyline `bend_points = [[x0, y0], [x1, y1], ..., [xn, yn]]` extruded by `width` along the sketch plane normal (`+Z` for `"front"`).

### Coordinate & Thickening Convention (Side-A vs Side-B)
- **Side-A** is the `bend_points` polyline itself.
- **Side-B** is offset uniformly by `thickness` (`t`) toward the **right-hand normal** of Segment 0 (`+Y` clockwise -> `-Y` when Segment 0 runs along `+X`).
- Every corner `i = 1 .. N-1` automatically determines its **local bend direction** from the 2D cross product `cross = d_prev.x * d_curr.y - d_prev.y * d_curr.x`:
  - **`UP` (`cross > 0`, left turn)**: Side-A is on the **inside** of the bend -> Side-A uses analytical circular arc radius **`R_in`**, Side-B uses **`R_in + t`**, and Side-A tangent setback is `sb_A = R_in * tan(theta / 2)`.
  - **`DOWN` (`cross < 0`, right turn)**: Side-A is on the **outside** of the bend -> Side-A uses analytical circular arc radius **`R_in + t`**, Side-B uses **`R_in`**, and Side-A tangent setback is `sb_A = (R_in + t) * tan(theta / 2)`.
- Because every corner switches `R_in` / `R_in + t` locally (rather than using a global offset sign), **Z-bends, S-bends, and 4-bend hat-channels (`UP` -> `DOWN` -> `DOWN` -> `UP`)** build as exact analytical circular cylindrical bends with **zero bow-tie self-intersection**.

### Flange Length Feasibility Check
For every leg `k` of length `L_k` between adjacent corners `k` and `k+1`:
```text
straight_length_k = L_k - sb_A(start) - sb_A(end)  >  0
```
For reliable press-brake V-die tooling (`V = 6t..8t`), also satisfy the minimum end-flange rule:
```text
L_flange_min >= max(4 * t, R_in + 2 * t)
```

---

## 2. Punching Holes, Slots & Windows on Bent/Oblique Legs (`leg_cutouts`)

Never manually calculate rotated 3D Boolean cut boxes for holes on `45°` or `60°` sloped flanges. Declare them directly inside `sheet_metal_base.leg_cutouts`:

```json
{
  "id": "SM_HAT_4BEND",
  "op": "sheet_metal_base",
  "plane": "front",
  "thickness": 2.5,
  "bend_radius": 3.0,
  "k_factor": 0.42,
  "width": 64.0,
  "export_flat_dxf": true,
  "bend_points": [
    [0.0, 0.0],
    [32.0, 0.0],
    [52.0, 34.641016],
    [112.0, 34.641016],
    [112.0, 0.0],
    [144.0, 0.0]
  ],
  "leg_cutouts": [
    {"id": "SLOT_L1",      "leg": 0, "type": "slot",   "s_mm": 13.0, "w_mm": 16.0, "length": 12.0, "width": 6.5, "angle_deg": 0.0},
    {"id": "HOLE_SLOPE60", "leg": 1, "type": "circle", "s_mm": 19.5, "w_mm": 32.0, "diameter": 10.0},
    {"id": "WIN_CABLE",    "leg": 2, "type": "rect",   "s_mm": 29.0, "w_mm": 32.0, "length": 24.0, "width": 18.0, "fillet_r": 3.0},
    {"id": "SLOT_VENT",    "leg": 3, "type": "slot",   "s_mm": 18.5, "w_mm": 32.0, "length": 16.0, "width": 6.0, "angle_deg": 90.0}
  ]
}
```

### Local Leg Coordinate System (`s_mm`, `w_mm`, `angle_deg`)
- `leg`: 0-based segment index (`0 .. len(bend_points) - 2`).
- `s_mm`: distance from `bend_points[leg]` along the segment tangent toward `bend_points[leg + 1]`.
- `w_mm`: transverse distance across the sheet width (`0 .. width`).
- Supported `type` shapes:
  - `"circle"`: requires `diameter`.
  - `"slot"`: obround slot with overall `length >= width` and end radius `width / 2`; `angle_deg = 0` aligns `length` along `s_mm`, `angle_deg = 90` aligns `length` along `w_mm`.
  - `"rect"`: rectangular cutout (`length` along `s_mm`, `width` along `w_mm`, optional corner radius `fillet_r`, optional `angle_deg`).
- **Anti-Through-Pierce Safety**: Each cutout prism is extruded strictly along the local leg thickness normal by `t + 1.0 mm` (`-0.5 mm` to `t + 0.5 mm`), so punching a hole on one flange of a narrow U-channel or hat-channel **never accidentally pierces the opposite wall**.

---

## 3. Neutral-Axis K-Factor Unfolding & Hole-to-Bend DFM Rules

### Exact Neutral-Axis Unfolding
Every bend `i` with interior bend angle `theta_i` (radians), inside radius `R_in`, thickness `t`, and K-factor `K` (typically `0.33` for sharp air bends, `0.40–0.44` for standard cold-rolled steel/aluminum `R_in ≈ t..2t`, `0.50` for `R_in >= 4t`) unfolds along the neutral axis:
```text
BA_i = theta_i * (R_in + K * t)
L_flat = sum(straight_length_k) + sum(BA_i)
```
Each cutout's local position `s_mm` on leg `k` maps cleanly to flat-pattern X coordinate:
```text
x_flat = x_leg_start_k + (s_mm - sb_A_start_k)
y_flat = w_mm
```
Because straight segments do not deform during air bending, every cutout placed outside the bend tangent zone transfers 1:1 to the flat blank with zero shape distortion.

### Mandatory Sheet-Metal Cutout DFM Gate
During `occ_build_part`, `compute_bent_polyline_flat_blank` automatically audits every `leg_cutouts` entry and populates `sheet_metal_flat_blank["cutout_dfm_issues"]` and `dfm_limits["all_cutouts_ok"]`:
1. **Hole-to-Bend Tear Rule**:
   ```text
   clearance_to_bend_tangent >= 2.5 * t + R_in
   ```
   Violations trigger `HOLE_TOO_CLOSE_TO_BEND` (high risk of ovalization or cracking during press-brake forming — either relocate the hole, add a relief slot, or drill post-bend).
2. **Edge-Margin Rule**:
   ```text
   clearance_to_free_edge >= 1.5 * t
   ```
   Violations trigger `CUTOUT_TOO_CLOSE_TO_EDGE` (risk of bulging or shear blowout during punching/laser cutting).

---

## 4. 1:1 4-Layer Laser-Cut Flat Pattern DXF (`export_flat_dxf: true`)

Setting `"export_flat_dxf": true` generates `<PartName>_flat.dxf` in pure ASCII R12 DXF with four shop-floor-ready layers:

| Layer | ACI Color | Entities | Manufacturing Purpose |
| :--- | :--- | :--- | :--- |
| `OUTER_CONTOUR` | `7` (White/Black) | Closed `LINE` perimeter (`L_flat × width`) | Laser / turret-punch outer kerf |
| `INNER_CUTOUTS` | `1` (Red) | Exact 1:1 `CIRCLE`, `LINE`, `ARC` loops for all `leg_cutouts` | Laser / punch inner pierce sequence |
| `BEND_LINES` | `3` (Green = `UP`) / `5` (Blue = `DOWN`) | Bend centerline `LINE` at each bend midpoint | Press-brake backgauge setup |
| `BEND_NOTES` | `4` (Cyan) | `TEXT` (`B1 UP 60deg R3.0`, flat dimensions, `t`, `K`) | Operator bend sequence & direction |

---

## 5. Independent Verification Checklist (Zero-Guess Closure)

Before claiming a sheet-metal part passed, verify **all four** independent checks:
1. **Exact Analytical Volume Check** (independent of OpenCASCADE):
   ```text
   V_gross = t * width * (sum(straight_length_k) + sum(theta_i * (R_in + 0.5 * t)))
   V_expected = V_gross - t * sum(cutout_area_j)
   |V_actual - V_expected| / V_expected < 0.1%
   ```
   *(Note: 3D solid volume uses geometric mid-surface `R_in + 0.5 * t`, whereas flat-blank laser length uses neutral-axis `R_in + K * t`!)*
2. **DFM Clean Receipt**: verify `sheet_metal_flat_blank["dfm_limits"]["all_flanges_ok"] == True` and `all_cutouts_ok == True` (or explicitly report any `HOLE_TOO_CLOSE_TO_BEND` / `CUTOUT_TOO_CLOSE_TO_EDGE` findings).
3. **DXF Layer & Entity Verification**: confirm `OUTER_CONTOUR`, `INNER_CUTOUTS`, `BEND_LINES`, and `BEND_NOTES` all exist with matching bend directions (`UP`/`DOWN`) and angles.
4. **Multi-Plane `occ_slice_section` Audit**:
   - Slice the profile mid-plane (`Z = width / 2`) to confirm uniform `t` wall thickness across all straight legs and bends, plus clear cutouts.
   - Slice parallel to any **oblique sloped flange** at mid-thickness (`origin = p_mid + (t / 2) * n_leg`, `u_axis = t_leg`, `v_axis = [0, 0, 1]`) to verify oblique holes/slots are clean, unclipped, and centered.
