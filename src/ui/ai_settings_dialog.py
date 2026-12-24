"""Modal Settings Dialog for Multi-Provider AI (Gemini / OpenAI / Ollama) & Vietnamese OCR."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.ai_engine import (
    AIEngine,
    AISettings,
    DEFAULT_GEMINI_MODEL,
    GEMINI_MODELS,
    OLLAMA_DEFAULT_MODELS,
    OPENAI_MODELS,
)
from src.ui.i18n import tr


class _TestConnThread(QThread):
    finished_result = Signal(bool, str)

    def __init__(self, settings: AISettings, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings

    def run(self) -> None:
        eng = AIEngine(self._settings)
        ok, msg = eng.test_connection()
        self.finished_result.emit(ok, msg)


class AISettingsDialog(QDialog):
    """Configure Google Gemini, OpenAI-Compatible API, Ollama Offline AI, and OCR defaults."""

    def __init__(self, settings: AISettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("set_title"))
        self.setMinimumWidth(520)
        self._settings = settings
        self._test_thread: Optional[_TestConnThread] = None

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # ---- AI Provider Selection ----
        grp_ai = QGroupBox(tr("set_ai_grp"))
        ai_lay = QVBoxLayout(grp_ai)

        row_prov = QHBoxLayout()
        row_prov.addWidget(QLabel(tr("set_prov")))
        self.cmb_provider = QComboBox()
        self.cmb_provider.addItem("Google Gemini API (Khuyên dùng — Tiếng Việt & Đọc ảnh rất mạnh)", "gemini")
        self.cmb_provider.addItem("OpenAI / API Tương thích (GPT, DeepSeek, Groq, OpenRouter...)", "openai")
        self.cmb_provider.addItem("Ollama (Chạy AI Offline 100% trên máy tính — Bảo mật tuyệt đối)", "ollama")
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)
        row_prov.addWidget(self.cmb_provider, 1)
        ai_lay.addLayout(row_prov)

        self.stack = QStackedWidget()
        ai_lay.addWidget(self.stack)

        # Page 0: Gemini
        p_gem = QWidget()
        fg = QFormLayout(p_gem)
        self.txt_gem_key = QLineEdit(settings.gemini_api_key)
        self.txt_gem_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_gem_key.setPlaceholderText("Dán Gemini API Key (lấy miễn phí tại aistudio.google.com)...")
        fg.addRow("Gemini API Key:", self._wrap_secret(self.txt_gem_key))

        self.cmb_gem_model = QComboBox()
        self.cmb_gem_model.setEditable(True)
        self.cmb_gem_model.addItems(GEMINI_MODELS)
        self.cmb_gem_model.setCurrentText(settings.gemini_model)
        fg.addRow("Model Gemini:", self.cmb_gem_model)

        lbl_g_note = QLabel("API Key được mã hóa bằng Windows DPAPI và chỉ lưu cục bộ trên máy của bạn.")
        lbl_g_note.setStyleSheet("font-size: 11px; color: #64748B;")
        fg.addRow("", lbl_g_note)
        self.stack.addWidget(p_gem)

        # Page 1: OpenAI-Compatible
        p_oai = QWidget()
        fo = QFormLayout(p_oai)
        self.txt_oai_url = QLineEdit(settings.openai_base_url)
        self.txt_oai_url.setPlaceholderText("https://api.openai.com/v1")
        fo.addRow("Base URL:", self.txt_oai_url)

        self.txt_oai_key = QLineEdit(settings.openai_api_key)
        self.txt_oai_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_oai_key.setPlaceholderText("sk-...")
        fo.addRow("API Key:", self._wrap_secret(self.txt_oai_key))

        self.cmb_oai_model = QComboBox()
        self.cmb_oai_model.setEditable(True)
        self.cmb_oai_model.addItems(OPENAI_MODELS)
        self.cmb_oai_model.setCurrentText(settings.openai_model)
        fo.addRow("Tên Model:", self.cmb_oai_model)
        self.stack.addWidget(p_oai)

        # Page 2: Ollama Offline
        p_oll = QWidget()
        fl = QFormLayout(p_oll)
        self.txt_oll_url = QLineEdit(settings.ollama_base_url)
        self.txt_oll_url.setPlaceholderText("http://localhost:11434")
        fl.addRow("Địa chỉ Ollama:", self.txt_oll_url)

        row_om = QHBoxLayout()
        self.cmb_oll_model = QComboBox()
        self.cmb_oll_model.setEditable(True)
        self.cmb_oll_model.addItems(OLLAMA_DEFAULT_MODELS)
        self.cmb_oll_model.setCurrentText(settings.ollama_model)
        row_om.addWidget(self.cmb_oll_model, 1)
        self.btn_scan_ollama = QPushButton("Quét model đang cài")
        self.btn_scan_ollama.clicked.connect(self._scan_ollama_models)
        row_om.addWidget(self.btn_scan_ollama)
        fl.addRow("Model Ollama:", row_om)

        lbl_o_note = QLabel("Gợi ý: dùng qwen2.5vl / gemma3 / llama3.2-vision nếu muốn Ollama đọc ảnh scan.")
        lbl_o_note.setStyleSheet("font-size: 11px; color: #64748B;")
        fl.addRow("", lbl_o_note)
        self.stack.addWidget(p_oll)

        # Test connection button + status
        row_test = QHBoxLayout()
        self.btn_test = QPushButton(tr("set_test"))
        self.btn_test.clicked.connect(self._test_connection)
        row_test.addWidget(self.btn_test)
        self.lbl_test_status = QLabel("")
        self.lbl_test_status.setWordWrap(True)
        row_test.addWidget(self.lbl_test_status, 1)
        ai_lay.addLayout(row_test)

        layout.addWidget(grp_ai)

        # ---- OCR Defaults ----
        grp_ocr = QGroupBox(tr("set_ocr_grp"))
        ocr_form = QFormLayout(grp_ocr)

        self.cmb_ocr_mode = QComboBox()
        self.cmb_ocr_mode.addItem("Offline VietOCR ONNX (Tiếng Việt — 100% Offline)", "offline")
        self.cmb_ocr_mode.addItem("Hybrid: VietOCR Offline + AI diacritic polish", "hybrid")
        self.cmb_ocr_mode.addItem("Vision AI OCR (Blurry / Handwritten / Stamps)", "vision_ai")
        idx_m = self.cmb_ocr_mode.findData(settings.ocr_default_mode)
        if idx_m >= 0:
            self.cmb_ocr_mode.setCurrentIndex(idx_m)
        ocr_form.addRow(tr("ocr_mode_lbl"), self.cmb_ocr_mode)

        self.cmb_dpi = QComboBox()
        for dpi in (150, 200, 250, 300):
            self.cmb_dpi.addItem(f"{dpi} DPI", dpi)
        idx_d = self.cmb_dpi.findData(int(settings.ocr_dpi))
        if idx_d >= 0:
            self.cmb_dpi.setCurrentIndex(idx_d)
        ocr_form.addRow(tr("ocr_dpi_lbl"), self.cmb_dpi)

        layout.addWidget(grp_ocr)

        # Dialog Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton(tr("set_cancel"))
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton(tr("set_save"))
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_and_accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)

        # Select initial provider tab
        p_idx = self.cmb_provider.findData(settings.provider)
        self.cmb_provider.setCurrentIndex(max(0, p_idx))
        self._on_provider_changed(self.cmb_provider.currentIndex())

    @staticmethod
    def _wrap_secret(line_edit: QLineEdit) -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(line_edit, 1)
        btn = QPushButton("Hiện")
        btn.setCheckable(True)
        btn.setFixedWidth(52)

        def _toggle(checked: bool) -> None:
            line_edit.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
            btn.setText("Ẩn" if checked else "Hiện")

        btn.toggled.connect(_toggle)
        lay.addWidget(btn)
        return box

    def _on_provider_changed(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.lbl_test_status.setText("")

    def _scan_ollama_models(self) -> None:
        eng = AIEngine(self.build_settings())
        models = eng.list_ollama_models(self.txt_oll_url.text().strip())
        if not models:
            QMessageBox.warning(
                self,
                "Ollama",
                f"Không tìm thấy model nào tại {self.txt_oll_url.text().strip()}.\n"
                "Hãy đảm bảo Ollama đang chạy trên máy tính.",
            )
            return
        cur = self.cmb_oll_model.currentText()
        self.cmb_oll_model.clear()
        self.cmb_oll_model.addItems(models)
        if cur in models:
            self.cmb_oll_model.setCurrentText(cur)
        self.lbl_test_status.setText(f"Tìm thấy {len(models)} model Ollama trên máy.")

    def build_settings(self) -> AISettings:
        return AISettings(
            provider=str(self.cmb_provider.currentData() or "gemini"),
            gemini_api_key=self.txt_gem_key.text().strip(),
            gemini_model=self.cmb_gem_model.currentText().strip() or DEFAULT_GEMINI_MODEL,
            openai_api_key=self.txt_oai_key.text().strip(),
            openai_base_url=self.txt_oai_url.text().strip() or "https://api.openai.com/v1",
            openai_model=self.cmb_oai_model.currentText().strip() or "gpt-4o-mini",
            ollama_base_url=self.txt_oll_url.text().strip() or "http://localhost:11434",
            ollama_model=self.cmb_oll_model.currentText().strip() or "qwen2.5:7b",
            ocr_default_mode=str(self.cmb_ocr_mode.currentData() or "offline"),
            ocr_dpi=int(self.cmb_dpi.currentData() or 200),
            timeout_s=self._settings.timeout_s,
        )

    def _test_connection(self) -> None:
        self.btn_test.setEnabled(False)
        self.lbl_test_status.setText("Đang kiểm tra kết nối...")
        self.lbl_test_status.setStyleSheet("color: #2563EB;")
        self._test_thread = _TestConnThread(self.build_settings(), self)
        self._test_thread.finished_result.connect(self._on_test_done)
        self._test_thread.start()

    def _on_test_done(self, ok: bool, msg: str) -> None:
        self.btn_test.setEnabled(True)
        self.lbl_test_status.setText(msg)
        self.lbl_test_status.setStyleSheet("color: #059669; font-weight: 600;" if ok else "color: #DC2626;")

    def _save_and_accept(self) -> None:
        self.result_settings = self.build_settings()
        self.result_settings.save()
        self.accept()
