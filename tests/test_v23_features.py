"""Automated tests for Vi PDF v2.3.0 Public Launch features:
Read-mode Copy, Merge PDF, Split/Extract Pages, Split 2-Page Spreads, Transparent PNG Signature,
Manual Update Check, Print Support, and Vi PDF Branding."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf
from PIL import Image, ImageDraw
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import __app_name__, __version__
from src.core.font_manager import FontManager
from src.core.pdf_document import PDFDocumentModel
from src.core.sample_pdf import generate_sample_pdf_bytes
from src.ui.compliance_dialogs import check_github_latest_release
from src.ui.main_window import MainWindow


def _app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    return QApplication.instance() or QApplication([])


def test_vi_pdf_brand_and_assets():
    assert __app_name__ == "Vi PDF"
    assert __version__ == "2.4.0"
    assert (ROOT / "assets" / "vi_pdf.ico").is_file()
    assert (ROOT / "docs" / "index.html").is_file()
    assert (ROOT / "docs" / "privacy.html").is_file()
    assert (ROOT / "installer" / "Vi_PDF_Setup.iss").is_file()
    assert (ROOT / "SMOKE_TEST_PLAYBOOK.md").is_file()


def test_merge_and_extract_pages_with_undo(tmp_path):
    fm = FontManager()
    sample = generate_sample_pdf_bytes()
    extra_pdf = tmp_path / "extra.pdf"
    extra_pdf.write_bytes(sample)

    m = PDFDocumentModel(fm)
    m.open_bytes(sample, "base.pdf")
    assert m.page_count == 2

    ok, msg = m.merge_pdf_files([extra_pdf])
    assert ok and m.page_count == 4

    # Undo restores original 2 pages cleanly
    assert m.undo() is True
    assert m.page_count == 2
    assert m.redo() is True
    assert m.page_count == 4

    # Extract pages 1 & 3 (0-based: 0, 2) into standalone PDF
    out_split = tmp_path / "extracted.pdf"
    ok_e, _ = m.extract_pages_to_pdf([0, 2], out_split)
    assert ok_e and out_split.is_file()
    check_doc = pymupdf.open(str(out_split))
    assert len(check_doc) == 2
    check_doc.close()
    m.close()


def test_split_2page_spread_non_destructive(tmp_path):
    """Splitting a landscape 2-page spread yields two crisp portrait pages (Left -> Right) with Undo."""
    fm = FontManager()
    doc = pymupdf.open()
    # Create synthetic landscape 2-page spread (800x520) with text on left and right pages
    pg = doc.new_page(width=800, height=520)
    tw = pymupdf.TextWriter(pg.rect)
    font = pymupdf.Font("tiro")
    for i in range(6):
        tw.append((50, 80 + i * 35), f"Trang Trai Dong {i+1}", font=font, fontsize=12)
        tw.append((450, 80 + i * 35), f"Trang Phai Dong {i+1}", font=font, fontsize=12)
    tw.write_text(pg)
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel(fm)
    m.open_bytes(raw, "spread.pdf")
    assert m.page_count == 1
    cnt, msg = m.split_spread_pages()
    assert cnt == 1 and m.page_count == 2
    # Page 0 must contain Left text only; Page 1 must contain Right text only
    left_txt = m.doc[0].get_text("text")
    right_txt = m.doc[1].get_text("text")
    assert "Trang Trai" in left_txt and "Trang Phai" not in left_txt
    assert "Trang Phai" in right_txt and "Trang Trai" not in right_txt
    # Both resulting pages are portrait!
    assert m.doc[0].rect.height > m.doc[0].rect.width
    assert m.doc[1].rect.height > m.doc[1].rect.width
    assert m.undo() is True and m.page_count == 1
    m.close()


def test_insert_transparent_png_signature(tmp_path):
    fm = FontManager()
    sig_png = tmp_path / "signature.png"
    im = Image.new("RGBA", (320, 120), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.line([(20, 90), (85, 25), (140, 85), (210, 35), (295, 75)], fill=(20, 60, 180, 255), width=6)
    im.save(sig_png, "PNG")

    m = PDFDocumentModel(fm)
    m.open_bytes(generate_sample_pdf_bytes(), "signed.pdf")
    imgs_before = len(m.doc[0].get_images(full=True))
    ok, _ = m.insert_image_on_page(0, pymupdf.Rect(380, 650, 530, 710), sig_png, keep_proportion=True)
    assert ok is True
    assert len(m.doc[0].get_images(full=True)) == imgs_before + 1
    assert m.undo() is True
    assert len(m.doc[0].get_images(full=True)) == imgs_before
    m.close()


def test_read_mode_text_selection_and_clipboard_copy():
    app = _app()
    win = MainWindow()
    win.open_sample_demo()
    app.processEvents()

    win.set_tool_mode("read")
    assert len(win.canvas.runs) > 0
    win.canvas._selected_runs = win.canvas.runs[:2]
    copied_n = win.canvas.copy_selected_text()
    assert copied_n > 5
    clip = QApplication.clipboard().text()
    assert len(clip) == copied_n

    full_n = win.canvas.copy_page_text()
    assert full_n >= copied_n
    win.model._modified = False
    win.close()
    app.processEvents()


def test_manual_github_update_check_and_printer_smoke():
    # Mock newer release -> 'update'
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {
        "tag_name": "v2.4.0",
        "html_url": "https://github.com/vipdf/vi-pdf/releases/tag/v2.4.0",
    }
    with patch("requests.get", return_value=mock_resp):
        st, ver, url = check_github_latest_release("vipdf/vi-pdf", "2.3.0")
        assert st == "update" and ver == "2.4.0" and url.startswith("https://")

    # Mock same release -> 'latest'
    mock_resp.json.return_value["tag_name"] = "v2.3.0"
    with patch("requests.get", return_value=mock_resp):
        st, ver, _ = check_github_latest_release("vipdf/vi-pdf", "2.3.0")
        assert st == "latest"

    # Mock offline -> clean 'error' (no crash)
    with patch("requests.get", side_effect=OSError("Offline")):
        st, _, _ = check_github_latest_release("vipdf/vi-pdf", "2.3.0")
        assert st == "error"

    # Verify QPrinter initializes cleanly
    _app()
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    assert printer is not None
