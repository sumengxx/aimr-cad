# Playbook: 6-Face Multi-Axis Cast Enclosures, Datum Frames & Non-GB DIN/ISO Chamfers (S11)

Use this playbook when reconstructing **multi-face cast gearbox housings, bearing enclosures, and 5-axis machined prismatic-cylindrical bodies** with **intersecting orthogonal bearing bores (`A-B` ⊥ `C-D`)**, **asymmetric multi-face bolt circles (`-X`, `+X`, `+Z`, `-Z`, `+Y`)**, **overhanging top inspection decks**, and **explicit DIN/ISO/ASME callouts such as `C1.5`**.

---

## 1. The Single Most Important Coordinate Rule: `extrude` vs `from_plane` `cut`

When building on all three datum planes (`front`, `top`, `right`), **NEVER assume `extrude` and `from_plane: true` `cut` share the same 2D `(u, v)` axes**! Both SolidWorks (`cut_profile_from_plane`) and OpenCASCADE (`_make_mapper_for_feature`) follow this exact contract:

| Operation | `plane: "front"` `(u, v)` | `plane: "top"` `(u, v)` | `plane: "right"` `(u, v)` | Axis Direction |
| :--- | :--- | :--- | :--- | :--- |
| **`extrude`** (`_plane_uv_to_world`) | `(X, Y)` | **`(X, -Z)`** | **`(-Z, Y)`** | `+Z` / `+Y` / `+X` (`+depth`) |
| **`cut` (`from_plane: true`)** | `(X, Y)` | **`(X, +Z)`** | **`(Y, Z)`** | `-normal` by default; **`reverse: true` -> `+normal`** |
| **`hole` (no `on`, `top`/`right`)** | `(X, Y)` | **`(X, +Z)`** | **`(Y, Z)`** | `-normal` by default; `reverse: true` -> `+normal` |

### Practical Rule to Avoid Mirroring Bugs
- On **asymmetric housings** (`Z_min != -Z_max`, e.g. `Z = -48 .. +70`), check `plane="right"` (`extrude` uses `u = -Z, v = Y`, whereas `from_plane` `cut` uses `u = Y, v = Z`) and `plane="top"` (`extrude` uses `v = -Z`, whereas `from_plane` `cut` uses `v = +Z`).
- For cutting across a known interval `[lo, hi]` along `+X`, `+Y`, or `+Z`, always write:
  ```json
  {"op": "cut", "plane": "right", "from_plane": true, "reverse": true, "start_offset": lo, "depth": hi - lo}
  ```
- Verify every off-center bore and bolt circle with `occ_slice_section` on orthogonal planes (`A-A`, `B-B`, `T.V.`, `E-E`) so any sign flip is caught immediately.

---

## 2. Six-Face Datum Closure Before Writing Features

Before adding a single CAD feature on a dense 6-view drawing (`F.V.`, `T.V.`, `A-A`, `B-B`, `L.H.S.V.`, `R.H.S.V.`, `C-C`, `E-E`), close all three world axes algebraically from explicit callouts:

1. **Pick the primary shaft axis (`A-B`) as `(Y = 0, Z = 0)`** and the datum flange face as **`X = 0`**.
2. **Cross-check parallel dimension chains across views** (zero silent guessing!):
   - Example (`ENCLOSURE`):
     - `X_flange = 0 .. 12`, `X_boss_R = 134` (`A-A`), lower housing `105` -> `X_lower_L = 134 - 105 = 29`.
     - Transverse `C-D` bore axis at `X_CD = 65` (`F.V.`), distance from upper box left wall = `30` (`A-A`) -> `X_box_L = 65 - 30 = 35` (confirming exact `6 mm` left wall!).
     - Top window `20 + 64` from `X_box_L = 35` -> `X_win = 55 .. 119`; right wall `6` (`A-A`) -> `X_box_R = 125`; check `125 - 35 = 90` (matches `F.V.` `90` to `0.000 mm`!).
     - Top deck length `105` (`T.V.`) from `X = 35` -> `X_top_R = 140` (`6 mm` overhang past `X = 134`, visible in both `F.V.` and `A-A`!).
3. **Track overall envelope vs feature-to-feature spans**:
   - In `T.V.`, back-to-front boss width is `118 mm` (`Z = -48 .. +70`), while the left `Ø112` flange (`R = 56`) reaches `Z = -56` -> true 3D bounding box Z span is `70 - (-56) = 126.0 mm`, NOT `118.0 mm`!
