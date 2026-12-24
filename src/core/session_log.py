# -*- coding: utf-8 -*-
"""结构化会话日志（Wave 1 / 优化项 A3）。

每轮「需求 → 指令 → 国标校验 → 建模 →（修正）→ 报告」写一个会话目录：

    logs/session_YYYYmmdd_HHMMSS/session.jsonl     事件流（一行一个 JSON）
    logs/session_YYYYmmdd_HHMMSS/instruction.json  最终使用的规范化指令
    logs/session_YYYYmmdd_HHMMSS/report.json       最终报告（成功/拦截/失败）

设计约束：**所有写操作吞异常** —— 日志绝不影响建模主流程。
tools/gen_paper_tables.py 汇总这些会话，自动生成论文用的测试记录表。
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOG_ROOT = PROJECT_ROOT / "logs"


class SessionLog:
    """一次建模会话的事件日志。root 可注入（测试用临时目录）。"""

    def __init__(self, enabled: bool = True, root: Path | None = None):
        self.dir: Path | None = None
        self._fh = None
        self.enabled = bool(enabled)
        if not self.enabled:
            return
        try:
            base = Path(root) if root else DEFAULT_LOG_ROOT
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            self.dir = base / f"session_{ts}"
            self.dir.mkdir(parents=True, exist_ok=True)
            self._fh = (self.dir / "session.jsonl").open("a", encoding="utf-8")
            self.event("session_start")
        except Exception:
            self.dir = None
            self.enabled = False

    @property
    def path(self) -> str | None:
        return str(self.dir) if self.dir else None

    def event(self, name: str, **data) -> None:
        if not self.enabled or self._fh is None:
            return
        try:
            rec = {"ts": datetime.datetime.now().isoformat(timespec="seconds"),
                   "event": name}
            rec.update(data)
            self._fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            self._fh.flush()
        except Exception:
            pass

    def save_json(self, filename: str, obj) -> str | None:
        if not self.enabled or self.dir is None:
            return None
        try:
            p = self.dir / filename
            p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str),
                         encoding="utf-8")
            return str(p)
        except Exception:
            return None

    def finish(self, report: dict | None = None, error: dict | None = None) -> None:
        if report is not None:
            self.event("session_end", ok=bool(report.get("ok")))
            self.save_json("report.json", report)
        elif error is not None:
            self.event("session_end", ok=False)
            self.save_json("report.json", {"ok": False, "error": error})
        try:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
        except Exception:
            pass
