"""Exporters for PDF Studio:
  - Table Extraction from Digital & Scanned PDFs -> styled Excel (.xlsx) & UTF-8-BOM CSV (.csv)
  - Digital & Scanned PDF -> Layout-Preserving Word (.docx) & legacy Word-compatible (.doc / .rtf)
"""

from __future__ import annotations

import csv
import io
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import pymupdf

from src.core.font_manager import parse_pdf_font_style
from src.core.text_layout import extract_block_runs, extract_line_runs, int_color_to_rgb, normalize_extracted_text

ProgressCallback = Optional[Callable[[str, int, int], None]]


@dataclass
class ExtractedTable:
    page_num: int  # 1-based
    title: str
    headers: List[str]
    rows: List[List[str]]


# ------------------------------------------------------------------
# Table Extraction (Offline PyMuPDF + OCR Grid + Optional Vision AI)
# ------------------------------------------------------------------
def _clean_cell(val: Optional[str]) -> str:
    if val is None:
        return ""
    s = normalize_extracted_text(str(val))
    # Collapse internal line breaks inside a table cell cleanly
    s = re.sub(r"\s*\n\s*", " ", s).strip()
    return s


def _cluster_ocr_lines_to_table(ocr_lines: Sequence, page_num: int) -> Optional[ExtractedTable]:
    """Spatial X-interval column clustering to extract clean tabular rows/columns from
    scanned OCR lines or injected OCR TextRuns (handles centered headers above left-aligned
    narrow ID/body columns while enforcing same-row column separation)."""
    if len(ocr_lines) < 4:
        return None

    def _bbox(ln) -> Tuple[float, float, float, float]:
        b = getattr(ln, "bbox_pt", None)
        return b if b is not None else ln.bbox

    # Group OCR boxes into horizontal rows (similar Y center)
    items = sorted(ocr_lines, key=lambda ln: ((_bbox(ln)[1] + _bbox(ln)[3]) * 0.5, _bbox(ln)[0]))
    row_groups: List[List] = []
    for ln in items:
        b = _bbox(ln)
        yc = (b[1] + b[3]) * 0.5
        h = max(8.0, b[3] - b[1])
        placed = False
        if row_groups:
            prev_yc = sum((_bbox(r)[1] + _bbox(r)[3]) * 0.5 for r in row_groups[-1]) / len(row_groups[-1])
            if abs(yc - prev_yc) <= max(8.0, h * 0.65):
                row_groups[-1].append(ln)
                placed = True
        if not placed:
            row_groups.append([ln])

    # Keep only multi-column rows (>= 2 non-overlapping items on the same horizontal row)
    multi_rows = [sorted(rg, key=lambda r: _bbox(r)[0]) for rg in row_groups if len(rg) >= 2]
    if len(multi_rows) < 2:
        return None

    # Split vertically distant blocks (e.g. top letterhead far above the actual table)
    # and select the dominant contiguous tabular block.
    all_h = sorted(max(6.0, _bbox(c)[3] - _bbox(c)[1]) for rg in multi_rows for c in rg)
    med_h = all_h[len(all_h) // 2] if all_h else 12.0
    v_blocks: List[List[List]] = [[multi_rows[0]]]
    for rg in multi_rows[1:]:
        prev_y1 = max(_bbox(c)[3] for c in v_blocks[-1][-1])
        curr_y0 = min(_bbox(c)[1] for c in rg)
        if (curr_y0 - prev_y1) > max(48.0, med_h * 4.5):
            v_blocks.append([rg])
        else:
            v_blocks[-1].append(rg)
    multi_rows = max(
        v_blocks,
        key=lambda blk: (sum(len(r) for r in blk), len(blk)),
    )
    if len(multi_rows) < 2:
        return None

    # Prefer the dominant contiguous tabular block (rows with >= 3 cols if present)
    max_cols = max(len(rg) for rg in multi_rows)
    if max_cols >= 3:
        table_rows = [rg for rg in multi_rows if len(rg) >= max(2, max_cols - 2)]
        if len(table_rows) >= 2:
            multi_rows = table_rows

    def _would_collide_same_row(lo: float, hi: float) -> bool:
        for rg in multi_rows:
            hits = 0
            for c in rg:
                cb = _bbox(c)
                cx = (cb[0] + cb[2]) * 0.5
                if lo <= cx <= hi:
                    hits += 1
                    if hits >= 2:
                        return True
        return False

    # Discover true columns via strict-overlap 1D X-interval clustering (seed with densest rows first
    # so narrow ID columns like 'TT'/'1..6' stay cleanly separated from wide/centered neighbor headers).
    intervals: List[List[float]] = []
    dense_first = sorted(multi_rows, key=lambda rg: -len(rg))
    for rg in dense_first:
        for cell in rg:
            cx0, _, cx1, _ = _bbox(cell)
            best_idx = -1
            best_ov = 0.0
            for idx, iv in enumerate(intervals):
                ov = min(cx1, iv[1]) - max(cx0, iv[0])
                if ov > best_ov:
                    new_lo, new_hi = min(iv[0], cx0), max(iv[1], cx1)
                    if not _would_collide_same_row(new_lo, new_hi):
                        best_ov = ov
                        best_idx = idx
            if best_idx >= 0:
                intervals[best_idx][0] = min(intervals[best_idx][0], cx0)
                intervals[best_idx][1] = max(intervals[best_idx][1], cx1)
            else:
                intervals.append([cx0, cx1])

    if len(intervals) < 2:
        return None

    # Merge mutually-exclusive adjacent intervals (e.g. centered column header + left-aligned body cell
    # inside one wide column) while interval count exceeds max observed row width.
    intervals.sort(key=lambda v: v[0])
    while len(intervals) > max_cols:
        best_pair = -1
        best_gap = 1e9
        for i in range(len(intervals) - 1):
            new_lo = min(intervals[i][0], intervals[i + 1][0])
            new_hi = max(intervals[i][1], intervals[i + 1][1])
            if not _would_collide_same_row(new_lo, new_hi):
                gap = intervals[i + 1][0] - intervals[i][1]
                if gap < best_gap:
                    best_gap = gap
                    best_pair = i
        if best_pair < 0:
            break
        intervals[best_pair] = [
            min(intervals[best_pair][0], intervals[best_pair + 1][0]),
            max(intervals[best_pair][1], intervals[best_pair + 1][1]),
        ]
        intervals.pop(best_pair + 1)

    col_spans: List[Tuple[float, float]] = [(iv[0], iv[1]) for iv in intervals]
    grid: List[List[str]] = []
    for rg in multi_rows:
        row_vals = [""] * len(col_spans)
        for cell in rg:
            cx0, _, cx1, _ = _bbox(cell)
            # Assign to column with maximum horizontal overlap (fallback: nearest column center)
            best_col = max(
                range(len(col_spans)),
                key=lambda i: (
                    min(cx1, col_spans[i][1]) - max(cx0, col_spans[i][0]),
                    -abs(((cx0 + cx1) * 0.5) - ((col_spans[i][0] + col_spans[i][1]) * 0.5)),
                ),
            )
            txt = cell.text.strip()
            row_vals[best_col] = (row_vals[best_col] + " " + txt).strip() if row_vals[best_col] else txt
        if any(row_vals):
            grid.append(row_vals)

    if len(grid) < 2:
        return None
    return ExtractedTable(
        page_num=page_num,
        title=f"Trang {page_num} - Bảng OCR",
        headers=grid[0],
        rows=grid[1:],
    )


def extract_tables_from_pages(
    doc_model,
    page_indices: Sequence[int],
    use_vision_ai: bool = False,
    ai_engine=None,
    ocr_engine=None,
    ocr_dpi: int = 200,
    progress_cb: ProgressCallback = None,
) -> List[ExtractedTable]:
    """Extract all tables across `page_indices` using PyMuPDF, Offline OCR grid, or Vision AI."""
    tables: List[ExtractedTable] = []
    total = max(1, len(page_indices))

    for step, pno in enumerate(page_indices, start=1):
        page = doc_model.get_page(pno)
        if page is None:
            continue
        if progress_cb:
            progress_cb(f"Đang trích xuất bảng biểu: Trang {pno + 1} ({step}/{total})...", step, total)

        if use_vision_ai and ai_engine is not None and ai_engine.is_configured():
            pix = doc_model.render_page_pixmap(pno, zoom=max(1.0, ocr_dpi / 72.0), alpha=False, max_side_px=1800)
            if pix is None:
                continue
            ai_tables = ai_engine.extract_tables_with_vision(pix.tobytes("png"))
            for t_idx, tb in enumerate(ai_tables, start=1):
                headers = [_clean_cell(c) for c in tb.get("headers", [])]
                rows = [[_clean_cell(c) for c in row] for row in tb.get("rows", [])]
                if headers or rows:
                    tables.append(
                        ExtractedTable(
                            page_num=pno + 1,
                            title=tb.get("title") or f"Trang {pno + 1} - Bảng {t_idx}",
                            headers=headers,
                            rows=rows,
                        )
                    )
            continue

        # Detect whether page is purely/predominantly an invisible OCR layer over a scanned image
        # (PyMuPDF find_tables() struggles on slightly tilted invisible OCR spans & borderless scans)
        existing_runs = extract_line_runs(page)
        ocr_runs_count = sum(1 for r in existing_runs if r.is_ocr_layer)
        is_ocr_dominated = ocr_runs_count >= 4 and (ocr_runs_count >= len(existing_runs) * 0.6)

        # Digital PDF native table finder via PyMuPDF
        found_on_page = 0
        if not is_ocr_dominated and not doc_model.is_scanned_page(pno):
            try:
                finder = page.find_tables()
                for t_idx, tb in enumerate(finder.tables, start=1):
                    raw_rows = tb.extract()
                    if not raw_rows:
                        continue
                    cleaned = [[_clean_cell(c) for c in r] for r in raw_rows]
                    cleaned = [r for r in cleaned if any(c for c in r)]
                    if len(cleaned) >= 1:
                        headers = cleaned[0]
                        body = cleaned[1:] if len(cleaned) > 1 else []
                        tables.append(
                            ExtractedTable(
                                page_num=pno + 1,
                                title=f"Trang {pno + 1} - Bảng {t_idx}",
                                headers=headers,
                                rows=body,
                            )
                        )
                        found_on_page += 1
            except Exception:
                pass

        # Fallback for scanned / already-OCR'd pages without vector lines
        if found_on_page == 0:
            if is_ocr_dominated or (existing_runs and not doc_model.is_scanned_page(pno) and ocr_runs_count > 0):
                ocr_tb = _cluster_ocr_lines_to_table(existing_runs, pno + 1)
                if ocr_tb is not None:
                    tables.append(ocr_tb)
            elif doc_model.is_scanned_page(pno) and ocr_engine is not None:
                ocr_lines = ocr_engine.ocr_pdf_page_offline(page, dpi=ocr_dpi)
                ocr_tb = _cluster_ocr_lines_to_table(ocr_lines, pno + 1)
                if ocr_tb is not None:
                    tables.append(ocr_tb)

    return tables


def export_tables_to_xlsx(tables: Sequence[ExtractedTable], out_path: str | Path) -> Tuple[bool, str]:
    """Write extracted tables into a professionally styled Excel (.xlsx) workbook."""
    if not tables:
        return False, "Không tìm thấy bảng biểu nào trên các trang đã chọn."

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    # Remove default sheet once we create real sheets
    default_ws = wb.active
    used_names = set()

    header_fill = PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="1E3A8A")
    body_font = Font(name="Calibri", size=11, color="0F172A")
    thin_side = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for idx, tb in enumerate(tables, start=1):
        raw_name = re.sub(r"[\[\]:*?/\\]", "_", tb.title or f"Bang_{idx}").strip()[:28]
        sheet_name = raw_name or f"Bang_{idx}"
        suffix = 2
        while sheet_name in used_names:
            sheet_name = f"{raw_name[:25]}_{suffix}"
            suffix += 1
        used_names.add(sheet_name)

        ws = wb.create_sheet(title=sheet_name)
        all_rows: List[List[str]] = []
        if tb.headers:
            all_rows.append(tb.headers)
        all_rows.extend(tb.rows)

        col_count = max((len(r) for r in all_rows), default=1)
        col_widths = [10] * col_count

        for r_idx, row_vals in enumerate(all_rows, start=1):
            is_header = (r_idx == 1) and bool(tb.headers)
            for c_idx in range(1, col_count + 1):
                val = row_vals[c_idx - 1] if (c_idx - 1) < len(row_vals) else ""
                cell = ws.cell(row=r_idx, column=c_idx, value=val)
                cell.font = header_font if is_header else body_font
                cell.border = cell_border
                cell.alignment = Alignment(
                    vertical="center",
                    horizontal="left",
                    wrap_text=True,
                )
                if is_header:
                    cell.fill = header_fill
                elif r_idx % 2 == 1:
                    cell.fill = zebra_fill
                col_widths[c_idx - 1] = min(52, max(col_widths[c_idx - 1], len(val) + 4))

        for c_idx, width in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(c_idx)].width = width
        if tb.headers:
            ws.freeze_panes = "A2"

    wb.remove(default_ws)
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(dest))
    return True, f"Đã xuất {len(tables)} bảng sang Excel: {dest}"


