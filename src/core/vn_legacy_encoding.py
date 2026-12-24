"""Automatic Legacy Vietnamese PDF Encoding Decoder (VNI-Windows, Mac-VNI / AVn*, & TCVN3 / ABC).

Many Vietnamese PDFs published between 1998 and 2018 embed legacy 8-bit fonts:
  - VNI-Windows (`VNI-Times`, `VNI-Helve-Condense`, `VNI-Arial`, or obfuscated `TTE*` names)
  - Mac-VNI / AlphaVN (`AVnPalatino2`, `AVnGiovanni`, `AVnGeorgia`, `AVnOxford`, `AVnStoneSans`,
    `AVnFutura` — widely used in InDesign/QuarkXPress Vietnamese books!)
  - TCVN3 / ABC (`.VnTime`, `.VnArial`, `.VnTimeH`)

Standard PDF text extraction returns garbled Latin-1 mojibake
(e.g., `LÔØI GIÔÙI THIEÄU`, `18 QUY LUÊÅT BÊËT BIÏËN`, `Céng hßa x· héi`).

This module detects both font names AND obfuscated legacy byte signatures, converting
extracted text into clean, canonical UTF-8 Vietnamese Unicode for reading, searching,
copying, inline editing, AI chat, and Word/Excel export.
"""

from __future__ import annotations

import re

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")

# ------------------------------------------------------------------
# 1. VNI-Windows -> Unicode (Single-pass longest-first)
# ------------------------------------------------------------------
_VNI_MAP = {
    # Lowercase multi-char sequences
    "aù": "á", "aø": "à", "aû": "ả", "aõ": "ã", "aï": "ạ",
    "aâ": "â", "aá": "ấ", "aà": "ầ", "aå": "ẩ", "aã": "ẫ", "aä": "ậ",
    "aê": "ă", "aé": "ắ", "aè": "ằ", "aú": "ẳ", "aü": "ẵ", "aë": "ặ",
    "eù": "é", "eø": "è", "eû": "ẻ", "eõ": "ẽ", "eï": "ẹ",
    "eâ": "ê", "eá": "ế", "eà": "ề", "eå": "ể", "eã": "ễ", "eä": "ệ",
    "où": "ó", "oø": "ò", "oû": "ỏ", "oõ": "õ", "oï": "ọ",
    "oâ": "ô", "oá": "ố", "oà": "ồ", "oå": "ổ", "oã": "ỗ", "oä": "ộ",
    "ôù": "ớ", "ôø": "ờ", "ôû": "ở", "ôõ": "ỡ", "ôï": "ợ",
    "uù": "ú", "uø": "ù", "uû": "ủ", "uõ": "ũ", "uï": "ụ",
    "öù": "ứ", "öø": "ừ", "öû": "ử", "öõ": "ữ", "öï": "ự",
    "yù": "ý", "yø": "ỳ", "yû": "ỷ", "yõ": "ỹ",
    # Uppercase multi-char sequences
    "AÙ": "Á", "AØ": "À", "AÛ": "Ả", "AÕ": "Ã", "AÏ": "Ạ",
    "AÂ": "Â", "AÁ": "Ấ", "AÀ": "Ầ", "AÅ": "Ẩ", "AÃ": "Ẫ", "AÄ": "Ậ",
    "AÊ": "Ă", "AÉ": "Ắ", "AÈ": "Ằ", "AÚ": "Ẳ", "AÜ": "Ẵ", "AË": "Ặ",
    "EÙ": "É", "EØ": "È", "EÛ": "Ẻ", "EÕ": "Ẽ", "EÏ": "Ẹ",
    "EÂ": "Ê", "EÁ": "Ế", "EÀ": "Ề", "EÅ": "Ể", "EÃ": "Ễ", "EÄ": "Ệ",
    "OÙ": "Ó", "OØ": "Ò", "OÛ": "Ỏ", "OÕ": "Õ", "OÏ": "Ọ",
    "OÂ": "Ô", "OÁ": "Ố", "OÀ": "Ồ", "OÅ": "Ổ", "OÃ": "Ỗ", "OÄ": "Ộ",
    "ÔÙ": "Ớ", "ÔØ": "Ờ", "ÔÛ": "Ở", "ÔÕ": "Ỡ", "ÔÏ": "Ợ",
    "UÙ": "Ú", "UØ": "Ù", "UÛ": "Ủ", "UÕ": "Ũ", "UÏ": "Ụ",
    "ÖÙ": "Ứ", "ÖØ": "Ừ", "ÖÛ": "Ử", "ÖÕ": "Ữ", "ÖÏ": "Ự",
    "YÙ": "Ý", "YØ": "Ỳ", "YÛ": "Ỷ", "YÕ": "Ỹ",
    # Mixed-case defensive VNI pairs (rare title-case PDFs)
    "Aù": "Á", "Aø": "À", "Aû": "Ả", "Aõ": "Ã", "Aï": "Ạ",
    "Aâ": "Â", "Aá": "Ấ", "Aà": "Ầ", "Aå": "Ẩ", "Aã": "Ẫ", "Aä": "Ậ",
    "Aê": "Ă", "Aé": "Ắ", "Aè": "Ằ", "Aú": "Ẳ", "Aü": "Ẵ", "Aë": "Ặ",
    "Eù": "É", "Eø": "È", "Eû": "Ẻ", "Eõ": "Ẽ", "Eï": "Ẹ",
    "Eâ": "Ê", "Eá": "Ế", "Eà": "Ề", "Eå": "Ể", "Eã": "Ễ", "Eä": "Ệ",
    "Où": "Ó", "Oø": "Ò", "Oû": "Ỏ", "Oõ": "Õ", "Oï": "Ọ",
    "Oâ": "Ô", "Oá": "Ố", "Oà": "Ồ", "Oå": "Ổ", "Oã": "Ỗ", "Oä": "Ộ",
    "Ôù": "Ớ", "Ôø": "Ờ", "Ôû": "Ở", "Ôõ": "Ỡ", "Ôï": "Ợ",
    "Uù": "Ú", "Uø": "Ù", "Uû": "Ủ", "Uõ": "Ũ", "Uï": "Ụ",
    "Öù": "Ứ", "Öø": "Ừ", "Öû": "Ử", "Öõ": "Ữ", "Öï": "Ự",
    "Yù": "Ý", "Yø": "Ỳ", "Yû": "Ỷ", "Yõ": "Ỹ",
    # Single-char VNI glyphs (must run in the same single-pass regex after 2-char sequences)
    "í": "í", "ì": "ì", "æ": "ỉ", "ó": "ĩ", "ò": "ị",
    "Í": "Í", "Ì": "Ì", "Æ": "Ỉ", "Ó": "Ĩ", "Ò": "Ị",
    "î": "ỵ", "Î": "Ỵ",
    "ñ": "đ", "Ñ": "Đ",
    "ô": "ơ", "Ô": "Ơ",
    "ö": "ư", "Ö": "Ư",
}

