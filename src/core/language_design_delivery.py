# -*- coding: utf-8 -*-
"""Parameter Provenance Ledger & M5 Traceable Engineering Report Renderer.

Extracted from `workbench_language_design.py` (P2 modular architecture):
  - Classifies every design parameter's canonical origin (`user_explicit`, `drawing_explicit`,
    `derived_exact`, `handbook_default`, `ai_inferred`) and revision trail
    (`summarize_parameter_provenance`).
  - Renders the complete auditable Level 1 (M5) Markdown engineering report
    (`render_m5_report_markdown`).

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

from typing import Any


_PROVENANCE_CANONICAL_MAP = {
    "user_stated": "user_explicit",
    "user_form_confirmed": "user_explicit",
    "user_explicit": "user_explicit",
    "drawing_mark": "drawing_explicit",
    "drawing_explicit": "drawing_explicit",
    "derived_from_power_speed": "derived_exact",
    "derived_from_mass_gravity": "derived_exact",
    "derived_exact": "derived_exact",
    "user_confirmed_assumption": "handbook_default",
    "handbook_default": "handbook_default",
    "ai_inferred": "ai_inferred",
}

_DERIVED_NOTE_PREFIXES = ("由 T = 9550", "由重力 F =", "圆形外径同步约束")


def _canonical_provenance_origin(raw_origin: str, note: str = "") -> str:
    raw = str(raw_origin or "user_stated")
    canon = _PROVENANCE_CANONICAL_MAP.get(raw, "user_explicit")
    if canon == "user_explicit" and any(str(note or "").startswith(pfx) for pfx in _DERIVED_NOTE_PREFIXES):
        return "derived_exact"
    return canon


def summarize_parameter_provenance(
    confirmed: dict[str, dict[str, Any]] | None,
    missing_questions: list[dict[str, Any]] | None = None,
    ledger: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """R8.3 + R9.5 Design Parameter Provenance Ledger: classify every parameter's origin & revision trail."""
    history_by_param: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in (ledger or []):
        if not isinstance(row, dict):
            continue
        pk = (str(row.get("bucket") or ""), str(row.get("key") or ""))
        row_raw_orig = str(row.get("origin") or "user_stated")
        row_note = str(row.get("note") or "")
        history_by_param.setdefault(pk, []).append({
            "turn": row.get("turn"),
            "value": row.get("value"),
            "origin": _canonical_provenance_origin(row_raw_orig, row_note),
            "raw_origin": row_raw_orig,
            "quote": str(row.get("quote") or ""),
        })

    entries: list[dict[str, Any]] = []
    counts = {
        "user_explicit": 0,
        "drawing_explicit": 0,
        "derived_exact": 0,
        "handbook_default": 0,
        "ai_inferred": 0,
        "missing": 0,
    }
    for bucket, fields in (confirmed or {}).items():
        if not isinstance(fields, dict):
            continue
        for key, rec in fields.items():
            if not isinstance(rec, dict):
                continue
            raw_orig = str(rec.get("origin") or "user_stated")
            note_s = str(rec.get("note") or "")
            canon = _canonical_provenance_origin(raw_orig, note_s)
            counts[canon] = counts.get(canon, 0) + 1
            hist = history_by_param.get((bucket, key)) or []
            entry: dict[str, Any] = {
                "bucket": bucket,
                "key": key,
                "value": rec.get("value"),
                "origin": canon,
                "raw_origin": raw_orig,
                "quote": str(rec.get("quote") or ""),
                "note": note_s,
                "turn": rec.get("turn"),
                "revision_count": len(hist),
                "revisions": hist,
            }
            if rec.get("derived_from"):
                entry["derived_from"] = list(rec["derived_from"])
            entries.append(entry)

    for q in (missing_questions or []):
        if not isinstance(q, dict):
            continue
        counts["missing"] += 1
        entries.append({
            "bucket": str(q.get("bucket") or ""),
            "key": str(q.get("field") or q.get("key") or ""),
            "value": None,
            "origin": "missing",
            "raw_origin": "missing",
            "quote": "",
            "note": str(q.get("question") or q.get("label") or ""),
            "turn": None,
            "revision_count": 0,
            "revisions": [],
        })

    return {
        "schema_version": "r8.3.provenance.v1",
        "counts": counts,
        "total_confirmed": sum(v for k, v in counts.items() if k != "missing"),
        "missing_count": counts["missing"],
        "has_confirmed_assumptions": counts["handbook_default"] > 0,
        "has_unconfirmed_inferred": counts["ai_inferred"] > 0,
        "all_sources_traceable": bool(counts["ai_inferred"] == 0 and counts["missing"] == 0),
        "entries": entries,
    }



