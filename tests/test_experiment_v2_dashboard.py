"""
test_experiment_v2_dashboard.py
==============================
Kiểm thử tích hợp dữ liệu thực nghiệm 4 trụ cột (`hcmc_experiment_v2_summary.json`),
7 hàm dựng biểu đồ Plotly, tiêu đề có ký hiệu `!` khoanh tròn và khả năng import dashboard UI.
"""
import json
import py_compile
import sys
import unittest
from pathlib import Path

import nbformat
import plotly.graph_objects as go

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src import experiment_v2_service, paths, ui_theme  # noqa: E402


class TestExperimentV2Dashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = experiment_v2_service.load_experiment_v2_summary()

    def test_summary_json_loaded_with_chart_payloads(self):
        self.assertIsNotNone(self.summary, "hcmc_experiment_v2_summary.json must exist and parse")
        assert self.summary is not None
        self.assertEqual(len(self.summary.get("official_forecast", [])), 3)
        hist = self.summary.get("historical_series_2024_2026", [])
        self.assertEqual(len(hist), 35)
        for row in hist:
            for col in ("temp_w", "hum_w", "heavy_rain_days_w", "pop_density"):
                self.assertIn(col, row)
        self.assertEqual(len(self.summary.get("holdout_detail", [])), 3)
        sp = self.summary.get("spearman_matrix", {})
        self.assertEqual(len(sp.get("labels", [])), 11)
        bs = self.summary.get("shap_beeswarm", {})
        self.assertEqual(len(bs.get("series", [])), 10)

        audit = self.summary.get("raw_data_audit", {})
        self.assertEqual(audit.get("years"), [2024, 2025, 2026])
        self.assertNotIn(2023, audit.get("years", []))
        self.assertEqual(len(audit.get("annual_summary", [])), 3)
        st_mat = audit.get("status_matrix", [])
        self.assertEqual(len(st_mat), 12)
        self.assertTrue(all(len(r) == 3 for r in st_mat))

        self.assertEqual(len(self.summary.get("mom_seasonality", [])), 12)
        self.assertEqual(len(self.summary.get("imputation_backtest_detail", [])), 14)
        self.assertEqual(len(self.summary.get("imputed_months_detail", [])), 11)

        pop_m = self.summary.get("population_merger_summary", {})
        for k in ("pop_old_2024", "pop_new_2024", "new_area_km2"):
            self.assertIn(k, pop_m)

        sw = self.summary.get("station_weights", {})
        self.assertEqual(len(sw.get("old_13", [])), 13)
        self.assertEqual(len(sw.get("new_28", [])), 28)

        eda = self.summary.get("eda_relationships", {})
        self.assertIn("correlations", eda)
        self.assertEqual(len(eda.get("flood_tier_lag_summary", [])), 3)
        self.assertGreaterEqual(len(eda.get("district_density_cases", [])), 20)
        self.assertEqual(len(eda.get("monthly_eda_series", [])), 35)
        self.assertEqual(len(self.summary.get("cv_oof_detail", [])), 16)

    def test_kpi_snapshot_values(self):
        snap = experiment_v2_service.get_v2_kpi_snapshot(self.summary)
        self.assertIsNotNone(snap)
        assert snap is not None
        self.assertEqual(snap["latest_cases"], 8584)
        self.assertEqual(snap["best_model_name"], "MLPRegressor")
        self.assertEqual(round(float(snap["official_forecast"][0]["Ca dự báo"])), 7377)
        self.assertEqual(round(float(snap["official_forecast"][1]["Ca dự báo"])), 5075)
        self.assertEqual(round(float(snap["official_forecast"][2]["Ca dự báo"])), 3708)

    def test_all_21_chart_builders_return_nonempty_figures(self):
        builders = [
            experiment_v2_service.build_forecast_3m_fig,
            experiment_v2_service.build_pop_normalization_fig,
            experiment_v2_service.build_benchmark_6models_fig,
            experiment_v2_service.build_ablation_4stages_fig,
            experiment_v2_service.build_spearman_vif_fig,
            experiment_v2_service.build_xai_global_beeswarm_fig,
            experiment_v2_service.build_xai_local_forecast_fig,
            experiment_v2_service.build_raw_data_audit_fig,
            experiment_v2_service.build_mom_backtest_fig,
            experiment_v2_service.build_imputed_months_fig,
            experiment_v2_service.build_station_weights_fig,
            experiment_v2_service.build_climate_gis_4pillars_fig,
            experiment_v2_service.build_hcmc_yoy_processed_fig,
            experiment_v2_service.build_dengue_vs_temp_fig,
            experiment_v2_service.build_dengue_vs_rain_fig,
            experiment_v2_service.build_dengue_vs_flood_fig,
            experiment_v2_service.build_dengue_vs_population_fig,
            experiment_v2_service.build_factor_relationships_fig,
            experiment_v2_service.build_cv_oof_trajectory_fig,
            experiment_v2_service.build_xai_permutation_fig,
            experiment_v2_service.build_models_3m_comparison_bar_fig,
        ]
        for fn in builders:
            fig = fn(self.summary)
            self.assertIsInstance(fig, go.Figure, msg=f"{fn.__name__} did not return Figure")
            self.assertGreater(len(fig.data), 0, msg=f"{fn.__name__} returned empty traces")
            styled = ui_theme.style_fig(fig)
            self.assertIsInstance(styled, go.Figure)
            json_str = styled.to_json()
            self.assertTrue(len(json_str) > 10, msg=f"{fn.__name__} to_json() unexpectedly empty")

            empty_fig = fn(None)
            self.assertIsInstance(empty_fig, go.Figure)

    def test_all_chart_groups_registry_covers_all_21_unique_charts(self):
        groups = experiment_v2_service.get_all_chart_groups()
        specs = experiment_v2_service.get_all_chart_specs()

        self.assertEqual(len(groups), 5)
        self.assertEqual(len(specs), 21)
        self.assertEqual([s["index"] for s in specs], list(range(1, 22)))

        keys = [s["chart_key"] for s in specs]
        self.assertEqual(len(set(keys)), 21, msg="All 21 chart keys in consolidated registry must be unique")

        for s in specs:
            ckey = s["chart_key"]
            self.assertIn(ckey, experiment_v2_service.CHART_EXPLANATIONS)
            fig = s["builder"](self.summary)
            self.assertIsInstance(fig, go.Figure, msg=f"{ckey} builder did not return Figure")
            self.assertGreater(len(fig.data), 0, msg=f"{ckey} builder returned empty traces")
            styled = ui_theme.style_fig(fig)
            self.assertIsInstance(styled, go.Figure)
            self.assertTrue(len(styled.to_json()) > 10)

    def test_circle_exclamation_badge_html_and_xss_escape(self):
        html_out = experiment_v2_service.build_chart_header_info_html(
            title="Test <script>alert(1)</script>",
            subtitle="Sub <b>tag</b>",
            bullets=[("Ý nghĩa:", "Mô tả <i>an toàn</i>")],
        )
        self.assertIn('class="dw-info-badge"', html_out)
        self.assertIn(">!</span>", html_out)
        self.assertIn('class="dw-info-panel"', html_out)
        self.assertNotIn("<script>", html_out)

        for key in experiment_v2_service.CHART_EXPLANATIONS:
            rendered = experiment_v2_service.get_explanation_html(key)
            self.assertIn('class="dw-info-badge"', rendered)
            self.assertIn(">!</span>", rendered)

    def test_css_and_dashboard_wiring(self):
        css_text = (_ROOT / "src" / "assets" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".dw-info-badge", css_text)
        self.assertIn(".dw-info-panel", css_text)
        self.assertIn(".dw-v2-banner", css_text)
        self.assertIn(".dw-hub-group-banner", css_text)

        self.assertTrue(hasattr(paths, "HCMC_EXPERIMENT_V2_SUMMARY_JSON"))

        import ui_forecast_section  # noqa: F401
        import ui_redesign_components  # noqa: F401

        forecast_path = _ROOT / "src" / "ui_forecast_section.py"
        py_compile.compile(str(forecast_path), doraise=True)
        forecast_txt = forecast_path.read_text(encoding="utf-8")
        for sym in (
            "_render_all_charts_hub_view",
            "fc_mode_all_charts",
            "get_all_chart_groups",
            'st.session_state.get(mode_key, "all_charts")',
            "_render_data_processing_v2_view",
            "fc_mode_processing",
            "build_hcmc_yoy_processed_fig",
            "build_dengue_vs_temp_fig",
            "build_dengue_vs_rain_fig",
            "build_dengue_vs_flood_fig",
            "build_dengue_vs_population_fig",
            "build_factor_relationships_fig",
            "build_cv_oof_trajectory_fig",
            "build_xai_permutation_fig",
            "build_models_3m_comparison_bar_fig",
        ):
            self.assertIn(sym, forecast_txt)

        dash_path = _ROOT / "src" / "dashboard.py"
        py_compile.compile(str(dash_path), doraise=True)
        dash_txt = dash_path.read_text(encoding="utf-8")
        self.assertIn("load_experiment_v2_summary", dash_txt)
        self.assertIn("experiment_summary=experiment_v2_summary", dash_txt)

    def test_notebook_valid_with_eda_and_21_plotly_outputs(self):
        nb_path = _ROOT / "notebooks" / "xgboost_dengue_experiment.ipynb"
        nb = nbformat.read(str(nb_path), as_version=4)
        nbformat.validate(nb)
        ids = [c.get("id") for c in nb.cells]
        self.assertIn("p4-eda-relationships", ids)
        plotly_figs = [
            o
            for c in nb.cells
            if c.cell_type == "code"
            for o in c.outputs
            if "application/vnd.plotly.v1+json" in (o.get("data") or {})
        ]
        self.assertGreaterEqual(len(plotly_figs), 21)
        for o in plotly_figs:
            raw_p = o["data"]["application/vnd.plotly.v1+json"]
            self.assertIsInstance(raw_p, dict)
            self.assertIn("data", raw_p)


if __name__ == "__main__":
    unittest.main()
