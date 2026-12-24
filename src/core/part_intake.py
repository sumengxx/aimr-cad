"""Recommend a supported part and interpret answers without giving the model CAD access."""

from base64 import b64encode
import errno
from http.client import HTTPException
from io import BytesIO
import json
import os
import re
import socket
import ssl
import threading
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ai.instruction_schema import parse_json_object
from . import ai_protocol, model_adapters
from .part_task import FAMILY_FIELDS, FLANGE, PLATE, SHAFT_FIT


PROVIDERS = model_adapters.PROVIDERS
DIRECT_PROVIDERS = model_adapters.DIRECT_PROVIDERS
_LAST_CALL_TLS = threading.local()
_FAILOVER_ERROR_CODES = frozenset({
    "rate_limit", "timeout", "connection_interrupted", "unreachable",
    "http_500", "http_502", "http_503", "http_504", "http_404", "invalid_response",
})


def get_last_call_meta() -> dict:
    """Return honest provider/model/failover metadata for the most recent AI call in this thread."""
    meta = getattr(_LAST_CALL_TLS, "meta", None)
    return dict(meta) if isinstance(meta, dict) else {}
_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_DIRECT = re.compile(rf"({_NUMBER})\s*(?:mm|毫米)?", re.IGNORECASE)
_NUMBERS = re.compile(_NUMBER)
_ANSWER_FIELDS = {label: field for fields in FAMILY_FIELDS.values() for field, label in fields.items()}
_ANSWER_FIELDS.update({"安装孔直径": "bolt_d", "安装孔径": "bolt_d", "中心孔直径": "bore_d",
                       "横向孔距": "pitch_x", "纵向孔距": "pitch_y"})
# Match longer labels first so 腹板厚度 is not interpreted as 板厚.
_ANSWER_LABEL = re.compile("|".join(map(re.escape, sorted(_ANSWER_FIELDS, key=len, reverse=True))))
_INEXACT_ANSWER = re.compile(
    r"不要|不是|不取|不按|不能|不用|别用|不选|不低于|不高于|不[大小]于|不少于|不超过|"
    r"至少|至多|最多|最少|上限|下限|最大|最小|[大小]于|超过|以上|以下|左右|大约|约为?|"
    r"[<>≤≥≈~±]|\b(?:not|at least|at most|less than|more than|about|approx)\b", re.IGNORECASE,
)
_EXPLICIT = re.compile(rf"(?<![0-9a-z.+-])({_NUMBER})\s*(?:mm|毫米)(?![0-9a-z²³^])", re.IGNORECASE)
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_ANSWER_ERROR = "请直接回答一个毫米数值，例如 8 mm。"
_TEXT_TIMEOUT = 120
_LLM_TIMEOUT = 180
_PROBE_TIMEOUT = 60
_SYSTEM = (
    "你正在辅助填写 SolidWorks 建模需求。仅解释当前追问的回答，不提出尺寸、不推断或换算。"
    "只有当用户明确给出本题的一个毫米尺寸时，逐字摘录数字和 mm 或毫米单位。"
    "有否定、歧义、多个候选、指定其他尺寸或非毫米时返回 null。"
    '只返回 JSON 对象 {"measurement": "摘录"} 或 {"measurement": null}。'
)
_ROUTE_SYSTEM = (
    "根据用户原句推荐一条 SolidWorks 建模路线。只能推荐下列三种结构："
    f" {PLATE} 是矩形平板，四角有四个等径、对称分布的普通通孔；"
    f" {FLANGE} 是圆形平板法兰，有一个中心通孔及分度圆上四个均布、等径的普通通孔；"
    f" {SHAFT_FIT} 是两个零件组成的小装配：固定的直圆柱通孔轴套与一根等径圆轴。"
    "两件同心且底端面齐平，有径向间隙，轴可绕自身轴线旋转。"
    "有轴在圆柱套筒里转动或类似用途时可以推荐；单独做轴、外壳、通孔零件或孔轴工装整体不算此路线。"
    "如果用途与其中一种相符，即使没有说出零件名称或尺寸不全，也可以推荐。"
    "若用途无法区分、明确要求其它形状、数量、配合或额外特征（螺纹、沉孔、台阶、弯折等），"
    "或有条件冲突、否定、非毫米或公差要求，返回 null。轴承、过盈、键连接、轴向滑动均不适用。"
    "不要改写输入、补数值、换算或给出建模指令。只返回 JSON 对象 "
    f'{{"family": "{PLATE}"}}、{{"family": "{FLANGE}"}}、{{"family": "{SHAFT_FIT}"}} 或 {{"family": null}}。'
)


