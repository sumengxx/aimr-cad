# -*- coding: utf-8 -*-
"""错误回读重试的离线测试（不碰 SolidWorks、不调 LLM）。

运行: python tests/test_retry.py
覆盖：首次失败→修正后成功 / 全失败抛 BuildFailed / 环境类错误不重试 /
      尺寸核验不符也算失败 / schema 错误也回喂 / 修正后的指令要重新过校验。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.errors import BuildError, BuildFailed   # noqa: E402
from core.retry import build_with_retry           # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


GOOD = {
    "version": "1.0", "unit": "mm", "name": "底板",
    "base_feature": {
        "plane": "front",
        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
        "holes": [{"spec": "M6", "pos": [15, 15]}],
        "feature": "boss_extrude", "depth": 8,
    },
    "fillets": [{"edges": "vertical_corners", "radius": 5}],
}


def fake_report(**over):
    r = {"ok": True, "name": "底板", "saved": "x.SLDPRT", "dims_mm": (120, 60, 8),
         "dims_ok": True, "holes": [], "fillets": [], "features": [],
         "warnings": [], "elapsed_s": 0.1}
    r.update(over)
    return r


def test_retry_then_success():
    print("\n[1] 首次失败 → 回喂错误 → 修正后成功")
    calls = {"build": 0, "fix": []}

    def build_fn(instr, *, out_dir=None, visible=True):
        calls["build"] += 1
        if calls["build"] == 1:
            raise BuildError("圆角 R5", "竖直棱匹配不完整：期望 4 条，实际 0 条",
                             sw_detail={"feature_count": 2})
        return fake_report()

    def fixer(instr, error):
        calls["fix"].append(error)
        fixed = dict(instr)
        fixed["name"] = "修正版"          # 真实修正器一定会改动点什么
        return fixed

    r = build_with_retry(GOOD, max_attempts=3, build_fn=build_fn, fixer=fixer)
    ok(calls["build"] == 2, f"build 被调用 2 次（实际 {calls['build']}）")
    ok(r["attempts"] == 2, f"报告里 attempts=2（实际 {r['attempts']}）")
    ok(len(r["fix_history"]) == 1, "fix_history 记了 1 次失败")
    ok(calls["fix"][0]["step"] == "圆角 R5", f"回喂的 step 正确（{calls['fix'][0]['step']}）")
    ok("竖直棱匹配不完整" in calls["fix"][0]["message"], "回喂的消息含真实错误")
    ok(calls["fix"][0]["sw_detail"].get("feature_count") == 2, "SW 侧信息一并回喂")


def test_all_fail():
    print("\n[2] 全部失败 → 抛 BuildFailed，history 完整")
    n = {"v": 0}

    def build_fn(instr, *, out_dir=None, visible=True):
        n["v"] += 1
        raise BuildError("拉伸凸台", f"第 {n['v']} 次失败")

    def fixer(instr, error):
        fixed = dict(instr)
        fixed["name"] = f"修正{n['v']}"   # 每轮都变，专测"次数用完"
        return fixed

    try:
        build_with_retry(GOOD, max_attempts=3, build_fn=build_fn, fixer=fixer)
    except BuildFailed as exc:
        ok(len(exc.history) == 3, f"history 有 3 条（实际 {len(exc.history)}）")
        ok([h["attempt"] for h in exc.history] == [1, 2, 3], "attempt 序号是 1,2,3")
        ok("第 3 次失败" in str(exc), f"异常消息带最后一次错误：{exc}")
    else:
        raise AssertionError("应当抛 BuildFailed")


def test_environment_error_not_retried():
    print("\n[3] 环境类错误不重试（重试也没用，白花钱）")
    calls = {"build": 0, "fix": 0}

    def build_fn(instr, *, out_dir=None, visible=True):
        calls["build"] += 1
        raise BuildError("连接 SolidWorks", "SldWorks 连接失败")

    def fixer(instr, error):
        calls["fix"] += 1
        return dict(instr)

    try:
        build_with_retry(GOOD, max_attempts=3, build_fn=build_fn, fixer=fixer)
    except BuildFailed:
        ok(calls["build"] == 1, f"只试了 1 次（实际 {calls['build']}）")
        ok(calls["fix"] == 0, "没调用 LLM 修正")
    else:
        raise AssertionError("应当抛 BuildFailed")


def test_dims_mismatch_retries():
    print("\n[4] 建出来了但尺寸不符 → 也算失败，可修正")
    seq = [fake_report(ok=False, dims_ok=False, dims_mm=(100, 60, 8),
                       warnings=["包围盒 100x60x8mm 与期望 120x60x8mm 不符"]),
           fake_report()]
    calls = {"fix": 0}

    def build_fn(instr, *, out_dir=None, visible=True):
        return seq.pop(0)

    def fixer(instr, error):
        calls["fix"] += 1
        ok(error["stage"] == "check", f"阶段标成 check（{error['stage']}）")
        fixed = dict(instr)
        fixed["name"] = "修正版"
        return fixed

    r = build_with_retry(GOOD, max_attempts=3, build_fn=build_fn, fixer=fixer)
    ok(calls["fix"] == 1, "尺寸不符触发了 1 次修正")
    ok(r["ok"] is True and r["attempts"] == 2, f"第二次成功（attempts={r['attempts']}）")


def test_schema_error_retries():
    print("\n[5] schema 不合法 → 也回喂修正；修正后重新校验")
    bad = {"version": "1.0", "unit": "mm", "name": "x",
           "base_feature": {"plane": "front", "feature": "boss_extrude", "depth": 8}}
    seen = {"errors": None, "build": 0}

    def build_fn(instr, *, out_dir=None, visible=True):
        seen["build"] += 1
        return fake_report()

    def fixer(instr, error):
        seen["errors"] = error
        return GOOD          # 修正成合法指令

    r = build_with_retry(bad, max_attempts=3, build_fn=build_fn, fixer=fixer)
    ok(seen["errors"]["stage"] == "schema", f"阶段标成 schema（{seen['errors']['stage']}）")
    ok("profile" in seen["errors"]["message"], "回喂信息指出缺 profile")
    ok(seen["build"] == 1 and r["ok"], "修正后建了一次就成功")

    # 修正结果仍然非法 → 不能无限重试，到上限抛
    try:
        build_with_retry(bad, max_attempts=2, build_fn=build_fn, fixer=lambda i, e: bad)
    except BuildFailed as exc:
        ok(len(exc.history) == 2 and all(h["stage"] == "schema" for h in exc.history),
           "修正无效时按上限停止，history 全是 schema 阶段")
    else:
        raise AssertionError("应当抛 BuildFailed")


def test_no_progress_stops_early():
    print(chr(10) + "[6] 修正器返回完全相同的指令 → 立即止损（别白烧钱）")
    calls = {"build": 0, "fix": 0}

    def build_fn(instr, *, out_dir=None, visible=True):
        calls["build"] += 1
        raise BuildError("拉伸凸台", "总是失败")

    def fixer(instr, error):
        calls["fix"] += 1
        return dict(instr)                # 原样返回

    try:
        build_with_retry(GOOD, max_attempts=5, build_fn=build_fn, fixer=fixer)
    except BuildFailed as exc:
        ok(calls["build"] == 1, f"只建了 1 次（实际 {calls['build']}）")
        ok(calls["fix"] == 1, f"只调了 1 次修正（实际 {calls['fix']}）")
        ok(any("完全相同的指令" in h["message"] for h in exc.history),
           "history 里说明了止损原因")
    else:
        raise AssertionError("应当抛 BuildFailed")


if __name__ == "__main__":
    test_retry_then_success()
    test_all_fail()
    test_environment_error_not_retried()
    test_dims_mismatch_retries()
    test_schema_error_retries()
    test_no_progress_stops_early()
    print(f"\n重试测试全部通过：{PASS} 项 ✅")
