"""
data_pipeline.py
================
Nạp, kiểm kê, chuẩn hóa và kiểm chứng dữ liệu 4 trụ cột:
1. Dịch tễ HCDC (Excel -> complete / rep_week / missing, loại năm 2023).
2. Leave-Weeks-Out Backtest cho tuần đại diện & % MoM Leave-One-Year-Out.
3. Dân số & diện tích trước/sau sáp nhập 1/7/2025 -> tỷ suất inc_pw & log(inc_pw).
4. Khí hậu & GIS IDW đồng nhất trên CÙNG 13 trạm TP.HCM lõi cho cả hai giai đoạn.
5. Phân tích EDA & chẩn đoán tương quan Spearman / VIF.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import openpyxl
import pandas as pd
from scipy import stats

try:
    from ..mongo_data_service import mongo_data_service
except ImportError:
    try:
        from mongo_data_service import mongo_data_service
    except ImportError:
        mongo_data_service = None

from .config import (
    FEATURE_SETS,
    LABEL_WEIGHT_SIGMA0,
    NEW_ONLY_DISTRICTS,
    NEW_ONLY_SUBREGIONS,
    OLD_AREA_KM2,
    PRIMARY_FEATURES,
    START_YEAR,
    aedes_score,
    compute_flood_zone_status,
    haversine_km,
    idw_interpolate,
    seasonal_tide_factor,
)


def load_hcdc_excel(excel_path: Path, start_year: int = START_YEAR) -> Dict[str, Any]:
    """Đọc và phân loại dữ liệu dịch tễ HCDC từ Excel local hoặc MongoDB fallback."""
    headers = None
    records: List[List[Any]] = []

    if excel_path is not None and Path(excel_path).exists():
        wb = openpyxl.load_workbook(excel_path, data_only=True)
        ws = wb["Sốt xuất huyết TP.HCM"]

        header_row_idx: Optional[int] = None
        for r_idx in range(1, min(20, ws.max_row + 1)):
            row_vals = [ws.cell(r_idx, c).value for c in range(1, 16)]
            if "Năm" in row_vals and "TỔNG CA THÁNG" in row_vals:
                header_row_idx = r_idx
                break

        assert header_row_idx is not None, "Không tìm thấy dòng tiêu đề chứa 'Năm' và 'TỔNG CA THÁNG'."
        headers = [ws.cell(header_row_idx, c).value for c in range(1, 16)]

        for r_idx in range(header_row_idx + 1, ws.max_row + 1):
            first_val = ws.cell(r_idx, 1).value
            if isinstance(first_val, str) and "GHI CHÚ" in first_val.upper():
                break
            row_vals = [ws.cell(r_idx, c).value for c in range(1, 16)]
            if any(v is not None for v in row_vals):
                records.append(row_vals)
    elif mongo_data_service and mongo_data_service.is_connected:
        doc = mongo_data_service.load_json_document(
            "hcmc_official_2023_2026",
            collection_name="hcmc_official_cases",
        )
        raw_rows = (doc or {}).get("raw_rows") or []
        header_row_idx = None
        for idx, r in enumerate(raw_rows):
            row_vals = list(r[:15]) + [None] * max(0, 15 - len(r))
            if "Năm" in row_vals and "TỔNG CA THÁNG" in row_vals:
                header_row_idx = idx
                headers = row_vals
                break
        assert header_row_idx is not None, "Không tìm thấy dòng tiêu đề HCDC trong MongoDB."
        for r in raw_rows[header_row_idx + 1 :]:
            first_val = r[0] if r else None
            if isinstance(first_val, str) and "GHI CHÚ" in first_val.upper():
                break
            row_vals = list(r[:15]) + [None] * max(0, 15 - len(r))
            if any(v is not None for v in row_vals):
                records.append(row_vals)
    else:
        raise FileNotFoundError(f"HCDC Excel file not found and MongoDB unavailable: {excel_path}")

    raw_df = pd.DataFrame(records, columns=headers)

    week_num = pd.to_numeric(raw_df["Tuần"], errors="coerce")
    weekly_df = raw_df.loc[week_num.notna()].copy()
    weekly_df["year"] = pd.to_numeric(weekly_df["Năm"], errors="raise").astype(int)
    weekly_df["month"] = pd.to_numeric(weekly_df["Tháng"], errors="raise").astype(int)
    weekly_df["week"] = week_num.loc[week_num.notna()].astype(int)
    weekly_df["cases_week"] = pd.to_numeric(weekly_df["Ca tuần – dùng để tổng hợp"], errors="coerce")
    weekly_df["cum_week"] = pd.to_numeric(weekly_df["Tích lũy – dùng để tổng hợp"], errors="coerce")
    weekly_df["scope"] = weekly_df["Phạm vi địa bàn"].astype(str).str.strip()
    weekly_df = weekly_df.loc[weekly_df["year"] >= start_year].copy().reset_index(drop=True)

    monthly_mask = raw_df["Tuần"].astype(str).str.startswith("TỔNG THÁNG")
    monthly_df = raw_df.loc[monthly_mask].copy()
    monthly_df["year"] = pd.to_numeric(monthly_df["Năm"], errors="raise").astype(int)
    monthly_df["month"] = pd.to_numeric(monthly_df["Tháng"], errors="raise").astype(int)
    monthly_df["obs_cases"] = pd.to_numeric(monthly_df["TỔNG CA THÁNG"], errors="coerce")
    monthly_df["cum_end"] = pd.to_numeric(monthly_df["Tích lũy – dùng để tổng hợp"], errors="coerce")
    monthly_df["partial_sum"] = pd.to_numeric(monthly_df["Ca tuần – dùng để tổng hợp"], errors="coerce")
    monthly_df["method_note"] = monthly_df["Cách tính / mức đủ số liệu"].astype(str).str.strip()
    monthly_df["scope"] = monthly_df["Phạm vi địa bàn"].astype(str).str.strip()
    monthly_df = monthly_df.loc[monthly_df["year"] >= start_year].copy()

    wk_counts = weekly_df.groupby(["year", "month"], as_index=False).agg(
        n_weeks=("week", "count"),
        n_obs_weeks=("cases_week", "count"),
        rep_week_mean=("cases_week", "mean"),
    )
    monthly_df = monthly_df.merge(wk_counts, on=["year", "month"], how="left")
    monthly_df = monthly_df.sort_values(["year", "month"]).reset_index(drop=True)

    monthly_df["data_source"] = np.where(
        monthly_df["obs_cases"].notna(),
        "complete",
        np.where(monthly_df["n_obs_weeks"] >= 1, "rep_week", "missing"),
    )
    monthly_df["rep_cases"] = np.where(
        monthly_df["data_source"] == "rep_week",
        monthly_df["rep_week_mean"] * monthly_df["n_weeks"],
        np.nan,
    )
    monthly_df["eff_cases"] = monthly_df["obs_cases"].combine_first(monthly_df["rep_cases"])

    annual_mask = raw_df["Tuần"].astype(str).str.startswith("TỔNG CẢ NĂM")
    annual_df = raw_df.loc[annual_mask, ["Năm", "TỔNG CA THÁNG", "Cách tính / mức đủ số liệu"]].copy()
    annual_df["year"] = annual_df["Năm"].astype(int)
    annual_df["annual_total"] = pd.to_numeric(annual_df["TỔNG CA THÁNG"], errors="coerce")
    annual_df = annual_df.loc[annual_df["year"] >= start_year].copy().reset_index(drop=True)

    # Bất biến cấu trúc thuần túy (không chứa số cứng phụ thuộc snapshot)
    assert len(monthly_df) > 0, "Không có dữ liệu tháng hợp lệ sau khi lọc năm."
    assert (weekly_df["year"] >= start_year).all(), f"Vẫn còn dữ liệu tuần trước {start_year}."
    assert (monthly_df["year"] >= start_year).all(), f"Vẫn còn dữ liệu tháng trước {start_year}."
    assert (annual_df["year"] >= start_year).all(), f"Vẫn còn dữ liệu tổng năm trước {start_year}."
    assert set(monthly_df["data_source"].unique()).issubset({"complete", "rep_week", "missing"})

    audit_rows: List[Dict[str, Any]] = []
    for y, grp in monthly_df.groupby("year"):
        ann_match = annual_df.loc[annual_df["year"] == y, "annual_total"]
        audit_rows.append({
            "Năm": int(y),
            "Tổng số tháng": int(len(grp)),
            "Tháng đủ số liệu": int((grp["data_source"] == "complete").sum()),
            "Tháng có tuần đại diện": int((grp["data_source"] == "rep_week").sum()),
            "Tháng trống": int((grp["data_source"] == "missing").sum()),
            "Mốc tích lũy cuối": float(ann_match.iloc[0]) if len(ann_match) else np.nan,
            "Địa giới": ", ".join(dict.fromkeys(grp["scope"].tolist())),
        })

    return {
        "weekly_df": weekly_df,
        "monthly_df": monthly_df,
        "annual_df": annual_df,
        "audit_rows": audit_rows,
        "piv_obs": monthly_df.pivot(index="month", columns="year", values="obs_cases"),
        "piv_eff": monthly_df.pivot(index="month", columns="year", values="eff_cases"),
        "piv_src": monthly_df.pivot(index="month", columns="year", values="data_source"),
        "piv_nobs": monthly_df.pivot(index="month", columns="year", values="n_obs_weeks"),
        "piv_nw": monthly_df.pivot(index="month", columns="year", values="n_weeks"),
        "piv_cum": monthly_df.pivot(index="month", columns="year", values="cum_end"),
    }


def run_leave_weeks_out_backtest(
    weekly_df: pd.DataFrame,
    monthly_df: pd.DataFrame,
) -> Tuple[pd.DataFrame, Dict[int, float]]:
    """Kiểm chứng sai số quy đổi từ k=1,2,3 tuần đại diện trên các tháng đủ 100% tuần thật."""
    full_week_months = monthly_df.loc[
        (monthly_df["data_source"] == "complete")
        & (monthly_df["n_obs_weeks"] == monthly_df["n_weeks"])
        & ~((monthly_df["year"] == 2025) & (monthly_df["month"] == 6)),
        ["year", "month", "n_weeks", "obs_cases"],
    ].copy()

    rep_bt_rows: List[Dict[str, Any]] = []
    rep_week_sigma: Dict[int, float] = {}
    for k_sub in (1, 2, 3):
        errs_k: List[float] = []
        apes_k: List[float] = []
        n_months_k = 0
        for r in full_week_months.itertuples():
            w_vals = weekly_df.loc[
                (weekly_df["year"] == r.year) & (weekly_df["month"] == r.month),
                "cases_week",
            ].dropna().to_numpy(dtype=float)
            if len(w_vals) <= k_sub:
                continue
            n_months_k += 1
            actual_sum = float(w_vals.sum())
            n_w_tot = len(w_vals)
            for comb in itertools.combinations(w_vals, k_sub):
                est_sum = float(np.mean(comb) * n_w_tot)
                errs_k.append(est_sum - actual_sum)
                apes_k.append(abs(est_sum - actual_sum) / actual_sum)
        arr_err = np.asarray(errs_k, dtype=float)
        arr_ape = np.asarray(apes_k, dtype=float)
        rep_week_sigma[k_sub] = float(np.median(arr_ape)) if len(arr_ape) else 0.05
        rep_bt_rows.append({
            "Số tuần đại diện (k)": k_sub,
            "Số tháng chuẩn kiểm chứng": n_months_k,
            "Số tổ hợp thử": int(len(arr_ape)),
            "MAE (ca)": round(float(np.mean(np.abs(arr_err))), 1) if len(arr_err) else 0.0,
            "RMSE (ca)": round(float(np.sqrt(np.mean(arr_err ** 2))), 1) if len(arr_err) else 0.0,
            "MAPE (%)": round(float(np.mean(arr_ape) * 100.0), 2) if len(arr_ape) else 0.0,
            "Median APE (%)": round(float(np.median(arr_ape) * 100.0), 2) if len(arr_ape) else 0.0,
        })

    return pd.DataFrame(rep_bt_rows), rep_week_sigma


def compute_mom_and_loyo_backtest(
    weekly_df: pd.DataFrame,
    monthly_df: pd.DataFrame,
    piv_eff: pd.DataFrame,
    piv_nw: pd.DataFrame,
) -> Dict[str, Any]:
    """Tính tốc độ biến động mùa vụ % MoM theo tuần ISO và kiểm chứng Leave-One-Year-Out."""
    clean_pw = (piv_eff / piv_nw).copy()
    old_06_mask = (
        (weekly_df["year"] == 2025)
        & (weekly_df["month"] == 6)
        & (weekly_df["scope"].str.contains("cũ", case=False, na=False))
    )
    if old_06_mask.any():
        old_06_2025_pw = float(weekly_df.loc[old_06_mask, "cases_week"].mean())
        clean_pw.loc[6, 2025] = old_06_2025_pw
    else:
        old_06_2025_pw = float(clean_pw.loc[6, 2025])

    mom_pw = clean_pw.pct_change(fill_method=None)
    if 7 in mom_pw.index and 2025 in mom_pw.columns:
        mom_pw.loc[7, 2025] = np.nan

    years_sorted = sorted(int(c) for c in clean_pw.columns)
    r_mean: Dict[int, float] = {mo: float(mom_pw.loc[mo].mean()) for mo in range(2, 13)}
    r_std: Dict[int, float] = {mo: float(mom_pw.loc[mo].std(ddof=0)) for mo in range(2, 13)}
    n_ref: Dict[int, int] = {mo: int(mom_pw.loc[mo].notna().sum()) for mo in range(2, 13)}

    r_1_vals = [
        float((clean_pw.loc[1, y] - clean_pw.loc[12, y - 1]) / clean_pw.loc[12, y - 1])
        for y in years_sorted[1:]
        if (y - 1) in clean_pw.columns and pd.notna(clean_pw.loc[1, y]) and pd.notna(clean_pw.loc[12, y - 1])
    ]
    r_1 = float(np.mean(r_1_vals)) if r_1_vals else 0.0
    r_mean[1] = r_1
    r_std[1] = float(np.std(r_1_vals, ddof=0)) if r_1_vals else 0.0
    n_ref[1] = len(r_1_vals)

    rate_summary = pd.DataFrame([
        {
            "Tháng": mo,
            "Số năm % MoM": n_ref[mo],
            "Tốc độ % MoM TB": round(r_mean[mo] * 100.0, 2),
            "Độ lệch chuẩn (%)": round(float(r_std.get(mo, 0.0)) * 100.0, 2),
        }
        for mo in range(1, 13)
    ])

    bt_rows: List[Dict[str, Any]] = []
    for y in years_sorted:
        for mo in range(2, 13):
            if (
                pd.notna(piv_eff.loc[mo, y])
                and pd.notna(piv_eff.loc[mo - 1, y])
                and not (y == 2025 and mo in (6, 7))
            ):
                others = mom_pw.loc[mo].drop(y).dropna()
                if len(others) > 0:
                    pred = float(clean_pw.loc[mo - 1, y]) * (1.0 + float(others.mean())) * float(piv_nw.loc[mo, y])
                    actual = float(piv_eff.loc[mo, y])
                    err = pred - actual
                    bt_rows.append({
                        "Tháng/Năm": f"{mo:02d}/{y}",
                        "Thực tế": actual,
                        "Ước lượng % MoM": pred,
                        "Số năm tham chiếu": int(len(others)),
                        "Sai lệch": err,
                        "APE (%)": abs(err) / actual * 100.0,
                    })

    bt_df = pd.DataFrame(bt_rows)
    bt_mae = float(bt_df["Sai lệch"].abs().mean()) if not bt_df.empty else 0.0
    bt_rmse = float(np.sqrt(np.mean(bt_df["Sai lệch"] ** 2))) if not bt_df.empty else 0.0
    bt_mape = float(bt_df["APE (%)"].mean()) if not bt_df.empty else 0.0
    median_ape = float(bt_df["APE (%)"].median() / 100.0) if not bt_df.empty else 0.15

    return {
        "clean_pw": clean_pw,
        "old_06_2025_pw": old_06_2025_pw,
        "r_mean": r_mean,
        "r_std": r_std,
        "n_ref": n_ref,
        "r_1": r_1,
        "rate_summary": rate_summary,
        "bt_df": bt_df,
        "bt_mae": bt_mae,
        "bt_rmse": bt_rmse,
        "bt_mape": bt_mape,
        "median_ape": median_ape,
    }


def _compute_pure_mom_reference(
    piv_obs: pd.DataFrame,
    piv_nw: pd.DataFrame,
    monthly_df: pd.DataFrame,
    r_mean: Dict[int, float],
    r_1: float,
) -> pd.DataFrame:
    """Tính chuỗi tham chiếu % MoM thuần cho các tháng chưa đủ tổng tháng (dùng để đối chiếu trực quan)."""
    mom_ref_piv = piv_obs.copy()
    valid_months = sorted((int(r.year), int(r.month)) for r in monthly_df.itertuples())

    # Điền thuận khi tháng trước có số liệu
    for yr, mo in valid_months:
        if pd.notna(mom_ref_piv.loc[mo, yr]):
            continue
        prev_yr, prev_mo = (yr - 1, 12) if mo == 1 else (yr, mo - 1)
        if prev_yr in mom_ref_piv.columns and pd.notna(mom_ref_piv.loc[prev_mo, prev_yr]) and not (yr == 2025 and mo == 7):
            prev_pw = float(mom_ref_piv.loc[prev_mo, prev_yr] / piv_nw.loc[prev_mo, prev_yr])
            rate = r_1 if mo == 1 else r_mean[mo]
            mom_ref_piv.loc[mo, yr] = prev_pw * (1.0 + rate) * float(piv_nw.loc[mo, yr])

    # Điền nghịch cho những ô chưa có giá trị (như 07–08/2025, 03/2026)
    for yr, mo in reversed(valid_months):
        if pd.notna(mom_ref_piv.loc[mo, yr]):
            continue
        next_yr, next_mo = (yr + 1, 1) if mo == 12 else (yr, mo + 1)
        if next_yr in mom_ref_piv.columns and pd.notna(mom_ref_piv.loc[next_mo, next_yr]):
            next_pw = float(mom_ref_piv.loc[next_mo, next_yr] / piv_nw.loc[next_mo, next_yr])
            rate = r_1 if next_mo == 1 else r_mean[next_mo]
            mom_ref_piv.loc[mo, yr] = (next_pw / (1.0 + rate)) * float(piv_nw.loc[mo, yr])

    return mom_ref_piv


def reconstruct_series_and_population(
    excel_audit: Dict[str, Any],
    rep_week_sigma: Dict[int, float],
    mom_info: Dict[str, Any],
    adm1_path: Path,
    pop_density_path: Path,
) -> Dict[str, Any]:
    """Quy đổi tuần đại diện, ước lượng phần dư tích lũy cho tháng 0w, gắn trọng số sai số và chuẩn hóa dân số."""
    monthly_df = excel_audit["monthly_df"]
    weekly_df = excel_audit["weekly_df"]
    piv_obs = excel_audit["piv_obs"]
    piv_nw = excel_audit["piv_nw"]
    piv_cum = excel_audit["piv_cum"]

    r_mean = mom_info["r_mean"]
    r_std = mom_info["r_std"]
    n_ref = mom_info["n_ref"]
    r_1 = mom_info["r_1"]
    median_ape = mom_info["median_ape"]
    old_06_2025_pw = mom_info["old_06_2025_pw"]

    sigma_m = {mo: (r_std[mo] if n_ref[mo] >= 2 else median_ape) for mo in range(1, 13)}
    mom_ref_piv = _compute_pure_mom_reference(piv_obs, piv_nw, monthly_df, r_mean, r_1)

    filled_piv = piv_obs.copy()
    imputed_records: List[Dict[str, Any]] = []

    def record_adjusted(
        year: int,
        month: int,
        scope: str,
        kind_label: str,
        pure_mom_est: float,
        final_est: float,
        err_pct: float,
        note: str,
        lower_floor: float = 0.0,
    ) -> None:
        filled_piv.loc[month, year] = final_est
        err_abs = final_est * err_pct
        low = max(lower_floor, final_est - err_abs)
        high = final_est + err_abs
        imputed_records.append({
            "year": year,
            "month": month,
            "Tháng/Năm": f"{month:02d}/{year}",
            "Địa giới": scope,
            "Loại xử lý": kind_label,
            "Ước lượng thuần % MoM": round(pure_mom_est, 1),
            "Số ca suy ra (Ràng buộc)": round(final_est, 1),
            "Sai số (± ca)": round(err_abs, 1),
            "Sai số (± %)": round(err_pct * 100.0, 2),
            "Khoảng [Min, Max]": f"[{low:,.0f} – {high:,.0f}]",
            "lower": low,
            "upper": high,
            "Ràng buộc / Ghi chú": note,
        })

    # Bước A: Quy đổi trực tiếp các tháng có tuần đại diện
    rep_rows_df = monthly_df.loc[monthly_df["data_source"] == "rep_week"].sort_values(["year", "month"])
    err_pct_latest = 0.0
    latest_ym = (int(monthly_df["year"].iloc[-1]), int(monthly_df["month"].iloc[-1]))

    for r in rep_rows_df.itertuples():
        yr, mo = int(r.year), int(r.month)
        scope_lbl = "Cũ" if (yr < 2025 or (yr == 2025 and mo < 7)) else "Mới"
        k_obs, n_w = int(r.n_obs_weeks), int(r.n_weeks)
        est_cases = float(r.rep_cases)
        obs_sum = float(r.partial_sum)
        mom_ref_val = float(mom_ref_piv.loc[mo, yr]) if pd.notna(mom_ref_piv.loc[mo, yr]) else est_cases
        sub_w = weekly_df.loc[
            (weekly_df["year"] == yr) & (weekly_df["month"] == mo) & weekly_df["cases_week"].notna()
        ].sort_values("week")
        w_txt = ", ".join(f"W{int(w.week)}={int(round(w.cases_week))}" for w in sub_w.itertuples())
        err_pct = float(rep_week_sigma[min(k_obs, 3)])
        note_txt = f"TB {k_obs}/{n_w}w thật ({w_txt}) × {n_w}w"

        # Nếu là tháng cuối cùng và chỉ có một phần số tuần, đối chiếu thêm phần tăng tích lũy
        if (yr, mo) == latest_ym and k_obs < n_w:
            last_w_num = int(sub_w["week"].max())
            cum_cur_df = weekly_df.loc[(weekly_df["year"] == yr) & (weekly_df["week"] == last_w_num), "cum_week"]
            prev_mo = mo - 1 if mo > 1 else None
            if not cum_cur_df.empty and prev_mo and pd.notna(piv_cum.loc[prev_mo, yr]):
                cum_diff_kw = float(cum_cur_df.iloc[0]) - float(piv_cum.loc[prev_mo, yr])
                cum_prorate = cum_diff_kw * float(n_w) / float(k_obs)
                err_pct = float(max(err_pct, abs(cum_prorate - est_cases) / max(est_cases, 1.0)))
                note_txt = f"TB {k_obs}/{n_w}w thật ({w_txt}) × {n_w}w (đối chiếu cum {k_obs}w: {cum_prorate:,.0f})"

        if (yr, mo) == latest_ym:
            err_pct_latest = err_pct

        record_adjusted(
            yr, mo, scope_lbl, f"Tuần đại diện ({k_obs}/{n_w}w)",
            mom_ref_val, est_cases, err_pct, note_txt, lower_floor=obs_sum,
        )

    # Bước B: Ước lượng các tháng trống (0 tuần) từ phần dư mốc tích lũy đầu/cuối khối
    miss_rows_df = monthly_df.loc[monthly_df["data_source"] == "missing"].sort_values(["year", "month"])
    for r in miss_rows_df.itertuples():
        yr, mo = int(r.year), int(r.month)
        scope_lbl = "Cũ" if (yr < 2025 or (yr == 2025 and mo < 7)) else "Mới"
        n_w = int(r.n_weeks)
        mom_ref_val = float(mom_ref_piv.loc[mo, yr]) if pd.notna(mom_ref_piv.loc[mo, yr]) else 1000.0

        # Tìm mốc tích lũy gần nhất bao trùm tháng trống (cùng năm, c_mo >= mo)
        anchor_mo = next(
            (m_c for m_c in range(mo, 13) if m_c in piv_cum.index and pd.notna(piv_cum.loc[m_c, yr])),
            None,
        )
        if anchor_mo is not None:
            prior_cums = [m_p for m_p in range(1, mo) if m_p in piv_cum.index and pd.notna(piv_cum.loc[m_p, yr])]
            start_mo = (prior_cums[-1] + 1) if prior_cums else 1
            prior_cum_val = float(piv_cum.loc[prior_cums[-1], yr]) if prior_cums else 0.0
            block_total = float(piv_cum.loc[anchor_mo, yr]) - prior_cum_val
            other_known = float(
                sum(float(filled_piv.loc[m_k, yr]) for m_k in range(start_mo, anchor_mo + 1) if m_k != mo and pd.notna(filled_piv.loc[m_k, yr]))
            )
            est_val = max(1.0, block_total - other_known)
            assert np.isclose(other_known + est_val, block_total, atol=1e-5), "Lệch tổng khối tích lũy."
            reconcile_pct = abs(est_val - mom_ref_val) / max(est_val, 1.0)
            err_pct = float(np.sqrt(max(sigma_m[mo], median_ape) ** 2 + (0.5 * reconcile_pct) ** 2))
            note_txt = f"Phần dư tích lũy T{start_mo:02d}–T{anchor_mo:02d}/{yr % 100:02d} = {block_total:,.0f} − các tháng đã biết ({other_known:,.0f})"
            kind_lbl = f"Ước lượng tích lũy (0/{n_w}w)"
        else:
            est_val = mom_ref_val
            err_pct = float(max(sigma_m[mo], median_ape))
            note_txt = "Ước lượng % MoM (không có mốc tích lũy)"
            kind_lbl = f"Ước lượng % MoM (0/{n_w}w)"

        record_adjusted(yr, mo, scope_lbl, kind_lbl, mom_ref_val, est_val, err_pct, note_txt, lower_floor=0.0)
        if (yr, mo) == latest_ym:
            err_pct_latest = err_pct

    imputed_errors_df = pd.DataFrame(imputed_records).sort_values(["year", "month"]).reset_index(drop=True)
    assert len(imputed_errors_df) == int((monthly_df["data_source"] != "complete").sum())

    # Ghép chuỗi liên tục
    ts_df = monthly_df[["year", "month", "n_weeks", "n_obs_weeks", "obs_cases", "data_source", "scope"]].copy()
    ts_df["data_source"] = ts_df["data_source"].replace({"missing": "imputed"})
    ts_df["cases"] = [float(filled_piv.loc[r.month, r.year]) for r in ts_df.itertuples()]
    ts_df["is_complete"] = ts_df["data_source"] == "complete"
    ts_df["is_imputed"] = ts_df["data_source"] == "imputed"
    ts_df["date"] = pd.to_datetime(dict(year=ts_df["year"], month=ts_df["month"], day=1)) + pd.offsets.MonthEnd(0)
    ts_df = ts_df.merge(
        imputed_errors_df[["year", "month", "Sai số (± ca)", "Sai số (± %)", "lower", "upper"]],
        on=["year", "month"],
        how="left",
    )

    assert int(ts_df["cases"].isna().sum()) == 0, "Vẫn còn giá trị NaN sau xử lý chuỗi ca."
    assert (ts_df["cases"] > 0).all(), "Số ca sau chuẩn hóa phải dương."

    # Lan truyền sai số nhãn: rel_err -> sigma_log -> inverse-variance sample weight
    ts_df["rel_err"] = ts_df["Sai số (± ca)"].fillna(0.0).astype(float) / ts_df["cases"].astype(float)
    ts_df["sigma_log"] = np.sqrt(np.log1p(ts_df["rel_err"] ** 2))
    ts_df["sample_weight"] = 1.0 / (1.0 + (ts_df["rel_err"] / LABEL_WEIGHT_SIGMA0) ** 2)

    # Dân số & mật độ theo mốc 1/7/2025
    adm1_df = (
        pd.read_csv(adm1_path)
        if adm1_path and Path(adm1_path).exists()
        else mongo_data_service.load_dataset("population_adm1_2024", adm1_path)
    )
    pop_old_2024 = float(adm1_df.loc[adm1_df["ADM1_EN"] == "Ho Chi Minh city", "T_TL"].iloc[0])
    pop_bd_2024 = float(adm1_df.loc[adm1_df["ADM1_EN"] == "Binh Duong", "T_TL"].iloc[0])
    pop_brvt_2024 = float(adm1_df.loc[adm1_df["ADM1_EN"] == "Ba Ria - Vung Tau", "T_TL"].iloc[0])
    pop_new_2024 = pop_old_2024 + pop_bd_2024 + pop_brvt_2024

    pop_dens_df = (
        pd.read_csv(pop_density_path)
        if pop_density_path and Path(pop_density_path).exists()
        else mongo_data_service.load_dataset("population_density_3years", pop_density_path)
    )
    prov_row = pop_dens_df.loc[
        (pop_dens_df["level"] == "province") & (pop_dens_df["province"] == "TP. Hồ Chí Minh")
    ].iloc[0]
    assert np.isclose(float(prov_row["pop_2024"]), pop_new_2024, rtol=1e-4), "Lệch tổng dân số 2024 giữa 2 file dân số."

    new_area_km2 = float(prov_row["area_km2"])
    cagr_new = float(prov_row["pop_2025"]) / float(prov_row["pop_2024"]) - 1.0

    hcmc_dist_pop = pop_dens_df.loc[
        (pop_dens_df["level"] == "district") & (pop_dens_df["province"] == "TP. Hồ Chí Minh")
    ].copy()
    old_dist_pop = hcmc_dist_pop.loc[~hcmc_dist_pop["region_name"].isin(NEW_ONLY_DISTRICTS)].copy()
    cagr_old = float(old_dist_pop["pop_2025"].sum()) / float(old_dist_pop["pop_2024"].sum()) - 1.0

    def get_population_and_density(year: int, is_merged: int) -> Tuple[float, float]:
        if int(is_merged) == 0:
            pop = pop_old_2024 * ((1.0 + cagr_old) ** (int(year) - 2024))
            return float(pop), float(pop / OLD_AREA_KM2)
        pop = pop_new_2024 * ((1.0 + cagr_new) ** (int(year) - 2024))
        return float(pop), float(pop / new_area_km2)

    ts_df["is_merged"] = ((ts_df["year"] > 2025) | ((ts_df["year"] == 2025) & (ts_df["month"] >= 7))).astype(int)
    pop_pairs = [get_population_and_density(int(r.year), int(r.is_merged)) for r in ts_df.itertuples()]
    ts_df["population"] = [p for p, _ in pop_pairs]
    ts_df["pop_density"] = [d for _, d in pop_pairs]
    ts_df["cases_pw_raw"] = ts_df["cases"] / ts_df["n_weeks"]
    ts_df["cases_pw_clean"] = ts_df["cases_pw_raw"].copy()
    ts_df.loc[(ts_df["year"] == 2025) & (ts_df["month"] == 6), "cases_pw_clean"] = old_06_2025_pw
    ts_df["inc_pw"] = ts_df["cases_pw_clean"] / (ts_df["population"] / 100_000.0)
    ts_df["y_log_inc"] = np.log(ts_df["inc_pw"])
    assert (ts_df["inc_pw"] > 0).all(), "Tỷ suất inc_pw phải dương."

    ts_lookup = {(int(r.year), int(r.month)): float(r.y_log_inc) for r in ts_df.itertuples()}

    return {
        "filled_piv": filled_piv,
        "imputed_errors_df": imputed_errors_df,
        "err_pct_latest": err_pct_latest,
        "ts_df": ts_df,
        "ts_lookup": ts_lookup,
        "pop_old_2024": pop_old_2024,
        "pop_new_2024": pop_new_2024,
        "new_area_km2": new_area_km2,
        "cagr_old": cagr_old,
        "cagr_new": cagr_new,
        "hcmc_dist_pop": hcmc_dist_pop,
        "old_dist_pop": old_dist_pop,
        "get_population_and_density": get_population_and_density,
    }


def _compute_station_weights(
    st_meta: pd.DataFrame,
    dist_df: pd.DataFrame,
    pop_col: str,
) -> Dict[str, float]:
    """Phân bổ trọng số trạm khí tượng theo dân số các quận/huyện gần nhất (+ 2% làm mượt)."""
    raw_w = {str(s): 0.0 for s in st_meta["station"]}
    st_records = st_meta.to_dict("records")
    for drow in dist_df.itertuples():
        d_lat, d_lon, d_pop = float(drow.lat), float(drow.lon), float(getattr(drow, pop_col))
        nearest = min(st_records, key=lambda s: haversine_km(d_lat, d_lon, s["lat"], s["lon"]))
        raw_w[str(nearest["station"])] += d_pop
    total_pop = sum(raw_w.values())
    smooth = 0.02 * total_pop / max(len(raw_w), 1)
    smoothed = {k: v + smooth for k, v in raw_w.items()}
    norm = max(sum(smoothed.values()), 1e-12)
    return {k: v / norm for k, v in smoothed.items()}


def _aggregate_month_climate_gis(
    sub_df: pd.DataFrame,
    w_map: Dict[str, float],
    flood_props_list: List[dict],
    month: int,
) -> Dict[str, Any]:
    w_vec = sub_df["station"].map(w_map).to_numpy(dtype=float)
    w_vec = w_vec / w_vec.sum()
    rain_w = float(np.dot(sub_df["precipitation_sum"].to_numpy(dtype=float), w_vec))
    max_d_w = float(np.dot(sub_df["max_daily_rain_mm"].to_numpy(dtype=float), w_vec))
    hdays_w = float(np.dot(sub_df["heavy_rain_days"].to_numpy(dtype=float), w_vec))
    temp_w = float(np.dot(sub_df["temp_mean"].to_numpy(dtype=float), w_vec))
    hum_w = float(np.dot(sub_df["humidity_mean"].to_numpy(dtype=float), w_vec))

    st_dicts = sub_df[["lat", "lon", "precipitation_sum", "max_daily_rain_mm", "heavy_rain_days"]].to_dict("records")
    zone_scores: List[float] = []
    for zp in flood_props_list:
        z_rain = idw_interpolate(zp["center_lat"], zp["center_lon"], st_dicts, "precipitation_sum")
        z_max_d = idw_interpolate(zp["center_lat"], zp["center_lon"], st_dicts, "max_daily_rain_mm")
        z_hdays = idw_interpolate(zp["center_lat"], zp["center_lon"], st_dicts, "heavy_rain_days")
        zone_scores.append(compute_flood_zone_status(zp, z_rain, z_max_d, month, z_hdays)["flood_score"])

    return {
        "rain_w": rain_w,
        "max_daily_rain_w": max_d_w,
        "heavy_rain_days_w": hdays_w,
        "temp_w": temp_w,
        "hum_w": hum_w,
        "aedes_score": aedes_score(temp_w, hum_w, rain_w),
        "flood_risk": float(np.mean(zone_scores)),
        "tide_factor": seasonal_tide_factor(month),
    }


def build_consistent_13station_climate_and_features(
    ts_df: pd.DataFrame,
    station_weather_path: Path,
    flood_zones_path: Path,
    old_dist_pop: pd.DataFrame,
    hcmc_dist_pop: pd.DataFrame,
    start_year: int = START_YEAR,
) -> Dict[str, Any]:
    """
    Tổng hợp chuỗi khí hậu & GIS IDW ĐỒNG NHẤT trên CÙNG 13 trạm TP.HCM lõi cho CẢ HAI GIAI ĐOẠN
    (trước & sau sáp nhập 1/7/2025) để loại bỏ đứt gãy trạm đo/phân bổ không gian.
    Đồng thời ghi nhận kiểm toán 13 vs 28 trạm hậu sáp nhập.
    """
    st_df = (
        pd.read_csv(station_weather_path)
        if station_weather_path and Path(station_weather_path).exists()
        else mongo_data_service.load_dataset("hcmc_station_rain_multisource", station_weather_path)
    )
    st_df = st_df.loc[st_df["year"] >= start_year].copy()
    if flood_zones_path and Path(flood_zones_path).exists():
        with open(flood_zones_path, "r", encoding="utf-8") as f:
            flood_geo = json.load(f)
    elif mongo_data_service and mongo_data_service.is_connected:
        flood_geo = mongo_data_service.load_geojson("hcmc_flood_zones") or {}
    else:
        flood_geo = {}
    flood_props_list = [feat["properties"] for feat in flood_geo.get("features", [])]

    stations_meta = st_df[["station", "subregion", "lat", "lon"]].drop_duplicates().sort_values("station").reset_index(drop=True)
    old_stations_meta = stations_meta.loc[~stations_meta["subregion"].isin(NEW_ONLY_SUBREGIONS)].reset_index(drop=True)
    assert len(old_stations_meta) > 0 and len(flood_props_list) > 0, "Thiếu trạm cũ hoặc vùng ngập."

    weights_old = _compute_station_weights(old_stations_meta, old_dist_pop, "pop_2024")
    weights_new = _compute_station_weights(stations_meta, hcmc_dist_pop, "pop_2025")

    clim_rows: List[Dict[str, Any]] = []
    audit_diff_rows: List[Dict[str, float]] = []
    for (yr, mo), grp in st_df.groupby(["year", "month"]):
        sub_13 = grp.loc[~grp["subregion"].isin(NEW_ONLY_SUBREGIONS)].copy()
        agg_13 = _aggregate_month_climate_gis(sub_13, weights_old, flood_props_list, int(mo))
        agg_13.update({"year": int(yr), "month": int(mo), "n_stations_used": int(len(sub_13))})
        clim_rows.append(agg_13)

        if yr > 2025 or (yr == 2025 and mo >= 7):
            agg_28 = _aggregate_month_climate_gis(grp.copy(), weights_new, flood_props_list, int(mo))
            audit_diff_rows.append({
                "rain_13": agg_13["rain_w"],
                "rain_28": agg_28["rain_w"],
                "aedes_13": agg_13["aedes_score"],
                "aedes_28": agg_28["aedes_score"],
                "flood_13": agg_13["flood_risk"],
                "flood_28": agg_28["flood_risk"],
            })

    climate_gis_df = pd.DataFrame(clim_rows).sort_values(["year", "month"]).reset_index(drop=True)

    diff_df = pd.DataFrame(audit_diff_rows)
    climate_13_vs_28_audit = {
        "n_post_merger_months": int(len(diff_df)),
        "station_count_consistent": int(len(old_stations_meta)),
        "station_count_merged_network": int(len(stations_meta)),
        "rain_mae_mm": round(float((diff_df["rain_13"] - diff_df["rain_28"]).abs().mean()), 2) if not diff_df.empty else 0.0,
        "rain_max_abs_diff_mm": round(float((diff_df["rain_13"] - diff_df["rain_28"]).abs().max()), 2) if not diff_df.empty else 0.0,
        "rain_pearson_r": round(float(diff_df["rain_13"].corr(diff_df["rain_28"])), 4) if len(diff_df) >= 2 else 1.0,
        "aedes_mae": round(float((diff_df["aedes_13"] - diff_df["aedes_28"]).abs().mean()), 2) if not diff_df.empty else 0.0,
        "flood_mae": round(float((diff_df["flood_13"] - diff_df["flood_28"]).abs().mean()), 2) if not diff_df.empty else 0.0,
    }

    # Trung bình khí hậu lịch sử 12 tháng trên CÙNG 13 trạm TP.HCM lõi (dùng cho dự báo 2027)
    st_13_all = st_df.loc[~st_df["subregion"].isin(NEW_ONLY_SUBREGIONS)].copy()
    clim_13_station_means = st_13_all.groupby(["month", "station", "lat", "lon"], as_index=False)[
        ["precipitation_sum", "max_daily_rain_mm", "heavy_rain_days", "temp_mean", "humidity_mean"]
    ].mean()
    clim_13_rows: List[Dict[str, Any]] = []
    for mo, grp in clim_13_station_means.groupby("month"):
        agg = _aggregate_month_climate_gis(grp, weights_old, flood_props_list, int(mo))
        agg["month"] = int(mo)
        clim_13_rows.append(agg)
    clim_13_monthly = pd.DataFrame(clim_13_rows).set_index("month")

    model_df = (
        ts_df.merge(climate_gis_df, on=["year", "month"], how="left")
        .sort_values(["year", "month"])
        .reset_index(drop=True)
    )
    assert int(model_df[["rain_w", "aedes_score", "flood_risk", "pop_density"]].isna().sum().sum()) == 0

    model_df["log_inc_lag1"] = model_df["y_log_inc"].shift(1)
    model_df["log_inc_lag2"] = model_df["y_log_inc"].shift(2)
    model_df["month_sin"] = np.sin(2.0 * np.pi * model_df["month"] / 12.0)
    model_df["month_cos"] = np.cos(2.0 * np.pi * model_df["month"] / 12.0)
    model_df["rain_lag1"] = model_df["rain_w"].shift(1)
    model_df["rain_lag2"] = model_df["rain_w"].shift(2)
    model_df["heavy_rain_days_lag1"] = model_df["heavy_rain_days_w"].shift(1)
    model_df["aedes_score_lag1"] = model_df["aedes_score"].shift(1)
    model_df["flood_risk_lag1"] = model_df["flood_risk"].shift(1)

    model_df["is_transition"] = ((model_df["year"] == 2025) & (model_df["month"] == 6)).astype(int)
    is_comp = model_df["is_complete"].astype(bool)
    model_df["strict_real"] = (
        is_comp
        & is_comp.shift(1).fillna(False).astype(bool)
        & is_comp.shift(2).fillna(False).astype(bool)
    )

    all_candidate_cols = FEATURE_SETS["S4_Legacy_All (10)"]
    df_clean = (
        model_df.loc[model_df["is_transition"] == 0]
        .dropna(subset=all_candidate_cols + ["y_log_inc"])
        .copy()
        .reset_index(drop=True)
    )
    # Tách tháng cuối (11/2026 là tuần đại diện mới nhất làm điểm neo dự báo) khỏi tập df_eval
    last_yr, last_mo = int(df_clean["year"].iloc[-1]), int(df_clean["month"].iloc[-1])
    df_eval = df_clean.loc[~((df_clean["year"] == last_yr) & (df_clean["month"] == last_mo))].copy().reset_index(drop=True)

    # Khóa Holdout = 3 tháng đủ số liệu cuối cùng trước điểm neo (T08–T10/2026)
    holdout_n = 3
    train_df = df_eval.iloc[:-holdout_n].copy().reset_index(drop=True)
    test_df = df_eval.iloc[-holdout_n:].copy().reset_index(drop=True)

    assert len(df_clean) > 0 and len(train_df) > 0 and len(test_df) == holdout_n
    assert set(zip(train_df["year"], train_df["month"])).isdisjoint(set(zip(test_df["year"], test_df["month"])))
    assert int(df_clean[PRIMARY_FEATURES].isna().sum().sum()) == 0

    return {
        "stations_meta": stations_meta,
        "old_stations_meta": old_stations_meta,
        "weights_old": weights_old,
        "weights_new": weights_new,
        "climate_gis_df": climate_gis_df,
        "clim_13_monthly": clim_13_monthly,
        "climate_13_vs_28_audit": climate_13_vs_28_audit,
        "model_df": model_df,
        "df_clean": df_clean,
        "df_eval": df_eval,
        "train_df": train_df,
        "test_df": test_df,
    }


def compute_feature_diagnostics(
    df_clean: pd.DataFrame,
    feature_cols: List[str],
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Tính tương quan Spearman với y_log_inc và VIF cho một tập đặc trưng."""
    spearman_mat = df_clean[feature_cols + ["y_log_inc"]].corr(method="spearman")
    target_corr = spearman_mat["y_log_inc"].drop("y_log_inc")

    x_std = df_clean[feature_cols].to_numpy(dtype=float)
    x_std = (x_std - x_std.mean(axis=0)) / np.where(x_std.std(axis=0) > 1e-12, x_std.std(axis=0), 1.0)
    vif_vals: List[float] = []
    for j in range(x_std.shape[1]):
        y_j = x_std[:, j]
        x_other = np.column_stack([np.ones(len(y_j)), np.delete(x_std, j, axis=1)])
        beta, *_ = np.linalg.lstsq(x_other, y_j, rcond=None)
        y_hat = x_other @ beta
        ss_res = float(np.sum((y_j - y_hat) ** 2))
        ss_tot = float(np.sum((y_j - y_j.mean()) ** 2))
        r2_j = 1.0 - (ss_res / max(ss_tot, 1e-12))
        vif_vals.append(1.0 / max(1.0 - r2_j, 1e-6))

    diag_df = pd.DataFrame({
        "Đặc trưng": feature_cols,
        "Spearman vs y_log_inc": [round(float(target_corr[f]), 3) for f in feature_cols],
        "VIF": [round(float(v), 2) for v in vif_vals],
        "Mức VIF": ["Cao (>10)" if v > 10 else ("Trung bình (5–10)" if v > 5 else "An toàn (<=5)") for v in vif_vals],
    }).sort_values("VIF", ascending=False).reset_index(drop=True)

    return diag_df, spearman_mat


