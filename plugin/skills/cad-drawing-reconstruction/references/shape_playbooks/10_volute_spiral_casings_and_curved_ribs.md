# Playbook: Centrifugal Pump Volute Casings, Variable-Section Spiral Lofts & Curved-Wall Ribs (S14)

Use this playbook whenever modeling **centrifugal pump volute casings, turbocharger/blower scroll housings, expanding spiral hydraulic ducts, conical tangential discharge diffusers**, or **castings with radial stiffener ribs meeting curved/conical shells**.

---

## 1. Analytical Spiral & Cutwater Closure (Zero Guessing)

### 1.1 Stepanoff Constant-Velocity Volute Law
For a single-stage centrifugal pump volute in the `XY` mid-plane (`Z = 0`) surrounding an impeller chamber of radius $R_{\text{imp}}$:
- **Linear cross-sectional area progression** across scroll azimuth $\theta \in [\theta_0, 360^\circ]$:
  $$u(\theta) = \frac{\theta - \theta_0}{360^\circ - \theta_0} \in [0, 1], \qquad r_{\text{in}}(\theta) = \sqrt{r_0^2 + (r_{\text{throat}}^2 - r_0^2)\,u(\theta)}$$
  so $A_{\text{flow}}(\theta) = \pi\, r_{\text{in}}(\theta)^2$ grows strictly linearly with $\theta$.
- **Continuous impeller-to-volute radial collection**: set centerline radius $R_c(\theta) = (R_{\text{imp}} - \delta) + r_{\text{in}}(\theta)$ (with overlap $\delta \approx 1.5\text{–}2.5\text{ mm}$) so the inner rim of the volute opens continuously into the impeller chamber around the entire scroll without dead steps.
- **Exact spiral tangent normal** for twist-free 3D loft stations (`u_axis: [0, 0, 1]`):
  $$\frac{dx}{d\theta} = R_c'(\theta)\cos\theta - R_c(\theta)\sin\theta, \qquad \frac{dy}{d\theta} = R_c'(\theta)\sin\theta + R_c(\theta)\cos\theta$$

### 1.2 Mandatory Cutwater Tongue Clearance Check
Before generating CAD features, verify algebraically that the **cutwater tongue** separating the tangential discharge diffuser inner wall from BOTH the impeller chamber ($Y \ge 15\text{ mm}$) and the first-quadrant volute scroll ($\theta \in [\theta_0, 90^\circ]$) retains solid cast metal thickness $\ge t_{\text{wall}}$ (e.g., $\ge 6.5\text{ mm}$ for `HT250` gray cast iron).
- If the discharge nozzle centerline is shifted too far inward toward the impeller, the diffuser bore breaks straight through the cutwater tongue into the first-quadrant scroll — always verify with an explicit `must_be_solid_zones` box on the tongue in `occ_slice_section` (`Z = 0`).

---

## 2. OpenCASCADE Spiral Loft Rules (Anti-Co-Surface & Subtractive `loft`)

### 2.1 Anti-Co-Surface B-Spline Rule (CRITICAL!)
- **NEVER** split a single continuous curved spiral into two overlapping same-radius `op: "loft"` features that share an identical curved B-spline skin over an overlap zone (e.g., `42°..210°` overlapping `196°..360°`). OpenCASCADE `BRepAlgoAPI_Fuse` rejects identical overlapping curved B-spline skins (`BOPAlgo_AlertBuilderFailed`).
- **DO THIS INSTEAD**:
  1. Unify the spiral scroll ($\theta_0 \to 360^\circ$) AND the $G^1$-matched curved diffuser elbow into **ONE single continuous 3D oriented loft** (`oriented: true`, `ruled: false`, up to `64` sections) re-parameterized by **uniform arc-length spacing** (~10–14 mm per station). `occ_builder` automatically compiles smooth multi-section lofts (`>= 3` stations) with OpenCASCADE **`continuity="C1", parametrization="ChordLength", maxDegree=3`** — avoiding the notorious OCCT global $C^2$ spline overshoot (`+230 mm` ballooning!) while preserving smooth curved NURBS walls.
  2. Hand off cleanly at a planar transverse section to a **2-section analytical straight conical diffuser** (`oriented: true`, **`ruled: true`**) for the straight discharge neck (`0.02 mm` micro-inset at the overlap cap avoids any tangent co-surface degeneracy).

