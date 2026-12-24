"""Local Windows user profile for the workbench's AI connection."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import tempfile
import threading

from . import model_adapters
from .part_intake import provider_key


class SettingsError(RuntimeError):
    pass


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _dpapi(data, *, encrypt):
    if os.name != "nt":
        raise OSError("Windows DPAPI unavailable")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    operation = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    operation.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    operation.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(len(data), ctypes.addressof(buffer))
    result = _DataBlob()
    try:
        # No UI and no machine-wide access. Windows binds the data to this account.
        if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(data))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel32.LocalFree(result.data)


@dataclass(frozen=True)
class Profile:
    provider: str
    model: str
    key: str = field(repr=False)
    base_url: str = ""
    fallback_models: tuple[str, ...] = ()

    @property
    def authorization(self):
        return ("Bearer " + self.key) if self.key else ""


class AISettings:
    def __init__(self, path=None):
        data_dir = os.environ.get("LOCALAPPDATA")
        self.path = Path(path) if path is not None else (
            Path(data_dir) / "AI Modeling Robot" / "workbench-ai.bin" if data_dir else None
        )
        self._lock = threading.Lock()

    def load(self):
        if self.path is None:
            return None
        try:
            encrypted = self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            raise SettingsError("无法读取本机 AI 设置。") from None
        try:
            raw = json.loads(_dpapi(encrypted, encrypt=False))
            if not isinstance(raw, dict):
                raise ValueError("invalid profile payload")
            prov = str(raw.get("provider") or "").strip()
            mod = str(raw.get("model") or "").strip()
            key_val = str(raw.get("key") or "")
            base_url_raw = str(raw.get("base_url") or "").strip()
            fallbacks = model_adapters.normalize_fallback_models(raw.get("fallback_models"), mod)
            resolved_url = model_adapters.normalize_and_validate_base_url(prov, base_url_raw) if base_url_raw else ""
            auth = ("Bearer " + key_val) if key_val else ""
            valid_key, _ = model_adapters.validate_provider_credentials(prov, mod, auth, base_url=resolved_url or None)
            return Profile(prov, mod, valid_key, base_url=resolved_url, fallback_models=fallbacks)
        except (OSError, ValueError, TypeError, AttributeError):
            raise SettingsError("本机 AI 设置无法解密或格式无效。请重新保存，或切换到本地解析。") from None

    def save(self, provider, model, authorization, *, base_url="", fallback_models=None):
        with self._lock:
            if not provider:
                if self.path is not None:
                    try:
                        self.path.unlink(missing_ok=True)
                    except OSError:
                        raise SettingsError("无法清除本机 AI 设置。") from None
                return None
            clean_url = str(base_url or "").strip()
            resolved_url = model_adapters.normalize_and_validate_base_url(provider, clean_url) if clean_url else ""
            if provider == "custom" and not resolved_url:
                raise ValueError("自定义中转站必须填写接口地址（Base URL）。")
            if not authorization:
                old = self.load()
                # Security boundary: never reuse a saved key if switching custom base_url to another host!
                same_target = (
                    old is not None
                    and old.provider == provider
                    and (provider != "custom" or old.base_url == resolved_url)
                )
                if same_target:
                    authorization = old.authorization
            key, _ = model_adapters.validate_provider_credentials(provider, model, authorization, base_url=resolved_url or None)
            fallbacks = model_adapters.normalize_fallback_models(fallback_models, model)
            profile = Profile(provider, model, key, base_url=resolved_url, fallback_models=fallbacks)
            try:
                self._write(profile)
            except OSError:
                raise SettingsError("无法加密保存本机 AI 设置。请检查 Windows 用户目录权限。") from None
            return profile

    def _write(self, profile):
        if self.path is None:
            raise OSError("Local AppData unavailable")
        payload = json.dumps({
            "provider": profile.provider,
            "model": profile.model,
            "key": profile.key,
            "base_url": profile.base_url,
            "fallback_models": list(profile.fallback_models),
        })
        encrypted = _dpapi(payload.encode("utf-8"), encrypt=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as out:
                pending = Path(out.name)
                out.write(encrypted)
                out.flush()
                os.fsync(out.fileno())
            os.replace(pending, self.path)
            pending = None
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
