# -*- coding: utf-8 -*-
"""国标 PDF 下载器（国家标准全文公开系统 openstd.samr.gov.cn，官方免费渠道）。

该站点的「全文下载」需要过一道 4 位图形验证码，因此流程拆成两步、会话用
cookie 文件保持：

    python tools/gb_downloader.py list            # 核对所有目标的标准状态
    python tools/gb_downloader.py cap 4458.4      # 取验证码 -> .zwork/captcha/4458.4.jpg
    python tools/gb_downloader.py get 4458.4 69BR # 提交验证码并下载到 knowledge_base/raw_pdfs

产物：
    knowledge_base/raw_pdfs/*.pdf
    knowledge_base/manifest.csv（追加登记，便于版本追溯）

说明：
- 下载到的 PDF 是官方电子文本，**没有 ToUnicode 文字层**（PyMuPDF 提取出来是乱码），
  所以后续入库走 src/rag/pdf_text.py 的渲染 + OCR 路线。
- 采标（等同/修改采用 ISO/IEC）标准可能不提供全文下载；脚本会如实标记。
"""

import csv
import datetime
import http.cookiejar
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
OUT = PROJECT / "knowledge_base" / "raw_pdfs"
CACHE = PROJECT / ".zwork" / "captcha"
COOKIES = PROJECT / ".zwork" / "gb_cookies.txt"
MANIFEST = PROJECT / "knowledge_base" / "manifest.csv"
OUT.mkdir(parents=True, exist_ok=True)
CACHE.mkdir(parents=True, exist_ok=True)

BASE = "https://openstd.samr.gov.cn/bzgk/"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# key -> (标准号, 文件名, hcno 仅在检索不稳时兜底, 梯队)
TARGETS = {
    "4458.1": ("GB/T 4458.1-2002", "GB_T_4458.1-2002_机械制图_图样画法_视图", "1B3AE836354647D640A592D775EDB683", 1),
    "4458.4": ("GB/T 4458.4-2003", "GB_T_4458.4-2003_机械制图_尺寸注法", "08588A5F3FE19F16B9EE8D5D87E064D5", 1),
    "1182":   ("GB/T 1182-2018", "GB_T_1182-2018_几何公差_形状方向位置和跳动公差标注", "C87A687A21B36E2F2D3A09BDF03DCA01", 1),
    "1800.2": ("GB/T 1800.2-2020", "GB_T_1800.2-2020_线性尺寸公差ISO代号体系_第2部分", "8450464EA932756AE6C10593E68AA1AF", 1),
    "131":    ("GB/T 131-2006", "GB_T_131-2006_技术产品文件中表面结构的表示法", "E83E2264601B94071763C2D0537B927A", 1),
    "196":    ("GB/T 196-2003", "GB_T_196-2003_普通螺纹_基本尺寸", "963C4B41DC2889018A2AB5B5F82F373D", 2),
    "5277":   ("GB/T 5277-1985", "GB_T_5277-1985_紧固件_螺栓和螺钉通孔", "7C6B6039F8E5FB5FD8F318E06BAFB0B5", 2),
    "6403.4": ("GB/T 6403.4-2008", "GB_T_6403.4-2008_零件倒圆与倒角", "997B7465B0D3FB9FA5365C1E86BFC521", 2),
    "10609.1": ("GB/T 10609.1-2008", "GB_T_10609.1-2008_技术制图_标题栏", "0F8577CB9AB82D5819048A87920CABAB", 2),
    "14689":  ("GB/T 14689-2008", "GB_T_14689-2008_技术制图_图纸幅面和格式", "6C3BD0FCD8FFFE7CEC6404FB0180EA96", 3),
    "4457.4": ("GB/T 4457.4-2002", "GB_T_4457.4-2002_机械制图_图样画法_图线", "5B789BF5B537CF6F89B5D743DA71D883", 3),
    "1800.1": ("GB/T 1800.1-2020", "GB_T_1800.1-2020_线性尺寸公差ISO代号体系_第1部分", "B2EA3A6454B903DCF466A0CE16F2ED26", 3),
}


def opener():
    cj = http.cookiejar.MozillaCookieJar(str(COOKIES))
    if COOKIES.exists():
        try:
            cj.load(ignore_discard=True, ignore_expires=True)
        except Exception:
            pass
    op = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj),
        urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    op.addheaders = [("User-Agent", UA), ("Referer", BASE + "gb/")]
    return op, cj


def find_hcno(op, std_no: str):
    """检索标准号，优先返回状态为现行的条目。"""
    url = (BASE + "std/std_list?r=1&page=1&pageSize=10&p.p2="
           + urllib.parse.quote(std_no))
    html = op.open(url, timeout=40).read().decode("utf-8", "replace")
    rows = []
    seen = set()
    for m in re.finditer(r"showInfo\('([0-9A-F]+)'\);\">([^<]+)</a>", html):
        hc, no = m.group(1), m.group(2).strip()
        if hc in seen:
            continue
        seen.add(hc)
        rows.append((hc, no))
    if not rows:
        return None, None
    # 详情页确认状态
    for hc, no in rows:
        status = info(op, hc)[0]
        if status == "现行":
            return hc, status
    return rows[0][0], info(op, rows[0][0])[0]


