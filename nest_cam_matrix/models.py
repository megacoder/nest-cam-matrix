from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class StreamType(str, Enum):
    RTSP = "rtsp"
    SDM_RTSP = "sdm_rtsp"
    SDM_WEBRTC = "sdm_webrtc"
    HTTP_MJPEG = "http_mjpeg"
    HTTP_SNAPSHOT = "http_snapshot"
    LAN_DETECTED = "lan_detected"
    DEMO = "demo"


class ConnectionState(str, Enum):
    IDLE = "idle"
    CONNECTING = "connecting"
    LIVE = "live"
    LAN_ONLY = "lan_only"
    ERROR = "error"


@dataclass
class CameraDevice:
    id: str
    name: str
    ip: str = ""
    mac: str = ""
    vendor: str = ""
    model: str = ""
    room: str = ""
    stream_type: StreamType = StreamType.LAN_DETECTED
    stream_url: str = ""
    sdm_device_name: str = ""
    sdm_protocols: list[str] = field(default_factory=list)
    discovery_source: str = ""
    open_ports: list[int] = field(default_factory=list)
    in_rotation: bool = True
    enabled: bool = True
    notes: str = ""

    @property
    def is_streamable(self) -> bool:
        if self.stream_type == StreamType.DEMO:
            return True
        if self.stream_type in (StreamType.SDM_RTSP, StreamType.SDM_WEBRTC):
            return bool(self.sdm_device_name)
        if self.stream_type in (StreamType.RTSP, StreamType.HTTP_MJPEG, StreamType.HTTP_SNAPSHOT):
            return bool(self.stream_url)
        return False

    @property
    def badge_text(self) -> str:
        mapping = {
            StreamType.RTSP: "RTSP",
            StreamType.SDM_RTSP: "SDM·RTSP",
            StreamType.SDM_WEBRTC: "SDM·WebRTC",
            StreamType.HTTP_MJPEG: "MJPEG",
            StreamType.HTTP_SNAPSHOT: "HTTP",
            StreamType.LAN_DETECTED: "LAN",
            StreamType.DEMO: "DEMO",
        }
        return mapping.get(self.stream_type, "CAM")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["stream_type"] = self.stream_type.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CameraDevice":
        raw = dict(data)
        st = raw.get("stream_type", StreamType.LAN_DETECTED.value)
        try:
            raw["stream_type"] = StreamType(st)
        except ValueError:
            raw["stream_type"] = StreamType.LAN_DETECTED
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class SDMConfig:
    project_id: str = ""
    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    access_token: str = ""
    token_expiry: float = 0.0

    @property
    def is_configured(self) -> bool:
        return bool(self.project_id and self.client_id and self.client_secret)

    @property
    def is_authenticated(self) -> bool:
        return bool(self.is_configured and (self.refresh_token or self.access_token))


@dataclass
class AppConfig:
    target_networks: str = ""
    grid_rows: int = 2
    grid_cols: int = 3
    grid_auto: bool = True
    aspect_mode: str = "16:9"
    thumbnail_fps: int = 10
    rotation_enabled: bool = True
    rotation_mode: str = "selected"  # "single", "selected", "all"
    dwell_seconds: int = 10
    selected_camera_id: str = ""
    show_osd: bool = True
    splitter_sizes: list[int] = field(default_factory=lambda: [460, 400])
    sdm: SDMConfig = field(default_factory=SDMConfig)
    cameras: list[CameraDevice] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_networks": self.target_networks,
            "grid_rows": self.grid_rows,
            "grid_cols": self.grid_cols,
            "grid_auto": self.grid_auto,
            "aspect_mode": self.aspect_mode,
            "thumbnail_fps": self.thumbnail_fps,
            "rotation_enabled": self.rotation_enabled,
            "rotation_mode": self.rotation_mode,
            "dwell_seconds": self.dwell_seconds,
            "selected_camera_id": self.selected_camera_id,
            "show_osd": self.show_osd,
            "splitter_sizes": self.splitter_sizes,
            "sdm": asdict(self.sdm),
            "cameras": [c.to_dict() for c in self.cameras],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        sdm_raw = data.get("sdm", {}) or {}
        sdm_fields = {f.name for f in SDMConfig.__dataclass_fields__.values()}
        sdm = SDMConfig(**{k: v for k, v in sdm_raw.items() if k in sdm_fields})

        cams = [CameraDevice.from_dict(c) for c in data.get("cameras", []) if isinstance(c, dict)]

        return cls(
            target_networks=str(data.get("target_networks", "")),
            grid_rows=max(1, min(6, int(data.get("grid_rows", 2)))),
            grid_cols=max(1, min(6, int(data.get("grid_cols", 3)))),
            grid_auto=bool(data.get("grid_auto", True)),
            aspect_mode=str(data.get("aspect_mode", "16:9")),
            thumbnail_fps=max(1, min(30, int(data.get("thumbnail_fps", 10)))),
            rotation_enabled=bool(data.get("rotation_enabled", True)),
            rotation_mode=str(data.get("rotation_mode", "selected")),
            dwell_seconds=max(1, min(300, int(data.get("dwell_seconds", 10)))),
            selected_camera_id=str(data.get("selected_camera_id", "")),
            show_osd=bool(data.get("show_osd", True)),
            splitter_sizes=list(data.get("splitter_sizes", [460, 400])),
            sdm=sdm,
            cameras=cams,
        )
