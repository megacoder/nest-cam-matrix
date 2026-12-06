"""Application entry point for Nest Cam Matrix on Windows 11."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from .config import load_config
from .discovery import create_demo_cameras
from .models import StreamType
from .ui.main_window import MainWindow
from .ui.theme import DARK_STYLESHEET


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nest Cam Matrix — Windows 11 Google Home / Nest Camera Viewer")
    parser.add_argument("--network", "-n", help="Override target network CIDR (defaults to local non-routable subnet)")
    parser.add_argument("--demo", action="store_true", help="Launch with simulated live Nest cameras pre-loaded")
    parser.add_argument("--auto-scan", action="store_true", help="Automatically start scanning the target network on launch")
    args = parser.parse_args(argv)

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Nest Cam Matrix")
    app.setStyle("Fusion")
    app.setStyleSheet(DARK_STYLESHEET)

    cfg = load_config()
    if args.network:
        cfg.target_networks = args.network
    if args.demo and not any(c.stream_type == StreamType.DEMO for c in cfg.cameras):
        cfg.cameras.extend(create_demo_cameras())

    window = MainWindow(initial_config=cfg)
    window.show()

    if args.auto_scan:
        window._toggle_scan()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
