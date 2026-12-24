# -*- coding: utf-8 -*-
"""LLM 客户端：自然语言 → JSON 建模指令。

需要用户在项目根目录 .env 配置（任选其一）：
  DEEPSEEK_API_KEY=sk-xxx          # 默认模型 deepseek-chat
  OPENAI_API_KEY=sk-xxx            # 兼容任何 OpenAI 协议端点
  OPENAI_BASE_URL=https://...      # 可选
  AI_MODEL=deepseek-chat           # 可选

系统提示词内置《国标约束系统提示词》修正版（GB/T 1182-2018、GB/T 1800.2-2020
等现行版本，见《AI Modeling Robot 开发流程规划.md》5.4 节）。
"""

import json
import os
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SYSTEM_PROMPT = """你是一名严格遵守中国国家标准（现行有效版本）的机械设计工程师，负责把自然语言需求转换为 SolidWorks 建模指令 JSON（Schema v1）。

【输出要求】只输出一个 JSON 对象，不要解释、不要代码围栏。
【Schema v1】
{
  "version": "1.0", "unit": "mm", "part_name": "零件名",
  "base_feature": {"plane": "front|top|right", "sketch": {"type": "rect", "params": [x1,y1,x2,y2]} 或 {"type":"circle","params":[cx,cy,diameter]}, "feature": "boss_extrude", "depth": 拉伸厚度mm},
  "features": [
    {"type": "hole_pattern", "spec": "M6", "fit": "medium", "positions": [[x,y],...], "through": true},
    {"type": "hole", "spec": "M8", "position": [x,y], "through": true},
    {"type": "fillet", "radius": 5, "edges": "vertical_corners"},
    {"type": "cut_extrude", "plane": "front", "sketch": {...}, "through": true 或 "depth": mm}
  ]
}
【国标约束（现行版本）】
1. 尺寸注法遵循 GB/T 4458.4-2003；几何公差遵循 GB/T 1182-2018；线性公差配合遵循 GB/T 1800.1/1800.2-2020。
2. 螺栓/螺钉通孔直径按 GB/T 5277（只填 spec="M6" 等，由系统查表取 Ø6.6 中等装配），不要自己填直径。
3. 倒圆/倒角取 GB/T 6403.4 推荐值系列（0.5/1/1.6/2/2.5/3/4/5/6/8/10...）。
4. 所有坐标与尺寸为毫米；草图一般落在 front 平面（第一角投影）；孔位置避开圆角区。
5. 生成前先在脑中检查：孔边距 ≥ 孔半径+圆角半径；尺寸不形成封闭尺寸链。
"""


class LLMError(RuntimeError):
    pass


def _load_env():
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        try:
            from dotenv import load_dotenv
            load_dotenv(env_path)
        except Exception:
            pass


def _pick_config():
    _load_env()
    if os.getenv("DEEPSEEK_API_KEY"):
        return os.getenv("DEEPSEEK_API_KEY"), os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"), \
            os.getenv("AI_MODEL", "deepseek-chat")
    if os.getenv("OPENAI_API_KEY"):
        return os.getenv("OPENAI_API_KEY"), os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), \
            os.getenv("AI_MODEL", "gpt-4o-mini")
    raise LLMError("未配置 LLM API 密钥。请在项目根目录创建 .env，写入 DEEPSEEK_API_KEY=sk-xxx（或 OPENAI_API_KEY）")


def _extract_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError("LLM 输出中未找到 JSON")
    return json.loads(m.group(0))


def text_to_instruction(text: str) -> dict:
    """自然语言 → 校验通过的建模指令 dict（含一轮自动修复）。"""
    from ..core.schema import validate
    api_key, base_url, model = _pick_config()
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise LLMError("缺少 openai 包: pip install openai") from exc
    client = OpenAI(api_key=api_key, base_url=base_url)
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text}]
    for round_no in (1, 2):
        resp = client.chat.completions.create(model=model, messages=messages, temperature=0)
        content = resp.choices[0].message.content
        try:
            instr = _extract_json(content)
        except Exception as exc:
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": f"输出解析失败（{exc}），请只输出合法 JSON。"})
            continue
        ok, norm, warns, err = validate(instr)
        if ok:
            return norm
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": f"指令校验失败：{err}。请修正后重新只输出 JSON。"})
    raise LLMError("LLM 两次输出均未通过 Schema 校验")
