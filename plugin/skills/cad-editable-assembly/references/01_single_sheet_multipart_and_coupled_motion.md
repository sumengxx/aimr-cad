# Assembly Playbook S8: Single-Sheet Multi-Part Assemblies, Fastener Grids & Coupled Geared Motion

Use this playbook whenever reconstructing multi-part assemblies from a single engineering drawing sheet (e.g. roller supports, bearing pedestals, gearboxes, pump assemblies) and running zero-COM B-rep clash, thread-engagement, multi-body section, and dynamic coupled-motion verification.

---

## 1. Pre-Assembly Stackup Closure (Before Modeling Any Part)

Never model child parts in isolation and hope they fit later. Always close the **3D axial and transverse tolerance chains** from the BOM & views first:
1. **Axial chain closure**: Verify every shoulder-to-shoulder stack sums cleanly.
   - Example (`Belt Roller Support Assembly`):
     - Shaft central journal = `50 mm` (`X ∈ [-25, +25]`).
     - `5 mm` Left Bush flange + `40 mm` Roller hub + `5 mm` Right Bush flange = **`50.0 mm`** exact!
     - `16 mm` Left Bush barrel + `8 mm` central oil chamber (straddling the `Ø6` cross oil hole at `X=0`) + `16 mm` Right Bush barrel = **`40.0 mm`** exact!
     - Bracket foot (`35 mm` × 2) + Base central tenon (`50 mm`) = **`120.0 mm`** exact!
2. **Bolt grid & grip length closure**:
   - Check bolt hole spacing across mating flanges (`96 × 48` on Base vs `48` spacing, `12 mm` from outer `R12` edge on both `35 mm` Brackets → `X = ±(60 - 12) = ±48 mm` coaxial to `0.000 mm`!).
   - Check COTS fastener head style & grip length: compact bracket assemblies frequently call out **DIN 7984 low-head SHCS** (`head_style="din7984"`, e.g. `M12×20` has `k = 7.0 mm` instead of GB/T 70.1 `k = 12.0 mm`; `L = 20 mm = 10 mm Bracket + 10 mm Base`).
   - Generate purchased fasteners via `cots_standard_parts.generate_cots_part("socket_head_cap_screw", "M12", length_mm=20.0, head_style="din7984")` instead of hand-coding bolts.
3. **Missing-sheet honesty gate (Rule 1 & Rule 2)**:
   - On multi-sheet packets (e.g. `SHEET 2 OF 2` where gears are only dimensioned on `SHEET 1 OF 2`), inventory every BOM row and explicitly flag missing child-part specs — never fabricate gear module or tooth count from perspective renders.

---

## 2. Editable Mates, Cross-Hole Immunity & Thread Engagement

### 2.1 Fixing Only the Base & Using `center_mm` / `source_center_mm`
- Fix **only** the designated base (`BASE_1` at `[0, 0, 0]`). Position every remaining part via declarative `mate_to` (`face_coincident`, `axis_align`, `bolt_circle_align`):
  - **Asymmetric targets** (e.g. a Bracket whose `Ø12` eye is at `Z = 70` while its bbox midpoint is `Z = 47.5`): pass explicit **`center_mm: [x, y, z]`** on `axis_align`.
  - **Cross-drilled shafts / asymmetric sources** (e.g. a shaft with a `Ø6` cross oil hole whose B-rep bbox shifts by `+0.0016 mm` in Y): pass explicit **`source_center_mm: [0.0, 0.0, 0.0]`** on `axis_align`! Even a `0.0016 mm` radial shift on a nominal zero-clearance shaft-in-bore fit creates a `0.25–0.61 mm³` sliver clash in exact OpenCASCADE Boolean intersection.
  - **Cross-hole cylinder verification**: `occ_assembly._axis_residual` automatically filters candidate cylindrical faces aligned within `15°` of the declared mate axis, so perpendicular `90°` cross-drilled oil holes or dowel-pin bores passing through the shaft centerline never hijack coaxial mate verification.

