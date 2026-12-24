# -*- coding: utf-8 -*-
"""SolidWorks COM 会话管理 —— 桥接层唯一入口。

复用《阶段0-环境连通结论.md》定案的模式：
- makepy 生成类型库包装（项目本地 gen_py/）；
- 所有 SW 对象经 cast() 强类型化（SW 的 IDispatch 不支持 GetTypeInfo，
  动态绑定无参方法调用会报 DISP_E_MEMBERNOTFOUND）；
- NewDocument 返回值不可靠，统一用 ActiveDoc 获取并自检；
- SaveAs4 的 Errors/Warnings 直接传 int。
"""

import importlib.util
import os
import sys
import time
from pathlib import Path

try:
    from bridge import sw_compat
except ImportError:
    from src.bridge import sw_compat

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GEN_PY_DIR = PROJECT_ROOT / "gen_py"
SW_TLB_LIBID = sw_compat.SW_TLB_LIBID
SW_TLB_MARKER = f"{SW_TLB_LIBID}x0x32x0.py"
DISPATCH_IID = "{00020400-0000-0000-C000-000000000046}"


def discover_sw_tlb() -> str:
    """Locate sldworks.tlb via AIMR_SW_TLB, Windows registry (SW 2020–2025), or standard install paths."""
    return sw_compat.discover_sw_tlb_multiversion()


# 保留模块级常量兼容旧调用方
SW_TLB_SLDWORKS = discover_sw_tlb()

_SWMOD = None
_CAST_FAILS = set()


def _find_tlb_marker(gen_dir: Path) -> Path | None:
    return sw_compat.find_best_gen_py_marker(gen_dir)


def sw_module():
    """导入项目本地 makepy 生成的 sldworks 类型库模块（必要时先生成）。"""
    global _SWMOD
    if _SWMOD is not None:
        return _SWMOD
    import win32com
    GEN_PY_DIR.mkdir(exist_ok=True)
    win32com.__gen_path__ = str(GEN_PY_DIR)
    marker = _find_tlb_marker(GEN_PY_DIR)
    if marker is None:
        from win32com.client import makepy
        tlb_path = discover_sw_tlb()
        if not os.path.isfile(tlb_path):
            raise RuntimeError(f"未找到 SolidWorks 类型库: {tlb_path}（可设置 AIMR_SW_TLB 指定 sldworks.tlb 路径）")
        makepy.GenerateFromTypeLibSpec(tlb_path)
        marker = _find_tlb_marker(GEN_PY_DIR)
        if marker is None:
            raise RuntimeError(f"makepy 已执行但未在 {GEN_PY_DIR} 生成 SolidWorks 类型库包装。")
    spec = importlib.util.spec_from_file_location("sw_typelib_sldworks", marker)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sw_typelib_sldworks"] = mod
    spec.loader.exec_module(mod)
    _SWMOD = mod
    return mod


def cast(obj, iface: str):
    """把动态绑定的 COM 对象转换为生成模块中的强类型接口包装。"""
    if isinstance(obj, (tuple, list)):
        # 部分 SW 方法在动态模式下回 (对象, ...) 元组
        obj = obj[0] if obj else None
    if obj is None:
        return None
    try:
        mod = sw_module()
        cls = getattr(mod, iface, None)
        if cls is None:
            raise AttributeError(f"生成模块中没有接口 {iface}")
        from win32com.client import Dispatch
        o = obj if hasattr(obj, "_oleobj_") else Dispatch(obj)
        ole = o._oleobj_
        try:
            ole = ole.QueryInterface(str(cls.CLSID))
        except Exception:
            pass
        try:
            if not hasattr(ole, "InvokeTypes"):
                ole = ole.QueryInterface(DISPATCH_IID)
        except Exception:
            pass
        return cls(ole)
    except Exception as exc:
        if iface not in _CAST_FAILS:
            _CAST_FAILS.add(iface)
            print(f"[cast警告] {iface} 强类型转换失败（回退动态绑定）: {exc}")
        return obj


