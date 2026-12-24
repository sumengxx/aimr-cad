"""Challenge 04 workbench template. Coordinates use the bed frame, with travel along +Z."""

from math import isfinite

from assembly.kinematic_schema import evaluate_stackup_checks

TEMPLATE_ID = "cnc_feed_axis"
LABEL = "CNC 进给轴总成"
REFERENCE = "CNC_Feed_Axis_HGR20_SFU2005_20261122"
TOP_ASSEMBLY = "CNC_Feed_Axis_HGR20_SFU2005.SLDASM"

# key, form label, nominal value, affected interfaces
FIELDS = (
    ("rail_land_y_mm", "床身导轨安装面高度", 55, "床身"),
    ("rail_stack_height_mm", "导轨与滑块叠高", 30, "导轨、滑块"),
    ("trough_y_mm", "床身中槽支承面高度", 28, "床身、支承及驱动安装接口"),
    ("support_center_height_mm", "支承座轴线高度", 32, "BK15、BF15、丝杠与电机轴线"),
    ("nut_center_to_top_mm", "螺母座中心到顶面高度", 25, "螺母座"),
    ("screw_lead_mm", "丝杠导程", 5, "丝杠、螺母及丝杠配合"),
    ("travel_start_z_mm", "前端台中心 Z", 225, "限距配合、前端挡块及限位开关"),
    ("travel_mid_z_mm", "中位台中心 Z", 360, "工作台初始位置"),
    ("travel_end_z_mm", "后端台中心 Z", 495, "限距配合、后端挡块及限位开关"),
)

GROUPS = (
    ("stationary", "固定组", "fixed", "Stationary_Bed_Group.SLDASM"),
    ("rotating", "丝杠旋转组", "revolute", "Rotating_Ballscrew_Group.SLDASM"),
    ("moving_table", "工作台移动组", "prismatic", "Moving_Table_Group.SLDASM"),
)

# Instance IDs in a group are stable; BOM quantities are derived from them.
PARTS = (
    ("Machine_Bed", "床身", {"stationary": ("bed",)}),
    ("Linear_Rail_HGR20", "HGR20 导轨", {"stationary": ("rail_left", "rail_right")}),
    ("Support_Unit_BK15", "BK15 固定端支承座", {"stationary": ("bk15",)}),
    ("Support_Unit_BF15", "BF15 支撑端支承座", {"stationary": ("bf15",)}),
    ("Motor_Bracket_80mm", "80 mm 电机座", {"stationary": ("motor_bracket",)}),
    ("Servo_Motor_80ST_750W", "80ST 伺服电机", {"stationary": ("motor",)}),
    ("End_Stop_Bumper", "挡块", {"stationary": ("stop_fl", "stop_fr", "stop_rl", "stop_rr")}),
    ("Limit_Switch_Sensor", "限位开关", {"stationary": ("switch_front", "switch_rear")}),
    ("Socket_Bolt_M6", "M6 内六角螺钉", {
        "stationary": ("motor_bolt_1", "motor_bolt_2", "motor_bolt_3", "motor_bolt_4"),
        "moving_table": ("nut_bolt_1", "nut_bolt_2", "nut_bolt_3", "nut_bolt_4"),
    }),
    ("Ballscrew_SFU2005", "SFU2005 滚珠丝杠", {"rotating": ("screw",)}),
    ("Locknut_M15", "M15 锁紧螺母", {"rotating": ("locknut",)}),
    ("Servo_Coupling_D40L54", "D40L54 联轴器", {"rotating": ("coupling",)}),
    ("Linear_Carriage_HGH20CA", "HGH20CA 滑块", {
        "moving_table": ("carriage_fl", "carriage_fr", "carriage_rl", "carriage_rr"),
    }),
    ("Ballnut_SFU2005", "SFU2005 滚珠螺母", {"moving_table": ("ballnut",)}),
    ("Nut_Housing_DSG20H", "DSG20H 螺母座", {"moving_table": ("nut_housing",)}),
    ("Worktable_Saddle", "工作台", {"moving_table": ("table",)}),
    ("Sensor_Dog_Plate", "行程感应片", {"moving_table": ("dog",)}),
)

# Rigid envelopes relative to the table center and usable zones in the bed frame.
GUIDE_ZONE_Z = (100, 620)
CARRIAGE_EXTENT_Z = (-98.75, 98.75)
THREAD_ZONE_Z = (104, 596)
NUT_EXTENT_Z = (-22, 20)
TABLE_FRONT_OFFSET_Z = -105
TABLE_THICKNESS = 25


