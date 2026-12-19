"""
runner.py
=========
Điều phối toàn bộ pipeline Pha 2–6 từ dữ liệu thô TP.HCM tới mô hình, kiểm chứng CV,
nhạy cảm sáp nhập, lan truyền sai số nhãn, dự báo log-PI và xuất JSON tổng hợp.
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from src import paths

try:
    from src.mongo_data_service import mongo_data_service
except ImportError:
    mongo_data_service = None

from .config import (
    CV_STEP_MONTHS,
    FEATURE_SELECTION_RATIONALE,
    FEATURE_SETS,
    FORECAST_TARGETS,
    LABEL_WEIGHT_SIGMA0,
    MIN_TRAIN_MONTHS,
    MULTI_SEEDS,
    NEW_ONLY_SUBREGIONS,
    OLD_AREA_KM2,
    PI_OUTER_LEVEL,
    PI_PRIMARY_LEVEL,
    PRIMARY_FEATURES,
    START_YEAR,
    to_json_safe,
)
from .data_pipeline import (
    build_consistent_13station_climate_and_features,
    compute_eda_relationships,
    compute_feature_diagnostics,
    compute_mom_and_loyo_backtest,
    load_hcdc_excel,
    reconstruct_series_and_population,
    run_leave_weeks_out_backtest,
)
from .significance import build_significance_report
from .evaluation import (
    collect_rolling_multistep_log_residuals,
    compute_xai_suite,
    evaluate_cv_benchmark,
    evaluate_locked_holdout_once,
    forecast_recursive_with_log_pi,
    run_cv_ablation_study,
    run_label_uncertainty_sensitivity,
    run_merger_sensitivity_analysis,
)


def run_full_experiment(
    *,
    excel_path: Path = paths.HCMC_OFFICIAL_CASES_XLSX,
    station_weather_path: Path = paths.HCMC_STATION_RAIN_CSV,
    adm1_path: Path = paths.POP_DATA_FILE,
    pop_density_path: Path = paths.PROJECT_ROOT / "data" / "population" / "population_density_3years.csv",
    flood_zones_path: Path = paths.HCMC_FLOOD_ZONES_GEOJSON,
    district_breakdown_path: Path = paths.DISTRICT_CSV,
    output_json_path: Optional[Path] = paths.HCMC_EXPERIMENT_V2_SUMMARY_JSON,
    features: Optional[List[str]] = None,
    seeds: Sequence[int] = MULTI_SEEDS,
) -> Dict[str, Any]:
    """Chạy khép kín 6 pha thực nghiệm dự báo SXH TP.HCM và (tùy chọn) ghi file JSON tổng hợp."""
    use_features = list(features or PRIMARY_FEATURES)

    # Pha 2: Kiểm kê HCDC
    excel_audit = load_hcdc_excel(excel_path, start_year=START_YEAR)
    weekly_df = excel_audit["weekly_df"]
    monthly_df = excel_audit["monthly_df"]
    audit_rows = excel_audit["audit_rows"]
    piv_obs = excel_audit["piv_obs"]
    piv_src = excel_audit["piv_src"]
    piv_nw = excel_audit["piv_nw"]

    # Pha 3: Leave-Weeks-Out, % MoM LOYO Backtest & Dân số
    rep_bt_summary_df, rep_week_sigma = run_leave_weeks_out_backtest(weekly_df, monthly_df)
    mom_info = compute_mom_and_loyo_backtest(weekly_df, monthly_df, excel_audit["piv_eff"], piv_nw)
    recon = reconstruct_series_and_population(
        excel_audit=excel_audit,
        rep_week_sigma=rep_week_sigma,
        mom_info=mom_info,
        adm1_path=adm1_path,
        pop_density_path=pop_density_path,
    )
    ts_df = recon["ts_df"]
    ts_lookup = recon["ts_lookup"]
    filled_piv = recon["filled_piv"]
    imputed_errors_df = recon["imputed_errors_df"]

    # Pha 4A: Khí hậu ĐỒNG NHẤT trên 13 trạm TP.HCM lõi + kiểm toán 13 vs 28 trạm
    feat_bundle = build_consistent_13station_climate_and_features(
        ts_df=ts_df,
        station_weather_path=station_weather_path,
        flood_zones_path=flood_zones_path,
        old_dist_pop=recon["old_dist_pop"],
        hcmc_dist_pop=recon["hcmc_dist_pop"],
        start_year=START_YEAR,
    )
    model_df = feat_bundle["model_df"]
    df_clean = feat_bundle["df_clean"]
    train_df = feat_bundle["train_df"]
    test_df = feat_bundle["test_df"]
    stations_meta = feat_bundle["stations_meta"]

    # Pha 4B & 4C: EDA & Chẩn đoán Spearman / VIF (CHỈ trên train_df để không rò rỉ Holdout)
    eda_bundle = compute_eda_relationships(model_df, district_breakdown_path, recon["hcmc_dist_pop"], start_year=START_YEAR)
    diag_df, spearman_mat = compute_feature_diagnostics(train_df, use_features)
    diag_full_df, _ = compute_feature_diagnostics(train_df, FEATURE_SETS["S4_Legacy_All (10)"])

    # Pha 5A: Expanding CV lựa chọn mô hình CHỈ BẰNG CV + Ablation thuần CV
    cv_res = evaluate_cv_benchmark(train_df, ts_lookup, use_features, seeds=seeds)
    best_model_name = cv_res["best_model_name"]
    ablation_df = run_cv_ablation_study(
        df_clean=train_df,
        train_df=train_df,
        ts_lookup=ts_lookup,
        feature_sets=FEATURE_SETS,
        best_model_name=best_model_name,
        seeds=seeds,
        precomputed_primary_cv=cv_res if use_features == PRIMARY_FEATURES else None,
        primary_stage_name="S2_RainLag1 (5)",
    )

    # Báo cáo Holdout ĐÚNG MỘT LẦN sau khi đã chốt mô hình và đặc trưng từ CV
    ho_bench_df, ho_detail_df = evaluate_locked_holdout_once(train_df, test_df, ts_lookup, use_features, seeds=seeds)
    full_bench_df = (
        cv_res["cv_bench_df"]
        .merge(ho_bench_df, on="Mô hình", how="left")
        .sort_values(["CV_Real_MAPE (%)", "CV_Real_RMSE_log"])
        .reset_index(drop=True)
    )

    # Kiểm định ghép cặp ứng viên ML tốt nhất vs Persistence (chỉ số chính: CV tháng đủ 100%)
    significance = build_significance_report(cv_res["oof_detail_df"], best_model_name)

    # Phân tích nhạy cảm: (1) Loại hẳn giai đoạn hậu sáp nhập, (2) Lan truyền sai số nhãn
    merger_sens = run_merger_sensitivity_analysis(df_clean, ts_lookup, use_features, seeds=seeds)
    label_sens = run_label_uncertainty_sensitivity(
        train_df,
        ts_lookup,
        use_features,
        seeds=seeds,
        precomputed_unweighted_cv=cv_res,
    )

    # Pha 5B: XAI toàn cục (Ridge LinearSHAP + TreeSHAP + OOF Permutation Importance ngoài mẫu)
    xai_bundle = compute_xai_suite(df_clean, use_features, best_model_name, seeds=seeds, train_df=train_df)

    # Pha 6: Thu thập thặng dư log rolling đa bước -> Dự báo đệ quy kèm PI 80%/95% thang log
    residuals_by_h = collect_rolling_multistep_log_residuals(
        train_df=train_df,
        ts_lookup=ts_lookup,
        model_name=best_model_name,
        features=use_features,
        seeds=seeds,
        min_train=MIN_TRAIN_MONTHS,
        max_horizon=len(FORECAST_TARGETS),
    )
    fc_bundle = forecast_recursive_with_log_pi(
        df_clean=df_clean,
        ts_df=ts_df,
        model_df=model_df,
        climate_gis_df=feat_bundle["climate_gis_df"],
        clim_13_monthly=feat_bundle["clim_13_monthly"],
        get_population_and_density_fn=recon["get_population_and_density"],
        xai_bundle=xai_bundle,
        best_model_name=best_model_name,
        features=use_features,
        residuals_by_h=residuals_by_h,
        err_pct_latest=recon["err_pct_latest"],
        seeds=seeds,
        forecast_targets=FORECAST_TARGETS,
    )

    summary_payload = build_and_export_summary(
        excel_audit=excel_audit,
        rep_bt_summary_df=rep_bt_summary_df,
        mom_info=mom_info,
        recon=recon,
        feat_bundle=feat_bundle,
        eda_bundle=eda_bundle,
        diag_df=diag_df,
        diag_full_df=diag_full_df,
        spearman_mat=spearman_mat,
        cv_res=cv_res,
        ho_bench_df=ho_bench_df,
        ho_detail_df=ho_detail_df,
        full_bench_df=full_bench_df,
        best_model_name=best_model_name,
        ablation_df=ablation_df,
        significance=significance,
        merger_sens=merger_sens,
        label_sens=label_sens,
        xai_bundle=xai_bundle,
        fc_bundle=fc_bundle,
        use_features=use_features,
        seeds=seeds,
        output_json_path=output_json_path,
    )

    return {
        "features": use_features,
        "excel_audit": excel_audit,
        "rep_bt_summary_df": rep_bt_summary_df,
        "mom_info": mom_info,
        "recon": recon,
        "feat_bundle": feat_bundle,
        "eda_bundle": eda_bundle,
        "diag_df": diag_df,
        "diag_full_df": diag_full_df,
        "spearman_mat": spearman_mat,
        "cv_res": cv_res,
        "ho_bench_df": ho_bench_df,
        "ho_detail_df": ho_detail_df,
        "oof_detail_df": cv_res["oof_detail_df"],
        "full_bench_df": full_bench_df,
        "best_model_name": best_model_name,
        "ablation_df": ablation_df,
        "merger_sensitivity": merger_sens,
        "label_uncertainty_sensitivity": label_sens,
        "xai_bundle": xai_bundle,
        "residuals_by_h": residuals_by_h,
        "fc_bundle": fc_bundle,
        "summary_payload": summary_payload,
    }


def build_and_export_summary(
    *,
    excel_audit: Dict[str, Any],
    rep_bt_summary_df: pd.DataFrame,
    mom_info: Dict[str, Any],
    recon: Dict[str, Any],
    feat_bundle: Dict[str, Any],
    eda_bundle: Dict[str, Any],
    diag_df: pd.DataFrame,
    diag_full_df: pd.DataFrame,
    spearman_mat: pd.DataFrame,
    cv_res: Dict[str, Any],
    ho_bench_df: pd.DataFrame,
    ho_detail_df: pd.DataFrame,
    full_bench_df: pd.DataFrame,
    best_model_name: str,
    ablation_df: pd.DataFrame,
    significance: Dict[str, Any],
    merger_sens: Dict[str, Any],
    label_sens: Dict[str, Any],
    xai_bundle: Dict[str, Any],
    fc_bundle: Dict[str, Any],
    use_features: List[str],
    seeds: Sequence[int] = MULTI_SEEDS,
    output_json_path: Optional[Path] = paths.HCMC_EXPERIMENT_V2_SUMMARY_JSON,
) -> Dict[str, Any]:
    """Tổng hợp payload kết quả Pha 2–6 và xuất ra JSON (dùng chung cho runner và notebook tách bước)."""
    monthly_df = excel_audit["monthly_df"]
    audit_rows = excel_audit["audit_rows"]
    piv_obs = excel_audit["piv_obs"]
    piv_src = excel_audit["piv_src"]
    filled_piv = recon["filled_piv"]
    imputed_errors_df = recon["imputed_errors_df"]
    model_df = feat_bundle["model_df"]
    df_clean = feat_bundle["df_clean"]
    train_df = feat_bundle["train_df"]
    test_df = feat_bundle["test_df"]
    stations_meta = feat_bundle["stations_meta"]

    # Ma trận kiểm kê JSON
    audit_years = [int(r["Năm"]) for r in audit_rows]
    audit_months = list(range(1, 13))
    valid_ym = set(zip(monthly_df["year"].astype(int), monthly_df["month"].astype(int)))
    status_matrix, observed_matrix, filled_matrix = [], [], []
    for mo in audit_months:
        sr, obr, flr = [], [], []
        for yr in audit_years:
            if (yr, mo) not in valid_ym:
                sr.append(-1)
                obr.append(None)
                flr.append(None)
            else:
                src = str(piv_src.loc[mo, yr])
                rv = piv_obs.loc[mo, yr]
                fv = filled_piv.loc[mo, yr]
                sr.append(2 if src == "complete" else (1 if src == "rep_week" else 0))
                obr.append(float(rv) if pd.notna(rv) else None)
                flr.append(float(fv) if pd.notna(fv) else None)
        status_matrix.append(sr)
        observed_matrix.append(obr)
        filled_matrix.append(flr)

    sub_map = dict(zip(stations_meta["station"].astype(str), stations_meta["subregion"].astype(str)))
    best_row = full_bench_df.loc[full_bench_df["Mô hình"] == best_model_name].iloc[0]
    best_fc = fc_bundle["best_fc"]

    n_comp = int((monthly_df["data_source"] == "complete").sum())
    n_rep = int((monthly_df["data_source"] == "rep_week").sum())
    n_miss = int((monthly_df["data_source"] == "missing").sum())

    summary_payload: Dict[str, Any] = {
        "generated_at": datetime.datetime.now().isoformat(),
        "methodology": {
            "literature_anchor": "Hussain, Khan & Arsalan (2023), Pakistan Geographical Review 78(1):15-36",
            "training_window": f"{START_YEAR}-01 to 2026-11 (2023 excluded; {n_comp} complete + {n_rep} rep_week + {n_miss} imputed 02/2026)",
            "target_variable": "log(inc_pw) where inc_pw = weekly cases per 100,000 population",
            "merger_handling": "Population normalized pre/post 2025-07-01; climate harmonized strictly on the SAME 13 pre-merger HCMC stations; excluded 2025-06 transition only; pre-merger sensitivity reported",
            "features": use_features,
            "feature_set_name": "S2_RainLag1 (5)",
            "vif_computed_on": "train_df_only",
            "n_df_clean": int(len(df_clean)),
            "n_train": int(len(train_df)),
            "n_holdout": int(len(test_df)),
            "n_cv_folds": int(cv_res["n_cv_folds"]),
            "n_oof_all": int(cv_res["n_oof_all"]),
            "n_oof_real": int(cv_res["n_oof_real"]),
            "n_oof_complete": int(cv_res["n_oof_complete"]),
            "n_oof_strict": int(cv_res.get("n_oof_strict", cv_res["n_oof_complete"])),
        },
        "selection_protocol": {
            "selection_metric": "CV_Complete_MAPE (%)",
            "secondary_metric": "CV_Real_MAPE (%)",
            "tie_breaker": "CV_Real_RMSE_log",
            "best_overall_by_primary": cv_res["best_overall_name"],
            "holdout_used_in_selection": False,
            "holdout_evaluated_once": True,
            "baselines_included": True,
            "n_seeds_stochastic": len(seeds),
            "cv_min_train": MIN_TRAIN_MONTHS,
            "cv_step": CV_STEP_MONTHS,
        },
        "multi_seed_config": {
            "seeds": list(seeds),
            "n_seeds": len(seeds),
            "stochastic_models": ["MLPRegressor", "XGBoost Regressor", "RandomForestRegressor"],
        },
        "feature_selection_rationale": FEATURE_SELECTION_RATIONALE,
        "climate_13_vs_28_audit": feat_bundle["climate_13_vs_28_audit"],
        "imputation_backtest": {
            "n_real_months": int(len(mom_info["bt_df"])),
            "mae": round(mom_info["bt_mae"], 2),
            "rmse": round(mom_info["bt_rmse"], 2),
            "mape_pct": round(mom_info["bt_mape"], 2),
            "median_ape_pct": round(mom_info["median_ape"] * 100.0, 2),
        },
        "rep_week_backtest": rep_bt_summary_df.to_dict("records"),
        "feature_diagnostics": diag_df.to_dict("records"),
        "feature_diagnostics_full_candidates": diag_full_df.to_dict("records"),
        "benchmark_6_models": full_bench_df.to_dict("records"),
        "best_model": {
            "name": best_model_name,
            "selection_criterion": "CV_Complete_MAPE (%) (ML tốt nhất; mốc Persistence là tham chiếu bắt buộc)",
            "cv_real_mape_pct": float(best_row["CV_Real_MAPE (%)"]),
            "cv_real_mape_std": float(best_row["CV_Real_MAPE_std (%)"]),
            "cv_hstep_mape_pct": float(best_row["CV_hstep_MAPE (%)"]),
            "cv_complete_mape_pct": float(best_row["CV_Complete_MAPE (%)"]),
            "holdout_mape_pct": float(best_row["Holdout_MAPE (%)"]),
            "holdout_mape_std": float(best_row["Holdout_MAPE_std (%)"]),
            "holdout_locked_evaluated_once": True,
            "combined_mape_pct": float(best_row["CV_Real_MAPE (%)"]),
        },
        "holdout_locked_once": {
            "window": "08/2026–10/2026",
            "evaluated_after_model_selection": True,
            "rows": ho_bench_df.to_dict("records"),
        },
        "ablation_study": ablation_df.to_dict("records"),
        "model_significance": significance,
        "merger_sensitivity": {k: v for k, v in merger_sens.items() if k != "table_df"},
        "label_uncertainty_sensitivity": {
            **{k: v for k, v in label_sens.items() if k != "table_df"},
            "sigma0": LABEL_WEIGHT_SIGMA0,
        },
        "xai_global": xai_bundle["xai_global_df"].to_dict("records"),
        "xai_rank_agreement": xai_bundle.get("xai_rank_agreement", {}),
        "xai_local_forecast": {
            "method": fc_bundle["local_shap_label"],
            "base_log_inc": round(fc_bundle["local_base_val"], 4),
            "rows": fc_bundle["local_shap_df"].to_dict("records"),
        },
        "xai_local_occlusion_forecast": fc_bundle.get("local_occlusion_df", pd.DataFrame()).to_dict("records"),
        "model_spread_max_min": fc_bundle.get("model_spread_max_min", {}),
        "outbreak_alert_thresholds_inc_pw": {
            "basis": "empirical_real_months_only_illustrative",
            "q50_medium": round(fc_bundle["q50"], 4),
            "q75_high": round(fc_bundle["q75"], 4),
            "q90_very_high": round(fc_bundle["q90"], 4),
            "equiv_4w_cases_2027_high": round(fc_bundle["thr_high_4w"], 0),
            "equiv_4w_cases_2027_very_high": round(fc_bundle["thr_vhigh_4w"], 0),
            "advisory": "Nhãn cảnh báo phân vị tính trên tháng thực tế (chỉ minh họa thực nghiệm) và mang tính tham khảo khi điểm dự báo gần ngưỡng hoặc PI 80% cắt qua ranh giới.",
        },
        "prediction_interval_meta": fc_bundle["pi_meta"],
        "official_forecast": best_fc[
            [
                "year", "month", "Tháng dự báo", "Số tuần ISO", "Dân số dự kiến",
                "Tỷ suất inc_pw (/100k/tuần)", "Ca dự báo", "Ca dự báo std (seeds)", "Ca/tuần",
                "Sai số (± ca)", "Sai số (± %)", "lower", "upper", "lower_95", "upper_95",
                "lower_inc_pw_80", "upper_inc_pw_80", "So với T11/2026", "Cảnh báo dịch",
                "near_threshold", "crossed_thresholds", "interval_tier_range", "advisory_note",
            ]
        ].to_dict("records"),
        "model_comparison_forecasts": {
            m_name: df_f[
                [
                    "year", "month", "Tháng dự báo", "Số tuần ISO",
                    "Tỷ suất inc_pw (/100k/tuần)", "Ca dự báo", "Ca dự báo std (seeds)",
                    "Ca/tuần", "Cảnh báo dịch",
                ]
            ].to_dict("records")
            for m_name, df_f in fc_bundle["all_forecasts"].items()
        },
        "raw_data_audit": {
            "years": audit_years,
            "months": audit_months,
            "annual_summary": [
                {
                    "year": int(r["Năm"]),
                    "total_months": int(r["Tổng số tháng"]),
                    "observed_months": int(r["Tháng đủ số liệu"]),
                    "rep_week_months": int(r["Tháng có tuần đại diện"]),
                    "missing_months": int(r["Tháng trống"]),
                    "annual_total": None if pd.isna(r["Mốc tích lũy cuối"]) else float(r["Mốc tích lũy cuối"]),
                    "scope": str(r["Địa giới"]),
                }
                for r in audit_rows
            ],
            "status_matrix": status_matrix,
            "observed_matrix": observed_matrix,
            "filled_matrix": filled_matrix,
        },
        "mom_seasonality": mom_info["rate_summary"].to_dict("records"),
        "imputation_backtest_detail": mom_info["bt_df"].to_dict("records"),
        "imputed_months_detail": imputed_errors_df[
            [
                "year", "month", "Tháng/Năm", "Địa giới", "Loại xử lý",
                "Ước lượng thuần % MoM", "Số ca suy ra (Ràng buộc)",
                "Sai số (± ca)", "Sai số (± %)", "lower", "upper", "Ràng buộc / Ghi chú",
            ]
        ].to_dict("records"),
        "population_merger_summary": {
            "merger_date": "2025-07-01",
            "old_area_km2": float(OLD_AREA_KM2),
            "new_area_km2": round(float(recon["new_area_km2"]), 2),
            "pop_old_2024": round(float(recon["pop_old_2024"]), 0),
            "pop_new_2024": round(float(recon["pop_new_2024"]), 0),
            "density_old_2024": round(float(recon["pop_old_2024"] / OLD_AREA_KM2), 1),
            "density_new_2024": round(float(recon["pop_new_2024"] / recon["new_area_km2"]), 1),
            "cagr_old_pct": round(float(recon["cagr_old"] * 100.0), 2),
            "cagr_new_pct": round(float(recon["cagr_new"] * 100.0), 2),
        },
        "station_weights": {
            "old_13": [
                {
                    "station": str(k),
                    "subregion": sub_map.get(str(k), ""),
                    "weight_pct": round(float(v * 100.0), 2),
                    "is_new_station": False,
                    "primary_consistent_network": True,
                }
                for k, v in sorted(feat_bundle["weights_old"].items(), key=lambda kv: kv[1], reverse=True)
            ],
            "new_28": [
                {
                    "station": str(k),
                    "subregion": sub_map.get(str(k), ""),
                    "weight_pct": round(float(v * 100.0), 2),
                    "is_new_station": sub_map.get(str(k), "") in NEW_ONLY_SUBREGIONS,
                    "audit_comparison_only": True,
                }
                for k, v in sorted(feat_bundle["weights_new"].items(), key=lambda kv: kv[1], reverse=True)
            ],
        },
        "historical_series_2024_2026": [
            {
                "date": row["date"].strftime("%Y-%m-%d"),
                "year": int(row["year"]),
                "month": int(row["month"]),
                "cases": float(row["cases"]),
                "data_source": str(row["data_source"]),
                "is_complete": bool(row["is_complete"]),
                "is_imputed": bool(row["is_imputed"]),
                "strict_real": bool(row["strict_real"]),
                "err_abs": None if pd.isna(row["Sai số (± ca)"]) else float(row["Sai số (± ca)"]),
                "sample_weight": float(row["sample_weight"]),
                "n_weeks": int(row["n_weeks"]),
                "n_obs_weeks": int(row["n_obs_weeks"]),
                "population": float(row["population"]),
                "inc_pw": float(row["inc_pw"]),
                "rain_w": float(row["rain_w"]),
                "aedes_score": float(row["aedes_score"]),
                "flood_risk": float(row["flood_risk"]),
                "pop_density": float(row["pop_density"]),
                "temp_w": float(row["temp_w"]),
                "hum_w": float(row["hum_w"]),
                "heavy_rain_days_w": float(row["heavy_rain_days_w"]),
                "max_daily_rain_w": float(row["max_daily_rain_w"]),
                "tide_factor": float(row["tide_factor"]),
                "n_stations_used": int(row["n_stations_used"]),
                "is_transition": bool(row["is_transition"]),
                "lower": None if pd.isna(row["lower"]) else float(row["lower"]),
                "upper": None if pd.isna(row["upper"]) else float(row["upper"]),
            }
            for _, row in model_df.iterrows()
        ],
        "holdout_detail": ho_detail_df.drop(columns=["date"]).to_dict("records"),
        "spearman_matrix": {
            "labels": list(spearman_mat.columns),
            "values": np.round(spearman_mat.values, 2).tolist(),
        },
        "shap_beeswarm": xai_bundle["shap_beeswarm"],
        "eda_relationships": eda_bundle["payload"],
        "eda_robustness": eda_bundle["payload"].get("eda_robustness", []),
        "cv_oof_detail": cv_res["oof_detail_df"].drop(columns=["date"]).to_dict("records"),
    }

    safe_payload = to_json_safe(summary_payload)
    if output_json_path is not None:
        output_json_path.parent.mkdir(parents=True, exist_ok=True)
        output_json_path.write_text(
            json.dumps(safe_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        assert output_json_path.exists(), "Không xuất được file JSON tổng hợp."

    if mongo_data_service is not None and getattr(mongo_data_service, "is_connected", False):
        try:
            mongo_data_service.save_json_document("hcmc_experiment_v2_summary", safe_payload)
        except Exception:
            pass

    return summary_payload