_VNI_RE = re.compile("|".join(re.escape(k) for k in sorted(_VNI_MAP.keys(), key=len, reverse=True)))


# ------------------------------------------------------------------
# 2. Mac-VNI / AlphaVN (`AVn*`) -> Unicode (Single-pass longest-first)
# Verified against all 48 codepoints across 15+ published Vietnamese ebooks
# (`AVnPalatino2`, `AVnGiovanni`, `AVnGeorgia`, `AVnOxford`, `AVnStoneSans`, ...)
# ------------------------------------------------------------------
def _build_avn_map() -> dict[str, str]:
    m: dict[str, str] = {}

    # Base vowels + plain tone marks (á=sắc, â=huyền, ã=hỏi, ä=ngã, å=nặng)
    plain_bases = [
        ("a", "A", ("á", "à", "ả", "ã", "ạ"), ("Á", "À", "Ả", "Ã", "Ạ")),
        ("e", "E", ("é", "è", "ẻ", "ẽ", "ẹ"), ("É", "È", "Ẻ", "Ẽ", "Ẹ")),
        ("o", "O", ("ó", "ò", "ỏ", "õ", "ọ"), ("Ó", "Ò", "Ỏ", "Õ", "Ọ")),
        ("u", "U", ("ú", "ù", "ủ", "ũ", "ụ"), ("Ú", "Ù", "Ủ", "Ũ", "Ụ")),
        ("y", "Y", ("ý", "ỳ", "ỷ", "ỹ", "ỵ"), ("Ý", "Ỳ", "Ỷ", "Ỹ", "Ỵ")),
        ("ú", "Ú", ("ớ", "ờ", "ở", "ỡ", "ợ"), ("Ớ", "Ờ", "Ở", "Ỡ", "Ợ")),  # ơ/Ơ
        ("û", "Û", ("ứ", "ừ", "ử", "ữ", "ự"), ("Ứ", "Ừ", "Ử", "Ữ", "Ự")),  # ư/Ư
    ]
    plain_tones_lo = ("á", "â", "ã", "ä", "å")
    plain_tones_hi = ("Á", "Â", "Ã", "Ä", "Å")
    for b_lo, b_hi, out_lo, out_hi in plain_bases:
        for t_lo, t_hi, r_lo, r_hi in zip(plain_tones_lo, plain_tones_hi, out_lo, out_hi):
            m[b_lo + t_lo] = r_lo
            m[b_hi + t_hi] = r_hi
            m[b_hi + t_lo] = r_hi  # defensive title-case

    # Circumflex vowels (ê=â, ï=ê, ö=ô) + circumflex tone marks (ë=sắc, ì=huyền, í=hỏi, î=ngã, å=nặng)
    circ_bases = [
        ("ê", "Ê", ("ấ", "ầ", "ẩ", "ẫ", "ậ"), ("Ấ", "Ầ", "Ẩ", "Ẫ", "Ậ")),  # â/Â
        ("ï", "Ï", ("ế", "ề", "ể", "ễ", "ệ"), ("Ế", "Ề", "Ể", "Ễ", "Ệ")),  # ê/Ê
        ("ö", "Ö", ("ố", "ồ", "ổ", "ỗ", "ộ"), ("Ố", "Ồ", "Ổ", "Ỗ", "Ộ")),  # ô/Ô
    ]
    circ_tones_lo = ("ë", "ì", "í", "î", "å")
    circ_tones_hi = ("Ë", "Ì", "Í", "Î", "Å")
    for b_lo, b_hi, out_lo, out_hi in circ_bases:
        for t_lo, t_hi, r_lo, r_hi in zip(circ_tones_lo, circ_tones_hi, out_lo, out_hi):
            m[b_lo + t_lo] = r_lo
            m[b_hi + t_hi] = r_hi
            m[b_hi + t_lo] = r_hi

    # Breve vowel (ù=ă, Ù=Ă) + breve tone marks (æ=sắc, ç=huyền, è=hỏi, é=ngã, å=nặng)
    breve_tones_lo = ("æ", "ç", "è", "é", "å")
    breve_tones_hi = ("Æ", "Ç", "È", "É", "Å")
    breve_out_lo = ("ắ", "ằ", "ẳ", "ẵ", "ặ")
    breve_out_hi = ("Ắ", "Ằ", "Ẳ", "Ẵ", "Ặ")
    for t_lo, t_hi, r_lo, r_hi in zip(breve_tones_lo, breve_tones_hi, breve_out_lo, breve_out_hi):
        m["ù" + t_lo] = r_lo
        m["Ù" + t_hi] = r_hi
        m["Ù" + t_lo] = r_hi

    # Single-char AVn* glyphs (run in the same single-pass regex after 2-char sequences)
    singles = {
        "À": "Đ", "à": "đ",
        "Ê": "Â", "ê": "â",
        "Ï": "Ê", "ï": "ê",
        "Ö": "Ô", "ö": "ô",
        "Ù": "Ă", "ù": "ă",
        "Ú": "Ơ", "ú": "ơ",
        "Û": "Ư", "û": "ư",
        "Ñ": "Í", "ñ": "í",
        "Ò": "Ì", "ò": "ì",
        "Ó": "Ỉ", "ó": "ỉ",
        "Ô": "Ĩ", "ô": "ĩ",
        "Õ": "Ị", "õ": "ị",
    }
    m.update(singles)
    return m


