# -*- coding: utf-8 -*-
"""Level 1 (M5) Language-Driven Engineering Design Engine (v4.6 P2 Modular Facade).

Modular architecture (100% backward-compatible public facade):
  - `language_design_facts.py`: Deterministic CN/EN NLP extractor, scheme router, and
    clarification question planner.
  - `language_design_search.py`: Bottleneck-driven variant expansion, local fine-grid
    refinement, and physical infeasibility diagnosis.
  - `language_design_delivery.py`: Parameter provenance ledger and M5 Markdown report renderer.
  - `workbench_language_design.py`: Session persistence, multi-round optimization/FEA/build
    orchestration, case-library promotion, M5 Delivery ZIP packaging, and facade re-exports.

Zero SolidWorks COM calls unless explicitly invoked in controlled build mode.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

try:
    from core import engineering_materials as matlib
    from core import nl_constraint_parser
    from core import standard_parts
    from core import workbench_case_design as case_design
    from core import workbench_case_library as case_lib
    from core import workbench_open_domain as open_domain
    from core.language_design_delivery import (
        _DERIVED_NOTE_PREFIXES,
        _PROVENANCE_CANONICAL_MAP,
        _canonical_provenance_origin,
        render_m5_report_markdown,
        summarize_parameter_provenance,
    )
    from core.language_design_facts import (
        GRAVITY_M_S2,
        LEVEL1_EXAMPLES,
        OPEN_DOMAIN_CASE_ID,
        _CASE_CRITICAL_QUESTIONS,
        _INTERFACE_QUESTIONS,
        _OPEN_NOUN_HINTS,
        _ROUTE_KEYWORDS,
        _TORQUE,
        _WIDTH,
        _bearing_options,
        _bind_short_answer,
        _build_flat_req_from_confirmed,
        _classify_route,
        _compute_missing_questions,
        _extract_material,
        _extract_ranking_mode,
        _extract_unknown_material,
        _followup_questions,
        _form_fact,
        _match_first_number,
        _merge_confirmed,
        _motor_torque,
        _open_dimensions,
        _quantity,
        _quantity_for_field,
        _update_drive_torque,
        extract_engineering_facts,
    )
    from core.language_design_search import (
        _BEARING_UPGRADE_CHAIN,
        _build_infeasibility_report,
        _expand_variants_for_bottleneck,
        _local_fine_grid_around_winner,
    )
except ImportError:
    from src.core import engineering_materials as matlib
    from src.core import nl_constraint_parser
    from src.core import standard_parts
    from src.core import workbench_case_design as case_design
    from src.core import workbench_case_library as case_lib
    from src.core import workbench_open_domain as open_domain
    from src.core.language_design_delivery import (
        _DERIVED_NOTE_PREFIXES,
        _PROVENANCE_CANONICAL_MAP,
        _canonical_provenance_origin,
        render_m5_report_markdown,
        summarize_parameter_provenance,
    )
    from src.core.language_design_facts import (
        GRAVITY_M_S2,
        LEVEL1_EXAMPLES,
        OPEN_DOMAIN_CASE_ID,
        _CASE_CRITICAL_QUESTIONS,
        _INTERFACE_QUESTIONS,
        _OPEN_NOUN_HINTS,
        _ROUTE_KEYWORDS,
        _TORQUE,
        _WIDTH,
        _bearing_options,
        _bind_short_answer,
        _build_flat_req_from_confirmed,
        _classify_route,
        _compute_missing_questions,
        _extract_material,
        _extract_ranking_mode,
        _extract_unknown_material,
        _followup_questions,
        _form_fact,
        _match_first_number,
        _merge_confirmed,
        _motor_torque,
        _open_dimensions,
        _quantity,
        _quantity_for_field,
        _update_drive_torque,
        extract_engineering_facts,
    )
    from src.core.language_design_search import (
        _BEARING_UPGRADE_CHAIN,
        _build_infeasibility_report,
        _expand_variants_for_bottleneck,
        _local_fine_grid_around_winner,
    )

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SESSIONS_DIR = PROJECT_ROOT / "output" / "workbench_language_designs"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_json(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _sessions_root(sessions_dir: Path | None = None) -> Path:
    return (Path(sessions_dir) if sessions_dir is not None else Path(DEFAULT_SESSIONS_DIR)).resolve()


def _safe_session_dir(session_id: str, sessions_dir: Path | None = None) -> Path:
    sid = str(session_id or "").strip()
    if not _SAFE_ID_RE.fullmatch(sid):
        raise ValueError("语言设计任务 ID 格式无效。")
    root = _sessions_root(sessions_dir)
    d = (root / sid).resolve()
    if d.parent != root:
        raise ValueError("语言设计任务路径越界。")
    return d



# ---------------------------------------------------------------------------
# 3. Level 1 Session Lifecycle (Create -> Clarify -> Optimize -> Build -> Deliver)
# ---------------------------------------------------------------------------

def create_language_session(
    prompt: str,
    *,
    case_id_hint: str | None = None,
    route_mode: str = "auto",
    synthesis_mode: str = "auto",
    sessions_dir: Path | None = None,
    custom_dir: Path | None = None,
) -> dict[str, Any]:
    """Start a Level 1 language-driven design session: parse prompt, classify scheme, check missing inputs."""
    text = str(prompt or "").strip()
    if not text or len(text) > 2000:
        raise ValueError("请输入 1–2000 字的功能与工况描述。")

    rmode = str(route_mode or "auto").strip().lower()
    if rmode not in ("auto", "case_library", "open_domain"):
        rmode = "auto"
    smode = str(synthesis_mode or "auto").strip().lower()
    if smode not in ("auto", "local", "ai"):
        smode = "auto"

    custom_cases = case_lib.load_custom_cases(custom_dir)
    scheme = _classify_route(text, custom_cases=custom_cases, route_mode=rmode)
    if case_id_hint:
        if case_id_hint == OPEN_DOMAIN_CASE_ID:
            scheme = _classify_route(text, custom_cases=custom_cases, route_mode="open_domain")
        else:
            all_exec = case_lib.list_all_executable_cases(custom_dir=custom_dir)
            if case_id_hint in all_exec:
                meta = all_exec[case_id_hint]
                scheme = {
                    **scheme,
                    "matched": True,
                    "route_mode": "case_library",
                    "case_id": case_id_hint,
                    "case_title": meta["title"],
                    "function": meta["function"],
                    "route_kind": meta["kind"],
                    "confidence": 1.0,
                    "rationale": f"用户显式指定工程案例族「{meta['title']}」。",
                }

    facts = extract_engineering_facts(text, case_id=scheme.get("case_id"))
    confirmed: dict[str, dict[str, Any]] = {}
    ledger = _merge_confirmed(confirmed, facts, turn_index=1)
    options = _bearing_options(text)
    missing = _followup_questions(scheme, confirmed, options)

    session_id = f"L1_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    session: dict[str, Any] = {
        "schema_version": 2,
        "session_id": session_id,
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "original_prompt": text,
        "route_mode": scheme.get("route_mode", rmode),
        "synthesis_mode": smode,
        "status": "needs_clarification" if missing else "ready_to_optimize",
        "scheme_selection": scheme,
        "open_domain_blueprint": None,
        "promoted_case": None,
        "confirmed_requirements": confirmed,
        "requirement_ledger": ledger,
        "missing_questions": missing,
        "parameter_provenance": summarize_parameter_provenance(confirmed, missing, ledger),
        "constraint_coverage": nl_constraint_parser.audit_constraint_coverage(
            nl_constraint_parser.parse_engineering_constraints(text),
            language_facts=confirmed,
        ),
        "bearing_options": options if len(options) > 1 else [],
        "clarification_history": [
            {"turn": 1, "role": "user", "text": text, "extracted_count": len(ledger), "at": _utc_now()}
        ],
        "assumptions_confirmed": [],
        "optimization_history": [],
        "final_design_id": None,
        "final_summary": None,
        "infeasibility_report": None,
        "mechanical_status": "not_run",
        "engineering_accepted": False,
    }
    _atomic_write_json(_safe_session_dir(session_id, sessions_dir) / "session.json", session)
    return session



def load_language_session(session_id: str, *, sessions_dir: Path | None = None) -> dict[str, Any]:
    fp = _safe_session_dir(session_id, sessions_dir) / "session.json"
    if not fp.is_file():
        raise FileNotFoundError(f"未找到语言设计会话：{session_id}")
    return json.loads(fp.read_text(encoding="utf-8-sig"))


def _compute_session_constraint_coverage(session: dict[str, Any]) -> dict[str, Any]:
    """R10.4 Audit all user-stated NL constraints across turns against confirmed engineering facts."""
    user_texts = [str(session.get("initial_prompt") or "")]
    for turn in (session.get("clarification_history") or []):
        if isinstance(turn, dict) and turn.get("role") == "user":
            t = str(turn.get("text") or "").strip()
            if t and t not in user_texts:
                user_texts.append(t)
    combined = "\n".join(t for t in user_texts if t)
    parsed = nl_constraint_parser.parse_engineering_constraints(combined)
    return nl_constraint_parser.audit_constraint_coverage(
        parsed,
        language_facts=session.get("confirmed_requirements") or {},
    )


def save_language_session(session: dict[str, Any], *, sessions_dir: Path | None = None) -> dict[str, Any]:
    session["updated_at"] = _utc_now()
    session["parameter_provenance"] = summarize_parameter_provenance(
        session.get("confirmed_requirements"),
        session.get("missing_questions"),
        session.get("requirement_ledger"),
    )
    session["constraint_coverage"] = _compute_session_constraint_coverage(session)
    sdir = _safe_session_dir(session["session_id"], sessions_dir)
    _atomic_write_json(sdir / "session.json", session)
    (sdir / "m5_design_report.md").write_text(render_m5_report_markdown(session), encoding="utf-8")
    return session


def list_language_sessions(*, sessions_dir: Path | None = None, limit: int = 30) -> list[dict[str, Any]]:
    root = _sessions_root(sessions_dir)
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for child in root.iterdir():
        fp = child / "session.json"
        if not child.is_dir() or not fp.is_file():
            continue
        try:
            d = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        rows.append({
            "session_id": d.get("session_id") or child.name,
            "created_at": d.get("created_at") or "",
            "updated_at": d.get("updated_at") or "",
            "original_prompt": str(d.get("original_prompt") or "")[:90],
            "status": d.get("status") or "unknown",
            "case_title": (d.get("scheme_selection") or {}).get("case_title"),
            "final_design_id": d.get("final_design_id"),
            "rounds": len(d.get("optimization_history") or []),
            "mechanical_status": d.get("mechanical_status") or "not_run",
        })
    rows.sort(key=lambda r: r.get("updated_at") or r.get("created_at") or "", reverse=True)
    return rows[:limit]


def answer_clarification(
    session_id: str,
    *,
    answer_text: str = "",
    structured_answers: dict[str, Any] | None = None,
    confirm_defaults_for_remaining: bool = False,
    sessions_dir: Path | None = None,
    custom_dir: Path | None = None,
) -> dict[str, Any]:
    """Process a user clarification turn (free text and/or structured fields) with full traceability."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    turn_idx = len(session.get("clarification_history") or []) + 1
    confirmed = session.setdefault("confirmed_requirements", {})
    ledger = session.setdefault("requirement_ledger", [])

    text = str(answer_text or "").strip()
    options = session.get("bearing_options") or []
    before = len(ledger)
    # Resolve the route before interpreting either the original prompt or this turn.
    previous_case = session["scheme_selection"].get("case_id")
    route = (structured_answers or {}).get("route.case_id")
    if route:
        chosen = str(route).strip()
        meta = case_lib.list_all_executable_cases(custom_dir=custom_dir).get(chosen)
        if meta:
            session["scheme_selection"] = {
                **session["scheme_selection"], "matched": True, "route_mode": "case_library",
                "case_id": chosen, "case_title": meta["title"], "function": meta["function"],
                "route_kind": meta["kind"], "confidence": 1.0,
                "rationale": f"用户在第 {turn_idx} 轮澄清中确认为「{meta['title']}」。",
            }
        else:
            session["scheme_selection"] = _classify_route(
                session["original_prompt"] + "\n" + chosen, custom_cases=case_lib.load_custom_cases(custom_dir))
    elif text and not previous_case:
        session["scheme_selection"] = _classify_route(
            session["original_prompt"] + "\n" + text, custom_cases=case_lib.load_custom_cases(custom_dir))
    case_id = session["scheme_selection"].get("case_id")
    if case_id and not previous_case:
        prior = extract_engineering_facts(session["original_prompt"], case_id=case_id)
        loads = confirmed.get("loads", {})
        if loads.get("vertical_load_n", {}).get("turn") == 1 and "vertical_load_n" not in prior.get("loads", {}):
            loads.pop("vertical_load_n")
        for bucket, fields in prior.items():
            new = {k: v for k, v in fields.items() if k not in confirmed.get(bucket, {})}
            if new:
                ledger.extend(_merge_confirmed(confirmed, {bucket: new}, turn_index=1))
    if text:
        facts = extract_engineering_facts(text, case_id=case_id)
        _bind_short_answer(text, session.get("missing_questions", []), facts)
        codes = _bearing_options(text)
        if codes:
            options = codes if len(codes) > 1 else []
            if options:
                confirmed.get("interface", {}).pop("bearing_code", None)
        ledger.extend(_merge_confirmed(confirmed, facts, turn_index=turn_idx))

    if isinstance(structured_answers, dict) and structured_answers:
        for raw_key, raw_val in structured_answers.items():
            if raw_val in (None, ""):
                continue
            if "." in raw_key:
                bucket, key = raw_key.split(".", 1)
            else:
                bucket, key = "interface", raw_key
            if bucket == "route" and key == "case_id":
                continue
            # The torque question accepts either torque or motor data, including a partial reply.
            if (bucket, key) in (("loads", "torque_nm"), ("drive", "power_kw"), ("drive", "speed_rpm")):
                raw = str(raw_val).strip().translate(_WIDTH)
                if _quantity(raw, _TORQUE, exact=True):
                    bucket, key = "loads", "torque_nm"
                elif bucket == "loads" and not _quantity_for_field(bucket, key, raw, bare=True):
                    motor = extract_engineering_facts(raw, case_id=case_id)
                    if motor.get("drive") and not _quantity(raw, _TORQUE):
                        for field, item in motor["drive"].items():
                            prior = confirmed.get("drive", {}).get(field)
                            if prior and prior["turn"] == turn_idx and prior["value"] != item["value"]:
                                raise ValueError("文字与表单中的电机参数不一致，请核对功率和转速。")
                            record = dict(item, turn=turn_idx, origin="user_form_confirmed")
                            confirmed.setdefault("drive", {})[field] = record
                            ledger.append(dict(record, bucket="drive", key=field))
                        continue
            if bucket == "open_domain":
                od_sub = _open_dimensions(str(raw_val).translate(_WIDTH))
                if od_sub:
                    for dk, dv in od_sub.items():
                        if not math.isfinite(float(dv["value"])) or float(dv["value"]) <= 0:
                            raise ValueError("开放域接口尺寸需要为正数。")
                        previous = confirmed.get(bucket, {}).get(dk)
                        if previous and previous["turn"] == turn_idx and previous["value"] != dv["value"]:
                            raise ValueError("文字回复与表单的接口尺寸冲突，请核对后再提交。")
                        item = dict(dv, turn=turn_idx, origin="user_form_confirmed")
                        confirmed.setdefault(bucket, {})[dk] = item
                        ledger.append(dict(item, bucket=bucket, key=dk))
                    continue
            val = _form_fact(bucket, key, raw_val, session["scheme_selection"].get("case_id"))
            previous = confirmed.get(bucket, {}).get(key)
            if previous and previous["turn"] == turn_idx and previous["value"] != val:
                raise ValueError(f"{bucket}.{key} 的文字回复与表单值冲突，请保留一个确定值。")
            if key == "bearing_code":
                options = []
            raw_str_f = str(raw_val).strip().translate(_WIDTH)
            is_mass_to_force = bool(
                bucket == "loads"
                and key.endswith("_n")
                and re.search(r"(?:kg|公斤|千克)\s*$", raw_str_f, re.I)
            )
            form_orig = "derived_from_mass_gravity" if is_mass_to_force else "user_form_confirmed"
            form_note = f"由重力 F = {raw_str_f} × 9.80665 m/s² 精确折算" if is_mass_to_force else ""
            confirmed.setdefault(bucket, {})[key] = {
                "value": val,
                "quote": f"表单确认: {raw_val}",
                "note": form_note,
                "turn": turn_idx,
                "origin": form_orig,
            }
            ledger.append({
                "turn": turn_idx,
                "bucket": bucket,
                "key": key,
                "value": val,
                "quote": f"表单确认: {raw_val}",
                "note": form_note,
                "origin": form_orig,
            })

    case_id = (session.get("scheme_selection") or {}).get("case_id")
    session["bearing_options"] = options
    _update_drive_torque(confirmed, ledger, turn_idx)
    missing = _followup_questions(session["scheme_selection"], confirmed, options)

    # Optional explicit user confirmation to adopt handbook defaults for remaining missing fields
    if confirm_defaults_for_remaining and case_id and missing:
        adopted = []
        if case_id == OPEN_DOMAIN_CASE_ID:
            od_defaults = {
                ("loads", "design_load_n"): 1500.0,
                ("meta", "material_id"): "6061_T6",
                ("open_domain", "length_mm"): 120.0,
            }
            for q in missing:
                b, k = q["bucket"], q["key"]
                val = od_defaults.get((b, k))
                if val is not None:
                    confirmed.setdefault(b, {})[k] = {
                        "value": val,
                        "quote": "用户显式同意采用开放域默认基准值",
                        "note": "须在最终工程签审前核对实际工况",
                        "turn": turn_idx,
                        "origin": "user_confirmed_assumption",
                    }
                    row = {
                        "turn": turn_idx, "bucket": b, "key": k, "value": val,
                        "quote": "用户显式同意采用开放域默认基准值", "note": "", "origin": "user_confirmed_assumption",
                    }
                    ledger.append(row)
                    adopted.append(row)
        else:
            all_exec = case_lib.list_all_executable_cases(custom_dir=custom_dir)
            cdef = all_exec.get(case_id)
            if cdef:
                for q in missing:
                    b, k = q["bucket"], q["key"]
                    if k == "bearing_code" and options:
                        continue
                    if b == "meta" and k == "material_id":
                        val = cdef["default_material"]
                    elif b == "loads":
                        val = cdef["default_loads"].get(k)
                    elif b == "interface":
                        val = cdef["default_interface"].get(k)
                    else:
                        val = None
                    if val is not None:
                        confirmed.setdefault(b, {})[k] = {
                            "value": val,
                            "quote": "用户显式同意采用案例手册基准值",
                            "note": "须在最终工程签审前核对实际工况",
                            "turn": turn_idx,
                            "origin": "user_confirmed_assumption",
                        }
                        row = {
                            "turn": turn_idx, "bucket": b, "key": k, "value": val,
                            "quote": "用户显式同意采用案例手册基准值", "note": "", "origin": "user_confirmed_assumption",
                        }
                        ledger.append(row)
                        adopted.append(row)
        if adopted:
            session.setdefault("assumptions_confirmed", []).extend(adopted)
            missing = _followup_questions(session["scheme_selection"], confirmed, options)

    changed = len(ledger) != before or case_id != previous_case or bool(options)
    if session.get("final_design_id") and changed:
        # Preserve the former design by ID, but never reuse its verification for new inputs.
        session.setdefault("prior_design_ids", []).append(session["final_design_id"])
        session.update(final_design_id=None, final_summary=None, infeasibility_report=None,
                       optimization_history=[], open_domain_blueprint=None, promoted_case=None,
                       engineering_accepted=False, mechanical_status="not_run")
        for name in ("native_verification", "fea_verification", "fea_redesign_history"):
            session.pop(name, None)
    elif session.get("final_design_id"):
        raise ValueError("未识别到可更新的工况，请说明参数名称、数值和单位。")
    session["clarification_history"].append({
        "turn": turn_idx, "role": "user", "text": text,
        "structured_answers": structured_answers or {}, "extracted_count": len(ledger) - before,
        "confirmed_defaults": bool(confirm_defaults_for_remaining), "at": _utc_now(),
    })
    session["missing_questions"] = missing
    session["status"] = "needs_clarification" if missing else "ready_to_optimize"
    return save_language_session(session, sessions_dir=sessions_dir)


