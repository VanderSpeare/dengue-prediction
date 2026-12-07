"""
baselines.py
============
Các mô hình baseline thống kê chuẩn chuỗi thời gian (thuần NumPy + SciPy,
không phụ thuộc statsmodels):
- Persistence (Lag-1)
- Seasonal-Naive (Lag-12)
- Seasonal Mean Baseline
- ETS (AICc giữa SES ETS(A,N,N) và Damped Holt ETS(A,Ad,N))
- ARIMA (AICc giữa ARIMA(1,1,0), ARIMA(0,1,1) và ARIMA(1,0,0))
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy import optimize


BASELINE_NAMES: Tuple[str, ...] = (
    "Persistence (Lag-1)",
    "Persistence x Seasonal Factor",
    "AR(1)",
    "Seasonal-Naive (Lag-12)",
    "ETS (AICc)",
    "ARIMA (AICc)",
    "Seasonal Mean Baseline",
)


def seasonal_log_change_by_month(train_df: pd.DataFrame) -> Dict[int, float]:
    """
    Hệ số mùa trên thang log: trung bình log(inc_t) - log(inc_{t-1}) theo tháng, CHỈ tính từ train
    (không dùng r_mean toàn chuỗi vì nó chứa cả các tháng validation => rò rỉ). Chỉ lấy cặp tháng liên tiếp.
    """
    d = train_df.sort_values(["year", "month"])
    idx = (d["year"].to_numpy(dtype=int) * 12 + d["month"].to_numpy(dtype=int))
    y = d["y_log_inc"].to_numpy(dtype=float)
    mo = d["month"].to_numpy(dtype=int)
    acc: Dict[int, List[float]] = {}
    for i in range(1, len(d)):
        if idx[i] - idx[i - 1] == 1:
            acc.setdefault(int(mo[i]), []).append(float(y[i] - y[i - 1]))
    return {m: float(np.mean(v)) for m, v in acc.items()}


def predict_persistence_seasonal(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    mode: str = "1step",
) -> np.ndarray:
    """Persistence x hệ số mùa: z_t = z_{t-1} + delta_mùa(tháng t); h-step cộng dồn delta từ cuối train."""
    delta = seasonal_log_change_by_month(train_df)
    months = val_df["month"].to_numpy(dtype=int)
    steps = np.array([delta.get(int(m), 0.0) for m in months], dtype=float)
    if mode == "1step" and "log_inc_lag1" in val_df.columns:
        return val_df["log_inc_lag1"].to_numpy(dtype=float) + steps
    return float(train_df["y_log_inc"].iloc[-1]) + np.cumsum(steps)


def predict_ar1(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    mode: str = "1step",
) -> np.ndarray:
    """Baseline AR(1) trên log(inc_pw): y_t = a + b * y_{t-1}, fallback về Persistence nếu mẫu quá ít hoặc bất ổn."""
    y_tr = train_df["y_log_inc"].to_numpy(dtype=float)
    steps = len(val_df)
    if "log_inc_lag1" in train_df.columns:
        pair = train_df[["log_inc_lag1", "y_log_inc"]].dropna()
        x_tr = pair["log_inc_lag1"].to_numpy(dtype=float)
        y_fit = pair["y_log_inc"].to_numpy(dtype=float)
        finite = np.isfinite(x_tr) & np.isfinite(y_fit)
        x_tr, y_fit = x_tr[finite], y_fit[finite]
    else:
        x_tr, y_fit = y_tr[:-1], y_tr[1:]

    if len(x_tr) < 3 or np.std(x_tr) < 1e-12:
        val_lag1 = val_df["log_inc_lag1"].to_numpy(dtype=float) if "log_inc_lag1" in val_df.columns else None
        return predict_persistence(y_tr, steps, val_lag1=val_lag1, mode=mode)

    b, a = np.polyfit(x_tr, y_fit, 1)
    if not (np.isfinite(a) and np.isfinite(b)) or abs(float(b)) >= 1.2:
        val_lag1 = val_df["log_inc_lag1"].to_numpy(dtype=float) if "log_inc_lag1" in val_df.columns else None
        return predict_persistence(y_tr, steps, val_lag1=val_lag1, mode=mode)

    last_val = float(y_tr[-1])
    if mode == "1step" and "log_inc_lag1" in val_df.columns:
        lag1 = val_df["log_inc_lag1"].to_numpy(dtype=float)
        preds = float(a) + float(b) * lag1
        return np.where(np.isfinite(lag1), preds, last_val)

    cur = last_val
    lo_b, hi_b = float(np.min(y_tr) - 4.0), float(np.max(y_tr) + 4.0)
    out: List[float] = []
    for _ in range(steps):
        cur = float(np.clip(float(a) + float(b) * cur, lo_b, hi_b))
        out.append(cur)
    return np.asarray(out, dtype=float)


def _aicc(sse: float, n_obs: int, n_params: int) -> float:
    n_safe = max(int(n_obs), 1)
    sse_safe = max(float(sse), 1e-12)
    denom = max(n_safe - n_params - 1, 1)
    return float(n_safe * np.log(sse_safe / n_safe) + 2.0 * n_params + (2.0 * n_params * (n_params + 1)) / denom)


def predict_persistence(
    y_hist: np.ndarray,
    steps: int,
    val_lag1: Optional[np.ndarray] = None,
    mode: str = "1step",
) -> np.ndarray:
    """Dự báo Persistence (random walk): 1-step lấy giá trị thực kỳ trước; h-step giữ nguyên cuối chuỗi."""
    y = np.asarray(y_hist, dtype=float)
    last_val = float(y[-1])
    if mode == "1step" and val_lag1 is not None and len(val_lag1) == steps:
        out = np.asarray(val_lag1, dtype=float).copy()
        out = np.where(np.isfinite(out), out, last_val)
        return out
    return np.full(int(steps), last_val, dtype=float)


def predict_seasonal_naive(
    val_df: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    fallback_val: float,
) -> np.ndarray:
    """Dự báo Seasonal-Naive: lấy log(inc_pw) của cùng tháng năm trước (t - 12)."""
    preds: List[float] = []
    for row in val_df.itertuples():
        yr = int(row.year)
        mo = int(row.month)
        val = ts_lookup.get((yr - 1, mo))
        if val is None or not np.isfinite(val):
            # Nếu thiếu (yr - 1, mo) ở năm đầu 2024, thử tra giá trị mới nhất cùng tháng trong ts_lookup trước yr
            candidates = [ts_lookup[(y, mo)] for (y, m) in ts_lookup if m == mo and y < yr and np.isfinite(ts_lookup[(y, mo)])]
            val = float(candidates[-1]) if candidates else float(fallback_val)
        preds.append(float(val))
    return np.asarray(preds, dtype=float)


def predict_seasonal_mean(train_df: pd.DataFrame, val_df: pd.DataFrame) -> np.ndarray:
    """Dự báo bằng trung bình tháng lịch sử (trong tập huấn luyện)."""
    month_means = train_df.groupby("month")["y_log_inc"].mean().to_dict()
    global_mean = float(train_df["y_log_inc"].mean())
    return np.asarray([float(month_means.get(int(m), global_mean)) for m in val_df["month"]], dtype=float)


def fit_predict_ets(y_hist: np.ndarray, steps: int) -> np.ndarray:
    """
    Khớp và dự báo ETS chọn theo AICc giữa SES ETS(A,N,N) và Damped Holt ETS(A,Ad,N)
    trên thang log(inc_pw) (bảo đảm hội tụ và ổn định cả với N nhỏ).
    """
    y = np.asarray(y_hist, dtype=float)
    y = y[np.isfinite(y)]
    h = max(int(steps), 1)
    if len(y) == 0:
        return np.zeros(h, dtype=float)
    if len(y) < 4:
        return np.full(h, float(y[-1]), dtype=float)

    n = len(y)
    # 1) SES: ETS(A,N,N)
    def ses_sse(params: np.ndarray) -> float:
        alpha, l0 = float(params[0]), float(params[1])
        if not (0.01 <= alpha <= 0.99):
            return 1e12
        level = l0
        sse = 0.0
        for yt in y:
            err = yt - level
            sse += err * err
            level = alpha * yt + (1.0 - alpha) * level
        return float(sse)

    res1 = optimize.minimize(
        ses_sse,
        x0=np.array([0.5, float(y[0])], dtype=float),
        method="Nelder-Mead",
        options={"maxiter": 400, "xatol": 1e-4, "fatol": 1e-6},
    )
    a1 = float(np.clip(res1.x[0], 0.01, 0.99))
    l01 = float(res1.x[1]) if np.isfinite(res1.x[1]) else float(y[0])
    level = l01
    sse1 = 0.0
    for yt in y:
        sse1 += (yt - level) ** 2
        level = a1 * yt + (1.0 - a1) * level
    aicc1 = _aicc(sse1, n, 3)
    fc1 = np.full(h, level, dtype=float)

    if n < 6:
        return np.clip(fc1, -10.0, 15.0)

    # 2) Damped Holt: ETS(A,Ad,N)
    b_init = float(y[1] - y[0])
    def holt_sse(params: np.ndarray) -> float:
        alpha, beta, phi, l0, b0 = [float(v) for v in params]
        if not (0.01 <= alpha <= 0.99 and 0.0 <= beta <= alpha and 0.50 <= phi <= 0.98):
            return 1e12
        lvl, trd = l0, b0
        sse = 0.0
        for yt in y:
            yhat = lvl + phi * trd
            err = yt - yhat
            sse += err * err
            lvl_new = alpha * yt + (1.0 - alpha) * yhat
            trd = beta * (lvl_new - lvl) + (1.0 - beta) * phi * trd
            lvl = lvl_new
        return float(sse)

    res2 = optimize.minimize(
        holt_sse,
        x0=np.array([0.5, 0.1, 0.85, float(y[0]), b_init], dtype=float),
        method="Nelder-Mead",
        options={"maxiter": 500, "xatol": 1e-4, "fatol": 1e-6},
    )
    a2 = float(np.clip(res2.x[0], 0.01, 0.99))
    b2 = float(np.clip(res2.x[1], 0.0, a2))
    p2 = float(np.clip(res2.x[2], 0.50, 0.98))
    l02 = float(res2.x[3]) if np.isfinite(res2.x[3]) else float(y[0])
    b02 = float(res2.x[4]) if np.isfinite(res2.x[4]) else b_init
    lvl, trd = l02, b02
    sse2 = 0.0
    for yt in y:
        yhat = lvl + p2 * trd
        sse2 += (yt - yhat) ** 2
        lvl_new = a2 * yt + (1.0 - a2) * yhat
        trd = b2 * (lvl_new - lvl) + (1.0 - b2) * p2 * trd
        lvl = lvl_new
    aicc2 = _aicc(sse2, n, 6)
    fc2_list: List[float] = []
    acc = 0.0
    for step_i in range(1, h + 1):
        acc += p2 ** step_i
        fc2_list.append(float(lvl + acc * trd))
    fc2 = np.asarray(fc2_list, dtype=float)

    chosen = fc1 if (aicc1 <= aicc2 or not np.all(np.isfinite(fc2))) else fc2
    return np.clip(chosen, float(np.min(y) - 4.0), float(np.max(y) + 4.0))


def fit_predict_arima(y_hist: np.ndarray, steps: int) -> np.ndarray:
    """
    Khớp và dự báo mô hình ARIMA gọn nhẹ (ARIMA(1,1,0), ARIMA(0,1,1), ARIMA(1,0,0))
    chọn theo AICc trên thang log(inc_pw), có giới hạn ổn định nghiệm.
    """
    y = np.asarray(y_hist, dtype=float)
    y = y[np.isfinite(y)]
    h = max(int(steps), 1)
    if len(y) == 0:
        return np.zeros(h, dtype=float)
    if len(y) < 5:
        return np.full(h, float(y[-1]), dtype=float)

    candidates: List[Tuple[float, np.ndarray]] = []
    dy = np.diff(y)

    # 1) ARIMA(1,1,0) no drift
    if len(dy) >= 4:
        x_ar = dy[:-1]
        y_ar = dy[1:]
        denom = float(np.dot(x_ar, x_ar))
        phi = float(np.clip(np.dot(x_ar, y_ar) / denom, -0.95, 0.95)) if denom > 1e-12 else 0.0
        res_ar = y_ar - phi * x_ar
        sse_ar = float(np.sum(res_ar ** 2))
        aicc_ar = _aicc(sse_ar, len(res_ar), 2)
        cur_y = float(y[-1])
        cur_dy = float(dy[-1])
        fc_ar: List[float] = []
        for _ in range(h):
            cur_dy = phi * cur_dy
            cur_y = cur_y + cur_dy
            fc_ar.append(cur_y)
        candidates.append((aicc_ar, np.asarray(fc_ar, dtype=float)))

        # 2) ARIMA(0,1,1) no drift
        def ma1_sse(theta_arr: np.ndarray) -> float:
            theta = float(theta_arr[0])
            if abs(theta) >= 0.98:
                return 1e12
            prev_e = 0.0
            sse_v = 0.0
            for val in dy:
                err = float(val) - theta * prev_e
                sse_v += err * err
                prev_e = err
            return float(sse_v)

        res_ma = optimize.minimize(
            ma1_sse,
            x0=np.array([0.0], dtype=float),
            method="Nelder-Mead",
            options={"maxiter": 300, "xatol": 1e-4, "fatol": 1e-6},
        )
        theta = float(np.clip(res_ma.x[0], -0.95, 0.95))
        prev_e = 0.0
        sse_ma = 0.0
        for val in dy:
            err = float(val) - theta * prev_e
            sse_ma += err * err
            prev_e = err
        aicc_ma = _aicc(sse_ma, len(dy), 2)
        fc_ma = np.full(h, float(y[-1] + theta * prev_e), dtype=float)
        candidates.append((aicc_ma, fc_ma))

    # 3) ARIMA(1,0,0) với hệ số chặn (mean-reverting level AR(1))
    x_lvl = np.column_stack([np.ones(len(y) - 1), y[:-1]])
    y_lvl = y[1:]
    beta, *_ = np.linalg.lstsq(x_lvl, y_lvl, rcond=None)
    if len(beta) == 2 and abs(float(beta[1])) < 0.98:
        res_lvl = y_lvl - (x_lvl @ beta)
        aicc_lvl = _aicc(float(np.sum(res_lvl ** 2)), len(res_lvl), 3)
        cur = float(y[-1])
        fc_lvl: List[float] = []
        for _ in range(h):
            cur = float(beta[0] + beta[1] * cur)
            fc_lvl.append(cur)
        candidates.append((aicc_lvl, np.asarray(fc_lvl, dtype=float)))

    if not candidates:
        return np.full(h, float(y[-1]), dtype=float)

    candidates.sort(key=lambda item: item[0])
    chosen = candidates[0][1]
    return np.clip(chosen, float(np.min(y) - 4.0), float(np.max(y) + 4.0))


def forecast_baseline_fold(
    name: str,
    f_tr: pd.DataFrame,
    f_va: pd.DataFrame,
    ts_lookup: Dict[Tuple[int, int], float],
    mode: str = "1step",
) -> np.ndarray:
    """
    Sinh dự báo trên thang log(inc_pw) cho một fold CV hoặc tập dự báo.
    - mode='1step': với Persistence / ETS / ARIMA, cập nhật tuần tự từng giá trị thực tế trong f_va.
    - mode='hstep': dự báo đa bước thuần túy từ cuối f_tr mà không nhìn thấy f_va.
    """
    y_tr = f_tr["y_log_inc"].to_numpy(dtype=float)
    h = len(f_va)
    if h == 0:
        return np.array([], dtype=float)

    if name == "Persistence (Lag-1)":
        lag1 = f_va["log_inc_lag1"].to_numpy(dtype=float) if "log_inc_lag1" in f_va.columns else None
        return predict_persistence(y_tr, h, val_lag1=lag1, mode=mode)
    if name == "Persistence x Seasonal Factor":
        return predict_persistence_seasonal(f_tr, f_va, mode=mode)
    if name == "AR(1)":
        return predict_ar1(f_tr, f_va, mode=mode)
    if name == "Seasonal-Naive (Lag-12)":
        return predict_seasonal_naive(f_va, ts_lookup, fallback_val=float(y_tr[-1]))
    if name == "Seasonal Mean Baseline":
        return predict_seasonal_mean(f_tr, f_va)
    if name in ("ETS (AICc)", "ARIMA (AICc)"):
        fn = fit_predict_ets if name == "ETS (AICc)" else fit_predict_arima
        if mode == "hstep":
            return fn(y_tr, h)
        cur_hist = list(y_tr)
        preds: List[float] = []
        for y_actual in f_va["y_log_inc"].to_numpy(dtype=float):
            preds.append(float(fn(np.asarray(cur_hist, dtype=float), 1)[0]))
            cur_hist.append(float(y_actual))
        return np.asarray(preds, dtype=float)

    raise ValueError(f"Baseline không được hỗ trợ: {name}")
