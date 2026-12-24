"""Challenge 05 workbench template: Twin-disc cycloidal pin-wheel reducer (nominal 15:1).

Coordinates use the fixed pin-ring housing frame with shaft axis along +Z.
"""

from math import cos, hypot, isfinite, pi, sin

from assembly.kinematic_schema import evaluate_stackup_checks

TEMPLATE_ID = "cycloidal_reducer"
LABEL = "双摆线盘针轮减速器（挑战 05）"
REFERENCE = "Cycloidal_Reducer_15to1_20261122"
TOP_ASSEMBLY = "Cycloidal_Reducer_15to1.SLDASM"

# key, form label, nominal value, affected interfaces, optional unit (default mm)
FIELDS = (
    ("pin_count", "固定针齿数 N", 16, "固定针齿环、摆线盘齿数 (N−1) 及传动比", "个"),
    ("pin_pcd_mm", "针齿分布圆直径", 104, "针齿环、两端盖针齿孔及摆线盘节圆", "mm"),
    ("pin_d_mm", "固定针齿直径", 6.8, "16 根针齿、端盖安装孔及摆线齿廓偏置", "mm"),
    ("eccentricity_mm", "偏心距 e", 1.5, "双偏心输入轴、摆线齿形与输出销孔直径", "mm"),
    ("profile_clearance_mm", "齿廓与销孔名义让量", 0.15, "摆线齿廓内偏置及输出销运动孔余量", "mm"),
    ("disc_thickness_mm", "单摆线盘厚度", 8, "两摆线盘、双偏心轴段宽及轴向装配空间", "mm"),
    ("disc_gap_mm", "两盘轴向净距", 6, "前后摆线盘轴向隔距与偏心轴中隔环", "mm"),
    ("cavity_length_mm", "中壳内腔轴向长度", 32.2, "中壳轴向长度及内部双盘/输出爪盘净空", "mm"),
    ("output_pin_pcd_mm", "输出销分布圆直径", 60, "输出座 6 根输出销与摆线盘 6 处运动孔", "mm"),
    ("output_pin_d_mm", "输出销直径", 8, "6 根输出销与摆线盘运动孔配合尺寸", "mm"),
)

GROUPS = (
    ("fixed", "固定针齿壳体组", "fixed", "Fixed_Pin_Ring.SLDASM"),
    ("input", "双偏心输入轴", "revolute", "Eccentric_Input.SLDPRT"),
    ("output", "输出销架组", "revolute", "Output_Pin_Carrier.SLDASM"),
    ("disc_front", "前摆线盘组", "planar_eccentric", "Eccentric_Disc_Group.SLDASM"),
    ("disc_rear", "后摆线盘组（反置 180°）", "planar_eccentric", "Eccentric_Disc_Group.SLDASM"),
)

# Exact 14-part, 43-instance BOM verified in Challenge 05 (Cycloidal_Reducer_15to1_20261122).
PARTS = (
    ("Pin_Ring_Housing", "针齿中壳体", {"fixed": ("housing",)}),
    ("Input_End_Cover", "输入端盖", {"fixed": ("input_cover",)}),
    ("Output_End_Cover", "输出端盖", {"fixed": ("output_cover",)}),
    ("Ring_Pin_D6_80", "固定针齿", {"fixed": tuple(f"ring_pin_{i}" for i in range(1, 17))}),
    ("Tie_Bolt_M5", "M5 联接螺钉", {"fixed": tuple(f"tie_bolt_{i}" for i in range(1, 9))}),
    ("Input_Bearing_Envelope", "输入端轴承包络", {"fixed": ("input_bearing",)}),
    ("Output_Bearing_Envelope", "输出端轴承包络", {"fixed": ("output_bearing",)}),
    ("Input_Seal", "输入端油封", {"fixed": ("input_seal",)}),
    ("Output_Seal", "输出端油封", {"fixed": ("output_seal",)}),
    ("Eccentric_Input", "双偏心输入轴", {"input": ("eccentric_input",)}),
    ("Output_Carrier", "输出爪盘主轴", {"output": ("output_carrier",)}),
    ("Output_Pin_D8", "输出销", {"output": tuple(f"output_pin_{i}" for i in range(1, 7))}),
    ("Cycloidal_Disc", "摆线盘", {"disc_front": ("disc_1",), "disc_rear": ("disc_2",)}),
    ("Eccentric_Bearing_Envelope", "偏心轴承包络", {"disc_front": ("ecc_brg_1",), "disc_rear": ("ecc_brg_2",)}),
)

