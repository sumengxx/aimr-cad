# -*- coding: utf-8 -*-
"""native 关联尺寸探针（Wave 3 收尾项）—— ⚠ 谨慎运行，见下。

背景（docs/阶段5-验收.md §5）：
  SketchManager.AddAlongXDimension / ModelDoc2.AddDimension2 在本机
  （SW 2024 SP04）调用会**卡死等待交互**，COM 不返回。

本探针用「外部子进程 + 硬超时」包住一次 AddDimension2 尝试：
  - 内层进程真正调 API（visible 窗口，模拟宏录制时的交互态）；
  - 外层 90s 无响应即杀掉内层进程；
  - ⚠ 若卡死，SolidWorks 进程可能仍处于假死 —— 请手动关闭该 SW 实例后重试。
结果写入 eval/native_dim_probe.json（PROBE_HANG / PROBE_OK / PROBE_FAIL）。

用法：python tools/probe_native_dims.py <某个sldprt路径>
论文写法建议：把「探针结论 + notes 降级设计」作为多模式渲染策略的适配证据。
"""

import json
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
OUT = PROJECT / "eval" / "native_dim_probe.json"
TIMEOUT_S = 90

_INNER = r'''
import sys, time
sys.path.insert(0, r"{src}")
from bridge.sw_session import SWSession, cast

part = sys.argv[1]
s = SWSession(visible=True)
model = s.new_part()
# 打开已有零件而不是新建
s.app.CloseDoc(model.GetTitle())
err = cast(s.app.OpenDoc6(part, 1, 0, "", 0, 0), "IModelDoc2")
sk = cast(err.SketchManager, "ISketchManager")
sk.InsertSketch(True)
print("[inner] 进入草图，尝试 AddDimension2 ...", flush=True)
t0 = time.time()
dim = err.AddDimension2(0.05, 0.03, 0.0, 0.02, 0.03, 0.0, 0.5, 0, None)
print(f"[inner] AddDimension2 返回: {{dim}} 耗时 {{time.time()-t0:.1f}}s", flush=True)
'''.replace("{src}", str(PROJECT / "src"))


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    part = str(Path(sys.argv[1]).resolve())
    print(f"⚠ 90s 无响应将强杀内层进程；若 SW 随之假死请手动关闭该实例。")
    t0 = time.time()
    proc = subprocess.Popen([sys.executable, "-c", _INNER, part],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    try:
        out, _ = proc.communicate(timeout=TIMEOUT_S)
        status = "PROBE_OK" if "AddDimension2 返回" in (out or "") and "None" not in out else "PROBE_FAIL"
    except subprocess.TimeoutExpired:
        proc.kill()
        out = ""
        status = "PROBE_HANG"
    result = {"status": status, "elapsed_s": round(time.time() - t0, 1),
              "output": (out or "")[-800:], "part": part,
              "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结论: {status}（详见 {OUT}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