def export_tables_to_csv(tables: Sequence[ExtractedTable], out_path: str | Path) -> Tuple[bool, str]:
    """Write extracted tables to UTF-8-BOM CSV (opens cleanly in Microsoft Excel with Vietnamese accents)."""
    if not tables:
        return False, "Không tìm thấy bảng biểu nào trên các trang đã chọn."

    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        for idx, tb in enumerate(tables):
            if len(tables) > 1:
                writer.writerow([f"--- {tb.title} (Trang {tb.page_num}) ---"])
            if tb.headers:
                writer.writerow(tb.headers)
            for row in tb.rows:
                writer.writerow(row)
            if idx < len(tables) - 1:
                writer.writerow([])
    return True, f"Đã xuất {len(tables)} bảng sang CSV: {dest}"


# ------------------------------------------------------------------
# PDF (Digital OR Scanned) -> Word (.docx & legacy .doc / .rtf)
# ------------------------------------------------------------------
def _set_cell_shading(cell, fill_hex: str) -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _append_markdown_to_docx(doc, md_text: str) -> None:
    """Convert Vision-AI Markdown (headings, bullet lists, tables, bold text, paragraphs) into native Word elements."""
    from docx.shared import Pt

    lines = md_text.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if not ln:
            i += 1
            continue

        # Markdown table block
        if ln.startswith("|") and "|" in ln[1:]:
            tb_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                tb_lines.append(lines[i].strip())
                i += 1
            parsed_rows = []
            for tl in tb_lines:
                # Skip separator row like |---|---|
                if re.match(r"^\|[\s:\-\|]+\|$", tl):
                    continue
                cells = [c.strip() for c in tl.strip("|").split("|")]
                parsed_rows.append(cells)
            if parsed_rows:
                ncols = max(len(r) for r in parsed_rows)
                wt = doc.add_table(rows=len(parsed_rows), cols=ncols)
                wt.style = "Table Grid"
                for r_i, r_vals in enumerate(parsed_rows):
                    for c_i in range(ncols):
                        val = r_vals[c_i] if c_i < len(r_vals) else ""
                        cell = wt.cell(r_i, c_i)
                        cell.text = val
                        for para in cell.paragraphs:
                            for run in para.runs:
                                run.font.name = "Times New Roman"
                                run.font.size = Pt(11)
                                if r_i == 0:
                                    run.bold = True
                        if r_i == 0:
                            _set_cell_shading(cell, "E2E8F0")
            continue

        # Headings
        hm = re.match(r"^(#{1,4})\s+(.*)$", ln)
        if hm:
            lvl = min(4, len(hm.group(1)))
            h = doc.add_heading(hm.group(2).strip(), level=lvl)
            for run in h.runs:
                run.font.name = "Times New Roman"
            i += 1
            continue

        # Bullet item
        bm = re.match(r"^[-*•]\s+(.*)$", ln)
        if bm:
            p = doc.add_paragraph(style="List Bullet")
            _add_inline_md_runs(p, bm.group(1), font_name="Times New Roman", size_pt=12.0)
            i += 1
            continue

        # Regular paragraph
        p = doc.add_paragraph()
        _add_inline_md_runs(p, ln, font_name="Times New Roman", size_pt=12.0)
        i += 1


