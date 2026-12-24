"""Automated Microsoft Store Compliance & Readiness Verification Suite."""

from __future__ import annotations

import os
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from PIL import Image
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import __version__
from src.core.viet_ocr import VietOCREngine, _all_models_verified, get_ocr_models_dir
from src.ui.compliance_dialogs import LicensesDialog, PrivacyDataDialog, resolve_bundled_doc
from src.ui.i18n import set_lang
from src.ui.main_window import MainWindow


def _app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    return QApplication.instance() or QApplication([])


def test_legal_and_privacy_docs_complete():
    priv = ROOT / "PRIVACY_POLICY.md"
    notices = ROOT / "THIRD_PARTY_NOTICES.txt"
    lic = ROOT / "LICENSE"
    assert priv.is_file() and notices.is_file() and lic.is_file()
    priv_txt = priv.read_text(encoding="utf-8")
    notices_txt = notices.read_text(encoding="utf-8")
    assert "AFFERO GENERAL PUBLIC LICENSE" in lic.read_text(encoding="utf-8").upper()

    # Privacy policy must disclose local-first, DPAPI, zero telemetry, optional AI/OCR network behavior
    for kw in ("DPAPI", "LOCALAPPDATA", "telemetry", "Gemini", "Ollama", "SHA-256"):
        assert kw.lower() in priv_txt.lower(), f"Missing privacy disclosure: {kw}"

    # Third-party notices must attribute critical copyleft & permissive components
    for kw in ("PyMuPDF", "AGPL-3.0", "PySide6", "LGPL-3.0", "RapidOCR", "VietOCR", "ONNX Runtime", "fontTools", "google-genai"):
        assert kw in notices_txt, f"Missing open-source notice: {kw}"

    assert resolve_bundled_doc("PRIVACY_POLICY.md") is not None
    assert resolve_bundled_doc("THIRD_PARTY_NOTICES.txt") is not None


def test_win32_app_manifest_store_standards():
    manifest_path = ROOT / "assets" / "app.manifest"
    assert manifest_path.is_file()
    txt = manifest_path.read_text(encoding="utf-8")
    root = ET.fromstring(txt)
    assert 'level="asInvoker"' in txt
    assert 'uiAccess="false"' in txt
    assert "PerMonitorV2" in txt
    assert "<longPathAware" in txt
    assert "{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}" in txt  # Windows 10/11 GUID
    assert root.tag.endswith("assembly")


def test_msix_manifest_and_visual_assets_dimensions():
    msix_dir = ROOT / "store_msix"
    manifest_path = msix_dir / "AppxManifest.xml"
    assert manifest_path.is_file()
    tree = ET.parse(manifest_path)
    root = tree.getroot()
    ns = {
        "m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
        "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10",
        "rescap": "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities",
    }

    ident = root.find("m:Identity", ns)
    assert ident is not None
    ver_parts = ident.attrib["Version"].split(".")
    assert len(ver_parts) == 4 and all(p.isdigit() for p in ver_parts)
    assert ident.attrib["ProcessorArchitecture"] == "x64"

    # Minimal capability check: only runFullTrust
    caps = [c.attrib["Name"] for c in root.findall("m:Capabilities/rescap:Capability", ns)]
    assert caps == ["runFullTrust"]

    # File type association for .pdf
    fts = [f.text for f in root.findall(".//uap:SupportedFileTypes/uap:FileType", ns)]
    assert ".pdf" in fts

    # Verify every expected Store PNG asset exists and has exact pixel dimensions
    expected_dims = {
        "StoreLogo.png": (50, 50),
        "StoreLogo.scale-200.png": (100, 100),
        "Square44x44Logo.png": (44, 44),
        "Square44x44Logo.targetsize-16.png": (16, 16),
        "Square44x44Logo.targetsize-32.png": (32, 32),
        "Square44x44Logo.targetsize-48.png": (48, 48),
        "Square44x44Logo.targetsize-256.png": (256, 256),
        "Square44x44Logo.altform-unplated_targetsize-32.png": (32, 32),
        "Square150x150Logo.png": (150, 150),
        "Wide310x150Logo.png": (310, 150),
        "SplashScreen.png": (620, 300),
        "StoreListing_Icon_300x300.png": (300, 300),
    }
    assets_dir = msix_dir / "Assets"
    for fname, (w, h) in expected_dims.items():
        p = assets_dir / fname
        assert p.is_file(), f"Missing Store asset: {fname}"
        with Image.open(p) as im:
            assert im.size == (w, h), f"Wrong size for {fname}: {im.size} != {(w, h)}"


