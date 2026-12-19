"""
evaluation.py
=============
Kiểm chứng Expanding-Window CV công bằng trên 10 mô hình (5 baselines + 5 ML),
chọn mô hình CHỈ BẰNG CV (đa seed báo cáo mean ± std), đánh giá Holdout ĐÚNG MỘT LẦN,
kiểm chứng nhạy cảm mốc sáp nhập & lan truyền sai số nhãn, XAI SHAP/PermImp,
và dự báo đệ quy kèm khoảng bất định bất đối xứng chuẩn Student-t trên thang log.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import xgboost as xgb
from scipy import stats
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR

from .baselines import BASELINE_NAMES, forecast_baseline_fold
from .config import (
    CV_STEP_MONTHS,
    FORECAST_TARGETS,
    MIN_TRAIN_MONTHS,
    MULTI_SEEDS,
    PI_OUTER_LEVEL,
    PI_PRIMARY_LEVEL,
    RANDOM_STATE,
    THRESHOLD_PROXIMITY_PCT,
    compute_smape,
    count_iso_weeks,
)
from .data_pipeline import compute_feature_diagnostics


ML_MODEL_NAMES: Tuple[str, ...] = (
    "Ridge Regression",
    "SVR (RBF)",
    "MLPRegressor",
    "XGBoost Regressor",
    "RandomForestRegressor",
)

ALL_MODEL_NAMES: Tuple[str, ...] = BASELINE_NAMES + ML_MODEL_NAMES
STOCHASTIC_MODELS = {"MLPRegressor", "XGBoost Regressor", "RandomForestRegressor"}


def build_ml_model(name: str, seed: int = RANDOM_STATE) -> Any:
    """Khởi tạo một mô hình ML cụ thể với seed xác định."""
    if name == "Ridge Regression":
        # Ridge Regression (Hồi quy tuyến tính điều chuẩn L2):
        # 1) Gói StandardScaler + Ridge vào Pipeline để fit scaler CHỈ trên tập train từng fold (tránh rò rỉ dữ liệu).
        # 2) StandardScaler đưa các biến khác thang đo (log_inc_lag1/2, month_sin/cos, rain_lag1) về mean=0, std=1
        #    giúp hình phạt L2 (alpha * ||w||_2^2) tác động công bằng lên mọi hệ số.
        # 3) Ridge(alpha=5.0) tối ưu: sum((y - y_hat)^2) + 5.0 * sum(w_j^2), co nhỏ trọng số các biến có đa cộng tuyến
        #    nên rất ổn định trên chuỗi dịch tễ ngắn (N ~ 28 tháng).
        return Pipeline([("scaler", StandardScaler()), ("model", Ridge(alpha=5.0))])
    if name == "SVR (RBF)":
        return Pipeline([("scaler", StandardScaler()), ("model", SVR(kernel="rbf", C=3.0, epsilon=0.05))])
    if name == "MLPRegressor":
        return Pipeline([
            ("scaler", StandardScaler()),
            ("model", MLPRegressor(hidden_layer_sizes=(16,), alpha=2.0, max_iter=3000, random_state=seed)),
        ])
    if name == "XGBoost Regressor":
        # XGBoost Regressor (Extreme Gradient Boosting - GBDT):
        # - Xây dựng tuần tự 80 cây hồi quy nông (max_depth=3); mỗi cây học gradient bậc 1 & bậc 2 của phần dư
        #   trước đó để tối ưu sai số bình phương có điều chuẩn trên trọng số lá.
        # - Cây quyết định chia theo ngưỡng nên KHÔNG cần StandardScaler.
        # - Bộ siêu tham số kiềm chế overfitting cho mẫu nhỏ:
        #   * learning_rate=0.05: thu nhỏ bước cộng của mỗi cây (shrinkage).
        #   * subsample=0.8 & colsample_bytree=0.8: lấy mẫu ngẫu nhiên 80% dòng/cột mỗi cây -> tạo tính ngẫu nhiên
        #     nên mô hình thuộc STOCHASTIC_MODELS và được chạy đa seed (10 seeds).
        #   * reg_alpha=0.5 (phạt L1), reg_lambda=2.0 (phạt L2 trên lá): giữ cấu trúc cây gọn, tránh khớp nhiễu.
        return xgb.XGBRegressor(
            n_estimators=80,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_alpha=0.5,
            reg_lambda=2.0,
            random_state=seed,
            n_jobs=1,
            verbosity=0,
        )
    if name == "RandomForestRegressor":
        return RandomForestRegressor(
            n_estimators=200,
            max_depth=4,
            min_samples_leaf=2,
            random_state=seed,
        )
    raise ValueError(f"Mô hình ML không hỗ trợ: {name}")


def _fit_ml_model(
    m_name: str,
    model: Any,
    x_tr: np.ndarray,
    y_tr: np.ndarray,
    sample_weight: Optional[np.ndarray] = None,
    seed: int = RANDOM_STATE,
) -> Any:
    """Huấn luyện ML có hỗ trợ truyền trọng số sai số nhãn (gồm resample có seed cho MLP)."""
    if sample_weight is None:
        model.fit(x_tr, y_tr)
        return model

    sw = np.asarray(sample_weight, dtype=float)
    sw = np.where(np.isfinite(sw) & (sw > 0.0), sw, 1.0)
    if m_name == "MLPRegressor":
        probs = sw / sw.sum()
        rng = np.random.default_rng(seed + 7919)
        idx = rng.choice(len(y_tr), size=len(y_tr), replace=True, p=probs)
        model.fit(x_tr[idx], y_tr[idx])
    # Khi bật sample_weight (trọng số nghịch đảo phương sai cho tháng thiếu tuần/ước lượng):
    # - Ridge nằm trong Pipeline nên phải truyền qua cú pháp bước con `model__sample_weight=sw`.
    # - XGBoost Regressor đứng độc lập nên nhận trực tiếp `sample_weight=sw` (nhánh else).
    elif isinstance(model, Pipeline):
        model.fit(x_tr, y_tr, model__sample_weight=sw)
    else:
        model.fit(x_tr, y_tr, sample_weight=sw)
    return model

def _cases_from_log_inc(log_inc: np.ndarray, df_sub: pd.DataFrame) -> np.ndarray:
    pop = df_sub["population"].to_numpy(dtype=float)
    n_w = df_sub["n_weeks"].to_numpy(dtype=float)
    return np.exp(np.asarray(log_inc, dtype=float)) * (pop / 100_000.0) * n_w

def _compute_metrics(
    yt_c: np.ndarray,
    yp_c: np.ndarray,
    yt_l: np.ndarray,
    yp_l: np.ndarray,
    mask: np.ndarray,
    inc_true: np.ndarray,
    inc_pred: np.ndarray,
) -> Dict[str, float]:
    if not np.any(mask):
        return {
            "mape": np.nan,
            "mae": np.nan,
            "rmse": np.nan,
            "mae_log": np.nan,
            "bias_log": np.nan,
            "rmse_log": np.nan,
            "rmse_inc": np.nan,
            "r2": np.nan,
        }
    yt, yp = yt_c[mask], yp_c[mask]
    yl, pl = yt_l[mask], yp_l[mask]
    it, ip = inc_true[mask], inc_pred[mask]
    err_log = pl - yl
    return {
        "mape": float(np.mean(np.abs((yt - yp) / yt)) * 100.0),
        "mae": float(mean_absolute_error(yt, yp)),
        "rmse": float(np.sqrt(mean_squared_error(yt, yp))),
        "mae_log": float(np.mean(np.abs(err_log))),
        "bias_log": float(np.mean(err_log)),
        "rmse_log": float(np.sqrt(mean_squared_error(yl, pl))),
        "rmse_inc": float(np.sqrt(mean_squared_error(it, ip))),
        "r2": float(r2_score(yt, yp)) if len(yt) >= 2 else np.nan,
    }


def _recursive_ml_fold(
    model: Any,
    f_tr: pd.DataFrame,
    f_va: pd.DataFrame,
    features: List[str],
) -> np.ndarray:
    """Dự báo đệ quy đa bước trong phạm vi một fold CV/Holdout (cập nhật lag1/lag2 bằng giá trị dự báo)."""
    # Khởi tạo bộ đệm từ 2 tháng thực cuối cùng của tập train (log(inc_pw)); dùng chung cho cả Ridge và XGBoost.
    buf = list(f_tr["y_log_inc"].to_numpy(dtype=float)[-2:])
    preds: List[float] = []
    for row in f_va.itertuples():
        vec = []
        for col in features:
            if col == "log_inc_lag1":
                vec.append(buf[-1])
            elif col == "log_inc_lag2":
                vec.append(buf[-2])
            else:
                vec.append(float(getattr(row, col)))
        # Dự báo 1 bước trên thang log(inc_pw) rồi đẩy ngược vào buf để làm lag1/lag2 cho bước tiếp theo.
        p = float(model.predict(np.asarray([vec], dtype=float))[0])
        preds.append(p)
        buf.append(p)
    return np.asarray(preds, dtype=float)


def evaluate_cv_benchmark(
    train_df: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    features: List[str],
    seeds: Sequence[int] = MULTI_SEEDS,
    min_train: int = MIN_TRAIN_MONTHS,
    step: int = CV_STEP_MONTHS,
    sample_weight_col: Optional[str] = None,
    label_noise_mc: bool = False,
    complete_targets_only: bool = False,
    precomputed_baselines: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Expanding-Window CV công bằng cho toàn bộ 10 mô hình (5 baselines + 5 ML).
    Lựa chọn mô hình TỐT NHẤT hoàn toàn bằng CV_Real_MAPE (%) (1-step mean), KHÔNG chạm tới Holdout.
    """
    folds: List[Tuple[pd.DataFrame, pd.DataFrame]] = []
    pos = min_train
    while pos < len(train_df):
        end = min(pos + step, len(train_df))
        folds.append((train_df.iloc[:pos].copy(), train_df.iloc[pos:end].copy()))
        pos = end

    if not folds:
        raise ValueError(f"Tập train quá ngắn ({len(train_df)}) so với min_train={min_train}.")

    # 1) 5 Baselines thống kê (tất định — tái sử dụng cache nếu cùng folds/ts_lookup)
    if precomputed_baselines is not None:
        base_oof_meta = precomputed_baselines["base_oof_meta"].copy()
        oof_preds_1step: Dict[str, np.ndarray] = {
            k: np.asarray(v, dtype=float).copy()
            for k, v in precomputed_baselines["oof_preds_1step"].items()
        }
        summary_rows: List[Dict[str, Any]] = [dict(r) for r in precomputed_baselines["summary_rows"]]
        baseline_cache = precomputed_baselines
    else:
        base_oof_meta = None
        oof_preds_1step = {}
        summary_rows = []

        for b_name in BASELINE_NAMES:
            yt_c_all, yp1_all, yph_all = [], [], []
            yt_l_all, pl1_all, plh_all = [], [], []
            mask_real, mask_comp, mask_strict = [], [], []
            inc_t_all, inc_p1_all = [], []
            meta_rows: List[Dict[str, Any]] = []

            for fold_idx, (f_tr, f_va) in enumerate(folds, 1):
                lp1 = forecast_baseline_fold(b_name, f_tr, f_va, ts_lookup, mode="1step")
                lph = forecast_baseline_fold(b_name, f_tr, f_va, ts_lookup, mode="hstep")
                cp1 = _cases_from_log_inc(lp1, f_va)
                cph = _cases_from_log_inc(lph, f_va)

                yt_c_all.extend(f_va["cases"].to_numpy(dtype=float))
                yp1_all.extend(cp1)
                yph_all.extend(cph)
                yt_l_all.extend(f_va["y_log_inc"].to_numpy(dtype=float))
                pl1_all.extend(lp1)
                plh_all.extend(lph)
                mask_real.extend((~f_va["is_imputed"]).to_numpy(dtype=bool))
                comp_arr = (f_va["data_source"] == "complete").to_numpy(dtype=bool)
                mask_comp.extend(comp_arr)
                strict_arr = (
                    f_va["strict_real"].to_numpy(dtype=bool)
                    if "strict_real" in f_va.columns
                    else comp_arr
                )
                mask_strict.extend(strict_arr)
                inc_t_all.extend(f_va["inc_pw"].to_numpy(dtype=float))
                inc_p1_all.extend(np.exp(lp1))
                if base_oof_meta is None:
                    for row in f_va.itertuples():
                        meta_rows.append({
                            "date": row.date,
                            "Tháng/Năm": f"{int(row.month):02d}/{int(row.year)}",
                            "fold": fold_idx,
                            "data_source": str(row.data_source),
                            "is_imputed": bool(row.is_imputed),
                            "strict_real": bool(getattr(row, "strict_real", str(row.data_source) == "complete")),
                            "Thực tế": float(row.cases),
                        })

            if base_oof_meta is None:
                base_oof_meta = pd.DataFrame(meta_rows)

            yt_c = np.asarray(yt_c_all, dtype=float)
            yp1 = np.asarray(yp1_all, dtype=float)
            yph = np.asarray(yph_all, dtype=float)
            yt_l = np.asarray(yt_l_all, dtype=float)
            pl1 = np.asarray(pl1_all, dtype=float)
            plh = np.asarray(plh_all, dtype=float)
            mr = np.asarray(mask_real, dtype=bool)
            mc = np.asarray(mask_comp, dtype=bool)
            ms = np.asarray(mask_strict, dtype=bool)
            ma = np.ones(len(yt_c), dtype=bool)
            it = np.asarray(inc_t_all, dtype=float)
            ip1 = np.asarray(inc_p1_all, dtype=float)
            iph = np.exp(plh)

            m_all = _compute_metrics(yt_c, yp1, yt_l, pl1, ma, it, ip1)
            m_real = _compute_metrics(yt_c, yp1, yt_l, pl1, mr, it, ip1)
            m_comp = _compute_metrics(yt_c, yp1, yt_l, pl1, mc, it, ip1)
            m_strict = _compute_metrics(yt_c, yp1, yt_l, pl1, ms, it, ip1)
            m_hstep = _compute_metrics(yt_c, yph, yt_l, plh, mr, it, iph)
            m_hcomp = _compute_metrics(yt_c, yph, yt_l, plh, mc, it, iph)

            oof_preds_1step[b_name] = yp1
            summary_rows.append({
                "Mô hình": b_name,
                "Loại": "Baseline",
                "CV_All_RMSE": round(m_all["rmse"], 1),
                "CV_All_MAPE (%)": round(m_all["mape"], 2),
                "CV_Real_RMSE": round(m_real["rmse"], 1),
                "CV_Real_MAE": round(m_real["mae"], 1),
                "CV_Real_MAE_log": round(m_real["mae_log"], 3),
                "CV_Real_bias_log": round(m_real["bias_log"], 3),
                "CV_Real_MAPE (%)": round(m_real["mape"], 2),
                "CV_Real_MAPE_std (%)": 0.0,
                "CV_hstep_MAPE (%)": round(m_hstep["mape"], 2),
                "CV_hstep_MAPE_std (%)": 0.0,
                "CV_Complete_MAPE (%)": round(m_comp["mape"], 2) if not np.isnan(m_comp["mape"]) else np.nan,
                "CV_Complete_hstep_MAPE (%)": round(m_hcomp["mape"], 2) if not np.isnan(m_hcomp["mape"]) else np.nan,
                "CV_Strict_MAE_log": round(m_strict["mae_log"], 3) if not np.isnan(m_strict["mae_log"]) else np.nan,
                "CV_Strict_MAPE (%)": round(m_strict["mape"], 2) if not np.isnan(m_strict["mape"]) else np.nan,
                "CV_Real_RMSE_inc": round(m_real["rmse_inc"], 3),
                "CV_Real_RMSE_log": round(m_real["rmse_log"], 3),
                "CV_Real_R2": round(m_real["r2"], 3),
                "n_seeds": 1,
            })

        assert base_oof_meta is not None
        baseline_cache = {
            "base_oof_meta": base_oof_meta.copy(),
            "oof_preds_1step": {k: v.copy() for k, v in oof_preds_1step.items()},
            "summary_rows": [dict(r) for r in summary_rows],
        }

    # 2) 5 Mô hình ML (đa seed với mô hình ngẫu nhiên)
    # - Ridge Regression là thuật toán tất định (không nằm trong STOCHASTIC_MODELS) -> chỉ chạy 1 seed
    #   (trừ khi label_noise_mc=True để mô phỏng nhiễu nhãn Monte Carlo).
    # - XGBoost Regressor thuộc STOCHASTIC_MODELS (do subsample/colsample_bytree) -> chạy đủ 10 seeds
    #   để tính mean ± std và lấy trung bình dự báo OOF.
    for m_name in ML_MODEL_NAMES:
        run_seeds = list(seeds) if (m_name in STOCHASTIC_MODELS or label_noise_mc) else [seeds[0]]
        seed_metrics_real: List[Dict[str, float]] = []
        seed_metrics_all: List[Dict[str, float]] = []
        seed_metrics_comp: List[Dict[str, float]] = []
        seed_metrics_strict: List[Dict[str, float]] = []
        seed_metrics_hstep: List[Dict[str, float]] = []
        seed_metrics_hcomp: List[Dict[str, float]] = []
        yp1_per_seed: List[np.ndarray] = []

        for sd in run_seeds:
            rng = np.random.default_rng(sd + 313)
            yt_c_s, yp1_s, yph_s, yt_l_s, pl1_s, plh_s, mr_s, mc_s, ms_s, it_s, ip1_s, iph_s = (
                [], [], [], [], [], [], [], [], [], [], [], []
            )
            for f_tr, f_va in folds:
                tr_sub = f_tr.loc[f_tr["data_source"] == "complete"].copy() if complete_targets_only else f_tr
                if tr_sub.empty:
                    tr_sub = f_tr
                x_tr = tr_sub[features].to_numpy(dtype=float)
                y_tr = tr_sub["y_log_inc"].to_numpy(dtype=float)

                if label_noise_mc and "sigma_log" in tr_sub.columns:
                    sig = np.where(tr_sub["data_source"] == "complete", 0.0, tr_sub["sigma_log"].to_numpy(dtype=float))
                    y_tr = y_tr + rng.normal(0.0, sig)

                sw = tr_sub[sample_weight_col].to_numpy(dtype=float) if sample_weight_col else None
                mdl = build_ml_model(m_name, seed=sd)
                _fit_ml_model(m_name, mdl, x_tr, y_tr, sample_weight=sw, seed=sd)

                # Mỗi fold CV đánh giá cả hai chế độ trên thang log(inc_pw) trước khi quy đổi về số ca:
                # - lp1 (1-step): dự báo dùng lag1/lag2 thực tế có sẵn trong f_va.
                # - lph (h-step): dự báo đệ quy tự cập nhật lag1/lag2 bằng giá trị dự báo trước đó.
                lp1 = mdl.predict(f_va[features].to_numpy(dtype=float))
                lph = _recursive_ml_fold(mdl, f_tr, f_va, features)

                yt_c_s.extend(f_va["cases"].to_numpy(dtype=float))
                yp1_s.extend(_cases_from_log_inc(lp1, f_va))
                yph_s.extend(_cases_from_log_inc(lph, f_va))
                yt_l_s.extend(f_va["y_log_inc"].to_numpy(dtype=float))
                pl1_s.extend(lp1)
                plh_s.extend(lph)
                mr_s.extend((~f_va["is_imputed"]).to_numpy(dtype=bool))
                comp_arr = (f_va["data_source"] == "complete").to_numpy(dtype=bool)
                mc_s.extend(comp_arr)
                ms_s.extend(f_va["strict_real"].to_numpy(dtype=bool) if "strict_real" in f_va.columns else comp_arr)
                it_s.extend(f_va["inc_pw"].to_numpy(dtype=float))
                ip1_s.extend(np.exp(lp1))
                iph_s.extend(np.exp(lph))

            yt_c = np.asarray(yt_c_s, dtype=float)
            yp1 = np.asarray(yp1_s, dtype=float)
            yph = np.asarray(yph_s, dtype=float)
            yt_l = np.asarray(yt_l_s, dtype=float)
            pl1 = np.asarray(pl1_s, dtype=float)
            plh = np.asarray(plh_s, dtype=float)
            mr = np.asarray(mr_s, dtype=bool)
            mc = np.asarray(mc_s, dtype=bool)
            ms = np.asarray(ms_s, dtype=bool)
            ma = np.ones(len(yt_c), dtype=bool)
            it = np.asarray(it_s, dtype=float)
            ip1 = np.asarray(ip1_s, dtype=float)
            iph = np.asarray(iph_s, dtype=float)

            yp1_per_seed.append(yp1)
            seed_metrics_all.append(_compute_metrics(yt_c, yp1, yt_l, pl1, ma, it, ip1))
            seed_metrics_real.append(_compute_metrics(yt_c, yp1, yt_l, pl1, mr, it, ip1))
            seed_metrics_comp.append(_compute_metrics(yt_c, yp1, yt_l, pl1, mc, it, ip1))
            seed_metrics_strict.append(_compute_metrics(yt_c, yp1, yt_l, pl1, ms, it, ip1))
            seed_metrics_hstep.append(_compute_metrics(yt_c, yph, yt_l, plh, mr, it, iph))
            seed_metrics_hcomp.append(_compute_metrics(yt_c, yph, yt_l, plh, mc, it, iph))

        oof_preds_1step[m_name] = np.mean(np.vstack(yp1_per_seed), axis=0)

        def _ms(arr: List[Dict[str, float]], key: str) -> Tuple[float, float]:
            vals = np.asarray([d[key] for d in arr], dtype=float)
            vals = vals[np.isfinite(vals)]
            if len(vals) == 0:
                return np.nan, 0.0
            return float(np.mean(vals)), float(np.std(vals, ddof=0))

        m_all_mape, _ = _ms(seed_metrics_all, "mape")
        m_all_rmse, _ = _ms(seed_metrics_all, "rmse")
        m_real_mape, sd_real_mape = _ms(seed_metrics_real, "mape")
        m_real_mae, _ = _ms(seed_metrics_real, "mae")
        m_real_maelog, _ = _ms(seed_metrics_real, "mae_log")
        m_real_biaslog, _ = _ms(seed_metrics_real, "bias_log")
        m_real_rmse, _ = _ms(seed_metrics_real, "rmse")
        m_real_rinc, _ = _ms(seed_metrics_real, "rmse_inc")
        m_real_rlog, _ = _ms(seed_metrics_real, "rmse_log")
        m_real_r2, _ = _ms(seed_metrics_real, "r2")
        m_h_mape, sd_h_mape = _ms(seed_metrics_hstep, "mape")
        m_c_mape, _ = _ms(seed_metrics_comp, "mape")
        m_hc_mape, _ = _ms(seed_metrics_hcomp, "mape")
        m_st_maelog, _ = _ms(seed_metrics_strict, "mae_log")
        m_st_mape, _ = _ms(seed_metrics_strict, "mape")

        summary_rows.append({
            "Mô hình": m_name,
            "Loại": "ML",
            "CV_All_RMSE": round(m_all_rmse, 1),
            "CV_All_MAPE (%)": round(m_all_mape, 2),
            "CV_Real_RMSE": round(m_real_rmse, 1),
            "CV_Real_MAE": round(m_real_mae, 1),
            "CV_Real_MAE_log": round(m_real_maelog, 3),
            "CV_Real_bias_log": round(m_real_biaslog, 3),
            "CV_Real_MAPE (%)": round(m_real_mape, 2),
            "CV_Real_MAPE_std (%)": round(sd_real_mape, 2),
            "CV_hstep_MAPE (%)": round(m_h_mape, 2),
            "CV_hstep_MAPE_std (%)": round(sd_h_mape, 2),
            "CV_Complete_MAPE (%)": round(m_c_mape, 2) if not np.isnan(m_c_mape) else np.nan,
            "CV_Complete_hstep_MAPE (%)": round(m_hc_mape, 2) if not np.isnan(m_hc_mape) else np.nan,
            "CV_Strict_MAE_log": round(m_st_maelog, 3) if not np.isnan(m_st_maelog) else np.nan,
            "CV_Strict_MAPE (%)": round(m_st_mape, 2) if not np.isnan(m_st_mape) else np.nan,
            "CV_Real_RMSE_inc": round(m_real_rinc, 3),
            "CV_Real_RMSE_log": round(m_real_rlog, 3),
            "CV_Real_R2": round(m_real_r2, 3),
            "n_seeds": len(run_seeds),
        })

    assert base_oof_meta is not None
    oof_detail_df = base_oof_meta.copy()
    for name, arr in oof_preds_1step.items():
        oof_detail_df[name] = arr

    cv_bench_df = (
        pd.DataFrame(summary_rows)
        .sort_values(["CV_Real_MAPE (%)", "CV_Real_RMSE_log"])
        .reset_index(drop=True)
    )
    # Chỉ số chính: CV trên tháng đủ 100% (CV_Complete_MAPE); mô hình dự báo = ML tốt nhất theo chỉ số này.
    ml_sub = cv_bench_df.loc[cv_bench_df["Mô hình"].isin(ML_MODEL_NAMES)].copy()
    ml_sub["_primary"] = ml_sub["CV_Complete_MAPE (%)"].fillna(ml_sub["CV_Real_MAPE (%)"])
    best_model_name = str(ml_sub.sort_values(["_primary", "CV_Real_RMSE_log"]).iloc[0]["Mô hình"])
    comp_all = cv_bench_df.copy()
    comp_all["_primary"] = comp_all["CV_Complete_MAPE (%)"].fillna(comp_all["CV_Real_MAPE (%)"])
    best_overall_name = str(comp_all.sort_values(["_primary", "CV_Real_RMSE_log"]).iloc[0]["Mô hình"])

    return {
        "cv_bench_df": cv_bench_df,
        "oof_detail_df": oof_detail_df,
        "best_model_name": best_model_name,
        "best_overall_name": best_overall_name,
        "n_cv_folds": len(folds),
        "n_oof_all": int(len(oof_detail_df)),
        "n_oof_real": int((~oof_detail_df["is_imputed"]).sum()),
        "n_oof_complete": int((oof_detail_df["data_source"] == "complete").sum()),
        "n_oof_strict": int(oof_detail_df["strict_real"].sum()),
        "baseline_cache": baseline_cache,
    }


