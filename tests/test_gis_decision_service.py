import json
import math
import sys
import unittest
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from src import gis_decision_service, paths, weather_multisource_service  # noqa: E402
from src.gis_mapper import normalize_hcmc_district_name  # noqa: E402


def _rect_feature(ward: str, district: str, lat: float, lon: float, size: float = 0.01):
    key = f"{ward} - {district}" if ward else district
    d = size / 2.0
    ring = [
        [lon - d, lat - d],
        [lon + d, lat - d],
        [lon + d, lat + d],
        [lon - d, lat + d],
        [lon - d, lat - d],
    ]
    props = {
        "district": district,
        "adm1_name1": key,
        "province": "TP. Hồ Chí Minh",
        "center_lat": lat,
        "center_lon": lon,
    }
    if ward:
        props["ward"] = ward
        props["is_ward_split"] = True
    return {
        "type": "Feature",
        "properties": props,
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


def _load_pop_dist_lookup():
    p = paths.DATA_DIR / "population" / "population_density_3years.csv"
    df = pd.read_csv(p)
    dist_df = df[df["level"] == "district"]
    out = {}
    keys = ("area_km2", "pop_2023", "pop_2024", "pop_2025", "density_2023",
            "density_2024", "density_2025", "growth_3y_pct", "child_ratio_pct")
    for _, r in dist_df.iterrows():
        dn = normalize_hcmc_district_name(r["region_name"])
        out[dn] = {k: float(r[k]) for k in keys if k in r and pd.notna(r[k])}
    return out


class TestGisDecisionService(unittest.TestCase):

    def test_dasymetric_mass_conservation_and_bounds(self):
        wards_gj = json.loads((paths.DATA_DIR / "population" / "hcmc_wards.geojson").read_text(encoding="utf-8"))
        dists_gj = json.loads((paths.DATA_DIR / "population" / "hcmc_districts.geojson").read_text(encoding="utf-8"))
        ward_df = pd.read_csv(paths.PROCESSED_DIR / "ward_breakdown.csv")
        dist_df = pd.read_csv(paths.PROCESSED_DIR / "district_breakdown.csv")
        pop_dist = _load_pop_dist_lookup()
        rain_bundle = weather_multisource_service.get_station_rain_for_month(2026, 10, lag=1, scope="hcmc")
        flood_zones = weather_multisource_service.load_hcmc_flood_zones_enriched(2026, 10, lag=1)

        for gj in (wards_gj, dists_gj):
            choro, top_rows = gis_decision_service.compute_dasymetric_2026_allocation(
                gj,
                total_city_cases=1222,
                sel_year=2026,
                sel_month=10,
                ward_df=ward_df,
                district_df=dist_df,
                pop_dist=pop_dist,
                rain_stations=rain_bundle.get("stations") or [],
                flood_zones=flood_zones,
                pins=[],
                normalize_dist=normalize_hcmc_district_name,
            )
            self.assertEqual(len(choro), len(gj["features"]))
            self.assertEqual(sum(v["est_cases"] for v in choro.values()), 1222)
            for v in choro.values():
                self.assertTrue(v["is_dasymetric"])
                self.assertGreaterEqual(v["risk_score"], 0.0)
                self.assertLessEqual(v["risk_score"], 100.0)
                self.assertLessEqual(v["est_low"], v["est_cases"])
                self.assertLessEqual(v["est_cases"], v["est_high"])
                self.assertTrue(bool(v["drivers_text"]))

            scores = [r["value"] for r in top_rows]
            self.assertEqual(scores, sorted(scores, reverse=True))

        # Kiểm chứng phân hạng nhân tố: vùng lịch sử cao + mưa lớn + có ghim gần phải vượt vùng thấp
        syn_gj = {
            "type": "FeatureCollection",
            "features": [
                _rect_feature("Phường Nóng", "Bình Thạnh", 10.805, 106.710),
                _rect_feature("Phường Yên", "Cần Giờ", 10.510, 106.880),
            ],
        }
        syn_ward = pd.DataFrame([
            {"province": "TP. Hồ Chí Minh", "district": "Bình Thạnh", "ward": "Phường Nóng", "year": 2025, "month": 10, "cases": 32},
            {"province": "TP. Hồ Chí Minh", "district": "Cần Giờ", "ward": "Phường Yên", "year": 2025, "month": 10, "cases": 1},
        ])
        syn_stations = [
            {"lat": 10.805, "lon": 106.710, "rain_mm": 280.0, "temp_c": 28.0, "humidity_pct": 85.0, "max_daily_rain_mm": 65.0},
            {"lat": 10.510, "lon": 106.880, "rain_mm": 15.0, "temp_c": 22.0, "humidity_pct": 60.0, "max_daily_rain_mm": 5.0},
        ]
        syn_pins = [{"lat": 10.8055, "lon": 106.7105, "status": "pending", "hidden": False}]
        syn_choro, _ = gis_decision_service.compute_dasymetric_2026_allocation(
            syn_gj,
            total_city_cases=100,
            sel_year=2026,
            sel_month=10,
            ward_df=syn_ward,
            district_df=pd.DataFrame(),
            pop_dist={"Bình Thạnh": {"density_2025": 15500, "pop_2025": 564000}, "Cần Giờ": {"density_2025": 164, "pop_2025": 81900}},
            rain_stations=syn_stations,
            pins=syn_pins,
        )
        self.assertGreater(
            syn_choro["Phường Nóng - Bình Thạnh"]["risk_score"],
            syn_choro["Phường Yên - Cần Giờ"]["risk_score"],
        )
        self.assertEqual(sum(v["est_cases"] for v in syn_choro.values()), 100)

    def test_hud_2026_summary_cumulative_and_partial_month(self):
        hist_df = pd.read_csv(paths.PROCESSED_DIR / "historical.csv")
        partial_months = gis_decision_service.load_partial_months_metadata()

        oct_hud = gis_decision_service.build_2026_hud_summary(
            hist_df, 2026, 10, province="TP. Hồ Chí Minh", partial_months=partial_months
        )
        self.assertEqual(oct_hud["month_cases"], 1222)
        self.assertEqual(oct_hud["ytd_cases"], 5215)
        self.assertFalse(oct_hud["is_partial"])
        self.assertGreater(oct_hud["mom_change_pct"], 0.0)

        nov_hud = gis_decision_service.build_2026_hud_summary(
            hist_df, 2026, 11, province="TP. Hồ Chí Minh", partial_months=partial_months
        )
        self.assertEqual(nov_hud["month_cases"], 598)
        self.assertEqual(nov_hud["ytd_cases"], 5215 + 598)
        self.assertTrue(nov_hud["is_partial"])
        self.assertEqual(nov_hud["observed_days"], 19)
        self.assertEqual(nov_hud["prorated_cases"], 944)

    def test_what_if_48h_monotonicity_and_control_threshold(self):
        sims = [
            gis_decision_service.simulate_intervention_what_if(aedes_score=75.0, response_hours=h, coverage_pct=90.0)
            for h in (24, 48, 72, 120)
        ]
        for idx in range(len(sims) - 1):
            self.assertGreater(sims[idx]["reduction_pct"], sims[idx + 1]["reduction_pct"])
            self.assertLess(sims[idx]["re_after"], sims[idx + 1]["re_after"])
            self.assertEqual(sims[idx]["controlled"], sims[idx]["re_after"] < 1.0)

        low_cov = gis_decision_service.simulate_intervention_what_if(aedes_score=75.0, response_hours=48.0, coverage_pct=60.0)
        high_cov = gis_decision_service.simulate_intervention_what_if(aedes_score=75.0, response_hours=48.0, coverage_pct=95.0)
        self.assertGreater(high_cov["reduction_pct"], low_cov["reduction_pct"])
        self.assertLess(high_cov["re_after"], low_cov["re_after"])

    def test_analyze_outbreak_zone_3711_geometry_and_counts(self):
        dists_gj = json.loads((paths.DATA_DIR / "population" / "hcmc_districts.geojson").read_text(encoding="utf-8"))
        pop_dist = _load_pop_dist_lookup()
        region_values = {
            normalize_hcmc_district_name(k): dict(v, aedes_score=72.0, cases=25)
            for k, v in pop_dist.items()
        }
        flood_zones = weather_multisource_service.load_hcmc_flood_zones_enriched(2026, 10, lag=1)

        lat0, lon0 = 10.8038, 106.7161
        test_pins = [
            {"lat": lat0 + 0.0009, "lon": lon0, "status": "pending", "hidden": False},   # ~100m
            {"lat": lat0 + 0.0032, "lon": lon0, "status": "verified", "hidden": False},  # ~356m
            {"lat": lat0 + 0.0140, "lon": lon0, "status": "pending", "hidden": False},   # ~1556m (ngoài 500m)
            {"lat": lat0 + 0.0004, "lon": lon0, "status": "pending", "hidden": True},    # ẩn -> bỏ qua
        ]
        res = gis_decision_service.analyze_outbreak_zone_3711(
            lat0,
            lon0,
            region_geojson=dists_gj,
            region_values=region_values,
            flood_zones=flood_zones,
            pins=test_pins,
        )
        self.assertAlmostEqual(res["area_200_ha"], 12.57, places=2)
        self.assertAlmostEqual(res["area_500_ha"], 78.54, places=2)
        self.assertGreater(res["pop_200"], 0)
        self.assertEqual(res["households_200"], math.ceil(res["pop_200"] / 3.6))
        self.assertAlmostEqual(res["ulv_liters_2rounds"], 12.6, places=1)
        self.assertEqual(res["pins_200"], 1)
        self.assertEqual(res["pins_500"], 2)
        self.assertGreaterEqual(len(res["overlapping_regions"]), 1)

    def test_build_gis_ai_prompt_and_component_markers(self):
        payload = {
            "region_name": "Phường 25 - Bình Thạnh",
            "period_label": "T10/2026",
            "is_dasymetric": True,
            "risk_score": 82.0,
            "risk_label": "Rất cao",
            "est_low": 38,
            "est_high": 54,
            "drivers": "Mưa 245mm · Aedes 84/100 + Ổ dịch lặp lại 2024–2025",
            "rain_mm": 245.0,
            "aedes_score": 84.0,
            "nearby_pins_500m": 2,
        }
        pub_title, pub_prompt = gis_decision_service.build_gis_ai_prompt(payload, role_mode="public")
        doc_title, doc_prompt = gis_decision_service.build_gis_ai_prompt(payload, role_mode="doctor")

        self.assertIn("Phường 25", pub_title)
        self.assertIn("82/100", pub_prompt)
        self.assertIn("38–54", pub_prompt)
        self.assertIn("sốt xuất huyết", pub_prompt.lower())
        self.assertIn("3711/QĐ-BYT", doc_prompt)
        self.assertIn("sốt xuất huyết", doc_prompt.lower())

        osm_html = (paths.SRC_DIR / "map_component" / "index.html").read_text(encoding="utf-8")
        for marker in ("case-hud-2026", "safety-radar-card", "ask_ai_region", "runSafetyRadar"):
            self.assertIn(marker, osm_html)

        arc_html = (paths.SRC_DIR / "arcgis_component" / "index.html").read_text(encoding="utf-8")
        for marker in ("esri/geometry/geometryEngine", "btnZone3711", "arc-zone3711-panel", "zone-3711-here", "runZone3711Analysis"):
            self.assertIn(marker, arc_html)


if __name__ == "__main__":
    unittest.main()
