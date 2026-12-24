# -*- coding: utf-8 -*-
"""R7 Multi-Model & Multi-Provider Dialect Adapter Layer (Zero COM).

Single source of truth for:
  1. 11 built-in OpenAI-compatible providers (domestic direct, global, local Ollama, custom relay).
  2. Strict base_url normalization & SSRF/HTTPS boundary validation.
  3. Per-model dialect & capability resolution (vision support, temperature support,
     max_completion_tokens vs max_tokens, thinking-mode suppression, proxy bypass, zero-key Ollama).
  4. Safe single-step HTTP 400/422 payload dialect downgrade.
  5. Fallback model chain normalization & honest failover attribution.
"""

from __future__ import annotations

from copy import deepcopy
import ipaddress
import re
from typing import Any
from urllib.parse import urlparse, urlunparse


MODEL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "discovery": {
        "id": "discovery",
        "label": "Discovery 中转站（多模态主力）",
        "endpoint": "https://discovery-api.intern-ai.org.cn/v1/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": True,
        "notes": "国内直连免代理，自动关闭冗余思考链以提速省额",
        "presets": [
            {"id": "kimi-k3.1-pro", "label": "kimi-k3.1-pro（推荐·高精度看图）", "vision": True, "reasoning": False},
            {"id": "qwen3.8-27b", "label": "qwen3.8-27b（极速多模态）", "vision": True, "reasoning": False},
            {"id": "intern-s2", "label": "intern-s2（通用多模态）", "vision": True, "reasoning": False},
            {"id": "deepseek-v4.1-flash-1017", "label": "deepseek-v4.1-flash-1017（轻量快出）", "vision": True, "reasoning": False},
            {"id": "Sage-S2.1-Flash", "label": "Sage-S2.1-Flash（多模态）", "vision": True, "reasoning": False},
            {"id": "Sage-A1.5", "label": "Sage-A1.5（多模态）", "vision": True, "reasoning": False},
            {"id": "Agents-A1", "label": "Agents-A1（多模态）", "vision": True, "reasoning": False},
        ],
    },
    "deepseek": {
        "id": "deepseek",
        "label": "DeepSeek 官方",
        "endpoint": "https://api.deepseek.com/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": True,
        "notes": "国内直连免代理，文字建模强；当前官方接口不含视觉读图",
        "presets": [
            {"id": "deepseek-chat", "label": "deepseek-chat（文字主力）", "vision": False, "reasoning": False},
            {"id": "deepseek-reasoner", "label": "deepseek-reasoner（深度推理）", "vision": False, "reasoning": True},
        ],
    },
    "qwen": {
        "id": "qwen",
        "label": "通义千问（阿里云百炼）",
        "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": True,
        "notes": "国内直连免代理，支持 Qwen-VL 视觉与 Qwen3 系列",
        "presets": [
            {"id": "qwen-vl-max", "label": "qwen-vl-max（视觉主力）", "vision": True, "reasoning": False},
            {"id": "qwen2.5-vl-72b-instruct", "label": "qwen2.5-vl-72b-instruct", "vision": True, "reasoning": False},
            {"id": "qwen-plus", "label": "qwen-plus（文字主力）", "vision": False, "reasoning": False},
            {"id": "qwen3-max", "label": "qwen3-max", "vision": False, "reasoning": False},
        ],
    },
    "moonshot": {
        "id": "moonshot",
        "label": "月之暗面 Kimi 官方",
        "endpoint": "https://api.moonshot.cn/v1/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": True,
        "notes": "国内直连免代理，支持 Kimi 视觉与长上下文模型",
        "presets": [
            {"id": "moonshot-v1-8k-vision-preview", "label": "moonshot-v1-8k-vision-preview（视觉）", "vision": True, "reasoning": False},
            {"id": "kimi-k2-0711-preview", "label": "kimi-k2-0711-preview（文字）", "vision": False, "reasoning": False},
        ],
    },
    "zhipu": {
        "id": "zhipu",
        "label": "智谱清言 GLM（BigModel）",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": True,
        "notes": "国内直连免代理，支持 GLM-4V / GLM-4.5V 视觉读图",
        "presets": [
            {"id": "glm-4.5v", "label": "glm-4.5v（视觉主力）", "vision": True, "reasoning": False},
            {"id": "glm-4v-plus", "label": "glm-4v-plus（视觉）", "vision": True, "reasoning": False},
            {"id": "glm-4-plus", "label": "glm-4-plus（文字）", "vision": False, "reasoning": False},
        ],
    },
    "siliconflow": {
        "id": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "endpoint": "https://api.siliconflow.cn/v1/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": True,
        "notes": "国内直连聚合开源模型（Qwen-VL / DeepSeek）",
        "presets": [
            {"id": "Qwen/Qwen2.5-VL-72B-Instruct", "label": "Qwen2.5-VL-72B-Instruct（视觉）", "vision": True, "reasoning": False},
            {"id": "deepseek-ai/DeepSeek-V3", "label": "DeepSeek-V3（文字）", "vision": False, "reasoning": False},
        ],
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI 官方",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": False,
        "notes": "自动适配 o1/o3/o4-mini/gpt-5 无 temperature 与 max_completion_tokens 方言",
        "presets": [
            {"id": "gpt-4o", "label": "gpt-4o（视觉主力）", "vision": True, "reasoning": False},
            {"id": "gpt-4.1", "label": "gpt-4.1（精准代码/视觉）", "vision": True, "reasoning": False},
            {"id": "o4-mini", "label": "o4-mini（推理+视觉）", "vision": True, "reasoning": True},
        ],
    },
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini（OpenAI 兼容接口）",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": False,
        "notes": "原生多模态工程图理解强，支持 Gemini 2.5 Pro / Flash",
        "presets": [
            {"id": "gemini-2.5-pro", "label": "gemini-2.5-pro（高精度视觉）", "vision": True, "reasoning": True},
            {"id": "gemini-2.5-flash", "label": "gemini-2.5-flash（高速视觉）", "vision": True, "reasoning": False},
        ],
    },
    "openrouter": {
        "id": "openrouter",
        "label": "OpenRouter 聚合网关",
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "requires_api_key": True,
        "allows_custom_base_url": False,
        "direct_no_proxy": False,
        "notes": "单 Key 接入 Gemini / Claude / GPT / Qwen 全家桶",
        "presets": [
            {"id": "google/gemini-2.5-pro", "label": "google/gemini-2.5-pro", "vision": True, "reasoning": True},
            {"id": "anthropic/claude-sonnet-4", "label": "anthropic/claude-sonnet-4", "vision": True, "reasoning": False},
            {"id": "openai/gpt-4o", "label": "openai/gpt-4o", "vision": True, "reasoning": False},
        ],
    },
    "ollama": {
        "id": "ollama",
        "label": "本地 Ollama（免 Key 离线模型）",
        "endpoint": "http://127.0.0.1:11434/v1/chat/completions",
        "requires_api_key": False,
        "allows_custom_base_url": True,
        "direct_no_proxy": True,
        "notes": "仅限本机回环地址，无需 API Key，零数据外发",
        "presets": [
            {"id": "qwen2.5vl:7b", "label": "qwen2.5vl:7b（本地视觉）", "vision": True, "reasoning": False},
            {"id": "qwen2.5-coder:14b", "label": "qwen2.5-coder:14b（本地代码）", "vision": False, "reasoning": False},
            {"id": "llama3.2-vision", "label": "llama3.2-vision（本地视觉）", "vision": True, "reasoning": False},
        ],
    },
    "lmstudio": {
        "id": "lmstudio",
        "label": "本地 LM Studio（免 Key 离线模型）",
        "endpoint": "http://127.0.0.1:1234/v1/chat/completions",
        "requires_api_key": False,
        "allows_custom_base_url": True,
        "direct_no_proxy": True,
        "notes": "仅限本机回环地址（默认 1234 端口），无需 API Key，支持本地 GGUF/MLX 模型",
        "presets": [
            {"id": "qwen2.5-vl-7b-instruct", "label": "qwen2.5-vl-7b-instruct（本地视觉）", "vision": True, "reasoning": False},
            {"id": "qwen2.5-coder-14b-instruct", "label": "qwen2.5-coder-14b-instruct（本地代码）", "vision": False, "reasoning": False},
        ],
    },
    "custom": {
        "id": "custom",
        "label": "自定义 OpenAI 兼容中转站",
        "endpoint": "",
        "requires_api_key": True,
        "allows_custom_base_url": True,
        "direct_no_proxy": False,
        "notes": "填写任意兼容 /v1/chat/completions 的 HTTPS 地址（或本机回环 HTTP）",
        "presets": [],
    },
}

