# S4 Playbook: Multi-Thickness Shells, Hollow Domes, Internal Ribs & Angled Arch Holes

Use this playbook whenever reconstructing thin-walled housings, enclosures, molded covers, or contest-style cast shells that combine **multiple wall thicknesses**, **hollow dome/capsule bulges**, **internal stiffening ribs**, **radial slots on curved arches**, or **angled counterbored holes on cylindrical walls**.

---

## 1. Drawing Reading & Dimension Closure Rules (Zero Guessing)

### 1.1 Multi-Thickness Wall Inventory
Before modeling a shell, inventory **every face's explicit thickness** against the general wall note (e.g., *"Unspecified wall and rib thickness = 6 mm"*):
- Separate the **base uniform wall** (`t_base`, e.g., `6 mm` for side walls, curved arch, and dome) from **color-coded or callout overrides** (e.g., `4 mm` rear plate, `10 mm` reinforced floor).
- Verify corner-step continuity in orthogonal views: when a thinner back wall (`4 mm`) meets a thicker floor (`10 mm`), check whether the floor spans the full inner depth behind the back wall (`Z ∈ [4, 50]`, NOT stopping at `Z = 6`).

### 1.2 Hollow Dome / Capsule Bulge: Inner vs Outer Apex Closure
On drawings showing a hollow dome or stadium capsule bulge protruding through a flat back wall:
- **Never confuse the inner apex depth with the outer apex depth!** Check which arc the depth witness line touches in the section view (e.g., `A-A`):
  - If depth `H_in` (e.g., `55 mm`) touches the **inner** radius `R_in` (e.g., `R25`), then the dome sphere/cylinder centers lie at `Z_c = H_in - R_in = 30 mm`.
  - The outer reference radius `(R_out)` equals `R_in + t_dome` (e.g., `25 + 6 = 31 mm`), so the outer dome apex reaches **`Z_max = Z_c + R_out = 61 mm`**, protruding **`Z_max - Z_rim`** (e.g., `11 mm`) past the housing open rim!
- **Check negative-Z protrusion of full spheres/cylinders**: If `Z_c < R_out` (e.g., `30 < 31`), a full `R_out` sphere/cylinder extends slightly behind `Z = 0` (`Z_min = -1 mm`) inside a circle of radius $\sqrt{R_{\text{out}}^2 - Z_c^2}$. Verify that this cap lies strictly inside the inner opening (`< R_in`) so the inner cavity cut removes it cleanly, or trim at `Z = 0` explicitly.

### 1.3 Radial vs Vertical Slots on Curved Arches
When a slot appears on a cylindrical arch in Top + Front views:
- Check the **Top View end lines**:
  - **One vertical line per end** → parallel vertical cut (`X = ±W/2`).
  - **Double parallel lines per end** (outer chord $W_{\text{out}} = 2 R_{\text{out}} \sin(\theta/2)$ AND inner chord $W_{\text{in}} = 2 R_{\text{in}} \sin(\theta/2)$) + angular callout `θ` (e.g., `60°`) in Front View → **radial angular cutout** whose end walls converge to the arch center `(X_c, Y_c)`.
- Always cut radial slots with a **wedge polygon** anchored along the exact `±θ/2` rays from the arch center (extending safely inside `R_in` and outside `R_out`).

### 1.4 Angled Counterbored Holes on Cylindrical Walls
For a radial hole + counterbore (`Ød` through + `ØD ↧ h`) on a curved arch of radius `R_out` at angle `α`:
- Measure counterbore depth `h` along the hole axis **from the outer cylindrical surface point at the hole axis** (`R_floor = R_out - h`, leaving `t_rem = (R_out - h) - R_in` down to the inner arch).
- **Anti-Pierce Rule (CRITICAL)**: **NEVER** use `through: true` for a radial hole on one side of an open arch/cylinder housing! A `through` cut shoots straight across the hollow cavity and punches an unintended hole through the opposite wall. Always use a **finite depth** that clears the local wall (`R_out → R_in - 6 mm`) and stops safely inside the hollow cavity.

---

## 2. Canonical Modeling Sequence (Kernel-Proven Order)

Follow this exact four-phase feature order so both OpenCASCADE (`occ_build_part`) and native SolidWorks build a single watertight solid with zero self-intersection, zero back-voids, and zero cavity intrusion:

### Phase 1: Outer Envelope + Multi-Thickness `shell`
1. Build the outer prism/arch envelope (`op: "extrude"`).
2. Immediately apply `op: "shell"` with:
   - `thickness`: base uniform wall (`t_base`)
   - `open_faces`: list of removed opening faces (e.g., `["F1_HOUSING.top"]`)
   - `face_thicknesses`: explicit planar wall overrides (e.g., `[{"face": "F1_HOUSING.bottom", "thickness": 4.0}, {"face": "F1_HOUSING.front", "thickness": 10.0}]`)
   - **Kernel guarantee**: `feature_layering` treats `shell` as a **bidirectional phase barrier** (post-shell internal features stay strictly after `shell`), and `occ_builder` applies **thinning cuts (`t_face < t_base`) before thickening bosses (`t_face > t_base`)** so adjacent walls meet cleanly in the enlarged corner.

### Phase 2: Solid Outer Dome / Capsule + Internal Cross Ribs (BEFORE Hollowing Dome!)
3. Fuse the **solid outer dome/capsule** (`R_out`) onto the shelled back wall:
   - Straight stadium prism (`extrude`, `Z = 0..Z_c`) + horizontal tangent cylinder (`extrude` on `right` plane) + end spheres (`op: "sphere"` with signed `start_offset: Z_c`).
