"""Network discovery engine for Google Home / Nest cameras & local RTSP/go2rtc bridges."""

from __future__ import annotations

import concurrent.futures
import ipaddress
import re
import socket
import ssl
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable

import requests
import urllib3
from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

from .config import parse_network_spec
from .models import CameraDevice, StreamType
from .oui import lookup_google_nest_vendor, normalize_mac

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Ports commonly exposed by Google Home / Nest hardware and local camera bridges
PROBE_PORTS = (8008, 8443, 11095, 554, 8554, 1984, 443)

MDNS_SERVICES = (
    "_googlecast._tcp.local.",
    "_googlezone._tcp.local.",
    "_nest._tcp.local.",
    "_rtsp._tcp.local.",
    "_hap._tcp.local.",
    "_matter._tcp.local.",
)

NEST_CAMERA_KEYWORDS = (
    "nest cam",
    "nest doorbell",
    "nest hello",
    "nest hub max",
    "dropcam",
    "google cam",
    "camera",
    "doorbell",
    "floodlight",
    "iq outdoor",
    "iq indoor",
)

GOOGLE_HOME_KEYWORDS = (
    "nest",
    "google",
    "dropcam",
    "chromecast",
    "eureka",
    "fuchsia",
    "cast",
)


@dataclass
class _HostCandidate:
    ip: str
    mac: str = ""
    vendor: str = ""
    name: str = ""
    model: str = ""
    open_ports: set[int] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)
    mdns_info: dict[str, str] = field(default_factory=dict)
    rtsp_urls: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    is_camera_like: bool = False
    is_google_nest: bool = False


class _MDNSCollector(ServiceListener):
    def __init__(self, target_nets: list[ipaddress.IPv4Network]) -> None:
        self.target_nets = target_nets
        self.lock = threading.Lock()
        self.records: dict[str, dict] = {}

    def _in_targets(self, ip: str) -> bool:
        try:
            addr = ipaddress.IPv4Address(ip)
        except ValueError:
            return False
        return any(addr in net for net in self.target_nets)

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        try:
            info = zc.get_service_info(type_, name, timeout=1500)
        except Exception:
            return
        if not info:
            return
        addresses = info.parsed_scoped_addresses()
        props: dict[str, str] = {}
        for k, v in (info.properties or {}).items():
            try:
                ks = k.decode("utf-8", errors="ignore") if isinstance(k, bytes) else str(k)
                vs = v.decode("utf-8", errors="ignore") if isinstance(v, bytes) else str(v)
                props[ks] = vs
            except Exception:
                pass
        for ip in addresses:
            if ":" in ip:
                continue  # skip IPv6 for IPv4 CIDR matching
            if not self._in_targets(ip):
                continue
            with self.lock:
                entry = self.records.setdefault(ip, {"services": set(), "props": {}, "ports": set(), "names": []})
                entry["services"].add(type_)
                entry["props"].update(props)
                if info.port:
                    entry["ports"].add(int(info.port))
                friendly = props.get("fn") or name.split(".")[0]
                if friendly and friendly not in entry["names"]:
                    entry["names"].append(friendly)

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.add_service(zc, type_, name)

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        pass


def read_windows_arp_table() -> dict[str, str]:
    """Parse `arp -a` on Windows into {ip: normalized_mac}."""
    mapping: dict[str, str] = {}
    try:
        proc = subprocess.run(
            ["arp", "-a"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        pattern = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})")
        for line in proc.stdout.splitlines():
            m = pattern.search(line)
            if m:
                ip, mac = m.group(1), normalize_mac(m.group(2))
                if mac != "FF:FF:FF:FF:FF:FF":
                    mapping[ip] = mac
    except Exception:
        pass
    return mapping