def info(op, hcno: str):
    html = op.open(BASE + "gb/newGbInfo?hcno=" + hcno, timeout=40).read().decode("utf-8", "replace")
    m = re.search(r"标准状态.{0,300}?(现行|废止)", html, re.S)
    status = m.group(1) if m else "未知"
    # 必须是真正的按钮，不能只匹配 CSS/JS 里的类名
    can_download = bool(re.search(r"<button[^>]*xz_btn[^>]*>", html))
    can_preview = bool(re.search(r"<button[^>]*ck_btn[^>]*>", html))
    return status, can_download, can_preview, html


def manifest_append(rows):
    new = not MANIFEST.exists()
    with MANIFEST.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["标准号", "文件名", "状态", "梯队", "字节数", "来源URL", "备注", "hcno", "登记时间"])
        for r in rows:
            w.writerow(r + [datetime.datetime.now().strftime("%Y-%m-%d %H:%M")])


def cmd_list():
    op, _ = opener()
    rows = []
    for key, (std, fname, hc, tier) in TARGETS.items():
        try:
            hc2, status = find_hcno(op, std)
            hc = hc2 or hc
            st, dl, pv, _ = info(op, hc)
            local = OUT / f"{fname}.pdf"
            mark = "✅已有" if local.exists() else ("可下载" if dl else "不可下载")
            print(f"{key:8} {std:18} 状态={st:4} 下载={str(dl):5} 预览={str(pv):5} {mark} hcno={hc}")
            rows.append([std, local.name if local.exists() else "", st, tier, 0, "", mark, hc])
        except Exception as exc:
            print(f"{key:8} {std:18} ✗ {type(exc).__name__}: {exc}")
        time.sleep(0.5)
    return rows


def cmd_cap(key: str):
    std, fname, hc, _ = TARGETS[key]
    op, cj = opener()
    try:
        page = op.open(BASE + "std/showGb?type=download&hcno=" + hc + "&request_locale=zh", timeout=40)
    except Exception as exc:
        print(f"✗ {std} 取不到下载页：{exc}")
        print("  该标准多半是采标（等同/修改采用 ISO），官方系统不提供全文下载。")
        print("  先用 `python tools/gb_downloader.py list` 核对“下载”列。")
        return
    body = page.read().decode("utf-8", "replace")
    if "verifyCode" not in body:
        print("该条目无需验证码，直接 get")
    img = op.open(BASE + "std/gc?_" + str(int(time.time() * 1000)), timeout=40).read()
    p = CACHE / f"{key}.jpg"
    p.write_bytes(img)
    cj.save(ignore_discard=True, ignore_expires=True)
    print(f"验证码已保存: {p}")
    print(f"打开查看后执行: python tools/gb_downloader.py get {key} <四位码>")


def cmd_get(key: str, code: str):
    std, fname, hc, tier = TARGETS[key]
    op, cj = opener()
    req = urllib.request.Request(
        BASE + "std/verifyCode",
        data=urllib.parse.urlencode({"verifyCode": code}).encode())
    ans = op.open(req, timeout=40).read().decode("utf-8", "replace").strip()
    print(f"验证码校验: {ans}")
    if ans != "success":
        print("→ 验证码错误，重新执行 cap 换一张")
        return 1
    op.open(BASE + "std/showGb?type=download&hcno=" + hc + "&request_locale=zh", timeout=40).read()
    r = op.open(BASE + "std/viewGb?hcno=" + hc, timeout=300)
    data = r.read()
    ctype = r.headers.get("Content-Type", "")
    if data[:5] != b"%PDF-":
        print(f"✗ 返回的不是 PDF: {len(data)} B, {ctype}, 头部={data[:40]!r}")
        return 1
    dest = OUT / f"{fname}.pdf"
    dest.write_bytes(data)
    cj.save(ignore_discard=True, ignore_expires=True)
    print(f"✅ {std} -> {dest} ({len(data)} B)")
    manifest_append([[std, dest.name, "现行", tier, len(data), r.geturl(), "官方全文公开系统", hc]])
    return 0


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("list", "cap", "get"):
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "list":
        cmd_list()
        return 0
    if len(sys.argv) < 3:
        print("缺少标准 key，例如 4458.4")
        return 2
    if cmd == "cap":
        cmd_cap(sys.argv[2])
        return 0
    if len(sys.argv) < 4:
        print("缺少验证码: get <key> <code>")
        return 2
    return cmd_get(sys.argv[2], sys.argv[3])


if __name__ == "__main__":
    sys.exit(main())
