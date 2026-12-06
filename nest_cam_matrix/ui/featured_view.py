"""Top featured camera display with single-camera selection and dwell-timed rotation."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..models import CameraDevice, ConnectionState
from .camera_tile import VideoCanvasWidget

DWELL_PRESETS = (3, 5, 10, 15, 30, 60)


class FeaturedCameraWidget(QFrame):
    """
    Large featured display placed above the thumbnail matrix.
    Supports viewing a single selected camera or rotating across selected cameras
    (or all cameras) with a configurable dwell period and live countdown bar.
    """

    active_camera_changed = Signal(str)
    settings_changed = Signal()
    snapshot_requested = Signal(str)
    fullscreen_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FeaturedContainer")

        self._cameras: list[CameraDevice] = []
        self._active_id: str = ""
        self._rotation_mode: str = "selected"  # "single", "selected", "all"
        self._paused: bool = False
        self._dwell_seconds: int = 10
        self._dwell_started_at: float = time.monotonic()

        self._build_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # Header controls strip
        header = QFrame()
        header.setObjectName("FeaturedHeader")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(10, 6, 10, 6)
        hl.setSpacing(8)

        self.dot_label = QLabel("●")
        self.dot_label.setStyleSheet("color: #64748b; font-size: 14px;")
        self.title_label = QLabel("Featured Camera")
        self.title_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.info_label = QLabel("Click a camera thumbnail below or scan your network")
        self.info_label.setObjectName("MutedLabel")

        hl.addWidget(self.dot_label)
        hl.addWidget(self.title_label)
        hl.addWidget(self.info_label, 1)

        # Display / Rotation mode selector
        hl.addWidget(QLabel("Display:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Single Selected", "single")
        self.mode_combo.addItem("Rotate Selected", "selected")
        self.mode_combo.addItem("Rotate All", "all")
        self.mode_combo.setCurrentIndex(1)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        hl.addWidget(self.mode_combo)

        # Dwell period quick presets + custom spinbox
        hl.addWidget(QLabel("Dwell:"))
        self.dwell_preset = QComboBox()
        for sec in DWELL_PRESETS:
            self.dwell_preset.addItem(f"{sec}s", sec)
        self.dwell_preset.addItem("Custom", -1)
        self.dwell_preset.setCurrentIndex(2)  # 10s
        self.dwell_preset.currentIndexChanged.connect(self._on_dwell_preset_changed)
        hl.addWidget(self.dwell_preset)

        self.dwell_spin = QSpinBox()
        self.dwell_spin.setRange(1, 300)
        self.dwell_spin.setValue(10)
        self.dwell_spin.setSuffix(" s")
        self.dwell_spin.setFixedWidth(82)
        self.dwell_spin.valueChanged.connect(self._on_dwell_spin_changed)
        hl.addWidget(self.dwell_spin)

        # Transport & utility buttons
        self.prev_btn = QPushButton("◀")
        self.prev_btn.setFixedWidth(34)
        self.prev_btn.setToolTip("Previous camera in queue")
        self.prev_btn.clicked.connect(self.step_previous)

        self.pause_btn = QPushButton("❚❚ Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setObjectName("AccentToggle")
        self.pause_btn.setToolTip("Pause or resume automatic rotation")
        self.pause_btn.toggled.connect(self._on_pause_toggled)

        self.next_btn = QPushButton("▶")
        self.next_btn.setFixedWidth(34)
        self.next_btn.setToolTip("Next camera in queue")
        self.next_btn.clicked.connect(self.step_next)

        self.snap_btn = QPushButton("Snapshot")
        self.snap_btn.setToolTip("Save current featured camera frame to PNG")
        self.snap_btn.clicked.connect(lambda: self._active_id and self.snapshot_requested.emit(self._active_id))

        self.full_btn = QPushButton("⛶")
        self.full_btn.setFixedWidth(36)
        self.full_btn.setToolTip("Fullscreen featured camera (double-click video)")
        self.full_btn.clicked.connect(lambda: self._active_id and self.fullscreen_requested.emit(self._active_id))

        hl.addWidget(self.prev_btn)
        hl.addWidget(self.pause_btn)
        hl.addWidget(self.next_btn)
        hl.addWidget(self.snap_btn)
        hl.addWidget(self.full_btn)

        root.addWidget(header)

        # Large main video canvas
        self.canvas = VideoCanvasWidget(self, large=True)
        self.canvas.set_status_info(
            ConnectionState.IDLE,
            "No Camera Active",
            "Scan your local network, connect Google Nest SDM, or click 'Load Demo Cameras' to preview.",
        )
        self.canvas.mouseDoubleClickEvent = self._on_canvas_double_click  # type: ignore[method-assign]
        root.addWidget(self.canvas, 1)

        # Bottom dwell progress bar + queue status label
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.dwell_bar = QProgressBar()
        self.dwell_bar.setObjectName("DwellBar")
        self.dwell_bar.setRange(0, 1000)
        self.dwell_bar.setValue(0)
        self.dwell_bar.setTextVisible(False)

        self.queue_label = QLabel("Idle")
        self.queue_label.setObjectName("MutedLabel")
        self.queue_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        bottom.addWidget(self.dwell_bar, 1)
        bottom.addWidget(self.queue_label)
        root.addLayout(bottom)

    def _on_canvas_double_click(self, event) -> None:
        if self._active_id:
            self.fullscreen_requested.emit(self._active_id)

    def configure(self, mode: str, dwell_seconds: int, paused: bool = False) -> None:
        self._rotation_mode = mode if mode in ("single", "selected", "all") else "selected"
        idx = self.mode_combo.findData(self._rotation_mode)
        if idx >= 0:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(idx)
            self.mode_combo.blockSignals(False)

        self.set_dwell_seconds(dwell_seconds, emit=False)
        self._paused = paused
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(paused)
        self.pause_btn.setText("▶ Resume" if paused else "❚❚ Pause")
        self.pause_btn.blockSignals(False)
        self._reset_dwell()
        self._refresh_controls_state()

    def set_dwell_seconds(self, seconds: int, emit: bool = True) -> None:
        self._dwell_seconds = max(1, min(300, int(seconds)))
        self.dwell_spin.blockSignals(True)
        self.dwell_spin.setValue(self._dwell_seconds)
        self.dwell_spin.blockSignals(False)

        preset_idx = self.dwell_preset.findData(self._dwell_seconds)
        self.dwell_preset.blockSignals(True)
        self.dwell_preset.setCurrentIndex(preset_idx if preset_idx >= 0 else self.dwell_preset.count() - 1)
        self.dwell_preset.blockSignals(False)

        self._reset_dwell()
        if emit:
            self.settings_changed.emit()

    @property
    def rotation_mode(self) -> str:
        return self._rotation_mode

    @property
    def dwell_seconds(self) -> int:
        return self._dwell_seconds

    @property
    def active_camera_id(self) -> str:
        return self._active_id

    def get_rotation_queue(self) -> list[CameraDevice]:
        enabled = [c for c in self._cameras if c.enabled]
        if self._rotation_mode == "all":
            return enabled
        if self._rotation_mode == "selected":
            return [c for c in enabled if c.in_rotation]
        return []

    def set_cameras(self, cameras: list[CameraDevice]) -> None:
        self._cameras = list(cameras)
        ids = {c.id for c in self._cameras}
        if self._active_id not in ids:
            queue = self.get_rotation_queue()
            if queue:
                self.select_camera(queue[0].id, reset_dwell=True)
            elif self._cameras:
                self.select_camera(self._cameras[0].id, reset_dwell=True)
            else:
                self._active_id = ""
                self.title_label.setText("Featured Camera")
                self.info_label.setText("No cameras loaded")
                self.canvas.set_frame(None)
                self.canvas.set_status_info(
                    ConnectionState.IDLE,
                    "No Cameras Loaded",
                    "Scan your local network, connect Google Nest SDM, or load Demo Cameras.",
                )
        self._refresh_controls_state()

    def select_camera(self, camera_id: str, reset_dwell: bool = True) -> None:
        cam = self._find_camera(camera_id)
        if cam is None:
            return
        changed = self._active_id != camera_id
        self._active_id = camera_id
        self.title_label.setText(cam.name)
        meta_parts = [p for p in (cam.model, cam.ip, cam.badge_text) if p]
        self.info_label.setText(" · ".join(meta_parts))
        self.canvas.set_osd(top_left=f"{cam.name}  [{cam.badge_text}]")
        if reset_dwell:
            self._reset_dwell()
        if changed:
            self.canvas.set_frame(None)
            self.active_camera_changed.emit(camera_id)
        self._refresh_controls_state()

    def update_frame(self, camera_id: str, frame: QImage, fps: float, res: str) -> None:
        if camera_id != self._active_id:
            return
        cam = self._find_camera(camera_id)
        self.canvas.set_frame(frame)
        self.canvas.set_osd(
            top_left=f"{cam.name if cam else camera_id}  [{cam.badge_text if cam else ''}]",
            bottom_left=f"{res} · {fps:.1f} fps",
        )

    def update_status(self, camera_id: str, state: ConnectionState, detail: str) -> None:
        if camera_id != self._active_id:
            return
        colors = {
            ConnectionState.LIVE: "#22c55e",
            ConnectionState.CONNECTING: "#38bdf8",
            ConnectionState.LAN_ONLY: "#f59e0b",
            ConnectionState.ERROR: "#ef4444",
            ConnectionState.IDLE: "#64748b",
        }
        self.dot_label.setStyleSheet(f"color: {colors.get(state, '#64748b')}; font-size: 14px;")
        if state != ConnectionState.LIVE:
            cam = self._find_camera(camera_id)
            self.canvas.set_status_info(state, cam.name if cam else "Camera", detail)
            if state in (ConnectionState.ERROR, ConnectionState.LAN_ONLY):
                self.canvas.set_frame(None)

    def set_aspect_mode(self, mode: str) -> None:
        self.canvas.set_aspect_mode(mode)

    def set_show_osd(self, show: bool) -> None:
        self.canvas.set_show_osd(show)

    def step_next(self) -> None:
        queue = self.get_rotation_queue() or self._cameras
        if not queue:
            return
        ids = [c.id for c in queue]
        if self._active_id in ids:
            nxt = ids[(ids.index(self._active_id) + 1) % len(ids)]
        else:
            nxt = ids[0]
        self.select_camera(nxt, reset_dwell=True)

    def step_previous(self) -> None:
        queue = self.get_rotation_queue() or self._cameras
        if not queue:
            return
        ids = [c.id for c in queue]
        if self._active_id in ids:
            prv = ids[(ids.index(self._active_id) - 1) % len(ids)]
        else:
            prv = ids[-1]
        self.select_camera(prv, reset_dwell=True)

    def _find_camera(self, camera_id: str) -> CameraDevice | None:
        for c in self._cameras:
            if c.id == camera_id:
                return c
        return None

    def _reset_dwell(self) -> None:
        self._dwell_started_at = time.monotonic()
        self.dwell_bar.setValue(0)

    def _on_mode_changed(self) -> None:
        self._rotation_mode = str(self.mode_combo.currentData())
        self._reset_dwell()
        queue = self.get_rotation_queue()
        if queue and self._active_id not in {c.id for c in queue}:
            self.select_camera(queue[0].id, reset_dwell=True)
        self._refresh_controls_state()
        self.settings_changed.emit()

    def _on_dwell_preset_changed(self) -> None:
        val = int(self.dwell_preset.currentData())
        if val > 0:
            self.set_dwell_seconds(val, emit=True)

    def _on_dwell_spin_changed(self, value: int) -> None:
        self._dwell_seconds = value
        preset_idx = self.dwell_preset.findData(value)
        self.dwell_preset.blockSignals(True)
        self.dwell_preset.setCurrentIndex(preset_idx if preset_idx >= 0 else self.dwell_preset.count() - 1)
        self.dwell_preset.blockSignals(False)
        self._reset_dwell()
        self.settings_changed.emit()

    def _on_pause_toggled(self, checked: bool) -> None:
        self._paused = checked
        self.pause_btn.setText("▶ Resume" if checked else "❚❚ Pause")
        if not checked:
            self._reset_dwell()
        self._refresh_controls_state()

    def _refresh_controls_state(self) -> None:
        rotating = self._rotation_mode != "single"
        queue = self.get_rotation_queue()
        self.dwell_preset.setEnabled(rotating)
        self.dwell_spin.setEnabled(rotating)
        self.pause_btn.setEnabled(rotating and len(queue) > 1)
        if not rotating:
            self.dwell_bar.setValue(0)
            self.queue_label.setText("Single camera mode")
        elif len(queue) == 0:
            self.dwell_bar.setValue(0)
            self.queue_label.setText("No cameras checked for rotation — check 'Rotate' on thumbnails below")
        elif len(queue) == 1:
            self.dwell_bar.setValue(0)
            self.queue_label.setText("1 camera in rotation (select 2+ to cycle)")
        elif self._paused:
            idx = next((i + 1 for i, c in enumerate(queue) if c.id == self._active_id), 1)
            self.queue_label.setText(f"Rotation paused ({idx}/{len(queue)})")

    def _on_tick(self) -> None:
        if self._rotation_mode == "single" or self._paused:
            return
        queue = self.get_rotation_queue()
        if len(queue) <= 1:
            self._refresh_controls_state()
            return

        elapsed = time.monotonic() - self._dwell_started_at
        frac = min(1.0, elapsed / max(1, self._dwell_seconds))
        self.dwell_bar.setValue(int(frac * 1000))
        remaining = max(0.0, self._dwell_seconds - elapsed)
        idx = next((i + 1 for i, c in enumerate(queue) if c.id == self._active_id), 1)
        self.queue_label.setText(f"Rotating {idx}/{len(queue)} selected · Next in {remaining:.1f}s")

        if elapsed >= self._dwell_seconds:
            self.step_next()
