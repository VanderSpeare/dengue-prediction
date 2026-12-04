import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from src import gis_metrics, paths, weather_multisource_service  # noqa: E402
from src.gis_mapper import normalize_hcmc_district_name  # noqa: E402


def _feat(ward, district, split=True, lat=10.8, lon=106.7):
    key = f"{ward} - {district}" if split else district
    return {
        "type": "Feature",
        "properties": {
            "ward": ward,
            "district": district,
            "adm1_name1": key,
            "is_ward_split": split,
            "center_lat": lat,
            "center_lon": lon,
        },
        "geometry": None,
    }


class TestGisMetrics(unittest.TestCase):
    def test_shift_ym(self):
        self.assertEqual(gis_metrics.shift_ym(2025, 1, -1), (2024, 12))
        self.assertEqual(gis_metrics.shift_ym(2025, 12, 1), (2026, 1))
        self.assertEqual(gis_metrics.shift_ym(2025, 6, 0), (2025, 6))

    def test_aedes_score_bounds_and_ordering(self):
        best = gis_metrics.aedes_score(28.0, 85.0, 300.0)
        dry_cool = gis_metrics.aedes_score(18.0, 50.0, 0.0)
        self.assertEqual(best, 100.0)
        self.assertEqual(dry_cool, 0.0)
        self.assertGreater(gis_metrics.aedes_score(28, 80, 150), gis_metrics.aedes_score(28, 65, 20))
        self.assertGreater(gis_metrics.aedes_score(28, 80, 150), gis_metrics.aedes_score(36, 80, 150))
        self.assertLessEqual(gis_metrics.aedes_score(None, None, None), 100.0)

    def test_ward_case_maps_match_split_keys_and_unknown(self):
        feats = [
            _feat("Phường A", "Quận 1", lat=10.77, lon=106.70),
            _feat("Phường B", "Quận 1", lat=10.78, lon=106.71),
            _feat("Quận 7", "Quận 7", split=False, lat=10.73, lon=106.73),
        ]
        rows = [
            {"ward": "Phường A", "district": "Quận 1", "cases": 4},
            {"ward": "Chưa rõ", "district": "Quận 1", "cases": 28},
            {"ward": "Phường Cũ", "district": "Quận 1", "cases": 3},  # tên không có trong GeoJSON
            {"ward": "Phường 1", "district": "Quận 7", "cases": 5},
            {"ward": "Chưa rõ", "district": "Quận 7", "cases": 2},
        ]
        cases, unmatched, centers = gis_metrics.build_ward_case_maps(rows, feats, normalize_hcmc_district_name)
        self.assertEqual(cases["Phường A - Quận 1"], 4)
        self.assertNotIn("Phường B - Quận 1", cases)
        self.assertEqual(unmatched["Quận 1"], 31)  # 28 chưa rõ + 3 không khớp
        # Quận 7 chỉ có 1 đa giác -> gán toàn bộ ca, không còn là "chưa rõ"
        self.assertEqual(cases["Quận 7"], 7)
        self.assertNotIn("Quận 7", unmatched)
        self.assertIn("Quận 1", centers)

    def test_seasonal_tide_factor(self):
        self.assertGreater(gis_metrics.seasonal_tide_factor(10), gis_metrics.seasonal_tide_factor(4))
        self.assertGreaterEqual(gis_metrics.seasonal_tide_factor(11), 0.9)
        self.assertLessEqual(gis_metrics.seasonal_tide_factor(4), 0.45)

    def test_compute_flood_zone_status(self):
        tide_zone = {"cause": "tide", "rain_threshold_mm": 35, "elevation_m": 0.7}
        rain_zone = {"cause": "rain", "rain_threshold_mm": 50, "elevation_m": 1.3}
        wet_tide = gis_metrics.compute_flood_zone_status(tide_zone, rain_mm=280.0, max_daily_rain_mm=70.0, month=10, heavy_rain_days=6)
        dry_tide = gis_metrics.compute_flood_zone_status(tide_zone, rain_mm=15.0, max_daily_rain_mm=8.0, month=4, heavy_rain_days=0)
        self.assertGreater(wet_tide["flood_score"], dry_tide["flood_score"])
        self.assertEqual(wet_tide["status_key"], "severe")
        self.assertEqual(wet_tide["status_label"], "Ngập nặng")
        self.assertGreater(wet_tide["est_depth_cm"], 25)

        heavy_rain = gis_metrics.compute_flood_zone_status(rain_zone, rain_mm=320.0, max_daily_rain_mm=85.0, month=9, heavy_rain_days=7)
        light_rain = gis_metrics.compute_flood_zone_status(rain_zone, rain_mm=10.0, max_daily_rain_mm=5.0, month=3, heavy_rain_days=0)
        self.assertGreater(heavy_rain["flood_score"], light_rain["flood_score"])
        self.assertIn(light_rain["status_key"], ("low", "moderate"))

    def test_idw_interpolate_and_province_flood_score(self):
        stations = [
            {"lat": 10.77, "lon": 106.70, "rain_mm": 200.0},
            {"lat": 10.97, "lon": 106.70, "rain_mm": 100.0},
        ]
        self.assertEqual(gis_metrics.idw_interpolate(10.77, 106.70, stations, "rain_mm"), 200.0)
        mid = gis_metrics.idw_interpolate(10.87, 106.70, stations, "rain_mm")
        self.assertIsNotNone(mid)
        self.assertAlmostEqual(mid, 150.0, places=1)

        s_wet = gis_metrics.province_flood_score("TP. Hồ Chí Minh", 340.0, 80.0, 10)
        s_dry = gis_metrics.province_flood_score("TP. Hồ Chí Minh", 20.0, 8.0, 3)
        self.assertGreater(s_wet, s_dry)
        self.assertTrue(4.0 <= s_dry <= s_wet <= 100.0)

    def test_flood_geojson_and_multisource_data(self):
        self.assertTrue(paths.HCMC_FLOOD_ZONES_GEOJSON.exists())
        gj = json.loads(paths.HCMC_FLOOD_ZONES_GEOJSON.read_text(encoding="utf-8"))
        feats = gj.get("features", [])
        self.assertEqual(len(feats), 20)
        for f in feats:
            ring = f["geometry"]["coordinates"][0]
            self.assertEqual(ring[0], ring[-1], f"Unclosed polygon for {f['properties'].get('zone_id')}")

        self.assertTrue(paths.HCMC_STATION_RAIN_CSV.exists())
        self.assertTrue(paths.VN_RAIN_MULTISOURCE_CSV.exists())
        rf = weather_multisource_service.get_station_rain_for_month(2025, 10, lag=0, scope="hcmc")
        self.assertEqual(len(rf["stations"]), 28)
        self.assertGreater(rf["max_rain"], rf["min_rain"])

        fz = weather_multisource_service.load_hcmc_flood_zones_enriched(2025, 10, lag=0, district_cases={"Bình Thạnh": 60})
        self.assertEqual(len(fz["features"]), 20)
        bt_zones = [x for x in fz["features"] if x["properties"].get("district") == "Bình Thạnh"]
        self.assertTrue(bt_zones)
        self.assertEqual(bt_zones[0]["properties"]["district_cases"], 60)