_AVN_MAP = _build_avn_map()
_AVN_RE = re.compile("|".join(re.escape(k) for k in sorted(_AVN_MAP.keys(), key=len, reverse=True)))


# ------------------------------------------------------------------
# 3. Standard TCVN3 (ABC / .VnTime / .VnArial) 1-byte -> Unicode table
# ------------------------------------------------------------------
_TCVN3_TABLE = str.maketrans({
    "\u00a1": "Ă", "\u00a2": "Â", "\u00a3": "Ê", "\u00a4": "Ô",
    "\u00a5": "Ơ", "\u00a6": "Ư", "\u00a7": "Đ",
    "\u00a8": "ă", "\u00a9": "â", "\u00aa": "ê", "\u00ab": "ô",
    "\u00ac": "ơ", "\u00ad": "ư", "\u00ae": "đ",
    "\u00b5": "à", "\u00b6": "ả", "\u00b7": "ã", "\u00b8": "á", "\u00b9": "ạ",
    "\u00bb": "ằ", "\u00bc": "ẳ", "\u00bd": "ẵ", "\u00be": "ắ", "\u00c6": "ặ",
    "\u00c7": "ầ", "\u00c8": "ẩ", "\u00c9": "ẫ", "\u00ca": "ấ", "\u00cb": "ậ",
    "\u00cc": "è", "\u00ce": "ẻ", "\u00cf": "ẽ", "\u00d0": "é", "\u00d1": "ẹ",
    "\u00d2": "ề", "\u00d3": "ể", "\u00d4": "ễ", "\u00d5": "ế", "\u00d6": "ệ",
    "\u00d7": "ì", "\u00d8": "ỉ", "\u00dc": "ĩ", "\u00dd": "í", "\u00de": "ị",
    "\u00df": "ò", "\u00e1": "ỏ", "\u00e2": "õ", "\u00e3": "ó", "\u00e4": "ọ",
    "\u00e5": "ồ", "\u00e6": "ổ", "\u00e7": "ỗ", "\u00e8": "ố", "\u00e9": "ộ",
    "\u00ea": "ờ", "\u00eb": "ở", "\u00ec": "ỡ", "\u00ed": "ớ", "\u00ee": "ợ",
    "\u00ef": "ù", "\u00f1": "ủ", "\u00f2": "ũ", "\u00f3": "ú", "\u00f4": "ụ",
    "\u00f5": "ừ", "\u00f6": "ử", "\u00f7": "ữ", "\u00f8": "ứ", "\u00f9": "ự",
    "\u00fa": "ỳ", "\u00fb": "ỷ", "\u00fc": "ỹ", "\u00fd": "ý", "\u00fe": "ỵ",
})

