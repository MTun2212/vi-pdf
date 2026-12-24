"""Interactive High-DPI PDF Canvas with live inline font-matched text editing,
adding, deleting, region erasing, and font sampling."""

from __future__ import annotations

import hashlib
from typing import Dict, List, Optional, Tuple

import pymupdf
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.core.font_manager import ResolvedFont, parse_pdf_font_style
from src.core.pdf_document import PDFDocumentModel, SearchHit
from src.core.text_layout import TextRun, int_color_to_rgb
from src.ui.i18n import tr
from src.ui.inspector_panel import ActiveTextStyle, InspectorPanel

# Global cache of QFontDatabase family names loaded from raw font bytes (keyed by sha1)
_QT_FONT_FAMILY_CACHE: Dict[str, str] = {}


def qt_family_for_resolved(resolved: Optional[ResolvedFont], fallback: str = "Times New Roman") -> str:
    """Register resolved TTF/OTF bytes into Qt once so inline typing matches the PDF font visually."""
    if resolved is None:
        return fallback
    if resolved.font_buffer:
        digest = hashlib.sha1(resolved.font_buffer).hexdigest()
        if digest in _QT_FONT_FAMILY_CACHE:
            return _QT_FONT_FAMILY_CACHE[digest]
        font_id = QFontDatabase.addApplicationFontFromData(resolved.font_buffer)
        if font_id >= 0:
            fams = QFontDatabase.applicationFontFamilies(font_id)
            if fams:
                _QT_FONT_FAMILY_CACHE[digest] = fams[0]
                return fams[0]
    return resolved.family or fallback


class _EditorTextBox(QPlainTextEdit):
    """Customized QPlainTextEdit for seamless inline PDF text editing."""

    commit_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, single_line_enter_commits: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.single_line_enter_commits = single_line_enter_commits
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.document().setDocumentMargin(2.0)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if mods & Qt.KeyboardModifier.ControlModifier:
                self.commit_requested.emit()
                return
            if self.single_line_enter_commits and not (mods & Qt.KeyboardModifier.ShiftModifier):
                self.commit_requested.emit()
                return
        super().keyPressEvent(event)


class InlineEditOverlay(QWidget):
    """Floating inline text editor placed directly over the PDF page with drag handle & quick actions."""

    committed = Signal()
    cancelled = Signal()
    delete_clicked = Signal()
    moved = Signal(QPoint)

    def __init__(self, is_existing: bool, single_line_commit: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self.is_existing = is_existing
        self._dragging = False
        self._drag_start_global = QPoint()
        self._drag_start_pos = QPoint()
        self._min_box_w = 140
        self._min_box_h = 28
        self._max_box_w = 900
        self._wrap_enabled = False
        self._fixed_wrap_px = 0

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        # Compact floating control bar (also acts as drag handle)
        self.bar = QFrame()
        self.bar.setObjectName("InlineMiniBar")
        self.bar.setStyleSheet(
            """
            QFrame#InlineMiniBar {
                background-color: #1E293B;
                border-radius: 5px;
                padding: 1px 4px;
            }
            QLabel {
                color: #CBD5E1;
                font-size: 11px;
                background: transparent;
            }
            QPushButton {
                background-color: #334155;
                color: #F8FAFC;
                border: none;
                border-radius: 4px;
                padding: 2px 7px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #475569; }
            QPushButton#OkBtn { background-color: #2563EB; }
            QPushButton#OkBtn:hover { background-color: #1D4ED8; }
            QPushButton#DelBtn { background-color: #DC2626; }
            QPushButton#DelBtn:hover { background-color: #B91C1C; }
            """
        )
        bar_lay = QHBoxLayout(self.bar)
        bar_lay.setContentsMargins(6, 2, 5, 2)
        bar_lay.setSpacing(6)

        self.lbl_drag = QLabel(tr("mini_drag"))
        self.lbl_drag.setCursor(Qt.CursorShape.SizeAllCursor)
        bar_lay.addWidget(self.lbl_drag)

        self.btn_ok = QPushButton(tr("mini_save"))
        self.btn_ok.setObjectName("OkBtn")
        self.btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ok.clicked.connect(self.committed.emit)
        bar_lay.addWidget(self.btn_ok)

        if is_existing:
            self.btn_del = QPushButton(tr("mini_del"))
            self.btn_del.setObjectName("DelBtn")
            self.btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_del.clicked.connect(self.delete_clicked.emit)
            bar_lay.addWidget(self.btn_del)

        self.btn_cancel = QPushButton(tr("mini_cancel"))
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.cancelled.emit)
        bar_lay.addWidget(self.btn_cancel)

        self.bar.setFixedHeight(26)
        self.bar.setMinimumWidth(self.bar.sizeHint().width() + 6)
        self.bar.installEventFilter(self)
        self.lbl_drag.installEventFilter(self)
        layout.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignLeft)

        # Actual inline text editor box
        self.editor = _EditorTextBox(single_line_enter_commits=single_line_commit, parent=self)
        self.editor.commit_requested.connect(self.committed.emit)
        self.editor.cancel_requested.connect(self.cancelled.emit)
        self.editor.textChanged.connect(self.update_auto_size)
        layout.addWidget(self.editor)

        self.bar_height = 28

    def apply_visual_style(
        self,
        qt_family: str,
        pixel_size: float,
        bold: bool,
        italic: bool,
        color_rgb: Tuple[float, float, float],
        wrap: bool = False,
        fixed_wrap_px: int = 0,
    ) -> None:
        font = QFont(qt_family)
        font.setPixelSize(max(8, int(round(pixel_size))))
        font.setBold(bold)
        font.setItalic(italic)
        self.editor.setFont(font)

        r, g, b = (int(round(c * 255)) for c in color_rgb)
        self.editor.setStyleSheet(
            f"""
            QPlainTextEdit {{
                background-color: rgba(255, 253, 240, 240);
                color: rgb({r}, {g}, {b});
                border: 2px solid #2563EB;
                border-radius: 3px;
                padding: 0px 2px;
                selection-background-color: #BFDBFE;
                selection-color: #0F172A;
            }}
            """
        )
        self._wrap_enabled = wrap and fixed_wrap_px > 40
        self._fixed_wrap_px = fixed_wrap_px
        self.editor.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth if self._wrap_enabled else QPlainTextEdit.LineWrapMode.NoWrap
        )
        self.update_auto_size()

    def set_bounds_limits(self, min_w: int, min_h: int, max_w: int) -> None:
        self._min_box_w = max(80, min_w)
        self._min_box_h = max(24, min_h)
        self._max_box_w = max(220, max_w)
        self.update_auto_size()

    def text_box_top_left_in_parent(self) -> QPoint:
        """Return the top-left point of the text box itself in parent (page widget) coordinates."""
        return self.pos() + QPoint(0, self.bar_height)

    def place_text_box_at(self, top_left: QPoint) -> None:
        """Position the overlay so the text box starts at `top_left` (bar floats above it)."""
        y = max(0, top_left.y() - self.bar_height)
        x = max(0, top_left.x())
        self.move(x, y)

    def update_auto_size(self) -> None:
        fm = QFontMetricsF(self.editor.font())
        lines = self.editor.toPlainText().split("\n")
        if self._wrap_enabled and self._fixed_wrap_px > 40:
            box_w = max(self._min_box_w, min(self._max_box_w, self._fixed_wrap_px + 14))
            self.editor.setFixedWidth(int(box_w))
            self.editor.document().setTextWidth(box_w - 8)
            doc_h = self.editor.document().size().height()
            box_h = max(self._min_box_h, int(doc_h) + 12)
        else:
            longest = max((fm.horizontalAdvance(ln) for ln in lines), default=60.0)
            box_w = max(self._min_box_w, min(self._max_box_w, int(longest) + 34))
            line_h = max(fm.lineSpacing(), fm.height() * 1.25)
            box_h = max(self._min_box_h, int(len(lines) * line_h) + 12)
            self.editor.setFixedWidth(int(box_w))

        self.editor.setFixedHeight(int(box_h))
        total_w = max(int(box_w), self.bar.sizeHint().width() + 4)
        self.resize(total_w, self.bar_height + int(box_h) + 2)

    def eventFilter(self, obj, event) -> bool:
        if obj in (self.bar, self.lbl_drag):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._dragging = True
                self._drag_start_global = event.globalPosition().toPoint()
                self._drag_start_pos = self.pos()
                return True
            if event.type() == QEvent.Type.MouseMove and self._dragging:
                delta = event.globalPosition().toPoint() - self._drag_start_global
                new_pos = self._drag_start_pos + delta
                self.move(max(0, new_pos.x()), max(0, new_pos.y()))
                self.moved.emit(self.text_box_top_left_in_parent())
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and self._dragging:
                self._dragging = False
                return True
        return super().eventFilter(obj, event)


