"""Application entry point for PDF Studio (supports dev script, PyInstaller --onefile, and MSIX --onedir)."""

from __future__ import annotations

import ctypes
import datetime
import json
import os
import sys
import traceback
from pathlib import Path


def resource_path(relative: str) -> Path:
    """Resolve bundled data path across development, PyInstaller --onefile, and MSIX --onedir."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / relative
        if cand.exists():
            return cand
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for cand in (exe_dir / relative, exe_dir / "_internal" / relative):
            if cand.exists():
                return cand
    return Path(__file__).resolve().parent / relative


# Ensure project root is on sys.path in development mode
if not getattr(sys, "frozen", False):
    ROOT_DIR = Path(__file__).resolve().parent
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from src import __app_name__, __version__
from src.core.ai_engine import _sanitize_error_text
from src.ui.compliance_dialogs import get_local_app_data_dir, resolve_bundled_doc
from src.ui.i18n import tr
from src.ui.main_window import MainWindow


def _set_windows_app_user_model_id() -> None:
    """Register explicit Windows AppUserModelID for proper taskbar grouping, icon, and Store identity."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ViPDF.Desktop.App.2")
    except Exception:
        pass


def _install_crash_handler() -> None:
    """Log unhandled exceptions safely inside %LOCALAPPDATA%\\PDFStudio\\logs\\crash.log with secret redaction."""
    max_log_bytes = 512 * 1024

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        log_dir = get_local_app_data_dir() / "logs"
        log_file = log_dir / "crash.log"
        raw_tb = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        safe_tb = _sanitize_error_text(raw_tb)
        safe_err = _sanitize_error_text(f"{exc_type.__name__}: {exc_value}")
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            if log_file.is_file() and log_file.stat().st_size > max_log_bytes:
                log_file.write_text("", encoding="utf-8")
            ts = datetime.datetime.now().isoformat(timespec="seconds")
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"\n=== [{ts}] {__app_name__} v{__version__} ===\n{safe_tb}\n")
        except OSError:
            pass
        try:
            app = QApplication.instance()
            if app is not None and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                QMessageBox.critical(
                    None,
                    tr("err_unexpected_title"),
                    tr("err_unexpected_body", log=str(log_file), err=safe_err[:320]),
                )
        except Exception:
            pass

    sys.excepthook = _excepthook


def _run_self_test(report_path: str) -> int:
    """Headless end-to-end verification inside the frozen .exe (writes JSON report)."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    result = {
        "ok": False,
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "checks": {},
    }
    try:
        app = QApplication([])
        win = MainWindow()
        win.open_sample_demo()
        app.processEvents()

        result["checks"]["font_count"] = len(win.font_manager.entries)
        result["checks"]["page_count"] = win.model.page_count
        runs = win.model.get_text_runs(0)
        target = next(r for r in runs if "Độc lập" in r.text)
        edit_res = win.model.edit_text_run(0, target, "Độc lập - Tự do - Hạnh phúc (EXE OK)", all_runs=runs)
        result["checks"]["edit_success"] = edit_res.success
        result["checks"]["font_tier"] = edit_res.resolved_font.tier if edit_res.resolved_font else -1
        result["checks"]["font_label"] = edit_res.message

        after_texts = [r.text for r in win.model.get_text_runs(0)]
        result["checks"]["persisted_in_memory"] = any("EXE OK" in t for t in after_texts)

        ico = resource_path("assets/vi_pdf.ico")
        result["checks"]["icon_bundled"] = ico.is_file()
        result["checks"]["privacy_policy_bundled"] = resolve_bundled_doc("PRIVACY_POLICY.md") is not None
        result["checks"]["third_party_notices_bundled"] = resolve_bundled_doc("THIRD_PARTY_NOTICES.txt") is not None

        # v2.1 checks: OCR engine, AI SDK, Excel & Word exporters inside frozen EXE!
        import tempfile
        import google.genai
        import onnxruntime
        import rapidocr
        from src.core.exporters import export_pdf_to_word, export_tables_to_xlsx, extract_tables_from_pages

        result["checks"]["v2_imports_ok"] = True
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            tables = extract_tables_from_pages(win.model, [0])
            ok_x, _ = export_tables_to_xlsx(tables, td_path / "out.xlsx")
            ok_w, _ = export_pdf_to_word(win.model, [0], td_path / "out.docx")
            result["checks"]["excel_export_ok"] = ok_x and (td_path / "out.xlsx").is_file()
            result["checks"]["word_export_ok"] = ok_w and (td_path / "out.docx").is_file()

        win.model._modified = False
        win.close()
        app.processEvents()
        result["ok"] = all(
            [
                result["checks"]["font_count"] > 10,
                result["checks"]["page_count"] == 2,
                result["checks"]["edit_success"],
                result["checks"]["persisted_in_memory"],
                result["checks"]["icon_bundled"],
                result["checks"]["privacy_policy_bundled"],
                result["checks"]["third_party_notices_bundled"],
                result["checks"]["v2_imports_ok"],
                result["checks"]["excel_export_ok"],
                result["checks"]["word_export_ok"],
            ]
        )
    except Exception as exc:
        result["error"] = repr(exc)

    Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--version":
        print(f"{__app_name__} {__version__}")
        return 0
    if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
        return _run_self_test(sys.argv[2])

    _set_windows_app_user_model_id()
    _install_crash_handler()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("ViPDF")
    app.setFont(QFont("Segoe UI", 10))

    ico = resource_path("assets/vi_pdf.ico")
    if not ico.is_file():
        ico = resource_path("assets/pdf_studio.ico")
    if ico.is_file():
        app.setWindowIcon(QIcon(str(ico)))

    initial_file = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None
    win = MainWindow(initial_file=initial_file)
    if ico.is_file():
        win.setWindowIcon(QIcon(str(ico)))
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