4. Build all **internal stiffening ribs** (`op: "extrude"`, `merge: true`):
   - **Embed rib roots** `1–2 mm` into the solid back wall, side walls, and floor (strictly within the wall thickness so nothing protrudes outside the housing) to guarantee zero `RIB_BACK_VOID` or tangent slivers.
   - **Run ribs straight into the solid outer dome** (flush with the open rim `Z = Z_rim`). Because the dome is still solid in Phase 2, the ribs terminate seamlessly on the curved outer dome surface (`R_out`) without complex spline trimming!

### Phase 3: Hollow Inner Dome / Capsule Cavity (Zero Rib Intrusion!)
5. Subtract the exact **inner dome/capsule** (`R_in`, extending slightly past `Z = 0` via `start_offset: -5` so the back opening punches cleanly):
   - Stadium prism (`cut`, `from_plane: true`) + horizontal inner cylinder (`cut`, `from_plane: true` on `right`) + two `merge: false` inner spheres (`op: "sphere"`, `start_offset: Z_c`) subtracted via `op: "subtract_body"`.
   - **Result**: Cutting the inner dome *after* Phase 2 automatically trims away any rib material inside `R_in`, leaving exact uniform `t_dome = R_out - R_in` dome thickness and **zero `CAVITY_INTRUSION`**.

### Phase 4: Radial Arch Slots & Off-Origin Angled Counterbored Holes
6. Cut radial ventilation slots with `op: "cut"` (`from_plane: true`, `reverse: true`) over each exact `Z` band using the `±θ/2` wedge polygon.
7. Cut angled counterbores and bores on curved arches using `op: "angled"` with **3D pivot `origin`** set to the arch center at the hole plane (`[X_c, Y_c, Z_hole]`):
   - `base_plane: "right"`, `tilt_axis: "z"`, `tilt_angle: α`, `origin: [X_c, Y_c, Z_hole]`, `plane_offset: R_out + lead` (e.g., `84 mm`):
   - Counterbore (`r = D/2`): `depth = lead + h` (stops at exact `R_floor = R_out - h`).
   - Through-bore (`r = d/2`): finite `depth = lead + t_wall + clearance` (clears `R_in` cleanly without piercing the far wall!).

---

## 3. Mandatory `occ_slice_section` Verification Checklist

Never claim an S4 shell/rib/dome part passed until `occ_slice_section` passes **all five** diagnostic planes with `finding_count == 0`:

| # | Diagnostic Slice | Zones to Assert (`occ_slice_section`) | Failure Mode Caught |
|---|---|---|---|
| 1 | **Symmetry Section (`A-A`)** | `continuity_zones` on vertical rib (`Z = 0..Z_rim`); `must_be_solid_zones` on thin back wall (`t_back`) & dome apex (`Z_in..Z_out`); `must_be_void_zones` inside `R_in` cavity & slot bands | `RIB_BACK_VOID`, wrong back thickness, inner/outer apex swap, rib intruding into dome |
| 2 | **Horizontal Rib Mid-Plane** | `continuity_zones` on left/right horizontal ribs (`Z = 0..Z_rim`); `must_be_void_zones` inside `R_in` stadium | Rib detachment from side wall or dome, horizontal rib crossing hollow cavity |
| 3 | **Front Mid-Plane (`Z = Z_hole`)** | `must_be_solid_zones` on thickened floor (`t_floor`); `must_be_void_zones` directly above `t_floor` | Floor thickness mismatch (`6 mm` vs `10 mm`) or corner step gap |
| 4 | **Angled Hole Axial Plane (`α`)** | `must_be_solid_zones` on symmetric counterbore ledges (`R_in..R_floor`) & intact wall; `must_be_void_zones` on `Ød` bore (`R_in..R_out`) & `ØD` step (`R_floor..R_out`) | Wrong counterbore depth reference, tilted normal sign error, opposite-wall pierce |
| 5 | **Slot Mid-Plane (`Z = Z_slot`)** | `must_be_void_zones` inside inner span & radial outer bevel (`R_in sin(θ/2) < |X| < R_out sin(θ/2)`); `must_be_solid_zones` just outside `±θ/2` | Vertical cut mistakenly used instead of radial `θ` wedge |

---

## 4. Common Failure Modes & Quick Fixes

| Symptom | Root Cause | Fix |
|---|---|---|
| `shell` fails or shells internal ribs too | Post-shell ribs reordered before `shell` | Keep `shell` immediately after outer envelope; rely on bidirectional `shell` barrier in `feature_layering` |
| `2 mm` pocket notch where thin back wall meets thick floor | Thickening override applied before thinning override | Use `op: "shell"` `face_thicknesses` (auto-applies `delta < 0` before `delta > 0`) |
| Extra hole punched on opposite arch wall | Used `through: true` on radial angled hole | Replace `through: true` with finite `depth = lead + t_wall + 6..10 mm` |
| Multi-tool `subtract_body` deletes wrong solid | Earlier `subtract_body` modified another pending `merge: false` tool | Ensure all tool solids use `merge: false` and `occ_builder` keeps pending `protected_vols` isolated |
| Rib pokes inside hollow dome cavity | Added ribs *after* hollowing dome | Always fuse outer dome + ribs first, then subtract inner dome cavity last |
