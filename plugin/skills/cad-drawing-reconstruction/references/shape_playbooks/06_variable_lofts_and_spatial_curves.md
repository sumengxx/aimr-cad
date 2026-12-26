# S6 Playbook: Variable-Section 3D Lofts, Curved Centerlines & Spatial Transitions

Use this playbook whenever reconstructing crane hooks, forged eye-hooks, curved handles, turbine/impeller blades, gooseneck spouts, or organic variable-diameter ducts that combine **multi-arc $G^1$-tangent centerlines**, **non-parallel 3D cross-sections**, **tapered curved transitions**, and **tangent spherical tips (`SR`)**.

---

## 1. Drawing Reading & Centerline Closure Rules (Zero Guessing)

### 1.1 Constant-Diameter Arcs → Derive the Exact Centerline Radius First
Whenever a curved rod/hook specifies paired concentric outer & inner radii (`R_out`, `R_in`) plus revolved circular sections (`Ød`):
- **Verify constant diameter**: check `R_out - R_in == d` on every bend (e.g., eyelet `R22 - R6 = 16`, neck `R26 - R10 = 16`, S-curve `R40 - R24 = 16`, hook bend `R25 - R9 = 16` → all are constant `Ø16`, `r = 8 mm`!).
- **Compute exact centerline radius**: $R_c = (R_{\text{out}} + R_{\text{in}}) / 2$ (e.g., eyelet `R14`, neck `R18`, S-curve `R32`, bottom hook `R17`).
- **Solve $G^1$-tangent inflection centers algebraically** (never eyeball!):
  - For an arc of centerline radius $R_2$ tangent to a vertical line $X = X_0$ (center on $+X$ side): $X_2 = X_0 + R_2$.
  - When externally tangent to a known circle $(C_1, R_1)$: center distance equals $R_1 + R_2$, giving unique exact $Y_2 = Y_1 \pm \sqrt{(R_1 + R_2)^2 - (X_2 - X_1)^2}$.
- **Inspect end-cap geometry on partial loops**: if a curved eyelet stops at a datum plane (e.g., `X = 0`, sweep `305.66°`), start the sweep directly on that datum plane (`plane: "right", start_offset: 0`) so the flat circular end cap matches both the orthographic line and the 3D render.

### 1.2 Tapered Curved Beaks & Tangent Spherical Tips (`SR`) — Exact Canal-Surface Envelope
When a curved hook bend (`R_out`, `R_in` around $C_{\text{bot}}$) tapers linearly into a spherical tip (`C_tip`, radius `R_tip`, e.g., `SR4`):
1. **Compute the two exact common tangent lines**:
   - **Outer beak line**: outer common tangent between $(C_{\text{bot}}, R_{\text{out}})$ and $(C_{\text{tip}}, R_{\text{tip}})$: $\cos\Delta_1 = (R_{\text{out}} - R_{\text{tip}}) / |C_{\text{tip}} - C_{\text{bot}}|$.
   - **Inner beak line**: internal (crossing) common tangent between $(C_{\text{bot}}, R_{\text{in}})$ and $(C_{\text{tip}}, R_{\text{tip}})$: $\cos\Delta_2 = (R_{\text{in}} + R_{\text{tip}}) / |C_{\text{tip}} - C_{\text{bot}}|$.
   - Notice the outer tangent angle $\theta_{\text{out}}$ and inner tangent angle $\theta_{\text{in}}$ around $C_{\text{bot}}$ **differ by $2\alpha$** (the full cone angle, e.g., $17.03^\circ$, half-angle $\alpha = 8.517^\circ$)!
2. **Exact medial-axis parabola across $[\theta_{\text{in}}, \theta_{\text{out}}]$**:
   - Between $\theta_{\text{in}}$ and $\theta_{\text{out}}$, the outer boundary is still circular ($R_{\text{out}}$) while the inner boundary is already straight ($L_{\text{in}}$).
   - Inscribed spheres touching both follow the exact analytical parabola:
     $$\rho(\theta) = \frac{R_{\text{out}} + R_{\text{in}}}{1 + \cos(\theta - \theta_{\text{in}})}, \qquad r(\theta) = R_{\text{out}} - \rho(\theta)$$
     joining the constant-$r$ bend $C^1$-smoothly at $\theta_{\text{in}}$ and the straight cone axis $C^1$-smoothly at $\theta_{\text{out}}$.
3. **CRITICAL — Canal-Surface Envelope Shift (No Step Ridge on `SR` Sphere!)**:
   - For a tapered tube whose inscribed sphere radius varies along arc-length $s$ with $\sin\alpha = -dr/ds$, the **true tangent cross-section circle** perpendicular to unit tangent $\mathbf{t}$ is NOT centered at $P(s)$ with radius $r(s)$ — it shifts forward toward the narrower end:
     $$P_{\text{env}} = P + r\sin\alpha\,\mathbf{t}, \qquad r_{\text{env}} = r\cos\alpha$$
   - At the spherical tip `C_tip` (`R_tip = 4`), this places the exact $G^1$ cone-to-sphere tangent circle at **$C_{\text{tip}} + R_{\text{tip}}\sin\alpha\,\mathbf{t}$** with radius **$R_{\text{tip}}\cos\alpha$** (e.g., `3.9559 mm`, not `4.000 mm`) — eliminating the visible ring step ridge when fusing `op: "sphere"`!

