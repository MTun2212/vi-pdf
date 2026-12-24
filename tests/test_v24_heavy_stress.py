"""Regression tests for all defects uncovered during the 22-PDF / 74-page Heavy-Duty Torture Test:
- Subsetted embedded TTF empty-glyf detection via fontTools
- Legacy Vietnamese VNI-Windows & TCVN3 (ABC) auto-decoding & sans-serif matching
- Same-font span merging ('Times New Roman' vs 'TimesNewRoman') & control-char stripping
- Broken legacy OCR detection (HiddenHorzOCR vs clean OCR)
- Asymmetric 2-column portrait split, banner-above-title order, and regional 2-column zones
- Giant-canvas DPI & pixmap OOM caps
- Scanned OCR replace_all paper-patching
- OCR noise-speck filter & safe punctuation cleanup
- Word export diagonal watermark filtering & inline run merging
"""

from __future__ import annotations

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
from src.core.font_manager import FontManager, parse_pdf_font_style
from src.core.pdf_document import PDFDocumentModel
from src.core.text_layout import normalize_extracted_text
from src.core.viet_ocr import (
    OCRLine,
    _clean_ocr_punctuation,
    _is_noise_hallucination,
    _sort_boxes_reading_order,
    compute_adaptive_ocr_dpi,
    detect_two_column_split,
)
from src.core.vn_legacy_encoding import (
    decode_legacy_vn_span,
    detect_legacy_vn_encoding,
    tcvn3_to_unicode,
    vni_to_unicode,
)


def test_vni_and_tcvn3_legacy_vietnamese_decoding():
    assert detect_legacy_vn_encoding("SLQHCE+VNI-Helve-Condense-Bold") == "vni"
    assert detect_legacy_vn_encoding("ABCDEF+.VnTime") == "tcvn3"
    assert detect_legacy_vn_encoding(".VnArialH") == "tcvn3_upper"
    assert detect_legacy_vn_encoding("TimesNewRomanPSMT") == ""

    assert vni_to_unicode("LÔØI GIÔÙI THIEÄU") == "LỜI GIỚI THIỆU"
    assert (
        vni_to_unicode("Chuùng toâi xin haân haïnh giôùi thieäu vôùi baïn quyeån saùch")
        == "Chúng tôi xin hân hạnh giới thiệu với bạn quyển sách"
    )
    assert vni_to_unicode("Ñöôïc söï chaáp thuaän cuûa taùc giaû") == "Được sự chấp thuận của tác giả"
    # Already-Unicode text must never be double-converted
    assert vni_to_unicode("Tiếng Việt chuẩn") == "Tiếng Việt chuẩn"

    # TCVN3 including 0xAD ('ư') preserved before soft-hyphen replacement
    tcvn3_sample = "C\u00e9ng h\u00dfa x\u00b7 h\u00e9i ch\u00f1 ngh\u00dca Vi\u00d6t Nam - tr\u00ad\u00ea\u00adng"
    decoded = normalize_extracted_text(tcvn3_sample, pdf_font_name=".VnTime")
    assert "Cộng hòa xã hội chủ nghĩa Việt Nam" in decoded
    assert "trư" in decoded
    assert decode_legacy_vn_span("C\u00e9ng h\u00dfa", ".VnTimeH") == "CỘNG HÒA"

    # VNI-Helve-Condense must resolve to Sans-Serif (never Serif Times New Roman)
    fm = FontManager()
    res = fm.resolve_for_span("VNI-Helve-Condense-Bold", flags=4, text="LỜI GIỚI THIỆU")
    assert res.tier in (2, 3)
    assert "times" not in res.display_name.lower()
    assert res.is_bold is True


def test_times_new_roman_style_parse_and_control_char_strip():
    base1, b1, i1, s1, _ = parse_pdf_font_style("Times New Roman", 4)
    base2, b2, i2, s2, _ = parse_pdf_font_style("TimesNewRoman", 4)
    assert base1.lower().replace(" ", "") == base2.lower().replace(" ", "") == "timesnewroman"
    assert b1 == b2 is False and i1 == i2 is False and s1 == s2 is True
    # Truncated PDF bold/italic suffixes
    _, b_tr, _, _, _ = parse_pdf_font_style("Times New Roman Bold,Bol", 0)
    _, _, i_tr, _, _ = parse_pdf_font_style("VNI-Helve-Condense-Itali", 0)
    assert b_tr is True and i_tr is True
    # Raw tabs & carriage returns stripped
    cleaned = normalize_extracted_text("CHƯƠNG 1\t\r  Nội\xa0dung")
    assert "\t" not in cleaned and "\r" not in cleaned and "\xa0" not in cleaned


