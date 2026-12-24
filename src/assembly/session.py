# -*- coding: utf-8 -*-
"""装配体 COM 会话（C3）：新建装配、插零件、配合、爆炸、保存。

配合枚举来自本项目 gen_py 归档的 swconst.tlb 实测值：
  swMateType_e: COINCIDENT=0, CONCENTRIC=1, PARALLEL=3, DISTANCE=5, ANGLE=6
  swMateAlign_e: ALIGNED=0, ANTI_ALIGNED=1, CLOSEST=2
配合方式：按坐标选两个配合参考面（与工程图/切除的坐标选面同源），先选后配。
"""

from __future__ import annotations

import math
from pathlib import Path

from bridge.sw_session import SWSession, cast
from core.units import mm_to_m

MATE_COINCIDENT, MATE_CONCENTRIC, MATE_PARALLEL, MATE_DISTANCE, MATE_ANGLE = 0, 1, 3, 5, 6
ALIGN_ALIGNED, ALIGN_ANTI_ALIGNED, ALIGN_CLOSEST = 0, 1, 2
MATE_TYPE = {"coincident": MATE_COINCIDENT, "concentric": MATE_CONCENTRIC,
             "parallel": MATE_PARALLEL, "distance": MATE_DISTANCE, "angle": MATE_ANGLE}


