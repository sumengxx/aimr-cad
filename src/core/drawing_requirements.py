# -*- coding: utf-8 -*-
"""Independent drawing requirements. Never derive nominal values from a build plan.

Catalogs are explicit, local, versioned inputs; unknown measurements stay unverified.
Observers supply explicit geometry measurements; missing evidence never passes.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOGS = {"valve2_drawing19": "requirements/valve2_drawing19.json",
            "pump_body_drawing2": "requirements/pump_body_drawing2.json",
            "m2_sleeve_a": "requirements/m2_sleeve_a.json",
            "m2_rect_beam_b": "requirements/m2_rect_beam_b.json",
            "m2_sleeve_load_c": "requirements/m2_sleeve_load_c.json"}


def normalize_id(value):
    if value is None:
        return None
    if isinstance(value,str) and value.startswith('file:'):
        path=(ROOT/value[5:]).resolve()
        if not path.is_relative_to(ROOT.resolve()) or path.suffix.lower()!='.json' or not path.is_file():
            raise ValueError('独立需求文件必须是工作区内已有JSON')
        return 'file:'+path.relative_to(ROOT.resolve()).as_posix()
    if not isinstance(value, str) or value not in CATALOGS:
        raise ValueError(f"requirements_id 必须是已登记需求表: {', '.join(CATALOGS)}")
    return value


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _vector(value, size):
    return isinstance(value, (list, tuple)) and len(value) == size and all(_finite(v) for v in value)


def load_catalog(catalog_id):
    catalog_id = normalize_id(catalog_id)
    if catalog_id is None:
        raise ValueError("缺少 requirements_id")
    if catalog_id.startswith('file:'):
        return load_path(catalog_id[5:])
    spec = json.loads((ROOT / CATALOGS[catalog_id]).read_text(encoding="utf-8-sig"))
    return validate_spec(spec, catalog_id)


def load_path(path):
    """Load a workspace-local JSON requirement table without changing CATALOGS."""
    path = (ROOT / Path(path)).resolve()
    if not path.is_relative_to(ROOT.resolve()):
        raise ValueError("需求表路径超出工作区")
    spec = json.loads(path.read_text(encoding="utf-8-sig"))
    catalog_id = spec.get('id')
    if not isinstance(catalog_id, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,79}', catalog_id):
        raise ValueError('Invalid external requirements identity')
    return validate_spec(spec, catalog_id)


def validate_spec(spec, catalog_id):
    if spec.get("id") != catalog_id or spec.get("version") != 1:
        raise ValueError("图纸需求表 ID 或版本无效")
    for key in ("part", "revision"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise ValueError(f"图纸需求表缺少非空文本字段: {key}")
    if not isinstance(spec.get("sources"), list) or not spec["sources"]:
        raise ValueError("图纸需求表缺少来源")
    checks = spec.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("图纸需求表不能为空")
    if 'volume_accuracy' in spec and (spec['volume_accuracy'] != 'maximum' or
            not any(c.get('metric') == 'volume' for c in checks if isinstance(c, dict))):
        raise ValueError('Explicit volume_accuracy must be maximum with a volume requirement')
    seen = set()
    for check in checks:
        if (not isinstance(check, dict) or not check.get("id") or check["id"] in seen
                or not check.get("label") or not check.get("source_view")
                or not isinstance(check.get("critical"), bool)):
            raise ValueError("图纸需求项缺少标签/来源/重要性，或 ID 重复")
        seen.add(check["id"])
        metric = check.get("metric")
        if metric == "envelope":
            if check.get("axis") not in ("x", "y", "z") or not _finite(check.get("value_mm")):
                raise ValueError(f"{check['id']}: 外形尺寸定义无效")
        elif metric == "cylinder":
            if (not _vector(check.get("axis"), 3) or sum(v*v for v in check["axis"]) < 1e-12
                    or not _vector(check.get("center_mm"), 3)
                    or not _finite(check.get("radius_mm")) or check["radius_mm"] <= 0):
                raise ValueError(f"{check['id']}: 圆柱面定义无效")
        elif metric == 'ray_group':
            from .section_checks import unit_vector
            probes=check.get('probes')
            if not isinstance(probes,list) or not probes:raise ValueError('Missing section probes')
            for probe in probes:
                if not _vector(probe.get('origin_mm'),3):raise ValueError('Invalid section origin')
                unit_vector(probe['direction'])
                pairs=probe.get('expected_material_mm')
                if not isinstance(pairs,list):raise ValueError('Missing expected section intervals')
                for pair in pairs:
                    if not _vector(pair,2) or not 0<=pair[0]<pair[1]:raise ValueError('Invalid section interval')
                if 'window_mm' in probe and (not _vector(probe['window_mm'],2) or
                        not 0<=probe['window_mm'][0]<probe['window_mm'][1]):raise ValueError('Invalid probe window')
        elif metric == 'cosmetic_thread_group':
            threads=check.get('threads')
            if not isinstance(threads,list) or not threads:raise ValueError('Missing thread requirements')
            for thread in threads:
                if (not _vector(thread.get('center_mm'),3) or not _vector(thread.get('axis'),3)
                    or not thread.get('spec') or type(thread.get('apply_thread')) is not int
                    or any(not _finite(thread.get(key)) or thread[key]<=0
                           for key in ('diameter_mm','depth_mm','edge_radius_mm'))):
                    raise ValueError('Invalid thread requirement')
        elif metric == 'edge_blend_group':
            from .edge_blend_checks import validate_targets
            if (not isinstance(check.get('feature_name'),str) or not check['feature_name'].strip()
                    or not _finite(check.get('radius_mm')) or check['radius_mm']<=0
                    or not _finite(check.get('tolerance_mm')) or not 0<check['tolerance_mm']<=.01):
                raise ValueError('Invalid edge blend requirement')
            validate_targets(check.get('targets'))
            if check.get('scope','all_sharp') not in ('all_sharp','selected_edges'):raise ValueError('EXPLICIT_BLEND_SCOPE_REQUIRED')
            if check.get('scope')=='selected_edges':
                names=check.get('coverage_features')
                if (not isinstance(names,list) or not names or check['feature_name'] not in names or
                        len(names)!=len(set(names)) or any(not isinstance(n,str) or not n for n in names)):
                    raise ValueError('BOUND_SELECTED_COVERAGE_FEATURES_REQUIRED')
        elif metric == 'volume':
            if (not _finite(check.get('value_mm3')) or check['value_mm3'] <= 0
                    or not _finite(check.get('tolerance_mm3')) or check['tolerance_mm3'] < 0):
                raise ValueError('Invalid independent volume requirement')
        elif metric in ('body_count', 'surface_count'):
            if type(check.get('count')) is not int or check['count'] < (1 if metric == 'body_count' else 0):
                raise ValueError('Invalid geometry count requirement')
            if metric == 'surface_count' and check.get('surface_kind') not in (
                    'planar','cylindrical','conical','spherical','toroidal','other'):
                raise ValueError('Invalid surface count kind')
        elif metric != "manual":
            raise ValueError(f"{check['id']}: 未登记的需求类型 {metric}")
        if metric not in ('manual','volume','body_count','surface_count') and (not _finite(check.get("tolerance_mm")) or check["tolerance_mm"] < 0):
            raise ValueError(f"{check['id']}: 必须明确非负毫米容差")
    by_id = {check['id']:check for check in checks}
    visiting = set(); done = set()
    def visit(key):
        if key in visiting: raise ValueError('Cyclic drawing requirement dependencies')
        if key in done: return
        refs = by_id[key].get('requires_checks', [])
        if not isinstance(refs, list) or any(not isinstance(ref,str) or ref not in by_id for ref in refs):
            raise ValueError('Unknown drawing requirement dependency')
        visiting.add(key)
        for ref in refs: visit(ref)
        visiting.remove(key); done.add(key)
    for key in by_id: visit(key)
    return spec


def source_reference(path):
    """Keep legacy workspace references and never put a user's absolute path in a plan."""
    path = Path(path).resolve()
    if path.is_relative_to(ROOT.resolve()):
        return path.relative_to(ROOT.resolve()).as_posix()
    from . import app_paths
    tasks = app_paths.get_tasks_root(ROOT).resolve()
    if not path.is_relative_to(tasks):
        raise ValueError("来源文件超出工作区或当前任务目录")
    return "@tasks/" + path.relative_to(tasks).as_posix()


