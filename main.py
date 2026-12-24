# -*- coding: utf-8 -*-
"""AI Modeling Robot 主入口（兼容旧命令行）。

用法：
  python main.py --json examples/baseplate.json        # JSON 指令直接建模（无需密钥）
  python main.py --text "生成120x60x8底板，四角M6通孔，四角R5圆角"   # 需 .env 配置 LLM 密钥

实现上**委托给 `run_build.py`**：原先这里自带一套 `src.bridge.executor` 链路，
与 `core.builder` 是两代实现（前者吃 `base_feature.sketch`/`features[]` 旧结构，
后者吃 schema v1 的 `profile`/`holes`/`cuts`/`fillets`）。两份并存的结果是——
`main.py` 喂新 JSON 必失败，且 import 路径互相打架（`src.bridge` vs `core`）。
保留本文件只为兼容旧命令，实际逻辑只有一处。

`--keep-open` 仍然接受：`core.builder` 建模后本来就把文档留在 SolidWorks 里。
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def main() -> int:
    # 旧命令行 → run_build 的命令行：
    #   `--json X` 是旧写法，run_build 用**位置参数**；`--keep-open` 对本实现无意义
    #   （core.builder 建模后文档本来就留在 SW 里），直接摘掉。
    argv = sys.argv[1:]
    out: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--keep-open":
            i += 1
            continue
        if a == "--json" and i + 1 < len(argv):
            out.append(argv[i + 1])
            i += 2
            continue
        out.append(a)
        i += 1
    sys.argv = [sys.argv[0]] + out

    from run_build import main as run_build_main
    return run_build_main()


if __name__ == "__main__":
    sys.exit(main())
