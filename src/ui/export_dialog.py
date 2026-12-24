"""Modal Export Dialog: PDF (Digital or Scanned) -> Word (.docx / .doc) & Excel (.xlsx / .csv)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from src.core.ai_engine import AIEngine
from src.core.exporters import (
    export_pdf_to_word,
    export_tables_to_csv,
    export_tables_to_xlsx,
    extract_tables_from_pages,
)
from src.core.pdf_document import PDFDocumentModel
from src.core.viet_ocr import VietOCREngine
from src.ui.i18n import tr
from src.ui.ocr_dialog import parse_page_range


class _ExportWorker(QThread):
    progress = Signal(str, int)
    done = Signal(bool, str, str)  # ok, msg, out_path

    def __init__(
        self,
        pdf_bytes: bytes,
        file_path: Optional[Path],
        font_manager,
        page_indices: List[int],
        fmt: str,
        out_path: str,
        use_vision_ai: bool,
        ai_engine: AIEngine,
        ocr_engine: VietOCREngine,
        dpi: int,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pdf_bytes = pdf_bytes
        self._file_path = file_path
        self._fm = font_manager
        self._pages = page_indices
        self._fmt = fmt
        self._out_path = out_path
        self._use_ai = use_vision_ai
        self._ai = ai_engine
        self._ocr = ocr_engine
        self._dpi = dpi

    def run(self) -> None:
        temp_model = PDFDocumentModel(self._fm)
        try:
            temp_model.open_bytes(self._pdf_bytes, virtual_name=self._file_path)

            def _cb(msg: str, cur: int, tot: int) -> None:
                pct = min(98, int(cur * 100 / max(1, tot)))
                self.progress.emit(msg, pct)

            if self._fmt in ("docx", "doc"):
                ok, msg = export_pdf_to_word(
                    temp_model,
                    self._pages,
                    self._out_path,
                    use_vision_ai=self._use_ai,
                    ai_engine=self._ai,
                    ocr_engine=self._ocr,
                    ocr_dpi=self._dpi,
                    progress_cb=_cb,
                )
            else:
                tables = extract_tables_from_pages(
                    temp_model,
                    self._pages,
                    use_vision_ai=self._use_ai,
                    ai_engine=self._ai,
                    ocr_engine=self._ocr,
                    ocr_dpi=self._dpi,
                    progress_cb=_cb,
                )
                if self._fmt == "xlsx":
                    ok, msg = export_tables_to_xlsx(tables, self._out_path)
                else:
                    ok, msg = export_tables_to_csv(tables, self._out_path)

            self.progress.emit("Hoàn tất!", 100)
            self.done.emit(ok, msg, self._out_path)
        except Exception as exc:
            self.done.emit(False, f"Lỗi khi xuất tệp: {exc}", self._out_path)
        finally:
            temp_model.close()


class ExportDialog(QDialog):
    """Unified Export Dialog for Word (.docx/.doc) and Excel/CSV Table Extraction."""

    def __init__(
        self,
        model: PDFDocumentModel,
        current_page: int,
        ocr_engine: VietOCREngine,
        ai_engine: AIEngine,
        default_format: str = "docx",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("exp_title"))
        self.setMinimumWidth(540)
        self.model = model
        self.current_page = current_page
        self.ocr_engine = ocr_engine
        self.ai_engine = ai_engine
        self._worker: Optional[_ExportWorker] = None

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Format Selection
        grp_fmt = QGroupBox(tr("exp_fmt_grp"))
        fl = QVBoxLayout(grp_fmt)
        self.cmb_format = QComboBox()
        self.cmb_format.addItem("Word (.docx) — Preserve fonts, colors, tables & images", "docx")
        self.cmb_format.addItem("Word 97-2003 (.doc) — Legacy Word / WPS / LibreOffice", "doc")
        self.cmb_format.addItem("Excel (.xlsx) — Styled table extraction", "xlsx")
        self.cmb_format.addItem("CSV (.csv) — UTF-8 BOM Excel-ready tables", "csv")
        idx_f = self.cmb_format.findData(default_format)
        if idx_f >= 0:
            self.cmb_format.setCurrentIndex(idx_f)
        fl.addWidget(self.cmb_format)
        layout.addWidget(grp_fmt)

        # Scope Selection
        grp_scope = QGroupBox(tr("exp_scope_grp"))
        sc = QVBoxLayout(grp_scope)
        self.rad_all = QRadioButton(tr("ocr_all", n=model.page_count))
        self.rad_curr = QRadioButton(tr("ocr_curr", n=current_page + 1))
        self.rad_custom = QRadioButton(tr("ocr_custom"))
        self.rad_all.setChecked(True)
        self.scope_grp = QButtonGroup(self)
        for rb in (self.rad_all, self.rad_curr, self.rad_custom):
            self.scope_grp.addButton(rb)
        sc.addWidget(self.rad_all)
        sc.addWidget(self.rad_curr)
        row_r = QHBoxLayout()
        row_r.addWidget(self.rad_custom)
        self.txt_range = QLineEdit(f"1-{min(5, model.page_count)}")
        self.txt_range.setEnabled(False)
        self.rad_custom.toggled.connect(self.txt_range.setEnabled)
        row_r.addWidget(self.txt_range, 1)
        sc.addLayout(row_r)
        layout.addWidget(grp_scope)

        # Engine Option
        grp_opt = QGroupBox(tr("exp_opt_grp"))
        of = QFormLayout(grp_opt)
        self.cmb_method = QComboBox()
        self.cmb_method.addItem("Auto Offline (Native layout + VietOCR for scans)", "auto")
        self.cmb_method.addItem("Vision AI (Best for complex merged tables / noisy scans)", "vision_ai")
        of.addRow(tr("exp_method_lbl"), self.cmb_method)

        self.chk_open_after = QCheckBox(tr("exp_open_after"))
        self.chk_open_after.setChecked(True)
        of.addRow("", self.chk_open_after)
        layout.addWidget(grp_opt)

        # Progress
        self.lbl_status = QLabel(tr("ready_status"))
        layout.addWidget(self.lbl_status)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_export = QPushButton(tr("exp_btn"))
        self.btn_export.setObjectName("PrimaryBtn")
        self.btn_export.clicked.connect(self._start_export)
        btn_row.addWidget(self.btn_export)

        self.btn_close = QPushButton(tr("exp_close"))
        self.btn_close.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)

    def _selected_pages(self) -> List[int]:
        if self.rad_all.isChecked():
            return list(range(self.model.page_count))
        if self.rad_curr.isChecked():
            return [self.current_page]
        return parse_page_range(self.txt_range.text(), self.model.page_count)

    def _start_export(self) -> None:
        pages = self._selected_pages()
        if not pages:
            QMessageBox.warning(self, "Khoảng trang không hợp lệ", "Vui lòng nhập khoảng trang hợp lệ.")
            return

        use_ai = self.cmb_method.currentData() == "vision_ai"
        if use_ai and not self.ai_engine.is_configured():
            QMessageBox.warning(
                self,
                "Chưa cấu hình AI",
                "Chế độ Vision AI cần cấu hình Gemini API Key, OpenAI hoặc Ollama trước.\n"
                "Hãy vào 'Cài đặt AI & OCR' hoặc chọn chế độ 'Tự động Offline'.",
            )
            return

        fmt = str(self.cmb_format.currentData() or "docx")
        filters = {
            "docx": "Tài liệu Word (*.docx)",
            "doc": "Tài liệu Word cũ (*.doc)",
            "xlsx": "Bảng tính Excel (*.xlsx)",
            "csv": "Bảng dữ liệu CSV (*.csv)",
        }
        stem = self.model.file_path.stem if self.model.file_path else "Tai_lieu_PDF"
        default_dir = str(self.model.file_path.parent) if self.model.file_path else str(Path.home())
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu tệp xuất ra",
            str(Path(default_dir) / f"{stem}.{fmt}"),
            filters[fmt],
        )
        if not out_path:
            return
        if not out_path.lower().endswith(f".{fmt}"):
            out_path += f".{fmt}"

        self.btn_export.setEnabled(False)
        self.progress_bar.setValue(5)
        self.lbl_status.setText("Đang trích xuất dữ liệu...")

        assert self.model.doc is not None
        import pymupdf

        # Extract ONLY selected pages into a lightweight sub-PDF (prevents duplicating 150MB books!)
        sub_doc = pymupdf.open()
        try:
            for pno in pages:
                sub_doc.insert_pdf(self.model.doc, from_page=pno, to_page=pno)
            sub_bytes = sub_doc.tobytes()
        finally:
            sub_doc.close()

        self._worker = _ExportWorker(
            pdf_bytes=sub_bytes,
            file_path=self.model.file_path,
            font_manager=self.model.font_manager,
            page_indices=list(range(len(pages))),
            fmt=fmt,
            out_path=out_path,
            use_vision_ai=use_ai,
            ai_engine=self.ai_engine,
            ocr_engine=self.ocr_engine,
            dpi=int(self.ai_engine.settings.ocr_dpi),
            parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_progress(self, msg: str, pct: int) -> None:
        self.lbl_status.setText(msg)
        self.progress_bar.setValue(pct)

    def _on_done(self, ok: bool, msg: str, out_path: str) -> None:
        self.btn_export.setEnabled(True)
        self.lbl_status.setText(msg)
        if not ok:
            QMessageBox.warning(self, "Xuất tệp không thành công", msg)
            return
        QMessageBox.information(self, "Xuất tệp thành công", msg)
        if self.chk_open_after.isChecked() and Path(out_path).is_file():
            try:
                os.startfile(out_path)  # type: ignore[attr-defined]
            except Exception:
                pass
        self.accept()
