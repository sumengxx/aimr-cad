# -*- coding: utf-8 -*-
"""国标合规报告的数据模型与输出格式。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PASS, FAIL, WARN, SKIP = "pass", "fail", "warn", "skip"
_ICON = {PASS: "✅", FAIL: "❌", WARN: "⚠", SKIP: "⏭"}


@dataclass
class Finding:
    rule_id: str
    status: str
    clause: str = ""
    message: str = ""
    path: str = ""
    expected: Any = None
    actual: Any = None
    suggestion: str = ""
    data_status: str = "ok"          # ok | not_ingested

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ComplianceReport:
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.status == FAIL for f in self.findings)

    @property
    def summary(self) -> dict:
        out = {PASS: 0, FAIL: 0, WARN: 0, SKIP: 0}
        for f in self.findings:
            out[f.status] = out.get(f.status, 0) + 1
        return out

    def failures(self) -> list[Finding]:
        return [f for f in self.findings if f.status == FAIL]

    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.status == WARN]

    def to_dict(self) -> dict:
        return {"ok": self.ok, "summary": self.summary,
                "findings": [f.to_dict() for f in self.findings]}

    def fail_messages(self) -> list[str]:
        """给重试循环/LLM 修正器用的简短消息。"""
        out = []
        for f in self.failures():
            loc = f"{f.path}: " if f.path else ""
            clause = f"（{f.clause}）" if f.clause else ""
            out.append(f"[{f.rule_id}] {loc}{f.message}{clause}")
        return out

    def format_text(self) -> str:
        lines = ["国标合规报告", "=" * 56]
        for f in self.findings:
            if f.status == PASS:
                continue
            head = f"{_ICON.get(f.status, '•')} [{f.rule_id}]"
            if f.path:
                head += f" {f.path}"
            head += f": {f.message}"
            lines.append(head)
            if f.clause:
                lines.append(f"   依据: {f.clause}")
            if f.expected is not None:
                lines.append(f"   期望: {f.expected}")
            if f.actual is not None:
                lines.append(f"   实际: {f.actual}")
            if f.suggestion:
                lines.append(f"   建议: {f.suggestion}")
            if f.data_status == "not_ingested":
                lines.append("   数据状态: 该公差带尚未入库，未做数值判断")
        s = self.summary
        lines.append("-" * 56)
        lines.append(f"汇总: 通过 {s[PASS]} / 警告 {s[WARN]} / 不合格 {s[FAIL]}"
                     + ("　✅ 合规" if self.ok else "　❌ 不合规"))
        return "\n".join(lines)
