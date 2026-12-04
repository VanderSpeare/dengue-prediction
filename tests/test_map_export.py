"""
test_map_export.py - Unit tests for HCDC multi-layer ArcGIS map export & HCMC highlight.
"""
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path

from shapely.geometry import Point, shape

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src import map_export_service, map_pins_service  # noqa: E402


class TestMapExportService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = map_pins_service.load_pins()
        cls.cluster_actions = map_pins_service.load_cluster_actions()

    def test_all_levels_and_periods_produce_rich_multilayer_geojson(self):
        for level_lbl, level_key in map_export_service.EXPORT_LEVEL_OPTIONS.items():
            for period_lbl, period_key in map_export_service.EXPORT_PERIOD_OPTIONS.items():
                bundle = map_export_service.build_arcgis_export_bundle(
                    level=level_key,
                    period=period_key,
                    theme_metric="risk",
                    include_legend=True,
                    officer_name="BS. Nguyễn Văn A",
                    pins=self.pins,
                    cluster_actions=self.cluster_actions,
                )
                gj = bundle["combined_geojson"]
                self.assertEqual(gj["type"], "FeatureCollection")
                feats = gj["features"]
                # Must never degrade to a 2-dot map
                self.assertGreater(
                    len(feats),
                    25,
                    f"Expected rich multi-layer features for {level_lbl} / {period_lbl}, got {len(feats)}",
                )

                layers = bundle["layers"]
                self.assertGreaterEqual(len(layers["01_hcmc_highlight_boundary"]["features"]), 1)
                self.assertGreaterEqual(len(layers["06_hcdc_hotspots"]["features"]), 1)
                self.assertGreaterEqual(len(layers["04_outbreak_buffers"]["features"]), 1)
                self.assertGreaterEqual(len(layers["07_historical_outbreaks"]["features"]), 1)
                self.assertGreaterEqual(len(layers["08_weather_stations"]["features"]), 1)

                if level_key in ("district", "pins"):
                    self.assertGreaterEqual(len(layers["02_choropleth_regions"]["features"]), 30)
                elif level_key in ("ward", "street"):
                    self.assertGreaterEqual(len(layers["02_choropleth_regions"]["features"]), 60)
                elif level_key == "national":
                    self.assertGreaterEqual(len(layers["02_choropleth_regions"]["features"]), 34)
                    self.assertGreaterEqual(len(layers["02b_hcmc_district_overlay"]["features"]), 30)

    def test_hcmc_spotlight_mask_and_highlight_geometry(self):
        bundle = map_export_service.build_arcgis_export_bundle(
            level="district",
            period="latest_month",
            include_legend=True,
            pins=self.pins,
        )
        hl_feats = bundle["layers"]["01_hcmc_highlight_boundary"]["features"]
        self.assertEqual(len(hl_feats), 1)
        hl_shp = shape(hl_feats[0]["geometry"])
        self.assertTrue(hl_shp.is_valid)
        self.assertIn("LineString", hl_shp.geom_type)

        mask_geom = bundle["spotlight_mask"]
        self.assertIsNotNone(mask_geom)
        mask_shp = shape(mask_geom)
        self.assertTrue(mask_shp.is_valid)

        # TP.HCM urban core (106.7009, 10.7769) must be cut out (NOT covered by dark vignette mask)
        hcmc_center = Point(106.7009, 10.7769)
        outside_point = Point(105.0, 12.0)
        self.assertFalse(mask_shp.contains(hcmc_center))
        self.assertTrue(mask_shp.contains(outside_point))

        # Spotlight mask must NOT leak into combined GeoJSON (which should zoom cleanly to TP.HCM)
        layer_ids = {f["properties"]["layer_id"] for f in bundle["combined_geojson"]["features"]}
        self.assertNotIn("spotlight_mask", layer_ids)

    def test_simplestyle_and_metadata_with_and_without_legend(self):
        b_with = map_export_service.build_arcgis_export_bundle(
            level="district",
            period="latest_month",
            include_legend=True,
            officer_name="ThS.BS Trần Thị B",
            pins=self.pins,
        )
        meta = b_with["combined_geojson"]["metadata"]
        self.assertIn("legend", meta)
        self.assertIn("arcgis_symbology", meta)
        self.assertIn("hcdc_signature", meta)
        self.assertEqual(meta["hcdc_signature"]["exported_by"], "ThS.BS Trần Thị B")

        for feat in b_with["combined_geojson"]["features"]:
            props = feat["properties"]
            self.assertIn("layer_id", props)
            gtype = feat["geometry"]["type"]
            if "Polygon" in gtype:
                self.assertIn("fill", props)
                self.assertIn("stroke", props)
            elif "Line" in gtype:
                self.assertIn("stroke", props)
            elif gtype == "Point":
                self.assertIn("marker-color", props)
                self.assertIn("marker-symbol", props)

        b_without = map_export_service.build_arcgis_export_bundle(
            level="district",
            period="latest_month",
            include_legend=False,
            pins=self.pins,
        )
        self.assertNotIn("legend", b_without["combined_geojson"]["metadata"])
        self.assertNotIn("hcdc_signature", b_without["combined_geojson"]["metadata"])

    def test_all_themes_assign_valid_colors(self):
        for theme_key in map_export_service.EXPORT_THEME_OPTIONS.values():
            bundle = map_export_service.build_arcgis_export_bundle(
                level="district",
                period="latest_month",
                theme_metric=theme_key,
                pins=self.pins,
            )
            choro_feats = bundle["layers"]["02_choropleth_regions"]["features"]
            self.assertGreaterEqual(len(choro_feats), 30)
            for f in choro_feats:
                self.assertRegex(f["properties"]["fill"], r"^#[0-9a-fA-F]{6}$")

    def test_standalone_arcgis_html_and_script_escaping(self):
        xss_pins = list(self.pins) + [
            {
                "id": "xss99",
                "lat": 10.78,
                "lon": 106.70,
                "area_name": "Quận 1",
                "author": "Test",
                "comment": "</script><script>alert(1)</script>",
                "status": "pending",
                "status_label": "⏳ Chờ xác minh",
            }
        ]
        bundle = map_export_service.build_arcgis_export_bundle(
            level="ward",
            period="latest_quarter",
            include_legend=True,
            officer_name="BS. Lê Hoàng C",
            pins=xss_pins,
        )
        html_out = map_export_service.build_arcgis_standalone_html(bundle)

        for token in (
            "https://js.arcgis.com/4.29/",
            "esri/widgets/LayerList",
            "esri/widgets/ScaleBar",
            "esri/widgets/Compass",
            "takeScreenshot",
            "streets-navigation-vector",
            "hcdcCross",
            "outbreakTriangle",
            "weatherKT",
            "communityPin",
            "★ TP. HỒ CHÍ MINH",
            "BS. Lê Hoàng C",
        ):
            self.assertIn(token, html_out)

        # Embedded script must not contain raw unescaped XSS closing script tag
        self.assertNotIn("</script><script>alert(1)</script>", html_out)

    def test_zip_package_and_custom_geojson_layers(self):
        custom_gj = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [106.685, 10.775]},
                    "properties": {"name": "Điểm khảo sát riêng HCDC"},
                }
            ],
        }
        bundle = map_export_service.build_arcgis_export_bundle(
            level="street",
            period="latest_month",
            custom_geojson=custom_gj,
            pins=self.pins,
        )
        self.assertIn("10_custom_geojson", bundle["layers"])
        self.assertEqual(len(bundle["layers"]["10_custom_geojson"]["features"]), 1)

        zip_bytes = map_export_service.build_arcgis_zip_package(bundle)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("ban_do_arcgis_tphcm.html", names)
            self.assertIn("hcdc_ban_do_tong_hop.geojson", names)
            self.assertIn("arcgis_symbology_legend.json", names)
            self.assertIn("HUONG_DAN_MO_ARCGIS.txt", names)
            self.assertIn("layers/01_hcmc_highlight_boundary.geojson", names)
            self.assertIn("layers/02_choropleth_regions.geojson", names)
            self.assertIn("layers/06_hcdc_hotspots.geojson", names)
            self.assertIn("layers/10_custom_geojson.geojson", names)

            # Verify each split layer has homogeneous geometry family (Polygon / Line / Point)
            for name in names:
                if not name.startswith("layers/") or name == "layers/10_custom_geojson.geojson":
                    continue
                fc = json.loads(zf.read(name).decode("utf-8"))
                gtypes = {
                    f["geometry"]["type"].replace("Multi", "")
                    for f in fc.get("features", [])
                }
                self.assertEqual(len(gtypes), 1, f"Layer {name} has mixed geometries: {gtypes}")

    def test_printable_summary_report_html_contains_svg_map_and_tables(self):
        bundle = map_export_service.build_arcgis_export_bundle(
            level="district",
            period="latest_month",
            officer_name="BS. Nguyễn Văn A",
            pins=self.pins,
        )
        rep_html = map_export_service.build_hcdc_summary_report_html(bundle)
        self.assertIn("<svg", rep_html)
        self.assertIn("<polygon", rep_html)
        self.assertIn("BS. Nguyễn Văn A", rep_html)
        self.assertIn("Bình Thạnh", rep_html)
        self.assertIn("window.print()", rep_html)


if __name__ == "__main__":
    unittest.main()
