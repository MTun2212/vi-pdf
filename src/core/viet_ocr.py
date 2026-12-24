"""Specialized Hybrid Vietnamese OCR Engine.

Architecture:
  1. Offline CPU Engine (Zero API cost, 100% local after 1st model download):
     - Text Detection: RapidOCR PP-OCRv6_det_small.onnx (~4 MB)
     - Vietnamese Line Recognition: VietOCR W8 KV-Cache ONNX (vgg_transformer,
       233 Vietnamese diacritic tokens, ~38 MB total, persistently cached in
       %LOCALAPPDATA%/PDFStudio/ocr_models).
     - Clean Word-Space Wide-Line Splitter: Prevents VietOCR max-width truncation
       by splitting ultra-wide lines strictly at the midpoint of the widest
       contiguous low-ink word-space gap with clean background padding.
  2. Hybrid AI Refinement:
     - Runs Offline Det + VietOCR for pixel-accurate bounding boxes, then passes
       the numbered line list to the configured AI provider to fix any subtle
       tone-mark / OCR typos while preserving 1-to-1 bounding boxes.
  3. Vision AI OCR:
     - Sends high-resolution page PNG directly to Vision AI (Gemini / OpenAI /
       Ollama Vision) for severely degraded, handwritten, or stamped scans.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import onnxruntime as ort
import pymupdf
import requests
from PIL import Image

ProgressCallback = Optional[Callable[[str, int, int], None]]

_VIETOCR_BASE_URL = "https://huggingface.co/dzngo/vietocr-models/resolve/main/vietocr/"
_VIETOCR_FILES = (
    "encoder_w8.onnx",
    "decoder_init_w8.onnx",
    "decoder_step_w8.onnx",
    "vocab.txt",
)

# Direct download URL for RapidOCR PP-OCRv6 small detector (persisted outside _MEIPASS!)
_DET_FILENAME = "PP-OCRv6_det_small.onnx"
_DET_URLS = (
    "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
    "https://huggingface.co/SWHL/RapidOCR/resolve/main/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
)

# Strict SHA-256 integrity hashes for every downloaded OCR model & vocab file
_EXPECTED_SHA256: Dict[str, str] = {
    "encoder_w8.onnx": "30f214dfc30b7b6b57a8b3e35dc42e0ad10457306be4f6b6a062184889d135bd",
    "decoder_init_w8.onnx": "589b29b5abedc38eb407bc6940f23c9b199191db06c7ec8278b37933bbf393b2",
    "decoder_step_w8.onnx": "b2f1aac545026b030fd0326205e6415db9a8b64a3c4b57363c2f0f19c28c7a4b",
    "vocab.txt": "48795e0b373d0e0eeb1acbfc6b0cb067b179375250ab5a78066e436256693d7c",
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
}
_MAX_MODEL_BYTES = 80 * 1024 * 1024  # 80 MB safety cap per downloaded file


def _verify_sha256(path: Path, expected_hex: Optional[str]) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    if not expected_hex:
        return True
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected_hex.lower()


def _suppress_red_stamps(img_rgb: np.ndarray) -> np.ndarray:
    """Suppress vivid red office stamps (dấu đỏ / dấu ĐẾN) toward local paper luminance
    while preserving black printed text underneath."""
    r = img_rgb[:, :, 0].astype(np.int16)
    g = img_rgb[:, :, 1].astype(np.int16)
    b = img_rgb[:, :, 2].astype(np.int16)
    max_gb = np.maximum(g, b)
    min_gb = np.minimum(g, b)
    # Red stamp ink: strong red excess over G/B, not dark black text (where R is low)
    is_red = (r > 125) & ((r - max_gb) > 36) & (min_gb > 55)
    if not np.any(is_red):
        return img_rgb
    out = img_rgb.copy()
    bg_r = int(np.percentile(img_rgb[:, :, 0], 92))
    bg_g = int(np.percentile(img_rgb[:, :, 1], 92))
    bg_b = int(np.percentile(img_rgb[:, :, 2], 92))
    out[is_red, 0] = bg_r
    out[is_red, 1] = bg_g
    out[is_red, 2] = bg_b
    return out


def compute_adaptive_ocr_dpi(page: pymupdf.Page, requested_dpi: int = 200) -> int:
    """Ensure small-point & micro-page scanned PDFs (e.g., 89x102pt or 288x398pt) render at
    crisp pixel resolution (~1650px long side, up to 900 DPI on micro-pages) while capping
    giant canvases (e.g., 2802x2049pt) to <=2800px long side for fast, sharp OCR."""
    long_pt = max(float(page.rect.width), float(page.rect.height), 1.0)
    base_px = long_pt * requested_dpi / 72.0
    if base_px < 1650.0:
        needed = int(round(1650.0 * 72.0 / long_pt))
        max_dpi = 900 if long_pt < 220.0 else 450
        return max(requested_dpi, min(max_dpi, needed))
    if base_px > 2800.0:
        capped = int(round(2800.0 * 72.0 / long_pt))
        return max(40, min(requested_dpi, capped))
    return requested_dpi


@dataclass
class OCRLine:
    """Single recognized text line in PDF page point coordinates."""

    text: str
    bbox_pt: Tuple[float, float, float, float]  # (x0, y0, x1, y1) in PDF points
    confidence: float
    source: str = "vietocr"  # 'vietocr' | 'hybrid_ai' | 'vision_ai'
    angle_deg: float = 0.0  # CCW baseline tilt in degrees (0 = horizontal)
    quad_pt: Optional[Tuple[Tuple[float, float], ...]] = None  # 4 ordered corners (TL, TR, BR, BL)
    est_font_size: float = 0.0  # Calibrated printed font size in PDF points
    is_bold: bool = False


def enhance_scan_for_ocr(img_rgb: np.ndarray) -> np.ndarray:
    """Adaptive illumination flattening & faint-ink contrast boost for aged/yellowed/shadowed book scans.
    Automatically skips already-clean high-contrast B&W scans to preserve crisp glyph edges."""
    if img_rgb.ndim != 3 or img_rgb.shape[2] < 3:
        return img_rgb
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    if h < 32 or w < 32:
        return img_rgb

    p5, p85 = np.percentile(gray, [5, 85])
    quad_meds = [
        float(np.median(gray[: h // 2, : w // 2])),
        float(np.median(gray[: h // 2, w // 2 :])),
        float(np.median(gray[h // 2 :, : w // 2])),
        float(np.median(gray[h // 2 :, w // 2 :])),
    ]
    illum_spread = max(quad_meds) - min(quad_meds)
    # Already crisp high-contrast B&W page -> return untouched
    if p85 >= 235 and p5 <= 50 and illum_spread < 15.0:
        return img_rgb

    # Fast downscaled morphological-close + Gaussian background surface estimation
    scale = 0.25
    sw, sh = max(16, int(w * scale)), max(16, int(h * scale))
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(15, (min(sh, sw) // 14) | 1)
    mk = max(5, (k // 4) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (mk, mk))
    bg_small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    bg_small = cv2.GaussianBlur(bg_small, (k, k), 0)
    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    bg = np.maximum(bg, 45.0)

    # Flatten uneven lighting, dark book-spine shadows, and yellowed/brown paper tint
    norm = np.clip((gray.astype(np.float32) / bg) * 255.0, 0.0, 255.0)

    # Soft contrast stretch (p02..p90): removes reverse bleed-through without eroding faint 1930s strokes
    np2, np90 = np.percentile(norm, [2, 90])
    if np90 - np2 > 18.0:
        lo = max(0.0, float(np2) - 6.0)
        hi = min(255.0, float(np90) + 6.0)
        stretched = np.clip((norm - lo) * 255.0 / max(15.0, hi - lo), 0.0, 255.0).astype(np.uint8)
    else:
        stretched = norm.astype(np.uint8)
    return cv2.cvtColor(stretched, cv2.COLOR_GRAY2RGB)


def _order_quad_points(poly) -> np.ndarray:
    """Order 4 polygon vertices deterministically as [TL, TR, BR, BL]."""
    pts = np.array(poly, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    diff = np.diff(pts, axis=1).ravel()
    tl = pts[int(np.argmin(s))]
    br = pts[int(np.argmax(s))]
    tr = pts[int(np.argmin(diff))]
    bl = pts[int(np.argmax(diff))]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _crop_quad_rectified(img_np: np.ndarray, ordered_quad: np.ndarray) -> Tuple[Image.Image, float]:
    """Perspective-rectify a 4-point text polygon so tilted/curved lines become 100% horizontal
    without capturing neighbor lines above or below. Returns (pil_crop, baseline_angle_deg)."""
    tl, tr, br, bl = ordered_quad
    w_top = float(np.linalg.norm(tr - tl))
    w_bot = float(np.linalg.norm(br - bl))
    h_left = float(np.linalg.norm(bl - tl))
    h_right = float(np.linalg.norm(br - tr))
    w = max(8.0, max(w_top, w_bot))
    h = max(8.0, max(h_left, h_right))

    dx = float(tr[0] - tl[0])
    dy = float(tr[1] - tl[1])
    # PDF coordinates have y downward -> CCW tilt (rising to right) is positive angle_deg
    angle_deg = math.degrees(math.atan2(-dy, max(1e-5, abs(dx)) if dx >= 0 else dx))
    if abs(angle_deg) < 1.2 or abs(angle_deg) > 25.0:
        angle_deg = 0.0

    # Local tangent (u) and downward normal (v) vectors
    u = (tr - tl) / max(1e-5, w_top)
    v = (bl - tl) / max(1e-5, h_left)
    pad_u = max(4.0, h * 0.10)
    pad_v = max(2.0, h * 0.08)

    src_quad = np.array(
        [
            tl - u * pad_u - v * pad_v,
            tr + u * pad_u - v * pad_v,
            br + u * pad_u + v * pad_v,
            bl - u * pad_u + v * pad_v,
        ],
        dtype=np.float32,
    )
    dst_w = max(8, int(round(w + 2.0 * pad_u)))
    dst_h = max(8, int(round(h + 2.0 * pad_v)))
    dst_quad = np.array(
        [[0, 0], [dst_w - 1, 0], [dst_w - 1, dst_h - 1], [0, dst_h - 1]],
        dtype=np.float32,
    )

    ih, iw = img_np.shape[:2]
    ry0 = max(0, int(min(ordered_quad[:, 1])))
    ry1 = min(ih, int(max(ordered_quad[:, 1])) + 1)
    rx0 = max(0, int(min(ordered_quad[:, 0])))
    rx1 = min(iw, int(max(ordered_quad[:, 0])) + 1)
    patch = img_np[ry0:ry1, rx0:rx1]
    if patch.size > 0:
        border_val = tuple(int(c) for c in np.percentile(patch.reshape(-1, 3), 88, axis=0))
    else:
        border_val = (255, 255, 255)

    M = cv2.getPerspectiveTransform(src_quad, dst_quad)
    warped = cv2.warpPerspective(
        img_np,
        M,
        (dst_w, dst_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border_val,
    )
    return Image.fromarray(warped), round(angle_deg, 2)


def _estimate_line_style(
    pil_crop: Image.Image, box_h_pt: float, page_h_pt: float = 842.0
) -> Tuple[float, bool]:
    """Estimate printed font size (in PDF points) and bold weight from actual dark ink pixels.
    Scales cleanly across micro-pages (89x102pt) and giant (2802x2049pt) scanned canvases."""
    min_fs = max(1.8, min(4.2, float(page_h_pt) * 0.008))
    max_fs = max(96.0, float(page_h_pt) * 0.14)
    try:
        gray = np.asarray(pil_crop.convert("L"), dtype=np.float32)
        h, w = gray.shape
        if h < 6 or w < 6:
            return round(max(min_fs, min(max_fs, box_h_pt * 0.72)), 1), False
        p85 = float(np.percentile(gray, 85))
        p10 = float(np.percentile(gray, 10))
        thresh = p85 - max(22.0, (p85 - p10) * 0.42)
        mask = gray < thresh
        row_counts = mask.sum(axis=1)
        active_rows = np.where(row_counts >= max(2, int(w * 0.015)))[0]
        if len(active_rows) >= 4:
            ink_h_frac = float(active_rows[-1] - active_rows[0] + 1) / float(h)
            # Tight ink span typically covers ~72% of nominal em-square (ascender + descender)
            scale = max(0.56, min(0.84, ink_h_frac * 0.96))
            est_size = max(min_fs, min(max_fs, box_h_pt * scale))
            ink_band = mask[active_rows[0] : active_rows[-1] + 1, :]
            active_cols = np.where(ink_band.sum(axis=0) > 0)[0]
            if len(active_cols) >= 6:
                sub = ink_band[:, active_cols[0] : active_cols[-1] + 1]
                fill_ratio = float(sub.mean())
                is_bold = fill_ratio > 0.34 and (w / max(1.0, float(h))) < 14.0
                return round(est_size, 1), is_bold
            return round(est_size, 1), False
    except Exception:
        pass
    return round(max(min_fs, min(max_fs, box_h_pt * 0.72)), 1), False


def detect_two_column_split(
    bboxes: Sequence[Tuple[float, float, float, float]],
    page_w: float,
    page_h: float,
) -> Optional[float]:
    """Detect whether a page is a 2-page book spread or 2-column layout (even with
    asymmetric book-spine margins). Returns the exact midpoint x-coordinate of the
    widest clean vertical gutter valley, or None."""
    n = len(bboxes)
    if n < 8 or page_w <= 0 or page_h <= 0:
        return None

    is_landscape = page_w > page_h * 1.05
    max_cross_ratio = 0.14 if is_landscape else 0.08
    best_x: Optional[float] = None
    # Minimize cross_n first, then MAXIMIZE actual gutter clearance width, then prefer near center
    best_score = (10**9, 10**9, 10**9)

    for pct in range(36, 65):
        x = page_w * (pct / 100.0)
        left_boxes = []
        right_boxes = []
        cross_n = 0
        for b in bboxes:
            if b[2] <= x + page_w * 0.004:
                left_boxes.append(b)
            elif b[0] >= x - page_w * 0.004:
                right_boxes.append(b)
            else:
                cross_n += 1
        if len(left_boxes) < 4 or len(right_boxes) < 4:
            continue
        if (cross_n / n) > max_cross_ratio:
            continue

        # Measure true clean gutter gap between 85th-pct left right-edge & 15th-pct right left-edge
        l_edges = sorted(b[2] for b in left_boxes)
        r_edges = sorted(b[0] for b in right_boxes)
        l_p85 = l_edges[min(len(l_edges) - 1, int(len(l_edges) * 0.85))]
        r_p15 = r_edges[max(0, int(len(r_edges) * 0.15))]
        gap_w = r_p15 - l_p85
        if gap_w < max(3.0, page_w * 0.006):
            continue

        mid_gutter = (l_p85 + r_p15) * 0.5
        # Verify median separation cleanly holds at the computed midpoint
        l_med = l_edges[len(l_edges) // 2]
        r_med = r_edges[len(r_edges) // 2]
        if l_med >= mid_gutter or r_med <= mid_gutter:
            continue

        score = (cross_n, -round(gap_w, 1), abs(pct - 50))
        if score < best_score:
            best_score = score
            best_x = mid_gutter

    return best_x


def _filter_edge_sliver_noise(
    items: List[Tuple[float, float, float, float, np.ndarray]],
    img_w: float,
    img_h: float,
) -> List[Tuple[float, float, float, float, np.ndarray]]:
    """Filter cut-off fragments of an adjacent book page hugging x=0 or x=W on photographed scans."""
    if len(items) < 8 or img_w <= 0:
        return items
    # Compute typical body left/right bounds from substantial lines (width >= 15% of page)
    wide = [it for it in items if (it[2] - it[0]) >= img_w * 0.15]
    if len(wide) < 4:
        return items
    body_left = float(np.percentile([it[0] for it in wide], 15))
    body_right = float(np.percentile([it[2] for it in wide], 85))

    kept = []
    edge_tol = max(4.5, img_w * 0.016)
    sep_tol = img_w * 0.004
    for it in items:
        x0, y0, x1, y1, _ = it
        w = x1 - x0
        # Sliver flush against left edge clearly separated from main page body
        if x0 <= edge_tol and x1 < body_left - sep_tol and w < img_w * 0.08:
            continue
        # Sliver flush against right edge clearly separated from main page body
        if x1 >= img_w - edge_tol and x0 > body_right + sep_tol and w < img_w * 0.08:
            continue
        kept.append(it)
    return kept or items


def _sort_boxes_reading_order(
    items: List[Tuple[float, float, float, float, np.ndarray]],
    img_w: float,
    img_h: float,
) -> List[Tuple[float, float, float, float, np.ndarray]]:
    """Sort detected text lines in natural reading order:
    Full Left Page/Column top-to-bottom -> Full Right Page/Column top-to-bottom on spreads
    and 2-column pages (including partial-page 2-column signature/footer zones on official
    Vietnamese decrees), or skew-compensated adaptive row-grouped order on single-column pages."""
    if len(items) <= 1:
        return items

    # Estimate median page skew angle from wide lines so tilted footnotes/lines sort in exact visual order
    angles = []
    for x0, y0, x1, y1, quad in items:
        if (x1 - x0) >= img_w * 0.18:
            tl, tr = quad[0], quad[1]
            dx = float(tr[0] - tl[0])
            dy = float(tr[1] - tl[1])
            if dx > 10.0:
                ang = math.degrees(math.atan2(dy, dx))  # image coords (y down)
                if abs(ang) <= 15.0:
                    angles.append(ang)
    med_ang_rad = math.radians(float(np.median(angles))) if len(angles) >= 4 else 0.0
    if abs(math.degrees(med_ang_rad)) < 0.8:
        med_ang_rad = 0.0
    cos_a = math.cos(-med_ang_rad)
    sin_a = math.sin(-med_ang_rad)
    cx_img, cy_img = img_w * 0.5, img_h * 0.5

    def _deskew_yc(it: Tuple[float, float, float, float, np.ndarray]) -> float:
        xc = (it[0] + it[2]) * 0.5 - cx_img
        yc = (it[1] + it[3]) * 0.5 - cy_img
        return xc * sin_a + yc * cos_a + cy_img

    heights = sorted(max(6.0, it[3] - it[1]) for it in items)
    med_h = heights[len(heights) // 2]
    row_tol = max(8.0, med_h * 0.48)

    def _sort_col(col_items: List[Tuple[float, float, float, float, np.ndarray]]):
        col_items = sorted(col_items, key=_deskew_yc)
        rows: List[List[Tuple[float, float, float, float, np.ndarray]]] = []
        for it in col_items:
            yc = _deskew_yc(it)
            if rows:
                prev_yc = sum(_deskew_yc(r) for r in rows[-1]) / len(rows[-1])
                if abs(yc - prev_yc) <= row_tol:
                    rows[-1].append(it)
                    continue
            rows.append([it])
        out = []
        for r in rows:
            r.sort(key=lambda it: it[0])
            out.extend(r)
        return out

    bboxes = [(it[0], it[1], it[2], it[3]) for it in items]
    x_split = detect_two_column_split(bboxes, img_w, img_h)
    if x_split is not None:
        # Separate full-width banners above columns, left column, right column, and full-width footers below
        non_cross = [it for it in items if not (it[0] < x_split - img_w * 0.015 and it[2] > x_split + img_w * 0.015)]
        col_top_y = min((it[1] for it in non_cross), default=0.0)
        col_bot_y = max((it[3] for it in non_cross), default=img_h)
        left_col, right_col, top_banners, bot_footers = [], [], [], []
        for it in items:
            x0, y0, x1, y1, _ = it
            crosses = x0 < x_split - img_w * 0.015 and x1 > x_split + img_w * 0.015
            if crosses and y0 <= col_top_y + med_h * 3.0:
                top_banners.append(it)
            elif crosses and y1 >= col_bot_y - med_h * 2.5:
                bot_footers.append(it)
            elif (x0 + x1) * 0.5 < x_split:
                left_col.append(it)
            else:
                right_col.append(it)
        # Keep short headings sitting ABOVE a full-width banner (e.g. "CHƯƠNG I" above chapter title) in banner section
        if top_banners:
            banner_bot = max(it[3] for it in top_banners)
            above_l = [it for it in left_col if it[3] <= banner_bot]
            above_r = [it for it in right_col if it[3] <= banner_bot]
            if above_l or above_r:
                top_banners.extend(above_l + above_r)
                left_col = [it for it in left_col if it[3] > banner_bot]
                right_col = [it for it in right_col if it[3] > banner_bot]
        return _sort_col(top_banners) + _sort_col(left_col) + _sort_col(right_col) + _sort_col(bot_footers)

    # Regional 2-column zone check: handle official documents with full-width body on top
    # and a distinct 2-column zone below (e.g. "Nơi nhận:" on left + "TM. CHÍNH PHỦ / Chữ ký" on right)
    sorted_all = _sort_col(items)
    mid_x = img_w * 0.52
    last_cross_idx = -1
    for i, it in enumerate(sorted_all):
        if it[0] < mid_x and it[2] > mid_x:
            last_cross_idx = i
    tail = sorted_all[last_cross_idx + 1 :]
    if len(tail) >= 6:
        t_left = [it for it in tail if it[2] <= mid_x]
        t_right = [it for it in tail if it[0] >= mid_x]
        if len(t_left) >= 3 and len(t_right) >= 2 and (len(t_left) + len(t_right)) == len(tail):
            # Confirm vertical overlap between the two bottom blocks (true side-by-side columns)
            ly0, ly1 = min(it[1] for it in t_left), max(it[3] for it in t_left)
            ry0, ry1 = min(it[1] for it in t_right), max(it[3] for it in t_right)
            if min(ly1, ry1) - max(ly0, ry0) > med_h * 1.5:
                return sorted_all[: last_cross_idx + 1] + _sort_col(t_left) + _sort_col(t_right)

    return sorted_all


def get_user_ocr_models_dir() -> Path:
    """Return user-writable `%LOCALAPPDATA%/PDFStudio/ocr_models` directory."""
    base = Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))
    return base / "PDFStudio" / "ocr_models"


def _all_models_verified(models_dir: Path) -> bool:
    """Return True iff every required OCR weight file exists and matches its pinned SHA-256."""
    viet_dir = models_dir / "vietocr_w8"
    det_path = models_dir / "det" / _DET_FILENAME
    for fn in _VIETOCR_FILES:
        if not _verify_sha256(viet_dir / fn, _EXPECTED_SHA256.get(fn)):
            return False
    return _verify_sha256(det_path, _EXPECTED_SHA256.get(_DET_FILENAME))


def _is_dir_writable(d: Path) -> bool:
    """Safely probe whether directory (or nearest existing parent) is writable (MSIX WindowsApps is read-only)."""
    probe = d
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        probe.mkdir(parents=True, exist_ok=True)
        test_file = probe / f".write_probe_{os.getpid()}.tmp"
        test_file.write_bytes(b"ok")
        test_file.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_ocr_models_dir() -> Path:
    """Resolve persistent OCR models directory.
    Prefers a complete SHA-256-verified bundled/sibling `ocr_models/` next to PDF_Studio.exe
    (ideal for read-only MSIX / WindowsApps installs and offline portable USB sharing),
    otherwise uses user-writable `%LOCALAPPDATA%/PDFStudio/ocr_models`."""
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "ocr_models")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "ocr_models")
    for cand in candidates:
        if cand.is_dir() and _all_models_verified(cand):
            return cand
    d = get_user_ocr_models_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _download_file(
    url: str,
    dest: Path,
    label: str,
    expected_sha256: Optional[str] = None,
    progress_cb: ProgressCallback = None,
) -> None:
    if not url.startswith("https://"):
        raise ValueError("Chỉ cho phép tải model qua kết nối HTTPS bảo mật.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        hasher = hashlib.sha256()
        with requests.get(url, stream=True, timeout=120, verify=True) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", "0") or 0)
            if total > _MAX_MODEL_BYTES:
                raise RuntimeError("Kích thước tệp model vượt quá giới hạn an toàn.")
            done = 0
            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=128 * 1024):
                    if not chunk:
                        continue
                    done += len(chunk)
                    if done > _MAX_MODEL_BYTES:
                        raise RuntimeError("Kích thước tệp model vượt quá giới hạn an toàn.")
                    f.write(chunk)
                    hasher.update(chunk)
                    if progress_cb and total > 0:
                        pct = min(99, int(done * 100 / total))
                        progress_cb(f"Đang tải model OCR ({label}): {pct}%", pct, 100)
        if expected_sha256 and hasher.hexdigest().lower() != expected_sha256.lower():
            raise RuntimeError(f"Kiểm tra toàn vẹn SHA-256 thất bại cho {label}. Đã hủy tệp tải về.")
        os.replace(str(tmp), str(dest))
    except requests.RequestException as exc:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise RuntimeError(
            f"Không thể kết nối mạng để tải model OCR ({label}). "
            f"Hãy kiểm tra Internet hoặc đặt thư mục 'ocr_models' cạnh PDF_Studio.exe. ({type(exc).__name__})"
        ) from exc
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def _clean_ocr_punctuation(text: str) -> str:
    """Apply conservative, zero-hallucination fixes for known VietOCR vocab gaps
    (VietOCR's 233-token vocab lacks curly quotes “ ” and em/en dashes — –, mapping them to ?)."""
    s = (text or "").strip()
    if not s or "?" not in s:
        return s
    # Page numbers flanked by em-dashes: "?71 ?", "?19?", "? 24 ?" -> "— 71 —"
    m_pg = re.match(r"^\?\s*(\d{1,4})\s*\??$", s)
    if m_pg:
        return f"— {m_pg.group(1)} —"
    # Opening dialogue em-dash at line start: "?Tôi..." -> "— Tôi..."
    s = re.sub(r"^\?([A-ZÀ-Ỹ][a-zà-ỹ])", r"— \1", s)
    # Quoted phrases misread with paired ?: " ?Bản gốc văn bản?" -> " “Bản gốc văn bản”"
    s = re.sub(r"(?:(?<=^)|(?<=\s))\?([^\s?][^?]{1,48}[^\s?])\?", r"“\1”", s)
    # Standalone '?' surrounded by spaces inside a Vietnamese phrase is an en-dash:
    # "Độc lập ? Tự do ? Hạnh phúc" -> "Độc lập – Tự do – Hạnh phúc"
    s = re.sub(r"\s+\?\s+", " – ", s)
    # Hyphen/en-dash between two lowercase letters: "real-estate?related" -> "real-estate–related"
    s = re.sub(r"(?<=[a-zà-ỹ])\?(?=[a-zà-ỹ])", "–", s)
    return s


def _is_noise_hallucination(text: str, conf: float, box_w_px: float, box_h_px: float) -> bool:
    """Filter low-confidence non-text hallucinations from seals, coats-of-arms, and border ink specks."""
    s = (text or "").strip()
    if not s:
        return True
    if conf < 0.42:
        return True
    aspect = box_w_px / max(1.0, box_h_px)
    # Square/tall emblem/seal crop producing low-confidence gibberish (e.g. 'Charms' on a round seal)
    if aspect < 1.45 and conf < 0.56 and not s.isdigit():
        return True
    # Tiny 1-2 char non-alnum or stray single letter at low confidence (border ink specks like '%', 's')
    if len(s) <= 2 and not s.isdigit() and conf < 0.65:
        if all(not c.isalnum() for c in s) or (len(s) == 1 and conf < 0.55):
            return True
    return False


def _split_wide_line_clean(pil_crop: Image.Image, max_aspect: float = 12.5) -> List[Image.Image]:
    """Split ultra-wide line crops strictly at the midpoint of the widest contiguous
    word-space gap (zero overlap + clean background padding) so VietOCR never truncates
    or duplicates seam characters."""
    w, h = pil_crop.size
    if h <= 0 or (w / h) <= max_aspect:
        return [pil_crop]

    gray = np.asarray(pil_crop.convert("L"), dtype=np.float32)
    # Background luminance estimated from 90th percentile
    bg_lum = float(np.percentile(gray, 90))
    # Per-column dark ink strength above background noise
    ink = np.mean(np.maximum(0.0, bg_lum - gray), axis=0)

    lo = max(int(w * 0.25), 12)
    hi = min(int(w * 0.75), w - 12)
    if hi <= lo + 6:
        return [pil_crop]

    # Identify quiet background columns (ink near zero)
    quiet_thresh = max(3.0, float(np.percentile(ink[lo:hi], 20)) + 2.5)
    is_quiet = ink[lo:hi] <= quiet_thresh

    # Find contiguous runs of quiet columns (actual inter-word spaces)
    runs: List[Tuple[int, int, int]] = []  # (start_abs, end_abs, length)
    cur_start: Optional[int] = None
    for idx, q in enumerate(is_quiet):
        if q and cur_start is None:
            cur_start = idx
        elif not q and cur_start is not None:
            runs.append((lo + cur_start, lo + idx, idx - cur_start))
            cur_start = None
    if cur_start is not None:
        runs.append((lo + cur_start, hi, len(is_quiet) - cur_start))

    mid = w * 0.5
    if runs:
        # Prefer wide word spaces (>= 4px) closest to center
        wide_runs = [r for r in runs if r[2] >= 4]
        pool = wide_runs if wide_runs else runs
        best = max(pool, key=lambda r: (r[2] * 1.5) - abs(((r[0] + r[1]) * 0.5) - mid) * 0.04)
        split_x = int(round((best[0] + best[1]) * 0.5))
    else:
        # Fallback: absolute lowest-ink column near center
        split_x = lo + int(np.argmin(ink[lo:hi]))

    # Estimate median RGB border color to cleanly pad the split edge by 4px
    arr_rgb = np.asarray(pil_crop.convert("RGB"))
    bg_rgb = tuple(int(np.percentile(arr_rgb[:, :, c], 90)) for c in range(3))

    def _pad_lr(im: Image.Image, pad: int = 4) -> Image.Image:
        canvas = Image.new("RGB", (im.width + pad * 2, im.height), bg_rgb)
        canvas.paste(im, (pad, 0))
        return canvas

    left = _pad_lr(pil_crop.crop((0, 0, split_x, h)), pad=4)
    right = _pad_lr(pil_crop.crop((split_x, 0, w, h)), pad=4)
    return _split_wide_line_clean(left, max_aspect) + _split_wide_line_clean(right, max_aspect)


class VietOCREngine:
    """Lazy-loaded Hybrid Specialized Vietnamese OCR Engine (RapidOCR Det + VietOCR W8 ONNX)."""

    SOS_TOKEN = 1
    EOS_TOKEN = 2

    def __init__(self, models_dir: Optional[Path] = None) -> None:
        self.models_dir = models_dir or get_ocr_models_dir()
        self.viet_dir = self.models_dir / "vietocr_w8"
        self.det_path = self.models_dir / "det" / _DET_FILENAME

        self._det_engine = None
        self._enc_sess: Optional[ort.InferenceSession] = None
        self._init_sess: Optional[ort.InferenceSession] = None
        self._step_sess: Optional[ort.InferenceSession] = None
        self._vocab: List[str] = []

    def models_ready(self) -> bool:
        viet_ok = all((self.viet_dir / fn).is_file() for fn in _VIETOCR_FILES)
        det_ok = self.det_path.is_file()
        return viet_ok and det_ok

    def ensure_models(self, progress_cb: ProgressCallback = None) -> None:
        """Verify bundled or cached ONNX weights; download missing weights into user-writable storage.
        Never writes to read-only install directories (MSIX / WindowsApps safe)."""
        if _all_models_verified(self.models_dir):
            return

        # If configured directory is read-only (e.g. partial bundled folder inside WindowsApps),
        # fall back seamlessly to user-writable %LOCALAPPDATA%\PDFStudio\ocr_models.
        if not _is_dir_writable(self.models_dir):
            self.models_dir = get_user_ocr_models_dir()
            self.viet_dir = self.models_dir / "vietocr_w8"
            self.det_path = self.models_dir / "det" / _DET_FILENAME
            if _all_models_verified(self.models_dir):
                return

        # 1. VietOCR W8 weights (~38 MB)
        self.viet_dir.mkdir(parents=True, exist_ok=True)
        for fn in _VIETOCR_FILES:
            dest = self.viet_dir / fn
            exp_hash = _EXPECTED_SHA256.get(fn)
            if not _verify_sha256(dest, exp_hash):
                _download_file(_VIETOCR_BASE_URL + fn, dest, f"VietOCR {fn}", exp_hash, progress_cb)

        # 2. RapidOCR PP-OCRv6 detector (~9.5 MB)
        det_hash = _EXPECTED_SHA256.get(_DET_FILENAME)
        if not _verify_sha256(self.det_path, det_hash):
            # Reuse cached detector inside RapidOCR package if already downloaded locally & valid
            try:
                import rapidocr

                pkg_det = Path(rapidocr.__file__).resolve().parent / "models" / _DET_FILENAME
                if _verify_sha256(pkg_det, det_hash):
                    self.det_path.parent.mkdir(parents=True, exist_ok=True)
                    self.det_path.write_bytes(pkg_det.read_bytes())
            except Exception:
                pass

        if not _verify_sha256(self.det_path, det_hash):
            last_err = None
            for url in _DET_URLS:
                try:
                    _download_file(url, self.det_path, "Text Detector", det_hash, progress_cb)
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
            if last_err is not None:
                raise RuntimeError(f"Không thể tải model phát hiện dòng chữ OCR: {last_err}")

    def _load_sessions(self, progress_cb: ProgressCallback = None) -> None:
        if self._det_engine is not None and self._enc_sess is not None:
            return
        self.ensure_models(progress_cb)

        if progress_cb:
            progress_cb("Đang khởi tạo bộ nhận diện OCR Tiếng Việt...", 0, 100)

        from rapidocr import EngineType, ModelType, OCRVersion, RapidOCR

        self._det_engine = RapidOCR(
            params={
                "Global.use_det": True,
                "Global.use_cls": False,
                "Global.use_rec": False,
                "Det.engine_type": EngineType.ONNXRUNTIME,
                "Det.ocr_version": OCRVersion.PPOCRV6,
                "Det.lang_type": "vi",
                "Det.model_type": ModelType.SMALL,
                "Det.model_path": str(self.det_path),
                "Det.limit_type": "max",
                "Det.limit_side_len": 1600,
                "Det.box_thresh": 0.42,
            }
        )

        so = ort.SessionOptions()
        # Benchmarked optimal on CPU for batch=1 autoregressive transformer: 2 intra-op threads (~2.5x faster than 8!)
        so.intra_op_num_threads = max(1, min(2, os.cpu_count() or 2))
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self._enc_sess = ort.InferenceSession(
            str(self.viet_dir / "encoder_w8.onnx"), sess_options=so, providers=["CPUExecutionProvider"]
        )
        self._init_sess = ort.InferenceSession(
            str(self.viet_dir / "decoder_init_w8.onnx"), sess_options=so, providers=["CPUExecutionProvider"]
        )
        self._step_sess = ort.InferenceSession(
            str(self.viet_dir / "decoder_step_w8.onnx"), sess_options=so, providers=["CPUExecutionProvider"]
        )
        self._vocab = (self.viet_dir / "vocab.txt").read_text(encoding="utf-8").splitlines()

    def _recognize_chunk(self, pil_crop: Image.Image, max_len: int = 128) -> Tuple[str, float]:
        assert self._enc_sess is not None and self._init_sess is not None and self._step_sess is not None
        img = pil_crop.convert("RGB")
        # Pad crop with local paper tone so VGG Conv2d zero-padding never triggers edge word hallucinations
        w0, h0 = img.size
        pad_x = max(10, int(round(h0 * 0.28)))
        pad_y = max(3, int(round(h0 * 0.10)))
        arr0 = np.asarray(img)
        bg = tuple(int(c) for c in np.percentile(arr0.reshape(-1, 3), 88, axis=0)) if arr0.size else (255, 255, 255)
        padded = Image.new("RGB", (w0 + 2 * pad_x, h0 + 2 * pad_y), bg)
        padded.paste(img, (pad_x, pad_y))

        w, h = padded.size
        new_w = max(32, min(512, int(round(32 * w / max(h, 1)))))
        resample = Image.Resampling.LANCZOS if h > 32 else Image.Resampling.BILINEAR
        img_r = padded.resize((new_w, 32), resample)
        arr = np.asarray(img_r, dtype=np.float32) / 255.0
        arr = arr.transpose(2, 0, 1)[None, :, :, :]

        memory = self._enc_sess.run(None, {"image": arr})[0]
        cross_k, cross_v = self._init_sess.run(None, {"memory": memory})
        past_k = np.zeros((6, 8, 0, 32), dtype=np.float32)
        past_v = np.zeros((6, 8, 0, 32), dtype=np.float32)

        tok = np.array([self.SOS_TOKEN], dtype=np.int64)
        chars: List[str] = []
        probs: List[float] = []
        vocab = self._vocab
        for pos in range(max_len):
            logits, past_k, past_v = self._step_sess.run(
                None,
                {
                    "token": tok,
                    "pos": np.array([pos], dtype=np.int64),
                    "past_k": past_k,
                    "past_v": past_v,
                    "cross_k": cross_k,
                    "cross_v": cross_v,
                },
            )
            shifted = logits - np.max(logits)
            ex = np.exp(shifted)
            sm = ex / np.sum(ex)
            nxt = int(np.argmax(logits))
            if nxt == self.EOS_TOKEN:
                break
            if 4 <= nxt < len(vocab):
                chars.append(vocab[nxt])
                probs.append(float(sm[nxt]))
            tok = np.array([nxt], dtype=np.int64)

        conf = float(np.mean(probs)) if probs else 0.0
        return "".join(chars).strip(), conf

    def recognize_crop(self, pil_crop: Image.Image) -> Tuple[str, float]:
        chunks = _split_wide_line_clean(pil_crop)
        parts: List[str] = []
        confs: List[float] = []
        for ch in chunks:
            t, c = self._recognize_chunk(ch)
            if t:
                parts.append(t)
                confs.append(c)
        return " ".join(parts).strip(), (float(np.mean(confs)) if confs else 0.0)

    def detect_page_orientation(
        self,
        page: pymupdf.Page,
        progress_cb: ProgressCallback = None,
    ) -> int:
        """Detect the clockwise rotation delta in {0, 90, 180, 270} needed to make a PDF page
        upright and readable. Handles both digital PDFs (instant text-direction check) and
        sideways/upside-down scanned pages (fast detector box orientation + VietOCR confidence check)."""
        # 1. Fast path for digital PDFs with substantial vector text
        try:
            raw_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
            rot_mod = int(getattr(page, "rotation", 0) or 0) % 360
            rm = page.rotation_matrix if rot_mod != 0 else None
            w_dx, w_dy, total_chars = 0.0, 0.0, 0
            for blk in raw_dict.get("blocks", []):
                if blk.get("type", 0) != 0:
                    continue
                for ln in blk.get("lines", []):
                    dx, dy = ln.get("dir", (1.0, 0.0))
                    if rm is not None:
                        dx, dy = float(dx * rm.a + dy * rm.c), float(dx * rm.b + dy * rm.d)
                    chars = sum(len(sp.get("text", "").strip()) for sp in ln.get("spans", []))
                    if chars > 0:
                        w_dx += float(dx) * chars
                        w_dy += float(dy) * chars
                        total_chars += chars
            if total_chars >= 40:
                avg_dx = w_dx / total_chars
                avg_dy = w_dy / total_chars
                if abs(avg_dx) >= abs(avg_dy):
                    return 0 if avg_dx >= 0 else 180
                # dy > 0 means text runs top-to-bottom visually (rotated 90° CW) -> rotate 270° (-90° CCW)
                return 270 if avg_dy > 0 else 90
        except Exception:
            pass

        # 2. Scanned page orientation detection via fast RapidOCR Det + VietOCR confidence check
        self._load_sessions(progress_cb)
        assert self._det_engine is not None

        long_pt = max(float(page.rect.width), float(page.rect.height), 1.0)
        dpi = max(48, min(120, int(round(1050.0 * 72.0 / long_pt))))
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
        det = self._det_engine(img)
        boxes = det.boxes if det is not None and det.boxes is not None else []
        if len(boxes) < 3:
            return 0

        horiz_items: List[Tuple[float, float, float, float, float]] = []
        vert_items: List[Tuple[float, float, float, float, float]] = []
        for b in boxes:
            pts = np.array(b, dtype=np.float32).reshape(4, 2)
            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
            w, h = x1 - x0, y1 - y0
            if w > h * 1.35:
                horiz_items.append((w, x0, y0, x1, y1))
            elif h > w * 1.35:
                vert_items.append((h, x0, y0, x1, y1))

        h_len = sum(it[0] for it in horiz_items)
        v_len = sum(it[0] for it in vert_items)

        def _score_crops(crops: Sequence[Image.Image]) -> float:
            scores: List[float] = []
            for c in crops:
                t, conf = self.recognize_crop(c)
                alnum = sum(ch.isalnum() for ch in t)
                scores.append(conf if alnum >= 3 else conf * 0.5)
            return float(np.mean(scores)) if scores else 0.0

        ih, iw = img.shape[:2]
        if v_len > h_len * 1.15 and len(vert_items) >= 3:
            # Sideways! Compare rotating page +90 CW (PIL ROTATE_270) vs +270 CW / -90 CCW (PIL ROTATE_90)
            top_v = sorted(vert_items, key=lambda x: -x[0])[:5]
            crops_cw90: List[Image.Image] = []
            crops_ccw90: List[Image.Image] = []
            for _, x0, y0, x1, y1 in top_v:
                pad = 4
                patch = img[max(0, int(y0) - pad) : min(ih, int(y1) + pad), max(0, int(x0) - pad) : min(iw, int(x1) + pad)]
                if patch.size == 0:
                    continue
                pil = Image.fromarray(patch)
                crops_cw90.append(pil.transpose(Image.Transpose.ROTATE_270))
                crops_ccw90.append(pil.transpose(Image.Transpose.ROTATE_90))
            if not crops_cw90:
                return 0
            s90 = _score_crops(crops_cw90)
            s270 = _score_crops(crops_ccw90)
            return 90 if s90 >= s270 else 270

        if not horiz_items:
            return 0
        top_h = sorted(horiz_items, key=lambda x: -x[0])[:3]
        crops_0: List[Image.Image] = []
        for _, x0, y0, x1, y1 in top_h:
            pad = 4
            patch = img[max(0, int(y0) - pad) : min(ih, int(y1) + pad), max(0, int(x0) - pad) : min(iw, int(x1) + pad)]
            if patch.size == 0:
                continue
            crops_0.append(Image.fromarray(patch))
        if not crops_0:
            return 0
        s0 = _score_crops(crops_0)
        if s0 >= 0.80:
            return 0
        s180 = _score_crops([c.transpose(Image.Transpose.ROTATE_180) for c in crops_0])
        if s180 > s0 + 0.12:
            return 180
        return 0

    def ocr_pdf_page_offline(
        self,
        page: pymupdf.Page,
        dpi: int = 200,
        remove_red_stamps: bool = False,
        enhance_scan: bool = True,
        progress_cb: ProgressCallback = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> List[OCRLine]:
        """Run offline specialized Vietnamese OCR (RapidOCR Det + VietOCR W8 ONNX) on a PDF page.
        Includes adaptive illumination flattening, 4-point quad perspective rectification for tilted scans,
        edge-sliver filtering, and automatic 2-page spread / multi-column reading order."""
        self._load_sessions(progress_cb)
        assert self._det_engine is not None

        eff_dpi = compute_adaptive_ocr_dpi(page, dpi)
        pix = page.get_pixmap(dpi=eff_dpi, alpha=False)
        img_np = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
        if remove_red_stamps:
            img_np = _suppress_red_stamps(img_np)
        ocr_img = enhance_scan_for_ocr(img_np) if enhance_scan else img_np

        scale_x = float(page.rect.width) / max(1, pix.width)
        scale_y = float(page.rect.height) / max(1, pix.height)

        det_res = self._det_engine(ocr_img)
        boxes = det_res.boxes if det_res is not None and det_res.boxes is not None else []
        lines: List[OCRLine] = []

        # Preserve exact 4-point quads, filter cut-off adjacent-page slivers, and sort in true reading order
        box_items: List[Tuple[float, float, float, float, np.ndarray]] = []
        for b in boxes:
            quad = _order_quad_points(b)
            xs = quad[:, 0]
            ys = quad[:, 1]
            x0, y0, x1, y1 = float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())
            if (x1 - x0) < 4.0 or (y1 - y0) < 4.0:
                continue
            box_items.append((x0, y0, x1, y1, quad))

        box_items = _filter_edge_sliver_noise(box_items, float(pix.width), float(pix.height))
        box_items = _sort_boxes_reading_order(box_items, float(pix.width), float(pix.height))
        total = len(box_items)

        for idx, (x0, y0, x1, y1, quad) in enumerate(box_items):
            if cancel_check and cancel_check():
                break
            if progress_cb:
                progress_cb(f"Đang nhận diện tiếng Việt: dòng {idx + 1}/{total}", idx + 1, max(1, total))

            crop, angle_deg = _crop_quad_rectified(ocr_img, quad)
            text, conf = self.recognize_crop(crop)
            text = _clean_ocr_punctuation(text)
            if not text or _is_noise_hallucination(text, conf, x1 - x0, y1 - y0):
                continue

            # Perpendicular box height in PDF points (accurate even when tilted!)
            tl, tr, br, bl = quad
            h_px = max(float(np.linalg.norm(bl - tl)), float(np.linalg.norm(br - tr)))
            box_h_pt = max(4.5, h_px * scale_y)
            est_size, is_bold = _estimate_line_style(crop, box_h_pt, page_h_pt=float(page.rect.height))

            bbox_pt = (
                x0 * scale_x,
                y0 * scale_y,
                x1 * scale_x,
                y1 * scale_y,
            )
            quad_pt = tuple((float(pt[0]) * scale_x, float(pt[1]) * scale_y) for pt in quad)
            lines.append(
                OCRLine(
                    text=text,
                    bbox_pt=bbox_pt,
                    confidence=conf,
                    source="vietocr",
                    angle_deg=angle_deg,
                    quad_pt=quad_pt,
                    est_font_size=est_size,
                    is_bold=is_bold,
                )
            )

        return lines

    def ocr_pdf_page_hybrid(
        self,
        page: pymupdf.Page,
        ai_engine=None,
        dpi: int = 200,
        remove_red_stamps: bool = False,
        enhance_scan: bool = True,
        progress_cb: ProgressCallback = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> List[OCRLine]:
        """Run Offline VietOCR for exact bounding boxes, then optionally polish Vietnamese
        diacritics & spelling via AI while preserving exact 1-to-1 bounding boxes."""
        lines = self.ocr_pdf_page_offline(
            page,
            dpi=dpi,
            remove_red_stamps=remove_red_stamps,
            enhance_scan=enhance_scan,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        if not lines or ai_engine is None or not ai_engine.is_configured():
            return lines
        if cancel_check and cancel_check():
            return lines

        if progress_cb:
            progress_cb("AI đang chuẩn hóa dấu và chính tả tiếng Việt...", 95, 100)
        try:
            corrected = ai_engine.refine_ocr_lines([ln.text for ln in lines])
            if len(corrected) == len(lines):
                return [
                    OCRLine(
                        text=new_txt.strip() or orig.text,
                        bbox_pt=orig.bbox_pt,
                        confidence=max(orig.confidence, 0.96),
                        source="hybrid_ai",
                        angle_deg=orig.angle_deg,
                        quad_pt=orig.quad_pt,
                        est_font_size=orig.est_font_size,
                        is_bold=orig.is_bold,
                    )
                    for orig, new_txt in zip(lines, corrected)
                ]
        except Exception:
            pass
        return lines

    def ocr_pdf_page_vision_ai(
        self,
        page: pymupdf.Page,
        ai_engine,
        dpi: int = 200,
        progress_cb: ProgressCallback = None,
    ) -> Tuple[str, List[OCRLine]]:
        """Run full Vision AI OCR (best for blurry, skewed, red-stamped, or handwritten Vietnamese).
        Returns (full_markdown_text, approximate_ocr_lines_for_searchable_layer)."""
        if ai_engine is None or not ai_engine.is_configured():
            raise RuntimeError("Chưa cấu hình AI (vào Cài đặt AI để nhập API Key hoặc kết nối Ollama).")

        if progress_cb:
            progress_cb("Đang gửi ảnh trang cho Vision AI nhận diện tiếng Việt...", 25, 100)

        # Cap rendered image to max 1800px per side so giant scanned PDFs never blow Vision API limits
        w = max(1.0, float(page.rect.width))
        h = max(1.0, float(page.rect.height))
        scale = max(0.5, float(dpi) / 72.0)
        max_side_px = 1800
        if max(w, h) * scale > max_side_px:
            scale = max_side_px / max(w, h)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        img_bytes = pix.tobytes("png")
        markdown_text = ai_engine.ocr_page_with_vision(img_bytes)

        # Filter Markdown table separator rows (| --- | :---: |) and normalize pipe rows for Ctrl+F search
        plain_lines: List[str] = []
        for raw_ln in markdown_text.splitlines():
            ln = raw_ln.strip()
            if not ln or re.match(r"^\|[\s:\-\|]+\|$", ln):
                continue
            if ln.startswith("|") and "|" in ln[1:]:
                cells = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
                if cells:
                    plain_lines.append("  ".join(cells))
            else:
                plain_lines.append(ln)
        ocr_lines: List[OCRLine] = []
        if plain_lines:
            margin_x = w * 0.06
            margin_y = h * 0.06
            step_y = min(22.0, (h - 2 * margin_y) / max(1, len(plain_lines)))
            for i, txt in enumerate(plain_lines):
                y0 = margin_y + i * step_y
                ocr_lines.append(
                    OCRLine(
                        text=txt,
                        bbox_pt=(margin_x, y0, w - margin_x, y0 + max(10.0, step_y * 0.8)),
                        confidence=0.98,
                        source="vision_ai",
                    )
                )

        if progress_cb:
            progress_cb("Hoàn tất nhận diện Vision AI.", 100, 100)
        return markdown_text, ocr_lines
