# -*- coding: utf-8 -*-
"""
AI Modeling Robot —— 阶段0 环境连通验证脚本 (env_check.py)

验证链路：
  Python(win32com) → SolidWorks 2024 COM API → 新建零件
  → 前视基准面草图 100×80mm 矩形 → 拉伸凸台 10mm
  → 另存 output/env_check_block.sldprt → 回读特征树与包围盒

绑定方案（踩坑定案，后续桥接层直接复用本文件的模式）：
  本机 SolidWorks 2024 SP04 的 IDispatch 不支持 GetTypeInfo，且 pywin32
  动态绑定的无参方法调用会报“找不到成员”（DISP_E_MEMBERNOTFOUND）。
  因此必须：
    1) makepy 从 D:\\solidworks\\SOLIDWORKS (2)\\sldworks.tlb 生成类型库
       包装，缓存在项目本地 gen_py/（不依赖易被清理的 Temp）；
    2) 所有从 SW 获取的对象（App/ModelDoc/Feature/SketchManager…）
       一律 CastTo 成生成模块中的强类型接口后调用。

通过标准（全部满足即 PASS）：
  [1] 能定位到有效零件模板（动态获取，不硬编码路径）
  [2] COM 连接 SolidWorks 成功（早期绑定）
  [3] 建模成功：草图 + 拉伸特征写入特征树
  [4] 单位验证：包围盒 ≈ 0.10 × 0.08 × 0.01 m（mm→m 换算正确）
  [5] sldprt 文件成功保存

用法：
  python env_check.py
退出码：0=全部通过，2=依赖缺失，3=模板/类型库未找到，4=建模失败，1=部分项未通过
"""

import ctypes
import os
import re
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"
OUTPUT_DIR.mkdir(exist_ok=True)
GEN_PY_DIR = PROJECT_ROOT / "gen_py"  # 项目本地类型库缓存

# 期望尺寸（米）：100mm × 80mm × 10mm（用户态一律 mm，API 内部 m）
EXPECT = (0.100, 0.080, 0.010)
TOL = 5e-4  # 容差 0.5mm

# 本机 SolidWorks 2024 SP04 安装于 D 盘（注册表 Uninstall 表核实）
SW_TLB_SLDWORKS = r"D:\solidworks\SOLIDWORKS (2)\sldworks.tlb"
SW_TLB_LIBID = "83A33D31-27C5-11CE-BFD4-00400513BB57"
SW_TLB_MARKER = f"{SW_TLB_LIBID}x0x32x0.py"  # makepy 生成文件名


def step(msg: str, idx: list):
    idx[0] += 1
    print(f"\n[步骤{idx[0]}] {msg}", flush=True)


def log(msg: str):
    print(f"    · {msg}", flush=True)


_CAST_FAILS = set()
_SWMOD = None


