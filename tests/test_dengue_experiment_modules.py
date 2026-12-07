"""
test_dengue_experiment_modules.py
=================================
Kiểm thử đơn vị cho gói `src/dengue_experiment/`:
- 5 baselines chuỗi thời gian (Persistence, Seasonal-Naive, ETS AICc, ARIMA AICc, Seasonal Mean)
- Lựa chọn mô hình chỉ bằng Expanding-Window CV (bất biến trước Holdout) & đa seed mean ± std
- Khoảng dự báo Student-t bất đối xứng trên thang log & cờ cảnh báo tham khảo gần ngưỡng
- Khí hậu đồng nhất 13 trạm, sensitivity tiền sáp nhập & lan truyền sai số nhãn 4 chế độ.
"""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src.dengue_experiment import baselines, config, evaluation  # noqa: E402


def _make_synthetic_df(n_months: int = 24, start_year: int = 2024, start_month: int = 1) -> tuple[pd.DataFrame, dict]:
    rows = []
    ts_lookup = {}
    y, m = start_year, start_month
    for i in range(n_months):
        n_w = config.count_iso_weeks(y, m)
        pop = 9_900_000.0 if (y < 2025 or (y == 2025 and m < 7)) else 14_100_000.0
        # Sóng mùa vụ thực tế trên thang log + nhiễu nhẹ tất định
        seasonal = 1.6 + 0.55 * np.sin(2.0 * np.pi * (m - 7) / 12.0) + 0.015 * i
        inc_pw = float(np.exp(seasonal))
        cases = inc_pw * (pop / 100_000.0) * n_w
        if i % 6 == 4:
            src, is_imp, rel_err = "rep_week", False, 0.045
        elif i == n_months - 5:
            src, is_imp, rel_err = "imputed", True, 0.16
        else:
            src, is_imp, rel_err = "complete", False, 0.0
        sigma_log = float(np.sqrt(np.log1p(rel_err ** 2)))
        sw = float(1.0 / (1.0 + (rel_err / config.LABEL_WEIGHT_SIGMA0) ** 2))
        rain_lag1 = 150.0 + 110.0 * max(0.0, np.sin(2.0 * np.pi * (m - 5) / 12.0))
        rows.append({
            "year": y,
            "month": m,
            "date": pd.Timestamp(year=y, month=m, day=1) + pd.offsets.MonthEnd(0),
            "n_weeks": n_w,
            "population": pop,
            "pop_density": pop / config.OLD_AREA_KM2,
            "cases": cases,
            "inc_pw": inc_pw,
            "y_log_inc": float(seasonal),
            "data_source": src,
            "is_complete": src == "complete",
            "is_imputed": is_imp,
            "rel_err": rel_err,
            "sigma_log": sigma_log,
            "sample_weight": sw,
            "month_sin": float(np.sin(2.0 * np.pi * m / 12.0)),
            "month_cos": float(np.cos(2.0 * np.pi * m / 12.0)),
            "rain_w": rain_lag1 + 10.0,
            "heavy_rain_days_w": max(0.0, rain_lag1 / 45.0),
            "aedes_score": 60.0 + 0.1 * rain_lag1,
            "flood_risk": 35.0 + 0.15 * rain_lag1,
            "rain_lag1": rain_lag1,
            "rain_lag2": rain_lag1 * 0.9,
            "heavy_rain_days_lag1": max(0.0, rain_lag1 / 50.0),
            "aedes_score_lag1": 58.0 + 0.1 * rain_lag1,
            "flood_risk_lag1": 34.0 + 0.15 * rain_lag1,
            "n_stations_used": 13,
        })
        ts_lookup[(y, m)] = float(seasonal)
        m += 1
        if m > 12:
            m = 1
            y += 1
    df = pd.DataFrame(rows)
    df["log_inc_lag1"] = df["y_log_inc"].shift(1)
    df["log_inc_lag2"] = df["y_log_inc"].shift(2)
    df = df.dropna(subset=["log_inc_lag1", "log_inc_lag2"]).reset_index(drop=True)
    return df, ts_lookup