---

## 2. Canonical Modeling Sequence (3D Oriented Loft & Anti-Overshoot Rules)

### 2.1 Hybrid Architecture: `sweep` (Constant Section) + 3D Oriented `loft` (Variable Section) + `sphere` (Tip)
1. **Constant-section backbone (`op: "sweep"`)**:
   - Sweep all constant-diameter arcs and straight shanks in a single $G^1$-tangent 3D `path`.
   - **Rule**: Split any arc spanning $\ge 180^\circ$ (such as a `305.66°` eyelet loop) into two `< 180°` sub-arcs (`mid` + `to`) so OpenCASCADE `addCircleArc` never degenerates.
2. **Curved variable-section transition (`op: "loft"` with 3D `origin + normal`)**:
   - Schema v2 `op: "loft"` supports up to **32 non-parallel 3D oriented sections** (`{"origin": [x,y,z], "normal": [nx,ny,nz], "profile": {...}}`, optional `"u_axis"`).
   - `occ_builder` automatically builds **twist-free Bishop / parallel-transport frames** across consecutive normals so circular, elliptical, or trapezoidal sections never twist or pinch even past $180^\circ$ bends, and caps B-spline degree at **`maxDegree=3`**.
   - **ANTI-RUNGE-OVERSHOOT RULE (CRITICAL!)**:
     - **NEVER** mix tightly spaced sections (`1–2 mm` apart on a tight transition curve) with widely spaced sections (`8–15 mm` apart on a straight cone) inside a single smooth (`ruled: false`) loft! Non-uniform station spacing triggers cubic/high-degree B-spline overshoot that balloons the solid outward and breaks Boolean fuse.
     - **ALWAYS separate** a curved transition loft (3–5 **uniformly arc-length-spaced** sections, `ruled: false`) from any straight tapered cone/frustum (`2` sections with **`"ruled": true`** → exact analytical conical surface with zero oscillation!).
   - **Watertight overlap**: Overlap the start of each loft `0.5–1.0 mm` (or `2–3°`) back inside the preceding `sweep` / `loft` solid so `occ.fuse` merges cleanly into a single watertight body (`bodies == 1`).
3. **Spherical Tip (`op: "sphere"`)**:
   - Fuse `op: "sphere"` at `C_tip` (`diameter = 2 * R_tip`) directly onto the exact $G^1$ cone tangent circle `P_tan, r_tan`.

---

## 3. Mandatory `occ_slice_section` Verification Checklist

Verify every curved-axis lofted part across **4 diagnostic slices** (`finding_count == 0`):

| # | Diagnostic Slice | Zones to Assert (`occ_slice_section`) | Failure Mode Caught |
|---|---|---|---|
| 1 | **Symmetry Mid-Plane (`Z = 0`)** | `continuity_zones` along shank/bend; `must_be_solid_zones` on eyelet crown, bottom bend crown, tip sphere core; `must_be_void_zones` inside eyelet bore (`Ø12`) & hook throat (`R9`) | B-spline Runge overshoot, self-intersection, eyelet/throat pinch, disconnected beak fuse |
| 2 | **Eyelet Transverse Plane** | `must_be_solid_zones` on both left/right rings (`Ø16`); `must_be_void_zones` inside `Ø12` center; exact area check (`2·π·r²`) | Flattened/twisted ring sweep, wrong major/minor radius |
| 3 | **Straight Shank Plane** | `must_be_solid_zones` on shank core; `must_be_void_zones` just outside `X = 0` & `X = d`; exact area check (`π·r²`) | Offset shank centerline (`X = 0` vs `X = r`) |
| 4 | **Oblique Beak Transverse Plane** | Slice perpendicular to beak axis (`u_axis = [0,0,1]`, `v_axis = n × u`); verify symmetric circular radius `r_perp(s)` & clear exterior | Twisted loft frame, wrong cone taper angle, step discontinuity |

---

## 4. Common Failure Modes & Quick Fixes

| Symptom | Root Cause | Fix |
|---|---|---|
| Curved `loft` balloons to `200+ mm` wide or fails `fuse` | Non-uniform section spacing in smooth `ThruSections` (Runge overshoot) | Split curved transition (uniform spacing, `maxDegree=3`) from straight cone (`2` sections, `"ruled": true`) |
| Visible ring ridge where cone meets `SR` tip sphere | Stopped cone at `C_tip` with `r = R_tip` instead of `R_tip·cos(α)` | Apply canal-surface shift `P_tan = C_tip + R_tip·sin(α)·t`, `r_tan = R_tip·cos(α)` |
| Lofted oval/trapezoid twists 90°–180° around a bend | Manually rotating section axes inconsistently | Omit manual `u_axis` (or keep planar `+Z`) so kernel parallel-transport frames stay twist-free |
| `sweep` fails on `> 180°` loop (e.g., `305°` eyelet) | Single 3-point arc exceeded `180°` | Split loop into two `< 180°` tangent sub-arcs |