DISC_BORE_D_MM = 22.1
OUTPUT_PIN_COUNT = 6
FRONT_AXIAL_CLEARANCE_MM = 5.0   # Z = 8.0 -> 13.0 mm
REAR_DISC_TO_CLAW_MM = 2.6       # Z = 35.0 -> 37.6 mm
OUTPUT_CLAW_THICKNESS_MM = 2.4   # Z = 37.6 -> 40.0 mm
HOUSING_START_Z_MM = 8.0


def _min_epitrochoid_curvature_mm(radius_r: float, ecc: float, pin_n: int) -> float:
    """Minimum convex curvature radius (signed kappa > 0) of q(t) = R(cos t, sin t) - e(cos Nt, sin Nt).

    Inward left-normal offset q(t) + d*N_left(t) has speed factor (1 - d*kappa(t));
    undercutting occurs only where kappa(t) > 0 and 1/kappa(t) <= d.
    """
    min_rho = float("inf")
    steps = max(720, pin_n * 45)
    for idx in range(steps):
        t = 2.0 * pi * idx / steps
        dx = -radius_r * sin(t) + ecc * pin_n * sin(pin_n * t)
        dy = radius_r * cos(t) - ecc * pin_n * cos(pin_n * t)
        ddx = -radius_r * cos(t) + ecc * (pin_n ** 2) * cos(pin_n * t)
        ddy = -radius_r * sin(t) + ecc * (pin_n ** 2) * sin(pin_n * t)
        speed = hypot(dx, dy)
        cross = dx * ddy - dy * ddx
        if cross <= 1e-12:
            continue
        rho = (speed ** 3) / cross
        if rho < min_rho:
            min_rho = rho
    return min_rho


