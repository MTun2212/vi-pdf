"""Main Desktop Application Window for PDF Studio."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import pymupdf
from PySide6.QtCore import QSettings, QSize, QThread, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from src import __app_name__, __github_repo__, __version__
from src.core.ai_engine import AIEngine
from src.core.font_manager import FontManager
from src.core.pdf_document import PDFDocumentModel, SearchHit
from src.core.sample_pdf import generate_sample_pdf_bytes
from src.core.viet_ocr import VietOCREngine
from src.ui.ai_panel import AIAssistantPanel
from src.ui.ai_settings_dialog import AISettingsDialog
from src.ui.compliance_dialogs import LicensesDialog, PrivacyDataDialog, check_github_latest_release
from src.ui.export_dialog import ExportDialog
from src.ui.find_replace_bar import FindReplaceBar
from src.ui.i18n import get_lang, set_lang, tr
from src.ui.inspector_panel import InspectorPanel
from src.ui.ocr_dialog import OCRDialog
from src.ui.pdf_canvas import PDFPageWidget
from src.ui.sidebars import LeftSidebar
from src.ui.theme import ICONS, get_stylesheet, make_svg_icon


class _InlineRewriteThread(QThread):
    done = Signal(bool, str)

    def __init__(self, ai_engine: AIEngine, text: str, instruction: str, parent=None) -> None:
        super().__init__(parent)
        self._ai = ai_engine
        self._text = text
        self._inst = instruction

    def run(self) -> None:
        try:
            res = self._ai.rewrite_text(self._text, self._inst)
            self.done.emit(True, res)
        except Exception as exc:
            self.done.emit(False, str(exc))


class _AutoOrientThread(QThread):
    progress = Signal(int, int, str)
    done = Signal(bool, object, str)

    def __init__(
        self,
        sub_pdf_bytes: bytes,
        page_indices: List[int],
        ocr_engine: VietOCREngine,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pdf_bytes = sub_pdf_bytes
        self._pages = page_indices
        self._ocr = ocr_engine
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        doc = None
        try:
            doc = pymupdf.open(stream=self._pdf_bytes, filetype="pdf")
            total = max(1, len(self._pages))
            rotations: Dict[int, int] = {}
            for idx, pno in enumerate(self._pages):
                if self._cancelled:
                    self.done.emit(False, {}, "cancelled")
                    return
                self.progress.emit(idx + 1, total, tr("auto_orient_busy", cur=idx + 1, total=total))
                delta = self._ocr.detect_page_orientation(doc[idx])
                if delta != 0:
                    rotations[pno] = delta
            self.done.emit(True, rotations, "")
        except Exception as exc:
            self.done.emit(False, {}, str(exc))
        finally:
            if doc is not None:
                doc.close()


class _RotateBatchDialog(QDialog):
    """Compact dialog to rotate current page, all pages, or a custom page range by 90° / -90° / 180°."""

    def __init__(self, page_count: int, current_page: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("rot_batch_title"))
        self.setMinimumWidth(410)
        self.page_count = page_count
        self.current_page = current_page

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        grp_scope = QGroupBox(tr("ocr_scope"))
        sc_lay = QVBoxLayout(grp_scope)
        self.rad_all = QRadioButton(tr("ocr_all", n=page_count))
        self.rad_curr = QRadioButton(tr("ocr_curr", n=current_page + 1))
        self.rad_custom = QRadioButton(tr("ocr_custom"))
        self.rad_all.setChecked(True)
        bg = QButtonGroup(self)
        for rb in (self.rad_all, self.rad_curr, self.rad_custom):
            bg.addButton(rb)
        sc_lay.addWidget(self.rad_all)
        sc_lay.addWidget(self.rad_curr)
        row_c = QHBoxLayout()
        row_c.addWidget(self.rad_custom)
        self.txt_range = QLineEdit(f"1-{page_count}")
        self.txt_range.setEnabled(False)
        self.rad_custom.toggled.connect(self.txt_range.setEnabled)
        row_c.addWidget(self.txt_range, 1)
        sc_lay.addLayout(row_c)
        lay.addWidget(grp_scope)

        form = QFormLayout()
        self.cmb_dir = QComboBox()
        self.cmb_dir.addItem(tr("act_rot_right"), 90)
        self.cmb_dir.addItem(tr("act_rot_left"), -90)
        self.cmb_dir.addItem(tr("act_rot_180"), 180)
        form.addRow(tr("rot_dir_lbl"), self.cmb_dir)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_ok = QPushButton(tr("btn_apply").split(" (")[0])
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton(tr("btn_cancel"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        lay.addLayout(btns)

    def selected_pages(self) -> List[int]:
        from src.ui.ocr_dialog import parse_page_range

        if self.rad_all.isChecked():
            return list(range(self.page_count))
        if self.rad_curr.isChecked():
            return [self.current_page]
        return parse_page_range(self.txt_range.text(), self.page_count)

    def selected_delta(self) -> int:
        return int(self.cmb_dir.currentData() or 90)


class MainWindow(QMainWindow):
    """Complete Windows Desktop PDF Reader & Font-Preserving Editor."""

    def __init__(self, initial_file: Optional[str] = None) -> None:
        super().__init__()
        self.settings = QSettings("PDFStudio", "PDFStudioApp")
        self.dark_mode: bool = self.settings.value("dark_mode", False, type=bool)
        set_lang(str(self.settings.value("language", "vi", type=str) or "vi"))

        self.font_manager = FontManager()
        self.model = PDFDocumentModel(self.font_manager)
        self.ai_engine = AIEngine()
        self.ocr_engine = VietOCREngine()
        self._rewrite_thread: Optional[_InlineRewriteThread] = None
        self._orient_thread: Optional[_AutoOrientThread] = None
        self._orient_progress: Optional[QProgressDialog] = None

        self.current_page: int = 0
        self.current_zoom: float = 1.2
        self._search_hits: List[SearchHit] = []
        self._search_idx: int = -1
        self._updating_page_spin: bool = False

        self.resize(1380, 880)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_menus()
        self._build_toolbars()
        self._connect_signals()
        self.retranslate_ui()
        self._apply_theme()
        self._refresh_recent_files_ui()
        self._update_controls_enabled()

        if initial_file and Path(initial_file).is_file():
            self.open_pdf_path(initial_file)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.root_stack = QStackedWidget()
        self.setCentralWidget(self.root_stack)

        # ---- Page 0: Welcome Screen (Empty State) ----
        self.welcome_widget = self._build_welcome_screen()
        self.root_stack.addWidget(self.welcome_widget)

        # ---- Page 1: Workspace (Left Sidebar | Center Canvas + FindBar | Right Inspector) ----
        workspace = QWidget()
        ws_layout = QVBoxLayout(workspace)
        ws_layout.setContentsMargins(0, 0, 0, 0)
        ws_layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        ws_layout.addWidget(self.splitter)

        # Left Sidebar
        self.left_sidebar = LeftSidebar(self.model)
        self.splitter.addWidget(self.left_sidebar)

        # Center Column: Find/Replace bar + ScrollArea containing centered PDF page
        center_col = QWidget()
        center_lay = QVBoxLayout(center_col)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(0)

        self.find_bar = FindReplaceBar()
        center_lay.addWidget(self.find_bar)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Container so the PDF page stays centered with paper margins and soft shadow
        self.page_holder = QWidget()
        self.page_holder.setStyleSheet("background: transparent;")
        holder_lay = QVBoxLayout(self.page_holder)
        holder_lay.setContentsMargins(28, 24, 28, 36)
        holder_lay.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)

        # Right Panel: Tabbed (Tab 1: Thuộc tính & Font | Tab 2: Trợ lý AI)
        self.inspector = InspectorPanel(self.font_manager.list_available_families())
        self.inspector.setMinimumWidth(0)
        self.inspector.setMaximumWidth(16777215)

        self.ai_panel = AIAssistantPanel(
            self.model, self.ai_engine, lambda: self.current_page
        )

        self.right_tabs = QTabWidget()
        self.right_tabs.setMinimumWidth(315)
        self.right_tabs.setMaximumWidth(405)
        self.right_tabs.addTab(self.inspector, "Thuộc tính && Font")
        self.right_tabs.addTab(self.ai_panel, "Trợ lý AI")

        self.canvas = PDFPageWidget(self.model, self.inspector, self.scroll_area)
        shadow = QGraphicsDropShadowEffect(self.canvas)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(Qt.GlobalColor.darkGray)
        self.canvas.setGraphicsEffect(shadow)

        holder_lay.addWidget(self.canvas, 0, Qt.AlignmentFlag.AlignHCenter)
        self.scroll_area.setWidget(self.page_holder)
        center_lay.addWidget(self.scroll_area)

        self.splitter.addWidget(center_col)
        self.splitter.addWidget(self.right_tabs)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([210, 840, 330])

        self.root_stack.addWidget(workspace)
        self.root_stack.setCurrentIndex(0)

        # Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.lbl_status_main = QLabel("Sẵn sàng — Mở file PDF hoặc kéo thả file vào cửa sổ để bắt đầu.")
        self.lbl_page_info = QLabel("")
        self.lbl_zoom_info = QLabel("120%")
        self.lbl_zoom_info.setMinimumWidth(48)
        self.lbl_zoom_info.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_bar.addWidget(self.lbl_status_main, 1)
        self.status_bar.addPermanentWidget(self.lbl_page_info)
        self.status_bar.addPermanentWidget(self.lbl_zoom_info)

    def _build_welcome_screen(self) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.setContentsMargins(40, 40, 40, 40)

        card = QFrame()
        card.setObjectName("WelcomeCard")
        card.setMaximumWidth(640)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(36, 32, 36, 32)
        card_lay.setSpacing(14)

        title = QLabel(f"{__app_name__}")
        title.setObjectName("WelcomeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_lay.addWidget(title)

        self.lbl_welcome_sub = QLabel(tr("welcome_sub"))
        self.lbl_welcome_sub.setObjectName("WelcomeSub")
        self.lbl_welcome_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_welcome_sub.setWordWrap(True)
        card_lay.addWidget(self.lbl_welcome_sub)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_welcome_open = QPushButton(tr("welcome_open"))
        self.btn_welcome_open.setObjectName("PrimaryBtn")
        self.btn_welcome_open.setMinimumHeight(40)
        self.btn_welcome_open.clicked.connect(self.action_open_file)
        btn_row.addWidget(self.btn_welcome_open, 2)

        self.btn_welcome_sample = QPushButton(tr("welcome_sample"))
        self.btn_welcome_sample.setMinimumHeight(40)
        self.btn_welcome_sample.clicked.connect(self.open_sample_demo)
        btn_row.addWidget(self.btn_welcome_sample, 1)

        self.btn_welcome_blank = QPushButton(tr("welcome_blank"))
        self.btn_welcome_blank.setMinimumHeight(40)
        self.btn_welcome_blank.clicked.connect(self.action_new_blank)
        btn_row.addWidget(self.btn_welcome_blank, 1)
        card_lay.addLayout(btn_row)

        self.lbl_drop_hint = QLabel(tr("welcome_drop"))
        self.lbl_drop_hint.setObjectName("DropHint")
        self.lbl_drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_lay.addWidget(self.lbl_drop_hint)

        self.lbl_recent = QLabel(tr("welcome_recent"))
        self.lbl_recent.setStyleSheet("font-weight: 600; border: none; margin-top: 6px; background: transparent;")
        card_lay.addWidget(self.lbl_recent)

        self.recent_list = QListWidget()
        self.recent_list.setMaximumHeight(140)
        self.recent_list.itemDoubleClicked.connect(lambda it: self.open_pdf_path(it.data(Qt.ItemDataRole.UserRole)))
        card_lay.addWidget(self.recent_list)

        outer.addWidget(card)
        return w

    def _build_menus(self) -> None:
        mb = self.menuBar()

        # File Menu
        self.m_file = mb.addMenu(tr("menu_file"))
        self.act_open = QAction(tr("act_open"), self, shortcut=QKeySequence.StandardKey.Open, triggered=self.action_open_file)
        self.act_new = QAction(tr("act_new"), self, shortcut=QKeySequence.StandardKey.New, triggered=self.action_new_blank)
        self.act_sample = QAction(tr("act_sample"), self, triggered=self.open_sample_demo)
        self.act_save = QAction(tr("act_save"), self, shortcut=QKeySequence.StandardKey.Save, triggered=self.action_save)
        self.act_save_as = QAction(tr("act_save_as"), self, shortcut=QKeySequence("Ctrl+Shift+S"), triggered=self.action_save_as)
        self.act_export_word = QAction(tr("act_export_word"), self, triggered=lambda: self.action_open_export("docx"))
        self.act_export_excel = QAction(tr("act_export_excel"), self, triggered=lambda: self.action_open_export("xlsx"))
        self.act_export_png = QAction(tr("act_export_png"), self, triggered=lambda: self._export_page_png(self.current_page))
        self.act_merge_pdf = QAction(tr("act_merge_pdf"), self, triggered=self.action_merge_pdfs)
        self.act_extract_pages = QAction(tr("act_extract_pages"), self, triggered=self.action_extract_pages)
        self.act_print = QAction(tr("act_print"), self, shortcut=QKeySequence.StandardKey.Print, triggered=self.action_print)
        self.act_exit = QAction(tr("act_exit"), self, shortcut=QKeySequence("Alt+F4"), triggered=self.close)

        for a in (self.act_open, self.act_new, self.act_sample):
            self.m_file.addAction(a)
        self.m_file.addSeparator()
        self.m_file.addAction(self.act_save)
        self.m_file.addAction(self.act_save_as)
        self.m_file.addSeparator()
        self.m_file.addAction(self.act_merge_pdf)
        self.m_file.addAction(self.act_extract_pages)
        self.m_file.addSeparator()
        self.m_file.addAction(self.act_export_word)
        self.m_file.addAction(self.act_export_excel)
        self.m_file.addAction(self.act_export_png)
        self.m_file.addSeparator()
        self.m_file.addAction(self.act_print)
        self.m_file.addSeparator()
        self.m_file.addAction(self.act_exit)

        # Edit Menu
        self.m_edit = mb.addMenu(tr("menu_edit"))
        self.act_undo = QAction(tr("act_undo"), self, shortcut=QKeySequence.StandardKey.Undo, triggered=self.action_undo)
        self.act_redo = QAction(tr("act_redo"), self, shortcut=QKeySequence("Ctrl+Y"), triggered=self.action_redo)
        self.act_copy_sel = QAction(tr("act_copy_sel"), self, triggered=self.action_copy_selected)
        self.act_copy_page = QAction(tr("act_copy_page"), self, triggered=self.action_copy_page_text)
        self.act_insert_image = QAction(tr("act_insert_image"), self, triggered=self.action_insert_image)
        self.act_find = QAction(tr("act_find"), self, shortcut=QKeySequence.StandardKey.Find, triggered=lambda: self._open_find(False))
        self.act_replace = QAction(tr("act_replace"), self, shortcut=QKeySequence("Ctrl+H"), triggered=lambda: self._open_find(True))
        self.m_edit.addAction(self.act_undo)
        self.m_edit.addAction(self.act_redo)
        self.m_edit.addSeparator()
        self.m_edit.addAction(self.act_copy_sel)
        self.m_edit.addAction(self.act_copy_page)
        self.m_edit.addSeparator()
        self.m_edit.addAction(self.act_insert_image)
        self.m_edit.addSeparator()
        self.m_edit.addAction(self.act_find)
        self.m_edit.addAction(self.act_replace)

        # View Menu
        self.m_view = mb.addMenu(tr("menu_view"))
        self.act_zoom_in = QAction(tr("act_zoom_in"), self, shortcut=QKeySequence.StandardKey.ZoomIn, triggered=lambda: self.set_zoom(self.current_zoom * 1.15))
        self.act_zoom_out = QAction(tr("act_zoom_out"), self, shortcut=QKeySequence.StandardKey.ZoomOut, triggered=lambda: self.set_zoom(self.current_zoom / 1.15))
        self.act_zoom_100 = QAction(tr("act_zoom_100"), self, shortcut=QKeySequence("Ctrl+0"), triggered=lambda: self.set_zoom(1.0))
        self.act_fit_width = QAction(tr("act_fit_width"), self, shortcut=QKeySequence("Ctrl+1"), triggered=self.fit_width)
        self.act_fit_page = QAction(tr("act_fit_page"), self, shortcut=QKeySequence("Ctrl+2"), triggered=self.fit_page)
        self.act_show_boxes = QAction(tr("act_show_boxes"), self, checkable=True, checked=False, triggered=self._toggle_show_boxes)
        self.act_toggle_left = QAction(tr("act_toggle_left"), self, checkable=True, checked=True, triggered=self.left_sidebar.setVisible)
        self.act_toggle_right = QAction(tr("act_toggle_right"), self, checkable=True, checked=True, triggered=self.right_tabs.setVisible)
        self.act_dark_mode = QAction(tr("act_dark_mode"), self, checkable=True, checked=self.dark_mode, triggered=self.toggle_dark_mode)
        self.act_lang = QAction(tr("act_lang_switch"), self, triggered=self.toggle_language)

        for a in (self.act_zoom_in, self.act_zoom_out, self.act_zoom_100, self.act_fit_width, self.act_fit_page):
            self.m_view.addAction(a)
        self.m_view.addSeparator()
        self.m_view.addAction(self.act_show_boxes)
        self.m_view.addAction(self.act_toggle_left)
        self.m_view.addAction(self.act_toggle_right)
        self.m_view.addSeparator()
        self.m_view.addAction(self.act_dark_mode)
        self.m_view.addAction(self.act_lang)

        # Page Menu
        self.m_page = mb.addMenu(tr("menu_page"))
        self.act_prev_page = QAction(tr("act_prev_page"), self, shortcut=QKeySequence("PgUp"), triggered=lambda: self.go_to_page(self.current_page - 1))
        self.act_next_page = QAction(tr("act_next_page"), self, shortcut=QKeySequence("PgDown"), triggered=lambda: self.go_to_page(self.current_page + 1))
        self.act_rot_right = QAction(tr("act_rot_right"), self, shortcut=QKeySequence("Ctrl+Shift+R"), triggered=lambda: self._rotate_page(self.current_page, 90))
        self.act_rot_left = QAction(tr("act_rot_left"), self, shortcut=QKeySequence("Ctrl+Shift+L"), triggered=lambda: self._rotate_page(self.current_page, -90))
        self.act_rot_180 = QAction(tr("act_rot_180"), self, triggered=lambda: self._rotate_page(self.current_page, 180))
        self.act_rot_batch = QAction(tr("act_rot_batch"), self, triggered=self.action_rotate_batch)
        self.act_auto_orient_page = QAction(tr("act_auto_orient_page"), self, triggered=lambda: self.action_auto_orient(False))
        self.act_auto_orient_all = QAction(tr("act_auto_orient_all"), self, triggered=lambda: self.action_auto_orient(True))
        self.act_dup_page = QAction(tr("act_dup_page"), self, triggered=lambda: self._duplicate_page(self.current_page))
        self.act_ins_blank = QAction(tr("act_ins_blank"), self, triggered=lambda: self._insert_blank_page(self.current_page + 1))
        self.act_split_spread = QAction(tr("act_split_spread"), self, triggered=self.action_split_spread)
        self.act_del_page = QAction(tr("act_del_page"), self, triggered=lambda: self._delete_page(self.current_page))

        self.m_page.addAction(self.act_prev_page)
        self.m_page.addAction(self.act_next_page)
        self.m_page.addSeparator()
        self.m_page.addAction(self.act_rot_right)
        self.m_page.addAction(self.act_rot_left)
        self.m_page.addAction(self.act_rot_180)
        self.m_page.addAction(self.act_rot_batch)
        self.m_page.addSeparator()
        self.m_page.addAction(self.act_auto_orient_page)
        self.m_page.addAction(self.act_auto_orient_all)
        self.m_page.addSeparator()
        self.m_page.addAction(self.act_dup_page)
        self.m_page.addAction(self.act_ins_blank)
        self.m_page.addAction(self.act_split_spread)
        self.m_page.addAction(self.act_del_page)

        # AI & OCR Menu
        self.m_ai = mb.addMenu(tr("menu_ai"))
        self.act_ocr = QAction(tr("act_ocr"), self, shortcut=QKeySequence("Ctrl+Shift+O"), triggered=self.action_run_ocr)
        self.act_open_ai_tab = QAction(tr("act_open_ai"), self, shortcut=QKeySequence("Ctrl+Shift+A"), triggered=self.action_focus_ai_panel)
        self.act_ai_settings = QAction(tr("act_ai_settings"), self, triggered=self.action_ai_settings)

        self.m_ai.addAction(self.act_ocr)
        self.m_ai.addAction(self.act_open_ai_tab)
        self.m_ai.addSeparator()
        self.m_ai.addAction(self.act_export_word)
        self.m_ai.addAction(self.act_export_excel)
        self.m_ai.addSeparator()
        self.m_ai.addAction(self.act_ai_settings)

        # Help Menu
        self.m_help = mb.addMenu(tr("menu_help"))
        self.act_guide = QAction(tr("act_guide"), self, triggered=self._show_quick_guide)
        self.act_check_updates = QAction(tr("act_check_updates"), self, triggered=self.action_check_updates)
        self.act_privacy = QAction(tr("act_privacy"), self, triggered=self._show_privacy_dialog)
        self.act_licenses = QAction(tr("act_licenses"), self, triggered=self._show_licenses_dialog)
        self.act_about = QAction(tr("act_about"), self, triggered=self._show_about)
        self.m_help.addAction(self.act_guide)
        self.m_help.addAction(self.act_check_updates)
        self.m_help.addSeparator()
        self.m_help.addAction(self.act_privacy)
        self.m_help.addAction(self.act_licenses)
        self.m_help.addSeparator()
        self.m_help.addAction(self.act_about)

    def _build_toolbars(self) -> None:
        # ---- Primary Toolbar (File, Undo/Redo, Navigation, Zoom, Search, Theme) ----
        self.main_tb = QToolBar("Thanh công cụ chính")
        self.main_tb.setMovable(False)
        self.main_tb.setIconSize(QSize(18, 18))
        self.main_tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.main_tb)

        def _add_tb_btn(text: str, tip: str, slot) -> QToolButton:
            btn = QToolButton(self.main_tb)
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.clicked.connect(slot)
            self.main_tb.addWidget(btn)
            return btn

        self.btn_tb_open = _add_tb_btn(tr("tb_open"), tr("act_open"), self.action_open_file)
        self.btn_tb_save = _add_tb_btn(tr("tb_save"), tr("act_save"), self.action_save)
        self.main_tb.addSeparator()
        self.main_tb.addAction(self.act_undo)
        self.main_tb.addAction(self.act_redo)
        self.main_tb.addSeparator()

        # Page navigation controls
        self.main_tb.addAction(self.act_prev_page)
        from PySide6.QtWidgets import QAbstractSpinBox

        self.spn_page = QSpinBox()
        self.spn_page.setMinimum(1)
        self.spn_page.setMaximum(1)
        self.spn_page.setFixedWidth(68)
        self.spn_page.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spn_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spn_page.valueChanged.connect(self._on_page_spin_changed)
        self.main_tb.addWidget(self.spn_page)

        self.lbl_total_pages = QLabel(" / 0  ")
        self.main_tb.addWidget(self.lbl_total_pages)
        self.main_tb.addAction(self.act_next_page)
        self.main_tb.addSeparator()

        # Zoom controls
        self.main_tb.addAction(self.act_zoom_out)
        self.btn_zoom_lbl = QToolButton()
        self.btn_zoom_lbl.setText("120%")
        self.btn_zoom_lbl.setToolTip("100% (Ctrl+0)")
        self.btn_zoom_lbl.clicked.connect(lambda: self.set_zoom(1.0))
        self.main_tb.addWidget(self.btn_zoom_lbl)
        self.main_tb.addAction(self.act_zoom_in)
        self.main_tb.addAction(self.act_fit_width)
        self.main_tb.addAction(self.act_fit_page)
        self.main_tb.addSeparator()

        self.btn_tb_find = _add_tb_btn(tr("tb_find"), tr("act_replace"), lambda: self._open_find(False))
        self.main_tb.addSeparator()
        self.main_tb.addAction(self.act_rot_left)
        self.main_tb.addAction(self.act_rot_right)

        self.rotate_menu = QMenu(self)
        self.rotate_menu.addAction(self.act_rot_right)
        self.rotate_menu.addAction(self.act_rot_left)
        self.rotate_menu.addAction(self.act_rot_180)
        self.rotate_menu.addSeparator()
        self.rotate_menu.addAction(self.act_rot_batch)
        self.rotate_menu.addSeparator()
        self.rotate_menu.addAction(self.act_auto_orient_page)
        self.rotate_menu.addAction(self.act_auto_orient_all)

        self.btn_tb_rotate = QToolButton(self.main_tb)
        self.btn_tb_rotate.setText(tr("tb_rotate"))
        self.btn_tb_rotate.setToolTip(tr("tip_rotate_menu"))
        self.btn_tb_rotate.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_tb_rotate.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_tb_rotate.setMenu(self.rotate_menu)
        self.main_tb.addWidget(self.btn_tb_rotate)

        # Spacer + Language VI/EN Pill + Dark/Light toggle on right
        spacer = QWidget()
        spacer.setStyleSheet("background: transparent;")
        spacer.setSizePolicy(spacer.sizePolicy().horizontalPolicy().Expanding, spacer.sizePolicy().verticalPolicy().Preferred)
        self.main_tb.addWidget(spacer)

        self.btn_tb_lang = _add_tb_btn("VI / EN", tr("act_lang_switch"), self.toggle_language)
        self.btn_tb_theme = _add_tb_btn(tr("tb_theme"), tr("act_dark_mode"), lambda: self.act_dark_mode.trigger())

        # ---- Second Row: Minimalist Tool Mode Bar ----
        self.addToolBarBreak(Qt.ToolBarArea.TopToolBarArea)
        self.mode_tb = QToolBar("Tools")
        self.mode_tb.setObjectName("ModeBar")
        self.mode_tb.setMovable(False)
        self.mode_tb.setIconSize(QSize(16, 16))
        self.mode_tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.mode_tb)

        self.mode_group = QActionGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_actions: dict[str, QAction] = {}

        mode_specs = [
            ("read", "mode_read", "tip_read", "read"),
            ("edit_line", "mode_edit_line", "tip_edit_line", "edit_line"),
            ("edit_block", "mode_edit_block", "tip_edit_block", "edit_block"),
            ("add_text", "mode_add_text", "tip_add_text", "add_text"),
            ("delete_text", "mode_delete_text", "tip_delete_text", "delete_text"),
            ("erase_region", "mode_erase_region", "tip_erase_region", "eraser"),
            ("sample_font", "mode_sample_font", "tip_sample_font", "eyedropper"),
        ]

        for mode_id, text_key, tip_key, icon_key in mode_specs:
            act = QAction(tr(text_key), self)
            act.setCheckable(True)
            act.setToolTip(tr(tip_key))
            act.setData((mode_id, icon_key, text_key, tip_key))
            act.triggered.connect(lambda _checked=False, m=mode_id: self.set_tool_mode(m))
            self.mode_group.addAction(act)
            self.mode_tb.addAction(act)
            self.mode_actions[mode_id] = act

        self.mode_actions["edit_line"].setChecked(True)
        self.btn_tb_insert_img = QToolButton(self.mode_tb)
        self.btn_tb_insert_img.setText(tr("mode_insert_image"))
        self.btn_tb_insert_img.setToolTip(tr("tip_insert_image"))
        self.btn_tb_insert_img.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_tb_insert_img.clicked.connect(self.action_insert_image)
        self.mode_tb.addWidget(self.btn_tb_insert_img)

        # Right side of Mode Bar: Vietnamese OCR, Export Word/Excel, AI Assistant
        mode_spacer = QWidget()
        mode_spacer.setStyleSheet("background: transparent;")
        mode_spacer.setSizePolicy(
            mode_spacer.sizePolicy().horizontalPolicy().Expanding,
            mode_spacer.sizePolicy().verticalPolicy().Preferred,
        )
        self.mode_tb.addWidget(mode_spacer)
        self.mode_tb.addSeparator()

        def _add_mode_right_btn(text: str, tip: str, slot) -> QToolButton:
            btn = QToolButton(self.mode_tb)
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.clicked.connect(slot)
            self.mode_tb.addWidget(btn)
            return btn

        self.btn_tb_ocr = _add_mode_right_btn(tr("tb_ocr"), tr("act_ocr"), self.action_run_ocr)
        self.btn_tb_export = _add_mode_right_btn(tr("tb_export"), tr("act_export_word"), lambda: self.action_open_export("docx"))
        self.btn_tb_ai = _add_mode_right_btn(tr("tb_ai"), tr("act_open_ai"), self.action_focus_ai_panel)
        self.btn_tb_settings = QToolButton(self.mode_tb)
        self.btn_tb_settings.setToolTip(tr("act_ai_settings"))
        self.btn_tb_settings.clicked.connect(self.action_ai_settings)
        self.mode_tb.addWidget(self.btn_tb_settings)

    def _connect_signals(self) -> None:
        # Canvas signals
        self.canvas.status_message.connect(self.lbl_status_main.setText)
        self.canvas.document_changed.connect(self._on_document_modified)
        self.canvas.zoom_requested.connect(self.set_zoom)
        self.canvas.page_step_requested.connect(lambda d: self.go_to_page(self.current_page + d))
        self.canvas.rotate_requested.connect(lambda d: self._rotate_page(self.current_page, d))
        self.canvas.edit_state_changed.connect(self.inspector.set_active_edit)
        self.canvas.tool_switch_requested.connect(self.set_tool_mode)

        # Inspector signals
        self.inspector.style_changed.connect(self.canvas.refresh_overlay_style_from_inspector)
        self.inspector.apply_requested.connect(self.canvas.commit_active_edit)
        self.inspector.delete_requested.connect(self.canvas.delete_active_edit)
        self.inspector.cancel_requested.connect(self.canvas.cancel_active_edit)
        self.inspector.ai_rewrite_requested.connect(self._run_inline_ai_rewrite)

        # AI Panel signals
        self.ai_panel.page_jump_requested.connect(self.go_to_page)
        self.ai_panel.settings_requested.connect(self.action_ai_settings)

        # Left sidebar signals
        self.left_sidebar.page_selected.connect(self.go_to_page)
        self.left_sidebar.rotate_page_requested.connect(self._rotate_page)
        self.left_sidebar.delete_page_requested.connect(self._delete_page)
        self.left_sidebar.duplicate_page_requested.connect(self._duplicate_page)
        self.left_sidebar.insert_blank_requested.connect(self._insert_blank_page)
        self.left_sidebar.export_png_requested.connect(self._export_page_png)

        # Find & Replace bar signals
        self.find_bar.find_changed.connect(self._on_find_query)
        self.find_bar.find_next.connect(lambda: self._step_search(1))
        self.find_bar.find_prev.connect(lambda: self._step_search(-1))
        self.find_bar.replace_one.connect(self._on_replace_one)
        self.find_bar.replace_all.connect(self._on_replace_all)
        self.find_bar.closed.connect(self._clear_search)

    def _apply_theme(self) -> None:
        self.setStyleSheet(get_stylesheet(self.dark_mode))
        ic_color = "#CBD5E1" if self.dark_mode else "#475569"
        checked_ic = "#DBEAFE" if self.dark_mode else "#1D4ED8"

        open_ic = make_svg_icon(ICONS["open"], ic_color)
        save_ic = make_svg_icon(ICONS["save"], ic_color)
        find_ic = make_svg_icon(ICONS["search"], ic_color)
        theme_ic = make_svg_icon(ICONS["sun" if self.dark_mode else "moon"], ic_color)
        globe_ic = make_svg_icon(ICONS["globe"], ic_color)

        self.act_open.setIcon(open_ic)
        self.btn_tb_open.setIcon(open_ic)
        self.act_save.setIcon(save_ic)
        self.btn_tb_save.setIcon(save_ic)
        self.act_undo.setIcon(make_svg_icon(ICONS["undo"], ic_color))
        self.act_redo.setIcon(make_svg_icon(ICONS["redo"], ic_color))
        self.act_prev_page.setIcon(make_svg_icon(ICONS["prev"], ic_color))
        self.act_next_page.setIcon(make_svg_icon(ICONS["next"], ic_color))
        self.act_zoom_in.setIcon(make_svg_icon(ICONS["zoom_in"], ic_color))
        self.act_zoom_out.setIcon(make_svg_icon(ICONS["zoom_out"], ic_color))
        self.act_fit_width.setIcon(make_svg_icon(ICONS["fit_width"], ic_color))
        self.act_fit_page.setIcon(make_svg_icon(ICONS["fit_page"], ic_color))
        self.act_find.setIcon(find_ic)
        self.btn_tb_find.setIcon(find_ic)
        rot_r_ic = make_svg_icon(ICONS["rotate_right"], ic_color)
        rot_l_ic = make_svg_icon(ICONS["rotate_left"], ic_color)
        rot_180_ic = make_svg_icon(ICONS["rotate_180"], ic_color)
        auto_or_ic = make_svg_icon(ICONS["auto_orient"], "#2563EB" if not self.dark_mode else "#60A5FA")
        self.act_rot_right.setIcon(rot_r_ic)
        self.act_rot_left.setIcon(rot_l_ic)
        self.act_rot_180.setIcon(rot_180_ic)
        self.act_rot_batch.setIcon(rot_r_ic)
        self.act_auto_orient_page.setIcon(auto_or_ic)
        self.act_auto_orient_all.setIcon(auto_or_ic)
        self.btn_tb_rotate.setIcon(auto_or_ic)
        self.act_dark_mode.setIcon(theme_ic)
        self.btn_tb_theme.setIcon(theme_ic)
        self.btn_tb_theme.setText(tr("tb_theme_light") if self.dark_mode else tr("tb_theme"))
        self.btn_tb_lang.setIcon(globe_ic)
        self.act_new.setIcon(make_svg_icon(ICONS["new_doc"], ic_color))
        ocr_ic = make_svg_icon(ICONS["ocr"], "#2563EB" if not self.dark_mode else "#60A5FA")
        exp_ic = make_svg_icon(ICONS["export"], ic_color)
        ai_ic = make_svg_icon(ICONS["ai"], "#7C3AED" if not self.dark_mode else "#A78BFA")
        set_ic = make_svg_icon(ICONS["settings"], ic_color)

        self.act_ocr.setIcon(ocr_ic)
        self.act_export_word.setIcon(exp_ic)
        self.act_export_excel.setIcon(exp_ic)
        self.act_open_ai_tab.setIcon(ai_ic)
        self.act_ai_settings.setIcon(set_ic)
        self.act_print.setIcon(make_svg_icon(ICONS["print"], ic_color))
        self.act_merge_pdf.setIcon(make_svg_icon(ICONS["merge"], ic_color))
        self.act_split_spread.setIcon(make_svg_icon(ICONS["split"], ic_color))
        img_ic = make_svg_icon(ICONS["image"], ic_color)
        self.act_insert_image.setIcon(img_ic)
        self.btn_tb_insert_img.setIcon(img_ic)
        self.btn_tb_ocr.setIcon(ocr_ic)
        self.btn_tb_export.setIcon(exp_ic)
        self.btn_tb_ai.setIcon(ai_ic)
        self.btn_tb_settings.setIcon(set_ic)

        for mode_id, act in self.mode_actions.items():
            _, icon_key, _, _ = act.data()
            c = checked_ic if act.isChecked() else ic_color
            act.setIcon(make_svg_icon(ICONS[icon_key], c))

    def _toggle_show_boxes(self, checked: bool) -> None:
        self.canvas.show_all_boxes = checked
        self.canvas.update()

    def toggle_language(self) -> None:
        new_lang = "en" if get_lang() == "vi" else "vi"
        set_lang(new_lang)
        self.settings.setValue("language", new_lang)
        self.retranslate_ui()
        self._apply_theme()

    def retranslate_ui(self) -> None:
        """Live-switch every visible UI label between Vietnamese and English without restart."""
        self.m_file.setTitle(tr("menu_file"))
        self.m_edit.setTitle(tr("menu_edit"))
        self.m_view.setTitle(tr("menu_view"))
        self.m_page.setTitle(tr("menu_page"))
        self.m_ai.setTitle(tr("menu_ai"))
        self.m_help.setTitle(tr("menu_help"))

        self.act_open.setText(tr("act_open"))
        self.act_new.setText(tr("act_new"))
        self.act_sample.setText(tr("act_sample"))
        self.act_save.setText(tr("act_save"))
        self.act_save_as.setText(tr("act_save_as"))
        self.act_export_word.setText(tr("act_export_word"))
        self.act_export_excel.setText(tr("act_export_excel"))
        self.act_export_png.setText(tr("act_export_png"))
        self.act_merge_pdf.setText(tr("act_merge_pdf"))
        self.act_extract_pages.setText(tr("act_extract_pages"))
        self.act_print.setText(tr("act_print"))
        self.act_exit.setText(tr("act_exit"))
        self.act_undo.setText(tr("act_undo"))
        self.act_redo.setText(tr("act_redo"))
        self.act_copy_sel.setText(tr("act_copy_sel"))
        self.act_copy_page.setText(tr("act_copy_page"))
        self.act_insert_image.setText(tr("act_insert_image"))
        self.btn_tb_insert_img.setText(tr("mode_insert_image"))
        self.btn_tb_insert_img.setToolTip(tr("tip_insert_image"))
        self.act_find.setText(tr("act_find"))
        self.act_replace.setText(tr("act_replace"))
        self.act_zoom_in.setText(tr("act_zoom_in"))
        self.act_zoom_out.setText(tr("act_zoom_out"))
        self.act_zoom_100.setText(tr("act_zoom_100"))
        self.act_fit_width.setText(tr("act_fit_width"))
        self.act_fit_page.setText(tr("act_fit_page"))
        self.act_show_boxes.setText(tr("act_show_boxes"))
        self.act_toggle_left.setText(tr("act_toggle_left"))
        self.act_toggle_right.setText(tr("act_toggle_right"))
        self.act_dark_mode.setText(tr("act_dark_mode"))
        self.act_lang.setText(tr("act_lang_switch"))
        self.act_prev_page.setText(tr("act_prev_page"))
        self.act_next_page.setText(tr("act_next_page"))
        self.act_rot_right.setText(tr("act_rot_right"))
        self.act_rot_left.setText(tr("act_rot_left"))
        self.act_rot_180.setText(tr("act_rot_180"))
        self.act_rot_batch.setText(tr("act_rot_batch"))
        self.act_auto_orient_page.setText(tr("act_auto_orient_page"))
        self.act_auto_orient_all.setText(tr("act_auto_orient_all"))
        self.btn_tb_rotate.setText(tr("tb_rotate"))
        self.btn_tb_rotate.setToolTip(tr("tip_rotate_menu"))
        self.act_dup_page.setText(tr("act_dup_page"))
        self.act_ins_blank.setText(tr("act_ins_blank"))
        self.act_split_spread.setText(tr("act_split_spread"))
        self.act_del_page.setText(tr("act_del_page"))
        self.act_ocr.setText(tr("act_ocr"))
        self.act_open_ai_tab.setText(tr("act_open_ai"))
        self.act_ai_settings.setText(tr("act_ai_settings"))
        self.act_guide.setText(tr("act_guide"))
        self.act_check_updates.setText(tr("act_check_updates"))
        self.act_privacy.setText(tr("act_privacy"))
        self.act_licenses.setText(tr("act_licenses"))
        self.act_about.setText(tr("act_about"))

        self.btn_tb_open.setText(tr("tb_open"))
        self.btn_tb_save.setText(tr("tb_save"))
        self.btn_tb_find.setText(tr("tb_find"))
        self.btn_tb_ocr.setText(tr("tb_ocr"))
        self.btn_tb_export.setText(tr("tb_export"))
        self.btn_tb_ai.setText(tr("tb_ai"))
        self.btn_tb_lang.setText("EN" if get_lang() == "en" else "VI")
        self.btn_tb_theme.setText(tr("tb_theme_light") if self.dark_mode else tr("tb_theme"))

        for _, act in self.mode_actions.items():
            _, _, text_key, tip_key = act.data()
            act.setText(tr(text_key))
            act.setToolTip(tr(tip_key))

        self.right_tabs.setTabText(0, tr("tab_props"))
        self.right_tabs.setTabText(1, tr("tab_ai"))
        self.lbl_welcome_sub.setText(tr("welcome_sub"))
        self.btn_welcome_open.setText(tr("welcome_open"))
        self.btn_welcome_sample.setText(tr("welcome_sample"))
        self.btn_welcome_blank.setText(tr("welcome_blank"))
        self.lbl_drop_hint.setText(tr("welcome_drop"))
        self.lbl_recent.setText(tr("welcome_recent"))

        self.left_sidebar.retranslate_ui()
        self.inspector.retranslate_ui()
        self.ai_panel.retranslate_ui()
        self.find_bar.retranslate_ui()
        self._refresh_recent_files_ui()
        self._update_window_title()
        if self.model.is_open:
            self._refresh_page_info_label()
        else:
            self.lbl_status_main.setText(tr("ready_status"))

    def toggle_dark_mode(self, checked: bool) -> None:
        self.dark_mode = checked
        self.settings.setValue("dark_mode", self.dark_mode)
        self._apply_theme()

    # ------------------------------------------------------------------
    # Tool Mode Switching
    # ------------------------------------------------------------------
    def set_tool_mode(self, mode: str) -> None:
        if mode in self.mode_actions:
            self.mode_actions[mode].setChecked(True)
        self.canvas.set_tool_mode(mode)
        self.inspector.set_tool_mode(mode)
        self._apply_theme()  # refresh white/dark icon tint on checked mode button

    # ------------------------------------------------------------------
    # Document Open / Save / Close
    # ------------------------------------------------------------------
    def _confirm_discard_unsaved(self) -> bool:
        if not self.model.is_open or not self.model.is_modified:
            return True
        ans = QMessageBox.question(
            self,
            tr("unsaved_title"),
            tr("unsaved_body", name=self.model.display_title.rstrip("*")),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if ans == QMessageBox.StandardButton.Save:
            return self.action_save()
        if ans == QMessageBox.StandardButton.Discard:
            return True
        return False

    def action_open_file(self) -> None:
        if not self._confirm_discard_unsaved():
            return
        last_dir = str(self.settings.value("last_dir", str(Path.home())))
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp PDF cần đọc / chỉnh sửa",
            last_dir,
            "Tệp PDF (*.pdf);;Tất cả tệp (*.*)",
        )
        if path:
            self.open_pdf_path(path)

    def open_pdf_path(self, path: str) -> None:
        ok, msg = self.model.open_file(path)
        if not ok and msg == "NEED_PASSWORD":
            pwd, accepted = QInputDialog.getText(
                self,
                "Tệp PDF có mật khẩu",
                "Nhập mật khẩu để mở tệp PDF:",
                QLineEdit.EchoMode.Password,
            )
            if not accepted:
                return
            ok, msg = self.model.open_file(path, password=pwd)

        if not ok:
            QMessageBox.critical(self, "Không thể mở PDF", msg)
            return

        self.settings.setValue("last_dir", str(Path(path).parent))
        self._add_recent_file(path)
        self._enter_workspace()
        if msg.startswith("RECOVERED:"):
            rec_n = int(msg.split(":", 1)[1] or self.model.page_count)
            self.lbl_status_main.setText(tr("pdf_recovered_status", n=rec_n))
            QMessageBox.information(self, tr("pdf_recovered_title"), tr("pdf_recovered_body", n=rec_n))
        else:
            self.lbl_status_main.setText(f"Đã mở: {path} ({self.model.page_count} trang)")

    def open_sample_demo(self) -> None:
        if not self._confirm_discard_unsaved():
            return
        data = generate_sample_pdf_bytes()
        ok, msg = self.model.open_bytes(data, virtual_name=None)
        if not ok:
            QMessageBox.critical(self, "Lỗi", msg)
            return
        self._enter_workspace()
        self.set_tool_mode("edit_line")
        self.lbl_status_main.setText(
            "Đã mở tài liệu mẫu tiếng Việt! Hãy nhấp vào bất kỳ dòng chữ nào để sửa hoặc viết thêm giữ nguyên font."
        )

    def action_new_blank(self) -> None:
        if not self._confirm_discard_unsaved():
            return
        self.model.new_blank_document()
        self._enter_workspace()
        self.set_tool_mode("add_text")
        self.lbl_status_main.setText("Đã tạo tài liệu PDF A4 trắng mới — Nhấp vào trang để thêm chữ.")

    def _enter_workspace(self) -> None:
        self.root_stack.setCurrentIndex(1)
        self.current_page = 0
        self._search_hits.clear()
        self._search_idx = -1
        self.find_bar.set_match_status(0, 0)
        self.left_sidebar.rebuild_thumbnails(0)
        self.left_sidebar.rebuild_toc()
        self.inspector.clear_detected_font()
        self.ai_panel.clear_chat()
        self.go_to_page(0)
        self.fit_width()
        self._update_window_title()
        self._update_controls_enabled()

    def action_save(self) -> bool:
        if not self.model.is_open:
            return False
        self.canvas.commit_active_edit()
        if self.model.file_path is None:
            return self.action_save_as()
        ok, msg = self.model.save()
        if not ok:
            QMessageBox.critical(self, "Lỗi khi lưu", msg)
            return False
        self._update_window_title()
        self.lbl_status_main.setText(msg)
        return True

    def action_save_as(self) -> bool:
        if not self.model.is_open:
            return False
        self.canvas.commit_active_edit()
        default_path = str(self.model.file_path) if self.model.file_path else str(Path.home() / "Tai_lieu_da_sua.pdf")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu tệp PDF thành...",
            default_path,
            "Tệp PDF (*.pdf)",
        )
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        ok, msg = self.model.save(path)
        if not ok:
            QMessageBox.critical(self, "Lỗi khi lưu", msg)
            return False
        self._add_recent_file(path)
        self._update_window_title()
        self.lbl_status_main.setText(msg)
        return True

    # ------------------------------------------------------------------
    # Navigation & Zoom
    # ------------------------------------------------------------------
    def go_to_page(self, page_index: int) -> None:
        if not self.model.is_open:
            return
        clamped = max(0, min(self.model.page_count - 1, page_index))
        self.current_page = clamped
        self.canvas.load_page(clamped, self.current_zoom)
        self.left_sidebar.select_page(clamped)
        self.left_sidebar.refresh_page_fonts(clamped)

        self._updating_page_spin = True
        try:
            self.spn_page.setMaximum(max(1, self.model.page_count))
            self.spn_page.setValue(clamped + 1)
            self.lbl_total_pages.setText(f" / {self.model.page_count}  ")
        finally:
            self._updating_page_spin = False

        self._refresh_page_info_label()
        if self.model.is_scanned_page(clamped):
            self.lbl_status_main.setText(tr("scan_status"))
        self._update_controls_enabled()

    def _refresh_page_info_label(self) -> None:
        if not self.model.is_open:
            self.lbl_page_info.setText("")
            return
        w_pt, h_pt = self.model.get_page_size(self.current_page)
        w_mm = w_pt * 25.4 / 72.0
        h_mm = h_pt * 25.4 / 72.0
        is_scan = self.model.is_scanned_page(self.current_page)
        p_word = "Page" if get_lang() == "en" else "Trang"
        scan_note = (" • Scan" if get_lang() == "en" else " • Ảnh scan") if is_scan else ""
        self.lbl_page_info.setText(
            f"{p_word} {self.current_page + 1}/{self.model.page_count} ({w_mm:.0f}×{h_mm:.0f} mm){scan_note}  "
        )

    def _on_page_spin_changed(self, value: int) -> None:
        if not self._updating_page_spin:
            self.go_to_page(value - 1)

    def set_zoom(self, zoom: float) -> None:
        if not self.model.is_open:
            return
        self.current_zoom = max(0.15, min(10.0, zoom))
        self.canvas.set_zoom(self.current_zoom)
        pct = f"{int(round(self.current_zoom * 100))}%"
        self.btn_zoom_lbl.setText(pct)
        self.lbl_zoom_info.setText(pct)

    def fit_width(self) -> None:
        if not self.model.is_open:
            return
        w_pt, _ = self.model.get_page_size(self.current_page)
        avail = max(320, self.scroll_area.viewport().width() - 72)
        self.set_zoom(avail / max(w_pt, 1.0))

    def fit_page(self) -> None:
        if not self.model.is_open:
            return
        w_pt, h_pt = self.model.get_page_size(self.current_page)
        avail_w = max(320, self.scroll_area.viewport().width() - 72)
        avail_h = max(320, self.scroll_area.viewport().height() - 68)
        self.set_zoom(min(avail_w / max(w_pt, 1.0), avail_h / max(h_pt, 1.0)))

    # ------------------------------------------------------------------
    # Undo / Redo & Modification Callbacks
    # ------------------------------------------------------------------
    def _on_document_modified(self) -> None:
        self.left_sidebar.refresh_single_thumbnail(self.current_page)
        self.left_sidebar.refresh_page_fonts(self.current_page)
        self._update_window_title()
        self._update_controls_enabled()
        if self.find_bar.isVisible() and self.find_bar.txt_find.text():
            self._on_find_query(self.find_bar.txt_find.text(), self.find_bar.chk_case.isChecked())

    def action_undo(self) -> None:
        if not self.model.can_undo:
            return
        self.canvas.cancel_active_edit()
        if self.model.undo():
            self.current_page = min(self.current_page, max(0, self.model.page_count - 1))
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self.go_to_page(self.current_page)
            self._update_window_title()
            self._update_controls_enabled()
            self.lbl_status_main.setText("Đã hoàn tác thao tác vừa rồi.")

    def action_redo(self) -> None:
        if not self.model.can_redo:
            return
        self.canvas.cancel_active_edit()
        if self.model.redo():
            self.current_page = min(self.current_page, max(0, self.model.page_count - 1))
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self.go_to_page(self.current_page)
            self._update_window_title()
            self._update_controls_enabled()
            self.lbl_status_main.setText("Đã làm lại thao tác.")

    # ------------------------------------------------------------------
    # Find & Replace (Preserving Original Fonts)
    # ------------------------------------------------------------------
    def _open_find(self, show_replace: bool) -> None:
        if not self.model.is_open:
            return
        self.find_bar.open_find(show_replace=show_replace)

    def _on_find_query(self, query: str, case_sensitive: bool) -> None:
        self._search_hits = self.model.search_text(query, case_sensitive=case_sensitive)
        if not self._search_hits:
            self._search_idx = -1
            self.find_bar.set_match_status(0, 0)
            self.canvas.set_search_hits([], -1)
            return
        # Prefer first hit on current page, otherwise hit 0
        idx = next((i for i, h in enumerate(self._search_hits) if h.page_index == self.current_page), 0)
        self._focus_search_hit(idx)

    def _step_search(self, delta: int) -> None:
        if not self._search_hits:
            return
        nxt = (self._search_idx + delta) % len(self._search_hits)
        self._focus_search_hit(nxt)

    def _focus_search_hit(self, idx: int) -> None:
        self._search_idx = idx
        hit = self._search_hits[idx]
        if hit.page_index != self.current_page:
            self.go_to_page(hit.page_index)
        self.find_bar.set_match_status(idx + 1, len(self._search_hits))
        self.canvas.set_search_hits(self._search_hits, idx)

    def _clear_search(self) -> None:
        self._search_hits.clear()
        self._search_idx = -1
        self.canvas.set_search_hits([], -1)

    def _on_replace_one(self, find_txt: str, replace_txt: str, case_sensitive: bool) -> None:
        if not self._search_hits or not (0 <= self._search_idx < len(self._search_hits)):
            return
        hit = self._search_hits[self._search_idx]
        res = self.model.replace_in_run(
            hit.page_index, hit.run, find_txt, replace_txt, case_sensitive=case_sensitive
        )
        if res.success:
            self.canvas.render_page()
            self._on_document_modified()
            self.lbl_status_main.setText(f"Đã thay thế 1 mục — {res.message}")

    def _on_replace_all(self, find_txt: str, replace_txt: str, case_sensitive: bool, page_only: bool) -> None:
        if not find_txt:
            return
        p_idx = self.current_page if page_only else None
        runs_cnt, reps_cnt = self.model.replace_all(
            find_txt, replace_txt, case_sensitive=case_sensitive, page_index=p_idx
        )
        if reps_cnt == 0:
            QMessageBox.information(self, "Tìm & Thay thế", f"Không tìm thấy '{find_txt}'.")
            return
        self.left_sidebar.rebuild_thumbnails(self.current_page)
        self.canvas.render_page()
        self._on_document_modified()
        self.lbl_status_main.setText(
            f"Đã thay thế {reps_cnt} vị trí ({runs_cnt} dòng) và tự động giữ nguyên font gốc!"
        )

    # ------------------------------------------------------------------
    # Page Operations
    # ------------------------------------------------------------------
    def _rotate_page(self, page_index: int, delta_deg: int) -> None:
        self.canvas.commit_active_edit()
        if self.model.rotate_page(page_index, delta_deg):
            self.left_sidebar.refresh_single_thumbnail(page_index)
            if page_index == self.current_page:
                self.go_to_page(page_index)
            self._update_window_title()
            self._update_controls_enabled()
            self.lbl_status_main.setText(tr("rot_done_status", n=1, deg=delta_deg))

    def action_rotate_batch(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        dlg = _RotateBatchDialog(self.model.page_count, self.current_page, self)
        if not dlg.exec():
            return
        pages = dlg.selected_pages()
        if not pages:
            QMessageBox.warning(self, tr("rot_batch_title"), "Khoảng trang không hợp lệ.")
            return
        delta = dlg.selected_delta()
        cnt = self.model.rotate_pages(pages, delta)
        if cnt > 0:
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self.go_to_page(self.current_page)
            self._update_window_title()
            self._update_controls_enabled()
            self.lbl_status_main.setText(tr("rot_done_status", n=cnt, deg=delta))

    def action_auto_orient(self, all_pages: bool = False) -> None:
        if not self.model.is_open or self.model.doc is None:
            return
        if self._orient_thread is not None and self._orient_thread.isRunning():
            return
        self.canvas.commit_active_edit()
        pages = list(range(self.model.page_count)) if all_pages else [self.current_page]

        sub_doc = pymupdf.open()
        try:
            for pno in pages:
                sub_doc.insert_pdf(self.model.doc, from_page=pno, to_page=pno)
            pdf_bytes = sub_doc.tobytes()
        finally:
            sub_doc.close()

        prog = QProgressDialog(
            tr("auto_orient_busy", cur=1, total=len(pages)),
            tr("btn_cancel"),
            0,
            len(pages),
            self,
        )
        prog.setWindowTitle(tr("auto_orient_title"))
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)
        self._orient_progress = prog

        worker = _AutoOrientThread(pdf_bytes, pages, self.ocr_engine, self)
        self._orient_thread = worker
        prog.canceled.connect(worker.cancel)
        worker.progress.connect(self._on_auto_orient_progress)
        worker.done.connect(self._on_auto_orient_done)
        worker.start()

    def _on_auto_orient_progress(self, cur: int, total: int, msg: str) -> None:
        if self._orient_progress is not None:
            self._orient_progress.setMaximum(max(1, total))
            self._orient_progress.setValue(max(0, cur - 1))
            self._orient_progress.setLabelText(msg)

    def _on_auto_orient_done(self, ok: bool, rotations_obj: object, err_msg: str) -> None:
        if self._orient_progress is not None:
            self._orient_progress.close()
            self._orient_progress = None
        if not ok:
            if err_msg != "cancelled":
                QMessageBox.warning(self, tr("auto_orient_title"), err_msg)
            return
        rotations: Dict[int, int] = dict(rotations_obj or {}) if isinstance(rotations_obj, dict) else {}
        if not rotations:
            self.lbl_status_main.setText(tr("auto_orient_none"))
            QMessageBox.information(self, tr("auto_orient_title"), tr("auto_orient_none"))
            return
        cnt = self.model.apply_page_rotations_map(rotations)
        if cnt > 0:
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self.go_to_page(self.current_page)
            self._update_window_title()
            self._update_controls_enabled()
            msg = tr("auto_orient_done", n=cnt)
            self.lbl_status_main.setText(msg)
            QMessageBox.information(self, tr("auto_orient_title"), msg)

    def _delete_page(self, page_index: int) -> None:
        if self.model.page_count <= 1:
            QMessageBox.information(self, "Không thể xóa", "Tài liệu phải có ít nhất 1 trang.")
            return
        ans = QMessageBox.question(
            self,
            "Xóa trang?",
            f"Bạn có chắc muốn xóa Trang {page_index + 1} không?\n(Bạn vẫn có thể nhấn Ctrl+Z để hoàn tác)",
        )
        if ans == QMessageBox.StandardButton.Yes and self.model.delete_page(page_index):
            self.current_page = min(self.current_page, self.model.page_count - 1)
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self.go_to_page(self.current_page)
            self._update_window_title()
            self._update_controls_enabled()

    def _duplicate_page(self, page_index: int) -> None:
        if self.model.duplicate_page(page_index):
            self.left_sidebar.rebuild_thumbnails(page_index + 1)
            self.go_to_page(page_index + 1)
            self._update_window_title()
            self._update_controls_enabled()

    def _insert_blank_page(self, at_index: int) -> None:
        w, h = self.model.get_page_size(self.current_page)
        if self.model.insert_blank_page(at_index, width=w, height=h):
            self.left_sidebar.rebuild_thumbnails(at_index)
            self.go_to_page(at_index)
            self._update_window_title()
            self._update_controls_enabled()

    def _export_page_png(self, page_index: int) -> None:
        if not self.model.is_open:
            return
        default_name = f"Page_{page_index + 1}.png" if get_lang() == "en" else f"Trang_{page_index + 1}.png"
        path, _ = QFileDialog.getSaveFileName(self, tr("png_save_title"), default_name, "PNG (*.png)")
        if not path:
            return
        ok, msg = self.model.export_page_image(page_index, path, dpi=200)
        if ok:
            self.lbl_status_main.setText(msg)
        else:
            QMessageBox.critical(self, tr("png_save_err"), msg)

    # ------------------------------------------------------------------
    # OCR Tiếng Việt, AI Assistant, Inline AI Rewrite & Word/Excel Export
    # ------------------------------------------------------------------
    def action_ai_settings(self) -> None:
        dlg = AISettingsDialog(self.ai_engine.settings, self)
        if dlg.exec():
            self.ai_engine.reload_settings(dlg.result_settings)
            self.ai_panel.refresh_provider_badge()
            self.lbl_status_main.setText(tr("ai_saved_status", summary=self.ai_engine.active_provider_summary()))

    def action_focus_ai_panel(self) -> None:
        self.right_tabs.setVisible(True)
        self.act_toggle_right.setChecked(True)
        self.right_tabs.setCurrentWidget(self.ai_panel)
        self.ai_panel.txt_input.setFocus()

    def action_run_ocr(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        dlg = OCRDialog(self.model, self.current_page, self.ocr_engine, self.ai_engine, self)
        if dlg.exec() and dlg.applied_pages > 0:
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self.go_to_page(self.current_page)
            self._update_window_title()
            self._update_controls_enabled()
            self.set_tool_mode("edit_line")
            self.lbl_status_main.setText(tr("ocr_done_status", n=dlg.applied_pages))

    def action_open_export(self, default_fmt: str = "docx") -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        dlg = ExportDialog(
            self.model,
            self.current_page,
            self.ocr_engine,
            self.ai_engine,
            default_format=default_fmt,
            parent=self,
        )
        dlg.exec()

    def _run_inline_ai_rewrite(self, instruction: str) -> None:
        text = self.canvas.get_active_edit_text().strip()
        if not text:
            return
        if not self.ai_engine.is_configured():
            QMessageBox.information(self, tr("ai_cfg_needed_title"), tr("ai_cfg_needed_body"))
            self.action_ai_settings()
            return
        self.inspector.set_ai_rewrite_busy(True)
        self.lbl_status_main.setText(tr("ai_rewrite_busy"))
        self._rewrite_thread = _InlineRewriteThread(self.ai_engine, text, instruction, self)
        self._rewrite_thread.done.connect(self._on_inline_ai_rewrite_done)
        self._rewrite_thread.start()

    def _on_inline_ai_rewrite_done(self, ok: bool, result_or_err: str) -> None:
        self.inspector.set_ai_rewrite_busy(False)
        if not ok:
            QMessageBox.warning(self, tr("ai_rewrite_err"), result_or_err)
            self.lbl_status_main.setText(tr("ai_rewrite_fail"))
            return
        self.canvas.set_active_edit_text(result_or_err)
        self.lbl_status_main.setText(tr("ai_rewrite_done"))

    # ------------------------------------------------------------------
    # State Helpers, Recent Files, Drag & Drop, Dialogs
    # ------------------------------------------------------------------
    def _update_window_title(self) -> None:
        if self.model.is_open:
            self.setWindowTitle(f"{self.model.display_title} — {__app_name__} v{__version__}")
        else:
            self.setWindowTitle(f"{__app_name__} v{__version__} — {tr('app_tagline')}")

    def _update_controls_enabled(self) -> None:
        has_doc = self.model.is_open
        for act in (
            self.act_save,
            self.act_save_as,
            self.act_export_word,
            self.act_export_excel,
            self.act_export_png,
            self.act_merge_pdf,
            self.act_extract_pages,
            self.act_print,
            self.act_copy_sel,
            self.act_copy_page,
            self.act_insert_image,
            self.act_split_spread,
            self.act_ocr,
            self.act_find,
            self.act_replace,
            self.act_zoom_in,
            self.act_zoom_out,
            self.act_zoom_100,
            self.act_fit_width,
            self.act_fit_page,
            self.act_rot_right,
            self.act_rot_left,
            self.act_rot_180,
            self.act_rot_batch,
            self.act_auto_orient_page,
            self.act_auto_orient_all,
            self.act_dup_page,
            self.act_ins_blank,
        ):
            act.setEnabled(has_doc)
        self.act_del_page.setEnabled(has_doc and self.model.page_count > 1)
        self.act_prev_page.setEnabled(has_doc and self.current_page > 0)
        self.act_next_page.setEnabled(has_doc and self.current_page < self.model.page_count - 1)
        self.act_undo.setEnabled(has_doc and self.model.can_undo)
        self.act_redo.setEnabled(has_doc and self.model.can_redo)
        self.spn_page.setEnabled(has_doc)
        self.btn_zoom_lbl.setEnabled(has_doc)
        self.btn_tb_save.setEnabled(has_doc)
        self.btn_tb_find.setEnabled(has_doc)
        self.btn_tb_rotate.setEnabled(has_doc)
        self.btn_tb_ocr.setEnabled(has_doc)
        self.btn_tb_export.setEnabled(has_doc)
        self.btn_tb_insert_img.setEnabled(has_doc)

    def _add_recent_file(self, path: str) -> None:
        recents = self.settings.value("recent_files", [], type=list) or []
        norm = str(Path(path).resolve())
        recents = [r for r in recents if r != norm]
        recents.insert(0, norm)
        self.settings.setValue("recent_files", recents[:10])
        self._refresh_recent_files_ui()

    def _refresh_recent_files_ui(self) -> None:
        self.recent_list.clear()
        recents = self.settings.value("recent_files", [], type=list) or []
        shown = 0
        for r in recents:
            p = Path(r)
            if p.is_file():
                from PySide6.QtWidgets import QListWidgetItem

                it = QListWidgetItem(f"{p.name}   —   {p.parent}")
                it.setData(Qt.ItemDataRole.UserRole, str(p))
                self.recent_list.addItem(it)
                shown += 1
        if shown == 0:
            self.recent_list.addItem(f"({tr('welcome_no_recent')})")
            self.recent_list.item(0).setFlags(Qt.ItemFlag.NoItemFlags)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf"):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            fpath = url.toLocalFile()
            if fpath.lower().endswith(".pdf") and Path(fpath).is_file():
                if self._confirm_discard_unsaved():
                    self.open_pdf_path(fpath)
                return

    def closeEvent(self, event: QCloseEvent) -> None:
        self.canvas.commit_active_edit()
        if self._confirm_discard_unsaved():
            if self._orient_thread is not None and self._orient_thread.isRunning():
                self._orient_thread.cancel()
                self._orient_thread.wait(2000)
            self.model.close()
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # v2.3.0 Public Launch Features: Print, Merge/Split, Spread Split, Image/Sign, Copy, Updates
    # ------------------------------------------------------------------
    def action_copy_selected(self) -> None:
        if not self.model.is_open:
            return
        if self.canvas.copy_selected_text() == 0:
            self.canvas.copy_page_text()

    def action_copy_page_text(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.copy_page_text()

    def action_insert_image(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        title = "Select Image or PNG Signature" if get_lang() == "en" else "Chọn ảnh hoặc chữ ký PNG trong suốt"
        path, _ = QFileDialog.getOpenFileName(
            self, title, "", "Images (*.png *.jpg *.jpeg *.webp *.bmp);;All Files (*.*)"
        )
        if not path:
            return
        self.canvas.set_pending_image(path)

    def action_merge_pdfs(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        title = "Select PDF Files to Append" if get_lang() == "en" else "Chọn một hoặc nhiều tệp PDF để ghép thêm"
        paths, _ = QFileDialog.getOpenFileNames(self, title, "", "PDF (*.pdf)")
        if not paths:
            return
        ok, msg = self.model.merge_pdf_files(paths)
        if ok:
            self.left_sidebar.rebuild_thumbnails(self.current_page)
            self._update_window_title()
            self._refresh_page_info_label()
            self._update_controls_enabled()
            self.lbl_status_main.setText(msg)
        else:
            QMessageBox.warning(self, tr("act_merge_pdf"), msg)

    def action_extract_pages(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        from src.ui.ocr_dialog import parse_page_range

        prompt = (
            f"Enter page range to extract (1-{self.model.page_count}, e.g. 1-3, 5):"
            if get_lang() == "en"
            else f"Nhập khoảng trang cần tách (1-{self.model.page_count}, ví dụ: 1-3, 5):"
        )
        expr, ok = QInputDialog.getText(self, tr("act_extract_pages"), prompt, text=f"{self.current_page + 1}")
        if not ok or not expr.strip():
            return
        pages = parse_page_range(expr, self.model.page_count)
        if not pages:
            QMessageBox.warning(self, tr("act_extract_pages"), "Khoảng trang không hợp lệ.")
            return
        out_path, _ = QFileDialog.getSaveFileName(self, tr("act_extract_pages"), "extracted.pdf", "PDF (*.pdf)")
        if not out_path:
            return
        ok_s, msg = self.model.extract_pages_to_pdf(pages, out_path)
        if ok_s:
            self.lbl_status_main.setText(msg)
            QMessageBox.information(self, tr("act_extract_pages"), msg)
        else:
            QMessageBox.critical(self, tr("act_extract_pages"), msg)

    def action_split_spread(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        choices = (
            ["All landscape 2-page spreads in document", f"Current page only (Page {self.current_page + 1})"]
            if get_lang() == "en"
            else ["Tất cả trang đôi (khổ ngang) trong tài liệu", f"Chỉ trang hiện tại (Trang {self.current_page + 1})"]
        )
        choice, ok = QInputDialog.getItem(self, tr("act_split_spread"), tr("ocr_scope"), choices, 0, False)
        if not ok:
            return
        indices = None if choice == choices[0] else [self.current_page]
        cnt, msg = self.model.split_spread_pages(indices)
        if cnt > 0:
            self.left_sidebar.rebuild_thumbnails(0)
            self.go_to_page(min(self.current_page, self.model.page_count - 1))
            self._update_window_title()
            self._update_controls_enabled()
            self.lbl_status_main.setText(msg)
            QMessageBox.information(self, tr("act_split_spread"), msg)
        else:
            QMessageBox.information(self, tr("act_split_spread"), msg)

    def action_print(self) -> None:
        if not self.model.is_open:
            return
        self.canvas.commit_active_edit()
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dlg = QPrintDialog(printer, self)
        dlg.setMinMax(1, self.model.page_count)
        dlg.setFromTo(1, self.model.page_count)
        if not dlg.exec():
            return

        if dlg.printRange() == QPrintDialog.PrintRange.PageRange:
            start_p = max(0, dlg.fromPage() - 1)
            end_p = min(self.model.page_count - 1, dlg.toPage() - 1)
            pages = list(range(start_p, end_p + 1))
        elif dlg.printRange() == QPrintDialog.PrintRange.CurrentPage:
            pages = [self.current_page]
        else:
            pages = list(range(self.model.page_count))

        painter = QPainter()
        if not painter.begin(printer):
            QMessageBox.critical(self, tr("act_print"), "Không thể khởi tạo máy in.")
            return
        try:
            target_rect = painter.viewport()
            for idx, pno in enumerate(pages):
                if idx > 0:
                    printer.newPage()
                pix = self.model.render_page_pixmap(pno, zoom=3.0, alpha=False, max_side_px=3200)
                if pix is None:
                    continue
                img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
                scaled = img.scaled(
                    target_rect.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = (target_rect.width() - scaled.width()) // 2
                y = (target_rect.height() - scaled.height()) // 2
                painter.drawImage(x, y, scaled)
        finally:
            painter.end()
        self.lbl_status_main.setText(f"Đã gửi lệnh in {len(pages)} trang.")

    def action_check_updates(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        self.lbl_status_main.setText(tr("upd_checking"))
        status, latest, url = check_github_latest_release(__github_repo__, __version__)
        if status == "update":
            ans = QMessageBox.question(
                self,
                tr("dlg_update_title"),
                tr("upd_avail", latest=latest, cur=__version__) + f"\n\n{url}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                QDesktopServices.openUrl(QUrl(url))
        elif status == "latest":
            QMessageBox.information(self, tr("dlg_update_title"), tr("upd_latest", cur=__version__))
        else:
            QMessageBox.information(self, tr("dlg_update_title"), tr("upd_offline"))
        self.lbl_status_main.setText(tr("ready_status"))

    def _show_privacy_dialog(self) -> None:
        dlg = PrivacyDataDialog(self)
        dlg.data_cleared.connect(self._on_local_data_cleared)
        dlg.exec()

    def _on_local_data_cleared(self) -> None:
        from src.core.ai_engine import AISettings

        self.ai_engine.reload_settings(AISettings.load())
        self.ai_panel.refresh_provider_badge()
        self._refresh_recent_files_ui()
        self.lbl_status_main.setText(tr("cleared_data_msg"))

    def _show_licenses_dialog(self) -> None:
        dlg = LicensesDialog(self)
        dlg.exec()

    def _show_quick_guide(self) -> None:
        if get_lang() == "en":
            body = (
                f"<h3>Quick Guide — {__app_name__} v{__version__}</h3>"
                "<ul>"
                "<li><b>Font-Preserving Edit:</b> Choose <i>Edit Line</i> or <i>Edit Block</i>, click any text on the PDF to edit, append, or trigger <b>AI Rewrite Selection</b> while preserving the original font, size, color, and baseline.</li>"
                "<li><b>Vietnamese OCR (Scan → Searchable &amp; Editable):</b> Click <b>OCR (Ctrl+Shift+O)</b> to run Offline CPU VietOCR ONNX (with optional Red-Stamp filter) or Vision AI. After OCR, click directly on scanned text to edit seamlessly.</li>"
                "<li><b>AI Assistant (Optional):</b> Open the right <b>AI Assistant</b> tab (Google Gemini, OpenAI-compatible, or 100% Offline Ollama) for Q&amp;A with clickable page citations, summaries, and risk review.</li>"
                "<li><b>Export Word &amp; Excel:</b> Convert digital or scanned PDFs to editable <code>.docx</code> / <code>.doc</code> or extract tables to <code>.xlsx</code> / <code>.csv</code>.</li>"
                "<li><b>Privacy First:</b> All core features run locally with zero telemetry. Manage local cache &amp; API keys via <i>Help → Privacy Policy &amp; Local Data</i>.</li>"
                "</ul>"
            )
        else:
            body = (
                f"<h3>Các tính năng chính trong {__app_name__} v{__version__}</h3>"
                "<ul>"
                "<li><b>Sửa chữ / Viết thêm (Giữ font gốc):</b> Chọn <i>Sửa dòng</i> hoặc <i>Sửa đoạn</i>, nhấp vào chữ trên PDF để sửa, viết thêm hoặc bấm <b>AI Sửa đoạn này</b> mà vẫn giữ font, cỡ chữ, màu và đường chân chữ gốc.</li>"
                "<li><b>OCR Tiếng Việt (Scan → Sửa &amp; Tìm kiếm được):</b> Bấm <b>OCR (Ctrl+Shift+O)</b> — dùng VietOCR ONNX chạy Offline CPU (có tùy chọn <i>Khử dấu đỏ</i> cho công văn) hoặc Vision AI. Sau khi OCR, nhấp thẳng vào chữ trên trang scan để sửa trực tiếp.</li>"
                "<li><b>Trợ lý AI nâng cao (Tùy chọn):</b> Mở tab <b>Trợ lý AI</b> bên phải (Google Gemini, OpenAI/Tương thích hoặc Ollama Offline 100%) để hỏi đáp kèm trích dẫn nhảy trang <code>[Trang X]</code>, tóm tắt, rà soát hợp đồng.</li>"
                "<li><b>Xuất Word (.docx / .doc) &amp; Excel (.xlsx / .csv):</b> Chuyển PDF số hoặc PDF scan thành file Word soạn thảo được, hoặc trích xuất bảng biểu ra Excel chuẩn tiếng Việt.</li>"
                "<li><b>Quyền riêng tư:</b> Xử lý cục bộ, không thu thập dữ liệu theo dõi. Xem &amp; xóa dữ liệu cục bộ tại <i>Trợ giúp → Quyền riêng tư &amp; Dữ liệu cục bộ</i>.</li>"
                "</ul>"
            )
        QMessageBox.information(self, tr("dlg_guide_title", ver=__version__), body)

    def _show_about(self) -> None:
        if get_lang() == "en":
            body = (
                f"<b>{__app_name__} v{__version__}</b><br><br>"
                "Minimalist Bilingual Windows PDF Reader, Font-Preserving Editor, Offline Vietnamese OCR &amp; Optional AI Assistant.<br><br>"
                "• PDF Engine &amp; 4-Tier Font Preservation: PyMuPDF (AGPL-3.0) + fontTools (MIT)<br>"
                "• Offline Vietnamese OCR: RapidOCR PP-OCRv6 (Apache-2.0) + VietOCR W8 ONNX (MIT)<br>"
                "• Optional AI: Google Gemini (Interactions API), OpenAI-Compatible, Offline Ollama<br>"
                "• Export: Word (.docx / .doc), Excel (.xlsx), CSV (UTF-8 BOM)<br>"
                "• UI Framework: PySide6 / Qt6 (LGPL-3.0)<br><br>"
                "<i>Zero telemetry. See Help → Privacy Policy &amp; Open-Source Licenses for full legal notices.</i>"
            )
        else:
            body = (
                f"<b>{__app_name__} v{__version__}</b><br><br>"
                "Phần mềm tối giản song ngữ đọc &amp; chỉnh sửa PDF giữ nguyên font, OCR chuyên Tiếng Việt Offline và Trợ lý AI tùy chọn trên Windows.<br><br>"
                "• Lõi PDF &amp; Giữ Font 4 tầng: PyMuPDF (AGPL-3.0) + fontTools (MIT)<br>"
                "• OCR Tiếng Việt Offline + Hybrid: RapidOCR PP-OCRv6 (Apache-2.0) + VietOCR W8 ONNX (MIT)<br>"
                "• AI Đa nguồn (Tùy chọn): Google Gemini (Interactions API), OpenAI-Compatible, Ollama Offline<br>"
                "• Xuất tệp: Word (.docx / .doc), Excel (.xlsx), CSV (UTF-8 BOM)<br>"
                "• Giao diện: PySide6 / Qt6 (LGPL-3.0)<br><br>"
                "<i>Không thu thập dữ liệu theo dõi. Xem mục Trợ giúp → Quyền riêng tư &amp; Giấy phép mã nguồn mở để biết đầy đủ thông tin pháp lý.</i>"
            )
        QMessageBox.about(self, tr("dlg_about_title", app=__app_name__), body)