def preflight(parameters):
    invalid = []
    for key, label, _, _ in FIELDS:
        value = parameters[key]
        allows_zero = key in ("rail_land_y_mm", "trough_y_mm")
        if value < 0 or (value == 0 and not allows_zero):
            invalid.append({
                "name": key, "type": "parameter", "label": label, "passed": False,
                "detail": "请输入非负高度。" if allows_zero else "请输入正值。",
            })
    if invalid:
        return invalid, None, []
    rail = [parameters[key] for key in ("rail_land_y_mm", "rail_stack_height_mm")]
    support = [parameters[key] for key in ("trough_y_mm", "support_center_height_mm")]
    nut = [*support, parameters["nut_center_to_top_mm"]]
    front, mid, rear = (parameters[key] for key in (
        "travel_start_z_mm", "travel_mid_z_mm", "travel_end_z_mm",
    ))
    lead = parameters["screw_lead_mm"]
    stroke = rear - front
    turns = stroke / lead
    if not all(isfinite(value) for value in (sum(rail), sum(nut), stroke, turns * 360)):
        raise ValueError("参数组合超出可计算范围，请调整高度、端位或导程。")

    stackup = {
        "name": "zero_shim_height", "lhs_mm": rail, "rhs_mm": nut, "tol_mm": 1e-4,
        "lhs_parameters": ["rail_land_y_mm", "rail_stack_height_mm"],
        "rhs_parameters": ["trough_y_mm", "support_center_height_mm", "nut_center_to_top_mm"],
    }
    height, = evaluate_stackup_checks([stackup], raise_on_failure=False)
    checks = [{
        **height, "type": "stackup", "label": "工作台零垫片高度闭合",
        "detail": (
            f"导轨侧 {height['lhs_mm']:g} mm，螺母座侧 {height['rhs_mm']:g} mm，"
            f"差 {height['error_mm']:g} mm（数值容差 {height['tol_mm']:g} mm）。"
        ),
    }, {
        "name": "travel_order", "type": "ordered_positions", "label": "前端、中位和后端顺序",
        "passed": front < mid < rear,
        "detail": f"需要前端 < 中位 < 后端，当前为 {front:g} / {mid:g} / {rear:g} mm。",
    }]
    for key, label, zone, offsets in (
        ("carriage_on_rail", "四滑块全行程落在导轨内", GUIDE_ZONE_Z, CARRIAGE_EXTENT_Z),
        ("nut_on_thread", "螺母全行程处于有效螺纹段", THREAD_ZONE_Z, NUT_EXTENT_Z),
    ):
        swept = [min(front, mid, rear) + offsets[0], max(front, mid, rear) + offsets[1]]
        checks.append({
            "name": key, "type": "envelope", "label": label,
            "zone_z_mm": list(zone), "swept_z_mm": swept,
            "passed": zone[0] <= swept[0] <= swept[1] <= zone[1],
            "detail": f"扫掠 Z {swept[0]:g}–{swept[1]:g} mm，允许 Z {zone[0]:g}–{zone[1]:g} mm。",
        })
    derived = {
        "rail_carriage_top_y_mm": sum(rail),
        "screw_axis_y_mm": sum(support),
        "nut_housing_top_y_mm": sum(nut),
        "rail_span_x_mm": 170,
        "stroke_mm": stroke,
        "full_stroke_turns": turns,
    }
    return checks, derived, [stackup]


def instance_offsets(parameters, derived):
    """Translations from the part file frame into its rigid group (zero rotation)."""
    x = derived["rail_span_x_mm"] / 2
    rail_y = parameters["rail_land_y_mm"]
    front = parameters["travel_start_z_mm"]
    rear = parameters["travel_end_z_mm"]
    offsets = {
        "rail_left": [-x, rail_y, GUIDE_ZONE_Z[0]],
        "rail_right": [x, rail_y, GUIDE_ZONE_Z[0]],
        "switch_front": [120, 0, front],
        "switch_rear": [120, 0, rear],
    }
    for end, z in (("f", front + CARRIAGE_EXTENT_Z[0] - 7), ("r", rear + CARRIAGE_EXTENT_Z[1] + 7)):
        for side, bumper_x in (("l", -105.5), ("r", 105.5)):
            offsets[f"stop_{end}{side}"] = [bumper_x, rail_y + 2.5, z]
    for end, z in (("f", -60), ("r", 60)):
        for side, rail_x in (("l", -x), ("r", x)):
            offsets[f"carriage_{end}{side}"] = [rail_x, rail_y, z]
    for prefix, bolt_x, y, bolt_z in (
        ("motor_bolt", 26, parameters["trough_y_mm"] + 8.1, (18, 58)),
        ("nut_bolt", 19, derived["rail_carriage_top_y_mm"] + 18.05, (-3, 17)),
    ):
        for index, (xx, zz) in enumerate(((xx, zz) for xx in (-bolt_x, bolt_x) for zz in bolt_z), 1):
            offsets[f"{prefix}_{index}"] = [xx, y, zz]
    return offsets


