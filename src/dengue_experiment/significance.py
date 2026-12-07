"""
significance.py
===============
Kiểm định ghép cặp trên sai số OOF (Expanding-Window CV) giữa một mô hình ứng viên và mốc
Persistence, bằng block bootstrap. Chỉ số chính là CV trên các tháng đủ 100% (`complete`);
CV trên toàn bộ tháng thật gồm cả tuần đại diện (`real`) là chỉ số phụ có cảnh báo.
Cỡ mẫu rất nhỏ nên khoảng tin cậy rộng là kết quả trung thực, không phải lỗi.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

PERSISTENCE_NAME = "Persistence (Lag-1)"
PRIMARY_METRIC_NAME = "CV_Complete_MAPE (%)"


def block_bootstrap_ci(
    diffs: np.ndarray,
    block: int = 2,
    n_boot: int = 5000,
    seed: int = 42,
    level: float = 0.95,
) -> tuple[float, float]:
    """Khoảng tin cậy percentile cho trung bình chênh lệch ghép cặp (moving-block bootstrap)."""
    d = np.asarray(diffs, dtype=float)
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 3:
        return float("nan"), float("nan")
    b = max(1, min(int(block), n))
    n_blocks = math.ceil(n / b)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n - b + 1, size=(n_boot, n_blocks))
    idx = (starts[:, :, None] + np.arange(b)[None, None, :]).reshape(n_boot, -1)[:, :n]
    means = d[idx].mean(axis=1)
    alpha = (1.0 - level) / 2.0
    return float(np.quantile(means, alpha)), float(np.quantile(means, 1.0 - alpha))


def paired_comparison(
    oof_df: pd.DataFrame,
    model_a: str,
    model_b: str,
    subset: str,
    seed: int = 42,
) -> Dict[str, Any]:
    """So sánh a - b trên APE (điểm %) và |log-error|; chênh lệch âm nghĩa là a tốt hơn."""
    if subset == "complete":
        mask = (oof_df["data_source"] == "complete").to_numpy(dtype=bool)
    elif subset == "real":
        mask = (~oof_df["is_imputed"].astype(bool)).to_numpy(dtype=bool)
    else:
        raise ValueError(f"subset không hợp lệ: {subset}")

    actual = oof_df.loc[mask, "Thực tế"].to_numpy(dtype=float)
    pa = oof_df.loc[mask, model_a].to_numpy(dtype=float)
    pb = oof_df.loc[mask, model_b].to_numpy(dtype=float)
    ape_a = np.abs(pa - actual) / actual * 100.0
    ape_b = np.abs(pb - actual) / actual * 100.0
    d_ape = ape_a - ape_b
    d_log = np.abs(np.log(pa / actual)) - np.abs(np.log(pb / actual))

    lo, hi = block_bootstrap_ci(d_ape, seed=seed)
    lo_l, hi_l = block_bootstrap_ci(d_log, seed=seed)
    n = int(mask.sum())
    return {
        "subset": subset,
        "n_months": n,
        "mape_a": float(np.mean(ape_a)) if n else float("nan"),
        "mape_b": float(np.mean(ape_b)) if n else float("nan"),
        "mean_diff_ape_pp": float(np.mean(d_ape)) if n else float("nan"),
        "ci95_diff_ape_pp": [lo, hi],
        "mean_diff_abs_log": float(np.mean(d_log)) if n else float("nan"),
        "ci95_diff_abs_log": [lo_l, hi_l],
        "a_wins": int(np.sum(d_ape < 0)),
        "b_wins": int(np.sum(d_ape > 0)),
        "ties": int(np.sum(d_ape == 0)),
        "ci_excludes_zero": bool(np.isfinite(lo) and (lo > 0 or hi < 0)),
        "a_better_point_estimate": bool(n and np.mean(d_ape) < 0),
    }


def build_significance_report(
    oof_df: pd.DataFrame,
    candidate: str,
    reference: str = PERSISTENCE_NAME,
    seed: int = 42,
) -> Dict[str, Any]:
    """Kết luận trung thực: mô hình ứng viên chỉ được chấp nhận khi không thua mốc ở cả hai tập tháng."""
    if candidate == reference:
        return {
            "candidate": candidate,
            "reference": reference,
            "primary_metric": PRIMARY_METRIC_NAME,
            "verdict_code": "reference_is_candidate",
            "accepted_over_persistence": False,
            "verdict_text": "Mô hình ứng viên trùng với mốc Persistence.",
            "comparisons": [],
        }

    comps = [paired_comparison(oof_df, candidate, reference, s, seed=seed) for s in ("complete", "real")]
    complete, real = comps
    both_better = complete["a_better_point_estimate"] and real["a_better_point_estimate"]
    sig_better = all(c["ci_excludes_zero"] and c["a_better_point_estimate"] for c in comps)
    sig_worse = any(c["ci_excludes_zero"] and not c["a_better_point_estimate"] for c in comps)

    if sig_worse:
        code, text = "reference_significantly_better", (
            f"{reference} tốt hơn {candidate} có ý nghĩa thống kê trên ít nhất một tập tháng."
        )
    elif sig_better:
        code, text = "candidate_significantly_better", (
            f"{candidate} tốt hơn {reference} có ý nghĩa thống kê trên cả hai tập tháng."
        )
    else:
        code, text = "indistinguishable", (
            f"Chưa đủ bằng chứng để phân biệt {candidate} với {reference} "
            f"(khoảng tin cậy 95% của chênh lệch APE chứa 0; n={complete['n_months']} tháng đủ 100%, "
            f"n={real['n_months']} tháng thật)."
        )
        if not both_better:
            text += f" {candidate} không vượt {reference} ở cả hai tập tháng nên không được tuyên bố là tốt hơn."

    return {
        "candidate": candidate,
        "reference": reference,
        "primary_metric": PRIMARY_METRIC_NAME,
        "verdict_code": code,
        "accepted_over_persistence": bool(sig_better),
        "verdict_text": text,
        "bootstrap": {"method": "moving-block bootstrap", "block": 2, "n_boot": 5000, "level": 0.95},
        "comparisons": comps,
    }
