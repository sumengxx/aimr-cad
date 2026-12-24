# -*- coding: utf-8 -*-
"""LLM 客户端：自然语言 → JSON 建模指令（含一次自动修复重试）。

支持 DeepSeek / 通义(阿里云百炼) / OpenAI 兼容端点，密钥从项目根目录 .env 读取。
未配置密钥时抛出带指引的 RuntimeError（JSON 模式不依赖本模块）。
"""

import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _get_client():
    """返回 (OpenAI 客户端, 模型名)。按 DEEPSEEK → DASHSCOPE → OPENAI 顺序探测。"""
    try:
        from dotenv import load_dotenv
        load_dotenv(PROJECT_ROOT / ".env")
    except Exception:
        pass

    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError("未安装 openai 库，请执行: pip install openai") from exc

    key = os.getenv("DEEPSEEK_API_KEY")
    if key:
        return (OpenAI(api_key=key, base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")),
                os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))

    key = os.getenv("DASHSCOPE_API_KEY")
    if key:
        return (OpenAI(api_key=key, base_url=os.getenv(
            "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")),
            os.getenv("DASHSCOPE_MODEL", "qwen-plus"))

    key = os.getenv("OPENAI_API_KEY")
    if key:
        return (OpenAI(api_key=key, base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")),
                os.getenv("OPENAI_MODEL", "gpt-4o-mini"))

    raise RuntimeError(
        "未找到 LLM API 密钥。请在项目根目录创建 .env（参考 .env.example），"
        "配置 DEEPSEEK_API_KEY / DASHSCOPE_API_KEY / OPENAI_API_KEY 之一；"
        "或改用 --json 指令文件模式（不依赖 LLM）。")


def text_to_instruction(text: str, max_retry: int = 1):
    """自然语言 → (校验后的指令, warnings)。Schema 不过则带错误反馈自动重试。"""
    client, model = _get_client()
    from core import ai_protocol
    from core.schema import validate_instruction, SchemaError
    from ai.prompts import SYSTEM_PROMPT

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"用户需求：{text}\n只输出 JSON。"},
    ]
    last_err = None
    for _ in range(max_retry + 1):
        resp = client.chat.completions.create(
            model=model, messages=messages, temperature=0.1,
            response_format={"type": "json_object"})
        content = ai_protocol.extract_provider_text(resp)
        try:
            raw_obj = ai_protocol.extract_provider_json(content)
            norm = ai_protocol.normalize_instruction_payload(raw_obj)
            if norm["clarify_blockers"]:
                raise SchemaError([b["message"] for b in norm["clarify_blockers"]])
            return validate_instruction(norm["instruction"])
        except SchemaError as exc:
            last_err = "；".join(exc.errors)
        except Exception as exc:
            last_err = f"LLM 输出不是合法 JSON: {exc}"
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user",
                         "content": f"你的输出未通过校验：{last_err}。请修复后重新输出完整 JSON，仍只输出 JSON。"})
    raise RuntimeError(f"LLM 输出经 {max_retry + 1} 次尝试仍未通过 Schema 校验：{last_err}")