class ProviderError(RuntimeError):
    def __init__(self, message, code="invalid_response"):
        super().__init__(message)
        self.code = code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _opener_handlers(provider, *, bypass_proxy=None):
    handlers = [_NoRedirect()]
    direct = (provider in DIRECT_PROVIDERS) if bypass_proxy is None else bool(bypass_proxy)
    if direct and os.environ.get("AIMR_USE_SYSTEM_PROXY") != "1":
        handlers.insert(0, ProxyHandler({}))
    return handlers


def _ask_provider(provider, model, key, question, answer, *, base_url=None, fallback_models=None):
    message = json.dumps({"question": question["prompt"], "answer": answer}, ensure_ascii=False)
    kwargs = {"timeout": _TEXT_TIMEOUT, "stream": True}
    if base_url:
        kwargs["base_url"] = base_url
    if fallback_models:
        kwargs["fallback_models"] = fallback_models
    return _complete(provider, model, key, _SYSTEM, message, **kwargs)


def _read_sse_content(response, *, deadline, max_bytes=2 * 1024 * 1024):
    chunks = []
    reasoning_chunks = []
    total = 0
    while True:
        if time.monotonic() > deadline:
            raise TimeoutError("stream deadline exceeded")
        line = response.readline(64 * 1024)
        if not line:
            break
        total += len(line)
        if total > max_bytes:
            raise ValueError("stream response too large")
        text = line.decode("utf-8", errors="replace").strip()
        if not text or text.startswith(":"):
            continue
        if not text.startswith("data:"):
            continue
        payload = text[5:].strip()
        if payload == "[DONE]":
            break
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            # Some OpenAI-compatible relays emit heartbeat/keepalive payloads on `data:` lines.
            continue
        if not isinstance(event, dict):
            continue
        choices = event.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or choices[0].get("message") or {}
        if not isinstance(delta, dict):
            continue
        piece = delta.get("content")
        if isinstance(piece, str) and piece:
            chunks.append(piece)
        elif isinstance(piece, list):
            txt = ai_protocol.extract_provider_text(piece)
            if txt:
                chunks.append(txt)
        rpiece = delta.get("reasoning_content")
        if isinstance(rpiece, str) and rpiece:
            reasoning_chunks.append(rpiece)
    joined = "".join(chunks)
    return joined if joined.strip() else "".join(reasoning_chunks)


