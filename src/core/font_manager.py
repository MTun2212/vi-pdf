"""4-Tier Font Preservation Engine for PDF text editing.

Preserves original PDF fonts when editing or appending text (including full
Vietnamese Unicode diacritics):
  Tier 1: Exact embedded font extracted directly from the PDF (when it has a
          valid cmap covering all characters of the target text).
  Tier 2: Exact Windows system font match (via cached fontTools name-table
          index across C:\\Windows\\Fonts & user local fonts, including .ttc
          collections like Cambria).
  Tier 3: Smart typographic alias & style-metric match (serif / sans-serif /
          monospace + bold / italic) using Vietnamese-complete Windows fonts.
  Tier 4: Guaranteed Unicode fallback (Segoe UI / Arial / Times New Roman /
          Courier New) so no character renders as missing tofu.
"""

from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pymupdf
from fontTools.ttLib import TTCollection, TTFont

# Subset prefix used in PDFs, e.g., "ABCDEF+TimesNewRomanPS-BoldMT"
_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")

# Common PDF / PostScript / Cross-platform font family aliases -> canonical Windows families
_FAMILY_ALIASES: Dict[str, List[str]] = {
    "timesnewroman": ["Times New Roman", "Georgia", "Cambria"],
    "timesnewromanps": ["Times New Roman", "Georgia"],
    "timesnewromanpsmt": ["Times New Roman", "Georgia"],
    "times": ["Times New Roman", "Georgia"],
    "timesroman": ["Times New Roman", "Georgia"],
    "nimbusromno9l": ["Times New Roman", "Georgia"],
    "liberationserif": ["Times New Roman", "Georgia"],
    "dejavuserif": ["Cambria", "Times New Roman", "Georgia"],
    "ptserif": ["Times New Roman", "Georgia"],
    "notoserif": ["Times New Roman", "Georgia"],
    "cmr": ["Cambria", "Times New Roman"],
    "cmti": ["Cambria", "Times New Roman"],
    "cmbx": ["Cambria", "Times New Roman"],
    "lmroman": ["Cambria", "Times New Roman"],
    "minionpro": ["Georgia", "Times New Roman", "Cambria"],
    "garamond": ["Garamond", "Georgia", "Times New Roman"],
    "palatino": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "bookantiqua": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "helvetica": ["Arial", "Segoe UI", "Calibri"],
    "helveticaneue": ["Segoe UI", "Arial", "Calibri"],
    "arial": ["Arial", "Segoe UI", "Tahoma"],
    "arialmt": ["Arial", "Segoe UI", "Tahoma"],
    "arialunicode": ["Arial", "Segoe UI", "Tahoma"],
    "nimbussans": ["Arial", "Segoe UI"],
    "liberationsans": ["Arial", "Segoe UI"],
    "dejavusans": ["Segoe UI", "Arial", "Verdana"],
    "notosans": ["Segoe UI", "Arial", "Calibri"],
    "roboto": ["Roboto", "Segoe UI", "Arial", "Calibri"],
    "opensans": ["Open Sans", "Segoe UI", "Arial", "Calibri"],
    "inter": ["Inter", "Segoe UI", "Arial"],
    "lato": ["Lato", "Segoe UI", "Calibri", "Arial"],
    "montserrat": ["Montserrat", "Segoe UI", "Arial"],
    "teko": ["Bahnschrift", "Arial Narrow", "Segoe UI", "Arial"],
    "oswald": ["Bahnschrift", "Arial Narrow", "Arial"],
    "bebasneue": ["Bahnschrift", "Arial Narrow", "Impact", "Arial"],
    "poppins": ["Segoe UI", "Calibri", "Arial"],
    "nunito": ["Segoe UI", "Calibri", "Arial"],
    "raleway": ["Segoe UI", "Calibri", "Arial"],
    "ubuntu": ["Segoe UI", "Arial"],
    "worksans": ["Segoe UI", "Arial"],
    "dmsans": ["Segoe UI", "Arial"],
    "barlow": ["Bahnschrift", "Segoe UI", "Arial"],
    "bevietnam": ["Segoe UI", "Arial"],
    "bevietnampro": ["Segoe UI", "Arial"],
    "sourcesans": ["Segoe UI", "Calibri", "Arial"],
    "sourcesanspro": ["Segoe UI", "Calibri", "Arial"],
    "sourcesans3": ["Segoe UI", "Calibri", "Arial"],
    "myriadpro": ["Segoe UI", "Calibri", "Arial"],
    "frutiger": ["Segoe UI", "Arial"],
    "calibri": ["Calibri", "Segoe UI", "Arial"],
    "cambria": ["Cambria", "Times New Roman", "Georgia"],
    "candara": ["Candara", "Segoe UI", "Calibri"],
    "consolas": ["Consolas", "Courier New"],
    "courier": ["Courier New", "Consolas"],
    "couriernew": ["Courier New", "Consolas"],
    "couriernewps": ["Courier New", "Consolas"],
    "couriernewpsmt": ["Courier New", "Consolas"],
    "nimbusmono": ["Courier New", "Consolas"],
    "liberationmono": ["Courier New", "Consolas"],
    "dejavusansmono": ["Consolas", "Courier New"],
    "firacode": ["Consolas", "Courier New"],
    "jetbrainsmono": ["Consolas", "Courier New"],
    "tahoma": ["Tahoma", "Segoe UI", "Arial"],
    "verdana": ["Verdana", "Segoe UI", "Arial"],
    "segoeui": ["Segoe UI", "Arial", "Tahoma"],
    "georgia": ["Georgia", "Times New Roman"],
    "trebuchetms": ["Trebuchet MS", "Segoe UI", "Arial"],
    "comicsansms": ["Comic Sans MS", "Segoe UI"],
    "impact": ["Impact", "Arial"],
    "vntime": ["Times New Roman", "Georgia", "Arial"],
    "vntimeh": ["Times New Roman", "Georgia", "Arial"],
    "vnarial": ["Arial", "Segoe UI"],
    "vnarialh": ["Arial", "Segoe UI"],
    "vnhelve": ["Arial", "Segoe UI"],
    "vnhelvet": ["Arial", "Segoe UI"],
    "vnavant": ["Segoe UI", "Arial"],
    "vnbook": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "vncour": ["Courier New", "Consolas"],
    "vncourier": ["Courier New", "Consolas"],
    "vnuniver": ["Bahnschrift", "Arial", "Segoe UI"],
    "vnitimes": ["Times New Roman", "Georgia", "Arial"],
    "vnihelve": ["Arial", "Segoe UI"],
    "vnihelvecondense": ["Arial Narrow", "Arial", "Segoe UI"],
    "vnihelvecondensed": ["Arial Narrow", "Arial", "Segoe UI"],
    "vniarial": ["Arial", "Segoe UI"],
    "vniarialrounded": ["Arial", "Segoe UI", "Calibri"],
    "vnicopper": ["Georgia", "Cambria", "Times New Roman"],
    "vnibook": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "vniaptima": ["Segoe UI", "Arial", "Calibri"],
    "vnijamai": ["Georgia", "Times New Roman"],
    "vnioxford": ["Georgia", "Palatino Linotype", "Times New Roman"],
    "avnpalatino": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "avnpalatino2": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "avngiovanni": ["Georgia", "Palatino Linotype", "Times New Roman"],
    "avngeorgia": ["Georgia", "Times New Roman"],
    "avnoxford": ["Georgia", "Palatino Linotype", "Times New Roman"],
    "avngoudy2": ["Georgia", "Palatino Linotype", "Times New Roman"],
    "avngalliard": ["Georgia", "Times New Roman"],
    "avnstonesans": ["Segoe UI", "Arial", "Calibri"],
    "avnfutura": ["Segoe UI", "Arial", "Calibri"],
    "avngillsans": ["Segoe UI", "Arial", "Calibri"],
    "avnswiss": ["Arial", "Segoe UI"],
    "avnmyriad": ["Segoe UI", "Calibri", "Arial"],
    "avnrotis": ["Segoe UI", "Calibri", "Arial"],
    "avnpertust": ["Segoe UI", "Arial"],
    "lcbpalatino": ["Palatino Linotype", "Georgia", "Times New Roman"],
    "lcbgaram": ["Garamond", "Georgia", "Times New Roman"],
    "lcbgarth": ["Georgia", "Times New Roman"],
    "lcbcochin": ["Georgia", "Times New Roman"],
    "lcbfrutigercon": ["Segoe UI", "Arial", "Calibri"],
}