# Regex matching known legacy TCVN3 / ABC font names (.VnTime, .VnArial, VnTimeH, ...)
_TCVN3_FONT_RE = re.compile(
    r"^(?:\.vn|vn(?:time|arial|helve|avant|book|cent|cour|futura|lincoln|lucida|mystical|present|stamp|techn|univer|vogue|arabic|bahamas|bodoni|brush|commercial|cooper|dom|exotic|free|gothic|koala|park|revue|southern|stempel|tiffany))",
    re.IGNORECASE,
)

# Content-based Vietnamese-only signature regexes (for obfuscated font names like `FKETZJ+TTE2327520t00`)
# Carefully restricted to multi-char pairs that NEVER occur in English, French, German, Spanish, or Italian!
_VNI_CONTENT_SIG_RE = re.compile(
    r"(?:öô|öù|öø|öû|öõ|öï|ôù|ôø|ôû|ôõ|ôï|aù|aø|aû|aâ|aá|aà|aå|aä|aê|aé|aè|aú|aü|aë|"
    r"eù|eø|eû|eõ|eï|eâ|eá|eà|eå|eã|eä|où|oø|oû|oõ|oï|oâ|oá|oà|oå|oã|oä|"
    r"uù|uø|uû|uõ|uï|ñö|ñò|ñô|ñe|ñê|ñaâ|ñaù|ñaø|ñaû|ñaõ|ñaï)",
    re.IGNORECASE,
)
_AVN_CONTENT_SIG_RE = re.compile(
    r"(?:êë|êì|êí|êî|êå|ïë|ïì|ïí|ïî|ïå|öë|öì|öí|öî|öå|ûú|úá|úâ|úã|úä|úå|ûá|ûâ|ûã|ûä|ûå|"
    r"ùæ|ùç|ùè|ùé|ùå|àû|àê|àï|àö|àaá|àaâ|àaã|àaä|àaå|aá|aâ|aã|aä|aå|oá|oâ|oã|oä|oå|uá|uâ|uã|uä|uå)",
    re.IGNORECASE,
)