def source_path(reference):
    """Resolve a saved reference within its own root, including after following links."""
    if not isinstance(reference, str):
        raise ValueError("无效的来源文件路径")
    if reference.startswith("@tasks/"):
        from . import app_paths
        base = app_paths.get_tasks_root(ROOT).resolve()
        reference = reference[len("@tasks/"):]
        if Path(reference).anchor or ".." in Path(reference).parts:
            raise ValueError("来源文件超出当前任务目录")
    elif reference.startswith("@workspace/"):
        from . import app_paths
        ws = app_paths.get_user_workspace(ROOT)
        if ws is None:
            raise ValueError("未配置授权工作区 (AIMR_USER_WORKSPACE)")
        base = ws.resolve()
        reference = reference[len("@workspace/"):]
        if Path(reference).anchor or ".." in Path(reference).parts:
            raise ValueError("来源文件超出授权工作区")
    else:
        base = ROOT.resolve()
    path = (base / reference).resolve()
    if not path.is_relative_to(base):
        raise ValueError("图纸来源超出工作区")
    return path


def source_errors(spec):
    errors = []
    for source in spec["sources"]:
        try:
            path = source_path(source["path"])
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != source["sha256"]:
                raise ValueError("图纸来源校验值已改变")
        except (OSError, KeyError, TypeError, ValueError) as exc:
            errors.append(str(exc))
    return errors