def _normalize_key(name: str) -> str:
    """Normalize a font name into lowercase alphanumeric key for fuzzy matching."""
    cleaned = _SUBSET_PREFIX_RE.sub("", name or "").strip()
    return re.sub(r"[^a-z0-9]+", "", cleaned.lower())


def parse_pdf_font_style(pdf_font_name: str, flags: int = 0) -> Tuple[str, bool, bool, bool, bool]:
    """Parse PDF font name & PyMuPDF span flags into (clean_base, bold, italic, serif, mono).

    PyMuPDF span flags bitmask:
      bit 0 (1): superscript
      bit 1 (2): italic
      bit 2 (4): serifed
      bit 3 (8): monospaced
      bit 4 (16): bold
    """
    raw = _SUBSET_PREFIX_RE.sub("", pdf_font_name or "").strip()
    lower = raw.lower()

    is_bold = bool(flags & 16) or any(
        tok in lower
        for tok in (
            "bold", "semibold", "demibold", "extrabold", "black", "heavy",
            "-bd", "ps-bold", ",bold", ",bol", "cmbx", "xtrab",
        )
    )
    is_italic = bool(flags & 2) or any(
        tok in lower
        for tok in (
            "italic", "oblique", "slant", "inclined", "-it", "boldit",
            ",italic", ",ital", "-itali", "cmti",
        )
    )
    is_mono = bool(flags & 8) or any(
        tok in lower for tok in ("courier", "consola", "mono", "code", "fixed", "typewriter", "cmtt")
    )
    is_serif = bool(flags & 4) or any(
        tok in lower for tok in ("times", "serif", "cambria", "georgia", "garamond", "palatino", "minion", "roman", "antiqua", "century", "bookman")
    )
    if any(
        tok in lower
        for tok in (
            "sans", "arial", "helvet", "helve", "aptima", "avant", "univer",
            "futura", "swiss", "myriad", "frutiger", "rotis",
            "calibri", "segoe", "tahoma", "verdana",
            "roboto", "inter", "lato", "trebuchet", "teko", "oswald", "poppins",
            "nunito", "raleway", "montserrat", "ubuntu", "barlow", "rubik",
            "bebas", "worksans", "dmsans", "manrope", "outfit", "bahnschrift",
        )
    ):
        is_serif = False

    # Strip style suffixes from base name to extract family core
    base = re.split(r"[,]", raw)[0]
    # First strip PostScript/Foundry suffixes like PSMT, MT, PS, Std, Pro
    base = re.sub(r"(PSMT|PS|MT|Std|Pro|Cyr|WGL)$", "", base, flags=re.IGNORECASE)
    # Strip trailing style words (keep "Times New Roman" intact!)
    if not re.search(r"new\s+roman$", base, flags=re.IGNORECASE):
        base = re.sub(r"[-_\s]+(Roman|Regular|Normal|Medium|Book|Plain)$", "", base, flags=re.IGNORECASE)
    else:
        base = re.sub(r"[-_\s]+(Regular|Normal|Medium|Book|Plain)$", "", base, flags=re.IGNORECASE)
    base = re.sub(
        r"[-_\s]*(BoldItalic|BoldOblique|BoldIt|SemiboldItalic|SemiBold|DemiBold|ExtraBold|"
        r"Bold|Italic|Oblique|Regular|Normal|Medium|Light|Thin|Black|Heavy)+$",
        "",
        base,
        flags=re.IGNORECASE,
    )
    base = re.sub(r"[-_\s]*(PSMT|PS|MT)+$", "", base, flags=re.IGNORECASE).strip(" -_")
    if not base:
        base = raw
    return base, is_bold, is_italic, is_serif, is_mono


