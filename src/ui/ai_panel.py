"""Right-hand Advanced AI Assistant Panel: Chat with PDF, Summarize, Contract Review,
Vision OCR on current page, and Clickable [Trang N] Citations."""

from __future__ import annotations

import html
import re
from typing import List, Optional, Tuple

from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from src.core.ai_engine import AIEngine
from src.core.pdf_document import PDFDocumentModel
from src.ui.i18n import tr


def _format_inline_md(raw_text: str) -> str:
    """Format inline Markdown (**bold**, *italic*, `code`) and clickable `[Trang N]` citations."""
    escaped = html.escape(raw_text)

    # Unwrap optional backticks around `[Trang N]` citations before turning `code` into <code>
    escaped = re.sub(r"`(\[Trang\s+\d+\])`", r"\1", escaped, flags=re.IGNORECASE)

    # Convert **bold**, *italic*, and `code`
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"\*(.+?)\*", r"<i>\1</i>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)

    # Convert `[Trang 3]` into clickable `page:N` links!
    def _cite_repl(m: re.Match) -> str:
        num = m.group(1)
        return (
            f'<a href="page:{num}" style="background-color:#DBEAFE; color:#1D4ED8; '
            f'text-decoration:none; font-weight:600; padding:1px 5px; border-radius:4px;">'
            f"[Trang {num}]</a>"
        )

    return re.sub(r"\[Trang\s+(\d+)\]", _cite_repl, escaped, flags=re.IGNORECASE)


def _markdown_to_chat_html(md_text: str) -> str:
    """Convert AI Markdown response to clean HTML with styled tables and clickable `[Trang N]` pills."""
    lines = (md_text or "").splitlines()
    out_parts: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if not ln:
            i += 1
            continue

        # Render Markdown table block into a clean HTML <table>
        if ln.startswith("|") and "|" in ln[1:]:
            tb_lines: List[str] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                tb_lines.append(lines[i].strip())
                i += 1
            parsed_rows: List[List[str]] = []
            for tl in tb_lines:
                if re.match(r"^\|[\s:\-\|]+\|$", tl):
                    continue
                parsed_rows.append([c.strip() for c in tl.strip("|").split("|")])
            if parsed_rows:
                ncols = max(len(r) for r in parsed_rows)
                t_html = [
                    '<table cellspacing="0" cellpadding="4" border="1" '
                    'style="border-collapse:collapse; margin:6px 0; border-color:#CBD5E1; font-size:12px;">'
                ]
                for r_i, row in enumerate(parsed_rows):
                    bg = ' style="background-color:rgba(148,163,184,0.22); font-weight:600;"' if r_i == 0 else ""
                    tag = "th" if r_i == 0 else "td"
                    cells_html = []
                    for c_i in range(ncols):
                        val = row[c_i] if c_i < len(row) else ""
                        cells_html.append(f"<{tag}{bg}>{_format_inline_md(val)}</{tag}>")
                    t_html.append("<tr>" + "".join(cells_html) + "</tr>")
                t_html.append("</table>")
                out_parts.append("".join(t_html))
            continue

        hm = re.match(r"^#{1,4}\s+(.*)$", ln)
        if hm:
            out_parts.append(f"<b>{_format_inline_md(hm.group(1))}</b><br>")
            i += 1
            continue
        bm = re.match(r"^[-*•]\s+(.*)$", ln)
        if bm:
            out_parts.append(f"&nbsp;&nbsp;• {_format_inline_md(bm.group(1))}<br>")
            i += 1
            continue
        out_parts.append(f"{_format_inline_md(ln)}<br>")
        i += 1

    res = "".join(out_parts)
    if res.endswith("<br>"):
        res = res[:-4]
    return res