### 2.2 Subtractive 3D Loft (`op: "loft", mode: "cut"`) + Cast Rib "Up-To-Body + Cavity Trim"
Never shell a complex volute casting after adding external ribs or flanges (`addThickSolid` fails across multi-branch curved shells). Instead, use AIMR's native **two-stage additive-outer → subtractive-inner** pattern:
1. **Layer 1 (Additive Outer Envelope)**: Fuse the central impeller drum, outer unified volute+diffuser `loft`, straight conical diffuser neck, bolted discharge/suction/rear flanges, twin mounting support webs **before** the mounting foot baseplate (prevents L1 floating-body errors!), **6 circularly patterned radial suction ribs** (`rib` buried deep inside the suction neck & volute dome + `pattern(type="circular", axis="z")`), and discharge-neck gusset ribs.
2. **Layer 2 (Internal Hydraulic Cavity Trim — automatically placed in `LAYER_CUT`)**:
   - Carve the expanding spiral hydraulic passage + curved diffuser elbow using **`{"op": "loft", "mode": "cut", "oriented": true, ...}`** (exact inner radii $r_{\text{in}}(\theta)$).
   - Carve the straight conical discharge bore (`loft(mode="cut", ruled=True)`) extending `+2 mm` past the flange face.
   - Carve the coaxial impeller chamber, rear cover bore, and axial suction eye (`op: "cut", from_plane: true, reverse: true`) — trimming away any buried rib roots cleanly inside the flow bore (**zero back-face air pockets, zero cavity intrusions!**).
3. **Layer 3 (Multi-Face Bolt Circles)**: Cut bolt holes on all 4 functional faces (`+Z` suction flange, `-Z` rear cover flange, `+Y` discharge flange, `-Y` mounting foot baseplate). Remember S11's plane-sign rule: `from_plane: true` cuts along **`-normal`** unless **`reverse: true`** is set, and on `plane: "top"` `cut` uses `(u, v) = (X, +Z)` whereas `extrude` uses `(X, -Z)`!

---

## 3. Mandatory Verification Checklist (`sw_solver_calls = 0`)

1. **Watertight Single Solid**: `body_count == 1`, `warnings == []`.
2. **3-Plane `occ_slice_section` Hydraulic & Rib Audit** (`finding_count == 0`):
   - **Volute Mid-Plane (`Z = 0`, `XY`)**: `must_be_solid_zones` on the **cutwater tongue** and outer cast walls at `90°/180°/270°/360°`; `must_be_void_zones` inside the impeller eye, expanding spiral stations, throat, and discharge diffuser.
   - **Axial Meridian (`Y = 0`, `XZ`)**: `must_be_solid_zones` inside the `+X`/`-X` radial suction rib roots and front shroud (proves zero `RIB_BACK_VOID`); `must_be_void_zones` continuously along suction eye → impeller chamber → rear cover bore.
   - **Vertical Meridian (`X = 0`, `YZ`)**: `must_be_solid_zones` on the mounting foot baseplate and `90°/270°` outer walls; `must_be_void_zones` in the `90°/270°` scroll cores.
3. **Quantitative Stepanoff Progression & Wall Audit**: probe radial fluid/wall boundaries at `90°, 180°, 270°, 360°` to verify strictly monotonic expansion ($r_{90} < r_{180} < r_{270} < r_{360}$) and uniform cast wall thickness within tolerance of $t_{\text{wall}}$.
4. **Negative Control**: verify that shifting the diffuser inward to pinch/breach the cutwater tongue causes `occ_slice_section` to FAIL on the `cutwater_tongue` `must_be_solid` zone.
5. **DFM + GB/T 14689 A3 Drawing**: run `dfm_audit_part` with explicit confirmed casting alloy (`HT250`) and `render_gb_drawing` verifying `overlap_count == 0` and `truncated_feature_count == 0`.