def run_language_optimization(
    session_id: str,
    *,
    max_rounds: int = 3,
    allow_assumptions: bool = False,
    synthesis_mode: str | None = None,
    ai_caller=None,
    sessions_dir: Path | None = None,
    designs_dir: Path | None = None,
    custom_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute bounded multi-round optimization in controlled design space (case library OR open-domain)."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    if session.get("missing_questions"):
        if allow_assumptions:
            session = answer_clarification(
                session_id,
                confirm_defaults_for_remaining=True,
                sessions_dir=sessions_dir,
                custom_dir=custom_dir,
            )
        if session.get("missing_questions"):
            raise ValueError("尚有关键工况未澄清（载荷/材料/关键接口），请先补齐后再启动方案优化。")

    sc = session.get("scheme_selection") or {}
    case_id = sc.get("case_id")
    confirmed = session.get("confirmed_requirements") or {}
    case_override: dict[str, Any] | None = None

    if case_id == OPEN_DOMAIN_CASE_ID:
        eff_smode = str(synthesis_mode or session.get("synthesis_mode") or "auto").strip().lower()
        session["synthesis_mode"] = eff_smode
        full_prompt = "\n".join(
            str(h.get("text") or "") for h in (session.get("clarification_history") or []) if h.get("text")
        ) or session.get("original_prompt", "")
        blueprint = open_domain.synthesize_open_domain_blueprint(
            full_prompt,
            confirmed,
            archetype_hint=str(sc.get("archetype_id") or "freeform_composed_part"),
            synthesis_mode=eff_smode,
            is_assembly=(sc.get("route_kind") == "assembly"),
            ai_caller=ai_caller,
        )
        session["open_domain_blueprint"] = blueprint
        case_def = open_domain.build_open_domain_case_runtime(blueprint)
        case_override = case_def
    else:
        all_exec = case_lib.list_all_executable_cases(custom_dir=custom_dir)
        if not case_id or case_id not in all_exec:
            raise ValueError("尚未确定有效的工程案例族，请先澄清结构类型。")
        case_def = all_exec[case_id]

    rounds_limit = max(1, min(int(max_rounds or 3), 4))
    ranking_mode = (confirmed.get("meta") or {}).get("ranking_mode", {}).get("value") or "min_mass"

    history: list[dict[str, Any]] = []
    cur_variants: dict[str, list[float]] | None = None
    best_plan: dict[str, Any] | None = None
    last_plan: dict[str, Any] | None = None
    r1_mass: float | None = None
    refined_done = False

    for rnd in range(1, rounds_limit + 1):
        strategy = (
            ("开放域首轮参数化扫参（" + (session["open_domain_blueprint"]["synthesis_source"] if session.get("open_domain_blueprint") else "open_domain") + "）")
            if (rnd == 1 and case_override is not None)
            else ("首轮基准受控扫参（按需求冻结边界与排序原则）" if rnd == 1 else strategy_next)
        )
        task_title = f"L1优化R{rnd}_{case_def['title'][:24]}"
        req = _build_flat_req_from_confirmed(
            case_def, confirmed, task_title, variants_override=cur_variants
        )
        plan = case_design.create_design_plan(
            req,
            designs_dir=designs_dir,
            custom_dir=custom_dir,
            case_override=case_override,
        )
        last_plan = plan
        cur_variants = dict(plan.get("variants") or case_def["default_variants"])

        s = plan.get("summary") or {}
        cands = plan.get("candidates") or []
        rej = plan.get("rejected") or []
        best_c = cands[0] if cands else None
        best_mass = best_c["analysis"]["estimated_mass_kg"] if best_c else None
        best_sf = best_c["analysis"]["safety_factor"] if best_c else None
        if r1_mass is None and best_mass is not None:
            r1_mass = best_mass

        delta_mass_pct = (
            round((best_mass - r1_mass) / r1_mass * 100.0, 2)
            if (best_mass is not None and r1_mass is not None and r1_mass > 0)
            else None
        )

        # Track failure bottlenecks from rejected candidates
        code_freq: dict[str, int] = {}
        for r in rej:
            for c in r.get("failure_codes") or []:
                code_freq[c] = code_freq.get(c, 0) + 1
        dom_codes = [k for k, _ in sorted(code_freq.items(), key=lambda kv: -kv[1])]

        history.append({
            "round": rnd,
            "plan_id": plan["design_id"],
            "strategy": strategy,
            "search_space": cur_variants,
            "evaluated": s.get("total_evaluated", 0),
            "feasible": s.get("feasible_count", 0),
            "rejected": s.get("rejected_count", 0),
            "pareto": s.get("pareto_count", 0),
            "best_candidate_id": best_c["id"] if best_c else None,
            "best_overrides": best_c["overrides"] if best_c else None,
            "best_mass_kg": best_mass,
            "best_sf": best_sf,
            "delta_mass_vs_r1_pct": delta_mass_pct,
            "dominant_bottlenecks": dom_codes[:4],
        })

        # Keep strictly better feasible plan across rounds
        if best_c is not None:
            if best_plan is None:
                best_plan = plan
            else:
                prev_c = best_plan["candidates"][0]
                if ranking_mode == "min_mass" and best_mass < prev_c["analysis"]["estimated_mass_kg"] - 1e-6:
                    best_plan = plan
                elif ranking_mode == "max_safety_factor" and best_sf > prev_c["analysis"]["safety_factor"] + 1e-6:
                    best_plan = plan
                elif ranking_mode == "balanced":
                    if best_mass <= prev_c["analysis"]["estimated_mass_kg"] and best_sf >= prev_c["analysis"]["safety_factor"]:
                        best_plan = plan

        # Decide next round
        if rnd >= rounds_limit:
            break
        if best_c is not None and not refined_done:
            nxt_variants, strategy_next = _local_fine_grid_around_winner(case_def, best_c["overrides"], ranking_mode)
            refined_done = True
            if nxt_variants == cur_variants:
                break
            cur_variants = nxt_variants
        elif best_c is None:
            nxt_variants, strategy_next = _expand_variants_for_bottleneck(case_def, cur_variants, dom_codes, confirmed)
            if nxt_variants == cur_variants:
                history[-1]["stop_reason"] = "受控参数空间已触及工程边界上限，停止无效重复迭代"
                break
            cur_variants = nxt_variants
        else:
            break

    session["optimization_history"] = history
    if best_plan is not None:
        win = best_plan["candidates"][0]
        session["status"] = "optimized"
        session["final_design_id"] = best_plan["design_id"]
        session["infeasibility_report"] = None
        session["final_summary"] = {
            "design_id": best_plan["design_id"],
            "recommended_candidate_id": win["id"],
            "overrides": win["overrides"],
            "estimated_mass_kg": win["analysis"]["estimated_mass_kg"],
            "max_stress_mpa": win["analysis"]["max_stress_mpa"],
            "safety_factor": win["analysis"]["safety_factor"],
            "envelope_mm": win["analysis"].get("envelope_mm"),
            "key_check": win["analysis"].get("key_check"),
            "weld_check": win["analysis"].get("weld_check"),
            "fit_check": win["analysis"].get("fit_check"),
            "bolt_check": win["analysis"].get("bolt_check"),
            "rounds_executed": len(history),
            "mass_improvement_pct": (
                round((win["analysis"]["estimated_mass_kg"] - r1_mass) / r1_mass * 100.0, 2)
                if (r1_mass and r1_mass > 0)
                else 0.0
            ),
            "feasible_count": best_plan["summary"]["feasible_count"],
            "rejected_count": best_plan["summary"]["rejected_count"],
        }
    else:
        session["status"] = "infeasible"
        session["final_design_id"] = last_plan["design_id"] if last_plan else None
        session["final_summary"] = None
        session["infeasibility_report"] = _build_infeasibility_report(case_def, last_plan, confirmed)

    save_language_session(session, sessions_dir=sessions_dir)
    return {
        "session": session,
        "final_plan": best_plan or last_plan,
    }


def build_language_optimal_design(
    session_id: str,
    *,
    draw_part: bool = True,
    draw_assembly: bool = True,
    sessions_dir: Path | None = None,
    designs_dir: Path | None = None,
    part_builder=None,
    assembly_runner=None,
) -> dict[str, Any]:
    """Execute live SolidWorks native build & verification for the winning Level 1 design."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    if session.get("status") not in ("optimized", "verified_native"):
        raise ValueError("当前会话尚未产生可行优化方案（无解方案不得进入真机交付）。")
    did = session.get("final_design_id")
    fs = session.get("final_summary") or {}
    cid = fs.get("recommended_candidate_id")
    if not did or not cid:
        raise ValueError("缺少最终优化方案或推荐候选 ID。")

    nb = case_design.build_design_candidate(
        did,
        cid,
        draw_part=draw_part,
        draw_assembly=draw_assembly,
        designs_dir=designs_dir,
        part_builder=part_builder,
        assembly_runner=assembly_runner,
    )
    updated_plan = case_design.load_design_plan(did, designs_dir=designs_dir)
    session["native_verification"] = nb
    session["status"] = "verified_native" if nb.get("ok") else "optimized"
    session["mechanical_status"] = updated_plan.get("mechanical_status", "not_run")
    session["engineering_accepted"] = bool(updated_plan.get("engineering_accepted"))
    save_language_session(session, sessions_dir=sessions_dir)
    return {"session": session, "native_build": nb, "final_plan": updated_plan}


def run_language_independent_fea(
    session_id: str,
    *,
    part_key: str | None = None,
    sessions_dir: Path | None = None,
    designs_dir: Path | None = None,
    fea_runner=None,
) -> dict[str, Any]:
    """Run independent lightweight 3D C3D10 FEA (Gmsh+SciPy) on the verified Level 1 winning candidate."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    did = session.get("final_design_id")
    fs = session.get("final_summary") or {}
    cid = fs.get("recommended_candidate_id")
    if not did or not cid:
        raise ValueError("当前会话尚无已完成真机验收的候选方案，无法启动独立 3D 有限元校核。")

    res = case_design.run_candidate_independent_fea(
        did,
        cid,
        part_key=part_key,
        designs_dir=designs_dir,
        fea_runner=fea_runner,
    )
    audit = res["audit"]
    updated_plan = res["plan"]
    session["fea_verification"] = audit
    session["mechanical_status"] = audit.get("mechanical_status", "not_run")
    session["engineering_accepted"] = bool(audit.get("engineering_accepted"))
    save_language_session(session, sessions_dir=sessions_dir)
    return {"session": session, "audit": audit, "receipt": res["receipt"], "final_plan": updated_plan}


def run_language_fea_redesign_loop(
    session_id: str,
    *,
    max_iterations: int = 3,
    draw_part: bool = False,
    draw_assembly: bool = False,
    part_key: str | None = None,
    sessions_dir: Path | None = None,
    designs_dir: Path | None = None,
    part_builder=None,
    assembly_runner=None,
    fea_runner=None,
) -> dict[str, Any]:
    """Run autonomous 3D FEA-driven closed-loop redesign on a Level 1 session's optimized design."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    did = session.get("final_design_id")
    fs = session.get("final_summary") or {}
    start_cid = fs.get("recommended_candidate_id")
    if not did or not start_cid:
        raise ValueError("当前会话尚未完成多轮寻优，无法启动 3D FEA 闭环自动优化。")

    res = case_design.run_case_fea_redesign_loop(
        did,
        start_candidate_id=start_cid,
        max_iterations=max_iterations,
        draw_part=draw_part,
        draw_assembly=draw_assembly,
        part_key=part_key,
        designs_dir=designs_dir,
        part_builder=part_builder,
        assembly_runner=assembly_runner,
        fea_runner=fea_runner,
    )
    redesign = res["redesign"]
    updated_plan = res["plan"]
    audit = res["audit"]
    winner_cid = redesign.get("accepted_candidate_id") or (
        redesign["iterations"][-1]["candidate_id"] if redesign.get("iterations") else start_cid
    )
    winner = next((c for c in (updated_plan.get("candidates") or []) if c.get("id") == winner_cid), None)
    if winner:
        ana = winner.get("analysis") or {}
        fs["recommended_candidate_id"] = winner["id"]
        fs["overrides"] = winner.get("overrides") or {}
        fs["estimated_mass_kg"] = ana.get("estimated_mass_kg")
        fs["max_stress_mpa"] = ana.get("max_stress_mpa")
        fs["safety_factor"] = ana.get("safety_factor")
        if ana.get("envelope_mm"):
            fs["envelope_mm"] = ana["envelope_mm"]
        session["final_summary"] = fs
        if isinstance(winner.get("native_build"), dict):
            session["native_verification"] = winner["native_build"]
            if winner["native_build"].get("ok"):
                session["status"] = "verified_native"

    session["fea_verification"] = audit
    session["fea_redesign_history"] = redesign
    session["mechanical_status"] = (audit or {}).get("mechanical_status", updated_plan.get("mechanical_status", "not_run"))
    session["engineering_accepted"] = bool(redesign.get("converged_to_accepted"))
    save_language_session(session, sessions_dir=sessions_dir)
    return {
        "session": session,
        "redesign": redesign,
        "audit": audit,
        "receipt": res["receipt"],
        "final_plan": updated_plan,
    }


def promote_session_to_case_library(
    session_id: str,
    *,
    title: str | None = None,
    sessions_dir: Path | None = None,
    designs_dir: Path | None = None,
    custom_dir: Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    """Promote an optimized or verified Level 1 design (especially open-domain) into Level 2 Case Library."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    did = session.get("final_design_id")
    fs = session.get("final_summary") or {}
    cid = fs.get("recommended_candidate_id")
    if not did or not cid:
        raise ValueError("当前会话尚未产生可沉淀的优化候选。")

    plan = case_design.load_design_plan(did, designs_dir=designs_dir)
    cand = next((c for c in (plan.get("candidates") or []) if c.get("id") == cid), None)
    promoted_part_key: str | None = None
    target_instr: dict[str, Any] | None = None
    if cand and isinstance(cand.get("instruction"), dict):
        target_instr = cand["instruction"]
    elif cand and isinstance(cand.get("assembly_bundle"), dict):
        parts_map = cand["assembly_bundle"].get("parts") or {}
        if parts_map:
            promoted_part_key = next(iter(parts_map.keys()))
            target_instr = parts_map[promoted_part_key]
    if not isinstance(target_instr, dict):
        raise ValueError("当前优化候选缺少可沉淀的单件参数化特征树。")

    bp = session.get("open_domain_blueprint") or {}
    nb = session.get("native_verification") or {}
    default_title = bp.get("concept_name") or (session.get("scheme_selection") or {}).get("case_title") or f"L1沉淀_{session_id}"
    if promoted_part_key and not title:
        default_title = f"{default_title} · 主件({promoted_part_key})"
    case_title = str(title or default_title).strip()[:80]
    part_note = f"（自多件总成提取主结构件 `{promoted_part_key}`）" if promoted_part_key else ""
    rec = case_lib.register_custom_case(
        {
            "title": case_title,
            "function": str(bp.get("archetype_id") or "custom_part_reuse"),
            "function_label": f"等级 1 开放域沉淀（{bp.get('synthesis_source') or 'L1'}）",
            "source": f"等级 1 语言设计会话 {session_id} 沉淀{part_note}",
            "material_id": (plan.get("material") or {}).get("id") or "6061_T6",
            "notes": f"原始需求：{session.get('original_prompt', '')[:160]}{part_note}",
            "instruction": target_instr,
            "native_path": (nb.get("native_path") if (nb.get("ok") and not promoted_part_key) else None),
            "measured_dims_mm": (nb.get("dims_mm") if (nb.get("ok") and not promoted_part_key) else None),
            "measured_volume_mm3": (nb.get("measured_volume_mm3") if (nb.get("ok") and not promoted_part_key) else None),
        },
        project_root=project_root,
        custom_dir=custom_dir,
    )
    session["promoted_case"] = {
        "case_id": rec["id"],
        "title": rec["title"],
        "promoted_part_key": promoted_part_key,
        "parametric_var_count": len(rec.get("parametric_vars") or []),
        "geometry_status": rec.get("geometry_status"),
        "promoted_at": _utc_now(),
    }
    save_language_session(session, sessions_dir=sessions_dir)
    return {"session": session, "promoted_case": rec}


def build_m5_delivery_zip(
    session_id: str,
    *,
    sessions_dir: Path | None = None,
    designs_dir: Path | None = None,
) -> Path:
    """Package the full auditable Level 1 (M5) Delivery ZIP with SHA-256 manifest."""
    session = load_language_session(session_id, sessions_dir=sessions_dir)
    sdir = _safe_session_dir(session_id, sessions_dir)
    report_path = sdir / "m5_design_report.md"
    report_path.write_text(render_m5_report_markdown(session), encoding="utf-8")

    zip_path = sdir / f"{session_id}_m5_delivery.zip"
    entries: list[tuple[str, Path]] = [
        ("session.json", sdir / "session.json"),
        ("m5_design_report.md", report_path),
    ]
    did = session.get("final_design_id")
    if did:
        try:
            l2_zip = case_design.build_delivery_zip(did, designs_dir=designs_dir)
            entries.append((f"level2_design/{l2_zip.name}", l2_zip))
            l2_dir = case_design._safe_design_dir(did, designs_dir)
            if (l2_dir / "design_report.md").is_file():
                entries.append(("level2_design/design_report.md", l2_dir / "design_report.md"))
        except Exception:  # noqa: BLE001
            pass

    manifest = {
        "schema_version": 1,
        "level": "Level 1 (M5)",
        "session_id": session_id,
        "packaged_at": _utc_now(),
        "status": session.get("status"),
        "mechanical_status": session.get("mechanical_status"),
        "engineering_accepted": session.get("engineering_accepted"),
        "files": [
            {"path": arc, "bytes": fp.stat().st_size, "sha256": _sha256_file(fp)}
            for arc, fp in entries
            if fp.is_file()
        ],
    }

    tmp = zip_path.with_suffix(".zip.tmp")
    with ZipFile(tmp, "w", compression=ZIP_DEFLATED) as zf:
        for arc, fp in entries:
            if fp.is_file():
                zf.write(fp, arcname=arc)
        zf.writestr("MANIFEST_SHA256.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    tmp.replace(zip_path)
    return zip_path

