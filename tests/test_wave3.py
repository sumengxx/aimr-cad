# -*- coding: utf-8 -*-
"""Wave 3 离线测试：增量编辑器 / 模型定义读取 / diff / MCP 协议 / LLM 编辑降级链路。
运行: python tests/test_wave3.py
"""

import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from core.editor import apply_ops                            # noqa: E402
from core.errors import InstructionError                     # noqa: E402
from core.schema import validate_instruction                 # noqa: E402
from validation.engine import validate_compliance            # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def _base():
    return json.loads((ROOT / "cases" / "legal_baseplate.json").read_text(encoding="utf-8"))


print("[1] 增量编辑器（apply_ops）")
n, log = apply_ops(_base(), [
    {"op": "set", "path": "base_feature.depth", "value": 10},
    {"op": "set", "path": "name", "value": "底板-120x60x10"},
    {"op": "set_hole", "index": 0, "pos": [20, 20]},
])
ok(n["base_feature"]["depth"] == 10.0 and n["name"] == "底板-120x60x10", "set depth/name 生效")
ok(n["base_feature"]["holes"][0]["pos"] == [20, 20], "set_hole 移孔生效")
ok(len(log) == 3, "应用日志 3 条")
n2, _ = apply_ops(_base(), [
    {"op": "add_hole", "spec": "M8", "pos": [60, 30]},
    {"op": "remove_hole", "index": 1},
    {"op": "set_profile", "w": 130, "h": 65},
    {"op": "add_fillet", "radius": 3},
    {"op": "set_fillet", "index": 0, "radius": 6},
])
ok(len(n2["base_feature"]["holes"]) == 4, "add+remove 后仍是 4 孔")
ok(n2["base_feature"]["profile"]["w"] == 130.0, "set_profile 改宽")
ok(n2["fillets"][1]["radius"] == 3.0 and n2["fillets"][0]["radius"] == 6.0, "fillet 增改生效")
n3, _ = apply_ops(_base(), [{"op": "add_cut", "profile": {"type": "rect", "x": 50, "y": 34, "w": 40, "h": 12},
                             "through_all": True},
                            {"op": "add_cut", "profile": {"type": "rect", "x": 10, "y": 10, "w": 5, "h": 5},
                             "through_all": False, "depth": 4}])
ok(len(n3["cuts"]) == 2 and n3["cuts"][1]["depth"] == 4.0, "cut 增加生效（贯穿+盲槽）")
# 编辑后仍要过 Schema 与国标校验
ok(validate_instruction(n)["base_feature"]["depth"] == 10.0, "编辑后通过 Schema")
comp = validate_compliance(n)
ok(comp.ok, "编辑后国标合规")
try:
    apply_ops(_base(), [{"op": "set", "path": "base_feature.holes", "value": []}])
    raise AssertionError("白名单外 set 应被拒绝")
except InstructionError:
    ok(True, "白名单外 set 被拒绝")
try:
    apply_ops(_base(), [{"op": "remove_hole", "index": 9}])
    raise AssertionError("越界下标应被拒绝")
except InstructionError:
    ok(True, "下标越界被拒绝")
try:
    apply_ops(_base(), [{"op": "explode"}])
    raise AssertionError("未知 op 应被拒绝")
except InstructionError:
    ok(True, "未知 op 被拒绝")
# 越界编辑被国标校验拦住（而不是带病建模）
bad, _ = apply_ops(_base(), [{"op": "set_hole", "index": 0, "pos": [200, 10]}])
ok(not validate_compliance(bad).ok, "移孔到轮廓外 → 国标拦截")

print("[2] 模型定义读取（model_reader）")
from core.model_reader import load_instruction_for           # noqa: E402
tmp = Path(tempfile.mkdtemp())
part = tmp / "测试零件.sldprt"
part.write_bytes(b"fake")
(tmp / "测试零件.json").write_text(json.dumps(_base(), ensure_ascii=False), encoding="utf-8")
got = load_instruction_for(part)
ok(got["name"] == _base()["name"], "同目录 <stem>.json 命中")
try:
    load_instruction_for(tmp / "不存在.sldprt")
    raise AssertionError("应抛 FileNotFoundError")
except FileNotFoundError:
    ok(True, "零件不存在 → FileNotFoundError")

print("[3] 版本 diff（diff_versions 子进程）")
va = tmp / "a.json"
vb = tmp / "b.json"
mod = _base()
mod["base_feature"]["depth"] = 12
mod["name"] = "底板-120x60x12"
va.write_text(json.dumps(_base(), ensure_ascii=False), encoding="utf-8")
vb.write_text(json.dumps(mod, ensure_ascii=False), encoding="utf-8")
r = subprocess.run([sys.executable, str(ROOT / "tools" / "diff_versions.py"),
                    str(va), str(vb)], capture_output=True, text=True, encoding="utf-8")
ok(r.returncode == 0 and "2 处差异" in r.stdout, f"diff 输出 2 处差异（{r.returncode}）")

print("[4] MCP Server 协议（进程内 handle_message）")
import mcp_server as mcp                                        # noqa: E402
r = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
ok(r["result"]["protocolVersion"] == "2024-11-05", "initialize 握手")
ok(mcp.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None,
   "initialized 通知不回包")
r = mcp.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
ok({t["name"] for t in r["result"]["tools"]}.issuperset(
   {"check_instruction", "build_part", "edit_model", "ask_gb"}), "tools/list 包含四旧工具（向后兼容）")
r = mcp.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "check_instruction",
                                   "arguments": {"instruction": _base()}}})
ok("合规" in r["result"]["content"][0]["text"], "tools/call check_instruction 合规")
r = mcp.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": "nope", "arguments": {}}})
ok("error" in r and r["error"]["code"] == -32602, "未知工具 → -32602")
r = mcp.handle_message({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {"name": "build_part", "arguments": {"instruction": {"bad": 1}}}})
ok(r["result"].get("isError"), "非法指令 → isError 结果帧")

print("[5] LLM 编辑路径（无密钥降级 + mock 成功链路）")
import core.llm_client as lc                                    # noqa: E402
_orig_creds, _orig_fix = lc._load_credentials, lc.fix_instruction
try:
    lc._load_credentials = lambda: (None, None, None)
    try:
        lc.edit_instruction(_base(), "厚度改 10")
        raise AssertionError("无密钥应 RuntimeError")
    except RuntimeError:
        ok(True, "无密钥 → RuntimeError（提示改用 --ops）")
    try:
        lc.fix_instruction(_base(), {"stage": "build", "step": "s", "message": "m"})
        raise AssertionError("无密钥应 RuntimeError")
    except RuntimeError:
        ok(True, "fix_instruction 老调用方式无密钥 → RuntimeError（重构未破坏老签名）")
    lc.fix_instruction = (lambda instr, error=None, system=None, user=None, temperature=0.0:
                          {"ops": [{"op": "set", "path": "base_feature.depth", "value": 10}]})
    lc._load_credentials = lambda: ("k", "https://x", "m")
    data = lc.edit_instruction(_base(), "厚度改 10")
    ok(data["ops"][0]["value"] == 10, "edit_instruction 复用 fix_instruction 链路（mock）")
finally:
    lc._load_credentials, lc.fix_instruction = _orig_creds, _orig_fix

print(f"\nWave 3 离线测试全部通过：{PASS} 项 ✅")