def _complete_single(provider, model, key, system, message, *, endpoint, timeout=20, stream=False,
                     temperature=None, max_tokens=None, retries=0):
    payload, caps = model_adapters.build_chat_payload(
        provider, model, system, message,
        stream=stream, temperature=temperature, max_tokens=max_tokens, endpoint=endpoint,
    )
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    if stream:
        headers["Accept"] = "text/event-stream, application/json"
    attempts = max(1, int(retries or 0) + 1)
    downgrades = []
    last_err = None
    cur_payload = payload
    max_downgrades = 2
    attempt = 0
    while attempt < attempts:
        attempt += 1
        cur_stream = bool(cur_payload.get("stream"))
        body = json.dumps(cur_payload).encode("utf-8")
        request = Request(endpoint, data=body, headers=headers, method="POST")
        deadline = time.monotonic() + timeout
        try:
            with build_opener(*_opener_handlers(provider, bypass_proxy=caps["bypass_proxy"])).open(request, timeout=timeout) as response:
                if cur_stream and "text/event-stream" in (response.headers.get("Content-Type") or "").lower():
                    content = _read_sse_content(response, deadline=deadline)
                    return parse_json_object(content), downgrades
                raw = response.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ValueError("response too large")
            if cur_stream and raw.lstrip().startswith((b"data:", b":")):
                from io import BytesIO as _BytesIO
                return parse_json_object(_read_sse_content(_BytesIO(raw), deadline=deadline)), downgrades
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("non-dict response")
            if isinstance(data.get("error"), dict) and not data.get("choices"):
                err_obj = data["error"]
                err_code_raw = str(err_obj.get("code") or err_obj.get("type") or "").lower()
                if "rate" in err_code_raw or "429" in err_code_raw:
                    raise ProviderError("AI 服务限流，请稍后重试或切换备用模型。", "rate_limit")
                if "auth" in err_code_raw or "key" in err_code_raw or "permission" in err_code_raw:
                    raise ProviderError("AI 服务拒绝了密钥或模型权限，请核对设置。", "access_denied")
                raise ProviderError("AI 服务返回错误响应，请核对所选模型或稍后重试。", "invalid_response")
            choices = data.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ValueError("empty choices")
            msg_obj = choices[0].get("message") or {}
            msg_content = msg_obj.get("content")
            extracted = ai_protocol.extract_provider_text(msg_content)
            if not extracted.strip() and isinstance(msg_obj.get("reasoning_content"), str):
                extracted = msg_obj["reasoning_content"]
            return parse_json_object(extracted), downgrades
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise ProviderError("AI 服务拒绝了密钥或模型权限，请核对设置。", "access_denied") from None
            if exc.code == 429:
                raise ProviderError("AI 服务返回 HTTP 429，请稍后重试或核对该模型的额度和并发限制。", "rate_limit") from None
            if exc.code == 413:
                raise ProviderError("AI 服务返回 HTTP 413，请减少图页或参考资料。", "request_too_large") from None
            if exc.code in (400, 422) and len(downgrades) < max_downgrades:
                next_payload, reason = model_adapters.downgrade_payload_for_400(cur_payload)
                if next_payload is not None:
                    downgrades.append(reason)
                    cur_payload = next_payload
                    attempt -= 1  # Dialect downgrade does not consume retry count
                    continue
            hint = ("请核对所选模型与请求格式。" if exc.code in (400, 415, 422)
                    else "可从当前任务重试，或核对服务设置。")
            last_err = ProviderError(f"AI 服务返回 HTTP {exc.code}，{hint}", f"http_{exc.code}")
            if exc.code < 500 or attempt >= attempts:
                raise last_err from None
        except (URLError, OSError, HTTPException) as exc:
            last_err = _transport_error(exc)
            if last_err.code not in ("timeout", "connection_interrupted") or attempt >= attempts:
                raise last_err from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            last_err = ProviderError("AI 返回了无法读取的答复，请重试或核对模型设置。")
            if attempt >= attempts:
                raise last_err from None
    raise last_err or ProviderError("AI 未返回有效答复。")


def _complete(provider, model, key, system, message, *, timeout=20, stream=False, temperature=None,
              max_tokens=None, retries=0, base_url=None, fallback_models=None):
    endpoint = model_adapters.normalize_and_validate_base_url(provider, base_url)
    backups = model_adapters.normalize_fallback_models(fallback_models, model) if fallback_models else ()
    candidates = (model, *backups)
    is_vision_msg = isinstance(message, list) and any(
        isinstance(p, dict) and p.get("type") == "image_url" for p in message
    )
    failover_chain = []
    last_err = None
    for idx, cand_model in enumerate(candidates):
        try:
            parsed, downgrades = _complete_single(
                provider, cand_model, key, system, message,
                endpoint=endpoint, timeout=timeout, stream=stream,
                temperature=temperature, max_tokens=max_tokens, retries=retries,
            )
            _LAST_CALL_TLS.meta = {
                "provider": provider,
                "requested_model": model,
                "effective_model": cand_model,
                "failover_used": idx > 0,
                "failover_chain": failover_chain,
                "downgrades": downgrades,
            }
            return parsed
        except ProviderError as exc:
            last_err = exc
            can_failover = (
                idx + 1 < len(candidates)
                and exc.code != "access_denied"
                and (exc.code in _FAILOVER_ERROR_CODES or (is_vision_msg and exc.code in ("http_400", "http_415", "http_422")))
            )
            if can_failover:
                failover_chain.append({"model": cand_model, "code": exc.code, "error": str(exc)})
                continue
            _LAST_CALL_TLS.meta = {
                "provider": provider,
                "requested_model": model,
                "effective_model": cand_model,
                "failover_used": idx > 0,
                "failover_chain": failover_chain,
                "error_code": exc.code,
            }
            raise
    raise last_err or ProviderError("AI 未返回有效答复。")


