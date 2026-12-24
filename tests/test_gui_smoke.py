"""Offscreen PySide6 GUI smoke tests & visual screenshot capture."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from src.ui.main_window import MainWindow


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        # Offscreen platform on Windows doesn't autoload system UI fonts; register Segoe UI for faithful renders
        for fpath in (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"):
            if Path(fpath).is_file():
                QFontDatabase.addApplicationFont(fpath)
        app.setFont(QFont("Segoe UI", 10))
    return app


def test_gui_full_workflow_and_render(tmp_path: Path):
    app = _get_app()
    win = MainWindow()
    win.resize(1360, 860)
    win.show()
    app.processEvents()

    # Capture screenshot 0: Welcome screen
    shot_dir = Path(os.environ.get("PDFSTUDIO_SHOT_DIR", str(tmp_path)))
    shot_dir.mkdir(parents=True, exist_ok=True)
    win.grab().save(str(shot_dir / "00_welcome_screen.png"))

    # 1. Open sample Vietnamese PDF
    win.open_sample_demo()
    app.processEvents()
    assert win.model.is_open
    assert win.model.page_count == 2
    assert win.root_stack.currentIndex() == 1

    # Capture screenshot 1: Main workspace with sample PDF
    win.grab().save(str(shot_dir / "01_main_workspace.png"))

    # 2. Simulate clicking an existing line to open live inline font-matched editor
    runs = win.canvas.runs
    target = next(r for r in runs if "Độc lập" in r.text)
    win.canvas._start_edit_existing_run(target)
    app.processEvents()
    assert win.canvas.overlay is not None

    # Append extra Vietnamese text inside inline editor!
    win.canvas.overlay.editor.setPlainText("Độc lập - Tự do - Hạnh phúc (Bản sửa đổi)")
    app.processEvents()
    win.grab().save(str(shot_dir / "02_inline_edit_active.png"))

    # Commit the inline edit!
    win.canvas.commit_active_edit()
    app.processEvents()
    assert win.canvas.overlay is None
    assert any("Bản sửa đổi" in r.text for r in win.model.get_text_runs(0))

    # 3. Test Add Text mode (auto-sampling nearest font!)
    win.set_tool_mode("add_text")
    win.canvas._start_add_text_at(68.0, 628.0, wrap_width_pt=420.0)
    app.processEvents()
    assert win.canvas.overlay is not None
    win.canvas.overlay.editor.setPlainText(
        "Nội dung viết thêm mới bằng công cụ Thêm chữ: Tự động nhận diện đúng font Times New Roman của tài liệu!"
    )
    win.canvas.commit_active_edit()
    app.processEvents()
    assert any("Nội dung viết thêm mới" in r.text for r in win.model.get_text_runs(0))

    # 4. Delete one table cell cleanly keeping borders intact
    win.set_tool_mode("delete_text")
    runs_now = win.model.get_text_runs(0)
    del_target = next(r for r in runs_now if "Chờ duyệt" in r.text)
    win.canvas._delete_run_immediately(del_target)
    app.processEvents()
    assert not any("Chờ duyệt" in r.text for r in win.model.get_text_runs(0))

    win.grab().save(str(shot_dir / "03_after_edits.png"))

    # Export edited page 1 directly to PNG to visually inspect crisp PDF output
    win.model.export_page_image(0, shot_dir / "04_edited_page_pdf_render.png", dpi=160)

    # 5. Switch to AI Assistant tab with a sample cited response and capture screenshot!
    win.action_focus_ai_panel()
    win.ai_panel._append_message("user", "Tóm tắt nhanh tài liệu này và cho biết ai phụ trách báo giá?")
    win.ai_panel._append_message(
        "ai",
        "**Tóm tắt tài liệu:**\n- Giới thiệu chỉnh sửa PDF giữ nguyên font gốc [Trang 1]\n"
        "- **Trần Thị Bình** phụ trách hạng mục *Cập nhật báo giá tháng 12* (Đang xử lý) [Trang 1]\n"
        "- Phần thử nghiệm Tìm & Thay thế cho **Công ty ABC** nằm ở [Trang 2]",
    )
    app.processEvents()
    win.grab().save(str(shot_dir / "07_ai_assistant_tab.png"))

    # Test clickable [Trang 2] jump from AI panel!
    from PySide6.QtCore import QUrl

    win.ai_panel._on_link_clicked(QUrl("page:2"))
    app.processEvents()
    assert win.current_page == 1

    # Test HTML escaping security on malicious PDF font names in InspectorPanel!
    win.inspector.set_detected_font(
        pdf_font_name="<script>alert(1)</script>BadFont",
        resolved=None,
        font_size=12.0,
        color_rgb=(0.0, 0.0, 0.0),
        bold=False,
        italic=False,
    )
    assert "&lt;script&gt;" in win.inspector.lbl_orig_font.text()

    # Test live VI <-> EN bilingual UI switching!
    win.toggle_language()
    app.processEvents()
    lang_after_1 = win.btn_tb_lang.text()
    win.toggle_language()
    app.processEvents()
    assert win.btn_tb_lang.text() != lang_after_1

    # Return to page 1 for Dark Mode + Find & Replace screenshot
    win.go_to_page(0)
    win.right_tabs.setCurrentWidget(win.inspector)
    win.toggle_dark_mode(True)
    win._open_find(show_replace=True)
    win.find_bar.txt_find.setText("Việt Nam")
    app.processEvents()
    win.grab().save(str(shot_dir / "05_dark_mode_find.png"))

    # Reset dark mode & close cleanly without modal prompt
    win.toggle_dark_mode(False)
    win.model._modified = False
    win.close()
    app.processEvents()