@dataclass
class SystemFontEntry:
    path: str
    ttc_index: int  # -1 for standalone .ttf/.otf, >=0 for .ttc subfont
    family: str
    subfamily: str
    full_name: str
    ps_name: str
    is_bold: bool
    is_italic: bool
    is_serif: bool
    is_mono: bool


@dataclass
class ResolvedFont:
    """Result of resolving a font for PDF text insertion."""

    font: pymupdf.Font
    display_name: str
    family: str
    is_bold: bool
    is_italic: bool
    tier: int  # 1=Embedded PDF, 2=Exact System, 3=Style Match, 4=Fallback, 0=User Chosen
    match_label: str
    source_path: Optional[str] = None
    font_buffer: Optional[bytes] = None
    missing_chars: List[str] = field(default_factory=list)


def _extract_drawable_codepoints(font_buffer: bytes) -> Optional[set[int]]:
    """Inspect a PDF-embedded TTF/OTF binary via fontTools to return the exact set of
    Unicode codepoints whose glyphs have REAL non-empty vector outlines.

    Guards against subsetted PDF fonts (common in Microsoft Word / Acrobat exports)
    whose `cmap` still maps unused Vietnamese characters to hollowed-out 0-contour
    `glyf` stubs, which otherwise pass `pymupdf.Font.has_glyph()` and render blank holes.
    """
    try:
        with TTFont(io.BytesIO(font_buffer), lazy=False) as tt:
            cmap = tt.getBestCmap()
            if not cmap:
                return set()
            if "glyf" in tt:
                glyf = tt["glyf"]
                memo: Dict[str, bool] = {}

                def _has_outline(gname: str, depth: int = 0) -> bool:
                    if gname in memo:
                        return memo[gname]
                    if depth > 4 or gname not in glyf:
                        return False
                    g = glyf[gname]
                    n_cnt = getattr(g, "numberOfContours", 0)
                    if n_cnt > 0:
                        memo[gname] = True
                        return True
                    if n_cnt < 0:
                        comps = getattr(g, "components", None) or []
                        ok = bool(comps) and all(_has_outline(c.glyphName, depth + 1) for c in comps)
                        memo[gname] = ok
                        return ok
                    memo[gname] = False
                    return False

                return {cp for cp, gn in cmap.items() if _has_outline(gn)}

            if "CFF " in tt:
                cff = tt["CFF "].cff
                if cff.topDictIndex:
                    cs_dict = cff.topDictIndex[0].CharStrings
                    draw_ops = {
                        "rmoveto", "hmoveto", "vmoveto", "rlineto", "hlineto", "vlineto",
                        "rrcurveto", "hhcurveto", "hvcurveto", "rcurveline", "rlinecurve",
                        "vhcurveto", "vvcurveto",
                    }
                    valid_cps: set[int] = set()
                    for cp, gn in cmap.items():
                        if gn not in cs_dict:
                            continue
                        try:
                            cs = cs_dict[gn]
                            cs.decompile()
                            if any(tok in draw_ops for tok in cs.program):
                                valid_cps.add(cp)
                        except Exception:
                            continue
                    return valid_cps
    except Exception:
        return None
    return None


