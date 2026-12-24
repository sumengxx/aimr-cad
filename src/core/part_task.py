"""Local, versioned tasks for round flanges and rectangular mounting plates."""

from hashlib import sha256
import json
import math
from pathlib import Path
import re
import unicodedata
from uuid import uuid4

from . import compiler, drawing_requirements, flywheel_task, native_session_guard, schema, workflow_runner as workflow
from validation.engine import validate_compliance


FIELDS = {
    "outer_d": "外径",
    "thickness": "板厚",
    "bore_d": "中心通孔直径",
    "bolt_pcd": "分度圆直径",
    "bolt_d": "安装通孔直径",
}
PLATE_FIELDS = {
    "length": "板长",
    "width": "板宽",
    "thickness": "板厚",
    "pitch_x": "长向孔距",
    "pitch_y": "宽向孔距",
    "bolt_d": "安装通孔直径",
}
FLANGE = "round_flange"
PLATE = "mounting_plate"
SHAFT_FIT = "sleeve_shaft"
BRACKETS = "three_brackets"
REVIEWED_DRAWING = "reviewed_drawing"
SHAFT_FIT_FIELDS = {
    "outer_d": "轴套外径", "bore_d": "轴套孔径", "sleeve_h": "轴套长度",
    "shaft_d": "轴径", "shaft_h": "轴长",
}
BRACKET_FIELDS = {"bracket_gap": "支架间隙"}
FAMILY_FIELDS = {FLANGE: FIELDS, PLATE: PLATE_FIELDS, SHAFT_FIT: SHAFT_FIT_FIELDS, BRACKETS: BRACKET_FIELDS,
                 flywheel_task.FAMILY: flywheel_task.FIELDS, REVIEWED_DRAWING: {}}
ASSEMBLY_FAMILIES = {SHAFT_FIT, BRACKETS}
FAMILY_LABELS = {FLANGE: "圆形安装法兰", PLATE: "矩形安装板", SHAFT_FIT: "轴套与轴装配", BRACKETS: "CSWA 三支架两销",
                 flywheel_task.FAMILY: flywheel_task.LABEL, REVIEWED_DRAWING: "人工核图零件"}