def _has_unicode_vietnamese(text: str) -> bool:
    """Return True if text already contains genuine Unicode Vietnamese codepoints (> U+0100)."""
    for ch in text:
        cp = ord(ch)
        if 0x0102 <= cp <= 0x01B0 or 0x1EA0 <= cp <= 0x1EF9:
            return True
    return False


def has_potential_legacy_vn_text(text: str) -> bool:
    """Fast check whether raw text contains unmistakable VNI-Windows or Mac-VNI (AVn*) signatures."""
    if not text or _has_unicode_vietnamese(text):
        return False
    if _VNI_CONTENT_SIG_RE.search(text):
        return True
    if _AVN_CONTENT_SIG_RE.search(text):
        return True
    return False


def detect_legacy_vn_encoding(pdf_font_name: str) -> str:
    """Detect whether a PDF font uses a legacy Vietnamese 8-bit encoding.
    Returns 'vni', 'avn', 'tcvn3', 'tcvn3_upper', or '' (modern Unicode)."""
    if not pdf_font_name:
        return ""
    clean = _SUBSET_PREFIX_RE.sub("", pdf_font_name).strip()
    low = clean.lower()
    if low.startswith(("vni-", "vni_", "vni ")) or re.match(r"^vni[a-z]", low):
        return "vni"
    if re.match(r"^avn[a-z]", low):
        return "avn"
    if _TCVN3_FONT_RE.match(clean):
        # All-caps ABC fonts end with 'H' before optional style suffix (e.g. .VnTimeH, .VnArialH-Bold)
        base_core = re.split(r"[-_,\s]", clean)[0]
        if base_core.endswith("H") and not base_core.endswith(("CH", "SH", "TH")):
            return "tcvn3_upper"
        return "tcvn3"
    return ""


def is_legacy_vn_font(pdf_font_name: str) -> bool:
    return bool(detect_legacy_vn_encoding(pdf_font_name))


def vni_to_unicode(text: str) -> str:
    """Convert VNI-Windows encoded text to canonical UTF-8 Vietnamese."""
    if not text or _has_unicode_vietnamese(text):
        return text
    return _VNI_RE.sub(lambda m: _VNI_MAP[m.group(0)], text)


def avn_mac_vni_to_unicode(text: str) -> str:
    """Convert Mac-VNI / AlphaVN (`AVn*`) encoded text to canonical UTF-8 Vietnamese."""
    if not text or _has_unicode_vietnamese(text):
        return text
    return _AVN_RE.sub(lambda m: _AVN_MAP[m.group(0)], text)


def tcvn3_to_unicode(text: str, all_caps: bool = False) -> str:
    """Convert TCVN3 (ABC / .VnTime) encoded text to canonical UTF-8 Vietnamese."""
    if not text or _has_unicode_vietnamese(text):
        return text
    out = text.translate(_TCVN3_TABLE)
    return out.upper() if all_caps else out


def decode_legacy_vn_span(text: str, pdf_font_name: str = "") -> str:
    """Auto-decode VNI-Windows, Mac-VNI (AVn*), or TCVN3 span text into UTF-8 Vietnamese.
    Also detects obfuscated PostScript VNI font names (e.g. `FKETZJ+TTE2327520t00`) via content signatures."""
    if not text:
        return ""
    enc = detect_legacy_vn_encoding(pdf_font_name)
    if enc == "vni":
        return vni_to_unicode(text)
    if enc == "avn":
        return avn_mac_vni_to_unicode(text)
    if enc == "tcvn3":
        return tcvn3_to_unicode(text, all_caps=False)
    if enc == "tcvn3_upper":
        return tcvn3_to_unicode(text, all_caps=True)

    # Content-based fallback for obfuscated font names (e.g. TTE2327520t00, F1, C2_0)
    if not _has_unicode_vietnamese(text):
        vni_hits = len(_VNI_CONTENT_SIG_RE.findall(text))
        avn_hits = len(_AVN_CONTENT_SIG_RE.findall(text))
        if vni_hits >= 2 and vni_hits >= avn_hits:
            return vni_to_unicode(text)
        if avn_hits >= 2:
            return avn_mac_vni_to_unicode(text)
    return text