def test_broken_legacy_ocr_detection_ratio():
    garbled_vn = (
        "VAN BQC CO ~ItN NtrOC NGOAI V A.N IIQC A - RJP NGBlH Li: MOT Dtl "
        "TRUY]::N KE Mu-o-i t9p Saclo N6tlie m~t nhA via Phap cDng chuytn vJlt truy~n "
        "cda ra ctu n11K11 ta hay noi a Bitda kh6ng d6 b6n nguiri thl k6m"
    )
    clean_en = (
        "In trying to develop a theory of reflexivity, I shall start with the stock market. "
        "During Phase 1 of the experiment, the Fund's activities revolved mainly around macroeconomic issues."
    )
    clean_vn = (
        "Nghị định số 09/2010/NĐ-CP ngày 08 tháng 02 năm 2010 của Chính phủ về công tác văn thư. "
        "Bản gốc văn bản là bản hoàn chỉnh về nội dung và thể thức."
    )
    assert PDFDocumentModel._legacy_ocr_garbage_ratio(garbled_vn) >= 0.12
    assert PDFDocumentModel._legacy_ocr_garbage_ratio(clean_en) < 0.03
    assert PDFDocumentModel._legacy_ocr_garbage_ratio(clean_vn) == 0.0


def test_subsetted_empty_glyf_rejected_in_tier1():
    """Real 6.4 E-HSMT PDF embeds GBJQIK+TimesNewRomanPSMT with empty 0-contour glyf stubs;
    Tier 1 must reject it and fall back cleanly to Tier 2 full Windows Times New Roman."""
    p = ROOT / "tests" / "PDF OCR" / "6.4. Bieu mau Quyet dinh phe duyet noi dung E-HSMT 403-2026.pdf"
    if not p.is_file():
        return
    fm = FontManager()
    m = PDFDocumentModel(fm)
    ok, _ = m.open_file(p)
    assert ok
    res = fm.resolve_for_span(
        pdf_font_name="TimesNewRomanPSMT",
        flags=4,
        text="Ghi chú bổ sung: Đã kiểm định giữ nguyên font gốc tiếng Việt!",
        doc=m.doc,
        page=m.get_page(0),
        prefer_embedded=True,
    )
    assert res.tier == 2 and "Times New Roman" in res.display_name
    m.close()


def test_asymmetric_two_column_portrait_and_regional_zone():
    # Simulate 2-column portrait book with wide left spine margin (gutter at x=332 / 612 = 54.2%)
    # Plus top chapter heading "CHƯƠNG I" above full-width banner
    def _mk(x0, y0, x1, y1):
        q = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)
        return (float(x0), float(y0), float(x1), float(y1), q)

    items = [
        _mk(86, 130, 142, 144),   # CHƯƠNG I (left-aligned above banner)
        _mk(86, 159, 400, 187),   # Full-width banner crossing gutter
    ]
    for i in range(12):
        y = 210 + i * 20
        items.append(_mk(88, y, 326, y + 14))    # Left col
        items.append(_mk(338, y, 578, y + 14))   # Right col

    xs = detect_two_column_split([(it[0], it[1], it[2], it[3]) for it in items], 612.0, 762.0)
    assert xs is not None and 327.0 <= xs <= 337.0

    ordered = _sort_boxes_reading_order(items, 612.0, 762.0)
    # First 2 must be CHƯƠNG I then banner, followed by all 12 left lines then all 12 right lines
    assert ordered[0][1] == 130.0
    assert ordered[1][1] == 159.0
    left_part = ordered[2:14]
    right_part = ordered[14:]
    assert all(it[2] < xs for it in left_part)
    assert all(it[0] > xs for it in right_part)

    # Regional 2-column zone below full-width body (Vietnamese official decree bottom: Nơi nhận + TM. CHÍNH PHỦ)
    decree = [
        _mk(40, 40, 255, 52),
        _mk(40, 60, 255, 72),
        _mk(40, 80, 175, 92),  # short closing body line crossing mid_x=150
        _mk(170, 110, 225, 120),  # TM. CHÍNH PHỦ
        _mk(176, 122, 220, 132),  # THỦ TƯỚNG
        _mk(32, 125, 130, 133),   # Nơi nhận
        _mk(32, 138, 132, 146),   # - Ban Bí thư
        _mk(32, 150, 135, 158),   # - Thủ tướng
        _mk(32, 165, 135, 173),   # - Các Bộ
        _mk(175, 185, 232, 196),  # Nguyễn Tấn Dũng
        _mk(32, 190, 110, 198),   # - Lưu: Văn thư
    ]
    dec_ord = _sort_boxes_reading_order(decree, 288.0, 398.0)
    tail = dec_ord[3:]
    # Left column (Nơi nhận...) must finish before Right column (TM. CHÍNH PHỦ -> Nguyễn Tấn Dũng) starts!
    tail_sides = [0 if it[2] <= 150.0 else 1 for it in tail]
    switches = sum(1 for a, b in zip(tail_sides, tail_sides[1:]) if a != b)
    assert switches == 1


def test_giant_canvas_dpi_cap_and_pixmap_oom_guard():
    doc = pymupdf.open()
    pg = doc.new_page(width=2500.0, height=3690.0)
    eff_dpi = compute_adaptive_ocr_dpi(pg, 200)
    assert 40 <= eff_dpi <= 60
    assert (3690.0 * eff_dpi / 72.0) <= 2900.0

    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    m.open_bytes(raw, "giant.pdf")
    pix = m.render_page_pixmap(0, zoom=3.0, max_side_px=2048)
    assert pix is not None
    assert max(pix.width, pix.height) <= 2050
    m.close()


