"""Google Smart Device Management (SDM / Device Access) API client for Nest cameras."""

from __future__ import annotations

import http.server
import socket
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from typing import Any

import requests

from .models import CameraDevice, SDMConfig, StreamType

SDM_API_BASE = "https://smartdevicemanagement.googleapis.com/v1"
GOOGLE_TOKEN_URL = "https://www.googleapis.com/oauth2/v4/token"
SDM_SCOPE = "https://www.googleapis.com/auth/sdm.service"


@dataclass
class RtspStreamSession:
    rtsp_url: str
    stream_token: str
    stream_extension_token: str
    expires_at: float


@dataclass
class WebRtcStreamSession:
    answer_sdp: str
    media_session_id: str
    expires_at: float


class SDMError(RuntimeError):
    pass


class SDMClient:
    """Handles Google Device Access OAuth2 and Nest Camera RTSP / WebRTC stream lifecycle."""

    def __init__(self, config: SDMConfig) -> None:
        self.config = config
        self._lock = threading.Lock()

    def build_auth_url(self, redirect_uri: str) -> str:
        params = {
            "redirect_uri": redirect_uri,
            "access_type": "offline",
            "prompt": "consent",
            "client_id": self.config.client_id,
            "response_type": "code",
            "scope": SDM_SCOPE,
        }
        return (
            f"https://nestservices.google.com/partnerconnections/{self.config.project_id}/auth?"
            + urllib.parse.urlencode(params)
        )

    def authenticate_interactive(self, timeout_sec: int = 180) -> bool:
        """
        Launch Google Partner Connections OAuth2 flow in the user's browser and capture
        the authorization code via a local loopback callback server.
        """
        if not self.config.is_configured:
            raise SDMError("Project ID, Client ID, and Client Secret are required.")

        # Bind an ephemeral local port on 127.0.0.1
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        redirect_uri = f"http://localhost:{port}/callback"
        auth_result: dict[str, str | None] = {"code": None, "error": None}
        done = threading.Event()

        class CallbackHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if "code" in qs:
                    auth_result["code"] = qs["code"][0]
                    body = (
                        "<html><body style='font-family:Segoe UI,sans-serif;background:#111;color:#eee;padding:40px'>"
                        "<h2>Google Nest Authorization Successful</h2>"
                        "<p>You may close this browser tab and return to Nest Cam Matrix.</p>"
                        "</body></html>"
                    )
                else:
                    auth_result["error"] = qs.get("error", ["Unknown authorization error"])[0]
                    body = (
                        "<html><body style='font-family:Segoe UI,sans-serif;background:#111;color:#f88;padding:40px'>"
                        f"<h2>Authorization Failed</h2><p>{auth_result['error']}</p></body></html>"
                    )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))
                done.set()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        server = http.server.HTTPServer(("127.0.0.1", port), CallbackHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            webbrowser.open(self.build_auth_url(redirect_uri))
            if not done.wait(timeout=timeout_sec):
                raise SDMError("Timed out waiting for Google OAuth callback.")
        finally:
            server.shutdown()
            server.server_close()

        if auth_result["error"]:
            raise SDMError(f"Google OAuth error: {auth_result['error']}")
        if not auth_result["code"]:
            raise SDMError("No authorization code received.")

        self.exchange_code(auth_result["code"], redirect_uri)
        return True

    def exchange_code(self, code: str, redirect_uri: str) -> None:
        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
            timeout=15,
        )
        if resp.status_code != 200:
            raise SDMError(f"Token exchange failed ({resp.status_code}): {resp.text}")
        payload = resp.json()
        with self._lock:
            self.config.access_token = payload.get("access_token", "")
            if payload.get("refresh_token"):
                self.config.refresh_token = payload["refresh_token"]
            self.config.token_expiry = time.time() + int(payload.get("expires_in", 3600)) - 60

    def ensure_access_token(self) -> str:
        with self._lock:
            if self.config.access_token and time.time() < self.config.token_expiry:
                return self.config.access_token
            if not self.config.refresh_token:
                raise SDMError("Not signed in to Google Nest SDM API.")

            resp = requests.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                    "refresh_token": self.config.refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=15,
            )
            if resp.status_code != 200:
                raise SDMError(f"Token refresh failed ({resp.status_code}): {resp.text}")
            payload = resp.json()
            self.config.access_token = payload["access_token"]
            self.config.token_expiry = time.time() + int(payload.get("expires_in", 3600)) - 60
            return self.config.access_token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.ensure_access_token()}",
            "Content-Type": "application/json",
        }

    def list_cameras(self) -> list[CameraDevice]:
        url = f"{SDM_API_BASE}/enterprises/{self.config.project_id}/devices"
        resp = requests.get(url, headers=self._headers(), timeout=15)
        if resp.status_code != 200:
            raise SDMError(f"Failed to list SDM devices ({resp.status_code}): {resp.text}")

        devices: list[CameraDevice] = []
        for item in resp.json().get("devices", []):
            traits = item.get("traits") or {}
            live_trait = traits.get("sdm.devices.traits.CameraLiveStream")
            if not live_trait:
                continue  # Skip thermostats or non-camera devices

            protocols = list(live_trait.get("supportedProtocols") or [])
            if "WEB_RTC" in protocols:
                st = StreamType.SDM_WEBRTC
            elif "RTSP" in protocols:
                st = StreamType.SDM_RTSP
            else:
                continue

            info_trait = traits.get("sdm.devices.traits.Info") or {}
            custom_name = info_trait.get("customName") or ""
            room_name = ""
            for rel in item.get("parentRelations") or []:
                if rel.get("displayName"):
                    room_name = rel["displayName"]
                    break

            dev_type = str(item.get("type", "")).split(".")[-1].title()
            display_name = custom_name or (f"{room_name} {dev_type}".strip()) or "Nest Camera"
            sdm_name = item["name"]

            devices.append(
                CameraDevice(
                    id=f"sdm-{sdm_name.split('/')[-1]}",
                    name=display_name,
                    vendor="Google Nest (SDM)",
                    model=dev_type,
                    room=room_name,
                    stream_type=st,
                    sdm_device_name=sdm_name,
                    sdm_protocols=protocols,
                    discovery_source="Google SDM",
                    in_rotation=True,
                    notes=f"Protocols: {', '.join(protocols)}",
                )
            )
        return devices

    def _execute_command(self, device_name: str, command: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{SDM_API_BASE}/{device_name}:executeCommand"
        resp = requests.post(
            url,
            headers=self._headers(),
            json={"command": command, "params": params},
            timeout=15,
        )
        if resp.status_code != 200:
            raise SDMError(f"SDM command {command} failed ({resp.status_code}): {resp.text}")
        return resp.json().get("results") or {}

    def generate_rtsp_stream(self, device_name: str) -> RtspStreamSession:
        res = self._execute_command(
            device_name,
            "sdm.devices.commands.CameraLiveStream.GenerateRtspStream",
            {},
        )
        urls = res.get("streamUrls") or {}
        rtsp_url = urls.get("rtspUrl", "")
        if not rtsp_url:
            raise SDMError("SDM returned no RTSP URL.")
        return RtspStreamSession(
            rtsp_url=rtsp_url,
            stream_token=res.get("streamToken", ""),
            stream_extension_token=res.get("streamExtensionToken", ""),
            expires_at=time.time() + 270,
        )

    def extend_rtsp_stream(self, device_name: str, extension_token: str) -> RtspStreamSession:
        res = self._execute_command(
            device_name,
            "sdm.devices.commands.CameraLiveStream.ExtendRtspStream",
            {"streamExtensionToken": extension_token},
        )
        urls = res.get("streamUrls") or {}
        return RtspStreamSession(
            rtsp_url=urls.get("rtspUrl", ""),
            stream_token=res.get("streamToken", ""),
            stream_extension_token=res.get("streamExtensionToken", extension_token),
            expires_at=time.time() + 270,
        )

    def stop_rtsp_stream(self, device_name: str, extension_token: str) -> None:
        try:
            self._execute_command(
                device_name,
                "sdm.devices.commands.CameraLiveStream.StopRtspStream",
                {"streamExtensionToken": extension_token},
            )
        except Exception:
            pass

    def generate_webrtc_stream(self, device_name: str, offer_sdp: str) -> WebRtcStreamSession:
        res = self._execute_command(
            device_name,
            "sdm.devices.commands.CameraLiveStream.GenerateWebRtcStream",
            {"offerSdp": offer_sdp},
        )
        answer = res.get("answerSdp", "")
        if not answer:
            raise SDMError("SDM returned no WebRTC answerSdp.")
        return WebRtcStreamSession(
            answer_sdp=answer,
            media_session_id=res.get("mediaSessionId", ""),
            expires_at=time.time() + 270,
        )

    def extend_webrtc_stream(self, device_name: str, media_session_id: str) -> float:
        self._execute_command(
            device_name,
            "sdm.devices.commands.CameraLiveStream.ExtendWebRtcStream",
            {"mediaSessionId": media_session_id},
        )
        return time.time() + 270

    def stop_webrtc_stream(self, device_name: str, media_session_id: str) -> None:
        try:
            self._execute_command(
                device_name,
                "sdm.devices.commands.CameraLiveStream.StopWebRtcStream",
                {"mediaSessionId": media_session_id},
            )
        except Exception:
            pass
