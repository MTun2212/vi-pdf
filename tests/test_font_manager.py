"""Unit tests for the 4-Tier Font Preservation Engine."""

from __future__ import annotations

import pymupdf
import pytest

from src.core.font_manager import FontManager, font_covers_text, parse_pdf_font_style

VIET_SAMPLE = "Cộng hòa xã hội chủ nghĩa Việt Nam — ẮẰẲẴẶ ẾỀỂỄỆ ỐỒỔỖỘ ỚỜỞỠỢ ỨỪỬỮỰ Đđ"


@pytest.fixture(scope="module")
def fm() -> FontManager:
    return FontManager()


def test_windows_font_index_populated(fm: FontManager):
    assert len(fm.entries) > 20
    fams = fm.list_available_families()
    assert "Times New Roman" in fams
    assert "Arial" in fams


def test_parse_pdf_font_style():
    base, bold, ital, serif, mono = parse_pdf_font_style("ABCDEF+TimesNewRomanPS-BoldMT", 20)
    assert base.lower() == "timesnewroman"
    assert bold is True
    assert ital is False
    assert serif is True
    assert mono is False

    base2, bold2, ital2, _, _ = parse_pdf_font_style("TimesNewRomanPSMT", 4)
    assert base2.lower() == "timesnewroman"
    assert bold2 is False
    assert ital2 is False

    base3, bold3, ital3, _, _ = parse_pdf_font_style("XYZABC+Arial-BoldItalicMT", 18)
    assert base3.lower() == "arial"
    assert bold3 is True
    assert ital3 is True


@pytest.mark.parametrize(
    "pdf_font,flags,expected_family,exp_bold,exp_italic",
    [
        ("ABCDEF+TimesNewRomanPSMT", 4, "Times New Roman", False, False),
        ("ABCDEF+TimesNewRomanPS-BoldMT", 20, "Times New Roman", True, False),
        ("ABCDEF+TimesNewRomanPS-ItalicMT", 6, "Times New Roman", False, True),
        ("XYZABC+Arial-BoldMT", 16, "Arial", True, False),
        ("LMNOPQ+Calibri", 0, "Calibri", False, False),
        ("NOPQRS+Cambria", 4, "Cambria", False, False),
        ("CourierNewPSMT", 8, "Courier New", False, False),
        ("Helvetica-Bold", 16, "Arial", True, False),
    ],
)
def test_resolve_common_fonts_vietnamese(fm: FontManager, pdf_font, flags, expected_family, exp_bold, exp_italic):
    res = fm.resolve_for_span(pdf_font, flags, VIET_SAMPLE)
    assert res.family.lower() == expected_family.lower()
    assert res.is_bold == exp_bold
    assert res.is_italic == exp_italic
    ok, missing = font_covers_text(res.font, VIET_SAMPLE)
    assert ok, f"Missing glyphs for {pdf_font}: {missing}"


def test_embedded_full_font_tier1_and_subset_fallback_tier2(fm: FontManager):
    # Case 1: Full embedded Times New Roman font -> Tier 1!
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F0", fontfile=r"C:\Windows\Fonts\times.ttf")
    page.insert_text((50, 100), "Xin chào", fontname="F0", fontsize=14)
    doc_full = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    p_full = doc_full[0]
    span_font = p_full.get_text("dict")["blocks"][0]["lines"][0]["spans"][0]["font"]
    res1 = fm.resolve_for_span(span_font, 4, VIET_SAMPLE, doc=doc_full, page=p_full)
    assert res1.tier == 1
    ok, _ = font_covers_text(res1.font, VIET_SAMPLE)
    assert ok

    # Case 2: Subsetted PDF font (stripped cmap) -> safely falls back to Tier 2 Windows Times New Roman!
    doc.subset_fonts()
    doc_sub = pymupdf.open(stream=doc.tobytes(garbage=3, deflate=True), filetype="pdf")
    p_sub = doc_sub[0]
    span_font2 = p_sub.get_text("dict")["blocks"][0]["lines"][0]["spans"][0]["font"]
    res2 = fm.resolve_for_span(span_font2, 4, VIET_SAMPLE, doc=doc_sub, page=p_sub)
    assert res2.tier == 2
    assert res2.family == "Times New Roman"
    ok2, _ = font_covers_text(res2.font, VIET_SAMPLE)
    assert ok2
