# Battle-Tested Mechanical CAD Pitfalls (Distilled from AIMR R1–R12 & Live SW Trials)

1. **Title-Block Page Numbers Trick Vision Models**: Seeing `"SHEET 3 OF 3"` does NOT mean parts 1–17 are missing on Sheets 1–2. Always tile-crop (`cad_crop_drawing_region`) and inspect every BOM entry before declaring missing data.
2. **Coordinate Sign Traps on `top` vs `right` Planes**:
   - `front` plane: sketch `(u, v) = (X, Y)`, normal `+Z`.
   - `top` plane positive extrusion: sketch `(u, v) = (X, -Z)`, normal `+Y`.
   - `top` plane offset `cut` with `from_plane: true`: profile coords are world `(X, Z)`, `start_offset` is signed `Y`, cuts toward `-Y` by default (`reverse: true` cuts toward `+Y`).
   - Always verify cut direction and remaining wall thickness on blind holes and pockets!
3. **Revolved Shafts (`revolve` around Z)**:
   - Half-profiles must stay strictly on one side of the revolution axis (no axis-crossing polygons).
   - If your profile is drawn on `front` plane with global `axis: "z"`, use `plane: "right"` or `plane: "top"` (or pass through `occ_validate_and_autofix` which applies exact +90° orientation-preserving rotation).
4. **Sub-Feature Tree Nodes (Cosmetic Threads & Consumed Sketches)**:
   - In SolidWorks, a `cosmetic_thread` or consumed sketch often lives as a child feature under its parent `revolve` or `extrude` node. Never scan only top-level feature names — traverse consumed child features too (`drawing_audit.py` handles this natively).
5. **Ray Probes Inside Bounding Box / On C1 Seams**:
   - Ray origins inside the solid envelope fail native ray casting; always place origins outside the full part bbox (e.g., `min - 20 mm`).
   - Avoid shooting rays directly onto fillet/cylinder C1 tangent seams; pick smooth interior stations away from transition radii (e.g., for `R18 + R2`, probe at `r = 21` in the smooth zone `20 < r < 23`).
6. **Offset Sections (`错位剖视`) & Equal-Wall Shells**:
   - Map each offset section segment to its own axis separately — never mirror an asymmetric section onto the wrong shaft axis.
   - On an angled equal-wall shell of normal thickness `t` at angle `θ`, a vertical ray measures `t / cos(θ)` — do not confuse vertical chord thickness with wall thickness error!
7. **Standard Fasteners & GB/T Keys**:
   - Never guess non-standard flat key lengths (e.g., `44, 66, 74, 76, 116 mm` do NOT exist in GB/T 1096!). Always snap to GB/T 1096 standard series (`40, 45, 50, 56, 63, 70, 80, 90, 100, 110, 125`).
   - For standard bolts, nuts, washers, bearings, and retaining rings, call `generate_cots_standard_part` or read `aimr://catalog/cots` instead of modeling threads from scratch.
8. **Blind Feature Edits & Edge Fillets**:
   - When modifying a single existing blind cut depth or adding finishing edge fillets on a verified SolidWorks part, preserve feature IDs and inspect sharp edges before filleting — never blindly rebuild from scratch when an in-place verified workflow exists.
9. **Cosmetic Threads Require Explicit `cosmetic_thread_group` Independent Checks (v1.4.1)**:
   - In SolidWorks, standalone `op: "cosmetic_thread"` features (and threaded-hole cosmetic annotations) live as child sub-features under their parent bore rather than top-level `FirstFeature` nodes. Always pair them with an explicit `cosmetic_thread_group` check in `requirements.json` (verifying `spec`, `diameter_mm`, `depth_mm`, `edge_radius_mm`, `apply_thread=0`, `center_mm`, `axis`) so `drawing_audit.verify` independently proves the thread survived read-only reopen.
10. **360°-Revolve Seam Ray Avoidance & Multi-Position Datum Holes (v1.4.1)**:
    - A `360°` revolve on `right` or `top` plane places its B-rep seam edge on `X = 0` or `Y = 0`. Never fire a `ray_group` probe straight along `Y = 0` or `X = 0` through a revolved cylinder seam (SolidWorks will return `Ambiguous or grazing ray hit`); offset the probe by `1.5–2.0 mm` off the seam line into smooth interior metal.
    - Multi-position `hole` features on `top`/`right` datum planes emit `{fid}_1 .. {fid}_N` sub-features in SolidWorks; `drawing_audit.verify` accepts `fid` only when **all** `N` sub-features are present in the reopened native tree.
11. **Zero-Sliver Arc-Ended Radial Ribs & Flush Split-Case Ruled Lofts (v1.4.1)**:
    - A flat-ended rectangular radial rib of width `w` ending at `r_out = R` actually protrudes to $\sqrt{R^2 + (w/2)^2} > R$ at its corners, creating tiny crescent slivers when merged with an `R` outer rim. Terminate radial ribs with a true concentric arc of radius `R` centered at `(0, 0)` (chord length $r_{\text{chord}} = \sqrt{R^2 - (w/2)^2}$).
    - For half-flanges or drafted conical nozzles truncated flush at a split-case mating plane (`Z = 0`), prefer a 2-section `ruled: true` `loft` of flush-truncated circular arcs over extruding a full circle and trimming coplanar at `Z = 0` (eliminates coplanar Boolean degeneracy in both OpenCASCADE and SolidWorks).
