# -*- mode: python ; coding: utf-8 -*-
"""Microsoft Store MSIX-ready PyInstaller --onedir spec for Vi PDF v2.4.0.
  1. Zero %TEMP% runtime DLL extraction (passes WACK cleanly & launches ~3x faster).
  2. Runs cleanly from read-only C:\\Program Files\\WindowsApps\\...
  3. Keeps PySide6 / Qt6 DLLs dynamically separable (LGPL-3.0 compliant).
  4. No UPX compression (eliminates AV/SmartScreen false positives).
"""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

fonttools_hidden = (
    collect_submodules("fontTools.ttLib.tables")
    + ["fontTools.ttLib.ttFont", "fontTools.ttLib.ttCollection"]
)
rapidocr_hidden = collect_submodules("rapidocr")
docx_hidden = collect_submodules("docx")

hiddenimports = [
    "PySide6.QtSvg",
    "PySide6.QtXml",
    "PySide6.QtPrintSupport",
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

rapidocr_datas = [
    item for item in collect_data_files("rapidocr")
    if not item[0].lower().endswith(".onnx")
]
docx_datas = [
    item for item in collect_data_files("docx")
    if "default-docx-template" not in item[0].replace("\\", "/").lower()
]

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
        ("assets/vi_pdf.ico", "assets"),
        ("PRIVACY_POLICY.md", "."),
        ("THIRD_PARTY_NOTICES.txt", "."),
        ("LICENSE", "."),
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
    [],
    exclude_binaries=True,
    name="Vi_PDF",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/vi_pdf.ico",
    manifest="assets/app.manifest",
    version="version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="Vi_PDF_Store",
)
