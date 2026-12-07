"""
src/dengue_experiment
=====================
Package mô-đun hóa quy trình thực nghiệm dự báo Sốt xuất huyết TP.HCM:
- `config`: hằng số, tập đặc trưng rút gọn S2 (5 biến) & hàm thuần miền.
- `data_pipeline`: nạp HCDC Excel, kiểm chứng Leave-Weeks-Out / LOYO, khí hậu đồng nhất 13 trạm & EDA.
- `baselines`: Persistence, Seasonal-Naive, Seasonal Mean, ETS (AICc), ARIMA (AICc).
- `evaluation`: Expanding CV chọn mô hình đa seed, Holdout khóa báo cáo 1 lần, nhạy cảm & PI thang log.
- `plotting`: bộ biểu đồ Plotly cho notebook.
- `runner`: điều phối pipeline đầu cuối & xuất JSON tổng hợp.
"""
from .baselines import BASELINE_NAMES, fit_predict_arima, fit_predict_ets, forecast_baseline_fold, predict_ar1
from .config import (
    CV_STEP_MONTHS,
    FEATURE_SELECTION_RATIONALE,
    FEATURE_SETS,
    FORECAST_TARGETS,
    MIN_TRAIN_MONTHS,
    MULTI_SEEDS,
    PI_OUTER_LEVEL,
    PI_PRIMARY_LEVEL,
    PRIMARY_FEATURES,
    START_YEAR,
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
from .evaluation import (
    ALL_MODEL_NAMES,
    ML_MODEL_NAMES,
    collect_rolling_multistep_log_residuals,
    compute_local_occlusion,
    compute_oof_permutation_importance,
    compute_xai_suite,
    evaluate_cv_benchmark,
    evaluate_locked_holdout_once,
    forecast_recursive_with_log_pi,
    run_cv_ablation_study,
    run_label_uncertainty_sensitivity,
    run_merger_sensitivity_analysis,
)
from .plotting import (
    build_notebook_figures,
    plot_phase2_audit,
    plot_phase3_imputation_and_pop,
    plot_phase3_mom_backtest,
    plot_phase4_climate_eda_diag,
    plot_phase5_benchmark_sensitivity_xai,
    plot_phase6_forecast_and_yoy,
)
from .runner import build_and_export_summary, run_full_experiment
from .significance import build_significance_report

__all__ = [
    "ALL_MODEL_NAMES",
    "BASELINE_NAMES",
    "CV_STEP_MONTHS",
    "FEATURE_SELECTION_RATIONALE",
    "FEATURE_SETS",
    "FORECAST_TARGETS",
    "MIN_TRAIN_MONTHS",
    "ML_MODEL_NAMES",
    "MULTI_SEEDS",
    "PI_OUTER_LEVEL",
    "PI_PRIMARY_LEVEL",
    "PRIMARY_FEATURES",
    "START_YEAR",
    "build_and_export_summary",
    "build_consistent_13station_climate_and_features",
    "build_notebook_figures",
    "build_significance_report",
    "collect_rolling_multistep_log_residuals",
    "compute_eda_relationships",
    "compute_feature_diagnostics",
    "compute_local_occlusion",
    "compute_mom_and_loyo_backtest",
    "compute_oof_permutation_importance",
    "compute_xai_suite",
    "evaluate_cv_benchmark",
    "evaluate_locked_holdout_once",
    "fit_predict_arima",
    "fit_predict_ets",
    "forecast_baseline_fold",
    "forecast_recursive_with_log_pi",
    "load_hcdc_excel",
    "plot_phase2_audit",
    "plot_phase3_imputation_and_pop",
    "plot_phase3_mom_backtest",
    "plot_phase4_climate_eda_diag",
    "plot_phase5_benchmark_sensitivity_xai",
    "plot_phase6_forecast_and_yoy",
    "predict_ar1",
    "reconstruct_series_and_population",
    "run_cv_ablation_study",
    "run_full_experiment",
    "run_label_uncertainty_sensitivity",
    "run_leave_weeks_out_backtest",
    "run_merger_sensitivity_analysis",
]
