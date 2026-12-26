# S15 · C3D10 and 3D SIMP for a CNC cantilever

Use this loop for a single elastic solid with known interfaces and a defined load case. Keep the baseline, candidate and control under the same force, fixture, material and acceptance limits. Save STEP hashes and the input IR beside the results.

## 1. Establish the baseline

- **Rule #6 — material provenance.** Require an explicit alloy and temper, product form, source, elastic modulus E, Poisson ratio ν, density ρ and yield stress σy before quoting SF. Record assumptions and resolve conflicts before release. S15 uses the supplied 6061-T6 design values of 69,000 MPa, 0.33, 2,700 kg/m³ and 276 MPa. AIMR's 6061_T6 catalog gives 68,900 MPa and 240 MPa. The study reports a separate 240 MPa yield sensitivity. Obtain the applicable certificate for production.
- Use `occ_build_part` and validate the resulting STEP body, bores, units and volume. Compute mass from CAD volume and density. Record supports, load patch, resultant, direction and moment arm. S15 clamps the X-min end and applies 2,500 N along −Y across the X-max boss face. The two mounting bores and tip bore are geometric interfaces. The fixture idealizes a rigid clamp.
- Call `run_fea_c3d10` with `fixed_face`, `load_face`, `load_vector_n`, explicit material properties and `n_modes=3`. The face tool divides the force equally among selected nodes. For a prescribed traction use `mesh_geometry_in_memory` with surface triangles, area-weighted patch forces and `solve_tet10_elasticity` as in S15. Inspect selected nodes and reaction balance. Reject empty, overlapping or unintended patches. Model bearing contact or distributed pressure when the actual load enters through a bore.

## 2. Verify the elastic solution

- Avoid point loads, point restraints and sharp reentrant corners. Verify positive Jacobians and the free-DOF residual ‖Kff uf − Ff‖ / ‖Ff‖ plus resultant balance. Require equilibrium residual < 1e-4. For a pure couple check the moment balance. Refine by at least 12% in element or DOF count and require both peak displacement and engineering stress to change by at most 2% on the final pair.
- Read the engineering von Mises stress as the volume-weighted P99.5 of element-mean Gauss stresses. Compare it with the raw Gauss peak, the interior peak and the averaged nodal peak. Inspect persistent hotspots and repeat with finer local geometry or contact. A percentile can miss a small critical ligament. Evaluate SF = σy / engineering stress at full precision. S15 requires SF ≥ 2.0.
- Use the same restraints for the consistent-mass eigenproblem Kφ = ω²Mφ. Check positive ordered frequencies, eigenpair residuals and integrated mass against CAD. Compare f1 with excitation and harmonics. S15 assumes 100 Hz excitation and requires f1 ≥ 150 Hz. Include attached equipment and joint compliance before claiming installed resonance margins.

## 3. Optimize the real domain

- Pass the baseline `step_path` to `run_topology_optimization_3d` with `grid`, `supports`, `loads`, `passive_boxes` and a feasible `volume_fraction`. Boxes use [xmin, ymin, zmin, xmax, ymax, zmax] in mm. Preserve bolt lands, bearing seats and load bosses. Keep bores void. Check the center-sampled design mask against the STEP. Refine the grid if a bore or thin ligament disappears.
- S15 uses 24 × 12 × 3 cells and 0.50 target retention. Request `include_voxel_fields=True` for the design, density, passive and binary masks. Verify convergence, protected voxel counts, one face-connected load path, full applied load and binary equilibrium ≤ 1e-5. Check the fused STEP volume against retained cell volume. Reject `STRUCTURAL_DISCONNECTED`, missing binary results or equilibrium warnings.
- Compare binary compliance C with the full voxel baseline. The efficiency ratio Csolid / (Cbinary × retained fraction) must exceed 1 for improvement. Keep voxel and CAD baselines separate. A density field alone cannot establish yield strength or modal performance.

## 4. Translate and challenge the design

- Never machine raw stair-stepped voxels. Trace continuous bands and put triangular or trapezoidal through-windows between them. S15 keeps the paired diagonal ribs from the root to the tip around one tapered window. Keep interfaces intact. Use tangent internal fillets at least as large as the cutter radius. S15 uses R4 with a Ø6 end mill and a 3 mm minimum ligament.
- Run `dfm_audit_part` on the IR and exported STEP. Check cutter reach, access along the milling axis, internal corners and minimum clearance between cuts, bores and the outer contour. The stock and shell thickness rules need a separate ligament check for through-windows.
- Repeat C3D10 static and modal analysis. Use |F|² / (F·u) for directional stiffness and divide by CAD mass. Require ≥20% CAD mass reduction, improved specific stiffness, DFM pass and all structural gates. Report any loss of absolute stiffness.
- Widen the window across the principal ribs and repeat the same analysis. Require a converged, balanced solution that fails SF or another predefined structural limit. A meshing or solver error cannot demonstrate a strength failure.

The study covers linear static response and bare-bracket modes. It leaves fatigue, contact, bolt preload, motor inertia, service spectra, toolpaths and manufacturing qualification open. Reproduce it with `py -3.13 -B -X utf8 output/shape_study_s15_fea_simp/build_s15_fea_simp_loop.py`.
