# -*- coding: utf-8 -*-
"""对当前打开的阀体2-分层重建 截图（PrintWindow，可抓被遮挡窗口）。临时脚本。"""
import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast  # noqa: E402

OUT = ROOT / "output" / "valve2_layered" / "shots"
OUT.mkdir(parents=True, exist_ok=True)

s = SWSession(visible=True)
target = None
for doc in s.app.GetDocuments() or ():
    d = cast(doc, "IModelDoc2")
    if "阀体2-分层重建" in str(d.GetPathName() or ""):
        target = d
        break
if target is None:
    print("文档未打开")
    sys.exit(1)


def capture(hwnd, path):
    import win32gui
    import win32ui
    from PIL import Image
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    hwndDC = win32gui.GetWindowDC(hwnd)
    mfc = win32ui.CreateDCFromHandle(hwndDC)
    saveDC = mfc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc, w, h)
    saveDC.SelectObject(bmp)
    ok = ctypes.windll.user32.PrintWindow(hwnd, saveDC.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT
    info = bmp.GetInfo()
    img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]),
                           bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    img.save(path)
    win32gui.DeleteObject(bmp.GetHandle())
    saveDC.DeleteDC()
    mfc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hwndDC)
    return ok, img.size


import win32gui

hits = []


def _cb(h, _):
    t = win32gui.GetWindowText(h)
    if "SOLIDWORKS" in t and "SLDPRT" in t and win32gui.IsWindowVisible(h):
        hits.append(h)


win32gui.EnumWindows(_cb, None)
if not hits:
    print("未找到 SW 主窗口")
    sys.exit(1)
hwnd = hits[0]

views = [("*Isometric", 7, "iso"), ("*Front", 1, "front"),
         ("*Right", 4, "right"), ("*Top", 5, "top")]
for name, sid, tag in views:
    target.ShowNamedView2(name, sid)
    target.ViewZoomtofit2()
    time.sleep(0.5)
    ok, size = capture(hwnd, OUT / f"view_{tag}.png")
    print(tag, "ok" if ok else "fail", size)
