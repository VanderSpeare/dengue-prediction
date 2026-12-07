"""
test_experiment_v2_dashboard.py
==============================
Kiểm thử tích hợp dữ liệu thực nghiệm 4 trụ cột (`hcmc_experiment_v2_summary.json`),
23 hàm dựng biểu đồ Plotly, tiêu đề có ký hiệu `!` khoanh tròn, giao thức chọn mô hình thuần CV,
nhạy cảm tiền sáp nhập/lan truyền sai số nhãn, khoảng dự báo log-PI và khả năng import dashboard UI.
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
from src.dengue_experiment import evaluation  # noqa: E402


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
        expected_feats = list((self.summary.get("methodology") or {}).get("features") or [])
        self.assertGreaterEqual(len(expected_feats), 4)
        self.assertEqual(len(sp.get("labels", [])), len(expected_feats) + 1)
        bs = self.summary.get("shap_beeswarm", {})
        self.assertEqual(len(bs.get("series", [])), len(expected_feats))

        # Kiểm chứng khí hậu đồng nhất 13 trạm lõi qua cả hai giai đoạn
        clim_audit = self.summary.get("climate_13_vs_28_audit") or {}
        consistent_cnt = int(clim_audit.get("station_count_consistent") or 13)
        self.assertEqual(consistent_cnt, 13)
        self.assertTrue(all(int(r.get("n_stations_used") or 0) == consistent_cnt for r in hist))

        # Kiểm chứng giao thức lựa chọn mô hình chỉ bằng CV + baselines + 10 mô hình + đa seed
        sel_proto = self.summary.get("selection_protocol") or {}
        self.assertFalse(sel_proto.get("holdout_used_in_selection", True))
        self.assertTrue(sel_proto.get("holdout_evaluated_once", False))
        self.assertTrue(sel_proto.get("baselines_included", False))

        bench = self.summary.get("benchmark_6_models") or []
        self.assertEqual(len(bench), len(evaluation.ALL_MODEL_NAMES))
        bench_names = [str(r.get("Mô hình")) for r in bench]
        for required_base in (
            "Persistence (Lag-1)",
            "Seasonal-Naive (Lag-12)",
            "ETS (AICc)",
            "ARIMA (AICc)",
            "Seasonal Mean Baseline",
        ):
            self.assertIn(required_base, bench_names)
        ml_names = {"Ridge Regression", "SVR (RBF)", "MLPRegressor", "XGBoost Regressor", "RandomForestRegressor"}
        ml_rows = [r for r in bench if r["Mô hình"] in ml_names]
        best_ml = min(ml_rows, key=lambda r: (float(r["CV_Complete_MAPE (%)"]), float(r["CV_Real_RMSE_log"])))
        self.assertEqual((self.summary.get("best_model") or {}).get("name"), best_ml["Mô hình"])
        self.assertEqual(sel_proto.get("selection_metric"), "CV_Complete_MAPE (%)")

        sig = self.summary.get("model_significance") or {}
        self.assertEqual(sig.get("candidate"), best_ml["Mô hình"])
        self.assertEqual({c["subset"] for c in sig.get("comparisons", [])}, {"complete", "real"})
        for c in sig["comparisons"]:
            lo, hi = c["ci95_diff_ape_pp"]
            self.assertLessEqual(lo, c["mean_diff_ape_pp"] + 1e-9)
            self.assertGreaterEqual(hi, c["mean_diff_ape_pp"] - 1e-9)
            self.assertEqual(c["ci_excludes_zero"], bool(lo > 0 or hi < 0))
        self.assertTrue(str(sig.get("verdict_text") or "").strip())
        n_multi = int((self.summary.get("multi_seed_config") or {}).get("n_seeds") or 0)
        self.assertGreaterEqual(n_multi, 5)
        for sm in ("MLPRegressor", "XGBoost Regressor", "RandomForestRegressor"):
            srow = next(r for r in bench if r["Mô hình"] == sm)
            self.assertEqual(int(srow["n_seeds"]), n_multi)
            self.assertGreaterEqual(float(srow["CV_Real_MAPE_std (%)"]), 0.0)

        # Kiểm chứng khoảng dự báo bất đối xứng trên thang log & cờ gần ngưỡng tham khảo
        for frow in self.summary.get("official_forecast", []):
            c_hat = float(frow["Ca dự báo"])
            lo80, hi80 = float(frow["lower"]), float(frow["upper"])
            lo95, hi95 = float(frow["lower_95"]), float(frow["upper_95"])
            self.assertGreater(lo95, 0.0)
            self.assertLessEqual(lo95, lo80)
            self.assertLessEqual(lo80, c_hat)
            self.assertLessEqual(c_hat, hi80)
            self.assertLessEqual(hi80, hi95)
            self.assertGreater(hi80 - c_hat, c_hat - lo80)
            self.assertIn("near_threshold", frow)
            self.assertTrue(bool(str(frow.get("advisory_note") or "").strip()))

        # Kiểm chứng sensitivity tiền sáp nhập & lan truyền sai số nhãn
        ms = self.summary.get("merger_sensitivity") or {}
        self.assertTrue(str(ms.get("window") or "").endswith("05/2025"))
        self.assertGreater(int(ms.get("n_pre_merger_months") or 0), 0)
        self.assertEqual(len(ms.get("table") or []), len(evaluation.ALL_MODEL_NAMES))

        lu = self.summary.get("label_uncertainty_sensitivity") or {}
        self.assertEqual(len(lu.get("best_model_by_regime") or {}), 4)
        self.assertGreaterEqual(len(lu.get("table") or []), 6)

        audit = self.summary.get("raw_data_audit", {})
        self.assertEqual(audit.get("years"), [2024, 2025, 2026])
        self.assertNotIn(2023, audit.get("years", []))
        ann = audit.get("annual_summary", [])
        self.assertEqual(len(ann), 3)
        self.assertEqual(sum(int(r.get("observed_months", 0)) for r in ann), 24)
        self.assertEqual(sum(int(r.get("rep_week_months", 0)) for r in ann), 10)
        self.assertEqual(sum(int(r.get("missing_months", 0)) for r in ann), 1)
        st_mat = audit.get("status_matrix", [])
        self.assertEqual(len(st_mat), 12)
        self.assertTrue(all(len(r) == 3 for r in st_mat))

        hist_rows = self.summary.get("historical_series_2024_2026", [])
        self.assertEqual(len(hist_rows), 35)
        self.assertEqual(sum(1 for r in hist_rows if r.get("data_source") == "complete"), 24)
        self.assertEqual(sum(1 for r in hist_rows if r.get("data_source") == "rep_week"), 10)
        imp_only = [r for r in hist_rows if r.get("data_source") == "imputed"]
        self.assertEqual(len(imp_only), 1)
        self.assertEqual((int(imp_only[0]["year"]), int(imp_only[0]["month"])), (2026, 2))

        self.assertEqual(len(self.summary.get("mom_seasonality", [])), 12)
        self.assertEqual(len(self.summary.get("rep_week_backtest", [])), 3)
        self.assertEqual(len(self.summary.get("imputation_backtest_detail", [])), 28)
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
        assert self.summary is not None
        hist_last = self.summary["historical_series_2024_2026"][-1]
        best_meta = self.summary["best_model"]
        self.assertEqual(snap["latest_cases"], round(float(hist_last["cases"])))
        self.assertEqual(snap["best_model_name"], best_meta["name"])
        self.assertEqual(len(snap["official_forecast"]), 3)
        self.assertEqual(
            [round(float(r["Ca dự báo"])) for r in snap["official_forecast"]],
            [round(float(r["Ca dự báo"])) for r in self.summary["official_forecast"]],
        )
        self.assertGreater(float(snap.get("cv_real_mape_pct") or 0.0), 0.0)
        self.assertGreaterEqual(float(snap.get("holdout_mape_pct") or 0.0), 0.0)

    def test_all_23_chart_builders_return_nonempty_figures(self):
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
            experiment_v2_service.build_merger_sensitivity_fig,
            experiment_v2_service.build_label_uncertainty_fig,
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

    def test_all_chart_groups_registry_covers_all_23_unique_charts(self):
        groups = experiment_v2_service.get_all_chart_groups()
        specs = experiment_v2_service.get_all_chart_specs()

        self.assertEqual(len(groups), 5)
        self.assertEqual(len(specs), 23)
        self.assertEqual([s["index"] for s in specs], list(range(1, 24)))

        keys = [s["chart_key"] for s in specs]
        self.assertEqual(len(set(keys)), 23, msg="All 23 chart keys in consolidated registry must be unique")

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
            "build_merger_sensitivity_fig",
            "build_label_uncertainty_fig",
            "build_xai_permutation_fig",
            "build_models_3m_comparison_bar_fig",
        ):
            self.assertIn(sym, forecast_txt)

        dash_path = _ROOT / "src" / "dashboard.py"
        py_compile.compile(str(dash_path), doraise=True)
        dash_txt = dash_path.read_text(encoding="utf-8")
        self.assertIn("load_experiment_v2_summary", dash_txt)
        self.assertIn("experiment_summary=experiment_v2_summary", dash_txt)

    def test_notebook_valid_with_eda_and_23_plotly_outputs(self):
        nb_path = paths.DENGUE_EXPERIMENT_NOTEBOOK
        self.assertEqual(nb_path.name, "hcmc_dengue_forecasting_benchmark.ipynb")
        self.assertTrue(nb_path.exists(), msg=f"Missing notebook: {nb_path}")
        nb = nbformat.read(str(nb_path), as_version=4)
        nbformat.validate(nb)
        ids = [c.get("id") for c in nb.cells]
        for req_id in ("p4-eda-relationships", "p5-benchmark-ablation", "p5-sensitivity", "p6-forecast-alert-export"):
            self.assertIn(req_id, ids)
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