class SWSession:
    """一次建模任务的 SolidWorks 会话（自动接管已开实例）。"""

    def __init__(self, visible: bool = True, *, app=None):
        t0 = time.time()
        if app is None:
            from win32com.client import Dispatch
            app = Dispatch("SldWorks.Application")
        self.app = cast(app, "ISldWorks")
        self.visible = bool(visible)
        try:
            self.app.Visible = self.visible
        except Exception:
            pass
        time.sleep(1)
        self.model = None
        print(f"[SWSession] 连接成功（{time.time() - t0:.1f}s）")

    @classmethod
    def attach_existing(cls, expected_native_pid: int, visible: bool = True):
        """Bind a known running instance; never launch a replacement process."""
        if type(expected_native_pid) is not int or expected_native_pid <= 0:
            raise ValueError('NATIVE_PID_REQUIRED')
        from win32com.client import GetActiveObject
        app = cast(GetActiveObject('SldWorks.Application'), 'ISldWorks')
        actual_pid = app.GetProcessID()
        if type(actual_pid) is not int or actual_pid != expected_native_pid:
            raise RuntimeError('NATIVE_PID_MISMATCH')
        return cls(visible=visible, app=app)

    # ---------- 模板 ----------
    def default_template(self, kind: str = "part") -> str:
        pref = {"part": 8, "assembly": 9, "drawing": 10}[kind]  # swUserPreferenceStringValue_e
        try:
            tpl = self.app.GetUserPreferenceStringValue(pref) or ""
            if tpl and os.path.isfile(tpl):
                return tpl
        except Exception:
            pass
        ext = {"part": "*.prtdot", "assembly": "*.asmdot", "drawing": "*.drwdot"}[kind]
        roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData"))]
        appdata = os.environ.get("APPDATA")
        if appdata:
            roots.append(Path(appdata))
        found = []
        for root in roots:
            for base in (root / "SolidWorks", root / "SOLIDWORKS"):
                if base.is_dir():
                    found += list(base.rglob(ext.replace("*.", "*.")))
        if not found:
            raise RuntimeError("未找到任何默认模板，请检查 SW 工具→选项→默认模板")

        def rank(p: Path):
            n = p.name.lower()
            for key in ("part", "零件", "gb", "template", "装配", "工程图"):
                if key in n:
                    return 0
            return 1

        found.sort(key=lambda p: (rank(p), len(str(p))))
        chosen = str(found[0])
        try:
            self.app.SetUserPreferenceStringValue(pref, chosen)
        except Exception:
            pass
        return chosen

    # ---------- 文档 ----------
    def require_active_document(self, expected):
        """Compare the live document identity before an owned CAD operation."""
        import pythoncom

        active = self.app.ActiveDoc
        if active is None or expected is None:
            raise RuntimeError("TARGET_DOCUMENT_MISMATCH")
        active_id = active._oleobj_.QueryInterface(pythoncom.IID_IUnknown)
        expected_id = expected._oleobj_.QueryInterface(pythoncom.IID_IUnknown)
        if active_id != expected_id:
            raise RuntimeError("TARGET_DOCUMENT_MISMATCH")

    def new_owned_part(self):
        """Bind the document returned by NewDocument, with no implicit retries."""
        if self.model is not None or self.app.GetDocuments() or self.app.ActiveDoc is not None:
            raise RuntimeError("IDLE_SESSION_REQUIRED")
        created = self.app.NewDocument(self.default_template("part"), 0, 0, 0)
        if created is None:
            raise RuntimeError("NATIVE_NEW_DOCUMENT_FAILED")
        self.model = cast(created, "IModelDoc2")
        self.require_active_document(self.model)
        return self.model

    def new_part(self, template: str = None):
        # 同一会话上一次的文档先关掉，避免 SolidWorks 窗口越开越多
        if self.model is not None:
            self.close_current()
        tpl = template or self.default_template("part")
        last_exc = None
        for attempt in range(1, 4):
            try:
                self.app.NewDocument(tpl, 0, 0, 0)
                self.model = cast(self.app.ActiveDoc, "IModelDoc2")
                self.model.GetTitle()  # 成员可用性自检
                print(f"[SWSession] 新建零件成功: {tpl}")
                return self.model
            except Exception as exc:
                last_exc = exc
                time.sleep(3)
        raise RuntimeError(f"NewDocument 失败（模板 {tpl}）: {last_exc}")

    def save_as(self, path) -> bool:
        if self.model is None:
            raise RuntimeError("没有可保存的文档")
        # 同名文件可能被上一次运行留下的窗口占用 → SaveAs4 静默失败。
        # 先关掉那个旧文档，再保存。
        try:
            old = self.app.GetOpenDocumentByName(str(path))
            if isinstance(old, (tuple, list)):     # 动态包装偶尔回元组
                old = old[0] if old else None
            if old is not None:
                old_doc = cast(old, "IModelDoc2")
                cur_title = ""
                try:
                    cur_title = str(cast(self.model, "IModelDoc2").GetTitle())
                except Exception:
                    pass
                if old_doc.GetTitle() != cur_title:      # 别把当前文档关了
                    self.app.CloseDoc(old_doc.GetTitle())
        except Exception:
            pass
        res = self.model.SaveAs4(str(path), 0, 1, 0, 0)
        if isinstance(res, tuple):
            return bool(res[0]) if res[0] is not None else True
        return True if res is None else bool(res)

    def close_current(self):
        if self.model is None:
            return
        try:
            self.app.CloseDoc(self.model.GetTitle())
        except Exception:
            pass
        self.model = None

    def documents(self) -> list:
        try:
            return list(self.app.GetDocuments() or ())
        except Exception:
            return []

    def close_blank_documents(self) -> int:
        """关闭所有没有保存路径的空白零件（本工具/调试留下的窗口）。"""
        n = 0
        for doc in self.documents():
            try:
                d = cast(doc, "IModelDoc2")
                if not str(d.GetPathName() or ""):
                    self.app.CloseDoc(d.GetTitle())
                    n += 1
            except Exception:
                continue
        return n

    def close_documents_matching(self, substr: str) -> int:
        """关闭路径里包含 substr 的文档（例如某个输出目录下的旧结果）。"""
        s = str(substr or "").lower()
        if not s:
            return 0
        n = 0
        for doc in self.documents():
            try:
                d = cast(doc, "IModelDoc2")
                if s in str(d.GetPathName() or "").lower():
                    self.app.CloseDoc(d.GetTitle())
                    n += 1
            except Exception:
                continue
        return n

    def close(self):
        """仅关闭本次文档；不强制退出 SolidWorks（尊重已开实例）。"""
        self.close_current()
