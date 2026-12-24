"""Automated regression tests for v2.2.0 Book & Scanned PDF OCR/Edit/Export upgrades."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np
import pymupdf
from docx import Document
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.exporters import export_pdf_to_word
from src.core.font_manager import FontManager
from src.core.pdf_document import PDFDocumentModel
from src.core.viet_ocr import (
    OCRLine,
    _filter_edge_sliver_noise,
    _sort_boxes_reading_order,
    detect_two_column_split,
    enhance_scan_for_ocr,
)


def _quad_from_bbox(x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)


def test_two_page_spread_column_first_reading_order():
    """2-page landscape spread must read ALL left-page lines top-to-bottom BEFORE right-page lines."""
    pw, ph = 800.0, 540.0
    items = []
    # Interleaved rows simulating raw detector output across left & right pages
    for i in range(10):
        y0 = 60.0 + i * 38.0
        y1 = y0 + 20.0
        items.append((60.0, y0, 350.0, y1, _quad_from_bbox(60, y0, 350, y1)))
        items.append((440.0, y0 + 2.0, 740.0, y1 + 2.0, _quad_from_bbox(440, y0 + 2, 740, y1 + 2)))

    x_split = detect_two_column_split([(it[0], it[1], it[2], it[3]) for it in items], pw, ph)
    assert x_split is not None and 350.0 < x_split < 440.0

    ordered = _sort_boxes_reading_order(items, pw, ph)
    sides = ["L" if (it[0] + it[2]) * 0.5 < x_split else "R" for it in ordered]
    assert sides == ["L"] * 10 + ["R"] * 10


def test_enhance_scan_for_ocr_skips_clean_bw_and_flattens_shadowed_scan():
    """Clean high-contrast B&W stays unchanged; shadowed yellowed scan gets evenly illuminated."""
    clean = np.full((240, 320, 3), 252, dtype=np.uint8)
    clean[40:200, 40:100] = 15  # crisp dark ink
    out_clean = enhance_scan_for_ocr(clean)
    assert np.array_equal(out_clean, clean)

    # Create yellowed scan with heavy horizontal illumination gradient (dark spine shadow on right)
    h, w = 240, 320
    grad = np.linspace(210, 95, w, dtype=np.float32)[None, :]
    yellow = np.zeros((h, w, 3), dtype=np.uint8)
    yellow[:, :, 0] = np.clip(grad, 0, 255).astype(np.uint8)
    yellow[:, :, 1] = np.clip(grad * 0.92, 0, 255).astype(np.uint8)
    yellow[:, :, 2] = np.clip(grad * 0.72, 0, 255).astype(np.uint8)
    yellow[80:92, 40:280] = (yellow[80:92, 40:280].astype(np.float32) * 0.35).astype(np.uint8)

    out_enh = enhance_scan_for_ocr(yellow)
    left_bg = float(np.median(out_enh[:50, :80, 0]))
    right_bg = float(np.median(out_enh[:50, 240:, 0]))
    assert abs(left_bg - right_bg) < 25.0  # illumination flattened cleanly
    assert left_bg > 220.0 and right_bg > 220.0


def test_edge_sliver_filter_removes_opposite_page_bleed():
    """Cut-off opposite-page fragments at x=0..25 are dropped while main text & page numbers remain."""
    img_w, img_h = 1000.0, 1400.0
    items = [
        (110.0, 100 + i * 40.0, 900.0, 125 + i * 40.0, _quad_from_bbox(110, 100 + i * 40, 900, 125 + i * 40))
        for i in range(10)
    ]
    # Add left-edge bleed fragments and a genuine bottom-right page number
    sliver1 = (0.0, 140.0, 28.0, 165.0, _quad_from_bbox(0, 140, 28, 165))
    sliver2 = (4.0, 260.0, 35.0, 285.0, _quad_from_bbox(4, 260, 35, 285))
    page_num = (830.0, 1300.0, 868.0, 1325.0, _quad_from_bbox(830, 1300, 868, 1325))
    filtered = _filter_edge_sliver_noise(items + [sliver1, sliver2, page_num], img_w, img_h)
    xs = [it[0] for it in filtered]
    assert 0.0 not in xs and 4.0 not in xs
    assert 830.0 in xs  # real page number preserved


def test_is_scanned_page_catches_polluted_legacy_ocr():
    """Full-page scanned image polluted with tiny broken legacy OCR must still be flagged as scanned."""
    fm = FontManager()
    doc = pymupdf.open()
    pg = doc.new_page(width=500, height=700)
    # Insert full-page scan image
    im = Image.new("RGB", (500, 700), (240, 238, 230))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    pg.insert_image(pg.rect, stream=buf.getvalue())
    # Inject tiny legacy garbage OCR text
    tw = pymupdf.TextWriter(pg.rect)
    tw.append((20, 40), "r j \\ ! ? .... ~ • ellA ANn ~ 1966", font=pymupdf.Font("tiro"), fontsize=10)
    tw.write_text(pg, render_mode=3)
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel(fm)
    m.open_bytes(raw, "legacy_garbage_ocr.pdf")
    assert m.is_scanned_page(0) is True
    m.close()


def test_tilted_ocr_injection_edit_right_margin_and_spread_word_export(tmp_path):
    """Verifies tilted OCR lines keep full width & tilt on edit, right-aligned headers don't overflow,
    and 2-page spread Word export preserves Left Page -> Right Page reading order."""
    fm = FontManager()
    doc = pymupdf.open()
    pg = doc.new_page(width=600, height=400)
    im = Image.new("RGB", (600, 400), (245, 242, 232))
    draw = ImageDraw.Draw(im)
    draw.rectangle([380, 30, 560, 52], fill=(40, 40, 40))  # right-aligned scanned header
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    pg.insert_image(pg.rect, stream=buf.getvalue())
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel(fm)
    m.open_bytes(raw, "spread_and_tilt.pdf")

    # Inject a 2-page spread (5 lines left, 5 lines right including a tilted line & right-aligned header)
    ocr_lines = [
        OCRLine(text=f"Trái dòng {i+1}", bbox_pt=(40, 60 + i * 30, 250, 76 + i * 30), confidence=0.95, est_font_size=11.0)
        for i in range(5)
    ] + [
        OCRLine(
            text="TIÊU ĐỀ PHẢI",
            bbox_pt=(450, 30, 575, 48),
            confidence=0.95,
            est_font_size=12.0,
            is_bold=True,
        ),
        OCRLine(
            text="Phải dòng nghiêng tiếng Việt",
            bbox_pt=(330, 80, 550, 104),
            confidence=0.94,
            angle_deg=2.4,
            quad_pt=((330, 88), (550, 79), (550, 95), (330, 104)),
            est_font_size=11.0,
        ),
    ] + [
        OCRLine(text=f"Phải dòng {i+3}", bbox_pt=(330, 120 + i * 30, 550, 136 + i * 30), confidence=0.95, est_font_size=11.0)
        for i in range(3)
    ]

    inserted = m.apply_ocr_lines_to_page(0, ocr_lines)
    assert inserted == 10

    runs = m.get_text_runs(0)
    assert len(runs) == 10

    # 1. Edit right-aligned header with much longer Vietnamese text -> must stay strictly inside page.rect.x1!
    hdr = next(r for r in runs if "TIÊU ĐỀ" in r.text)
    er1 = m.edit_text_run(0, hdr, "TIÊU ĐỀ RẤT DÀI ĐÃ ĐƯỢC CHỈNH SỬA 2026", all_runs=runs)
    assert er1.success
    updated_hdr = next(r for r in m.get_text_runs(0) if "2026" in r.text)
    assert updated_hdr.bbox[2] <= 595.0  # never clipped off right margin!

    # 2. Edit tilted line -> replacement keeps exact +2.4 deg angle!
    runs2 = m.get_text_runs(0)
    tilted = next(r for r in runs2 if "nghiêng" in r.text)
    assert abs(tilted.angle_deg - 2.4) < 0.4
    er2 = m.edit_text_run(0, tilted, "Dòng nghiêng đã sửa sạch đẹp", all_runs=runs2)
    assert er2.success
    updated_tilt = next(r for r in m.get_text_runs(0) if "sạch đẹp" in r.text)
    assert abs(updated_tilt.angle_deg - 2.4) < 0.4

    # 3. Export to Word -> ALL Left-Page lines MUST precede ALL Right-Page lines!
    out_docx = tmp_path / "spread.docx"
    ok_w, _ = export_pdf_to_word(m, [0], out_docx)
    assert ok_w and out_docx.is_file()
    full_word = "\n".join(p.text for p in Document(str(out_docx)).paragraphs if p.text.strip())
    assert full_word.index("Trái dòng 5") < full_word.index("Phải dòng 3")
    m.close()