def _add_inline_md_runs(paragraph, text: str, font_name: str = "Times New Roman", size_pt: float = 12.0) -> None:
    from docx.shared import Pt

    tokens = re.split(r"(\*\*.*?\*\*)", text)
    for tok in tokens:
        if not tok:
            continue
        is_bold = tok.startswith("**") and tok.endswith("**") and len(tok) > 4
        clean = tok[2:-2] if is_bold else tok
        run = paragraph.add_run(clean)
        run.font.name = font_name
        run.font.size = Pt(size_pt)
        run.bold = is_bold


def _rect_inside_any(bbox: Tuple[float, float, float, float], rects: Sequence[pymupdf.Rect]) -> bool:
    cx = (bbox[0] + bbox[2]) * 0.5
    cy = (bbox[1] + bbox[3]) * 0.5
    for r in rects:
        if (r.x0 - 2) <= cx <= (r.x1 + 2) and (r.y0 - 2) <= cy <= (r.y1 + 2):
            return True
    return False


def _canonical_word_font(pdf_font_name: str, flags: int) -> Tuple[str, bool, bool]:
    base, bold, italic, serif, mono = parse_pdf_font_style(pdf_font_name, flags)
    low = base.lower()
    if "times" in low:
        fam = "Times New Roman"
    elif "arial" in low or "helvet" in low:
        fam = "Arial"
    elif "calibri" in low:
        fam = "Calibri"
    elif "cambria" in low:
        fam = "Cambria"
    elif "tahoma" in low:
        fam = "Tahoma"
    elif "segoe" in low:
        fam = "Segoe UI"
    elif "courier" in low or mono:
        fam = "Courier New"
    elif serif:
        fam = "Times New Roman"
    else:
        fam = "Arial"
    return fam, bold, italic


