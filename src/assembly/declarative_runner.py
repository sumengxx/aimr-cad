# -*- coding: utf-8 -*-
"""Unified SolidWorks declarative assembly, portable-reopen, and multi-pose motion runner (Step 2).

Built on Step 1 shared modules (`fast_face_selector`, `AssemblySession` with `.SLDASM` preload)
and Step 2 `kinematic_schema` + `interference_triage`:
- Pre-CAD validation & dimension-chain closure gate before touching SolidWorks.
- Rigid subassembly build -> top assembly placement -> fast bbox-culled face mating -> zero-pose check.
- Independent portable directory copy (`independent_reopen/`) -> read-only reopen -> strict portable
  reference audit -> multi-pose kinematic sweep (with follower pre-seeding to prevent Newton solver
  driver pull-back) -> interference triage.
- Guaranteed cleanup of owned COM documents in `finally:` blocks so `native_session_guard` stays clean.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import site
import traceback
from typing import Any

from assembly.fast_face_selector import select_face_fast
from assembly.interference_triage import (
    audit_interference_against_baseline,
    audit_portable_references,
    classify_interferences,
    normalize_pair_key,
)
from assembly.kinematic_schema import validate_kinematic_spec
from assembly.session import AssemblySession
from core import native_session_guard, workflow_runner as w


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _close_all_docs(app) -> None:
    _close_documents(app)


def _close_package_docs(app, *roots) -> None:
    _close_documents(app, tuple(root.resolve() for root in roots))


def _close_documents(app, roots: tuple[Path, ...] | None = None) -> None:
    from bridge.sw_session import cast

    attempted = set()
    previous = set()
    while True:
        matches = {}
        for raw in app.GetDocuments() or ():
            doc = cast(raw, "IModelDoc2")
            if doc is None:
                continue
            name = doc.GetPathName() if roots is not None else None
            if roots is not None:
                path = Path(name).resolve() if name else None
                if path is None or not any(path.is_relative_to(root) for root in roots):
                    continue
            title = doc.GetTitle()
            matches[name or title] = title
        if not matches:
            return
        if previous - matches.keys():
            attempted.clear()
        previous = set(matches)
        key = next((name for name in matches if name not in attempted), None)
        if key is None:
            raise RuntimeError(f"SolidWorks did not close documents: {', '.join(matches)}")
        # A referenced part may stay open until its parent closes. Re-read the
        # document list after each attempt because closing a parent can close its parts.
        app.CloseDoc(matches[key])
        attempted.add(key)


def _math_transform(app, data: list[float]):
    import pythoncom
    from win32com.client import VARIANT
    from bridge.sw_session import cast

    util = cast(app.GetMathUtility(), "IMathUtility")
    return cast(util.CreateTransform(VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, data)), "IMathTransform")


def _comp_pose(comp) -> list[float]:
    from bridge.sw_session import cast
    return list(cast(comp.Transform2, "IMathTransform").ArrayData)


def _mate_status(model) -> tuple[int, list[dict]]:
    from bridge.sw_session import cast
    feat = cast(model.FirstFeature(), "IFeature")
    total, bad = 0, []
    while feat is not None:
        if feat.GetTypeName2() == "MateGroup":
            sub = cast(feat.GetFirstSubFeature(), "IFeature")
            while sub is not None:
                err = sub.GetErrorCode2(False)
                if isinstance(err, tuple):
                    err = err[0]
                total += 1
                if int(err) != 0:
                    bad.append({"name": str(sub.Name), "type": str(sub.GetTypeName2()), "error_code": int(err)})
                sub = cast(sub.GetNextSubFeature(), "IFeature")
        feat = cast(feat.GetNextFeature(), "IFeature")
    return total, bad


def _scan_interferences(model, *, strict=False) -> dict:
    from bridge.sw_session import cast
    mgr = cast(cast(model, "IAssemblyDoc").InterferenceDetectionManager, "IInterferenceDetectionMgr")
    raw_pairs = []
    try:
        mgr.TreatCoincidenceAsInterference = False
        mgr.TreatSubAssembliesAsComponents = False
        mgr.IgnoreHiddenBodies = False
        if strict:
            mgr.IncludeMultibodyPartInterferences = True
        for raw in mgr.GetInterferences() or ():
            item = cast(raw, "IInterference")
            names = [str(cast(c, "IComponent2").Name2) for c in (item.Components or ())]
            if strict and (len(names) != 2 or item.IsPossibleInterference):
                raise RuntimeError(f"Unresolved interference at {names}")
            if len(names) == 2:
                raw_pairs.append((names[0], names[1], float(item.Volume) * 1e9))
        if strict and mgr.GetInterferenceCount() != len(raw_pairs):
            raise RuntimeError("Incomplete native interference scan")
    finally:
        mgr.Done()
    return classify_interferences(raw_pairs)


def _thread_pairs(spec, alias_to_instance):
    return {normalize_pair_key(alias_to_instance[row["a"]], alias_to_instance[row["b"]]): row["expected_mm3"]
            for row in spec.get("nominal_thread_overlaps", ())}


def stage_portable_package(norm_spec: dict[str, Any], package_dir: Path) -> dict[str, str]:
    """Copy all referenced `.SLDPRT` files into `package_dir` and return `{filename: sha256}`."""
    if package_dir.exists():
        shutil.rmtree(package_dir)
    package_dir.mkdir(parents=True)
    hashes: dict[str, str] = {}
    for pfile, src_str in norm_spec["resolved_files"].items():
        dst = package_dir / pfile
        shutil.copyfile(src_str, dst)
        hashes[pfile] = _sha(dst)
    return hashes


def _place_component(session: AssemblySession, path: Path, pose: list[float], *, fixed: bool):
    comp = session.add_component(str(path))
    session.clear_selection()
    if comp.IsFixed():
        if not comp.Select4(False, None, False):
            raise RuntimeError(f"Could not select fixed component {comp.Name2}")
        try:
            session.assembly.UnfixComponent()
        finally:
            session.clear_selection()
        if comp.IsFixed():
            raise RuntimeError(f"Component is still fixed: {comp.Name2}")
    comp.Transform2 = _math_transform(session.app, pose)
    if fixed and not session.fix_component(comp):
        raise RuntimeError(f"Failed to fix component {comp.Name2}")
    return comp


def build_rigid_subassembly(base_session, package_dir: Path, sub_spec: dict[str, Any], *, strict=False) -> dict[str, Any]:
    """Build and save one rigid subassembly inside `package_dir`, returning child alias mapping + SHA."""
    out_path = package_dir / sub_spec["file"]
    sess = AssemblySession(base_session=base_session)
    sess.new_assembly()
    child_map: dict[str, str] = {}
    try:
        for p in sub_spec["parts"]:
            comp = _place_component(sess, package_dir / p["file"], p["pose"], fixed=True)
            child_map[p["alias"]] = str(comp.Name2)
        sess.model.EditRebuild3()
        ok, _ = sess.save(out_path)
        if not ok:
            raise RuntimeError(f"Failed to save subassembly {sub_spec['file']}")
        return {"file": sub_spec["file"], "sha256": _sha(out_path), "children": child_map}
    finally:
        sess.close()
        if strict:
            _close_package_docs(base_session.app, package_dir)
        else:
            _close_all_docs(base_session.app)


def assemble_and_mate(
    base_session,
    package_dir: Path,
    norm_spec: dict[str, Any],
    *,
    baseline_cross_pairs: tuple[str, ...] = (),
    allow_intra_group: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Build subassemblies, assemble top-level model, apply mates via `select_face_fast`, and check zero pose."""
    from bridge.sw_session import cast

    sub_records: dict[str, dict] = {}
    for sub in norm_spec["subassemblies"]:
        sub_records[sub["alias"]] = build_rigid_subassembly(base_session, package_dir, sub, strict=True) if strict else (
            build_rigid_subassembly(base_session, package_dir, sub))

    top_path = package_dir / norm_spec["top_assembly"]
    sess = AssemblySession(base_session=base_session)
    sess.new_assembly()
    alias_to_instance: dict[str, str] = {}
    try:
        for sub in norm_spec["subassemblies"]:
            comp = _place_component(sess, package_dir / sub["file"], sub["pose"], fixed=sub["fixed"])
            alias_to_instance[sub["alias"]] = str(comp.Name2)
            for alias, instance in sub_records[sub["alias"]]["children"].items():
                alias_to_instance[f"{sub['alias']}/{alias}"] = f"{comp.Name2}/{instance}"
        for tp in norm_spec["top_parts"]:
            comp = _place_component(sess, package_dir / tp["file"], tp["pose"], fixed=tp["fixed"])
            alias_to_instance[tp["alias"]] = str(comp.Name2)

        by_name = {
            str(cast(c, "IComponent2").Name2): cast(c, "IComponent2")
            for c in (sess.assembly.GetComponents(False) or ())
        }

        for m in norm_spec["mates"]:
            def pick(ref):
                c = by_name[alias_to_instance[ref["component"]]]
                return select_face_fast(
                    c,
                    ref["kind"],
                    origin_mm=ref.get("origin_mm"),
                    axis=ref.get("axis"),
                    radius_mm=ref.get("radius_mm"),
                    body_name=ref.get("body_name"),
                    tol_mm=float(ref.get("tol_mm", 0.02)),
                    early_exit=bool(ref.get("early_exit", True)),
                )

            sess.add_mate(
                m["type"],
                pick(m["a"]),
                pick(m["b"]),
                flip=m["flip"],
                distance_mm=m.get("distance_mm"),
                angle_deg=m.get("angle_deg"),
            )

        sess.model.EditRebuild3()
        m_total, m_bad = _mate_status(sess.model)
        if m_bad or m_total != len(norm_spec["mates"]):
            raise RuntimeError(f"Mate verification failed: total={m_total}, expected={len(norm_spec['mates'])}, bad={m_bad}")

        raw_inf = _scan_interferences(sess.model, strict=True) if strict else _scan_interferences(sess.model)
        inf_audit = audit_interference_against_baseline(
            raw_inf, baseline_cross_pairs=baseline_cross_pairs, allow_intra_group=allow_intra_group,
            nominal_thread_pairs=_thread_pairs(norm_spec, alias_to_instance),
        )
        if not inf_audit["passed"]:
            raise RuntimeError(f"Zero-pose interference audit failed: {inf_audit}")

        ok, _ = sess.save(top_path)
        if not ok:
            raise RuntimeError(f"Failed to save top assembly {top_path.name}")
        stl_exported = None
        try:
            from core import api_functions as _api
            stl_out = (package_dir.parent / "assembly.stl").resolve()
            if stl_out.exists():
                stl_out.unlink()
            prev_one = None
            try:
                prev_one = base_session.app.GetUserPreferenceToggle(72)  # swSTLComponentsIntoOneFile
                base_session.app.SetUserPreferenceToggle(72, True)
            except Exception:
                prev_one = None
            try:
                if _api.export_stl(sess.model, stl_out) and stl_out.is_file() and stl_out.stat().st_size > 84:
                    stl_exported = str(stl_out)
            finally:
                if prev_one is not None:
                    try:
                        base_session.app.SetUserPreferenceToggle(72, prev_one)
                    except Exception:
                        pass
        except Exception:
            stl_exported = None
        return {
            "top_assembly": top_path.name,
            "top_assembly_sha256": _sha(top_path),
            "subassemblies": sub_records,
            "alias_to_instance": alias_to_instance,
            "mate_count": m_total,
            "zero_pose_interference": inf_audit,
            "assembly_stl": stl_exported,
        }
    finally:
        sess.close()
        if strict:
            _close_package_docs(base_session.app, package_dir)
        else:
            _close_all_docs(base_session.app)