def _ssdp_discover(target_nets: list[ipaddress.IPv4Network], timeout: float = 2.0) -> dict[str, dict]:
    """Send SSDP M-SEARCH multicast and collect Google/Nest/camera devices inside target_nets."""
    found: dict[str, dict] = {}
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 1\r\n"
        "ST: ssdp:all\r\n\r\n"
    ).encode("ascii")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.settimeout(0.4)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.sendto(msg, ("239.255.255.250", 1900))
        deadline = time.monotonic() + timeout
        locations: dict[str, str] = {}
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            ip = addr[0]
            try:
                ip_obj = ipaddress.IPv4Address(ip)
            except ValueError:
                continue
            if not any(ip_obj in net for net in target_nets):
                continue
            text = data.decode("utf-8", errors="ignore")
            loc_m = re.search(r"(?im)^LOCATION:\s*(\S+)", text)
            srv_m = re.search(r"(?im)^SERVER:\s*(.+)$", text)
            if loc_m and ip not in locations:
                locations[ip] = loc_m.group(1).strip()
            if srv_m:
                found.setdefault(ip, {})["server"] = srv_m.group(1).strip()

        for ip, url in locations.items():
            try:
                resp = requests.get(url, timeout=1.5, verify=False)
                if resp.status_code == 200 and resp.text:
                    root = ET.fromstring(resp.text)
                    ns_strip = lambda tag: tag.split("}", 1)[-1]
                    meta = found.setdefault(ip, {})
                    for elem in root.iter():
                        tag = ns_strip(elem.tag)
                        if tag in ("friendlyName", "manufacturer", "modelName", "modelDescription") and elem.text:
                            meta[tag] = elem.text.strip()
            except Exception:
                pass
    except OSError:
        pass
    finally:
        sock.close()
    return found


