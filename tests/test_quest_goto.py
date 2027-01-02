"""Unit tests for the quest-goto teleport flow and minimap camera stability.

Covers:
- floor-token parsing from OCR texts (basement vs. name-separator dash);
- floors_differ cross-floor comparison (target_floor: null honesty);
- stable_minimap_camera two-frame consistency (occlusion-jump guard);
- gold quest-diamond detection on the big map (synthetic + real frames when
  the main repo's calibration screenshots are available);
- read_right_panel 前往/停止追踪 buttons + cross-floor check (real frames).
"""
from __future__ import annotations

import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
TOOLS_DIR = SCRIPTS_DIR / "tools"
for p in (str(SCRIPTS_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import observe as obs_mod  # noqa: E402
    import teleport as tp  # noqa: E402
    _HAS_CV_DEPS = True
except ModuleNotFoundError:
    obs_mod = None  # type: ignore[assignment]
    tp = None  # type: ignore[assignment]
    _HAS_CV_DEPS = False

# Real calibration screenshots live only in the main repo's cache (never committed).
_CACHE_CANDIDATES = [
    ROOT / "cache" / "android",
]
CACHE_DIR = next((c for c in _CACHE_CANDIDATES if (c / "and_map_open.jpg").exists()), None)


def _make_canvas():
    import numpy as np
    from PIL import Image

    return np.full((720, 1280, 3), 235, dtype=np.uint8), Image


def _hsv_bgr(h, s, v):
    """Convert an OpenCV HSV triple to a BGR colour tuple (for synthetic frames)."""
    import cv2
    import numpy as np

    return tuple(int(x) for x in cv2.cvtColor(np.uint8([[[h, s, v]]]), cv2.COLOR_HSV2BGR)[0][0])


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestParseFloorFromTexts(unittest.TestCase):
    def test_plain_and_basement_floors(self):
        self.assertEqual(tp.parse_floor_from_texts(["1层"]), "1层")
        self.assertEqual(tp.parse_floor_from_texts(["3层"]), "3层")
        self.assertEqual(tp.parse_floor_from_texts(["-1层"]), "-1层")
        self.assertEqual(tp.parse_floor_from_texts(["-2层"]), "-2层")
        self.assertEqual(tp.parse_floor_from_texts(["B2层"]), "-2层")

    def test_name_separator_dash_is_not_basement(self):
        # Location titles concatenate name + floor with a dash: 纷争荒墟-1层 == 1层.
        self.assertEqual(tp.parse_floor_from_texts(["纷争荒墟-1层"]), "1层")
        self.assertEqual(tp.parse_floor_from_texts(["纷争荒墟-二层"]), "2层")

    def test_no_floor_token_returns_none(self):
        # Quest titles like「荒墟啊，可曾记旧日荣光」carry no floor -> target_floor: null.
        self.assertIsNone(tp.parse_floor_from_texts(["荒墟啊，可曾记旧日荣光", "前往左侧神殿"]))
        self.assertIsNone(tp.parse_floor_from_texts(["上层"]))
        self.assertIsNone(tp.parse_floor_from_texts(None))
        self.assertIsNone(tp.parse_floor_from_texts([""]))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestFloorsDiffer(unittest.TestCase):
    def test_different_floors(self):
        self.assertTrue(tp.floors_differ("-1层", "1层"))
        self.assertTrue(tp.floors_differ("1层", "2层"))

    def test_same_floor_and_missing_floor(self):
        self.assertFalse(tp.floors_differ("2层", "2层"))
        # Unreliable target (None) must NEVER count as a mismatch.
        self.assertFalse(tp.floors_differ("-1层", None))
        self.assertFalse(tp.floors_differ(None, "1层"))
        self.assertFalse(tp.floors_differ(None, None))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestStableMinimapCamera(unittest.TestCase):
    def test_two_agreeing_frames_are_accepted(self):
        seq = [(112.0, 9.0), (110.0, 9.0)]
        deg, snr = obs_mod.stable_minimap_camera(lambda: seq.pop(0))
        self.assertEqual((deg, snr), (110.0, 9.0))

    def test_wraparound_is_compared_circularly(self):
        seq = [(355.0, 8.0), (5.0, 8.0)]
        deg, _ = obs_mod.stable_minimap_camera(lambda: seq.pop(0))
        self.assertEqual(deg, 5.0)

    def test_single_frame_jump_is_rejected(self):
        # Mid-turn occlusion jump: 182 -> 31 -> 184 must yield "unreadable".
        seq = [(182.0, 9.0), (31.0, 9.0), (184.0, 9.0)]
        deg, snr = obs_mod.stable_minimap_camera(lambda: seq.pop(0))
        self.assertEqual((deg, snr), (-1.0, 0.0))

    def test_unreadable_first_frame_short_circuits(self):
        deg, snr = obs_mod.stable_minimap_camera(lambda: (-1.0, 0.0))
        self.assertEqual((deg, snr), (-1.0, 0.0))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestFindGoldQuestDiamond(unittest.TestCase):
    def _synthetic_map(self):
        """1280x720 canvas: gold diamond near the player + a decoy inside the minimap."""
        import cv2
        import numpy as np

        canvas = np.full((720, 1280, 3), 235, dtype=np.uint8)
        # Player arrow (blue) at native (460, 280).
        cv2.circle(canvas, (460, 280), 9, (255, 120, 40), -1)
        # Gold quest diamond at native (520, 310): HSV ~ H25 S200 V220.
        cv2.circle(canvas, (520, 310), 8, (60, 200, 220), -1)
        # Decoy gold blob inside the minimap box (scaled ROI (14,21)-(174,181)).
        cv2.circle(canvas, (90, 100), 10, (60, 200, 220), -1)
        return canvas

    def test_diamond_found_and_minimap_decoy_ignored(self):
        import cv2

        canvas = self._synthetic_map()
        runner = tp.TeleportRunner(offline_bgr=canvas)
        im = runner.grab_pil()
        player = runner.detect_player_marker(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
        self.assertIsNotNone(player)
        dia = runner.find_gold_quest_diamond(im, player_xy=player)
        self.assertTrue(dia["found"])
        # Must pick the diamond near the player, NOT the minimap decoy at (90,100).
        self.assertLess(abs(dia["x"] - 520), 12)
        self.assertLess(abs(dia["y"] - 310), 12)

    def test_no_diamond_reports_not_found(self):
        import numpy as np

        runner = tp.TeleportRunner(offline_bgr=np.full((720, 1280, 3), 235, dtype=np.uint8))
        dia = runner.find_gold_quest_diamond(runner.grab_pil(), player_xy=None)
        self.assertFalse(dia["found"])
        self.assertEqual(dia["reason"] if "reason" in dia else dia["x"], -1)


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestPlayerMarkerSolidity(unittest.TestCase):
    """detect_player_marker must pick the solid arrow, not the hollow anchor ring.

    Regression for the f1.jpg mis-detection: the 界域锚点 icon shares the blue/cyan
    hue band but is a hollow ring with a near-white centre, so the old compactness
    score (`area - 2*(bw+bh)`) preferred it over the smaller solid player arrow.
    """

    def test_solid_arrow_beats_hollow_anchor(self):
        import cv2
        import numpy as np

        canvas = np.full((720, 1280, 3), 235, dtype=np.uint8)
        # Large hollow anchor ring (big, compact -> would win the OLD score).
        cv2.circle(canvas, (200, 500), 13, _hsv_bgr(100, 140, 220), 4)
        # Smaller solid player arrow (saturated solid fill).
        cv2.circle(canvas, (400, 300), 6, _hsv_bgr(95, 230, 240), -1)

        runner = tp.TeleportRunner(offline_bgr=canvas)
        player = runner.detect_player_marker(canvas)
        self.assertIsNotNone(player)
        self.assertLess(abs(player[0] - 400), 8)
        self.assertLess(abs(player[1] - 300), 8)


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestGoldDiamondPanelExclusion(unittest.TestCase):
    """find_gold_quest_diamond must ignore gold blobs in the right submap-list panel."""

    def test_panel_chevron_never_beats_map_diamond(self):
        import cv2
        import numpy as np

        canvas = np.full((720, 1280, 3), 235, dtype=np.uint8)
        gold = _hsv_bgr(25, 200, 220)
        # True map diamond (far from player).
        cv2.circle(canvas, (200, 200), 8, gold, -1)
        # The panel itself: dark selected submap row reaching the right screen
        # edge (this is the signature _detect_submap_panel_left looks for), with
        # a gold row-indicator chevron inside it (near the player).
        cv2.rectangle(canvas, (870, 430), (1279, 470), (40, 40, 40), -1)
        cv2.circle(canvas, (890, 450), 8, gold, -1)

        runner = tp.TeleportRunner(offline_bgr=canvas)
        dia = runner.find_gold_quest_diamond(runner.grab_pil(), player_xy=(800, 400))
        self.assertTrue(dia["found"])
        self.assertLess(abs(dia["x"] - 200), 10)
        self.assertLess(abs(dia["y"] - 200), 10)

    def test_no_panel_signature_skips_exclusion(self):
        # Without any panel structure the detector must return None (no stale
        # fixed line), so map gold blobs stay eligible.
        import numpy as np

        canvas = np.full((720, 1280, 3), 235, dtype=np.uint8)
        runner = tp.TeleportRunner(offline_bgr=canvas)
        self.assertIsNone(runner._detect_submap_panel_left(runner.grab_pil()))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
@unittest.skipIf(CACHE_DIR is None, "real calibration screenshots not available")
class TestSubmapPanelDynamicEdge(unittest.TestCase):
    """Panel left-edge detection on real frames: the panel width varies with
    content (f1.jpg rows expanded ~866 @720p vs w14.jpg collapsed ~949), so the
    a fixed line (862) masked the real diamond when the panel was collapsed.
    """

    def test_w14_collapsed_panel_edge_and_diamond_found(self):
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "w14.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        im = runner.grab_pil()
        edge = runner._detect_submap_panel_left(im)
        self.assertIsNotNone(edge)
        self.assertLess(abs(edge - 949), 8)
        player = runner.detect_player_marker(bgr)
        cands = runner._find_gold_quest_candidates(im, player_xy=player)
        hit = [c for c in cands if abs(c["x"] - 880) <= 5 and abs(c["y"] - 126) <= 5]
        self.assertTrue(hit, f"w14 gold diamond (880,126) missing from candidates: {cands[:5]}")
        dia = runner.find_gold_quest_diamond(im, player_xy=player)
        self.assertTrue(dia["found"])
        self.assertLess(abs(dia["x"] - 880), 6)
        self.assertLess(abs(dia["y"] - 126), 6)

    def test_f1_expanded_panel_excludes_chevron(self):
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "f1.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        im = runner.grab_pil()
        edge = runner._detect_submap_panel_left(im)
        self.assertIsNotNone(edge)
        self.assertLess(abs(edge - 866), 8)
        player = runner.detect_player_marker(bgr)
        cands = runner._find_gold_quest_candidates(im, player_xy=player)
        # The panel's gold row-indicator at (897,452) must be excluded...
        leaked = [c for c in cands if abs(c["x"] - 897) <= 6 and abs(c["y"] - 452) <= 6]
        self.assertFalse(leaked, f"f1 panel chevron (897,452) leaked into candidates: {cands[:5]}")
        # ...while the true map diamond at (780,140) still wins.
        dia = runner.find_gold_quest_diamond(im, player_xy=player)
        self.assertTrue(dia["found"])
        self.assertLess(abs(dia["x"] - 780), 10)
        self.assertLess(abs(dia["y"] - 140), 10)

    def test_hud_frame_has_no_panel(self):
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "w12.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        self.assertIsNone(runner._detect_submap_panel_left(runner.grab_pil()))


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
@unittest.skipIf(CACHE_DIR is None, "real calibration screenshots not available")
class TestPlayerMarkerMinimapExclusion(unittest.TestCase):
    """On HUD frames the minimap's solid arrow (95,102)@720p used to win the
    compactness race (e.g. player_xy=[95,102]); the
    minimap_box region must be excluded from the blue-blob mask.
    """

    def test_hud_minimap_arrow_never_returned(self):
        import cv2

        for name in ("w12", "w13"):
            bgr = cv2.imread(str(CACHE_DIR / f"{name}.jpg"))
            runner = tp.TeleportRunner(offline_bgr=bgr)
            player = runner.detect_player_marker(bgr)
            if player is None:
                continue
            self.assertFalse(
                abs(player[0] - 95) <= 10 and abs(player[1] - 102) <= 10,
                f"{name}: minimap arrow (95,102) still returned as player marker",
            )

    def test_map_open_player_marker_unchanged(self):
        # On big-map frames the exclusion must not disturb the real marker.
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "f1.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        player = runner.detect_player_marker(bgr)
        self.assertIsNotNone(player)
        self.assertLess(abs(player[0] - 475), 10)
        self.assertLess(abs(player[1] - 353), 15)


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestEnsureMapOpenCanvasVerify(unittest.TestCase):
    """ensure_map_open must re-verify the map canvas before returning success:
    header OCR alone had false positives on HUD frames, and the
    quest-goto flow then ran detect_player_marker on the minimap arrow.
    """

    def _runner(self):
        import numpy as np
        from PIL import Image

        runner = tp.TeleportRunner(offline_bgr=np.full((720, 1280, 3), 235, dtype=np.uint8))
        frame = Image.fromarray(np.full((720, 1280, 3), 235, dtype=np.uint8))
        hdr = {"is_map": True, "is_starmap": False, "back_btn": None,
               "tl_texts": ["导航"], "tr_texts": [], "submap_guess": ""}
        return runner, frame, hdr

    def test_canvas_ok_returns_without_keypress(self):
        runner, frame, hdr = self._runner()
        with mock.patch.object(runner, "grab_pil", return_value=frame), \
             mock.patch.object(runner, "read_map_header", return_value=hdr), \
             mock.patch.object(runner, "_dismiss_map_popups"), \
             mock.patch.object(runner, "_map_canvas_open", return_value=True), \
             mock.patch.object(runner, "key") as key:
            out = runner.ensure_map_open()
        self.assertTrue(out["is_map"])
        key.assert_not_called()

    def test_canvas_fail_retries_then_succeeds(self):
        runner, frame, hdr = self._runner()
        with mock.patch.object(runner, "grab_pil", return_value=frame), \
             mock.patch.object(runner, "read_map_header", return_value=hdr), \
             mock.patch.object(runner, "_dismiss_map_popups"), \
             mock.patch.object(runner, "is_overworld", return_value=False), \
             mock.patch.object(runner, "_map_canvas_open", side_effect=[False, True]), \
             mock.patch.object(runner, "key") as key:
            out = runner.ensure_map_open()
        self.assertTrue(out["is_map"])
        # The failed canvas check must not silently pass: an esc recovery press happens.
        self.assertTrue(any("esc" in str(c.args[0]) for c in key.call_args_list))

    def test_canvas_never_ok_raises(self):
        runner, frame, hdr = self._runner()
        with mock.patch.object(runner, "grab_pil", return_value=frame), \
             mock.patch.object(runner, "read_map_header", return_value=hdr), \
             mock.patch.object(runner, "_dismiss_map_popups"), \
             mock.patch.object(runner, "is_overworld", return_value=False), \
             mock.patch.object(runner, "_map_canvas_open", return_value=False), \
             mock.patch.object(tp.time, "sleep"), \
             mock.patch.object(runner, "key"):
            with self.assertRaisesRegex(RuntimeError, "ERR:CANNOT_OPEN_MAP"):
                runner.ensure_map_open()

    def test_final_frame_recovers_after_map_animation(self):
        # Edge case: the last M press was still animating the map open;
        # the first final frame's header OCR read only '9' -> false
        # ERR:CANNOT_OPEN_MAP even though the map opened right after.
        # A second final frame ~800ms later must save the call.
        runner, frame, hdr = self._runner()
        not_map = {"is_map": False, "is_starmap": False, "back_btn": None,
                   "tl_texts": ["9"], "tr_texts": [], "submap_guess": ""}
        with mock.patch.object(runner, "grab_pil", return_value=frame), \
             mock.patch.object(runner, "read_map_header",
                               side_effect=[not_map] * 4 + [not_map, hdr]), \
             mock.patch.object(runner, "is_overworld", return_value=True), \
             mock.patch.object(runner, "_map_canvas_open", return_value=True), \
             mock.patch.object(tp.time, "sleep") as sleep_mock, \
             mock.patch.object(runner, "key") as key:
            out = runner.ensure_map_open()
        self.assertTrue(out["is_map"])
        # The loop pressed M repeatedly (map never matched during the loop)...
        self.assertTrue(all("m" in str(c.args[0]) for c in key.call_args_list))
        # ...and exactly one settle sleep separates the two final frames.
        sleep_mock.assert_called_once_with(0.8)

    def test_final_canvas_only_frame_recovers(self):
        # Header matches on both final frames but the canvas signature only
        # appears on the second one (map still sliding in).
        runner, frame, hdr = self._runner()
        with mock.patch.object(runner, "grab_pil", return_value=frame), \
             mock.patch.object(runner, "read_map_header", return_value=hdr), \
             mock.patch.object(runner, "_dismiss_map_popups"), \
             mock.patch.object(runner, "is_overworld", return_value=False), \
             mock.patch.object(runner, "_map_canvas_open",
                               side_effect=[False] * 4 + [False, True]), \
             mock.patch.object(tp.time, "sleep") as sleep_mock, \
             mock.patch.object(runner, "key"):
            out = runner.ensure_map_open()
        self.assertTrue(out["is_map"])
        sleep_mock.assert_called_once_with(0.8)


class _FakeTime:
    """Deterministic clock for polling tests: sleep advances both time() and monotonic()."""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def strftime(self, fmt):
        return "00:00:00"


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestQuestGotoRetry(unittest.TestCase):
    """teleport_via_quest_goto retries the next gold candidate on a wrong panel;
    an edge diamond that merely re-centers the view is re-clicked at its new
    position instead of pressing Esc (Esc with no panel open closes the map).
    """

    def _runner(self):
        import numpy as np

        return tp.TeleportRunner(offline_bgr=np.full((720, 1280, 3), 235, dtype=np.uint8))

    def test_retries_next_candidate_after_wrong_panel(self):
        cands = [
            {"x": 890, "y": 450, "area": 130, "dist": 90.0},
            {"x": 500, "y": 300, "area": 150, "dist": 150.0},
        ]
        wrong = {"titles": ["纷争荒墟"], "goto_btn": None, "stop_btn": None, "teleport_btn": None}
        good = {
            "titles": ["荒墟啊，可曾记旧日荣光"],
            "goto_btn": {"cx": 1177, "cy": 646},
            "goto_score": 0.9,
            "stop_btn": {"cx": 1027, "cy": 647},
            "teleport_btn": None,
        }
        esc_pressed = []
        clicks: list[tuple[int, int]] = []

        def read_side_effect(im):
            # Candidate 1 keeps opening the wrong panel no matter how long the
            # poll waits; after the Esc retry, candidate 2 shows the quest card.
            return good if esc_pressed else wrong

        def cands_side_effect(im, player_xy=None):
            # Initial detection returns both candidates; every re-detection
            # after a click still sees the same blob where we clicked (the
            # view did NOT re-center), so the loop falls through to Esc.
            if not clicks:
                return cands
            lx, ly = clicks[-1]
            return [{"x": lx, "y": ly, "area": 130, "dist": 0.0}]

        def click_side_effect(x, y, **kwargs):
            clicks.append((x, y))

        runner = self._runner()
        with mock.patch.object(tp, "time", _FakeTime()), \
             mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker", return_value=(100.0, 100.0)), \
             mock.patch.object(runner, "_find_gold_quest_candidates", side_effect=cands_side_effect), \
             mock.patch.object(runner, "click", side_effect=click_side_effect), \
             mock.patch.object(runner, "key", side_effect=lambda *a, **k: esc_pressed.append(True)) as key, \
             mock.patch.object(runner, "read_right_panel", side_effect=read_side_effect), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value=None), \
             mock.patch.object(runner, "wait_for_overworld_landing", return_value={"landed": True}):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)

        self.assertTrue(res["ok"])
        self.assertEqual(res["quest_xy"], [500, 300])
        # candidate 1 + candidate 2 + the 前往 button = 3 clicks.
        self.assertEqual(clicks, [(890, 450), (500, 300), (1177, 646)])
        key.assert_called_once_with("esc", hold_ms=80, post_ms=450)

    def test_edge_diamond_first_click_recenters_second_click_opens_card(self):
        """Edge-diamond case: a diamond near the map-canvas edge (880,126)
        only re-centers the view on first click — the diamond moves to
        (507,355) and no quest card opens; clicking the NEW position opens the
        card.  The old code pressed Esc on the poll timeout, which closed the
        whole map and failed the entire flow.
        """
        wrong = {"titles": ["星轨航图"], "goto_btn": None, "stop_btn": None, "teleport_btn": None}
        good = {
            "titles": ["荒墟啊，可曾记旧日荣光"],
            "goto_btn": {"cx": 1183, "cy": 647},
            "goto_score": 0.9,
            "stop_btn": {"cx": 1033, "cy": 648},
            "teleport_btn": None,
        }
        initial = [{"x": 880, "y": 126, "area": 150, "dist": 60.0}]
        moved = [{"x": 507, "y": 355, "area": 150, "dist": 10.0}]
        clicks: list[tuple[int, int]] = []
        runner = self._runner()

        def read_side_effect(im):
            # After the edge click the poll keeps seeing the stale submap list;
            # once the re-centered diamond has been clicked, the card is up.
            return good if len(clicks) >= 2 else wrong

        def cands_side_effect(im, player_xy=None):
            if not clicks:
                return initial
            return moved

        with mock.patch.object(tp, "time", _FakeTime()), \
             mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker", return_value=(100.0, 100.0)), \
             mock.patch.object(runner, "_find_gold_quest_candidates", side_effect=cands_side_effect), \
             mock.patch.object(runner, "click", side_effect=lambda x, y, **k: clicks.append((x, y))), \
             mock.patch.object(runner, "key") as key, \
             mock.patch.object(runner, "read_right_panel", side_effect=read_side_effect), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value=None), \
             mock.patch.object(runner, "wait_for_overworld_landing", return_value={"landed": True}):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)

        self.assertTrue(res["ok"])
        self.assertEqual(res["reason"], "OK")
        # The recorded quest position is the re-centered diamond's NEW spot.
        self.assertEqual(res["quest_xy"], [507, 355])
        self.assertEqual(clicks, [(880, 126), (507, 355), (1183, 647)])
        # No Esc anywhere: with no panel open it would have closed the map.
        key.assert_not_called()

    def test_reclick_budget_stops_ping_pong_at_four_clicks(self):
        """Worst case: every re-detection claims the diamond moved again (the
        moved check can never settle).  The ≤4-click budget must stop the
        ping-pong and end in an explicit failure instead of looping forever."""
        wrong = {"titles": [], "goto_btn": None, "stop_btn": None, "teleport_btn": None}
        edge = {"x": 880, "y": 126, "area": 150, "dist": 60.0}
        centre = {"x": 507, "y": 355, "area": 150, "dist": 10.0}
        calls = {"n": 0}
        runner = self._runner()

        def cands_side_effect(im, player_xy=None):
            calls["n"] += 1
            return [edge if calls["n"] % 2 else centre]

        with mock.patch.object(tp, "time", _FakeTime()), \
             mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker", return_value=(100.0, 100.0)), \
             mock.patch.object(runner, "_find_gold_quest_candidates", side_effect=cands_side_effect), \
             mock.patch.object(runner, "click") as click, \
             mock.patch.object(runner, "key") as key, \
             mock.patch.object(runner, "read_right_panel", return_value=wrong), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value=None), \
             mock.patch.object(runner, "wait_for_overworld_landing", return_value={"landed": True}):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)

        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "PANEL_NOT_QUEST")
        # Exactly 4 map clicks (the budget), then one Esc before giving up.
        self.assertEqual(click.call_count, 4)
        key.assert_called_once_with("esc", hold_ms=80, post_ms=450)

    def test_all_candidates_wrong_returns_failure(self):
        cands = [{"x": 890, "y": 450, "area": 130, "dist": 90.0}] * 3
        runner = self._runner()
        with mock.patch.object(tp, "time", _FakeTime()), \
             mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker", return_value=(100.0, 100.0)), \
             mock.patch.object(runner, "_find_gold_quest_candidates", return_value=cands), \
             mock.patch.object(runner, "click"), \
             mock.patch.object(runner, "key"), \
             mock.patch.object(
                 runner, "read_right_panel",
                 return_value={"titles": [], "goto_btn": None, "stop_btn": None, "teleport_btn": None},
             ):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)

        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "PANEL_NOT_QUEST")


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestQuestPanelPolling(unittest.TestCase):
    """_poll_quest_panel re-reads the right panel for <=2.5s after clicking the
    gold quest diamond: the submap-list -> quest-card switch can take >550ms on
    real devices (a single read saw the stale 星轨航图
    subdomain list -> false PANEL_NOT_QUEST -> the Esc retry closed the map).
    """

    WRONG = {
        "titles": ["星轨航图"], "is_anchor": False,
        "goto_btn": None, "goto_score": 0.0,
        "stop_btn": None, "stop_score": 0.0,
        "teleport_btn": None, "btn_texts": ["星轨航图"],
    }
    GOOD = dict(WRONG,
                titles=["荒墟啊，可曾记旧日荣光"],
                goto_btn={"cx": 1177, "cy": 646}, goto_score=0.9,
                stop_btn={"cx": 1027, "cy": 647}, stop_score=0.9,
                btn_texts=["前往", "停止追踪"])

    def _runner(self):
        import numpy as np

        return tp.TeleportRunner(offline_bgr=np.full((720, 1280, 3), 235, dtype=np.uint8))

    def test_poll_returns_quest_card_as_soon_as_goto_appears(self):
        runner = self._runner()
        panels = iter([dict(self.WRONG), self.GOOD])
        ft = _FakeTime()
        with mock.patch.object(tp, "time", ft), \
             mock.patch.object(runner, "grab_pil", return_value=object()), \
             mock.patch.object(runner, "read_right_panel", side_effect=lambda im: next(panels)):
            panel = runner._poll_quest_panel(max_s=2.5, interval_s=0.5)
        self.assertIsNotNone(panel.get("goto_btn"))
        self.assertEqual(panel["titles"], ["荒墟啊，可曾记旧日荣光"])
        # Exactly one 0.5s poll elapsed before the quest card appeared.
        self.assertEqual(ft.t, 1000.0 + 0.5)

    def test_poll_timeout_returns_stale_panel(self):
        runner = self._runner()
        reads = []
        ft = _FakeTime()
        with mock.patch.object(tp, "time", ft), \
             mock.patch.object(runner, "grab_pil", return_value=object()), \
             mock.patch.object(runner, "read_right_panel",
                               side_effect=lambda im: reads.append(1) or dict(self.WRONG)):
            panel = runner._poll_quest_panel(max_s=2.5, interval_s=0.5)
        self.assertIsNone(panel.get("goto_btn"))
        # Reads at t=0 .. 2.5s in 0.5s steps -> 6 reads, 5 sleeps.
        self.assertEqual(len(reads), 6)
        self.assertEqual(ft.t, 1000.0 + 2.5)

    def test_panel_switching_to_quest_card_during_poll_succeeds(self):
        # The automated-run failure mode: frame 1 right after the click still
        # shows the stale panel; the next poll frame shows the quest card.
        cands = [{"x": 880, "y": 125, "area": 150, "dist": 50.0}]
        runner = self._runner()
        reads = {"n": 0}

        def read_side_effect(im):
            reads["n"] += 1
            return dict(self.WRONG) if reads["n"] == 1 else self.GOOD

        with mock.patch.object(tp, "time", _FakeTime()), \
             mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker", return_value=(100.0, 100.0)), \
             mock.patch.object(runner, "_find_gold_quest_candidates", return_value=cands), \
             mock.patch.object(runner, "click"), \
             mock.patch.object(runner, "key") as key, \
             mock.patch.object(runner, "read_right_panel", side_effect=read_side_effect), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value=None), \
             mock.patch.object(runner, "wait_for_overworld_landing", return_value={"landed": True}):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)

        self.assertTrue(res["ok"])
        self.assertEqual(res["quest_xy"], [880, 125])
        # No Esc: the stale first frame was waited out, not treated as failure.
        key.assert_not_called()


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
@unittest.skipIf(CACHE_DIR is None, "real calibration screenshots not available")
class TestQuestGotoRealFrames(unittest.TestCase):
    """Offline validation against the real 720p frames captured on 悬锋城."""

    def test_map_open_floor_and_diamond(self):
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "and_map_open.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        im = runner.grab_pil()
        self.assertEqual(runner.detect_current_floor(im), "-1层")
        player = runner.detect_player_marker(bgr)
        self.assertIsNotNone(player)
        dia = runner.find_gold_quest_diamond(im, player_xy=player)
        self.assertTrue(dia["found"])
        self.assertLess(abs(dia["x"] - 559), 10)
        self.assertLess(abs(dia["y"] - 343), 12)
        # Quest title has no floor token -> target_floor must stay None.
        self.assertIsNone(tp.parse_floor_from_texts(["荒墟啊，可曾记旧日荣光"]))

    def test_right_panel_quest_buttons(self):
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "gold_clicked.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        panel = runner.read_right_panel(runner.grab_pil())
        goto = panel.get("goto_btn")
        self.assertIsNotNone(goto)
        self.assertLess(abs(goto["cx"] - 1177), 9)
        self.assertLess(abs(goto["cy"] - 646), 9)
        self.assertIsNotNone(panel.get("stop_btn"))
        # A quest panel must never offer the anchor-only 传送 button.
        self.assertIsNone(panel.get("teleport_btn"))

    def test_confirm_dialog_buttons(self):
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "qiwang.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        im = runner.grab_pil()
        items = runner.ocr_region(im, runner.box(*runner.CONFIRM_DIALOG_REF_BOX), scale=1.0)
        hit, hsc = runner.find_best_ocr(items, ["是否传送至附近"], threshold=0.70)
        self.assertIsNotNone(hit)
        self.assertGreater(hsc, 0.70)
        btn, _ = runner.find_best_ocr(items, ["确认", "传送"], threshold=0.72)
        self.assertIsNotNone(btn)
        self.assertEqual(btn["text"], "确认")
        self.assertLess(abs(btn["cx"] - 791), 9)
        self.assertLess(abs(btn["cy"] - 447), 9)

    def test_f1_player_arrow_not_anchor_icon(self):
        # f1.jpg regression: the 界域锚点 icon (~324,586) must NOT beat the arrow.
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "f1.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        player = runner.detect_player_marker(bgr)
        self.assertIsNotNone(player)
        self.assertLess(abs(player[0] - 475), 10)
        self.assertLess(abs(player[1] - 353), 15)

    def test_f1_diamond_not_panel_chevron(self):
        # f1.jpg regression: the right-panel chevron (~897,452) must NOT win over
        # the true map quest diamond (~780,140).
        import cv2

        bgr = cv2.imread(str(CACHE_DIR / "f1.jpg"))
        runner = tp.TeleportRunner(offline_bgr=bgr)
        im = runner.grab_pil()
        player = runner.detect_player_marker(bgr)
        dia = runner.find_gold_quest_diamond(im, player_xy=player)
        self.assertTrue(dia["found"])
        self.assertLess(abs(dia["x"] - 780), 10)
        self.assertLess(abs(dia["y"] - 140), 10)