MAX_IMPORT_BYTES = 16 * 1024
ACTIVE = {"queued", "running"}
FAILED = {"interrupted", "failed", "needs_review"}
VERIFIED_OUTPUT = {"accepted", "trial_ready"}
_PREFLIGHT_FAILURES = {
    "EXACT_SINGLE_NATIVE_PID_REQUIRED": ("工作台绑定的 SolidWorks 会话不可用", "确认本机仅有一个空闲的 SolidWorks 实例，并用当前进程 ID 启动工作台。"),
    "SOLVER_PROCESS_ACTIVE": ("SolidWorks 求解器正在运行", "等正在进行的求解结束后，再准备同参数新版本。"),
    "OTHER_PYTHON_WORKER_REQUIRES_REVIEW": ("检测到另一 Python 进程", "确认其他建模或验收工作已经结束，再准备同参数新版本。"),
    "IDLE_SESSION_REQUIRED": ("SolidWorks 中还有打开的文档", "请在 SolidWorks 保存并关闭当前文档，再准备同参数新版本。"),
    "Busy": ("共享原生会话正被占用", "等当前流程结束后，再准备同参数新版本。"),
}
_NUMBER = r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:mm|毫米)?"
_DIAMETER = r"(?:[øφ⌀]|直径)?\s*" + _NUMBER
_PCD = r"(?:分度圆|节圆|pcd)"
_HOLES = r"(?:4|四)\s*(?:个\s*|[-x×*]\s*)(?:均布的?)?\s*"
_PATTERNS = {
    "outer_d": (r"外径\s*" + _DIAMETER,),
    "thickness": (r"(?:板厚|厚度|厚)\s*" + _NUMBER,),
    "bore_d": (r"(?:中心通孔|中心孔|中孔)\s*" + _DIAMETER,),
    "bolt_pcd": (_PCD + r"\s*(?:直径\s*)?" + _DIAMETER,
                 _DIAMETER + r"\s*(?:的\s*)?" + _PCD),
    "bolt_d": (_HOLES + _DIAMETER + r"\s*(?:均布)?(?:的\s*)?(?:安装)?通孔",
               _HOLES + r"(?:安装)?通孔\s*" + _DIAMETER,
               r"安装通孔(?:孔径)?\s*" + _DIAMETER),
}
_PLATE_PATTERNS = {
    "length": (r"(?:板长|长度|长)\s*" + _NUMBER,),
    "width": (r"(?:板宽|宽度|宽)\s*" + _NUMBER,),
    "thickness": _PATTERNS["thickness"],
    "pitch_x": (r"(?:长向|横向|x\s*(?:向|方向))孔距\s*" + _NUMBER,),
    "pitch_y": (r"(?:宽向|纵向|y\s*(?:向|方向))孔距\s*" + _NUMBER,),
    "bolt_d": _PATTERNS["bolt_d"],
}
_PLATE_NAME = re.compile(r"矩形安装板|矩形底板|安装板|底板")
_SHAFT_FIT_NAME = re.compile(r"轴套与轴装配|轴套小装配")
_BRACKET_NAME = re.compile(r"(?:cswa\s*)?三支架两销(?:装配)?")
_SHAFT_FIT_PATTERNS = {
    key: (label + r"\s*" + _DIAMETER,) for key, label in SHAFT_FIT_FIELDS.items()
}
_BRACKET_PATTERNS = {"bracket_gap": (r"(?:支架间隙|间隙)\s*" + _NUMBER,)}
_INCOMPATIBLE_SHAFT_FIT = re.compile(
    r"滚动轴承|滚珠|滚针|螺纹|螺钉|螺栓|键槽|键连接|卡簧|台阶|倒角|开槽|"
    r"过盈|压入|压配|止转|偏心|不同心|不齐平|轴向[^，。；]{0,8}(?:滑动|移动|窜动)"
)
_FILLER = re.compile(
    r"圆形安装法兰|圆形法兰|圆法兰|安装法兰|法兰板|法兰|生成|制作|设计|做|一个|一块|一件|"
    r"开|布置|分布|均布|通孔|带|上|在|和|与|的|[\s,;。.!、:：=]+"
)
_FOUR_FASTENERS = re.compile(r"(?<![0-9.])(?:4|四)\s*个\s*(?:安装孔|螺钉|螺栓)")
_UNRESOLVED_MEASUREMENT = re.compile(
    r"[0-9øφ⌀±×<>≤≥″]|(?<![a-z])(?:m|cm|dm|um|µm|in|inch|inches|ft)(?![a-z])|"
    r"(?<!毫)米|公分|英寸|英尺|公差|以内|以上|以下|至少|至多|不超过|不小于|"
    r"[零一二三五六七八九十两]+\s*个?\s*(?:孔|通孔|安装孔|螺钉|螺栓)"
)


class TaskConflict(RuntimeError):
    pass


def diagnose(task):
    status = task["status"]
    if status not in FAILED:
        return None
    stage = task.get("stage")
    step = task.get("current_step")
    error = task.get("error") or ""
    error_type, _, detail = error.partition(": ")
    code = detail.split(":", 1)[0]
    retry = False
    if status == "interrupted":
        summary = "工作台服务曾中断，原运行记录已保留。"
        action = "可以用已确认的尺寸准备新版本，再从头生成。"
        retry = True
    elif stage == "guarding" and (code in _PREFLIGHT_FAILURES or error_type == "Busy"):
        summary, action = _PREFLIGHT_FAILURES[error_type if error_type == "Busy" else code]
        retry = True
    elif error_type == "IntegrityError" or detail in {"已确认方案文件校验失败", "已确认的输入文件校验失败"}:
        summary = "已确认的输入或方案校验失败。"
        action = "核对描述和尺寸后，重新提取尺寸建立任务。"
    elif status == "needs_review":
        summary = "原生模型需要复核。"
        action = "查看验收项与原生记录，核对原因后再确认修正过的尺寸。"
    else:
        summary = "原生特征执行失败。" if step else "运行在当前阶段失败。"
        action = "查看诊断记录和 SolidWorks 状态，核对原因后再操作。"
    if native_session_guard.pending_guards():
        action = "共享原生会话仍有待处理记录。请先复核原生会话；工作台会保留守卫和现场。"
        retry = False
    return dict(stage=stage, step=step, summary=summary, action=action, can_retry=retry)


