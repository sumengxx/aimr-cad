# -*- coding: utf-8 -*-
"""Create a new standalone flange test; never close existing user documents."""
import argparse
import importlib.util
import json
import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# Optional isolated runtime installed for this verification, not a global install.
runtime = ROOT / "output/p1_runtime/pywin32"
if runtime.is_dir():
    site.addsitedir(str(runtime))
from bridge.sw_session import SWSession
from core import api_functions as api, drawing_requirements, validator, delivery
from parts.valve2 import flange_feature, flange_hole_positions


def main(argv=None):
    parser = argparse.ArgumentParser(description="独立法兰实机检查，不是完整阀体验收")
    parser.add_argument("--out", type=Path, default=ROOT / "output/p1_flange_live")
    args = parser.parse_args(argv)
    session = SWSession(visible=True)
    model = session.new_part()
    feature = flange_feature()
    try:
        made = api.extrude_profile_at(model, feature["plane"], feature["profile"],
                                      feature["depth"], feature["start_offset"], False)
    except RuntimeError:
        diagnostic = importlib.util.spec_from_file_location("diagnose", ROOT / "tools/diagnose_path_live.py")
        module = importlib.util.module_from_spec(diagnostic)
        diagnostic.loader.exec_module(module)
        snapshot = module.snapshot(model)
        snapshot["sw_errors"] = api.collect_sw_errors(model)
        args.out.mkdir(parents=True,exist_ok=True)
        (args.out/"sketch_diagnosis.json").write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(snapshot,ensure_ascii=False,indent=2),flush=True)
        raise
    api.set_feature_name(made, "F1")
    spec = importlib.util.spec_from_file_location("native_valve", ROOT / "tools/build_valve2_native.py")
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    for i,(y,z) in enumerate(flange_hole_positions(),1):
        hole = native.simple_hole_on_face(model, [8,y,z], 9, 6)
        api.set_feature_name(hole, "FH"+str(i))
    api.rebuild(model)
    catalog = drawing_requirements.load_catalog("valve2_drawing19")
    required = [c for c in catalog["checks"] if c["metric"] == "cylinder"]
    expected = [{"feature":c["id"], "index":0, "center_mm":c["center_mm"],
                 "axis":c["axis"], "radii_mm":[c["radius_mm"]]} for c in required]
    plan = {"expected_bodies":1,"expected_dims_mm":[6,72,60],
            "expected_curves": expected, "order":["F1","FH1","FH2","FH3"]}
    val = validator.validate_model(model, {}, plan)
    # Use drawing envelope tolerance, independently of the legacy curved-box tolerance.
    dims,_ = api.read_part_box_m(model)
    dims_mm = [v*1000 for v in dims]
    exact_dims_ok = all(abs(a-b)<=.2 for a,b in zip(dims_mm,[6,72,60]))
    report = delivery.save_delivery(session, "阀体2-法兰实机检查", args.out, val,
                        dims_ok=exact_dims_ok,review_reasons=["独立法兰测试件，不是完整阀体"])
    report.update(validation=val, plan=plan, measured_dims_mm=dims_mm,
                  component_test_passed=bool(val["ok"] and exact_dims_ok and report["save_ok"]),
                  evidence="SolidWorks live component test",sources=catalog["sources"])
    if report["save_ok"]:
        step = Path(report["saved"]).with_suffix(".step")
        if api.export_step(model,step):
            report["step"] = str(step)
    delivery.write_report(report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["component_test_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