PROVIDERS: dict[str, str] = {pid: spec["endpoint"] for pid, spec in PROVIDER_CATALOG.items()}
DIRECT_PROVIDERS: frozenset[str] = frozenset(
    pid for pid, spec in PROVIDER_CATALOG.items() if spec.get("direct_no_proxy")
)


def provider_requires_key(provider: str | None) -> bool:
    """Return True if the provider requires a non-empty API key (False for local Ollama)."""
    spec = PROVIDER_CATALOG.get(str(provider or "").strip())
    if spec is None:
        return True
    return bool(spec.get("requires_api_key", True))


def _is_loopback_host(host: str) -> bool:
    h = str(host or "").strip().lower().strip("[]")
    if h in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _is_blocked_non_loopback_ip(host: str) -> bool:
    """Reject RFC1918 LAN, link-local (169.254.169.254 metadata), unspecified (0.0.0.0), and multicast IPs."""
    h = str(host or "").strip().lower().strip("[]")
    if not h:
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return h.endswith(".local") or h.endswith(".internal")
    if ip.is_loopback:
        return False
    return (
        ip.is_private
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or ip.is_reserved
    )


def normalize_and_validate_base_url(provider: str, base_url: str | None = None) -> str:
    """Resolve and strictly validate the chat/completions endpoint URL for a provider."""
    pid = str(provider or "").strip()
    if pid not in PROVIDER_CATALOG:
        raise ValueError(f"不支持的 AI 服务：{provider!r}")
    spec = PROVIDER_CATALOG[pid]
    raw = str(base_url or "").strip()

    if not raw:
        if spec["endpoint"]:
            return spec["endpoint"]
        raise ValueError("自定义中转站必须填写接口地址（Base URL，例如 https://api.example.com/v1）。")

    if not spec["allows_custom_base_url"]:
        # Allow passing back the exact canonical endpoint transparently
        if raw == spec["endpoint"]:
            return raw
        raise ValueError(f"服务 {pid} 使用固定官方接口地址；如需自定义网关请选择「自定义 OpenAI 兼容中转站」。")

    if len(raw) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in raw):
        raise ValueError("自定义接口地址包含非法字符或超长。")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("接口地址必须以 https://（或本机 http://127.0.0.1）开头。")
    if parsed.username or parsed.password:
        raise ValueError("接口地址禁止内嵌用户名或密码凭据。")
    if not parsed.hostname:
        raise ValueError("接口地址缺少有效主机名。")
    if parsed.query or parsed.fragment:
        raise ValueError("接口地址不能包含查询参数或锚点片段。")

    is_loop = _is_loopback_host(parsed.hostname)
    if pid in ("ollama", "lmstudio") and not is_loop:
        raise ValueError(f"本地 {pid} 服务仅允许本机回环地址（127.0.0.1 / localhost）。")
    if scheme == "http" and not is_loop:
        raise ValueError("远程自定义网关必须使用 HTTPS 加密协议（仅本机回环地址允许 HTTP）。")
    if _is_blocked_non_loopback_ip(parsed.hostname):
        raise ValueError("出于安全边界保护，禁止将自定义网关指向内网/链路本地或云元数据地址。")

    path = (parsed.path or "").rstrip("/")
    if not path:
        path = "/v1/chat/completions"
    elif path.endswith("/chat/completions"):
        pass
    elif path.endswith(("/v1", "/v4", "/openai", "/compatible-mode/v1")):
        path = path + "/chat/completions"
    else:
        path = path + "/chat/completions"

    return urlunparse((scheme, parsed.netloc, path, "", "", ""))


