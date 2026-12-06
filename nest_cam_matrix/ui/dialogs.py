"""Dialogs for Google Nest SDM OAuth2 setup, manual camera editing, and fullscreen preview."""

from __future__ import annotations

import threading
import uuid

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..models import CameraDevice, ConnectionState, SDMConfig, StreamType
from ..sdm_client import SDMClient
from .camera_tile import VideoCanvasWidget
from .theme import apply_windows11_dark_titlebar


class SDMSetupDialog(QDialog):
    """Configure Google Device Access (SDM) credentials and sign in via OAuth2."""

    auth_finished = Signal(bool, str)
    cameras_synced = Signal(list)

    def __init__(self, sdm_config: SDMConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sdm_config = sdm_config
        self.setWindowTitle("Google Home / Nest SDM API Setup")
        self.setMinimumWidth(540)
        apply_windows11_dark_titlebar(self)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        intro = QLabel(
            "Google Nest cameras encrypt live video via Google's Smart Device Management (SDM) API "
            "(Device Access Console) rather than exposing open LAN RTSP streams.\n\n"
            "Enter your Google Device Access Project ID and OAuth Desktop Client credentials below "
            "to stream live RTSP (2015–2020 Nest) and WebRTC (2021+ Nest Cam/Doorbell) feeds directly."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #b4c0d0; line-height: 1.4;")
        layout.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(8)

        self.project_edit = QLineEdit(sdm_config.project_id)
        self.project_edit.setPlaceholderText("e.g. 12345678-abcd-ef01-2345-6789abcdef01")

        self.client_id_edit = QLineEdit(sdm_config.client_id)
        self.client_id_edit.setPlaceholderText("xxxx.apps.googleusercontent.com")

        self.client_secret_edit = QLineEdit(sdm_config.client_secret)
        self.client_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.client_secret_edit.setPlaceholderText("GOCSPX-...")

        form.addRow("Device Access Project ID:", self.project_edit)
        form.addRow("OAuth Client ID:", self.client_id_edit)
        form.addRow("OAuth Client Secret:", self.client_secret_edit)
        layout.addLayout(form)

        self.status_label = QLabel(
            "Status: Signed in (refresh token saved)" if sdm_config.is_authenticated else "Status: Not signed in"
        )
        self.status_label.setStyleSheet(
            "color: #4ade80; font-weight: 600;" if sdm_config.is_authenticated else "color: #f59e0b;"
        )
        layout.addWidget(self.status_label)

        action_row = QHBoxLayout()
        self.signin_btn = QPushButton("Sign in with Google...")
        self.signin_btn.setObjectName("PrimaryBtn")
        self.signin_btn.clicked.connect(self._start_oauth)

        self.sync_btn = QPushButton("Sync Nest Cameras")
        self.sync_btn.setEnabled(sdm_config.is_authenticated)
        self.sync_btn.clicked.connect(self._sync_cameras)

        self.clear_btn = QPushButton("Sign Out")
        self.clear_btn.clicked.connect(self._sign_out)

        action_row.addWidget(self.signin_btn)
        action_row.addWidget(self.sync_btn)
        action_row.addWidget(self.clear_btn)
        layout.addLayout(action_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self._save_and_close)
        layout.addWidget(buttons)

        self.auth_finished.connect(self._on_auth_finished)

    def _apply_inputs(self) -> None:
        self.sdm_config.project_id = self.project_edit.text().strip()
        self.sdm_config.client_id = self.client_id_edit.text().strip()
        self.sdm_config.client_secret = self.client_secret_edit.text().strip()

    def _start_oauth(self) -> None:
        self._apply_inputs()
        if not self.sdm_config.is_configured:
            QMessageBox.warning(self, "Missing Fields", "Please enter Project ID, Client ID, and Client Secret.")
            return
        self.signin_btn.setEnabled(False)
        self.status_label.setText("Status: Waiting for Google sign-in in your browser...")
        self.status_label.setStyleSheet("color: #38bdf8;")

        def worker() -> None:
            try:
                client = SDMClient(self.sdm_config)
                client.authenticate_interactive()
                self.auth_finished.emit(True, "Signed in successfully! Click 'Sync Nest Cameras' to load your feeds.")
            except Exception as exc:
                self.auth_finished.emit(False, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_auth_finished(self, ok: bool, msg: str) -> None:
        self.signin_btn.setEnabled(True)
        if ok:
            self.status_label.setText(f"Status: {msg}")
            self.status_label.setStyleSheet("color: #4ade80; font-weight: 600;")
            self.sync_btn.setEnabled(True)
        else:
            self.status_label.setText(f"Error: {msg}")
            self.status_label.setStyleSheet("color: #f87171;")

    def _sync_cameras(self) -> None:
        self._apply_inputs()
        self.sync_btn.setEnabled(False)
        self.status_label.setText("Status: Fetching Google Home / Nest cameras...")
        self.status_label.setStyleSheet("color: #38bdf8;")

        def worker() -> None:
            try:
                client = SDMClient(self.sdm_config)
                cams = client.list_cameras()
                self.cameras_synced.emit(cams)
                self.auth_finished.emit(True, f"Loaded {len(cams)} Google Nest camera(s).")
            except Exception as exc:
                self.auth_finished.emit(False, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _sign_out(self) -> None:
        self.sdm_config.refresh_token = ""
        self.sdm_config.access_token = ""
        self.sdm_config.token_expiry = 0.0
        self.sync_btn.setEnabled(False)
        self.status_label.setText("Status: Signed out")
        self.status_label.setStyleSheet("color: #f59e0b;")

    def _save_and_close(self) -> None:
        self._apply_inputs()
        self.accept()


class CameraEditDialog(QDialog):
    """Add or edit a camera's name, stream protocol, URL, and rotation preference."""

    def __init__(self, camera: CameraDevice | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._camera = camera
        self.setWindowTitle("Edit Camera" if camera else "Add Camera")
        self.setMinimumWidth(460)
        apply_windows11_dark_titlebar(self)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(8)

        self.name_edit = QLineEdit(camera.name if camera else "")
        self.name_edit.setPlaceholderText("e.g. Front Porch Nest Cam")

        self.ip_edit = QLineEdit(camera.ip if camera else "")
        self.ip_edit.setPlaceholderText("e.g. 192.168.1.45")

        self.model_edit = QLineEdit(camera.model if camera else "")
        self.model_edit.setPlaceholderText("e.g. Nest Cam Outdoor / go2rtc")

        self.type_combo = QComboBox()
        self.type_combo.addItem("RTSP / RTSPS Stream (Direct / go2rtc / Scrypted)", StreamType.RTSP.value)
        self.type_combo.addItem("HTTP MJPEG Stream", StreamType.HTTP_MJPEG.value)
        self.type_combo.addItem("HTTP Snapshot URL (JPEG/PNG)", StreamType.HTTP_SNAPSHOT.value)
        self.type_combo.addItem("Simulated Demo Feed", StreamType.DEMO.value)
        self.type_combo.addItem("LAN Device Only (No Local Stream)", StreamType.LAN_DETECTED.value)
        if camera and camera.stream_type in (StreamType.SDM_RTSP, StreamType.SDM_WEBRTC):
            self.type_combo.addItem(f"Google SDM ({camera.stream_type.value})", camera.stream_type.value)

        if camera:
            idx = self.type_combo.findData(camera.stream_type.value)
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)

        self.url_edit = QLineEdit(camera.stream_url if camera else "")
        self.url_edit.setPlaceholderText("rtsp://user:pass@192.168.1.45:554/stream1")

        self.rotate_chk = QCheckBox("Include in top featured rotation")
        self.rotate_chk.setChecked(camera.in_rotation if camera else True)

        form.addRow("Camera Name:", self.name_edit)
        form.addRow("IP Address:", self.ip_edit)
        form.addRow("Model / Label:", self.model_edit)
        form.addRow("Stream Type:", self.type_combo)
        form.addRow("Stream URL:", self.url_edit)
        form.addRow("", self.rotate_chk)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Validation", "Please enter a camera name.")
            return
        self.accept()

    def build_camera(self) -> CameraDevice:
        st = StreamType(self.type_combo.currentData())
        if self._camera is not None:
            cam = self._camera
            cam.name = self.name_edit.text().strip()
            cam.ip = self.ip_edit.text().strip()
            cam.model = self.model_edit.text().strip()
            cam.stream_type = st
            cam.stream_url = self.url_edit.text().strip()
            cam.in_rotation = self.rotate_chk.isChecked()
            return cam

        cid = f"manual-{uuid.uuid4().hex[:8]}"
        return CameraDevice(
            id=cid,
            name=self.name_edit.text().strip(),
            ip=self.ip_edit.text().strip(),
            model=self.model_edit.text().strip() or "IP Camera",
            stream_type=st,
            stream_url=self.url_edit.text().strip(),
            discovery_source="Manual",
            in_rotation=self.rotate_chk.isChecked(),
        )


class FullscreenViewerDialog(QDialog):
    """Fullscreen live view for the featured camera (Esc or double-click to exit)."""

    def __init__(self, camera: CameraDevice, initial_frame: QImage | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.camera_id = camera.id
        self.setWindowTitle(f"{camera.name} - Fullscreen")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.canvas = VideoCanvasWidget(self, large=True)
        self.canvas.set_osd(top_left=f"{camera.name}  [{camera.badge_text}]  —  Press ESC or Double-Click to exit")
        if initial_frame is not None:
            self.canvas.set_frame(initial_frame)
        else:
            self.canvas.set_status_info(ConnectionState.CONNECTING, camera.name, "Waiting for frame...")
        self.canvas.mouseDoubleClickEvent = lambda _e: self.accept()  # type: ignore[method-assign]
        layout.addWidget(self.canvas)

    def update_frame(self, camera_id: str, frame: QImage, fps: float, res: str) -> None:
        if camera_id == self.camera_id:
            self.canvas.set_frame(frame)
            self.canvas.set_osd(
                top_left=self.canvas._osd_top_left,
                bottom_left=f"{res} · {fps:.1f} fps",
            )

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_F11):
            self.accept()
            return
        super().keyPressEvent(event)