def verify_portable_motion(
    base_session,
    package_dir: Path,
    independent_dir: Path,
    norm_spec: dict[str, Any],
    alias_to_instance: dict[str, str],
    *,
    baseline_cross_pairs: tuple[str, ...] = (),
    allow_intra_group: bool = False,
    driver_only: bool = False,
    on_sample=None,
) -> dict[str, Any]:
    """Copy package to independent directory, reopen read-only, audit portable refs, and sweep motion poses."""
    from bridge.sw_session import cast

    if independent_dir.exists():
        shutil.rmtree(independent_dir)
    shutil.copytree(package_dir, independent_dir)

    target = (independent_dir / norm_spec["top_assembly"]).resolve()
    model = cast(base_session.app.OpenDoc6(str(target), 2, 67, "", 0, 0), "IModelDoc2")
    if model is None or not model.IsOpenedReadOnly():
        raise RuntimeError(f"Independent read-only reopen failed: {target}")
    try:
        base_session.model = model
        base_session.require_active_document(model)
        asm = cast(model, "IAssemblyDoc")
        all_comps = [cast(c, "IComponent2") for c in (asm.GetComponents(False) or ())]
        by_name = {str(c.Name2): c for c in all_comps}

        expected_total = len(norm_spec["subassemblies"]) + norm_spec["total_leaf_instances"]
        ref_audit = audit_portable_references(
            [(c.Name2, c.GetPathName()) for c in all_comps],
            independent_dir,
            expected_instance_count=expected_total,
        )
        if not ref_audit["passed"]:
            raise RuntimeError(f"Portable reference audit failed: {ref_audit}")

        native_solids = None
        reopened_interference = None
        reopened_mate_count = None
        thread_pairs = _thread_pairs(norm_spec, alias_to_instance)
        if driver_only:
            reopened_mate_count, bad_mates = _mate_status(model)
            if bad_mates or reopened_mate_count != len(norm_spec["mates"]):
                raise RuntimeError(f"Portable mate verification failed: total={reopened_mate_count}, "
                                   f"expected={len(norm_spec['mates'])}, bad={bad_mates}")
            native_solids = _check_reopened_parts(all_comps)
            for item in [*norm_spec["subassemblies"], *norm_spec["top_parts"]]:
                comp = by_name[alias_to_instance[item["alias"]]]
                actual = _comp_pose(comp)
                angle_error, position_error = _pose_errors(actual, item["pose"])
                if bool(comp.IsFixed()) != item["fixed"] or angle_error > 1e-4 or position_error > .02:
                    raise RuntimeError(f"Portable zero pose changed: {item['alias']}")
            reopened_interference = audit_interference_against_baseline(
                _scan_interferences(model, strict=True), baseline_cross_pairs=baseline_cross_pairs,
                allow_intra_group=allow_intra_group, nominal_thread_pairs=thread_pairs)
            if not reopened_interference["passed"]:
                raise RuntimeError(f"Portable zero-pose interference audit failed: {reopened_interference}")

        samples = []
        for mp in norm_spec["motion_poses"]:
            # Seed followers before solving driver to prevent Newton solver pull-back on multi-body chains
            for alias, tf in mp["targets"].items():
                if not driver_only and alias != mp["driver"]:
                    by_name[alias_to_instance[alias]].Transform2 = _math_transform(base_session.app, tf)
            drv = by_name[alias_to_instance[mp["driver"]]]
            if not drv.SetTransformAndSolve2(_math_transform(base_session.app, mp["targets"][mp["driver"]])):
                raise RuntimeError(f"Native solver rejected pose {mp['label']!r} on driver {mp['driver']!r}")
            model.EditRebuild3()

            m_total, m_bad = _mate_status(model)
            if m_bad or (driver_only and m_total != len(norm_spec["mates"])):
                raise RuntimeError(f"Mate error at pose {mp['label']!r}: {m_bad}")

            max_err = 0.0
            max_position_mm, max_rotation = 0.0, 0.0
            for alias, expected_tf in mp["targets"].items():
                actual_tf = _comp_pose(by_name[alias_to_instance[alias]])
                if driver_only:
                    rotation, position = _pose_errors(actual_tf, expected_tf)
                    max_rotation = max(max_rotation, rotation)
                    max_position_mm = max(max_position_mm, position)
                err = max(abs(a - b) for a, b in zip(actual_tf, expected_tf))
                if err > max_err:
                    max_err = err
            if driver_only:
                if max_rotation > mp["pose_tol"] or max_position_mm > mp["position_tol_mm"]:
                    raise RuntimeError(f"Driven pose {mp['label']!r} out of tolerance: "
                                       f"{max_position_mm:.6g} mm, rotation matrix {max_rotation:.6g}")
            elif max_err > mp["pose_tol"]:
                raise RuntimeError(f"Pose error exceeded tol at {mp['label']!r}: {max_err} > {mp['pose_tol']}")

            inf_res = None
            if mp["check_interference"]:
                inf_res = audit_interference_against_baseline(
                    _scan_interferences(model, strict=True) if driver_only else _scan_interferences(model),
                    baseline_cross_pairs=baseline_cross_pairs,
                    allow_intra_group=allow_intra_group,
                    nominal_thread_pairs=thread_pairs,
                )
                if not inf_res["passed"]:
                    raise RuntimeError(f"Motion interference failed at {mp['label']!r}: {inf_res}")

            sample = {
                "label": mp["label"],
                "max_pose_error": round(max_err, 9),
                "mate_errors": 0,
                "interference": inf_res,
            }
            if driver_only:
                sample.update(max_position_error_mm=max_position_mm, max_rotation_matrix_error=max_rotation,
                              driver=mp["driver"], observed_aliases=list(mp["targets"]))
            samples.append(sample)
            if on_sample:
                on_sample(sample)

        return {"portable_references": ref_audit, "motion_samples": samples, "verified_part_files": native_solids,
                "zero_pose_interference": reopened_interference,
                "reopened_mate_count": reopened_mate_count,
                "drive_mode": "driver_only" if driver_only else "seeded_pose"}
    finally:
        if driver_only:
            _close_package_docs(base_session.app, independent_dir)
        else:
            _close_all_docs(base_session.app)


