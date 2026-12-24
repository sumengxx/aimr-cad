# -*- coding: utf-8 -*-
"""Separate diagnostic saves from validated delivery; never reuse a run's path."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def assess_delivery(validation: dict, *, dims_ok: bool = True,
                    compliance_ok: bool = True, review_reasons=()) -> str:
    """Only completed validation without unresolved warnings is accepted."""
    findings = validation.get("findings") or []
    if (not dims_ok or not compliance_ok or validation.get("status") == "failed"
            or any(f.get("severity") == "error" for f in findings)):
        return "failed"
    if (not validation.get("ok") or not validation.get("verified")
            or review_reasons or any(f.get("severity") == "warning" for f in findings)):
        return "needs_review"
    return "accepted"


def save_delivery(session, name: str, out_dir, validation: dict, *,
                  dims_ok: bool = True, compliance_ok: bool = True,
                  review_reasons=()) -> dict:
    """Save once to an isolated run directory; unaccepted files stay diagnostic.

    `saved` is the actual successful save path, not proof of acceptance.
    Consumers must check `ok`/`accepted` before drawing or promoting a version.
    """
    status = assess_delivery(validation, dims_ok=dims_ok,
                             compliance_ok=compliance_ok, review_reasons=review_reasons)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ_") + uuid4().hex[:8]
    safe = re.sub(r'[\\/:*?"<>|]', "_", str(name)) or "model"
    category = "runs" if status == "accepted" else "_diagnostics"
    directory = Path(out_dir).resolve() / category / run_id
    directory.mkdir(parents=True, exist_ok=False)
    path = directory / f"{safe}.sldprt"
    # Also verify that this fresh path exists; an old artifact cannot count as success.
    save_error = None
    try:
        saved = bool(session.save_as(path)) and path.is_file() and path.stat().st_size > 0
    except Exception as exc:
        saved = False
        save_error = f"{type(exc).__name__}: {exc}"
    if not saved:
        status = "failed"
    accepted = bool(saved and status == "accepted")
    return {
        "ok": accepted,
        "accepted": accepted,
        "delivery_status": status,
        "build_id": run_id,
        "save_ok": saved,
        "save_error": save_error,
        "saved": str(path) if saved else None,
        "diagnostic_saved": str(path) if saved and not accepted else None,
        "artifact_dir": str(directory),
        "review_reasons": list(review_reasons),
    }


def write_report(report: dict, *, instruction=None) -> Path:
    """Persist the final verdict beside exactly the part it describes."""
    from . import artifacts
    path = Path(report["artifact_dir"]) / "build_report.json"
    if instruction is not None:
        (path.parent/'instruction.json').write_text(
            json.dumps(instruction, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    report['artifact_manifest'] = str(path.parent/'artifact_manifest.json')
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    artifacts.write_manifest(report, instruction=instruction)
    return path


def finish_native_model(session, model, name: str, out_dir, plan: dict, *,
                        failures=(), review_reasons=()) -> dict:
    """Apply the same validation/save gate to specialized native scripts."""
    from core import api_functions as api, validator

    api.rebuild(model)
    validation = validator.validate_model(model, {}, plan)
    for failure in failures:
        validation["findings"].append({
            "severity": "error", "layer": "L4", "code": "REQUIRED_DETAIL_MISSING",
            "feature": failure["feature"], "message": failure["message"],
        })
    counts = {}
    for finding in validation["findings"]:
        severity = finding["severity"]
        counts[severity] = counts.get(severity, 0) + 1
    validation["summary"] = counts
    if counts.get("error"):
        validation.update(ok=False, status="failed")
    report = save_delivery(session, name, out_dir, validation, review_reasons=review_reasons)
    report.update(name=name, validation=validation, plan=plan,
                  volume_m3=api.volume_m3(model), features=api.feature_tree(model))
    if report["save_ok"]:
        step = Path(report["saved"]).with_suffix(".step")
        if api.export_step(model, step):
            report["step"] = str(step)
        else:
            report.update(ok=False, accepted=False, delivery_status="failed",
                          diagnostic_saved=report["saved"], step=None,
                          export_error="STEP 匯出失敗")
    write_report(report)
    print(f"[{name}] 驗收狀態: {report['delivery_status']}")
    print(f"[{name}] 保存: {report['saved'] or '失敗'}")
    for finding in validation["findings"]:
        if finding["severity"] != "info":
            print(f"  [{finding['code']}] {finding['message']}")
    for reason in review_reasons:
        print(f"  待複核: {reason}")
    return report
