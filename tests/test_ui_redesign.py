"""
test_ui_redesign.py - Unit tests for redesigned UI modules, X-style feed persistence,
audit logs, responsive layout builders, and preserved GIS map engines.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src import map_pins_service  # noqa: E402
from src.booking.doctor_auth import PREDEFINED_DOCTORS  # noqa: E402


class TestUIRedesignAndXFeed(unittest.TestCase):
    def test_x_feed_votes_replies_bulk_and_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pins_file = tmp_path / "map_pins.json"
            actions_file = tmp_path / "cluster_actions.json"
            audit_file = tmp_path / "hcdc_audit_logs.json"
            offline_mongo = SimpleNamespace(is_connected=False, db=None)

            with patch.object(map_pins_service, "LOCAL_PINS_FILE", pins_file), \
                 patch.object(map_pins_service, "CLUSTER_ACTIONS_FILE", actions_file), \
                 patch.object(map_pins_service, "AUDIT_LOGS_FILE", audit_file), \
                 patch.object(map_pins_service, "mongo_data_service", offline_mongo):

                p1 = map_pins_service.add_pin(
                    lat=10.78,
                    lon=106.70,
                    area_name="Bình Thạnh",
                    author="Cư dân A",
                    category="🦟 Điểm nước đọng / lăng quăng",
                    comment="Có nhiều muỗi gần rạch",
                )
                self.assertEqual(p1["upvotes"], 0)
                self.assertEqual(p1["replies"], [])

                self.assertTrue(map_pins_service.vote_pin(p1["id"], delta_up=2, delta_down=1))
                rep = map_pins_service.add_pin_reply(p1["id"], "Hàng xóm B", "Đã xác nhận đúng!", is_hcdc=False)
                self.assertIsNotNone(rep)
                self.assertTrue(map_pins_service.vote_pin_reply(p1["id"], rep["id"], delta=3))

                loaded = map_pins_service.load_pins()
                self.assertEqual(loaded[0]["upvotes"], 2)
                self.assertEqual(loaded[0]["downvotes"], 1)
                self.assertEqual(loaded[0]["replies"][0]["upvotes"], 3)

                cnt = map_pins_service.bulk_update_pins(
                    [p1["id"]],
                    status="verified",
                    assigned_team="Đội Y tế Dự phòng Q. Bình Thạnh",
                    updated_by="BS. Nguyễn Văn A",
                )
                self.assertEqual(cnt, 1)
                loaded_after = map_pins_service.load_pins()
                self.assertEqual(loaded_after[0]["status"], "verified")
                self.assertGreaterEqual(len(loaded_after[0]["history"]), 1)

                logs = map_pins_service.load_audit_logs(limit=10)
                self.assertGreaterEqual(len(logs), 1)

                del_cnt = map_pins_service.bulk_update_pins([p1["id"]], delete=True, updated_by="BS. Nguyễn Văn A")
                self.assertEqual(del_cnt, 1)
                self.assertEqual(len(map_pins_service.load_pins()), 0)

    def test_predefined_doctors_list_format(self):
        self.assertIsInstance(PREDEFINED_DOCTORS, list)
        self.assertGreaterEqual(len(PREDEFINED_DOCTORS), 4)
        for d in PREDEFINED_DOCTORS:
            self.assertIn("username", d)
            self.assertIn("full_name", d)

    def test_map_components_and_theme_config_intact(self):
        arcgis_html = _ROOT / "src" / "arcgis_component" / "index.html"
        osm_html = _ROOT / "src" / "map_component" / "index.html"
        theme_json = _ROOT / "src" / "assets" / "theme.json"
        self.assertTrue(arcgis_html.exists())
        self.assertTrue(osm_html.exists())
        cfg = json.loads(theme_json.read_text(encoding="utf-8"))
        self.assertEqual(cfg.get("default_mode"), "day")
        self.assertEqual(cfg.get("default_accent"), "teal")
        self.assertEqual(cfg.get("default_effects"), "off")

    def test_ui_modules_importable(self):
        import kaf_layout  # noqa: F401
        import ui_theme  # noqa: F401
        import ui_redesign_components  # noqa: F401
        import ui_map_section  # noqa: F401
        import ui_forecast_section  # noqa: F401
        import ui_gemini_chat  # noqa: F401
        import ui_hcdc_portal  # noqa: F401

        dash_text = (_ROOT / "src" / "dashboard.py").read_text(encoding="utf-8")
        self.assertIn("def _render_main_interactive_map(", dash_text)
        self.assertIn("map_scrollable_toolbar", (_ROOT / "src" / "ui_map_section.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
