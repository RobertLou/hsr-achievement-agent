#!/usr/bin/env python3
"""Android VirtualDisplay + UHID Xbox Gamepad backend via scrcpy-server v3.1.

Design:
  - Fixed VirtualDisplay resolution default: 1280x720/240 (stable on 6 GB RAM phones;
    never default to 2K to avoid OOM crashes in open world).
  - Video capture: background TCP reader caches SPS/PPS config + current GOP and
    decodes the latest frame on demand via ffmpeg (fast, bounded memory).
  - Gamepad input: rootless /dev/uhid Xbox Wireless Controller (045E:02FD) with
    11-byte HID report `<HBhhhh`. Guaranteed neutral reset & UHID_DESTROY on exit.
  - UI touch supplement: `adb -s <serial> shell input -d <vd_id> tap/swipe`
    (bypasses scrcpy mouse pointerId=0xFFFFFFFFFFFFFFFF ignored by HSR).
  - Local TCP RPC control server on 127.0.0.1:<cmd_port> (default 27190).

CLI usage:
  python3 scripts/backends/android_scrcpy.py daemon [--serial S] [--display 1280x720/240] [--jar P] [--no-launch]
  python3 scripts/backends/android_scrcpy.py status
  python3 scripts/backends/android_scrcpy.py snap [out.jpg]
  python3 scripts/backends/android_scrcpy.py tap <x> <y>
  python3 scripts/backends/android_scrcpy.py swipe <x1> <y1> <x2> <y2> <ms>
  python3 scripts/backends/android_scrcpy.py pad_btn <name_or_bit> [ms]
  python3 scripts/backends/android_scrcpy.py pad_stick <lx> <ly> <rx> <ry> <ms> [buttons]
  python3 scripts/backends/android_scrcpy.py stop
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent.parent
ROOT_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import config_loader  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ---------------------------------------------------------------------------
# Constants & UHID Xbox Gamepad protocol (verified on Android 13 / MIUI 14)
# ---------------------------------------------------------------------------
DEFAULT_DISPLAY_SPEC = "1280x720/240"
DEFAULT_SCRCPY_PORT = 27183
DEFAULT_CMD_PORT = 27190
DEFAULT_SCID = 0x1234567B
DEFAULT_GAME_ACTIVITY = "com.miHoYo.hkrpg/com.mihoyo.combosdk.ComboSDKActivity"
DEFAULT_GAME_PACKAGE = "com.miHoYo.hkrpg"
REMOTE_SERVER_JAR = "/data/local/tmp/scrcpy-server.jar"

UHID_TYPE_CREATE = 12
UHID_TYPE_INPUT = 13
UHID_TYPE_DESTROY = 14

GAMEPAD_ID = 1
GAMEPAD_VID = 0x045E
GAMEPAD_PID = 0x02FD
GAMEPAD_NAME = b"Xbox Wireless Controller"
HAT_NEUTRAL = 8

# Standard Xbox / HID Gamepad button bit positions
BUTTON_BITS: dict[str, int] = {
    "a": 0,
    "b": 1,
    "x": 2,
    "y": 3,
    "lb": 4,
    "rb": 5,
    "view": 6,
    "back": 6,
    "select": 6,
    "menu": 7,
    "start": 7,
    "ls": 8,
    "rs": 9,
    "l3": 8,
    "r3": 9,
    "guide": 10,
}

# Verified 11-byte HID report descriptor: 16 buttons + 4-bit hat + 4x int16 axes
GAMEPAD_REPORT_DESC = bytes([
    0x05, 0x01, 0x09, 0x05, 0xA1, 0x01,
    0x05, 0x09, 0x19, 0x01, 0x29, 0x10,
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x10, 0x81, 0x02,
    0x05, 0x01, 0x09, 0x39, 0x15, 0x00, 0x25, 0x07,
    0x35, 0x00, 0x46, 0x3B, 0x01, 0x65, 0x14,
    0x75, 0x04, 0x95, 0x01, 0x81, 0x42,
    0x75, 0x04, 0x95, 0x01, 0x81, 0x01,
    0x09, 0x30, 0x09, 0x31, 0x09, 0x32, 0x09, 0x35,
    0x16, 0x01, 0x80, 0x26, 0xFF, 0x7F,
    0x75, 0x10, 0x95, 0x04, 0x81, 0x02,
    0xC0,
])

CACHE_DIR = ROOT_DIR / "cache" / "android"
DEFAULT_LATEST_JPG = str(CACHE_DIR / "latest.jpg")
ANDROID_CAL_PATH = SCRIPT_DIR / "calibration.android.json"


# ---------------------------------------------------------------------------
# Pure-stdlib protocol & encoding helpers (100% offline testable)
# ---------------------------------------------------------------------------
def clamp_axis(val: int) -> int:
    return max(-32767, min(32767, int(val)))


def parse_button_mask(spec: str | int) -> int:
    """Parse button mask from int, bit index string, or '+'-joined names (e.g. 'a', 'rb+x')."""
    if isinstance(spec, int):
        return spec & 0xFFFF
    s = str(spec or "").strip().lower()
    if not s or s == "0" or s == "none":
        return 0
    if s.isdigit():
        return (1 << int(s)) & 0xFFFF
    mask = 0
    for part in s.split("+"):
        p = part.strip()
        if not p:
            continue
        if p.isdigit():
            mask |= (1 << int(p))
        elif p in BUTTON_BITS:
            mask |= (1 << BUTTON_BITS[p])
        else:
            raise ValueError(f"Unknown gamepad button: {p}")
    return mask & 0xFFFF


def pack_gamepad_report(
    buttons: int = 0,
    hat: int = HAT_NEUTRAL,
    lx: int = 0,
    ly: int = 0,
    rx: int = 0,
    ry: int = 0,
) -> bytes:
    """Pack 11-byte Xbox HID input report `<HBhhhh`."""
    hat_b = int(hat) & 0x0F
    return struct.pack(
        "<HBhhhh",
        int(buttons) & 0xFFFF,
        hat_b,
        clamp_axis(lx),
        clamp_axis(ly),
        clamp_axis(rx),
        clamp_axis(ry),
    )


def neutral_report() -> bytes:
    return pack_gamepad_report(buttons=0, hat=HAT_NEUTRAL, lx=0, ly=0, rx=0, ry=0)


def pack_uhid_create(
    gid: int = GAMEPAD_ID,
    vid: int = GAMEPAD_VID,
    pid: int = GAMEPAD_PID,
    name: bytes = GAMEPAD_NAME,
    report_desc: bytes = GAMEPAD_REPORT_DESC,
) -> bytes:
    """Build scrcpy v3.1 control message for UHID_CREATE (type 12)."""
    return (
        struct.pack(">BHHHB", UHID_TYPE_CREATE, gid, vid, pid, len(name))
        + name
        + struct.pack(">H", len(report_desc))
        + report_desc
    )


def pack_uhid_input(report: bytes, gid: int = GAMEPAD_ID) -> bytes:
    """Build scrcpy v3.1 control message for UHID_INPUT (type 13)."""
    return struct.pack(">BHH", UHID_TYPE_INPUT, gid, len(report)) + report


def pack_uhid_destroy(gid: int = GAMEPAD_ID) -> bytes:
    """Build scrcpy v3.1 control message for UHID_DESTROY (type 14)."""
    return struct.pack(">BH", UHID_TYPE_DESTROY, gid)


def parse_display_spec(spec: str) -> tuple[int, int, int]:
    """Parse '1280x720/240' -> (1280, 720, 240)."""
    m = re.fullmatch(r"\s*(\d+)x(\d+)/(\d+)\s*", str(spec or ""))
    if not m:
        raise ValueError(f"Invalid Android display spec '{spec}'; expected WxH/DPI (e.g. 1280x720/240)")
    w, h, dpi = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if w <= 0 or h <= 0 or dpi <= 0:
        raise ValueError(f"Display spec dimensions must be positive: {spec}")
    return w, h, dpi


def build_scrcpy_server_cmd(
    display_spec: str = DEFAULT_DISPLAY_SPEC,
    scid: int = DEFAULT_SCID,
    max_fps: int = 30,
    video_bit_rate: int = 3_000_000,
    remote_jar: str = REMOTE_SERVER_JAR,
) -> str:
    parse_display_spec(display_spec)
    return (
        f"CLASSPATH={remote_jar} app_process / com.genymobile.scrcpy.Server 3.1 "
        f"scid={scid:08x} log_level=info tunnel_forward=true audio=false control=true "
        f"send_frame_meta=true send_codec_meta=true send_device_meta=true send_dummy_byte=true "
        f"video_codec=h264 max_fps={int(max_fps)} video_bit_rate={int(video_bit_rate)} "
        f"video_codec_options=i-frame-interval=1 "
        f"new_display={display_spec} cleanup=false"
    )


def map_key_to_button(key_name: str) -> int | None:
    """Map legacy PC nav_ctrl key name to Android Xbox gamepad button bit."""
    k = str(key_name or "").strip().lower()
    mapping = {
        "f": BUTTON_BITS["a"],
        "a_btn": BUTTON_BITS["a"],
        "enter": BUTTON_BITS["a"],
        "return": BUTTON_BITS["a"],
        "space": BUTTON_BITS["a"],
        "esc": BUTTON_BITS["menu"],
        "escape": BUTTON_BITS["menu"],
        "b_btn": BUTTON_BITS["b"],
        "m": BUTTON_BITS["view"],
        "map": BUTTON_BITS["view"],
        "e": BUTTON_BITS["rb"],
        "r": BUTTON_BITS["lb"],
        "x_btn": BUTTON_BITS["x"],
        "y_btn": BUTTON_BITS["y"],
        "rb": BUTTON_BITS["rb"],
        "lb": BUTTON_BITS["lb"],
        "view": BUTTON_BITS["view"],
        "menu": BUTTON_BITS["menu"],
    }
    return mapping.get(k)


def load_android_calibration() -> dict[str, Any]:
    default = {
        "deg_per_sec_cw": 105.0,
        "deg_per_sec_ccw": 105.0,
        "deg_per_sec": 105.0,
        "right_stick_magnitude": 32000,
        "left_stick_magnitude": 32000,
        # Fallback turning channel when the right stick (rx) does not rotate the
        # camera (e.g. touch layout); gamepad mode can use right_stick directly.
        "left_stick_deg_per_sec": 58.9,
        "steer_mode": "left_stick",
        "min_turn_deg": 6.0,
        "turn_settle_ms": 120,
    }
    for p in (SCRIPT_DIR / "calibration.android.example.json", ANDROID_CAL_PATH):
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    default.update(data)
            except Exception:
                pass
    return default


def resolve_scrcpy_jar(explicit: str = "") -> str:
    candidates = [
        explicit,
        config_loader.get_android_scrcpy_jar(),
        str(CACHE_DIR / "scrcpy-server-v3.1.jar"),
        str(CACHE_DIR / "scrcpy-server.jar"),
        "/tmp/hsr_test/scrcpy-server-v3.1.jar",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return ""


def resolve_adb_serial(explicit: str = "") -> str:
    if explicit:
        return explicit
    cfg_s = config_loader.get_android_adb_serial()
    if cfg_s:
        return cfg_s
    # Auto-pick first online device if exactly one is connected
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=5)
        devs = []
        for line in (r.stdout or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                devs.append(parts[0])
        if len(devs) == 1:
            return devs[0]
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# RPC Client (used by observe.py, nav_ctrl.py, doctor.py, CLI subcommands)
# ---------------------------------------------------------------------------
def send_cmd(cmd: str, port: int | None = None, timeout: float = 15.0) -> dict[str, Any]:
    target_port = int(port or config_loader.get_android_cmd_port() or DEFAULT_CMD_PORT)
    with socket.create_connection(("127.0.0.1", target_port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall((cmd.strip() + "\n").encode("utf-8"))
        chunks: list[bytes] = []
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
    raw = b"".join(chunks).decode("utf-8", "replace").strip()
    if not raw:
        return {"ok": False, "error": "empty response from android_scrcpy daemon"}
    return json.loads(raw)


def is_daemon_alive(port: int | None = None) -> tuple[bool, dict[str, Any]]:
    try:
        res = send_cmd("status", port=port, timeout=2.5)
        return bool(res.get("ok")), res
    except Exception as e:
        return False, {"ok": False, "error": str(e)}


def capture_frame_path(out_path: str = DEFAULT_LATEST_JPG, port: int | None = None) -> dict[str, Any]:
    return send_cmd(f"snap {out_path}", port=port, timeout=10.0)


def capture_pil_image(out_path: str = DEFAULT_LATEST_JPG, port: int | None = None):
    from PIL import Image

    res = capture_frame_path(out_path=out_path, port=port)
    if not res.get("ok"):
        raise RuntimeError(f"android_scrcpy snap failed: {res.get('error')}")
    return Image.open(res["path"]).convert("RGB")


def tap(x: int, y: int, port: int | None = None) -> dict[str, Any]:
    return send_cmd(f"tap {int(x)} {int(y)}", port=port, timeout=10.0)


def swipe(x1: int, y1: int, x2: int, y2: int, ms: int = 400, port: int | None = None) -> dict[str, Any]:
    return send_cmd(f"swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}", port=port, timeout=max(10.0, ms / 1000.0 + 5.0))


def pad_btn(btn: str | int, ms: int = 120, port: int | None = None) -> dict[str, Any]:
    mask = parse_button_mask(btn)
    return send_cmd(f"pad_mask {mask} {int(ms)}", port=port, timeout=max(10.0, ms / 1000.0 + 5.0))


def pad_stick(lx: int, ly: int, rx: int, ry: int, ms: int, buttons: int = 0, port: int | None = None) -> dict[str, Any]:
    return send_cmd(
        f"pad_stick {clamp_axis(lx)} {clamp_axis(ly)} {clamp_axis(rx)} {clamp_axis(ry)} {int(ms)} {int(buttons) & 0xFFFF}",
        port=port,
        timeout=max(10.0, ms / 1000.0 + 5.0),
    )


def pad_set(lx: int = 0, ly: int = 0, rx: int = 0, ry: int = 0, buttons: int = 0, hat: int = HAT_NEUTRAL, port: int | None = None) -> dict[str, Any]:
    return send_cmd(
        f"pad_set {clamp_axis(lx)} {clamp_axis(ly)} {clamp_axis(rx)} {clamp_axis(ry)} {int(buttons) & 0xFFFF} {int(hat) & 0x0F}",
        port=port,
        timeout=5.0,
    )


def pad_reset(port: int | None = None) -> dict[str, Any]:
    return pad_set(0, 0, 0, 0, 0, HAT_NEUTRAL, port=port)


# ---------------------------------------------------------------------------
# Daemon Server (runs scrcpy-server v3.1 VirtualDisplay + UHID + H.264 cache)
# ---------------------------------------------------------------------------
def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError(f"Socket closed after {len(buf)}/{n} bytes")
        buf.extend(chunk)
    return bytes(buf)


def _adb(serial: str, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["adb", "-s", serial, *args], capture_output=True, text=True, check=check)


def run_daemon(
    serial: str,
    display_spec: str = DEFAULT_DISPLAY_SPEC,
    jar_path: str = "",
    scrcpy_port: int = DEFAULT_SCRCPY_PORT,
    cmd_port: int = DEFAULT_CMD_PORT,
    scid: int = DEFAULT_SCID,
    launch_game: bool = True,
    force_stop_on_exit: bool = True,
) -> int:
    parse_display_spec(display_spec)
    serial = resolve_adb_serial(serial)
    if not serial:
        print(json.dumps({"ok": False, "error": "No ADB device serial specified or uniquely connected"}), flush=True)
        return 1

    jar = resolve_scrcpy_jar(jar_path)
    if not jar:
        print(json.dumps({"ok": False, "error": "scrcpy-server.jar not found (set android_scrcpy_jar or place in cache/android/)"}), flush=True)
        return 1

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    socket_name = f"localabstract:scrcpy_{scid:08x}"

    print(f"[INIT] serial={serial} display={display_spec} jar={jar}", flush=True)
    _adb(serial, "push", jar, REMOTE_SERVER_JAR, check=True)
    _adb(serial, "forward", "--remove", f"tcp:{scrcpy_port}")
    _adb(serial, "forward", f"tcp:{scrcpy_port}", socket_name, check=True)

    server_cmd = build_scrcpy_server_cmd(display_spec=display_spec, scid=scid)
    proc = subprocess.Popen(
        ["adb", "-s", serial, "shell", server_cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    logs: list[str] = []

    def _log_reader() -> None:
        if proc.stdout is None:
            return
        for line in proc.stdout:
            s = line.rstrip()
            logs.append(s)
            print(f"[server] {s}", flush=True)

    threading.Thread(target=_log_reader, daemon=True).start()

    deadline = time.time() + 15.0
    while not any("Device:" in l for l in logs):
        if proc.poll() is not None:
            print(f"[ERROR] scrcpy-server exited early ({proc.returncode})", flush=True)
            return 1
        if time.time() > deadline:
            proc.terminate()
            print("[ERROR] timed out waiting for scrcpy-server Device line", flush=True)
            return 1
        time.sleep(0.1)
    time.sleep(0.6)

    video_sock = None
    for _ in range(40):
        try:
            video_sock = socket.create_connection(("127.0.0.1", scrcpy_port), timeout=2.0)
            break
        except Exception:
            time.sleep(0.2)
    if video_sock is None:
        proc.terminate()
        print("[ERROR] failed to connect video socket", flush=True)
        return 1

    time.sleep(0.2)
    ctrl_sock = socket.create_connection(("127.0.0.1", scrcpy_port), timeout=5.0)
    video_sock.settimeout(None)
    ctrl_sock.settimeout(5.0)
    ctrl_lock = threading.Lock()

    _ = _recv_exact(video_sock, 1)  # dummy byte
    dev_name = _recv_exact(video_sock, 64).split(b"\x00", 1)[0].decode("utf-8", "replace")
    codec_id = _recv_exact(video_sock, 4).decode("ascii", "replace")
    width, height = struct.unpack(">II", _recv_exact(video_sock, 8))

    time.sleep(0.5)
    disp_out = _adb(serial, "shell", "dumpsys display | grep -E 'mDisplayId='").stdout
    vd_ids = [int(x) for x in re.findall(r"mDisplayId=(\d+)", disp_out) if int(x) != 0]
    vd_id = vd_ids[-1] if vd_ids else None
    print(f"[READY] {width}x{height} vd_id={vd_id} dev={dev_name} codec={codec_id}", flush=True)

    # Register rootless UHID Xbox Wireless Controller
    with ctrl_lock:
        ctrl_sock.sendall(pack_uhid_create())
    print("[UHID] Xbox Wireless Controller (045E:02FD) registered.", flush=True)

    lock = threading.Lock()
    state: dict[str, Any] = {
        "frames": 0,
        "bytes": 0,
        "config": b"",
        "gop": bytearray(),
        "last_frame_ts": 0.0,
        "stop": False,
        "started_at": time.time(),
    }

    def _video_reader() -> None:
        while not state["stop"]:
            try:
                hdr = _recv_exact(video_sock, 12)
                pts_flags, pkt_len = struct.unpack(">QI", hdr)
                payload = _recv_exact(video_sock, pkt_len)
                is_cfg = bool(pts_flags & (1 << 63))
                is_key = bool(pts_flags & (1 << 62))
                with lock:
                    if is_cfg:
                        state["config"] = payload
                    else:
                        state["frames"] += 1
                        state["last_frame_ts"] = time.time()
                        if is_key:
                            state["gop"] = bytearray(payload)
                        else:
                            state["gop"].extend(payload)
                    state["bytes"] += pkt_len
            except Exception as e:
                if not state["stop"]:
                    print(f"[video_reader] {e}", flush=True)
                break

    threading.Thread(target=_video_reader, daemon=True).start()

    def _send_pad(buttons: int = 0, hat: int = HAT_NEUTRAL, lx: int = 0, ly: int = 0, rx: int = 0, ry: int = 0) -> None:
        report = pack_gamepad_report(buttons=buttons, hat=hat, lx=lx, ly=ly, rx=rx, ry=ry)
        with ctrl_lock:
            ctrl_sock.sendall(pack_uhid_input(report))

    def _save_snap(out_path: str = DEFAULT_LATEST_JPG) -> dict[str, Any]:
        gop_path = str(CACHE_DIR / "snap.h264")
        with lock:
            data = state["config"] + bytes(state["gop"])
            frames = state["frames"]
        if not data:
            return {"ok": False, "error": "no video frames received yet"}
        out_p = pathlib.Path(out_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(gop_path, "wb") as gf:
            gf.write(data)
        tmp_out = str(out_p) + ".tmp.jpg"
        r = subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", gop_path,
                "-strict", "unofficial",
                "-pix_fmt", "yuvj420p",
                "-q:v", "4", "-update", "1", tmp_out,
            ],
            capture_output=True,
            text=True,
        )
        if os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
            os.replace(tmp_out, str(out_p))
            return {
                "ok": True,
                "path": str(out_p),
                "size": os.path.getsize(str(out_p)),
                "frames": frames,
                "vd_id": vd_id,
                "res": f"{width}x{height}",
            }
        return {"ok": False, "error": (r.stderr or "ffmpeg decode failed").strip()}

    def _launch_hsr() -> None:
        if vd_id is None:
            return
        _adb(serial, "shell", f"am start --display {vd_id} -n {DEFAULT_GAME_ACTIVITY}")
        print(f"[HSR] launched on display {vd_id}", flush=True)

    if launch_game:
        _launch_hsr()

    def _handle_signal(_sig, _frame) -> None:
        state["stop"] = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", cmd_port))
    srv.listen(8)
    srv.settimeout(0.5)
    print(f"[CMD] listening on 127.0.0.1:{cmd_port}", flush=True)

    try:
        while not state["stop"]:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(10.0)
                raw = conn.recv(4096).decode("utf-8", "replace").strip()
                if not raw:
                    continue
                parts = raw.split()
                cmd = parts[0]
                try:
                    if cmd == "snap":
                        out = " ".join(parts[1:]) if len(parts) > 1 else DEFAULT_LATEST_JPG
                        res_obj = _save_snap(out)
                    elif cmd == "tap":
                        x, y = int(parts[1]), int(parts[2])
                        _adb(serial, "shell", f"input -d {vd_id} tap {x} {y}")
                        res_obj = {"ok": True, "tapped": [x, y], "vd_id": vd_id}
                    elif cmd == "swipe":
                        x1, y1, x2, y2, ms = map(int, parts[1:6])
                        _adb(serial, "shell", f"input -d {vd_id} swipe {x1} {y1} {x2} {y2} {ms}")
                        res_obj = {"ok": True, "swiped": [x1, y1, x2, y2, ms], "vd_id": vd_id}
                    elif cmd == "pad_btn":
                        mask = parse_button_mask(parts[1])
                        ms = int(parts[2]) if len(parts) > 2 else 120
                        try:
                            _send_pad(buttons=mask)
                            time.sleep(max(0, ms) / 1000.0)
                        finally:
                            _send_pad()
                        res_obj = {"ok": True, "mask": mask, "ms": ms}
                    elif cmd == "pad_mask":
                        mask = int(parts[1]) & 0xFFFF
                        ms = int(parts[2]) if len(parts) > 2 else 120
                        try:
                            _send_pad(buttons=mask)
                            time.sleep(max(0, ms) / 1000.0)
                        finally:
                            _send_pad()
                        res_obj = {"ok": True, "mask": mask, "ms": ms}
                    elif cmd == "pad_stick":
                        lx, ly, rx, ry, ms = map(int, parts[1:6])
                        btns = int(parts[6]) if len(parts) > 6 else 0
                        try:
                            _send_pad(buttons=btns, lx=lx, ly=ly, rx=rx, ry=ry)
                            time.sleep(max(0, ms) / 1000.0)
                        finally:
                            _send_pad()
                        res_obj = {"ok": True, "ms": ms}
                    elif cmd == "pad_set":
                        lx, ly, rx, ry = map(int, parts[1:5])
                        btns = int(parts[5]) if len(parts) > 5 else 0
                        hat = int(parts[6]) if len(parts) > 6 else HAT_NEUTRAL
                        _send_pad(buttons=btns, hat=hat, lx=lx, ly=ly, rx=rx, ry=ry)
                        res_obj = {"ok": True}
                    elif cmd == "launch":
                        _launch_hsr()
                        res_obj = {"ok": True, "vd_id": vd_id}
                    elif cmd == "status":
                        with lock:
                            res_obj = {
                                "ok": True,
                                "serial": serial,
                                "display_spec": display_spec,
                                "res": f"{width}x{height}",
                                "width": width,
                                "height": height,
                                "vd_id": vd_id,
                                "codec": codec_id,
                                "device_name": dev_name,
                                "frames": state["frames"],
                                "bytes": state["bytes"],
                                "uptime_s": round(time.time() - state["started_at"], 1),
                                "last_frame_age_s": round(time.time() - state["last_frame_ts"], 2) if state["last_frame_ts"] else None,
                            }
                    elif cmd == "stop":
                        res_obj = {"ok": True, "stopping": True}
                        state["stop"] = True
                    else:
                        res_obj = {"ok": False, "error": f"unknown cmd: {cmd}"}
                except Exception as e:
                    try:
                        _send_pad()
                    except Exception:
                        pass
                    res_obj = {"ok": False, "error": str(e)}
                conn.sendall((json.dumps(res_obj, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        srv.close()
        try:
            _send_pad()
            with ctrl_lock:
                ctrl_sock.sendall(pack_uhid_destroy())
        except Exception:
            pass
        try:
            ctrl_sock.close()
        except Exception:
            pass
        try:
            video_sock.close()
        except Exception:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        if force_stop_on_exit:
            _adb(serial, "shell", f"am force-stop {DEFAULT_GAME_PACKAGE}")
        _adb(serial, "forward", "--remove", f"tcp:{scrcpy_port}")
        print("[DONE] android_scrcpy daemon stopped cleanly.", flush=True)
    return 0


def run_calibrate(samples: int = 3, turn_ms: int = 600, mag: int = 32000, port: int | None = None) -> int:
    """Measure right-stick deg_per_sec (CW and CCW) using observe.py minimap heading/camera."""
    import observe as obs_mod

    def _angle_delta(a_from: float, a_to: float) -> float:
        return ((a_to - a_from + 540.0) % 360.0) - 180.0

    def _read_angle() -> tuple[float, str]:
        im = capture_pil_image(port=port)
        hdg, iou = obs_mod.detect_minimap_heading(im)
        cam, snr = obs_mod.detect_minimap_camera(im) if iou >= 0.45 else (-1.0, 0.0)
        if cam >= 0 and snr >= 4.0:
            return cam, "camera"
        if hdg >= 0 and iou >= 0.45:
            return hdg, "heading"
        raise RuntimeError(f"Minimap not detected (iou={iou}, snr={snr}); stand in open world before calibrating")

    cw_rates: list[float] = []
    ccw_rates: list[float] = []
    print(json.dumps({"phase": "calibrate_start", "samples": samples, "turn_ms": turn_ms, "mag": mag}), flush=True)

    for i in range(samples):
        for direction, sign, bucket in (("cw", 1, cw_rates), ("ccw", -1, ccw_rates)):
            a0, src0 = _read_angle()
            pad_stick(0, 0, sign * mag, 0, turn_ms, port=port)
            time.sleep(0.25)
            a1, src1 = _read_angle()
            delta = _angle_delta(a0, a1)
            # Filter wrap/noise where sign doesn't match or too small
            rate = abs(delta) / (turn_ms / 1000.0)
            print(json.dumps({
                "sample": i + 1, "dir": direction, "src": [src0, src1],
                "a0": round(a0, 1), "a1": round(a1, 1), "delta": round(delta, 1), "deg_per_sec": round(rate, 2),
            }), flush=True)
            if delta * sign > 10.0 and 20.0 <= rate <= 400.0:
                bucket.append(rate)
            time.sleep(0.2)

    if not cw_rates or not ccw_rates:
        print(json.dumps({"ok": False, "error": "Insufficient valid calibration samples", "cw": cw_rates, "ccw": ccw_rates}))
        return 1

    cw_avg = round(sum(cw_rates) / len(cw_rates), 2)
    ccw_avg = round(sum(ccw_rates) / len(ccw_rates), 2)
    avg = round((cw_avg + ccw_avg) / 2.0, 2)
    status_res = send_cmd("status", port=port, timeout=3.0)
    cal = {
        "deg_per_sec_cw": cw_avg,
        "deg_per_sec_ccw": ccw_avg,
        "deg_per_sec": avg,
        "right_stick_magnitude": mag,
        "left_stick_magnitude": 32000,
        "turn_settle_ms": 120,
        "display_spec": status_res.get("display_spec", DEFAULT_DISPLAY_SPEC),
        "samples_cw": [round(x, 2) for x in cw_rates],
        "samples_ccw": [round(x, 2) for x in ccw_rates],
    }
    ANDROID_CAL_PATH.write_text(json.dumps(cal, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "path": str(ANDROID_CAL_PATH), "calibration": cal}, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Android scrcpy VirtualDisplay + UHID Gamepad backend")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_daemon = sub.add_parser("daemon", help="Run scrcpy-server VirtualDisplay + UHID daemon")
    p_daemon.add_argument("--serial", default="", help="ADB device serial (default: config/env or auto)")
    p_daemon.add_argument("--display", default="", help="Display spec WxH/DPI (default: 1280x720/240)")
    p_daemon.add_argument("--jar", default="", help="Path to scrcpy-server-v3.1.jar")
    p_daemon.add_argument("--scrcpy-port", type=int, default=DEFAULT_SCRCPY_PORT)
    p_daemon.add_argument("--cmd-port", type=int, default=0)
    p_daemon.add_argument("--no-launch", action="store_true", help="Do not auto-launch HSR on virtual display")
    p_daemon.add_argument("--no-force-stop", action="store_true", help="Do not force-stop HSR on daemon exit")

    sub.add_parser("status", help="Query daemon status")
    sub.add_parser("stop", help="Stop daemon cleanly")
    sub.add_parser("launch", help="Launch HSR on the active virtual display")

    p_snap = sub.add_parser("snap", help="Save latest VirtualDisplay frame as JPEG")
    p_snap.add_argument("out", nargs="?", default=DEFAULT_LATEST_JPG)

    p_tap = sub.add_parser("tap", help="Tap virtual display via adb input -d")
    p_tap.add_argument("x", type=int)
    p_tap.add_argument("y", type=int)

    p_swipe = sub.add_parser("swipe", help="Swipe virtual display via adb input -d")
    p_swipe.add_argument("x1", type=int)
    p_swipe.add_argument("y1", type=int)
    p_swipe.add_argument("x2", type=int)
    p_swipe.add_argument("y2", type=int)
    p_swipe.add_argument("ms", type=int, nargs="?", default=400)

    p_btn = sub.add_parser("pad_btn", help="Press gamepad button (e.g. a, b, rb, lb, view, menu, or bit)")
    p_btn.add_argument("button")
    p_btn.add_argument("ms", type=int, nargs="?", default=120)

    p_stick = sub.add_parser("pad_stick", help="Move gamepad sticks for ms")
    p_stick.add_argument("lx", type=int)
    p_stick.add_argument("ly", type=int)
    p_stick.add_argument("rx", type=int)
    p_stick.add_argument("ry", type=int)
    p_stick.add_argument("ms", type=int)
    p_stick.add_argument("buttons", type=int, nargs="?", default=0)

    p_cal = sub.add_parser("calibrate", help="Calibrate right-stick deg_per_sec and save calibration.android.json")
    p_cal.add_argument("--samples", type=int, default=3)
    p_cal.add_argument("--turn-ms", type=int, default=600)
    p_cal.add_argument("--mag", type=int, default=32000)

    args = parser.parse_args()
    if args.cmd == "daemon":
        spec = args.display or config_loader.get_android_display_spec() or DEFAULT_DISPLAY_SPEC
        cport = args.cmd_port or config_loader.get_android_cmd_port() or DEFAULT_CMD_PORT
        return run_daemon(
            serial=args.serial,
            display_spec=spec,
            jar_path=args.jar,
            scrcpy_port=args.scrcpy_port,
            cmd_port=cport,
            launch_game=(not args.no_launch),
            force_stop_on_exit=(not args.no_force_stop),
        )
    if args.cmd == "status":
        print(json.dumps(send_cmd("status"), ensure_ascii=False))
        return 0
    if args.cmd == "stop":
        print(json.dumps(send_cmd("stop"), ensure_ascii=False))
        return 0
    if args.cmd == "launch":
        print(json.dumps(send_cmd("launch"), ensure_ascii=False))
        return 0
    if args.cmd == "snap":
        res = capture_frame_path(args.out)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.cmd == "tap":
        print(json.dumps(tap(args.x, args.y), ensure_ascii=False))
        return 0
    if args.cmd == "swipe":
        print(json.dumps(swipe(args.x1, args.y1, args.x2, args.y2, args.ms), ensure_ascii=False))
        return 0
    if args.cmd == "pad_btn":
        print(json.dumps(pad_btn(args.button, args.ms), ensure_ascii=False))
        return 0
    if args.cmd == "pad_stick":
        print(json.dumps(pad_stick(args.lx, args.ly, args.rx, args.ry, args.ms, args.buttons), ensure_ascii=False))
        return 0
    if args.cmd == "calibrate":
        return run_calibrate(samples=args.samples, turn_ms=args.turn_ms, mag=args.mag)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
