# -*- coding: utf-8 -*-
"""AI Modeling Robot —— 公共异常定义。"""


class SWError(RuntimeError):
    """SolidWorks COM 操作失败。"""


class InstructionError(ValueError):
    """JSON 建模指令不合法。"""


class BuildError(SWError):
    """建模某一步失败了，**带上是哪一步**。

    为什么要带 step：失败回喂给 LLM 时，"圆角这一步失败"比一句孤零零的
    "竖直棱匹配不完整"有用的多 —— 模型能据此知道该改哪一段 JSON。
    """

    def __init__(self, step: str, message: str, *, sw_detail: dict | None = None) -> None:
        self.step = step
        self.sw_detail = dict(sw_detail or {})
        super().__init__(f"[{step}] {message}")


class BuildFailed(RuntimeError):
    """重试若干次后仍然失败；`history` 是每次尝试的错误记录。"""

    def __init__(self, history: list[dict]) -> None:
        self.history = list(history)
        last = self.history[-1] if self.history else {}
        super().__init__(
            f"重试 {len(self.history)} 次仍失败（最后一步：{last.get('step')}）："
            f"{last.get('message')}"
        )
