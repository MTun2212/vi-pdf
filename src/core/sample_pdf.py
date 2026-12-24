"""Creates a realistic Vietnamese multi-font sample PDF for instant testing & demonstration."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf


def _pick_font(*candidates: str) -> str:
    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in candidates:
        p = fonts_dir / name
        if p.is_file():
            return str(p)
    return ""


def generate_sample_pdf_bytes() -> bytes:
    """Generate a rich 2-page Vietnamese PDF using multiple real Windows fonts, colors, and tables."""
    doc = pymupdf.open()

    f_times = _pick_font("times.ttf", "arial.ttf")
    f_times_bd = _pick_font("timesbd.ttf", "arialbd.ttf")
    f_times_it = _pick_font("timesi.ttf", "ariali.ttf")
    f_arial = _pick_font("arial.ttf", "segoeui.ttf")
    f_arial_bd = _pick_font("arialbd.ttf", "segoeuib.ttf")

    def font_obj(path: str, fallback: str = "helv") -> pymupdf.Font:
        return pymupdf.Font(fontfile=path) if path else pymupdf.Font(fallback)

    ft = font_obj(f_times, "tiro")
    ft_bd = font_obj(f_times_bd, "tibo")
    ft_it = font_obj(f_times_it, "tiit")
    fa = font_obj(f_arial, "helv")
    fa_bd = font_obj(f_arial_bd, "hebo")

    # ---- Page 1: Official Vietnamese Document + Colored Box + Table ----
    p1 = doc.new_page(width=595, height=842)

    # Top colored banner box (tests that editing text keeps colored background intact!)
    p1.draw_rect(pymupdf.Rect(48, 42, 547, 130), color=(0.15, 0.39, 0.92), fill=(0.94, 0.96, 1.0), width=1.2)

    tw = pymupdf.TextWriter(p1.rect)
    tw.append((132, 72), "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", font=ft_bd, fontsize=14.5)
    tw.append((196, 94), "Độc lập - Tự do - Hạnh phúc", font=ft_bd, fontsize=13)
    tw.write_text(p1, color=(0.08, 0.18, 0.48))

    p1.draw_line((215, 100), (380, 100), color=(0.08, 0.18, 0.48), width=0.8)

    tw2 = pymupdf.TextWriter(p1.rect)
    tw2.append((335, 118), "Hà Nội, ngày 20 tháng 12 năm 2026", font=ft_it, fontsize=11.5)
    tw2.write_text(p1, color=(0.25, 0.3, 0.38))

    # Main Heading
    tw3 = pymupdf.TextWriter(p1.rect)
    tw3.append((165, 172), "TÀI LIỆU MẪU THỬ NGHIỆM PDF", font=fa_bd, fontsize=17)
    tw3.write_text(p1, color=(0.1, 0.12, 0.16))

    # Paragraph 1 (Times New Roman 12.5pt)
    tw4 = pymupdf.TextWriter(p1.rect)
    p1_lines = [
        "1. Chỉnh sửa trực tiếp và viết thêm nội dung (Giữ nguyên font gốc):",
        "   Bạn hãy nhấp chuột vào bất kỳ dòng chữ nào trên trang này để sửa chữ, xóa bớt",
        "   hoặc gõ nối tiếp nội dung tiếng Việt có dấu. Phần mềm sẽ tự động nhận diện đúng",
        "   font Times New Roman, Arial, cỡ chữ, in đậm/nghiêng và màu sắc ban đầu.",
    ]
    tw4.append((54, 215), p1_lines[0], font=ft_bd, fontsize=13)
    for i, ln in enumerate(p1_lines[1:], start=1):
        tw4.append((54, 215 + i * 20), ln, font=ft, fontsize=12.5)
    tw4.write_text(p1, color=(0.05, 0.05, 0.05))

    # Section 2 (Arial + Colored Highlight Note)
    p1.draw_rect(pymupdf.Rect(50, 312, 545, 382), color=(0.85, 0.65, 0.13), fill=(1.0, 0.98, 0.91), width=0.9)
    tw5 = pymupdf.TextWriter(p1.rect)
    tw5.append((64, 336), "Ghi chú quan trọng (Font Arial đậm, màu nâu đỏ):", font=fa_bd, fontsize=11.5)
    tw5.write_text(p1, color=(0.68, 0.25, 0.05))

    tw6 = pymupdf.TextWriter(p1.rect)
    tw6.append((64, 357), "Khi xóa hoặc sửa chữ trong khung màu này, nền vàng nhạt và đường viền", font=fa, fontsize=11)
    tw6.append((64, 373), "sẽ được giữ nguyên vẹn 100%, không bị đè ô trắng xấu xí.", font=fa, fontsize=11)
    tw6.write_text(p1, color=(0.2, 0.2, 0.2))

    # Section 3: Table (tests column separation & border preservation)
    tw7 = pymupdf.TextWriter(p1.rect)
    tw7.append((54, 420), "2. Bảng thông tin dự án (Thử sửa từng ô mà không làm hỏng viền bảng):", font=ft_bd, fontsize=13)
    tw7.write_text(p1, color=(0.05, 0.05, 0.05))

    table_top = 435
    row_h = 28
    cols = [54, 110, 330, 445, 545]
    headers = ["STT", "Hạng mục công việc", "Người phụ trách", "Trạng thái"]
    rows = [
        ["01", "Kiểm tra văn bản hợp đồng", "Nguyễn Văn An", "Hoàn thành"],
        ["02", "Cập nhật báo giá tháng 12", "Trần Thị Bình", "Đang xử lý"],
        ["03", "Bổ sung phụ lục tiếng Việt", "Lê Minh Cường", "Chờ duyệt"],
    ]

    # Header shading
    p1.draw_rect(pymupdf.Rect(cols[0], table_top, cols[-1], table_top + row_h), fill=(0.91, 0.94, 0.98), color=None)
    # Grid lines
    total_rows = len(rows) + 1
    for r in range(total_rows + 1):
        y = table_top + r * row_h
        p1.draw_line((cols[0], y), (cols[-1], y), color=(0.45, 0.52, 0.62), width=0.8)
    for cx in cols:
        p1.draw_line((cx, table_top), (cx, table_top + total_rows * row_h), color=(0.45, 0.52, 0.62), width=0.8)

    tw_hdr = pymupdf.TextWriter(p1.rect)
    for c_idx, htext in enumerate(headers):
        tw_hdr.append((cols[c_idx] + 8, table_top + 19), htext, font=fa_bd, fontsize=10.5)
    tw_hdr.write_text(p1, color=(0.1, 0.2, 0.4))

    tw_rows = pymupdf.TextWriter(p1.rect)
    for r_idx, rvals in enumerate(rows):
        y_base = table_top + (r_idx + 1) * row_h + 19
        for c_idx, val in enumerate(rvals):
            tw_rows.append((cols[c_idx] + 8, y_base), val, font=fa, fontsize=10.5)
    tw_rows.write_text(p1, color=(0.12, 0.14, 0.18))

    # Blank area prompt for Add Text testing
    p1.draw_rect(pymupdf.Rect(54, 580, 545, 720), color=(0.75, 0.8, 0.88), width=0.8, dashes="[4 3]")
    tw8 = pymupdf.TextWriter(p1.rect)
    tw8.append((66, 602), "Vùng trống để thử công cụ 'Thêm chữ mới' hoặc 'Lấy font':", font=ft_it, fontsize=11.5)
    tw8.write_text(p1, color=(0.4, 0.45, 0.55))

    # Footer
    tw_ft = pymupdf.TextWriter(p1.rect)
    tw_ft.append((270, 810), "Trang 1 / 2", font=ft, fontsize=10)
    tw_ft.write_text(p1, color=(0.45, 0.45, 0.45))

    # ---- Page 2 ----
    p2 = doc.new_page(width=595, height=842)
    tw_p2 = pymupdf.TextWriter(p2.rect)
    tw_p2.append((54, 80), "Trang 2: Thử nghiệm Tìm & Thay thế (Ctrl+H)", font=fa_bd, fontsize=15)
    tw_p2.append((54, 118), "Công ty ABC trân trọng thông báo kế hoạch làm việc năm 2026.", font=ft, fontsize=12.5)
    tw_p2.append((54, 142), "Đại diện Công ty ABC sẽ ký xác nhận các hạng mục đã thống nhất.", font=ft, fontsize=12.5)
    tw_p2.append((54, 174), "Hãy nhấn Ctrl+H để thử thay 'Công ty ABC' thành tên công ty của bạn!", font=ft_it, fontsize=12)
    tw_p2.write_text(p2, color=(0.1, 0.1, 0.12))

    tw_ft2 = pymupdf.TextWriter(p2.rect)
    tw_ft2.append((270, 810), "Trang 2 / 2", font=ft, fontsize=10)
    tw_ft2.write_text(p2, color=(0.45, 0.45, 0.45))

    # Add bookmarks (TOC) so the TOC sidebar works nicely too!
    doc.set_toc([
        [1, "1. Giới thiệu & Chỉnh sửa giữ font gốc", 1],
        [1, "2. Bảng thông tin dự án", 1],
        [1, "3. Thử nghiệm Tìm & Thay thế", 2],
    ])

    raw = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return raw