def _convert_docx_to_doc_or_rtf(docx_path: Path, target_doc_path: Path) -> Tuple[bool, str]:
    """Convert .docx to legacy .doc via Microsoft Word COM if installed; otherwise write Word-compatible RTF .doc.
    Paths are passed strictly via process environment variables (immune to shell/command injection)."""
    import os as _os

    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        "$word = $null; "
        "try { "
        "$inPath = $env:PDFSTUDIO_IN_DOCX; "
        "$outPath = $env:PDFSTUDIO_OUT_DOC; "
        "$word = New-Object -ComObject Word.Application; "
        "$word.Visible = $false; "
        "$doc = $word.Documents.Open($inPath, $false, $true); "
        "$doc.SaveAs2($outPath, 0); "
        "$doc.Close($false); "
        "exit 0 "
        "} catch { exit 1 } "
        "finally { if ($word) { $word.Quit() } }"
    )
    proc_env = _os.environ.copy()
    proc_env["PDFSTUDIO_IN_DOCX"] = str(docx_path.resolve())
    proc_env["PDFSTUDIO_OUT_DOC"] = str(target_doc_path.resolve())
    sys_root = Path(_os.environ.get("SystemRoot") or r"C:\Windows")
    ps_exe = sys_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if ps_exe.is_file():
        try:
            cp = subprocess.run(
                [str(ps_exe), "-NoProfile", "-NonInteractive", "-Command", ps_script],
                env=proc_env,
                capture_output=True,
                timeout=45,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if cp.returncode == 0 and target_doc_path.is_file() and target_doc_path.stat().st_size > 512:
                return True, f"Đã xuất file Word (.doc gốc qua MS Word): {target_doc_path}"
        except Exception:
            pass

    # Clean fallback: generate full-Unicode RTF saved as .doc (opens natively in Word/WPS/LibreOffice)
    from docx import Document

    d = Document(str(docx_path))

    def _rtf_esc(s: str) -> str:
        out = []
        for ch in s:
            code = ord(ch)
            if ch in ("\\", "{", "}"):
                out.append("\\" + ch)
            elif code < 128:
                out.append(ch)
            else:
                signed = code if code < 32768 else code - 65536
                out.append(f"\\u{signed}?")
        return "".join(out)

    rtf_parts = [
        r"{\rtf1\ansi\ansicpg1258\deff0{\fonttbl{\f0\froman Times New Roman;}{\f1\fswiss Arial;}}",
        r"\viewkind4\uc1",
    ]
    for p in d.paragraphs:
        if not p.text.strip():
            rtf_parts.append(r"\par")
            continue
        line_chunks = [r"\pard\sa120\sl276\slmult1 "]
        for r in p.runs:
            if not r.text:
                continue
            fs = int(round((r.font.size.pt if r.font.size else 12.0) * 2))
            fidx = 1 if (r.font.name and "arial" in r.font.name.lower()) else 0
            fmt = f"\\f{fidx}\\fs{fs}"
            if r.bold:
                fmt += "\\b"
            if r.italic:
                fmt += "\\i"
            line_chunks.append("{" + fmt + " " + _rtf_esc(r.text) + "}")
        line_chunks.append(r"\par")
        rtf_parts.append("".join(line_chunks))

    for tb in d.tables:
        for row in tb.rows:
            row_txt = "  |  ".join(c.text.strip().replace("\n", " ") for c in row.cells)
            rtf_parts.append(r"\pard\sa80 {\f0\fs22 " + _rtf_esc(row_txt) + r"}\par")

    rtf_parts.append("}")
    target_doc_path.parent.mkdir(parents=True, exist_ok=True)
    target_doc_path.write_text("\n".join(rtf_parts), encoding="ascii", errors="ignore")
    return True, f"Đã xuất file Word tương thích (.doc / RTF Unicode): {target_doc_path}"


def _group_ocr_lines_to_paragraphs(ocr_lines: Sequence, page_w: float, page_h: float) -> List[Tuple[str, bool]]:
    """Merge consecutive wrapped OCR lines into natural paragraphs while respecting column splits,
    headings, centered titles, first-line indentations, and verse/short lines.
    Returns list of (paragraph_text, is_bold)."""
    if not ocr_lines:
        return []
    from src.core.viet_ocr import detect_two_column_split

    bboxes = [ln.bbox_pt for ln in ocr_lines]
    x_split = detect_two_column_split(bboxes, page_w, page_h)
    heights = sorted(max(6.0, b[3] - b[1]) for b in bboxes)
    med_h = heights[len(heights) // 2]

    # Estimate typical body left margin per column
    col_lefts: dict = {}
    for col_id in (0, 1):
        xs = [
            ln.bbox_pt[0]
            for ln in ocr_lines
            if (0 if (x_split is None or (ln.bbox_pt[0] + ln.bbox_pt[2]) * 0.5 < x_split) else 1) == col_id
            and (ln.bbox_pt[2] - ln.bbox_pt[0]) > (page_w * (0.22 if x_split else 0.45))
        ]
        if xs:
            xs.sort()
            col_lefts[col_id] = xs[min(len(xs) - 1, max(0, int(len(xs) * 0.2)))]

    paras: List[Tuple[str, bool]] = []
    cur_parts: List[str] = []
    cur_bold = False
    prev_ln = None
    prev_col = -1

    def _flush() -> None:
        nonlocal cur_parts, cur_bold
        if cur_parts:
            paras.append((" ".join(cur_parts).strip(), cur_bold))
            cur_parts = []
            cur_bold = False

    for ln in ocr_lines:
        txt = (ln.text or "").strip()
        if not txt:
            continue
        col = 0 if (x_split is None or (ln.bbox_pt[0] + ln.bbox_pt[2]) * 0.5 < x_split) else 1
        ln_bold = bool(getattr(ln, "is_bold", False))
        col_w = (x_split if col == 0 else (page_w - x_split)) if x_split else page_w

        start_new = False
        if prev_ln is None or col != prev_col:
            start_new = True
        else:
            dy = ln.bbox_pt[1] - prev_ln.bbox_pt[3]
            prev_w = prev_ln.bbox_pt[2] - prev_ln.bbox_pt[0]
            base_left = col_lefts.get(col, prev_ln.bbox_pt[0])
            is_indented = (ln.bbox_pt[0] - base_left) > max(10.0, med_h * 0.9)
            prev_short = prev_w < col_w * 0.62
            if dy > med_h * 0.95 or dy < -med_h * 0.5 or is_indented or prev_short or ln_bold != cur_bold:
                start_new = True
            elif txt.startswith(("-", "—", "–", "•", "1.", "2.", "3.", "(")):
                start_new = True

        if start_new:
            _flush()
            cur_parts = [txt]
            cur_bold = ln_bold
        else:
            cur_parts.append(txt)
        prev_ln = ln
        prev_col = col

    _flush()
    return paras


def export_pdf_to_word(
    doc_model,
    page_indices: Sequence[int],
    out_path: str | Path,
    use_vision_ai: bool = False,
    ai_engine=None,
    ocr_engine=None,
    ocr_dpi: int = 200,
    progress_cb: ProgressCallback = None,
) -> Tuple[bool, str]:
    """Convert selected PDF pages (digital OR scanned!) into an editable Word (.docx or .doc) file,
    preserving fonts, colors, headings, tables, and embedded images."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt, RGBColor

    dest = Path(out_path)
    is_legacy_doc = dest.suffix.lower() == ".doc"
    docx_target = dest.with_suffix(".tmp.docx") if is_legacy_doc else dest

    word_doc = Document()
    # Set clean default A4 page margins & Times New Roman base style
    for sec in word_doc.sections:
        sec.top_margin = Inches(0.75)
        sec.bottom_margin = Inches(0.75)
        sec.left_margin = Inches(0.8)
        sec.right_margin = Inches(0.8)
    normal_style = word_doc.styles["Normal"]
    normal_style.font.name = "Times New Roman"
    normal_style.font.size = Pt(12)

    total = max(1, len(page_indices))
    for step, pno in enumerate(page_indices, start=1):
        page = doc_model.get_page(pno)
        if page is None:
            continue
        if step > 1:
            word_doc.add_page_break()

        if progress_cb:
            progress_cb(f"Đang chuyển đổi sang Word: Trang {pno + 1} ({step}/{total})...", step, total)

        # Case 1: Vision AI Markdown-to-DOCX (great for complex scans/tables)
        if use_vision_ai and ai_engine is not None and ai_engine.is_configured():
            pix = doc_model.render_page_pixmap(pno, zoom=max(1.0, ocr_dpi / 72.0), alpha=False, max_side_px=1800)
            if pix is not None:
                md = ai_engine.ocr_page_with_vision(pix.tobytes("png"))
                _append_markdown_to_docx(word_doc, md)
            continue

        # Inspect text on this page (digital visible runs + invisible OCR runs)
        all_runs = extract_line_runs(page)
        visible_runs = [r for r in all_runs if not r.is_ocr_layer]
        ocr_runs = [r for r in all_runs if r.is_ocr_layer]

        # Case 2: Scanned page needing OCR (no text OR polluted only by broken tiny legacy OCR)
        if (not visible_runs and not ocr_runs) or doc_model.is_scanned_page(pno):
            if ocr_engine is not None:
                ocr_lines = ocr_engine.ocr_pdf_page_offline(page, dpi=ocr_dpi)
                paras = _group_ocr_lines_to_paragraphs(ocr_lines, float(page.rect.width), float(page.rect.height))
                for ptxt, is_b in paras:
                    p = word_doc.add_paragraph()
                    p.paragraph_format.space_after = Pt(4)
                    run = p.add_run(ptxt)
                    run.font.name = "Times New Roman"
                    run.font.size = Pt(12)
                    run.bold = is_b
            else:
                word_doc.add_paragraph(f"(Trang {pno + 1} là ảnh scan chưa được OCR)")
            continue

        # Case 3: Digital OR OCR'd (or mixed Scan+Edited) PDF page -> preserve layout flow
        table_items: List[Tuple[float, pymupdf.Rect, List[List[str]]]] = []
        table_rects: List[pymupdf.Rect] = []
        if visible_runs:
            try:
                finder = page.find_tables()
                for tb in finder.tables:
                    raw_rows = tb.extract()
                    if not raw_rows:
                        continue
                    cleaned = [[_clean_cell(c) for c in r] for r in raw_rows]
                    cleaned = [r for r in cleaned if any(c for c in r)]
                    if cleaned:
                        r_tb = pymupdf.Rect(tb.bbox)
                        table_rects.append(r_tb)
                        table_items.append((r_tb.y0, r_tb, cleaned))
            except Exception:
                pass

        blocks = extract_block_runs(page)
        visible_rects = [pymupdf.Rect(r.bbox) for r in visible_runs]
        page_w = float(page.rect.width)
        page_h = float(page.rect.height)
        # Tuple: (bbox, kind, payload)
        flow_elements: List[Tuple[Tuple[float, float, float, float], str, object]] = []

        for _, r_tb, rows in table_items:
            flow_elements.append(((r_tb.x0, r_tb.y0, r_tb.x1, r_tb.y1), "table", rows))

        for blk in blocks:
            # Skip rotated diagonal background watermarks (e.g. 30-60 deg signature watermarks)
            ang_abs = abs(blk.angle_deg)
            if 15.0 < ang_abs < 75.0 or 105.0 < ang_abs < 165.0:
                continue
            # Skip OCR block only if it duplicates a visible text run at the same spot
            if blk.is_ocr_layer and visible_rects and _rect_inside_any(blk.bbox, visible_rects):
                continue
            if _rect_inside_any(blk.bbox, table_rects):
                continue
            flow_elements.append((blk.bbox, "text", blk))

        # Include non-background embedded figures (skip full-page scan images)
        try:
            for img_info in page.get_images(full=True):
                xref = img_info[0]
                rects = page.get_image_rects(xref)
                for r in rects:
                    if r.width < 24 or r.height < 24:
                        continue
                    if r.width > page_w * 0.92 and r.height > page_h * 0.85:
                        continue
                    img_dict = doc_model.doc.extract_image(xref)
                    if img_dict and img_dict.get("image"):
                        flow_elements.append(((r.x0, r.y0, r.x1, r.y1), "image", (img_dict["image"], r.width)))
        except Exception:
            pass

        # True column-first reading order on 2-page spreads / 2-column layouts
        from src.core.viet_ocr import detect_two_column_split

        x_split = detect_two_column_split([el[0] for el in flow_elements], page_w, page_h)
        if x_split is not None:
            flow_elements.sort(
                key=lambda item: (
                    0 if (item[0][0] + item[0][2]) * 0.5 < x_split else 1,
                    item[0][1],
                    item[0][0],
                )
            )
        else:
            flow_elements.sort(key=lambda item: (item[0][1], item[0][0]))

        idx_el = 0
        while idx_el < len(flow_elements):
            _, kind, payload = flow_elements[idx_el]
            idx_el += 1
            if kind == "table":
                rows_data: List[List[str]] = payload  # type: ignore
                ncols = max(len(r) for r in rows_data)
                wt = word_doc.add_table(rows=len(rows_data), cols=ncols)
                wt.style = "Table Grid"
                for r_i, r_vals in enumerate(rows_data):
                    for c_i in range(ncols):
                        val = r_vals[c_i] if c_i < len(r_vals) else ""
                        cell = wt.cell(r_i, c_i)
                        cell.text = val
                        for para in cell.paragraphs:
                            for run in para.runs:
                                run.font.name = "Times New Roman"
                                run.font.size = Pt(11)
                                if r_i == 0:
                                    run.bold = True
                        if r_i == 0:
                            _set_cell_shading(cell, "E2E8F0")
                word_doc.add_paragraph("")  # subtle spacer after table

            elif kind == "text":
                blk = payload
                # Merge consecutive single-line runs sitting on the exact same baseline (inline bold/italic changes)
                inline_group = [blk]
                while (
                    not blk.is_block
                    and idx_el < len(flow_elements)
                    and flow_elements[idx_el][1] == "text"
                ):
                    nxt = flow_elements[idx_el][2]
                    if nxt.is_block:
                        break
                    prev_b = inline_group[-1]
                    y_diff = abs(nxt.origin[1] - prev_b.origin[1])
                    x_gap = nxt.bbox[0] - prev_b.bbox[2]
                    if (
                        y_diff <= max(2.5, prev_b.font_size * 0.30)
                        and -prev_b.font_size * 0.4 <= x_gap <= min(36.0, page_w * 0.08)
                    ):
                        inline_group.append(nxt)
                        idx_el += 1
                    else:
                        break

                p = word_doc.add_paragraph()
                p.paragraph_format.space_after = Pt(4)
                # Detect centered / right-aligned blocks on the page
                bx0 = min(b.bbox[0] for b in inline_group)
                bx1 = max(b.bbox[2] for b in inline_group)
                left_margin = bx0
                right_margin = max(0.0, page_w - bx1)
                if (bx1 - bx0) < page_w * 0.72:
                    if abs(left_margin - right_margin) <= 28.0 and left_margin > 70.0:
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif left_margin > page_w * 0.45 and right_margin < 95.0:
                        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

                for gi, part_blk in enumerate(inline_group):
                    fam, bold, italic = _canonical_word_font(part_blk.font_name, part_blk.flags)
                    r_f, g_f, b_f = int_color_to_rgb(part_blk.color_int)
                    txt_part = part_blk.text
                    if gi > 0:
                        prev_b = inline_group[gi - 1]
                        if (
                            (part_blk.bbox[0] - prev_b.bbox[2]) > max(1.5, part_blk.font_size * 0.16)
                            and not prev_b.text.endswith(" ")
                            and not txt_part.startswith(" ")
                        ):
                            txt_part = " " + txt_part
                    run = p.add_run(txt_part)
                    run.font.name = fam
                    run.font.size = Pt(max(7.5, min(48.0, round(part_blk.font_size, 1))))
                    run.bold = bold
                    run.italic = italic
                    run.font.color.rgb = RGBColor(
                        int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255))
                    )

            elif kind == "image":
                img_bytes, w_pt = payload  # type: ignore
                try:
                    width_in = max(0.6, min(6.2, float(w_pt) / 72.0))
                    word_doc.add_picture(io.BytesIO(img_bytes), width=Inches(width_in))
                except Exception:
                    pass

    docx_target.parent.mkdir(parents=True, exist_ok=True)
    try:
        word_doc.save(str(docx_target))
        if is_legacy_doc:
            return _convert_docx_to_doc_or_rtf(docx_target, dest)
        return True, f"Đã xuất Word (.docx) thành công ({len(page_indices)} trang): {dest}"
    finally:
        if is_legacy_doc and docx_target.exists():
            try:
                docx_target.unlink()
            except OSError:
                pass
