"""Offline unit tests for Android scrcpy VirtualDisplay + UHID gamepad backend."""
from __future__ import annotations

import json
import os
import pathlib
import socket
import struct
import sys
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
from backends import android_scrcpy as and_b  # noqa: E402
import config_loader  # noqa: E402
import ui_coords  # noqa: E402


class TestUhidGamepadProtocol(unittest.TestCase):
    def test_neutral_report_size_and_values(self):
        rep = and_b.neutral_report()
        self.assertEqual(len(rep), 11)
        buttons, hat, lx, ly, rx, ry = struct.unpack("<HBhhhh", rep)
        self.assertEqual((buttons, hat, lx, ly, rx, ry), (0, 8, 0, 0, 0, 0))

    def test_axis_clamping_and_buttons(self):
        rep = and_b.pack_gamepad_report(buttons=0x0021, hat=2, lx=99999, ly=-99999, rx=1234, ry=-5678)
        buttons, hat, lx, ly, rx, ry = struct.unpack("<HBhhhh", rep)
        self.assertEqual(buttons, 0x0021)
        self.assertEqual(hat, 2)
        self.assertEqual(lx, 32767)
        self.assertEqual(ly, -32767)
        self.assertEqual(rx, 1234)
        self.assertEqual(ry, -5678)

    def test_button_mask_parsing(self):
        self.assertEqual(and_b.parse_button_mask("a"), 1 << 0)
        self.assertEqual(and_b.parse_button_mask("rb"), 1 << 5)
        self.assertEqual(and_b.parse_button_mask("rb+a"), (1 << 5) | (1 << 0))
        self.assertEqual(and_b.parse_button_mask("3"), 1 << 3)
        self.assertEqual(and_b.parse_button_mask(0), 0)
        with self.assertRaises(ValueError):
            and_b.parse_button_mask("nonexistent_btn")

    def test_uhid_create_input_destroy_framing(self):
        msg_create = and_b.pack_uhid_create()
        mtype, gid, vid, pid, nlen = struct.unpack(">BHHHB", msg_create[:8])
        self.assertEqual((mtype, gid, vid, pid), (12, 1, 0x045E, 0x02FD))
        name = msg_create[8 : 8 + nlen]
        self.assertEqual(name, b"Xbox Wireless Controller")
        (dlen,) = struct.unpack(">H", msg_create[8 + nlen : 10 + nlen])
        self.assertEqual(dlen, len(and_b.GAMEPAD_REPORT_DESC))
        self.assertEqual(len(msg_create), 10 + nlen + dlen)

        rep = and_b.neutral_report()
        msg_in = and_b.pack_uhid_input(rep)
        self.assertEqual(struct.unpack(">BHH", msg_in[:5]), (13, 1, 11))
        self.assertEqual(msg_in[5:], rep)

        msg_dest = and_b.pack_uhid_destroy()
        self.assertEqual(struct.unpack(">BH", msg_dest), (14, 1))


class TestDisplaySpecAndServerCmd(unittest.TestCase):
    def test_parse_display_spec(self):
        self.assertEqual(and_b.parse_display_spec("1280x720/240"), (1280, 720, 240))
        with self.assertRaises(ValueError):
            and_b.parse_display_spec("1280x720")
        with self.assertRaises(ValueError):
            and_b.parse_display_spec("0x720/240")

    def test_build_scrcpy_server_cmd(self):
        cmd = and_b.build_scrcpy_server_cmd("1280x720/240", scid=0x1234567B)
        self.assertIn("com.genymobile.scrcpy.Server 3.1", cmd)
        self.assertIn("new_display=1280x720/240", cmd)
        self.assertIn("cleanup=false", cmd)
        self.assertIn("audio=false", cmd)
        self.assertIn("control=true", cmd)


class TestConfigAndLayout(unittest.TestCase):
    def test_default_backend_is_win32(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HSR_BACKEND", None)
            self.assertEqual(config_loader.get_backend(), "win32")
            self.assertEqual(backends.get_backend_name(), "win32")

    def test_env_override_backend(self):
        with mock.patch.dict(os.environ, {
            "HSR_BACKEND": "android_scrcpy",
            "HSR_ANDROID_DISPLAY": "1280x720/240",
            "HSR_ANDROID_CMD_PORT": "27199",
        }):
            self.assertEqual(config_loader.get_backend(), "android_scrcpy")
            self.assertTrue(backends.is_android_backend())
            self.assertEqual(config_loader.get_android_display_spec(), "1280x720/240")
            self.assertEqual(config_loader.get_android_cmd_port(), 27199)

    def test_android_layout_file_valid(self):
        p = ROOT / "config" / "ui_layout_android_gamepad.json"
        self.assertTrue(p.exists())
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["reference_resolution"], [1280, 720])
        self.assertIn("minimap_box", data["rois"])
        self.assertIn("f_prompt_3d", data["rois"])
        self.assertGreaterEqual(len(data["safety_hard_block_texts"]), 10)
        # Ensure safety blocklist matches PC layout
        pc_data = json.loads((ROOT / "config" / "ui_layout.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data["safety_hard_block_texts"]), set(pc_data["safety_hard_block_texts"]))

    def test_key_mapping(self):
        self.assertEqual(and_b.map_key_to_button("f"), and_b.BUTTON_BITS["a"])
        self.assertEqual(and_b.map_key_to_button("m"), and_b.BUTTON_BITS["view"])
        self.assertEqual(and_b.map_key_to_button("esc"), and_b.BUTTON_BITS["menu"])
        self.assertEqual(and_b.map_key_to_button("e"), and_b.BUTTON_BITS["rb"])
        self.assertEqual(and_b.map_key_to_button("r"), and_b.BUTTON_BITS["lb"])


class TestMockDaemonClient(unittest.TestCase):
    def test_rpc_roundtrip(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(1)

        received = []

        def _serve():
            conn, _ = srv.accept()
            with conn:
                received.append(conn.recv(1024).decode("utf-8").strip())
                conn.sendall((json.dumps({"ok": True, "res": "1280x720", "vd_id": 7}) + "\n").encode("utf-8"))
            srv.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        ok, res = and_b.is_daemon_alive(port=port)
        t.join(timeout=2)
        self.assertTrue(ok)
        self.assertEqual(received, ["status"])
        self.assertEqual(res["res"], "1280x720")


if __name__ == "__main__":
    unittest.main()