def preflight(parameters):
    invalid = []
    for item in FIELDS:
        key, label = item[0], item[1]
        value = parameters[key]
        allow_zero = key == "profile_clearance_mm"
        if value < 0 or (value == 0 and not allow_zero):
            invalid.append({
                "name": key, "type": "parameter", "label": label, "passed": False,
                "detail": "请输入非负数值。" if allow_zero else "请输入正值。",
            })
    if invalid:
        return invalid, None, []

    pin_n_raw = parameters["pin_count"]
    pin_n = int(round(pin_n_raw))
    pin_n_is_int = abs(pin_n_raw - pin_n) < 1e-9
    lobes = pin_n - 1
    pin_r_pcd = parameters["pin_pcd_mm"] / 2.0
    pin_r = parameters["pin_d_mm"] / 2.0
    ecc = parameters["eccentricity_mm"]
    clr = parameters["profile_clearance_mm"]
    disc_t = parameters["disc_thickness_mm"]
    disc_gap = parameters["disc_gap_mm"]
    cavity_len = parameters["cavity_length_mm"]
    out_pcd = parameters["output_pin_pcd_mm"]
    out_pin_d = parameters["output_pin_d_mm"]

    if not all(isfinite(v) for v in (pin_r_pcd, pin_r, ecc, clr, disc_t, disc_gap, cavity_len, out_pcd, out_pin_d)):
        raise ValueError("参数超出可计算范围。")

    # 1. Twin-disc 180-deg shared-part symmetry check
    sym_ok = pin_n_is_int and 6 <= pin_n <= 60 and pin_n % 2 == 0
    checks = [{
        "name": "twin_disc_symmetry", "type": "kinematic", "label": "双盘 180° 共件对称与有效齿数",
        "passed": sym_ok,
        "detail": (
            f"针齿数 N={pin_n_raw:g}（摆线盘齿数 {lobes}，减速比 {lobes}:1）。"
            + ("满足 6–60 偶数针齿，双盘可反置 180° 共用同一零件。" if sym_ok else "需为 6–60 范围内的偶数整数。")
        ),
    }]

    # 2. Epitrochoid short-width ratio K1 = e * N / R
    k1 = (ecc * pin_n) / pin_r_pcd
    k1_ok = 0.15 < k1 < 0.85
    checks.append({
        "name": "short_width_ratio", "type": "geometry", "label": "摆线短幅系数 K1 合理区间",
        "passed": k1_ok,
        "detail": f"K1 = e·N/R = {k1:.4f}，推荐区间 0.15–0.85（标称 0.4615）。",
    })

    # 3. Minimum curvature radius vs offset radius (no undercut / self-intersection)
    offset_r = pin_r + clr
    min_rho = _min_epitrochoid_curvature_mm(pin_r_pcd, ecc, max(pin_n, 4))
    curv_ok = min_rho > offset_r + 0.2
    checks.append({
        "name": "no_undercut_curvature", "type": "geometry", "label": "摆线齿廓无根切与自交校验",
        "passed": curv_ok,
        "detail": f"最小曲率半径 ρ_min={min_rho:.3f} mm，内偏置半径 r_p+让量={offset_r:.3f} mm（需 ρ_min > 偏置 + 0.2 mm）。",
    })

    # 4. Adjacent pin circumferential spacing on pin ring
    pin_chord = 2.0 * pin_r_pcd * sin(pi / max(pin_n, 3))
    pin_gap = pin_chord - parameters["pin_d_mm"]
    pin_gap_ok = pin_gap >= 2.0
    checks.append({
        "name": "pin_circumferential_gap", "type": "clearance", "label": "相邻固定针齿周向净距",
        "passed": pin_gap_ok,
        "detail": f"相邻针齿中心弦距 {pin_chord:.2f} mm，净距 {pin_gap:.2f} mm（需 ≥ 2.0 mm）。",
    })

    # 5. Output motion-hole diameter & radial/circumferential bridges on disc
    motion_hole_d = out_pin_d + 2.0 * (ecc + clr)
    disc_root_r = pin_r_pcd - ecc - offset_r
    inner_bridge = (out_pcd / 2.0 - motion_hole_d / 2.0) - (DISC_BORE_D_MM / 2.0)
    outer_bridge = disc_root_r - (out_pcd / 2.0 + motion_hole_d / 2.0)
    hole_chord = out_pcd * sin(pi / OUTPUT_PIN_COUNT)
    circum_bridge = hole_chord - motion_hole_d
    bridges_ok = inner_bridge >= 3.0 and outer_bridge >= 4.0 and circum_bridge >= 4.0
    checks.append({
        "name": "output_hole_bridges", "type": "clearance", "label": "摆线盘输出运动孔壁厚余量",
        "passed": bridges_ok,
        "detail": (
            f"运动孔 Ø{motion_hole_d:.2f} mm；内壁厚 {inner_bridge:.2f} mm（≥3）、"
            f"外壁至齿根 {outer_bridge:.2f} mm（≥4）、孔间壁厚 {circum_bridge:.2f} mm（≥4）。"
        ),
    })

    # 6. Axial cavity stackup check
    required_axial = FRONT_AXIAL_CLEARANCE_MM + 2.0 * disc_t + disc_gap + REAR_DISC_TO_CLAW_MM + OUTPUT_CLAW_THICKNESS_MM
    axial_margin = cavity_len - required_axial
    axial_ok = axial_margin >= 0.0
    stackup = {
        "name": "axial_cavity_stackup",
        "lhs_mm": [FRONT_AXIAL_CLEARANCE_MM, disc_t, disc_gap, disc_t, REAR_DISC_TO_CLAW_MM, OUTPUT_CLAW_THICKNESS_MM],
        "rhs_mm": [cavity_len],
        "tol_mm": max(axial_margin, 0.0) + 1e-4 if axial_ok else 1e-4,
        "lhs_parameters": ["disc_thickness_mm", "disc_gap_mm"],
        "rhs_parameters": ["cavity_length_mm"],
    }
    evaluate_stackup_checks([stackup], raise_on_failure=False)
    checks.append({
        "name": "axial_cavity_stackup", "type": "stackup", "label": "中壳轴向双盘与爪盘装配净空",
        "passed": axial_ok,
        "detail": f"内部总占长 {required_axial:.2f} mm，中壳内腔 {cavity_len:.2f} mm，轴向余量 {axial_margin:.2f} mm（需 ≥ 0）。",
    })

    output_angle_per_rev = -360.0 / max(lobes, 1)
    disc1_z0 = HOUSING_START_Z_MM + FRONT_AXIAL_CLEARANCE_MM
    disc2_z0 = disc1_z0 + disc_t + disc_gap
    derived = {
        "reduction_ratio": lobes,
        "output_angle_per_input_rev_deg": round(output_angle_per_rev, 4),
        "short_width_ratio_k1": round(k1, 4),
        "min_curvature_radius_mm": round(min_rho, 4),
        "disc_outer_radius_approx_mm": round(pin_r_pcd + ecc - offset_r, 3),
        "disc_motion_hole_d_mm": round(motion_hole_d, 3),
        "disc_front_z_range_mm": [round(disc1_z0, 3), round(disc1_z0 + disc_t, 3)],
        "disc_rear_z_range_mm": [round(disc2_z0, 3), round(disc2_z0 + disc_t, 3)],
        "axial_margin_mm": round(axial_margin, 3),
    }
    return checks, derived, [stackup]