def test_readonly_ocr_models_dir_and_offline_resilience(tmp_path):
    # 1. If a read-only dir has NO models and network is offline, engine redirects to user-writable dir
    #    and raises a clean RuntimeError instead of crashing with PermissionError or raw traceback.
    ro_dir = tmp_path / "readonly_windowsapps_ocr"
    ro_dir.mkdir()
    user_fallback = tmp_path / "user_localappdata_ocr"

    engine = VietOCREngine(models_dir=ro_dir)
    with patch("src.core.viet_ocr._is_dir_writable", return_value=False), \
         patch("src.core.viet_ocr.get_user_ocr_models_dir", return_value=user_fallback), \
         patch("src.core.viet_ocr.requests.get", side_effect=requests.ConnectionError("Offline")):
        with pytest.raises(RuntimeError) as exc_info:
            engine.ensure_models()
        assert "Không thể kết nối mạng" in str(exc_info.value)
        assert engine.models_dir == user_fallback

    # 2. If all 5 models are verified in a read-only dir, ensure_models returns with ZERO writes.
    real_dir = get_ocr_models_dir()
    if _all_models_verified(real_dir):
        eng2 = VietOCREngine(models_dir=real_dir)
        with patch("src.core.viet_ocr._is_dir_writable", return_value=False), \
             patch("src.core.viet_ocr._download_file", side_effect=AssertionError("Must not download when verified")):
            eng2.ensure_models()


def test_compliance_dialogs_and_bilingual_help_menu():
    app = _app()
    win = MainWindow()
    app.processEvents()

    # Check Help menu has Privacy & Licenses actions in both VI and EN
    set_lang("vi")
    win.retranslate_ui()
    assert "Quyền riêng tư" in win.act_privacy.text()
    assert "Giấy phép" in win.act_licenses.text()

    set_lang("en")
    win.retranslate_ui()
    assert "Privacy" in win.act_privacy.text()
    assert "Licenses" in win.act_licenses.text()

    # Instantiate both dialogs headlessly without crashing
    dlg_p = PrivacyDataDialog(win)
    dlg_l = LicensesDialog(win)
    app.processEvents()
    assert dlg_p.windowTitle()
    assert dlg_l.windowTitle()
    dlg_p.close()
    dlg_l.close()

    # Restore default Vietnamese
    set_lang("vi")
    win.retranslate_ui()
    win.close()
    app.processEvents()


def _check_pe_binary_store_hardening(exe_path: Path):
    data = exe_path.read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_off : pe_off + 4] == b"PE\x00\x00"
    machine, nsec = struct.unpack_from("<HH", data, pe_off + 4)
    opt_off = pe_off + 24
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    dll_chars = struct.unpack_from("<H", data, opt_off + 70)[0]

    # Security flags required for modern Windows / Microsoft Store WACK
    assert machine == 0x8664, "Must be 64-bit x64 PE"
    assert bool(dll_chars & 0x0020), "Must enable HIGH_ENTROPY_VA"
    assert bool(dll_chars & 0x0040), "Must enable DYNAMIC_BASE (ASLR)"
    assert bool(dll_chars & 0x0100), "Must enable NX_COMPAT (DEP)"
    assert bool(dll_chars & 0x4000), "Must enable GUARD_CF (Control Flow Guard)"

    # Ensure NOT UPX-packed (avoids SmartScreen/Defender heuristic flags)
    sec_off = opt_off + opt_size
    sec_names = [
        data[sec_off + i * 40 : sec_off + i * 40 + 8].rstrip(b"\x00").decode("ascii", errors="ignore")
        for i in range(nsec)
    ]
    assert not any(n.upper().startswith("UPX") for n in sec_names), f"Found UPX section: {sec_names}"

    # Ensure embedded manifest contains asInvoker + PerMonitorV2 + longPathAware
    idx = data.find(b"<assembly ")
    assert idx != -1, "Missing embedded Win32 application manifest"
    end = data.find(b"</assembly>", idx)
    manifest_xml = data[idx : end + 11].decode("utf-8", errors="replace")
    assert 'level="asInvoker"' in manifest_xml
    assert "PerMonitorV2" in manifest_xml
    assert "longPathAware" in manifest_xml


def test_built_store_and_portable_binaries_strict():
    """Strictly validates BOTH compiled v2.4.0 Vi PDF EXEs (Portable + MSIX onedir)."""
    targets = [ROOT / "dist" / "Vi_PDF.exe", ROOT / "store_msix" / "App" / "Vi_PDF.exe"]
    for exe_path in targets:
        assert exe_path.is_file(), f"Missing built binary: {exe_path}"
        _check_pe_binary_store_hardening(exe_path)
    # MSIX Store payload must bundle complete SHA-256-verified offline VietOCR models
    bundled_ocr = ROOT / "store_msix" / "App" / "ocr_models"
    assert _all_models_verified(bundled_ocr), "MSIX Store payload missing verified offline ocr_models"
    assert __version__ == "2.4.0"