def instructions(parameters, derived):
    front, mid, rear = (parameters[key] for key in (
        "travel_start_z_mm", "travel_mid_z_mm", "travel_end_z_mm",
    ))
    lead = parameters["screw_lead_mm"]
    axis_y = derived["screw_axis_y_mm"]
    table_y = derived["rail_carriage_top_y_mm"]

    def ref(component, datum, point, axis, radius=None):
        result = {"instance": component, "datum": datum, "origin_mm": point, "axis": axis}
        result["kind"] = "plane" if radius is None else "cylinder"
        if radius is not None:
            result["radius_mm"] = radius
        return result

    axial = [0, 0, 1]
    vertical = [0, 1, 0]
    mates = [
        {"id": "journal", "type": "concentric", "label": "BK15 与丝杠支承轴颈同轴",
         "a": ref("bk15", "bearing_bore_axis", [0, axis_y, 90], axial, 7.55),
         "b": ref("screw", "fixed_end_journal_axis", [0, axis_y, 90], axial, 7.5)},
        {"id": "retention", "type": "distance", "label": "BK15 与锁紧螺母轴向定位",
         "a": ref("bk15", "front_face", [0, axis_y, 76], axial),
         "b": ref("locknut", "rear_face", [0, axis_y, 75.5], axial), "distance_mm": 0.5},
        {"id": "lead", "type": "screw", "label": "丝杠与滚珠螺母导程耦合",
         "a": ref("screw", "thread_cylinder", [0, axis_y, 350], axial, 10),
         "b": ref("ballnut", "bore_axis", [0, axis_y, mid], axial, 10.1),
         "lead_mm_per_rev": lead, "rotation_to_translation_sign": 1},
        {"id": "table_parallel", "type": "parallel", "label": "床身底面与工作台上表面平行",
         "a": ref("bed", "bottom_face", [0, 0, 320], vertical),
         "b": ref("table", "top_face", [0, table_y + TABLE_THICKNESS, mid], vertical)},
        {"id": "travel_limit", "type": "limit_distance", "label": "工作台轴向行程限距",
         "a": ref("bed", "front_face", [0, 15, 0], axial),
         "b": ref("table", "front_face", [0, table_y + 10, mid + TABLE_FRONT_OFFSET_Z], axial),
         "axis": "+Z", "flip_dimension": True, "initial_mm": mid + TABLE_FRONT_OFFSET_Z,
         "min_mm": front + TABLE_FRONT_OFFSET_Z, "max_mm": rear + TABLE_FRONT_OFFSET_Z},
    ]
    tasks = [
        {"id": "reopen_assembly", "type": "assembly_reopen", "label": "装配保存重开和配合核验",
         "expected_mate_ids": [mate["id"] for mate in mates],
         "expected_mate_errors": 0, "check_source_references": True},
    ]
    sampled_z = []
    for name, label, end in (("front", "前端", front), ("rear", "后端", rear)):
        delta = end - mid
        angle = delta / lead * 360
        sampled_z.extend(mid + delta * step / 6 for step in range(1, 6))
        tasks.append({
            "id": f"motion_{name}", "type": "driven_motion", "label": f"单旋转输入驱动至{label}并复位",
            "driver": {"instance": "screw", "axis": "+Z", "axis_point_mm": [0, axis_y, 0],
                       "target_angle_deg": angle},
            "follower": {"group": "moving_table", "axis": "+Z", "start_z_mm": mid,
                         "target_z_mm": end, "expected_delta_mm": delta},
            "expect": {"return_to_z_mm": mid, "lead_mm_per_rev": lead, "position_tol_mm": 0.01,
                       "angle_tol_deg": 0.1, "native_mate_errors": 0},
        })
    tasks.append({
        "id": "sample_interference", "type": "interference_sweep", "label": "全装配 13 个姿态干涉检查",
        "positions": [{"table_z_mm": z, "screw_angle_deg": (z - mid) / lead * 360}
                      for z in sorted([front, mid, rear, *sampled_z])],
        "expected_solid_interference_pairs": 0, "scope": "all_leaf_instances",
    })
    return {
        "coordinate_frame": {"origin_instance": "bed", "up_axis": "+Y", "travel_axis": "+Z"},
        "mate_reference_frame": "bed_frame_at_initial_pose",
        "setup": {
            "stationary": {"fixed": True, "translation_mm": [0, 0, 0]},
            "rotating": {"initial_angle_deg": 0, "axis": "+Z", "axis_point_mm": [0, axis_y, 0],
                         "translation_mm": [0, 0, 0]},
            "moving_table": {"initial_center_z_mm": mid, "axis": "+Z", "translation_mm": [0, 0, mid]},
        },
        "mates": mates,
        "verification_tasks": tasks,
    }