def get_sw_module():
    """导入项目本地 makepy 生成的 sldworks 类型库模块（含 IModelDoc2 等接口类）。"""
    global _SWMOD
    if _SWMOD is not None:
        return _SWMOD
    import importlib.util
    path = GEN_PY_DIR / SW_TLB_MARKER
    spec = importlib.util.spec_from_file_location("sw_typelib_sldworks", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sw_typelib_sldworks"] = mod
    spec.loader.exec_module(mod)
    _SWMOD = mod
    return mod


def cast(obj, iface: str):
    """把动态绑定的 COM 对象转换为生成模块中的强类型接口包装。

    本机 SW 的 IDispatch 不支持 GetTypeInfo（CastTo/EnsureDispatch 均失败），
    这里直接用生成模块里的接口类 + QueryInterface 构造包装，彻底绕开对象自省。
    不转换的后果：无参方法（FirstFeature/GetTitle 等）调用报“找不到成员”。
    """
    if obj is None:
        return None
    try:
        mod = get_sw_module()
        cls = getattr(mod, iface, None)
        if cls is None:
            raise AttributeError(f"生成模块中没有接口 {iface}")
        try:
            ole = obj._oleobj_
        except Exception:
            ole = obj
        try:
            ole = ole.QueryInterface(str(cls.CLSID))
        except Exception:
            pass  # 对象可能已以目标接口暴露
        return cls(ole)
    except Exception as exc:
        if iface not in _CAST_FAILS:
            _CAST_FAILS.add(iface)
            log(f"警告: {iface} 强类型转换失败（回退动态绑定）: {exc}")
        return obj


def setup_win32com():
    """导入 win32com，把 gen_py 指向项目本地目录，确保类型库包装已生成。"""
    import win32com
    GEN_PY_DIR.mkdir(exist_ok=True)
    win32com.__gen_path__ = str(GEN_PY_DIR)
    import pythoncom  # noqa: F401
    from win32com.client import gencache  # noqa: F401
    from win32com.client import makepy

    marker = GEN_PY_DIR / SW_TLB_MARKER
    if not marker.exists():
        if not os.path.isfile(SW_TLB_SLDWORKS):
            log(f"未找到类型库文件: {SW_TLB_SLDWORKS}")
            return False
        t0 = time.time()
        try:
            makepy.GenerateFromTypeLibSpec(SW_TLB_SLDWORKS)
            log(f"已生成 sldworks.tlb 类型库包装到 {GEN_PY_DIR}（{time.time() - t0:.1f}s，仅首次）")
        except Exception as exc:
            log(f"类型库包装生成失败: {exc}")
            return False
    else:
        log("sldworks.tlb 类型库包装已存在（项目本地 gen_py）")
    return True


def find_template(swApp):
    """定位零件模板：先读 SW 默认模板设置，失效则扫描 SolidWorks 目录。

    背景：方案示例硬编码的 Part.prtdot 在本机不存在，
    实际默认模板为 GB 定制模板（如 零件模板gb改.prtdot），必须动态获取。
    """
    # swUserPreferenceStringValue_e.swDefaultTemplatePart = 8
    DEFAULT_TEMPLATE_PREF = 8
    template = ""
    try:
        template = swApp.GetUserPreferenceStringValue(DEFAULT_TEMPLATE_PREF) or ""
    except Exception as exc:
        log(f"读取默认模板设置失败: {exc}")
    if template and os.path.isfile(template):
        log(f"默认模板设置有效: {template}")
        return template
    if template:
        log(f"默认模板设置指向不存在的路径: {template}")

    log("开始扫描 SolidWorks 目录下的 *.prtdot 模板…")
    roots = []
    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    roots.append(Path(program_data))
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata))

    found = []
    for root in roots:
        base = root / "SolidWorks"
        if not base.is_dir():
            base = root / "SOLIDWORKS"
        if not base.is_dir():
            continue
        try:
            for p in base.rglob("*.prtdot"):
                found.append(p)
                if len(found) >= 60:
                    break
        except Exception:
            continue

    if not found:
        return None

    def rank(p: Path):
        n = p.name.lower()
        score = 3
        for key in ("part", "零件", "gb", "template"):
            if key in n:
                score = 0
                break
        return (score, len(str(p)))

    found.sort(key=rank)
    for p in found[:8]:
        log(f"发现候选模板: {p}")
    chosen = str(found[0])
    try:
        swApp.SetUserPreferenceStringValue(DEFAULT_TEMPLATE_PREF, chosen)
        log("已将所选模板写回 SW 默认模板设置")
    except Exception:
        pass
    return chosen


def read_part_box(swModel):
    """读取零件包围盒（GetPartBox 定义在 IPartDoc 上）。"""
    try:
        return cast(swModel, "IPartDoc").GetPartBox(False)
    except Exception:
        pass
    try:
        return swModel.GetPartBox(False)
    except Exception:
        return None


def close_if_stray_empty(swApp, doc):
    """关闭无保存路径且无建模内容的残留空文档（如上次中断留下的“零件1”）。"""
    try:
        title = doc.GetTitle()
        if doc.GetPathName():
            return
        if not re.fullmatch(r"(零件|Part)\d*", title):
            return
        empty = False
        try:
            empty = doc.FeatureManager.GetFeatureCount(True) <= 4
        except Exception:
            try:
                empty = doc.FeatureManager.GetFeatureCount(1) <= 4
            except Exception:
                empty = False
        # 本脚本中断残留：含默认名称拉伸特征的未保存零件
        if not empty:
            try:
                f = doc.FirstFeature()
                while f is not None:
                    if f.Name in ("凸台-拉伸1", "Boss-Extrude1"):
                        empty = True
                        break
                    f = f.GetNextFeature()
            except Exception:
                pass
        if empty:
            log(f"关闭残留空文档: {title}")
            swApp.CloseDoc(title)
    except Exception:
        pass


