"""Offline unit tests for the pluggable teleport backends.

These lock in the Windows (`win32`) behaviour so the backend refactor cannot
silently regress it, and cover the new `android_scrcpy` adapter.
"""
from __future__ import annotations

import pathlib
import sys
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
TOOLS_DIR = SCRIPTS_DIR / "tools"
for p in (str(SCRIPTS_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import teleport as tp  # noqa: E402
    _HAS_CV_DEPS = True
except ModuleNotFoundError:
    tp = None  # type: ignore[assignment]
    _HAS_CV_DEPS = False


class _FakeGrabber:
    def __init__(self, w=2560, h=1440, x=0, y=0):
        self.w, self.h, self.x, self.y = w, h, x, y
        self.closed = False

    def grab(self):
        import numpy as np

        return np.zeros((self.h, self.w, 3), dtype=np.uint8)

    def close(self):
        self.closed = True


class _FakeNavCtrl:
    class NavError(RuntimeError):
        pass

    def __init__(self):
        self.calls: list[tuple] = []

    def ensure_can_control(self):
        self.calls.append(("ensure_can_control",))

    def key_hold(self, combo, hold_ms):
        self.calls.append(("key_hold", combo, hold_ms))

    def click_at(self, x, y, btn="left", hold_ms=60, ref_coords=True):
        self.calls.append(("click_at", x, y, btn, hold_ms, ref_coords))

    def drag_mouse(self, x1, y1, x2, y2, dur_ms=500, ref_coords=True):
        self.calls.append(("drag_mouse", x1, y1, x2, y2, dur_ms, ref_coords))

    def move_to(self, x, y, ref_coords=True):
        self.calls.append(("move_to", x, y, ref_coords))

    def scroll_wheel(self, delta):
        self.calls.append(("scroll_wheel", delta))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestWin32Backend(unittest.TestCase):
    """The Windows backend must behave exactly as before the refactor."""

    def setUp(self):
        self.nav = _FakeNavCtrl()
        self.grabber = _FakeGrabber()
        win_capture = types.ModuleType("win_capture")
        win_capture.FastScreenGrabber = mock.MagicMock(return_value=self.grabber)
        win_capture.is_hsr_foreground = mock.MagicMock(return_value=True)
        win_capture.get_foreground_title = mock.MagicMock(return_value="HSR")
        # The adapter imports nav_ctrl / win_capture lazily inside the methods,
        # so the fakes must stay installed for the whole test.
        self._patcher = mock.patch.dict(
            sys.modules, {"nav_ctrl": self.nav, "win_capture": win_capture}
        )
        self._patcher.start()
        self.backend = tp.Win32TeleportBackend()

    def tearDown(self):
        self._patcher.stop()

    def test_click_uses_window_offset_and_raw_coords(self):
        backend, nav, grabber = self.backend, self.nav, self.grabber
        backend.grabber.x, backend.grabber.y = 100, 50
        backend.click(400, 300, post_ms=0)
        # Historical behaviour: physical = grabber origin + click coords,
        # ref_coords=False, hold_ms=65.
        self.assertEqual(nav.calls[-1], ("click_at", 500, 350, "left", 65, False))

    def test_drag_uses_window_offset(self):
        backend, nav, grabber = self.backend, self.nav, self.grabber
        backend.grabber.x, backend.grabber.y = 100, 50
        backend.drag(10, 20, 30, 40, dur_ms=320, post_ms=0)
        self.assertEqual(nav.calls[-1], ("drag_mouse", 110, 70, 130, 90, 320, False))

    def test_key_hold_and_scroll(self):
        backend, nav, grabber = self.backend, self.nav, self.grabber
        backend.key("m", hold_ms=80, post_ms=0)
        self.assertEqual(nav.calls[-1], ("key_hold", "m", 80))
        backend.scroll_at(200, 100, 480, repeats=2, gap_ms=0, post_ms=0)
        self.assertIn(("move_to", 200, 100, False), nav.calls)
        self.assertEqual(nav.calls.count(("scroll_wheel", 480)), 2)
        # The foreground lock is re-checked before every wheel tick.
        self.assertEqual(nav.calls.count(("ensure_can_control",)), 2)

    def test_ensure_safe_is_forwarded(self):
        backend, nav, grabber = self.backend, self.nav, self.grabber
        backend.ensure_safe()
        self.assertIn(("ensure_can_control",), nav.calls)

    def test_screen_size_matches_grabber(self):
        backend, nav, grabber = self.backend, self.nav, self.grabber
        self.assertEqual(backend.screen_size(), (2560, 1440))

    def test_runner_scales_reference_coords(self):
        """`px()/py()` keep the 2560x1440 reference space."""
        backend, nav, grabber = self.backend, self.nav, self.grabber
        runner = tp.TeleportRunner(io=backend)
        self.assertEqual(runner.px(1280), 1280)
        self.assertEqual(runner.py(720), 720)
        self.assertEqual(runner.box(28, 42, 348, 362), (28, 42, 348, 362))

    def test_runner_uses_backend_capture(self):
        backend, nav, grabber = self.backend, self.nav, self.grabber
        runner = tp.TeleportRunner(io=backend)
        im = runner.grab_pil()
        self.assertEqual(im.size, (2560, 1440))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestAndroidBackend(unittest.TestCase):
    """The new `android_scrcpy` adapter."""

    def _make(self):
        and_b = types.SimpleNamespace(
            capture_pil_image=lambda: "IMG",
            tap=mock.MagicMock(),
            swipe=mock.MagicMock(),
            pad_btn=mock.MagicMock(),
            pad_reset=mock.MagicMock(),
        )
        return tp.AndroidTeleportBackend(and_b), and_b

    def test_screen_size_is_virtual_display(self):
        backend, and_b = self._make()
        self.assertEqual(backend.screen_size(), (1280, 720))

    def test_click_uses_tap(self):
        backend, and_b = self._make()
        backend.click(100, 200, post_ms=0)
        and_b.tap.assert_called_once_with(100, 200)

    def test_drag_uses_swipe(self):
        backend, and_b = self._make()
        backend.drag(1, 2, 3, 4, dur_ms=250, post_ms=0)
        and_b.swipe.assert_called_once_with(1, 2, 3, 4, 250)

    def test_open_map_taps_minimap_centre(self):
        backend, and_b = self._make()
        backend.open_map()
        and_b.tap.assert_called_once_with(*tp.AndroidTeleportBackend.MINIMAP_CENTER)

    def test_esc_maps_to_gamepad_b(self):
        backend, and_b = self._make()
        backend.key("esc", hold_ms=120, post_ms=0)
        and_b.pad_btn.assert_called_once_with("b", 120)

    def test_unsupported_key_raises(self):
        backend, and_b = self._make()
        with self.assertRaises(NotImplementedError):
            backend.key("f1", post_ms=0)

    def test_factory_rejects_unknown_backend(self):
        with self.assertRaises(ValueError):
            tp.make_backend("ps5")

    def test_factory_builds_android_backend(self):
        and_b = types.SimpleNamespace(
            capture_pil_image=lambda: "IMG", tap=mock.MagicMock(),
            swipe=mock.MagicMock(), pad_btn=mock.MagicMock(), pad_reset=mock.MagicMock(),
        )
        backend = tp.make_backend("android_scrcpy", and_b)
        self.assertIsInstance(backend, tp.AndroidTeleportBackend)


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestNearestAnchorEntryPoint(unittest.TestCase):
    """`teleport_to_nearest_anchor` must never raise."""

    def test_exception_is_reported_as_failure(self):
        with mock.patch.object(tp, "make_backend", side_effect=RuntimeError("boom")):
            res = tp.teleport_to_nearest_anchor(backend="android_scrcpy")
        self.assertFalse(res["ok"])
        self.assertIsNone(res["anchor"])
        self.assertIn("EXC:", res["reason"])

    def test_success_is_propagated(self):
        fake_runner = mock.MagicMock()
        fake_runner.teleport_to_nearest_anchor.return_value = {
            "ok": True, "anchor": "锚点A", "floor": "-1层",
        }
        fake_runner.__enter__ = mock.MagicMock(return_value=fake_runner)
        fake_runner.__exit__ = mock.MagicMock(return_value=False)
        with mock.patch.object(tp, "TeleportRunner", return_value=fake_runner):
            res = tp.teleport_to_nearest_anchor(backend="android_scrcpy", floor="-1层")
        self.assertTrue(res["ok"])
        self.assertEqual(res["anchor"], "锚点A")
        self.assertEqual(res["floor"], "-1层")


if __name__ == "__main__":
    unittest.main()