def evaluate_locked_holdout_once(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    features: List[str],
    seeds: Sequence[int] = MULTI_SEEDS,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Đánh giá ĐÚNG MỘT LẦN trên tập Holdout đã khóa (T08–T10/2026) sau khi mọi lựa chọn
    mô hình và đặc trưng đã hoàn tất bằng CV.
    """
    ho_rows: List[Dict[str, Any]] = []
    ho_detail = pd.DataFrame({
        "date": test_df["date"].values,
        "Tháng/Năm": [f"{int(r.month):02d}/{int(r.year)}" for r in test_df.itertuples()],
        "Thực tế": test_df["cases"].to_numpy(dtype=float),
    })

    yt_c = test_df["cases"].to_numpy(dtype=float)
    yt_l = test_df["y_log_inc"].to_numpy(dtype=float)
    it = test_df["inc_pw"].to_numpy(dtype=float)
    mask_all = np.ones(len(test_df), dtype=bool)

    for b_name in BASELINE_NAMES:
        lp1 = forecast_baseline_fold(b_name, train_df, test_df, ts_lookup, mode="1step")
        lph = forecast_baseline_fold(b_name, train_df, test_df, ts_lookup, mode="hstep")
        cp1 = _cases_from_log_inc(lp1, test_df)
        cph = _cases_from_log_inc(lph, test_df)

        m1 = _compute_metrics(yt_c, cp1, yt_l, lp1, mask_all, it, np.exp(lp1))
        mh = _compute_metrics(yt_c, cph, yt_l, lph, mask_all, it, np.exp(lph))
        ho_detail[b_name] = cp1
        ho_rows.append({
            "Mô hình": b_name,
            "Holdout_RMSE": round(m1["rmse"], 1),
            "Holdout_MAE": round(m1["mae"], 1),
            "Holdout_MAE_log": round(m1["mae_log"], 3),
            "Holdout_MAPE (%)": round(m1["mape"], 2),
            "Holdout_MAPE_std (%)": 0.0,
            "Holdout_sMAPE (%)": round(compute_smape(yt_c, cp1), 2),
            "Holdout_hstep_MAPE (%)": round(mh["mape"], 2),
            "Holdout_RMSE_inc": round(m1["rmse_inc"], 3),
        })

    for m_name in ML_MODEL_NAMES:
        run_seeds = list(seeds) if m_name in STOCHASTIC_MODELS else [seeds[0]]
        x_tr = train_df[features].to_numpy(dtype=float)
        y_tr = train_df["y_log_inc"].to_numpy(dtype=float)

        metrics_1: List[Dict[str, float]] = []
        metrics_h: List[Dict[str, float]] = []
        smapes_1: List[float] = []
        preds_1: List[np.ndarray] = []

        for sd in run_seeds:
            mdl = build_ml_model(m_name, seed=sd)
            _fit_ml_model(m_name, mdl, x_tr, y_tr, seed=sd)
            lp1 = mdl.predict(test_df[features].to_numpy(dtype=float))
            lph = _recursive_ml_fold(mdl, train_df, test_df, features)
            cp1 = _cases_from_log_inc(lp1, test_df)
            cph = _cases_from_log_inc(lph, test_df)

            preds_1.append(cp1)
            metrics_1.append(_compute_metrics(yt_c, cp1, yt_l, lp1, mask_all, it, np.exp(lp1)))
            metrics_h.append(_compute_metrics(yt_c, cph, yt_l, lph, mask_all, it, np.exp(lph)))
            smapes_1.append(compute_smape(yt_c, cp1))

        ho_detail[m_name] = np.mean(np.vstack(preds_1), axis=0)
        ho_rows.append({
            "Mô hình": m_name,
            "Holdout_RMSE": round(float(np.mean([d["rmse"] for d in metrics_1])), 1),
            "Holdout_MAE": round(float(np.mean([d["mae"] for d in metrics_1])), 1),
            "Holdout_MAE_log": round(float(np.mean([d["mae_log"] for d in metrics_1])), 3),
            "Holdout_MAPE (%)": round(float(np.mean([d["mape"] for d in metrics_1])), 2),
            "Holdout_MAPE_std (%)": round(float(np.std([d["mape"] for d in metrics_1], ddof=0)), 2),
            "Holdout_sMAPE (%)": round(float(np.mean(smapes_1)), 2),
            "Holdout_hstep_MAPE (%)": round(float(np.mean([d["mape"] for d in metrics_h])), 2),
            "Holdout_RMSE_inc": round(float(np.mean([d["rmse_inc"] for d in metrics_1])), 3),
        })

    return pd.DataFrame(ho_rows), ho_detail


def collect_rolling_multistep_log_residuals(
    train_df: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    model_name: str,
    features: List[str],
    seeds: Sequence[int] = MULTI_SEEDS,
    min_train: int = MIN_TRAIN_MONTHS,
    max_horizon: int = 3,
) -> Dict[int, List[float]]:
    """
    Thu thập sai số thặng dư log đa bước thuần túy (h=1, 2, 3) bằng rolling-origin đệ quy
    trên các tháng quan sát thực của train_df (không chạm Holdout), làm cơ sở cho Student-t PI.
    """
    residuals_by_h: Dict[int, List[float]] = {h: [] for h in range(1, max_horizon + 1)}
    run_seeds = list(seeds) if model_name in STOCHASTIC_MODELS else [seeds[0]]

    for orig in range(min_train, len(train_df)):
        f_tr = train_df.iloc[:orig].copy()
        end = min(orig + max_horizon, len(train_df))
        f_va = train_df.iloc[orig:end].copy()
        if f_va.empty:
            continue

        if model_name in BASELINE_NAMES:
            lp_mean = forecast_baseline_fold(model_name, f_tr, f_va, ts_lookup, mode="hstep")
        else:
            x_tr = f_tr[features].to_numpy(dtype=float)
            y_tr = f_tr["y_log_inc"].to_numpy(dtype=float)
            seed_preds = []
            for sd in run_seeds:
                mdl = build_ml_model(model_name, seed=sd)
                _fit_ml_model(model_name, mdl, x_tr, y_tr, seed=sd)
                seed_preds.append(_recursive_ml_fold(mdl, f_tr, f_va, features))
            lp_mean = np.mean(np.vstack(seed_preds), axis=0)

        for step_idx, row in enumerate(f_va.itertuples(), start=1):
            if not bool(row.is_imputed):
                residuals_by_h[step_idx].append(float(row.y_log_inc) - float(lp_mean[step_idx - 1]))

    return residuals_by_h


def run_cv_ablation_study(
    df_clean: pd.DataFrame,
    train_df: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    feature_sets: Dict[str, List[str]],
    best_model_name: str,
    seeds: Sequence[int] = MULTI_SEEDS,
    precomputed_primary_cv: Optional[Dict[str, Any]] = None,
    primary_stage_name: Optional[str] = None,
) -> pd.DataFrame:
    """Ablation Study thuần trên Expanding-Window CV (không dùng Holdout) kèm Max VIF ngoại sinh."""
    ablation_rows: List[Dict[str, Any]] = []
    b_cache = precomputed_primary_cv.get("baseline_cache") if precomputed_primary_cv else None
    for stage_name, feat_sub in feature_sets.items():
        if precomputed_primary_cv is not None and stage_name == primary_stage_name:
            cv_res = precomputed_primary_cv
        else:
            cv_res = evaluate_cv_benchmark(
                train_df,
                ts_lookup,
                feat_sub,
                seeds=seeds,
                precomputed_baselines=b_cache,
            )
            if b_cache is None:
                b_cache = cv_res.get("baseline_cache")
        st_df = cv_res["cv_bench_df"]
        sub_ml = st_df.loc[st_df["Mô hình"].isin(ML_MODEL_NAMES)]
        best_r = st_df.loc[st_df["Mô hình"] == best_model_name].iloc[0]
        mlp_r = st_df.loc[st_df["Mô hình"] == "MLPRegressor"].iloc[0]
        xgb_r = st_df.loc[st_df["Mô hình"] == "XGBoost Regressor"].iloc[0]
        pers_r = st_df.loc[st_df["Mô hình"] == "Persistence (Lag-1)"].iloc[0]

        diag_stage, _ = compute_feature_diagnostics(df_clean, feat_sub)
        exog_vifs = diag_stage.loc[~diag_stage["Đặc trưng"].isin(["log_inc_lag1", "log_inc_lag2"]), "VIF"]
        max_exog_vif = float(exog_vifs.max()) if len(exog_vifs) else 0.0

        ablation_rows.append({
            "Giai đoạn": stage_name,
            "Số đặc trưng": len(feat_sub),
            "Max Exog VIF": round(max_exog_vif, 2),
            f"{best_model_name} CV_MAPE (%)": float(best_r["CV_Real_MAPE (%)"]),
            "MLPRegressor CV_MAPE (%)": float(mlp_r["CV_Real_MAPE (%)"]),
            "MLPRegressor CV_std (%)": float(mlp_r["CV_Real_MAPE_std (%)"]),
            "XGBoost CV_MAPE (%)": float(xgb_r["CV_Real_MAPE (%)"]),
            "Persistence CV_MAPE (%)": float(pers_r["CV_Real_MAPE (%)"]),
            "TB 5 ML Models CV_MAPE (%)": round(float(sub_ml["CV_Real_MAPE (%)"].mean()), 2),
        })

    return pd.DataFrame(ablation_rows)


def run_merger_sensitivity_analysis(
    df_clean: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    features: List[str],
    seeds: Sequence[int] = MULTI_SEEDS,
) -> Dict[str, Any]:
    """
    Phân tích nhạy cảm mốc sáp nhập 1/7/2025:
    Loại hoàn toàn giai đoạn hậu sáp nhập (chỉ giữ <= 05/2025), chạy Expanding CV (min_train=7, step=2).
    """
    pre_df = df_clean.loc[(df_clean["year"] < 2025) | ((df_clean["year"] == 2025) & (df_clean["month"] <= 5))].copy().reset_index(drop=True)
    assert (pre_df["year"] < 2025).sum() + ((pre_df["year"] == 2025) & (pre_df["month"] <= 5)).sum() == len(pre_df)
    pre_res = evaluate_cv_benchmark(
        pre_df,
        ts_lookup,
        features,
        seeds=seeds,
        min_train=min(7, max(4, len(pre_df) // 2)),
        step=2,
    )
    pre_table = pre_res["cv_bench_df"][
        ["Mô hình", "Loại", "CV_Real_MAPE (%)", "CV_Real_MAPE_std (%)", "CV_hstep_MAPE (%)", "CV_Real_RMSE_log", "CV_Real_R2"]
    ].copy()
    return {
        "n_pre_merger_months": int(len(pre_df)),
        "window": f"{int(pre_df['month'].iloc[0]):02d}/{int(pre_df['year'].iloc[0])}–{int(pre_df['month'].iloc[-1]):02d}/{int(pre_df['year'].iloc[-1])}",
        "best_model_pre_merger": pre_res["best_model_name"],
        "n_cv_folds": pre_res["n_cv_folds"],
        "n_oof_real": pre_res["n_oof_real"],
        "table": pre_table.to_dict("records"),
        "table_df": pre_table,
    }


def run_label_uncertainty_sensitivity(
    train_df: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    features: List[str],
    seeds: Sequence[int] = MULTI_SEEDS,
    precomputed_unweighted_cv: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Phân tích nhạy cảm lan truyền sai số nhãn (so sánh công bằng trên CÙNG tập tháng OOF đủ tổng 100%):
    1) Unweighted
    2) Inverse-variance weighted (w_i = 1 / (1 + (rel_err / 0.05)^2))
    3) MC Label-Noise Propagated across seeds
    4) Complete-Months-Only targets (lọc nhãn complete trong từng fold, giữ nguyên lags)
    """
    res_unw = (
        precomputed_unweighted_cv
        if precomputed_unweighted_cv is not None
        else evaluate_cv_benchmark(train_df, ts_lookup, features, seeds=seeds)
    )
    b_cache = res_unw.get("baseline_cache")
    res_wt = evaluate_cv_benchmark(
        train_df, ts_lookup, features, seeds=seeds, sample_weight_col="sample_weight", precomputed_baselines=b_cache
    )
    res_mc = evaluate_cv_benchmark(
        train_df, ts_lookup, features, seeds=seeds, label_noise_mc=True, precomputed_baselines=b_cache
    )
    res_comp = evaluate_cv_benchmark(
        train_df, ts_lookup, features, seeds=seeds, complete_targets_only=True, precomputed_baselines=b_cache
    )

    regime_map = [
        ("Unweighted", res_unw["cv_bench_df"]),
        ("Inverse-Variance Weighted", res_wt["cv_bench_df"]),
        ("MC Label-Noise", res_mc["cv_bench_df"]),
        ("Complete-Months-Only Targets", res_comp["cv_bench_df"]),
    ]

    comparison_rows: List[Dict[str, Any]] = []
    for m_name in ML_MODEL_NAMES:
        row: Dict[str, Any] = {"Mô hình": m_name}
        for reg_label, df_r in regime_map:
            sub = df_r.loc[df_r["Mô hình"] == m_name].iloc[0]
            row[f"{reg_label} (CV Complete MAPE %)"] = float(sub["CV_Complete_MAPE (%)"])
            row[f"{reg_label} (CV Real MAPE %)"] = float(sub["CV_Real_MAPE (%)"])
            row[f"{reg_label} (RMSE_log)"] = float(sub["CV_Real_RMSE_log"])
        comparison_rows.append(row)

    # Thêm Persistence làm mốc tham chiếu bất biến
    pers_sub = res_unw["cv_bench_df"].loc[res_unw["cv_bench_df"]["Mô hình"] == "Persistence (Lag-1)"].iloc[0]
    pers_row: Dict[str, Any] = {"Mô hình": "Persistence (Lag-1) [Baseline]"}
    for reg_label, _ in regime_map:
        pers_row[f"{reg_label} (CV Complete MAPE %)"] = float(pers_sub["CV_Complete_MAPE (%)"])
        pers_row[f"{reg_label} (CV Real MAPE %)"] = float(pers_sub["CV_Real_MAPE (%)"])
        pers_row[f"{reg_label} (RMSE_log)"] = float(pers_sub["CV_Real_RMSE_log"])
    comparison_rows.append(pers_row)

    comp_df = pd.DataFrame(comparison_rows)
    return {
        "n_train_total": int(len(train_df)),
        "n_train_complete": int((train_df["data_source"] == "complete").sum()),
        "n_oof_complete_eval": res_unw["n_oof_complete"],
        "best_model_by_regime": {lbl: r["best_model_name"] for lbl, r in [
            ("Unweighted", res_unw),
            ("Inverse-Variance Weighted", res_wt),
            ("MC Label-Noise", res_mc),
            ("Complete-Months-Only Targets", res_comp),
        ]},
        "table": comp_df.to_dict("records"),
        "table_df": comp_df,
    }


def compute_oof_permutation_importance(
    model_name: str,
    features: List[str],
    train_df: pd.DataFrame,
    n_repeats: int = 30,
    seed: int = RANDOM_STATE,
    min_train: int = MIN_TRAIN_MONTHS,
    step: int = CV_STEP_MONTHS,
) -> pd.DataFrame:
    """
    Permutation Importance NGOÀI MẪU (out-of-fold) trên các fold Expanding CV của train_df:
    mỗi dòng validation được dự báo bởi mô hình của chính fold đó, tránh thổi phồng tầm quan trọng in-sample.
    """
    folds: List[Tuple[pd.DataFrame, pd.DataFrame]] = []
    pos = min_train
    while pos < len(train_df):
        end = min(pos + step, len(train_df))
        folds.append((train_df.iloc[:pos].copy(), train_df.iloc[pos:end].copy()))
        pos = end

    if not folds:
        mdl = build_ml_model(model_name, seed=seed)
        x_tr = train_df[features].to_numpy(dtype=float)
        y_tr = train_df["y_log_inc"].to_numpy(dtype=float)
        _fit_ml_model(model_name, mdl, x_tr, y_tr, seed=seed)
        pi = permutation_importance(mdl, x_tr, y_tr, n_repeats=n_repeats, scoring="neg_mean_absolute_error", random_state=seed)
        return pd.DataFrame({
            "Đặc trưng": features,
            "OOF Perm.Imp (ΔMAE_log)": np.round(pi.importances_mean, 4),
            "OOF Perm.Imp std": np.round(pi.importances_std, 4),
        })

    models, x_parts, y_parts, fold_ids = [], [], [], []
    for k, (f_tr, f_va) in enumerate(folds):
        mdl = build_ml_model(model_name, seed=seed)
        _fit_ml_model(
            model_name,
            mdl,
            f_tr[features].to_numpy(dtype=float),
            f_tr["y_log_inc"].to_numpy(dtype=float),
            seed=seed,
        )
        models.append(mdl)
        x_parts.append(f_va[features].to_numpy(dtype=float))
        y_parts.append(f_va["y_log_inc"].to_numpy(dtype=float))
        fold_ids.append(np.full(len(f_va), k, dtype=int))

    x_oof = np.vstack(x_parts)
    y_oof = np.concatenate(y_parts)
    fid = np.concatenate(fold_ids)

    def _pred_oof(x_mat: np.ndarray) -> np.ndarray:
        out = np.empty(len(x_mat), dtype=float)
        for k, mdl in enumerate(models):
            sel = fid == k
            out[sel] = mdl.predict(x_mat[sel])
        return out

    base_mae = float(np.mean(np.abs(y_oof - _pred_oof(x_oof))))
    rng = np.random.default_rng(seed)
    rows: List[Dict[str, Any]] = []
    for j, fname in enumerate(features):
        deltas: List[float] = []
        for _ in range(n_repeats):
            x_perm = x_oof.copy()
            x_perm[:, j] = rng.permutation(x_perm[:, j])
            deltas.append(float(np.mean(np.abs(y_oof - _pred_oof(x_perm)))) - base_mae)
        rows.append({
            "Đặc trưng": fname,
            "OOF Perm.Imp (ΔMAE_log)": float(np.mean(deltas)),
            "OOF Perm.Imp std": float(np.std(deltas, ddof=1)) if len(deltas) > 1 else 0.0,
        })
    return pd.DataFrame(rows)


def compute_local_occlusion(
    model: Any,
    x_row: np.ndarray,
    x_ref: np.ndarray,
    features: List[str],
) -> Dict[str, float]:
    """Đóng góp cục bộ độc lập mô hình (occlusion): f(x) − f(x với biến j thay bằng trung bình huấn luyện)."""
    ref_mean = np.mean(x_ref, axis=0)
    row_2d = np.asarray(x_row, dtype=float).reshape(1, -1)
    f_full = float(model.predict(row_2d)[0])
    out: Dict[str, float] = {}
    for j, fname in enumerate(features):
        x_occ = row_2d.copy()
        x_occ[0, j] = float(ref_mean[j])
        out[fname] = float(f_full - float(model.predict(x_occ)[0]))
    return out


def compute_xai_suite(
    df_clean: pd.DataFrame,
    features: List[str],
    best_model_name: str,
    seeds: Sequence[int] = MULTI_SEEDS,
    train_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Huấn luyện 5 mô hình ML trên df_clean và tính LinearSHAP (Ridge), TreeSHAP (XGBoost) & OOF Permutation Importance."""
    x_df = df_clean[features]
    x_arr = x_df.to_numpy(dtype=float)
    y_arr = df_clean["y_log_inc"].to_numpy(dtype=float)

    full_ml_models: Dict[str, Any] = {}
    for m_name in ML_MODEL_NAMES:
        mdl = build_ml_model(m_name, seed=seeds[0])
        _fit_ml_model(m_name, mdl, x_arr, y_arr, seed=seeds[0])
        full_ml_models[m_name] = mdl

    # TreeSHAP XGBoost: dùng thuật toán TreeSHAP tích hợp sẵn trong Booster (pred_contribs=True)
    # để tính chính xác giá trị Shapley theo đường đi trên từng cây; cột cuối là xgb_base (expected value).
    xgb_full = full_ml_models["XGBoost Regressor"]
    dmat_all = xgb.DMatrix(x_arr, feature_names=features)
    xgb_contribs = xgb_full.get_booster().predict(dmat_all, pred_contribs=True)
    xgb_shap = xgb_contribs[:, :-1]
    xgb_base = float(xgb_contribs[0, -1])
    assert np.allclose(xgb_shap.sum(axis=1) + xgb_base, xgb_full.predict(x_arr), atol=1e-4), "TreeSHAP không bảo toàn tổng."

    # LinearSHAP Ridge: với mô hình tuyến tính trên không gian chuẩn hóa z = scaler.transform(X),
    # đóng góp Shapley chính xác của biến j bằng (z_j - E[z_j]) * w_j và nền là intercept + E[z] @ w.
    ridge_full = full_ml_models["Ridge Regression"]
    z_all = ridge_full.named_steps["scaler"].transform(x_arr)
    z_mean = z_all.mean(axis=0)
    ridge_coef = ridge_full.named_steps["model"].coef_
    ridge_shap = (z_all - z_mean) * ridge_coef
    ridge_base = float(ridge_full.named_steps["model"].intercept_ + (z_mean @ ridge_coef))
    assert np.allclose(ridge_shap.sum(axis=1) + ridge_base, ridge_full.predict(x_arr), atol=1e-6), "LinearSHAP không bảo toàn tổng."

    # Out-of-Fold Permutation Importance (ngoài mẫu, tránh phóng đại in-sample)
    oof_src = train_df if train_df is not None else df_clean
    pi_results: Dict[str, np.ndarray] = {}
    pi_stds: Dict[str, np.ndarray] = {}
    perm_targets = list(dict.fromkeys(["Ridge Regression", "MLPRegressor", "SVR (RBF)", best_model_name]))
    for m_name in perm_targets:
        if m_name not in ML_MODEL_NAMES:
            continue
        pi_df = compute_oof_permutation_importance(m_name, features, oof_src, n_repeats=30, seed=seeds[0])
        pi_map = dict(zip(pi_df["Đặc trưng"], pi_df["OOF Perm.Imp (ΔMAE_log)"]))
        sd_map = dict(zip(pi_df["Đặc trưng"], pi_df["OOF Perm.Imp std"]))
        pi_results[m_name] = np.array([pi_map[f] for f in features], dtype=float)
        pi_stds[m_name] = np.array([sd_map[f] for f in features], dtype=float)

    best_pi_key = best_model_name if best_model_name in pi_results else "Ridge Regression"
    ridge_mean_abs = np.mean(np.abs(ridge_shap), axis=0)
    xgb_mean_abs = np.mean(np.abs(xgb_shap), axis=0)

    xai_global_df = pd.DataFrame({
        "Đặc trưng": features,
        "Ridge Mean |LinearSHAP|": np.round(ridge_mean_abs, 4),
        "XGBoost Mean |TreeSHAP|": np.round(xgb_mean_abs, 4),
        "Ridge Perm.Imp": np.round(pi_results["Ridge Regression"], 4),
        "MLPRegressor Perm.Imp": np.round(pi_results["MLPRegressor"], 4),
        "SVR Perm.Imp": np.round(pi_results["SVR (RBF)"], 4),
        "OOF Perm.Imp (Best)": np.round(pi_results[best_pi_key], 4),
        "OOF Perm.Imp std (Best)": np.round(pi_stds[best_pi_key], 4),
    })
    xai_global_df["Ridge Share (%)"] = np.round(100.0 * ridge_mean_abs / max(ridge_mean_abs.sum(), 1e-12), 1)
    xai_global_df["XGBoost Share (%)"] = np.round(100.0 * xgb_mean_abs / max(xgb_mean_abs.sum(), 1e-12), 1)
    sort_col = "XGBoost Mean |TreeSHAP|" if best_model_name == "XGBoost Regressor" else "OOF Perm.Imp (Best)"
    xai_global_df = xai_global_df.sort_values(sort_col, ascending=False).reset_index(drop=True)

    xai_rank_agreement: Dict[str, Any] = {}
    if len(features) >= 3:
        r_ridge = float(stats.spearmanr(xai_global_df["Ridge Mean |LinearSHAP|"], xai_global_df["OOF Perm.Imp (Best)"])[0])
        r_xgb = float(stats.spearmanr(xai_global_df["XGBoost Mean |TreeSHAP|"], xai_global_df["OOF Perm.Imp (Best)"])[0])
        xai_rank_agreement = {
            "oof_best_model": best_pi_key,
            "spearman_ridge_linearshap_vs_oof_pi": round(r_ridge, 3) if np.isfinite(r_ridge) else None,
            "spearman_xgb_treeshap_vs_oof_pi": round(r_xgb, 3) if np.isfinite(r_xgb) else None,
        }

    oof_perm_df = xai_global_df[["Đặc trưng", "OOF Perm.Imp (Best)", "OOF Perm.Imp std (Best)"]].rename(
        columns={"OOF Perm.Imp (Best)": "ΔMAE_log (OOF)", "OOF Perm.Imp std (Best)": "sd"}
    )

    if best_model_name == "XGBoost Regressor":
        beeswarm_mat, beeswarm_title = xgb_shap, "XGBoost TreeSHAP Beeswarm (Tác động lên log inc_pw)"
    else:
        beeswarm_mat, beeswarm_title = ridge_shap, "Ridge LinearSHAP Beeswarm (Tác động lên log inc_pw)"

    bs_order = np.argsort(np.mean(np.abs(beeswarm_mat), axis=0))
    shap_beeswarm = {
        "method": beeswarm_title,
        "features": [features[int(i)] for i in bs_order],
        "series": [
            {
                "feature": features[int(col_idx)],
                "shap_values": [float(v) for v in beeswarm_mat[:, int(col_idx)]],
                "raw_values": [float(v) for v in df_clean[features[int(col_idx)]].to_numpy(dtype=float)],
                "norm_values": [
                    float(
                        (v - float(df_clean[features[int(col_idx)]].min()))
                        / max(float(df_clean[features[int(col_idx)]].max() - df_clean[features[int(col_idx)]].min()), 1e-12)
                    )
                    for v in df_clean[features[int(col_idx)]].to_numpy(dtype=float)
                ],
            }
            for col_idx in bs_order
        ],
    }

    return {
        "full_ml_models": full_ml_models,
        "xgb_shap": xgb_shap,
        "xgb_base": xgb_base,
        "ridge_full": ridge_full,
        "ridge_shap": ridge_shap,
        "ridge_base": ridge_base,
        "z_mean": z_mean,
        "ridge_coef": ridge_coef,
        "xai_global_df": xai_global_df,
        "oof_perm_df": oof_perm_df,
        "xai_rank_agreement": xai_rank_agreement,
        "shap_beeswarm": shap_beeswarm,
    }


def forecast_recursive_with_log_pi(
    df_clean: pd.DataFrame,
    ts_df: pd.DataFrame,
    model_df: pd.DataFrame,
    climate_gis_df: pd.DataFrame,
    clim_13_monthly: pd.DataFrame,
    get_population_and_density_fn: Any,
    xai_bundle: Dict[str, Any],
    best_model_name: str,
    features: List[str],
    residuals_by_h: Dict[int, List[float]],
    err_pct_latest: float,
    seeds: Sequence[int] = MULTI_SEEDS,
    forecast_targets: List[Tuple[int, int]] = FORECAST_TARGETS,
) -> Dict[str, Any]:
    """
    Dự báo đệ quy 3 tháng tới trên thang log(inc_pw) với khoảng dự báo bất đối xứng
    Student-t trên thang log (PI 80% chính thức + PI 95% tham chiếu + Finite-sample Conformal),
    cùng cảnh báo 4 cấp và cờ gần ngưỡng (nhãn chỉ mang tính tham khảo).
    """
    # Ngưỡng cảnh báo: chỉ tính trên THÁNG THẬT (không lẫn tháng ước lượng 02/2026) — ngưỡng thực nghiệm minh họa
    real_inc = df_clean.loc[~df_clean["is_imputed"], "inc_pw"].to_numpy(dtype=float)
    if len(real_inc) < 3:
        real_inc = df_clean["inc_pw"].to_numpy(dtype=float)
    q50, q75, q90 = [float(x) for x in np.quantile(real_inc, [0.50, 0.75, 0.90])]

    def classify_outbreak_tier(inc_pw_val: float) -> Tuple[str, str]:
        if inc_pw_val >= q90:
            return "Rất cao (Nguy cơ bùng phát)", "#dc2626"
        if inc_pw_val >= q75:
            return "Cao (Cảnh báo sớm)", "#ea580c"
        if inc_pw_val >= q50:
            return "Trung bình (Theo dõi)", "#eab308"
        return "Thấp (Bình thường)", "#16a34a"

    def evaluate_threshold_advisory(inc_hat: float, lo80_inc: float, hi80_inc: float) -> Dict[str, Any]:
        thresholds = [("P50", q50), ("P75", q75), ("P90", q90)]
        crossed = [lbl for lbl, tv in thresholds if lo80_inc <= tv <= hi80_inc]
        near_list = [lbl for lbl, tv in thresholds if abs(inc_hat - tv) / max(tv, 1e-9) <= THRESHOLD_PROXIMITY_PCT]
        near_flag = bool(crossed or near_list)
        lo_tier, _ = classify_outbreak_tier(lo80_inc)
        hi_tier, _ = classify_outbreak_tier(hi80_inc)
        if near_flag:
            note = (
                f"Nhãn cảnh báo chỉ mang tính tham khảo (điểm dự báo gần ngưỡng {'/'.join(near_list) or 'biên'} "
                f"hoặc PI 80% [{lo80_inc:.2f}–{hi80_inc:.2f}] vắt qua {', '.join(crossed) or 'ranh giới ngưỡng'})."
            )
        else:
            note = "Ổn định trong phân tầng ngưỡng."
        return {
            "near_threshold": near_flag,
            "crossed_thresholds": crossed,
            "near_thresholds": near_list,
            "interval_tier_range": f"{lo_tier} → {hi_tier}",
            "advisory_note": note,
        }

    nov_clim = climate_gis_df.loc[(climate_gis_df["year"] == 2026) & (climate_gis_df["month"] == 11)].iloc[0]
    oct_clim = climate_gis_df.loc[(climate_gis_df["year"] == 2026) & (climate_gis_df["month"] == 10)].iloc[0]

    future_exo = {
        (2026, 12): {
            "rain_lag1": float(nov_clim["rain_w"]),
            "rain_lag2": float(oct_clim["rain_w"]),
            "heavy_rain_days_lag1": float(nov_clim["heavy_rain_days_w"]),
            "aedes_score_lag1": float(nov_clim["aedes_score"]),
            "flood_risk_lag1": float(nov_clim["flood_risk"]),
        },
        (2027, 1): {
            "rain_lag1": float(clim_13_monthly.loc[12, "rain_w"]),
            "rain_lag2": float(nov_clim["rain_w"]),
            "heavy_rain_days_lag1": float(clim_13_monthly.loc[12, "heavy_rain_days_w"]),
            "aedes_score_lag1": float(clim_13_monthly.loc[12, "aedes_score"]),
            "flood_risk_lag1": float(clim_13_monthly.loc[12, "flood_risk"]),
        },
        (2027, 2): {
            "rain_lag1": float(clim_13_monthly.loc[1, "rain_w"]),
            "rain_lag2": float(clim_13_monthly.loc[12, "rain_w"]),
            "heavy_rain_days_lag1": float(clim_13_monthly.loc[1, "heavy_rain_days_w"]),
            "aedes_score_lag1": float(clim_13_monthly.loc[1, "aedes_score"]),
            "flood_risk_lag1": float(clim_13_monthly.loc[1, "flood_risk"]),
        },
    }

    hist_log_inc = list(model_df["y_log_inc"].to_numpy(dtype=float))
    ts_lookup_full = {(int(r.year), int(r.month)): float(r.y_log_inc) for r in ts_df.itertuples()}

    # Dự báo đa seed trên df_clean cho ML và thuần 1-run cho Baselines
    x_full = df_clean[features].to_numpy(dtype=float)
    y_full = df_clean["y_log_inc"].to_numpy(dtype=float)
    target_df_exo = pd.DataFrame([
        {
            "year": yr,
            "month": mo,
            "month_sin": float(np.sin(2.0 * np.pi * mo / 12.0)),
            "month_cos": float(np.cos(2.0 * np.pi * mo / 12.0)),
            **future_exo[(yr, mo)],
        }
        for yr, mo in forecast_targets
    ])

    all_forecasts: Dict[str, pd.DataFrame] = {}
    fc_feature_rows: Dict[str, pd.DataFrame] = {}
    seed_log_std_by_model: Dict[str, List[float]] = {}

    # 5 Baselines
    for b_name in BASELINE_NAMES:
        lp_fc = forecast_baseline_fold(b_name, df_clean, target_df_exo, ts_lookup_full, mode="hstep")
        step_rows = []
        for idx, (yr, mo) in enumerate(forecast_targets):
            n_w = count_iso_weeks(yr, mo)
            pop_yr, _ = get_population_and_density_fn(yr, 1)
            z_hat = float(lp_fc[idx])
            inc_hat = float(np.exp(z_hat))
            cases_pw_hat = inc_hat * (pop_yr / 100_000.0)
            cases_hat = cases_pw_hat * n_w
            tier_lbl, tier_col = classify_outbreak_tier(inc_hat)
            step_rows.append({
                "year": yr,
                "month": mo,
                "Tháng dự báo": f"{mo:02d}/{yr}",
                "Số tuần ISO": n_w,
                "Dân số dự kiến": round(pop_yr, 0),
                "Tỷ suất inc_pw (/100k/tuần)": round(inc_hat, 3),
                "Ca dự báo": cases_hat,
                "Ca dự báo std (seeds)": 0.0,
                "Ca/tuần": cases_pw_hat,
                "log_inc_hat": z_hat,
                "log_inc_seed_std": 0.0,
                "Cảnh báo dịch": tier_lbl,
                "tier_color": tier_col,
            })
        all_forecasts[b_name] = pd.DataFrame(step_rows)
        seed_log_std_by_model[b_name] = [0.0] * len(forecast_targets)

    # 5 ML models: dự báo đệ quy 3 tháng tương lai trên toàn bộ df_clean.
    # Ridge chạy 1 seed (seed_log_std=0); XGBoost chạy 10 seeds rồi lấy trung bình log(inc_pw)
    # và dùng độ lệch chuẩn đa seed (std_logs) cộng vào sai số khoảng dự báo Student-t PI.
    for m_name in ML_MODEL_NAMES:
        run_seeds = list(seeds) if m_name in STOCHASTIC_MODELS else [seeds[0]]
        log_matrix: List[List[float]] = []
        case_matrix: List[List[float]] = []
        last_feat_rows: List[Dict[str, float]] = []

        for sd in run_seeds:
            mdl = xai_bundle["full_ml_models"][m_name] if sd == seeds[0] else _fit_ml_model(
                m_name, build_ml_model(m_name, seed=sd), x_full, y_full, seed=sd
            )
            buf = list(hist_log_inc)
            logs_sd: List[float] = []
            cases_sd: List[float] = []
            feat_rows_sd: List[Dict[str, float]] = []
            for yr, mo in forecast_targets:
                n_w = count_iso_weeks(yr, mo)
                pop_yr, dens_yr = get_population_and_density_fn(yr, 1)
                exo = future_exo[(yr, mo)]
                r_dict = {
                    "month": mo,
                    "log_inc_lag1": buf[-1],
                    "log_inc_lag2": buf[-2],
                    "month_sin": float(np.sin(2.0 * np.pi * mo / 12.0)),
                    "month_cos": float(np.cos(2.0 * np.pi * mo / 12.0)),
                    "is_merged": 1,
                    "pop_density": dens_yr,
                    **exo,
                }
                feat_rows_sd.append(r_dict)
                x_step = np.asarray([[r_dict[c] for c in features]], dtype=float)
                z_hat = float(mdl.predict(x_step)[0])
                # Quy đổi ngược từ tỷ suất log(inc_pw) về số ca dự báo: exp(z_hat) * (dân số / 100.000) * số tuần ISO
                c_hat = float(np.exp(z_hat) * (pop_yr / 100_000.0) * n_w)
                buf.append(z_hat)
                logs_sd.append(z_hat)
                cases_sd.append(c_hat)
            log_matrix.append(logs_sd)
            case_matrix.append(cases_sd)
            last_feat_rows = feat_rows_sd

        log_arr = np.asarray(log_matrix, dtype=float)
        case_arr = np.asarray(case_matrix, dtype=float)
        mean_logs = log_arr.mean(axis=0)
        std_logs = log_arr.std(axis=0, ddof=0)
        std_cases = case_arr.std(axis=0, ddof=0)
        seed_log_std_by_model[m_name] = std_logs.tolist()
        fc_feature_rows[m_name] = pd.DataFrame(last_feat_rows)

        step_rows = []
        for idx, (yr, mo) in enumerate(forecast_targets):
            n_w = count_iso_weeks(yr, mo)
            pop_yr, _ = get_population_and_density_fn(yr, 1)
            z_hat = float(mean_logs[idx])
            inc_hat = float(np.exp(z_hat))
            cases_pw_hat = inc_hat * (pop_yr / 100_000.0)
            cases_hat = cases_pw_hat * n_w
            tier_lbl, tier_col = classify_outbreak_tier(inc_hat)
            step_rows.append({
                "year": yr,
                "month": mo,
                "Tháng dự báo": f"{mo:02d}/{yr}",
                "Số tuần ISO": n_w,
                "Dân số dự kiến": round(pop_yr, 0),
                "Tỷ suất inc_pw (/100k/tuần)": round(inc_hat, 3),
                "Ca dự báo": cases_hat,
                "Ca dự báo std (seeds)": round(float(std_cases[idx]), 1),
                "Ca/tuần": cases_pw_hat,
                "log_inc_hat": z_hat,
                "log_inc_seed_std": round(float(std_logs[idx]), 4),
                "Cảnh báo dịch": tier_lbl,
                "tier_color": tier_col,
            })
        all_forecasts[m_name] = pd.DataFrame(step_rows)

    # Khoảng dự báo thực sự trên thang log (Student-t PI 80% chính + 95% mở rộng + Conformal check)
    best_fc = all_forecasts[best_model_name].copy()
    t11_cases = float(ts_df["cases"].iloc[-1])
    sigma_obs_anchor = float(math.sqrt(math.log1p(float(err_pct_latest) ** 2)))

    pi_meta_rows: List[Dict[str, Any]] = []
    lower_80, upper_80, lower_95, upper_95 = [], [], [], []
    lower_inc_80_list, upper_inc_80_list = [], []
    half_width_pct, err_abs_equiv = [], []
    near_flags, crossed_lists, interval_ranges, advisory_notes = [], [], [], []

    for h_idx in range(1, len(forecast_targets) + 1):
        row = best_fc.iloc[h_idx - 1]
        yr, mo, n_w = int(row["year"]), int(row["month"]), int(row["Số tuần ISO"])
        pop_yr = float(row["Dân số dự kiến"])
        z_hat = float(row["log_inc_hat"])
        seed_sd = float(row["log_inc_seed_std"])
        errs_h = np.asarray(residuals_by_h.get(h_idx, []), dtype=float)
        n_e = max(len(errs_h), 2)
        s_h = float(np.sqrt(np.mean(errs_h ** 2))) if len(errs_h) else 0.40
        s_tot = float(math.sqrt((s_h ** 2) * (1.0 + 1.0 / n_e) + sigma_obs_anchor ** 2 + seed_sd ** 2))

        t_80 = float(stats.t.ppf(0.5 + PI_PRIMARY_LEVEL / 2.0, df=max(n_e - 1, 1)))
        t_95 = float(stats.t.ppf(0.5 + PI_OUTER_LEVEL / 2.0, df=max(n_e - 1, 1)))
        q_conf_80 = float(
            np.quantile(np.abs(errs_h), min(1.0, math.ceil(PI_PRIMARY_LEVEL * (n_e + 1)) / n_e))
        ) if len(errs_h) else t_80 * s_h

        scale = (pop_yr / 100_000.0) * n_w
        lo80_inc = float(math.exp(z_hat - t_80 * s_tot))
        hi80_inc = float(math.exp(z_hat + t_80 * s_tot))
        lo80_c = lo80_inc * scale
        hi80_c = hi80_inc * scale
        lo95_c = float(math.exp(z_hat - t_95 * s_tot)) * scale
        hi95_c = float(math.exp(z_hat + t_95 * s_tot)) * scale
        c_hat = float(row["Ca dự báo"])

        assert 0.0 < lo95_c <= lo80_c <= c_hat <= hi80_c <= hi95_c, "Mất thứ tự khoảng dự báo trên thang log."

        adv = evaluate_threshold_advisory(float(row["Tỷ suất inc_pw (/100k/tuần)"]), lo80_inc, hi80_inc)
        lower_80.append(lo80_c)
        upper_80.append(hi80_c)
        lower_95.append(lo95_c)
        upper_95.append(hi95_c)
        lower_inc_80_list.append(round(lo80_inc, 3))
        upper_inc_80_list.append(round(hi80_inc, 3))
        eq_half = 0.5 * (hi80_c - lo80_c)
        err_abs_equiv.append(round(eq_half, 0))
        half_width_pct.append(round(100.0 * eq_half / max(c_hat, 1.0), 2))
        near_flags.append(adv["near_threshold"])
        crossed_lists.append(adv["crossed_thresholds"])
        interval_ranges.append(adv["interval_tier_range"])
        advisory_notes.append(adv["advisory_note"])

        pi_meta_rows.append({
            "Tháng dự báo": row["Tháng dự báo"],
            "h": h_idx,
            "n_cv_residuals": int(len(errs_h)),
            "df_t": max(n_e - 1, 1),
            "s_cv_log": round(s_h, 4),
            "s_total_log": round(s_tot, 4),
            "t_80": round(t_80, 3),
            "t_95": round(t_95, 3),
            "conformal_q80_log": round(q_conf_80, 4),
            "lo_log_80": round(z_hat - t_80 * s_tot, 4),
            "hi_log_80": round(z_hat + t_80 * s_tot, 4),
        })

    best_fc["lower"] = lower_80
    best_fc["upper"] = upper_80
    best_fc["lower_95"] = lower_95
    best_fc["upper_95"] = upper_95
    best_fc["lower_inc_pw_80"] = lower_inc_80_list
    best_fc["upper_inc_pw_80"] = upper_inc_80_list
    best_fc["Sai số (± ca)"] = err_abs_equiv
    best_fc["Sai số (± %)"] = half_width_pct
    best_fc["Khoảng dự báo [PI 80%]"] = [f"[{lo:,.0f} – {hi:,.0f}]" for lo, hi in zip(lower_80, upper_80)]
    best_fc["Khoảng dự báo [Min – Max]"] = best_fc["Khoảng dự báo [PI 80%]"]
    best_fc["So với T11/2026"] = [f"{((c / t11_cases) - 1.0) * 100.0:+.1f}%" for c in best_fc["Ca dự báo"]]
    best_fc["near_threshold"] = near_flags
    best_fc["crossed_thresholds"] = crossed_lists
    best_fc["interval_tier_range"] = interval_ranges
    best_fc["advisory_note"] = advisory_notes
    best_fc["date"] = pd.to_datetime(dict(year=best_fc["year"], month=best_fc["month"], day=1)) + pd.offsets.MonthEnd(0)

    # Local SHAP cho 3 tháng dự báo:
    # - Nếu best_model_name là XGBoost Regressor -> giải thích bằng TreeSHAP trên đặc trưng dự báo 3 tháng.
    # - Nếu best_model_name là Ridge Regression (mặc định thực nghiệm) -> giải thích bằng LinearSHAP trên z_fc.
    fc_xgb_x = fc_feature_rows["XGBoost Regressor"][features].to_numpy(dtype=float)
    fc_xgb_contribs = xai_bundle["full_ml_models"]["XGBoost Regressor"].get_booster().predict(
        xgb.DMatrix(fc_xgb_x, feature_names=features), pred_contribs=True
    )
    if best_model_name == "XGBoost Regressor":
        local_shap_mat = fc_xgb_contribs[:, :-1]
        local_base_val = xai_bundle["xgb_base"]
        local_shap_label = "XGBoost TreeSHAP"
    else:
        feat_src = fc_feature_rows[best_model_name if best_model_name in fc_feature_rows else "Ridge Regression"]
        fc_ridge_x = feat_src[features].to_numpy(dtype=float)
        z_fc = xai_bundle["ridge_full"].named_steps["scaler"].transform(fc_ridge_x)
        local_shap_mat = (z_fc - xai_bundle["z_mean"]) * xai_bundle["ridge_coef"]
        local_base_val = xai_bundle["ridge_base"]
        local_shap_label = "Ridge LinearSHAP"

    local_records = []
    for i, (yr, mo) in enumerate(forecast_targets):
        rec = {"Tháng": f"{mo:02d}/{yr}", "Base log(inc_pw)": round(local_base_val, 3)}
        for j, fname in enumerate(features):
            rec[fname] = round(float(local_shap_mat[i, j]), 4)
        local_records.append(rec)
    local_shap_df = pd.DataFrame(local_records)

    # Local Occlusion độc lập mô hình trên đúng mô hình được chọn
    occ_model = xai_bundle["full_ml_models"].get(best_model_name, xai_bundle["ridge_full"])
    occ_feats_df = fc_feature_rows[best_model_name if best_model_name in fc_feature_rows else "Ridge Regression"][features]
    occ_rows: List[Dict[str, Any]] = []
    for i, (yr, mo) in enumerate(forecast_targets):
        occ_vals = compute_local_occlusion(occ_model, occ_feats_df.iloc[i].to_numpy(dtype=float), x_full, features)
        occ_rows.append({"Tháng": f"{mo:02d}/{yr}", **{k: round(v, 4) for k, v in occ_vals.items()}})
    local_occlusion_df = pd.DataFrame(occ_rows)

    # Đối chiếu bất đồng dự báo giữa tất cả mô hình / baseline (tỷ lệ max/min)
    fc_labels = [f"{mo:02d}/{yr}" for yr, mo in forecast_targets]
    forecast_comparison_df = pd.DataFrame(
        {m_name: df_f["Ca dự báo"].round(0).to_numpy(dtype=float) for m_name, df_f in all_forecasts.items()},
        index=fc_labels,
    )
    model_spread_max_min = {
        lbl: round(
            float(forecast_comparison_df.loc[lbl].max() / max(float(forecast_comparison_df.loc[lbl].min()), 1.0)),
            2,
        )
        for lbl in fc_labels
    }

    pop_2027_new, _ = get_population_and_density_fn(2027, 1)
    thr_high_4w = q75 * (pop_2027_new / 100_000.0) * 4.0
    thr_vhigh_4w = q90 * (pop_2027_new / 100_000.0) * 4.0

    return {
        "q50": q50,
        "q75": q75,
        "q90": q90,
        "thr_high_4w": thr_high_4w,
        "thr_vhigh_4w": thr_vhigh_4w,
        "best_fc": best_fc,
        "all_forecasts": all_forecasts,
        "forecast_comparison_df": forecast_comparison_df,
        "model_spread_max_min": model_spread_max_min,
        "pi_meta": {
            "method": "Asymmetric Student-t prediction interval on log(inc_pw) calibrated from rolling-origin multi-step CV residuals",
            "primary_level": PI_PRIMARY_LEVEL,
            "outer_level": PI_OUTER_LEVEL,
            "anchor_obs_sigma_log": round(sigma_obs_anchor, 4),
            "threshold_proximity_pct": THRESHOLD_PROXIMITY_PCT,
            "climate_caveat": "Backtest đệ quy dùng khí hậu thực đo; dự báo 01–02/2027 dùng khí hậu trung bình lịch sử 13 trạm nên sai số thực tế có thể rộng hơn.",
            "per_horizon": pi_meta_rows,
        },
        "local_shap_label": local_shap_label,
        "local_base_val": local_base_val,
        "local_shap_mat": local_shap_mat,
        "local_shap_df": local_shap_df,
        "local_occlusion_df": local_occlusion_df,
    }
