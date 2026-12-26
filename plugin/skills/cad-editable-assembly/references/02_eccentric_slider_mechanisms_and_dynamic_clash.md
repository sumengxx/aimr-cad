# S12 Playbook: Multi-Part Eccentric Slider Pumps, Cardan-Circle Kinematics & 360° Dynamic Clash Verification

> **When to load**: Multi-part rotary pumps, Oldham couplings, Scotch-yoke compressors, vane/slider pumps, or any assembly where an intermediate slider **simultaneously rotates with a primary shaft AND translates inside a rotating slot** to track a fixed eccentric pin.

## 1. Closed-Form Eccentric-Slider (`eccentric_slider`) Kinematics

Consider a 3-body ternary slider mechanism (e.g., Ternary Slider Pump `SYZBZP01`):
- **Primary rotor** rotates by angle $\theta \in [0, 360°]$ around axis $\hat{k}$ through pivot $O$ (`pivot_mm`).
- **Fixed eccentric pin** sits at $E = O + \vec{e}$ (`eccentric_mm`), with eccentricity $e = \|\vec{e}\|$.
- **Inner/small slider** is journaled on the fixed pin $E$, sliding perpendicularly inside the outer/large slider's cross-channel while rotating synchronously with the rotor:
  - Pure `revolute` around `pivot_mm = E` with `ratio = +1.0`.
- **Outer/large slider** slides along the rotor's diametral slot $\hat{u}(\theta) = R_{\hat{k}}(\theta)\,\hat{u}_0$ (`slot_dir`, perpendicular to $\hat{k}$) while remaining coupled to the inner slider along $\hat{u}(\theta)$:
  - Its geometric center tracks the exact **Cardan circle** of diameter $e$ (radius $e/2$, period $\pi$, pumping **twice per shaft revolution**!):
    $$C_{\text{large}}(\theta) = O + (\vec{e} \cdot \hat{u}(\theta))\,\hat{u}(\theta)$$
  - For $\hat{k} = (1,0,0)$, $\vec{e} = (0, e, 0)$, $\hat{u}_0 = (0, 1, 0)$:
    $$C_{\text{large}}(\theta) = \big(0,\; e\cos^2\theta,\; e\cos\theta\sin\theta\big) = \big(0,\; \tfrac{e}{2}(1+\cos 2\theta),\; \tfrac{e}{2}\sin 2\theta\big)$$
  - Exact rigid-body OpenCASCADE transform from the assembled $\theta = 0$ pose to any $\theta$:
    1. Rotate the large slider by $\theta$ around $O$ along $\hat{k}$;
    2. Translate along $\hat{u}(\theta)$ by $\Delta s(\theta) = \vec{e}\cdot\hat{u}(\theta) - \vec{e}\cdot\hat{u}_0$.

## 2. Declarative `motion_joints` Recipe for `occ_assemble_and_check_clash`

`src/core/occ_assembly.py` natively executes `"type": "eccentric_slider"` inside `coupled_drives` — checking EVERY moving body against BOTH all stationary parts AND every other moving group via real 3D OpenCASCADE `occ.intersect` at every station, AND generating 3D red clash-overlay meshes if any clearance breaks:

```json
{
  "motion_joints": [
    {
      "id": "J1_ROTOR_CYCLE",
      "label": "360 deg Eccentric Double-Slider Clash Sweep",
      "type": "revolute",
      "parts": ["P07_ROTOR"],
      "axis": [1.0, 0.0, 0.0],
      "pivot_mm": [0.0, 0.0, 0.0],
      "min_val": 0.0,
      "max_val": 360.0,
      "steps": 9,
      "coupled_drives": [
        {
          "type": "revolute",
          "parts": ["P12_SMALL_SLIDER"],
          "axis": [1.0, 0.0, 0.0],
          "pivot_mm": [0.0, 5.0, 0.0],
          "ratio": 1.0
        },
        {
          "type": "eccentric_slider",
          "parts": ["P13_LARGE_SLIDER"],
          "axis": [1.0, 0.0, 0.0],
          "pivot_mm": [0.0, 0.0, 0.0],
          "eccentric_mm": [0.0, 5.0, 0.0],
          "slot_dir": [0.0, 1.0, 0.0],
          "ratio": 1.0
        }
      ]
    }
  ]
}
```

### Mandatory Parameter Rules
1. `slot_dir` **must be perpendicular** to `axis` (`|dot(slot_dir, axis)| <= 1e-3`); `occ_assembly` rejects non-orthogonal specs upfront.
2. `eccentric_mm` is the 3D vector `(E - pivot_mm)` from the primary shaft center to the fixed eccentric pin center.
3. Assemble the large slider at its exact **$\theta = 0$ pose** (`C_large(0) = O + (e · u_0) * u_0`), NOT centered at the origin, before sweeping.

## 3. ISO Fit-Clearance & Multi-Fastener Hygiene (Preventing False Clashes)

1. **Use real ISO mid-tolerance clearances for sliding pairs** — never model zero-gap identical nominal diameters on moving fits:
   - Rotor cup in liner (`Ø48 H7/f7`): model bore `Ø48.020`, rotor OD `Ø47.950` (`0.035 mm/side` real oil film).
   - Large slider in rotor slot (`22 H7/f7`): slot `22.020`, slider width `21.960`; large slider outer arc `Ø37.940` (`R=18.970`, so `R + e = 23.970 < 24.010` liner radius at `0°/180°`).
   - Small slider in large slider (`25 H7/f7`): slot `25.020`, height `24.960`; width `11.940` (`5.000 + 5.970 = 10.970 < 11.010` rotor slot half-width at `90°/270°`).
   - Small slider on eccentric pin (`Ø6 H9/f9`): bore `Ø6.025`, pin `Ø5.975`.
2. **Declare every threaded fastener explicitly in `threaded_mates`**:
   - Pass `{"part_a": "<bolt_id>", "part_b": "<housing_id>"}` for all cap bolts and gland screws (e.g., `6× M6×16` + `3× M4×8` = 9 declared pairs) so `occ_assembly` verifies cylindrical engagement (`thread_engagement`) rather than reporting false structural clashes.
3. **Check axial stack-up with spigot & gasket tolerances**:
   - Cover flange face (`X = -0.10`) + gasket (`0.10 mm`) + cover spigot (`2.25 mm` inside `2 +0.4/+0.2`) ends at `X = +2.15`; rotor cup (`27.96 mm` inside `28 f7`) runs `X = 2.22 .. 30.18` inside liner `X = 0.02 .. 30.28` (`30.26 mm` inside `30 +0.5/0`) — guaranteed positive axial clearance on both faces!
4. **Always run a negative clash audit**:
   - Perturb `eccentric_mm` (e.g., `e = 5.0 → 7.0 mm`) and assert `overall_status == "INTERFERENCE_DETECTED"` and `clash_overlay_count >= 1` so you prove the motion sweep genuinely catches interference instead of silently skipping moving pairs.
5. **Confirm with 2-plane `occ_slice_section`**:
   - Slice longitudinal `A-A` (`Z = 0`) to verify full axial stack-up (cover, spigot, pin, sliders, rotor undercut, seal, gland, fasteners) AND transverse `B-B` (`X = port_center`) to verify port alignment and oil-chamber geometry.
