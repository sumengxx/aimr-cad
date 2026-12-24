"""Read existing workbench receipts for the task list and drawing comparison."""

import math
import re

from . import drawing_requirements, flywheel_task, part_task, workbench_assembly, workbench_drawings, workflow_runner as workflow


def drawing_id(store, task):
    root = (store.root / "drawing-reads").resolve()
    for source in task.get("drawing_sources", []):
        path = drawing_requirements.source_path(source["path"])
        if path.name in {"reading.json", "manual-review.json"} and path.parent.parent == root:
            return path.parent.name
    return None


def recent(store):
    records = []
    for path in (store.root / "whole-assemblies").glob("*/job.json"):
        try:
            job = workbench_assembly.get(store, path.parent.name)
            records.append(dict(id=job["id"], kind="whole", title=job["name"],
                                status=job["status"], updated=path.stat().st_mtime))
        except (OSError, ValueError, KeyError):
            continue
    for path in store.root.glob("*/task.json"):
        if not re.fullmatch(r"[a-f0-9]{32}", path.parent.name):
            continue
        try:
            task = store.get(path.parent.name)
            read_id = drawing_id(store, task)
            title = part_task.FAMILY_LABELS.get(task.get("family", part_task.FLANGE), "建模任务")
            if read_id:
                try:
                    saved = workbench_drawings.saved_read(store, read_id)
                    title = saved["drawing"]
                    scope = saved.get("scope") or {}
                    if scope.get("part_number"):
                        title = scope["part_number"] + " · " + title
                except (OSError, ValueError, KeyError):
                    pass
            kind = "drawing" if read_id else "requirements" if task.get("import_source") else "text"
            updated = path.stat().st_mtime
            records.append({"id": path.parent.name, "kind": kind, "title": title,
                            "status": task["status"], "updated": updated})
        except (OSError, ValueError, KeyError):
            continue
    for directory in (store.root / "drawing-reads").glob("*"):
        if not re.fullmatch(r"[a-f0-9]{32}", directory.name):
            continue
        try:
            item = workbench_drawings.saved_read(store, directory.name)
            if item["task_id"] and (store.directory(item["task_id"]) / "task.json").is_file():
                continue
            updated = max(path.stat().st_mtime for path in directory.glob("*.json"))
            number = (item.get("scope") or {}).get("part_number")
            records.append({"id": directory.name, "kind": "drawing_intake",
                            "title": number + " · " + item["drawing"] if number else item["drawing"],
                            "status": item["status"], "updated": updated})
        except (OSError, ValueError, KeyError):
            continue
    return sorted(records, key=lambda record: (record["updated"], record["id"]), reverse=True)[:30]


def _measurements(geometry, family):
    x, y, thickness = geometry["dims_mm"]
    holes = geometry["surface_scan"]["cylinders"]
    measured = {"thickness": [thickness]}
    if family == part_task.PLATE:
        measured.update(length=[x], width=[y])
        if len(holes) == 4:
            centres = [hole["origin_mm"][:2] for hole in holes]
            for key, axis in (("pitch_x", 0), ("pitch_y", 1)):
                ordered = sorted(centres, key=lambda centre: centre[1-axis])
                measured[key] = [abs(a[axis] - b[axis]) for a, b in (ordered[:2], ordered[2:])]
    else:
        measured["outer_d"] = [x, y]
        if len(holes) == 5:
            bore = min(holes, key=lambda hole: math.hypot(*hole["origin_mm"][:2]))
            holes = [hole for hole in holes if hole is not bore]
            bx, by = bore["origin_mm"][:2]
            measured["bore_d"] = [2 * bore["radius_mm"]]
            measured["bolt_pcd"] = [
                2 * math.hypot(hole["origin_mm"][0] - bx, hole["origin_mm"][1] - by) for hole in holes
            ]
    if len(holes) == 4:
        measured["bolt_d"] = [2 * hole["radius_mm"] for hole in holes]
    return measured


def _flywheel_measurements(geometry, result):
    x, y, overall = geometry["dims_mm"]
    by_id = {row["id"]: row["actual"] for row in result}
    start, end = by_id["WEB_RIM"]["probes"][0]["actual_material_mm"][0]
    measures = {"outer_d": [x, y], "recess_d": [2 * by_id["RECESS_D"]["radius_mm"]],
                "recess_depth": [start - 1, overall - (end - 1)], "web_t": [end - start],
                "bore_d": [2 * by_id["CENTRE"]["radius_mm"]]}
    for feature, prefix, _ in flywheel_task.RINGS:
        holes = [by_id[f"{feature}_{i}"] for i in range(1, 7)]
        measures[prefix + "_d"] = [2 * hole["radius_mm"] for hole in holes]
        measures[prefix + "_pcd"] = [2 * math.hypot(*hole["origin_mm"][:2]) for hole in holes]
    return measures


def drawing_review(store, task_id):
    task = store.get(task_id)
    read_id = drawing_id(store, task)
    if not read_id:
        raise FileNotFoundError("此任务没有关联的工程图。")
    if drawing_requirements.source_errors({"sources": task["drawing_sources"]}):
        raise part_task.TaskConflict("任务绑定的图纸或读图记录已改变。")
    saved = workbench_drawings.saved_read(store, read_id)
    if saved["task_id"] != task_id:
        raise part_task.TaskConflict("读图记录与当前任务不一致。")
    analysis = saved["analysis"]
    measurements, checks = {}, {}
    if task["status"] in part_task.VERIFIED_OUTPUT:
        acceptance = workflow.read(store.artifact(task_id, task["plan_version"], "evidence"))
        for status in ("observed", "reopened"):
            result = acceptance[status]["drawing_requirements"]["checks"]
            checks[status] = {"passed": sum(check["status"] == "passed" for check in result),
                              "total": len(result)}
        reopened = acceptance["reopened"]
        if task["family"] == flywheel_task.FAMILY:
            measurements = _flywheel_measurements(reopened["actual"], reopened["drawing_requirements"]["checks"])
        elif task["family"] != part_task.REVIEWED_DRAWING:
            measurements = _measurements(reopened["actual"], task["family"])
    return {"read_id": read_id, "drawing": saved["drawing"], "pages": analysis["pages"],
            "scope": analysis.get("scope"), "geometry_limitation": task.get("geometry_limitation"),
            "checks": checks, "annotations": analysis.get("annotations", []), "rows": [
                {**dimension, "confirmed": (task.get("parameters") or {}).get(dimension["id"]),
                 "measurements": measurements.get(dimension["id"], [])}
                for dimension in analysis["dimensions"]
            ]}