def _transport_error(error):
    reason = getattr(error, "reason", error)
    if isinstance(reason, TimeoutError):
        return ProviderError("AI 请求超时。资料仍在本机，可稍后重试。", "timeout")
    if isinstance(reason, socket.gaierror):
        return ProviderError("无法解析 AI 服务域名，请检查本机网络或 DNS。", "dns")
    if isinstance(reason, ssl.SSLEOFError):
        return ProviderError("AI 服务或本机代理在传输时断开了连接，可减少读图页后重试。", "connection_interrupted")
    if isinstance(reason, ssl.SSLError):
        return ProviderError("AI 服务的 TLS 连接失败，请检查本机代理或证书。", "tls")
    if isinstance(reason, ConnectionRefusedError):
        return ProviderError("未能建立到 AI 服务的连接，请检查本机网络或代理。", "connection_refused")
    if (isinstance(reason, (ConnectionError, HTTPException))
            or getattr(reason, "errno", None) in (errno.ECONNRESET, errno.ECONNABORTED, errno.EPIPE)
            or getattr(reason, "winerror", None) in (10053, 10054)):
        return ProviderError("与 AI 服务的连接中途断开，可稍后从当前任务重试。", "connection_interrupted")
    return ProviderError("暂时无法连接所选 AI，请检查本机网络或服务状态。", "unreachable")


def provider_key(provider, model, authorization, *, base_url=None):
    key, _endpoint = model_adapters.validate_provider_credentials(provider, model, authorization, base_url=base_url)
    return key


def complete_text_json(provider, model, authorization, system, message, *, timeout=_TEXT_TIMEOUT, temperature=None,
                       max_tokens=None, retries=0, base_url=None, fallback_models=None):
    key = provider_key(provider, model, authorization, base_url=base_url)
    kwargs = {"timeout": timeout, "stream": True}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if retries:
        kwargs["retries"] = retries
    if base_url:
        kwargs["base_url"] = base_url
    if fallback_models:
        kwargs["fallback_models"] = fallback_models
    return _complete(provider, model, key, system, message, **kwargs)


def complete_vision_json(provider, model, authorization, system, content_parts, *, timeout=_TEXT_TIMEOUT, temperature=0,
                         max_tokens=None, retries=0, base_url=None, fallback_models=None):
    key = provider_key(provider, model, authorization, base_url=base_url)
    kwargs = {"timeout": timeout, "stream": True, "temperature": temperature}
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if retries:
        kwargs["retries"] = retries
    if base_url:
        kwargs["base_url"] = base_url
    if fallback_models:
        kwargs["fallback_models"] = fallback_models
    return _complete(provider, model, key, system, content_parts, **kwargs)


def recommend_family(sentence, provider, model, authorization, *, base_url=None, fallback_models=None):
    result = complete_text_json(
        provider, model, authorization, _ROUTE_SYSTEM,
        json.dumps({"description": sentence}, ensure_ascii=False),
        base_url=base_url, fallback_models=fallback_models,
    )
    if set(result) != {"family"} or result["family"] not in (None, FLANGE, PLATE, SHAFT_FIT):
        raise ProviderError("AI 返回了无效的建模路线，请明确选择一种支持的类型。")
    return result["family"]


