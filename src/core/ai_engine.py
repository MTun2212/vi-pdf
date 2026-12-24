"""Multi-Provider Advanced AI Engine (Google Gemini Interactions API, OpenAI-Compatible,
and Ollama Local Offline AI) with Windows DPAPI API-key encryption."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import requests

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_endpoint_url(url: str, sending_secret: bool = False) -> str:
    """Validate AI endpoint URL: only http/https allowed; require https for remote API keys."""
    cleaned = (url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL không hợp lệ (chỉ chấp nhận http:// hoặc https://).")
    host = (parsed.hostname or "").lower()
    if sending_secret and parsed.scheme != "https" and host not in _LOOPBACK_HOSTS:
        raise ValueError(
            "Bảo mật: Không cho phép gửi API Key qua HTTP không mã hóa tới máy chủ từ xa. Hãy dùng HTTPS."
        )
    return cleaned


def _sanitize_error_text(msg: str, secrets: Sequence[str] = ()) -> str:
    """Ensure API keys never leak into error messages or UI popups."""
    out = str(msg)
    for sec in secrets:
        if sec and len(sec) >= 6:
            out = out.replace(sec, "***")
    return out

# ------------------------------------------------------------------
# Curated Model Presets
# ------------------------------------------------------------------
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-carbon",
]

_GEMINI_TRANSIENT_MARKERS = (
    "503",
    "service_unavailable",
    "unavailable",
    "high demand",
    "overloaded",
    "404",
    "not_found",
    "not found",
    "timeout",
    "timed out",
    "readtimeout",
    "connecttimeout",
    "429",
    "resource_exhausted",
    "rate limit",
)


def _is_transient_gemini_error(err_text: str) -> bool:
    low = (err_text or "").lower()
    return any(tok in low for tok in _GEMINI_TRANSIENT_MARKERS)


def _format_gemini_error(exc: Exception, model: str, api_key: str) -> str:
    raw = _sanitize_error_text(str(exc), [api_key])
    low = raw.lower()
    if any(k in low for k in ("401", "403", "api_key_invalid", "invalid api key", "permission_denied", "unauthenticated")):
        return "API Key Gemini không hợp lệ hoặc bị từ chối quyền truy cập. Hãy kiểm tra lại trong 'Cài đặt AI'."
    if any(k in low for k in ("429", "resource_exhausted", "quota", "rate limit")):
        return (
            "API Gemini tạm thời hết hạn mức (HTTP 429). "
            "Vui lòng đợi 30–60 giây hoặc chọn model 'gemini-3.5-flash-lite' trong 'Cài đặt AI'."
        )
    if any(k in low for k in ("503", "service_unavailable", "high demand", "overloaded")):
        return (
            f"Máy chủ Gemini cho model '{model}' đang quá tải tạm thời (HTTP 503). "
            "Hãy thử lại sau ít phút hoặc chuyển sang 'gemini-3.5-flash-lite' trong 'Cài đặt AI'."
        )
    if any(k in low for k in ("404", "not_found", "not found")):
        return (
            f"Model Gemini '{model}' hiện không khả dụng trên Interactions API (HTTP 404). "
            "Hãy chuyển sang 'gemini-3.5-flash-lite' trong 'Cài đặt AI'."
        )
    if any(k in low for k in ("timeout", "timed out")):
        return (
            "Kết nối tới Google Gemini quá thời gian chờ. "
            "Hãy kiểm tra mạng hoặc chuyển sang model 'gemini-3.5-flash-lite' trong 'Cài đặt AI'."
        )
    return raw[:360]

OPENAI_MODELS = [
    "gpt-4o-mini",
    "gpt-4o",
    "deepseek-chat",
]

OLLAMA_DEFAULT_MODELS = [
    "qwen2.5:7b",
    "qwen2.5vl:7b",
    "gemma3:12b",
    "llama3.2-vision",
]


# ------------------------------------------------------------------
# Windows DPAPI Secret Encryption (Zero External Dependencies)
# ------------------------------------------------------------------
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(plain: str) -> str:
    if not plain:
        return ""
    if os.name != "nt":
        return "plain:" + base64.b64encode(plain.encode("utf-8")).decode("ascii")
    try:
        raw = plain.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DATA_BLOB(len(raw), buf)
        blob_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in),
            "PDFStudioAPIKey",
            None,
            None,
            None,
            0x01,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(blob_out),
        )
        if not ok:
            raise OSError("CryptProtectData failed")
        try:
            encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    except Exception as exc:
        raise RuntimeError(f"Không thể mã hóa API Key bằng Windows DPAPI: {exc}") from exc


def _dpapi_unprotect(encoded: str) -> str:
    if not encoded:
        return ""
    if encoded.startswith("dpapi:") and os.name == "nt":
        try:
            raw = base64.b64decode(encoded[6:])
            buf = ctypes.create_string_buffer(raw, len(raw))
            blob_in = _DATA_BLOB(len(raw), buf)
            blob_out = _DATA_BLOB()
            ok = ctypes.windll.crypt32.CryptUnprotectData(
                ctypes.byref(blob_in),
                None,
                None,
                None,
                None,
                0x01,
                ctypes.byref(blob_out),
            )
            if not ok:
                return ""
            try:
                plain = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            finally:
                ctypes.windll.kernel32.LocalFree(blob_out.pbData)
            return plain.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    if encoded.startswith(("plain:", "b64:")):
        try:
            return base64.b64decode(encoded.split(":", 1)[1]).decode("utf-8", errors="ignore")
        except Exception:
            return ""
    return encoded


# ------------------------------------------------------------------
# Configuration Persistence
# ------------------------------------------------------------------
@dataclass
class AISettings:
    provider: str = "gemini"  # 'gemini' | 'openai' | 'ollama'
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    ocr_default_mode: str = "offline"  # 'offline' | 'hybrid' | 'vision_ai'
    ocr_dpi: int = 200
    timeout_s: int = 90

    @classmethod
    def config_path(cls) -> Path:
        base = Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))
        return base / "PDFStudio" / "ai_config_v2.json"

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AISettings":
        p = path or cls.config_path()
        settings = cls()
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                for key in (
                    "provider",
                    "gemini_model",
                    "openai_base_url",
                    "openai_model",
                    "ollama_base_url",
                    "ollama_model",
                    "ocr_default_mode",
                    "ocr_dpi",
                    "timeout_s",
                ):
                    if key in data:
                        setattr(settings, key, data[key])
                settings.gemini_api_key = _dpapi_unprotect(data.get("gemini_api_key_enc", ""))
                settings.openai_api_key = _dpapi_unprotect(data.get("openai_api_key_enc", ""))
            except Exception:
                pass
        # Optional environment variable fallback (in-memory only; supports GEMINI_API_KEY & GOOGLE_API_KEY)
        if not settings.gemini_api_key:
            settings.gemini_api_key = (
                os.environ.get("GEMINI_API_KEY", "").strip()
                or os.environ.get("GOOGLE_API_KEY", "").strip()
            )
        if not settings.openai_api_key:
            settings.openai_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        return settings

    def save(self, path: Optional[Path] = None) -> None:
        p = path or self.config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": self.provider,
            "gemini_api_key_enc": _dpapi_protect(self.gemini_api_key.strip()),
            "gemini_model": self.gemini_model.strip() or DEFAULT_GEMINI_MODEL,
            "openai_api_key_enc": _dpapi_protect(self.openai_api_key.strip()),
            "openai_base_url": self.openai_base_url.strip() or "https://api.openai.com/v1",
            "openai_model": self.openai_model.strip() or "gpt-4o-mini",
            "ollama_base_url": self.ollama_base_url.strip() or "http://localhost:11434",
            "ollama_model": self.ollama_model.strip() or "qwen2.5:7b",
            "ocr_default_mode": self.ocr_default_mode,
            "ocr_dpi": int(self.ocr_dpi),
            "timeout_s": int(self.timeout_s),
        }
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# ------------------------------------------------------------------
# Helper: Extract clean JSON from LLM text
# ------------------------------------------------------------------
def extract_json_payload(raw_text: str) -> Any:
    """Parse JSON cleanly even if wrapped in ```json ... ``` fences."""
    s = (raw_text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        # Attempt to locate outermost {...} or [...]
        m = re.search(r"(\{.*\}|\[.*\])", s, flags=re.DOTALL)
        if m:
            return json.loads(m.group(1))
        raise


# ------------------------------------------------------------------
# Unified Multi-Provider AI Engine
# ------------------------------------------------------------------
class AIEngine:
    """Unified client supporting Google Gemini (Interactions API), OpenAI-Compatible, and Ollama."""

    def __init__(self, settings: Optional[AISettings] = None) -> None:
        self.settings = settings or AISettings.load()
        self.last_used_model: str = ""

    def reload_settings(self, settings: AISettings) -> None:
        self.settings = settings

    def is_configured(self) -> bool:
        p = self.settings.provider
        if p == "gemini":
            return bool(self.settings.gemini_api_key.strip())
        if p == "openai":
            return bool(self.settings.openai_api_key.strip() or "localhost" in self.settings.openai_base_url or "127.0.0.1" in self.settings.openai_base_url)
        if p == "ollama":
            return bool(self.settings.ollama_base_url.strip() and self.settings.ollama_model.strip())
        return False

    def active_provider_summary(self) -> str:
        p = self.settings.provider
        if p == "gemini":
            return f"Gemini ({self.settings.gemini_model})"
        if p == "openai":
            return f"OpenAI/API ({self.settings.openai_model})"
        return f"Ollama Offline ({self.settings.ollama_model})"

    def list_ollama_models(self, base_url: Optional[str] = None) -> List[str]:
        try:
            clean_base = validate_endpoint_url(base_url or self.settings.ollama_base_url, sending_secret=False)
            r = requests.get(f"{clean_base}/api/tags", timeout=5)
            r.raise_for_status()
            models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
            return models
        except Exception:
            return []

    # ------------------------------------------------------------------
    # Low-Level Unified Generate (Text + Optional Images + Optional JSON Schema)
    # ------------------------------------------------------------------
    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        images_png: Optional[Sequence[bytes]] = None,
        json_schema: Optional[Dict[str, Any]] = None,
        history: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> str:
        """Send a unified request to the active provider (Gemini / OpenAI-compatible / Ollama)."""
        provider = self.settings.provider
        if provider == "gemini":
            return self._call_gemini(prompt, system_instruction, images_png, json_schema, history)
        if provider == "openai":
            return self._call_openai(prompt, system_instruction, images_png, json_schema, history)
        if provider == "ollama":
            return self._call_ollama(prompt, system_instruction, images_png, json_schema, history)
        raise ValueError(f"Nhà cung cấp AI không hỗ trợ: {provider}")

    def _call_gemini(
        self,
        prompt: str,
        system_instruction: str,
        images_png: Optional[Sequence[bytes]],
        json_schema: Optional[Dict[str, Any]],
        history: Optional[Sequence[Tuple[str, str]]],
    ) -> str:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise RuntimeError("Chưa nhập Google Gemini API Key. Hãy mở 'Cài đặt AI' để cấu hình.")

        from google import genai

        requested_model = self.settings.gemini_model.strip() or DEFAULT_GEMINI_MODEL
        can_fallback = requested_model != DEFAULT_GEMINI_MODEL
        # Bound per-attempt timeout & retries so overloaded preview models fail fast and fall back
        base_timeout = max(12.0, float(self.settings.timeout_s))
        per_try_s = min(base_timeout, 25.0 if can_fallback else 60.0)
        retry_attempts = 1 if can_fallback else 2

        client = genai.Client(
            api_key=api_key,
            http_options={
                "timeout": int(per_try_s * 1000),
                "retry_options": {
                    "attempts": retry_attempts,
                    "initial_delay": 1.0,
                    "max_delay": 2.0,
                },
            },
        )

        # Build conversation text prefix if multi-turn history exists
        full_prompt = prompt
        if history:
            turns = []
            for role, content in history[-8:]:
                label = "Người dùng" if role == "user" else "Trợ lý"
                turns.append(f"{label}: {content}")
            turns.append(f"Người dùng: {prompt}")
            full_prompt = "\n\n".join(turns)

        if images_png:
            input_payload: Any = []
            for img_bytes in images_png:
                input_payload.append(
                    {
                        "type": "image",
                        "mime_type": "image/png",
                        "data": base64.b64encode(img_bytes).decode("ascii"),
                    }
                )
            input_payload.append({"type": "text", "text": full_prompt})
        else:
            input_payload = full_prompt

        kwargs: Dict[str, Any] = {
            "model": requested_model,
            "input": input_payload,
            "store": False,
            "timeout": per_try_s,
        }
        if system_instruction:
            kwargs["system_instruction"] = system_instruction
        if json_schema is not None:
            kwargs["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": json_schema,
            }

        used_model = requested_model
        try:
            interaction = client.interactions.create(**kwargs)
            self.last_used_model = used_model
            text = getattr(interaction, "output_text", None) or ""
            return text.strip()
        except Exception as exc:
            if can_fallback and _is_transient_gemini_error(str(exc)):
                used_model = DEFAULT_GEMINI_MODEL
                fallback_kwargs = dict(kwargs)
                fallback_kwargs["model"] = used_model
                fallback_kwargs["timeout"] = min(max(20.0, base_timeout), 60.0)
                try:
                    interaction = client.interactions.create(**fallback_kwargs)
                    self.last_used_model = used_model
                    text = getattr(interaction, "output_text", None) or ""
                    return text.strip()
                except Exception as fb_exc:
                    raise RuntimeError(_format_gemini_error(fb_exc, used_model, api_key)) from None
            raise RuntimeError(_format_gemini_error(exc, used_model, api_key)) from None

    def _call_openai(
        self,
        prompt: str,
        system_instruction: str,
        images_png: Optional[Sequence[bytes]],
        json_schema: Optional[Dict[str, Any]],
        history: Optional[Sequence[Tuple[str, str]]],
    ) -> str:
        api_key = self.settings.openai_api_key.strip()
        base_url = validate_endpoint_url(self.settings.openai_base_url, sending_secret=bool(api_key))
        host = (urlparse(base_url).hostname or "").lower()
        if not api_key and host not in _LOOPBACK_HOSTS:
            raise RuntimeError("Chưa nhập OpenAI / API Key. Hãy mở 'Cài đặt AI' để cấu hình.")

        messages: List[Dict[str, Any]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        if history:
            for role, content in history[-10:]:
                messages.append({"role": "assistant" if role == "assistant" else "user", "content": content})

        if images_png:
            content_parts: List[Dict[str, Any]] = []
            for img_bytes in images_png:
                b64 = base64.b64encode(img_bytes).decode("ascii")
                content_parts.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
                )
            content_parts.append({"type": "text", "text": prompt})
            messages.append({"role": "user", "content": content_parts})
        else:
            messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self.settings.openai_model.strip() or "gpt-4o-mini",
            "messages": messages,
            "temperature": 0.2,
        }
        if json_schema is not None:
            payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        resp = requests.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json=payload,
            timeout=self.settings.timeout_s,
        )
        if resp.status_code >= 400:
            safe_err = _sanitize_error_text(resp.text[:300], [api_key])
            raise RuntimeError(f"Lỗi API ({resp.status_code}): {safe_err}")
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()

    def _call_ollama(
        self,
        prompt: str,
        system_instruction: str,
        images_png: Optional[Sequence[bytes]],
        json_schema: Optional[Dict[str, Any]],
        history: Optional[Sequence[Tuple[str, str]]],
    ) -> str:
        base_url = validate_endpoint_url(self.settings.ollama_base_url, sending_secret=False)
        model = self.settings.ollama_model.strip()
        if not model:
            raise RuntimeError("Chưa chọn model Ollama.")

        messages: List[Dict[str, Any]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        if history:
            for role, content in history[-8:]:
                messages.append({"role": "assistant" if role == "assistant" else "user", "content": content})

        user_msg: Dict[str, Any] = {"role": "user", "content": prompt}
        if images_png:
            user_msg["images"] = [base64.b64encode(b).decode("ascii") for b in images_png]
        messages.append(user_msg)

        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if json_schema is not None:
            payload["format"] = "json"

        try:
            resp = requests.post(f"{base_url}/api/chat", json=payload, timeout=self.settings.timeout_s)
            resp.raise_for_status()
        except requests.ConnectionError:
            raise RuntimeError(
                f"Không kết nối được Ollama tại {base_url}. Hãy kiểm tra xem Ollama đã bật trên máy chưa."
            )
        data = resp.json()
        return data.get("message", {}).get("content", "").strip()

    def test_connection(self) -> Tuple[bool, str]:
        t0 = time.perf_counter()
        self.last_used_model = ""
        try:
            reply = self.generate(
                "Trả lời đúng 1 cụm ngắn gọn bằng tiếng Việt: 'Kết nối thành công!'",
                system_instruction="Bạn là trợ lý kiểm thử kết nối.",
            )
            dt = time.perf_counter() - t0
            summary = self.active_provider_summary()
            if (
                self.settings.provider == "gemini"
                and self.last_used_model
                and self.last_used_model != (self.settings.gemini_model.strip() or DEFAULT_GEMINI_MODEL)
            ):
                summary = f"Gemini ({self.settings.gemini_model} → tự chuyển {self.last_used_model})"
            return True, f"Kết nối {summary} thành công ({dt:.1f}s): {reply[:80]}"
        except Exception as exc:
            return False, f"Kết nối thất bại: {exc}"

    # ------------------------------------------------------------------
    # High-Level Document AI Workflows
    # ------------------------------------------------------------------
    @staticmethod
    def build_document_context(
        doc_model,
        current_page: int,
        query: str = "",
        max_chars: int = 55_000,
    ) -> str:
        """Build page-tagged document context (`[Trang N]`) with smart relevance selection for long PDFs."""
        if not doc_model or not doc_model.is_open:
            return ""
        total_pages = doc_model.page_count
        use_fast_scan = total_pages > 60
        page_texts: List[Tuple[int, str]] = []
        total_len = 0
        for pno in range(total_pages):
            if use_fast_scan:
                pg = doc_model.get_page(pno)
                txt = (pg.get_text("text") or "").strip() if pg is not None else ""
            else:
                runs = doc_model.get_text_runs(pno, block_mode=False)
                txt = "\n".join(r.text for r in runs).strip()
            page_texts.append((pno, txt))
            total_len += len(txt)

        def _decoded_page_text(pno: int, raw_txt: str) -> str:
            if not use_fast_scan:
                return raw_txt
            runs = doc_model.get_text_runs(pno, block_mode=False)
            decoded = "\n".join(r.text for r in runs).strip()
            return decoded or raw_txt

        if total_len <= max_chars:
            chunks = []
            for pno, txt in page_texts:
                final_txt = _decoded_page_text(pno, txt) if txt else ""
                body = final_txt if final_txt else "(Trang chưa có lớp chữ / ảnh scan)"
                chunks.append(f"=== [Trang {pno + 1}] ===\n{body}")
            return "\n\n".join(chunks)

        # Smart retrieval for long PDFs: always include Page 1, Current Page, and top keyword-matched pages
        tokens = [t.lower() for t in re.findall(r"\w{2,}", query or "")]
        scored: List[Tuple[float, int]] = []
        for pno, txt in page_texts:
            low = txt.lower()
            score = 0.0
            if pno == current_page:
                score += 1000.0
            if pno == 0:
                score += 500.0
            for tok in tokens:
                score += min(10, low.count(tok)) * 5.0
            scored.append((score, pno))
        scored.sort(key=lambda x: (-x[0], x[1]))

        chosen = []
        used = 0
        for _, pno in scored:
            raw_txt = page_texts[pno][1]
            # Estimate size first before doing full VNI/font decode
            est_len = len(raw_txt) + 32
            if used + est_len > max_chars and chosen:
                continue
            final_txt = _decoded_page_text(pno, raw_txt) if raw_txt else ""
            entry = f"=== [Trang {pno + 1}] ===\n{final_txt or '(Trang ảnh scan)'}"
            if used + len(entry) > max_chars and chosen:
                continue
            chosen.append((pno, entry))
            used += len(entry)
        chosen.sort(key=lambda x: x[0])
        return "\n\n".join(e for _, e in chosen)

    _ANALYSIS_PROMPTS: Dict[str, str] = {
        "summary": (
            "Hãy tóm tắt ngắn gọn, có cấu trúc toàn bộ tài liệu PDF này bằng tiếng Việt gồm: "
            "(1) Chủ đề / Mục đích chính, (2) Các nội dung trọng tâm theo mục, (3) Kết luận / Hành động cần lưu ý. "
            "Ghi rõ trích dẫn `[Trang X]` cho từng ý."
        ),
        "review": (
            "Hãy rà soát kỹ tài liệu/hợp đồng này dưới góc độ chuyên gia pháp lý & biên tập: "
            "(1) Các điều khoản quan trọng / nghĩa vụ / số tiền / thời hạn, "
            "(2) Điểm mơ hồ, thiếu sót hoặc rủi ro tiềm ẩn cần lưu ý, "
            "(3) Lỗi chính tả/diễn đạt (nếu có). Ghi rõ trích dẫn `[Trang X]`."
        ),
        "key_facts": (
            "Hãy trích xuất toàn bộ thông tin then chốt trong tài liệu dưới dạng danh sách dễ tra cứu: "
            "Tên tổ chức/cá nhân, Số văn bản, Ngày tháng/Mốc thời gian, Con số tài chính/Giá trị, "
            "và Các hạng mục chính. Ghi rõ `[Trang X]`."
        ),
    }

    def chat_with_context(
        self,
        context: str,
        total_pages: int,
        current_page: int,
        history: Sequence[Tuple[str, str]],
        question: str,
        page_image_png: Optional[bytes] = None,
    ) -> str:
        """Chat using pre-extracted lightweight document context (zero full-PDF memory copy)."""
        sys_inst = (
            "Bạn là Trợ lý AI phân tích tài liệu PDF chuyên nghiệp trong ứng dụng Vi PDF.\n"
            "- Luôn trả lời bằng tiếng Việt rõ ràng, chính xác, trình bày đẹp (dùng gạch đầu dòng nếu cần).\n"
            "- Khi dẫn chứng thông tin từ tài liệu, LUÔN ghi trích dẫn số trang theo đúng định dạng [Trang X] "
            "(ví dụ: [Trang 1], [Trang 3], KHÔNG bọc trong dấu nháy ngược `) để người dùng bấm nhảy thẳng đến trang đó.\n"
            "- Nếu tài liệu không có thông tin, hãy nói rõ thay vì suy diễn."
        )
        prompt = (
            f"Trang người dùng đang xem hiện tại: [Trang {current_page + 1}] / {max(1, total_pages)}.\n\n"
            f"NỘI DUNG TÀI LIỆU PDF:\n{context}\n\n"
            f"CÂU HỎI CỦA NGƯỜI DÙNG:\n{question}"
        )
        imgs: Optional[List[bytes]] = [page_image_png] if page_image_png else None
        return self.generate(prompt, system_instruction=sys_inst, images_png=imgs, history=history)

    def analyze_context(
        self,
        context: str,
        total_pages: int,
        current_page: int,
        mode: str = "summary",
        page_image_png: Optional[bytes] = None,
    ) -> str:
        q = self._ANALYSIS_PROMPTS.get(mode, self._ANALYSIS_PROMPTS["summary"])
        return self.chat_with_context(
            context=context,
            total_pages=total_pages,
            current_page=current_page,
            history=[],
            question=q,
            page_image_png=page_image_png,
        )

    def chat_with_pdf(
        self,
        doc_model,
        current_page: int,
        history: Sequence[Tuple[str, str]],
        question: str,
        include_page_image: bool = False,
    ) -> str:
        context = self.build_document_context(doc_model, current_page, query=question)
        img_png: Optional[bytes] = None
        if include_page_image and doc_model.is_open:
            pix = doc_model.render_page_pixmap(current_page, zoom=1.6, alpha=False, max_side_px=1600)
            if pix is not None:
                img_png = pix.tobytes("png")
        return self.chat_with_context(
            context=context,
            total_pages=doc_model.page_count,
            current_page=current_page,
            history=history,
            question=question,
            page_image_png=img_png,
        )

    def analyze_document(self, doc_model, current_page: int, mode: str = "summary") -> str:
        q = self._ANALYSIS_PROMPTS.get(mode, self._ANALYSIS_PROMPTS["summary"])
        include_img = doc_model.is_scanned_page(current_page)
        return self.chat_with_pdf(doc_model, current_page, [], q, include_page_image=include_img)

    def rewrite_text(self, original_text: str, instruction: str) -> str:
        """Rewrite, proofread, formalize, shorten, or translate a text snippet for direct in-place PDF editing."""
        sys_inst = (
            "Bạn là biên tập viên văn bản chuyên nghiệp cho phần mềm chỉnh sửa PDF.\n"
            "QUY TẮC BẮT BUỘC:\n"
            "- CHỈ trả về DUY NHẤT đoạn văn bản kết quả sau khi sửa/dịch.\n"
            "- KHÔNG thêm lời mở đầu, KHÔNG giải thích, KHÔNG bọc trong dấu ngoặc kép hoặc markdown ```.\n"
            "- Giữ cấu trúc xuống dòng hợp lý tương ứng với bản gốc."
        )
        prompt = f"Yêu cầu: {instruction}\n\nVăn bản gốc:\n{original_text}"
        out = self.generate(prompt, system_instruction=sys_inst)
        # Strip accidental surrounding quotes or code fences
        out = out.strip()
        if out.startswith("```"):
            out = re.sub(r"^```[^\n]*\n?", "", out)
            out = re.sub(r"\n?```$", "", out).strip()
        if len(out) >= 2 and out[0] == '"' and out[-1] == '"' and not original_text.startswith('"'):
            out = out[1:-1].strip()
        return out

    def refine_ocr_lines(self, lines: Sequence[str]) -> List[str]:
        """Fix subtle OCR Vietnamese diacritic/spelling mistakes while strictly preserving line count & order."""
        if not lines:
            return []
        schema = {
            "type": "object",
            "properties": {
                "lines": {
                    "type": "array",
                    "items": {"type": "string"},
                }
            },
            "required": ["lines"],
        }
        sys_inst = (
            "Bạn là chuyên gia hậu xử lý OCR tiếng Việt.\n"
            "Nhiệm vụ: Sửa lỗi dấu thanh, lỗi chính tả OCR rõ ràng trong danh sách dòng chữ bên dưới.\n"
            "QUY TẮC NGHIÊM NGẶT:\n"
            "- GIỮ NGUYÊN CHÍNH XÁC SỐ LƯỢNG DÒNG VÀ THỨ TỰ (không gộp dòng, không tách dòng, không bỏ dòng).\n"
            "- Không thay đổi số liệu, ngày tháng, mã số, tên riêng hợp lệ; KHÔNG tự đoán sửa số liệu bị mờ nếu không chắc chắn.\n"
            "- KHÔNG tự ý mở rộng chữ viết tắt hợp lệ (giữ nguyên TT, SL, ĐV, ĐVT, QĐ, KCS, TP, TNHH...).\n"
            "- Trả về JSON dạng {\"lines\": [\"...\", ...]}."
        )
        numbered = json.dumps({"lines": list(lines)}, ensure_ascii=False)
        prompt = f"Hãy chuẩn hóa chính tả tiếng Việt cho đúng {len(lines)} dòng sau:\n{numbered}"
        raw = self.generate(prompt, system_instruction=sys_inst, json_schema=schema)
        data = extract_json_payload(raw)
        if isinstance(data, dict) and isinstance(data.get("lines"), list):
            return [str(x) for x in data["lines"]]
        if isinstance(data, list):
            return [str(x) for x in data]
        return list(lines)

    def ocr_page_with_vision(self, image_png: bytes) -> str:
        """Use Vision AI to transcribe a complex/scanned Vietnamese page into clean Markdown."""
        sys_inst = (
            "Bạn là hệ thống OCR tiếng Việt siêu chính xác.\n"
            "Hãy đọc toàn bộ văn bản tiếng Việt trên hình ảnh trang tài liệu này (kể cả chữ mờ, chữ nghiêng, "
            "chữ dưới dấu đỏ, chữ viết tay, và bảng biểu).\n"
            "- Giữ nguyên thứ tự đọc từ trên xuống dưới, trái sang phải.\n"
            "- Nếu có bảng biểu, trình bày bằng bảng Markdown chuẩn (`| Cột 1 | Cột 2 |`).\n"
            "- Giữ đúng mọi dấu tiếng Việt, số liệu, ngày tháng. Không tự bịa nội dung không có trong ảnh."
        )
        return self.generate(
            "Hãy OCR trích xuất toàn bộ nội dung tiếng Việt trên trang tài liệu này.",
            system_instruction=sys_inst,
            images_png=[image_png],
        )

    def extract_tables_with_vision(self, image_png: bytes) -> List[Dict[str, Any]]:
        """Extract structured tables from a PDF page image using Vision AI -> list of {title, headers, rows}."""
        schema = {
            "type": "object",
            "properties": {
                "tables": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "headers": {"type": "array", "items": {"type": "string"}},
                            "rows": {
                                "type": "array",
                                "items": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                        "required": ["headers", "rows"],
                    },
                }
            },
            "required": ["tables"],
        }
        sys_inst = (
            "Bạn là chuyên gia trích xuất bảng biểu từ tài liệu PDF tiếng Việt sang Excel.\n"
            "Hãy tìm TẤT CẢ các bảng dữ liệu trong hình ảnh trang tài liệu này và trả về JSON chuẩn:\n"
            '{"tables": [{"title": "Tên bảng", "headers": ["Cột 1", "Cột 2"], "rows": [["giá trị 1", "giá trị 2"]]}]}.\n'
            "Đảm bảo mọi hàng đều có đủ số cột khớp với headers, giữ nguyên dấu tiếng Việt và số liệu chính xác."
        )
        raw = self.generate(
            "Trích xuất tất cả bảng biểu tiếng Việt trong trang này sang JSON.",
            system_instruction=sys_inst,
            images_png=[image_png],
            json_schema=schema,
        )
        parsed = extract_json_payload(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("tables"), list):
            return parsed["tables"]
        return []
