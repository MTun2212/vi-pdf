"""Left Navigation Sidebar: Lazy-loaded Page Thumbnails, Outline (TOC), and Page Fonts Inspector (Bilingual VI/EN)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.pdf_document import PDFDocumentModel
from src.ui.i18n import tr


class LeftSidebar(QFrame):
    """Tabbed left sidebar with fast chunked lazy thumbnails, Outline (TOC), and Fonts."""

    page_selected = Signal(int)
    rotate_page_requested = Signal(int, int)
    delete_page_requested = Signal(int)
    duplicate_page_requested = Signal(int)
    insert_blank_requested = Signal(int)
    export_png_requested = Signal(int)

    def __init__(self, model: PDFDocumentModel, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.model = model
        self.setObjectName("LeftSidebar")
        self.setMinimumWidth(185)
        self.setMaximumWidth(260)
        self._updating_selection = False
        self._lazy_next_idx = 0

        # Non-blocking chunked thumbnail loader (keeps 44-200+ page PDFs instant to open!)
        self._lazy_timer = QTimer(self)
        self._lazy_timer.setInterval(15)
        self._lazy_timer.timeout.connect(self._render_lazy_batch)

        # Crisp blank placeholder icon
        ph = QPixmap(110, 148)
        ph.fill(QColor("#F1F5F9"))
        self._placeholder_icon = QIcon(ph)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # Tab 1: Thumbnails
        self.thumb_list = QListWidget()
        self.thumb_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.thumb_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.thumb_list.setMovement(QListWidget.Movement.Static)
        self.thumb_list.setIconSize(QSize(124, 166))
        self.thumb_list.setGridSize(QSize(148, 196))
        self.thumb_list.setSpacing(6)
        self.thumb_list.setUniformItemSizes(False)
        self.thumb_list.currentRowChanged.connect(self._on_thumb_changed)
        self.thumb_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.thumb_list.customContextMenuRequested.connect(self._show_thumb_menu)
        self.tabs.addTab(self.thumb_list, tr("tab_pages"))

        # Tab 2: Outline / TOC
        self.toc_tree = QTreeWidget()
        self.toc_tree.setHeaderHidden(True)
        self.toc_tree.itemClicked.connect(self._on_toc_clicked)
        self.tabs.addTab(self.toc_tree, tr("tab_toc"))

        # Tab 3: Page Fonts Summary
        fonts_tab = QWidget()
        flay = QVBoxLayout(fonts_tab)
        flay.setContentsMargins(8, 8, 8, 8)
        self.lbl_finfo = QLabel(tr("fonts_intro"))
        self.lbl_finfo.setWordWrap(True)
        self.lbl_finfo.setStyleSheet("font-size: 12px; color: #64748B;")
        flay.addWidget(self.lbl_finfo)

        self.font_list = QListWidget()
        self.font_list.setWordWrap(True)
        flay.addWidget(self.font_list)
        self.tabs.addTab(fonts_tab, tr("tab_fonts"))

    def retranslate_ui(self) -> None:
        self.tabs.setTabText(0, tr("tab_pages"))
        self.tabs.setTabText(1, tr("tab_toc"))
        self.tabs.setTabText(2, tr("tab_fonts"))
        self.lbl_finfo.setText(tr("fonts_intro"))
        for i in range(self.thumb_list.count()):
            self.thumb_list.item(i).setText(tr("page_n", n=i + 1))

    # ------------------------------------------------------------------
    # Fast Lazy Refreshers
    # ------------------------------------------------------------------
    def rebuild_thumbnails(self, current_page: int = 0) -> None:
        self._lazy_timer.stop()
        self._updating_selection = True
        try:
            self.thumb_list.clear()
            if not self.model.is_open:
                return
            count = self.model.page_count
            # Render first 8 immediately for instant crispness; lazy-load remaining pages in background
            immediate_end = min(count, 8)
            for i in range(count):
                item = QListWidgetItem(tr("page_n", n=i + 1))
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
                if i < immediate_end or i == current_page:
                    icon = self._render_thumb_icon(i)
                    item.setIcon(icon if icon else self._placeholder_icon)
                    item.setData(Qt.ItemDataRole.UserRole, True)
                else:
                    item.setIcon(self._placeholder_icon)
                    item.setData(Qt.ItemDataRole.UserRole, False)
                self.thumb_list.addItem(item)

            if 0 <= current_page < self.thumb_list.count():
                self.thumb_list.setCurrentRow(current_page)
            if count > immediate_end:
                self._lazy_next_idx = immediate_end
                # Cap eager background pre-rendering to first 36 pages on huge 100-630p books;
                # remaining thumbnails still render instantaneously on-demand in select_page()!
                self._lazy_end_idx = min(count, 36)
                if self._lazy_next_idx < self._lazy_end_idx:
                    self._lazy_timer.start()
        finally:
            self._updating_selection = False

    def _render_lazy_batch(self) -> None:
        if not self.model.is_open:
            self._lazy_timer.stop()
            return
        limit = min(self.thumb_list.count(), getattr(self, "_lazy_end_idx", self.thumb_list.count()))
        rendered = 0
        while self._lazy_next_idx < limit and rendered < 4:
            item = self.thumb_list.item(self._lazy_next_idx)
            if item is not None and not item.data(Qt.ItemDataRole.UserRole):
                icon = self._render_thumb_icon(self._lazy_next_idx)
                if icon:
                    item.setIcon(icon)
                item.setData(Qt.ItemDataRole.UserRole, True)
                rendered += 1
            self._lazy_next_idx += 1
        if self._lazy_next_idx >= limit:
            self._lazy_timer.stop()

    def refresh_single_thumbnail(self, page_index: int) -> None:
        if 0 <= page_index < self.thumb_list.count():
            icon = self._render_thumb_icon(page_index)
            if icon:
                it = self.thumb_list.item(page_index)
                it.setIcon(icon)
                it.setData(Qt.ItemDataRole.UserRole, True)

    def select_page(self, page_index: int) -> None:
        self._updating_selection = True
        try:
            if 0 <= page_index < self.thumb_list.count():
                it = self.thumb_list.item(page_index)
                if it is not None and not it.data(Qt.ItemDataRole.UserRole):
                    icon = self._render_thumb_icon(page_index)
                    if icon:
                        it.setIcon(icon)
                    it.setData(Qt.ItemDataRole.UserRole, True)
                self.thumb_list.setCurrentRow(page_index)
        finally:
            self._updating_selection = False

    def _render_thumb_icon(self, page_index: int) -> Optional[QIcon]:
        w, h = self.model.get_page_size(page_index)
        scale = min(124.0 / max(w, 1.0), 166.0 / max(h, 1.0))
        pix = self.model.render_page_pixmap(page_index, zoom=max(0.08, scale), alpha=False)
        if pix is None:
            return None
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        return QIcon(QPixmap.fromImage(img))

    def rebuild_toc(self) -> None:
        self.toc_tree.clear()
        toc = self.model.get_toc()
        if not toc:
            empty = QTreeWidgetItem([tr("toc_empty")])
            empty.setDisabled(True)
            self.toc_tree.addTopLevelItem(empty)
            return

        stack: list[tuple[int, QTreeWidgetItem]] = []
        for entry in toc:
            level, title, page_num = entry[0], entry[1], entry[2]
            node = QTreeWidgetItem([f"{title}  ({page_num})"])
            node.setData(0, Qt.ItemDataRole.UserRole, max(0, int(page_num) - 1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            if stack:
                stack[-1][1].addChild(node)
            else:
                self.toc_tree.addTopLevelItem(node)
            stack.append((level, node))
        self.toc_tree.expandToDepth(1)

    def refresh_page_fonts(self, page_index: int) -> None:
        self.font_list.clear()
        if not self.model.is_open:
            return
        summary = self.model.get_page_fonts_summary(page_index)
        if not summary:
            self.font_list.addItem(QListWidgetItem(tr("fonts_empty")))
            return
        for info in summary:
            tier = info["tier"]
            tag = "[100%]" if tier in ("1", "2") else ("[Match]" if tier == "3" else "[Fallback]")
            txt = f"{tag} {info['pdf_font']} ({info['size_sample']})\n   -> {info['resolved']}"
            item = QListWidgetItem(txt)
            item.setToolTip(info["status"])
            self.font_list.addItem(item)

    # ------------------------------------------------------------------
    # Slots & Context Menu
    # ------------------------------------------------------------------
    def _on_thumb_changed(self, row: int) -> None:
        if not self._updating_selection and row >= 0:
            self.page_selected.emit(row)

    def _on_toc_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        pno = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(pno, int):
            self.page_selected.emit(pno)

    def _show_thumb_menu(self, pos) -> None:
        item = self.thumb_list.itemAt(pos)
        if item is None:
            return
        pno = self.thumb_list.row(item)
        menu = QMenu(self)
        act_rot_r = QAction(tr("act_rot_right"), self)
        act_rot_r.triggered.connect(lambda: self.rotate_page_requested.emit(pno, 90))
        menu.addAction(act_rot_r)

        act_rot_l = QAction(tr("act_rot_left"), self)
        act_rot_l.triggered.connect(lambda: self.rotate_page_requested.emit(pno, -90))
        menu.addAction(act_rot_l)

        act_rot_180 = QAction(tr("act_rot_180"), self)
        act_rot_180.triggered.connect(lambda: self.rotate_page_requested.emit(pno, 180))
        menu.addAction(act_rot_180)

        menu.addSeparator()
        act_dup = QAction(tr("act_dup_page"), self)
        act_dup.triggered.connect(lambda: self.duplicate_page_requested.emit(pno))
        menu.addAction(act_dup)

        act_ins = QAction(tr("act_ins_blank"), self)
        act_ins.triggered.connect(lambda: self.insert_blank_requested.emit(pno + 1))
        menu.addAction(act_ins)

        act_exp = QAction(tr("act_export_png"), self)
        act_exp.triggered.connect(lambda: self.export_png_requested.emit(pno))
        menu.addAction(act_exp)

        menu.addSeparator()
        act_del = QAction(tr("act_del_page"), self)
        act_del.setEnabled(self.model.page_count > 1)
        act_del.triggered.connect(lambda: self.delete_page_requested.emit(pno))
        menu.addAction(act_del)

        menu.exec(self.thumb_list.mapToGlobal(pos))