def interpret_answer(question, answer, provider=None, model=None, authorization=None, *,
                     base_url=None, fallback_models=None):
    answer = unicodedata.normalize("NFKC", answer).strip()
    if not 1 <= len(answer) <= 300:
        raise ValueError(_ANSWER_ERROR)
    direct = _DIRECT.fullmatch(answer)
    if direct:
        return float(direct.group(1))
    if provider is None:
        raise ValueError(_ANSWER_ERROR)
    explicit = list(_EXPLICIT.finditer(answer))
    if len(explicit) != 1 or len(_NUMBERS.findall(answer)) != 1:
        raise ValueError("请在回答里明确给出一个毫米尺寸。")
    if _INEXACT_ANSWER.search(answer):
        raise ValueError(f"回答可能包含否定、范围或近似值，请确认{question['label']}的单一设计尺寸。")
    if re.search(r"孔(?:直径|径)", answer) and question["field"] not in {"bolt_d", "bore_d", "large_d", "outer_hole_d", "hub_d"}:
        raise ValueError(f"当前询问的是{question['label']}，请单独给出该尺寸，孔径请另行填写。")
    for label in _ANSWER_LABEL.findall(answer):
        if _ANSWER_FIELDS[label] != question["field"]:
            raise ValueError(f"当前询问的是{question['label']}，回答中提到了{label}。请只回答{question['label']}的毫米数值。")
    key = provider_key(provider, model, authorization, base_url=base_url)
    result = _ask_provider(provider, model, key, question, answer,
                           base_url=base_url, fallback_models=fallback_models)
    if set(result) != {"measurement"} or result["measurement"] != explicit[0].group():
        raise ValueError("未能确认这条回答对应当前尺寸。" + _ANSWER_ERROR)
    return float(explicit[0].group(1))


def _probe_jpeg():
    from PIL import Image
    image = Image.new("RGB", (64, 64), "white")
    for x in range(16, 48):
        for y in range(16, 48):
            image.putpixel((x, y), (30, 80, 50))
    stream = BytesIO()
    image.save(stream, "JPEG", quality=85)
    return "data:image/jpeg;base64," + b64encode(stream.getvalue()).decode("ascii")


def probe_provider(provider, model, authorization, *, timeout=_PROBE_TIMEOUT, check_vision=True, base_url=None):
    """Test text and optional vision connectivity, JSON compliance, and latency for any R7 provider/model."""
    key, endpoint = model_adapters.validate_provider_credentials(provider, model, authorization, base_url=base_url)
    if type(timeout) is not int or not 5 <= timeout <= 120:
        raise ValueError("连通测试超时须在 5 至 120 秒之间。")
    caps = model_adapters.resolve_model_capabilities(provider, model, endpoint=endpoint)

    def run(system, message, limit, *, vision=False):
        started = time.monotonic()
        try:
            call_kw = {"timeout": limit, "stream": True}
            if base_url:
                call_kw["base_url"] = base_url
            result = _complete(provider, model, key, system, message, **call_kw)
            if result.get("vision" if vision else "ok") is not True:
                raise ProviderError("AI 未返回预期的测试结果。")
            meta = get_last_call_meta()
            out = {"ok": True, "latency_ms": round((time.monotonic() - started) * 1000)}
            if meta.get("downgrades"):
                out["downgrades"] = meta["downgrades"]
            return out
        except ProviderError as exc:
            return {
                "ok": False,
                "latency_ms": round((time.monotonic() - started) * 1000),
                "error": str(exc),
                "code": exc.code,
            }

    text_res = run('只返回 JSON 对象 {"ok": true}。', "连通测试", timeout)
    vision_res = None
    if check_vision:
        if caps.get("supports_vision") is False:
            vision_res = {
                "ok": False,
                "skipped": True,
                "latency_ms": 0,
                "code": "vision_unsupported",
                "error": "该模型为纯文本模型（不支持工程图视觉读图），文字建模可正常使用。",
            }
        else:
            vision_msg = [
                {"type": "text", "text": '查看这张测试图，只返回 JSON 对象 {"vision": true}。'},
                {"type": "image_url", "image_url": {"url": _probe_jpeg()}},
            ]
            vision_res = run('只返回 JSON 对象 {"vision": true}。', vision_msg, timeout, vision=True)
    overall = text_res["ok"] and (
        True if (vision_res is None or vision_res.get("skipped")) else bool(vision_res["ok"])
    )
    return {
        "provider": provider,
        "model": model,
        "base_url": base_url or "",
        "capabilities": {
            "supports_vision": caps["supports_vision"],
            "supports_temperature": caps["supports_temperature"],
            "max_tokens_field": caps["max_tokens_field"],
            "bypass_proxy": caps["bypass_proxy"],
            "requires_api_key": caps["requires_api_key"],
        },
        "ok": overall,
        "text": text_res,
        "vision": vision_res,
    }
