"""End-to-end tests for PDFDocumentModel editing, font preservation, deletion,
adding text, region erasing, find & replace, undo/redo, and saving."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from src.core.font_manager import FontManager
from src.core.pdf_document import PDFDocumentModel
from src.core.sample_pdf import generate_sample_pdf_bytes


@pytest.fixture(scope="module")
def fm() -> FontManager:
    return FontManager()


def test_edit_and_append_keeps_font_size_color_baseline_and_background(fm: FontManager):
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())

    page0 = model.get_page(0)
    drawings_before = len(page0.get_drawings())
    runs = model.get_text_runs(0)

    # Locate the colored banner title: "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM"
    target = next(r for r in runs if "CỘNG HÒA" in r.text)
    orig_origin = target.origin
    orig_size = target.font_size
    orig_color = target.color_int

    new_text = "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM — BẢN CẬP NHẬT 2026"
    res = model.edit_text_run(0, target, new_text, all_runs=runs)
    assert res.success
    assert res.resolved_font is not None
    assert "Times" in res.resolved_font.display_name
    assert res.resolved_font.is_bold is True

    # Background drawings (blue box, table grid, etc.) must be 100% preserved!
    assert len(model.get_page(0).get_drawings()) == drawings_before

    # Verify new text exists at the exact same baseline, size, color, and bold font!
    runs_after = model.get_text_runs(0)
    updated = next(r for r in runs_after if "BẢN CẬP NHẬT 2026" in r.text)
    assert abs(updated.origin[0] - orig_origin[0]) < 0.5
    assert abs(updated.origin[1] - orig_origin[1]) < 0.5
    assert abs(updated.font_size - orig_size) < 0.2
    assert updated.color_int == orig_color
    assert "Bold" in updated.font_name or (updated.flags & 16)


def test_tight_line_deletion_preserves_adjacent_lines(fm: FontManager):
    doc = pymupdf.open()
    p = doc.new_page()
    f = pymupdf.Font(fontfile=r"C:\Windows\Fonts\arial.ttf")
    tw = pymupdf.TextWriter(p.rect)
    tw.append((60, 100), "Dòng 1: gypq phía trên", font=f, fontsize=12)
    tw.append((60, 112), "Dòng 2: ÁẤỆ cần xóa sạch", font=f, fontsize=12)
    tw.append((60, 124), "Dòng 3: phía dưới giữ nguyên", font=f, fontsize=12)
    tw.write_text(p)

    model = PDFDocumentModel(fm)
    model.open_bytes(doc.tobytes())
    runs = model.get_text_runs(0)
    assert len(runs) == 3

    mid = next(r for r in runs if "Dòng 2" in r.text)
    assert model.delete_text_run(0, mid, all_runs=runs)

    remaining = [r.text for r in model.get_text_runs(0)]
    assert any("Dòng 1: gypq phía trên" in t for t in remaining)
    assert any("Dòng 3: phía dưới giữ nguyên" in t for t in remaining)
    assert not any("Dòng 2" in t for t in remaining)


def test_add_text_with_sampled_font_and_multiline_wrap(fm: FontManager):
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())

    # Sample style near the italic subtitle inside the page
    runs = model.get_text_runs(0)
    date_run = next(r for r in runs if "Hà Nội" in r.text)
    sampled = model.sample_style_near(0, date_run.bbox[0], date_run.bbox[3] + 5)
    assert sampled is not None
    assert "Times" in sampled.font_name or "times" in sampled.font_name.lower()

    # Add wrapped Vietnamese paragraph in the blank box area preserving sampled font
    res = model.add_text(
        page_index=0,
        position=(66.0, 625.0),
        text="Đây là đoạn nội dung mới được viết thêm bằng tiếng Việt có dấu hoàn chỉnh và tự động xuống dòng gọn gàng trong khung.",
        font_size=sampled.font_size,
        sampled_pdf_font=sampled.font_name,
        sampled_flags=sampled.flags,
        wrap_width=240.0,
    )
    assert res.success
    new_runs = model.get_text_runs(0)
    wrapped_matches = [r for r in new_runs if r.bbox[1] >= 615 and r.bbox[3] <= 720]
    assert len(wrapped_matches) >= 2  # Successfully wrapped onto multiple lines!


def test_erase_region_text_only_and_auto_cover(fm: FontManager):
    doc = pymupdf.open()
    p = doc.new_page()
    # Cream background rectangle (simulating scanned colored paper)
    cream = (0.96, 0.93, 0.84)
    p.draw_rect(pymupdf.Rect(40, 40, 400, 200), color=None, fill=cream)
    f = pymupdf.Font(fontfile=r"C:\Windows\Fonts\arial.ttf")
    tw = pymupdf.TextWriter(p.rect)
    tw.append((60, 90), "Chữ cần xóa giữ nền", font=f, fontsize=14)
    tw.append((60, 150), "Chữ cần tẩy phủ màu nền tự động", font=f, fontsize=14)
    tw.write_text(p)

    model = PDFDocumentModel(fm)
    model.open_bytes(doc.tobytes())

    # 1. text_only erase
    assert model.erase_region(0, pymupdf.Rect(55, 72, 260, 98), mode="text_only")
    texts = [r.text for r in model.get_text_runs(0)]
    assert not any("giữ nền" in t for t in texts)
    assert any("phủ màu nền" in t for t in texts)

    # 2. cover_auto samples the cream background accurately
    sampled_rgb = model.sample_border_color(0, pymupdf.Rect(55, 132, 340, 158))
    assert abs(sampled_rgb[0] - cream[0]) < 0.04
    assert abs(sampled_rgb[1] - cream[1]) < 0.04
    assert abs(sampled_rgb[2] - cream[2]) < 0.04
    assert model.erase_region(0, pymupdf.Rect(55, 132, 340, 158), mode="cover_auto")
    assert len(model.get_text_runs(0)) == 0


def test_find_and_replace_all_keeps_font_and_undo_redo(fm: FontManager):
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())

    hits = model.search_text("Công ty ABC", case_sensitive=False)
    assert len(hits) >= 3

    runs_mod, total_reps = model.replace_all("Công ty ABC", "Tập đoàn Việt Nam", case_sensitive=False)
    assert runs_mod >= 3
    assert total_reps >= 3
    assert len(model.search_text("Công ty ABC")) == 0
    assert len(model.search_text("Tập đoàn Việt Nam")) >= 3

    # Undo restores original!
    assert model.can_undo
    assert model.undo()
    assert len(model.search_text("Công ty ABC")) >= 3
    assert len(model.search_text("Tập đoàn Việt Nam")) == 0

    # Redo reapplies!
    assert model.can_redo
    assert model.redo()
    assert len(model.search_text("Tập đoàn Việt Nam")) >= 3


def test_save_same_file_windows_no_lock_and_reopen(fm: FontManager, tmp_path: Path):
    pdf_path = tmp_path / "hop_dong_tieng_viet.pdf"
    pdf_path.write_bytes(generate_sample_pdf_bytes())

    model = PDFDocumentModel(fm)
    ok, _ = model.open_file(pdf_path)
    assert ok

    runs = model.get_text_runs(0)
    cell = next(r for r in runs if "Nguyễn Văn An" in r.text)
    res = model.edit_text_run(0, cell, "Nguyễn Hoàng Minh Đức", all_runs=runs)
    assert res.success

    # Save back to the EXACT same open path on Windows (must not raise PermissionError!)
    ok_save, msg = model.save()
    assert ok_save, msg
    assert not model.is_modified
    model.close()

    # Reopen from disk and confirm Vietnamese text persisted cleanly!
    model2 = PDFDocumentModel(fm)
    ok2, _ = model2.open_file(pdf_path)
    assert ok2
    texts = [r.text for r in model2.get_text_runs(0)]
    assert any("Nguyễn Hoàng Minh Đức" in t for t in texts)
    assert not any("Nguyễn Văn An" in t for t in texts)


def test_page_management_operations(fm: FontManager, tmp_path: Path):
    model = PDFDocumentModel(fm)
    model.open_bytes(generate_sample_pdf_bytes())
    assert model.page_count == 2

    assert model.insert_blank_page(1)
    assert model.page_count == 3
    assert model.duplicate_page(0)
    assert model.page_count == 4
    assert model.rotate_page(0, 90)
    assert model.get_page(0).rotation == 90
    assert model.delete_page(1)
    assert model.page_count == 3

    png_out = tmp_path / "page1.png"
    ok, msg = model.export_page_image(0, png_out, dpi=120)
    assert ok, msg
    assert png_out.is_file() and png_out.stat().st_size > 1000
