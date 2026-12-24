"""Minimalist Bilingual Right-Hand Properties & Font Preservation Inspector Panel."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.font_manager import ResolvedFont
from src.ui.i18n import tr


@dataclass
class ActiveTextStyle:
    """Style settings exchanged between the Inspector Panel and the PDF Canvas."""

    preserve_original_font: bool = True
    font_family: str = "Times New Roman"
    font_size: float = 12.0
    bold: bool = False
    italic: bool = False
    color_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    line_spacing_mult: float = 1.32
    align: str = "left"
    wrap_text: bool = False
    sampled_pdf_font: Optional[str] = None
    sampled_flags: int = 0
    erase_mode: str = "text_only"
    erase_fill_rgb: Tuple[float, float, float] = (1.0, 1.0, 1.0)


def _divider() -> QFrame:
    d = QFrame()
    d.setObjectName("SectionDivider")
    d.setFrameShape(QFrame.Shape.NoFrame)
    d.setFixedHeight(1)
    return d


class InspectorPanel(QFrame):
    """Minimalist flat right-hand inspector with HTML-safe labels & live VI/EN bilingual switching."""

    style_changed = Signal()
    apply_requested = Signal()
    delete_requested = Signal()
    cancel_requested = Signal()
    ai_rewrite_requested = Signal(str)

    def __init__(self, font_families: List[str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("PanelSurface")
        self._updating = False
        self._current_mode = "edit_line"
        self._color_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._erase_fill_rgb: Tuple[float, float, float] = (1.0, 1.0, 1.0)
        self._sampled_pdf_font: Optional[str] = None
        self._sampled_flags: int = 0
        self._font_families = font_families

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(scroll)

        body = QWidget()
        body.setObjectName("InspectorBody")
        body.setStyleSheet("QWidget#InspectorBody { background: transparent; }")
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 10, 12, 14)
        layout.setSpacing(10)

        # 1. Quiet Mode Hint
        self.lbl_hint = QLabel("")
        self.lbl_hint.setObjectName("HintCard")
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.lbl_hint)

        # 2. Original Font Section (flat minimalist)
        self.lbl_sec_font = QLabel("")
        self.lbl_sec_font.setObjectName("SectionTitle")
        layout.addWidget(self.lbl_sec_font)

        self.lbl_orig_font = QLabel("")
        self.lbl_orig_font.setWordWrap(True)
        self.lbl_orig_font.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_orig_font.setStyleSheet("font-size: 12px;")
        layout.addWidget(self.lbl_orig_font)

        self.lbl_match_badge = QLabel("")
        self.lbl_match_badge.setObjectName("BadgeInfo")
        self.lbl_match_badge.setWordWrap(True)
        self.lbl_match_badge.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.lbl_match_badge)

        self.chk_keep_font = QCheckBox("")
        self.chk_keep_font.setChecked(True)
        self.chk_keep_font.toggled.connect(self._on_keep_font_toggled)
        layout.addWidget(self.chk_keep_font)

        layout.addWidget(_divider())

        # 3. Typography Section
        self.lbl_sec_style = QLabel("")
        self.lbl_sec_style.setObjectName("SectionTitle")
        layout.addWidget(self.lbl_sec_style)

        self.cmb_font = QComboBox()
        self.cmb_font.setEditable(True)
        self.cmb_font.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.cmb_font.addItems(font_families)
        self.cmb_font.setEnabled(False)
        self.cmb_font.currentTextChanged.connect(self._emit_style_changed)
        layout.addWidget(self.cmb_font)

        row_sz = QHBoxLayout()
        row_sz.setSpacing(6)
        self.spn_size = QDoubleSpinBox()
        self.spn_size.setRange(4.0, 180.0)
        self.spn_size.setSingleStep(0.5)
        self.spn_size.setDecimals(1)
        self.spn_size.setSuffix(" pt")
        self.spn_size.setValue(12.0)
        self.spn_size.valueChanged.connect(self._emit_style_changed)
        row_sz.addWidget(self.spn_size, 2)

        self.btn_bold = QPushButton("B")
        self.btn_bold.setCheckable(True)
        self.btn_bold.setFixedWidth(34)
        self.btn_bold.setStyleSheet("font-weight: 800;")
        self.btn_bold.toggled.connect(self._emit_style_changed)
        row_sz.addWidget(self.btn_bold)

        self.btn_italic = QPushButton("I")
        self.btn_italic.setCheckable(True)
        self.btn_italic.setFixedWidth(34)
        self.btn_italic.setStyleSheet("font-style: italic; font-weight: 600;")
        self.btn_italic.toggled.connect(self._emit_style_changed)
        row_sz.addWidget(self.btn_italic)

        self.btn_color = QPushButton()
        self.btn_color.setFixedSize(34, 30)
        self.btn_color.clicked.connect(self._pick_text_color)
        row_sz.addWidget(self.btn_color)
        layout.addLayout(row_sz)

        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(6)
        self.lbl_swatches = QLabel("")
        self.lbl_swatches.setStyleSheet("font-size: 11px; color: #64748B;")
        swatch_row.addWidget(self.lbl_swatches)
        for hex_c, rgb in (
            ("#000000", (0.0, 0.0, 0.0)),
            ("#1E3A8A", (0.118, 0.227, 0.541)),
            ("#B91C1C", (0.725, 0.110, 0.110)),
            ("#047857", (0.016, 0.471, 0.341)),
            ("#475569", (0.278, 0.333, 0.412)),
        ):
            b = QPushButton()
            b.setFixedSize(18, 18)
            b.setStyleSheet(f"background-color: {hex_c}; border: 1px solid #94A3B8; border-radius: 9px; padding: 0;")
            b.clicked.connect(lambda _=False, c=rgb: self.set_color_rgb(c, emit=True))
            swatch_row.addWidget(b)
        swatch_row.addStretch()
        layout.addLayout(swatch_row)

        grid = QGridLayout()
        grid.setSpacing(6)
        self.lbl_spacing = QLabel("")
        grid.addWidget(self.lbl_spacing, 0, 0)
        self.spn_spacing = QDoubleSpinBox()
        self.spn_spacing.setRange(0.9, 3.0)
        self.spn_spacing.setSingleStep(0.05)
        self.spn_spacing.setDecimals(2)
        self.spn_spacing.setSuffix("x")
        self.spn_spacing.setValue(1.32)
        self.spn_spacing.valueChanged.connect(self._emit_style_changed)
        grid.addWidget(self.spn_spacing, 0, 1)

        self.lbl_align = QLabel("")
        grid.addWidget(self.lbl_align, 1, 0)
        self.cmb_align = QComboBox()
        self.cmb_align.addItem("Left", "left")
        self.cmb_align.addItem("Center", "center")
        self.cmb_align.addItem("Right", "right")
        self.cmb_align.currentIndexChanged.connect(self._emit_style_changed)
        grid.addWidget(self.cmb_align, 1, 1)
        layout.addLayout(grid)

        self.chk_wrap = QCheckBox("")
        self.chk_wrap.setChecked(False)
        self.chk_wrap.toggled.connect(self._emit_style_changed)
        layout.addWidget(self.chk_wrap)

        # 4. Active Edit Actions Section
        self.grp_actions = QWidget()
        act_lay = QVBoxLayout(self.grp_actions)
        act_lay.setContentsMargins(0, 4, 0, 0)
        act_lay.setSpacing(7)
        act_lay.addWidget(_divider())

        self.lbl_sec_actions = QLabel("")
        self.lbl_sec_actions.setObjectName("SectionTitle")
        act_lay.addWidget(self.lbl_sec_actions)

        self.btn_apply = QPushButton("")
        self.btn_apply.setObjectName("PrimaryBtn")
        self.btn_apply.clicked.connect(self.apply_requested.emit)
        act_lay.addWidget(self.btn_apply)

        row_act = QHBoxLayout()
        self.btn_delete = QPushButton("")
        self.btn_delete.setObjectName("DangerBtn")
        self.btn_delete.clicked.connect(self.delete_requested.emit)
        row_act.addWidget(self.btn_delete)

        self.btn_cancel = QPushButton("")
        self.btn_cancel.clicked.connect(self.cancel_requested.emit)
        row_act.addWidget(self.btn_cancel)
        act_lay.addLayout(row_act)

        self.lbl_ai_inline = QLabel("")
        self.lbl_ai_inline.setStyleSheet("font-size: 11.5px; font-weight: 600; margin-top: 4px;")
        act_lay.addWidget(self.lbl_ai_inline)

        self.cmb_ai_preset = QComboBox()
        self.cmb_ai_preset.currentIndexChanged.connect(self._on_ai_preset_changed)
        act_lay.addWidget(self.cmb_ai_preset)

        self.txt_ai_custom = QLineEdit()
        self.txt_ai_custom.setVisible(False)
        act_lay.addWidget(self.txt_ai_custom)

        self.btn_ai_rewrite = QPushButton("")
        self.btn_ai_rewrite.clicked.connect(self._emit_ai_rewrite)
        act_lay.addWidget(self.btn_ai_rewrite)

        self.grp_actions.setVisible(False)
        layout.addWidget(self.grp_actions)

        # 5. Erase Region Section
        self.grp_erase = QWidget()
        er_lay = QVBoxLayout(self.grp_erase)
        er_lay.setContentsMargins(0, 4, 0, 0)
        er_lay.setSpacing(6)
        er_lay.addWidget(_divider())

        self.lbl_sec_erase = QLabel("")
        self.lbl_sec_erase.setObjectName("SectionTitle")
        er_lay.addWidget(self.lbl_sec_erase)

        self.rad_erase_text = QRadioButton("")
        self.rad_erase_auto = QRadioButton("")
        self.rad_erase_color = QRadioButton("")
        self.rad_erase_text.setChecked(True)

        self.erase_group = QButtonGroup(self)
        for rb in (self.rad_erase_text, self.rad_erase_auto, self.rad_erase_color):
            self.erase_group.addButton(rb)
            rb.toggled.connect(self._emit_style_changed)

        er_lay.addWidget(self.rad_erase_text)
        er_lay.addWidget(self.rad_erase_auto)

        row_ec = QHBoxLayout()
        row_ec.addWidget(self.rad_erase_color)
        self.btn_erase_color = QPushButton()
        self.btn_erase_color.setFixedSize(26, 20)
        self.btn_erase_color.clicked.connect(self._pick_erase_color)
        row_ec.addWidget(self.btn_erase_color)
        row_ec.addStretch()
        er_lay.addLayout(row_ec)

        self.grp_erase.setVisible(False)
        layout.addWidget(self.grp_erase)

        layout.addStretch()
        self._refresh_color_buttons()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.lbl_hint.setText(tr(f"hint_{self._current_mode}"))
        self.lbl_sec_font.setText(tr("sec_font_keep"))
        if not self._sampled_pdf_font:
            self.lbl_orig_font.setText(tr("orig_font_empty"))
            self.lbl_match_badge.setText(tr("badge_idle"))
        self.chk_keep_font.setText(tr("chk_keep_font"))
        self.lbl_sec_style.setText(tr("sec_style"))
        self.lbl_swatches.setText(tr("lbl_quick_color"))
        self.lbl_spacing.setText(tr("lbl_spacing"))
        self.lbl_align.setText(tr("lbl_align"))
        self.cmb_align.setItemText(0, tr("align_left"))
        self.cmb_align.setItemText(1, tr("align_center"))
        self.cmb_align.setItemText(2, tr("align_right"))
        self.chk_wrap.setText(tr("chk_wrap"))
        self.lbl_sec_actions.setText(tr("sec_actions"))
        self.btn_apply.setText(tr("btn_apply"))
        self.btn_delete.setText(tr("btn_delete_run"))
        self.btn_cancel.setText(tr("btn_cancel"))
        self.lbl_ai_inline.setText(tr("lbl_ai_inline"))
        self.txt_ai_custom.setPlaceholderText(tr("ai_custom_ph"))
        self.btn_ai_rewrite.setText(tr("btn_ai_rewrite"))
        self.lbl_sec_erase.setText(tr("sec_erase"))
        self.rad_erase_text.setText(tr("rad_erase_text"))
        self.rad_erase_auto.setText(tr("rad_erase_auto"))
        self.rad_erase_color.setText(tr("rad_erase_color"))

        cur_idx = max(0, self.cmb_ai_preset.currentIndex())
        self.cmb_ai_preset.blockSignals(True)
        self.cmb_ai_preset.clear()
        from src.ui.i18n import get_lang

        if get_lang() == "en":
            presets = [
                ("Fix spelling & grammar", "Fix all spelling, diacritic, and grammar errors while preserving original meaning."),
                ("Formal / professional tone", "Rewrite this text in a formal, clear, professional tone."),
                ("Make concise / shorten", "Shorten this text concisely while preserving all key meaning."),
                ("Expand & clarify", "Expand and clarify this text smoothly."),
                ("Translate to Vietnamese", "Translate this text accurately and naturally into Vietnamese."),
                ("Translate to English", "Translate this text accurately and naturally into English."),
                ("Custom instruction...", "__custom__"),
            ]
        else:
            presets = [
                ("Sửa lỗi chính tả & dấu tiếng Việt", "Sửa toàn bộ lỗi chính tả, lỗi dấu thanh tiếng Việt nhưng giữ nguyên ý và cấu trúc."),
                ("Văn phong hành chính / chuyên nghiệp", "Viết lại đoạn văn này theo văn phong hành chính, trang trọng và chuyên nghiệp hơn bằng tiếng Việt."),
                ("Rút gọn ngắn gọn, súc tích", "Rút gọn đoạn văn này ngắn gọn, súc tích nhưng giữ đủ ý chính."),
                ("Mở rộng & diễn đạt rõ ràng hơn", "Viết mở rộng và diễn đạt rõ ràng, mạch lạc hơn."),
                ("Dịch sang Tiếng Anh (English)", "Dịch chính xác và tự nhiên đoạn văn này sang tiếng Anh."),
                ("Dịch sang Tiếng Việt", "Dịch chính xác và tự nhiên đoạn văn này sang tiếng Việt."),
                ("Yêu cầu tùy chỉnh...", "__custom__"),
            ]
        for label, prompt in presets:
            self.cmb_ai_preset.addItem(label, prompt)
        self.cmb_ai_preset.setCurrentIndex(min(cur_idx, self.cmb_ai_preset.count() - 1))
        self.cmb_ai_preset.blockSignals(False)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def set_tool_mode(self, mode: str) -> None:
        self._current_mode = mode
        self.lbl_hint.setText(tr(f"hint_{mode}"))
        self.grp_erase.setVisible(mode == "erase_region")
        if mode == "add_text":
            self.cmb_font.setEnabled(not self.chk_keep_font.isChecked() or self._sampled_pdf_font is None)
        else:
            self.cmb_font.setEnabled(not self.chk_keep_font.isChecked())

    def set_active_edit(self, active: bool, is_existing: bool = True) -> None:
        self.grp_actions.setVisible(active)
        self.btn_delete.setVisible(active and is_existing)

    def set_ai_rewrite_busy(self, busy: bool) -> None:
        self.btn_ai_rewrite.setEnabled(not busy)
        self.btn_ai_rewrite.setText(tr("btn_ai_busy") if busy else tr("btn_ai_rewrite"))

    def set_detected_font(
        self,
        pdf_font_name: str,
        resolved: Optional[ResolvedFont],
        font_size: float,
        color_rgb: Tuple[float, float, float],
        bold: bool,
        italic: bool,
        flags: int = 0,
        wrap_default: bool = False,
        source_note: str = "",
    ) -> None:
        """Populate inspector controls safely (HTML-escaped against malicious PDF font names)."""
        self._updating = True
        try:
            self._sampled_pdf_font = pdf_font_name or None
            self._sampled_flags = flags
            self._color_rgb = color_rgb

            safe_note = html.escape(source_note)
            safe_font = html.escape(pdf_font_name or "(Default)")
            title_src = f" ({safe_note})" if safe_note else ""
            self.lbl_orig_font.setText(f"<b>{html.escape(tr('orig_font_prefix'))}{title_src}:</b> {safe_font}")

            if resolved is not None:
                self.lbl_match_badge.setText(resolved.match_label)
                if resolved.tier in (1, 2):
                    self.lbl_match_badge.setObjectName("BadgeGood")
                elif resolved.tier in (0, 3):
                    self.lbl_match_badge.setObjectName("BadgeInfo")
                else:
                    self.lbl_match_badge.setObjectName("BadgeWarn")
                self.lbl_match_badge.style().unpolish(self.lbl_match_badge)
                self.lbl_match_badge.style().polish(self.lbl_match_badge)

                idx = self.cmb_font.findText(resolved.family, Qt.MatchFlag.MatchFixedString)
                if idx < 0:
                    norm_target = "".join(ch for ch in resolved.family.lower() if ch.isalnum())
                    for ci in range(self.cmb_font.count()):
                        norm_item = "".join(ch for ch in self.cmb_font.itemText(ci).lower() if ch.isalnum())
                        if norm_item == norm_target or (norm_target and norm_target in norm_item):
                            idx = ci
                            break
                if idx >= 0:
                    self.cmb_font.setCurrentIndex(idx)
                else:
                    self.cmb_font.setCurrentText(resolved.family)

            self.spn_size.setValue(max(4.0, min(180.0, round(font_size, 1))))
            self.btn_bold.setChecked(bold)
            self.btn_italic.setChecked(italic)
            self.chk_wrap.setChecked(wrap_default)
            self.chk_keep_font.setChecked(True)
            self.cmb_font.setEnabled(False)
            self._refresh_color_buttons()
        finally:
            self._updating = False

    def clear_detected_font(self) -> None:
        self._updating = True
        try:
            self._sampled_pdf_font = None
            self.lbl_orig_font.setText(tr("orig_font_empty"))
            self.lbl_match_badge.setText(tr("badge_idle"))
            self.lbl_match_badge.setObjectName("BadgeInfo")
            self.lbl_match_badge.style().unpolish(self.lbl_match_badge)
            self.lbl_match_badge.style().polish(self.lbl_match_badge)
        finally:
            self._updating = False

    def set_color_rgb(self, rgb: Tuple[float, float, float], emit: bool = False) -> None:
        self._color_rgb = rgb
        self._refresh_color_buttons()
        if emit:
            self._emit_style_changed()

    def current_style(self) -> ActiveTextStyle:
        erase_mode = "text_only"
        if self.rad_erase_auto.isChecked():
            erase_mode = "cover_auto"
        elif self.rad_erase_color.isChecked():
            erase_mode = "cover_color"

        return ActiveTextStyle(
            preserve_original_font=self.chk_keep_font.isChecked(),
            font_family=self.cmb_font.currentText().strip() or "Times New Roman",
            font_size=float(self.spn_size.value()),
            bold=self.btn_bold.isChecked(),
            italic=self.btn_italic.isChecked(),
            color_rgb=self._color_rgb,
            line_spacing_mult=float(self.spn_spacing.value()),
            align=str(self.cmb_align.currentData() or "left"),
            wrap_text=self.chk_wrap.isChecked(),
            sampled_pdf_font=self._sampled_pdf_font,
            sampled_flags=self._sampled_flags,
            erase_mode=erase_mode,
            erase_fill_rgb=self._erase_fill_rgb,
        )

    def _on_keep_font_toggled(self, checked: bool) -> None:
        self.cmb_font.setEnabled(not checked)
        self._emit_style_changed()

    def _on_ai_preset_changed(self, _idx: int) -> None:
        self.txt_ai_custom.setVisible(self.cmb_ai_preset.currentData() == "__custom__")

    def _emit_ai_rewrite(self) -> None:
        data = str(self.cmb_ai_preset.currentData() or "")
        if data == "__custom__":
            prompt = self.txt_ai_custom.text().strip()
            if not prompt:
                self.txt_ai_custom.setFocus()
                return
        else:
            prompt = data
        self.ai_rewrite_requested.emit(prompt)

    def _emit_style_changed(self, *_args) -> None:
        if not self._updating:
            self.style_changed.emit()

    def _pick_text_color(self) -> None:
        r, g, b = (int(round(c * 255)) for c in self._color_rgb)
        chosen = QColorDialog.getColor(QColor(r, g, b), self, tr("lbl_quick_color"))
        if chosen.isValid():
            self.set_color_rgb((chosen.redF(), chosen.greenF(), chosen.blueF()), emit=True)

    def _pick_erase_color(self) -> None:
        r, g, b = (int(round(c * 255)) for c in self._erase_fill_rgb)
        chosen = QColorDialog.getColor(QColor(r, g, b), self, tr("sec_erase"))
        if chosen.isValid():
            self._erase_fill_rgb = (chosen.redF(), chosen.greenF(), chosen.blueF())
            self.rad_erase_color.setChecked(True)
            self._refresh_color_buttons()
            self._emit_style_changed()

    def _refresh_color_buttons(self) -> None:
        r, g, b = (int(round(c * 255)) for c in self._color_rgb)
        self.btn_color.setStyleSheet(
            f"background-color: rgb({r},{g},{b}); border: 1.5px solid #94A3B8; border-radius: 7px;"
        )
        er, eg, eb = (int(round(c * 255)) for c in self._erase_fill_rgb)
        self.btn_erase_color.setStyleSheet(
            f"background-color: rgb({er},{eg},{eb}); border: 1px solid #94A3B8; border-radius: 4px;"
        )
