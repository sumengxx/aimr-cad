# -*- coding: utf-8 -*-
"""建模块照扫描：薄片面（sliver face）检测。

楔形缝/近相切交接在实机上表现为**面积极小的细长薄片面**，不改变实体数、
几乎不改变包围盒，体积偏差也在容差内 —— 现有的三道事后检查全部漏过。
这里用 COM 直接枚举实体面，把面积低于阈值的薄片面数写进建模报告，
作为"先埋后接 + 近相切拦截"两道事前防线的兜底。

只依赖 `bridge.sw_session.cast`，无 SolidWorks 时（离线测试）返回
`{"available": False, "reason": ...}`，不影响建模主链路。
"""
from __future__ import annotations

try:                                    # sys.path 指向 src/
    from bridge.sw_session import cast
except ImportError:                     # 从项目根 import src...
    from src.bridge.sw_session import cast

# 面积阈值 mm²：0.01 mm² ≈ 100µm × 100µm，正常工艺特征不会这么小
DEFAULT_SLIVER_AREA_MM2 = 0.01


def scan_part(model, sliver_area_mm2: float = DEFAULT_SLIVER_AREA_MM2) -> dict:
    """枚举所有实体的面，统计薄片面。返回 dict，可整体塞进建模报告。"""
    out = {
        "available": False,
        "threshold_mm2": float(sliver_area_mm2),
        "bodies": None,
        "total_faces": None,
        "sliver_faces": 0,
        "curved_faces": 0,
        "min_face_area_mm2": None,
    }
    try:
        part = cast(model, "IPartDoc")
        bodies = part.GetBodies2(0, False)        # swSolidBody = 0
        if bodies is None:
            out["reason"] = "GetBodies2 返回空（可能不是零件文档）"
            return out
        total, sliver, curved, min_area = 0, 0, 0, None
        for body in bodies:
            faces = body.GetFaces()
            if not faces:
                continue
            for face in faces:
                f2 = cast(face, "IFace2")
                area_mm2 = float(f2.GetArea()) * 1e6   # m² → mm²
                total += 1
                if min_area is None or area_mm2 < min_area:
                    min_area = area_mm2
                if area_mm2 < float(sliver_area_mm2):
                    sliver += 1
                try:                              # 曲面面片计数（包围盒近似宽度用）
                    srf = cast(f2.GetSurface(), "ISurface")
                    if (srf.IsCylinder() or srf.IsCone()
                            or srf.IsSphere() or srf.IsTorus()):
                        curved += 1
                except Exception:
                    pass
        out.update(available=True, bodies=len(bodies), total_faces=total,
                   sliver_faces=sliver, curved_faces=curved,
                   min_face_area_mm2=min_area)
    except Exception as exc:                      # noqa: BLE001 - 检查失败不拦建模
        out["reason"] = f"{type(exc).__name__}: {exc}"
    return out
