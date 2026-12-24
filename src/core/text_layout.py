"""Smart PDF text extraction, line/block grouping, safe redaction geometry, and style sampling."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import pymupdf

from src.core.font_manager import _normalize_key, parse_pdf_font_style
from src.core.vn_legacy_encoding import (
    decode_legacy_vn_span,
    detect_legacy_vn_encoding,
    has_potential_legacy_vn_text,
    is_legacy_vn_font,
    avn_mac_vni_to_unicode,
    vni_to_unicode,
    _VNI_CONTENT_SIG_RE,
    _AVN_CONTENT_SIG_RE,
    _has_unicode_vietnamese,
)


def int_color_to_rgb(color_int: int) -> Tuple[float, float, float]:
    """Convert PyMuPDF 24-bit int color (0xRRGGBB) to normalized (r, g, b) floats in [0, 1]."""
    r = ((color_int >> 16) & 0xFF) / 255.0
    g = ((color_int >> 8) & 0xFF) / 255.0
    b = (color_int & 0xFF) / 255.0
    return (r, g, b)


def rgb_to_int_color(rgb: Tuple[float, float, float]) -> int:
    """Convert normalized (r, g, b) floats to 0xRRGGBB integer."""
    r = max(0, min(255, int(round(rgb[0] * 255))))
    g = max(0, min(255, int(round(rgb[1] * 255))))
    b = max(0, min(255, int(round(rgb[2] * 255))))
    return (r << 16) | (g << 8) | b


def normalize_extracted_text(text: str, pdf_font_name: str = "") -> str:
    """Decode legacy Vietnamese 8-bit PDF encodings (VNI/TCVN3) and clean PDF-extracted quirks
    (NBSP, raw tabs/CR control chars, soft-hyphen mapped from TTF hyphen, ligatures)."""
    if not text:
        return ""
    out = text
    # Decode legacy VNI-Windows / Mac-VNI (AVn*) / TCVN3 BEFORE replacing \xad (0xAD is 'ư' in TCVN3!)
    if pdf_font_name and is_legacy_vn_font(pdf_font_name):
        out = decode_legacy_vn_span(out, pdf_font_name)
    elif has_potential_legacy_vn_text(out):
        out = decode_legacy_vn_span(out, "")
    replacements = {
        "\xa0": " ",
        "\t": " ",
        "\r": "",
        "\u200b": "",
        "\ufeff": "",
        "\xad": "-",
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
    }
    for old, new in replacements.items():
        if old in out:
            out = out.replace(old, new)
    return out


@dataclass
class SpanInfo:
    text: str
    bbox: Tuple[float, float, float, float]
    origin: Tuple[float, float]
    font_name: str
    font_size: float
    flags: int
    color_int: int
    direction: Tuple[float, float]
    is_ocr_layer: bool = False


@dataclass
class TextRun:
    """An editable unit on a PDF page: either a smart line run or a multi-line paragraph block."""

    run_id: int
    text: str
    bbox: Tuple[float, float, float, float]
    origin: Tuple[float, float]
    font_name: str
    font_size: float
    flags: int
    color_int: int
    direction: Tuple[float, float] = (1.0, 0.0)
    line_height: float = 0.0
    is_block: bool = False
    line_count: int = 1
    spans: List[SpanInfo] = field(default_factory=list)
    is_ocr_layer: bool = False

    @property
    def color_rgb(self) -> Tuple[float, float, float]:
        return int_color_to_rgb(self.color_int)

    @property
    def rect(self) -> pymupdf.Rect:
        return pymupdf.Rect(self.bbox)

    @property
    def is_horizontal(self) -> bool:
        dx, dy = self.direction
        return abs(dx) >= abs(dy)

    @property
    def angle_deg(self) -> float:
        """Counter-clockwise rotation angle in degrees matching PDF line direction."""
        dx, dy = self.direction
        # In PyMuPDF page coordinates (y downward), normal LTR text has dir=(1, 0) -> 0 deg.
        # Upward vertical text has dir=(0, -1) -> +90 deg CCW.
        ang = math.degrees(math.atan2(-dy, dx))
        # Snap near cardinal angles
        for cardinal in (0.0, 90.0, -90.0, 180.0, -180.0):
            if abs(ang - cardinal) < 1.5:
                return 0.0 if abs(cardinal) == 0.0 else (180.0 if abs(cardinal) == 180.0 else cardinal)
        return ang


def _styles_compatible(a: SpanInfo, b: SpanInfo) -> bool:
    """Return True if two spans can be merged into a single editable line run."""
    if abs(a.font_size - b.font_size) > max(1.0, a.font_size * 0.12):
        return False
    if a.color_int != b.color_int:
        return False
    fam_a, bold_a, ital_a, _, _ = parse_pdf_font_style(a.font_name, a.flags)
    fam_b, bold_b, ital_b, _, _ = parse_pdf_font_style(b.font_name, b.flags)
    if bold_a != bold_b or ital_a != ital_b:
        return False
    if _normalize_key(fam_a) != _normalize_key(fam_b):
        return False
    # Direction check
    if abs(a.direction[0] - b.direction[0]) > 0.05 or abs(a.direction[1] - b.direction[1]) > 0.05:
        return False
    return True


def _union_bbox(bboxes: Sequence[Tuple[float, float, float, float]]) -> Tuple[float, float, float, float]:
    return (
        min(b[0] for b in bboxes),
        min(b[1] for b in bboxes),
        max(b[2] for b in bboxes),
        max(b[3] for b in bboxes),
    )


def _directional_gap(prev: SpanInfo, sp: SpanInfo) -> float:
    """Compute whitespace gap between `prev` and `sp` along their shared reading direction."""
    dx, dy = sp.direction
    if abs(dx) >= abs(dy):
        if abs(dy) < 0.05:
            return (sp.bbox[0] - prev.bbox[2]) if dx >= 0 else (prev.bbox[0] - sp.bbox[2])
        vec_x = sp.origin[0] - prev.origin[0]
        vec_y = sp.origin[1] - prev.origin[1]
        return vec_x * dx + vec_y * dy - (prev.bbox[2] - prev.bbox[0])
    return (sp.bbox[1] - prev.bbox[3]) if dy >= 0 else (prev.bbox[1] - sp.bbox[3])


def _join_line_spans(spans: Sequence[SpanInfo]) -> str:
    """Join reading-order spans into natural editable text, inserting spaces on kerning gaps."""
    if not spans:
        return ""
    parts: List[str] = []
    prev: Optional[SpanInfo] = None
    for sp in spans:
        t = sp.text
        if prev is not None:
            gap = _directional_gap(prev, sp)
            if gap > max(sp.font_size * 0.2, 1.5):
                if parts and not parts[-1].endswith(" ") and not t.startswith(" "):
                    parts.append(" ")
        parts.append(t)
        prev = sp
    return "".join(parts).strip()


def _dominant_span(spans: Sequence[SpanInfo]) -> SpanInfo:
    """Return the span carrying the most non-whitespace characters."""
    return max(spans, key=lambda s: len(s.text.strip()))


def extract_line_runs(page: pymupdf.Page) -> List[TextRun]:
    """Extract editable single-line text runs from a PDF page, merging kerning-split spans
    while keeping separate table columns and distinct styles apart."""
    try:
        # Exclude TEXT_PRESERVE_IMAGES so PyMuPDF never decompresses multi-MB scan images just to read text (50x-500x faster!)
        text_flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        raw_dict = page.get_text("dict", flags=text_flags)
    except Exception:
        return []

    runs: List[TextRun] = []
    next_id = 1
    rot_mod = int(getattr(page, "rotation", 0) or 0) % 360
    rot_mat = page.rotation_matrix if rot_mod != 0 else None

    # Pre-scan obfuscated font names (e.g. FKETZJ+TTE2327520t00) at page level so even short
    # 1-word headings using that font decode 100% consistently to Unicode Vietnamese!
    font_samples: dict[str, list[str]] = {}
    for block in raw_dict.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            for s in line.get("spans", []):
                fn = s.get("font", "")
                if fn and not detect_legacy_vn_encoding(fn):
                    t_raw = s.get("text", "")
                    if t_raw:
                        font_samples.setdefault(fn, []).append(t_raw)
    inferred_font_enc: dict[str, str] = {}
    for fn, parts in font_samples.items():
        joined_fn = "".join(parts)
        if _has_unicode_vietnamese(joined_fn):
            continue
        vni_n = len(_VNI_CONTENT_SIG_RE.findall(joined_fn))
        avn_n = len(_AVN_CONTENT_SIG_RE.findall(joined_fn))
        if vni_n >= 2 and vni_n >= avn_n:
            inferred_font_enc[fn] = "vni"
        elif avn_n >= 3:
            inferred_font_enc[fn] = "avn"

    for block in raw_dict.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            raw_dx, raw_dy = line.get("dir", (1.0, 0.0))
            if rot_mat is not None:
                direction = (
                    float(raw_dx * rot_mat.a + raw_dy * rot_mat.c),
                    float(raw_dx * rot_mat.b + raw_dy * rot_mat.d),
                )
            else:
                direction = (float(raw_dx), float(raw_dy))
            raw_spans: List[SpanInfo] = []
            for s in line.get("spans", []):
                sp_font = s.get("font", "")
                raw_sp_txt = s.get("text", "")
                inf_enc = inferred_font_enc.get(sp_font, "")
                if inf_enc == "vni":
                    raw_sp_txt = vni_to_unicode(raw_sp_txt)
                elif inf_enc == "avn":
                    raw_sp_txt = avn_mac_vni_to_unicode(raw_sp_txt)
                txt = normalize_extracted_text(raw_sp_txt, pdf_font_name=sp_font)
                if not txt or not txt.strip():
                    continue
                if rot_mat is not None:
                    r_vis = pymupdf.Rect(s["bbox"]) * rot_mat
                    o_vis = pymupdf.Point(s["origin"]) * rot_mat
                    bbox = (float(r_vis.x0), float(r_vis.y0), float(r_vis.x1), float(r_vis.y1))
                    origin = (float(o_vis.x), float(o_vis.y))
                else:
                    bbox = tuple(float(v) for v in s["bbox"])
                    origin = tuple(float(v) for v in s["origin"])
                if bbox[2] - bbox[0] <= 0.1 or bbox[3] - bbox[1] <= 0.1:
                    continue
                is_ocr = int(s.get("alpha", 255)) == 0
                raw_spans.append(
                    SpanInfo(
                        text=txt,
                        bbox=bbox,
                        origin=origin,
                        font_name=sp_font,
                        font_size=float(s.get("size", 11.0)),
                        flags=int(s.get("flags", 0)),
                        color_int=int(s.get("color", 0)),
                        direction=direction,
                        is_ocr_layer=is_ocr,
                    )
                )
            if not raw_spans:
                continue

            # Group compatible adjacent spans into runs (do not cross large table column gaps)
            groups: List[List[SpanInfo]] = [[raw_spans[0]]]
            for sp in raw_spans[1:]:
                prev = groups[-1][-1]
                horiz = abs(sp.direction[0]) >= abs(sp.direction[1])
                max_gap = max(prev.font_size * 1.6, 16.0)
                gap = _directional_gap(prev, sp)
                if horiz:
                    dx, dy = sp.direction
                    # Perpendicular baseline distance handles 0°, 180°, AND tilted OCR lines cleanly!
                    vec_x = sp.origin[0] - prev.origin[0]
                    vec_y = sp.origin[1] - prev.origin[1]
                    baseline_diff = abs(vec_y * dx - vec_x * dy)
                    can_merge = (
                        _styles_compatible(prev, sp)
                        and baseline_diff <= max(2.2, prev.font_size * 0.28)
                        and -prev.font_size * 0.5 <= gap <= max_gap
                    )
                else:
                    can_merge = (
                        _styles_compatible(prev, sp)
                        and abs(sp.origin[0] - prev.origin[0]) <= max(2.5, prev.font_size * 0.28)
                        and -prev.font_size * 0.5 <= gap <= max_gap
                    )

                if can_merge:
                    groups[-1].append(sp)
                else:
                    groups.append([sp])

            for grp in groups:
                text = _join_line_spans(grp)
                if not text:
                    continue
                if has_potential_legacy_vn_text(text):
                    text = decode_legacy_vn_span(text, "")
                dom = _dominant_span(grp)
                bbox = _union_bbox([s.bbox for s in grp])
                runs.append(
                    TextRun(
                        run_id=next_id,
                        text=text,
                        bbox=bbox,
                        origin=grp[0].origin,
                        font_name=dom.font_name,
                        font_size=dom.font_size,
                        flags=dom.flags,
                        color_int=dom.color_int,
                        direction=dom.direction,
                        line_height=round(dom.font_size * 1.32, 2),
                        is_block=False,
                        line_count=1,
                        spans=grp,
                        is_ocr_layer=any(sp.is_ocr_layer for sp in grp),
                    )
                )
                next_id += 1

    return runs


def extract_block_runs(page: pymupdf.Page) -> List[TextRun]:
    """Extract multi-line paragraph blocks from a PDF page for block-level editing & reflow."""
    line_runs = extract_line_runs(page)
    if not line_runs:
        return []

    # Sort horizontal runs in true column-first reading order on 2-page spreads / 2-column pages
    horiz_runs = [r for r in line_runs if r.is_horizontal]
    other_runs = [r for r in line_runs if not r.is_horizontal]
    pw = float(page.rect.width)
    ph = float(page.rect.height)
    from src.core.viet_ocr import detect_two_column_split

    x_split = detect_two_column_split([r.bbox for r in horiz_runs], pw, ph)
    if x_split is not None:
        horiz_runs.sort(
            key=lambda r: (
                0 if (r.bbox[0] + r.bbox[2]) * 0.5 < x_split else 1,
                round(r.origin[1], 1),
                round(r.bbox[0], 1),
            )
        )
    else:
        horiz_runs.sort(key=lambda r: (round(r.origin[1], 1), round(r.bbox[0], 1)))

    blocks: List[List[TextRun]] = []
    for run in horiz_runs:
        placed = False
        # Try attaching to the most recent matching paragraph block above
        for blk in reversed(blocks):
            last = blk[-1]
            # Never merge lines across a 2-page spread / column gutter
            if x_split is not None:
                last_col = 0 if (last.bbox[0] + last.bbox[2]) * 0.5 < x_split else 1
                run_col = 0 if (run.bbox[0] + run.bbox[2]) * 0.5 < x_split else 1
                if last_col != run_col:
                    continue
            # Must not be on the same horizontal row (e.g. table column)
            dy = run.origin[1] - last.origin[1]
            if dy <= max(2.0, last.font_size * 0.4):
                continue
            if dy > last.font_size * 2.1:
                continue
            # Check horizontal alignment / overlap (left margin similar or overlapping x-span)
            blk_x0 = min(r.bbox[0] for r in blk)
            blk_x1 = max(r.bbox[2] for r in blk)
            x_overlap = min(blk_x1, run.bbox[2]) - max(blk_x0, run.bbox[0])
            left_close = abs(run.bbox[0] - blk_x0) <= max(last.font_size * 3.0, 36.0)
            if x_overlap <= 0 or not left_close:
                continue
            # Style compatibility with last line
            if not _styles_compatible(last.spans[0], run.spans[0]):
                continue
            blk.append(run)
            placed = True
            break
        if not placed:
            blocks.append([run])

    result: List[TextRun] = []
    next_id = 1
    for blk in blocks:
        all_spans = [sp for r in blk for sp in r.spans]
        dom = _dominant_span(all_spans)
        bbox = _union_bbox([r.bbox for r in blk])
        if len(blk) >= 2:
            diffs = [blk[i + 1].origin[1] - blk[i].origin[1] for i in range(len(blk) - 1)]
            valid_diffs = [d for d in diffs if d > dom.font_size * 0.5]
            line_height = sum(valid_diffs) / len(valid_diffs) if valid_diffs else dom.font_size * 1.32
        else:
            line_height = dom.font_size * 1.32

        combined_text = "\n".join(r.text for r in blk)
        result.append(
            TextRun(
                run_id=next_id,
                text=combined_text,
                bbox=bbox,
                origin=blk[0].origin,
                font_name=dom.font_name,
                font_size=dom.font_size,
                flags=dom.flags,
                color_int=dom.color_int,
                direction=dom.direction,
                line_height=round(line_height, 2),
                is_block=len(blk) > 1,
                line_count=len(blk),
                spans=all_spans,
                is_ocr_layer=any(sp.is_ocr_layer for sp in all_spans),
            )
        )
        next_id += 1

    for r in other_runs:
        result.append(
            TextRun(
                run_id=next_id,
                text=r.text,
                bbox=r.bbox,
                origin=r.origin,
                font_name=r.font_name,
                font_size=r.font_size,
                flags=r.flags,
                color_int=r.color_int,
                direction=r.direction,
                line_height=r.line_height,
                is_block=False,
                line_count=1,
                spans=r.spans,
            )
        )
        next_id += 1

    return result


def compute_safe_redact_rects(
    target: TextRun,
    other_runs: Optional[Sequence[TextRun]] = None,
) -> List[pymupdf.Rect]:
    """Compute tight per-span redaction rectangles that completely remove target text
    WITHOUT clipping adjacent tight lines or neighboring table columns."""
    other_spans: List[SpanInfo] = []
    if other_runs:
        for r in other_runs:
            if r.run_id == target.run_id:
                continue
            other_spans.extend(r.spans)

    rects: List[pymupdf.Rect] = []
    spans = target.spans if target.spans else [
        SpanInfo(
            text=target.text,
            bbox=target.bbox,
            origin=target.origin,
            font_name=target.font_name,
            font_size=target.font_size,
            flags=target.flags,
            color_int=target.color_int,
            direction=target.direction,
        )
    ]

    for sp in spans:
        x0, y0, x1, y1 = sp.bbox
        w = x1 - x0
        h = y1 - y0
        ox, oy = sp.origin
        sz = max(sp.font_size, 4.0)

        if abs(sp.direction[0]) >= abs(sp.direction[1]):
            # Horizontal text: use tight inner x-height band [oy - 0.46*sz, oy - 0.06*sz]
            # Touching the vertical middle of every glyph removes the character cleanly without
            # bleeding into tightly stacked large display headings above or below!
            inset_x = min(0.35, w * 0.12)
            rx0 = x0 + inset_x
            rx1 = x1 - inset_x
            ry0 = max(y0 + min(0.4, h * 0.08), oy - 0.46 * sz)
            ry1 = min(y1 - min(0.4, h * 0.08), oy + 0.04 * sz)
            if ry1 <= ry0 + 0.5:
                mid_y = (y0 + y1) * 0.5
                ry0, ry1 = mid_y - max(0.5, h * 0.2), mid_y + max(0.5, h * 0.2)

            # Clamp strictly against actual neighboring span bboxes above & below!
            for osp in other_spans:
                ox0, oy0, ox1, oy1 = osp.bbox
                if min(rx1, ox1) - max(rx0, ox0) <= 0.5:
                    continue
                o_oy = osp.origin[1]
                if o_oy < oy - 0.5:
                    # Neighbor above: stay strictly below neighbor's bottom bbox (+0.5pt buffer)
                    min_allowed_y0 = oy1 + 0.5
                    if ry0 < min_allowed_y0 < ry1 - 0.5:
                        ry0 = min_allowed_y0
                elif o_oy > oy + 0.5:
                    # Neighbor below: stay strictly above neighbor's top bbox (-0.5pt buffer)
                    max_allowed_y1 = oy0 - 0.5
                    if ry0 + 0.5 < max_allowed_y1 < ry1:
                        ry1 = max_allowed_y1

            if rx1 > rx0 and ry1 > ry0:
                rects.append(pymupdf.Rect(rx0, ry0, rx1, ry1))
        else:
            # Rotated / vertical text: tight uniform inset
            ix = min(0.4, w * 0.15)
            iy = min(0.4, h * 0.15)
            rects.append(pymupdf.Rect(x0 + ix, y0 + iy, x1 - ix, y1 - iy))

    return rects


@dataclass
class SampledStyle:
    font_name: str
    font_size: float
    flags: int
    color_int: int
    line_height: float
    source_desc: str


def sample_style_at_point(runs: Sequence[TextRun], x: float, y: float) -> Optional[SampledStyle]:
    """Find the most relevant existing text style near (x, y) on the page so newly added
    text automatically preserves the page's existing font, size, style, and color."""
    if not runs:
        return None

    best_run: Optional[TextRun] = None
    best_dist = float("inf")

    for r in runs:
        rx0, ry0, rx1, ry1 = r.bbox
        # Distance from point to rectangle
        dx = max(rx0 - x, 0.0, x - rx1)
        dy = max(ry0 - y, 0.0, y - ry1)
        # Slightly prefer runs on the same horizontal band or just above the click
        dist = math.hypot(dx * 0.6, dy)
        if dist < best_dist:
            best_dist = dist
            best_run = r

    if best_run is not None and best_dist <= 160.0:
        return SampledStyle(
            font_name=best_run.font_name,
            font_size=round(best_run.font_size, 1),
            flags=best_run.flags,
            color_int=best_run.color_int,
            line_height=best_run.line_height or round(best_run.font_size * 1.32, 1),
            source_desc="gần vị trí click",
        )

    # Otherwise pick the dominant body font across the page (weighted by char count)
    style_weights: Counter = Counter()
    style_map = {}
    for r in runs:
        key = (r.font_name, round(r.font_size, 1), r.flags, r.color_int)
        style_weights[key] += len(r.text)
        style_map[key] = r

    dom_key, _ = style_weights.most_common(1)[0]
    dom_run = style_map[dom_key]
    return SampledStyle(
        font_name=dom_run.font_name,
        font_size=round(dom_run.font_size, 1),
        flags=dom_run.flags,
        color_int=dom_run.color_int,
        line_height=dom_run.line_height or round(dom_run.font_size * 1.32, 1),
        source_desc="chủ đạo của trang",
    )


def wrap_text_to_width(
    text: str,
    font: pymupdf.Font,
    fontsize: float,
    max_width: float,
) -> List[str]:
    """Word-wrap text using exact PyMuPDF glyph metrics, preserving explicit newlines."""
    if max_width <= fontsize * 2:
        return text.splitlines() or [""]

    wrapped_lines: List[str] = []
    paragraphs = text.split("\n")
    for para in paragraphs:
        if not para:
            wrapped_lines.append("")
            continue
        words = para.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if font.text_length(candidate, fontsize=fontsize) <= max_width:
                current = candidate
            else:
                if current:
                    wrapped_lines.append(current)
                    current = word
                else:
                    # Single very long word -> break by character
                    chunk = ""
                    for ch in word:
                        if chunk and font.text_length(chunk + ch, fontsize=fontsize) > max_width:
                            wrapped_lines.append(chunk)
                            chunk = ch
                        else:
                            chunk += ch
                    current = chunk
        wrapped_lines.append(current)
    return wrapped_lines