def _parse_part(sentence, recommended_family=None):
    if not isinstance(sentence, str) or not 1 <= len(sentence.strip()) <= 500:
        raise ValueError("请输入 1 至 500 字的零件描述")
    remaining = unicodedata.normalize("NFKC", sentence).casefold()
    params = {}
    issues = []
    flange = "法兰" in remaining
    plate = bool(_PLATE_NAME.search(remaining))
    shaft_fit = bool(_SHAFT_FIT_NAME.search(remaining))
    brackets = bool(_BRACKET_NAME.search(remaining))
    explicit_families = [key for key, present in (
        (FLANGE, flange), (PLATE, plate), (SHAFT_FIT, shaft_fit), (BRACKETS, brackets)
    ) if present]
    explicit_family = explicit_families[0] if len(explicit_families) == 1 else FLANGE
    family = recommended_family or explicit_family
    if recommended_family and explicit_families and explicit_families != [family]:
        issues.append("建议路线与原句指定的类型不一致，请明确一种零件或装配。")
    elif not recommended_family and len(explicit_families) != 1:
        issues.append("请明确指定一种建模类型：圆形安装法兰、矩形安装板、轴套与轴或三支架两销")
    if family == PLATE:
        remaining = _PLATE_NAME.sub("", remaining)
        remaining = re.sub(r"四角", "", remaining)
    if family == SHAFT_FIT:
        remaining = _SHAFT_FIT_NAME.sub("", remaining)
    if family == BRACKETS:
        remaining = _BRACKET_NAME.sub("", remaining)
    fields = FAMILY_FIELDS[family]
    patterns_by_field = {
        FLANGE: _PATTERNS, PLATE: _PLATE_PATTERNS, SHAFT_FIT: _SHAFT_FIT_PATTERNS, BRACKETS: _BRACKET_PATTERNS,
    }[family]
    for field, patterns in patterns_by_field.items():
        matches = []
        for pattern in patterns:
            def capture(match):
                matches.append(float(match.group(1)))
                return " "

            remaining = re.sub(pattern, capture, remaining)
        if matches and len(set(matches)) == 1 and math.isfinite(matches[0]):
            params[field] = matches[0]
        elif matches:
            issues.append(f"{fields[field]}存在冲突或数值超出范围")
    extra = _FILLER.sub("", remaining)
    if recommended_family:
        unresolved = remaining if family == SHAFT_FIT else _FOUR_FASTENERS.sub("", remaining)
        if family == SHAFT_FIT and _INCOMPATIBLE_SHAFT_FIT.search(unresolved):
            issues.append("原句包含当前轴套与轴路线不支持的结构或配合。")
        if _UNRESOLVED_MEASUREMENT.search(unresolved):
            issues.append("原句含有未识别的尺寸、孔数或单位，请明确后再确认。")
        for key, value in params.items():
            if not 0.01 <= value <= 10000:
                issues.append(f"请核对 0.01 至 10000 mm 的{fields[key]}。")
    elif extra:
        issues.append(f"有未识别或超出支持范围的描述：{extra}")
    return family, params, issues


def parse_sentence(sentence):
    _, params, issues = _parse_part(sentence)
    return params, issues


def next_question(task):
    if task["status"] != "draft" or task["issues"]:
        return None
    fields = FAMILY_FIELDS[task.get("family", FLANGE)]
    for field, label in fields.items():
        if field not in task["parsed"]:
            return {"field": field, "label": label, "prompt": f"{label}是多少毫米？"}
    return None


def _dimensions(params, fields):
    for key, label in fields.items():
        value = params.get(key)
        if type(value) not in (int, float) or not 0.01 <= value <= 10000:
            raise ValueError(f"请确认 0.01 至 10000 mm 的尺寸：{label}")
    return tuple(params[key] for key in fields)


def flange_plan(params, source, source_sha):
    outer, thick, bore, pcd, bolt = _dimensions(params, FIELDS)
    if pcd + bolt >= outer:
        raise ValueError("安装孔与法兰外缘相交，请检查外径、分度圆和安装孔径")
    if bore + bolt >= pcd:
        raise ValueError("安装孔与中心通孔相交，请检查孔径和分度圆")
    if bolt >= pcd / math.sqrt(2):
        raise ValueError("相邻安装孔相交，请检查分度圆和安装孔径")

    radius = pcd / 2
    positions = [(radius, 0), (0, radius), (-radius, 0), (0, -radius)]
    recipe = {
        "version": "2.0", "unit": "mm", "name": "圆形安装法兰",
        "features": [
            dict(id="BASE", op="extrude", plane="front", depth=thick,
                 profile=dict(type="circle", cx=0, cy=0, r=outer / 2)),
            dict(id="BORE", op="hole", type="simple", on="BASE.top",
                 positions=[[0, 0]], diameter=bore, through=True),
            dict(id="BOLT", op="hole", type="simple", on="BASE.top",
                 positions=[list(positions[0])], diameter=bolt, through=True),
            dict(id="BOLT_PATTERN", op="pattern", type="circular", source=["BOLT"],
                 center=[0, 0], count=4, angle=360),
        ],
    }
    dimensions = (("x", outer, "外径 X"), ("y", outer, "外径 Y"), ("z", thick, "板厚"))
    holes = [("中心孔", 0, 0, bore)]
    holes.extend((f"安装孔 {i}", x, y, bolt) for i, (x, y) in enumerate(positions, 1))
    return _validated_plan(recipe, dimensions, holes, FLANGE, "v0.1", source, source_sha)


