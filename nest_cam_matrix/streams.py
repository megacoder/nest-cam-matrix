"""Real-time video stream workers for RTSP/RTSPS, Google SDM WebRTC, HTTP MJPEG/Snapshot, and Demo feeds."""

from __future__ import annotations

import asyncio
import datetime
import io
import math
import threading
import time
from typing import Callable

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .models import CameraDevice, ConnectionState, StreamType
from .sdm_client import SDMClient


def _rgb_ndarray_to_qimage(arr: np.ndarray) -> QImage:
    h, w, ch = arr.shape
    bytes_per_line = ch * w
    # Deep copy so QImage owns its pixel buffer safely across threads
    return QImage(arr.data, w, h, bytes_per_line, QImage.Format.Format_RGB888).copy()


def _pil_to_qimage(img: Image.Image) -> QImage:
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    return QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()


class _DemoFrameGenerator:
    """Renders crisp animated 16:9 simulated Nest camera frames for immediate testing."""

    PALETTES = [
        ((18, 28, 44), (36, 58, 86), (95, 168, 255), "FRONT ENTRY · 1080p HDR"),
        ((16, 24, 30), (28, 46, 56), (110, 231, 183), "DRIVEWAY · NIGHT VISION"),
        ((20, 34, 26), (38, 66, 48), (134, 239, 172), "BACKYARD · WIDE 130°"),
        ((34, 26, 22), (62, 46, 38), (251, 191, 36), "LIVING ROOM · NEST HUB MAX"),
        ((24, 24, 30), (46, 48, 60), (167, 139, 250), "GARAGE · INDOOR WIRED"),
        ((22, 30, 42), (44, 54, 74), (244, 114, 182), "PATIO · IQ OUTDOOR 4K"),
    ]

    def __init__(self, camera: CameraDevice, seed_idx: int) -> None:
        self.camera = camera
        self.palette = self.PALETTES[seed_idx % len(self.PALETTES)]
        self.seed = seed_idx
        self.w = 800
        self.h = 450
        self.t0 = time.monotonic()
        self._bg = self._build_static_background()
        try:
            self._font_lg = ImageFont.truetype("segoeui.ttf", 22)
            self._font_sm = ImageFont.truetype("consola.ttf", 15)
        except Exception:
            self._font_lg = ImageFont.load_default()
            self._font_sm = ImageFont.load_default()

    def _build_static_background(self) -> Image.Image:
        c_top, c_bot, accent, _ = self.palette
        y = np.linspace(0.0, 1.0, self.h, dtype=np.float32)[:, None]
        top_arr = np.array(c_top, dtype=np.float32)
        bot_arr = np.array(c_bot, dtype=np.float32)
        grad = (top_arr * (1.0 - y) + bot_arr * y).astype(np.uint8)
        arr = np.repeat(grad[:, None, :], self.w, axis=1)

        img = Image.fromarray(arr, mode="RGB")
        draw = ImageDraw.Draw(img)

        # Architectural perspective lines / horizon for a believable security-cam framing
        horizon_y = int(self.h * 0.56)
        draw.line([(0, horizon_y), (self.w, horizon_y)], fill=(70, 90, 115), width=2)
        cx = self.w // 2
        for dx in (-380, -220, -90, 90, 220, 380):
            draw.line([(cx + dx // 4, horizon_y), (cx + dx * 2, self.h)], fill=(55, 72, 92), width=1)
        for step in (0.64, 0.74, 0.86):
            yy = int(self.h * step)
            draw.line([(0, yy), (self.w, yy)], fill=(48, 62, 80), width=1)

        # Subtle stylized structures (porch columns / house roofline / trees)
        for i in range(4):
            bx = 60 + i * 195 + (self.seed * 17) % 40
            bw = 90 + (i * 23) % 60
            bh = 85 + ((i + self.seed) * 31) % 90
            draw.rectangle(
                [bx, horizon_y - bh, bx + bw, horizon_y],
                fill=(c_top[0] + 12, c_top[1] + 15, c_top[2] + 20),
                outline=(70, 88, 110),
                width=1,
            )
            # Window light glow
            if (i + self.seed) % 2 == 0:
                draw.rectangle(
                    [bx + 18, horizon_y - bh + 22, bx + bw - 18, horizon_y - bh + 50],
                    fill=(accent[0] // 3, accent[1] // 3, accent[2] // 3),
                )

        # Corner viewfinder reticles
        m = 22
        l = 24
        col = (140, 165, 195)
        for (x0, y0, sx, sy) in [
            (m, m, 1, 1),
            (self.w - m, m, -1, 1),
            (m, self.h - m, 1, -1),
            (self.w - m, self.h - m, -1, -1),
        ]:
            draw.line([(x0, y0), (x0 + sx * l, y0)], fill=col, width=2)
            draw.line([(x0, y0), (x0, y0 + sy * l)], fill=col, width=2)

        return img

    def next_frame(self) -> QImage:
        elapsed = time.monotonic() - self.t0
        phase = elapsed * (0.55 + (self.seed % 3) * 0.18) + self.seed * 1.4
        _, _, accent, label = self.palette

        frame = self._bg.copy()
        draw = ImageDraw.Draw(frame)

        # Moving subject silhouette + AI motion tracking box
        mx = int(self.w * 0.5 + math.sin(phase) * (self.w * 0.30))
        my = int(self.h * 0.68 + math.cos(phase * 0.7) * 28)
        rad = 18 + int(4 * math.sin(phase * 1.5))

        # Soft halo + moving marker
        draw.ellipse([mx - rad * 2, my - rad * 2, mx + rad * 2, my + rad * 2], outline=(accent[0] // 2, accent[1] // 2, accent[2] // 2), width=2)
        draw.ellipse([mx - rad, my - rad, mx + rad, my + rad], fill=accent, outline=(245, 250, 255), width=2)

        # Simulated Nest Aware tracking box when subject crosses center zone
        if abs(mx - self.w // 2) < 190:
            bx0, by0, bx1, by1 = mx - 44, my - 52, mx + 44, my + 48
            draw.rectangle([bx0, by0, bx1, by1], outline=(56, 232, 160), width=2)
            draw.rectangle([bx0, by0 - 20, bx0 + 118, by0], fill=(16, 110, 74))
            draw.text((bx0 + 6, by0 - 18), "MOTION · 97%", fill=(235, 255, 245), font=self._font_sm)

        # Subtle horizontal scanline sweep
        scan_y = int((elapsed * 90 + self.seed * 60) % self.h)
        draw.line([(0, scan_y), (self.w, scan_y)], fill=(accent[0] // 4 + 30, accent[1] // 4 + 35, accent[2] // 4 + 45), width=1)

        # Top-left camera info & live clock
        now_str = datetime.datetime.now().strftime("%Y-%m-%d  %H:%M:%S.%f")[:-4]
        draw.rectangle([32, 26, 440, 82], fill=(10, 14, 22))
        draw.ellipse([44, 40, 56, 52], fill=(239, 68, 68) if int(elapsed * 2) % 2 == 0 else (120, 30, 30))
        draw.text((66, 33), f"{self.camera.name}  [DEMO]", fill=(242, 246, 252), font=self._font_lg)
        draw.text((66, 60), f"{label}  •  {self.camera.ip}", fill=(160, 178, 200), font=self._font_sm)

        # Bottom-right timestamp pill
        draw.rectangle([self.w - 270, self.h - 46, self.w - 28, self.h - 18], fill=(10, 14, 22))
        draw.text((self.w - 258, self.h - 40), now_str, fill=(220, 234, 250), font=self._font_sm)

        return _pil_to_qimage(frame)


class CameraStreamWorker:
    """Dedicated background worker thread decoding frames from a single CameraDevice."""

    def __init__(
        self,
        camera: CameraDevice,
        sdm_client: SDMClient | None,
        get_target_fps: Callable[[], int],
        on_frame: Callable[[str, QImage, float, str], None],
        on_status: Callable[[str, ConnectionState, str], None],
        seed_idx: int = 0,
    ) -> None:
        self.camera = camera
        self.sdm_client = sdm_client
        self.get_target_fps = get_target_fps
        self.on_frame = on_frame
        self.on_status = on_status
        self.seed_idx = seed_idx
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"cam-{self.camera.id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float = 1.5) -> None:
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _emit_frame(self, qimg: QImage, fps: float) -> None:
        res = f"{qimg.width()}×{qimg.height()}"
        self.on_frame(self.camera.id, qimg, fps, res)

    def _run(self) -> None:
        st = self.camera.stream_type
        if st == StreamType.LAN_DETECTED:
            self.on_status(
                self.camera.id,
                ConnectionState.LAN_ONLY,
                "LAN device detected (configure SDM API or RTSP URL for video)",
            )
            return

        if st == StreamType.DEMO:
            self._run_demo()
        elif st in (StreamType.RTSP, StreamType.SDM_RTSP):
            self._run_rtsp()
        elif st == StreamType.SDM_WEBRTC:
            self._run_sdm_webrtc()
        elif st == StreamType.HTTP_MJPEG:
            self._run_mjpeg()
        elif st == StreamType.HTTP_SNAPSHOT:
            self._run_snapshot()
        else:
            self.on_status(self.camera.id, ConnectionState.ERROR, f"Unsupported stream type: {st}")

    def _run_demo(self) -> None:
        gen = _DemoFrameGenerator(self.camera, self.seed_idx)
        self.on_status(self.camera.id, ConnectionState.LIVE, "Simulated Nest Live Feed")
        last_t = time.monotonic()
        fps_est = float(self.get_target_fps())
        while not self._stop.is_set():
            t0 = time.monotonic()
            qimg = gen.next_frame()
            dt = max(1e-3, t0 - last_t)
            fps_est = fps_est * 0.8 + (1.0 / dt) * 0.2
            last_t = t0
            self._emit_frame(qimg, fps_est)

            target_fps = max(1, min(30, self.get_target_fps()))
            sleep_time = max(0.01, (1.0 / target_fps) - (time.monotonic() - t0))
            self._stop.wait(sleep_time)

    def _run_rtsp(self) -> None:
        import av

        backoff = 1.5
        while not self._stop.is_set():
            sdm_session = None
            stream_url = self.camera.stream_url
            try:
                self.on_status(self.camera.id, ConnectionState.CONNECTING, "Connecting RTSP...")
                if self.camera.stream_type == StreamType.SDM_RTSP:
                    if not self.sdm_client or not self.sdm_client.config.is_authenticated:
                        self.on_status(self.camera.id, ConnectionState.ERROR, "Google SDM not signed in")
                        return
                    sdm_session = self.sdm_client.generate_rtsp_stream(self.camera.sdm_device_name)
                    stream_url = sdm_session.rtsp_url

                if not stream_url:
                    self.on_status(self.camera.id, ConnectionState.ERROR, "No RTSP URL configured")
                    return

                container = av.open(
                    stream_url,
                    options={
                        "rtsp_transport": "tcp",
                        "stimeout": "6000000",
                        "fflags": "nobuffer",
                        "flags": "low_delay",
                    },
                    timeout=8.0,
                )
                video_stream = container.streams.video[0]
                video_stream.thread_type = "AUTO"
                self.on_status(self.camera.id, ConnectionState.LIVE, "Streaming RTSP")
                backoff = 1.5

                last_emit = 0.0
                fps_est = 0.0
                for frame in container.decode(video_stream):
                    if self._stop.is_set():
                        break
                    now = time.monotonic()
                    min_interval = 1.0 / max(1, min(30, self.get_target_fps()))
                    if now - last_emit < min_interval:
                        continue
                    dt = max(1e-3, now - last_emit) if last_emit > 0 else min_interval
                    fps_est = (fps_est * 0.8 + (1.0 / dt) * 0.2) if fps_est > 0 else (1.0 / dt)
                    last_emit = now

                    arr = frame.to_ndarray(format="rgb24")
                    self._emit_frame(_rgb_ndarray_to_qimage(arr), fps_est)

                    # Extend SDM RTSP token proactively before expiry
                    if sdm_session and self.sdm_client and time.time() >= sdm_session.expires_at:
                        try:
                            sdm_session = self.sdm_client.extend_rtsp_stream(
                                self.camera.sdm_device_name,
                                sdm_session.stream_extension_token,
                            )
                        except Exception:
                            break

                container.close()
            except Exception as exc:
                if not self._stop.is_set():
                    self.on_status(self.camera.id, ConnectionState.ERROR, f"RTSP error: {str(exc)[:80]}")
            finally:
                if sdm_session and self.sdm_client:
                    self.sdm_client.stop_rtsp_stream(
                        self.camera.sdm_device_name,
                        sdm_session.stream_extension_token,
                    )

            if not self._stop.is_set():
                self._stop.wait(backoff)
                backoff = min(15.0, backoff * 1.5)

    def _run_sdm_webrtc(self) -> None:
        if not self.sdm_client or not self.sdm_client.config.is_authenticated:
            self.on_status(self.camera.id, ConnectionState.ERROR, "Google SDM not signed in")
            return

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._webrtc_loop())
        finally:
            loop.close()

    async def _webrtc_loop(self) -> None:
        from aiortc import RTCPeerConnection, RTCSessionDescription

        backoff = 2.0
        while not self._stop.is_set():
            pc = RTCPeerConnection()
            media_session_id = ""
            try:
                self.on_status(self.camera.id, ConnectionState.CONNECTING, "Negotiating SDM WebRTC...")
                # Google SDM requires audio recvonly, video recvonly, and a data channel in the offer SDP
                pc.addTransceiver("audio", direction="recvonly")
                pc.addTransceiver("video", direction="recvonly")
                pc.createDataChannel("dataSendChannel")

                video_queue: asyncio.Queue = asyncio.Queue(maxsize=2)

                @pc.on("track")
                def on_track(track) -> None:
                    if track.kind == "video":
                        asyncio.ensure_future(_pump_track(track))

                async def _pump_track(track) -> None:
                    while not self._stop.is_set():
                        try:
                            frame = await asyncio.wait_for(track.recv(), timeout=5.0)
                        except Exception:
                            break
                        if video_queue.full():
                            try:
                                video_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                pass
                        await video_queue.put(frame)

                offer = await pc.createOffer()
                await pc.setLocalDescription(offer)

                # Wait briefly for ICE candidates to gather into localDescription
                for _ in range(40):
                    if pc.iceGatheringState == "complete" or self._stop.is_set():
                        break
                    await asyncio.sleep(0.1)

                assert self.sdm_client is not None
                session = await asyncio.to_thread(
                    self.sdm_client.generate_webrtc_stream,
                    self.camera.sdm_device_name,
                    pc.localDescription.sdp,
                )
                media_session_id = session.media_session_id
                expires_at = session.expires_at

                await pc.setRemoteDescription(RTCSessionDescription(sdp=session.answer_sdp, type="answer"))
                self.on_status(self.camera.id, ConnectionState.LIVE, "Streaming SDM WebRTC")
                backoff = 2.0

                last_emit = 0.0
                fps_est = 0.0
                while not self._stop.is_set():
                    try:
                        frame = await asyncio.wait_for(video_queue.get(), timeout=4.0)
                    except asyncio.TimeoutError:
                        if pc.connectionState in ("failed", "closed", "disconnected"):
                            break
                        continue

                    now = time.monotonic()
                    min_interval = 1.0 / max(1, min(30, self.get_target_fps()))
                    if now - last_emit >= min_interval:
                        dt = max(1e-3, now - last_emit) if last_emit > 0 else min_interval
                        fps_est = (fps_est * 0.8 + (1.0 / dt) * 0.2) if fps_est > 0 else (1.0 / dt)
                        last_emit = now
                        arr = frame.to_ndarray(format="rgb24")
                        self._emit_frame(_rgb_ndarray_to_qimage(arr), fps_est)

                    if media_session_id and time.time() >= expires_at:
                        expires_at = await asyncio.to_thread(
                            self.sdm_client.extend_webrtc_stream,
                            self.camera.sdm_device_name,
                            media_session_id,
                        )
            except Exception as exc:
                if not self._stop.is_set():
                    self.on_status(self.camera.id, ConnectionState.ERROR, f"WebRTC error: {str(exc)[:80]}")
            finally:
                await pc.close()
                if media_session_id and self.sdm_client:
                    await asyncio.to_thread(
                        self.sdm_client.stop_webrtc_stream,
                        self.camera.sdm_device_name,
                        media_session_id,
                    )

            if not self._stop.is_set():
                await asyncio.sleep(backoff)
                backoff = min(15.0, backoff * 1.5)

    def _run_mjpeg(self) -> None:
        backoff = 1.5
        while not self._stop.is_set():
            try:
                self.on_status(self.camera.id, ConnectionState.CONNECTING, "Connecting MJPEG...")
                with requests.get(self.camera.stream_url, stream=True, timeout=8, verify=False) as resp:
                    resp.raise_for_status()
                    self.on_status(self.camera.id, ConnectionState.LIVE, "Streaming MJPEG")
                    backoff = 1.5
                    buf = bytearray()
                    last_emit = 0.0
                    fps_est = 0.0
                    for chunk in resp.iter_content(chunk_size=8192):
                        if self._stop.is_set():
                            break
                        buf.extend(chunk)
                        start = buf.find(b"\xff\xd8")
                        end = buf.find(b"\xff\xd9", start + 2) if start != -1 else -1
                        if start != -1 and end != -1:
                            jpg = bytes(buf[start : end + 2])
                            del buf[: end + 2]
                            now = time.monotonic()
                            min_interval = 1.0 / max(1, min(30, self.get_target_fps()))
                            if now - last_emit >= min_interval:
                                qimg = QImage.fromData(jpg, "JPG")
                                if not qimg.isNull():
                                    dt = max(1e-3, now - last_emit) if last_emit > 0 else min_interval
                                    fps_est = (fps_est * 0.8 + (1.0 / dt) * 0.2) if fps_est > 0 else (1.0 / dt)
                                    last_emit = now
                                    self._emit_frame(qimg, fps_est)
            except Exception as exc:
                if not self._stop.is_set():
                    self.on_status(self.camera.id, ConnectionState.ERROR, f"MJPEG error: {str(exc)[:80]}")
            if not self._stop.is_set():
                self._stop.wait(backoff)
                backoff = min(15.0, backoff * 1.5)

    def _run_snapshot(self) -> None:
        backoff = 1.5
        last_emit = 0.0
        fps_est = 0.0
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                resp = requests.get(self.camera.stream_url, timeout=6, verify=False)
                resp.raise_for_status()
                qimg = QImage.fromData(resp.content)
                if qimg.isNull():
                    img = Image.open(io.BytesIO(resp.content))
                    qimg = _pil_to_qimage(img)
                now = time.monotonic()
                dt = max(1e-3, now - last_emit) if last_emit > 0 else 1.0
                fps_est = (fps_est * 0.7 + (1.0 / dt) * 0.3) if fps_est > 0 else (1.0 / dt)
                last_emit = now
                self.on_status(self.camera.id, ConnectionState.LIVE, "HTTP Snapshot Live")
                self._emit_frame(qimg, fps_est)
                backoff = 1.5
            except Exception as exc:
                if not self._stop.is_set():
                    self.on_status(self.camera.id, ConnectionState.ERROR, f"HTTP error: {str(exc)[:80]}")
                    self._stop.wait(backoff)
                    backoff = min(15.0, backoff * 1.5)
                    continue

            target_fps = max(1, min(10, self.get_target_fps()))
            self._stop.wait(max(0.1, (1.0 / target_fps) - (time.monotonic() - t0)))


class StreamManager(QObject):
    """Coordinates live stream workers for all cameras and shares decoded QImages with UI views."""

    frame_ready = Signal(str, QImage, float, str)
    status_changed = Signal(str, str, str)  # camera_id, state.value, detail

    def __init__(self, sdm_client: SDMClient | None = None, target_fps: int = 10, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.sdm_client = sdm_client
        self._target_fps = target_fps
        self._workers: dict[str, CameraStreamWorker] = {}
        self._latest_frames: dict[str, QImage] = {}
        self._latest_status: dict[str, tuple[ConnectionState, str]] = {}
        self._seed_counter = 0

    def set_target_fps(self, fps: int) -> None:
        self._target_fps = max(1, min(30, fps))

    def get_target_fps(self) -> int:
        return self._target_fps

    def set_sdm_client(self, sdm_client: SDMClient | None) -> None:
        self.sdm_client = sdm_client

    def latest_frame(self, camera_id: str) -> QImage | None:
        return self._latest_frames.get(camera_id)

    def latest_status(self, camera_id: str) -> tuple[ConnectionState, str]:
        return self._latest_status.get(camera_id, (ConnectionState.IDLE, ""))

    def start_camera(self, camera: CameraDevice) -> None:
        self.stop_camera(camera.id)
        if not camera.enabled:
            return
        worker = CameraStreamWorker(
            camera=camera,
            sdm_client=self.sdm_client,
            get_target_fps=self.get_target_fps,
            on_frame=self._handle_frame,
            on_status=self._handle_status,
            seed_idx=self._seed_counter,
        )
        self._seed_counter += 1
        self._workers[camera.id] = worker
        worker.start()

    def stop_camera(self, camera_id: str) -> None:
        w = self._workers.pop(camera_id, None)
        if w is not None:
            w.stop()
            w.join(timeout=0.8)

    def sync_cameras(self, cameras: list[CameraDevice]) -> None:
        wanted = {c.id: c for c in cameras if c.enabled}
        for existing_id in list(self._workers.keys()):
            if existing_id not in wanted:
                self.stop_camera(existing_id)
                self._latest_frames.pop(existing_id, None)
        for cid, cam in wanted.items():
            if cid not in self._workers:
                self.start_camera(cam)

    def restart_camera(self, camera: CameraDevice) -> None:
        self.start_camera(camera)

    def stop_all(self) -> None:
        for w in list(self._workers.values()):
            w.stop()
        for w in list(self._workers.values()):
            w.join(timeout=0.8)
        self._workers.clear()

    def _handle_frame(self, camera_id: str, qimg: QImage, fps: float, res: str) -> None:
        self._latest_frames[camera_id] = qimg
        self.frame_ready.emit(camera_id, qimg, fps, res)

    def _handle_status(self, camera_id: str, state: ConnectionState, detail: str) -> None:
        self._latest_status[camera_id] = (state, detail)
        self.status_changed.emit(camera_id, state.value, detail)
