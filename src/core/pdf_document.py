"""Core PDF Document Controller with Undo/Redo, Font-Preserving Text Editing,
Deletion, Addition, Region Erasing, Find & Replace, and Page Management."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pymupdf

# Suppress noisy C-level MuPDF syntax error spam on malformed real-world PDFs
try:
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
except Exception:
    pass

from src.core.font_manager import FontManager, ResolvedFont, parse_pdf_font_style
from src.core.text_layout import (
    SampledStyle,
    TextRun,
    compute_safe_redact_rects,
    extract_block_runs,
    extract_line_runs,
    int_color_to_rgb,
    normalize_extracted_text,
    sample_style_at_point,
    wrap_text_to_width,
)
from src.core.vn_legacy_encoding import has_potential_legacy_vn_text, is_legacy_vn_font


@dataclass
class EditResult:
    success: bool
    resolved_font: Optional[ResolvedFont] = None
    message: str = ""


@dataclass
class SearchHit:
    page_index: int
    run: TextRun
    rect: pymupdf.Rect
    snippet: str


@dataclass
class _UndoEntry:
    kind: str  # "rotations" | "pages" | "full_mem" | "full_disk"
    rotations: Optional[Dict[int, int]] = None
    page_indices: Optional[List[int]] = None
    blob: Optional[bytes] = None
    disk_path: Optional[Path] = None

    @property
    def mem_bytes(self) -> int:
        return len(self.blob) if self.blob is not None else 0


class PDFDocumentModel:
    """Manages an open PDF document in memory with Page-Level Delta Undo/Redo,
    corrupt 0-page auto-recovery, CropBox/Rotation geometry normalization,
    and non-destructive font-preserving editing."""

    MAX_UNDO_STEPS = 35
    MAX_UNDO_BYTES = 120 * 1024 * 1024  # 120 MB RAM cap across in-memory undo history
    DISK_SPILL_THRESHOLD = 20 * 1024 * 1024  # Spill >20MB full snapshots to private temp dir

    def __init__(self, font_manager: Optional[FontManager] = None) -> None:
        self.font_manager = font_manager or FontManager()
        self.doc: Optional[pymupdf.Document] = None
        self.file_path: Optional[Path] = None
        self._source_size_bytes: int = 0
        self._undo_stack: List[_UndoEntry] = []
        self._redo_stack: List[_UndoEntry] = []
        self._undo_tmp_dir: Optional[Path] = None
        self._undo_seq: int = 0
        self._modified: bool = False
        self._line_cache: Dict[int, List[TextRun]] = {}
        self._block_cache: Dict[int, List[TextRun]] = {}

    def __del__(self) -> None:
        try:
            self._cleanup_undo_tmp()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Lifecycle: Open / New / Save / Close
    # ------------------------------------------------------------------
    @property
    def is_open(self) -> bool:
        return self.doc is not None and not self.doc.is_closed

    @property
    def page_count(self) -> int:
        return len(self.doc) if self.is_open else 0

    @property
    def is_modified(self) -> bool:
        return self._modified

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    @property
    def display_title(self) -> str:
        name = self.file_path.name if self.file_path else "Tài liệu mới.pdf"
        return f"{name}*" if self._modified else name

    @staticmethod
    def _recover_zero_page_pdf(doc: pymupdf.Document) -> Tuple[Optional[pymupdf.Document], int]:
        """Auto-rescue corrupted 0-page PDFs whose header/Catalog/Pages tree was damaged
        while intact orphan `/Type /Page` objects remain inside the xref table."""
        try:
            xref_len = doc.xref_length()
            if xref_len <= 2:
                return None, 0
            page_xrefs: List[int] = []
            for x in range(1, xref_len):
                try:
                    obj = doc.xref_object(x, compressed=False)
                    if re.search(r"/Type\s*/Page\b(?!s)", obj):
                        page_xrefs.append(x)
                except Exception:
                    continue
            if not page_xrefs:
                return None, 0
            pages_xref = doc.get_new_xref()
            kids_str = " ".join(f"{x} 0 R" for x in page_xrefs)
            doc.update_object(pages_xref, f"<< /Type /Pages /Kids [ {kids_str} ] /Count {len(page_xrefs)} >>")
            for x in page_xrefs:
                try:
                    doc.xref_set_key(x, "Parent", f"{pages_xref} 0 R")
                except Exception:
                    pass
            cat = doc.pdf_catalog()
            if cat <= 0:
                cat = doc.get_new_xref()
                doc.update_object(cat, f"<< /Type /Catalog /Pages {pages_xref} 0 R >>")
                doc.xref_set_key(-1, "Root", f"{cat} 0 R")
            else:
                doc.xref_set_key(cat, "Pages", f"{pages_xref} 0 R")
            rebuilt = doc.tobytes(garbage=1, deflate=True)
            new_doc = pymupdf.open(stream=rebuilt, filetype="pdf")
            if len(new_doc) > 0:
                return new_doc, len(new_doc)
            new_doc.close()
        except Exception:
            pass
        return None, 0

    def open_file(self, path: str | Path, password: Optional[str] = None) -> Tuple[bool, str]:
        """Open a PDF file from disk into memory (never holds Windows file lock).
        Automatically recovers corrupted 0-page PDFs when intact page objects exist."""
        p = Path(path)
        if not p.is_file():
            return False, f"Không tìm thấy tệp: {p}"
        try:
            raw = p.read_bytes()
            doc = pymupdf.open(stream=raw, filetype="pdf")
            if doc.needs_pass:
                if not password or not doc.authenticate(password):
                    doc.close()
                    return False, "NEED_PASSWORD"
        except Exception as exc:
            return False, f"Không thể mở file PDF: {exc}"

        recovered_pages = 0
        if len(doc) == 0:
            rec_doc, rec_cnt = self._recover_zero_page_pdf(doc)
            doc.close()
            if rec_doc is None or rec_cnt <= 0:
                return False, "Tệp PDF bị hỏng cấu trúc hoặc không chứa trang nào (0 trang)."
            doc = rec_doc
            recovered_pages = rec_cnt

        self.close()
        self.doc = doc
        self.file_path = p
        self._source_size_bytes = len(raw)
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._modified = recovered_pages > 0
        self._invalidate_caches()
        if recovered_pages > 0:
            return True, f"RECOVERED:{recovered_pages}"
        return True, "OK"

    def open_bytes(self, data: bytes, virtual_name: Optional[Path] = None) -> Tuple[bool, str]:
        """Open a PDF from raw bytes (useful for tests & new blank documents)."""
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            return False, str(exc)

        recovered_pages = 0
        if len(doc) == 0:
            rec_doc, rec_cnt = self._recover_zero_page_pdf(doc)
            doc.close()
            if rec_doc is None or rec_cnt <= 0:
                return False, "Tệp PDF bị hỏng cấu trúc hoặc không chứa trang nào (0 trang)."
            doc = rec_doc
            recovered_pages = rec_cnt

        self.close()
        self.doc = doc
        self.file_path = virtual_name
        self._source_size_bytes = len(data)
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._modified = recovered_pages > 0
        self._invalidate_caches()
        if recovered_pages > 0:
            return True, f"RECOVERED:{recovered_pages}"
        return True, "OK"

    def new_blank_document(self, width: float = 595.0, height: float = 842.0) -> None:
        """Create a new blank A4 PDF document."""
        self.close()
        doc = pymupdf.open()
        doc.new_page(width=width, height=height)
        self.doc = doc
        self.file_path = None
        self._source_size_bytes = 0
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._modified = True
        self._invalidate_caches()

    def save(self, target_path: Optional[str | Path] = None, subset_fonts: bool = True) -> Tuple[bool, str]:
        """Save PDF safely via temporary file + atomic replace, optionally subsetting fonts.
        Uses low-RAM direct save on huge (>40MB / >250p) PDFs to prevent memory spikes."""
        if not self.is_open or self.doc is None:
            return False, "Chưa có tài liệu nào đang mở."

        dest = Path(target_path) if target_path else self.file_path
        if dest is None:
            return False, "NEED_PATH"

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Optional[Path] = None
        is_huge = self._source_size_bytes > 40 * 1024 * 1024 or len(self.doc) > 250
        try:
            fd, tmp_str = tempfile.mkstemp(prefix=".pdfstudio_", suffix=".tmp", dir=str(dest.parent))
            os.close(fd)
            tmp_path = Path(tmp_str)

            if is_huge:
                self.doc.save(str(tmp_path), garbage=2, deflate=True)
            else:
                raw_now = self.doc.tobytes(deflate=True)
                export_doc = pymupdf.open(stream=raw_now, filetype="pdf")
                try:
                    if subset_fonts:
                        try:
                            export_doc.subset_fonts()
                        except Exception:
                            pass
                    export_doc.save(str(tmp_path), garbage=3, deflate=True)
                finally:
                    export_doc.close()

            os.replace(str(tmp_path), str(dest))
            tmp_path = None
            self.file_path = dest
            try:
                self._source_size_bytes = dest.stat().st_size
            except OSError:
                pass
            self._modified = False
            return True, f"Đã lưu thành công: {dest}"
        except Exception as exc:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            return False, f"Lỗi khi lưu file PDF: {exc}"

    def _cleanup_undo_tmp(self) -> None:
        if self._undo_tmp_dir is not None and self._undo_tmp_dir.exists():
            shutil.rmtree(self._undo_tmp_dir, ignore_errors=True)
        self._undo_tmp_dir = None

    def _drop_entry_disk(self, entry: _UndoEntry) -> None:
        if entry.disk_path is not None and entry.disk_path.exists():
            try:
                entry.disk_path.unlink()
            except OSError:
                pass

    def close(self) -> None:
        if self.doc is not None:
            self.font_manager.clear_doc_cache(self.doc)
            try:
                if not self.doc.is_closed:
                    self.doc.close()
            except Exception:
                pass
        self.doc = None
        self.file_path = None
        self._source_size_bytes = 0
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._cleanup_undo_tmp()
        self._modified = False
        self._invalidate_caches()

    # ------------------------------------------------------------------
    # Page-Level Delta & Disk-Spill Undo / Redo
    # ------------------------------------------------------------------
    def _invalidate_caches(self, page_index: Optional[int] = None) -> None:
        if page_index is None:
            self._line_cache.clear()
            self._block_cache.clear()
        else:
            self._line_cache.pop(page_index, None)
            self._block_cache.pop(page_index, None)

    def _make_full_entry(self) -> Optional[_UndoEntry]:
        if not self.is_open or self.doc is None:
            return None
        try:
            snap = self.doc.tobytes(deflate=True)
        except Exception:
            return None
        if len(snap) > self.DISK_SPILL_THRESHOLD:
            try:
                if self._undo_tmp_dir is None:
                    self._undo_tmp_dir = Path(tempfile.mkdtemp(prefix="vipdf_undo_"))
                self._undo_seq += 1
                fpath = self._undo_tmp_dir / f"snap_{self._undo_seq}.pdf"
                fpath.write_bytes(snap)
                return _UndoEntry(kind="full_disk", disk_path=fpath)
            except Exception:
                pass
        return _UndoEntry(kind="full_mem", blob=snap)

    def _make_pages_entry(self, page_indices: Sequence[int]) -> Optional[_UndoEntry]:
        if not self.is_open or self.doc is None:
            return None
        valid = sorted({int(i) for i in page_indices if 0 <= int(i) < len(self.doc)})
        if not valid:
            return None
        sub = pymupdf.open()
        try:
            for pno in valid:
                sub.insert_pdf(self.doc, from_page=pno, to_page=pno)
            blob = sub.tobytes(deflate=True)
            return _UndoEntry(kind="pages", page_indices=valid, blob=blob)
        except Exception:
            return None
        finally:
            sub.close()

    def _append_undo_entry(self, entry: _UndoEntry) -> None:
        for old in self._redo_stack:
            self._drop_entry_disk(old)
        self._redo_stack.clear()
        self._undo_stack.append(entry)
        while len(self._undo_stack) > self.MAX_UNDO_STEPS or (
            len(self._undo_stack) > 1
            and sum(e.mem_bytes for e in self._undo_stack) > self.MAX_UNDO_BYTES
        ):
            evicted = self._undo_stack.pop(0)
            self._drop_entry_disk(evicted)

    def _push_rotation_undo(self, page_indices: Sequence[int]) -> None:
        """Ultra-fast O(k) ~100-byte Undo entry for pure page rotations (instant even on 300MB PDFs)."""
        if not self.is_open or self.doc is None:
            return
        rots = {int(i): int(self.doc[int(i)].rotation) for i in page_indices if 0 <= int(i) < len(self.doc)}
        if rots:
            self._append_undo_entry(_UndoEntry(kind="rotations", rotations=rots))

    def _push_undo_snapshot(self, page_indices: Optional[Sequence[int]] = None) -> None:
        """Record an Undo checkpoint. Automatically uses fast Page-Level Delta Undo when
        `page_indices` covers <=12 pages of a multi-page PDF, or disk-spilled full snapshot
        for structural edits on huge (>20MB) PDFs."""
        if not self.is_open or self.doc is None:
            return
        entry: Optional[_UndoEntry] = None
        if page_indices is not None:
            valid = sorted({int(i) for i in page_indices if 0 <= int(i) < len(self.doc)})
            if 0 < len(valid) <= 12 and len(valid) < len(self.doc):
                entry = self._make_pages_entry(valid)
        if entry is None:
            entry = self._make_full_entry()
        if entry is not None:
            self._append_undo_entry(entry)

    def _restore_bytes(self, snap: bytes) -> bool:
        try:
            new_doc = pymupdf.open(stream=snap, filetype="pdf")
        except Exception:
            return False
        if self.doc is not None:
            self.font_manager.clear_doc_cache(self.doc)
            try:
                self.doc.close()
            except Exception:
                pass
        self.doc = new_doc
        self._invalidate_caches()
        return True

    def _apply_undo_entry(self, entry: _UndoEntry) -> Tuple[bool, Optional[_UndoEntry]]:
        """Apply `entry` to `self.doc` and return `(ok, inverse_entry_for_opposite_stack)`."""
        if not self.is_open or self.doc is None:
            return False, None

        if entry.kind == "rotations" and entry.rotations:
            inv_rots = {
                pno: int(self.doc[pno].rotation)
                for pno in entry.rotations
                if 0 <= pno < len(self.doc)
            }
            for pno, old_rot in entry.rotations.items():
                if 0 <= pno < len(self.doc):
                    self.doc[pno].set_rotation(old_rot)
                    self._invalidate_caches(pno)
            return True, _UndoEntry(kind="rotations", rotations=inv_rots)

        if entry.kind == "pages" and entry.page_indices and entry.blob is not None:
            inv_entry = self._make_pages_entry(entry.page_indices)
            snap_doc = None
            try:
                old_toc = self.doc.get_toc()
                snap_doc = pymupdf.open(stream=entry.blob, filetype="pdf")
                for pos, pno in enumerate(entry.page_indices):
                    if 0 <= pno < len(self.doc) and pos < len(snap_doc):
                        self.doc.insert_pdf(snap_doc, from_page=pos, to_page=pos, start_at=pno)
                        self.doc.delete_page(pno + 1)
                        self._invalidate_caches(pno)
                if old_toc:
                    try:
                        self.doc.set_toc(old_toc)
                    except Exception:
                        pass
                self.font_manager.clear_doc_cache(self.doc)
                return True, inv_entry
            except Exception:
                return False, None
            finally:
                if snap_doc is not None:
                    snap_doc.close()

        inv_entry = self._make_full_entry()
        raw_snap = entry.blob
        if entry.kind == "full_disk" and entry.disk_path is not None and entry.disk_path.is_file():
            try:
                raw_snap = entry.disk_path.read_bytes()
            except Exception:
                raw_snap = None
        if raw_snap is None:
            return False, None
        ok = self._restore_bytes(raw_snap)
        if ok:
            self._drop_entry_disk(entry)
        return ok, inv_entry

    def undo(self) -> bool:
        if not self.can_undo or not self.is_open or self.doc is None:
            return False
        prev = self._undo_stack.pop()
        ok, inv = self._apply_undo_entry(prev)
        if ok:
            if inv is not None:
                self._redo_stack.append(inv)
            self._modified = True
            return True
        return False

    def redo(self) -> bool:
        if not self.can_redo or not self.is_open or self.doc is None:
            return False
        nxt = self._redo_stack.pop()
        ok, inv = self._apply_undo_entry(nxt)
        if ok:
            if inv is not None:
                self._undo_stack.append(inv)
            self._modified = True
            return True
        return False

    # ------------------------------------------------------------------
    # Inspection & Rendering
    # ------------------------------------------------------------------
    def get_page(self, page_index: int) -> Optional[pymupdf.Page]:
        if not self.is_open or self.doc is None:
            return None
        if 0 <= page_index < len(self.doc):
            return self.doc[page_index]
        return None

    @staticmethod
    def _normalize_page_geometry(page: pymupdf.Page) -> None:
        """Bake any non-zero PDF /Rotate (90/180/270) AND any non-zero /CropBox offset
        into the content stream (100% pixel-identical, wrapped in q/Q) so TextWriter,
        redactions, paper patches, and OCR layers ALWAYS write in exact visual coordinates."""
        try:
            if page.rotation != 0:
                page.remove_rotation()
                page.wrap_contents()

            cb = pymupdf.Rect(page.cropbox)
            mb = pymupdf.Rect(page.mediabox)
            needs_crop_norm = (
                abs(cb.x0) > 0.5
                or abs(cb.y0) > 0.5
                or abs(mb.x0) > 0.5
                or abs(mb.y0) > 0.5
                or abs(cb.width - mb.width) > 0.5
                or abs(cb.height - mb.height) > 0.5
            )
            if needs_crop_norm and cb.width > 1.0 and cb.height > 1.0:
                doc = page.parent
                if doc is not None:
                    tm = page.transformation_matrix
                    m_pdf = tm * pymupdf.Matrix(1, 0, 0, -1, 0, cb.height)
                    page.wrap_contents()
                    old_xrefs = list(page.get_contents())
                    cm_cmd = (
                        f"{m_pdf.a:.6f} {m_pdf.b:.6f} {m_pdf.c:.6f} {m_pdf.d:.6f} "
                        f"{m_pdf.e:.6f} {m_pdf.f:.6f} cm\n"
                    ).encode("ascii")
                    new_xref = doc.get_new_xref()
                    doc.update_object(new_xref, "<<>>")
                    doc.update_stream(new_xref, cm_cmd)
                    all_refs = " ".join(f"{x} 0 R" for x in [new_xref] + old_xrefs)
                    doc.xref_set_key(page.xref, "Contents", f"[{all_refs}]")
                    canon = pymupdf.Rect(0.0, 0.0, cb.width, cb.height)
                    page.set_mediabox(canon)
                    page.set_cropbox(canon)
                    for box_key in ("TrimBox", "BleedBox", "ArtBox"):
                        try:
                            if doc.xref_get_key(page.xref, box_key)[0] != "null":
                                doc.xref_set_key(page.xref, box_key, "null")
                        except Exception:
                            pass
                    page.wrap_contents()
                    return

            if not page.is_wrapped:
                page.wrap_contents()
        except Exception:
            pass

    @staticmethod
    def _normalize_page_rotation(page: pymupdf.Page) -> None:
        """Backwards-compatible alias for `_normalize_page_geometry`."""
        PDFDocumentModel._normalize_page_geometry(page)

    @staticmethod
    def _min_font_size_for_page(page: pymupdf.Page) -> float:
        """Proportional minimum font size (4.2pt on standard pages, down to 1.8pt on 89x102pt micro-pages)."""
        return max(1.8, min(4.2, float(page.rect.height) * 0.008))

    def get_page_size(self, page_index: int) -> Tuple[float, float]:
        page = self.get_page(page_index)
        if page is None:
            return (595.0, 842.0)
        return (float(page.rect.width), float(page.rect.height))

    def render_page_pixmap(
        self,
        page_index: int,
        zoom: float = 1.0,
        alpha: bool = False,
        max_side_px: int = 4096,
    ) -> Optional[pymupdf.Pixmap]:
        page = self.get_page(page_index)
        if page is None:
            return None
        eff_zoom = float(zoom)
        if max_side_px > 0:
            long_pt = max(float(page.rect.width), float(page.rect.height), 1.0)
            if long_pt * eff_zoom > max_side_px:
                eff_zoom = max(0.05, max_side_px / long_pt)
        mat = pymupdf.Matrix(eff_zoom, eff_zoom)
        return page.get_pixmap(matrix=mat, alpha=alpha)

    def get_text_runs(self, page_index: int, block_mode: bool = False) -> List[TextRun]:
        page = self.get_page(page_index)
        if page is None:
            return []
        cache = self._block_cache if block_mode else self._line_cache
        if page_index not in cache:
            cache[page_index] = extract_block_runs(page) if block_mode else extract_line_runs(page)
        return cache[page_index]

    def page_has_text(self, page_index: int) -> bool:
        return len(self.get_text_runs(page_index, block_mode=False)) > 0

    @staticmethod
    def _legacy_ocr_garbage_ratio(text: str) -> float:
        """Estimate the fraction of corrupted/garbled tokens typical of broken legacy
        English-only OCR (e.g. Adobe HiddenHorzOCR) applied to Vietnamese scans."""
        words = (text or "").split()
        if len(words) < 12:
            return 0.0
        weird = 0
        for w in words:
            core = w.strip(".,;:!?()[]{}\"'‘’“”«»-–—/\\")
            if not core:
                continue
            # Noise characters never appearing inside normal Vietnamese/English words
            if any(c in core for c in "~[]|^\\`"):
                weird += 1
                continue
            # Mid-word digits mixed with letters (e.g. 'kh6ng', 'n11K11', 't6j', 'd6', 't9p')
            if (
                len(core) >= 2
                and any(c.isdigit() for c in core)
                and any(c.isalpha() for c in core)
                and not re.match(
                    r"^(\d+[a-zA-Z]{1,2}|[A-Z]{1,4}\d+[\w.-]*|\d+[\d./-]*[/\-][A-ZÀ-Ỹa-zà-ỹ0-9-]+)$",
                    core,
                )
            ):
                weird += 1
                continue
            # Erratic mid-word lower->UPPER flips on ASCII tokens (e.g. 'nhA', 'cDng', 'vJlt', 'NtrOC')
            if (
                len(core) >= 3
                and not any(ord(c) > 127 for c in core)
                and any(a.islower() and b.isupper() for a, b in zip(core, core[1:]))
                and core not in ("McDonald", "iPhone", "iPad", "JavaScript", "TypeScript", "PyMuPDF", "RapidOCR", "VietOCR", "LibreOffice", "OpenAI", "GitHub", "YouTube", "OneDrive", "PowerShell")
            ):
                weird += 1
        return weird / len(words)

    def is_scanned_page(self, page_index: int) -> bool:
        """Return True if page is an image scan needing OCR (zero text, watermarked scan,
        or a full-page scanned raster polluted by corrupted legacy OCR garbage)."""
        runs = self.get_text_runs(page_index, block_mode=False)
        if not runs:
            return True
        page = self.get_page(page_index)
        if page is None:
            return False
        page_area = max(1.0, float(page.rect.width * page.rect.height))
        max_img_cov = 0.0
        try:
            for img_info in page.get_images(full=True):
                for r in page.get_image_rects(img_info[0]):
                    cov = float((r & page.rect).get_area()) / page_area
                    if cov > max_img_cov:
                        max_img_cov = cov
        except Exception:
            max_img_cov = 0.0
        if max_img_cov < 0.55:
            return False

        all_txt = " ".join(r.text for r in runs)
        non_ws = [c for c in all_txt if not c.isspace()]
        if not non_ws:
            return True
        alnum = sum(1 for c in non_ws if c.isalnum())
        sym_ratio = 1.0 - (alnum / len(non_ws))
        text_area = sum(max(0.0, (r.bbox[2] - r.bbox[0]) * (r.bbox[3] - r.bbox[1])) for r in runs)
        garbage_ratio = self._legacy_ocr_garbage_ratio(all_txt)
        # Detect corrupted legacy OCR layers (e.g. Adobe HiddenHorzOCR on Vietnamese scans: 6.5%-24% weird tokens)
        if garbage_ratio >= 0.055:
            return True
        # If page already has a clean invisible OCR layer (even a short poem/title page), don't flag as un-OCRed
        if any(r.is_ocr_layer for r in runs):
            return alnum < 25 or (alnum < 240 and sym_ratio > 0.25)
        if alnum < 60:
            return True
        if alnum < 240 and (sym_ratio > 0.25 or (text_area / page_area) < 0.08):
            return True
        return False

    def sample_style_near(self, page_index: int, x: float, y: float) -> Optional[SampledStyle]:
        runs = self.get_text_runs(page_index, block_mode=False)
        return sample_style_at_point(runs, x, y)

    def preview_font_for_run(self, page_index: int, run: TextRun, text: Optional[str] = None) -> ResolvedFont:
        page = self.get_page(page_index)
        check_text = run.text if text is None else text
        return self.font_manager.resolve_for_span(
            pdf_font_name=run.font_name,
            flags=run.flags,
            text=check_text,
            doc=self.doc,
            page=page,
            prefer_embedded=True,
        )

    def get_toc(self) -> List[list]:
        if not self.is_open or self.doc is None:
            return []
        try:
            return self.doc.get_toc()
        except Exception:
            return []

    def get_page_fonts_summary(self, page_index: int) -> List[Dict[str, str]]:
        """List unique fonts used on a page along with their preserved match status."""
        page = self.get_page(page_index)
        if page is None:
            return []
        runs = self.get_text_runs(page_index, block_mode=False)
        seen = {}
        for r in runs:
            key = (r.font_name, r.flags)
            if key not in seen:
                res = self.preview_font_for_run(page_index, r, r.text)
                seen[key] = {
                    "pdf_font": r.font_name,
                    "resolved": res.display_name,
                    "tier": str(res.tier),
                    "status": res.match_label,
                    "size_sample": f"{r.font_size:.1f} pt",
                }
        return list(seen.values())

    def sample_ink_color(self, page_index: int, rect: pymupdf.Rect) -> Tuple[float, float, float]:
        """Sample the darkest ink pixel cluster inside `rect` (matches scanned text ink color)."""
        page = self.get_page(page_index)
        if page is None or rect.is_empty:
            return (0.08, 0.08, 0.08)
        try:
            clip = rect & page.rect
            if clip.is_empty or clip.width < 2 or clip.height < 2:
                return (0.08, 0.08, 0.08)
            max_dpi = 320 if min(clip.width, clip.height) < 12.0 else 100
            sample_dpi = max(24, min(max_dpi, int(round(220.0 * 72.0 / max(clip.width, clip.height, 1.0)))))
            pix = page.get_pixmap(clip=clip, dpi=sample_dpi, alpha=False)
            w, h, n = pix.width, pix.height, pix.n
            samples = pix.samples
            pixels = []
            for i in range(0, w * h * n, n):
                r, g, b = samples[i], samples[i + 1], samples[i + 2]
                lum = 0.299 * r + 0.587 * g + 0.114 * b
                pixels.append((lum, r, g, b))
            if not pixels:
                return (0.08, 0.08, 0.08)
            pixels.sort(key=lambda t: t[0])
            # Take median of darkest 6% pixels (actual text strokes, ignoring single noise pixels)
            k = max(3, min(len(pixels), int(len(pixels) * 0.06)))
            dark = pixels[:k]
            mid = len(dark) // 2
            return (dark[mid][1] / 255.0, dark[mid][2] / 255.0, dark[mid][3] / 255.0)
        except Exception:
            return (0.08, 0.08, 0.08)

    def apply_ocr_lines_to_page(
        self,
        page_index: int,
        ocr_lines: Sequence,
        record_undo: bool = True,
    ) -> int:
        """Inject invisible searchable Vietnamese Unicode text (`render_mode=3`) from OCR lines
        onto a scanned PDF page so it becomes Searchable AND directly editable in PDF Studio.
        Preserves exact full line width (even on justified books) AND exact line tilt angle."""
        import math

        page = self.get_page(page_index)
        if page is None or not ocr_lines:
            return 0

        if record_undo:
            self._push_undo_snapshot(page_indices=[page_index])

        # Bake /Rotate (90/180/270) AND non-zero /CropBox so TextWriter writes at exact visual coordinates!
        self._normalize_page_geometry(page)

        # Resolve full-Vietnamese regular & bold fonts
        sample_all = "".join(ln.text for ln in ocr_lines)
        resolved_reg = self.font_manager.resolve_user_font("Times New Roman", bold=False, italic=False, text=sample_all)
        resolved_bold = self.font_manager.resolve_user_font("Times New Roman", bold=True, italic=False, text=sample_all)
        font_reg = resolved_reg.font
        font_bold = resolved_bold.font

        # Remove previous invisible OCR spans (or broken garbage spans on scanned pages) to prevent duplicates
        existing_runs = self.get_text_runs(page_index, block_mode=False)
        old_ocr_runs = [r for r in existing_runs if r.is_ocr_layer]
        to_remove = old_ocr_runs
        if not to_remove and existing_runs and self.is_scanned_page(page_index):
            to_remove = existing_runs
        if to_remove:
            for r in to_remove:
                page.add_redact_annot(r.rect, fill=False)
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            )

        tw_flat = pymupdf.TextWriter(page.rect)
        has_flat = False
        inserted = 0
        for ln in ocr_lines:
            txt = (ln.text or "").strip()
            if not txt:
                continue
            x0, y0, x1, y1 = ln.bbox_pt
            angle_deg = float(getattr(ln, "angle_deg", 0.0) or 0.0)
            quad_pt = getattr(ln, "quad_pt", None)
            is_bold = bool(getattr(ln, "is_bold", False))
            font = font_bold if is_bold else font_reg

            if quad_pt and len(quad_pt) == 4:
                tl, tr, br, bl = quad_pt
                line_len = max(4.0, math.hypot(tr[0] - tl[0], tr[1] - tl[1]))
                perp_h = max(6.0, math.hypot(bl[0] - tl[0], bl[1] - tl[1]))
                # Origin sits along TL->BL vector near the bottom baseline (84% down from top)
                ox = tl[0] + (bl[0] - tl[0]) * 0.84
                oy = tl[1] + (bl[1] - tl[1]) * 0.84
            else:
                line_len = max(4.0, x1 - x0)
                perp_h = max(6.0, y1 - y0)
                ox = x0
                oy = y1 - max(1.0, perp_h * 0.16)

            est_size = float(getattr(ln, "est_font_size", 0.0) or 0.0)
            min_fs = self._min_font_size_for_page(page)
            max_fs = max(96.0, float(page.rect.height) * 0.14)
            if est_size <= 0.0:
                est_size = max(min_fs, min(max_fs, perp_h * 0.72))
            measured_w = font.text_length(txt, fontsize=est_size)
            if measured_w > line_len * 1.04 and measured_w > 0:
                est_size = max(min_fs, est_size * (line_len / measured_w))
                measured_w = font.text_length(txt, fontsize=est_size)

            # Keep each OCR line as ONE unbroken PDF span (prevents word splitting in Word export & preserves spaces!)
            # Stretch horizontally via Matrix(sx, 1.0) so invisible span covers 100% of justified line width [x0..x1]
            sx = 1.0
            if measured_w > 0 and measured_w < line_len * 0.96:
                sx = min(2.0, line_len / measured_w)

            try:
                if abs(angle_deg) >= 0.6 or sx > 1.01:
                    tw_rot = pymupdf.TextWriter(page.rect)
                    tw_rot.append((ox, oy), txt, font=font, fontsize=est_size)
                    mat = pymupdf.Matrix(sx, 1.0) * pymupdf.Matrix(angle_deg)
                    tw_rot.write_text(page, render_mode=3, morph=(pymupdf.Point(ox, oy), mat))
                else:
                    tw_flat.append((ox, oy), txt, font=font, fontsize=est_size)
                    has_flat = True
                inserted += 1
            except Exception:
                continue

        if has_flat:
            tw_flat.write_text(page, render_mode=3)
        if inserted > 0:
            self._modified = True
            self._invalidate_caches(page_index)
        return inserted

    def sample_border_color(self, page_index: int, rect: pymupdf.Rect) -> Tuple[float, float, float]:
        """Sample the bright paper background color (75th percentile) immediately surrounding `rect`,
        resisting dark bleed-through or adjacent-line ascenders on aged scanned paper."""
        page = self.get_page(page_index)
        if page is None:
            return (1.0, 1.0, 1.0)
        try:
            pad = max(5.0, min(28.0, float(rect.height) * 0.28))
            clip = pymupdf.Rect(
                max(page.rect.x0, rect.x0 - pad),
                max(page.rect.y0, rect.y0 - pad),
                min(page.rect.x1, rect.x1 + pad),
                min(page.rect.y1, rect.y1 + pad),
            )
            if clip.is_empty or clip.width < 2 or clip.height < 2:
                return (1.0, 1.0, 1.0)
            sample_dpi = max(24, min(72, int(round(180.0 * 72.0 / max(clip.width, clip.height, 1.0)))))
            pix = page.get_pixmap(clip=clip, dpi=sample_dpi, alpha=False)
            w, h, n = pix.width, pix.height, pix.n
            samples = pix.samples
            pixels = []
            for x in range(w):
                for y in (0, h - 1):
                    idx = (y * w + x) * n
                    r, g, b = samples[idx], samples[idx + 1], samples[idx + 2]
                    pixels.append((0.299 * r + 0.587 * g + 0.114 * b, r, g, b))
            for y in range(1, h - 1):
                for x in (0, w - 1):
                    idx = (y * w + x) * n
                    r, g, b = samples[idx], samples[idx + 1], samples[idx + 2]
                    pixels.append((0.299 * r + 0.587 * g + 0.114 * b, r, g, b))
            if not pixels:
                return (1.0, 1.0, 1.0)
            pixels.sort(key=lambda t: t[0])
            # 75th percentile cleanly picks true paper tone even with bleed-through or speckles
            p75 = pixels[min(len(pixels) - 1, int(len(pixels) * 0.75))]
            return (p75[1] / 255.0, p75[2] / 255.0, p75[3] / 255.0)
        except Exception:
            return (1.0, 1.0, 1.0)

    @staticmethod
    def _draw_ocr_paper_patch(
        page: pymupdf.Page,
        run: TextRun,
        context_runs: Sequence[TextRun],
        scan_cover_rgb: Tuple[float, float, float],
    ) -> None:
        """Paint a clean paper-matched patch over old scanned ink pixels.
        Uses a rotated 4-point polygon for tilted/photographed scans (zero neighbor clipping!)
        and a neighbor-clamped rectangle for horizontal lines."""
        import math

        fs = max(PDFDocumentModel._min_font_size_for_page(page), run.font_size)
        pad_l = max(2.0, fs * 0.22)
        pad_r = max(2.5, fs * 0.26)
        pad_v = max(1.2, fs * 0.18)

        if abs(run.angle_deg) >= 0.6 and run.spans:
            dx, dy = run.direction
            norm = math.hypot(dx, dy) or 1.0
            ux, uy = dx / norm, dy / norm  # along baseline
            vx, vy = -uy, ux               # perpendicular downward
            ox, oy = run.origin

            u_vals: List[float] = []
            v_vals: List[float] = []
            for sp in run.spans:
                sx0, sy0, sx1, sy1 = sp.bbox
                for cx, cy in ((sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1)):
                    rx, ry = cx - ox, cy - oy
                    u_vals.append(rx * ux + ry * uy)
                    v_vals.append(rx * vx + ry * vy)
            if u_vals and v_vals:
                u0 = min(u_vals) - pad_l
                u1 = max(u_vals) + pad_r
                # Tight perpendicular band around exact baseline (avoids clipping neighbor tilted lines!)
                v0 = max(min(v_vals), -fs * 0.98) - max(1.4, fs * 0.10)
                v1 = min(max(v_vals), fs * 0.34) + max(1.4, fs * 0.10)
                pts = [
                    pymupdf.Point(ox + u0 * ux + v0 * vx, oy + u0 * uy + v0 * vy),
                    pymupdf.Point(ox + u1 * ux + v0 * vx, oy + u1 * uy + v0 * vy),
                    pymupdf.Point(ox + u1 * ux + v1 * vx, oy + u1 * uy + v1 * vy),
                    pymupdf.Point(ox + u0 * ux + v1 * vx, oy + u0 * uy + v1 * vy),
                ]
                sh = page.new_shape()
                sh.draw_polyline(pts)
                sh.finish(color=None, fill=scan_cover_rgb, closePath=True)
                sh.commit()
                return

        px0, py0, px1, py1 = run.bbox[0] - pad_l, run.bbox[1] - pad_v, run.bbox[2] + pad_r, run.bbox[3] + pad_v
        for orun in context_runs:
            if orun.run_id == run.run_id:
                continue
            ox0, oy0, ox1, oy1 = orun.bbox
            if min(px1, ox1) - max(px0, ox0) > 1.0:
                if oy1 < run.bbox[1] and py0 < oy1 + 0.5:
                    py0 = oy1 + 0.5
                if oy0 > run.bbox[3] and py1 > oy0 - 0.5:
                    py1 = oy0 - 0.5
        pad_rect = pymupdf.Rect(px0, py0, px1, py1) & page.rect
        page.draw_rect(pad_rect, color=None, fill=scan_cover_rgb)

    # ------------------------------------------------------------------
    # Core Editing: Edit Text (Keep Font!), Delete Text, Add Text, Erase
    # ------------------------------------------------------------------
    @staticmethod
    def _write_lines_to_page(
        page: pymupdf.Page,
        lines: Sequence[str],
        origin: Tuple[float, float],
        font: pymupdf.Font,
        fontsize: float,
        color_rgb: Tuple[float, float, float],
        line_height: float,
        angle_deg: float = 0.0,
        align: str = "left",
        box_width: Optional[float] = None,
    ) -> None:
        """Write one or more lines of text to `page` at exact baseline `origin` via TextWriter."""
        tw = pymupdf.TextWriter(page.rect, color=color_rgb)
        ox, oy = origin
        for idx, line_str in enumerate(lines):
            if not line_str:
                continue
            lx = ox
            if box_width and align in ("center", "right"):
                line_w = font.text_length(line_str, fontsize=fontsize)
                if align == "center":
                    lx = ox + max(0.0, (box_width - line_w) * 0.5)
                elif align == "right":
                    lx = ox + max(0.0, box_width - line_w)
            ly = oy + idx * line_height
            tw.append((lx, ly), line_str, font=font, fontsize=fontsize)

        if abs(angle_deg) > 0.5:
            pivot = pymupdf.Point(ox, oy)
            morph = (pivot, pymupdf.Matrix(angle_deg))
            tw.write_text(page, color=color_rgb, morph=morph)
        else:
            tw.write_text(page, color=color_rgb)

    def edit_text_run(
        self,
        page_index: int,
        run: TextRun,
        new_text: str,
        all_runs: Optional[Sequence[TextRun]] = None,
        preserve_original_font: bool = True,
        override_family: Optional[str] = None,
        override_size: Optional[float] = None,
        override_bold: Optional[bool] = None,
        override_italic: Optional[bool] = None,
        override_color_rgb: Optional[Tuple[float, float, float]] = None,
        override_origin: Optional[Tuple[float, float]] = None,
        line_height: Optional[float] = None,
        wrap_width: Optional[float] = None,
        align: str = "left",
        opaque_cover_rgb: Optional[Tuple[float, float, float]] = None,
        record_undo: bool = True,
    ) -> EditResult:
        """Replace, modify, or append text to an existing PDF TextRun while preserving its original font."""
        page = self.get_page(page_index)
        if page is None or self.doc is None:
            return EditResult(False, message="Trang PDF không hợp lệ.")

        cleaned = new_text.replace("\r\n", "\n").replace("\r", "\n")
        if cleaned.strip() == "":
            ok = self.delete_text_run(
                page_index,
                run,
                all_runs=all_runs,
                opaque_cover_rgb=opaque_cover_rgb,
                record_undo=record_undo,
            )
            return EditResult(ok, message="Đã xóa đoạn chữ." if ok else "Không thể xóa chữ.")

        # Determine target style
        _, orig_bold, orig_italic, _, _ = parse_pdf_font_style(run.font_name, run.flags)
        want_bold = orig_bold if override_bold is None else override_bold
        want_italic = orig_italic if override_italic is None else override_italic
        fontsize = float(override_size if override_size is not None else run.font_size)
        # On horizontally stretched invisible OCR spans (Matrix(sx, 1.0)), PyMuPDF reports size*sqrt(sx);
        # clamp visual font size cleanly to actual perpendicular line height so edited text matches printed size.
        min_fs = self._min_font_size_for_page(page)
        if override_size is None and run.is_ocr_layer and not run.is_block and abs(run.angle_deg) < 0.6:
            vis_h = float(run.bbox[3] - run.bbox[1])
            if vis_h > 2.2:
                fontsize = min(fontsize, max(min_fs, round(vis_h * 0.94, 1)))
        if override_color_rgb is not None:
            color_rgb = override_color_rgb
        elif run.is_ocr_layer:
            # Automatically sample the real scanned ink color under the OCR line!
            color_rgb = self.sample_ink_color(page_index, run.rect)
        else:
            color_rgb = run.color_rgb
        target_origin = override_origin if override_origin is not None else run.origin
        effective_lh = float(line_height if line_height and line_height > 0 else (run.line_height or fontsize * 1.32))

        # For scanned OCR layers, automatically sample surrounding paper color to cleanly hide scanned pixels
        scan_cover_rgb = opaque_cover_rgb
        if scan_cover_rgb is None and run.is_ocr_layer:
            scan_cover_rgb = self.sample_border_color(page_index, run.rect)

        # IMPORTANT: Resolve font BEFORE redacting so embedded PDF fonts remain inspectable!
        style_changed = (want_bold != orig_bold) or (want_italic != orig_italic)
        if preserve_original_font and not override_family and not style_changed:
            resolved = self.font_manager.resolve_for_span(
                pdf_font_name=run.font_name,
                flags=run.flags,
                text=cleaned,
                doc=self.doc,
                page=page,
                prefer_embedded=True,
            )
        elif preserve_original_font and not override_family and style_changed:
            # Keep same original font family, only apply user's bold/italic toggle
            base_fam, _, _, is_serif, is_mono = parse_pdf_font_style(run.font_name, run.flags)
            new_flags = (16 if want_bold else 0) | (2 if want_italic else 0) | (4 if is_serif else 0) | (8 if is_mono else 0)
            resolved = self.font_manager.resolve_for_span(
                pdf_font_name=base_fam,
                flags=new_flags,
                text=cleaned,
                doc=self.doc,
                page=page,
                prefer_embedded=False,
            )
        else:
            resolved = self.font_manager.resolve_user_font(
                family=override_family or "Times New Roman",
                bold=want_bold,
                italic=want_italic,
                text=cleaned,
            )

        if record_undo:
            self._push_undo_snapshot(page_indices=[page_index])

        # Re-fetch page reference safely (always valid unless restored)
        page = self.get_page(page_index)
        assert page is not None
        self._normalize_page_geometry(page)

        # Step 1: Safe redaction of old text without harming background graphics/images/neighbors
        context_runs = all_runs if all_runs is not None else self.get_text_runs(page_index, block_mode=run.is_block)
        redact_rects = compute_safe_redact_rects(run, context_runs)
        fill_arg = scan_cover_rgb if (scan_cover_rgb is not None and not run.is_ocr_layer) else False
        for rrect in redact_rects:
            page.add_redact_annot(rrect, fill=fill_arg)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
        )
        # If editing an OCR layer over a scanned image, paint a clean paper-matched patch over old pixels
        # (uses rotated quad on tilted scans so adjacent lines are never clipped!)
        if run.is_ocr_layer and scan_cover_rgb is not None:
            self._draw_ocr_paper_patch(page, run, context_runs, scan_cover_rgb)

        # Step 2: Prepare lines (optional wrapping for blocks / long lines)
        if wrap_width and wrap_width > fontsize * 2:
            out_lines = wrap_text_to_width(cleaned, resolved.font, fontsize, wrap_width)
        else:
            out_lines = cleaned.split("\n")

        # Step 2b: Right-margin overflow protection for scanned OCR single-line edits (prevents clipping off page edge!)
        if run.is_ocr_layer and override_origin is None and len(out_lines) == 1 and abs(run.angle_deg) < 15.0 and out_lines[0]:
            ox_t, oy_t = target_origin
            new_w = resolved.font.text_length(out_lines[0], fontsize=fontsize)
            max_right = float(page.rect.x1) - max(10.0, float(page.rect.width) * 0.015)
            if ox_t + new_w > max_right:
                # If original line sat on the right half (e.g. right-aligned book header), shift left cleanly
                if run.bbox[0] > float(page.rect.width) * 0.36 and run.bbox[2] > float(page.rect.width) * 0.68:
                    shifted_x = max(18.0, max_right - new_w)
                    ox_t = min(ox_t, shifted_x)
                    target_origin = (ox_t, oy_t)
                # If still exceeding page edge, gently shrink font size to keep text 100% readable on page
                avail_w = max_right - ox_t
                if new_w > avail_w > 24.0:
                    fontsize = max(min_fs, round(fontsize * (avail_w / new_w), 1))

        # Step 3: Write replacement/appended text at exact original baseline & angle
        self._write_lines_to_page(
            page=page,
            lines=out_lines,
            origin=target_origin,
            font=resolved.font,
            fontsize=fontsize,
            color_rgb=color_rgb,
            line_height=effective_lh,
            angle_deg=run.angle_deg,
            align=align,
            box_width=wrap_width,
        )

        self._modified = True
        self._invalidate_caches(page_index)
        return EditResult(True, resolved_font=resolved, message=resolved.match_label)

    def delete_text_run(
        self,
        page_index: int,
        run: TextRun,
        all_runs: Optional[Sequence[TextRun]] = None,
        opaque_cover_rgb: Optional[Tuple[float, float, float]] = None,
        record_undo: bool = True,
    ) -> bool:
        """Delete an existing TextRun cleanly without harming backgrounds, images, or neighbor lines.
        Automatically covers scanned raster pixels when deleting an OCR layer."""
        page = self.get_page(page_index)
        if page is None:
            return False

        scan_cover_rgb = opaque_cover_rgb
        if scan_cover_rgb is None and run.is_ocr_layer:
            scan_cover_rgb = self.sample_border_color(page_index, run.rect)

        if record_undo:
            self._push_undo_snapshot(page_indices=[page_index])

        self._normalize_page_geometry(page)
        context_runs = all_runs if all_runs is not None else self.get_text_runs(page_index, block_mode=run.is_block)
        redact_rects = compute_safe_redact_rects(run, context_runs)
        fill_arg = scan_cover_rgb if (scan_cover_rgb is not None and not run.is_ocr_layer) else False
        for rrect in redact_rects:
            page.add_redact_annot(rrect, fill=fill_arg)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
        )
        if run.is_ocr_layer and scan_cover_rgb is not None:
            self._draw_ocr_paper_patch(page, run, context_runs, scan_cover_rgb)

        self._modified = True
        self._invalidate_caches(page_index)
        return True

    def add_text(
        self,
        page_index: int,
        position: Tuple[float, float],
        text: str,
        font_size: float = 12.0,
        color_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0),
        font_family: Optional[str] = None,
        bold: bool = False,
        italic: bool = False,
        sampled_pdf_font: Optional[str] = None,
        sampled_flags: int = 0,
        position_is_top_left: bool = True,
        line_height: Optional[float] = None,
        wrap_width: Optional[float] = None,
        align: str = "left",
        background_rgb: Optional[Tuple[float, float, float]] = None,
        record_undo: bool = True,
    ) -> EditResult:
        """Add new text anywhere on a PDF page, optionally preserving a sampled PDF font."""
        page = self.get_page(page_index)
        if page is None or self.doc is None:
            return EditResult(False, message="Trang PDF không hợp lệ.")

        cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
        if not cleaned.strip():
            return EditResult(False, message="Nội dung chữ trống.")

        if sampled_pdf_font and not font_family:
            resolved = self.font_manager.resolve_for_span(
                pdf_font_name=sampled_pdf_font,
                flags=sampled_flags,
                text=cleaned,
                doc=self.doc,
                page=page,
                prefer_embedded=True,
            )
        else:
            resolved = self.font_manager.resolve_user_font(
                family=font_family or "Times New Roman",
                bold=bold,
                italic=italic,
                text=cleaned,
            )

        if record_undo:
            self._push_undo_snapshot(page_indices=[page_index])

        self._normalize_page_geometry(page)
        effective_lh = float(line_height if line_height and line_height > 0 else font_size * 1.32)
        if wrap_width and wrap_width > font_size * 2:
            out_lines = wrap_text_to_width(cleaned, resolved.font, font_size, wrap_width)
        else:
            out_lines = cleaned.split("\n")

        px, py = position
        if position_is_top_left:
            asc = getattr(resolved.font, "ascender", 0.85) or 0.85
            if asc <= 0.2 or asc > 1.3:
                asc = 0.85
            baseline_y = py + asc * font_size
        else:
            baseline_y = py

        if background_rgb is not None:
            max_w = max(
                (resolved.font.text_length(ln, fontsize=font_size) for ln in out_lines if ln),
                default=font_size * 2,
            )
            box_w = max(wrap_width or 0.0, max_w)
            top_y = baseline_y - 0.9 * font_size
            bot_y = baseline_y + (len(out_lines) - 1) * effective_lh + 0.3 * font_size
            bg_rect = pymupdf.Rect(px - 2, top_y, px + box_w + 2, bot_y)
            page.draw_rect(bg_rect, color=None, fill=background_rgb)

        self._write_lines_to_page(
            page=page,
            lines=out_lines,
            origin=(px, baseline_y),
            font=resolved.font,
            fontsize=font_size,
            color_rgb=color_rgb,
            line_height=effective_lh,
            align=align,
            box_width=wrap_width,
        )

        self._modified = True
        self._invalidate_caches(page_index)
        return EditResult(True, resolved_font=resolved, message=resolved.match_label)

    def erase_region(
        self,
        page_index: int,
        rect: pymupdf.Rect,
        mode: str = "text_only",
        fill_rgb: Optional[Tuple[float, float, float]] = None,
        record_undo: bool = True,
    ) -> bool:
        """Erase an arbitrary rectangle on the page.

        Modes:
          - 'text_only': Deletes PDF text inside `rect` transparently (`fill=False`), keeping images/vectors.
          - 'cover_auto': Deletes text AND covers area with auto-sampled background color (works on scanned PDFs!).
          - 'cover_color': Deletes text AND fills area with `fill_rgb` (default white).
        """
        page = self.get_page(page_index)
        if page is None or rect.is_empty:
            return False

        # Sample color BEFORE modifying page
        cover_color: Optional[Tuple[float, float, float]] = None
        if mode == "cover_auto":
            cover_color = self.sample_border_color(page_index, rect)
        elif mode == "cover_color":
            cover_color = fill_rgb if fill_rgb is not None else (1.0, 1.0, 1.0)

        if record_undo:
            self._push_undo_snapshot(page_indices=[page_index])

        self._normalize_page_geometry(page)
        page.add_redact_annot(rect, fill=False)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
        )
        if cover_color is not None:
            page.draw_rect(rect, color=None, fill=cover_color)

        self._modified = True
        self._invalidate_caches(page_index)
        return True

    # ------------------------------------------------------------------
    # Search & Font-Preserving Find & Replace
    # ------------------------------------------------------------------
    def search_text(self, query: str, case_sensitive: bool = False) -> List[SearchHit]:
        """Fast full-document Vietnamese search (pre-filters empty/non-matching pages in <0.1ms
        while seamlessly matching VNI-Windows, Mac-VNI AVn*, TCVN3, and Unicode pages)."""
        if not self.is_open or self.doc is None or not query:
            return []
        hits: List[SearchHit] = []
        needle = query if case_sensitive else query.lower()

        for pno in range(len(self.doc)):
            if pno not in self._line_cache:
                pg = self.doc[pno]
                raw_txt = pg.get_text("text") or ""
                if not raw_txt.strip():
                    continue
                hay_raw = raw_txt if case_sensitive else raw_txt.lower()
                if needle not in hay_raw:
                    might_transform = (
                        "\xa0" in raw_txt
                        or "\xad" in raw_txt
                        or "\ufb01" in raw_txt
                        or "\ufb02" in raw_txt
                        or has_potential_legacy_vn_text(raw_txt)
                        or any(is_legacy_vn_font(str(f[3] or "")) for f in pg.get_fonts(full=False))
                    )
                    if not might_transform:
                        continue

            runs = self.get_text_runs(pno, block_mode=False)
            for run in runs:
                hay = run.text if case_sensitive else run.text.lower()
                if needle in hay:
                    hits.append(
                        SearchHit(
                            page_index=pno,
                            run=run,
                            rect=run.rect,
                            snippet=run.text,
                        )
                    )
        return hits

    def replace_in_run(
        self,
        page_index: int,
        run: TextRun,
        find_text: str,
        replace_text: str,
        case_sensitive: bool = False,
        record_undo: bool = True,
    ) -> EditResult:
        """Replace occurrences of `find_text` inside a single `TextRun` preserving its font."""
        if not find_text:
            return EditResult(False, message="Từ khóa tìm kiếm trống.")
        flags = 0 if case_sensitive else re.IGNORECASE
        new_text, count = re.subn(re.escape(find_text), lambda _: replace_text, run.text, flags=flags)
        if count == 0:
            return EditResult(False, message="Không tìm thấy chuỗi cần thay thế.")
        return self.edit_text_run(
            page_index=page_index,
            run=run,
            new_text=new_text,
            preserve_original_font=True,
            record_undo=record_undo,
        )

    def replace_all(
        self,
        find_text: str,
        replace_text: str,
        case_sensitive: bool = False,
        page_index: Optional[int] = None,
    ) -> Tuple[int, int]:
        """Replace all matching occurrences across the document (or one page), preserving every run's font.
        Returns (modified_runs_count, total_replacements_count).
        """
        if not self.is_open or self.doc is None or not find_text:
            return (0, 0)

        flags = 0 if case_sensitive else re.IGNORECASE
        pattern = re.compile(re.escape(find_text), flags=flags)
        pages = [page_index] if page_index is not None else list(range(len(self.doc)))

        # Pre-scan to see if anything matches before pushing undo snapshot
        plan: List[Tuple[int, List[TextRun], List[Tuple[TextRun, str, int]]]] = []
        total_reps = 0
        for pno in pages:
            runs = self.get_text_runs(pno, block_mode=False)
            page_edits: List[Tuple[TextRun, str, int]] = []
            for r in runs:
                new_txt, cnt = pattern.subn(lambda _: replace_text, r.text)
                if cnt > 0:
                    page_edits.append((r, new_txt, cnt))
                    total_reps += cnt
            if page_edits:
                plan.append((pno, runs, page_edits))

        if not plan:
            return (0, 0)

        self._push_undo_snapshot(page_indices=[pno for pno, _, _ in plan])
        modified_runs = 0
        for pno, all_runs, page_edits in plan:
            page = self.get_page(pno)
            if page is None:
                continue
            self._normalize_page_geometry(page)
            min_fs = self._min_font_size_for_page(page)
            # Step 1: Resolve all fonts, paper colors, and ink colors BEFORE redacting!
            prepared = []
            for r, new_txt, _ in page_edits:
                cleaned = new_txt.replace("\r\n", "\n").replace("\r", "\n")
                resolved = None
                if cleaned.strip():
                    resolved = self.font_manager.resolve_for_span(
                        pdf_font_name=r.font_name,
                        flags=r.flags,
                        text=cleaned,
                        doc=self.doc,
                        page=page,
                        prefer_embedded=True,
                    )
                scan_cover = self.sample_border_color(pno, r.rect) if r.is_ocr_layer else None
                ink_rgb = self.sample_ink_color(pno, r.rect) if r.is_ocr_layer else r.color_rgb
                fs = float(r.font_size)
                if r.is_ocr_layer and not r.is_block and abs(r.angle_deg) < 0.6:
                    vis_h = float(r.bbox[3] - r.bbox[1])
                    if vis_h > 2.2:
                        fs = min(fs, max(min_fs, round(vis_h * 0.94, 1)))
                redact_rects = compute_safe_redact_rects(r, all_runs)
                prepared.append((r, cleaned, resolved, redact_rects, scan_cover, ink_rgb, fs))

            # Step 2: Redact all modified runs on this page in one clean pass
            for _, _, _, rrects, _, _, _ in prepared:
                for rr in rrects:
                    page.add_redact_annot(rr, fill=False)
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            )

            # Step 2b: Cover scanned raster ink pixels cleanly for every modified OCR run
            for r, _, _, _, scan_cover, _, _ in prepared:
                if r.is_ocr_layer and scan_cover is not None:
                    self._draw_ocr_paper_patch(page, r, all_runs, scan_cover)

            # Step 3: Write replacement texts at original baselines (with right-margin overflow guard on OCR)
            for r, cleaned, resolved, _, _, ink_rgb, fs in prepared:
                if cleaned.strip() and resolved is not None:
                    out_lines = cleaned.split("\n")
                    ox_t, oy_t = r.origin
                    if r.is_ocr_layer and len(out_lines) == 1 and abs(r.angle_deg) < 15.0 and out_lines[0]:
                        new_w = resolved.font.text_length(out_lines[0], fontsize=fs)
                        max_right = float(page.rect.x1) - max(10.0, float(page.rect.width) * 0.015)
                        if ox_t + new_w > max_right:
                            avail_w = max_right - ox_t
                            if new_w > avail_w > 24.0:
                                fs = max(min_fs, round(fs * (avail_w / new_w), 1))
                    lh = r.line_height or fs * 1.32
                    self._write_lines_to_page(
                        page=page,
                        lines=out_lines,
                        origin=(ox_t, oy_t),
                        font=resolved.font,
                        fontsize=fs,
                        color_rgb=ink_rgb,
                        line_height=lh,
                        angle_deg=r.angle_deg,
                    )
                modified_runs += 1
            self._invalidate_caches(pno)

        self._modified = True
        return (modified_runs, total_reps)

    # ------------------------------------------------------------------
    # Page Management
    # ------------------------------------------------------------------
    def rotate_page(self, page_index: int, delta_deg: int = 90, record_undo: bool = True) -> bool:
        page = self.get_page(page_index)
        if page is None:
            return False
        if record_undo:
            self._push_rotation_undo([page_index])
        page.set_rotation((page.rotation + delta_deg) % 360)
        self._modified = True
        self._invalidate_caches(page_index)
        return True

    def rotate_pages(self, page_indices: Sequence[int], delta_deg: int = 90) -> int:
        """Rotate one or more pages by `delta_deg` (90 / -90 / 180) in a single Undo step."""
        if not self.is_open or self.doc is None:
            return 0
        valid = sorted({i for i in page_indices if 0 <= i < len(self.doc)})
        if not valid or (delta_deg % 360) == 0:
            return 0
        self._push_rotation_undo(valid)
        for idx in valid:
            pg = self.doc[idx]
            pg.set_rotation((pg.rotation + delta_deg) % 360)
            self._invalidate_caches(idx)
        self._modified = True
        return len(valid)

    def apply_page_rotations_map(self, rotations: Dict[int, int]) -> int:
        """Apply per-page CW rotation deltas `{page_idx: delta_deg}` in a single Undo step."""
        if not self.is_open or self.doc is None or not rotations:
            return 0
        valid = {i: int(d) % 360 for i, d in rotations.items() if 0 <= i < len(self.doc) and (int(d) % 360) != 0}
        if not valid:
            return 0
        self._push_rotation_undo(list(valid.keys()))
        for idx, delta in valid.items():
            pg = self.doc[idx]
            pg.set_rotation((pg.rotation + delta) % 360)
            self._invalidate_caches(idx)
        self._modified = True
        return len(valid)

    def delete_page(self, page_index: int) -> bool:
        if not self.is_open or self.doc is None or len(self.doc) <= 1:
            return False
        if not (0 <= page_index < len(self.doc)):
            return False
        self._push_undo_snapshot()
        self.doc.delete_page(page_index)
        self._modified = True
        self._invalidate_caches()
        return True

    def insert_blank_page(self, index: int, width: float = 595.0, height: float = 842.0) -> bool:
        if not self.is_open or self.doc is None:
            return False
        self._push_undo_snapshot()
        self.doc.new_page(pno=index, width=width, height=height)
        self._modified = True
        self._invalidate_caches()
        return True

    def duplicate_page(self, page_index: int) -> bool:
        if not self.is_open or self.doc is None:
            return False
        if not (0 <= page_index < len(self.doc)):
            return False
        self._push_undo_snapshot()
        self.doc.copy_page(page_index, page_index + 1)
        self._modified = True
        self._invalidate_caches()
        return True

    def export_page_image(self, page_index: int, out_path: str | Path, dpi: int = 200) -> Tuple[bool, str]:
        page = self.get_page(page_index)
        if page is None:
            return False, "Trang không tồn tại."
        try:
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            pix.save(str(out_path))
            return True, f"Đã xuất ảnh trang {page_index + 1}: {out_path}"
        except Exception as exc:
            return False, f"Lỗi xuất ảnh: {exc}"

    def merge_pdf_files(self, paths: Sequence[str | Path]) -> Tuple[bool, str]:
        """Append one or more external PDF files to the end of the active document (with Undo)."""
        if not self.is_open or self.doc is None:
            return False, "Chưa mở tài liệu PDF."
        valid_paths = [Path(p) for p in paths if Path(p).is_file()]
        if not valid_paths:
            return False, "Không có tệp PDF hợp lệ để ghép."

        self._push_undo_snapshot()
        added_pages = 0
        merged_files = 0
        for p in valid_paths:
            src = None
            try:
                src = pymupdf.open(str(p))
                if src.needs_pass:
                    continue
                n = len(src)
                if n > 0:
                    self.doc.insert_pdf(src)
                    added_pages += n
                    merged_files += 1
            except Exception:
                continue
            finally:
                if src is not None:
                    src.close()

        if added_pages == 0:
            return False, "Không ghép được trang nào (tệp có thể bị khóa mật khẩu hoặc lỗi)."
        self._modified = True
        self._invalidate_caches()
        return True, f"Đã ghép thêm {added_pages} trang từ {merged_files} tệp PDF."

    def extract_pages_to_pdf(self, page_indices: Sequence[int], out_path: str | Path) -> Tuple[bool, str]:
        """Extract selected 0-based page indices into a new standalone PDF file safely."""
        if not self.is_open or self.doc is None:
            return False, "Chưa mở tài liệu PDF."
        clean_idx = [i for i in page_indices if 0 <= i < len(self.doc)]
        if not clean_idx:
            return False, "Không có trang hợp lệ để tách."
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        out_doc = pymupdf.open()
        try:
            for i in clean_idx:
                out_doc.insert_pdf(self.doc, from_page=i, to_page=i)
            out_doc.save(str(tmp), garbage=3, deflate=True)
            out_doc.close()
            out_doc = None
            os.replace(str(tmp), str(dest))
            return True, f"Đã tách {len(clean_idx)} trang ra tệp: {dest}"
        except Exception as exc:
            if out_doc is not None:
                out_doc.close()
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            return False, f"Lỗi tách trang PDF: {exc}"

    @staticmethod
    def _detect_spread_gutter_x(page: pymupdf.Page) -> float:
        """Detect optimal vertical spine/gutter x-coordinate (in PDF points) near page center (43%..57%)."""
        pw = float(page.rect.width)
        ph = float(page.rect.height)
        try:
            # 1. Check text-based two-column valley first (if digital or OCR'd)
            from src.core.viet_ocr import detect_two_column_split

            runs = extract_line_runs(page)
            if len(runs) >= 8:
                xs = detect_two_column_split([r.bbox for r in runs], pw, ph)
                if xs is not None and pw * 0.42 <= xs <= pw * 0.58:
                    return float(xs)

            # 2. Otherwise inspect low-res grayscale projection for dark spine fold or bright white gutter
            import numpy as np

            pix = page.get_pixmap(dpi=48, alpha=False)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
            # Restrict to vertical body band (skip top/bottom black scanner borders)
            y0, y1 = int(pix.height * 0.12), int(pix.height * 0.88)
            x_lo, x_hi = int(pix.width * 0.44), int(pix.width * 0.56)
            if y1 > y0 + 10 and x_hi > x_lo + 4:
                col_means = gray[y0:y1, x_lo:x_hi].mean(axis=0)
                col_stds = gray[y0:y1, x_lo:x_hi].std(axis=0)
                # Gutter has very low vertical text variance (either uniform white margin or smooth dark spine crease)
                # Prefer smooth low-variance column closest to exact center
                center_idx = (x_hi - x_lo) / 2.0
                norm_std = col_stds / (col_stds.max() + 1e-5)
                dist_pen = np.abs(np.arange(len(col_stds)) - center_idx) / max(1.0, center_idx) * 0.25
                best_rel = int(np.argmin(norm_std + dist_pen))
                return float((x_lo + best_rel) * (pw / max(1, pix.width)))
        except Exception:
            pass
        return pw * 0.5

    def split_spread_pages(self, page_indices: Optional[Sequence[int]] = None) -> Tuple[int, str]:
        """Split 2-page landscape book spreads into individual Left & Right portrait pages
        non-destructively (preserving full image resolution, vectors, and OCR text layers)."""
        if not self.is_open or self.doc is None:
            return 0, "Chưa mở tài liệu PDF."

        if page_indices is None:
            targets = {
                i for i in range(len(self.doc))
                if float(self.doc[i].rect.width) > float(self.doc[i].rect.height) * 1.12
            }
        else:
            targets = {i for i in page_indices if 0 <= i < len(self.doc)}

        if not targets:
            return 0, "Không tìm thấy trang đôi (khổ ngang) nào để cắt."

        self._push_undo_snapshot()
        raw_src = self.doc.tobytes()
        src_doc = pymupdf.open(stream=raw_src, filetype="pdf")
        new_doc = pymupdf.open()
        split_count = 0
        try:
            for i in range(len(src_doc)):
                if i not in targets:
                    new_doc.insert_pdf(src_doc, from_page=i, to_page=i)
                    continue
                pg = src_doc[i]
                pw, ph = float(pg.rect.width), float(pg.rect.height)
                gx = self._detect_spread_gutter_x(pg)
                left_clip = pymupdf.Rect(0.0, 0.0, gx, ph)
                right_clip = pymupdf.Rect(gx, 0.0, pw, ph)

                p_left = new_doc.new_page(width=left_clip.width, height=ph)
                p_left.show_pdf_page(p_left.rect, src_doc, i, clip=left_clip)

                p_right = new_doc.new_page(width=right_clip.width, height=ph)
                p_right.show_pdf_page(p_right.rect, src_doc, i, clip=right_clip)
                split_count += 1

            old_doc = self.doc
            self.doc = new_doc
            new_doc = None
            try:
                old_doc.close()
            except Exception:
                pass
            self._modified = True
            self._invalidate_caches()
            return split_count, f"Đã cắt {split_count} trang đôi thành {split_count * 2} trang đơn (tổng {len(self.doc)} trang)."
        except Exception as exc:
            if new_doc is not None:
                new_doc.close()
            return 0, f"Lỗi cắt trang đôi: {exc}"
        finally:
            src_doc.close()

    def insert_image_on_page(
        self,
        page_index: int,
        rect: pymupdf.Rect,
        image_path: str | Path,
        keep_proportion: bool = True,
        record_undo: bool = True,
    ) -> Tuple[bool, str]:
        """Insert a PNG (including transparent signature stamps), JPEG, or WebP image onto a PDF page."""
        page = self.get_page(page_index)
        p = Path(image_path)
        if page is None or not p.is_file():
            return False, "Ảnh hoặc trang PDF không hợp lệ."
        if rect.is_empty or rect.width < 4 or rect.height < 4:
            return False, "Khung chèn ảnh quá nhỏ."
        try:
            if record_undo:
                self._push_undo_snapshot(page_indices=[page_index])
            self._normalize_page_geometry(page)
            page.insert_image(rect, filename=str(p), keep_proportion=keep_proportion, overlay=True)
            self._modified = True
            self._invalidate_caches(page_index)
            return True, f"Đã chèn ảnh/chữ ký: {p.name}"
        except Exception as exc:
            return False, f"Lỗi chèn ảnh: {exc}"
