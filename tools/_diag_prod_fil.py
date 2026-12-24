# -*- coding: utf-8 -*-
"""在生产件（全特征）上手工复现 FIL1：定位与诊断环境的差异。临时脚本。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast  # noqa: E402
from core import api_functions as api          # noqa: E402
from core.builder import _edges_on_profile_at_z  # noqa: E402
from core.builder import build                 # noqa: E402
from core.units import mm_to_m                 # noqa: E402

# 1) 按生产指令建模（去掉 FIL1）
instr = json.loads((ROOT / "竞赛图纸" / "阀体2指令v2分层.json").read_text(encoding="utf-8"))
instr["features"] = [f for f in instr["features"] if f.get("id") != "FIL1"]
OUT = ROOT / "output" / "valve2_layered"
rep = build(instr, out_dir=OUT, visible=True)
print("build ok:", rep.get("ok"), "bodies:", rep.get("bodies"))

# 2) 附打开的文档
s = SWSession(visible=True)
model = None
for doc in s.app.GetDocuments() or ():
    d = cast(doc, "IModelDoc2")
    if "阀体2-分层重建" in str(d.GetPathName() or ""):
        model = d
        break
if model is None:
    print("文档未找到")
    sys.exit(1)

# 3) 找 z=25 的边
raw = api.find_edges_at_z(model, 25.0)
print("find_edges_at_z(25) 原始边数:", len(raw))
edges = _edges_on_profile_at_z(raw, {"type": "circle", "cx": 28, "cy": 0, "r": 14})
print("过滤后边数:", len(edges))
for i, e in enumerate(edges):
    try:
        curve = cast(cast(e, "IEdge").GetCurve(), "ICurve")
        kind = "circle" if curve.IsCircle() else ("line" if curve.IsLine() else "other")
        print(f"  edge{i}: {kind}")
    except Exception as e:
        print(f"  edge{i}: 读取失败 {e}")

# 4) 选中并尝试 FeatureFillet3 VARIANT
api.clear_selection(model)
for i, e in enumerate(edges):
    ok = cast(e, "IEntity").Select4(i > 0, None)
    print(f"Select4[{i}]:", ok)

from win32com.client import VARIANT  # noqa: E402
import pythoncom  # noqa: E402

radii = [mm_to_m(2.5)] * len(edges)
fm = cast(model.FeatureManager, "IFeatureManager")
feat = fm.FeatureFillet3(0, mm_to_m(2.5), mm_to_m(2.5), 0, 0, 0, 0,
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, radii),
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []),
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []),
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []),
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []),
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []),
                         VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []))
print("FeatureFillet3 ->", feat)
if feat is not None:
    api.rebuild(model)
    print("体积 mm³:", round(api.volume_m3(model) * 1e9, 1))