def evaluate(catalog_id, *, dims_mm=None, cylinders=(), surfaces_verified=False, section_observer=None,
             thread_observer=None, blend_observer=None, volume_observer=None, body_count=None, surface_counts=None,
             maximum_volume_observer=None):
    """Return per-requirement evidence. Manual checks never inherit a pass."""
    spec=load_catalog(catalog_id);volume=None;errors=[]
    observer = maximum_volume_observer if spec.get('volume_accuracy') == 'maximum' else volume_observer
    if observer is not None and any(c['metric']=='volume' for c in spec['checks']):
        try:volume=observer()
        except Exception as exc:errors.append(str(exc))
    result=evaluate_spec(spec, dims_mm=dims_mm, cylinders=cylinders,
                         surfaces_verified=surfaces_verified, section_observer=section_observer,
                         thread_observer=thread_observer,blend_observer=blend_observer,volume_mm3=volume,body_count=body_count,
                         surface_counts=surface_counts)
    if errors:result['observer_errors']=errors
    if spec.get('volume_accuracy') == 'maximum':result['volume_accuracy']='maximum'
    return result


def evaluate_spec(spec, *, dims_mm=None, cylinders=(), surfaces_verified=False, section_observer=None,
                  thread_observer=None, blend_observer=None, volume_mm3=None, body_count=None, surface_counts=None):
    """Evaluate independent JSON requirements with the same legacy verdict rules."""
    from .validator import match_hole
    validate_spec(spec, spec.get('id'))
    provenance_errors = source_errors(spec)
    rows = []
    for check in spec["checks"]:
        row = {"id": check["id"], "label": check["label"], "critical": check["critical"],
               "source_view": check["source_view"], "expected": check,
               "status": "unverified", "actual": None}
        metric = check["metric"]
        if provenance_errors:
            row["reason"] = "来源图纸缺失或发生变化，需重新核对需求表"
        elif metric == "envelope" and _vector(dims_mm, 3):
            actual = dims_mm["xyz".index(check["axis"])]
            row.update(actual=actual, status="passed" if
                       abs(actual-check["value_mm"]) <= check["tolerance_mm"] + 1e-9 else "failed")
        elif metric == "cylinder" and surfaces_verified:
            expected = {"axis": check["axis"], "center_mm": check["center_mm"],
                        "radii_mm": [check["radius_mm"]]}
            actual = match_hole(expected, cylinders, radius_tol_mm=check["tolerance_mm"],
                                position_tol_mm=check["tolerance_mm"])
            row.update(actual=actual, status="passed" if actual is not None else "failed")
        elif metric == 'volume' and _finite(volume_mm3):
            row.update(actual=volume_mm3, status='passed' if
                       abs(volume_mm3-check['value_mm3']) <= check['tolerance_mm3'] else 'failed')
        elif metric == 'body_count' and type(body_count) is int:
            row.update(actual=body_count, status='passed' if body_count==check['count'] else 'failed')
        elif metric == 'surface_count' and surfaces_verified and isinstance(surface_counts,dict):
            actual = surface_counts.get(check['surface_kind'])
            if type(actual) is int:
                row.update(actual=actual, status='passed' if actual==check['count'] else 'failed')
        elif metric == 'ray_group' and section_observer is not None:
            from .section_checks import evaluate_group
            result=evaluate_group(check,section_observer)
            row.update(status=result['status'],actual=result)
        elif metric == 'edge_blend_group' and blend_observer is not None:
            from .edge_blend_checks import contract_digest
            try:
                result=blend_observer(check)
                bound=result.get('contract_digest')==contract_digest(check)
                ok=(bound and result.get('status')=='passed' and result.get('ok') is True
                    and result.get('requested_edges')==len(check['targets'])
                    and result.get('covered_edges')==len(check['targets'])
                    and result.get('definition_edge_count')==len(check['targets'])
                    and _finite(result.get('radius_mm'))
                    and abs(result['radius_mm']-check['radius_mm'])<=check['tolerance_mm']
                    and ((result.get('coverage_scope')=='selected_edges') if check.get('scope')=='selected_edges' else
                        (result.get('remaining_edges',{}).get('complete') is True and result.get('remaining_edges',{}).get('sharp_count')==0)))
                row.update(status='passed' if ok else 'failed',actual=result)
            except Exception as exc:
                row['reason']='圆角测量证据不可用: '+str(exc)
        elif metric == 'cosmetic_thread_group' and thread_observer is not None:
            from .thread_checks import evaluate as evaluate_threads
            result=evaluate_threads(check,thread_observer())
            row.update(status=result['status'],actual=result)
            for required in check.get('supporting_cylinders',[]):
                if not surfaces_verified:row['status']='unverified'
                elif match_hole(required,cylinders,radius_tol_mm=check['tolerance_mm'],
                                position_tol_mm=check['tolerance_mm']) is None:row['status']='failed'
        else:
            row["reason"] = check.get("verification_note") or "尚未取得本项所需的实机测量证据"
        rows.append(row)
    by_id={row['id']:row for row in rows}
    resolved = set()
    def resolve(row):
        if row['id'] in resolved: return
        dependencies = [by_id[ref] for ref in row['expected'].get('requires_checks',[])]
        for dependency in dependencies: resolve(dependency)
        if row['status']=='passed':
            statuses = [dependency['status'] for dependency in dependencies]
            if 'failed' in statuses:row['status']='failed'
            elif any(status!='passed' for status in statuses):row['status']='unverified'
        resolved.add(row['id'])
    for row in rows: resolve(row)
    critical = [r for r in rows if r["critical"]]
    return {"id": spec["id"], "part": spec["part"], "revision": spec["revision"],
            "sources": spec["sources"], "source_errors": provenance_errors,
            "verified": all(r["status"] != "unverified" for r in critical),
            "ok": all(r["status"] == "passed" for r in critical), "checks": rows}


def apply_findings(result, findings):
    """Append independent requirements to the common L4 verdict."""
    for row in result["checks"]:
        if not row["critical"] and row["status"] == "passed":
            continue
        severity = ("info" if row["status"] == "passed" else
                    "error" if row["status"] == "failed" and row["critical"] else "warning")
        findings.append({"severity": severity, "layer": "L4",
                         "code": "DRAWING_REQUIREMENT_" + row["status"].upper(),
                         "feature": row["id"], "message": f"{row['label']}: {row['status']}",
                         "requirement": row})
