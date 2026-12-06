"""Windows 11 Fluent-inspired dark theme and native DWM titlebar helpers."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QWidget

DARK_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #0e1117;
    color: #e6edf3;
    font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #e6edf3;
    font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
}

QFrame#TopBar, QFrame#MatrixToolbar, QFrame#FeaturedHeader {
    background-color: #151a23;
    border: 1px solid #252d3a;
    border-radius: 8px;
}

QFrame#FeaturedContainer {
    background-color: #11161f;
    border: 1px solid #252d3a;
    border-radius: 10px;
}

QFrame#MatrixContainer {
    background-color: #10141c;
    border: 1px solid #222936;
    border-radius: 10px;
}

QFrame#CameraTile {
    background-color: #151b26;
    border: 2px solid #263042;
    border-radius: 8px;
}

QFrame#CameraTile:hover {
    border: 2px solid #3c5478;
}

QFrame#CameraTile[selected="true"] {
    border: 2px solid #4cc2ff;
    background-color: #172231;
}

QSplitter::handle:vertical {
    background-color: #1c222e;
    height: 6px;
    margin: 2px 60px;
    border-radius: 3px;
}

QSplitter::handle:vertical:hover {
    background-color: #4cc2ff;
}

QPushButton {
    background-color: #212836;
    color: #e6edf3;
    border: 1px solid #323c4e;
    border-radius: 6px;
    padding: 5px 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #2a3447;
    border-color: #4a5974;
}

QPushButton:pressed {
    background-color: #1b2230;
}

QPushButton:disabled {
    color: #6b7688;
    background-color: #171c26;
    border-color: #222834;
}

QPushButton#PrimaryBtn {
    background-color: #0078d4;
    border: 1px solid #1890eb;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#PrimaryBtn:hover {
    background-color: #1686dc;
}

QPushButton#PrimaryBtn:pressed {
    background-color: #0066b8;
}

QPushButton#DangerBtn {
    background-color: #991b1b;
    border: 1px solid #dc2626;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#AccentToggle:checked {
    background-color: #0f3a5c;
    border: 1px solid #4cc2ff;
    color: #e0f4ff;
}

QLineEdit, QComboBox, QSpinBox {
    background-color: #0d1117;
    color: #e6edf3;
    border: 1px solid #303a4c;
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 22px;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #4cc2ff;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox QAbstractItemView {
    background-color: #161c26;
    color: #e6edf3;
    border: 1px solid #303a4c;
    selection-background-color: #0078d4;
}

QCheckBox {
    spacing: 6px;
    color: #d0d9e4;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #4a5870;
    background-color: #0f141d;
}

QCheckBox::indicator:checked {
    background-color: #0078d4;
    border-color: #4cc2ff;
}

QProgressBar#DwellBar {
    background-color: #1a2130;
    border: none;
    border-radius: 2px;
    max-height: 4px;
    min-height: 4px;
}

QProgressBar#DwellBar::chunk {
    background-color: #4cc2ff;
    border-radius: 2px;
}

QProgressBar#ScanBar {
    background-color: #1a2130;
    border: 1px solid #2a3447;
    border-radius: 4px;
    text-align: center;
    font-size: 11px;
    max-height: 16px;
}

QProgressBar#ScanBar::chunk {
    background-color: #0078d4;
    border-radius: 3px;
}

QStatusBar {
    background-color: #12161f;
    color: #9ba8ba;
    border-top: 1px solid #222a38;
}

QLabel#MutedLabel {
    color: #8b98ab;
    font-size: 12px;
}

QLabel#BadgeLabel {
    background-color: #1f2a3d;
    color: #93c5fd;
    border: 1px solid #2e405e;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 11px;
    font-weight: 600;
}

QMenu {
    background-color: #181f2c;
    color: #e6edf3;
    border: 1px solid #323e54;
    border-radius: 6px;
    padding: 4px;
}

QMenu::item {
    padding: 6px 20px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #0078d4;
}

QScrollArea {
    border: none;
    background: transparent;
}
"""


def apply_windows11_dark_titlebar(window: QWidget) -> None:
    """Enable native Windows 11 dark titlebar via DwmSetWindowAttribute."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winId())
        dwmapi = ctypes.windll.dwmapi
        dark = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win11 & Win10 2004+)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
    except Exception:
        pass