def font_covers_text(
    font: pymupdf.Font,
    text: str,
    drawable_cps: Optional[set[int]] = None,
) -> Tuple[bool, List[str]]:
    """Return (all_covered, missing_chars) checking every non-control, non-space glyph."""
    missing: List[str] = []
    seen = set()
    for ch in text:
        if ch.isspace() or ord(ch) < 32:
            continue
        if ch in seen:
            continue
        seen.add(ch)
        cp = ord(ch)
        try:
            gid = font.has_glyph(cp)
        except Exception:
            gid = 0
        if not gid or (drawable_cps is not None and cp not in drawable_cps):
            missing.append(ch)
    return (len(missing) == 0), missing


class FontManager:
    """Indexes Windows system fonts and resolves fonts for PDF editing."""

    def __init__(self, cache_path: Optional[Path] = None) -> None:
        if cache_path is None:
            local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
            cache_path = Path(local_app) / "PDFStudio" / "font_cache_v1.json"
        self.cache_path = cache_path
        self.entries: List[SystemFontEntry] = []
        self._by_ps: Dict[str, List[SystemFontEntry]] = {}
        self._by_full: Dict[str, List[SystemFontEntry]] = {}
        self._by_family: Dict[str, List[SystemFontEntry]] = {}
        self._font_obj_cache: Dict[Tuple[str, int], Tuple[pymupdf.Font, Optional[bytes]]] = {}
        self._embedded_cache: Dict[Tuple[int, int], Tuple[Optional[pymupdf.Font], Optional[bytes], str, Optional[set[int]]]] = {}
        self._load_or_build_index()

    # ------------------------------------------------------------------
    # Windows font scanning & caching
    # ------------------------------------------------------------------
    @staticmethod
    def _font_directories() -> List[Path]:
        dirs: List[Path] = []
        windir = os.environ.get("WINDIR", r"C:\Windows")
        sys_fonts = Path(windir) / "Fonts"
        if sys_fonts.is_dir():
            dirs.append(sys_fonts)
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            user_fonts = Path(local_app) / "Microsoft" / "Windows" / "Fonts"
            if user_fonts.is_dir():
                dirs.append(user_fonts)
        return dirs

    def _load_or_build_index(self) -> None:
        cached_map: Dict[str, dict] = {}
        if self.cache_path.is_file():
            try:
                raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("version") == 1:
                    cached_map = raw.get("files", {})
            except Exception:
                cached_map = {}

        updated_map: Dict[str, dict] = {}
        dirty = False
        all_entries: List[SystemFontEntry] = []

        for font_dir in self._font_directories():
            try:
                files = list(font_dir.iterdir())
            except OSError:
                continue
            for p in files:
                if not p.is_file():
                    continue
                ext = p.suffix.lower()
                if ext not in (".ttf", ".otf", ".ttc"):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                key = str(p)
                prev = cached_map.get(key)
                if prev and prev.get("mtime") == st.st_mtime and prev.get("size") == st.st_size:
                    recs = prev.get("entries", [])
                    updated_map[key] = prev
                else:
                    recs = self._inspect_font_file(p)
                    updated_map[key] = {
                        "mtime": st.st_mtime,
                        "size": st.st_size,
                        "entries": recs,
                    }
                    dirty = True

                for r in recs:
                    all_entries.append(SystemFontEntry(**r))

        if dirty or len(updated_map) != len(cached_map):
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(
                    json.dumps({"version": 1, "files": updated_map}, ensure_ascii=False),
                    encoding="utf-8",
                )
            except Exception:
                pass

        self.entries = all_entries
        self._rebuild_lookup_tables()

    @staticmethod
    def _extract_ttfont_metadata(tt: TTFont, path_str: str, ttc_index: int) -> Optional[dict]:
        try:
            name_table = tt["name"]
            family = (
                name_table.getBestFamilyName()
                or name_table.getDebugName(16)
                or name_table.getDebugName(1)
                or ""
            ).strip()
            subfamily = (
                name_table.getBestSubFamilyName()
                or name_table.getDebugName(17)
                or name_table.getDebugName(2)
                or "Regular"
            ).strip()
            full_name = (name_table.getBestFullName() or name_table.getDebugName(4) or f"{family} {subfamily}").strip()
            ps_name = (name_table.getDebugName(6) or "").strip()
            if not family:
                return None

            # Check style flags from OS/2 or head + subfamily text
            sub_low = subfamily.lower()
            full_low = full_name.lower()
            is_bold = any(k in sub_low for k in ("bold", "heavy", "black", "demi", "semi"))
            is_italic = any(k in sub_low for k in ("italic", "oblique", "slant"))
            if "OS/2" in tt:
                os2 = tt["OS/2"]
                if getattr(os2, "usWeightClass", 400) >= 600:
                    is_bold = True
                fs_sel = getattr(os2, "fsSelection", 0)
                if fs_sel & 0x20:
                    is_bold = True
                if fs_sel & 0x01 or fs_sel & 0x200:
                    is_italic = True

            is_mono = False
            if "post" in tt and getattr(tt["post"], "isFixedPitch", 0):
                is_mono = True
            if any(k in full_low for k in ("mono", "courier", "consola", "fixed")):
                is_mono = True

            is_serif = any(
                k in full_low
                for k in ("times", "serif", "cambria", "georgia", "garamond", "palatino", "book", "century", "constantia", "sylfaen")
            )
            if any(k in full_low for k in ("sans", "arial", "calibri", "segoe", "tahoma", "verdana", "candara", "corbel", "trebuchet")):
                is_serif = False

            return {
                "path": path_str,
                "ttc_index": ttc_index,
                "family": family,
                "subfamily": subfamily,
                "full_name": full_name,
                "ps_name": ps_name,
                "is_bold": is_bold,
                "is_italic": is_italic,
                "is_serif": is_serif,
                "is_mono": is_mono,
            }
        except Exception:
            return None

    def _inspect_font_file(self, path: Path) -> List[dict]:
        results: List[dict] = []
        path_str = str(path)
        ext = path.suffix.lower()
        try:
            if ext == ".ttc":
                ttc = TTCollection(path_str, lazy=True)
                for idx, tt in enumerate(ttc.fonts):
                    meta = self._extract_ttfont_metadata(tt, path_str, idx)
                    if meta:
                        results.append(meta)
                ttc.close()
            else:
                with TTFont(path_str, lazy=True) as tt:
                    meta = self._extract_ttfont_metadata(tt, path_str, -1)
                    if meta:
                        results.append(meta)
        except Exception:
            pass
        return results

    def _rebuild_lookup_tables(self) -> None:
        self._by_ps.clear()
        self._by_full.clear()
        self._by_family.clear()
        for e in self.entries:
            if e.ps_name:
                self._by_ps.setdefault(_normalize_key(e.ps_name), []).append(e)
            if e.full_name:
                self._by_full.setdefault(_normalize_key(e.full_name), []).append(e)
            if e.family:
                self._by_family.setdefault(_normalize_key(e.family), []).append(e)

    # ------------------------------------------------------------------
    # Font loading helpers
    # ------------------------------------------------------------------
    def load_system_font(self, entry: SystemFontEntry) -> Tuple[pymupdf.Font, Optional[bytes]]:
        key = (entry.path, entry.ttc_index)
        if key in self._font_obj_cache:
            return self._font_obj_cache[key]

        if entry.ttc_index >= 0:
            # Extract single subfont from TrueType Collection (.ttc) into in-memory TTF buffer
            ttc = TTCollection(entry.path)
            try:
                buf = io.BytesIO()
                ttc.fonts[entry.ttc_index].save(buf)
                font_bytes = buf.getvalue()
            finally:
                ttc.close()
            font_obj = pymupdf.Font(fontbuffer=font_bytes)
            self._font_obj_cache[key] = (font_obj, font_bytes)
            return font_obj, font_bytes
        else:
            font_bytes = Path(entry.path).read_bytes()
            font_obj = pymupdf.Font(fontbuffer=font_bytes)
            self._font_obj_cache[key] = (font_obj, font_bytes)
            return font_obj, font_bytes

    def list_available_families(self) -> List[str]:
        """Return sorted list of unique installed system font families suitable for UI picker."""
        families = sorted({e.family for e in self.entries if not e.family.startswith("@")}, key=str.lower)
        # Put most common Vietnamese-friendly document fonts at top
        preferred = [
            "Times New Roman",
            "Arial",
            "Calibri",
            "Cambria",
            "Segoe UI",
            "Tahoma",
            "Verdana",
            "Georgia",
            "Courier New",
            "Consolas",
            "Palatino Linotype",
            "Trebuchet MS",
        ]
        ordered = [f for f in preferred if f in families]
        ordered.extend(f for f in families if f not in ordered)
        return ordered

    def _pick_best_style(
        self, candidates: Sequence[SystemFontEntry], want_bold: bool, want_italic: bool
    ) -> Optional[SystemFontEntry]:
        if not candidates:
            return None

        def score(e: SystemFontEntry) -> Tuple[int, int, int]:
            style_pen = (0 if e.is_bold == want_bold else 2) + (0 if e.is_italic == want_italic else 2)
            # Prefer non-condensed, non-light, regular weights when not bold
            sub_low = e.subfamily.lower()
            extra_pen = 0
            if any(w in sub_low for w in ("narrow", "condensed", "light", "thin", "semilight", "black", "extra")):
                extra_pen += 1
            if "math" in e.full_name.lower():
                extra_pen += 5
            # Prefer standalone .ttf over .ttc/.otf slightly
            ext_pen = 0 if e.ttc_index < 0 and e.path.lower().endswith(".ttf") else 1
            return (style_pen, extra_pen, ext_pen)

        return min(candidates, key=score)

    def resolve_user_font(
        self,
        family: str,
        bold: bool = False,
        italic: bool = False,
        text: str = "",
    ) -> ResolvedFont:
        """Resolve an explicitly user-chosen font family + bold/italic."""
        key = _normalize_key(family)
        candidates = self._by_family.get(key, [])
        if not candidates:
            candidates = self._by_full.get(key, [])
        entry = self._pick_best_style(candidates, bold, italic)
        if entry:
            try:
                fobj, fbuf = self.load_system_font(entry)
                ok, missing = font_covers_text(fobj, text)
                if ok or not text.strip():
                    return ResolvedFont(
                        font=fobj,
                        display_name=entry.full_name,
                        family=entry.family,
                        is_bold=entry.is_bold,
                        is_italic=entry.is_italic,
                        tier=0,
                        match_label=f"Font đã chọn: {entry.full_name}",
                        source_path=entry.path,
                        font_buffer=fbuf,
                        missing_chars=missing,
                    )
            except Exception:
                pass
        # Fallback if chosen font doesn't exist or misses glyphs
        return self._resolve_fallback(
            text=text,
            want_bold=bold,
            want_italic=italic,
            want_serif=False,
            want_mono=False,
            reason_prefix=f"Font '{family}' thiếu ký tự -> chuyển sang",
        )

    # ------------------------------------------------------------------
    # 4-Tier Preservation Resolver
    # ------------------------------------------------------------------
    def _try_embedded_pdf_font(
        self,
        doc: pymupdf.Document,
        page: pymupdf.Page,
        pdf_font_name: str,
        text: str,
        want_bold: bool = False,
        want_italic: bool = False,
    ) -> Optional[Tuple[pymupdf.Font, bytes, str]]:
        """Tier 1: Try extracting the exact embedded font binary from the PDF."""
        if not doc or not page or not pdf_font_name:
            return None
        from src.core.vn_legacy_encoding import is_legacy_vn_font

        # Never write UTF-8 Vietnamese text using an 8-bit legacy VNI/TCVN3 embedded font!
        if is_legacy_vn_font(pdf_font_name) and any(ord(c) > 127 for c in (text or "")):
            return None
        target_norm = _normalize_key(pdf_font_name)
        target_base, _, _, _, _ = parse_pdf_font_style(pdf_font_name, 0)
        target_base_norm = _normalize_key(target_base)
        target_raw_lower = pdf_font_name.lower()

        try:
            page_fonts = page.get_fonts(full=True)
        except Exception:
            return None

        # Find matching font xref on the page
        matched_xrefs: List[Tuple[int, int, str]] = []
        for ftuple in page_fonts:
            xref = ftuple[0]
            ext = ftuple[1]
            fname = ftuple[3] or ""
            refname = ftuple[4] or ""
            if ext not in ("ttf", "otf", "cff", "t1"):
                continue
            fn_norm = _normalize_key(fname)
            f_base, f_bold, f_italic, _, _ = parse_pdf_font_style(fname, 0)
            f_base_norm = _normalize_key(f_base)
            if fname.lower() == target_raw_lower or refname.lower() == target_raw_lower:
                matched_xrefs.append((0, xref, fname))
            elif fn_norm == target_norm:
                matched_xrefs.append((1, xref, fname))
            elif target_base_norm and f_base_norm == target_base_norm and f_bold == want_bold and f_italic == want_italic:
                matched_xrefs.append((2, xref, fname))
            elif target_norm and (target_norm in fn_norm or fn_norm in target_norm) and f_bold == want_bold and f_italic == want_italic:
                matched_xrefs.append((3, xref, fname))

        matched_xrefs.sort(key=lambda item: item[0])
        doc_id = id(doc)
        for _, xref, fname in matched_xrefs:
            cache_key = (doc_id, xref)
            if cache_key in self._embedded_cache:
                fobj, fbuf, cached_name, drawable_cps = self._embedded_cache[cache_key]
            else:
                fobj, fbuf, cached_name, drawable_cps = None, None, fname, None
                try:
                    extracted = doc.extract_font(xref)
                    # extracted = (basename, ext, type, content_bytes)
                    ext_name, ext_type, _, content = extracted
                    if content and ext_type in ("ttf", "otf"):
                        cand = pymupdf.Font(fontbuffer=content)
                        drawable_cps = _extract_drawable_codepoints(content)
                        fobj, fbuf, cached_name = cand, content, ext_name or fname
                except Exception:
                    fobj, fbuf, drawable_cps = None, None, None
                self._embedded_cache[cache_key] = (fobj, fbuf, cached_name, drawable_cps)

            if fobj and fbuf:
                if not text.strip():
                    has_basic = any(
                        fobj.has_glyph(ord(ch)) and (drawable_cps is None or ord(ch) in drawable_cps)
                        for ch in "aAeEoOiIuU01"
                    )
                    if has_basic:
                        return fobj, fbuf, cached_name
                else:
                    ok, _ = font_covers_text(fobj, text, drawable_cps=drawable_cps)
                    if ok:
                        return fobj, fbuf, cached_name
        return None

    def clear_doc_cache(self, doc: Optional[pymupdf.Document] = None) -> None:
        if doc is None:
            self._embedded_cache.clear()
        else:
            doc_id = id(doc)
            self._embedded_cache = {k: v for k, v in self._embedded_cache.items() if k[0] != doc_id}

    def resolve_for_span(
        self,
        pdf_font_name: str,
        flags: int = 0,
        text: str = "",
        doc: Optional[pymupdf.Document] = None,
        page: Optional[pymupdf.Page] = None,
        prefer_embedded: bool = True,
    ) -> ResolvedFont:
        """Resolve the best matching font preserving original PDF typography & Vietnamese glyphs."""
        base_family, is_bold, is_italic, is_serif, is_mono = parse_pdf_font_style(pdf_font_name, flags)

        # --- Tier 1: Exact Embedded PDF Font ---
        if prefer_embedded and doc is not None and page is not None:
            emb = self._try_embedded_pdf_font(
                doc, page, pdf_font_name, text, want_bold=is_bold, want_italic=is_italic
            )
            if emb is not None:
                fobj, fbuf, emb_name = emb
                clean_emb = _SUBSET_PREFIX_RE.sub("", emb_name or pdf_font_name)
                return ResolvedFont(
                    font=fobj,
                    display_name=clean_emb,
                    family=base_family or clean_emb,
                    is_bold=is_bold,
                    is_italic=is_italic,
                    tier=1,
                    match_label=f"Giữ nguyên 100% font gốc nhúng trong PDF ({clean_emb})",
                    source_path=None,
                    font_buffer=fbuf,
                )

        # --- Tier 2: Exact Windows System Font Match ---
        raw_clean = _SUBSET_PREFIX_RE.sub("", pdf_font_name or "").strip()
        raw_key = _normalize_key(raw_clean)
        base_key = _normalize_key(base_family)

        candidate_pools: List[List[SystemFontEntry]] = []
        if raw_key in self._by_ps:
            candidate_pools.append(self._by_ps[raw_key])
        if raw_key in self._by_full:
            candidate_pools.append(self._by_full[raw_key])
        if base_key in self._by_family:
            candidate_pools.append(self._by_family[base_key])
        # Also try partial family match (e.g. "TimesNewRomanPS" -> "timesnewroman")
        if not candidate_pools and base_key:
            partial: List[SystemFontEntry] = []
            for fam_key, flist in self._by_family.items():
                if len(fam_key) >= 4 and (fam_key in base_key or base_key in fam_key):
                    partial.extend(flist)
            if partial:
                candidate_pools.append(partial)

        for pool in candidate_pools:
            entry = self._pick_best_style(pool, is_bold, is_italic)
            if entry:
                try:
                    fobj, fbuf = self.load_system_font(entry)
                    ok, _ = font_covers_text(fobj, text)
                    if ok:
                        return ResolvedFont(
                            font=fobj,
                            display_name=entry.full_name,
                            family=entry.family,
                            is_bold=entry.is_bold,
                            is_italic=entry.is_italic,
                            tier=2,
                            match_label=f"Khớp font hệ thống: {entry.full_name} (Đủ tiếng Việt)",
                            source_path=entry.path,
                            font_buffer=fbuf,
                        )
                except Exception:
                    continue

        # --- Tier 3: Alias Table Match (e.g., Helvetica -> Arial, Times -> Times New Roman) ---
        alias_families: List[str] = []
        for check_key in (raw_key, base_key):
            if check_key in _FAMILY_ALIASES:
                alias_families.extend(_FAMILY_ALIASES[check_key])
            else:
                # Prefix check in alias map (e.g. "timesnewromanbold" starts with "timesnewroman")
                for ak, afams in _FAMILY_ALIASES.items():
                    if len(ak) >= 4 and (check_key.startswith(ak) or ak.startswith(check_key)):
                        alias_families.extend(afams)

        seen_alias = set()
        for fam in alias_families:
            fk = _normalize_key(fam)
            if fk in seen_alias:
                continue
            seen_alias.add(fk)
            pool = self._by_family.get(fk, [])
            entry = self._pick_best_style(pool, is_bold, is_italic)
            if entry:
                try:
                    fobj, fbuf = self.load_system_font(entry)
                    ok, _ = font_covers_text(fobj, text)
                    if ok:
                        return ResolvedFont(
                            font=fobj,
                            display_name=entry.full_name,
                            family=entry.family,
                            is_bold=entry.is_bold,
                            is_italic=entry.is_italic,
                            tier=3,
                            match_label=f"Khớp tương đương: {entry.full_name} (từ {raw_clean or 'gốc'})",
                            source_path=entry.path,
                            font_buffer=fbuf,
                        )
                except Exception:
                    continue

        # --- Tier 4: Style-Metric Vietnamese-Complete System Fallback ---
        return self._resolve_fallback(
            text=text,
            want_bold=is_bold,
            want_italic=is_italic,
            want_serif=is_serif,
            want_mono=is_mono,
            reason_prefix=f"Tương thích kiểu chữ ({raw_clean or 'gốc'}) ->",
        )

    def _resolve_fallback(
        self,
        text: str,
        want_bold: bool,
        want_italic: bool,
        want_serif: bool,
        want_mono: bool,
        reason_prefix: str = "Font thay thế:",
    ) -> ResolvedFont:
        if want_mono:
            order = ["Consolas", "Courier New", "Segoe UI", "Arial"]
        elif want_serif:
            order = ["Times New Roman", "Cambria", "Georgia", "Arial", "Segoe UI"]
        else:
            order = ["Arial", "Segoe UI", "Calibri", "Tahoma", "Times New Roman"]

        for fam in order:
            pool = self._by_family.get(_normalize_key(fam), [])
            entry = self._pick_best_style(pool, want_bold, want_italic)
            if entry:
                try:
                    fobj, fbuf = self.load_system_font(entry)
                    ok, missing = font_covers_text(fobj, text)
                    if ok:
                        return ResolvedFont(
                            font=fobj,
                            display_name=entry.full_name,
                            family=entry.family,
                            is_bold=entry.is_bold,
                            is_italic=entry.is_italic,
                            tier=4,
                            match_label=f"{reason_prefix} {entry.full_name}",
                            source_path=entry.path,
                            font_buffer=fbuf,
                            missing_chars=missing,
                        )
                except Exception:
                    continue

        # Ultimate fallback: PyMuPDF built-in Helvetica / Times / Courier
        builtin = "cour" if want_mono else ("tiro" if want_serif else "helv")
        fobj = pymupdf.Font(builtin)
        _, missing = font_covers_text(fobj, text)
        return ResolvedFont(
            font=fobj,
            display_name=fobj.name,
            family=fobj.name,
            is_bold=want_bold,
            is_italic=want_italic,
            tier=4,
            match_label=f"Font mặc định PDF ({fobj.name})",
            source_path=None,
            font_buffer=None,
            missing_chars=missing,
        )