def _spearman_and_ols(x_ser: pd.Series, y_ser: pd.Series) -> Tuple[float, List[float], List[float]]:
    pair = pd.DataFrame({
        "x": pd.to_numeric(x_ser, errors="coerce"),
        "y": pd.to_numeric(y_ser, errors="coerce"),
    }).dropna()
    if len(pair) < 3:
        return 0.0, [], []
    r_sp = float(pair["x"].corr(pair["y"], method="spearman"))
    slope, intercept = np.polyfit(pair["x"].to_numpy(dtype=float), pair["y"].to_numpy(dtype=float), 1)
    xs = np.linspace(float(pair["x"].min()), float(pair["x"].max()), 30)
    ys = slope * xs + intercept
    return r_sp, xs.tolist(), ys.tolist()


def compute_eda_relationships(
    model_df: pd.DataFrame,
    district_breakdown_path: Path,
    hcmc_dist_pop: pd.DataFrame,
    start_year: int = START_YEAR,
) -> Dict[str, Any]:
    """Khám phá quan hệ dịch tễ <-> nhiệt độ · mưa · ngập GIS · dân số (trên chuỗi đồng nhất 13 trạm)."""
    eda_df = model_df.copy()
    eda_df["temp_lag1"] = eda_df["temp_w"].shift(1)
    eda_df["temp_lag2"] = eda_df["temp_w"].shift(2)
    eda_df["hum_lag1"] = eda_df["hum_w"].shift(1)
    eda_df["flood_risk_lag2"] = eda_df["flood_risk"].shift(2)

    r_temp0, _, _ = _spearman_and_ols(eda_df["temp_w"], eda_df["inc_pw"])
    r_temp1, _, _ = _spearman_and_ols(eda_df["temp_lag1"], eda_df["inc_pw"])
    r_temp2, _, _ = _spearman_and_ols(eda_df["temp_lag2"], eda_df["inc_pw"])
    r_hum0, _, _ = _spearman_and_ols(eda_df["hum_w"], eda_df["inc_pw"])
    r_rain0, _, _ = _spearman_and_ols(eda_df["rain_w"], eda_df["inc_pw"])
    r_rain1, _, _ = _spearman_and_ols(eda_df["rain_lag1"], eda_df["inc_pw"])
    r_rain2, _, _ = _spearman_and_ols(eda_df["rain_lag2"], eda_df["inc_pw"])
    r_fld0, _, _ = _spearman_and_ols(eda_df["flood_risk"], eda_df["inc_pw"])
    r_fld1, _, _ = _spearman_and_ols(eda_df["flood_risk_lag1"], eda_df["inc_pw"])
    r_fld2, _, _ = _spearman_and_ols(eda_df["flood_risk_lag2"], eda_df["inc_pw"])

    eda_df["flood_tier"] = pd.cut(
        eda_df["flood_risk"],
        bins=[-1, 40.0, 65.0, 120.0],
        labels=["Thấp (<40)", "Trung bình (40–65)", "Cao (>=65)"],
    )
    eda_df["inc_t_plus1"] = eda_df["inc_pw"].shift(-1)
    eda_df["inc_t_plus2"] = eda_df["inc_pw"].shift(-2)
    eda_df["cases_t_plus1"] = eda_df["cases"].shift(-1)

    flood_tier_rows: List[Dict[str, Any]] = []
    for t_lbl in ["Thấp (<40)", "Trung bình (40–65)", "Cao (>=65)"]:
        sub_f = eda_df.loc[eda_df["flood_tier"] == t_lbl]
        flood_tier_rows.append({
            "tier": t_lbl,
            "n_months": int(len(sub_f)),
            "mean_inc_t0": round(float(sub_f["inc_pw"].mean()), 2) if len(sub_f) else 0.0,
            "mean_inc_t1": round(float(sub_f["inc_t_plus1"].dropna().mean()), 2) if sub_f["inc_t_plus1"].notna().any() else 0.0,
            "mean_inc_t2": round(float(sub_f["inc_t_plus2"].dropna().mean()), 2) if sub_f["inc_t_plus2"].notna().any() else 0.0,
            "mean_cases_t1": round(float(sub_f["cases_t_plus1"].dropna().mean()), 0) if sub_f["cases_t_plus1"].notna().any() else 0.0,
        })

    dist_eda_df = pd.DataFrame()
    r_dist_dens, r_dist_pop = 0.0, 0.0
    db_raw = pd.DataFrame()
    if district_breakdown_path and district_breakdown_path.exists():
        db_raw = pd.read_csv(district_breakdown_path)
    elif mongo_data_service and mongo_data_service.is_connected:
        db_raw = mongo_data_service.load_dataset("district_breakdown", district_breakdown_path)
    if not db_raw.empty:
        db_hcm = db_raw.loc[
            (db_raw["province"] == "TP. Hồ Chí Minh")
            & (db_raw["district"] != "Chưa xác định")
            & (pd.to_numeric(db_raw["year"], errors="coerce") >= start_year)
        ].copy()
        db_hcm["district"] = db_hcm["district"].replace({"Thành Phố Thủ Đức": "Thủ Đức"})
        db_agg = db_hcm.groupby("district", as_index=False)["cases"].sum()
        dist_eda_df = hcmc_dist_pop.merge(db_agg, left_on="region_name", right_on="district", how="inner")
        dist_eda_df["is_new_district"] = dist_eda_df["region_name"].isin(NEW_ONLY_DISTRICTS)
        dist_eda_df = dist_eda_df.sort_values("cases", ascending=False).reset_index(drop=True)
        r_dist_dens, _, _ = _spearman_and_ols(dist_eda_df["density_2025"], dist_eda_df["cases"])
        r_dist_pop, _, _ = _spearman_and_ols(dist_eda_df["pop_2025"], dist_eda_df["cases"])

    r_tr, _, _ = _spearman_and_ols(eda_df["temp_w"], eda_df["rain_w"])
    r_rf, _, _ = _spearman_and_ols(eda_df["rain_w"], eda_df["flood_risk"])
    r_th, _, _ = _spearman_and_ols(eda_df["temp_w"], eda_df["hum_w"])
    r_fa, _, _ = _spearman_and_ols(eda_df["flood_risk"], eda_df["aedes_score"])

    rob_pairs = [
        ("temp_w", "Nhiệt độ lag0"),
        ("temp_lag1", "Nhiệt độ lag1"),
        ("hum_w", "Độ ẩm lag0"),
        ("rain_w", "Mưa lag0"),
        ("rain_lag1", "Mưa lag1"),
        ("rain_lag2", "Mưa lag2"),
        ("flood_risk", "Ngập GIS lag0"),
        ("flood_risk_lag1", "Ngập GIS lag1"),
        ("flood_risk_lag2", "Ngập GIS lag2"),
        ("aedes_score", "Aedes lag0"),
        ("pop_density", "Mật độ dân số"),
    ]
    rob_rows: List[Dict[str, Any]] = []
    for col, lbl in rob_pairs:
        lv = eda_df[[col, "y_log_inc"]].dropna()
        r_l, p_l = stats.spearmanr(lv[col], lv["y_log_inc"]) if len(lv) > 3 else (np.nan, np.nan)
        dd = pd.DataFrame({"dx": eda_df[col].diff(), "dy": eda_df["y_log_inc"].diff()}).dropna()
        r_d, p_d = stats.spearmanr(dd["dx"], dd["dy"]) if len(dd) > 4 else (np.nan, np.nan)
        rl = eda_df.loc[eda_df["is_complete"].astype(bool), [col, "y_log_inc"]].dropna()
        r_r, p_r = stats.spearmanr(rl[col], rl["y_log_inc"]) if len(rl) > 4 else (np.nan, np.nan)
        same_lbl = (
            "✔"
            if (np.isfinite(r_l) and np.isfinite(r_d) and np.sign(r_l) == np.sign(r_d) and p_d < 0.05)
            else ("~" if (np.isfinite(r_l) and np.isfinite(r_d) and np.sign(r_l) == np.sign(r_d)) else "✘")
        )
        rob_rows.append({
            "Biến": lbl,
            "r (mức)": round(float(r_l), 3) if np.isfinite(r_l) else np.nan,
            "p (mức)": round(float(p_l), 4) if np.isfinite(p_l) else np.nan,
            "r (sai phân)": round(float(r_d), 3) if np.isfinite(r_d) else np.nan,
            "p (sai phân)": round(float(p_d), 4) if np.isfinite(p_d) else np.nan,
            "r (chỉ tháng đủ)": round(float(r_r), 3) if np.isfinite(r_r) else np.nan,
            "n đủ": int(len(rl)),
            "Vững sau khử xu hướng?": same_lbl,
        })
    eda_robust_df = pd.DataFrame(rob_rows)

    return {
        "eda_df": eda_df,
        "dist_eda_df": dist_eda_df,
        "eda_robust_df": eda_robust_df,
        "payload": {
            "correlations": {
                "temp_lag0_vs_inc": round(r_temp0, 4),
                "temp_lag1_vs_inc": round(r_temp1, 4),
                "temp_lag2_vs_inc": round(r_temp2, 4),
                "hum_lag0_vs_inc": round(r_hum0, 4),
                "rain_lag0_vs_inc": round(r_rain0, 4),
                "rain_lag1_vs_inc": round(r_rain1, 4),
                "rain_lag2_vs_inc": round(r_rain2, 4),
                "flood_lag0_vs_inc": round(r_fld0, 4),
                "flood_lag1_vs_inc": round(r_fld1, 4),
                "flood_lag2_vs_inc": round(r_fld2, 4),
                "district_density_vs_cases": round(r_dist_dens, 4),
                "district_pop_vs_cases": round(r_dist_pop, 4),
                "temp_vs_rain": round(r_tr, 4),
                "rain_vs_flood": round(r_rf, 4),
                "temp_vs_hum": round(r_th, 4),
                "flood_vs_aedes": round(r_fa, 4),
            },
            "eda_robustness": eda_robust_df.to_dict("records"),
            "flood_tier_lag_summary": flood_tier_rows,
            "district_density_cases": [
                {
                    "district": str(r["region_name"]),
                    "cases": int(r["cases"]),
                    "pop_2025": float(r["pop_2025"]),
                    "density_2025": float(r["density_2025"]),
                    "area_km2": float(r["area_km2"]),
                    "is_new_district": bool(r["is_new_district"]),
                }
                for _, r in dist_eda_df.iterrows()
            ] if not dist_eda_df.empty else [],
            "monthly_eda_series": [
                {
                    "date": row["date"].strftime("%Y-%m-%d"),
                    "year": int(row["year"]),
                    "month": int(row["month"]),
                    "cases": float(row["cases"]),
                    "inc_pw": float(row["inc_pw"]),
                    "temp_w": float(row["temp_w"]),
                    "temp_lag1": None if pd.isna(row["temp_lag1"]) else float(row["temp_lag1"]),
                    "hum_w": float(row["hum_w"]),
                    "rain_w": float(row["rain_w"]),
                    "rain_lag1": None if pd.isna(row["rain_lag1"]) else float(row["rain_lag1"]),
                    "rain_lag2": None if pd.isna(row["rain_lag2"]) else float(row["rain_lag2"]),
                    "heavy_rain_days_w": float(row["heavy_rain_days_w"]),
                    "flood_risk": float(row["flood_risk"]),
                    "flood_risk_lag1": None if pd.isna(row["flood_risk_lag1"]) else float(row["flood_risk_lag1"]),
                    "flood_risk_lag2": None if pd.isna(row["flood_risk_lag2"]) else float(row["flood_risk_lag2"]),
                    "aedes_score": float(row["aedes_score"]),
                    "tide_factor": float(row["tide_factor"]),
                    "population": float(row["population"]),
                    "pop_density": float(row["pop_density"]),
                    "is_merged": bool(row["is_merged"]),
                }
                for _, row in eda_df.iterrows()
            ],
        },
    }