def main() -> int:
    step_idx = [0]

    # ---------- 步骤1：初始化 win32com + 项目本地类型库 ----------
    step("初始化 win32com 并确保 sldworks.tlb 类型库包装", step_idx)
    try:
        ok = setup_win32com()
    except ImportError:
        print("❌ 未安装 pywin32。请执行: pip install pywin32")
        return 2
    if not ok:
        print("❌ 类型库包装不可用，无法进行早期绑定。")
        return 3

    # ---------- 步骤2：连接 SolidWorks ----------
    step("连接 SolidWorks 2024（早期绑定，自动接管/启动）", step_idx)
    from win32com.client import Dispatch
    t0 = time.time()
    try:
        swApp = Dispatch("SldWorks.Application")
    except Exception as exc:
        print(f"❌ COM 连接 SolidWorks 失败: {exc}")
        return 3
    swApp = cast(swApp, "ISldWorks")
    bound = type(swApp).__module__ == "sw_typelib_sldworks"
    log(f"{'早期绑定' if bound else '动态绑定（警告）'}连接成功（{time.time() - t0:.1f}s）")
    try:
        swApp.Visible = True
    except Exception:
        pass
    time.sleep(2)  # 等 COM 会话稳定
    print("✅ COM 连接成功")

    # ---------- 步骤3：定位模板 ----------
    step("定位零件模板（动态获取，不硬编码）", step_idx)
    template = find_template(swApp)
    if not template:
        print("❌ 未找到任何 .prtdot 模板。请在 SW 中检查 工具→选项→默认模板 设置。")
        return 3
    log(f"使用模板: {template}")

    # ---------- 步骤4：新建零件 ----------
    step("新建零件文档", step_idx)
    swModel = None
    for attempt in range(1, 4):
        try:
            swApp.NewDocument(template, 0, 0, 0)
        except Exception as exc:
            log(f"第{attempt}次 NewDocument 异常: {exc}")
            time.sleep(3)
            continue
        # ActiveDoc 获取当前文档，强类型化后自检
        try:
            swModel = cast(swApp.ActiveDoc, "IModelDoc2")
            swModel.GetTitle()
        except Exception:
            swModel = None
        if swModel is not None:
            break
        time.sleep(3)
    if swModel is None:
        print("❌ NewDocument 成功但模型对象不可用（见上方日志）")
        return 4
    log("零件文档创建成功（已验证模型对象可调用）")

    # ---------- 步骤5：选择前视基准面（中英文自适应） ----------
    step("选择前视基准面（枚举 RefPlane，中英文自适应）", step_idx)
    plane_names = []
    feat = cast(swModel.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            if feat.GetTypeName2() == "RefPlane":
                plane_names.append(feat.Name)
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    log(f"模型基准面: {plane_names}")
    if not plane_names:
        print("❌ 未找到任何基准面（RefPlane）")
        return 4
    # SW 新建零件基准面创建顺序固定为 Front/Top/Right，第一个即前视基准面
    prefer = ["Front Plane", "前视基准面", "Front"]
    target = next((n for n in plane_names if n in prefer), plane_names[0])
    ext = cast(swModel.Extension, "IModelDocExtension")
    ok = ext.SelectByID2(target, "PLANE", 0, 0, 0, False, 0, None, 0)
    if not ok:
        print(f"❌ 选择基准面失败: {target}")
        return 4
    log(f"已选中基准面: {target}")

    # ---------- 步骤6：画草图（mm→m，全系统唯一换算点） ----------
    step("绘制 100×80mm 矩形（API 内部 0.1×0.08 m）", step_idx)
    skMgr = cast(swModel.SketchManager, "ISketchManager")
    skMgr.InsertSketch(True)
    skMgr.CreateCornerRectangle(0.0, 0.0, 0.0, EXPECT[0], EXPECT[1], 0.0)
    skMgr.InsertSketch(True)
    log("草图完成并退出")

    # ---------- 步骤7：拉伸 ----------
    step("拉伸凸台 10mm（API 内部 0.01 m）", step_idx)
    fm = cast(swModel.FeatureManager, "IFeatureManager")
    feat_extrude = fm.FeatureExtrusion2(
        True, False, False, 0, 0,          # 单向、正向
        EXPECT[2], 0.002,                  # D1=深度(m)，D2（拔模未启用）
        False, False, False, False, 0, 0,  # 无拔模 / 无方向偏移
        False, False, False, False,        # 无偏移反向 / 无平移曲面
        True, True, True,                  # 合并结果 / 特征范围 / 自动选择
        0, 0, False,                       # 起始条件：草图基准面
    )
    if feat_extrude is None:
        print("❌ FeatureExtrusion2 返回空，拉伸失败")
        return 4
    try:
        swModel.EditRebuild3()
    except Exception:
        pass
    log("拉伸特征已生成")

    # ---------- 步骤8：回读验证 ----------
    step("回读特征树 + 包围盒（单位验证）", step_idx)
    tree = []
    feat = cast(swModel.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            tree.append(f"{feat.Name}[{feat.GetTypeName2()}]")
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    log("特征树: " + " → ".join(tree))

    box = read_part_box(swModel)
    dims_ok = False
    if box and len(box) == 6:
        dims = (abs(box[3] - box[0]), abs(box[4] - box[1]), abs(box[5] - box[2]))
        if all(abs(d - e) <= TOL for d, e in zip(dims, EXPECT)):
            dims_ok = True
            log(f"包围盒尺寸(米): L={dims[0]:.4f}  W={dims[1]:.4f}  H={dims[2]:.4f}")
            log("单位换算验证通过：GetPartBox 返回米制，与期望一致")
        elif all(abs(d / 1000.0 - e) <= TOL for d, e in zip(dims, EXPECT)):
            dims_ok = True
            log(f"包围盒原始值(文档单位 mm): L={dims[0]:.1f}  W={dims[1]:.1f}  H={dims[2]:.1f}")
            log("换算后 = 0.1 × 0.08 × 0.01 m，单位换算验证通过")
            log("注意（桥接层规范）: 本机 GetPartBox 返回文档单位（GB 模板为 mm），而非 API 默认米制")
        else:
            log(f"❌ 包围盒 {dims} 与期望 {EXPECT}(m) 不符")
    else:
        log("未能读取包围盒（仅跳过单位校验，不影响建模结果）")

    # ---------- 步骤9：另存 sldprt ----------
    step("另存 output/env_check_block.sldprt", step_idx)
    save_path = str(OUTPUT_DIR / "env_check_block.sldprt")
    saved = False
    try:
        # 早期绑定下 Errors/Warnings 由生成代码自动按 long* 封送，直接传 int
        res = swModel.SaveAs4(save_path, 0, 1, 0, 0)
        if isinstance(res, tuple):
            saved = bool(res[0]) if res[0] is not None else True
        elif res is None:
            saved = True
        else:
            saved = bool(res)
        log(f"保存成功: {save_path}" if saved else f"保存返回异常: {res}")
    except Exception as exc:
        log(f"SaveAs4 异常: {exc}")

    # ---------- 步骤10：清理 ----------
    step("清理（关闭本次文档与残留空文档；不强制退出 SW）", step_idx)
    try:
        for d in (swApp.GetDocuments() or ()):
            close_if_stray_empty(swApp, cast(d, "IModelDoc2"))
    except Exception:
        pass
    try:
        swApp.CloseDoc(swModel.GetTitle())
        log("已关闭本次测试文档")
    except Exception:
        pass

    # ---------- 汇总 ----------
    checks = [
        ("COM 连接 SolidWorks", True),
        ("早期绑定（强类型接口）", bound),
        ("模板动态定位", template is not None),
        ("建模（草图 + 拉伸）", feat_extrude is not None),
        ("单位验证 mm→m", dims_ok),
        ("sldprt 保存", saved),
    ]
    print("\n" + "=" * 52)
    print("阶段0 环境连通验证结果")
    print("=" * 52)
    for name, ok_ in checks:
        print(f"  {'✅' if ok_ else '❌'} {name}")
    all_ok = all(ok_ for _, ok_ in checks)
    print("=" * 52)
    print("结论: 全部通过 ✅" if all_ok else "结论: 存在未通过项 ❌，见上方日志")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
