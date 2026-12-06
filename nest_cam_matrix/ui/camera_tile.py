"""Reusable smooth video canvas and matrix thumbnail tile widget."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..models import CameraDevice, ConnectionState


class VideoCanvasWidget(QWidget):
    """Flicker-free QPainter video surface with aspect-ratio control and clean status placeholder."""

    def __init__(self, parent: QWidget | None = None, large: bool = False) -> None:
        super().__init__(parent)
        self._frame: QImage | None = None
        self._aspect_mode: str = "16:9"
        self._large = large
        self._status_title: str = "No Camera Selected"
        self._status_sub: str = ""
        self._state: ConnectionState = ConnectionState.IDLE
        self._osd_top_left: str = ""
        self._osd_bottom_left: str = ""
        self._show_osd: bool = True
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(QSize(160, 96) if not large else QSize(320, 180))
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def set_frame(self, frame: QImage | None) -> None:
        self._frame = frame
        self.update()

    def set_aspect_mode(self, mode: str) -> None:
        self._aspect_mode = mode
        self.update()

    def set_show_osd(self, show: bool) -> None:
        self._show_osd = show
        self.update()

    def set_status_info(self, state: ConnectionState, title: str, subtitle: str = "") -> None:
        self._state = state
        self._status_title = title
        self._status_sub = subtitle
        self.update()

    def set_osd(self, top_left: str = "", bottom_left: str = "") -> None:
        self._osd_top_left = top_left
        self._osd_bottom_left = bottom_left
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self.rect()
        p.fillRect(rect, QColor("#0a0d13"))

        target = rect
        if self._frame is not None and not self._frame.isNull():
            target = self._compute_target_rect(rect, self._frame.width(), self._frame.height())
            p.drawImage(target, self._frame)
        else:
            self._paint_placeholder(p, rect)

        if self._show_osd:
            self._paint_osd(p, target)

        p.end()

    def _compute_target_rect(self, bounds: QRect, img_w: int, img_h: int) -> QRect:
        if img_w <= 0 or img_h <= 0 or bounds.width() <= 0 or bounds.height() <= 0:
            return bounds
        if self._aspect_mode == "Fill":
            return bounds
        if self._aspect_mode == "4:3":
            target_ar = 4.0 / 3.0
        elif self._aspect_mode == "16:9":
            target_ar = 16.0 / 9.0
        else:
            target_ar = img_w / img_h

        bw, bh = bounds.width(), bounds.height()
        if (bw / bh) > target_ar:
            h = bh
            w = int(h * target_ar)
        else:
            w = bw
            h = int(w / target_ar)
        x = bounds.x() + (bw - w) // 2
        y = bounds.y() + (bh - h) // 2
        return QRect(x, y, w, h)

    def _paint_placeholder(self, p: QPainter, rect: QRect) -> None:
        # Subtle grid background
        p.setPen(QPen(QColor("#161d29"), 1))
        step = 28 if self._large else 20
        for x in range(0, rect.width(), step):
            p.drawLine(x, 0, x, rect.height())
        for y in range(0, rect.height(), step):
            p.drawLine(0, y, rect.width(), y)

        accent = {
            ConnectionState.LIVE: QColor("#22c55e"),
            ConnectionState.CONNECTING: QColor("#38bdf8"),
            ConnectionState.LAN_ONLY: QColor("#f59e0b"),
            ConnectionState.ERROR: QColor("#ef4444"),
            ConnectionState.IDLE: QColor("#64748b"),
        }.get(self._state, QColor("#64748b"))

        cx, cy = rect.center().x(), rect.center().y()
        r = 14 if self._large else 9
        p.setPen(QPen(accent, 2))
        p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 40))
        p.drawEllipse(cx - r, cy - (34 if self._large else 24), r * 2, r * 2)

        title_font = QFont("Segoe UI", 13 if self._large else 10, QFont.Weight.DemiBold)
        p.setFont(title_font)
        p.setPen(QColor("#e2e8f0"))
        title_rect = QRect(rect.x() + 14, cy - 4, rect.width() - 28, 24)
        p.drawText(title_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self._status_title)

        if self._status_sub:
            sub_font = QFont("Segoe UI", 10 if self._large else 8)
            p.setFont(sub_font)
            p.setPen(QColor("#94a3b8"))
            sub_rect = QRect(rect.x() + 18, cy + 20, rect.width() - 36, 48)
            p.drawText(
                sub_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                self._status_sub,
            )

    def _paint_osd(self, p: QPainter, rect: QRect) -> None:
        font = QFont("Consolas", 10 if self._large else 8)
        p.setFont(font)
        fm = p.fontMetrics()
        pad = 6
        if self._osd_top_left:
            tw = min(rect.width() - 16, fm.horizontalAdvance(self._osd_top_left) + pad * 2 + 4)
            h = 22 if self._large else 18
            box = QRect(rect.x() + 8, rect.y() + 8, tw, h)
            p.fillRect(box, QColor(10, 14, 22, 180))
            p.setPen(QColor("#e2e8f0"))
            p.drawText(box.adjusted(pad, 0, -pad, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._osd_top_left)

        if self._osd_bottom_left:
            tw = min(rect.width() - 16, fm.horizontalAdvance(self._osd_bottom_left) + pad * 2 + 4)
            h = 22 if self._large else 18
            box = QRect(rect.x() + 8, rect.bottom() - h - 7, tw, h)
            p.fillRect(box, QColor(10, 14, 22, 180))
            p.setPen(QColor("#cbd5e1"))
            p.drawText(box.adjusted(pad, 0, -pad, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._osd_bottom_left)


class CameraTileWidget(QFrame):
    """Matrix thumbnail card for a single camera with live preview, status dot, and rotation checkbox."""

    clicked = Signal(str)
    double_clicked = Signal(str)
    rotation_toggled = Signal(str, bool)
    edit_requested = Signal(str)
    reconnect_requested = Signal(str)
    snapshot_requested = Signal(str)
    remove_requested = Signal(str)

    def __init__(self, camera: CameraDevice, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.camera = camera
        self._selected = False
        self._state = ConnectionState.IDLE
        self._fps = 0.0
        self._res = ""

        self.setObjectName("CameraTile")
        self.setProperty("selected", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)

        # Header row: live dot + camera name + source badge
        header = QHBoxLayout()
        header.setSpacing(6)
        self.dot_label = QLabel("●")
        self.dot_label.setStyleSheet("color: #64748b; font-size: 11px;")
        self.name_label = QLabel(camera.name)
        self.name_label.setStyleSheet("font-weight: 600; font-size: 12px;")
        self.name_label.setMinimumWidth(40)
        self.badge_label = QLabel(camera.badge_text)
        self.badge_label.setObjectName("BadgeLabel")

        header.addWidget(self.dot_label)
        header.addWidget(self.name_label, 1)
        header.addWidget(self.badge_label)
        layout.addLayout(header)

        # Live video thumbnail canvas
        self.canvas = VideoCanvasWidget(self, large=False)
        self.canvas.set_status_info(
            ConnectionState.IDLE,
            camera.model or camera.name,
            camera.ip or camera.discovery_source,
        )
        layout.addWidget(self.canvas, 1)

        # Footer row: IP / meta + Rotation inclusion checkbox
        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.meta_label = QLabel(camera.ip or camera.room or camera.discovery_source)
        self.meta_label.setObjectName("MutedLabel")
        self.meta_label.setStyleSheet("font-size: 11px; color: #8b98ab;")

        self.rotate_chk = QCheckBox("Rotate")
        self.rotate_chk.setChecked(camera.in_rotation)
        self.rotate_chk.setToolTip("Include this camera in top featured rotation")
        self.rotate_chk.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rotate_chk.toggled.connect(self._on_rotate_toggled)

        footer.addWidget(self.meta_label, 1)
        footer.addWidget(self.rotate_chk)
        layout.addLayout(footer)

    def _on_rotate_toggled(self, checked: bool) -> None:
        self.camera.in_rotation = checked
        self.rotation_toggled.emit(self.camera.id, checked)

    def set_rotation_checked(self, checked: bool) -> None:
        self.rotate_chk.blockSignals(True)
        self.rotate_chk.setChecked(checked)
        self.rotate_chk.blockSignals(False)
        self.camera.in_rotation = checked

    def set_selected(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = selected
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def update_camera_meta(self, camera: CameraDevice) -> None:
        self.camera = camera
        self.name_label.setText(camera.name)
        self.badge_label.setText(camera.badge_text)
        self.meta_label.setText(camera.ip or camera.room or camera.discovery_source)
        self.set_rotation_checked(camera.in_rotation)

    def update_frame(self, frame: QImage, fps: float, res: str) -> None:
        self._fps = fps
        self._res = res
        self.canvas.set_frame(frame)
        self.canvas.set_osd(bottom_left=f"{res} · {fps:.1f} fps")

    def update_status(self, state: ConnectionState, detail: str) -> None:
        self._state = state
        colors = {
            ConnectionState.LIVE: "#22c55e",
            ConnectionState.CONNECTING: "#38bdf8",
            ConnectionState.LAN_ONLY: "#f59e0b",
            ConnectionState.ERROR: "#ef4444",
            ConnectionState.IDLE: "#64748b",
        }
        col = colors.get(state, "#64748b")
        self.dot_label.setStyleSheet(f"color: {col}; font-size: 11px;")
        if state != ConnectionState.LIVE:
            self.canvas.set_status_info(state, self.camera.model or self.camera.name, detail)
            if state in (ConnectionState.ERROR, ConnectionState.LAN_ONLY):
                self.canvas.set_frame(None)

    def set_aspect_mode(self, mode: str) -> None:
        self.canvas.set_aspect_mode(mode)

    def set_show_osd(self, show: bool) -> None:
        self.canvas.set_show_osd(show)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.camera.id)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.camera.id)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        act_feature = menu.addAction("Show in Top Featured Display")
        act_rot = menu.addAction("Remove from Rotation" if self.camera.in_rotation else "Add to Rotation")
        menu.addSeparator()
        act_edit = menu.addAction("Edit Camera / Stream URL...")
        act_reconn = menu.addAction("Reconnect Stream")
        act_snap = menu.addAction("Save Snapshot (PNG)...")
        menu.addSeparator()
        act_remove = menu.addAction("Remove Camera")

        chosen = menu.exec(event.globalPos())
        if chosen == act_feature:
            self.clicked.emit(self.camera.id)
        elif chosen == act_rot:
            self.rotate_chk.setChecked(not self.camera.in_rotation)
        elif chosen == act_edit:
            self.edit_requested.emit(self.camera.id)
        elif chosen == act_reconn:
            self.reconnect_requested.emit(self.camera.id)
        elif chosen == act_snap:
            self.snapshot_requested.emit(self.camera.id)
        elif chosen == act_remove:
            self.remove_requested.emit(self.camera.id)