class AssemblySession:
    def __init__(self, visible: bool = False, *, base_session=None):
        self._base = base_session if base_session is not None else SWSession(visible=visible)
        self.app = self._base.app
        self.model = None
        self.assembly = None
        self.mate_features = []
        active=cast(self.app.ActiveDoc,'IModelDoc2')
        self._original_title=active.GetTitle() if active is not None else None
        self._owned=[]

    def new_assembly(self, template: str | None = None):
        tpl = template or self._base.default_template("assembly")
        self.app.NewDocument(tpl, 0, 0, 0)
        self.model = cast(self.app.ActiveDoc, "IModelDoc2")
        self.assembly = cast(self.app.ActiveDoc, "IAssemblyDoc")
        self.model.GetTitle()          # 可用性自检
        self._owned.append(self.model)
        return self.assembly

    def add_component(self, part_path: str, at_mm=(0.0, 0.0, 0.0)):
        """预加载后只插入一次；异常不切换接口或重复原生调用。"""
        p = str(Path(part_path).resolve())
        existing=self.app.GetOpenDocumentByName(p)
        if existing is None:
            doc_type = 2 if p.lower().endswith(".sldasm") else 1
            open_opts = 67 if doc_type == 2 else 1
            loaded=cast(self.app.OpenDoc6(p,doc_type,open_opts,'',0,0),'IModelDoc2')
            if loaded is None:raise RuntimeError('Cannot load component: '+p)
            self._owned.append(loaded)
        self.app.ActivateDoc2(self.model.GetTitle(),False,0)
        comp = self.assembly.AddComponent4(
            p, "", mm_to_m(at_mm[0]), mm_to_m(at_mm[1]), mm_to_m(at_mm[2]))
        if isinstance(comp, (tuple, list)):
            comp = comp[0]
        if comp is None:
            raise RuntimeError(f"AddComponent4 未返回组件，状态需复核: {p}")
        # AddComponent4 places the bounding-box center, not the model origin.
        # Bind the documented at_mm origin explicitly, before adding mates.
        import pythoncom
        from win32com.client import VARIANT
        component = cast(comp, 'IComponent2')
        was_fixed = bool(component.IsFixed())
        if was_fixed:
            self.clear_selection()
            if not component.Select4(False, None, False):
                raise RuntimeError('COMPONENT_ORIGIN_UNFIX_SELECTION_FAILED')
            self.assembly.UnfixComponent()
            self.clear_selection()
            if component.IsFixed():
                raise RuntimeError('COMPONENT_ORIGIN_UNFIX_NOT_VERIFIED')
        data = [1.,0.,0.,0.,1.,0.,0.,0.,1.] + [mm_to_m(v) for v in at_mm] + [1.,0.,0.,0.]
        utility = cast(self.app.GetMathUtility(), 'IMathUtility')
        component.Transform2 = cast(utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, data)), 'IMathTransform')
        actual = list(cast(component.Transform2, 'IMathTransform').ArrayData)
        if len(actual) != 16 or max(abs(a-b) for a,b in zip(actual,data)) > 1e-9:
            raise RuntimeError('COMPONENT_ORIGIN_TRANSFORM_NOT_VERIFIED')
        if was_fixed and not self.fix_component(component):
            raise RuntimeError('COMPONENT_ORIGIN_FIX_NOT_VERIFIED')
        return component

    def fix_component(self, comp) -> bool:
        self.clear_selection()
        if not cast(comp,'IComponent2').Select4(False,None,False):return False
        self.assembly.FixComponent()
        self.clear_selection()
        return bool(cast(comp,'IComponent2').IsFixed())

    def clear_selection(self):
        cast(self.model, "IModelDoc2").ClearSelection2(True)

    def add_mate(self, kind: str, ent_a, ent_b, flip: bool = False,
                 distance_mm: float | None = None, *, angle_deg: float | None = None):
        """对两个几何实体（geom 选面结果）做配合：先选后配。"""
        mt = MATE_TYPE.get(kind)
        if mt is None:
            raise RuntimeError(f"未知配合类型: {kind!r}")
        if mt == MATE_ANGLE:
            if type(angle_deg) not in (int, float) or not 0 < angle_deg < 180:
                raise ValueError('ANGLE_MATE_REQUIRES_DEGREES_BETWEEN_0_AND_180')
        elif angle_deg is not None:
            raise ValueError('ANGLE_ONLY_VALID_FOR_ANGLE_MATE')
        try:
            self.clear_selection()
            if not cast(ent_a,'IEntity').Select4(False, None):
                raise RuntimeError("配合参考 A 选中失败")
            if not cast(ent_b,'IEntity').Select4(True, None):
                raise RuntimeError("配合参考 B 选中失败")
        except RuntimeError:
            self.clear_selection()
            raise
        d = mm_to_m(distance_mm or 0.0)
        angle = math.radians(angle_deg or 0.0)
        feat = self.assembly.AddMate4(
                mt, ALIGN_CLOSEST, flip, d, d, d,
                0.0, 0.0,          # GearRatio
                angle, 0.0, 0.0,   # Angle 与上下限
                False, False, 0)   # ForPositioningOnly, LockRotation, ErrorStatus
        self.clear_selection()
        if isinstance(feat,(tuple,list)):
            raw,status=feat
            # swAddMateError_NoError=1; 0 means ErrorUnknown in swconst.tlb.
            if status!=1:raise RuntimeError(f'AddMate error status: {status}')
            feat=raw
        if feat is None:
            raise RuntimeError(f"AddMate 失败（{kind}）")
        self.mate_features.append(feat)
        return feat

    def lock_components(self, parent, child):
        """Lock a component to its parent at the current relative transform."""
        self.clear_selection()
        try:
            if not cast(parent, 'IComponent2').Select4(False, None, False):
                raise RuntimeError('Lock parent selection failed')
            if not cast(child, 'IComponent2').Select4(True, None, False):
                raise RuntimeError('Lock child selection failed')
            result = self.assembly.AddMate4(16, ALIGN_CLOSEST, False, 0., 0., 0.,
                0., 0., 0., 0., 0., False, False, 0)
            mate, status = result if isinstance(result, (tuple, list)) else (result, 1)
            if mate is None or status != 1:
                raise RuntimeError('Lock mate failed: '+str(status))
            self.mate_features.append(mate)
            return mate
        finally:
            self.clear_selection()

    def explode(self) -> bool:
        """IAssemblyDoc.CreateExplodedView()（签名实测存在）。
        ⚠ 本机 SW 对部分交互式 API 会假死（见阶段5尺寸教训），该步骤默认关闭、失败不阻断。"""
        try:
            r = self.assembly.CreateExplodedView()
            return bool(r)
        except Exception:
            return False

    def component_count(self) -> int:
        return int(self.assembly.GetComponentCount(True))

    def save(self, path) -> tuple[bool, str]:
        p = str(Path(path).resolve())
        res = self.model.SaveAs4(p, 0, 1, 0, 0)
        ok = bool(res[0]) if isinstance(res, (tuple,list)) else bool(res)
        ok=ok and Path(p).is_file() and Path(p).stat().st_size>0
        return ok, p

    def close(self):
        for doc in reversed(self._owned):
            self.app.CloseDoc(doc.GetTitle())
        self._owned=[]
        if self._original_title:
            self.app.ActivateDoc2(self._original_title,False,0)