class TestArcGISComponentV2(unittest.TestCase):
    def setUp(self):
        self.html = (paths.SRC_DIR / "arcgis_component" / "index.html").read_text(encoding="utf-8")

    def test_new_analysis_features_present(self):
        for token in (
            "esri/widgets/Swipe",
            "esri/layers/MediaLayer",
            "RAIN_ISOHYET_RAMP",
            "buildRainContourMediaLayer",
            "renderFloodZonesLayer",
            "flood-zone-panel",
            "rain-colorbar",
            "floodSwipeLayer",
            "class-breaks",
            "arc-inspector",
            "handleViewClick",
            "unknown_ward_badges",
            "args.arcgis_config",
            "polygon-3d",
        ):
            self.assertIn(token, self.html)

    def test_arcgis_has_no_pin_creation(self):
        self.assertNotIn('id="pin-overlay-card"', self.html)
        self.assertNotIn('id="arcgis-layer-bar"', self.html)

    def test_streamlit_ui_wires_config(self):
        ui_src = (paths.SRC_DIR / "ui_map_section.py").read_text(encoding="utf-8")
        dash_src = (paths.SRC_DIR / "dashboard.py").read_text(encoding="utf-8")
        self.assertIn("arcgis_config", ui_src)
        self.assertIn("arc_ref_flood", ui_src)
        self.assertIn("arc_ref_rain_stations", ui_src)
        self.assertIn("arcgis_config", dash_src)
        self.assertIn("flood_zones_geojson", dash_src)
        self.assertNotIn("Song Song", dash_src)


if __name__ == "__main__":
    unittest.main()
