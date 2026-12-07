"""
plotting.py
===========
Bộ hàm dựng biểu đồ Plotly cho notebook thực nghiệm chuẩn hóa dự báo SXH TP.HCM.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .config import FORECAST_TARGETS, NEW_ONLY_SUBREGIONS, PRIMARY_FEATURES, RANDOM_STATE
from .data_pipeline import _spearman_and_ols


MODEL_PALETTE: Dict[str, str] = {
    "Ridge Regression": "#0284C7",
    "MLPRegressor": "#0D9488",
    "Persistence (Lag-1)": "#475569",
    "Persistence x Seasonal Factor": "#64748B",
    "AR(1)": "#0EA5E9",
    "ETS (AICc)": "#EC4899",
    "ARIMA (AICc)": "#8B5CF6",
    "Seasonal-Naive (Lag-12)": "#B45309",
    "Seasonal Mean Baseline": "#F59E0B",
    "XGBoost Regressor": "#16A34A",
    "RandomForestRegressor": "#9333EA",
    "SVR (RBF)": "#DC2626",
}


def _style_figure(
    fig: go.Figure,
    *,
    title: str,
    height: int,
    legend_y: float = -0.18,
    margin_t: int = 85,
    margin_b: int = 110,
    margin_l: int = 60,
    margin_r: int = 30,
    show_legend: bool = True,
    subplot_title_size: int = 13,
    extra_layout: Optional[Dict[str, Any]] = None,
) -> go.Figure:
    """Chuẩn hóa tiêu đề, khoảng cách margin và đặt legend phía dưới để không đè lên subplot title hoặc đồ thị."""
    fig.update_annotations(font_size=subplot_title_size)
    layout_kwargs: Dict[str, Any] = {
        "title": dict(text=title, x=0.01, xanchor="left", y=0.98, yanchor="top", font=dict(size=15)),
        "template": "plotly_white",
        "height": height,
        "margin": dict(l=margin_l, r=margin_r, t=margin_t, b=margin_b),
        "showlegend": show_legend,
    }
    if show_legend:
        layout_kwargs["legend"] = dict(
            orientation="h",
            x=0.5,
            xanchor="center",
            y=legend_y,
            yanchor="top",
            font=dict(size=10.5),
            itemwidth=30,
        )
    if extra_layout:
        layout_kwargs.update(extra_layout)
    fig.update_layout(**layout_kwargs)
    return fig


def plot_phase2_audit(excel_audit: Dict[str, Any]) -> Dict[str, go.Figure]:
    """Pha 2: Ma trận kiểm kê dữ liệu gốc HCDC."""
    figs: Dict[str, go.Figure] = {}
    monthly_df = excel_audit["monthly_df"]
    audit_rows = excel_audit["audit_rows"]
    piv_eff = excel_audit["piv_eff"]
    piv_src = excel_audit["piv_src"]
    piv_nobs = excel_audit["piv_nobs"]
    piv_nw = excel_audit["piv_nw"]

    # 1. Raw Audit Matrix
    audit_years = [int(r["Năm"]) for r in audit_rows]
    audit_months = list(range(1, 13))
    valid_ym = set(zip(monthly_df["year"].astype(int), monthly_df["month"].astype(int)))
    z_mat, text_mat, hover_mat = [], [], []
    for mo in audit_months:
        zr, tr, hr = [], [], []
        for yr in audit_years:
            if (yr, mo) not in valid_ym:
                zr.append(-1)
                tr.append("Dự báo")
                hr.append(f"<b>T{mo:02d}/{yr}</b><br>Chưa tới kỳ (dự báo)")
            else:
                src = str(piv_src.loc[mo, yr])
                ev = piv_eff.loc[mo, yr]
                ko = int(piv_nobs.loc[mo, yr])
                nw = int(piv_nw.loc[mo, yr])
                if src == "complete":
                    zr.append(2)
                    tr.append(f"{float(ev):,.0f}")
                    hr.append(f"<b>T{mo:02d}/{yr}</b><br>Đủ tổng tháng HCDC ({ko}/{nw}w): {float(ev):,.0f} ca")
                elif src == "rep_week":
                    zr.append(1)
                    tr.append(f"{float(ev):,.0f} ({ko}/{nw}w)")
                    hr.append(f"<b>T{mo:02d}/{yr}</b><br>Tuần đại diện ({ko}/{nw} tuần thật)<br>Quy đổi thuần: {float(ev):,.1f} ca")
                else:
                    zr.append(0)
                    tr.append("Trống (0/4w)")
                    hr.append(f"<b>T{mo:02d}/{yr}</b><br>Trống hoàn toàn (0/{nw} tuần) — ước lượng phần dư tích lũy")
        z_mat.append(zr)
        text_mat.append(tr)
        hover_mat.append(hr)

    audit_df = pd.DataFrame(audit_rows)
    fig_audit = make_subplots(
        rows=1, cols=2, column_widths=[0.60, 0.40], horizontal_spacing=0.10,
        subplot_titles=("Ma trận 35 tháng (Lam: Đủ · Ngọc: Tuần ĐD · Cam: Trống)", "Cơ cấu nguồn dữ liệu & Tổng ca cuối năm"),
    )
    fig_audit.add_trace(
        go.Heatmap(
            z=z_mat, x=[str(y) for y in audit_years], y=[f"T{m:02d}" for m in audit_months],
            colorscale=[[0.0, "#E2E8F0"], [0.25, "#E2E8F0"], [0.25, "#FDBA74"], [0.50, "#FDBA74"], [0.50, "#2DD4BF"], [0.75, "#2DD4BF"], [0.75, "#38BDF8"], [1.0, "#38BDF8"]],
            zmin=-1, zmax=2, showscale=False, text=text_mat, texttemplate="%{text}", textfont=dict(size=10.5, color="#0F172A"),
            hovertext=hover_mat, hoverinfo="text", xgap=2, ygap=2,
        ),
        row=1, col=1,
    )
    fig_audit.update_yaxes(autorange="reversed", row=1, col=1)
    yr_x = [str(int(y)) for y in audit_df["Năm"]]
    fig_audit.add_trace(go.Bar(x=yr_x, y=audit_df["Tháng đủ số liệu"], name="Đủ tổng tháng", marker_color="#0284C7", text=audit_df["Tháng đủ số liệu"], textposition="inside"), row=1, col=2)
    fig_audit.add_trace(go.Bar(x=yr_x, y=audit_df["Tháng có tuần đại diện"], name="Có tuần đại diện", marker_color="#0D9488", text=audit_df["Tháng có tuần đại diện"], textposition="inside"), row=1, col=2)
    fig_audit.add_trace(go.Bar(x=yr_x, y=audit_df["Tháng trống"], name="Trống 0 tuần", marker_color="#EA580C", text=audit_df["Tháng trống"], textposition="inside"), row=1, col=2)
    fig_audit.add_trace(go.Scatter(x=yr_x, y=audit_df["Tổng số tháng"] + 0.35, mode="text", text=[f"{float(v):,.0f} ca" for v in audit_df["Mốc tích lũy cuối"]], textposition="top center", showlegend=False, hoverinfo="skip"), row=1, col=2)
    fig_audit.update_yaxes(title_text="Số tháng", range=[0, 14.5], row=1, col=2)
    _style_figure(
        fig_audit,
        title="Kiểm Kê Dữ Liệu Gốc HCDC (01/2024–11/2026)",
        height=500,
        legend_y=-0.16,
        margin_t=85,
        margin_b=95,
        extra_layout={"barmode": "stack"},
    )
    figs["audit"] = fig_audit
    return figs


def plot_phase3_mom_backtest(mom_info: Dict[str, Any]) -> go.Figure:
    """Pha 3A: Mùa vụ % MoM theo tuần ISO & kiểm chứng che ẩn LOYO."""
    rate_summary = mom_info["rate_summary"]
    bt_df = mom_info["bt_df"]
    bt_mape = mom_info["bt_mape"]

    mx = [f"T{int(m):02d}" for m in rate_summary["Tháng"]]
    my = rate_summary["Tốc độ % MoM TB"].astype(float).tolist()
    mstd = [0.0 if pd.isna(v) else float(v) for v in rate_summary["Độ lệch chuẩn (%)"]]
    fig_mom_bt = make_subplots(
        rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.10,
        subplot_titles=("Tốc độ % MoM TB theo tháng (± độ lệch chuẩn)", f"Kiểm chứng che ẩn LOYO (N={len(bt_df)} | MAPE={bt_mape:.2f}%)"),
    )
    fig_mom_bt.add_trace(go.Bar(x=mx, y=my, marker_color=["#EA580C" if v >= 0 else "#0284C7" for v in my], error_y=dict(type="data", array=mstd, visible=True, color="#64748B"), text=[f"{v:+.1f}%" for v in my], textposition="outside", showlegend=False), row=1, col=1)
    fig_mom_bt.add_hline(y=0.0, line_color="#64748B", line_dash="dot", row=1, col=1)
    fig_mom_bt.update_yaxes(title_text="% thay đổi theo tuần", range=[min(v - s for v, s in zip(my, mstd)) - 18, max(v + s for v, s in zip(my, mstd)) + 24], row=1, col=1)
    fig_mom_bt.add_trace(go.Scatter(x=bt_df["Tháng/Năm"], y=bt_df["Thực tế"], mode="lines+markers", name="Số liệu HCDC / Tuần đại diện", line=dict(color="#0284C7", width=2.6)), row=1, col=2)
    est_col = "Ước lượng % MoM" if "Ước lượng % MoM" in bt_df.columns else next((c for c in bt_df.columns if "% MoM" in str(c)), bt_df.columns[2])
    fig_mom_bt.add_trace(go.Scatter(x=bt_df["Tháng/Năm"], y=bt_df[est_col], mode="lines+markers", name="Ước lượng % MoM", line=dict(color="#EA580C", width=2.2, dash="dash"), marker=dict(symbol="diamond", size=8)), row=1, col=2)
    fig_mom_bt.update_xaxes(tickangle=-45, row=1, col=2)
    fig_mom_bt.update_yaxes(title_text="Số ca / tháng", row=1, col=2)
    _style_figure(
        fig_mom_bt,
        title="Mùa Vụ % MoM Theo Tuần & Kiểm Chứng Leave-One-Year-Out",
        height=510,
        legend_y=-0.26,
        margin_t=85,
        margin_b=120,
    )
    return fig_mom_bt


def plot_phase3_imputation_and_pop(
    mom_info: Dict[str, Any],
    recon: Dict[str, Any],
) -> Dict[str, go.Figure]:
    """Pha 3: % MoM LOYO Backtest, quy đổi tuần đại diện / 02/2026 và chuẩn hóa dân số."""
    figs: Dict[str, go.Figure] = {}
    imputed_errors_df = recon["imputed_errors_df"]
    ts_df = recon["ts_df"]

    # 2. MoM + LOYO Backtest
    figs["mom_bt"] = plot_phase3_mom_backtest(mom_info)

    # 3. Rep-week & 02/2026 Imputation
    imp_win = imputed_errors_df.sort_values(["year", "month"]).reset_index(drop=True)
    bar_cols = ["#EA580C" if "Tuần đại diện" not in str(k) else ("#0284C7" if s == "Cũ" else "#0D9488") for k, s in zip(imp_win["Loại xử lý"], imp_win["Địa giới"])]
    fig_imputed = go.Figure()
    fig_imputed.add_trace(go.Bar(x=imp_win["Tháng/Năm"], y=imp_win["Ước lượng thuần % MoM"], name="Tham chiếu thuần % MoM", marker_color="#94A3B8", opacity=0.75))
    fig_imputed.add_trace(go.Bar(x=imp_win["Tháng/Năm"], y=imp_win["Số ca suy ra (Ràng buộc)"], name="Tuần đại diện / Ước lượng 02/2026 (± ca)", marker_color=bar_cols, error_y=dict(type="data", array=imp_win["Sai số (± ca)"].tolist(), visible=True, color="#0F172A"), text=[f"{v:,.0f}" for v in imp_win["Số ca suy ra (Ràng buộc)"]], textposition="outside"))
    split_idx = next((i for i, d in enumerate(imp_win["Địa giới"]) if d != "Cũ"), None)
    if split_idx is not None and split_idx > 0:
        fig_imputed.add_vline(x=split_idx - 0.5, line_color="#DC2626", line_dash="dash", line_width=1.5)
        fig_imputed.add_annotation(x=split_idx - 0.5, y=1.03, yref="paper", yanchor="bottom", showarrow=False, text="← Địa giới cũ | Sáp nhập 1/7/2025 (Mới) →", font=dict(color="#DC2626", size=11.5))
    fig_imputed.update_xaxes(tickangle=-25)
    _style_figure(
        fig_imputed,
        title="Quy Đổi Tuần Đại Diện & Ước Lượng Tháng Trống vs % MoM",
        height=490,
        legend_y=-0.22,
        margin_t=95,
        margin_b=110,
        extra_layout={
            "xaxis_title": "Tháng thiếu tổng tháng",
            "yaxis_title": "Số ca / tháng",
            "yaxis": dict(range=[0, float((imp_win["Số ca suy ra (Ràng buộc)"] + imp_win["Sai số (± ca)"]).max()) * 1.18]),
            "barmode": "group",
        },
    )
    figs["imputed"] = fig_imputed

    # 4. Population Normalization
    comp_24 = ts_df.loc[ts_df["data_source"] == "complete"]
    rep_24 = ts_df.loc[ts_df["data_source"] == "rep_week"]
    imp_24 = ts_df.loc[ts_df["data_source"] == "imputed"]
    fig_norm = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.13, subplot_titles=("Ca mắc thô / tháng (Bước nhảy cơ học tại mốc 1/7/2025)", "Tỷ suất chuẩn hóa dân số: inc_pw (ca / 100.000 dân / tuần)"))
    fig_norm.add_trace(go.Scatter(x=ts_df["date"], y=ts_df["cases"], mode="lines", line=dict(color="#94a3b8", width=1.6, dash="dot"), name="Chuỗi ca thô"), row=1, col=1)
    fig_norm.add_trace(go.Scatter(x=comp_24["date"], y=comp_24["cases"], mode="markers+lines", line=dict(color="#0284c7", width=2.2), marker=dict(size=7), name="Đủ tổng tháng"), row=1, col=1)
    fig_norm.add_trace(go.Scatter(x=rep_24["date"], y=rep_24["cases"], mode="markers", marker=dict(size=8, color="#0d9488", symbol="square"), error_y=dict(type="data", array=rep_24["Sai số (± ca)"], visible=True, color="#2dd4bf"), name="Tuần đại diện (± sai số)"), row=1, col=1)
    fig_norm.add_trace(go.Scatter(x=imp_24["date"], y=imp_24["cases"], mode="markers", marker=dict(size=9, color="#ea580c", symbol="diamond"), error_y=dict(type="data", array=imp_24["Sai số (± ca)"], visible=True, color="#fb923c"), name="Ước lượng (± sai số)"), row=1, col=1)
    fig_norm.add_trace(go.Scatter(x=ts_df["date"], y=ts_df["inc_pw"], mode="lines+markers", line=dict(color="#0f766e", width=2.4), marker=dict(size=6), name="Tỷ suất inc_pw (/100k dân/tuần)"), row=2, col=1)
    for ri in (1, 2):
        fig_norm.add_vline(x="2025-07-01", line_color="#dc2626", line_dash="dash", line_width=1.5, row=ri, col=1)
    _style_figure(
        fig_norm,
        title="Hiệu Quả Chuẩn Hóa Dân Số & Tuần ISO (01/2024–11/2026)",
        height=650,
        legend_y=-0.12,
        margin_t=85,
        margin_b=105,
    )
    figs["pop_norm"] = fig_norm
    return figs


def plot_phase4_climate_eda_diag(
    feat_bundle: Dict[str, Any],
    eda_bundle: Dict[str, Any],
    diag_df: pd.DataFrame,
    diag_full_df: pd.DataFrame,
    spearman_mat: pd.DataFrame,
    features: List[str],
) -> Dict[str, go.Figure]:
    """Pha 4: Trọng số 13 trạm, chuỗi khí hậu/GIS, 5 biểu đồ EDA và chẩn đoán VIF trên train_df."""
    figs: Dict[str, go.Figure] = {}
    model_df = feat_bundle["model_df"]
    eda_df = eda_bundle["eda_df"]
    dist_eda_df = eda_bundle["dist_eda_df"]
    eda_payload = eda_bundle["payload"]

    # 5. Station Weights (13 consistent vs 28 audit)
    sub_map = dict(zip(feat_bundle["stations_meta"]["station"].astype(str), feat_bundle["stations_meta"]["subregion"].astype(str)))
    old_sw_df = pd.DataFrame([{"station": k, "subregion": sub_map.get(k, ""), "weight_pct": v * 100.0} for k, v in feat_bundle["weights_old"].items()]).sort_values("weight_pct", ascending=True)
    new_sw_df = pd.DataFrame([{"station": k, "subregion": sub_map.get(k, ""), "weight_pct": v * 100.0, "is_new": sub_map.get(k, "") in NEW_ONLY_SUBREGIONS} for k, v in feat_bundle["weights_new"].items()]).sort_values("weight_pct", ascending=False).head(15).iloc[::-1]
    fig_sw = make_subplots(rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.16, subplot_titles=("13 trạm lõi TP.HCM (Dùng ĐỒNG NHẤT 2024–2027)", "Top 15 / 28 trạm mở rộng (Đối chiếu kiểm toán)"))
    fig_sw.add_trace(go.Bar(x=old_sw_df["weight_pct"], y=old_sw_df["station"], orientation="h", name="13 trạm đồng nhất", marker_color="#0284C7", text=[f"{w:.1f}%" for w in old_sw_df["weight_pct"]], textposition="outside"), row=1, col=1)
    core_sw = new_sw_df.loc[~new_sw_df["is_new"]]
    merg_sw = new_sw_df.loc[new_sw_df["is_new"]]
    fig_sw.add_trace(go.Bar(x=core_sw["weight_pct"], y=core_sw["station"], orientation="h", name="Trạm TP.HCM lõi", marker_color="#0F766E", text=[f"{w:.1f}%" for w in core_sw["weight_pct"]], textposition="outside"), row=1, col=2)
    if not merg_sw.empty:
        fig_sw.add_trace(go.Bar(x=merg_sw["weight_pct"], y=merg_sw["station"], orientation="h", name="Trạm Bình Dương / BR-VT (đối chiếu)", marker_color="#F59E0B", text=[f"{w:.1f}%" for w in merg_sw["weight_pct"]], textposition="outside"), row=1, col=2)
    fig_sw.update_yaxes(categoryorder="array", categoryarray=new_sw_df["station"].tolist(), row=1, col=2)
    fig_sw.update_xaxes(range=[0, float(old_sw_df["weight_pct"].max()) * 1.24], row=1, col=1)
    fig_sw.update_xaxes(range=[0, float(new_sw_df["weight_pct"].max()) * 1.24], row=1, col=2)
    _style_figure(
        fig_sw,
        title="Trọng Số Dân Số 13 Trạm Lõi Đồng Nhất (vs 28 Trạm Kiểm Toán)",
        height=540,
        legend_y=-0.15,
        margin_t=85,
        margin_b=105,
        margin_l=120,
    )
    figs["station_weights"] = fig_sw

    # 6. Climate + GIS 13-Station Series
    fig_clim = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.15, specs=[[{"secondary_y": True}], [{"secondary_y": True}]], subplot_titles=("Lượng mưa đồng nhất 13 trạm (mm) vs Tỷ suất inc_pw", "Biến đối chứng Aedes (0–100) · Ngập GIS IDW (0–100) & Ngày mưa lớn"))
    fig_clim.add_trace(go.Bar(x=model_df["date"], y=model_df["rain_w"], name="Lượng mưa 13 trạm (mm)", marker_color="#38BDF8", opacity=0.65), row=1, col=1, secondary_y=False)
    fig_clim.add_trace(go.Scatter(x=model_df["date"], y=model_df["inc_pw"], mode="lines+markers", name="Tỷ suất inc_pw", line=dict(color="#DC2626", width=2.8)), row=1, col=1, secondary_y=True)
    fig_clim.add_trace(go.Scatter(x=model_df["date"], y=model_df["aedes_score"], mode="lines+markers", name="Aedes (đối chứng)", line=dict(color="#16A34A", width=2.2)), row=2, col=1, secondary_y=False)
    fig_clim.add_trace(go.Scatter(x=model_df["date"], y=model_df["flood_risk"], mode="lines+markers", name="Ngập GIS (đối chứng)", line=dict(color="#7C3AED", width=2.2)), row=2, col=1, secondary_y=False)
    fig_clim.add_trace(go.Bar(x=model_df["date"], y=model_df["heavy_rain_days_w"], name="Ngày mưa lớn (>50mm)", marker_color="#0284C7", opacity=0.32), row=2, col=1, secondary_y=True)
    for ri in (1, 2):
        fig_clim.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5, row=ri, col=1)
    _style_figure(
        fig_clim,
        title="Chuỗi Khí Hậu Đồng Nhất 13 Trạm & Biến Đối Chứng (01/2024–11/2026)",
        height=610,
        legend_y=-0.13,
        margin_t=85,
        margin_b=105,
    )
    figs["climate_gis"] = fig_clim

    # 7..11 EDA (5 figures)
    corrs = eda_payload["correlations"]
    _, tx0, ty0 = _spearman_and_ols(eda_df["temp_w"], eda_df["inc_pw"])
    fig_temp = make_subplots(rows=1, cols=2, column_widths=[0.48, 0.52], horizontal_spacing=0.18, specs=[[{"secondary_y": False}, {"secondary_y": True}]], subplot_titles=(f"Nhiệt độ vs inc_pw (Spearman={corrs['temp_lag0_vs_inc']:+.3f})", "Diễn biến Nhiệt độ (°C) vs Tỷ suất inc_pw"))
    fig_temp.add_vrect(x0=26.0, x1=30.0, fillcolor="rgba(22, 163, 74, 0.10)", line_width=0, row=1, col=1)
    fig_temp.add_trace(go.Scatter(x=eda_df["temp_w"], y=eda_df["inc_pw"], mode="markers", name="Tháng (màu = Ẩm %)", marker=dict(size=np.clip(np.sqrt(eda_df["cases"]) * 0.28 + 6, 7, 22), color=eda_df["hum_w"], colorscale="YlGnBu", showscale=True, colorbar=dict(title="Ẩm (%)", x=0.43, len=0.78, thickness=12))), row=1, col=1)
    fig_temp.add_trace(go.Scatter(x=tx0, y=ty0, mode="lines", name="OLS", line=dict(color="#DC2626", width=2.2, dash="dash")), row=1, col=1)
    fig_temp.add_trace(go.Scatter(x=eda_df["date"], y=eda_df["temp_w"], mode="lines+markers", name="Nhiệt độ (°C)", line=dict(color="#EA580C", width=2.2)), row=1, col=2, secondary_y=False)
    fig_temp.add_trace(go.Scatter(x=eda_df["date"], y=eda_df["inc_pw"], mode="lines+markers", name="inc_pw", line=dict(color="#DC2626", width=2.8)), row=1, col=2, secondary_y=True)
    _style_figure(
        fig_temp,
        title="EDA 1: Quan Hệ SXH ↔ Nhiệt Độ & Độ Ẩm (13 Trạm Đồng Nhất)",
        height=490,
        legend_y=-0.18,
        margin_t=85,
        margin_b=105,
    )
    figs["eda_temp"] = fig_temp

    _, rx0, ry0 = _spearman_and_ols(eda_df["rain_w"], eda_df["inc_pw"])
    _, rx1, ry1 = _spearman_and_ols(eda_df["rain_lag1"], eda_df["inc_pw"])
    _, rx2, ry2 = _spearman_and_ols(eda_df["rain_lag2"], eda_df["inc_pw"])
    fig_rain = make_subplots(rows=1, cols=3, shared_yaxes=True, horizontal_spacing=0.06, subplot_titles=(f"Lag 0 (r={corrs['rain_lag0_vs_inc']:+.3f})", f"Lag 1 (r={corrs['rain_lag1_vs_inc']:+.3f})", f"Lag 2 (r={corrs['rain_lag2_vs_inc']:+.3f})"))
    for ci, (rc, rx, ry, scb) in enumerate([("rain_w", rx0, ry0, False), ("rain_lag1", rx1, ry1, False), ("rain_lag2", rx2, ry2, True)], 1):
        sub_r = eda_df[[rc, "inc_pw", "aedes_score"]].dropna()
        fig_rain.add_trace(go.Scatter(x=sub_r[rc], y=sub_r["inc_pw"], mode="markers", showlegend=False, marker=dict(size=9, color=sub_r["aedes_score"], colorscale="Viridis", cmin=30, cmax=100, showscale=scb, colorbar=dict(title="Aedes", thickness=12) if scb else None)), row=1, col=ci)
        fig_rain.add_trace(go.Scatter(x=rx, y=ry, mode="lines", name="OLS" if ci == 1 else None, showlegend=(ci == 1), line=dict(color="#DC2626", width=2.2)), row=1, col=ci)
    _style_figure(
        fig_rain,
        title="EDA 2: Quan Hệ SXH ↔ Lượng Mưa Lag 0 → Lag 2",
        height=470,
        legend_y=-0.18,
        margin_t=85,
        margin_b=100,
    )
    figs["eda_rain"] = fig_rain

    _, fx1, fy1 = _spearman_and_ols(eda_df["flood_risk_lag1"], eda_df["inc_pw"])
    ft_df = pd.DataFrame(eda_payload["flood_tier_lag_summary"])
    sub_fl = eda_df[["flood_risk_lag1", "inc_pw", "tide_factor"]].dropna()
    fig_flood = make_subplots(rows=1, cols=2, column_widths=[0.50, 0.50], horizontal_spacing=0.18, subplot_titles=(f"Ngập Lag1 vs inc_pw (r={corrs['flood_lag1_vs_inc']:+.3f})", "Tỷ suất inc_pw tại t, t+1, t+2 theo Mức ngập"))
    fig_flood.add_trace(go.Scatter(x=sub_fl["flood_risk_lag1"], y=sub_fl["inc_pw"], mode="markers", name="Tháng (màu = Triều)", marker=dict(size=10, color=sub_fl["tide_factor"], colorscale="Plasma", showscale=True, colorbar=dict(title="Triều", x=0.45, len=0.78, thickness=12))), row=1, col=1)
    fig_flood.add_trace(go.Scatter(x=fx1, y=fy1, mode="lines", name="OLS", line=dict(color="#7C3AED", width=2.4)), row=1, col=1)
    fig_flood.add_trace(go.Bar(x=ft_df["tier"], y=ft_df["mean_inc_t0"], name="t", marker_color="#94A3B8"), row=1, col=2)
    fig_flood.add_trace(go.Bar(x=ft_df["tier"], y=ft_df["mean_inc_t1"], name="t+1", marker_color="#7C3AED"), row=1, col=2)
    fig_flood.add_trace(go.Bar(x=ft_df["tier"], y=ft_df["mean_inc_t2"], name="t+2", marker_color="#DC2626"), row=1, col=2)
    _style_figure(
        fig_flood,
        title="EDA 3: Quan Hệ SXH ↔ Ngập Lụt GIS & Triều Cường",
        height=490,
        legend_y=-0.18,
        margin_t=85,
        margin_b=105,
        extra_layout={"barmode": "group"},
    )
    figs["eda_flood"] = fig_flood

    fig_pop_eda = make_subplots(rows=1, cols=2, column_widths=[0.54, 0.46], horizontal_spacing=0.12, subplot_titles=(f"Không gian Q/H (r_dens={corrs['district_density_vs_cases']:+.2f})", "So sánh Ca TB/tháng Trước vs Sau 1/7/2025"))
    if not dist_eda_df.empty:
        for flag, lbl, c_hex in [(False, "22 Q/H lõi TP.HCM", "#0F766E"), (True, "9 địa bàn BD/BR-VT", "#F59E0B")]:
            sd = dist_eda_df.loc[dist_eda_df["is_new_district"] == flag]
            if not sd.empty:
                fig_pop_eda.add_trace(go.Scatter(x=sd["density_2025"], y=sd["cases"], mode="markers+text", name=lbl, text=[r.region_name if i < 6 else "" for i, r in enumerate(sd.itertuples())], textposition="top center", marker=dict(size=np.clip(np.sqrt(sd["pop_2025"]) * 0.022 + 7, 8, 26), color=c_hex, opacity=0.85)), row=1, col=1)
        fig_pop_eda.update_xaxes(type="log", row=1, col=1)
    pre_m = eda_df.loc[eda_df["is_merged"] == 0]
    post_m = eda_df.loc[eda_df["is_merged"] == 1]
    fig_pop_eda.add_trace(go.Bar(x=["Trước 1/7/2025", "Sau 1/7/2025"], y=[float(pre_m["cases"].mean()), float(post_m["cases"].mean())], name="Ca TB/tháng", marker_color=["#0284C7", "#EA580C"]), row=1, col=2)
    _style_figure(
        fig_pop_eda,
        title="EDA 4: Quan Hệ SXH ↔ Dân Số & Mật Độ",
        height=500,
        legend_y=-0.18,
        margin_t=85,
        margin_b=105,
    )
    figs["eda_pop"] = fig_pop_eda

    _, trx, try_ = _spearman_and_ols(eda_df["temp_w"], eda_df["rain_w"])
    _, rfx, rfy = _spearman_and_ols(eda_df["rain_w"], eda_df["flood_risk"])
    _, thx, thy = _spearman_and_ols(eda_df["temp_w"], eda_df["hum_w"])
    _, fax, fay = _spearman_and_ols(eda_df["flood_risk"], eda_df["aedes_score"])
    fig_factors = make_subplots(rows=2, cols=2, vertical_spacing=0.15, horizontal_spacing=0.10, subplot_titles=(f"Temp vs Rain ({corrs['temp_vs_rain']:+.3f})", f"Rain vs Flood ({corrs['rain_vs_flood']:+.3f})", f"Temp vs Hum ({corrs['temp_vs_hum']:+.3f})", f"Flood vs Aedes ({corrs['flood_vs_aedes']:+.3f})"))
    fig_factors.add_trace(go.Scatter(x=eda_df["temp_w"], y=eda_df["rain_w"], mode="markers", marker_color="#0284C7", showlegend=False), row=1, col=1)
    fig_factors.add_trace(go.Scatter(x=trx, y=try_, mode="lines", line_color="#DC2626", showlegend=False), row=1, col=1)
    fig_factors.add_trace(go.Scatter(x=eda_df["rain_w"], y=eda_df["flood_risk"], mode="markers", marker=dict(color=eda_df["tide_factor"], colorscale="Plasma"), showlegend=False), row=1, col=2)
    fig_factors.add_trace(go.Scatter(x=rfx, y=rfy, mode="lines", line_color="#7C3AED", showlegend=False), row=1, col=2)
    fig_factors.add_trace(go.Scatter(x=eda_df["temp_w"], y=eda_df["hum_w"], mode="markers", marker=dict(color=eda_df["aedes_score"], colorscale="Viridis"), showlegend=False), row=2, col=1)
    fig_factors.add_trace(go.Scatter(x=thx, y=thy, mode="lines", line_color="#EA580C", showlegend=False), row=2, col=1)
    fig_factors.add_trace(go.Scatter(x=eda_df["flood_risk"], y=eda_df["aedes_score"], mode="markers", marker=dict(color=eda_df["rain_w"], colorscale="Blues"), showlegend=False), row=2, col=2)
    fig_factors.add_trace(go.Scatter(x=fax, y=fay, mode="lines", line_color="#16A34A", showlegend=False), row=2, col=2)
    _style_figure(
        fig_factors,
        title="EDA 5: Tương Tác Nội Tại (Chứng Minh Cộng Tuyến Mưa–Ngập–Aedes)",
        height=630,
        margin_t=85,
        margin_b=60,
        show_legend=False,
    )
    figs["eda_factors"] = fig_factors

    # 12. Diagnostics Spearman & VIF (S2 Pruned vs Full 10 comparison, trên train_df)
    fig_diag = make_subplots(
        rows=1, cols=2, column_widths=[0.54, 0.46], horizontal_spacing=0.22,
        subplot_titles=(f"Ma trận Spearman trên train_df ({len(features)} Đặc trưng S2 + Target)", "So sánh VIF (train_df): Tập S2 (5 biến) vs 10 ứng viên"),
    )
    fig_diag.add_trace(go.Heatmap(z=spearman_mat.values, x=spearman_mat.columns, y=spearman_mat.index, colorscale="RdBu", zmid=0, zmin=-1, zmax=1, text=np.round(spearman_mat.values, 2), texttemplate="%{text}", textfont=dict(size=10), colorbar=dict(x=0.46, len=0.80, thickness=12)), row=1, col=1)
    vif_s2_sorted = diag_df.sort_values("VIF", ascending=True)
    fig_diag.add_trace(go.Bar(x=vif_s2_sorted["VIF"], y=vif_s2_sorted["Đặc trưng"], orientation="h", name="S2 Rút gọn (5)", marker_color="#0284C7", text=[f"{v:.2f}" for v in vif_s2_sorted["VIF"]], textposition="outside"), row=1, col=2)
    vif_full_map = dict(zip(diag_full_df["Đặc trưng"], diag_full_df["VIF"]))
    max_vif_plot = max(
        float(vif_s2_sorted["VIF"].max()) if len(vif_s2_sorted) else 10.0,
        max([float(vif_full_map.get(f, 0.0)) for f in vif_s2_sorted["Đặc trưng"]] + [0.0]),
    )
    fig_diag.add_trace(go.Bar(x=[vif_full_map.get(f, 0.0) for f in vif_s2_sorted["Đặc trưng"]], y=vif_s2_sorted["Đặc trưng"], orientation="h", name="Bộ cũ (10)", marker_color="#94A3B8", opacity=0.55), row=1, col=2)
    fig_diag.add_vline(x=5.0, line_color="#F59E0B", line_dash="dot", row=1, col=2)
    fig_diag.add_vline(x=10.0, line_color="#DC2626", line_dash="dash", row=1, col=2)
    fig_diag.update_xaxes(tickangle=-25, row=1, col=1)
    fig_diag.update_xaxes(range=[0, max_vif_plot * 1.25], row=1, col=2)
    _style_figure(
        fig_diag,
        title="Chẩn Đoán Tương Quan Spearman & Đa Cộng Tuyến VIF Trên train_df (Tập S2 Rút Gọn)",
        height=540,
        legend_y=-0.24,
        margin_t=85,
        margin_b=120,
        margin_l=110,
        extra_layout={"barmode": "group"},
    )
    figs["diagnostics"] = fig_diag
    return figs


def plot_phase5_benchmark_sensitivity_xai(
    full_bench_df: pd.DataFrame,
    ho_detail_df: pd.DataFrame,
    oof_detail_df: pd.DataFrame,
    ablation_df: pd.DataFrame,
    cv_res: Dict[str, Any],
    merger_sens: Dict[str, Any],
    label_sens: Dict[str, Any],
    xai_bundle: Dict[str, Any],
    best_name: str,
) -> Dict[str, go.Figure]:
    """Pha 5: Đối chứng mô hình, Ablation, quỹ đạo CV OOF, 2 kiểm tra nhạy cảm và XAI ngoài mẫu."""
    figs: Dict[str, go.Figure] = {}

    # 13. Multi-model CV Benchmark + Locked Holdout (with multi-seed std error bars)
    fig_bench = make_subplots(
        rows=1, cols=2, column_widths=[0.44, 0.56], horizontal_spacing=0.11,
        subplot_titles=("Holdout khóa T08–T10/2026", "Expanding CV MAPE (± std) & CV h-step"),
    )
    fig_bench.add_trace(go.Scatter(x=ho_detail_df["Tháng/Năm"], y=ho_detail_df["Thực tế"], mode="lines+markers", name="Thực tế", line=dict(color="#0F172A", width=3.2), marker=dict(size=9)), row=1, col=1)
    for m_name, col_hex in MODEL_PALETTE.items():
        if m_name in ho_detail_df.columns:
            fig_bench.add_trace(go.Scatter(x=ho_detail_df["Tháng/Năm"], y=ho_detail_df[m_name], mode="lines+markers", name=m_name, line=dict(color=col_hex, width=2.6 if m_name == best_name else 1.5, dash="solid" if m_name == best_name else "dot")), row=1, col=1)
    fig_bench.add_trace(go.Bar(x=full_bench_df["Mô hình"], y=full_bench_df["CV_Real_MAPE (%)"], error_y=dict(type="data", array=full_bench_df["CV_Real_MAPE_std (%)"].tolist(), visible=True), name="CV 1-step MAPE (%) [Tiêu chí chọn]", marker_color="#0284C7"), row=1, col=2)
    fig_bench.add_trace(go.Bar(x=full_bench_df["Mô hình"], y=full_bench_df["CV_hstep_MAPE (%)"], name="CV h-step đệ quy (%)", marker_color="#94A3B8"), row=1, col=2)
    fig_bench.add_trace(go.Bar(x=full_bench_df["Mô hình"], y=full_bench_df["Holdout_MAPE (%)"], name="Holdout khóa (%)", marker_color="#0D9488"), row=1, col=2)
    fig_bench.update_xaxes(tickangle=-35, automargin=True, row=1, col=2)
    fig_bench.update_yaxes(title_text="Số ca / tháng", row=1, col=1)
    fig_bench.update_yaxes(title_text="MAPE (%)", row=1, col=2)
    _style_figure(
        fig_bench,
        title="Đối Chứng Các Mô Hình (Baselines + ML): Chọn Theo CV, Báo Cáo Holdout Một Lần",
        height=680,
        legend_y=-0.38,
        margin_t=90,
        margin_b=210,
        extra_layout={"barmode": "group"},
    )
    figs["benchmark"] = fig_bench

    # 14. CV-Only Ablation Study
    fig_abl = go.Figure()
    fig_abl.add_trace(go.Bar(x=ablation_df["Giai đoạn"], y=ablation_df[f"{best_name} CV_MAPE (%)"], name=f"{best_name} CV MAPE (%)", marker_color="#0284C7", text=[f"{v:.2f}%" for v in ablation_df[f"{best_name} CV_MAPE (%)"]], textposition="outside"))
    fig_abl.add_trace(go.Bar(x=ablation_df["Giai đoạn"], y=ablation_df["MLPRegressor CV_MAPE (%)"], error_y=dict(type="data", array=ablation_df["MLPRegressor CV_std (%)"].tolist(), visible=True), name="MLPRegressor CV MAPE (%)", marker_color="#0D9488", text=[f"{v:.2f}%" for v in ablation_df["MLPRegressor CV_MAPE (%)"]], textposition="outside"))
    fig_abl.add_trace(go.Bar(x=ablation_df["Giai đoạn"], y=ablation_df["TB 5 ML Models CV_MAPE (%)"], name="TB 5 ML Models CV MAPE (%)", marker_color="#94A3B8", text=[f"{v:.2f}%" for v in ablation_df["TB 5 ML Models CV_MAPE (%)"]], textposition="outside"))
    pers_ref = float(ablation_df["Persistence CV_MAPE (%)"].iloc[0])
    max_abl = float(max(
        ablation_df[f"{best_name} CV_MAPE (%)"].max(),
        (ablation_df["MLPRegressor CV_MAPE (%)"] + ablation_df["MLPRegressor CV_std (%)"]).max(),
        ablation_df["TB 5 ML Models CV_MAPE (%)"].max(),
        pers_ref,
    ))
    fig_abl.add_hline(y=pers_ref, line_color="#475569", line_dash="dash", annotation_text=f"Baseline Persistence (Lag-1) = {pers_ref:.2f}%")
    fig_abl.update_xaxes(tickangle=-15)
    _style_figure(
        fig_abl,
        title="Ablation Study Thuần Trên Expanding CV (Không Dùng Holdout)",
        height=490,
        legend_y=-0.22,
        margin_t=85,
        margin_b=115,
        extra_layout={"yaxis_title": "CV Real MAPE (%)", "yaxis": dict(range=[0, max_abl * 1.18]), "barmode": "group"},
    )
    figs["ablation"] = fig_abl

    # 15. Expanding CV OOF Trajectories
    fig_oof = go.Figure()
    fig_oof.add_trace(go.Scatter(x=oof_detail_df["Tháng/Năm"], y=oof_detail_df["Thực tế"], mode="lines+markers", name="Thực tế / Chuỗi HCDC", line=dict(color="#0F172A", width=3.0), marker=dict(size=8, symbol=["diamond" if b else "circle" for b in oof_detail_df["is_imputed"]])))
    for m_name, col_hex in MODEL_PALETTE.items():
        if m_name in oof_detail_df.columns:
            fig_oof.add_trace(go.Scatter(x=oof_detail_df["Tháng/Năm"], y=oof_detail_df[m_name], mode="lines+markers", name=m_name, line=dict(color=col_hex, width=2.6 if m_name == best_name else 1.4, dash="solid" if m_name == best_name else "dot")))
    fig_oof.update_xaxes(tickangle=-35)
    _style_figure(
        fig_oof,
        title=f"Quỹ Đạo Dự Báo Ngoài Mẫu Expanding CV ({cv_res['n_cv_folds']} Folds · {len(oof_detail_df)} Tháng OOF)",
        height=580,
        legend_y=-0.28,
        margin_t=85,
        margin_b=175,
        extra_layout={"xaxis_title": "Tháng kiểm chứng OOF", "yaxis_title": "Số ca mắc / tháng"},
    )
    figs["cv_oof"] = fig_oof

    # 16. Sensitivity 1: Consistent 13-Station Full vs Pre-Merger Only
    pre_df = merger_sens["table_df"]
    m_order = full_bench_df["Mô hình"].tolist()
    pre_map = dict(zip(pre_df["Mô hình"], pre_df["CV_Real_MAPE (%)"]))
    pre_vals = [pre_map.get(m, np.nan) for m in m_order]
    max_merg = float(max(full_bench_df["CV_Real_MAPE (%)"].max(), np.nanmax(pre_vals)))
    fig_merger = go.Figure()
    fig_merger.add_trace(go.Bar(x=m_order, y=full_bench_df["CV_Real_MAPE (%)"], name="Toàn chuỗi đồng nhất 13 trạm (N=28)", marker_color="#0284C7", text=[f"{v:.1f}%" for v in full_bench_df["CV_Real_MAPE (%)"]], textposition="outside"))
    fig_merger.add_trace(go.Bar(x=m_order, y=pre_vals, name=f"Chỉ tiền sáp nhập <=05/2025 (N={merger_sens['n_pre_merger_months']})", marker_color="#EA580C", text=[f"{v:.1f}%" if np.isfinite(v) else "" for v in pre_vals], textposition="outside"))
    fig_merger.update_xaxes(tickangle=-30, automargin=True)
    _style_figure(
        fig_merger,
        title="Phân Tích Nhạy Cảm Mốc Sáp Nhập: Toàn Chuỗi 13 Trạm vs Chỉ Giai Đoạn Tiền Sáp Nhập",
        height=530,
        legend_y=-0.32,
        margin_t=85,
        margin_b=155,
        extra_layout={"yaxis_title": "CV Real MAPE (%)", "yaxis": dict(range=[0, max_merg * 1.18]), "barmode": "group"},
    )
    figs["merger_sensitivity"] = fig_merger

    # 17. Sensitivity 2: Label Uncertainty Propagation
    lbl_df = label_sens["table_df"]
    fig_lbl = go.Figure()
    regime_colors = [
        ("Unweighted (CV Complete MAPE %)", "Không trọng số", "#64748B"),
        ("Inverse-Variance Weighted (CV Complete MAPE %)", "Trọng số nghịch phương sai", "#0284C7"),
        ("MC Label-Noise (CV Complete MAPE %)", "Monte Carlo nhiễu nhãn", "#0D9488"),
        ("Complete-Months-Only Targets (CV Complete MAPE %)", "Chỉ train trên tháng đủ 100%", "#EA580C"),
    ]
    max_lbl = max(float(lbl_df[c].max()) for c, _, _ in regime_colors)
    for col_nm, lbl_nm, col_hex in regime_colors:
        fig_lbl.add_trace(go.Bar(x=lbl_df["Mô hình"], y=lbl_df[col_nm], name=lbl_nm, marker_color=col_hex, text=[f"{v:.1f}%" for v in lbl_df[col_nm]], textposition="outside"))
    fig_lbl.update_xaxes(tickangle=-15)
    _style_figure(
        fig_lbl,
        title="Lan Truyền Sai Số Nhãn Ước Lượng / Tuần Đại Diện (So trên cùng OOF tháng đủ 100%)",
        height=520,
        legend_y=-0.24,
        margin_t=85,
        margin_b=130,
        extra_layout={"yaxis_title": "CV MAPE trên tháng đủ (%)", "yaxis": dict(range=[0, max_lbl * 1.18]), "barmode": "group"},
    )
    figs["label_uncertainty"] = fig_lbl

    # 18. XAI Global + Beeswarm
    xai_df = xai_bundle["xai_global_df"]
    bs = xai_bundle["shap_beeswarm"]
    xai_asc = xai_df.iloc[::-1]
    rng = np.random.default_rng(RANDOM_STATE)
    fig_xai = make_subplots(rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.18, subplot_titles=("Tầm quan trọng Toàn cục (% Đóng góp SHAP)", bs["method"]))
    fig_xai.add_trace(go.Bar(y=xai_asc["Đặc trưng"], x=xai_asc["Ridge Share (%)"], name="Ridge LinearSHAP (%)", orientation="h", marker_color="#0284C7"), row=1, col=1)
    fig_xai.add_trace(go.Bar(y=xai_asc["Đặc trưng"], x=xai_asc["XGBoost Share (%)"], name="XGBoost TreeSHAP (%)", orientation="h", marker_color="#16A34A"), row=1, col=1)
    feat_names = []
    for r_idx, item in enumerate(bs["series"]):
        fname = str(item["feature"])
        feat_names.append(fname)
        y_jit = r_idx + rng.uniform(-0.22, 0.22, size=len(item["shap_values"]))
        is_last = r_idx == len(bs["series"]) - 1
        fig_xai.add_trace(go.Scatter(x=item["shap_values"], y=y_jit, mode="markers", marker=dict(size=7, color=item["norm_values"], colorscale="RdBu_r", cmin=0, cmax=1, opacity=0.85, showscale=is_last, colorbar=dict(title="Thấp→Cao", x=1.02, thickness=12) if is_last else None), text=[f"{fname}={rv:.2f} | SHAP={sv:+.3f}" for rv, sv in zip(item["raw_values"], item["shap_values"])], hoverinfo="text", showlegend=False), row=1, col=2)
    fig_xai.update_yaxes(tickvals=list(range(len(feat_names))), ticktext=feat_names, row=1, col=2)
    fig_xai.add_vline(x=0.0, line_color="#64748B", line_dash="dash", row=1, col=2)
    _style_figure(
        fig_xai,
        title="Giải Thích Mô Hình Toàn Cục (XAI: Ridge LinearSHAP & TreeSHAP)",
        height=530,
        legend_y=-0.16,
        margin_t=85,
        margin_b=105,
        margin_l=110,
        margin_r=70,
        extra_layout={"barmode": "group"},
    )
    figs["xai_global"] = fig_xai

    # 19. Permutation Importance Ngoài Mẫu OOF (Ridge / MLP / SVR)
    perm_df = xai_df.sort_values("Ridge Perm.Imp", ascending=True).reset_index(drop=True)
    perm_min = float(min(perm_df["Ridge Perm.Imp"].min(), perm_df["MLPRegressor Perm.Imp"].min(), perm_df["SVR Perm.Imp"].min(), 0.0))
    perm_max = float(max(perm_df["Ridge Perm.Imp"].max(), perm_df["MLPRegressor Perm.Imp"].max(), perm_df["SVR Perm.Imp"].max(), 0.05))
    fig_perm = go.Figure()
    fig_perm.add_trace(go.Bar(y=perm_df["Đặc trưng"], x=perm_df["Ridge Perm.Imp"], orientation="h", name="Ridge OOF Perm.Imp (Quán quân CV)", marker_color="#0284C7", text=[f"{v:.3f}" for v in perm_df["Ridge Perm.Imp"]], textposition="outside"))
    fig_perm.add_trace(go.Bar(y=perm_df["Đặc trưng"], x=perm_df["MLPRegressor Perm.Imp"], orientation="h", name="MLPRegressor OOF Perm.Imp", marker_color="#0D9488", text=[f"{v:.3f}" for v in perm_df["MLPRegressor Perm.Imp"]], textposition="outside"))
    fig_perm.add_trace(go.Bar(y=perm_df["Đặc trưng"], x=perm_df["SVR Perm.Imp"], orientation="h", name="SVR (RBF) OOF Perm.Imp", marker_color="#EA580C", text=[f"{v:.3f}" for v in perm_df["SVR Perm.Imp"]], textposition="outside"))
    fig_perm.update_xaxes(range=[perm_min * 1.15 if perm_min < 0 else 0.0, perm_max * 1.25])
    _style_figure(
        fig_perm,
        title="Permutation Importance Ngoài Mẫu (OOF) Trên Bộ Đặc Trưng S2 (Ridge · MLP · SVR)",
        height=500,
        legend_y=-0.18,
        margin_t=85,
        margin_b=110,
        margin_l=110,
        extra_layout={"xaxis_title": "Mức tăng MAE trên log(inc_pw) khi xáo trộn (OOF)", "barmode": "group"},
    )
    figs["xai_perm"] = fig_perm
    return figs


def plot_phase6_forecast_and_yoy(
    ts_df: pd.DataFrame,
    model_df: pd.DataFrame,
    fc_bundle: Dict[str, Any],
    best_name: str,
    features: List[str],
) -> Dict[str, go.Figure]:
    """Pha 6: Giải thích cục bộ, dự báo 3 tháng (PI 80%/95% thang log), so sánh đa mô hình và YoY."""
    figs: Dict[str, go.Figure] = {}
    comp_24 = ts_df.loc[ts_df["data_source"] == "complete"]
    rep_24 = ts_df.loc[ts_df["data_source"] == "rep_week"]
    imp_24 = ts_df.loc[ts_df["data_source"] == "imputed"]

    # 20. Local SHAP Forecast
    local_mat = fc_bundle["local_shap_mat"]
    fc_labels = [f"{mo:02d}/{yr}" for yr, mo in FORECAST_TARGETS]
    driver_colors = ["#0284C7", "#0369A1", "#64748B", "#94A3B8", "#16A34A", "#F59E0B", "#DC2626", "#7C3AED"]
    fig_local = go.Figure()
    for j, feat in enumerate(features):
        fig_local.add_trace(go.Bar(name=feat, x=fc_labels, y=local_mat[:, j], marker_color=driver_colors[j % len(driver_colors)]))
    _style_figure(
        fig_local,
        title=f"Đóng Góp Cục Bộ ({fc_bundle['local_shap_label']}) Cho Dự Báo 12/2026–02/2027",
        height=470,
        legend_y=-0.20,
        margin_t=85,
        margin_b=105,
        extra_layout={"xaxis_title": "Tháng dự báo", "yaxis_title": "Đóng góp vào log(inc_pw)", "barmode": "relative"},
    )
    figs["xai_local"] = fig_local

    # 21. Official Forecast + Asymmetric 80% & 95% Log-Scale PI
    best_fc = fc_bundle["best_fc"]
    anchor_date = ts_df["date"].iloc[-1]
    anchor_val = float(ts_df["cases"].iloc[-1])
    anchor_err = float(ts_df["Sai số (± ca)"].iloc[-1])
    fc_dates = [anchor_date] + list(best_fc["date"])
    fc_vals = [anchor_val] + list(best_fc["Ca dự báo"])
    fc_lo80 = [max(1.0, anchor_val - anchor_err)] + list(best_fc["lower"])
    fc_hi80 = [anchor_val + anchor_err] + list(best_fc["upper"])
    fc_lo95 = [max(1.0, anchor_val - anchor_err)] + list(best_fc["lower_95"])
    fc_hi95 = [anchor_val + anchor_err] + list(best_fc["upper_95"])

    fig_fc = go.Figure()
    fig_fc.add_trace(go.Scatter(x=ts_df["date"], y=ts_df["cases"], mode="lines", line=dict(color="#CBD5E1", width=1.6), name="Chuỗi lịch sử (2024–11/2026)"))
    fig_fc.add_trace(go.Scatter(x=comp_24["date"], y=comp_24["cases"], mode="markers+lines", line=dict(color="#0284C7", width=2.2), marker=dict(size=7), name="Đủ tổng tháng (24)"))
    fig_fc.add_trace(go.Scatter(x=rep_24["date"], y=rep_24["cases"], mode="markers", marker=dict(size=8, color="#0D9488", symbol="square"), error_y=dict(type="data", array=rep_24["Sai số (± ca)"], visible=True, color="#2DD4BF"), name="Tuần đại diện (10 ± sai số)"))
    fig_fc.add_trace(go.Scatter(x=imp_24["date"], y=imp_24["cases"], mode="markers", marker=dict(size=9, color="#EA580C", symbol="diamond"), error_y=dict(type="data", array=imp_24["Sai số (± ca)"], visible=True, color="#FB923C"), name="Ước lượng 02/2026 (± sai số)"))
    fig_fc.add_trace(go.Scatter(x=fc_dates + fc_dates[::-1], y=fc_hi95 + fc_lo95[::-1], fill="toself", fillcolor="rgba(22, 163, 74, 0.08)", line=dict(color="rgba(255,255,255,0)"), hoverinfo="skip", name=f"PI 95% thang log ({best_name})"))
    fig_fc.add_trace(go.Scatter(x=fc_dates + fc_dates[::-1], y=fc_hi80 + fc_lo80[::-1], fill="toself", fillcolor="rgba(22, 163, 74, 0.22)", line=dict(color="rgba(255,255,255,0)"), hoverinfo="skip", name=f"PI 80% thang log ({best_name})"))
    fig_fc.add_trace(go.Scatter(x=fc_dates, y=fc_vals, mode="lines+markers+text", text=[""] + [f"{v:,.0f}" for v in best_fc["Ca dự báo"]], textposition="top center", line=dict(color="#16A34A", width=3.2), marker=dict(size=9, color="#16A34A"), name=f"Dự báo {best_name} (Chọn theo CV)"))
    for alt_m in ["Persistence (Lag-1)", "ETS (AICc)", "ARIMA (AICc)", "MLPRegressor", "XGBoost Regressor"]:
        if alt_m != best_name and alt_m in fc_bundle["all_forecasts"]:
            adf = fc_bundle["all_forecasts"][alt_m]
            fig_fc.add_trace(go.Scatter(x=[anchor_date] + list(best_fc["date"]), y=[anchor_val] + list(adf["Ca dự báo"]), mode="lines+markers", line=dict(color=MODEL_PALETTE.get(alt_m, "#64748B"), width=1.6, dash="dot"), name=f"Đối chứng: {alt_m}"))
    fig_fc.add_hline(y=fc_bundle["thr_high_4w"], line_color="#EA580C", line_dash="dot", annotation_text=f"Ngưỡng Cao P75 (4w ≈ {fc_bundle['thr_high_4w']:,.0f} ca)", annotation_position="bottom left")
    fig_fc.add_hline(y=fc_bundle["thr_vhigh_4w"], line_color="#DC2626", line_dash="dash", annotation_text=f"Ngưỡng Rất cao P90 (4w ≈ {fc_bundle['thr_vhigh_4w']:,.0f} ca)", annotation_position="top left")
    fig_fc.add_vline(x="2025-07-01", line_color="#DC2626", line_dash="dash", line_width=1.5)
    _style_figure(
        fig_fc,
        title="Dự Báo SXH TP.HCM 12/2026–02/2027 (PI 80%/95% Bất Đối Xứng Thang Log)",
        height=640,
        legend_y=-0.22,
        margin_t=85,
        margin_b=165,
        extra_layout={"xaxis_title": "Thời gian", "yaxis_title": "Số ca / tháng"},
    )
    figs["forecast"] = fig_fc

    # 22. Multi-model 3-month forecast bar comparison (all models)
    fig_mbar = go.Figure()
    for m_name, df_f in fc_bundle["all_forecasts"].items():
        fig_mbar.add_trace(go.Bar(x=df_f["Tháng dự báo"], y=df_f["Ca dự báo"], name=m_name, marker_color=MODEL_PALETTE.get(m_name, "#64748B"), text=[f"{v:,.0f}" for v in df_f["Ca dự báo"]], textposition="outside", textangle=-90, textfont=dict(size=9)))
    max_mbar = max(float(df_f["Ca dự báo"].max()) for df_f in fc_bundle["all_forecasts"].values())
    _style_figure(
        fig_mbar,
        title="Đối Chiếu Dự Báo 3 Tháng (12/2026–02/2027) Của Tất Cả Mô Hình",
        height=590,
        legend_y=-0.20,
        margin_t=85,
        margin_b=160,
        extra_layout={
            "xaxis_title": "Tháng dự báo",
            "yaxis_title": "Số ca dự báo / tháng",
            "yaxis": dict(range=[0, max_mbar * 1.28]),
            "barmode": "group",
        },
    )
    figs["models_3m_bar"] = fig_mbar

    # 23. YoY 2024–2026
    fig_yoy = go.Figure()
    m_lbls = [f"T{m:02d}" for m in range(1, 13)]
    for yr, st_line in [(2024, dict(color="#64748B", width=2.4, dash="dash")), (2025, dict(color="#0F6E66", width=3.0, dash="solid")), (2026, dict(color="#DC2626", width=3.6, dash="solid"))]:
        sub = model_df.loc[model_df["year"] == yr].set_index("month")
        yv = [float(sub.loc[m, "cases"]) if m in sub.index else None for m in range(1, 13)]
        sym_map = {"complete": "circle", "rep_week": "square", "imputed": "diamond"}
        sym = [sym_map.get(str(sub.loc[m, "data_source"]), "circle") if m in sub.index else "circle" for m in range(1, 13)]
        fig_yoy.add_trace(go.Scatter(x=m_lbls, y=yv, mode="lines+markers", name=f"Năm {yr}", line=st_line, marker=dict(symbol=sym, size=8), connectgaps=False))
    _style_figure(
        fig_yoy,
        title="Diễn Biến 12 Tháng TP.HCM (2024–2026 · Tròn: Đủ tháng | Vuông: Tuần ĐD | Thoi: Ước lượng)",
        height=460,
        legend_y=-0.20,
        margin_t=85,
        margin_b=100,
        extra_layout={"xaxis_title": "Tháng", "yaxis_title": "Số ca / tháng"},
    )
    figs["yoy"] = fig_yoy
    return figs


def build_notebook_figures(res: Dict[str, Any]) -> Dict[str, go.Figure]:
    """Dựng toàn bộ 23 biểu đồ Plotly tương tác cho các pha trong notebook."""
    figs: Dict[str, go.Figure] = {}
    figs.update(plot_phase2_audit(res["excel_audit"]))
    figs.update(plot_phase3_imputation_and_pop(res["mom_info"], res["recon"]))
    figs.update(
        plot_phase4_climate_eda_diag(
            res["feat_bundle"],
            res["eda_bundle"],
            res["diag_df"],
            res["diag_full_df"],
            res["spearman_mat"],
            res["features"],
        )
    )
    figs.update(
        plot_phase5_benchmark_sensitivity_xai(
            res["full_bench_df"],
            res["ho_detail_df"],
            res["oof_detail_df"],
            res["ablation_df"],
            res["cv_res"],
            res["merger_sensitivity"],
            res["label_uncertainty_sensitivity"],
            res["xai_bundle"],
            res["best_model_name"],
        )
    )
    figs.update(
        plot_phase6_forecast_and_yoy(
            res["recon"]["ts_df"],
            res["feat_bundle"]["model_df"],
            res["fc_bundle"],
            res["best_model_name"],
            res["features"],
        )
    )
    return figs