### 2.2 Rectangular Bolt Grids & Declared `threaded_mates`
- For rectangular bolt grids (`(±48, ±24)`), orient each `DIN 7984` / `GB/T 70.1` screw (`HEAD` at `Z ∈ [0, k]`, `SHANK` at `Z ∈ [k, k+L]`) via `axis_align` with `axis: "+z"`, `source_axis: "-z"` (`auto_orient` rotates `[180, 0, 0]` so the hex socket faces `+Z` upward!), `center_mm: [bx, by, z_ref]`, `target_face: "-z"`, `source_face: "-z"`.
- Always declare all tapped-hole fastener pairs in `threaded_mates: [{"part_a": "BOLT_LF", "part_b": "BASE_1"}, ...]`. The Boolean engine verifies that each overlap is a genuine hollow annular thread cylinder (`volume_ratio <= 55%`) and classifies it as `thread_engagement` rather than a false structural clash, while still catching real bolt-head/shank collisions (`> 55%` solid overlap or off-axis hits!).

---

## 3. Dynamic Coupled-Motion Sweeps (Single-Axis & Geared Pairs)

Use `motion_joints` in `occ_assemble_and_check_clash` to sweep moving subassemblies through their full kinematic range and detect dynamic collisions:
- **Single-axis rotation** (e.g. Roller rotating `0°..360°` around shaft axis `[0, 0, 70]`):
  ```json
  {
    "id": "J_ROLLER_SPIN",
    "type": "revolute",
    "parts": ["ROLLER_1"],
    "axis": "x",
    "pivot_mm": [0.0, 0.0, 70.0],
    "min_val": 0.0,
    "max_val": 360.0,
    "steps": 5
  }
  ```
- **Synchronous coupled drives / meshing gear trains (`coupled_drives`)**:
  Attach `coupled_drives` to any primary `motion_joint` so a mating gear, cam, or lead-screw nut moves synchronously by `val * ratio` at every sweep station:
  ```json
  {
    "id": "J_GEAR_MESH",
    "type": "revolute",
    "parts": ["GEAR_1"],
    "axis": "z",
    "pivot_mm": [0.0, 0.0, 0.0],
    "min_val": 0.0,
    "max_val": 90.0,
    "steps": 5,
    "coupled_drives": [
      {
        "type": "revolute",
        "parts": ["GEAR_2"],
        "axis": "z",
        "pivot_mm": [40.0, 0.0, 0.0],
        "ratio": -1.0
      }
    ]
  }
  ```
  - For external spur gears (`z1` driving `z2`), set center distance `a = m * (z1 + z2) / 2`, phase `GEAR_2` by half a tooth pitch (`180° / z2` when `z2` is even, or align tooth-to-space), and set **`ratio = -(z1 / z2)`**.
  - The engine checks **both** moving-vs-stationary housing walls **and** inter-group moving-vs-moving gear teeth (`GEAR_1 ↔ GEAR_2`) at every station, generating red 3D `clash_overlays` at the exact colliding angle if teeth interfere.

---

## 4. Multi-Body Assembly Section Audit (`occ_slice_section`)

After static clash (`interference_count == 0`) and dynamic sweep (`all_clear == True`) both pass, slice the exported combined assembly `.STEP` along its main axial symmetry plane (e.g., `Y = 0`) using `occ_slice_section`:
- `occ_section_slice` evaluates scanline intervals **per sliced face** and takes their geometric **interval union**, so shared coincident faces between touching parts (e.g. Bushing flange touching Shaft shoulder or Bracket sitting on Base) never invert even-odd parity.
- Declare `must_be_void_zones` for every clearance gap, oil chamber, and lubrication gallery (e.g., `19 mm` under-roller gap, `Ø6` axial shaft gallery, `8 mm` inter-bushing oil chamber, `45°` base bottom relief) and visually inspect the rendered `*_sections.png` + assembled/exploded/cutaway 4-view render before declaring PASS.