@unittest.skipUnless(_HAS_CV_DEPS, "requires opencv/numpy/pillow")
class TestInPlaceLanding(unittest.TestCase):
    """A repeat teleport to the anchor the player already stands on moves the
    position <5 px and the landing window expires on an unchanged scene:
    that is success-in-place (OK_IN_PLACE), not LANDING_NOT_CONFIRMED
    (e.g. second quest-goto to the same anchor).
    """

    def _runner(self):
        import numpy as np

        return tp.TeleportRunner(offline_bgr=np.full((720, 1280, 3), 235, dtype=np.uint8))

    def _good_panel(self):
        return {
            "titles": ["荒墟啊，可曾记旧日荣光"],
            "goto_btn": {"cx": 1177, "cy": 646},
            "goto_score": 0.9,
            "stop_btn": {"cx": 1027, "cy": 647},
            "teleport_btn": None,
        }

    def test_quest_goto_hud_motion_below_5px_is_in_place_success(self):
        runner = self._runner()
        with mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker", return_value=(100.0, 100.0)), \
             mock.patch.object(runner, "_find_gold_quest_candidates", return_value=[
                 {"x": 507, "y": 355, "area": 150, "dist": 10.0},
             ]), \
             mock.patch.object(runner, "read_right_panel", return_value=self._good_panel()), \
             mock.patch.object(runner, "click"), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value={"cx": 792, "cy": 448}), \
             mock.patch.object(runner, "wait_for_overworld_landing",
                               return_value={"landed": False, "wait_s": 8.0, "saw_loading": True}), \
             mock.patch.object(runner, "read_map_header",
                               return_value={"is_map": False, "is_starmap": False}), \
             mock.patch.object(tp, "hud_minimap_motion_px", return_value=2.0):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["reason"], "OK_IN_PLACE")
        self.assertEqual(res["landing"]["in_place"], {"moved_px": 2.0, "how": "hud_minimap"})

    def test_quest_goto_map_player_below_5px_is_in_place_success(self):
        runner = self._runner()
        # 1st call: flow player marker; 2nd call: in-place re-detection (map open).
        with mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker",
                               side_effect=[(100.0, 100.0), (102.0, 101.0)]), \
             mock.patch.object(runner, "_find_gold_quest_candidates", return_value=[
                 {"x": 507, "y": 355, "area": 150, "dist": 10.0},
             ]), \
             mock.patch.object(runner, "read_right_panel", return_value=self._good_panel()), \
             mock.patch.object(runner, "click"), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value={"cx": 792, "cy": 448}), \
             mock.patch.object(runner, "wait_for_overworld_landing",
                               return_value={"landed": False, "wait_s": 8.0, "saw_loading": True}), \
             mock.patch.object(runner, "read_map_header",
                               return_value={"is_map": True, "is_starmap": False}):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["reason"], "OK_IN_PLACE")
        self.assertEqual(res["landing"]["in_place"]["how"], "map_player")

    def test_quest_goto_real_move_is_still_a_failure(self):
        runner = self._runner()
        with mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_player_marker",
                               side_effect=[(100.0, 100.0), (400.0, 400.0)]), \
             mock.patch.object(runner, "_find_gold_quest_candidates", return_value=[
                 {"x": 507, "y": 355, "area": 150, "dist": 10.0},
             ]), \
             mock.patch.object(runner, "read_right_panel", return_value=self._good_panel()), \
             mock.patch.object(runner, "click"), \
             mock.patch.object(runner, "_find_confirm_dialog", return_value={"cx": 792, "cy": 448}), \
             mock.patch.object(runner, "wait_for_overworld_landing",
                               return_value={"landed": False, "wait_s": 8.0, "saw_loading": True}), \
             mock.patch.object(runner, "read_map_header",
                               return_value={"is_map": True, "is_starmap": False}):
            res = runner.teleport_via_quest_goto(timeout_s=30.0)
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "LANDING_NOT_CONFIRMED")

    def test_nearest_anchor_in_place_landing_is_success(self):
        runner = self._runner()
        with mock.patch.object(runner, "ensure_map_open", return_value={"submap_guess": ""}), \
             mock.patch.object(runner, "detect_solid_white_anchors",
                               return_value=[{"x": 600, "y": 300}]), \
             mock.patch.object(runner, "detect_player_marker",
                               side_effect=[(100.0, 100.0), (101.0, 100.0)]), \
             mock.patch.object(runner, "click_and_inspect_candidate",
                               return_value={"panel": {
                                   "teleport_btn": {"cx": 2200, "cy": 1295},
                                   "titles": ["悬锋城·界域锚点"],
                                   "is_anchor": True,
                               }}), \
             mock.patch.object(runner, "click"), \
             mock.patch.object(runner, "wait_for_overworld_landing",
                               return_value={"landed": False, "wait_s": 16.0, "saw_loading": True}), \
             mock.patch.object(runner, "read_map_header",
                               return_value={"is_map": True, "is_starmap": False}):
            res = runner.teleport_to_nearest_anchor(timeout_s=40.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["reason"], "OK_IN_PLACE")
        self.assertEqual(res["anchor"], "悬锋城·界域锚点")


if __name__ == "__main__":
    unittest.main()
