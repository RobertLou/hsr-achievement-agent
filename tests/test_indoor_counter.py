"""No GUI or OCR dependencies required."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from ui_coords import parse_indoor_chest_counter  # noqa: E402


class TestIndoorCounter(unittest.TestCase):
    def test_room_headers(self):
        for fraction, expected in [("31/38", (31, 38)), ("20 ／ 35", (20, 35)),
                                   ("0/2", (0, 2)), ("38/38", (38, 38))]:
            with self.subTest(fraction=fraction):
                self.assertEqual(parse_indoor_chest_counter(
                    ["导航", "区域名称", fraction], ["1规则说明", "返回"]), expected)

    def test_require_map_controls(self):
        for header, controls in [
            (["导航", "12/38"], ["规则说明"]),
            (["导航", "12/38"], ["返回"]),
            (["区域名称", "12/38"], ["规则说明", "返回"]),
            (["导航", "区域名称"], ["规则说明", "返回", "136/300"]),
        ]:
            with self.subTest(header=header, controls=controls):
                self.assertIsNone(parse_indoor_chest_counter(header, controls))

    def test_reject_ambiguous_or_invalid_counts(self):
        for tokens in [["12/38", "2/2"], ["0/0"], ["39/38"], ["20", "35"], ["818"], []]:
            with self.subTest(tokens=tokens):
                self.assertIsNone(parse_indoor_chest_counter(
                    ["导航", *tokens], ["规则说明", "返回"]))