def validate_provider_credentials(
    provider: str,
    model: str,
    authorization: str | None = None,
    *,
    base_url: str | None = None,
) -> tuple[str, str]:
    """Validate provider, model, optional custom base_url, and Bearer key. Returns (key, endpoint_url)."""
    pid = str(provider or "").strip()
    mod = str(model or "").strip()
    if pid not in PROVIDER_CATALOG or not mod or not MODEL_NAME_RE.fullmatch(mod):
        raise ValueError("请填写已选 AI 服务的有效模型名称。")
    endpoint = normalize_and_validate_base_url(pid, base_url)
    spec = PROVIDER_CATALOG[pid]

    scheme, _, key = (authorization or "").partition(" ")
    if not spec["requires_api_key"]:
        # Local Ollama: allow empty or optional local token
        clean_key = key.strip() if scheme.lower() == "bearer" and key.strip() else "ollama"
        if not 1 <= len(clean_key) <= 512 or not all(33 <= ord(c) <= 126 for c in clean_key):
            raise ValueError("本地模型令牌格式无效。")
        return clean_key, endpoint

    if scheme.lower() != "bearer" or not 1 <= len(key) <= 512 or not all(33 <= ord(c) <= 126 for c in key):
        raise ValueError("请填写所选 AI 服务的 API Key。")
    return key, endpoint