def render_m5_report_markdown(session: dict[str, Any]) -> str:
    """Render the complete Level 1 (M5) traceable engineering design report."""
    sc = session.get("scheme_selection") or {}
    lines = [
        f"# 等级 1 语言驱动工程设计验收报告（M5） · {session.get('session_id')}",
        "",
        f"- **任务状态**：`{session.get('status')}`",
        f"- **原始需求原句**：> {session.get('original_prompt', '')}",
        f"- **选定设计方案**：{sc.get('case_title', '未定')}（`{sc.get('case_id', '-')}` / 置信度 {sc.get('confidence', 0)}）",
        f"- **方案选择依据**：{sc.get('rationale', '-')}",
        f"- **力学状态声明**：`mechanical_status = {session.get('mechanical_status', 'not_run')}` · `engineering_accepted = {session.get('engineering_accepted', False)}`（解析初算与几何验收不替代外部独立 FEA）",
    ]
    bp = session.get("open_domain_blueprint")
    if isinstance(bp, dict):
        lines.extend([
            f"- **开放域合成引擎**：`{bp.get('synthesis_source')}`（模型：`{bp.get('ai_model_used') or '本地零额度参数化合成'}`，类型：`{bp.get('kind') or 'part'}`，传力模型：`{bp.get('load_path_model')}`）",
            f"- **开放域设计理念**：{bp.get('design_rationale', '-')}",
        ])
        if bp.get("part_names"):
            lines.append(f"- **多件总成子件清单**：{' / '.join(str(x) for x in bp['part_names'])}")
        if bp.get("motion_summary"):
            lines.append(f"- **运动学与无干涉扫掠**：{bp['motion_summary']}")
        if bp.get("ai_fallback_reason"):
            lines.append(f"- **AI 回退说明**：{bp['ai_fallback_reason']}")
    if isinstance(session.get("promoted_case"), dict):
        pc = session["promoted_case"]
        lines.append(f"- **已沉淀至等级 2 案例库**：`{pc.get('case_id')}`（{pc.get('title')}，可参变变量 {pc.get('parametric_var_count')} 项）")
    lines.extend([
        "",
        "## 1. 可追溯需求台账（原句提取 + 多轮澄清记录）",
        "",
        "| 轮次 | 类别 | 参数键 | 确认值 | 来源摘录 | 换算/说明 | 来源类型 |",
        "|---|---|---|---|---|---|---|",
    ])
    for row in session.get("requirement_ledger") or []:
        lines.append(
            f"| R{row.get('turn')} | `{row.get('bucket')}` | `{row.get('key')}` | `{row.get('value')}` | "
            f"{row.get('quote', '')} | {row.get('note', '')} | `{row.get('origin')}` |"
        )

    lines.extend([
        "",
        "## 2. 受控设计空间迭代优化历史",
        "",
    ])
    hist = session.get("optimization_history") or []
    if not hist:
        lines.append("尚未执行优化（或尚处于需求澄清阶段）。")
    else:
        lines.extend([
            "| 轮次 | 方案编号 | 优化策略 | 评估/可行/拒绝 | 本轮最优 | 质量 (kg) | 较首轮变化 | 安全系数 | 主要瓶颈 |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for h in hist:
            d_pct = f"{h['delta_mass_vs_r1_pct']:+.2f}%" if h.get("delta_mass_vs_r1_pct") is not None else "-"
            lines.append(
                f"| R{h['round']} | `{h['plan_id']}` | {h['strategy']} | {h['evaluated']}/{h['feasible']}/{h['rejected']} | "
                f"`{h.get('best_candidate_id') or '-'}` `{h.get('best_overrides') or ''}` | {h.get('best_mass_kg') or '-'} | "
                f"{d_pct} | {h.get('best_sf') or '-'} | `{', '.join(h.get('dominant_bottlenecks') or [])}` |"
            )

    if session.get("infeasibility_report"):
        inf = session["infeasibility_report"]
        lines.extend([
            "",
            "## 3. 物理约束冲突与无解诊断报告",
            "",
            f"> {inf.get('message', '')}",
            "",
            "**建议放宽方向**：",
        ])
        for sug in inf.get("relaxation_suggestions") or []:
            lines.append(f"- {sug}")
    elif session.get("final_summary"):
        fs = session["final_summary"]
        lines.extend([
            "",
            "## 3. 最终推荐方案与真机实测验证",
            "",
            f"- **关联等级 2 方案**：`{fs.get('design_id')}` · 推荐候选 `{fs.get('recommended_candidate_id')}`（`{fs.get('overrides')}`）",
            f"- **解析估算**：质量 `{fs.get('estimated_mass_kg')} kg`，最大等效应力 `{fs.get('max_stress_mpa')} MPa`，安全系数 `{fs.get('safety_factor')}`，包络 `{fs.get('envelope_mm')} mm`",
        ])
        if isinstance(fs.get("key_check"), dict) and fs["key_check"].get("applicable"):
            kc = fs["key_check"]
            lines.append(
                f"- **GB/T 1095 平键校核**：`{kc.get('key_spec')}`，挤压 `{kc.get('bearing_stress_mpa')} MPa`，剪切 `{kc.get('shear_stress_mpa')} MPa`，安全系数 `{kc.get('safety_factor')}`（`passed={kc.get('passed')}`）"
            )
        if isinstance(fs.get("weld_check"), dict):
            wc = fs["weld_check"]
            lines.append(
                f"- **GB 50017 角焊缝校核**：焊脚 `{wc.get('leg_mm')} mm` / 有效喉厚 `{wc.get('throat_mm')} mm`，总长 `{wc.get('total_length_mm')} mm`，合成喉面应力 `{wc.get('combined_throat_stress_mpa')} MPa`，安全系数 `{wc.get('safety_factor')}`（`passed={wc.get('passed')}`）"
            )
        if isinstance(fs.get("fit_check"), dict) and fs["fit_check"].get("computable"):
            fc = fs["fit_check"]
            lines.append(
                f"- **GB/T 1800 配合校核**：`{fc.get('fit_code')}`（{fc.get('fit_kind_zh') or fc.get('fit_kind')}），间隙区间 `[{fc.get('min_clearance_um')}, {fc.get('max_clearance_um')}] μm`"
            )
        nb = session.get("native_verification")
        if isinstance(nb, dict):
            lines.extend([
                f"- **SolidWorks 真机实测**：`ok={nb.get('ok')}`，实测质量 `{nb.get('measured_mass_kg')} kg`（体积误差 `{nb.get('volume_error_pct')}%`），尺寸 `{nb.get('dims_mm')} mm`，耗时 `{nb.get('elapsed_s')} s`",
                f"- **原生文件 SHA-256**：`{nb.get('native_sha256')}`",
            ])
            if nb.get("kind") == "assembly":
                lines.append(
                    f"- **装配与运动核验**：`{nb.get('part_count')} 件` / `{nb.get('mate_count')} 配合` / `{nb.get('motion_pose_count')} 姿态` / 最大位置误差 `{nb.get('motion_max_pos_err_mm')} mm` / 干涉 `{nb.get('interference_count')}` / 便携重开 `{nb.get('reopen_verified')}`"
                )
        fv = session.get("fea_verification")
        if isinstance(fv, dict):
            lines.extend([
                "",
                "## 4. 独立第三方 3D 有限元（C3D10）力学验收闭环",
                "",
                f"- **求解后端**：`{fv.get('backend')}`（`{fv.get('element_type') or 'C3D10'}`，`sw_solver_calls={fv.get('sw_solver_calls', 0)}`）",
                f"- **边界与载荷条件**：{fv.get('bc_summary') or '-'}（`joint_model = {fv.get('joint_model') or '-'}`）",
                f"- **3D 实算指标**：工程 Von Mises 应力 `{fv.get('fea_max_stress_mpa')} MPa`（局部尖角峰值 `{fv.get('fea_raw_peak_stress_mpa')} MPa`），最大位移 `{fv.get('fea_max_displacement_mm')} mm`，安全系数 **`{fv.get('fea_safety_factor')}`**（门槛 `≥ {fv.get('min_required_sf')}`）",
                f"- **网格收敛门禁（≤2.0%）**：`mesh_converged = {fv.get('mesh_converged')}`（位移变化 `{fv.get('disp_change_pct')}%` / 应力变化 `{fv.get('stress_change_pct')}%`，力平衡残差 `{fv.get('equilibrium_rel_err')}`）",
                f"- **最终力学签审结论**：`mechanical_status = {fv.get('mechanical_status')}` · `engineering_accepted = {fv.get('engineering_accepted')}`",
            ])
            ma = fv.get("modal_analysis") or {}
            if ma.get("modes"):
                m_str = " / ".join(f"f{m['mode']}={m['freq_hz']} Hz ({m['dominant_axis']})" for m in ma["modes"])
                exc_note = f"，激励 {ma['excitation_hz']} Hz（避振比 {ma['resonance_ratio']}x）" if ma.get("excitation_hz") else ""
                lines.append(f"- **3D 结构模态固有频率**：{m_str}{exc_note}（`modal_passed={fv.get('modal_passed', True)}`）")
            if fv.get("issues"):
                lines.append(f"- **拦截/未通过原因**：`{', '.join(fv['issues'])}`")
        rh = session.get("fea_redesign_history")
        if isinstance(rh, dict) and rh.get("iterations"):
            lines.extend([
                "",
                "## 5. 3D FEA 闭环自动改模寻优轨迹",
                "",
                f"- **闭环状态**：`{rh.get('status')}` · **最终放行候选**：`{rh.get('accepted_candidate_id') or '无'}` · **执行轮次**：{rh.get('iterations_executed')}/{rh.get('max_iterations')}",
                "",
                "| 轮次 | 候选 | 变更变量 | 实测质量(kg) | 工程应力(MPa) | 最大位移(mm) | 安全系数 | 一阶模态(Hz) | 收敛 | 状态 | 物理诊断与升规动作 |",
                "|---|---|---|---|---|---|---|---|---|---|---|",
            ])
            for it in rh["iterations"]:
                ov_s = ", ".join(f"{k}={v}" for k, v in (it.get("overrides") or {}).items())
                lines.append(
                    f"| R{it.get('iteration')} | `{it.get('candidate_id')}` | `{ov_s}` | {it.get('measured_mass_kg') or '-'} | "
                    f"{it.get('fea_max_stress_mpa')} | {it.get('fea_max_displacement_mm')} | {it.get('fea_safety_factor')} | "
                    f"{it.get('first_natural_freq_hz') or '-'} | {it.get('mesh_converged')} | `{it.get('mechanical_status')}` | {it.get('action') or '-'} |"
                )
            if rh.get("engineering_advice"):
                lines.append(f"\n> **工程建议**：{rh['engineering_advice']}")
    lines.append("")
    return "\n".join(lines)
