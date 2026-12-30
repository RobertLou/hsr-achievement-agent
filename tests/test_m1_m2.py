"""Offline unit tests for M1 & M2 productization primitives (zero game dependency)."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import config_loader  # noqa: E402
import ui_coords  # noqa: E402


class TestUiCoordsAndSafety(unittest.TestCase):
    def test_ref_to_screen_1440p_identity(self):
        rect = (0, 0, 2560, 1440)
        self.assertEqual(ui_coords.ref_to_screen(1280, 720, rect), (1280, 720))
        self.assertEqual(ui_coords.ref_to_screen(2150, 295, rect), (2150, 295))

    def test_ref_to_screen_1080p_and_windowed(self):
        # 1920x1080 fullscreen (0.75x scale)
        self.assertEqual(ui_coords.ref_to_screen(1280, 720, (0, 0, 1920, 1080)), (960, 540))
        # 1920x1080 windowed at offset (320, 180)
        self.assertEqual(ui_coords.ref_to_screen(1280, 720, (320, 180, 1920, 1080)), (1280, 720))
        # 4K fullscreen (1.5x scale)
        self.assertEqual(ui_coords.ref_to_screen(1280, 720, (0, 0, 3840, 2160)), (1920, 1080))

    def test_client_ref_roundtrip(self):
        cx, cy = ui_coords.ref_to_client(2170, 1295, 1920, 1080)
        rx, ry = ui_coords.client_to_ref(cx, cy, 1920, 1080)
        self.assertLessEqual(abs(rx - 2170), 2)
        self.assertLessEqual(abs(ry - 1295), 2)

    def test_aspect_ratio_check(self):
        self.assertTrue(ui_coords.check_aspect_16_9(1920, 1080)[0])
        self.assertTrue(ui_coords.check_aspect_16_9(2560, 1440)[0])
        self.assertTrue(ui_coords.check_aspect_16_9(3840, 2160)[0])
        self.assertFalse(ui_coords.check_aspect_16_9(2560, 1600)[0])
        self.assertFalse(ui_coords.check_aspect_16_9(3440, 1440)[0])

    def test_hard_safety_blocklist(self):
        for dangerous in ("一键领取", "领取沉浸奖励", "使用燃料", "跃迁10次", "遗器分解", "消耗星琼"):
            blocked, term = ui_coords.is_blocked_text(dangerous, ["领取", "确认", "使用"])
            self.assertTrue(blocked, f"Expected `{dangerous}` to be blocked")
            self.assertIsNotNone(term)

        for safe in ("确认移动", "普通战利品", "进入位面", "传送"):
            blocked, _ = ui_coords.is_blocked_text(safe, ["确认", "战利品", "传送"])
            self.assertFalse(blocked, f"Expected `{safe}` to be allowed")

    def test_ui_layout_loaded(self):
        pt = ui_coords.get_ui_point("map_teleport_btn")
        self.assertEqual(len(pt), 2)
        roi = ui_coords.get_ui_roi("minimap_box")
        self.assertEqual(len(roi), 4)


class TestProfileFallback(unittest.TestCase):
    def test_chest_finder_mode_priority(self):
        self.assertEqual(
            config_loader.get_chest_finder_mode({"owned_helpers": {"the_herta": True, "topaz": True}}),
            "herta_radar",
        )
        self.assertEqual(
            config_loader.get_chest_finder_mode({"owned_helpers": {"the_herta": False, "topaz": True}}),
            "topaz_numby",
        )
        self.assertEqual(
            config_loader.get_chest_finder_mode({"owned_helpers": {"the_herta": False, "topaz": False}}),
            "gadget_or_guide",
        )
        self.assertEqual(
            config_loader.get_chest_finder_mode(
                {"chest_finder_preference": "gadget_or_guide", "owned_helpers": {"the_herta": True}}
            ),
            "gadget_or_guide",
        )


class TestThirdPartyAchievementImport(unittest.TestCase):
    def _run_import(self, payload: dict) -> dict:
        with tempfile.TemporaryDirectory() as td:
            in_json = pathlib.Path(td) / "export.json"
            out_dir = pathlib.Path(td) / "out"
            in_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [
                    "node",
                    str(SCRIPTS_DIR / "sync_achievements.mjs"),
                    "--from-json",
                    str(in_json),
                    "--out-dir",
                    str(out_dir),
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            return json.loads(proc.stdout)

    def test_uiaf_status_numeric_format(self):
        res = self._run_import(
            {
                "info": {"export_app": "cocogoat"},
                "list": [
                    {"id": 4053035, "status": 2, "timestamp": 1700000000},
                    {"id": 4045802, "status": 0},
                ],
            }
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["finished"], 1)
        self.assertEqual(res["remaining"], 1)
        self.assertEqual(res["matched_in_guides"], 1)

    def test_finished_id_list_format(self):
        res = self._run_import({"finished": [4053035, 4045802]})
        self.assertTrue(res["ok"])
        self.assertEqual(res["finished"], 2)
        self.assertGreater(res["matched_in_guides"], 100)

    def test_id_bool_map_format(self):
        res = self._run_import({"achievements": {"4053035": True, "4045802": False}})
        self.assertTrue(res["ok"])
        self.assertEqual(res["finished"], 1)
        self.assertGreater(res["matched_in_guides"], 100)


class TestLiveRegressionFixes(unittest.TestCase):
    def test_teleport_ordinal_suffix_no_collision(self):
        sys.path.insert(0, str(SCRIPTS_DIR / "tools"))
        import teleport as tp

        self.assertEqual(tp.text_match_score("阴寒狱·其一", "阴寒狱·其一"), 1.0)
        self.assertLess(tp.text_match_score("阴寒狱·其二", "阴寒狱·其一"), 0.5)
        self.assertLess(tp.text_match_score("2层", "1层"), 0.5)

    def test_chest_counter_overlap_repair(self):
        sys.path.insert(0, str(SCRIPTS_DIR / "tools"))
        import chest_hunter as ch

        self.assertEqual(ch._parse_counter_tokens(["26 / 2", "26"]), (26, 26))
        self.assertEqual(ch._parse_counter_tokens(["32/3", "32"]), (32, 32))
        self.assertEqual(ch._parse_counter_tokens(["23 /", "23"]), (23, 23))
        self.assertEqual(ch._parse_counter_tokens(["818"]), (8, 8))
        self.assertEqual(ch._parse_counter_tokens(["31", "31"]), (31, 31))


if __name__ == "__main__":
    unittest.main()
