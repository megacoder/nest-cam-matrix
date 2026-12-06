# Nest Cam Matrix (Windows 11)

A native Windows 11 desktop application built in **Python + PySide6 (Qt 6)** that searches your specified network (defaulting to your active local non-routable RFC 1918 subnet) for Google Home / Nest cameras and displays a configurable real-time thumbnail matrix with a larger featured camera display at the top.

## Key Features

- **Automatic Non-Routable Network Detection & Custom CIDR Scanning**:
  - Defaults automatically to your active local private RFC 1918 subnet (e.g., `192.168.1.0/24`, `10.0.0.0/24`, `172.16.x.0/24`).
  - Accepts custom CIDRs (`10.0.20.0/24`), IP ranges (`192.168.1.1-50`), or comma-separated lists.
  - Multi-layer discovery: **mDNS/Zeroconf** (`_googlecast`, `_googlezone`, `_nest`, `_rtsp`, `_hap`, `_matter`), **SSDP/UPnP**, concurrent **TCP port scanning** (`8008`, `8443`, `11095`, `554`, `8554`, `1984`, `443`), **Windows ARP + Google/Nest MAC OUI matching**, **Google Cast/Nest Hub Eureka API**, **TLS certificate inspection**, and automatic **go2rtc** local bridge stream enumeration.
- **Google Smart Device Management (SDM) API + Local Streaming**:
  - Built-in Google Device Access OAuth2 login (`Google Nest SDM` button) to stream **2021+ Nest Cams / Doorbells via WebRTC (`aiortc`)** and **legacy 2015–2020 Nest Cams via RTSPS (`PyAV`)** with automatic stream extension before timeout.
  - Supports direct **RTSP / RTSPS**, **HTTP MJPEG**, **HTTP Snapshot**, and local **go2rtc / Scrypted / Homebridge** bridges.
  - Includes a one-click **Load Demo Cams** mode with 6 live simulated Google Nest camera feeds so you can immediately test the matrix, top featured viewer, and dwell rotation.
- **Top Larger Featured Camera Display**:
  - Displays either a **Single Selected** camera, **Rotate Selected** cameras (checked via each tile's `Rotate` checkbox), or **Rotate All**.
  - **Selectable Dwell Period**: quick presets (`3s`, `5s`, `10s`, `15s`, `30s`, `60s`) or custom `1–300s` with a smooth live countdown progress bar, Previous/Pause/Next transport buttons, PNG snapshot export, and double-click fullscreen mode.
- **Configurable Real-Time Thumbnail Matrix**:
  - Grid presets (`Auto`, `1×2`, `2×2`, `2×3`, `3×2`, `3×3`, `3×4`, `4×3`, `4×4`) or custom Rows × Columns (`1–6`), pagination when cameras exceed visible slots, selectable aspect ratio (`16:9`, `4:3`, `Fill`), target FPS (`2–30 fps`), and toggleable OSD overlay.
  - Drag the horizontal splitter to resize the top featured view relative to the thumbnail matrix. Settings persist automatically to `%APPDATA%\NestCamMatrix\config.json`.

## Quick Start

### Double-click launcher (Windows 11)
- Double-click `launch.bat` to open the app immediately without a console window.

### PowerShell launcher
```powershell
.\launch.ps1
```

### Launch with live Demo Nest Cameras pre-loaded
```powershell
.\launch.ps1 -Demo
```

### Launch targeting a specific network CIDR
```powershell
.\launch.ps1 -Network "192.168.10.0/24" -AutoScan
```

## Note on Google Nest Camera Video Encryption
Google Home / Nest cameras do not expose unauthenticated raw RTSP streams directly on your LAN. When `Scan Network` detects a Nest camera on your local subnet via mDNS, ARP MAC OUI, or Nest Weave port `11095`, it lists the device in the matrix immediately. To view live video from those Nest cameras, either:
1. Click **Google Nest SDM** in the top toolbar and sign in with your Google Device Access project credentials (supports both WebRTC and RTSPS Nest models), **or**
2. Run a local Nest bridge (such as **go2rtc** on port `1984`, which this app auto-discovers on scan) or right-click any camera tile → **Edit Camera / Stream URL...** to assign its local RTSP/HTTP URL.
