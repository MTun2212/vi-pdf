"""Modal Vietnamese OCR Dialog with background worker thread, model download progress,
Hybrid AI diacritic refinement, and Searchable/Editable PDF injection."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

import pymupdf
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from src.core.ai_engine import AIEngine
from src.core.pdf_document import PDFDocumentModel
from src.core.viet_ocr import OCRLine, VietOCREngine
from src.ui.i18n import tr


def parse_page_range(expr: str, total_pages: int) -> List[int]:
    """Parse '1-3, 5, 7-8' (1-based) into sorted unique 0-based page indices."""
    pages = set()
    for part in re.split(r"[,;]+", expr or ""):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a_s, b_s = part.split("-", 1)
            if a_s.strip().isdigit() and b_s.strip().isdigit():
                a, b = int(a_s.strip()), int(b_s.strip())
                lo, hi = min(a, b), max(a, b)
                for p in range(max(1, lo), min(total_pages, hi) + 1):
                    pages.add(p - 1)
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= total_pages:
                pages.add(p - 1)
    return sorted(pages)


class _OCRWorker(QThread):
    progress = Signal(str, int)
    page_done = Signal(int, object, str, int)  # page_idx, List[OCRLine], preview_text, rot_delta_deg
    finished_all = Signal(bool, str)

    def __init__(
        self,
        sub_pdf_bytes: bytes,
        page_indices: List[int],
        mode: str,
        dpi: int,
        remove_red_stamps: bool,
        enhance_scan: bool,
        auto_orient: bool,
        ocr_engine: VietOCREngine,
        ai_engine: AIEngine,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pdf_bytes = sub_pdf_bytes
        self._pages = page_indices
        self._mode = mode
        self._dpi = dpi
        self._remove_red = remove_red_stamps
        self._enhance_scan = enhance_scan
        self._auto_orient = auto_orient
        self._ocr = ocr_engine
        self._ai = ai_engine
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        doc = None
        try:
            doc = pymupdf.open(stream=self._pdf_bytes, filetype="pdf")
            total = max(1, len(self._pages))
            for idx, pno in enumerate(self._pages):
                if self._cancelled:
                    self.finished_all.emit(False, "Đã hủy quá trình OCR.")
                    return
                page = doc[idx]
                base_pct = int(idx * 100 / total)

                def _cb(msg: str, cur: int, mx: int) -> None:
                    sub = int((cur / max(1, mx)) * (100 / total))
                    self.progress.emit(f"[Trang {pno + 1}] {msg}", min(99, base_pct + sub))

                rot_delta = 0
                if self._auto_orient:
                    _cb("Đang kiểm tra hướng trang...", 0, 20)
                    rot_delta = self._ocr.detect_page_orientation(page, progress_cb=_cb)
                    if rot_delta != 0:
                        page.set_rotation((page.rotation + rot_delta) % 360)
                        _cb(f"Đã tự xoay thẳng +{rot_delta}°...", 1, 20)

                if self._mode == "vision_ai":
                    md, lines = self._ocr.ocr_pdf_page_vision_ai(page, self._ai, dpi=self._dpi, progress_cb=_cb)
                    self.page_done.emit(pno, lines, md, rot_delta)
                elif self._mode == "hybrid":
                    lines = self._ocr.ocr_pdf_page_hybrid(
                        page,
                        self._ai,
                        dpi=self._dpi,
                        remove_red_stamps=self._remove_red,
                        enhance_scan=self._enhance_scan,
                        progress_cb=_cb,
                        cancel_check=lambda: self._cancelled,
                    )
                    preview = "\n".join(ln.text for ln in lines)
                    self.page_done.emit(pno, lines, preview, rot_delta)
                else:
                    lines = self._ocr.ocr_pdf_page_offline(
                        page,
                        dpi=self._dpi,
                        remove_red_stamps=self._remove_red,
                        enhance_scan=self._enhance_scan,
                        progress_cb=_cb,
                        cancel_check=lambda: self._cancelled,
                    )
                    preview = "\n".join(ln.text for ln in lines)
                    self.page_done.emit(pno, lines, preview, rot_delta)

            self.progress.emit("Hoàn tất nhận diện OCR Tiếng Việt!", 100)
            self.finished_all.emit(True, f"Đã OCR xong {len(self._pages)} trang.")
        except Exception as exc:
            self.finished_all.emit(False, f"Lỗi OCR: {exc}")
        finally:
            if doc is not None:
                doc.close()


class OCRDialog(QDialog):
    """Dialog to run Hybrid Specialized Vietnamese OCR and inject Searchable/Editable layers."""

    def __init__(
        self,
        model: PDFDocumentModel,
        current_page: int,
        ocr_engine: VietOCREngine,
        ai_engine: AIEngine,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("ocr_title"))
        self.setMinimumWidth(560)
        self.model = model
        self.current_page = current_page
        self.ocr_engine = ocr_engine
        self.ai_engine = ai_engine
        self._worker: Optional[_OCRWorker] = None
        self.ocr_results: List[Tuple[int, List[OCRLine], int]] = []
        self.applied_pages: int = 0

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Scope Group
        grp_scope = QGroupBox(tr("ocr_scope"))
        sc_lay = QVBoxLayout(grp_scope)
        self.rad_curr = QRadioButton(tr("ocr_curr", n=current_page + 1))
        self.rad_all = QRadioButton(tr("ocr_all", n=model.page_count))
        self.rad_custom = QRadioButton(tr("ocr_custom"))
        self.rad_curr.setChecked(True)
        self.scope_grp = QButtonGroup(self)
        for rb in (self.rad_curr, self.rad_all, self.rad_custom):
            self.scope_grp.addButton(rb)
        sc_lay.addWidget(self.rad_curr)
        sc_lay.addWidget(self.rad_all)
        row_c = QHBoxLayout()
        row_c.addWidget(self.rad_custom)
        self.txt_range = QLineEdit(f"1-{min(5, model.page_count)}")
        self.txt_range.setEnabled(False)
        self.rad_custom.toggled.connect(self.txt_range.setEnabled)
        row_c.addWidget(self.txt_range, 1)
        sc_lay.addLayout(row_c)
        layout.addWidget(grp_scope)

        # Engine Options Group
        grp_eng = QGroupBox(tr("ocr_engine_grp"))
        ef = QFormLayout(grp_eng)

        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Offline VietOCR ONNX (Tiếng Việt — 100% Offline)", "offline")
        self.cmb_mode.addItem("Hybrid: VietOCR + AI diacritic polish", "hybrid")
        self.cmb_mode.addItem("Vision AI OCR (Blurry / Handwritten / Complex)", "vision_ai")
        idx_m = self.cmb_mode.findData(ai_engine.settings.ocr_default_mode)
        if idx_m >= 0:
            self.cmb_mode.setCurrentIndex(idx_m)
        ef.addRow(tr("ocr_mode_lbl"), self.cmb_mode)

        self.cmb_dpi = QComboBox()
        for dpi in (150, 200, 250, 300):
            self.cmb_dpi.addItem(f"{dpi} DPI (Auto-adaptive)", dpi)
        idx_d = self.cmb_dpi.findData(int(ai_engine.settings.ocr_dpi))
        if idx_d >= 0:
            self.cmb_dpi.setCurrentIndex(idx_d)
        ef.addRow(tr("ocr_dpi_lbl"), self.cmb_dpi)

        self.chk_embed = QCheckBox(tr("ocr_embed"))
        self.chk_embed.setChecked(True)
        ef.addRow("", self.chk_embed)

        self.chk_enhance = QCheckBox(tr("ocr_enhance_scan"))
        self.chk_enhance.setChecked(True)
        ef.addRow("", self.chk_enhance)

        self.chk_auto_orient = QCheckBox(tr("ocr_auto_orient"))
        self.chk_auto_orient.setChecked(True)
        ef.addRow("", self.chk_auto_orient)

        self.chk_red_stamp = QCheckBox(tr("ocr_red_stamp"))
        self.chk_red_stamp.setChecked(False)
        ef.addRow("", self.chk_red_stamp)

        model_note = tr("ocr_ready_models") if ocr_engine.models_ready() else tr("ocr_need_models")
        lbl_mn = QLabel(model_note)
        lbl_mn.setStyleSheet("font-size: 11.5px; color: #059669;" if ocr_engine.models_ready() else "font-size: 11.5px; color: #D97706;")
        ef.addRow("", lbl_mn)
        layout.addWidget(grp_eng)

        # Progress & Preview
        self.lbl_status = QLabel(tr("ready_status"))
        layout.addWidget(self.lbl_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.txt_preview = QPlainTextEdit()
        self.txt_preview.setReadOnly(True)
        self.txt_preview.setMaximumHeight(170)
        layout.addWidget(self.txt_preview)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_start = QPushButton(tr("ocr_start"))
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.clicked.connect(self._start_ocr)
        btn_row.addWidget(self.btn_start)

        self.btn_cancel = QPushButton(tr("ocr_close"))
        self.btn_cancel.clicked.connect(self._on_cancel_close)
        btn_row.addWidget(self.btn_cancel)
        layout.addLayout(btn_row)

    def _selected_pages(self) -> List[int]:
        if self.rad_curr.isChecked():
            return [self.current_page]
        if self.rad_all.isChecked():
            return list(range(self.model.page_count))
        return parse_page_range(self.txt_range.text(), self.model.page_count)

    def _start_ocr(self) -> None:
        pages = self._selected_pages()
        if not pages:
            QMessageBox.warning(self, "Khoảng trang không hợp lệ", "Vui lòng nhập khoảng trang hợp lệ (ví dụ: 1-3, 5).")
            return

        mode = str(self.cmb_mode.currentData() or "offline")
        if mode in ("hybrid", "vision_ai") and not self.ai_engine.is_configured():
            QMessageBox.warning(
                self,
                "Chưa cấu hình AI",
                "Chế độ Hybrid / Vision AI cần cấu hình Gemini API Key, OpenAI hoặc Ollama trước.\n"
                "Hãy vào menu 'AI & OCR -> Cài đặt AI & OCR' hoặc chọn chế độ 'Offline VietOCR ONNX'.",
            )
            return

        self.ocr_results.clear()
        self.txt_preview.clear()
        self.progress_bar.setValue(2)
        self.btn_start.setEnabled(False)
        self.lbl_status.setText("Đang khởi chạy OCR Tiếng Việt...")

        assert self.model.doc is not None
        # Extract ONLY selected pages into a lightweight sub-PDF so OCR on 1 page of an 80MB/630p book starts in <10ms!
        sub_doc = pymupdf.open()
        try:
            for pno in pages:
                sub_doc.insert_pdf(self.model.doc, from_page=pno, to_page=pno)
            pdf_bytes = sub_doc.tobytes()
        finally:
            sub_doc.close()
        dpi = int(self.cmb_dpi.currentData() or 200)

        self._worker = _OCRWorker(
            pdf_bytes,
            pages,
            mode,
            dpi,
            self.chk_red_stamp.isChecked(),
            self.chk_enhance.isChecked(),
            self.chk_auto_orient.isChecked(),
            self.ocr_engine,
            self.ai_engine,
            self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.page_done.connect(self._on_page_done)
        self._worker.finished_all.connect(self._on_finished)
        self._worker.start()

    def _on_progress(self, msg: str, pct: int) -> None:
        self.lbl_status.setText(msg)
        self.progress_bar.setValue(pct)

    def _on_page_done(self, pno: int, lines: list, preview: str, rot_delta: int = 0) -> None:
        self.ocr_results.append((pno, lines, rot_delta))
        rot_note = f" — tự xoay +{rot_delta}°" if rot_delta else ""
        self.txt_preview.appendPlainText(f"=== Trang {pno + 1} ({len(lines)} dòng{rot_note}) ===\n{preview}\n")

    def _on_finished(self, ok: bool, msg: str) -> None:
        self.btn_start.setEnabled(True)
        self.lbl_status.setText(msg)
        if not ok:
            if "hủy" not in msg.lower():
                QMessageBox.critical(self, "Lỗi OCR", msg)
            return

        if self.chk_embed.isChecked() and self.ocr_results:
            # Record one unified fast Page-Level Delta Undo snapshot for multi-page auto-orient + OCR injection
            self.model._push_undo_snapshot(page_indices=[pno for pno, _, _ in self.ocr_results])
            total_lines = 0
            rotated_cnt = 0
            for pno, lines, rot_delta in self.ocr_results:
                if rot_delta != 0:
                    self.model.rotate_page(pno, rot_delta, record_undo=False)
                    rotated_cnt += 1
                total_lines += self.model.apply_ocr_lines_to_page(pno, lines, record_undo=False)
            self.applied_pages = len(self.ocr_results)
            rot_extra = f"\n• Đã tự động xoay thẳng {rotated_cnt} trang bị xoay ngang/ngược." if rotated_cnt else ""
            QMessageBox.information(
                self,
                "OCR Tiếng Việt hoàn tất",
                f"Đã nhận diện và nhúng thành công {total_lines} dòng chữ tiếng Việt lên {self.applied_pages} trang!{rot_extra}\n\n"
                "Bây giờ bạn có thể:\n"
                "• Tìm kiếm (Ctrl+F) và bôi đen copy chữ trên file scan.\n"
                "• Chọn công cụ 'Sửa chữ' hoặc 'Xóa chữ' rồi nhấp thẳng vào chữ trên ảnh scan để sửa trực tiếp!",
            )
            self.accept()
        else:
            QMessageBox.information(self, "OCR hoàn tất", f"{msg}\nBạn có thể copy văn bản từ khung xem trước.")

    def _on_cancel_close(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
        self.reject()
