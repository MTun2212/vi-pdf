# -*- mode: python ; coding: utf-8 -*-
"""Optimized PyInstaller spec for standalone single-file PDF_Studio.exe v2.1.1
(Store-Hardened: Per-Monitor V2 DPI manifest, no UPX packer, bundled privacy & license notices)."""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

# Dynamic submodules required at runtime when frozen
fonttools_hidden = (
    collect_submodules("fontTools.ttLib.tables")
    + ["fontTools.ttLib.ttFont", "fontTools.ttLib.ttCollection"]
)
rapidocr_hidden = collect_submodules("rapidocr")
docx_hidden = collect_submodules("docx")

hiddenimports = [
    "PySide6.QtSvg",
    "PySide6.QtXml",
    "google.genai",
    "openpyxl",
    "lxml.etree",
    "lxml._elementpath",
    "onnxruntime",
    "cv2",
    "shapely",
    "pyclipper",
    "omegaconf",
    "yaml",
    *fonttools_hidden,
    *rapidocr_hidden,
    *docx_hidden,
]

# Collect RapidOCR YAML configs (skip bundling pre-downloaded .onnx weights inside .exe so .exe stays lean;
# OCR weights live persistently in %LOCALAPPDATA%/PDFStudio/ocr_models and auto-download once on first run)
rapidocr_datas = [
    item for item in collect_data_files("rapidocr")
    if not item[0].lower().endswith(".onnx")
]
docx_datas = collect_data_files("docx")

# Exclude giant unused Qt/ML/test modules to keep single-file .exe lean & fast
excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtCharts",
    "PySide6.QtGraphs",
    "PySide6.QtDataVisualization",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtRemoteObjects",
    "PySide6.QtSql",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtTest",
    "PySide6.QtUiTools",
    "PySide6.QtAxContainer",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "networkx",
    "pymupdf4llm",
    "pymupdf_layout",
    "pytest",
    "tkinter",
    "pygments",
    "tabulate",
    "matplotlib",
    "scipy",
]

a = Analysis(
    ["run.py"],
    pathex=["."],
    binaries=[],
    datas=[
        ("assets/pdf_studio.ico", "assets"),
        ("PRIVACY_POLICY.md", "."),
        ("THIRD_PARTY_NOTICES.txt", "."),
        *rapidocr_datas,
        *docx_datas,
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

_DROP_BIN_PREFIXES = (
    "qt6webengine",
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt6multimedia",
    "qt63d",
    "qt6charts",
    "qt6designer",
    "qt6sql",
    "qt6bluetooth",
    "qt6positioning",
    "qt6location",
    "qt6sensors",
    "qt6virtualkeyboard",
    "qt6shadertools",
    "qt6openglwidgets",
    "opengl32sw",
    "d3dcompiler",
    "libegl",
    "libglesv2",
)
a.binaries = [
    b for b in a.binaries
    if not any(b[0].lower().replace("\\", "/").split("/")[-1].startswith(p) for p in _DROP_BIN_PREFIXES)
]
a.datas = [
    d for d in a.datas
    if "qtwebengine" not in d[0].lower() and "translations" not in d[0].lower()
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="PDF_Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/pdf_studio.ico",
    manifest="assets/app.manifest",
    version="version_info.txt",
)