class _AIChatWorker(QThread):
    finished_reply = Signal(bool, str)

    def __init__(
        self,
        ai_engine: AIEngine,
        context_text: str,
        total_pages: int,
        current_page: int,
        action: str,
        question: str,
        history: List[Tuple[str, str]],
        page_image_png: Optional[bytes] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._ai = ai_engine
        self._context = context_text
        self._total_pages = total_pages
        self._page = current_page
        self._action = action  # 'chat' | 'summary' | 'review' | 'key_facts' | 'vision_ocr'
        self._question = question
        self._history = list(history)
        self._page_png = page_image_png

    def run(self) -> None:
        try:
            if self._action == "vision_ocr":
                if not self._page_png:
                    raise RuntimeError("Không thể xuất ảnh trang PDF.")
                reply = self._ai.ocr_page_with_vision(self._page_png)
            elif self._action in ("summary", "review", "key_facts"):
                reply = self._ai.analyze_context(
                    context=self._context,
                    total_pages=self._total_pages,
                    current_page=self._page,
                    mode=self._action,
                    page_image_png=self._page_png,
                )
            else:
                reply = self._ai.chat_with_context(
                    context=self._context,
                    total_pages=self._total_pages,
                    current_page=self._page,
                    history=self._history,
                    question=self._question,
                    page_image_png=self._page_png,
                )
            self.finished_reply.emit(True, reply)
        except Exception as exc:
            self.finished_reply.emit(False, str(exc))


class _ChatInputBox(QPlainTextEdit):
    send_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.send_requested.emit()
                return
        super().keyPressEvent(event)


class AIAssistantPanel(QFrame):
    """Advanced AI Chat & Document Analysis panel with clickable [Trang N] citations."""

    page_jump_requested = Signal(int)  # 0-based page index
    settings_requested = Signal()

    def __init__(
        self,
        model: PDFDocumentModel,
        ai_engine: AIEngine,
        get_current_page_fn,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.model = model
        self.ai_engine = ai_engine
        self._get_current_page = get_current_page_fn
        self._history: List[Tuple[str, str]] = []
        self._last_reply: str = ""
        self._worker: Optional[_AIChatWorker] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # Provider status header + Settings button
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_provider = QLabel("")
        self.lbl_provider.setWordWrap(True)
        self.lbl_provider.setObjectName("BadgeInfo")
        hdr.addWidget(self.lbl_provider, 1)

        self.btn_settings = QPushButton("Cài đặt AI")
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        hdr.addWidget(self.btn_settings)
        layout.addLayout(hdr)

        # Quick Action Chips (2x2 Grid)
        grid = QGridLayout()
        grid.setSpacing(5)
        self.btn_sum = QPushButton("Tóm tắt PDF")
        self.btn_sum.clicked.connect(lambda: self._run_quick_action("summary", "Tóm tắt toàn bộ tài liệu PDF"))
        grid.addWidget(self.btn_sum, 0, 0)

        self.btn_rev = QPushButton("Rà soát rủi ro")
        self.btn_rev.clicked.connect(lambda: self._run_quick_action("review", "Rà soát hợp đồng & lỗi văn bản"))
        grid.addWidget(self.btn_rev, 0, 1)

        self.btn_facts = QPushButton("Điểm chính / Số liệu")
        self.btn_facts.clicked.connect(lambda: self._run_quick_action("key_facts", "Trích xuất mốc thời gian & số liệu"))
        grid.addWidget(self.btn_facts, 1, 0)

        self.btn_vocr = QPushButton("Đọc trang (Vision)")
        self.btn_vocr.setToolTip("Gửi ảnh trang đang xem cho Vision AI đọc chi tiết (kể cả ảnh scan mờ / viết tay)")
        self.btn_vocr.clicked.connect(lambda: self._run_quick_action("vision_ocr", "Đọc OCR Vision AI trang hiện tại"))
        grid.addWidget(self.btn_vocr, 1, 1)
        layout.addLayout(grid)

        # Chat transcript browser (supports clickable [Trang N] links!)
        self.chat_view = QTextBrowser()
        self.chat_view.setOpenLinks(False)
        self.chat_view.anchorClicked.connect(self._on_link_clicked)
        self.chat_view.setPlaceholderText(
            "Hỏi bất kỳ điều gì về tài liệu PDF này...\n\n"
            "Mẹo: AI sẽ trả lời kèm nhãn [Trang X] — bấm trực tiếp vào nhãn đó để nhảy tới đúng trang!"
        )
        layout.addWidget(self.chat_view, 1)

        # Attach page image checkbox
        self.chk_send_img = QCheckBox("Gửi kèm ảnh trang hiện tại (scan / biểu đồ)")
        self.chk_send_img.setChecked(False)
        layout.addWidget(self.chk_send_img)

        # Chat input box
        self.txt_input = _ChatInputBox()
        self.txt_input.setFixedHeight(68)
        self.txt_input.setPlaceholderText("Nhập câu hỏi về PDF... (Enter để gửi, Shift+Enter xuống dòng)")
        self.txt_input.send_requested.connect(self._send_chat)
        layout.addWidget(self.txt_input)

        # Action bar
        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_send = QPushButton("Gửi câu hỏi")
        self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.clicked.connect(self._send_chat)
        act_row.addWidget(self.btn_send, 2)

        self.btn_copy = QPushButton("Chép")
        self.btn_copy.setToolTip("Sao chép câu trả lời gần nhất")
        self.btn_copy.clicked.connect(self._copy_last)
        act_row.addWidget(self.btn_copy)

        self.btn_clear = QPushButton("Xóa")
        self.btn_clear.setToolTip("Xóa lịch sử trò chuyện")
        self.btn_clear.clicked.connect(self.clear_chat)
        act_row.addWidget(self.btn_clear)
        layout.addLayout(act_row)

        self.refresh_provider_badge()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.btn_settings.setText(tr("ai_settings_btn"))
        self.btn_sum.setText(tr("ai_quick_sum"))
        self.btn_rev.setText(tr("ai_quick_rev"))
        self.btn_facts.setText(tr("ai_quick_facts"))
        self.btn_vocr.setText(tr("ai_quick_vocr"))
        self.chat_view.setPlaceholderText(tr("ai_chat_ph"))
        self.chk_send_img.setText(tr("ai_chk_img"))
        self.txt_input.setPlaceholderText(tr("ai_input_ph"))
        self.btn_send.setText(tr("ai_btn_send"))
        self.btn_copy.setText(tr("ai_btn_copy"))
        self.btn_clear.setText(tr("ai_btn_clear"))
        self.refresh_provider_badge()

    def refresh_provider_badge(self) -> None:
        if self.ai_engine.is_configured():
            self.lbl_provider.setText(f"AI: {self.ai_engine.active_provider_summary()}")
            self.lbl_provider.setObjectName("BadgeGood")
        else:
            self.lbl_provider.setText(tr("ai_not_cfg"))
            self.lbl_provider.setObjectName("BadgeWarn")
        self.lbl_provider.style().unpolish(self.lbl_provider)
        self.lbl_provider.style().polish(self.lbl_provider)

    def clear_chat(self) -> None:
        self._history.clear()
        self._last_reply = ""
        self.chat_view.clear()

    def _set_busy(self, busy: bool) -> None:
        for b in (self.btn_send, self.btn_sum, self.btn_rev, self.btn_facts, self.btn_vocr):
            b.setEnabled(not busy)
        self.btn_send.setText(tr("ai_btn_sending") if busy else tr("ai_btn_send"))

    def _append_message(self, role: str, text: str, is_error: bool = False) -> None:
        if role == "user":
            safe = html.escape(text).replace("\n", "<br>")
            block = (
                f'<div style="margin:6px 0; padding:7px 9px; border-radius:8px; '
                f'background-color:rgba(37,99,235,0.12); border-left:3px solid #2563EB;">'
                f'<b>{html.escape(tr("ai_you"))}:</b><br>{safe}</div>'
            )
        elif is_error:
            safe = html.escape(text).replace("\n", "<br>")
            block = (
                f'<div style="margin:6px 0; padding:7px 9px; border-radius:8px; '
                f'background-color:rgba(220,38,38,0.12); border-left:3px solid #DC2626; color:#DC2626;">'
                f'<b>{html.escape(tr("ai_error"))}:</b><br>{safe}</div>'
            )
        else:
            body_html = _markdown_to_chat_html(text)
            block = (
                f'<div style="margin:6px 0; padding:7px 9px; border-radius:8px; '
                f'background-color:rgba(148,163,184,0.12); border-left:3px solid #10B981;">'
                f'<b>{html.escape(tr("ai_assistant"))}:</b><br>{body_html}</div>'
            )
        self.chat_view.append(block)
        sb = self.chat_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _ensure_ready(self) -> bool:
        if not self.model.is_open or self.model.doc is None:
            self._append_message("ai", "Hãy mở một file PDF trước khi hỏi Trợ lý AI.", is_error=True)
            return False
        if not self.ai_engine.is_configured():
            self._append_message(
                "ai",
                "Bạn chưa cấu hình AI. Hãy bấm nút 'Cài đặt AI' ở góc trên để nhập Gemini API Key, OpenAI hoặc chọn Ollama Offline.",
                is_error=True,
            )
            self.settings_requested.emit()
            return False
        return True

    def _run_quick_action(self, action: str, label: str) -> None:
        if not self._ensure_ready():
            return
        self._append_message("user", label)
        self._launch_worker(action, label, include_img=(action == "vision_ocr" or self.chk_send_img.isChecked()))

    def _send_chat(self) -> None:
        q = self.txt_input.toPlainText().strip()
        if not q:
            return
        if not self._ensure_ready():
            return
        self.txt_input.clear()
        self._append_message("user", q)
        self._launch_worker("chat", q, include_img=self.chk_send_img.isChecked())

    def _launch_worker(self, action: str, prompt_text: str, include_img: bool) -> None:
        assert self.model.doc is not None
        self._set_busy(True)
        self._pending_prompt = prompt_text
        cur_pno = self._get_current_page()
        total_pages = self.model.page_count

        # Extract only lightweight text context (<=55 KB) & single-page PNG (~150 KB)
        # instead of copying the entire PDF bytes into RAM (avoids 300 MB freezes!).
        context_text = ""
        page_png: Optional[bytes] = None
        if action == "vision_ocr":
            pix = self.model.render_page_pixmap(cur_pno, zoom=2.4, alpha=False, max_side_px=1600)
            if pix is not None:
                page_png = pix.tobytes("png")
        else:
            query_hint = prompt_text if action == "chat" else ""
            context_text = AIEngine.build_document_context(self.model, cur_pno, query=query_hint)
            need_img = include_img or (action in ("summary", "review", "key_facts") and self.model.is_scanned_page(cur_pno))
            if need_img:
                pix = self.model.render_page_pixmap(cur_pno, zoom=1.6, alpha=False, max_side_px=1600)
                if pix is not None:
                    page_png = pix.tobytes("png")

        self._worker = _AIChatWorker(
            ai_engine=self.ai_engine,
            context_text=context_text,
            total_pages=total_pages,
            current_page=cur_pno,
            action=action,
            question=prompt_text,
            history=self._history,
            page_image_png=page_png,
            parent=self,
        )
        self._worker.finished_reply.connect(self._on_reply)
        self._worker.start()

    def _on_reply(self, ok: bool, reply: str) -> None:
        self._set_busy(False)
        if not ok:
            self._append_message("ai", reply, is_error=True)
            return
        self._last_reply = reply
        self._history.append(("user", getattr(self, "_pending_prompt", "")))
        self._history.append(("assistant", reply))
        if len(self._history) > 16:
            self._history = self._history[-16:]
        self._append_message("ai", reply)

    def _on_link_clicked(self, url: QUrl) -> None:
        raw = url.toString()
        if raw.startswith("page:"):
            try:
                pno = int(raw.split(":", 1)[1]) - 1
                if 0 <= pno < self.model.page_count:
                    self.page_jump_requested.emit(pno)
            except ValueError:
                pass

    def _copy_last(self) -> None:
        if self._last_reply:
            QApplication.clipboard().setText(self._last_reply)
