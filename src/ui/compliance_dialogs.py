"""Microsoft Store Compliance Dialogs: Privacy Policy, Local Data Control & Third-Party Licenses."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from src.ui.i18n import tr


def resolve_bundled_doc(filename: str) -> Optional[Path]:
    """Locate bundled compliance document across development, PyInstaller --onefile, and MSIX --onedir."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / filename)
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / filename)
        candidates.append(exe_dir / "_internal" / filename)
    project_root = Path(__file__).resolve().parent.parent.parent
    candidates.append(project_root / filename)
    for c in candidates:
        if c.is_file():
            return c
    return None


def get_local_app_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))
    return base / "PDFStudio"


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                pass
    return total


class PrivacyDataDialog(QDialog):
    """Displays Privacy Policy and provides transparent user control over local app data."""

    data_cleared = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg_privacy_title"))
        self.resize(720, 560)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.setContentsMargins(16, 16, 16, 16)

        self.data_dir = get_local_app_data_dir()
        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setObjectName("SubLabel")
        lay.addWidget(self.lbl_info)
        self._refresh_size_label()

        viewer = QTextBrowser()
        viewer.setOpenExternalLinks(True)
        doc_path = resolve_bundled_doc("PRIVACY_POLICY.md")
        if doc_path and doc_path.is_file():
            viewer.setMarkdown(doc_path.read_text(encoding="utf-8"))
        else:
            viewer.setPlainText(
                "PDF Studio processes PDF files locally on your computer with zero telemetry. "
                "Optional cloud AI calls only transmit content when explicitly triggered by the user."
            )
        lay.addWidget(viewer, 1)

        btn_row = QHBoxLayout()
        btn_open = QPushButton(tr("btn_open_data_dir"))
        btn_open.clicked.connect(self._open_data_dir)
        btn_clear = QPushButton(tr("btn_reset_all_data"))
        btn_clear.setObjectName("DangerBtn")
        btn_clear.clicked.connect(self._clear_local_data)
        btn_close = QPushButton(tr("btn_close"))
        btn_close.setObjectName("PrimaryBtn")
        btn_close.clicked.connect(self.accept)

        btn_row.addWidget(btn_open)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

    def _refresh_size_label(self) -> None:
        size_mb = _dir_size_bytes(self.data_dir) / (1024 * 1024)
        self.lbl_info.setText(tr("local_data_info", path=str(self.data_dir), size_mb=size_mb))

    def _open_data_dir(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.data_dir)))

    def _clear_local_data(self) -> None:
        ans = QMessageBox.question(
            self,
            tr("confirm_clear_title"),
            tr("confirm_clear_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        for fname in ("ai_config_v2.json", "font_cache_v1.json"):
            p = self.data_dir / fname
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
        logs_dir = self.data_dir / "logs"
        if logs_dir.is_dir():
            shutil.rmtree(logs_dir, ignore_errors=True)
        settings = QSettings("PDFStudio", "PDFStudioApp")
        settings.setValue("recent_files", [])
        self._refresh_size_label()
        self.data_cleared.emit()
        QMessageBox.information(self, tr("dlg_privacy_title"), tr("cleared_data_msg"))


class LicensesDialog(QDialog):
    """Displays bundled third-party open-source license notices (AGPL/LGPL/MIT/Apache/BSD)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg_licenses_title"))
        self.resize(720, 540)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.setContentsMargins(16, 16, 16, 16)

        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setFont(QFont("Consolas", 9))
        notice_path = resolve_bundled_doc("THIRD_PARTY_NOTICES.txt")
        if notice_path and notice_path.is_file():
            txt.setPlainText(notice_path.read_text(encoding="utf-8"))
        else:
            txt.setPlainText("Third-party notices file not found.")
        lay.addWidget(txt, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton(tr("btn_close"))
        btn_close.setObjectName("PrimaryBtn")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)


def _parse_semver(tag: str) -> tuple[int, ...]:
    parts = []
    for tok in tag.lstrip("vV").split("."):
        num = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts[:3]) or (0, 0, 0)


def check_github_latest_release(repo: str, current_version: str, timeout: float = 8.0) -> tuple[str, str, str]:
    """Opt-in manual update check via GitHub Releases HTTPS API (Zero Telemetry — only called on user click).
    Returns (status: 'latest'|'update'|'error', latest_version, release_url)."""
    import requests

    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        resp = requests.get(
            url,
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"ViPDF/{current_version}"},
            timeout=timeout,
            verify=True,
        )
        if resp.status_code != 200:
            return ("error", "", f"https://github.com/{repo}/releases")
        data = resp.json()
        tag = str(data.get("tag_name") or "").strip()
        html_url = str(data.get("html_url") or f"https://github.com/{repo}/releases").strip()
        if not html_url.startswith("https://"):
            html_url = f"https://github.com/{repo}/releases"
        if not tag:
            return ("error", "", html_url)
        if _parse_semver(tag) > _parse_semver(current_version):
            return ("update", tag.lstrip("vV"), html_url)
        return ("latest", tag.lstrip("vV"), html_url)
    except Exception:
        return ("error", "", f"https://github.com/{repo}/releases")
