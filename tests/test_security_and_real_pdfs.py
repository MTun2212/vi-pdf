"""Security, AI Pipeline Payload, Bilingual UI, and Real-PDF Regression Tests."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.core.ai_engine import AIEngine, AISettings, _sanitize_error_text, validate_endpoint_url
from src.core.exporters import export_pdf_to_word
from src.core.font_manager import FontManager
from src.core.pdf_document import PDFDocumentModel
from src.core.sample_pdf import generate_sample_pdf_bytes
from src.core.viet_ocr import VietOCREngine, _verify_sha256, compute_adaptive_ocr_dpi
from src.ui.i18n import get_lang, set_lang, tr


def test_security_endpoint_url_validation():
    assert validate_endpoint_url("https://api.openai.com/v1/", sending_secret=True) == "https://api.openai.com/v1"
    assert validate_endpoint_url("http://localhost:11434/", sending_secret=True) == "http://localhost:11434"
    assert validate_endpoint_url("http://127.0.0.1:1234/v1", sending_secret=True) == "http://127.0.0.1:1234/v1"

    # Reject remote cleartext HTTP when sending an API key!
    with pytest.raises(ValueError):
        validate_endpoint_url("http://remote-server.example.com/v1", sending_secret=True)

    # Reject non-HTTP schemes!
    for bad in ("file:///C:/Windows/win.ini", "ftp://example.com/api", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            validate_endpoint_url(bad, sending_secret=False)


def test_security_error_sanitization_and_sha256_integrity(tmp_path: Path):
    secret = "MOCK_TEST_FAKE_SECRET_KEY_987654"
    err = f"HTTP 403 failed with key={secret} on endpoint"
    sanitized = _sanitize_error_text(err, [secret])
    assert secret not in sanitized
    assert "***" in sanitized

    # Verify SHA-256 detects tampered model bytes!
    fake_model = tmp_path / "tampered.onnx"
    fake_model.write_bytes(b"corrupted malicious bytes")
    assert _verify_sha256(fake_model, "0" * 64) is False
    assert _verify_sha256(fake_model, None) is True


def test_security_env_google_api_key_fallback_never_leaks(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "clean_cfg.json"
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "TEMP_ENV_KEY_ONLY_FOR_TEST")
    st = AISettings.load(cfg)
    assert st.gemini_api_key == "TEMP_ENV_KEY_ONLY_FOR_TEST"
    # Ensure config file was NOT created just by loading ENV
    assert not cfg.exists()


def test_security_doc_export_special_filename_no_injection(tmp_path: Path):
    fm = FontManager()
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())
    # Filename with quotes & dollar signs that would break naive PowerShell string interpolation
    tricky_doc = tmp_path / "bao'cao $test (2026).doc"
    ok, msg = export_pdf_to_word(model, [0], tricky_doc)
    assert ok, msg
    assert tricky_doc.is_file() and tricky_doc.stat().st_size > 300


def test_ai_gemini_interactions_api_schema_and_multimodal():
    st = AISettings(provider="gemini", gemini_api_key="TEST_KEY_MOCK", gemini_model="gemini-4-hydrogen")
    eng = AIEngine(st)

    mock_client = MagicMock()
    mock_client.interactions.create.return_value = SimpleNamespace(
        output_text='{"tables": [{"title": "Bảng 1", "headers": ["STT", "Tên"], "rows": [["1", "An"]]}]}'
    )

    with patch("google.genai.Client", return_value=mock_client) as ctor:
        tables = eng.extract_tables_with_vision(b"\x89PNG\r\n\x1a\nFAKEPNG")
        assert len(tables) == 1
        assert tables[0]["headers"] == ["STT", "Tên"]
        ctor.assert_called_once()
        _, call_kwargs = mock_client.interactions.create.call_args
        assert call_kwargs["model"] == "gemini-4-hydrogen"
        assert call_kwargs["store"] is False
        assert call_kwargs["response_format"]["type"] == "text"
        assert call_kwargs["response_format"]["mime_type"] == "application/json"
        assert isinstance(call_kwargs["input"], list)
        assert call_kwargs["input"][0]["type"] == "image"
        assert call_kwargs["input"][0]["mime_type"] == "image/png"


def test_bilingual_i18n_switcher():
    set_lang("vi")
    assert get_lang() == "vi"
    assert tr("menu_file") == "&Tệp"
    set_lang("en")
    assert get_lang() == "en"
    assert tr("menu_file") == "&File"
    assert tr("page_n", n=5) == "Page 5"
    set_lang("vi")


def test_real_pdf_regressions_if_present():
    book_p = Path(r"D:\Phan mem\tests\PDF OCR\The-Design-Book-for-Online-Learning-v-1.4.1-EN-web.pdf")
    vbpl_p = Path(r"D:\Phan mem\tests\PDF OCR\VBPL-20150507202712-ND 09.2010.pdf")
    fm = FontManager()

    if book_p.is_file():
        m = PDFDocumentModel(fm)
        assert m.open_file(book_p)[0]
        assert m.page_count == 44
        runs = m.get_text_runs(0)
        target = next(r for r in runs if "ONLINE LEARNING" in r.text)
        res = m.edit_text_run(0, target, "SMART LEARNING", all_runs=runs)
        assert res.success
        texts = [r.text for r in m.get_text_runs(0)]
        assert any("THE DESIGN BOOK" in t for t in texts)
        assert any("SMART LEARNING" in t for t in texts)
        m.close()

    if vbpl_p.is_file():
        m2 = PDFDocumentModel(fm)
        assert m2.open_file(vbpl_p)[0]
        assert m2.page_count == 4
        assert compute_adaptive_ocr_dpi(m2.get_page(0), 200) >= 280
        ocr = VietOCREngine()
        lines = ocr.ocr_pdf_page_offline(m2.get_page(0), dpi=200, remove_red_stamps=True)
        joined = "\n".join(ln.text for ln in lines)
        assert "NGHỊ ĐỊNH" in joined
        assert "09/2010/NĐ-CP" in joined
        m2.close()
