"""End-to-end tests for Vietnamese OCR, Scan-to-Editable, Multi-Provider AI, and Excel/Word Export."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import openpyxl
import pymupdf
import pytest
from docx import Document

from src.core.ai_engine import AIEngine, AISettings, extract_json_payload
from src.core.exporters import (
    export_pdf_to_word,
    export_tables_to_csv,
    export_tables_to_xlsx,
    extract_tables_from_pages,
)
from src.core.font_manager import FontManager
from src.core.pdf_document import PDFDocumentModel
from src.core.sample_pdf import generate_sample_pdf_bytes
from src.core.viet_ocr import VietOCREngine


@pytest.fixture(scope="module")
def fm() -> FontManager:
    return FontManager()


@pytest.fixture(scope="module")
def ocr_engine() -> VietOCREngine:
    return VietOCREngine()


def _make_scanned_vietnamese_pdf_bytes() -> bytes:
    """Rasterize Page 1 of the Vietnamese sample PDF into a pure image-only scanned PDF (zero text layer)."""
    src = pymupdf.open(stream=generate_sample_pdf_bytes(), filetype="pdf")
    p0 = src[0]
    pix = p0.get_pixmap(dpi=180, alpha=False)
    scan_doc = pymupdf.open()
    sp = scan_doc.new_page(width=p0.rect.width, height=p0.rect.height)
    sp.insert_image(sp.rect, pixmap=pix)
    raw = scan_doc.tobytes()
    scan_doc.close()
    src.close()
    return raw


def test_offline_vietnamese_ocr_searchable_and_scan_to_editable(fm: FontManager, ocr_engine: VietOCREngine, tmp_path: Path):
    scan_bytes = _make_scanned_vietnamese_pdf_bytes()
    model = PDFDocumentModel(fm)
    model.open_bytes(scan_bytes)
    assert not model.page_has_text(0)  # Pure raster scan before OCR

    # 1. Run Offline Specialized Vietnamese OCR (RapidOCR Det + VietOCR W8 ONNX)
    lines = ocr_engine.ocr_pdf_page_offline(model.get_page(0), dpi=200)
    assert len(lines) >= 20
    full_ocr = "\n".join(ln.text for ln in lines)
    assert "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM" in full_ocr
    assert "Độc lập" in full_ocr
    assert "Nguyễn Văn An" in full_ocr
    assert "Trần Thị Bình" in full_ocr
    assert "Lê Minh Cường" in full_ocr
    assert "Kiểm tra văn bản hợp đồng" in full_ocr
    # Confirm wide lines are NOT truncated (clean word-space splitting!)
    assert "xóa bớt" in full_ocr or "xóa" in full_ocr
    assert "ban đầu" in full_ocr

    # 2. Inject searchable invisible Vietnamese text layer onto scanned PDF!
    inserted = model.apply_ocr_lines_to_page(0, lines)
    assert inserted >= 20
    assert model.page_has_text(0)
    hits = model.search_text("Nguyễn Văn An")
    assert len(hits) >= 1
    assert hits[0].run.is_ocr_layer is True

    # 3. Scan-to-Editable: Edit "Nguyễn Văn An" directly on the scanned image!
    res = model.edit_text_run(0, hits[0].run, "Nguyễn Quốc Bảo (Đã sửa trên scan)")
    assert res.success
    assert len(model.search_text("Nguyễn Quốc Bảo")) >= 1

    # Save rendered scan-edited PNG for visual verification
    shot_dir = Path(os.environ.get("PDFSTUDIO_SHOT_DIR", str(tmp_path)))
    shot_dir.mkdir(parents=True, exist_ok=True)
    model.export_page_image(0, shot_dir / "06_scanned_ocr_edited.png", dpi=150)

    # 4. Also test exporting this OCR'd scanned PDF to Word (.docx)!
    scan_docx = tmp_path / "scan_to_word.docx"
    ok_w, msg_w = export_pdf_to_word(model, [0], scan_docx, ocr_engine=ocr_engine)
    assert ok_w, msg_w
    d = Document(str(scan_docx))
    word_text = "\n".join(p.text for p in d.paragraphs)
    assert "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM" in word_text
    assert "Nguyễn Quốc Bảo" in word_text


def test_ai_settings_dpapi_encryption_and_context(fm: FontManager, tmp_path: Path):
    cfg_path = tmp_path / "ai_test_cfg.json"
    st = AISettings(
        provider="gemini",
        gemini_api_key="SECRET_TEST_GEMINI_KEY_12345",
        gemini_model="gemini-4-hydrogen",
        openai_api_key="sk-secret-openai-999",
    )
    st.save(cfg_path)

    # Confirm API key is NOT stored in plaintext on disk!
    raw_file = cfg_path.read_text(encoding="utf-8")
    assert "SECRET_TEST_GEMINI_KEY_12345" not in raw_file
    assert "sk-secret-openai-999" not in raw_file
    assert "dpapi:" in raw_file

    # Round-trip decrypt matches exactly!
    loaded = AISettings.load(cfg_path)
    assert loaded.gemini_api_key == "SECRET_TEST_GEMINI_KEY_12345"
    assert loaded.openai_api_key == "sk-secret-openai-999"
    assert loaded.gemini_model == "gemini-4-hydrogen"

    # Test JSON extractor helper
    assert extract_json_payload('```json\n{"lines": ["Xin chào"]}\n```') == {"lines": ["Xin chào"]}

    # Test document context builder & mocked AI workflows
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())
    ctx = AIEngine.build_document_context(model, 0, query="Công ty ABC")
    assert "[Trang 1]" in ctx
    assert "[Trang 2]" in ctx
    assert "Công ty ABC" in ctx

    eng = AIEngine(loaded)
    eng.generate = MagicMock(return_value='{"lines": ["Cộng hòa xã hội chủ nghĩa Việt Nam", "Độc lập - Tự do"]}')
    refined = eng.refine_ocr_lines(["Cong hoa xa hoi", "Doc lap"])
    assert refined == ["Cộng hòa xã hội chủ nghĩa Việt Nam", "Độc lập - Tự do"]

    eng.generate = MagicMock(return_value="Đoạn văn bản đã được biên tập trang trọng hơn.")
    rewritten = eng.rewrite_text("đoạn văn cũ", "Viết lại trang trọng")
    assert rewritten == "Đoạn văn bản đã được biên tập trang trọng hơn."


def test_export_tables_excel_csv_and_word_docx_doc(fm: FontManager, tmp_path: Path):
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())

    # 1. Extract tables from digital Vietnamese PDF
    tables = extract_tables_from_pages(model, [0, 1])
    assert len(tables) >= 1
    tb0 = tables[0]
    assert "STT" in tb0.headers
    flat_cells = " ".join(c for row in tb0.rows for c in row)
    assert "Nguyễn Văn An" in flat_cells
    assert "Trần Thị Bình" in flat_cells
    assert "Lê Minh Cường" in flat_cells

    # 2. Export to styled Excel (.xlsx) & read back
    xlsx_path = tmp_path / "bang_du_an.xlsx"
    ok_x, msg_x = export_tables_to_xlsx(tables, xlsx_path)
    assert ok_x, msg_x
    wb = openpyxl.load_workbook(str(xlsx_path))
    ws = wb.active
    vals = [ws.cell(r, c).value for r in range(1, ws.max_row + 1) for c in range(1, ws.max_column + 1)]
    assert "Nguyễn Văn An" in vals
    assert "Kiểm tra văn bản hợp đồng" in vals

    # 3. Export to UTF-8-BOM CSV (.csv)
    csv_path = tmp_path / "bang_du_an.csv"
    ok_c, msg_c = export_tables_to_csv(tables, csv_path)
    assert ok_c, msg_c
    raw_bytes = csv_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Windows Excel!
    assert "Nguyễn Văn An" in raw_bytes.decode("utf-8-sig")

    # 4. Export Digital PDF -> Word (.docx) preserving fonts, headings, and native Word table
    docx_path = tmp_path / "tai_lieu.docx"
    ok_d, msg_d = export_pdf_to_word(model, [0, 1], docx_path)
    assert ok_d, msg_d
    doc_w = Document(str(docx_path))
    all_p = "\n".join(p.text for p in doc_w.paragraphs)
    assert "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM" in all_p
    assert "Công ty ABC" in all_p
    assert len(doc_w.tables) >= 1
    wt_text = " ".join(c.text for row in doc_w.tables[0].rows for c in row.cells)
    assert "Nguyễn Văn An" in wt_text

    # 5. Export Digital PDF -> legacy .doc (MS Word COM or Unicode RTF .doc fallback)
    doc_legacy = tmp_path / "tai_lieu_cu.doc"
    ok_l, msg_l = export_pdf_to_word(model, [0], doc_legacy)
    assert ok_l, msg_l
    assert doc_legacy.is_file() and doc_legacy.stat().st_size > 400