def instance_offsets(parameters, derived):
    """Nominal rigid-group translations in mm."""
    pin_r_pcd = parameters["pin_pcd_mm"] / 2.0
    out_r_pcd = parameters["output_pin_pcd_mm"] / 2.0
    pin_n = int(round(parameters["pin_count"]))
    offsets = {}
    for idx in range(1, 17):
        ang = 2.0 * pi * (idx - 1) / max(pin_n, 1)
        offsets[f"ring_pin_{idx}"] = [round(pin_r_pcd * cos(ang), 4), round(pin_r_pcd * sin(ang), 4), 0.0]
    for idx in range(1, 7):
        ang = 2.0 * pi * (idx - 1) / OUTPUT_PIN_COUNT
        offsets[f"output_pin_{idx}"] = [round(out_r_pcd * cos(ang), 4), round(out_r_pcd * sin(ang), 4), 0.0]
    for idx in range(1, 9):
        ang = 2.0 * pi * (idx - 1) / 8.0 + pi / 8.0
        offsets[f"tie_bolt_{idx}"] = [round((pin_r_pcd + 8.0) * cos(ang), 4), round((pin_r_pcd + 8.0) * sin(ang), 4), 0.0]
    return offsets


def instructions(parameters, derived):
    ecc = parameters["eccentricity_mm"]
    ratio = derived["reduction_ratio"]
    out_deg = derived["output_angle_per_input_rev_deg"]
    z1_start, _ = derived["disc_front_z_range_mm"]
    z2_start, _ = derived["disc_rear_z_range_mm"]

    def ref(component, datum, point, axis, radius=None):
        result = {"instance": component, "datum": datum, "origin_mm": point, "axis": axis}
        result["kind"] = "plane" if radius is None else "cylinder"
        if radius is not None:
            result["radius_mm"] = radius
        return result

    axial = [0, 0, 1]
    mates = [
        {"id": "input_concentric", "type": "concentric", "label": "输入端盖轴承孔与双偏心输入轴同轴",
         "a": ref("input_bearing", "inner_bore", [0, 0, 4], axial, 6.0),
         "b": ref("eccentric_input", "main_journal", [0, 0, 4], axial, 6.0)},
        {"id": "input_axial", "type": "coincident", "label": "输入轴轴肩与输入端轴承内圈轴向定位",
         "a": ref("input_bearing", "inner_face", [0, 0, 8], axial),
         "b": ref("eccentric_input", "shoulder_face", [0, 0, 8], axial)},
        {"id": "output_concentric", "type": "concentric", "label": "输出端盖轴承孔与输出爪盘主轴同轴",
         "a": ref("output_bearing", "inner_bore", [0, 0, 44], axial, 13.0),
         "b": ref("output_carrier", "main_shaft", [0, 0, 44], axial, 13.0)},
        {"id": "output_axial", "type": "coincident", "label": "输出爪盘端面与输出轴承轴向定位",
         "a": ref("output_bearing", "inner_face", [0, 0, 40.2], axial),
         "b": ref("output_carrier", "rear_face", [0, 0, 40.2], axial)},
        {"id": "disc1_eccentric", "type": "concentric", "label": "前摆线盘偏心轴承与输入轴前偏心段同轴",
         "a": ref("ecc_brg_1", "inner_bore", [ecc, 0, z1_start + 4], axial, 8.0),
         "b": ref("eccentric_input", "ecc_journal_1", [ecc, 0, z1_start + 4], axial, 8.0)},
        {"id": "disc1_axial", "type": "coincident", "label": "前摆线盘轴向定位面贴合",
         "a": ref("eccentric_input", "ecc_step_1", [ecc, 0, z1_start], axial),
         "b": ref("disc_1", "front_face", [ecc, 0, z1_start], axial)},
        {"id": "disc2_eccentric", "type": "concentric", "label": "后摆线盘偏心轴承与输入轴后偏心段（180°）同轴",
         "a": ref("ecc_brg_2", "inner_bore", [-ecc, 0, z2_start + 4], axial, 8.0),
         "b": ref("eccentric_input", "ecc_journal_2", [-ecc, 0, z2_start + 4], axial, 8.0)},
        {"id": "disc2_axial", "type": "coincident", "label": "后摆线盘轴向定位面贴合",
         "a": ref("eccentric_input", "ecc_step_2", [-ecc, 0, z2_start], axial),
         "b": ref("disc_2", "front_face", [-ecc, 0, z2_start], axial)},
        {"id": "ratio_input_output", "type": "gear", "label": f"输入轴与输出销架 {ratio}:1 反向传动比耦合",
         "a": ref("eccentric_input", "main_journal", [0, 0, 4], axial, 6.0),
         "b": ref("output_carrier", "main_shaft", [0, 0, 44], axial, 13.0),
         "ratio": [ratio, 1], "reverse": True},
        {"id": "disc1_phase_parallel", "type": "parallel", "label": "前摆线盘与输出销架同向角相位约束",
         "a": ref("disc_1", "datum_plane", [ecc, 0, z1_start], [0, 1, 0]),
         "b": ref("output_carrier", "datum_plane", [0, 0, 38], [0, 1, 0])},
        {"id": "disc2_phase_parallel", "type": "parallel", "label": "后摆线盘与输出销架同向角相位约束",
         "a": ref("disc_2", "datum_plane", [-ecc, 0, z2_start], [0, 1, 0]),
         "b": ref("output_carrier", "datum_plane", [0, 0, 38], [0, 1, 0])},
    ]

    sample_angles = [round(step * 15.0, 4) for step in range(25)]
    tasks = [
        {"id": "reopen_assembly", "type": "assembly_reopen", "label": "装配保存重开与 11 条原生配合核验",
         "expected_mate_ids": [m["id"] for m in mates], "expected_mate_errors": 0, "check_source_references": True},
        {"id": "single_motor_cycle", "type": "driven_rotation", "label": f"单电机驱动输入 +360° 验证输出 {out_deg:g}°",
         "driver": {"instance": "eccentric_input", "axis": "+Z", "axis_point_mm": [0, 0, 0], "target_angle_deg": 360.0},
         "follower": {"group": "output", "axis": "+Z", "expected_delta_deg": out_deg, "ratio": ratio},
         "expect": {"angle_tol_deg": 0.1, "native_mate_errors": 0}},
        {"id": "sample_interference_25", "type": "interference_sweep", "label": "全装配 25 个均匀姿态零干涉复核",
         "positions": [
             {"input_angle_deg": a, "output_angle_deg": round(-a / ratio, 4)}
             for a in sample_angles
         ],
         "expected_solid_interference_pairs": 0, "scope": "all_leaf_instances"},
    ]
    return {
        "coordinate_frame": {"origin_instance": "housing", "axis": "+Z"},
        "mate_reference_frame": "housing_frame_at_initial_pose",
        "setup": {
            "fixed": {"fixed": True, "translation_mm": [0, 0, 0]},
            "input": {"initial_angle_deg": 0, "axis": "+Z", "translation_mm": [0, 0, 0]},
            "output": {"initial_angle_deg": 0, "axis": "+Z", "translation_mm": [0, 0, 0]},
            "disc_front": {"initial_angle_deg": 0, "eccentric_offset_mm": [ecc, 0, z1_start]},
            "disc_rear": {"initial_angle_deg": 180, "eccentric_offset_mm": [-ecc, 0, z2_start]},
        },
        "mates": mates,
        "verification_tasks": tasks,
    }