def _probe_tcp_port(ip: str, port: int, timeout: float = 0.35) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def _probe_eureka_info(ip: str, port: int) -> dict | None:
    scheme = "https" if port == 8443 else "http"
    url = f"{scheme}://{ip}:{port}/setup/eureka_info?options=detail"
    try:
        r = requests.get(url, timeout=1.5, verify=False)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def _probe_tls_identity(ip: str, port: int) -> str:
    """Inspect peer TLS certificate subject/issuer for Nest/Google identifiers."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((ip, port), timeout=1.0) as raw:
            with ctx.wrap_socket(raw, server_hostname=ip) as ssock:
                cert = ssock.getpeercert(binary_form=True)
                if not cert:
                    return ""
                from cryptography import x509

                parsed = x509.load_der_x509_certificate(cert)
                subj = parsed.subject.rfc4514_string()
                issuer = parsed.issuer.rfc4514_string()
                return f"{subj} | {issuer}"
    except Exception:
        return ""


def _probe_go2rtc_streams(ip: str, port: int = 1984) -> list[tuple[str, str]]:
    """If a local go2rtc bridge is running on the subnet, enumerate its configured camera streams."""
    streams: list[tuple[str, str]] = []
    try:
        r = requests.get(f"http://{ip}:{port}/api/streams", timeout=1.5)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                for name in data.keys():
                    rtsp_url = f"rtsp://{ip}:8554/{name}"
                    streams.append((name, rtsp_url))
    except Exception:
        pass
    return streams


def _probe_rtsp_options(ip: str, port: int) -> bool:
    """Send lightweight RTSP OPTIONS check to confirm an active RTSP server."""
    try:
        with socket.create_connection((ip, port), timeout=1.0) as s:
            req = f"OPTIONS rtsp://{ip}:{port}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode("ascii")
            s.sendall(req)
            resp = s.recv(256).decode("utf-8", errors="ignore")
            return resp.startswith("RTSP/1.")
    except OSError:
        return False


class NetworkDiscoveryWorker:
    """
    Scans the user-specified network(s) (defaulting to local non-routable subnet)
    for Google Home / Nest cameras, Nest Hub displays, and local RTSP/go2rtc camera bridges.
    """

    def __init__(
        self,
        network_spec: str,
        include_generic_rtsp: bool = True,
        on_progress: Callable[[int, str], None] | None = None,
        on_device: Callable[[CameraDevice], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.network_spec = network_spec
        self.include_generic_rtsp = include_generic_rtsp
        self.on_progress = on_progress
        self.on_device = on_device
        self.cancel_event = cancel_event or threading.Event()

    def _emit_progress(self, pct: int, msg: str) -> None:
        if self.on_progress:
            self.on_progress(max(0, min(100, pct)), msg)

    def run(self) -> list[CameraDevice]:
        target_nets = parse_network_spec(self.network_spec)
        hosts: list[str] = []
        for net in target_nets:
            if net.num_addresses == 1:
                hosts.append(str(net.network_address))
            else:
                for ip in net.hosts():
                    hosts.append(str(ip))
                    if len(hosts) >= 2048:
                        break
            if len(hosts) >= 2048:
                break

        candidates: dict[str, _HostCandidate] = {}
        go2rtc_discovered: list[CameraDevice] = []

        # Phase 1: mDNS / Zeroconf + SSDP in parallel (3 seconds)
        self._emit_progress(5, f"Listening for mDNS & SSDP on {self.network_spec}...")
        mdns_collector = _MDNSCollector(target_nets)
        zc: Zeroconf | None = None
        browsers: list[ServiceBrowser] = []
        try:
            zc = Zeroconf()
            for svc in MDNS_SERVICES:
                browsers.append(ServiceBrowser(zc, svc, mdns_collector))
        except Exception:
            zc = None

        ssdp_results = _ssdp_discover(target_nets, timeout=2.2)

        # Wait briefly for remaining mDNS replies
        wait_until = time.monotonic() + 1.0
        while time.monotonic() < wait_until and not self.cancel_event.is_set():
            time.sleep(0.1)

        if zc is not None:
            try:
                zc.close()
            except Exception:
                pass

        if self.cancel_event.is_set():
            return []

        with mdns_collector.lock:
            for ip, rec in mdns_collector.records.items():
                cand = candidates.setdefault(ip, _HostCandidate(ip=ip))
                cand.sources.add("mDNS")
                cand.open_ports.update(rec["ports"])
                props = rec["props"]
                cand.mdns_info.update(props)
                if rec["names"] and not cand.name:
                    cand.name = rec["names"][0]
                if props.get("md"):
                    cand.model = props["md"]
                blob = " ".join([cand.name, cand.model, " ".join(rec["services"]), " ".join(props.values())]).lower()
                if any(k in blob for k in GOOGLE_HOME_KEYWORDS):
                    cand.is_google_nest = True
                if any(k in blob for k in NEST_CAMERA_KEYWORDS) or "_rtsp._tcp.local." in rec["services"]:
                    cand.is_camera_like = True

        for ip, meta in ssdp_results.items():
            cand = candidates.setdefault(ip, _HostCandidate(ip=ip))
            cand.sources.add("SSDP")
            if meta.get("friendlyName") and not cand.name:
                cand.name = meta["friendlyName"]
            if meta.get("modelName") and not cand.model:
                cand.model = meta["modelName"]
            if meta.get("manufacturer") and not cand.vendor:
                cand.vendor = meta["manufacturer"]
            blob = " ".join(meta.values()).lower()
            if any(k in blob for k in GOOGLE_HOME_KEYWORDS):
                cand.is_google_nest = True
            if any(k in blob for k in NEST_CAMERA_KEYWORDS):
                cand.is_camera_like = True

        # Phase 2: Fast concurrent TCP port sweep across subnet hosts (also warms Windows ARP table!)
        self._emit_progress(20, f"Scanning {len(hosts)} hosts across {self.network_spec}...")
        total = max(1, len(hosts))
        completed = 0
        lock = threading.Lock()

        def scan_host(ip: str) -> tuple[str, list[int]]:
            if self.cancel_event.is_set():
                return ip, []
            open_p: list[int] = []
            for p in PROBE_PORTS:
                if self.cancel_event.is_set():
                    break
                if _probe_tcp_port(ip, p, timeout=0.22):
                    open_p.append(p)
            return ip, open_p

        with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
            futures = [ex.submit(scan_host, ip) for ip in hosts]
            for fut in concurrent.futures.as_completed(futures):
                if self.cancel_event.is_set():
                    break
                ip, open_p = fut.result()
                with lock:
                    completed += 1
                    if open_p:
                        cand = candidates.setdefault(ip, _HostCandidate(ip=ip))
                        cand.open_ports.update(open_p)
                        cand.sources.add("PortScan")
                    if completed % 16 == 0 or completed == total:
                        pct = 20 + int((completed / total) * 50)
                        self._emit_progress(pct, f"Probed {completed}/{total} hosts...")

        if self.cancel_event.is_set():
            return []

        # Phase 3: Read Windows ARP cache & match Google/Nest MAC OUI prefixes
        self._emit_progress(74, "Inspecting ARP table for Google / Nest hardware MACs...")
        arp_map = read_windows_arp_table()
        for ip, mac in arp_map.items():
            try:
                ip_obj = ipaddress.IPv4Address(ip)
            except ValueError:
                continue
            if not any(ip_obj in net for net in target_nets):
                continue
            vendor = lookup_google_nest_vendor(mac)
            if vendor:
                cand = candidates.setdefault(ip, _HostCandidate(ip=ip))
                cand.mac = mac
                cand.vendor = vendor
                cand.is_google_nest = True
                cand.sources.add("ARP/OUI")
            elif ip in candidates:
                candidates[ip].mac = mac

        # Phase 4: Deep probe responsive candidates (Eureka info, TLS certs, go2rtc, RTSP)
        self._emit_progress(82, f"Fingerprinting {len(candidates)} responsive devices...")
        devices: list[CameraDevice] = []

        def inspect_candidate(cand: _HostCandidate) -> list[CameraDevice]:
            out: list[CameraDevice] = []
            # 1) Google Cast / Nest Hub Eureka info
            for p in (8008, 8443):
                if p in cand.open_ports:
                    info = _probe_eureka_info(cand.ip, p)
                    if info:
                        cand.is_google_nest = True
                        cand.sources.add("Eureka")
                        if info.get("name"):
                            cand.name = str(info["name"])
                        detail = info.get("detail") or {}
                        model = (
                            detail.get("model_name")
                            or info.get("model_name")
                            or detail.get("manufacturer")
                            or ""
                        )
                        if model:
                            cand.model = str(model)
                        if info.get("mac_address") and not cand.mac:
                            cand.mac = normalize_mac(str(info["mac_address"]))
                        if any(k in (cand.model + " " + cand.name).lower() for k in NEST_CAMERA_KEYWORDS):
                            cand.is_camera_like = True
                        break

            # 2) Nest Weave port 11095 or TLS cert on 443 / 8443 / 11095
            if 11095 in cand.open_ports:
                cand.is_google_nest = True
                cand.is_camera_like = True
                cand.sources.add("NestWeave")

            for p in (443, 8443, 11095):
                if p in cand.open_ports:
                    cert_txt = _probe_tls_identity(cand.ip, p)
                    low = cert_txt.lower()
                    if any(k in low for k in ("nest", "dropcam", "google", "weave")):
                        cand.is_google_nest = True
                        cand.sources.add("TLS")
                        if any(k in low for k in ("cam", "dropcam", "nest", "doorbell")):
                            cand.is_camera_like = True
                        cand.notes.append(f"TLS:{cert_txt[:80]}")
                        break

            # 3) go2rtc bridge detection (port 1984)
            if 1984 in cand.open_ports:
                bridged = _probe_go2rtc_streams(cand.ip, 1984)
                for s_name, rtsp_url in bridged:
                    cam = CameraDevice(
                        id=f"go2rtc-{cand.ip}-{s_name}",
                        name=s_name.replace("_", " ").replace("-", " ").title(),
                        ip=cand.ip,
                        mac=cand.mac,
                        vendor="go2rtc Bridge",
                        model="Bridged Nest / RTSP Camera",
                        stream_type=StreamType.RTSP,
                        stream_url=rtsp_url,
                        discovery_source="go2rtc",
                        open_ports=sorted(cand.open_ports),
                        in_rotation=True,
                        notes=f"Auto-discovered via go2rtc on {cand.ip}:1984",
                    )
                    out.append(cam)

            # 4) Direct RTSP port check
            rtsp_port: int | None = None
            for p in (554, 8554):
                if p in cand.open_ports and _probe_rtsp_options(cand.ip, p):
                    rtsp_port = p
                    cand.is_camera_like = True
                    cand.sources.add("RTSP")
                    break

            # Decide whether to emit this host as a discovered Google Home / Nest camera or RTSP cam
            is_relevant = False
            if cand.is_google_nest:
                # Include Nest cameras, Nest Hub Max, and any Nest Labs / Dropcam / Google hardware
                # Exclude pure Chromecast/audio-only speakers only if clearly identified as non-camera Cast dongle
                model_low = (cand.model or "").lower()
                non_cam_cast = any(
                    k in model_low
                    for k in ("chromecast", "google home mini", "nest mini", "nest audio", "google wifi", "nest wifi")
                )
                if cand.is_camera_like or not non_cam_cast:
                    is_relevant = True
            elif self.include_generic_rtsp and rtsp_port is not None:
                is_relevant = True

            if is_relevant and not out:
                if rtsp_port is not None:
                    st = StreamType.RTSP
                    url = f"rtsp://{cand.ip}:{rtsp_port}/"
                    note = "Direct RTSP endpoint detected on LAN."
                else:
                    st = StreamType.LAN_DETECTED
                    url = ""
                    note = (
                        "Google/Nest device detected on LAN. Nest cameras encrypt video via Google Cloud; "
                        "connect Google SDM API (File -> Google Nest SDM) or assign a local go2rtc/RTSP URL to view live video."
                    )

                default_name = cand.name or cand.model or (
                    f"{cand.vendor or 'Google/Nest'} ({cand.ip})"
                )
                cam = CameraDevice(
                    id=f"lan-{cand.mac or cand.ip}",
                    name=default_name,
                    ip=cand.ip,
                    mac=cand.mac,
                    vendor=cand.vendor or ("Google / Nest" if cand.is_google_nest else "RTSP Camera"),
                    model=cand.model or ("Nest Camera / Device" if cand.is_google_nest else "IP Camera"),
                    stream_type=st,
                    stream_url=url,
                    discovery_source=", ".join(sorted(cand.sources)),
                    open_ports=sorted(cand.open_ports),
                    in_rotation=True,
                    notes=" | ".join(cand.notes) if cand.notes else note,
                )
                out.append(cam)

            return out

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            futs = [ex.submit(inspect_candidate, c) for c in candidates.values()]
            for fut in concurrent.futures.as_completed(futs):
                if self.cancel_event.is_set():
                    break
                for cam in fut.result():
                    devices.append(cam)
                    if self.on_device:
                        self.on_device(cam)

        devices.sort(key=lambda d: (0 if d.is_streamable else 1, d.name.lower(), d.ip))
        self._emit_progress(100, f"Scan complete: {len(devices)} device(s) found on {self.network_spec}.")
        return devices


def create_demo_cameras() -> list[CameraDevice]:
    """Generate 6 realistic simulated Google Nest / Home cameras for instant testing."""
    specs = [
        ("demo-front-door", "Front Doorbell", "192.168.1.101", "18:B4:30:1A:2B:01", "Nest Doorbell (Wired 2nd Gen)", "Front Entry"),
        ("demo-driveway", "Driveway Floodlight", "192.168.1.102", "64:16:66:4C:8D:02", "Nest Cam with Floodlight", "Driveway"),
        ("demo-backyard", "Backyard Cam", "192.168.1.103", "D8:EB:46:9E:1F:03", "Nest Cam (Outdoor Battery)", "Backyard"),
        ("demo-living", "Living Room Hub Max", "192.168.1.104", "F4:F5:D8:33:A1:04", "Google Nest Hub Max", "Living Room"),
        ("demo-garage", "Garage Interior", "192.168.1.105", "30:FD:38:7B:C2:05", "Nest Cam (Indoor Wired)", "Garage"),
        ("demo-patio", "Side Patio Cam", "192.168.1.106", "54:60:09:5E:D4:06", "Nest Cam IQ Outdoor", "Patio"),
    ]
    cams: list[CameraDevice] = []
    for cid, name, ip, mac, model, room in specs:
        cams.append(
            CameraDevice(
                id=cid,
                name=name,
                ip=ip,
                mac=mac,
                vendor="Google / Nest (Simulated)",
                model=model,
                room=room,
                stream_type=StreamType.DEMO,
                stream_url=f"demo://{cid}",
                discovery_source="Demo",
                open_ports=[443, 11095],
                in_rotation=True,
                notes="Live simulated Google Nest camera feed for testing matrix & rotation.",
            )
        )
    return cams
