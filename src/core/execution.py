# -*- coding: utf-8 -*-
"""COM Execution Engine —— 逐特征执行日志与检查点。

优化方案的第三层。它不替换 `builder._build_v2` 里的建模逻辑，而是把每次
特征调用的**输入参数、模型状态前后值、耗时、错误**结构化记录下来：

    before: {volume_m3, bodies, dims_mm}
    after : {volume_m3, bodies, dims_mm}
    delta : {volume_mm3, bodies}

这样失败时能立刻区分：

- 特征返回空 / COM 抛错        → 执行失败（L2/L3）
- 特征"成功"但体积没变          → 可能是空操作/选错对象（L2）
- 实体数从 1 变 2               → 未合并/悬空（L4）

`checkpoints` 在特征层完成处记录状态；恢复规划器据此判断"失败点之前哪些
特征已经验证通过、不允许随意改动"。

所有读取模型状态的调用都包了 try/except：离线测试或 COM 不可用时返回 None，
不影响建模主链路。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

try:                                    # sys.path 指向 src/
    from core import api_functions as api
except ImportError:                     # 从项目根 import src...
    from . import api_functions as api


def model_state(model) -> dict:
    """当前零件状态（失败安全）。"""
    out = {"volume_m3": None, "bodies": None, "dims_mm": None}
    try:
        out["volume_m3"] = api.volume_m3(model)
    except Exception:
        pass
    try:
        out["bodies"] = api.body_count(model)
    except Exception:
        pass
    try:
        dims, _box = api.read_part_box_m(model)
        out["dims_mm"] = [round(float(d) * 1000.0, 3) for d in dims]
    except Exception:
        pass
    return out


def _delta(before: dict, after: dict) -> dict:
    out = {"volume_mm3": None, "bodies": None, "dims_mm": None}
    vb, va = before.get("volume_m3"), after.get("volume_m3")
    if vb is not None and va is not None:
        out["volume_mm3"] = round((va - vb) * 1e9, 3)
    bb, ba = before.get("bodies"), after.get("bodies")
    if bb is not None and ba is not None:
        out["bodies"] = ba - bb
    db, da = before.get("dims_mm"), after.get("dims_mm")
    if db and da:
        out["dims_mm"] = [round(a - b, 3) for a, b in zip(da, db)]
    return out


def error_info(exc: BaseException) -> dict:
    return {
        "type": type(exc).__name__,
        "message": str(exc),
        "step": getattr(exc, "step", None),
        "sw_detail": dict(getattr(exc, "sw_detail", {}) or {}),
    }


class ExecutionLog:
    """一次建模执行的逐特征日志。"""

    def __init__(self, name: str = "", *, intent: dict | None = None,
                 plan: dict | None = None, state_fn=None):
        self.name = name
        self.intent = intent
        self.plan = plan
        self._state = state_fn or model_state
        self.records: list[dict] = []
        self.checkpoints: list[dict] = []
        self.result: dict | None = None
        self.error: dict | None = None
        self.started = time.time()
        self.initial = None
        self._pending: dict | None = None

    # -- 生命周期 -----------------------------------------------------------
    def begin_model(self, model) -> dict:
        self.initial = self._state(model)
        return self.initial

    def begin(self, fid: str, op: str, index, model) -> dict:
        rec = {
            "index": index,
            "id": fid,
            "op": op,
            "started": time.time(),
            "ok": None,
            "state_before": self._state(model),
            "warnings": [],
        }
        self.records.append(rec)
        self._pending = rec
        return rec

    def complete(self, rec: dict, model, warning_slice=None) -> dict:
        rec["duration_ms"] = round((time.time() - rec["started"]) * 1000.0, 1)
        try:                             # 让体积/包围盒反映刚建完的特征
            if model is not None:        # 离线 state_fn 测试不执行 COM
                api.rebuild(model)
            if rec.get("rebuild_error"):
                rec["_recovered"] = True
        except Exception as exc:
            self.fail(rec, model, exc)
            rec["rebuild_error"] = f"{type(exc).__name__}: {exc}"
            raise
        rec.pop("rebuild_error", None)
        rec["state_after"] = self._state(model)
        rec["delta"] = _delta(rec["state_before"], rec["state_after"])
        if warning_slice:
            rec["warnings"] = list(warning_slice)
        # A later rebuild alone does not prove a swallowed feature failure recovered.
        if rec.get("ok") is False:
            if not rec.pop("_recovered", False):
                self._pending = None
                return rec
            rec["retries"] = int(rec.get("retries") or 0) + 1
        rec["ok"] = True
        rec.pop("error", None)
        self._pending = None
        # "成功但没有任何变化"：空操作/选错对象的早期信号
        d = rec.get("delta") or {}
        vol = d.get("volume_mm3")
        if vol is not None and abs(vol) < 1e-6 and rec.get("op") not in (
                "fillet", "chamfer", "cosmetic_thread"):
            rec["no_effect"] = True
        return rec

    def fail(self, rec: dict, model, exc: BaseException) -> dict:
        rec["duration_ms"] = round((time.time() - rec["started"]) * 1000.0, 1)
        rec["state_after"] = self._state(model)
        rec["delta"] = _delta(rec["state_before"], rec["state_after"])
        rec["ok"] = False
        rec.pop("_recovered", None)
        info = error_info(exc)
        rec["error"] = info
        rec.setdefault("failures", []).append(info)
        self.error = info
        return rec

    def note_success(self) -> None:
        """A real feature operation succeeded after an internally retried failure."""
        if self._pending is not None and self._pending.get("ok") is False:
            self._pending["_recovered"] = True

    def defer(self, rec: dict) -> None:
        rec["deferred"] = True
        self._pending = None

    def resume(self, rec: dict, model) -> None:
        rec["started"] = time.time()
        rec["state_before"] = self._state(model)
        self._pending = rec

    def note_error(self, model, step_name: str, exc: BaseException) -> None:
        """`_step` 的统一错误钩子：把失败记到当前特征上，并附上恢复层级。

        这个特征可能正在内部重试（例如换视角选面），所以只记录、不终止；
        后续 `complete` 成功会把最终状态改回 ok=True，并累计 retries。
        """
        rec = self._pending
        if rec is None:
            return
        self.fail(rec, model, exc)
        try:
            try:
                from core import recovery
            except ImportError:
                from . import recovery
            info = recovery.classify_failure(step_name or rec.get("id") or "",
                                             str(exc), op=rec.get("op"))
            rec["recovery"] = info
            if getattr(exc, "sw_detail", None) is not None:
                exc.sw_detail.setdefault("recovery", info)
                exc.sw_detail.setdefault("layer", info["layer"])
        except Exception:
            pass

    # -- 检查点 -------------------------------------------------------------
    def checkpoint(self, label: str, after: str, model) -> dict:
        cp = {"label": label, "after": after, "at": time.time(),
              "state": self._state(model)}
        self.checkpoints.append(cp)
        return cp

    def finish(self, model=None) -> dict:
        if model is not None:
            self.result = self._state(model)
        return self.summary()

    # -- 输出 ---------------------------------------------------------------
    def _feature_summary(self) -> list:
        out = []
        for r in self.records:
            item = {k: r.get(k) for k in
                    ("index", "id", "op", "ok", "duration_ms", "no_effect",
                     "delta", "warnings", "rebuild_error", "retries", "detail")}
            if r.get("error"):
                item["error"] = r["error"]
            out.append(item)
        return out

    def summary(self) -> dict:
        return {
            "name": self.name,
            "feature_count": len(self.records),
            "features": self._feature_summary(),
            "checkpoints": self.checkpoints,
            "initial": self.initial,
            "result": self.result,
            "error": self.error,
            "elapsed_s": round(time.time() - self.started, 2),
        }

    def failed_feature(self) -> str | None:
        for r in reversed(self.records):
            if r.get("ok") is False:
                return r.get("id")
        return None


def write_log(log: ExecutionLog, path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(log.summary(), ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p
