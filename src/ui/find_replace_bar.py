"""Inline Find & Replace bar (Ctrl+F / Ctrl+H) preserving original PDF fonts."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.ui.i18n import tr


class FindReplaceBar(QFrame):
    """Sleek collapsible bilingual Find & Replace bar positioned above the PDF canvas."""

    find_changed = Signal(str, bool)  # query, case_sensitive
    find_next = Signal()
    find_prev = Signal()
    replace_one = Signal(str, str, bool)
    replace_all = Signal(str, str, bool, bool)  # find, replace, case_sensitive, current_page_only
    closed = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("FindBar")
        self.setVisible(False)

        main_lay = QVBoxLayout(self)
        main_lay.setContentsMargins(12, 6, 12, 6)
        main_lay.setSpacing(6)

        # Row 1: Find
        row1 = QHBoxLayout()
        row1.setSpacing(6)

        self.lbl_find = QLabel()
        row1.addWidget(self.lbl_find)
        self.txt_find = QLineEdit()
        self.txt_find.setMinimumWidth(210)
        self.txt_find.textChanged.connect(self._emit_find)
        self.txt_find.returnPressed.connect(self.find_next.emit)
        row1.addWidget(self.txt_find)

        self.lbl_count = QLabel("0 / 0")
        self.lbl_count.setMinimumWidth(58)
        self.lbl_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row1.addWidget(self.lbl_count)

        self.btn_prev = QPushButton()
        self.btn_prev.clicked.connect(self.find_prev.emit)
        row1.addWidget(self.btn_prev)

        self.btn_next = QPushButton()
        self.btn_next.clicked.connect(self.find_next.emit)
        row1.addWidget(self.btn_next)

        self.chk_case = QCheckBox()
        self.chk_case.toggled.connect(self._emit_find)
        row1.addWidget(self.chk_case)

        row1.addStretch()

        self.btn_toggle_replace = QPushButton()
        self.btn_toggle_replace.setCheckable(True)
        self.btn_toggle_replace.toggled.connect(self._toggle_replace_row)
        row1.addWidget(self.btn_toggle_replace)

        self.btn_close = QPushButton()
        self.btn_close.clicked.connect(self.close_bar)
        row1.addWidget(self.btn_close)
        main_lay.addLayout(row1)

        # Row 2: Replace (keeps original font!)
        self.replace_row_widget = QWidget()
        row2 = QHBoxLayout(self.replace_row_widget)
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)

        self.lbl_rep = QLabel()
        row2.addWidget(self.lbl_rep)
        self.txt_replace = QLineEdit()
        self.txt_replace.setMinimumWidth(210)
        row2.addWidget(self.txt_replace)

        self.btn_rep_one = QPushButton()
        self.btn_rep_one.clicked.connect(self._emit_replace_one)
        row2.addWidget(self.btn_rep_one)

        self.btn_rep_page = QPushButton()
        self.btn_rep_page.clicked.connect(lambda: self._emit_replace_all(True))
        row2.addWidget(self.btn_rep_page)

        self.btn_rep_all = QPushButton()
        self.btn_rep_all.setObjectName("PrimaryBtn")
        self.btn_rep_all.clicked.connect(lambda: self._emit_replace_all(False))
        row2.addWidget(self.btn_rep_all)

        row2.addStretch()
        self.replace_row_widget.setVisible(False)
        main_lay.addWidget(self.replace_row_widget)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.lbl_find.setText(tr("find_lbl"))
        self.txt_find.setPlaceholderText(tr("find_ph"))
        self.btn_prev.setText(tr("find_prev"))
        self.btn_next.setText(tr("find_next"))
        self.chk_case.setText(tr("find_case"))
        self.btn_toggle_replace.setText(tr("find_toggle_rep"))
        self.btn_close.setText(tr("find_close"))
        self.lbl_rep.setText(tr("rep_lbl"))
        self.txt_replace.setPlaceholderText(tr("rep_ph"))
        self.btn_rep_one.setText(tr("rep_one"))
        self.btn_rep_page.setText(tr("rep_page"))
        self.btn_rep_all.setText(tr("rep_all"))

    def open_find(self, show_replace: bool = False) -> None:
        self.setVisible(True)
        self.btn_toggle_replace.setChecked(show_replace)
        self.replace_row_widget.setVisible(show_replace)
        self.txt_find.setFocus()
        self.txt_find.selectAll()
        if self.txt_find.text():
            self._emit_find()

    def close_bar(self) -> None:
        self.setVisible(False)
        self.closed.emit()

    def set_match_status(self, current_1based: int, total: int) -> None:
        if total == 0:
            self.lbl_count.setText("0 / 0")
        else:
            self.lbl_count.setText(f"{current_1based} / {total}")

    def _toggle_replace_row(self, checked: bool) -> None:
        self.replace_row_widget.setVisible(checked)

    def _emit_find(self, *_args) -> None:
        self.find_changed.emit(self.txt_find.text(), self.chk_case.isChecked())

    def _emit_replace_one(self) -> None:
        self.replace_one.emit(self.txt_find.text(), self.txt_replace.text(), self.chk_case.isChecked())

    def _emit_replace_all(self, page_only: bool) -> None:
        self.replace_all.emit(
            self.txt_find.text(),
            self.txt_replace.text(),
            self.chk_case.isChecked(),
            page_only,
        )

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_bar()
            return
        super().keyPressEvent(event)
