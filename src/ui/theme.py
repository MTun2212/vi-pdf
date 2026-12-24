"""Minimalist Light/Dark QSS themes and crisp inline SVG icon builder for PDF Studio."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


def make_svg_icon(paths_svg: str, color: str = "#1F2937", size: int = 18) -> QIcon:
    """Render crisp stroke-based vector SVG markup into a high-DPI QIcon."""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" '
        f'stroke-linecap="round" stroke-linejoin="round">{paths_svg}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return QIcon(pm)


ICONS = {
    "open": '<path d="M5 19a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v1"/><path d="M3 17l2.5-7h15.5l-2.5 7z"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/>',
    "undo": '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
    "redo": '<path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6 2.3l3 2.7"/>',
    "zoom_in": '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "zoom_out": '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "fit_width": '<path d="M4 12h16"/><polyline points="8 8 4 12 8 16"/><polyline points="16 8 20 12 16 16"/><line x1="2" y1="4" x2="2" y2="20"/><line x1="22" y1="4" x2="22" y2="20"/>',
    "fit_page": '<rect x="5" y="3" width="14" height="18" rx="2"/><polyline points="9 8 12 5 15 8"/><polyline points="9 16 12 19 15 16"/>',
    "search": '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    "prev": '<polyline points="15 18 9 12 15 6"/>',
    "next": '<polyline points="9 18 15 12 9 6"/>',
    "read": '<path d="M18 11V6a2 2 0 0 0-2-2 2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2 2 2 0 0 0-2 2v2"/><path d="M10 10.5V6a2 2 0 0 0-2-2 2 2 0 0 0-2 2v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>',
    "edit_line": '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    "edit_block": '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="7" y1="9" x2="17" y2="9"/><line x1="7" y1="13" x2="17" y2="13"/><line x1="7" y1="17" x2="13" y2="17"/>',
    "add_text": '<polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/><line x1="12" y1="4" x2="12" y2="20"/><line x1="18" y1="15" x2="18" y2="21"/><line x1="15" y1="18" x2="21" y2="18"/>',
    "delete_text": '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
    "eraser": '<path d="m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21"/><path d="M22 21H7"/><path d="m5 11 9 9"/>',
    "eyedropper": '<path d="m2 22 1-1h3l9-9"/><path d="M3 21v-3l9-9"/><path d="m15 6 3.4-3.4a2.1 2.1 0 1 1 3 3L18 9l.4.4a2.1 2.1 0 1 1-3 3l-3.8-3.8a2.1 2.1 0 1 1 3-3l.4.4Z"/>',
    "rotate_right": '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>',
    "rotate_left": '<path d="M3 12a9 9 0 1 0 9-9c-2.52 0-4.93 1-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
    "rotate_180": '<polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>',
    "auto_orient": '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M12 8.5l.85 2 2 .85-2 .85-.85 2-.85-2-2-.85 2-.85.85-2z"/>',
    "moon": '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    "new_doc": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="12" y1="18" x2="12" y2="12"/><line x1="9" y1="15" x2="15" y2="15"/>',
    "ocr": '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><line x1="7" y1="10" x2="17" y2="10"/><line x1="7" y1="14" x2="14" y2="14"/>',
    "ai": '<path d="M12 3l1.8 4.2L18 9l-4.2 1.8L12 15l-1.8-4.2L6 9l4.2-1.8L12 3z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z"/>',
    "export": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><path d="M12 18v-6"/><path d="m9 15 3 3 3-3"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8"/><path d="M3.6 15h16.8"/><path d="M12 3a13 13 0 0 0 0 18"/><path d="M12 3a13 13 0 0 1 0 18"/>',
    "print": '<polyline points="6 9 6 2 18 2 18 9"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/>',
    "merge": '<path d="M8 6H5a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-3"/><path d="M12 2v12"/><polyline points="8 10 12 14 16 10"/>',
    "split": '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="12" y1="4" x2="12" y2="20" stroke-dasharray="2 2"/>',
}


def get_stylesheet(dark: bool = False) -> str:
    if not dark:
        return """
        QMainWindow, QWidget {
            font-family: "Segoe UI", "Tahoma", sans-serif;
            font-size: 13px;
            color: #1E293B;
        }
        QMainWindow { background-color: #F4F6F9; }
        QMenuBar {
            background-color: #FFFFFF;
            border-bottom: 1px solid #EAEEF4;
            padding: 2px 8px;
        }
        QMenuBar::item { padding: 4px 9px; border-radius: 5px; }
        QMenuBar::item:selected { background-color: #F1F5F9; color: #0F172A; }
        QMenu {
            background-color: #FFFFFF;
            border: 1px solid #DCE3EC;
            border-radius: 8px;
            padding: 4px;
        }
        QMenu::item { padding: 6px 22px 6px 12px; border-radius: 5px; }
        QMenu::item:selected { background-color: #EFF6FF; color: #1D4ED8; }
        QToolBar {
            background-color: #FFFFFF;
            border: none;
            border-bottom: 1px solid #EAEEF4;
            spacing: 3px;
            padding: 4px 10px;
        }
        QToolBar#ModeBar {
            background-color: #FAFBFC;
            border-bottom: 1px solid #E5EAF0;
            padding: 4px 10px;
            spacing: 4px;
        }
        QToolButton {
            background-color: transparent;
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 5px 8px;
            color: #475569;
            font-weight: 500;
        }
        QToolButton:hover {
            background-color: #F1F5F9;
            color: #0F172A;
        }
        QToolButton:pressed { background-color: #E2E8F0; }
        QToolButton:checked {
            background-color: #EFF6FF;
            color: #1D4ED8;
            border: 1px solid #BFDBFE;
            font-weight: 600;
        }
        QToolButton:disabled { color: #CBD5E1; }
        QPushButton {
            background-color: #FFFFFF;
            border: 1px solid #DCE3EC;
            border-radius: 7px;
            padding: 6px 12px;
            color: #1E293B;
            font-weight: 500;
        }
        QPushButton:hover { background-color: #F8FAFC; border-color: #CBD5E1; }
        QPushButton:pressed { background-color: #EEF2F7; }
        QPushButton:checked {
            background-color: #EFF6FF;
            border-color: #93C5FD;
            color: #1D4ED8;
            font-weight: 700;
        }
        QPushButton#PrimaryBtn {
            background-color: #2563EB;
            border-color: #2563EB;
            color: #FFFFFF;
            font-weight: 600;
        }
        QPushButton#PrimaryBtn:hover { background-color: #1D4ED8; }
        QPushButton#DangerBtn {
            background-color: #FFF5F5;
            border-color: #FECACA;
            color: #DC2626;
            font-weight: 600;
        }
        QPushButton#DangerBtn:hover { background-color: #FEE2E2; }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextBrowser {
            background-color: #FFFFFF;
            border: 1px solid #DCE3EC;
            border-radius: 7px;
            padding: 4px 8px;
            color: #0F172A;
        }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { min-height: 24px; }
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
            border: 1.5px solid #3B82F6;
        }
        QGroupBox {
            font-weight: 600;
            color: #475569;
            border: 1px solid #E5EAF0;
            border-radius: 9px;
            margin-top: 10px;
            padding: 10px 8px 8px 8px;
            background-color: #FFFFFF;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 5px;
            background-color: #FFFFFF;
        }
        QTabWidget::pane {
            border: none;
            border-top: 1px solid #E5EAF0;
            background-color: #FFFFFF;
        }
        QTabBar::tab {
            background-color: transparent;
            color: #64748B;
            padding: 8px 13px;
            border-bottom: 2px solid transparent;
            font-weight: 500;
        }
        QTabBar::tab:hover { color: #0F172A; }
        QTabBar::tab:selected {
            color: #2563EB;
            border-bottom: 2px solid #2563EB;
            font-weight: 600;
        }
        QListWidget, QTreeWidget {
            background-color: #FFFFFF;
            border: none;
            outline: none;
        }
        QListWidget::item {
            padding: 6px;
            border-radius: 7px;
            margin: 2px 4px;
        }
        QListWidget::item:selected {
            background-color: #EFF6FF;
            color: #1D4ED8;
            font-weight: 600;
        }
        QScrollArea { background-color: #ECEFF4; border: none; }
        QFrame#PanelSurface { background-color: #FFFFFF; border-left: 1px solid #E5EAF0; }
        QFrame#LeftSidebar { background-color: #FFFFFF; border-right: 1px solid #E5EAF0; }
        QFrame#FindBar { background-color: #FFFFFF; border-bottom: 1px solid #E2E8F0; }
        QFrame#SectionDivider { background-color: #EEF2F7; max-height: 1px; }
        QLabel#SectionTitle {
            color: #64748B;
            font-size: 11px;
            font-weight: 700;
            letter-spacing: 0.5px;
        }
        QStatusBar {
            background-color: #FFFFFF;
            border-top: 1px solid #E5EAF0;
            color: #64748B;
            font-size: 12px;
        }
        QLabel#BadgeGood {
            background-color: #ECFDF5;
            color: #047857;
            border: 1px solid #A7F3D0;
            border-radius: 7px;
            padding: 6px 8px;
            font-size: 12px;
            font-weight: 600;
        }
        QLabel#BadgeInfo {
            background-color: #F8FAFC;
            color: #334155;
            border: 1px solid #E2E8F0;
            border-radius: 7px;
            padding: 6px 8px;
            font-size: 12px;
            font-weight: 500;
        }
        QLabel#BadgeWarn {
            background-color: #FFFBEB;
            color: #B45309;
            border: 1px solid #FDE68A;
            border-radius: 7px;
            padding: 6px 8px;
            font-size: 12px;
            font-weight: 600;
        }
        QLabel#HintCard {
            background-color: #F8FAFC;
            color: #475569;
            border-radius: 7px;
            padding: 7px 9px;
            font-size: 12px;
        }
        QCheckBox { spacing: 7px; }
        QCheckBox::indicator {
            width: 15px; height: 15px;
            border-radius: 4px;
            border: 1.5px solid #CBD5E1;
            background-color: #FFFFFF;
        }
        QCheckBox::indicator:checked {
            background-color: #2563EB;
            border-color: #2563EB;
        }
        QFrame#WelcomeCard {
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 16px;
        }
        QLabel#WelcomeTitle {
            font-size: 28px;
            font-weight: 700;
            color: #0F172A;
            background: transparent;
        }
        QLabel#WelcomeSub {
            font-size: 13.5px;
            color: #64748B;
            background: transparent;
        }
        QLabel#DropHint {
            color: #64748B;
            font-size: 12px;
            border: 1.5px dashed #CBD5E1;
            border-radius: 10px;
            padding: 14px;
            background-color: #F8FAFC;
        }
        """
    else:
        return """
        QMainWindow, QWidget {
            font-family: "Segoe UI", "Tahoma", sans-serif;
            font-size: 13px;
            color: #E2E8F0;
            background-color: #0F172A;
        }
        QMenuBar {
            background-color: #111827;
            border-bottom: 1px solid #1F2937;
            padding: 2px 8px;
        }
        QMenuBar::item { padding: 4px 9px; border-radius: 5px; }
        QMenuBar::item:selected { background-color: #1F2937; color: #F8FAFC; }
        QMenu {
            background-color: #1E293B;
            border: 1px solid #334155;
            border-radius: 8px;
            padding: 4px;
        }
        QMenu::item { padding: 6px 22px 6px 12px; border-radius: 5px; }
        QMenu::item:selected { background-color: #334155; color: #93C5FD; }
        QToolBar {
            background-color: #111827;
            border: none;
            border-bottom: 1px solid #1F2937;
            spacing: 3px;
            padding: 4px 10px;
        }
        QToolBar#ModeBar {
            background-color: #0F172A;
            border-bottom: 1px solid #1F2937;
            padding: 4px 10px;
            spacing: 4px;
        }
        QToolButton {
            background-color: transparent;
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 5px 8px;
            color: #94A3B8;
            font-weight: 500;
        }
        QToolButton:hover { background-color: #1E293B; color: #F8FAFC; }
        QToolButton:checked {
            background-color: #1E3A8A;
            color: #DBEAFE;
            border: 1px solid #3B82F6;
            font-weight: 600;
        }
        QToolButton:disabled { color: #475569; }
        QPushButton {
            background-color: #1E293B;
            border: 1px solid #334155;
            border-radius: 7px;
            padding: 6px 12px;
            color: #E2E8F0;
            font-weight: 500;
        }
        QPushButton:hover { background-color: #334155; }
        QPushButton:checked {
            background-color: #1E3A8A;
            border-color: #60A5FA;
            color: #FFFFFF;
            font-weight: 700;
        }
        QPushButton#PrimaryBtn {
            background-color: #2563EB;
            border-color: #3B82F6;
            color: #FFFFFF;
            font-weight: 600;
        }
        QPushButton#PrimaryBtn:hover { background-color: #1D4ED8; }
        QPushButton#DangerBtn {
            background-color: #3F1114;
            border-color: #7F1D1D;
            color: #FCA5A5;
            font-weight: 600;
        }
        QPushButton#DangerBtn:hover { background-color: #7F1D1D; }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextBrowser {
            background-color: #0B1120;
            border: 1px solid #334155;
            border-radius: 7px;
            padding: 4px 8px;
            color: #F8FAFC;
        }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { min-height: 24px; }
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
            border: 1.5px solid #60A5FA;
        }
        QGroupBox {
            font-weight: 600;
            color: #94A3B8;
            border: 1px solid #1E293B;
            border-radius: 9px;
            margin-top: 10px;
            padding: 10px 8px 8px 8px;
            background-color: #111827;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 5px;
            background-color: #111827;
        }
        QTabWidget::pane {
            border: none;
            border-top: 1px solid #1F2937;
            background-color: #111827;
        }
        QTabBar::tab {
            background-color: transparent;
            color: #94A3B8;
            padding: 8px 13px;
            border-bottom: 2px solid transparent;
            font-weight: 500;
        }
        QTabBar::tab:selected {
            color: #60A5FA;
            border-bottom: 2px solid #60A5FA;
            font-weight: 600;
        }
        QListWidget, QTreeWidget { background-color: #111827; border: none; outline: none; }
        QListWidget::item { padding: 6px; border-radius: 7px; margin: 2px 4px; }
        QListWidget::item:selected { background-color: #1E3A8A; color: #DBEAFE; font-weight: 600; }
        QScrollArea { background-color: #080D18; border: none; }
        QFrame#PanelSurface { background-color: #111827; border-left: 1px solid #1F2937; }
        QFrame#LeftSidebar { background-color: #111827; border-right: 1px solid #1F2937; }
        QFrame#FindBar { background-color: #111827; border-bottom: 1px solid #1F2937; }
        QFrame#SectionDivider { background-color: #1E293B; max-height: 1px; }
        QLabel#SectionTitle {
            color: #64748B;
            font-size: 11px;
            font-weight: 700;
            letter-spacing: 0.5px;
        }
        QStatusBar {
            background-color: #111827;
            border-top: 1px solid #1F2937;
            color: #94A3B8;
            font-size: 12px;
        }
        QLabel#BadgeGood {
            background-color: #064E3B;
            color: #A7F3D0;
            border: 1px solid #059669;
            border-radius: 7px;
            padding: 6px 8px;
            font-size: 12px;
            font-weight: 600;
        }
        QLabel#BadgeInfo {
            background-color: #1E293B;
            color: #CBD5E1;
            border: 1px solid #334155;
            border-radius: 7px;
            padding: 6px 8px;
            font-size: 12px;
            font-weight: 500;
        }
        QLabel#BadgeWarn {
            background-color: #451A03;
            color: #FDE68A;
            border: 1px solid #B45309;
            border-radius: 7px;
            padding: 6px 8px;
            font-size: 12px;
            font-weight: 600;
        }
        QLabel#HintCard {
            background-color: #1E293B;
            color: #94A3B8;
            border-radius: 7px;
            padding: 7px 9px;
            font-size: 12px;
        }
        QCheckBox { spacing: 7px; }
        QCheckBox::indicator {
            width: 15px; height: 15px;
            border-radius: 4px;
            border: 1.5px solid #475569;
            background-color: #0B1120;
        }
        QCheckBox::indicator:checked {
            background-color: #3B82F6;
            border-color: #60A5FA;
        }
        QFrame#WelcomeCard {
            background-color: #111827;
            border: 1px solid #1F2937;
            border-radius: 16px;
        }
        QLabel#WelcomeTitle {
            font-size: 28px;
            font-weight: 700;
            color: #F8FAFC;
            background: transparent;
        }
        QLabel#WelcomeSub {
            font-size: 13.5px;
            color: #94A3B8;
            background: transparent;
        }
        QLabel#DropHint {
            color: #94A3B8;
            font-size: 12px;
            border: 1.5px dashed #334155;
            border-radius: 10px;
            padding: 14px;
            background-color: #0B1120;
        }
        """
