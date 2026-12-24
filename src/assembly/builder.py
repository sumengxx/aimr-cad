# -*- coding: utf-8 -*-
"""装配执行器（C3）：装配指令 → 插入零件 + 配合 → 保存 →（可选）爆炸 / 出图。"""

import re
import time
from pathlib import Path

from assembly import geom
from assembly.compliance import check_assembly, validate_assembly_instruction
from assembly.session import AssemblySession
from bridge.sw_session import cast
from core import api_functions as api
from core.units import mm_to_m
from core import native_session_guard

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def build_assembly(instr: dict, out_dir=None, visible: bool = False,
                   explode: bool = False, draw: bool = False, *, native_pid=None) -> dict:
    """Guarded public entry; never launch or silently select a native host."""
    norm = validate_assembly_instruction(instr)
    with native_session_guard.session(native_pid, visible=visible,
            inputs=[row['part'] for row in norm['components']], instruction=norm) as (base, receipt):
        result = _build_assembly(instr, out_dir, visible, explode, draw, base_session=base)
        result['native_session_receipt'] = str(receipt)
    return result


def _build_assembly(instr, out_dir, visible, explode, draw, *, base_session):
    """执行装配指令，返回装配报告（dict）。指令不合法抛 InstructionError。"""
    t0 = time.time()
    norm = validate_assembly_instruction(instr)
    warnings: list[str] = []

    session = AssemblySession(visible=visible, base_session=base_session)
    session.new_assembly()
    print(f"[assemble] 新建装配体（{len(norm['components'])} 个零件 / {len(norm['mates'])} 项配合）")

    comp_infos = []
    comps = []
    for c in norm["components"]:
        comp = session.add_component(c["part"], c["at"])
        if c["fixed"]:
            if not session.fix_component(comp):
                raise RuntimeError('FIXED_COMPONENT_NOT_VERIFIED: ' + c['role'])
        comps.append(comp)
        name = None
        for attr in ("Name2", "Name"):
            try:
                name = str(getattr(comp, attr))
                break
            except Exception:
                continue
        comp_infos.append({"role": c["role"], "path": c["part"],
                           "name": name, "fixed": c["fixed"]})
        print(f"[assemble] 插入 {c['role']}: {Path(c['part']).name} @ {tuple(c['at'])}")

    # 几何式选面（装配环境坐标拾取不可靠，同 diag_fillet_v3 教训）：遍历体面按盒子分类
    face_cache = [geom.body_face_boxes(comp) for comp in comps]
    for m in norm["mates"]:
        def ent_of(ref, mi):
            fb = face_cache[ref["component"]]
            if "face" in ref:
                ent = geom.find_planar_face(fb, ref["face"])
                if ent is None:
                    raise RuntimeError(f"mates[{mi}]: 组件 {ref['component']} 未找到 {ref['face']} 平面")
                return ent
            holes = geom.find_hole_faces(fb)
            hi = ref["hole"]
            if hi >= len(holes):
                raise RuntimeError(f"mates[{mi}]: 组件 {ref['component']} 孔下标越界 {hi}（共 {len(holes)}）")
            return holes[hi][3]

        session.add_mate(m["type"], ent_of(m["a"], norm["mates"].index(m)),
                         ent_of(m["b"], norm["mates"].index(m)),
                         distance_mm=m.get("distance_mm"))
        print(f"[assemble] 配合 {m['type']} ✅")

    api.rebuild(cast(session.model, "IModelDoc2"))

    # 爆炸视图（默认关闭：本机交互式 API 有假死前科）
    exploded = False
    if explode or norm.get("explode"):
        exploded = session.explode()
        if not exploded:
            warnings.append("CreateExplodedView 未成功——爆炸步骤已跳过（不影响装配体本体）")

    out_dir = Path(out_dir or PROJECT_ROOT / "output").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|]', "_", norm["name"]) or "assembly"
    path = out_dir / f"{safe}.sldasm"
    saved, saved_path = session.save(path)
    if not saved:
        warnings.append(f"装配体保存失败: {path}")

    tree = api.feature_tree(session.model)
    mates_applied = len(session.mate_features)      # 以实际成功调用为准

    drawing_result = None
    if draw and saved:
        from assembly.drawing import make_drawing
        try:
            drawing_result = make_drawing(saved_path, norm,
                                          paper=(norm["drawing"] or {}).get("paper", "A3"),
                                          out_dir=out_dir, visible=visible, base_session=base_session)
        except Exception as exc:                     # noqa: BLE001
            raise RuntimeError(f"装配图失败，原生状态需复核: {type(exc).__name__}: {exc}") from exc

    facts = {
        "component_count": len(comps) if comps else session.component_count(),
        "component_count_reported": session.component_count(),
        "mates_requested": len(norm["mates"]),
        "mates_applied": mates_applied,
        "saved": bool(saved),
        "explode_requested": bool(explode or norm.get("explode")),
        "exploded": exploded,
        "drawing": drawing_result,
    }
    comp_report = check_assembly(facts)

    report = {
        "ok": bool(saved and comp_report.ok),
        "name": norm["name"],
        "saved": saved_path if saved else None,
        "components": comp_infos,
        "component_count": facts["component_count"],
        "mates": {"requested": len(norm["mates"]), "applied": mates_applied},
        "features": tree,
        "exploded": exploded,
        "drawing": drawing_result,
        "compliance": comp_report.to_dict(),
        "warnings": warnings,
        "elapsed_s": round(time.time() - t0, 1),
    }
    session.close()
    return report
