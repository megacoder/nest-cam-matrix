from __future__ import annotations

import ipaddress
import json
import os
import socket
from pathlib import Path

import psutil

from .models import AppConfig

# RFC 1918 non-routable private networks
NON_ROUTABLE_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("169.254.0.0/16"),
)


def is_non_routable_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in NON_ROUTABLE_NETWORKS)


def _get_primary_local_ip() -> str | None:
    """Best-effort detection of the active outbound local IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def detect_non_routable_networks() -> list[tuple[str, str]]:
    """
    Detect active local non-routable (RFC 1918 / link-local) IPv4 subnets.
    Returns list of (cidr, description) ordered with the primary interface first.
    Very large masks (e.g. /8 or /16) are capped to a practical /24 host subnet
    for fast default discovery while still showing the interface info.
    """
    primary_ip = _get_primary_local_ip()
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()

    results: list[tuple[int, str, str]] = []
    seen_cidrs: set[str] = set()

    for iface_name, addr_list in addrs.items():
        if_stat = stats.get(iface_name)
        if if_stat and not if_stat.isup:
            continue
        lower_name = iface_name.lower()
        is_virtual = any(
            k in lower_name
            for k in (
                "vethernet",
                "wsl",
                "docker",
                "vmware",
                "virtualbox",
                "hyper-v",
                "loopback",
                "tailscale",
                "warp",
                "cloudflare",
                "wireguard",
                "vpn",
                "zerotier",
                "openvpn",
                "tun",
                "tap",
            )
        )

        for addr in addr_list:
            if addr.family != socket.AF_INET:
                continue
            ip_str = addr.address
            netmask = addr.netmask or "255.255.255.0"
            if not is_non_routable_ip(ip_str):
                continue
            try:
                iface = ipaddress.IPv4Interface(f"{ip_str}/{netmask}")
                net = iface.network
                is_point_to_point = net.prefixlen >= 31
                # Clamp overly broad private masks (like 10.0.0.0/8) to /24 around host IP by default
                if net.prefixlen < 22:
                    net = ipaddress.IPv4Interface(f"{ip_str}/24").network
                cidr = str(net)
            except ValueError:
                continue

            if cidr in seen_cidrs:
                continue
            seen_cidrs.add(cidr)

            if is_point_to_point:
                priority = 4
            elif ip_str == primary_ip and not is_virtual:
                priority = 0
            elif not is_virtual and not ip_str.startswith("169.254."):
                priority = 1
            elif not ip_str.startswith("169.254."):
                priority = 2
            else:
                priority = 3

            desc = f"{cidr}  ({iface_name} · {ip_str})"
            results.append((priority, cidr, desc))

    results.sort(key=lambda item: (item[0], item[1]))
    if not results:
        return [("192.168.1.0/24", "192.168.1.0/24  (Default RFC 1918 Private Network)")]
    return [(cidr, desc) for _, cidr, desc in results]


def get_default_non_routable_cidr() -> str:
    nets = detect_non_routable_networks()
    return nets[0][0]


def parse_network_spec(spec: str) -> list[ipaddress.IPv4Network]:
    """
    Parse user-supplied network specification into IPv4Network objects.
    Supports comma/semicolon/whitespace-separated CIDRs, single IPs, or IP ranges (a.b.c.1-a.b.c.50).
    Defaults to detected local non-routable subnet when blank.
    """
    raw = (spec or "").strip()
    if not raw:
        raw = get_default_non_routable_cidr()

    tokens = [t.strip() for t in raw.replace(";", ",").split(",") if t.strip()]
    networks: list[ipaddress.IPv4Network] = []
    for token in tokens:
        if "-" in token and "/" not in token:
            start_s, end_s = token.split("-", 1)
            start_ip = ipaddress.IPv4Address(start_s.strip())
            end_s = end_s.strip()
            if "." not in end_s:
                # Shorthand like 192.168.1.1-50
                octets = start_s.strip().split(".")
                end_ip = ipaddress.IPv4Address(".".join(octets[:3] + [end_s]))
            else:
                end_ip = ipaddress.IPv4Address(end_s)
            networks.extend(ipaddress.summarize_address_range(start_ip, end_ip))
        else:
            net = ipaddress.IPv4Network(token, strict=False)
            networks.append(net)
    return networks


def get_config_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "NestCamMatrix"
    else:
        base = Path.home() / ".nest_cam_matrix"
    base.mkdir(parents=True, exist_ok=True)
    return base / "config.json"


def load_config() -> AppConfig:
    path = get_config_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cfg = AppConfig.from_dict(data)
            if not cfg.target_networks:
                cfg.target_networks = get_default_non_routable_cidr()
            return cfg
        except Exception:
            pass
    return AppConfig(target_networks=get_default_non_routable_cidr())


def save_config(cfg: AppConfig) -> None:
    path = get_config_path()
    path.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