class TestDengueExperimentModules(unittest.TestCase):
    def test_all_five_baselines_finite_and_exact(self):
        df, ts_lookup = _make_synthetic_df(n_months=22)
        f_tr = df.iloc[:15].copy()
        f_va = df.iloc[15:18].copy()

        for b_name in baselines.BASELINE_NAMES:
            for mode in ("1step", "hstep"):
                preds = baselines.forecast_baseline_fold(b_name, f_tr, f_va, ts_lookup, mode=mode)
                self.assertEqual(len(preds), len(f_va), msg=f"{b_name} ({mode}) length mismatch")
                self.assertTrue(np.all(np.isfinite(preds)), msg=f"{b_name} ({mode}) non-finite")
                self.assertTrue(np.all(np.exp(preds) > 0.0))

        pers_h = baselines.forecast_baseline_fold("Persistence (Lag-1)", f_tr, f_va, ts_lookup, mode="hstep")
        self.assertTrue(np.allclose(pers_h, float(f_tr["y_log_inc"].iloc[-1])))

        pers_1 = baselines.forecast_baseline_fold("Persistence (Lag-1)", f_tr, f_va, ts_lookup, mode="1step")
        self.assertTrue(np.allclose(pers_1, f_va["log_inc_lag1"].to_numpy(dtype=float)))

        snaive = baselines.forecast_baseline_fold("Seasonal-Naive (Lag-12)", f_tr, f_va, ts_lookup, mode="1step")
        expected_sn = np.array([ts_lookup[(int(r.year) - 1, int(r.month))] for r in f_va.itertuples()], dtype=float)
        self.assertTrue(np.allclose(snaive, expected_sn))

    def test_cv_only_selection_and_multiseed_std(self):
        df, ts_lookup = _make_synthetic_df(n_months=26)
        train_df = df.iloc[:-3].copy().reset_index(drop=True)
        test_a = df.iloc[-3:].copy().reset_index(drop=True)
        test_b = test_a.copy()
        test_b["cases"] = test_b["cases"] * 50.0
        test_b["y_log_inc"] = np.log(test_b["inc_pw"] * 50.0)

        seeds = (42, 101, 202)
        cv_res = evaluation.evaluate_cv_benchmark(
            train_df, ts_lookup, config.PRIMARY_FEATURES, seeds=seeds, min_train=12, step=3
        )
        bench_df = cv_res["cv_bench_df"]
        self.assertEqual(len(bench_df), len(evaluation.ALL_MODEL_NAMES))
        for b_name in baselines.BASELINE_NAMES:
            self.assertIn(b_name, bench_df["Mô hình"].tolist())
        ml_rows = bench_df.loc[bench_df["Mô hình"].isin(evaluation.ML_MODEL_NAMES)].copy()
        ml_rows["_p"] = ml_rows["CV_Complete_MAPE (%)"].fillna(ml_rows["CV_Real_MAPE (%)"])
        expected_winner = str(ml_rows.sort_values(["_p", "CV_Real_RMSE_log"]).iloc[0]["Mô hình"])
        self.assertEqual(cv_res["best_model_name"], expected_winner)
        self.assertIn(cv_res["best_overall_name"], bench_df["Mô hình"].tolist())

        for sm in evaluation.STOCHASTIC_MODELS:
            row = bench_df.loc[bench_df["Mô hình"] == sm].iloc[0]
            self.assertEqual(int(row["n_seeds"]), len(seeds))
            self.assertGreaterEqual(float(row["CV_Real_MAPE_std (%)"]), 0.0)

        # Holdout evaluation is post-hoc and never alters CV selection
        ho_a, _ = evaluation.evaluate_locked_holdout_once(train_df, test_a, ts_lookup, config.PRIMARY_FEATURES, seeds=seeds)
        ho_b, _ = evaluation.evaluate_locked_holdout_once(train_df, test_b, ts_lookup, config.PRIMARY_FEATURES, seeds=seeds)
        self.assertNotEqual(ho_a["Holdout_MAPE (%)"].tolist(), ho_b["Holdout_MAPE (%)"].tolist())

    def test_log_pi_asymmetry_and_near_threshold_advisory(self):
        df, ts_lookup = _make_synthetic_df(n_months=28)
        ts_df = df.copy()
        model_df = df.copy()
        clim_gis = df[["year", "month", "rain_w", "heavy_rain_days_w", "aedes_score", "flood_risk"]].copy()
        # Bảo đảm có mốc 10/2026 và 11/2026 cho future_exo
        clim_gis.loc[len(clim_gis) - 2, ["year", "month"]] = [2026, 10]
        clim_gis.loc[len(clim_gis) - 1, ["year", "month"]] = [2026, 11]
        clim_13 = df.groupby("month", as_index=True)[["rain_w", "heavy_rain_days_w", "aedes_score", "flood_risk"]].mean()

        xai_bundle = evaluation.compute_xai_suite(df, config.PRIMARY_FEATURES, "Ridge Regression", seeds=(42, 101))
        residuals_by_h = {
            1: [-0.30, 0.25, -0.15, 0.32, -0.18],
            2: [-0.42, 0.35, -0.22, 0.44, -0.28],
            3: [-0.50, 0.42, -0.30, 0.52, -0.36],
        }
        fc_bundle = evaluation.forecast_recursive_with_log_pi(
            df_clean=df,
            ts_df=ts_df,
            model_df=model_df,
            climate_gis_df=clim_gis,
            clim_13_monthly=clim_13,
            get_population_and_density_fn=lambda yr, m: (14_200_000.0, 2100.0),
            xai_bundle=xai_bundle,
            best_model_name="Ridge Regression",
            features=config.PRIMARY_FEATURES,
            residuals_by_h=residuals_by_h,
            err_pct_latest=0.04,
            seeds=(42, 101),
            forecast_targets=config.FORECAST_TARGETS,
        )
        best_fc = fc_bundle["best_fc"]
        self.assertEqual(len(best_fc), 3)
        for row in best_fc.itertuples():
            c_hat = float(best_fc.loc[row.Index, "Ca dự báo"])
            lo80 = float(row.lower)
            hi80 = float(row.upper)
            lo95 = float(row.lower_95)
            hi95 = float(row.upper_95)
            self.assertGreater(lo95, 0.0)
            self.assertLessEqual(lo95, lo80)
            self.assertLessEqual(lo80, c_hat)
            self.assertLessEqual(c_hat, hi80)
            self.assertLessEqual(hi80, hi95)
            # Bất đối xứng dương tự nhiên khi exp(z ± half_log)
            self.assertGreater(hi80 - c_hat, c_hat - lo80)
            if bool(row.near_threshold):
                self.assertIn("tham khảo", str(row.advisory_note).lower())

    def test_paired_significance_block_bootstrap(self):
        from src.dengue_experiment import significance

        rng = np.random.default_rng(0)
        n = 14
        actual = np.exp(rng.normal(8.0, 0.3, n))
        oof = pd.DataFrame({
            "Thực tế": actual,
            "data_source": ["complete"] * 10 + ["rep_week"] * 4,
            "is_imputed": [False] * n,
            "Persistence (Lag-1)": actual * np.exp(rng.normal(0, 0.3, n)),
            "Ridge Regression": actual * np.exp(rng.normal(0, 0.3, n)),
        })
        rep = significance.build_significance_report(oof, "Ridge Regression")
        self.assertEqual({c["subset"] for c in rep["comparisons"]}, {"complete", "real"})
        for c in rep["comparisons"]:
            lo, hi = c["ci95_diff_ape_pp"]
            self.assertLessEqual(lo, hi)
            self.assertEqual(c["a_wins"] + c["b_wins"] + c["ties"], c["n_months"])
        again = significance.build_significance_report(oof, "Ridge Regression")
        self.assertEqual(rep, again)

        # Ứng viên hoàn hảo phải thắng có ý nghĩa
        oof["Ridge Regression"] = actual
        better = significance.build_significance_report(oof, "Ridge Regression")
        self.assertEqual(better["verdict_code"], "candidate_significantly_better")
        self.assertTrue(better["accepted_over_persistence"])

    def test_merger_and_label_uncertainty_sensitivity(self):
        df, ts_lookup = _make_synthetic_df(n_months=26, start_year=2024, start_month=1)
        ms = evaluation.run_merger_sensitivity_analysis(df, ts_lookup, config.PRIMARY_FEATURES, seeds=(42, 101))
        self.assertTrue(str(ms["window"]).endswith("05/2025"))
        self.assertGreater(int(ms["n_pre_merger_months"]), 0)
        self.assertEqual(len(ms["table"]), len(evaluation.ALL_MODEL_NAMES))

        lu = evaluation.run_label_uncertainty_sensitivity(df, ts_lookup, config.PRIMARY_FEATURES, seeds=(42, 101))
        self.assertEqual(len(lu["best_model_by_regime"]), 4)
        lu_df = lu["table_df"]
        pers_row = lu_df.loc[lu_df["Mô hình"] == "Persistence (Lag-1) [Baseline]"].iloc[0]
        vals = {
            float(pers_row[c])
            for c in lu_df.columns
            if c.endswith("(CV Complete MAPE %)")
        }
        self.assertEqual(len(vals), 1, msg="Persistence baseline must be invariant across label-noise regimes")


if __name__ == "__main__":
    unittest.main()
