from __future__ import annotations

import ipaddress
import os

import pytest
from PySide6.QtWidgets import QApplication

from nest_cam_matrix.config import (
    detect_non_routable_networks,
    get_default_non_routable_cidr,
    is_non_routable_ip,
    parse_network_spec,
)
from nest_cam_matrix.discovery import create_demo_cameras
from nest_cam_matrix.models import AppConfig, CameraDevice, StreamType
from nest_cam_matrix.oui import lookup_google_nest_vendor, normalize_mac
from nest_cam_matrix.streams import _DemoFrameGenerator
from nest_cam_matrix.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_non_routable_detection():
    assert is_non_routable_ip("192.168.1.42")
    assert is_non_routable_ip("10.0.0.5")
    assert is_non_routable_ip("172.16.8.1")
    assert not is_non_routable_ip("8.8.8.8")
    assert not is_non_routable_ip("1.1.1.1")

    default_cidr = get_default_non_routable_cidr()
    net = ipaddress.IPv4Network(default_cidr, strict=False)
    assert is_non_routable_ip(str(net.network_address))
    assert len(detect_non_routable_networks()) >= 1


def test_parse_network_spec_variants():
    nets = parse_network_spec("192.168.1.0/24, 10.0.5.1-10")
    assert any(str(n) == "192.168.1.0/24" for n in nets)
    assert any(ipaddress.IPv4Address("10.0.5.7") in n for n in nets)

    single = parse_network_spec("172.16.0.10")
    assert len(single) == 1
    assert single[0].num_addresses == 1


def test_google_nest_oui_lookup():
    assert normalize_mac("18-b4-30-aa-bb-cc") == "18:B4:30:AA:BB:CC"
    assert lookup_google_nest_vendor("18-b4-30-11-22-33") == "Nest Labs Inc."
    assert lookup_google_nest_vendor("f4:f5:d8:01:02:03") == "Google, Inc."
    assert lookup_google_nest_vendor("00:11:22:33:44:55") is None


def test_config_roundtrip():
    cams = create_demo_cameras()[:2]
    cfg = AppConfig(
        target_networks="192.168.50.0/24",
        grid_rows=3,
        grid_cols=4,
        grid_auto=False,
        dwell_seconds=15,
        rotation_mode="selected",
        cameras=cams,
    )
    restored = AppConfig.from_dict(cfg.to_dict())
    assert restored.target_networks == "192.168.50.0/24"
    assert restored.grid_rows == 3
    assert restored.grid_cols == 4
    assert restored.dwell_seconds == 15
    assert len(restored.cameras) == 2
    assert restored.cameras[0].stream_type == StreamType.DEMO


def test_demo_frame_generator():
    cam = create_demo_cameras()[0]
    gen = _DemoFrameGenerator(cam, 0)
    qimg = gen.next_frame()
    assert not qimg.isNull()
    assert qimg.width() == 800
    assert qimg.height() == 450


def test_main_window_matrix_and_rotation(qapp):
    cams = create_demo_cameras()
    cams[2].in_rotation = False
    cfg = AppConfig(
        target_networks="192.168.1.0/24",
        grid_rows=2,
        grid_cols=3,
        grid_auto=False,
        dwell_seconds=5,
        rotation_mode="selected",
        cameras=cams,
    )
    win = MainWindow(initial_config=cfg)
    try:
        # 6 demo cameras in 2x3 grid -> all 6 tiles rendered on page 1
        assert len(win._tiles) == 6
        queue = win.featured_view.get_rotation_queue()
        assert len(queue) == 5
        assert all(c.id != cams[2].id for c in queue)

        # Stepping next advances through selected cameras and skips unselected cam[2]
        win.featured_view.select_camera(cams[1].id)
        win.featured_view.step_next()
        assert win.featured_view.active_camera_id == cams[3].id

        # Changing grid to 2x2 paginates 6 cameras across 2 pages
        win.rows_spin.setValue(2)
        win.cols_spin.setValue(2)
        assert len(win._tiles) == 4
        assert win.page_label.text() == "1/2"
        win._change_page(1)
        assert len(win._tiles) == 2
        assert win.page_label.text() == "2/2"
    finally:
        win.stream_manager.stop_all()
        win.close()