class PDFPageWidget(QWidget):
    """Renders a single PDF page with crisp HiDPI fidelity, interactive overlays, and inline editing."""

    status_message = Signal(str)
    document_changed = Signal()
    font_sampled = Signal(str, float, bool, bool, tuple, int)
    zoom_requested = Signal(float)
    page_step_requested = Signal(int)  # -1 prev page, +1 next page at scroll edges
    rotate_requested = Signal(int)  # +90, -90, 180
    edit_state_changed = Signal(bool, bool)  # (active, is_existing)
    tool_switch_requested = Signal(str)

    def __init__(
        self,
        model: PDFDocumentModel,
        inspector: InspectorPanel,
        scroll_area: QScrollArea,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.model = model
        self.inspector = inspector
        self.scroll_area = scroll_area

        self.page_index: int = 0
        self.zoom: float = 1.25
        self.tool_mode: str = "edit_line"
        self.show_all_boxes: bool = False  # Minimalist default: clean page, highlight on hover only!
        self._edge_scroll_accum: int = 0
        self.page_pixmap: Optional[QPixmap] = None
        self.page_size_pt: Tuple[float, float] = (595.0, 842.0)

        self.runs: List[TextRun] = []
        self.hover_run: Optional[TextRun] = None
        self.search_hits: List[SearchHit] = []
        self.active_hit_index: int = -1

        # Drag / Pan / Selection / Image placement state
        self._panning = False
        self._pan_start = QPoint()
        self._pan_scroll_h = 0
        self._pan_scroll_v = 0
        self._drag_box_start: Optional[QPointF] = None
        self._drag_box_curr: Optional[QPointF] = None
        self._selecting_text: bool = False
        self._selected_runs: List[TextRun] = []
        self._pending_image_path: Optional[str] = None

        # Active inline editing state
        self.overlay: Optional[InlineEditOverlay] = None
        self._editing_run: Optional[TextRun] = None
        self._editing_original_pos_px: Optional[QPoint] = None
        self._adding_pdf_pos: Optional[Tuple[float, float]] = None
        self._adding_wrap_pt: Optional[float] = None
        self._user_manually_sampled_font: bool = False

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # ------------------------------------------------------------------
    # Coordinate mapping (PDF points <-> Widget logical pixels)
    # ------------------------------------------------------------------
    def _pdf_to_px_pt(self, x_pt: float, y_pt: float) -> QPointF:
        return QPointF(x_pt * self.zoom, y_pt * self.zoom)

    def _px_to_pdf_pt(self, x_px: float, y_px: float) -> Tuple[float, float]:
        z = max(self.zoom, 0.1)
        return (x_px / z, y_px / z)

    def _pdf_rect_to_px(self, rect: Tuple[float, float, float, float]) -> QRectF:
        return QRectF(
            rect[0] * self.zoom,
            rect[1] * self.zoom,
            (rect[2] - rect[0]) * self.zoom,
            (rect[3] - rect[1]) * self.zoom,
        )

    # ------------------------------------------------------------------
    # Page loading & rendering
    # ------------------------------------------------------------------
    def set_tool_mode(self, mode: str) -> None:
        if self.overlay is not None:
            self.commit_active_edit()
        self.tool_mode = mode
        if mode != "add_text":
            self._user_manually_sampled_font = False
        self.hover_run = None
        self._drag_box_start = None
        self._drag_box_curr = None
        self._selecting_text = False
        if mode != "read":
            self._selected_runs = []
        if mode != "insert_image":
            self._pending_image_path = None
        self._refresh_runs()
        self._update_cursor()
        self.update()

    def set_pending_image(self, image_path: str) -> None:
        self._pending_image_path = image_path
        self.tool_mode = "insert_image"
        self._selected_runs = []
        self._update_cursor()
        self.status_message.emit(tr("hint_insert_image"))
        self.update()

    def _ordered_runs_text(self, runs: List[TextRun]) -> str:
        if not runs:
            return ""
        from src.core.viet_ocr import detect_two_column_split

        pw, ph = self.page_size_pt
        x_split = detect_two_column_split([r.bbox for r in runs], pw, ph)
        if x_split is not None:
            ordered = sorted(
                runs,
                key=lambda r: (
                    0 if (r.bbox[0] + r.bbox[2]) * 0.5 < x_split else 1,
                    round(r.origin[1] / 6.0),
                    r.bbox[0],
                ),
            )
        else:
            ordered = sorted(runs, key=lambda r: (round(r.origin[1] / 6.0), r.bbox[0]))
        return "\n".join(r.text for r in ordered if r.text.strip())

    def copy_selected_text(self) -> int:
        txt = self._ordered_runs_text(self._selected_runs)
        if not txt:
            return 0
        QApplication.clipboard().setText(txt)
        self.status_message.emit(tr("copied_chars", n=len(txt)))
        return len(txt)

    def copy_page_text(self) -> int:
        runs = self.model.get_text_runs(self.page_index, block_mode=False) if self.model.is_open else []
        txt = self._ordered_runs_text(runs)
        if not txt:
            self.status_message.emit(tr("no_text_copy"))
            return 0
        QApplication.clipboard().setText(txt)
        self.status_message.emit(tr("copied_chars", n=len(txt)))
        return len(txt)

    def _update_cursor(self) -> None:
        if self.tool_mode == "read":
            self.setCursor(Qt.CursorShape.IBeamCursor if self.hover_run else Qt.CursorShape.OpenHandCursor)
        elif self.tool_mode in ("edit_line", "edit_block"):
            self.setCursor(Qt.CursorShape.IBeamCursor if self.hover_run else Qt.CursorShape.ArrowCursor)
        elif self.tool_mode == "add_text":
            self.setCursor(Qt.CursorShape.IBeamCursor)
        elif self.tool_mode == "delete_text":
            self.setCursor(Qt.CursorShape.PointingHandCursor if self.hover_run else Qt.CursorShape.ArrowCursor)
        elif self.tool_mode in ("erase_region", "sample_font", "insert_image"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def load_page(self, page_index: int, zoom: Optional[float] = None) -> None:
        self.cancel_active_edit()
        self.page_index = page_index
        if zoom is not None:
            self.zoom = max(0.15, min(10.0, zoom))
        self.render_page()

    def set_zoom(self, zoom: float) -> None:
        was_editing = self.overlay is not None
        if was_editing:
            self.commit_active_edit()
        self.zoom = max(0.15, min(10.0, zoom))
        self.render_page()

    def set_search_hits(self, hits: List[SearchHit], active_index: int = -1) -> None:
        self.search_hits = hits
        self.active_hit_index = active_index
        self.update()

    def _refresh_runs(self) -> None:
        if not self.model.is_open:
            self.runs = []
            return
        block_mode = self.tool_mode == "edit_block"
        self.runs = self.model.get_text_runs(self.page_index, block_mode=block_mode)

    def render_page(self) -> None:
        if not self.model.is_open:
            self.page_pixmap = None
            self.runs = []
            self.resize(10, 10)
            self.update()
            return

        self.page_size_pt = self.model.get_page_size(self.page_index)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        render_scale = self.zoom * dpr
        pix = self.model.render_page_pixmap(self.page_index, zoom=render_scale, alpha=False, max_side_px=4096)
        if pix is not None:
            fmt = QImage.Format.Format_RGB888
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
            pm = QPixmap.fromImage(img)
            w_log = max(1, int(round(self.page_size_pt[0] * self.zoom)))
            h_log = max(1, int(round(self.page_size_pt[1] * self.zoom)))
            eff_dpr = pix.width / float(w_log)
            pm.setDevicePixelRatio(max(0.5, eff_dpr))
            self.page_pixmap = pm
            self.setFixedSize(w_log, h_log)
        self._refresh_runs()
        self.hover_run = None
        self.update()

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self.page_pixmap is None:
            return

        painter.drawPixmap(0, 0, self.page_pixmap)

        # 1. Search highlights for current page
        for idx, hit in enumerate(self.search_hits):
            if hit.page_index != self.page_index:
                continue
            r = self._pdf_rect_to_px((hit.rect.x0, hit.rect.y0, hit.rect.x1, hit.rect.y1))
            if idx == self.active_hit_index:
                painter.fillRect(r, QColor(249, 115, 22, 95))
                painter.setPen(QPen(QColor(234, 88, 12), 2))
                painter.drawRect(r)
            else:
                painter.fillRect(r, QColor(250, 204, 21, 90))

        # 1b. Read-mode selected text runs highlight
        if self._selected_runs:
            for srun in self._selected_runs:
                sr = self._pdf_rect_to_px(srun.bbox).adjusted(-1, -1, 1, 1)
                painter.fillRect(sr, QColor(59, 130, 246, 70))

        # 2. Optional outlines (minimalist default OFF — clean page, hover illuminates target line!)
        if self.show_all_boxes and self.tool_mode in ("edit_line", "edit_block", "delete_text", "sample_font"):
            subtle_pen = QPen(QColor(148, 163, 184, 75), 1, Qt.PenStyle.DotLine)
            painter.setPen(subtle_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for run in self.runs:
                if self._editing_run and run.run_id == self._editing_run.run_id:
                    continue
                painter.drawRect(self._pdf_rect_to_px(run.bbox))

        # 3. Hover highlight
        if self.hover_run is not None and self.overlay is None:
            hr = self._pdf_rect_to_px(self.hover_run.bbox).adjusted(-2, -1, 2, 1)
            if self.tool_mode == "delete_text":
                painter.fillRect(hr, QColor(239, 68, 68, 55))
                painter.setPen(QPen(QColor(220, 38, 38), 1.8))
                painter.drawRoundedRect(hr, 3, 3)
            elif self.tool_mode == "sample_font":
                painter.fillRect(hr, QColor(139, 92, 246, 50))
                painter.setPen(QPen(QColor(124, 58, 237), 1.8))
                painter.drawRoundedRect(hr, 3, 3)
            elif self.tool_mode in ("edit_line", "edit_block"):
                painter.fillRect(hr, QColor(59, 130, 246, 40))
                painter.setPen(QPen(QColor(37, 99, 235), 1.6))
                painter.drawRoundedRect(hr, 3, 3)

        # 4. Rubber-band drag rectangle (Erase region, Add Text wrap box, Read selection, or Insert Image)
        if self._drag_box_start is not None and self._drag_box_curr is not None:
            drag_r = QRectF(self._drag_box_start, self._drag_box_curr).normalized()
            if self.tool_mode == "erase_region":
                painter.fillRect(drag_r, QColor(239, 68, 68, 45))
                painter.setPen(QPen(QColor(220, 38, 38), 2, Qt.PenStyle.DashLine))
                painter.drawRect(drag_r)
            elif self.tool_mode in ("add_text", "insert_image"):
                painter.fillRect(drag_r, QColor(37, 99, 235, 30))
                painter.setPen(QPen(QColor(37, 99, 235), 1.6, Qt.PenStyle.DashLine))
                painter.drawRect(drag_r)
            elif self.tool_mode == "read" and self._selecting_text:
                painter.fillRect(drag_r, QColor(59, 130, 246, 35))
                painter.setPen(QPen(QColor(37, 99, 235, 160), 1, Qt.PenStyle.DashLine))
                painter.drawRect(drag_r)

    # ------------------------------------------------------------------
    # Hit Testing
    # ------------------------------------------------------------------
    def _find_run_at(self, pos_px: QPointF) -> Optional[TextRun]:
        x_pt, y_pt = self._px_to_pdf_pt(pos_px.x(), pos_px.y())
        # First check exact hit (with small 2.5pt comfort margin), pick smallest area if overlapping
        hits: List[Tuple[float, TextRun]] = []
        pad = 2.5
        for run in self.runs:
            x0, y0, x1, y1 = run.bbox
            if (x0 - pad) <= x_pt <= (x1 + pad) and (y0 - pad) <= y_pt <= (y1 + pad):
                area = max(1.0, (x1 - x0) * (y1 - y0))
                hits.append((area, run))
        if not hits:
            return None
        hits.sort(key=lambda item: item[0])
        return hits[0][1]

    # ------------------------------------------------------------------
    # Mouse & Wheel Interaction
    # ------------------------------------------------------------------
    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            factor = 1.12 if delta > 0 else (1.0 / 1.12)
            self.zoom_requested.emit(self.zoom * factor)
            event.accept()
            return
        # Smooth edge page flip when user scrolls past top/bottom of current page
        vsb = self.scroll_area.verticalScrollBar()
        dy = event.angleDelta().y()
        if self.overlay is None and dy != 0:
            if dy < 0 and vsb.value() >= vsb.maximum():
                self._edge_scroll_accum += 1
                if self._edge_scroll_accum >= 2:
                    self._edge_scroll_accum = 0
                    self.page_step_requested.emit(1)
                    event.accept()
                    return
            elif dy > 0 and vsb.value() <= vsb.minimum():
                self._edge_scroll_accum -= 1
                if self._edge_scroll_accum <= -2:
                    self._edge_scroll_accum = 0
                    self.page_step_requested.emit(-1)
                    event.accept()
                    return
            else:
                self._edge_scroll_accum = 0
        event.ignore()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Copy) and self.overlay is None:
            if self._selected_runs:
                self.copy_selected_text()
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape and self._selected_runs:
            self._selected_runs = []
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:
        if not self.model.is_open or self.overlay is not None:
            return
        menu = QMenu(self)
        if self._selected_runs:
            act_cs = QAction(tr("act_copy_sel") + " (Ctrl+C)", self)
            act_cs.triggered.connect(self.copy_selected_text)
            menu.addAction(act_cs)
        act_cp = QAction(tr("act_copy_page"), self)
        act_cp.triggered.connect(self.copy_page_text)
        menu.addAction(act_cp)
        menu.addSeparator()
        act_rr = QAction(tr("act_rot_right"), self)
        act_rr.triggered.connect(lambda: self.rotate_requested.emit(90))
        menu.addAction(act_rr)
        act_rl = QAction(tr("act_rot_left"), self)
        act_rl.triggered.connect(lambda: self.rotate_requested.emit(-90))
        menu.addAction(act_rl)
        act_r180 = QAction(tr("act_rot_180"), self)
        act_r180.triggered.connect(lambda: self.rotate_requested.emit(180))
        menu.addAction(act_r180)
        menu.exec(event.globalPos())

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.model.is_open:
            return

        # Middle button -> always Pan
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_start = event.globalPosition().toPoint()
            self._pan_scroll_h = self.scroll_area.horizontalScrollBar().value()
            self._pan_scroll_v = self.scroll_area.verticalScrollBar().value()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        pos = event.position()

        # Read mode: drag over text -> select & copy; drag on empty margin -> smooth pan!
        if self.tool_mode == "read":
            hit_run = self._find_run_at(pos)
            if hit_run is not None or (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self._selecting_text = True
                self._drag_box_start = pos
                self._drag_box_curr = pos
                self._selected_runs = [hit_run] if hit_run is not None else []
                self.setFocus()
                self.update()
                event.accept()
                return
            self._selected_runs = []
            self._panning = True
            self._pan_start = event.globalPosition().toPoint()
            self._pan_scroll_h = self.scroll_area.horizontalScrollBar().value()
            self._pan_scroll_v = self.scroll_area.verticalScrollBar().value()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
            event.accept()
            return

        # If currently editing inline and user clicks outside the overlay -> commit first!
        if self.overlay is not None:
            self.commit_active_edit()
            # Re-evaluate click on the updated page in edit/delete/sample modes
            if self.tool_mode in ("add_text",):
                return

        if self.tool_mode in ("edit_line", "edit_block"):
            run = self._find_run_at(pos)
            if run is not None:
                self._start_edit_existing_run(run)
            else:
                self.status_message.emit(
                    "Không có chữ tại vị trí này. Muốn viết chữ ở khoảng trống, hãy chọn công cụ 'Thêm chữ mới'."
                )
        elif self.tool_mode == "delete_text":
            run = self._find_run_at(pos)
            if run is not None:
                self._delete_run_immediately(run)
        elif self.tool_mode == "sample_font":
            run = self._find_run_at(pos)
            if run is not None:
                self._sample_run_font(run)
        elif self.tool_mode in ("erase_region", "add_text", "insert_image"):
            self._drag_box_start = pos
            self._drag_box_curr = pos
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            delta = event.globalPosition().toPoint() - self._pan_start
            self.scroll_area.horizontalScrollBar().setValue(self._pan_scroll_h - delta.x())
            self.scroll_area.verticalScrollBar().setValue(self._pan_scroll_v - delta.y())
            event.accept()
            return

        pos = event.position()
        if self._drag_box_start is not None:
            self._drag_box_curr = pos
            if self.tool_mode == "read" and self._selecting_text:
                drag_r = QRectF(self._drag_box_start, self._drag_box_curr).normalized()
                self._selected_runs = [
                    r for r in self.runs if self._pdf_rect_to_px(r.bbox).intersects(drag_r)
                ]
            self.update()
            return

        if self.overlay is None and self.tool_mode in ("read", "edit_line", "edit_block", "delete_text", "sample_font"):
            hit = self._find_run_at(pos)
            if hit != self.hover_run:
                self.hover_run = hit
                self._update_cursor()
                if hit is not None and self.tool_mode != "read":
                    fam, bold, ital, _, _ = parse_pdf_font_style(hit.font_name, hit.flags)
                    style_tag = (" Đậm" if bold else "") + (" Nghiêng" if ital else "")
                    preview = hit.text.replace("\n", " ")[:48]
                    self.status_message.emit(
                        f"Font gốc: {fam}{style_tag} • {hit.font_size:.1f} pt  |  \"{preview}\""
                    )
                self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            self._panning = False
            self._update_cursor()
            event.accept()
            return

        if self._drag_box_start is not None and self._drag_box_curr is not None:
            start_pt = self._drag_box_start
            end_pt = event.position()
            self._drag_box_start = None
            self._drag_box_curr = None
            was_sel = self._selecting_text
            self._selecting_text = False
            self.update()

            rect_px = QRectF(start_pt, end_pt).normalized()
            if self.tool_mode == "read" and was_sel:
                if rect_px.width() >= 4 or rect_px.height() >= 4:
                    self._selected_runs = [
                        r for r in self.runs if self._pdf_rect_to_px(r.bbox).intersects(rect_px)
                    ]
                if self._selected_runs:
                    self.status_message.emit(
                        f"{len(self._selected_runs)} dòng đã chọn — nhấn Ctrl+C để sao chép."
                    )
                self.update()
                return

            if self.tool_mode == "insert_image" and self._pending_image_path:
                img_path = self._pending_image_path
                self._pending_image_path = None
                if rect_px.width() >= 18 and rect_px.height() >= 18:
                    x0, y0 = self._px_to_pdf_pt(rect_px.left(), rect_px.top())
                    x1, y1 = self._px_to_pdf_pt(rect_px.right(), rect_px.bottom())
                else:
                    # Single click: auto-place cleanly at ~150pt wide preserving aspect ratio
                    x0, y0 = self._px_to_pdf_pt(start_pt.x(), start_pt.y())
                    w_pt, h_pt = 150.0, 90.0
                    try:
                        from PIL import Image as _PILImage

                        with _PILImage.open(img_path) as im:
                            iw, ih = im.size
                            if iw > 0 and ih > 0:
                                w_pt = min(180.0, max(70.0, float(self.page_size_pt[0]) * 0.26))
                                h_pt = w_pt * (ih / iw)
                    except Exception:
                        pass
                    x1 = min(self.page_size_pt[0] - 8.0, x0 + w_pt)
                    y1 = min(self.page_size_pt[1] - 8.0, y0 + h_pt)
                ok, msg = self.model.insert_image_on_page(
                    self.page_index, pymupdf.Rect(x0, y0, x1, y1), img_path, keep_proportion=True
                )
                if ok:
                    self.render_page()
                    self.document_changed.emit()
                self.status_message.emit(msg)
                self.tool_switch_requested.emit("edit_line")
                return

            if self.tool_mode == "erase_region":
                if rect_px.width() >= 4 and rect_px.height() >= 4:
                    x0, y0 = self._px_to_pdf_pt(rect_px.left(), rect_px.top())
                    x1, y1 = self._px_to_pdf_pt(rect_px.right(), rect_px.bottom())
                    st = self.inspector.current_style()
                    ok = self.model.erase_region(
                        self.page_index,
                        pymupdf.Rect(x0, y0, x1, y1),
                        mode=st.erase_mode,
                        fill_rgb=st.erase_fill_rgb,
                    )
                    if ok:
                        self.render_page()
                        self.document_changed.emit()
                        self.status_message.emit("Đã tẩy vùng đã chọn (Ctrl+Z để hoàn tác).")
            elif self.tool_mode == "add_text":
                # If user dragged a wide box -> enable word wrap to that width; if simple click -> free width
                if rect_px.width() >= 45 and rect_px.height() >= 14:
                    x0, y0 = self._px_to_pdf_pt(rect_px.left(), rect_px.top())
                    w_pt = rect_px.width() / max(self.zoom, 0.1)
                    self._start_add_text_at(x0, y0, wrap_width_pt=w_pt)
                else:
                    x0, y0 = self._px_to_pdf_pt(start_pt.x(), start_pt.y())
                    self._start_add_text_at(x0, y0, wrap_width_pt=None)

    # ------------------------------------------------------------------
    # Editing Workflows
    # ------------------------------------------------------------------
    def _start_edit_existing_run(self, run: TextRun) -> None:
        self.cancel_active_edit()
        self._editing_run = run
        self._adding_pdf_pos = None

        resolved = self.model.preview_font_for_run(self.page_index, run, run.text)
        _, is_bold, is_italic, _, _ = parse_pdf_font_style(run.font_name, run.flags)
        display_size = float(run.font_size)
        # Clamp horizontally-stretched invisible OCR spans so GUI inspector & commit match true visual height!
        if run.is_ocr_layer and not run.is_block and abs(run.angle_deg) < 0.6:
            vis_h = float(run.bbox[3] - run.bbox[1])
            if vis_h > 4.0:
                display_size = min(display_size, max(4.2, round(vis_h * 0.94, 1)))
        display_color = (
            self.model.sample_ink_color(self.page_index, run.rect)
            if run.is_ocr_layer
            else run.color_rgb
        )
        self._editing_initial_style = (display_size, is_bold, is_italic, display_color)
        src_note = "lớp OCR ảnh scan — tự che nền cũ" if run.is_ocr_layer else "đoạn đang sửa"
        self.inspector.set_detected_font(
            pdf_font_name=run.font_name,
            resolved=resolved,
            font_size=display_size,
            color_rgb=display_color,
            bold=is_bold,
            italic=is_italic,
            flags=run.flags,
            wrap_default=run.is_block,
            source_note=src_note,
        )
        if display_size > 0 and run.line_height > 0:
            self.inspector._updating = True
            self.inspector.spn_spacing.setValue(max(0.9, min(3.0, round(run.line_height / display_size, 2))))
            self.inspector._updating = False

        single_line = not run.is_block
        ov = InlineEditOverlay(is_existing=True, single_line_commit=single_line, parent=self)
        ov.committed.connect(self.commit_active_edit)
        ov.cancelled.connect(self.cancel_active_edit)
        ov.delete_clicked.connect(self.delete_active_edit)

        rect_px = self._pdf_rect_to_px(run.bbox)
        top_left = QPoint(int(round(rect_px.left())) - 2, int(round(rect_px.top())) - 2)
        self._editing_original_pos_px = QPoint(top_left)
        max_w = max(240, self.width() - top_left.x() - 8)
        ov.set_bounds_limits(
            min_w=max(110, int(round(rect_px.width())) + 18),
            min_h=max(24, int(round(rect_px.height())) + 6),
            max_w=max_w,
        )
        ov.editor.setPlainText(run.text)

        qt_fam = qt_family_for_resolved(resolved)
        fixed_wrap = int(round(rect_px.width())) if run.is_block else 0
        ov.apply_visual_style(
            qt_family=qt_fam,
            pixel_size=display_size * self.zoom,
            bold=is_bold,
            italic=is_italic,
            color_rgb=display_color,
            wrap=run.is_block,
            fixed_wrap_px=fixed_wrap,
        )
        ov.place_text_box_at(top_left)
        ov.show()
        ov.editor.setFocus()
        # Move cursor to END so user can immediately type/append extra content!
        cursor = ov.editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        ov.editor.setTextCursor(cursor)

        self.overlay = ov
        self.edit_state_changed.emit(True, True)
        self.status_message.emit(
            f"Đang sửa chữ ({resolved.match_label}) — gõ tiếp để viết thêm, Enter/Ctrl+Enter để lưu."
        )
        self.update()

    def _start_add_text_at(self, x_pt: float, y_pt: float, wrap_width_pt: Optional[float] = None) -> None:
        self.cancel_active_edit()
        self._editing_run = None
        self._adding_pdf_pos = (x_pt, y_pt)
        self._adding_wrap_pt = wrap_width_pt

        # Auto-sample nearest font on the page if user hasn't explicitly eyedropped a font
        if not self._user_manually_sampled_font:
            sampled = self.model.sample_style_near(self.page_index, x_pt, y_pt)
            if sampled is not None:
                _, s_bold, s_ital, _, _ = parse_pdf_font_style(sampled.font_name, sampled.flags)
                resolved = self.model.font_manager.resolve_for_span(
                    pdf_font_name=sampled.font_name,
                    flags=sampled.flags,
                    text="Tiếng Việt",
                    doc=self.model.doc,
                    page=self.model.get_page(self.page_index),
                    prefer_embedded=True,
                )
                self.inspector.set_detected_font(
                    pdf_font_name=sampled.font_name,
                    resolved=resolved,
                    font_size=sampled.font_size,
                    color_rgb=int_color_to_rgb(sampled.color_int),
                    bold=s_bold,
                    italic=s_ital,
                    flags=sampled.flags,
                    wrap_default=wrap_width_pt is not None,
                    source_note=sampled.source_desc,
                )
                self.status_message.emit(
                    f"Tự động lấy font {sampled.source_desc}: {resolved.display_name} {sampled.font_size:.1f} pt"
                )

        st = self.inspector.current_style()
        ov = InlineEditOverlay(is_existing=False, single_line_commit=False, parent=self)
        ov.committed.connect(self.commit_active_edit)
        ov.cancelled.connect(self.cancel_active_edit)

        pos_px = self._pdf_to_px_pt(x_pt, y_pt)
        top_left = QPoint(int(round(pos_px.x())), max(28, int(round(pos_px.y() - st.font_size * 0.4 * self.zoom))))
        self._editing_original_pos_px = QPoint(top_left)
        max_w = max(240, self.width() - top_left.x() - 10)
        init_w = int(round(wrap_width_pt * self.zoom)) if wrap_width_pt else 200
        ov.set_bounds_limits(min_w=max(160, init_w), min_h=max(28, int(st.font_size * self.zoom * 1.4)), max_w=max_w)
        ov.editor.setPlaceholderText("Nhập nội dung cần viết thêm...")

        self._apply_inspector_style_to_overlay(ov, st, fixed_wrap_px=int(round(wrap_width_pt * self.zoom)) if wrap_width_pt else 0)
        ov.place_text_box_at(top_left)
        ov.show()
        ov.editor.setFocus()

        self.overlay = ov
        self.edit_state_changed.emit(True, False)
        self.update()

    def _apply_inspector_style_to_overlay(
        self, ov: InlineEditOverlay, st: ActiveTextStyle, fixed_wrap_px: int = 0
    ) -> None:
        if st.preserve_original_font and st.sampled_pdf_font:
            resolved = self.model.font_manager.resolve_for_span(
                pdf_font_name=st.sampled_pdf_font,
                flags=st.sampled_flags,
                text=ov.editor.toPlainText() or "Tiếng Việt",
                doc=self.model.doc,
                page=self.model.get_page(self.page_index),
                prefer_embedded=True,
            )
            qt_fam = qt_family_for_resolved(resolved, st.font_family)
        else:
            resolved = self.model.font_manager.resolve_user_font(
                family=st.font_family, bold=st.bold, italic=st.italic, text=ov.editor.toPlainText() or "Tiếng Việt"
            )
            qt_fam = qt_family_for_resolved(resolved, st.font_family)

        ov.apply_visual_style(
            qt_family=qt_fam,
            pixel_size=st.font_size * self.zoom,
            bold=st.bold,
            italic=st.italic,
            color_rgb=st.color_rgb,
            wrap=st.wrap_text and fixed_wrap_px > 40,
            fixed_wrap_px=fixed_wrap_px,
        )

    def refresh_overlay_style_from_inspector(self) -> None:
        """Live-update the floating inline editor when user tweaks size/color/bold/italic/font in Inspector."""
        if self.overlay is None:
            return
        st = self.inspector.current_style()
        fixed_wrap = 0
        if self._editing_run is not None:
            fixed_wrap = int(round((self._editing_run.bbox[2] - self._editing_run.bbox[0]) * self.zoom))
        elif self._adding_wrap_pt:
            fixed_wrap = int(round(self._adding_wrap_pt * self.zoom))
        self._apply_inspector_style_to_overlay(self.overlay, st, fixed_wrap_px=fixed_wrap)

    def commit_active_edit(self) -> None:
        if self.overlay is None:
            return
        ov = self.overlay
        new_text = ov.editor.toPlainText()
        st = self.inspector.current_style()
        curr_box_tl = ov.text_box_top_left_in_parent()
        orig_box_tl = self._editing_original_pos_px or curr_box_tl
        delta_px = curr_box_tl - orig_box_tl

        editing_run = self._editing_run
        init_style = getattr(self, "_editing_initial_style", None)
        adding_pos = self._adding_pdf_pos
        adding_wrap = self._adding_wrap_pt

        # Tear down overlay first cleanly
        self.cancel_active_edit()

        if editing_run is not None:
            dx_pt = delta_px.x() / max(self.zoom, 0.1)
            dy_pt = delta_px.y() / max(self.zoom, 0.1)
            moved = abs(dx_pt) > 1.5 or abs(dy_pt) > 1.5
            # Skip no-op redact+rewrite if user clicked a run and left text, position, and style untouched!
            if (
                not moved
                and new_text == editing_run.text
                and st.preserve_original_font
                and init_style is not None
                and abs(st.font_size - init_style[0]) < 0.15
                and st.bold == init_style[1]
                and st.italic == init_style[2]
                and all(abs(a - b) < 0.02 for a, b in zip(st.color_rgb, init_style[3]))
            ):
                return
            new_origin = (editing_run.origin[0] + dx_pt, editing_run.origin[1] + dy_pt) if moved else None

            wrap_w = (editing_run.bbox[2] - editing_run.bbox[0]) if st.wrap_text else None
            override_fam = None if st.preserve_original_font else st.font_family
            lh = st.font_size * st.line_spacing_mult

            res = self.model.edit_text_run(
                page_index=self.page_index,
                run=editing_run,
                new_text=new_text,
                all_runs=self.runs,
                preserve_original_font=st.preserve_original_font,
                override_family=override_fam,
                override_size=st.font_size,
                override_bold=st.bold,
                override_italic=st.italic,
                override_color_rgb=st.color_rgb,
                override_origin=new_origin,
                line_height=lh,
                wrap_width=wrap_w,
                align=st.align,
            )
            if res.success:
                self.render_page()
                self.document_changed.emit()
                self.status_message.emit(f"Đã cập nhật chữ — {res.message}")
            else:
                self.status_message.emit(f"Không thể cập nhật: {res.message}")

        elif adding_pos is not None:
            if not new_text.strip():
                return
            x_pt, y_pt = self._px_to_pdf_pt(curr_box_tl.x() + 2, curr_box_tl.y() + 2)
            wrap_w = adding_wrap if (st.wrap_text and adding_wrap) else None
            use_sampled = st.preserve_original_font and bool(st.sampled_pdf_font)
            lh = st.font_size * st.line_spacing_mult

            res = self.model.add_text(
                page_index=self.page_index,
                position=(x_pt, y_pt),
                text=new_text,
                font_size=st.font_size,
                color_rgb=st.color_rgb,
                font_family=None if use_sampled else st.font_family,
                bold=st.bold,
                italic=st.italic,
                sampled_pdf_font=st.sampled_pdf_font if use_sampled else None,
                sampled_flags=st.sampled_flags if use_sampled else 0,
                position_is_top_left=True,
                line_height=lh,
                wrap_width=wrap_w,
                align=st.align,
            )
            if res.success:
                self.render_page()
                self.document_changed.emit()
                self.status_message.emit(f"Đã thêm chữ mới — {res.message}")

    def delete_active_edit(self) -> None:
        run = self._editing_run
        self.cancel_active_edit()
        if run is not None:
            self._delete_run_immediately(run)

    def get_active_edit_text(self) -> str:
        if self.overlay is None:
            return ""
        return self.overlay.editor.toPlainText()

    def set_active_edit_text(self, text: str) -> None:
        if self.overlay is None:
            return
        self.overlay.editor.setPlainText(text)
        self.overlay.update_auto_size()
        self.overlay.editor.setFocus()

    def cancel_active_edit(self) -> None:
        if self.overlay is not None:
            self.overlay.hide()
            self.overlay.deleteLater()
            self.overlay = None
        self._editing_run = None
        self._editing_original_pos_px = None
        self._adding_pdf_pos = None
        self._adding_wrap_pt = None
        self.edit_state_changed.emit(False, False)
        self.update()

    def _delete_run_immediately(self, run: TextRun) -> None:
        ok = self.model.delete_text_run(self.page_index, run, all_runs=self.runs)
        if ok:
            self.render_page()
            self.document_changed.emit()
            self.status_message.emit(f"Đã xóa: \"{run.text[:40]}\" (Ctrl+Z để hoàn tác)")

    def _sample_run_font(self, run: TextRun) -> None:
        resolved = self.model.preview_font_for_run(self.page_index, run, run.text)
        _, is_bold, is_italic, _, _ = parse_pdf_font_style(run.font_name, run.flags)
        self.inspector.set_detected_font(
            pdf_font_name=run.font_name,
            resolved=resolved,
            font_size=run.font_size,
            color_rgb=run.color_rgb,
            bold=is_bold,
            italic=is_italic,
            flags=run.flags,
            wrap_default=False,
            source_note="đã hút mẫu",
        )
        self._user_manually_sampled_font = True
        self.status_message.emit(
            f"Đã lấy font mẫu: {resolved.display_name} {run.font_size:.1f} pt — Nhấp vào bất kỳ đâu để viết thêm!"
        )
        self.tool_switch_requested.emit("add_text")