4. **Declare any omitted minor coordinates honestly (Rule 6)**:
   - If a drawing omits an explicit horizontal spacing for a symmetric pair of cover bolts (e.g., centering in a `21 mm` flange margin), explicitly record `provenance: "centered_in_flange"` rather than claiming it was explicitly dimensioned.

---

## 3. Wall-Safe Split Cavities Around Sloped Cast Transitions & Overhangs

Never cut a single rectangular or deep-belly cavity blindly across a sloped external floor (`30°` transition) or a neck-to-deck bridge:
1. **Build the complete exterior cast envelope first** (flange + neck + main belly/shelf + overhanging top deck + all external cylindrical bosses), then mill flush external flats (e.g., clipping protruding `Ø86` & `Ø72` bosses cleanly flat at `Y = +68`) and outer bevels (`30°` lower cast transition).
2. **Split internal cavities along wall-transition planes**:
   - Cut the deep belly (`R37`) ONLY across the full-depth zone (`X = 52 .. 119`).
   - Cut the transition zone (`X = 35 .. 52`) with a raised floor (`Y >= -27.2`) + matched `30°` internal trough so minimum wall thickness stays `>= 6.0 mm` everywhere.
   - Keep a solid cast bridge (`X = 35 .. 41`) connecting the cylindrical neck (`Y = +34`) up to the top deck (`Y = +53 .. +68`) — cutting straight up to `Y = 53` at `X = 35` creates an unintended daylight slot through the casting!
3. **Cut precision bearing bores & five-face bolt circles after cavities**:
   - Coaxial stepped bores (`Ø75 H7 -> Ø56 -> Ø32 J7` and `Ø55 H7`), transverse coaxial bores (`Ø45 H7 <-> Ø55 H7`), and offset spotfaced ports (`Ø32 ↓2` + `M24×1.5-6H`) always break cleanly into the finished cavity.

---

## 4. Explicit Non-GB DIN/ISO Chamfers & Fillets (`allow_nonstandard: true`)

By default (`strict=True`), `schema.py` enforces **GB/T 6403.4 Table 1** (`0.1, 0.2, ..., 1.0, 1.2, 1.6, 2.0, ...`) to prevent AI hallucination of arbitrary radii.
However, real **DIN / ISO / JIS / ASME drawings** routinely specify **`C1.5`**, **`C0.75`**, **`R1.5`**, or **`R10`**.
- **NEVER silently substitute `C1.6` or `C1.2` for an explicit `C1.5` callout!**
- When the drawing explicitly calls out a non-GB chamfer or fillet, opt in explicitly with **`"allow_nonstandard": true`** plus a tight 3D **`bbox`** filter so only the intended edge is chamfered:

```json
{
  "id": "F28_CHAMFER_75H7_C15",
  "op": "chamfer",
  "target": "F01_LEFT_FLANGE.x=0",
  "distance": 1.5,
  "allow_nonstandard": true,
  "bbox": [-0.5, -40.0, -40.0, 0.5, 40.0, 40.0]
}
```

---

## 5. Mandatory 4-Plane `occ_slice_section` Verification Checklist

For any 6-face multi-bore housing, run independent 4-plane B-rep slicing and inspect BOTH the section PNG and a 4-view 3D render:
1. **Longitudinal `A-A` (`Z = 0`, `X-Y`)**: verify all stepped main-axis bores, `C1.5` entry, `30°` bottom wall thickness (`6 mm`), neck-to-deck cast bridge continuity (zero daylight gap!), top deck overhang, and tapped holes sitting on `Z = 0` (`M6` on `R22`, `M8` on `Ø68` PCD).
2. **Transverse `B-B` (`X = X_CD`, `Z-Y`)**: verify coaxial `Ø45 H7` / `Ø55 H7` transverse bores, uniform `6 mm` `R37/R43` circular belly, and `6 mm` front shelf.
3. **Top Deck Horizontal (`Y = Y_deck - 6`, `X-Z`)**: verify `4× R6` window clearance, all `4× M6` cover holes, and `2× Ø4` precision dowel holes.
4. **Port & Transverse Axis Horizontal (`Y = Y_CD`, `X-Z`)**: verify spotface depth (`Ø32 ↓2`), thru-port breakthrough (`M24×1.5-6H`), and zero intrusion between the side port and adjacent tapped holes.