def normalize_fallback_models(raw: Any, primary_model: str = "") -> tuple[str, ...]:
    """Normalize optional backup model chain (list or comma-separated string, max 4 unique valid models)."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        parts = [x.strip() for x in re.split(r"[,，;；\r\n]+", raw) if x.strip()]
    elif isinstance(raw, (list, tuple)):
        parts = [str(x or "").strip() for x in raw if str(x or "").strip()]
    else:
        raise ValueError("备用模型列表格式无效。")
    prim = str(primary_model or "").strip()
    out: list[str] = []
    for item in parts:
        if not MODEL_NAME_RE.fullmatch(item):
            raise ValueError(f"备用模型名称无效：{item!r}")
        if item == prim or item in out:
            continue
        out.append(item)
        if len(out) >= 4:
            break
    return tuple(out)


def resolve_model_capabilities(provider: str, model: str, *, endpoint: str = "") -> dict[str, Any]:
    """Infer exact OpenAI-compatible request dialect & capabilities for (provider, model)."""
    pid = str(provider or "").strip().lower()
    mod = str(model or "").strip()
    low = mod.lower()
    spec = PROVIDER_CATALOG.get(pid, {})

    # 1. Vision capability
    supports_vision: bool | None = None
    for preset in spec.get("presets") or []:
        if str(preset["id"]).lower() == low:
            supports_vision = bool(preset.get("vision"))
            break
    if supports_vision is None:
        if pid == "deepseek" or any(k in low for k in ("deepseek-chat", "deepseek-reasoner", "deepseek-r1", "o3-mini", "qwen-coder", "qwen2.5-coder")):
            supports_vision = False
        elif any(k in low for k in ("vl", "vision", "gpt-4o", "gpt-4.1", "o4-mini", "gemini", "claude-3", "claude-sonnet-4", "claude-opus-4", "kimi-k3", "intern-s", "glm-4v", "glm-4.5v", "pixtral")):
            supports_vision = True

    # 2. Reasoning / temperature / max_tokens dialect
    is_openai_reasoning = bool(re.match(r"^(?:openai/)?(?:o1|o3|o4|gpt-5)(?:[-_.]|$)", low))
    is_deepseek_reasoner = "deepseek-reasoner" in low or "deepseek-r1" in low
    supports_temperature = not (is_openai_reasoning or is_deepseek_reasoner)
    max_tokens_field = "max_completion_tokens" if (is_openai_reasoning and pid == "openai") else "max_tokens"

    # 3. Thinking suppression extensions (prevent multi-minute token burn on structured CAD JSON)
    thinking_payload: dict[str, Any] = {}
    if pid == "discovery":
        thinking_payload = {"chat_template_kwargs": {"enable_thinking": False}}
    elif pid == "qwen" and ("qwen3" in low or "qwq" in low):
        thinking_payload = {"enable_thinking": False}

    # 4. Proxy bypass for domestic direct APIs or loopback local endpoints
    ep = endpoint or spec.get("endpoint", "")
    is_loop = bool(ep and _is_loopback_host(urlparse(ep).hostname or ""))
    bypass_proxy = bool(spec.get("direct_no_proxy")) or is_loop

    return {
        "provider": pid,
        "model": mod,
        "supports_vision": supports_vision,
        "supports_temperature": supports_temperature,
        "max_tokens_field": max_tokens_field,
        "thinking_payload": thinking_payload,
        "bypass_proxy": bypass_proxy,
        "requires_api_key": bool(spec.get("requires_api_key", True)),
        "is_loopback": is_loop,
    }


def build_chat_payload(
    provider: str,
    model: str,
    system: str,
    message: Any,
    *,
    stream: bool = False,
    temperature: float | None = None,
    max_tokens: int | None = None,
    endpoint: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Construct dialect-accurate chat completions payload + resolved capability metadata."""
    caps = resolve_model_capabilities(provider, model, endpoint=endpoint)
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": message},
        ],
    }
    if temperature is not None and caps["supports_temperature"]:
        payload["temperature"] = temperature
    if max_tokens is not None and int(max_tokens) > 0:
        payload[caps["max_tokens_field"]] = int(max_tokens)
    for k, v in (caps.get("thinking_payload") or {}).items():
        payload[k] = deepcopy(v)
    if stream:
        payload["stream"] = True
    return payload, caps