def test_replace_all_on_scanned_ocr_covers_old_pixels():
    """Replace All on an OCR'd scanned page must paint paper patches over old scanned ink pixels."""
    # Create synthetic yellow-paper scanned PDF with dark text burned into raster image
    im = Image.new("RGB", (800, 300), (242, 234, 210))
    dr = ImageDraw.Draw(im)
    dr.rectangle([80, 100, 560, 138], fill=(35, 30, 25))  # simulated dark scanned line
    import io

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    doc = pymupdf.open()
    pg = doc.new_page(width=400.0, height=150.0)
    pg.insert_image(pg.rect, stream=buf.getvalue())
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    m.open_bytes(raw, "scan.pdf")
    ocr_line = OCRLine(
        text="Dòng chữ cũ cần thay thế",
        bbox_pt=(40.0, 50.0, 280.0, 69.0),
        confidence=0.95,
        est_font_size=13.0,
    )
    assert m.apply_ocr_lines_to_page(0, [ocr_line]) == 1
    runs_cnt, reps_cnt = m.replace_all("cũ", "MỚI", page_index=0)
    assert runs_cnt == 1 and reps_cnt == 1

    # Verify old dark bar on the far right (beyond shorter/different text) was covered by paper-colored patch!
    pix = m.get_page(0).get_pixmap(dpi=72, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    # Sample right side of the old dark bar (x=250..275, y=55..65) where new text doesn't reach
    patch_lum = float(arr[55:65, 250:275].mean())
    assert patch_lum > 180.0, f"Old scanned pixels were NOT covered by replace_all! mean_lum={patch_lum}"
    m.close()


def test_ocr_noise_filter_and_punctuation_polish():
    assert _is_noise_hallucination("Charms", 0.27, 32, 31) is True
    assert _is_noise_hallucination("%", 0.37, 8, 8) is True
    assert _is_noise_hallucination("s", 0.20, 8, 8) is True
    assert _is_noise_hallucination("84", 0.92, 18, 16) is False
    assert _is_noise_hallucination("Việt Nam", 0.91, 90, 14) is False

    assert _clean_ocr_punctuation("?71 ?") == "— 71 —"
    assert _clean_ocr_punctuation("?Tôi thật không hiểu gì cả.") == "— Tôi thật không hiểu gì cả."
    assert _clean_ocr_punctuation("3. ?Bản chính văn bản? là bản") == "3. “Bản chính văn bản” là bản"
    assert _clean_ocr_punctuation("real-estate?related") == "real-estate–related"
    # Genuine Vietnamese question must NEVER be altered
    assert _clean_ocr_punctuation("Bạn có khỏe không?") == "Bạn có khỏe không?"


def test_word_export_skips_diagonal_watermarks(tmp_path):
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    font = pymupdf.Font("tiro")
    tw = pymupdf.TextWriter(pg.rect)
    tw.append((72, 100), "Quyet dinh chinh thuc", font=font, fontsize=14)
    tw.write_text(pg)
    # Add 45-degree rotated watermark
    tw_wm = pymupdf.TextWriter(pg.rect)
    tw_wm.append((120, 420), "CONFIDENTIAL_WATERMARK_123", font=font, fontsize=22)
    tw_wm.write_text(pg, morph=(pymupdf.Point(120, 420), pymupdf.Matrix(45)))
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    m.open_bytes(raw, "wm.pdf")
    out_docx = tmp_path / "clean.docx"
    ok, _ = export_pdf_to_word(m, [0], out_docx)
    assert ok and out_docx.is_file()
    d = Document(str(out_docx))
    joined = "\n".join(p.text for p in d.paragraphs)
    assert "Quyet dinh chinh thuc" in joined
    assert "CONFIDENTIAL_WATERMARK_123" not in joined
    m.close()


def test_rotated_page_90_180_270_ocr_edit_add_replace_all():
    """Scanned pages with /Rotate 90, 180, 270 must preserve visual layout, all injected OCR runs,
    in-place edit_text_run, add_text, and replace_all without clipping or sideways writing."""
    import io

    im = Image.new("RGB", (600, 900), (248, 248, 245))
    buf = io.BytesIO()
    im.save(buf, format="PNG")

    for rot in (90, 180, 270):
        doc = pymupdf.open()
        pg = doc.new_page(width=595.0, height=842.0)
        pg.insert_image(pg.rect, stream=buf.getvalue())
        pg.set_rotation(rot)
        raw = doc.tobytes()
        doc.close()

        m = PDFDocumentModel()
        m.open_bytes(raw, f"rot_{rot}.pdf")
        orig_rect = pymupdf.Rect(m.get_page(0).rect)
        pw, ph = float(orig_rect.width), float(orig_rect.height)

        # Place OCR lines across the FULL visual width (including past x=600 on 842pt landscape!)
        ocr_lines = [
            OCRLine(text="CÔNG TY CỔ PHẦN CÔNG NGHỆ S9", bbox_pt=(80.0, 40.0, pw - 80.0, 62.0), confidence=0.95, est_font_size=14.0),
            OCRLine(text="Bảng cấu hình kỹ thuật chào thầu", bbox_pt=(pw * 0.55, ph * 0.45, pw - 30.0, ph * 0.45 + 18.0), confidence=0.94, est_font_size=12.0),
        ]
        inj = m.apply_ocr_lines_to_page(0, ocr_lines)
        assert inj == 2
        assert m.get_page(0).rotation == 0
        assert abs(m.get_page(0).rect.width - pw) < 1.0
        assert abs(m.get_page(0).rect.height - ph) < 1.0

        runs = m.get_text_runs(0)
        assert len(runs) == 2
        assert any("CÔNG NGHỆ S9" in r.text for r in runs)
        assert any("chào thầu" in r.text for r in runs)

        # Edit line + replace_all + add_text in visual coordinates
        t1 = next(r for r in runs if "CÔNG NGHỆ S9" in r.text)
        res = m.edit_text_run(0, t1, "CÔNG TY CỔ PHẦN S9 [OK]")
        assert res.success
        rc, rep = m.replace_all("chào thầu", "NGHIỆM THU", page_index=0)
        assert rc == 1 and rep == 1
        res_add = m.add_text(0, (pw - 180.0, ph - 50.0), "Ghi chú cuối trang", font_size=11.0)
        assert res_add.success

        runs_final = m.get_text_runs(0)
        joined = " | ".join(r.text for r in runs_final)
        assert "S9 [OK]" in joined and "NGHIỆM THU" in joined and "Ghi chú cuối trang" in joined
        # Verify added note sits near expected visual bottom-right (NOT clipped or rotated sideways!)
        note = next(r for r in runs_final if "Ghi chú cuối trang" in r.text)
        assert note.bbox[0] > pw - 200.0 and note.bbox[1] > ph - 70.0
        assert abs(note.angle_deg) < 1.0
        m.close()


def test_rotated_digital_page_90_180_270_extract_orient_and_edit():
    """Digital PDFs with /Rotate 90/180/270 must report visual coords in extract_line_runs,
    detect exact upright restoration delta in detect_page_orientation, and edit cleanly in place."""
    from src.core.viet_ocr import VietOCREngine

    ocr = VietOCREngine()
    expected_orient = {0: 0, 90: 270, 180: 180, 270: 90}
    expected_angle = {0: 0.0, 90: -90.0, 180: 180.0, 270: 90.0}

    for rot in (0, 90, 180, 270):
        doc = pymupdf.open()
        pg = doc.new_page(width=595.0, height=842.0)
        f = pymupdf.Font("tiro")
        tw = pymupdf.TextWriter(pg.rect)
        tw.append((80.0, 120.0), "Quyet dinh phe duyet ho so moi thau Viettel 2026", font=f, fontsize=14.0)
        tw.append((80.0, 150.0), "Can cu Luat Dau thau va nghi dinh huong dan thi hanh", font=f, fontsize=12.0)
        tw.write_text(pg)
        pg.set_rotation(rot)
        raw = doc.tobytes()
        doc.close()

        m = PDFDocumentModel()
        m.open_bytes(raw, f"digital_rot_{rot}.pdf")
        # 1. Auto-orient must work BEFORE any edit or normalization!
        assert ocr.detect_page_orientation(m.get_page(0)) == expected_orient[rot]

        # 2. extract_line_runs must return visual coordinates & visual angle
        runs = m.get_text_runs(0)
        assert len(runs) == 2
        t0 = next(r for r in runs if "Viettel 2026" in r.text)
        assert abs(t0.angle_deg - expected_angle[rot]) < 1.0
        orig_bbox = t0.bbox

        # 3. Edit in place: old text must be redacted at exact visual location & rewritten along same angle
        res = m.edit_text_run(0, t0, "Quyet dinh da sua doi 2026")
        assert res.success
        runs_after = m.get_text_runs(0)
        assert not any("Viettel 2026" in r.text for r in runs_after)
        edited = next(r for r in runs_after if "da sua doi 2026" in r.text)
        assert abs(edited.angle_deg - expected_angle[rot]) < 1.0
        assert abs(edited.origin[0] - t0.origin[0]) < 3.0 and abs(edited.origin[1] - t0.origin[1]) < 3.0
        m.close()


def test_batch_rotate_pages_and_auto_orient_undo_redo():
    doc = pymupdf.open()
    for _ in range(4):
        doc.new_page(width=595, height=842)
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    m.open_bytes(raw, "batch_rot.pdf")
    assert m.rotate_pages([1, 2], 90) == 2
    assert [m.get_page(i).rotation for i in range(4)] == [0, 90, 90, 0]

    assert m.apply_page_rotations_map({0: 180, 1: 270, 3: 90}) == 3
    assert [m.get_page(i).rotation for i in range(4)] == [180, 0, 90, 90]

    assert m.undo()
    assert [m.get_page(i).rotation for i in range(4)] == [0, 90, 90, 0]
    assert m.undo()
    assert [m.get_page(i).rotation for i in range(4)] == [0, 0, 0, 0]
    assert m.redo()
    assert [m.get_page(i).rotation for i in range(4)] == [0, 90, 90, 0]
    m.close()


def test_scanned_table_x_interval_clustering_and_ocr_dominated_export():
    """5-column scanned table with narrow Col 0, centered Col 1 header, distant letterhead, and
    slightly tilted OCR spans must export cleanly to 5 columns with zero text reversal or merging."""
    from src.core.exporters import _cluster_ocr_lines_to_table, extract_tables_from_pages

    ocr_lines = [
        # Distant top letterhead (must be excluded from table!)
        OCRLine(text="S9 TECH", bbox_pt=(235.0, 55.0, 280.0, 68.0), confidence=0.9, est_font_size=10.0),
        OCRLine(text="Tel: +84.962.98.93.98", bbox_pt=(370.0, 55.0, 480.0, 68.0), confidence=0.9, est_font_size=10.0),
        # 5-column table header (centered 'Tên sản phẩm' above left-aligned body)
        OCRLine(text="TT", bbox_pt=(98.0, 327.0, 120.0, 343.0), confidence=0.95, est_font_size=12.0),
        OCRLine(text="Tên sản phẩm, hàng hóa", bbox_pt=(192.0, 327.0, 312.0, 344.0), confidence=0.95, angle_deg=-0.8, est_font_size=12.0),
        OCRLine(text="SL", bbox_pt=(390.0, 327.0, 408.0, 343.0), confidence=0.95, est_font_size=12.0),
        OCRLine(text="ĐV", bbox_pt=(422.0, 327.0, 444.0, 343.0), confidence=0.95, est_font_size=12.0),
        OCRLine(text="Hãng, nước SX", bbox_pt=(460.0, 327.0, 540.0, 343.0), confidence=0.95, est_font_size=12.0),
        # Row 1
        OCRLine(text="1", bbox_pt=(103.0, 348.0, 115.0, 363.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="SVR Dell Pwr 3000W", bbox_pt=(125.0, 348.0, 236.0, 362.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="2", bbox_pt=(392.0, 349.0, 405.0, 364.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="Cái", bbox_pt=(424.0, 349.0, 444.0, 364.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="Dell/Philippines", bbox_pt=(458.0, 349.0, 536.0, 365.0), confidence=0.95, angle_deg=-0.95, est_font_size=11.0),
        # Row 2
        OCRLine(text="2", bbox_pt=(102.0, 369.0, 115.0, 384.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="SVR DELL R650 5318Y", bbox_pt=(125.0, 369.0, 340.0, 383.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="4", bbox_pt=(392.0, 369.0, 405.0, 384.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="Bộ", bbox_pt=(424.0, 369.0, 444.0, 384.0), confidence=0.95, est_font_size=10.0),
        OCRLine(text="Dell/Malaysia", bbox_pt=(462.0, 369.0, 532.0, 385.0), confidence=0.95, angle_deg=-1.0, est_font_size=11.0),
    ]

    tb = _cluster_ocr_lines_to_table(ocr_lines, 1)
    assert tb is not None
    assert tb.headers == ["TT", "Tên sản phẩm, hàng hóa", "SL", "ĐV", "Hãng, nước SX"]
    assert tb.rows[0] == ["1", "SVR Dell Pwr 3000W", "2", "Cái", "Dell/Philippines"]
    assert tb.rows[1] == ["2", "SVR DELL R650 5318Y", "4", "Bộ", "Dell/Malaysia"]

    # Also verify after injecting as invisible OCR onto a scanned PDF (bypasses buggy PyMuPDF find_tables reversal!)
    doc = pymupdf.open()
    doc.new_page(width=595.0, height=842.0)
    raw = doc.tobytes()
    doc.close()
    m = PDFDocumentModel()
    m.open_bytes(raw, "tac.pdf")
    m.apply_ocr_lines_to_page(0, ocr_lines)
    tables = extract_tables_from_pages(m, [0])
    assert len(tables) == 1
    assert tables[0].rows[0] == ["1", "SVR Dell Pwr 3000W", "2", "Cái", "Dell/Philippines"]
    assert tables[0].rows[1] == ["2", "SVR DELL R650 5318Y", "4", "Bộ", "Dell/Malaysia"]
    m.close()


def test_standalone_question_mark_endash_cleanup():
    assert _clean_ocr_punctuation("Độc lập ? Tự do ? Hạnh phúc") == "Độc lập – Tự do – Hạnh phúc"
    assert _clean_ocr_punctuation("Tập đoàn công nghiệp ? Viễn thông") == "Tập đoàn công nghiệp – Viễn thông"
    assert _clean_ocr_punctuation("Bạn có đồng ý không?") == "Bạn có đồng ý không?"


def test_gui_rotation_tools_and_ocr_auto_orient_ui():
    import os
    from PySide6.QtWidgets import QApplication
    from src.ui.main_window import MainWindow
    from src.ui.ocr_dialog import OCRDialog

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.open_sample_demo()
    app.processEvents()

    assert win.btn_tb_rotate.isEnabled()
    assert win.act_rot_left.isEnabled()
    assert win.act_rot_right.isEnabled()
    assert win.act_rot_180.isEnabled()
    assert win.act_rot_batch.isEnabled()
    assert win.act_auto_orient_page.isEnabled()
    assert win.act_auto_orient_all.isEnabled()

    # Rotate right 90 -> left 90 -> 180 -> undo
    win.act_rot_right.trigger()
    assert win.model.get_page(0).rotation == 90
    win.act_rot_180.trigger()
    assert win.model.get_page(0).rotation == 270
    win.act_rot_left.trigger()
    assert win.model.get_page(0).rotation == 180
    win.action_undo()
    assert win.model.get_page(0).rotation == 270

    # Verify OCRDialog auto-orient checkbox defaults to True
    dlg = OCRDialog(win.model, 0, win.ocr_engine, win.ai_engine, win)
    assert dlg.chk_auto_orient.isChecked() is True
    dlg.close()

    # Verify bilingual retranslate covers new rotation actions cleanly
    win.toggle_language()
    assert "Rotate 180" in win.act_rot_180.text() or "Xoay 180" in win.act_rot_180.text()
    win.toggle_language()
    win.model._modified = False
    win.close()
    app.processEvents()


def test_cropbox_nonzero_origin_ocr_edit_add_and_undo():
    """PDFs with non-zero CropBox origin (78/386 real books!) must preserve 100% of OCR runs,
    in-place edits, and add_text at exact visual coordinates + clean Page-Delta Undo/Redo."""
    import io

    im = Image.new("RGB", (612, 1008), (248, 248, 244))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    doc = pymupdf.open()
    for _ in range(3):
        pg = doc.new_page(width=612.0, height=1008.0)
        pg.insert_image(pg.rect, stream=buf.getvalue())
        pg.set_cropbox(pymupdf.Rect(297.36, 9.36, 612.0, 504.0))
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    ok, msg = m.open_bytes(raw, "cropbox_nonzero.pdf")
    assert ok and msg == "OK"
    orig_rect = pymupdf.Rect(m.get_page(1).rect)

    ocr_lines = [
        OCRLine(text="170 MÓN ĂN CHAY", bbox_pt=(25.0, 22.0, 145.0, 38.0), confidence=0.95, est_font_size=11.0),
        OCRLine(text="MÌ XÀO CHAY", bbox_pt=(120.0, 65.0, 210.0, 82.0), confidence=0.95, est_font_size=12.0),
    ]
    assert m.apply_ocr_lines_to_page(1, ocr_lines) == 2
    runs = m.get_text_runs(1)
    assert len(runs) == 2
    assert abs(m.get_page(1).rect.width - orig_rect.width) < 1.0
    assert abs(m.get_page(1).rect.height - orig_rect.height) < 1.0

    tgt = next(r for r in runs if "MÌ XÀO" in r.text)
    assert m.edit_text_run(1, tgt, "MÌ XÀO ĐẶC BIỆT").success
    assert m.add_text(1, (30.0, 45.0), "Ghi chú CropBox", font_size=10.0).success
    runs_now = m.get_text_runs(1)
    assert any("MÌ XÀO ĐẶC BIỆT" in r.text for r in runs_now)
    note = next(r for r in runs_now if "Ghi chú CropBox" in r.text)
    assert abs(note.bbox[0] - 30.0) < 2.5 and abs(note.bbox[1] - 45.0) < 4.5

    assert m.undo()  # undo add_text
    assert not any("Ghi chú CropBox" in r.text for r in m.get_text_runs(1))
    assert m.redo()
    assert any("Ghi chú CropBox" in r.text for r in m.get_text_runs(1))
    m.close()


def test_page_level_delta_undo_and_rotation_undo_ram():
    """Single-page edits and rotations must use lightweight Delta Undo preserving TOC."""
    doc = pymupdf.open()
    for i in range(6):
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 100), f"Page {i + 1} original content", fontsize=12)
    doc.set_toc([[1, "Chapter 1", 1], [1, "Chapter 2", 4]])
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    m.open_bytes(raw, "delta_undo.pdf")

    assert m.rotate_page(2, 90)
    assert m._undo_stack[-1].kind == "rotations" and m._undo_stack[-1].mem_bytes == 0
    assert m.get_page(2).rotation == 90

    assert m.add_text(1, (72.0, 150.0), "Added via Delta Undo", font_size=12.0).success
    assert m._undo_stack[-1].kind == "pages" and m._undo_stack[-1].page_indices == [1]
    assert any("Added via Delta Undo" in r.text for r in m.get_text_runs(1))

    assert m.undo()
    assert not any("Added via Delta Undo" in r.text for r in m.get_text_runs(1))
    assert m.get_toc() == [[1, "Chapter 1", 1], [1, "Chapter 2", 4]]
    assert m.undo()
    assert m.get_page(2).rotation == 0
    assert m.redo() and m.get_page(2).rotation == 90
    assert m.redo() and any("Added via Delta Undo" in r.text for r in m.get_text_runs(1))
    m.close()


def test_avn_mac_vni_and_obfuscated_tte_vni_decoding():
    """Mac-VNI (AVn*) and obfuscated TTE* VNI fonts decode accurately while leaving Unicode & European text intact."""
    from src.core.vn_legacy_encoding import (
        avn_mac_vni_to_unicode,
        decode_legacy_vn_span,
        detect_legacy_vn_encoding,
        has_potential_legacy_vn_text,
    )

    assert detect_legacy_vn_encoding("OEMLMF+AVnPalatino2") == "avn"
    assert detect_legacy_vn_encoding("AVnGiovanni-Bold") == "avn"
    assert detect_legacy_vn_encoding("FKETZJ+TTE2327520t00") == ""

    assert (
        avn_mac_vni_to_unicode("18 QUY LUÊÅT BÊËT BIÏËN PHAÁT TRIÏÍN DANH TIÏËNG THÛÚNG HIÏÅU CÖNG TY")
        == "18 QUY LUẬT BẤT BIẾN PHÁT TRIỂN DANH TIẾNG THƯƠNG HIỆU CÔNG TY"
    )
    assert (
        avn_mac_vni_to_unicode("Àaánh cùæp yá tûúãng! Chùèng haån, dô nhiïn àïí àûúåc")
        == "Đánh cắp ý tưởng! Chẳng hạn, dĩ nhiên để được"
    )
    assert avn_mac_vni_to_unicode("BÍ QUYẾT THÀNH CÔNG tin tưởng") == "BÍ QUYẾT THÀNH CÔNG tin tưởng"

    # Obfuscated font name (TTE2327520t00) decoded via Vietnamese-only VNI content signatures
    obf = "Sau ñaây laø 55 caùch ñònh vò saûn phaåm ñeå thaønh coâng"
    assert has_potential_legacy_vn_text(obf) is True
    assert decode_legacy_vn_span(obf, "FKETZJ+TTE2327520t00") == "Sau đây là 55 cách định vị sản phẩm để thành công"

    # European Latin-1 text must NEVER falsely trigger legacy Vietnamese decoding!
    for euro in ("über naïve résumé garçon español mañana café crème", "Die Größe der Straßen in München"):
        assert has_potential_legacy_vn_text(euro) is False
        assert decode_legacy_vn_span(euro, "TimesNewRoman") == euro


def test_zero_page_corrupted_pdf_auto_recovery_and_empty_rejection():
    """Corrupted 0-page PDF with intact orphan /Type /Page objects auto-recovers; empty 0-page rejects cleanly."""
    import re

    doc = pymupdf.open()
    for idx in range(2):
        pg = doc.new_page(width=400, height=600)
        pg.insert_text((40, 80), f"Rescued page {idx + 1}", fontsize=14)
    good_bytes = doc.tobytes()
    doc.close()

    # Corrupt /Pages Kids & Count in raw bytes (simulates real disk/header corruption) while leaving both /Type /Page objects intact!
    corrupt_bytes = re.sub(rb"/Count\s+2", b"/Count 0", re.sub(rb"/Kids\s*\[[^\]]+\]", b"/Kids []", good_bytes))
    assert corrupt_bytes != good_bytes

    # Sanity check: raw PyMuPDF sees 0 pages
    chk = pymupdf.open(stream=corrupt_bytes, filetype="pdf")
    assert len(chk) == 0
    chk.close()

    m = PDFDocumentModel()
    ok, msg = m.open_bytes(corrupt_bytes, "broken_header.pdf")
    assert ok is True and msg == "RECOVERED:2" and m.page_count == 2 and m.is_modified is True
    assert any("Rescued page 1" in r.text for r in m.get_text_runs(0))
    assert any("Rescued page 2" in r.text for r in m.get_text_runs(1))
    m.close()

    # Genuinely empty 0-page PDF (zero orphan /Page objects) must return (False, ...) cleanly
    empty_doc = pymupdf.open()
    empty_doc.new_page()
    empty_doc.delete_page(0)
    # Construct minimal valid 0-page PDF bytes
    minimal_empty = b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n2 0 obj<< /Type /Pages /Kids [] /Count 0 >>endobj\nxref\n0 3\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \ntrailer<< /Size 3 /Root 1 0 R >>\nstartxref\n111\n%%EOF"
    empty_doc.close()
    m2 = PDFDocumentModel()
    ok2, msg2 = m2.open_bytes(minimal_empty, "truly_empty.pdf")
    assert ok2 is False and "0 trang" in msg2


def test_micro_page_adaptive_dpi_min_fs_and_zoom():
    """Micro-pages (89x102pt..138x110pt) get high adaptive OCR DPI, proportional min_fs, and 1000% zoom."""
    import os
    from PySide6.QtWidgets import QApplication
    from src.ui.main_window import MainWindow

    doc = pymupdf.open()
    pg = doc.new_page(width=137.8, height=109.6)
    assert compute_adaptive_ocr_dpi(pg, 200) >= 700
    assert PDFDocumentModel._min_font_size_for_page(pg) <= 2.0
    raw = doc.tobytes()
    doc.close()

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.model.open_bytes(raw, Path("micro.pdf"))
    win._enter_workspace()
    win.set_zoom(8.0)
    assert abs(win.current_zoom - 8.0) < 0.01
    win.model._modified = False
    win.close()
    app.processEvents()


def test_fast_search_skips_empty_scans_and_matches_legacy_vn_pages():
    """search_text() pre-filters empty scan pages fast while still matching obfuscated VNI & Unicode pages."""
    doc = pymupdf.open()
    # 5 blank scan pages + 1 obfuscated VNI page + 1 Unicode page
    for _ in range(5):
        doc.new_page(width=595, height=842)
    pg_vni = doc.new_page(width=595, height=842)
    pg_vni.insert_text((72, 100), "Sau ñaây laø 55 caùch ñònh vò saûn phaåm", fontsize=12)
    pg_uni = doc.new_page(width=595, height=842)
    pg_uni.insert_text((72, 100), "Quyet dinh phe duyet ke hoach 2026", fontsize=12)
    raw = doc.tobytes()
    doc.close()

    m = PDFDocumentModel()
    m.open_bytes(raw, "fast_search.pdf")
    hits_vni = m.search_text("định vị sản phẩm")
    assert len(hits_vni) == 1 and hits_vni[0].page_index == 5
    hits_uni = m.search_text("ke hoach 2026")
    assert len(hits_uni) == 1 and hits_uni[0].page_index == 6
    assert m.search_text("khong_ton_tai_xyz") == []
    m.close()


def test_ai_gemini_503_auto_fallback_and_clean_errors():
    """Overloaded Gemini preview model (HTTP 503) must fail fast & fall back once to gemini-3.5-flash-lite;
    auth errors (401/403) must NOT retry and must sanitize secrets into clean Vietnamese messages."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch
    from src.core.ai_engine import AIEngine, AISettings, DEFAULT_GEMINI_MODEL

    assert AISettings().gemini_model == DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"

    st = AISettings(provider="gemini", gemini_api_key="FAKE_SECRET_KEY_12345", gemini_model="gemini-4-hydrogen")
    eng = AIEngine(st)

    mock_client = MagicMock()
    mock_client.interactions.create.side_effect = [
        RuntimeError("Error code: 503 - {'type': 'service_unavailable', 'message': 'high demand'}"),
        SimpleNamespace(output_text="Kết nối thành công!"),
    ]
    with patch("google.genai.Client", return_value=mock_client) as ctor:
        ok, msg = eng.test_connection()
        assert ok is True
        assert DEFAULT_GEMINI_MODEL in msg
        assert eng.last_used_model == DEFAULT_GEMINI_MODEL
        ctor.assert_called_once()
        assert mock_client.interactions.create.call_count == 2
        assert mock_client.interactions.create.call_args_list[0].kwargs["model"] == "gemini-4-hydrogen"
        assert mock_client.interactions.create.call_args_list[1].kwargs["model"] == DEFAULT_GEMINI_MODEL

    # Permanent 401 auth error must NOT fall back and must NEVER leak API key
    mock_client2 = MagicMock()
    mock_client2.interactions.create.side_effect = RuntimeError(
        "401 API_KEY_INVALID for key=FAKE_SECRET_KEY_12345"
    )
    with patch("google.genai.Client", return_value=mock_client2):
        ok2, msg2 = eng.test_connection()
        assert ok2 is False
        assert "FAKE_SECRET_KEY_12345" not in msg2
        assert "API Key Gemini không hợp lệ" in msg2
        assert mock_client2.interactions.create.call_count == 1


def test_ai_chat_markdown_tables_and_backticked_citations():
    """Chat HTML renderer must unwrap backticks around `[Trang N]` pills and render Markdown tables as <table>."""
    from src.ui.ai_panel import _markdown_to_chat_html

    md = (
        "### Kết quả rà soát\n"
        "- Thời hạn bảo đảm thực hiện hợp đồng là 45 ngày (`[Trang 72]`).\n\n"
        "| TT | Hạng mục | Trang |\n"
        "| :---: | :--- | ---: |\n"
        "| 1 | Máy chủ Dell R650 | [Trang 1] |\n"
    )
    out = _markdown_to_chat_html(md)
    assert 'href="page:72"' in out
    assert "<code><a" not in out
    assert "<table" in out and "<th>TT</th>" in out or "<th " in out
    assert "Máy chủ Dell R650" in out
    assert ":---:" not in out
    assert 'href="page:1"' in out


def test_ai_vision_ocr_giant_page_cap_and_separator_filter():
    """Vision AI OCR must cap giant pages to <=1800px and drop `| :---: |` separator lines."""
    import io
    from PIL import Image as PilImage
    from src.core.viet_ocr import VietOCREngine

    doc = pymupdf.open()
    pg = doc.new_page(width=2800.0, height=2000.0)
    captured_sizes = []

    class _FakeAI:
        def is_configured(self):
            return True

        def ocr_page_with_vision(self, img_bytes: bytes) -> str:
            im = PilImage.open(io.BytesIO(img_bytes))
            captured_sizes.append(im.size)
            return (
                "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n"
                "| TT | Tên hàng hóa | SL |\n"
                "| :---: | :--- | ---: |\n"
                "| 1 | Máy chủ Dell R650 | 02 |\n"
            )

    ocr = VietOCREngine()
    md, lines = ocr.ocr_pdf_page_vision_ai(pg, _FakeAI(), dpi=200)
    doc.close()

    assert captured_sizes and max(captured_sizes[0]) <= 1800
    texts = [ln.text for ln in lines]
    assert not any(":---" in t or "---" in t for t in texts)
    assert any("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM" in t for t in texts)
    assert any("Máy chủ Dell R650" in t and "|" not in t for t in texts)