def plate_plan(params, source, source_sha):
    length, width, thick, pitch_x, pitch_y, bolt = _dimensions(params, PLATE_FIELDS)
    if pitch_x + bolt >= length or pitch_y + bolt >= width:
        raise ValueError("安装孔与板边相交，请检查长宽、孔距和孔径")
    if bolt >= min(pitch_x, pitch_y):
        raise ValueError("相邻安装孔相交，请检查孔距和孔径")

    positions = [[x * pitch_x / 2, y * pitch_y / 2] for x, y in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
    recipe = dict(version="2.0", unit="mm", name="矩形安装板", features=[
        dict(id="BASE", op="extrude", plane="front", depth=thick,
             profile=dict(type="rect", x=-length / 2, y=-width / 2, w=length, h=width)),
        dict(id="MOUNT_HOLES", op="hole", type="simple", on="BASE.top",
             positions=positions, diameter=bolt, through=True),
    ])
    dimensions = (("x", length, "板长"), ("y", width, "板宽"), ("z", thick, "板厚"))
    holes = [(f"安装孔 {i}", x, y, bolt) for i, (x, y) in enumerate(positions, 1)]
    return _validated_plan(recipe, dimensions, holes, PLATE, "v0.2", source, source_sha)


def shaft_fit_plan(params, source, source_sha):
    outer, bore, length, shaft, shaft_length = _dimensions(params, SHAFT_FIT_FIELDS)
    if not outer > bore > shaft:
        raise ValueError("轴套外径须大于孔径，孔径须大于轴径，才能形成径向间隙")
    if shaft_length < length:
        raise ValueError("端面齐平时，轴长须至少等于轴套长度")
    components = {}
    for name, diameter, height, holes in (
        ("housing", outer, length, [("轴套中心孔", 0, 0, bore)]),
        ("shaft", shaft, shaft_length, []),
    ):
        features = [dict(id="BASE", op="extrude", plane="front", depth=height,
                         profile=dict(type="circle", cx=0, cy=0, r=diameter / 2))]
        if holes:
            features.append(dict(id="BORE", op="hole", type="simple", on="BASE.top",
                                 positions=[[0, 0]], diameter=bore, through=True))
        recipe = dict(version="2.0", unit="mm", name=name, features=features)
        dimensions = (("x", diameter, "外径 X"), ("y", diameter, "外径 Y"), ("z", height, "轴向长度"))
        instruction, requirements = _validated_plan(recipe, dimensions, holes, "fit_" + name, "v1", source, source_sha)
        components[name] = dict(instruction=instruction, requirements=requirements)
    return dict(instruction=dict(family=SHAFT_FIT, parameters=params, mates=["concentric", "coincident"]),
                requirements=dict(sources=[dict(path=source, sha256=source_sha)]), components=components)


def _validated_instruction(recipe):
    instruction = schema.validate_instruction(recipe)
    compliance = validate_compliance(instruction)
    if not compliance.ok:
        raise ValueError(compliance.format_text())
    compiled = compiler.compile_plan(instruction)
    if compiler.plan_errors(compiled):
        raise ValueError("零件特征计划校验失败")
    return instruction


def _validated_plan(recipe, dimensions, holes, family, revision, source, source_sha):
    tolerance = 0.01
    checks = []

    def add(key, label, metric, **details):
        checks.append(dict(id=key, label=label, metric=metric, critical=True,
                           source_view="用户确认尺寸", tolerance_mm=tolerance, **details))

    for axis, value, label in dimensions:
        add(f"SIZE_{axis}", label, "envelope", axis=axis, value_mm=value)
    for index, (label, x, y, diameter) in enumerate(holes):
        add(f"HOLE_{index}", label, "cylinder",
            axis=[0, 0, 1], center_mm=[x, y, 0], radius_mm=diameter / 2)
    if holes:
        add("THROUGH", f"{len(holes)} 处孔轴贯穿", "ray_group", probes=[
            dict(origin_mm=[x, y, -1], direction=[0, 0, 1], expected_material_mm=[])
            for _, x, y, _ in holes
        ])
    add("SOLID", "单实体", "body_count", count=1)
    spec = dict(version=1, id=f"language_{family}", part=recipe["name"], revision=revision,
                sources=[dict(path=source, sha256=source_sha)], checks=checks)
    return _validated_instruction(recipe), drawing_requirements.validate_spec(spec, spec["id"])


def drawing_part_plan(family, params, source, source_sha):
    if family == flywheel_task.FAMILY:
        _dimensions(params, flywheel_task.FIELDS)
        recipe, spec = flywheel_task.plan(params, source, source_sha)
        return _validated_instruction(recipe), drawing_requirements.validate_spec(spec, spec["id"])
    return {PLATE: plate_plan, FLANGE: flange_plan}[family](params, source, source_sha)


def _read_confirmed_plan(path, expected_sha):
    content = path.read_bytes()
    if sha256(content).hexdigest() != expected_sha:
        raise workflow.IntegrityError("已确认方案文件校验失败")
    plan = json.loads(content)
    if drawing_requirements.source_errors(plan["requirements"]):
        raise workflow.IntegrityError("已确认的输入文件校验失败")
    return plan


def _unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("需求 JSON 含重复字段")
    return result


class TaskStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.instance = uuid4().hex

    def directory(self, task_id):
        if not re.fullmatch(r"[a-f0-9]{32}", task_id):
            raise FileNotFoundError("任务不存在")
        return self.root / task_id

    def _read(self, task_id):
        return workflow.read(self.directory(task_id) / "task.json")

    def _write(self, task):
        workflow.atomic(self.directory(task["task_id"]) / "task.json", task)

    def create(self, sentence, recommend=None):
        family, parsed, issues = _parse_part(sentence)
        recommended_family = None
        if issues and recommend and family != BRACKETS:
            recommended_family = recommend(sentence)
            if recommended_family:
                family, parsed, issues = _parse_part(sentence, recommended_family)
            else:
                issues.insert(0, "AI 无法推荐适用路线，请明确建模类型及必要特征。")
        return self._create_draft(sentence, family, parsed, issues,
                                  family_source="ai_recommendation" if recommended_family else None)

    def import_requirements(self, payload):
        if not payload or len(payload) > MAX_IMPORT_BYTES:
            raise ValueError("请选择不超过 16 KB 的需求 JSON")
        try:
            requirements = json.loads(payload.decode("utf-8-sig"), object_pairs_hook=_unique_json_object)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise ValueError("无法读取 UTF-8 需求 JSON") from None
        if not isinstance(requirements, dict) or set(requirements) != {"version", "family", "unit", "parameters"}:
            raise ValueError("需求 JSON 须包含 version、family、unit 和 parameters")
        if type(requirements["version"]) is not int or requirements["version"] != 1 or requirements["unit"] != "mm":
            raise ValueError("需求 JSON 须使用版本 1 和 mm 单位")
        family = requirements["family"]
        if not isinstance(family, str) or family not in FAMILY_FIELDS or family == flywheel_task.FAMILY:
            raise ValueError("需求 JSON 的建模类型暂不支持")
        params = requirements["parameters"]
        if not isinstance(params, dict) or not set(params) <= FAMILY_FIELDS[family].keys():
            raise ValueError("需求 JSON 含该结构不支持的尺寸字段")
        present = {key: FAMILY_FIELDS[family][key] for key in params}
        _dimensions(params, present)
        return self._create_draft(FAMILY_LABELS[family], family, params, [],
                                  family_source="requirements_json", import_payload=payload)

    def create_drawing_draft(self, family, params, sources):
        return self._create_draft(FAMILY_LABELS[family], family, params, [],
                                  family_source="drawing_review", drawing_sources=sources)

    def create_reviewed_drawing(self, name, sources):
        task = self._create_draft(name, REVIEWED_DRAWING, {}, [],
                                  family_source="drawing_review", drawing_sources=sources)
        return self.confirm(task["task_id"], {})

    def _create_draft(self, sentence, family, parsed, issues, *, family_source=None, import_payload=None,
                      drawing_sources=None):
        task = dict(task_id=uuid4().hex, text=sentence, family=family, parsed=parsed, issues=issues,
                    plan_version=0, status="draft", created_at=workflow.now())
        if family_source:
            task["family_source"] = family_source
        if drawing_sources:
            task["drawing_sources"] = drawing_sources
        directory = self.directory(task["task_id"])
        directory.mkdir(parents=True, exist_ok=False)
        if import_payload is not None:
            path = directory / "imported_requirements.json"
            path.write_bytes(import_payload)
            task["import_source"] = dict(path=drawing_requirements.source_reference(path),
                                         sha256=workflow.sha(path))
        self._write(task)
        return task

    def get(self, task_id):
        task = self._read(task_id)
        if task["status"] in ACTIVE and task["instance"] != self.instance:
            result_path = self.directory(task_id) / f"v{task['plan_version']}" / "result.json"
            if result_path.is_file():
                result = workflow.read(result_path)
                if result["run_id"] == task["run_id"] and result["plan_sha256"] == task["plan_sha256"]:
                    return result
            task.update(status="interrupted", error="原服务已退出，运行需要复核")
        return task

    def versions(self, task_id):
        task = self.get(task_id)
        current = task["plan_version"]
        if not current:
            return []
        records = [task]
        for path in self.directory(task_id).glob("v*/result.json"):
            version = path.parent.name[1:]
            if not version.isdecimal() or not 0 < int(version) < current:
                continue
            prior = workflow.read(path)
            if prior.get("task_id") != task_id or prior.get("plan_version") != int(version):
                raise TaskConflict("历史运行记录与当前任务不一致")
            records.append(prior)
        versions = []
        for record in sorted(records, key=lambda row: row["plan_version"], reverse=True):
            checks = (record.get("validation") or {}).get("checks", [])
            versions.append(dict(version=record["plan_version"], status=record["status"],
                                 parameters=record["parameters"],
                                 passed_checks=sum(check["status"] == "passed" for check in checks),
                                 total_checks=len(checks)))
        return versions

    def answer(self, task_id, field, value):
        directory = self.directory(task_id)
        if not (directory / "task.json").is_file():
            raise FileNotFoundError("任务不存在")
        with workflow.lock(directory / "task.lock"):
            task = self.get(task_id)
            question = next_question(task)
            if question is None or question["field"] != field:
                raise TaskConflict("当前追问已变化，请刷新后继续")
            if type(value) not in (int, float) or not 0.01 <= value <= 10000:
                raise ValueError(f"请输入 0.01 至 10000 mm 的{question['label']}")
            task["parsed"][field] = value
            self._write(task)
            return task

    def confirm(self, task_id, params):
        directory = self.directory(task_id)
        if not (directory / "task.json").is_file():
            raise FileNotFoundError("任务不存在")
        with workflow.lock(directory / "task.lock"):
            task = self.get(task_id)
            if task["status"] in ACTIVE:
                raise TaskConflict("当前版本仍在运行")
            if task.get("parameters") == params:
                if task["status"] in FAILED:
                    raise TaskConflict("请先查看诊断，再选择准备同参数新版本或修改尺寸")
                return task
            return self._confirm(directory, task, params)

    def confirmed_occ_plan(self, task_id, version):
        """Read a pinned instruction without claiming a native job or changing its status."""
        directory = self.directory(task_id)
        if not (directory / "task.json").is_file():
            raise FileNotFoundError("任务不存在")
        with workflow.lock(directory / "task.lock"):
            task = self.get(task_id)
            if task.get("family") not in (PLATE, FLANGE):
                raise ValueError("此入口支持矩形安装板和圆形安装法兰。")
            if task["status"] != "confirmed" or not version or version != task["plan_version"]:
                raise TaskConflict("请先核对并确认当前方案版本。")
            folder = directory / f"v{version}"
            plan = _read_confirmed_plan(folder / "plan.json", task["plan_sha256"])
            source = folder / "confirmed_input.json"
            if plan["requirements"]["sources"][0]["path"] != drawing_requirements.source_reference(source):
                raise workflow.IntegrityError("方案来源与任务不一致")
            confirmed = workflow.read(source)
            if any(confirmed.get(k) != task[k] for k in ("task_id", "family", "plan_version", "parameters")):
                raise workflow.IntegrityError("确认的尺寸或版本与任务不一致")
            binding = {k: task[k] for k in ("task_id", "family", "plan_version", "plan_sha256")}
            return plan["instruction"], binding

    def recover(self, task_id, version):
        directory = self.directory(task_id)
        if not (directory / "task.json").is_file():
            raise FileNotFoundError("任务不存在")
        with workflow.lock(directory / "task.lock"):
            task = self.get(task_id)
            if version != task["plan_version"]:
                raise TaskConflict("方案版本已变化，请刷新")
            diagnosis = diagnose(task)
            if not diagnosis or not diagnosis["can_retry"]:
                raise TaskConflict(diagnosis["action"] if diagnosis else "当前版本无需恢复")
            folder = directory / f"v{version}"
            source = folder / "confirmed_input.json"
            try:
                plan = _read_confirmed_plan(folder / "plan.json", task["plan_sha256"])
                confirmed = workflow.read(source)
                if (plan["requirements"]["sources"][0]["path"] != drawing_requirements.source_reference(source)
                        or confirmed.get("parameters") != task["parameters"]):
                    raise workflow.IntegrityError("原确认参数与任务不一致")
            except (OSError, ValueError, workflow.IntegrityError) as exc:
                raise TaskConflict("旧版本的确认资料校验失败。请核对描述和尺寸后建立任务") from exc
            return self._confirm(directory, task, confirmed["parameters"])

    def _confirm(self, directory, task, params):
        if task["issues"]:
            raise ValueError("请先改写原句：" + "；".join(task["issues"]))
        family = task.get("family", FLANGE)
        fields = FAMILY_FIELDS[family]
        if set(params) != fields.keys():
            if family == BRACKETS:
                raise ValueError("请确认支架间隙")
            if family == flywheel_task.FAMILY:
                raise ValueError("请确认全部十一项飞轮尺寸")
            raise ValueError("请确认全部六项尺寸" if family == PLATE else "请确认全部五项尺寸")
        version = task["plan_version"] + 1
        folder = directory / f"v{version}"
        source = folder / "confirmed_input.json"
        confirmed = dict(text=task["text"], parameters=params, unit="mm", family=family,
                         task_id=task["task_id"], plan_version=version, confirmed_at=workflow.now())
        if "family_source" in task:
            confirmed["family_source"] = task["family_source"]
        imported = task.get("import_source")
        drawing_sources = task.get("drawing_sources", [])
        if drawing_sources:
            if drawing_requirements.source_errors({"sources": drawing_sources}):
                raise TaskConflict("已确认的图纸或参考资料已改变，请重新上传核对")
            confirmed["drawing_sources"] = drawing_sources
        if imported:
            if drawing_requirements.source_errors({"sources": [imported]}):
                raise TaskConflict("导入的原始需求文件已改变，请重新导入")
            confirmed["import_source"] = imported
        source_rel = drawing_requirements.source_reference(source)
        source_sha = workflow.digest(confirmed)
        if family == SHAFT_FIT:
            plan = shaft_fit_plan(params, source_rel, source_sha)
            feature_ids = ["COMPONENTS", "MATES"]
        elif family == BRACKETS:
            from . import bracket_assembly_task
            plan = bracket_assembly_task.plan(params, dict(path=source_rel, sha256=source_sha))
            feature_ids = ["BRACKET_UPDATE", "BRACKET_DRAWING"]
        elif family == REVIEWED_DRAWING:
            record = next(row for row in drawing_sources if row["path"].endswith("/manual-review.json"))
            review = workflow.read(drawing_requirements.source_path(record["path"]))
            instruction = review["instruction"]
            spec = dict(version=1, id="reviewed_drawing", part=instruction["name"], revision="reviewed",
                        checks=review["checks"], sources=[dict(path=source_rel, sha256=source_sha)])
            plan = dict(instruction=instruction, requirements=spec)
            feature_ids = [feature["id"] for feature in instruction["features"]]
            if review["analysis"]["geometry_limitation"]:
                plan["geometry_limitation"] = review["analysis"]["geometry_limitation"]
        else:
            instruction, spec = drawing_part_plan(family, params, source_rel, source_sha)
            plan = dict(instruction=instruction, requirements=spec)
            feature_ids = [feature["id"] for feature in instruction["features"]]
        if task["status"] in FAILED:
            prior = directory / f"v{task['plan_version']}" / "result.json"
            if not prior.exists():
                workflow.atomic(prior, task)
        workflow.atomic(source, confirmed)
        source_sha = workflow.sha(source)
        for entry in [plan, *plan.get("components", {}).values()]:
            entry["requirements"]["sources"][0]["sha256"] = source_sha
        if imported:
            plan["requirements"]["sources"].append(imported)
        plan["requirements"]["sources"].extend(drawing_sources)
        if family == flywheel_task.FAMILY:
            plan["geometry_limitation"] = flywheel_task.LIMITATION
        workflow.atomic(folder / "plan.json", plan)
        next_task = dict(task_id=task["task_id"], text=task["text"], family=family, parsed=task["parsed"], issues=[],
                         created_at=task["created_at"], plan_version=version,
                         plan_sha256=workflow.sha(folder / "plan.json"), parameters=params,
                         feature_ids=feature_ids, status="confirmed")
        if "family_source" in confirmed:
            next_task["family_source"] = confirmed["family_source"]
        if imported:
            next_task["import_source"] = imported
        if drawing_sources:
            next_task["drawing_sources"] = drawing_sources
        if family == flywheel_task.FAMILY:
            next_task["geometry_limitation"] = flywheel_task.LIMITATION
        elif family == REVIEWED_DRAWING and plan.get("geometry_limitation"):
            next_task["geometry_limitation"] = plan["geometry_limitation"]
        previous = task["plan_version"] if task["status"] in FAILED else task.get("previous_diagnostic_version")
        if previous:
            next_task["previous_diagnostic_version"] = previous
        self._write(next_task)
        return next_task

    def diagnostic_record(self, task_id, version):
        task = self.get(task_id)
        if version != task["plan_version"]:
            task = workflow.read(self.directory(task_id) / f"v{version}" / "result.json")
        if task["status"] not in FAILED:
            raise FileNotFoundError("此版本没有失败或中断记录")
        return task

    def claim(self, task_id, version):
        directory = self.directory(task_id)
        if not (directory / "task.json").is_file():
            raise FileNotFoundError("任务不存在")
        with workflow.lock(directory / "task.lock"):
            task = self.get(task_id)
            if not version or version != task["plan_version"]:
                raise TaskConflict("方案版本已变化，请刷新")
            if task["status"] in ACTIVE or task["status"] in VERIFIED_OUTPUT:
                return task, False
            if task["status"] != "confirmed":
                raise TaskConflict("请重新确认参数或查看待复核原因")
            if task.get("previous_diagnostic_version") and native_session_guard.pending_guards():
                raise TaskConflict("共享原生会话仍有待处理记录，请先复核原生会话")
            task.update(run_id=uuid4().hex, instance=self.instance, status="queued",
                        started_at=workflow.now())
            self._write(task)
            return task, True

    def run(self, task, execute):
        directory = self.directory(task["task_id"]) / f"v{task['plan_version']}"
        plan_path = directory / "plan.json"
        run_dir = directory / task["run_id"]
        task.update(status="running", stage="verifying_plan")
        self._write(task)

        def progress(stage, **evidence):
            task.update(stage=stage, **evidence)
            self._write(task)

        try:
            plan = _read_confirmed_plan(plan_path, task["plan_sha256"])
            result = execute(dict(plan, plan_sha256=task["plan_sha256"]), run_dir, progress)
            task.update(result)
        except Exception as exc:
            task.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        task["finished_at"] = workflow.now()
        workflow.atomic(directory / "result.json", task)
        self._write(task)

    def artifact(self, task_id, version, role):
        from . import artifacts

        directory = self.directory(task_id) / f"v{version}"
        task = workflow.read(directory / "result.json")
        if task["status"] not in VERIFIED_OUTPUT:
            raise FileNotFoundError("此方案尚未验收")
        run_dir = directory / task["run_id"]
        if task.get("family") == SHAFT_FIT:
            from . import assembly_task
            return assembly_task.artifact(run_dir, task, role)
        if task.get("family") == BRACKETS:
            from . import bracket_assembly_task
            return bracket_assembly_task.artifact(run_dir, task, role)
        manifest_path = workflow.inside(run_dir, run_dir / task["manifest"])
        if workflow.sha(manifest_path) != task["manifest_sha256"]:
            raise FileNotFoundError("交付清单校验失败")
        verification = artifacts.verify_manifest(manifest_path)
        if not verification["ok"]:
            raise FileNotFoundError("交付文件校验失败")
        if role == "evidence":
            path = run_dir / "acceptance.json"
            if workflow.sha(path) != task["evidence_sha256"]:
                raise FileNotFoundError("验收报告校验失败")
            return path
        manifest = workflow.read(manifest_path)
        entry = next((item for item in manifest["files"] if item["role"] == role), None)
        if not entry or role not in {"sldprt", "report", "instruction"}:
            raise FileNotFoundError("没有此交付文件")
        return workflow.inside(run_dir, manifest_path.parent / entry["path"])

    def preview(self, task_id, version, role):
        from . import part_task_views

        directory = self.directory(task_id) / f"v{version}"
        run = workflow.read(directory / "result.json")
        native = self.artifact(task_id, version, "sldasm" if run.get("family") in ASSEMBLY_FAMILIES else "sldprt")
        return part_task_views.file_for(directory / run["run_id"], native, role)