def downgrade_payload_for_400(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Safely strip optional extension parameters on HTTP 400/422 for maximal cross-gateway compatibility."""
    cand = deepcopy(payload)
    removed: list[str] = []
    for opt_key in ("chat_template_kwargs", "enable_thinking"):
        if opt_key in cand:
            cand.pop(opt_key, None)
            removed.append(opt_key)
    if removed:
        return cand, f"移除扩展参数 {','.join(removed)}"
    if "temperature" in cand:
        cand.pop("temperature", None)
        return cand, "移除推理模型不兼容的 temperature"
    if "max_completion_tokens" in cand:
        val = cand.pop("max_completion_tokens")
        cand["max_tokens"] = val
        return cand, "max_completion_tokens 降级为 max_tokens"
    if cand.get("stream") is True:
        cand.pop("stream", None)
        return cand, "关闭 SSE stream 改用普通 JSON 响应"
    return None, ""


def get_provider_catalog_public() -> list[dict[str, Any]]:
    """Return UI-safe provider & preset catalog (zero secrets)."""
    return [
        {
            "id": spec["id"],
            "label": spec["label"],
            "default_endpoint": spec["endpoint"],
            "requires_api_key": bool(spec["requires_api_key"]),
            "allows_custom_base_url": bool(spec["allows_custom_base_url"]),
            "direct_no_proxy": bool(spec["direct_no_proxy"]),
            "notes": spec["notes"],
            "presets": list(spec["presets"]),
        }
        for spec in PROVIDER_CATALOG.values()
    ]


def _normalize_loopback_origin(raw_url: str | None, default_origin: str, label: str) -> str:
    """Validate and extract scheme://host[:port] strictly for loopback local LLM daemons."""
    text = str(raw_url or "").strip() or default_origin
    if len(text) > 256 or any(ord(c) < 33 or ord(c) > 126 for c in text):
        raise ValueError(f"{label} 地址格式无效。")
    parsed = urlparse(text)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{label} 地址必须为本机 http://127.0.0.1:... 形式。")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(f"{label} 地址禁止包含凭据或查询参数。")
    if not _is_loopback_host(parsed.hostname):
        raise ValueError(f"安全限制：{label} 本地模型探测仅允许本机回环地址（127.0.0.1 / localhost）。")
    return urlunparse((scheme, parsed.netloc, "", "", "", "")).rstrip("/")


def _infer_local_vision(model_id: str) -> bool:
    low = str(model_id or "").lower()
    return any(
        tok in low
        for tok in (
            "vl", "vision", "llava", "minicpm-v", "internvl", "bakllava",
            "moondream", "gemma3", "pixtral", "qwen2.5vl", "qwen3-vl",
        )
    )


def discover_local_llm_models(
    *,
    ollama_base_url: str | None = None,
    lmstudio_base_url: str | None = None,
    timeout_s: float = 1.5,
    opener=None,
) -> dict[str, Any]:
    """Safely probe loopback-only Ollama (/api/tags) and LM Studio (/v1/models) daemons.

    Zero cloud traffic, bypasses system HTTP proxies, strictly enforces loopback hosts,
    and degrades cleanly when neither daemon is running.
    """
    import json as _json
    import urllib.request as _ureq

    ollama_origin = _normalize_loopback_origin(ollama_base_url, "http://127.0.0.1:11434", "Ollama")
    lms_origin = _normalize_loopback_origin(lmstudio_base_url, "http://127.0.0.1:1234", "LM Studio")
    http_opener = opener if opener is not None else _ureq.build_opener(_ureq.ProxyHandler({}))
    tout = max(0.3, min(float(timeout_s or 1.5), 5.0))

    def _fetch_json(url: str) -> tuple[bool, Any, str]:
        req = _ureq.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with http_opener.open(req, timeout=tout) as resp:
                raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            return True, _json.loads(raw), ""
        except Exception as exc:
            return False, None, str(exc)[:180]

    backends: list[dict[str, Any]] = []
    all_models: list[dict[str, Any]] = []

    # 1. Ollama native /api/tags
    ok_ol, data_ol, err_ol = _fetch_json(f"{ollama_origin}/api/tags")
    ol_models: list[dict[str, Any]] = []
    if ok_ol and isinstance(data_ol, dict):
        for item in data_ol.get("models") or []:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("name") or item.get("model") or "").strip()
            if not mid or not MODEL_NAME_RE.fullmatch(mid):
                continue
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            size_b = item.get("size")
            size_gb = round(float(size_b) / (1024 ** 3), 2) if isinstance(size_b, (int, float)) and size_b > 0 else None
            vis = _infer_local_vision(mid)
            entry = {
                "provider": "ollama",
                "id": mid,
                "label": f"{mid}（{'视觉+文本' if vis else '文本'}" + (f" · {size_gb}GB" if size_gb else "") + "）",
                "vision": vis,
                "size_gb": size_gb,
                "parameter_size": str(details.get("parameter_size") or ""),
                "family": str(details.get("family") or ""),
                "base_url": f"{ollama_origin}/v1",
            }
            ol_models.append(entry)
            all_models.append(entry)
    backends.append({
        "provider": "ollama",
        "label": "本地 Ollama",
        "origin": ollama_origin,
        "base_url": f"{ollama_origin}/v1",
        "reachable": bool(ok_ol),
        "model_count": len(ol_models),
        "models": ol_models,
        "error": "" if ok_ol else err_ol,
    })

    # 2. LM Studio /v1/models
    ok_lms, data_lms, err_lms = _fetch_json(f"{lms_origin}/v1/models")
    lms_models: list[dict[str, Any]] = []
    if ok_lms and isinstance(data_lms, dict):
        for item in data_lms.get("data") or []:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid or not MODEL_NAME_RE.fullmatch(mid):
                continue
            vis = _infer_local_vision(mid)
            entry = {
                "provider": "lmstudio",
                "id": mid,
                "label": f"{mid}（LM Studio · {'视觉+文本' if vis else '文本'}）",
                "vision": vis,
                "size_gb": None,
                "parameter_size": "",
                "family": "",
                "base_url": f"{lms_origin}/v1",
            }
            lms_models.append(entry)
            all_models.append(entry)
    backends.append({
        "provider": "lmstudio",
        "label": "本地 LM Studio",
        "origin": lms_origin,
        "base_url": f"{lms_origin}/v1",
        "reachable": bool(ok_lms),
        "model_count": len(lms_models),
        "models": lms_models,
        "error": "" if ok_lms else err_lms,
    })

    # Prefer a local vision model when available so both drawing reading and text modeling work offline
    recommended = next((m for m in all_models if m.get("vision")), None) or (all_models[0] if all_models else None)
    if recommended:
        guidance = f"已探测到 {len(all_models)} 个本机离线模型，推荐直接选用 {recommended['provider']} / {recommended['id']}（免 Key、零配额消耗）。"
    else:
        guidance = (
            "未检测到正在运行的本机 Ollama (11434) 或 LM Studio (1234)。"
            "可启动本机模型服务后重试探测；即使不配任何 AI，也可直接使用「本地解析」、积木建模与外部 .STEP 离线体检/出图。"
        )
    return {
        "ok": True,
        "found_count": len(all_models),
        "backends": backends,
        "models": all_models,
        "recommended": recommended,
        "offline_guidance": guidance,
    }
