import json
import sys
import unittest
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from src import hcmc_official_cases_service, paths  # noqa: E402
from src.gis_mapper import normalize_hcmc_district_name  # noqa: E402


class TestHcmcOfficialCasesAndHotspots(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.official_ds = hcmc_official_cases_service.load_hcmc_official_excel()

    def test_official_excel_monthly_and_partial_totals(self):
        self.assertGreater(len(self.official_ds["months"]), 0)
        self.assertIn(2026, self.official_ds["years"])

        # T10/2026: đủ 5 tuần = 8.558 ca, tích lũy 44.549 ca
        oct26 = hcmc_official_cases_service.get_hcmc_month_case_summary(2026, 10, dataset=self.official_ds)
        self.assertTrue(oct26["has_data"])
        self.assertTrue(oct26["is_complete"])
        self.assertEqual(oct26["display_mode"], "monthly_complete")
        self.assertEqual(oct26["cases"], 8558)
        self.assertEqual(oct26["cases_formatted"], "8.558")
        self.assertEqual(oct26["ytd_cumulative"], 44549)
        self.assertEqual(oct26["weeks_with_data"], 5)
        self.assertEqual(oct26["total_weeks"], 5)
        self.assertAlmostEqual(oct26["mom_change_pct"], 43.6, places=1)

        # T11/2026: đang có 3/4 tuần đến tuần 47 = 6.689 ca, tích lũy 51.493 ca
        nov26 = hcmc_official_cases_service.get_hcmc_month_case_summary(2026, 11, dataset=self.official_ds)
        self.assertTrue(nov26["has_data"])
        self.assertFalse(nov26["is_complete"])
        self.assertEqual(nov26["display_mode"], "monthly_partial")
        self.assertEqual(nov26["cases"], 6689)
        self.assertEqual(nov26["cases_formatted"], "6.689")
        self.assertEqual(nov26["latest_week"], 47)
        self.assertEqual(nov26["ytd_cumulative"], 51493)
        self.assertEqual(nov26["weeks_with_data"], 3)
        self.assertEqual(nov26["total_weeks"], 4)
        self.assertIsNone(nov26["mom_change_pct"])

        # T6/2026: chênh lệch tích lũy cuối tháng = 2.057 ca
        jun26 = hcmc_official_cases_service.get_hcmc_month_case_summary(2026, 6, dataset=self.official_ds)
        self.assertEqual(jun26["display_mode"], "monthly_complete")
        self.assertEqual(jun26["cases"], 2057)
        self.assertEqual(jun26["ytd_cumulative"], 19775)

        # T9/2026 vs T8/2026: +25,7%
        sep26 = hcmc_official_cases_service.get_hcmc_month_case_summary(2026, 9, dataset=self.official_ds)
        self.assertEqual(sep26["cases"], 5958)
        self.assertAlmostEqual(sep26["mom_change_pct"], 25.7, places=1)

        # Tháng trống: T2/2026 và T12/2026
        for empty_m in (2, 12):
            res_empty = hcmc_official_cases_service.get_hcmc_month_case_summary(2026, empty_m, dataset=self.official_ds)
            self.assertFalse(res_empty["has_data"])
            self.assertIsNone(res_empty["cases"])
            self.assertEqual(res_empty["display_mode"], "no_data")
            self.assertEqual(res_empty["cases_formatted"], "Chưa có số liệu")

        # T12/2025: 9.785 ca, tích lũy năm = 69.386 ca
        dec25 = hcmc_official_cases_service.get_hcmc_month_case_summary(2025, 12, dataset=self.official_ds)
        self.assertEqual(dec25["cases"], 9785)
        self.assertEqual(dec25["ytd_cumulative"], 69386)

        # T6/2025 có địa giới "Cũ + mới" -> không tính MoM trực tiếp với T5/2025
        jun25 = hcmc_official_cases_service.get_hcmc_month_case_summary(2025, 6, dataset=self.official_ds)
        self.assertEqual(jun25["cases"], 2026)
        self.assertIsNone(jun25["mom_change_pct"])

        # T12/2023 chỉ có mốc tích lũy cuối năm = 19.125 ca
        dec23 = hcmc_official_cases_service.get_hcmc_month_case_summary(2023, 12, dataset=self.official_ds)
        self.assertEqual(dec23["display_mode"], "cumulative_only")
        self.assertEqual(dec23["cases"], 19125)

    def test_synthetic_hotspot_mom_calculation_and_sorting(self):
        df = pd.DataFrame([
            # Tháng trước (T09/2025)
            {"province": "TP. Hồ Chí Minh", "district": "Bình Thạnh", "ward": "P1", "name": "Điểm Tăng 100%", "year": 2025, "month": 9, "cases": 10, "lat": 10.80, "lon": 106.70, "risk_level": "Cao"},
            {"province": "TP. Hồ Chí Minh", "district": "Gò Vấp", "ward": "P2", "name": "Điểm Giảm 50%", "year": 2025, "month": 9, "cases": 20, "lat": 10.83, "lon": 106.66, "risk_level": "Trung bình"},
            {"province": "TP. Hồ Chí Minh", "district": "Quận 1", "ward": "P3", "name": "Điểm Ổn Định", "year": 2025, "month": 9, "cases": 5, "lat": 10.77, "lon": 106.70, "risk_level": "Thấp"},
            # Tháng chọn (T10/2025)
            {"province": "TP. Hồ Chí Minh", "district": "Bình Thạnh", "ward": "P1", "name": "Điểm Tăng 100%", "year": 2025, "month": 10, "cases": 20, "lat": 10.80, "lon": 106.70, "risk_level": "Rất cao"},
            {"province": "TP. Hồ Chí Minh", "district": "Gò Vấp", "ward": "P2", "name": "Điểm Giảm 50%", "year": 2025, "month": 10, "cases": 10, "lat": 10.83, "lon": 106.66, "risk_level": "Trung bình"},
            {"province": "TP. Hồ Chí Minh", "district": "Quận 1", "ward": "P3", "name": "Điểm Ổn Định", "year": 2025, "month": 10, "cases": 5, "lat": 10.77, "lon": 106.70, "risk_level": "Thấp"},
            {"province": "TP. Hồ Chí Minh", "district": "Thủ Đức", "ward": "P4", "name": "Điểm Mới", "year": 2025, "month": 10, "cases": 8, "lat": 10.85, "lon": 106.76, "risk_level": "Cao"},
        ])
        res = hcmc_official_cases_service.compute_hotspot_mom_changes(
            df, 2025, 10, level="cluster", normalize_dist=normalize_hcmc_district_name
        )
        self.assertFalse(res["is_historical_fallback"])
        self.assertEqual(res["ref_label"], "T10/2025")
        self.assertEqual(res["prev_label"], "T09/2025")

        names = [it["name"] for it in res["items"]]
        self.assertEqual(names, ["Điểm Tăng 100%", "Điểm Mới", "Điểm Ổn Định", "Điểm Giảm 50%"])

        by_name = {it["name"]: it for it in res["items"]}
        self.assertAlmostEqual(by_name["Điểm Tăng 100%"]["mom_pct"], 100.0)
        self.assertIn("+100,0%", by_name["Điểm Tăng 100%"]["trend_badge"])
        self.assertIsNone(by_name["Điểm Mới"]["mom_pct"])
        self.assertEqual(by_name["Điểm Mới"]["trend_dir"], "new")
        self.assertIn("Mới xuất hiện", by_name["Điểm Mới"]["trend_badge"])
        self.assertAlmostEqual(by_name["Điểm Ổn Định"]["mom_pct"], 0.0)
        self.assertAlmostEqual(by_name["Điểm Giảm 50%"]["mom_pct"], -50.0)
        self.assertIn("-50,0%", by_name["Điểm Giảm 50%"]["trend_badge"])

    def test_real_hotspots_2025_and_2026_fallback_plus_choro(self):
        clusters_df = pd.read_csv(paths.EPIDEMIC_CLUSTERS_CSV)
        ward_df = pd.read_csv(paths.WARD_CSV)
        dist_df = pd.read_csv(paths.DISTRICT_CSV)

        c25 = hcmc_official_cases_service.compute_hotspot_mom_changes(
            clusters_df, 2025, 10, level="cluster", normalize_dist=normalize_hcmc_district_name
        )
        self.assertFalse(c25["is_historical_fallback"])
        self.assertGreater(len(c25["items"]), 0)

        c26 = hcmc_official_cases_service.compute_hotspot_mom_changes(
            clusters_df, 2026, 10, level="cluster", normalize_dist=normalize_hcmc_district_name
        )
        self.assertTrue(c26["is_historical_fallback"])
        self.assertEqual(c26["ref_label"], "T10/2025")
        self.assertEqual(c26["prev_label"], "T09/2025")
        self.assertGreater(len(c26["items"]), 0)

        w26 = hcmc_official_cases_service.compute_hotspot_mom_changes(
            ward_df, 2026, 10, level="ward", normalize_dist=normalize_hcmc_district_name
        )
        self.assertTrue(w26["is_historical_fallback"])
        self.assertGreater(len(w26["items"]), 0)

        d26 = hcmc_official_cases_service.compute_hotspot_mom_changes(
            dist_df, 2026, 10, level="district", normalize_dist=normalize_hcmc_district_name
        )
        self.assertTrue(d26["is_historical_fallback"])
        self.assertGreater(len(d26["items"]), 0)

        wards_gj = json.loads((paths.DATA_DIR / "population" / "hcmc_wards.geojson").read_text(encoding="utf-8"))
        w_choro = hcmc_official_cases_service.build_hcmc_region_trend_choro(
            wards_gj, w26, normalize_dist=normalize_hcmc_district_name, is_ward_level=True
        )
        self.assertEqual(len(w_choro), len(wards_gj["features"]))
        self.assertTrue(all(v["hide_region_cases"] and v["cases"] == 0 for v in w_choro.values()))

        dists_gj = json.loads((paths.DATA_DIR / "population" / "hcmc_districts.geojson").read_text(encoding="utf-8"))
        d_choro = hcmc_official_cases_service.build_hcmc_region_trend_choro(
            dists_gj, d26, normalize_dist=normalize_hcmc_district_name, is_ward_level=False
        )
        self.assertEqual(len(d_choro), len(dists_gj["features"]))
        self.assertTrue(all(v["hide_region_cases"] and v["cases"] == 0 for v in d_choro.values()))

    def test_component_and_ui_markers(self):
        osm_html = (paths.SRC_DIR / "map_component" / "index.html").read_text(encoding="utf-8")
        for marker in (
            "osm-top-left-stack",
            "hcmc-total-circle-anchor",
            "hcmc-total-circle-dock",
            "hcmc-circle-detail-popover",
            "hcmc-total-circle",
            "renderHcmcTotalCircle",
            "hcmcCirclePane",
            "hotspotPane",
            "case-hud-2026",
            "runSafetyRadar",
        ):
            self.assertIn(marker, osm_html)
        self.assertNotIn("hcmc-total-circle-wrap", osm_html)

        arc_html = (paths.SRC_DIR / "arcgis_component" / "index.html").read_text(encoding="utf-8")
        for marker in (
            "arcgis-top-left-row",
            "hcmc-total-circle-anchor",
            "hcmc-total-circle-dock",
            "hcmc-circle-detail-popover",
            "buildHcmcCirclePopupHtml",
            "renderHcmcTotalCircle",
            "hcmc_case_circle",
            "btnZone3711",
            "runZone3711Analysis",
        ):
            self.assertIn(marker, arc_html)
        self.assertNotIn("_isHcmcTotalCircle", arc_html)
        self.assertNotIn("createHcmcTotalCircleSvg", arc_html)

        ui_map_py = (paths.SRC_DIR / "ui_map_section.py").read_text(encoding="utf-8")
        for marker in ("hcmc_official_cases_service", "hcmc_case_circle", "is_hcmc_view", "_build_hcmc_hotspot_markers_and_top5"):
            self.assertIn(marker, ui_map_py)


if __name__ == "__main__":
    unittest.main()
