"""Drawing-based preflight for the 05A-15-00 crankshaft/flywheel subassembly."""

TEMPLATE_ID = "stirling_crank_flywheel"
LABEL = "斯特林曲轴与飞轮 2-02"
REFERENCE = "05A-15-00，2020-08，第 4–5 页，曲轴与飞轮子装 2-02"
TOP_ASSEMBLY = "2-02.SLDASM"
FIELDS = (
    ("cheek_width_mm", "曲柄片两直边间距", None, "2-02.5，原图待核对"),
    ("rim_round_mm", "轮缘外圆角半径", None, "2-02.7，A–A 剖视待核对"),
    ("recess_round_mm", "凹台过渡圆角半径", None, "2-02.7，A–A 剖视待核对"),
)
GROUPS = (("rotor", "曲轴与飞轮", "rigid_rotor", TOP_ASSEMBLY),)
PARTS = (
    ("2-02.1", "飞轮侧轴段", {"rotor": ["shaft_flywheel"]}),
    ("2-02.2", "外侧轴段", {"rotor": ["shaft_outboard"]}),
    ("2-02.3", "偏心销", {"rotor": ["crank_pin"]}),
    ("2-02.4", "隔垫", {"rotor": ["washer_1", "washer_2", "washer_3"]}),
    ("2-02.5", "曲柄片", {"rotor": ["cheek_1", "cheek_2"]}),
    ("2-02.6", "飞轮轮毂", {"rotor": ["hub"]}),
    ("2-02.7", "飞轮", {"rotor": ["flywheel"]}),
)
MATES = (
    {"id": "rotor_axis", "label": "两轴段、轮毂和飞轮基于同一主轴线定位", "type": "coaxial",
     "instances": ["shaft_flywheel", "shaft_outboard", "hub", "flywheel"]},
    {"id": "hub_register", "label": "轮毂 Ø28 止口与飞轮中心孔同轴，安装面贴合", "type": "register",
     "instances": ["hub", "flywheel"], "diameter_mm": 28},
    {"id": "hub_fasteners", "label": "轮毂 M6 孔组与飞轮六个 Ø6 孔对正", "type": "pattern_alignment",
     "instances": ["hub", "flywheel"], "pcd_mm": 44, "count": 6},
    {"id": "eccentric_pin", "label": "偏心销轴线平行于主轴，实测中心距 24 mm", "type": "parallel_offset",
     "instances": ["crank_pin", "cheek_1", "cheek_2"], "offset_mm": 24},
)
VERIFICATION_PLAN = (
    {"type": "portable_reopen", "label": "只读重开并核对零件实例、引用与配合"},
    {"type": "fit_measurement", "label": "实测主轴同轴、Ø28 止口、六孔对正、偏心距和轴向定位"},
    {"type": "rotation_samples", "label": "曲轴输入转过 360°，量测偏心销轨迹及各件同转",
     "driver": "shaft_flywheel", "observed": "crank_pin", "angles_deg": list(range(0, 361, 30)),
     "expected_orbit_radius_mm": 24},
    {"type": "interference", "label": "扫查旋转包络，压配接触与意外实体干涉分别记录"},
)


def preflight(parameters):
    checks = []
    for key, label, _, _ in FIELDS:
        value = parameters.get(key)
        if value is None:
            detail = "缺少已核对的原图尺寸。"
        elif key == "cheek_width_mm":
            detail = "" if 18 < value < 64 else "须大于 Ø18 轴孔，并小于 Ø64 外轮廓。"
        else:
            detail = "" if 0 < value < 8 else "须为正且小于相邻轮缘或凹台的 8 mm 轴向尺寸。"
        checks.append(dict(name=key, label=label, type="dimension", passed=not detail,
                           detail=detail or "通过名义包络检查，实际几何需绑定。"))
    rounds = [parameters.get("rim_round_mm"), parameters.get("recess_round_mm")]
    if None not in rounds:
        checks.append(dict(name="rim_land", label="轮缘端面余量", type="stackup",
                           passed=sum(rounds) < 15, detail="两过渡半径之和须小于 (200 − 170) / 2 = 15 mm。"))
    return checks, {"crank_offset_mm": 24}, [check for check in checks if check["type"] == "stackup"]


def instructions(parameters, derived):
    return {"mates": list(MATES), "verification_tasks": list(VERIFICATION_PLAN)}