def _pose_errors(actual, expected):
    import math

    return max(abs(a - b) for a, b in zip(actual[:9], expected[:9])), math.dist(actual[9:12], expected[9:12]) * 1000


def _check_reopened_parts(components):
    from bridge.sw_session import cast

    count = 0
    seen = set()
    for component in components:
        path = Path(component.GetPathName()).resolve()
        if path.suffix.lower() != ".sldprt" or path in seen:
            continue
        part = cast(component.GetModelDoc2(), "IPartDoc")
        bodies = part.GetBodies2(0, False) if part is not None else None
        if not bodies or any(cast(body, "IBody2").Check2() != 0 for body in bodies):
            raise RuntimeError(f"Invalid reopened solid: {path.name}")
        seen.add(path)
        count += 1
    return count


def run_declarative_assembly(
    spec: dict[str, Any],
    out_dir: Path | str,
    *,
    native_pid: int,
    source_dirs: list[Path | str],
    baseline_cross_pairs: tuple[str, ...] = (),
    allow_intra_group: bool = False,
    driver_only: bool = False,
    extra_inputs=(),
    draw_assembly: bool = False,
    drawing_paper: str = "A3",
) -> dict[str, Any]:
    """Guarded public entry point for Step 2 declarative assembly + portable motion verification."""
    site.addsitedir(str(w.ROOT / "output/p1_runtime/pywin32"))
    import pythoncom

    norm = validate_kinematic_spec(spec, source_dirs=source_dirs, check_files=True)
    out = Path(out_dir).resolve()
    pkg = out / "package"
    indep = out / "independent_reopen"
    report = out / "DECLARATIVE_ASSEMBLY_RECORD.json"
    part_hashes = stage_portable_package(norm, pkg)

    inputs = [Path(p) for p in norm["resolved_files"].values()] + list(extra_inputs)
    state: dict[str, Any] = {
        "completed": False,
        "name": norm["name"],
        "stackup_checks": norm["stackup_checks"],
        "staged_parts_sha256": part_hashes,
    }
    pythoncom.CoInitialize()
    try:
        try:
            ctx = native_session_guard.session(
                native_pid, inputs=inputs, instruction={"operation": "declarative_assembly", "name": norm["name"]}
            )
            with ctx as (base, receipt):
                state["session_receipt"] = str(receipt)
                try:
                    strict_options = {"strict": True} if driver_only else {}
                    built = assemble_and_mate(
                        base, pkg, norm,
                        baseline_cross_pairs=baseline_cross_pairs,
                        allow_intra_group=allow_intra_group,
                        **strict_options,
                    )
                    state["build"] = built
                    w.atomic(report, state)
                    cad_hashes = {path.name: w.sha(path) for path in pkg.iterdir()
                                  if path.suffix.lower() in (".sldprt", ".sldasm")} if driver_only else {}
                    def sample_finished(sample):
                        state.setdefault("completed_motion_samples", []).append(sample)
                        w.atomic(report, state)

                    motion_options = {"driver_only": True, "on_sample": sample_finished} if driver_only else {}
                    verified = verify_portable_motion(
                        base, pkg, indep, norm, built["alias_to_instance"],
                        baseline_cross_pairs=baseline_cross_pairs,
                        allow_intra_group=allow_intra_group,
                        **motion_options,
                    )
                    if any(w.sha(folder / name) != digest for name, digest in cad_hashes.items()
                           for folder in (pkg, indep)):
                        raise RuntimeError("Assembly or referenced parts changed on read-only reopen")
                    state["portable_verification"] = verified
                    stl_src = built.get("assembly_stl")
                    if stl_src and Path(stl_src).is_file():
                        try:
                            from core import stl_views
                            views_out = pkg / "assembly_views.png"
                            vmeta = stl_views.render_four_view_sheet(
                                Path(stl_src), views_out, title=f"{norm['name']} · 总装四视图"
                            )
                            state["assembly_views"] = {
                                "file": views_out.name,
                                "sha256": _sha(views_out),
                                "dims_mm": vmeta.get("dims_mm"),
                                "triangles": vmeta.get("triangles"),
                            }
                            w.atomic(report, state)
                        except Exception as vexc:
                            state["assembly_views_warning"] = f"总装四视图渲染跳过：{vexc}"
                    if draw_assembly:
                        from assembly import drawing as asm_drawing
                        paper = str(drawing_paper or "A3").upper()
                        if paper not in ("A3", "A4"):
                            paper = "A3"
                        drawing_instr = {
                            "name": "assembly",
                            "drawing": {"part_name": norm["name"], "bom": True},
                            "components": [{"name": Path(p).stem} for p in norm["resolved_files"].values()],
                        }
                        drw_res = asm_drawing.make_drawing(
                            str(pkg / norm["top_assembly"]),
                            drawing_instr,
                            paper=paper,
                            out_dir=pkg,
                            visible=True,
                            base_session=base,
                        )
                        drw_path = pkg / "assembly.slddrw"
                        pdf_path = pkg / "assembly.pdf"
                        if not drw_res.get("ok") or not drw_path.is_file() or drw_path.stat().st_size == 0:
                            raise RuntimeError(f"Assembly engineering drawing export failed: {drw_res}")
                        drw_res["slddrw_sha256"] = _sha(drw_path)
                        if pdf_path.is_file() and pdf_path.stat().st_size > 0:
                            drw_res["pdf_sha256"] = _sha(pdf_path)
                        else:
                            drw_res["pdf_sha256"] = None
                            drw_res["pdf_warning"] = (
                                "SolidWorks PDF 出版程序未生成 PDF 文件（原生 SLDDRW 及 BOM 明细栏已完整保存，可在 SolidWorks 中直接另存为 PDF）。"
                            )
                        state["assembly_drawing"] = drw_res
                        w.atomic(report, state)
                except Exception:
                    state["error"] = traceback.format_exc()
                finally:
                    if driver_only:
                        _close_package_docs(base.app, pkg, indep)
                    else:
                        _close_all_docs(base.app)
        except Exception:
            state["error"] = traceback.format_exc()
            raise
        state["completed"] = "error" not in state
    finally:
        pythoncom.CoUninitialize()
        w.atomic(report, state)
    if not state["completed"]:
        raise RuntimeError(f"Declarative assembly '{norm['name']}' failed; inspect {report}")
    return state
