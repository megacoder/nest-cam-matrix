"""Main Windows 11 application window combining network discovery, top featured display, and camera matrix."""

from __future__ import annotations

import datetime
import math
import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent, QImage
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from ..config import detect_non_routable_networks, get_default_non_routable_cidr, load_config, save_config
from ..discovery import NetworkDiscoveryWorker, create_demo_cameras
from ..models import AppConfig, CameraDevice, ConnectionState, StreamType
from ..sdm_client import SDMClient
from ..streams import StreamManager
from .camera_tile import CameraTileWidget
from .dialogs import CameraEditDialog, FullscreenViewerDialog, SDMSetupDialog
from .featured_view import FeaturedCameraWidget
from .theme import apply_windows11_dark_titlebar

GRID_PRESETS = [
    ("Auto", 0, 0),
    ("1 × 2", 1, 2),
    ("2 × 2", 2, 2),
    ("2 × 3", 2, 3),
    ("3 × 2", 3, 2),
    ("3 × 3", 3, 3),
    ("3 × 4", 3, 4),
    ("4 × 3", 4, 3),
    ("4 × 4", 4, 4),
    ("Custom", -1, -1),
]


class MainWindow(QMainWindow):
    scan_progress_sig = Signal(int, str)
    scan_device_sig = Signal(object)
    scan_finished_sig = Signal(list, str)

    def __init__(self, initial_config: AppConfig | None = None) -> None:
        super().__init__()
        self.cfg = initial_config or load_config()
        self.sdm_client = SDMClient(self.cfg.sdm)
        self.stream_manager = StreamManager(self.sdm_client, target_fps=self.cfg.thumbnail_fps, parent=self)

        self._tiles: dict[str, CameraTileWidget] = {}
        self._current_page: int = 0
        self._scan_cancel: threading.Event | None = None
        self._scan_thread: threading.Thread | None = None
        self._fullscreen_dialog: FullscreenViewerDialog | None = None

        self.setWindowTitle("Nest Cam Matrix — Google Home / Nest Camera Monitor")
        self.resize(1380, 900)
        self.setMinimumSize(960, 640)
        apply_windows11_dark_titlebar(self)

        self._build_ui()
        self._wire_signals()
        self._apply_config_to_ui()

        # Start existing saved cameras (if any)
        self._rebuild_matrix()
        self.stream_manager.sync_cameras(self.cfg.cameras)
        self.featured_view.set_cameras(self.cfg.cameras)
        if self.cfg.selected_camera_id:
            self.featured_view.select_camera(self.cfg.selected_camera_id, reset_dwell=True)
        self._update_status_summary()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 10, 10, 8)
        outer.setSpacing(8)

        # --- Top Network & Discovery Bar ---
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(10, 7, 10, 7)
        tb.setSpacing(8)

        net_lbl = QLabel("Network (CIDR):")
        net_lbl.setStyleSheet("font-weight: 600;")
        tb.addWidget(net_lbl)

        self.network_combo = QComboBox()
        self.network_combo.setEditable(True)
        self.network_combo.setMinimumWidth(260)
        self.network_combo.setToolTip(
            "Target network to scan (defaults to local non-routable RFC 1918 subnet). "
            "Supports CIDR (192.168.1.0/24), ranges (192.168.1.1-50), or comma-separated lists."
        )
        detected = detect_non_routable_networks()
        for cidr, desc in detected:
            self.network_combo.addItem(desc, cidr)
        self.network_combo.setCurrentText(self.cfg.target_networks or get_default_non_routable_cidr())
        tb.addWidget(self.network_combo, 1)

        self.scan_btn = QPushButton("Scan Network")
        self.scan_btn.setObjectName("PrimaryBtn")
        self.scan_btn.clicked.connect(self._toggle_scan)
        tb.addWidget(self.scan_btn)

        self.scan_progress = QProgressBar()
        self.scan_progress.setObjectName("ScanBar")
        self.scan_progress.setFixedWidth(130)
        self.scan_progress.setVisible(False)
        tb.addWidget(self.scan_progress)

        self.sdm_btn = QPushButton("Google Nest SDM")
        self.sdm_btn.setToolTip("Connect Google Smart Device Management (SDM) API for live Nest cloud RTSP/WebRTC feeds")
        self.sdm_btn.clicked.connect(self._open_sdm_dialog)
        tb.addWidget(self.sdm_btn)

        self.add_cam_btn = QPushButton("+ Add Camera")
        self.add_cam_btn.clicked.connect(self._add_camera_dialog)
        tb.addWidget(self.add_cam_btn)

        self.demo_btn = QPushButton("Load Demo Cams")
        self.demo_btn.setToolTip("Load 6 live simulated Google Nest cameras to preview the matrix and rotation immediately")
        self.demo_btn.clicked.connect(self._toggle_demo_cameras)
        tb.addWidget(self.demo_btn)

        outer.addWidget(top_bar)

        # --- Main Vertical Splitter: Top Featured Camera + Bottom Matrix ---
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)

        # Top Pane: Larger Featured Camera Display (Single or Rotating Selected Cameras)
        self.featured_view = FeaturedCameraWidget(self)
        self.splitter.addWidget(self.featured_view)

        # Bottom Pane: Configurable Real-Time Matrix of Thumbnails
        matrix_container = QFrame()
        matrix_container.setObjectName("MatrixContainer")
        mc_layout = QVBoxLayout(matrix_container)
        mc_layout.setContentsMargins(10, 8, 10, 10)
        mc_layout.setSpacing(8)

        # Matrix configuration toolbar
        mbar = QFrame()
        mbar.setObjectName("MatrixToolbar")
        ml = QHBoxLayout(mbar)
        ml.setContentsMargins(10, 5, 10, 5)
        ml.setSpacing(8)

        m_title = QLabel("Camera Matrix")
        m_title.setStyleSheet("font-weight: 700; font-size: 13px;")
        ml.addWidget(m_title)

        ml.addWidget(QLabel("Grid:"))
        self.grid_preset_combo = QComboBox()
        for label, r, c in GRID_PRESETS:
            self.grid_preset_combo.addItem(label, (r, c))
        self.grid_preset_combo.currentIndexChanged.connect(self._on_grid_preset_changed)
        ml.addWidget(self.grid_preset_combo)

        self.rows_spin = QSpinBox()
        self.rows_spin.setRange(1, 6)
        self.rows_spin.setPrefix("R:")
        self.rows_spin.setFixedWidth(68)
        self.rows_spin.valueChanged.connect(self._on_custom_grid_changed)
        ml.addWidget(self.rows_spin)

        self.cols_spin = QSpinBox()
        self.cols_spin.setRange(1, 6)
        self.cols_spin.setPrefix("C:")
        self.cols_spin.setFixedWidth(68)
        self.cols_spin.valueChanged.connect(self._on_custom_grid_changed)
        ml.addWidget(self.cols_spin)

        ml.addWidget(QLabel("Aspect:"))
        self.aspect_combo = QComboBox()
        self.aspect_combo.addItems(["16:9", "4:3", "Fill"])
        self.aspect_combo.currentTextChanged.connect(self._on_aspect_changed)
        ml.addWidget(self.aspect_combo)

        ml.addWidget(QLabel("FPS:"))
        self.fps_combo = QComboBox()
        for f in (2, 5, 10, 15, 24, 30):
            self.fps_combo.addItem(f"{f} fps", f)
        self.fps_combo.currentIndexChanged.connect(self._on_fps_changed)
        ml.addWidget(self.fps_combo)

        self.osd_chk = QCheckBox("OSD")
        self.osd_chk.setChecked(True)
        self.osd_chk.toggled.connect(self._on_osd_toggled)
        ml.addWidget(self.osd_chk)

        ml.addStretch(1)

        self.sel_all_rot_btn = QPushButton("Select All ↻")
        self.sel_all_rot_btn.setToolTip("Include all cameras in top featured rotation")
        self.sel_all_rot_btn.clicked.connect(lambda: self._set_all_rotation(True))
        ml.addWidget(self.sel_all_rot_btn)

        self.clr_rot_btn = QPushButton("Clear ↻")
        self.clr_rot_btn.setToolTip("Exclude all cameras from top featured rotation")
        self.clr_rot_btn.clicked.connect(lambda: self._set_all_rotation(False))
        ml.addWidget(self.clr_rot_btn)

        self.prev_page_btn = QPushButton("◀")
        self.prev_page_btn.setFixedWidth(28)
        self.prev_page_btn.clicked.connect(lambda: self._change_page(-1))
        self.page_label = QLabel("1/1")
        self.page_label.setObjectName("MutedLabel")
        self.next_page_btn = QPushButton("▶")
        self.next_page_btn.setFixedWidth(28)
        self.next_page_btn.clicked.connect(lambda: self._change_page(1))
        ml.addWidget(self.prev_page_btn)
        ml.addWidget(self.page_label)
        ml.addWidget(self.next_page_btn)

        mc_layout.addWidget(mbar)

        # Grid host widget
        self.grid_host = QWidget()
        self.grid_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.grid_layout = QGridLayout(self.grid_host)
        self.grid_layout.setContentsMargins(2, 2, 2, 2)
        self.grid_layout.setSpacing(8)
        mc_layout.addWidget(self.grid_host, 1)

        self.splitter.addWidget(matrix_container)
        self.splitter.setSizes(self.cfg.splitter_sizes if len(self.cfg.splitter_sizes) == 2 else [460, 400])
        outer.addWidget(self.splitter, 1)

        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

    def _wire_signals(self) -> None:
        self.stream_manager.frame_ready.connect(self._on_frame_ready)
        self.stream_manager.status_changed.connect(self._on_stream_status)

        self.featured_view.active_camera_changed.connect(self._on_featured_camera_changed)
        self.featured_view.settings_changed.connect(self._persist_settings)
        self.featured_view.snapshot_requested.connect(self._save_snapshot)
        self.featured_view.fullscreen_requested.connect(self._open_fullscreen)

        self.scan_progress_sig.connect(self._on_scan_progress)
        self.scan_device_sig.connect(self._on_scan_device)
        self.scan_finished_sig.connect(self._on_scan_finished)

    def _apply_config_to_ui(self) -> None:
        self.featured_view.configure(
            mode=self.cfg.rotation_mode,
            dwell_seconds=self.cfg.dwell_seconds,
            paused=not self.cfg.rotation_enabled,
        )
        self.rows_spin.blockSignals(True)
        self.cols_spin.blockSignals(True)
        self.rows_spin.setValue(self.cfg.grid_rows)
        self.cols_spin.setValue(self.cfg.grid_cols)
        self.rows_spin.blockSignals(False)
        self.cols_spin.blockSignals(False)

        self.grid_preset_combo.blockSignals(True)
        if self.cfg.grid_auto:
            self.grid_preset_combo.setCurrentIndex(0)
        else:
            matched = False
            for i in range(self.grid_preset_combo.count()):
                if self.grid_preset_combo.itemData(i) == (self.cfg.grid_rows, self.cfg.grid_cols):
                    self.grid_preset_combo.setCurrentIndex(i)
                    matched = True
                    break
            if not matched:
                self.grid_preset_combo.setCurrentIndex(self.grid_preset_combo.count() - 1)
        self.grid_preset_combo.blockSignals(False)

        self.aspect_combo.setCurrentText(self.cfg.aspect_mode)
        fps_idx = self.fps_combo.findData(self.cfg.thumbnail_fps)
        if fps_idx >= 0:
            self.fps_combo.setCurrentIndex(fps_idx)
        self.osd_chk.setChecked(self.cfg.show_osd)
        self._update_sdm_button_label()
        self._update_demo_button_label()

    def _current_network_spec(self) -> str:
        idx = self.network_combo.currentIndex()
        text = self.network_combo.currentText().strip()
        if idx >= 0 and text == self.network_combo.itemText(idx):
            data = self.network_combo.itemData(idx)
            if data:
                return str(data)
        return text or get_default_non_routable_cidr()

    def _toggle_scan(self) -> None:
        if self._scan_thread and self._scan_thread.is_alive():
            if self._scan_cancel:
                self._scan_cancel.set()
            self.scan_btn.setEnabled(False)
            self.status_bar.showMessage("Stopping network scan...")
            return

        net_spec = self._current_network_spec()
        self.cfg.target_networks = net_spec
        self._persist_settings()

        self._scan_cancel = threading.Event()
        self.scan_btn.setText("Stop Scan")
        self.scan_btn.setObjectName("DangerBtn")
        self.scan_btn.style().unpolish(self.scan_btn)
        self.scan_btn.style().polish(self.scan_btn)
        self.scan_progress.setVisible(True)
        self.scan_progress.setValue(2)
        self.status_bar.showMessage(f"Scanning {net_spec} for Google Home / Nest cameras...")

        def run_scan() -> None:
            try:
                worker = NetworkDiscoveryWorker(
                    network_spec=net_spec,
                    include_generic_rtsp=True,
                    on_progress=lambda p, m: self.scan_progress_sig.emit(p, m),
                    on_device=lambda d: self.scan_device_sig.emit(d),
                    cancel_event=self._scan_cancel,
                )
                devices = worker.run()
                self.scan_finished_sig.emit(devices, "")
            except Exception as exc:
                self.scan_finished_sig.emit([], str(exc))

        self._scan_thread = threading.Thread(target=run_scan, daemon=True)
        self._scan_thread.start()

    def _on_scan_progress(self, pct: int, msg: str) -> None:
        self.scan_progress.setValue(pct)
        self.status_bar.showMessage(msg)

    def _on_scan_device(self, device: CameraDevice) -> None:
        self._merge_camera(device)

    def _on_scan_finished(self, devices: list[CameraDevice], err: str) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("Scan Network")
        self.scan_btn.setObjectName("PrimaryBtn")
        self.scan_btn.style().unpolish(self.scan_btn)
        self.scan_btn.style().polish(self.scan_btn)
        self.scan_progress.setVisible(False)

        if err:
            QMessageBox.warning(self, "Network Scan Error", f"Could not scan network:\n{err}")
            self.status_bar.showMessage(f"Scan failed: {err}")
            return

        for d in devices:
            self._merge_camera(d)
        self._rebuild_matrix()
        self.stream_manager.sync_cameras(self.cfg.cameras)
        self.featured_view.set_cameras(self.cfg.cameras)
        self._persist_settings()
        self._update_status_summary(
            f"Scan finished on {self.cfg.target_networks}: {len(devices)} device(s) discovered."
        )

    def _merge_camera(self, new_cam: CameraDevice) -> None:
        for existing in self.cfg.cameras:
            if existing.id == new_cam.id or (new_cam.ip and existing.ip == new_cam.ip and existing.stream_url == new_cam.stream_url):
                existing.ip = new_cam.ip or existing.ip
                existing.mac = new_cam.mac or existing.mac
                existing.model = new_cam.model or existing.model
                existing.vendor = new_cam.vendor or existing.vendor
                if not existing.stream_url and new_cam.stream_url:
                    existing.stream_url = new_cam.stream_url
                    existing.stream_type = new_cam.stream_type
                return
        self.cfg.cameras.append(new_cam)

    def _open_sdm_dialog(self) -> None:
        dlg = SDMSetupDialog(self.cfg.sdm, self)
        dlg.cameras_synced.connect(self._on_sdm_cameras_synced)
        dlg.exec()
        self.sdm_client = SDMClient(self.cfg.sdm)
        self.stream_manager.set_sdm_client(self.sdm_client)
        self._update_sdm_button_label()
        self._persist_settings()

    def _on_sdm_cameras_synced(self, cams: list[CameraDevice]) -> None:
        for cam in cams:
            self._merge_camera(cam)
        self._rebuild_matrix()
        self.stream_manager.sync_cameras(self.cfg.cameras)
        self.featured_view.set_cameras(self.cfg.cameras)
        self._persist_settings()
        self._update_status_summary(f"Synced {len(cams)} Google Nest camera(s) via SDM API.")

    def _update_sdm_button_label(self) -> None:
        if self.cfg.sdm.is_authenticated:
            self.sdm_btn.setText("Google Nest SDM ●")
            self.sdm_btn.setStyleSheet("color: #4ade80; font-weight: 600;")
        else:
            self.sdm_btn.setText("Google Nest SDM")
            self.sdm_btn.setStyleSheet("")

    def _toggle_demo_cameras(self) -> None:
        has_demo = any(c.stream_type == StreamType.DEMO for c in self.cfg.cameras)
        if has_demo:
            self.cfg.cameras = [c for c in self.cfg.cameras if c.stream_type != StreamType.DEMO]
        else:
            for cam in create_demo_cameras():
                self._merge_camera(cam)
        self._current_page = 0
        self._rebuild_matrix()
        self.stream_manager.sync_cameras(self.cfg.cameras)
        self.featured_view.set_cameras(self.cfg.cameras)
        self._update_demo_button_label()
        self._persist_settings()
        self._update_status_summary()

    def _update_demo_button_label(self) -> None:
        has_demo = any(c.stream_type == StreamType.DEMO for c in self.cfg.cameras)
        self.demo_btn.setText("Remove Demo Cams" if has_demo else "Load Demo Cams")

    def _add_camera_dialog(self) -> None:
        dlg = CameraEditDialog(None, self)
        if dlg.exec() == dlg.DialogCode.Accepted:
            cam = dlg.build_camera()
            self.cfg.cameras.append(cam)
            self._rebuild_matrix()
            self.stream_manager.start_camera(cam)
            self.featured_view.set_cameras(self.cfg.cameras)
            self.featured_view.select_camera(cam.id, reset_dwell=True)
            self._persist_settings()
            self._update_status_summary()

    def _edit_camera(self, camera_id: str) -> None:
        cam = self._find_camera(camera_id)
        if cam is None:
            return
        dlg = CameraEditDialog(cam, self)
        if dlg.exec() == dlg.DialogCode.Accepted:
            dlg.build_camera()
            if cam.id in self._tiles:
                self._tiles[cam.id].update_camera_meta(cam)
            self.stream_manager.restart_camera(cam)
            self.featured_view.set_cameras(self.cfg.cameras)
            self._persist_settings()

    def _remove_camera(self, camera_id: str) -> None:
        self.stream_manager.stop_camera(camera_id)
        self.cfg.cameras = [c for c in self.cfg.cameras if c.id != camera_id]
        self._rebuild_matrix()
        self.featured_view.set_cameras(self.cfg.cameras)
        self._update_demo_button_label()
        self._persist_settings()
        self._update_status_summary()

    def _find_camera(self, camera_id: str) -> CameraDevice | None:
        for c in self.cfg.cameras:
            if c.id == camera_id:
                return c
        return None

    # --- Matrix Layout & Pagination ---

    def _effective_grid_dims(self) -> tuple[int, int]:
        n = len(self.cfg.cameras)
        if self.cfg.grid_auto:
            if n <= 1:
                return (1, 1)
            if n == 2:
                return (1, 2)
            if n <= 4:
                return (2, 2)
            if n <= 6:
                return (2, 3)
            if n <= 9:
                return (3, 3)
            if n <= 12:
                return (3, 4)
            return (4, 4)
        return (self.cfg.grid_rows, self.cfg.grid_cols)

    def _rebuild_matrix(self) -> None:
        # Clear existing grid widgets
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._tiles.clear()

        # Reset row/col stretches
        for r in range(6):
            self.grid_layout.setRowStretch(r, 0)
        for c in range(6):
            self.grid_layout.setColumnStretch(c, 0)

        cams = self.cfg.cameras
        if not cams:
            placeholder = QLabel(
                "No cameras in matrix yet.\n\n"
                "• Click 'Scan Network' to discover Google Home / Nest devices on your local non-routable network.\n"
                "• Click 'Google Nest SDM' to stream your Nest cameras via Google Device Access.\n"
                "• Click 'Load Demo Cams' to immediately test the real-time matrix and top rotation display."
            )
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setStyleSheet("color: #8b98ab; font-size: 13px; padding: 30px;")
            self.grid_layout.addWidget(placeholder, 0, 0)
            self.page_label.setText("0/0")
            self.prev_page_btn.setEnabled(False)
            self.next_page_btn.setEnabled(False)
            return

        rows, cols = self._effective_grid_dims()
        per_page = max(1, rows * cols)
        total_pages = max(1, math.ceil(len(cams) / per_page))
        self._current_page = max(0, min(self._current_page, total_pages - 1))

        start = self._current_page * per_page
        page_cams = cams[start : start + per_page]

        self.page_label.setText(f"{self._current_page + 1}/{total_pages}")
        self.prev_page_btn.setEnabled(total_pages > 1 and self._current_page > 0)
        self.next_page_btn.setEnabled(total_pages > 1 and self._current_page < total_pages - 1)

        for r in range(rows):
            self.grid_layout.setRowStretch(r, 1)
        for c in range(cols):
            self.grid_layout.setColumnStretch(c, 1)

        active_id = self.featured_view.active_camera_id
        for idx, cam in enumerate(page_cams):
            r, c = divmod(idx, cols)
            tile = CameraTileWidget(cam, self.grid_host)
            tile.set_aspect_mode(self.cfg.aspect_mode)
            tile.set_show_osd(self.cfg.show_osd)
            tile.set_selected(cam.id == active_id)

            # Hydrate cached frame/status if already running
            cached_frame = self.stream_manager.latest_frame(cam.id)
            st, detail = self.stream_manager.latest_status(cam.id)
            if st != ConnectionState.IDLE:
                tile.update_status(st, detail)
            if cached_frame is not None:
                tile.update_frame(cached_frame, float(self.cfg.thumbnail_fps), f"{cached_frame.width()}×{cached_frame.height()}")

            tile.clicked.connect(self._on_tile_clicked)
            tile.double_clicked.connect(self._open_fullscreen)
            tile.rotation_toggled.connect(self._on_tile_rotation_toggled)
            tile.edit_requested.connect(self._edit_camera)
            tile.reconnect_requested.connect(self._reconnect_camera)
            tile.snapshot_requested.connect(self._save_snapshot)
            tile.remove_requested.connect(self._remove_camera)

            self.grid_layout.addWidget(tile, r, c)
            self._tiles[cam.id] = tile

    def _on_grid_preset_changed(self) -> None:
        r, c = self.grid_preset_combo.currentData()
        if r == 0 and c == 0:
            self.cfg.grid_auto = True
        elif r > 0 and c > 0:
            self.cfg.grid_auto = False
            self.cfg.grid_rows = r
            self.cfg.grid_cols = c
            self.rows_spin.blockSignals(True)
            self.cols_spin.blockSignals(True)
            self.rows_spin.setValue(r)
            self.cols_spin.setValue(c)
            self.rows_spin.blockSignals(False)
            self.cols_spin.blockSignals(False)
        else:
            self.cfg.grid_auto = False
        self._current_page = 0
        self._rebuild_matrix()
        self._persist_settings()

    def _on_custom_grid_changed(self) -> None:
        self.cfg.grid_auto = False
        self.cfg.grid_rows = self.rows_spin.value()
        self.cfg.grid_cols = self.cols_spin.value()
        self.grid_preset_combo.blockSignals(True)
        matched = False
        for i in range(self.grid_preset_combo.count()):
            if self.grid_preset_combo.itemData(i) == (self.cfg.grid_rows, self.cfg.grid_cols):
                self.grid_preset_combo.setCurrentIndex(i)
                matched = True
                break
        if not matched:
            self.grid_preset_combo.setCurrentIndex(self.grid_preset_combo.count() - 1)
        self.grid_preset_combo.blockSignals(False)
        self._current_page = 0
        self._rebuild_matrix()
        self._persist_settings()

    def _on_aspect_changed(self, mode: str) -> None:
        self.cfg.aspect_mode = mode
        self.featured_view.set_aspect_mode(mode)
        for tile in self._tiles.values():
            tile.set_aspect_mode(mode)
        self._persist_settings()

    def _on_fps_changed(self) -> None:
        fps = int(self.fps_combo.currentData())
        self.cfg.thumbnail_fps = fps
        self.stream_manager.set_target_fps(fps)
        self._persist_settings()

    def _on_osd_toggled(self, checked: bool) -> None:
        self.cfg.show_osd = checked
        self.featured_view.set_show_osd(checked)
        for tile in self._tiles.values():
            tile.set_show_osd(checked)
        self._persist_settings()

    def _set_all_rotation(self, include: bool) -> None:
        for cam in self.cfg.cameras:
            cam.in_rotation = include
        for tile in self._tiles.values():
            tile.set_rotation_checked(include)
        self.featured_view.set_cameras(self.cfg.cameras)
        self._persist_settings()
        self._update_status_summary()

    def _change_page(self, delta: int) -> None:
        self._current_page += delta
        self._rebuild_matrix()

    # --- Frame & Selection Wiring ---

    def _on_tile_clicked(self, camera_id: str) -> None:
        self.featured_view.select_camera(camera_id, reset_dwell=True)

    def _on_tile_rotation_toggled(self, camera_id: str, included: bool) -> None:
        cam = self._find_camera(camera_id)
        if cam:
            cam.in_rotation = included
        self.featured_view.set_cameras(self.cfg.cameras)
        self._persist_settings()
        self._update_status_summary()

    def _on_featured_camera_changed(self, camera_id: str) -> None:
        self.cfg.selected_camera_id = camera_id
        for cid, tile in self._tiles.items():
            tile.set_selected(cid == camera_id)
        cached = self.stream_manager.latest_frame(camera_id)
        st, detail = self.stream_manager.latest_status(camera_id)
        if st != ConnectionState.IDLE:
            self.featured_view.update_status(camera_id, st, detail)
        if cached is not None:
            self.featured_view.update_frame(
                camera_id, cached, float(self.cfg.thumbnail_fps), f"{cached.width()}×{cached.height()}"
            )

    def _on_frame_ready(self, camera_id: str, frame: QImage, fps: float, res: str) -> None:
        tile = self._tiles.get(camera_id)
        if tile is not None:
            tile.update_frame(frame, fps, res)
        self.featured_view.update_frame(camera_id, frame, fps, res)
        if self._fullscreen_dialog is not None:
            self._fullscreen_dialog.update_frame(camera_id, frame, fps, res)

    def _on_stream_status(self, camera_id: str, state_val: str, detail: str) -> None:
        try:
            st = ConnectionState(state_val)
        except ValueError:
            st = ConnectionState.IDLE
        tile = self._tiles.get(camera_id)
        if tile is not None:
            tile.update_status(st, detail)
        self.featured_view.update_status(camera_id, st, detail)
        self._update_status_summary()

    def _reconnect_camera(self, camera_id: str) -> None:
        cam = self._find_camera(camera_id)
        if cam:
            self.stream_manager.restart_camera(cam)

    def _save_snapshot(self, camera_id: str) -> None:
        frame = self.stream_manager.latest_frame(camera_id)
        if frame is None or frame.isNull():
            QMessageBox.information(self, "Snapshot", "No live video frame available yet for this camera.")
            return
        cam = self._find_camera(camera_id)
        safe_name = (cam.name if cam else camera_id).replace(" ", "_").replace("/", "_")
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        default_path = str(Path.home() / "Pictures" / f"{safe_name}_{stamp}.png")
        out_path, _ = QFileDialog.getSaveFileName(self, "Save Camera Snapshot", default_path, "PNG Image (*.png)")
        if out_path:
            frame.save(out_path, "PNG")
            self.status_bar.showMessage(f"Snapshot saved to {out_path}", 5000)

    def _open_fullscreen(self, camera_id: str) -> None:
        cam = self._find_camera(camera_id)
        if cam is None:
            return
        frame = self.stream_manager.latest_frame(camera_id)
        dlg = FullscreenViewerDialog(cam, frame, self)
        self._fullscreen_dialog = dlg
        dlg.showFullScreen()
        dlg.exec()
        self._fullscreen_dialog = None

    def _update_status_summary(self, override_msg: str | None = None) -> None:
        if override_msg:
            self.status_bar.showMessage(override_msg)
            return
        total = len(self.cfg.cameras)
        rot_count = sum(1 for c in self.cfg.cameras if c.in_rotation)
        live_count = sum(
            1 for c in self.cfg.cameras if self.stream_manager.latest_status(c.id)[0] == ConnectionState.LIVE
        )
        self.status_bar.showMessage(
            f"Target Network: {self.cfg.target_networks}  |  "
            f"Cameras: {total} ({live_count} live)  |  "
            f"Selected for Rotation: {rot_count}  |  "
            f"Dwell: {self.featured_view.dwell_seconds}s"
        )

    def _persist_settings(self) -> None:
        self.cfg.target_networks = self._current_network_spec()
        self.cfg.rotation_mode = self.featured_view.rotation_mode
        self.cfg.dwell_seconds = self.featured_view.dwell_seconds
        self.cfg.rotation_enabled = not self.featured_view.pause_btn.isChecked()
        self.cfg.splitter_sizes = self.splitter.sizes()
        try:
            save_config(self.cfg)
        except Exception:
            pass

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._scan_cancel:
            self._scan_cancel.set()
        self._persist_settings()
        self.stream_manager.stop_all()
        super().closeEvent(event)
