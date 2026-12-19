"""
ui_forecast_section.py
======================
Section 3: Tổng hợp 23 Sơ đồ & Dự báo dịch sốt xuất huyết (HCDC + Dân số + Khí hậu đồng nhất 13 trạm + GIS):
- 6 chế độ trực quan:
  1. Tổng hợp Tất cả Sơ đồ (23) — Chế độ mặc định gom toàn bộ 23 sơ đồ từ Pha 2 → Pha 6 theo 5 nhóm (chỉ sơ đồ + giải thích (!))
  2. Dự báo 12/2026 – 02/2027 (Chuỗi HCDC + PI 80%/95% thang log + Ngưỡng P75/P90 + Local SHAP + Đối chiếu 10 mô hình + Top 5 quận)
  3. Xử lý dữ liệu Pha 2–4 (Chỉ sơ đồ: Kiểm kê 35 tháng HCDC (2024–2026), % MoM & Backtest, 10 tháng tuần đại diện + 1 ước lượng (02/2026), Chuẩn hóa dân số, Khí hậu đồng nhất 13 trạm, Chuỗi môi trường & 5 phân tích EDA)
  4. Đánh giá Mô hình & XAI (Benchmark 10 mô hình Baselines+ML, Ablation thuần CV, Expanding CV OOF, Nhạy cảm sáp nhập & sai số nhãn, Spearman/VIF S2, LinearSHAP/PermImp)
  5. Số ca thực tế (2024–2026) & Đối chiếu Khí tượng – GIS
  6. Phân tích Dịch tễ (Chuyên gia Gemini)
- Mọi sơ đồ đều có ký hiệu `!` khoanh tròn bật hộp giải thích chi tiết ngay tại chỗ.
"""
from __future__ import annotations

import html
from typing import Any, Dict, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

try:
    from . import ai_prediction_service, experiment_v2_service, kaf_layout, ui_theme as ui
except ImportError:
    import ai_prediction_service
    import experiment_v2_service
    import kaf_layout
    import ui_theme as ui


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _fmt_int(val: Any) -> str:
    try:
        return f"{int(round(float(val))):,}".replace(",", ".")
    except Exception:
        return "0"


def _render_chart_header(chart_key: str, *, override_title: Optional[str] = None) -> None:
    st.markdown(
        experiment_v2_service.get_explanation_html(chart_key, override_title=override_title),
        unsafe_allow_html=True,
    )


def render_forecast_and_comparison_section(
    forecast_container,
    *,
    hist_df: pd.DataFrame,
    district_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    dist_pred_df: pd.DataFrame,
    weather_loader_fn: Any = None,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    """Render Section 3 with consolidated 21-chart gallery, 4-pillar forecasts, and (!) explanations."""
    if experiment_summary is None:
        experiment_summary = experiment_v2_service.load_experiment_v2_summary()

    with forecast_container:
        st.markdown('<div id="sec-du-bao"></div>', unsafe_allow_html=True)
        kaf_layout.render_section_header(
            "3",
            "Tổng hợp Sơ đồ & Dự báo Dịch tễ",
            "Tổng hợp đầy đủ 23 biểu đồ tương tác (HCDC · Dân số · Khí hậu đồng nhất 13 trạm · GIS Ngập lụt · Phân tích tương quan · Đối chứng mô hình & XAI/SHAP) và phân tích chuyên gia dịch tễ Gemini.",
            anchor="sec-du-bao-head",
        )

        mode_key = "dw_forecast_mode"
        cur_mode = st.session_state.get(mode_key, "all_charts")

        r1_1, r1_2, r1_3 = st.columns(3, gap="small")
        with r1_1:
            if st.button(
                "🗂️ Tổng hợp Tất cả Sơ đồ (23)",
                key="fc_mode_all_charts",
                type="primary" if cur_mode == "all_charts" else "secondary",
                use_container_width=True,
            ):
                st.session_state[mode_key] = "all_charts"
                st.rerun()
        with r1_2:
            if st.button(
                "🔮 Dự báo 12/2026 – 02/2027",
                key="fc_mode_forecast",
                type="primary" if cur_mode == "forecast" else "secondary",
                use_container_width=True,
            ):
                st.session_state[mode_key] = "forecast"
                st.rerun()
        with r1_3:
            if st.button(
                "🧹 Xử lý & Khám phá dữ liệu",
                key="fc_mode_processing",
                type="primary" if cur_mode == "processing" else "secondary",
                use_container_width=True,
            ):
                st.session_state[mode_key] = "processing"
                st.rerun()

        r2_1, r2_2, r2_3 = st.columns(3, gap="small")
        with r2_1:
            if st.button(
                "📈 Đánh giá Mô hình & XAI",
                key="fc_mode_analytics",
                type="primary" if cur_mode == "analytics" else "secondary",
                use_container_width=True,
            ):
                st.session_state[mode_key] = "analytics"
                st.rerun()
        with r2_2:
            if st.button(
                "📊 Số ca thực tế (2024–2026)",
                key="fc_mode_actual",
                type="primary" if cur_mode == "actual" else "secondary",
                use_container_width=True,
            ):
                st.session_state[mode_key] = "actual"
                st.rerun()
        with r2_3:
            if st.button(
                "🩺 Phân tích Dịch tễ (Chuyên gia Gemini)",
                key="fc_mode_epi_expert",
                type="primary" if cur_mode in ("epi_expert", "scenario") else "secondary",
                use_container_width=True,
            ):
                st.session_state[mode_key] = "epi_expert"
                st.rerun()

        _render_3month_kpis(pred_df, hist_df, experiment_summary)

        cur_mode = st.session_state.get(mode_key, "all_charts")
        if cur_mode == "all_charts":
            _render_all_charts_hub_view(experiment_summary)
        elif cur_mode == "forecast":
            _render_forecast_main_view(hist_df, district_df, pred_df, dist_pred_df, experiment_summary)
        elif cur_mode == "processing":
            _render_data_processing_v2_view(experiment_summary)
        elif cur_mode == "analytics":
            _render_analytics_v2_view(experiment_summary)
        elif cur_mode == "actual":
            _render_actual_yoy_view(hist_df, district_df, weather_loader_fn, experiment_summary)
        else:
            _render_epi_expert_analysis_view(hist_df, district_df, experiment_summary)


def _render_3month_kpis(
    pred_df: pd.DataFrame,
    hist_df: pd.DataFrame,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    v2_snap = experiment_v2_service.get_v2_kpi_snapshot(experiment_summary)

    if v2_snap and v2_snap.get("official_forecast"):
        cards_data = []
        for fc in v2_snap["official_forecast"][:3]:
            m_lbl = f"Tháng {fc.get('Tháng dự báo', '')} ({int(fc.get('Số tuần ISO', 4))} tuần ISO)"
            val_str = f"{_fmt_int(fc.get('Ca dự báo'))} ca"
            inc_pw = float(fc.get("Tỷ suất inc_pw (/100k/tuần)") or 0.0)
            lo_s = _fmt_int(fc.get("lower"))
            hi_s = _fmt_int(fc.get("upper"))
            diff_s = str(fc.get("So với T11/2026") or "")
            tier_s = str(fc.get("Cảnh báo dịch") or "Trung bình")
            near_flag = bool(fc.get("near_threshold"))
            tier_disp = f"{tier_s} (tham khảo — gần ngưỡng)" if near_flag else tier_s
            note_str = (
                f"{diff_s} so với T11/2026 · {inc_pw:.2f}/100k/tuần · "
                f"PI 80% log [{lo_s}–{hi_s}] · {tier_disp}"
            )
            is_high = tier_s.startswith(("Cao", "Rất cao"))
            cards_data.append((f"Dự báo {m_lbl}", val_str, note_str, is_high))

        html_cards = ['<div class="dw-kpi-grid" style="margin:12px 0 12px 0;">']
        for lbl, val, note, is_high in cards_data:
            cls = "dw-kpi-card dw-kpi-card--danger" if is_high else "dw-kpi-card dw-kpi-card--accent"
            val_cls = "dw-kpi-value dw-kpi-value--danger" if is_high else "dw-kpi-value dw-kpi-value--accent"
            html_cards.append(
                f'<div class="{cls}">'
                f'<div class="dw-kpi-label">{_esc(lbl)}</div>'
                f'<div class="{val_cls}">{_esc(val)}</div>'
                f'<div class="dw-kpi-note">{_esc(note)}</div>'
                f"</div>"
            )
        html_cards.append("</div>")
        st.markdown("".join(html_cards), unsafe_allow_html=True)

        thr = v2_snap.get("thresholds") or {}
        q75 = float(thr.get("q75_high") or 9.90)
        thr_h_4w = _fmt_int(thr.get("equiv_4w_cases_2027_high") or 5881)
        cv_mape = float(v2_snap.get("cv_real_mape_pct", v2_snap.get("combined_mape_pct", 0.0)))
        cv_std = float(v2_snap.get("cv_real_mape_std", 0.0))
        cv_txt = f"Expanding CV MAPE: {cv_mape:.2f}%" + (f" (±{cv_std:.2f}%)" if cv_std > 0 else "")
        gen_raw = str((experiment_summary or {}).get("generated_at") or "")
        gen_chip = f'<span class="dw-v2-chip">🕒 Cập nhật: {_esc(gen_raw[:16].replace("T", " "))}</span>' if gen_raw else ""
        banner_html = (
            '<div class="dw-v2-banner">'
            f'<span class="dw-v2-chip dw-v2-chip--accent">🏆 Chọn theo CV: {_esc(v2_snap["best_model_name"])}</span>'
            f'<span class="dw-v2-chip">{cv_txt}</span>'
            f'<span class="dw-v2-chip">🔒 Holdout khóa T08–T10/2026: {v2_snap["holdout_mape_pct"]:.2f}%</span>'
            '<span class="dw-v2-chip">🌦️ Khí hậu đồng nhất 13 trạm</span>'
            '<span class="dw-v2-chip">📐 Đặc trưng rút gọn S2 (5 biến)</span>'
            f'<span class="dw-v2-chip">⚠️ Ngưỡng tham khảo P75: {q75:.2f}/100k (≈{thr_h_4w} ca/4w)</span>'
            f'{gen_chip}'
            "</div>"
        )
        st.markdown(banner_html, unsafe_allow_html=True)
        return

    # Fallback về dữ liệu cũ nếu chưa có file JSON V2
    base_last = 0.0
    base_label = "kỳ gần nhất"
    if hist_df is not None and not hist_df.empty and "cases" in hist_df.columns:
        df_s = hist_df.copy()
        if "province" in df_s.columns:
            hcm_s = df_s[df_s["province"].astype(str).str.contains("Hồ Chí Minh|HCM", case=False, na=False)]
            if not hcm_s.empty:
                df_s = hcm_s
        df_s = df_s.sort_values(["year", "month"]) if {"year", "month"}.issubset(df_s.columns) else df_s
        base_last = float(df_s["cases"].iloc[-1] or 0)
        if {"month", "year"}.issubset(df_s.columns):
            last_r = df_s.iloc[-1]
            base_label = f"T{int(last_r['month']):02d}/{int(last_r['year'])}"

    cards_data = []
    if pred_df is not None and not pred_df.empty and "predicted_cases" in pred_df.columns:
        p_s = pred_df.copy()
        if "province" in p_s.columns:
            p_hcm = p_s[p_s["province"].astype(str).str.contains("Hồ Chí Minh|HCM", case=False, na=False)]
            if not p_hcm.empty:
                p_s = p_hcm
        if {"year", "month"}.issubset(p_s.columns):
            p_s = p_s.sort_values(["year", "month"])
        for i in range(min(3, len(p_s))):
            row = p_s.iloc[i]
            val = float(row.get("predicted_cases", 0) or 0)
            m_lbl = f"Tháng {int(row['month']):02d}/{int(row['year'])}" if {"month", "year"}.issubset(p_s.columns) else f"Tháng {i+1} tới"
            pct = ((val - base_last) / base_last * 100.0) if base_last > 0 else 0.0
            trend_txt = f"{'+' if pct >= 0 else ''}{pct:.1f}% so với {base_label} ({_fmt_int(base_last)} ca)" if base_last > 0 else "Ước tính từ XGBoost"
            cards_data.append((f"Dự báo {m_lbl}", f"{_fmt_int(val)} ca", trend_txt, pct >= 15))
    while len(cards_data) < 3:
        idx = len(cards_data) + 1
        cards_data.append((f"Tháng {idx} tới", "Chưa có dữ liệu", "Cần chạy mô hình dự báo", False))

    html_cards = ['<div class="dw-kpi-grid" style="margin:12px 0 18px 0;">']
    for lbl, val, note, is_high in cards_data:
        cls = "dw-kpi-card dw-kpi-card--danger" if is_high else "dw-kpi-card"
        val_cls = "dw-kpi-value dw-kpi-value--danger" if is_high else "dw-kpi-value dw-kpi-value--accent"
        html_cards.append(
            f'<div class="{cls}">'
            f'<div class="dw-kpi-label">{_esc(lbl)}</div>'
            f'<div class="{val_cls}">{_esc(val)}</div>'
            f'<div class="dw-kpi-note">{_esc(note)}</div>'
            f"</div>"
        )
    html_cards.append("</div>")
    st.markdown("".join(html_cards), unsafe_allow_html=True)


def _render_forecast_main_view(
    hist_df: pd.DataFrame,
    district_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    dist_pred_df: pd.DataFrame,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    if experiment_summary and experiment_summary.get("official_forecast"):
        _sig = experiment_summary.get("model_significance") or {}
        if _sig.get("verdict_text"):
            _comps = {c.get("subset"): c for c in (_sig.get("comparisons") or [])}
            _c_all, _c_real = _comps.get("complete") or {}, _comps.get("real") or {}
            _fmt_ci = lambda c: (
                f"{c.get('mean_diff_ape_pp', 0):+.1f} điểm % (CI95 {c['ci95_diff_ape_pp'][0]:+.1f} … {c['ci95_diff_ape_pp'][1]:+.1f})"
                if c.get("ci95_diff_ape_pp") else "n/a"
            )
            st.warning(
                f"**Kết luận trung thực:** {_sig['verdict_text']} "
                f"Chênh lệch APE ({_sig.get('candidate')} − {_sig.get('reference')}): tháng đủ 100% (n={_c_all.get('n_months')}) "
                f"{_fmt_ci(_c_all)}; tháng thật gồm tuần đại diện (n={_c_real.get('n_months')}) {_fmt_ci(_c_real)}. "
                f"Dự báo bên dưới chỉ là phương án tham khảo; Persistence là mốc tham chiếu bắt buộc."
            )
        with st.container(border=True):
            _render_chart_header("forecast_3m")
            fig_fc = ui.style_fig(experiment_v2_service.build_forecast_3m_fig(experiment_summary))
            st.plotly_chart(fig_fc, use_container_width=True, key="v2_chart_forecast_3m")

            fc_df = pd.DataFrame(experiment_summary["official_forecast"])
            with st.expander("📋 Xem bảng số liệu dự báo chính thức 3 tháng (12/2026 – 02/2027)", expanded=False):
                st.dataframe(fc_df, use_container_width=True, hide_index=True)
                st.download_button(
                    "📥 Tải bảng dự báo 3 tháng (CSV)",
                    data=fc_df.to_csv(index=False).encode("utf-8-sig"),
                    file_name="du_bao_sxh_tphcm_12_2026_02_2027.csv",
                    mime="text/csv",
                    key="btn_dl_v2_official_fc",
                )

        with st.container(border=True):
            _render_chart_header("models_3m_bar")
            fig_m3 = ui.style_fig(experiment_v2_service.build_models_3m_comparison_bar_fig(experiment_summary))
            st.plotly_chart(fig_m3, use_container_width=True, key="v2_chart_models_3m_bar")

        col_l, col_r = st.columns([1.35, 1.0], gap="large")
        with col_l:
            with st.container(border=True):
                _render_chart_header("xai_local")
                fig_local = ui.style_fig(experiment_v2_service.build_xai_local_forecast_fig(experiment_summary))
                st.plotly_chart(fig_local, use_container_width=True, key="v2_chart_xai_local")
                local_rows = ((experiment_summary.get("xai_local_forecast") or {}).get("rows")) or []
                if local_rows:
                    with st.expander("📋 Xem bảng đóng góp Local SHAP chi tiết", expanded=False):
                        st.dataframe(pd.DataFrame(local_rows), use_container_width=True, hide_index=True)
                occ_rows = experiment_summary.get("xai_local_occlusion_forecast") or []
                if occ_rows:
                    with st.expander("📋 Xem bảng Local Occlusion (độc lập mô hình)", expanded=False):
                        st.dataframe(pd.DataFrame(occ_rows), use_container_width=True, hide_index=True)

        with col_r:
            with st.container(border=True):
                _render_chart_header("top5_comp")
                comp_map = experiment_summary.get("model_comparison_forecasts") or {}
                if comp_map:
                    comp_rows = []
                    for m_name, rows in comp_map.items():
                        row_d = {"Mô hình": m_name}
                        for r in rows:
                            row_d[str(r.get("Tháng dự báo", ""))] = f"{_fmt_int(r.get('Ca dự báo'))} ({float(r.get('Tỷ suất inc_pw (/100k/tuần)', 0)):.1f}/100k)"
                        comp_rows.append(row_d)
                    st.dataframe(pd.DataFrame(comp_rows), use_container_width=True, hide_index=True)
                spread_map = experiment_summary.get("model_spread_max_min") or {}
                if spread_map:
                    spread_txt = " · ".join(f"{k}: ×{float(v):.2f}" for k, v in spread_map.items())
                    st.caption(f"📏 Tỷ lệ bất đồng đa mô hình (max/min): {spread_txt}")
                clim_cav = ((experiment_summary.get("prediction_interval_meta") or {}).get("climate_caveat")) or ""
                if clim_cav:
                    st.caption(f"ℹ️ {clim_cav}")

                st.markdown("##### 📍 Top 5 Quận/Huyện nguy cơ nền (2024–2025)")
                st.caption("Dữ liệu năm 2026 đã ẩn danh địa chỉ nên phân rã quận/huyện theo nền 2024–2025.")
                top5_df = _extract_top5_districts(dist_pred_df, district_df)
                if top5_df.empty:
                    st.info("Chưa có dữ liệu phân rã theo quận.")
                else:
                    for rank, (_, r) in enumerate(top5_df.head(5).iterrows(), start=1):
                        dname = r.get("district", "Khu vực")
                        cval = int(round(float(r.get("cases_val", 0) or 0)))
                        badge = "🔴 Cao" if rank <= 2 else "🟠 Cần chú ý"
                        st.markdown(
                            f"""
                            <div style="display:flex;justify-content:space-between;align-items:center;
                                        padding:8px 10px;border-bottom:1px solid #E2E8F0;">
                              <div><strong>#{rank}. {_esc(dname)}</strong> · <span style="font-size:14px;">{badge}</span></div>
                              <div style="font-weight:800;color:#B91C1C;">{_fmt_int(cval)} ca</div>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                    st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)
                    st.download_button(
                        "📥 Tải bảng quận/huyện chi tiết (CSV)",
                        data=top5_df.to_csv(index=False).encode("utf-8-sig"),
                        file_name="du_bao_quan_huyen_chi_tiet.csv",
                        mime="text/csv",
                        use_container_width=True,
                        type="primary",
                        key="btn_dl_top5_districts_v2",
                    )
        with st.container(border=True):
            st.markdown("#### 🎓 Đánh giá Tổng hợp & Thảo luận Học thuật (Chấp nhận dữ liệu không hoàn hảo)")
            st.markdown(
                """
- **Định vị kết quả:** Nghiên cứu thăm dò và chuẩn mực hóa quy trình trên chuỗi thực tế **35 tháng** (`24` tháng đủ + `10` tuần đại diện *Leave-Weeks-Out* `3,65%–8,80%` + `1` tháng khuyết `02/2026` từ phần dư tích lũy `3.966 ± 817 ca`).
- **Tương quan xử lý dữ liệu ↔ mô hình:** Loại bỏ 11 tháng không đủ (`Complete-Only`) làm `Ridge CV Complete MAPE` tăng từ **15,85% → 21,22%** (`+5,37 điểm %`); giữ bản **Unweighted (`15,85%`)** làm mô hình chính thức để tránh phụ thuộc siêu tham số `sigma0`, dùng bảng 4 chế độ (`Weighted 15,00%` / `MC 16,01%`) làm bằng chứng độ vững.
- **Đánh giá trung thực đa tầng:** Ở **1-step** (`n=11`), `Ridge (15,85%)` tương đương `Persistence (15,65%)` (`CI 95%` chứa `0`), và ở giai đoạn tiền sáp nhập (`N=15`) `Persistence (23,49%)` vẫn nhỉnh hơn `Ridge (26,67%)`. Tuy nhiên trên bài toán **dự báo đa bước `h-step` 1–3 tháng**, `Ridge (28,00%)` vượt xa `Persistence (61,75%)`, `ETS (61,90%)`, `ARIMA (64,22%)` và nhóm cây/phi tuyến (`XGBoost 44,26%`, `RF 40,85%`, `SVR 41,14%`).
- **Tập đặc trưng gọn & PI thận trọng:** `S2_RainLag1 (5 biến, Max Exog VIF = 7,47)` giảm sai số `Ridge` từ `38,83%` (bộ 10 biến, `VIF = 38,21`) xuống `22,32%`; `PI 80%` rộng và cờ `near_threshold` (*"tham khảo"*) phản ánh trung thực độ bất định của mẫu ngắn `N=28` với `1` chu kỳ dịch lớn 2025.
"""
            )
    else:
        col_l, col_r = st.columns([1.6, 1.0], gap="large")
        with col_l:
            with st.container(border=True):
                _render_chart_header("yoy")
                _plot_yoy_2024_2025(hist_df, selected_region="TP. Hồ Chí Minh")
        with col_r:
            with st.container(border=True):
                _render_chart_header("top5_comp", override_title="🏆 Top 5 Quận/Huyện nguy cơ nền (2024–2025)")
                st.caption("Dữ liệu 2026 chưa có trường địa chỉ nên phân rã quận/huyện dựa trên nền 2024–2025.")
                top5_df = _extract_top5_districts(dist_pred_df, district_df)
                if top5_df.empty:
                    st.info("Chưa có dữ liệu phân rã theo quận.")
                else:
                    for rank, (_, r) in enumerate(top5_df.head(5).iterrows(), start=1):
                        dname = r.get("district", "Khu vực")
                        cval = int(round(float(r.get("cases_val", 0) or 0)))
                        badge = "🔴 Cao" if rank <= 2 else "🟠 Cần chú ý"
                        st.markdown(
                            f"""
                            <div style="display:flex;justify-content:space-between;align-items:center;
                                        padding:10px 12px;border-bottom:1px solid #E2E8F0;">
                              <div><strong>#{rank}. {_esc(dname)}</strong> · <span style="font-size:14px;">{badge}</span></div>
                              <div style="font-weight:800;color:#B91C1C;">{_fmt_int(cval)} ca</div>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                    st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)
                    st.download_button(
                        "📥 Tải bảng dự báo chi tiết (CSV)",
                        data=top5_df.to_csv(index=False).encode("utf-8-sig"),
                        file_name="du_bao_quan_huyen_chi_tiet.csv",
                        mime="text/csv",
                        use_container_width=True,
                        type="primary",
                    )

    _render_ai_insight_pair(hist_df, pred_df, experiment_summary)


def _render_chart_card(
    experiment_summary: Dict[str, Any],
    chart_key: str,
    builder_fn: Any,
    widget_key: str,
    *,
    override_title: Optional[str] = None,
) -> None:
    """Render a single Plotly chart card with its (!) header and theme styling."""
    with st.container(border=True):
        _render_chart_header(chart_key, override_title=override_title)
        fig = ui.style_fig(builder_fn(experiment_summary))
        st.plotly_chart(fig, use_container_width=True, key=widget_key)


def _render_chart_card_list(experiment_summary: Dict[str, Any], specs: list) -> None:
    """Render a sequence of chart cards (strictly Plotly charts + (!) headers)."""
    for chart_key, builder_fn, widget_key in specs:
        _render_chart_card(experiment_summary, chart_key, builder_fn, widget_key)


def _render_all_charts_hub_view(experiment_summary: Optional[Dict[str, Any]]) -> None:
    """Render all 23 notebook Plotly charts in one consolidated, pipeline-ordered view (charts + (!) headers only)."""
    if not experiment_summary:
        st.info("Chưa có dữ liệu tổng hợp biểu đồ dịch tễ.")
        return

    groups = experiment_v2_service.get_all_chart_groups()
    total_charts = sum(len(g.get("charts") or []) for g in groups)

    global_idx: Dict[str, int] = {}
    running = 1
    for grp in groups:
        for item in grp.get("charts") or []:
            global_idx[item["chart_key"]] = running
            running += 1

    st.markdown(
        (
            '<div class="dw-v2-banner">'
            f'<span class="dw-v2-chip dw-v2-chip--accent">🗂️ Tổng hợp {total_charts} sơ đồ tương tác</span>'
            f'<span class="dw-v2-chip">📊 {len(groups)} nhóm phân tích</span>'
            '<span class="dw-v2-chip">ℹ️ Bấm (!) trên mỗi biểu đồ để xem giải thích</span>'
            '<span class="dw-v2-chip">📊 Nguồn: Dữ liệu dịch tễ TP.HCM (HCDC · Khí hậu · GIS)</span>'
            "</div>"
        ),
        unsafe_allow_html=True,
    )

    all_option = f"Tất cả {len(groups)} nhóm ({total_charts} sơ đồ)"
    f_col, l_col = st.columns([2.2, 1.0], gap="medium")
    with f_col:
        sel_filter = st.selectbox(
            "🔎 Lọc nhóm sơ đồ",
            options=[all_option] + [g["short_label"] for g in groups],
            index=0,
            key="fc_hub_group_filter",
        )
    with l_col:
        layout_mode = st.radio(
            "📐 Bố cục sơ đồ",
            options=["1 cột đầy đủ", "2 cột gọn"],
            horizontal=True,
            index=0,
            key="fc_hub_layout_cols",
        )

    visible_groups = groups if sel_filter == all_option else [g for g in groups if g["short_label"] == sel_filter]

    def _render_single_hub_card(item: Dict[str, Any]) -> None:
        chart_key = item["chart_key"]
        idx = global_idx.get(chart_key, 0)
        base_title = (experiment_v2_service.CHART_EXPLANATIONS.get(chart_key) or {}).get("title") or chart_key
        _render_chart_card(
            experiment_summary,
            chart_key,
            item["builder"],
            f"v2_hub_chart_{chart_key}",
            override_title=f"{idx:02d}. {base_title}",
        )

    for grp in visible_groups:
        charts = grp.get("charts") or []
        st.markdown(
            (
                '<div class="dw-hub-group-banner">'
                '<div class="dw-hub-group-head">'
                '<div class="dw-hub-group-title-wrap">'
                f'<span class="dw-hub-group-badge">{_esc(grp.get("badge"))}</span>'
                f'<span class="dw-hub-group-title">{_esc(grp.get("title"))}</span>'
                "</div>"
                f'<span class="dw-hub-group-count">{len(charts)} sơ đồ</span>'
                "</div>"
                f'<div class="dw-hub-group-desc">{_esc(grp.get("description"))}</div>'
                "</div>"
            ),
            unsafe_allow_html=True,
        )
        if layout_mode == "2 cột gọn":
            for pos in range(0, len(charts), 2):
                pair = charts[pos : pos + 2]
                if len(pair) == 2:
                    c_left, c_right = st.columns(2, gap="medium")
                    with c_left:
                        _render_single_hub_card(pair[0])
                    with c_right:
                        _render_single_hub_card(pair[1])
                else:
                    _render_single_hub_card(pair[0])
        else:
            for item in charts:
                _render_single_hub_card(item)


def _render_data_processing_v2_view(experiment_summary: Optional[Dict[str, Any]]) -> None:
    """Render Pha 2–4 & EDA data-processing views strictly as Plotly charts with (!) explanations."""
    if not experiment_summary:
        st.info("Chưa có dữ liệu xử lý dịch tễ.")
        return

    tab_p23, tab_p4a, tab_eda = st.tabs([
        "📋 Kiểm kê, Ước lượng & Dân số",
        "🌦️ Khí hậu đồng nhất 13 trạm & GIS Ngập",
        "🔗 Quan hệ Nhiệt độ · Mưa · Ngập · Dân số (EDA)",
    ])
    with tab_p23:
        _render_chart_card_list(
            experiment_summary,
            [
                ("raw_audit", experiment_v2_service.build_raw_data_audit_fig, "v2_chart_raw_audit"),
                ("mom_backtest", experiment_v2_service.build_mom_backtest_fig, "v2_chart_mom_backtest"),
                ("imputed_months", experiment_v2_service.build_imputed_months_fig, "v2_chart_imputed_months"),
                ("pop_norm", experiment_v2_service.build_pop_normalization_fig, "v2_chart_pop_norm_proc"),
            ],
        )
    with tab_p4a:
        _render_chart_card_list(
            experiment_summary,
            [
                ("station_weights", experiment_v2_service.build_station_weights_fig, "v2_chart_station_weights"),
                ("climate_gis_4p", experiment_v2_service.build_climate_gis_4pillars_fig, "v2_chart_climate_gis_4p"),
            ],
        )
    with tab_eda:
        _render_chart_card_list(
            experiment_summary,
            [
                ("dengue_vs_temp", experiment_v2_service.build_dengue_vs_temp_fig, "v2_chart_dengue_vs_temp"),
                ("dengue_vs_rain", experiment_v2_service.build_dengue_vs_rain_fig, "v2_chart_dengue_vs_rain"),
                ("dengue_vs_flood", experiment_v2_service.build_dengue_vs_flood_fig, "v2_chart_dengue_vs_flood"),
                ("dengue_vs_pop", experiment_v2_service.build_dengue_vs_population_fig, "v2_chart_dengue_vs_pop"),
                ("factor_relations", experiment_v2_service.build_factor_relationships_fig, "v2_chart_factor_relations"),
            ],
        )
        rob_rows = experiment_summary.get("eda_robustness") or ((experiment_summary.get("eda_relationships") or {}).get("eda_robustness")) or []
        if rob_rows:
            with st.expander("📋 Kiểm tra độ vững tương quan EDA: Mức vs Sai phân bậc 1 (diff) + p-value", expanded=False):
                st.dataframe(pd.DataFrame(rob_rows), use_container_width=True, hide_index=True)


def _render_analytics_v2_view(experiment_summary: Optional[Dict[str, Any]]) -> None:
    """Render modeling & XAI analytical charts from the 4-pillar HCMC experiment with (!) explanations."""
    if not experiment_summary:
        st.info("Chưa có dữ liệu đánh giá mô hình.")
        return

    c1, c2 = st.columns([1.25, 1.0], gap="large")
    with c1:
        with st.container(border=True):
            _render_chart_header("benchmark_6m")
            fig_bench = ui.style_fig(experiment_v2_service.build_benchmark_6models_fig(experiment_summary))
            st.plotly_chart(fig_bench, use_container_width=True, key="v2_chart_bench_6m")
            bench_rows = experiment_summary.get("benchmark_6_models") or []
            if bench_rows:
                with st.expander(f"📋 Xem bảng xếp hạng chi tiết {len(bench_rows)} mô hình (Baselines + ML · MAE_log & strict_real)", expanded=False):
                    st.dataframe(pd.DataFrame(bench_rows), use_container_width=True, hide_index=True)

    with c2:
        with st.container(border=True):
            _render_chart_header("ablation_4")
            fig_ab = ui.style_fig(experiment_v2_service.build_ablation_4stages_fig(experiment_summary))
            st.plotly_chart(fig_ab, use_container_width=True, key="v2_chart_ablation_4")
            ab_rows = experiment_summary.get("ablation_study") or []
            if ab_rows:
                with st.expander("📋 Xem bảng số liệu Ablation thuần CV (S1→S4)", expanded=False):
                    st.dataframe(pd.DataFrame(ab_rows), use_container_width=True, hide_index=True)

    with st.container(border=True):
        _render_chart_header("cv_oof_traj")
        fig_cv = ui.style_fig(experiment_v2_service.build_cv_oof_trajectory_fig(experiment_summary))
        st.plotly_chart(fig_cv, use_container_width=True, key="v2_chart_cv_oof_traj")

    with st.container(border=True):
        _render_chart_header("spearman_vif")
        fig_diag = ui.style_fig(experiment_v2_service.build_spearman_vif_fig(experiment_summary))
        st.plotly_chart(fig_diag, use_container_width=True, key="v2_chart_spearman_vif")
        diag_rows = experiment_summary.get("feature_diagnostics") or []
        if ((experiment_summary.get("methodology") or {}).get("vif_computed_on")) == "train_df_only":
            st.caption("🔒 Spearman & VIF được tính chỉ trên tập huấn luyện (không chạm Holdout T08–T10/2026).")
        if diag_rows:
            with st.expander("📋 Xem bảng chỉ số Spearman & Đa cộng tuyến VIF", expanded=False):
                st.dataframe(pd.DataFrame(diag_rows), use_container_width=True, hide_index=True)

    with st.container(border=True):
        _render_chart_header("xai_global")
        fig_xai = ui.style_fig(experiment_v2_service.build_xai_global_beeswarm_fig(experiment_summary))
        st.plotly_chart(fig_xai, use_container_width=True, key="v2_chart_xai_global")
        rank_agree = experiment_summary.get("xai_rank_agreement") or {}
        if rank_agree:
            st.caption(
                f"🔗 Đồng thuận thứ hạng Spearman vs OOF Perm.Imp ({rank_agree.get('oof_best_model', '')}): "
                f"Ridge LinearSHAP = {rank_agree.get('spearman_ridge_linearshap_vs_oof_pi')} · "
                f"XGBoost TreeSHAP = {rank_agree.get('spearman_xgb_treeshap_vs_oof_pi')}"
            )
        xai_rows = experiment_summary.get("xai_global") or []
        if xai_rows:
            with st.expander("📋 Xem bảng XAI toàn cục (LinearSHAP · TreeSHAP · OOF Permutation Importance)", expanded=False):
                st.dataframe(pd.DataFrame(xai_rows), use_container_width=True, hide_index=True)

    sens_c1, sens_c2 = st.columns(2, gap="large")
    with sens_c1:
        with st.container(border=True):
            _render_chart_header("merger_sensitivity")
            fig_ms = ui.style_fig(experiment_v2_service.build_merger_sensitivity_fig(experiment_summary))
            st.plotly_chart(fig_ms, use_container_width=True, key="v2_chart_merger_sensitivity")
            ms_rows = (experiment_summary.get("merger_sensitivity") or {}).get("table") or []
            if ms_rows:
                with st.expander("📋 Xem bảng nhạy cảm tiền sáp nhập (<= 05/2025)", expanded=False):
                    st.dataframe(pd.DataFrame(ms_rows), use_container_width=True, hide_index=True)

    with sens_c2:
        with st.container(border=True):
            _render_chart_header("label_uncertainty")
            fig_lu = ui.style_fig(experiment_v2_service.build_label_uncertainty_fig(experiment_summary))
            st.plotly_chart(fig_lu, use_container_width=True, key="v2_chart_label_uncertainty")
            lu_rows = (experiment_summary.get("label_uncertainty_sensitivity") or {}).get("table") or []
            if lu_rows:
                with st.expander("📋 Xem bảng lan truyền sai số nhãn (4 chế độ)", expanded=False):
                    st.dataframe(pd.DataFrame(lu_rows), use_container_width=True, hide_index=True)

    with st.container(border=True):
        _render_chart_header("xai_perm")
        fig_perm = ui.style_fig(experiment_v2_service.build_xai_permutation_fig(experiment_summary))
        st.plotly_chart(fig_perm, use_container_width=True, key="v2_chart_xai_perm")


def _render_actual_yoy_view(
    hist_df: pd.DataFrame,
    district_df: pd.DataFrame,
    weather_loader_fn: Any = None,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    provs = ["Toàn hệ thống", "TP. Hồ Chí Minh"]
    if hist_df is not None and not hist_df.empty and "province" in hist_df.columns:
        extra = sorted({str(p) for p in hist_df["province"].dropna().unique() if str(p) not in provs})
        provs.extend(extra)

    sel_reg = st.selectbox("📍 Chọn Tỉnh/Thành phố xem số liệu thực tế", provs, index=1 if "TP. Hồ Chí Minh" in provs else 0, key="fc_actual_prov")

    if sel_reg == "TP. Hồ Chí Minh" and experiment_summary and experiment_summary.get("historical_series_2024_2026"):
        with st.container(border=True):
            _render_chart_header("yoy", override_title="📊 So sánh 12 tháng (2024 – 2026) — TP. Hồ Chí Minh (Dữ liệu xử lý HCDC)")
            fig_yoy_v2 = ui.style_fig(experiment_v2_service.build_hcmc_yoy_processed_fig(experiment_summary))
            st.plotly_chart(fig_yoy_v2, use_container_width=True, key="v2_chart_yoy_hcmc_processed")

        with st.container(border=True):
            _render_chart_header(
                "weather_compare",
                override_title="🌦️ Đối chiếu Khí hậu Đồng nhất 13 trạm (kiểm toán 13 vs 28 trạm) · Aedes · Ngập GIS & Tỷ suất dịch — TP. Hồ Chí Minh",
            )
            fig_wx_v2 = ui.style_fig(experiment_v2_service.build_climate_gis_4pillars_fig(experiment_summary))
            st.plotly_chart(fig_wx_v2, use_container_width=True, key="v2_chart_weather_compare_hcmc_v2")
        return

    with st.container(border=True):
        _render_chart_header("yoy", override_title=f"📊 So sánh 12 tháng (2024 – 2026) — {sel_reg}")
        _plot_yoy_2024_2025(hist_df, selected_region=sel_reg)

    if weather_loader_fn is not None and hist_df is not None and not hist_df.empty:
        with st.expander("🌦️ Đối chiếu Khí tượng (Nhiệt độ / Lượng mưa) theo tháng", expanded=False):
            _render_chart_header("weather_compare")
            try:
                w_df = weather_loader_fn(sel_reg if sel_reg != "Toàn hệ thống" else "TP. Hồ Chí Minh", "Lịch sử")
                if w_df is not None and not w_df.empty:
                    fig_w = go.Figure()
                    if "rain" in w_df.columns or "rain_mm" in w_df.columns:
                        rcol = "rain_mm" if "rain_mm" in w_df.columns else "rain"
                        xcol = "time" if "time" in w_df.columns else w_df.columns[0]
                        fig_w.add_trace(go.Bar(x=w_df[xcol], y=w_df[rcol], name="Lượng mưa (mm)", marker_color="#0E7490"))
                    if "cases" in w_df.columns:
                        xcol = "time" if "time" in w_df.columns else w_df.columns[0]
                        fig_w.add_trace(go.Scatter(x=w_df[xcol], y=w_df["cases"], name="Số ca SXH", line=dict(color="#B91C1C", width=3)))
                    fig_w.update_layout(height=320, margin=dict(l=20, r=20, t=30, b=20))
                    ui.style_fig(fig_w)
                    st.plotly_chart(fig_w, use_container_width=True, key="v2_chart_weather_compare")
                else:
                    st.info("Không có chuỗi thời tiết chi tiết cho khu vực này.")
            except Exception:
                st.info("Đang tổng hợp dữ liệu thời tiết.")


def _render_epi_expert_analysis_view(
    hist_df: pd.DataFrame,
    district_df: pd.DataFrame,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    """Chế độ 6: Gửi hồ sơ & số liệu dịch tễ để Gemini đóng vai Chuyên gia Dịch tễ học phân tích."""
    with st.container(border=True):
        _render_chart_header("epi_expert_analysis")

        # Khởi tạo state mặc định trước khi dựng widget form
        _defaults = {
            "epi_location": "TP. Hồ Chí Minh",
            "epi_period": "Tuần 48 / Tháng 11/2026",
            "epi_current_cases": 0,
            "epi_previous_cases": 0,
            "epi_severe_cases": 0,
            "epi_deaths": 0,
            "epi_active_outbreaks": 0,
            "epi_vector_serotype": "",
            "epi_demographics": "",
            "epi_interventions": "",
            "epi_report_notes": "",
            "epi_use_nb": True,
            "epi_use_search": True,
        }
        for k, v in _defaults.items():
            st.session_state.setdefault(k, v)

        st.markdown("**⚡ Điền nhanh hồ sơ mẫu (hoặc nhập trực tiếp thông tin bên dưới):**")
        p_c1, p_c2, p_c3 = st.columns(3, gap="small")

        with p_c1:
            if st.button("📋 Mẫu 1: Ổ dịch cộng đồng tăng nhanh", key="epi_preset_outbreak", use_container_width=True):
                st.session_state["epi_location"] = "Quận Bình Thạnh (Phường 25), TP.HCM"
                st.session_state["epi_period"] = "Tuần 48/2026"
                st.session_state["epi_current_cases"] = 48
                st.session_state["epi_previous_cases"] = 22
                st.session_state["epi_severe_cases"] = 4
                st.session_state["epi_deaths"] = 0
                st.session_state["epi_active_outbreaks"] = 3
                st.session_state["epi_vector_serotype"] = "BI = 35, HI = 22%; chưa định týp virus"
                st.session_state["epi_demographics"] = "Khu nhà trọ sinh viên & công nhân mật độ dân cư cao, nhiều hẻm nhỏ gần rạch"
                st.session_state["epi_interventions"] = "Đã phun hóa chất ULV lần 1 tại 2 tổ dân phố, chưa tổng vệ sinh đồng loạt toàn phường"
                st.session_state["epi_report_notes"] = (
                    "Số ca tập trung dọc 3 hẻm nhà trọ trong 10 ngày qua, có 4 ca trẻ em và người trẻ xuất hiện dấu hiệu cảnh báo "
                    "(đau bụng, tiểu cầu < 90.000/mm3) phải nhập viện theo dõi. Đề nghị đánh giá nguy cơ lan rộng và ưu tiên xử lý."
                )
                st.rerun()

        with p_c2:
            if st.button("🏥 Mẫu 2: Gia tăng ca nặng / chuyển độ", key="epi_preset_severe", use_container_width=True):
                st.session_state["epi_location"] = "TP. Thủ Đức, TP.HCM"
                st.session_state["epi_period"] = "Tuần 48/2026"
                st.session_state["epi_current_cases"] = 120
                st.session_state["epi_previous_cases"] = 85
                st.session_state["epi_severe_cases"] = 14
                st.session_state["epi_deaths"] = 1
                st.session_state["epi_active_outbreaks"] = 5
                st.session_state["epi_vector_serotype"] = "BI = 28; nghi lưu hành DENV-2 qua xét nghiệm PCR mẫu bệnh phẩm bệnh viện"
                st.session_state["epi_demographics"] = "Nhóm 5–15 tuổi và công nhân khu chế xuất/khu công nghiệp; 1 trường hợp nhập viện muộn ngày thứ 5"
                st.session_state["epi_interventions"] = "Bệnh viện tuyến quận đã kích hoạt đội cấp cứu lưu động; trung tâm y tế đang khoanh vùng 5 ổ dịch"
                st.session_state["epi_report_notes"] = (
                    "Ghi nhận 14 ca có dấu hiệu cảnh báo/sốc SXH và 1 ca tử vong chuyển tuyến muộn. Tỷ lệ chuyển độ tăng nhanh so với tuần trước; "
                    "cần chuyên gia phân tích áp lực thu dung điều trị, tín hiệu đỏ và biện pháp giảm tử vong."
                )
                st.rerun()

        with p_c3:
            if st.button("📊 Mẫu 3: Nạp số liệu HCDC TP.HCM hiện tại", key="epi_preset_hcmc", use_container_width=True):
                cur_hcm = 8919
                prev_hcm = 8558
                period_lbl = "Tháng 11/2026"
                top_d_str = "Bình Thạnh, Gò Vấp, Thủ Đức, Quận 12, Phú Nhuận"
                extra_note = "Số liệu chuẩn hóa HCDC từ hệ thống tổng hợp dịch tễ TP.HCM."

                if isinstance(experiment_summary, dict):
                    h_rows = sorted(
                        list(experiment_summary.get("historical_series_2024_2026") or []),
                        key=lambda r: (int(r.get("year", 0)), int(r.get("month", 0))),
                    )
                    if len(h_rows) >= 2:
                        last_r, prev_r = h_rows[-1], h_rows[-2]
                        cur_hcm = int(round(float(last_r.get("cases") or 8919)))
                        prev_hcm = int(round(float(prev_r.get("cases") or 8558)))
                        period_lbl = f"Tháng {int(last_r.get('month', 11)):02d}/{int(last_r.get('year', 2026))}"
                        extra_note = (
                            f"Tỷ suất inc_pw kỳ gần nhất đạt {float(last_r.get('inc_pw') or 15.28):.2f}/100k/tuần "
                            f"(T{int(last_r.get('month', 11)):02d} quy đổi từ 3/4 tuần đại diện thực đo W45–W47 = 6.689 ca). "
                            f"Tháng trước ({int(prev_r.get('month', 10)):02d}/{int(prev_r.get('year', 2026))}) đạt {prev_hcm:,} ca "
                            f"({float(prev_r.get('inc_pw') or 11.73):.2f}/100k/tuần)."
                        )
                    eda_d = (experiment_summary.get("eda_relationships") or {}).get("district_density_cases") or []
                    if eda_d:
                        top_d_str = ", ".join(str(x.get("district")) for x in eda_d[:5] if x.get("district"))
                elif hist_df is not None and not hist_df.empty and "cases" in hist_df.columns:
                    h_sub = hist_df.copy()
                    if "province" in h_sub.columns:
                        m_sub = h_sub[h_sub["province"].astype(str).str.contains("Hồ Chí Minh|HCM", case=False, na=False)]
                        if not m_sub.empty:
                            h_sub = m_sub
                    if {"year", "month"}.issubset(h_sub.columns):
                        h_sub = h_sub.sort_values(["year", "month"])
                    if len(h_sub) >= 2:
                        cur_hcm = int(round(float(h_sub["cases"].iloc[-1] or 0)))
                        prev_hcm = int(round(float(h_sub["cases"].iloc[-2] or 0)))

                st.session_state["epi_location"] = "TP. Hồ Chí Minh (toàn thành phố mở rộng)"
                st.session_state["epi_period"] = period_lbl
                st.session_state["epi_current_cases"] = cur_hcm
                st.session_state["epi_previous_cases"] = prev_hcm
                st.session_state["epi_severe_cases"] = 0
                st.session_state["epi_deaths"] = 0
                st.session_state["epi_active_outbreaks"] = 0
                st.session_state["epi_vector_serotype"] = "Chưa tách số liệu BI/týp huyết thanh cấp thành phố trong bộ tổng hợp"
                st.session_state["epi_demographics"] = f"14,59 triệu dân; nhóm quận mật độ nền cao: {top_d_str}"
                st.session_state["epi_interventions"] = "Giám sát ca bệnh HCDC hàng tuần và xử lý điểm nguy cơ tại 20 vùng ngập trọng điểm"
                st.session_state["epi_report_notes"] = (
                    f"{extra_note} Đề nghị chuyên gia đánh giá mức độ duy trì đỉnh dịch cuối năm và định hướng chuyển tiếp sang quý I/2027."
                )
                st.rerun()

        with st.form("form_epi_expert_analysis"):
            f_r1_1, f_r1_2 = st.columns(2, gap="medium")
            with f_r1_1:
                epi_location = st.text_input(
                    "📍 Địa bàn / Phạm vi báo cáo",
                    placeholder="VD: Quận Bình Thạnh, TP. Thủ Đức, TP. Hồ Chí Minh...",
                    key="epi_location",
                )
            with f_r1_2:
                epi_period = st.text_input(
                    "🗓️ Kỳ báo cáo / Thời gian",
                    placeholder="VD: Tuần 48/2026 hoặc Tháng 11/2026",
                    key="epi_period",
                )

            f_r2 = st.columns(5, gap="small")
            with f_r2[0]:
                epi_current_cases = st.number_input("📈 Số ca kỳ này", min_value=0, step=1, key="epi_current_cases")
            with f_r2[1]:
                epi_previous_cases = st.number_input("📉 Số ca kỳ trước", min_value=0, step=1, key="epi_previous_cases")
            with f_r2[2]:
                epi_severe_cases = st.number_input("🚨 Ca nặng / cảnh báo", min_value=0, step=1, key="epi_severe_cases")
            with f_r2[3]:
                epi_deaths = st.number_input("⚰️ Ca tử vong", min_value=0, step=1, key="epi_deaths")
            with f_r2[4]:
                epi_active_outbreaks = st.number_input("🎯 Ổ dịch hoạt động", min_value=0, step=1, key="epi_active_outbreaks")

            f_r3_1, f_r3_2 = st.columns(2, gap="medium")
            with f_r3_1:
                epi_vector_serotype = st.text_input(
                    "🦟 Chỉ số véc-tơ (BI/HI/CI) & týp huyết thanh",
                    placeholder="VD: BI = 35, HI = 22%, lưu hành DENV-2...",
                    key="epi_vector_serotype",
                )
            with f_r3_2:
                epi_demographics = st.text_input(
                    "👥 Nhóm đối tượng & đặc điểm địa bàn",
                    placeholder="VD: Trẻ 5–15 tuổi, khu nhà trọ công nhân, mật độ cao...",
                    key="epi_demographics",
                )

            epi_interventions = st.text_input(
                "🛡️ Biện pháp can thiệp đã/đang triển khai",
                placeholder="VD: Đã phun ULV bán kính 200m, chiến dịch diệt lăng quăng cuối tuần...",
                key="epi_interventions",
            )

            epi_report_notes = st.text_area(
                "📝 Thông tin dịch tễ bổ sung / Dán báo cáo nhanh (HCDC, bệnh viện, trạm y tế, câu hỏi chuyên môn...)",
                placeholder="Dán tóm tắt báo cáo tuần, diễn biến ổ dịch kéo dài, áp lực giường bệnh hoặc câu hỏi cần chuyên gia đánh giá...",
                height=130,
                key="epi_report_notes",
            )

            f_r6_1, f_r6_2 = st.columns(2, gap="medium")
            with f_r6_1:
                epi_use_nb = st.checkbox(
                    "📊 Đối chiếu dữ liệu dịch tễ nền TP.HCM (HCDC · Khí hậu · GIS)",
                    key="epi_use_nb",
                )
            with f_r6_2:
                epi_use_search = st.checkbox(
                    "🔎 Cho phép chuyên gia Gemini tra cứu thông tin trực tuyến (HCDC / Bộ Y tế / WHO)",
                    key="epi_use_search",
                )

            submitted = st.form_submit_button(
                "🩺 Gửi Chuyên gia Gemini Phân tích Dịch tễ",
                type="primary",
                use_container_width=True,
            )

        if submitted:
            has_content = (
                int(epi_current_cases or 0) > 0
                or int(epi_active_outbreaks or 0) > 0
                or bool(str(epi_report_notes or "").strip())
                or bool(str(epi_vector_serotype or "").strip())
            )
            if not has_content:
                st.warning(
                    "Vui lòng nhập ít nhất số ca mắc, số ổ dịch, chỉ số véc-tơ hoặc nội dung báo cáo dịch tễ "
                    "(hoặc bấm một trong 3 mẫu phía trên) trước khi gửi phân tích."
                )
            else:
                epi_payload = {
                    "location": epi_location,
                    "period": epi_period,
                    "current_cases": int(epi_current_cases or 0),
                    "previous_cases": int(epi_previous_cases or 0),
                    "severe_cases": int(epi_severe_cases or 0),
                    "deaths": int(epi_deaths or 0),
                    "active_outbreaks": int(epi_active_outbreaks or 0),
                    "vector_serotype_info": epi_vector_serotype,
                    "demographics_context": epi_demographics,
                    "current_interventions": epi_interventions,
                    "report_notes": epi_report_notes,
                    "include_notebook_context": bool(epi_use_nb),
                    "use_search_engine": bool(epi_use_search),
                }
                with st.spinner("🩺 Chuyên gia Dịch tễ Gemini đang thẩm định hồ sơ & xây dựng phương án ứng phó..."):
                    st.session_state["dw_epi_expert_result"] = ai_prediction_service.analyze_epidemiological_report(
                        epi_payload,
                        experiment_summary=experiment_summary,
                    )

        res = st.session_state.get("dw_epi_expert_result")
        if not isinstance(res, dict) or not res:
            st.info(
                "Nhập số liệu giám sát hoặc dán báo cáo dịch tễ ở trên rồi nhấn "
                "**'🩺 Gửi Chuyên gia Gemini Phân tích Dịch tễ'** để nhận thẩm định chuyên môn."
            )
            return

        st.markdown("---")
        st.markdown(f"#### 📋 {_esc(res.get('analysis_title') or 'Kết quả Thẩm định Chuyên gia Dịch tễ')}")

        risk_lbl = str(res.get("risk_level") or "Cần theo dõi")
        urgency_lbl = str(res.get("urgency_level") or "Theo dõi chủ động")
        search_used = bool(res.get("search_engine_used"))
        nb_used = bool(res.get("notebook_context_used"))
        risk_cls = "dw-v2-chip dw-v2-chip--accent" if ("rất cao" in risk_lbl.lower() or "cao" in risk_lbl.lower()) else "dw-v2-chip"

        st.markdown(
            (
                '<div class="dw-ai-meta-row">'
                f'<span class="{risk_cls}">⚠️ Nguy cơ: {_esc(risk_lbl)}</span>'
                f'<span class="dw-v2-chip">⏱️ Độ khẩn: {_esc(urgency_lbl)}</span>'
                f'<span class="dw-v2-chip">{"📊 Có đối chiếu dữ liệu nền TP.HCM" if nb_used else "📄 Phân tích độc lập theo hồ sơ"}</span>'
                f'<span class="dw-v2-chip">{"🔎 Đã đối chiếu thông tin trực tuyến" if search_used else "🧠 Phân tích nội bộ"}</span>'
                "</div>"
            ),
            unsafe_allow_html=True,
        )

        ind = res.get("computed_indicators") or {}
        cur_c = int(ind.get("current_cases") or 0)
        prev_c = int(ind.get("previous_cases") or 0)
        delta_c = int(ind.get("delta_cases") or 0)
        growth = ind.get("growth_rate_pct")
        sev_c = int(ind.get("severe_cases") or 0)
        sev_rate = ind.get("severe_rate_pct")
        deaths = int(ind.get("deaths") or 0)
        cfr = ind.get("cfr_pct")
        outbreaks = int(ind.get("active_outbreaks") or 0)
        c_per_ob = ind.get("cases_per_outbreak")

        k1, k2, k3, k4 = st.columns(4, gap="small")
        k1.metric(
            "Số ca kỳ này",
            f"{_fmt_int(cur_c)} ca",
            delta=(f"{growth:+.1f}% ({delta_c:+d} vs {prev_c:,})" if growth is not None else "Chưa có kỳ trước"),
            delta_color=("inverse" if (growth is not None and growth > 0) else "off"),
        )
        k2.metric(
            "Ca nặng / cảnh báo",
            f"{_fmt_int(sev_c)} ca",
            delta=(f"Tỷ lệ: {sev_rate:.2f}%" if sev_rate is not None else "Chưa ghi nhận"),
            delta_color="off",
        )
        k3.metric(
            "Ổ dịch hoạt động",
            f"{_fmt_int(outbreaks)} ổ",
            delta=(f"~{c_per_ob:.1f} ca/ổ dịch" if c_per_ob is not None else "Chưa ghi nhận ổ"),
            delta_color="off",
        )
        k4.metric(
            "Tử vong / CFR",
            f"{_fmt_int(deaths)} ca",
            delta=(f"CFR: {cfr:.3f}%" if cfr is not None else "0 ca"),
            delta_color=("inverse" if deaths > 0 else "off"),
        )

        st.info(f"**🩺 Kết luận Chuyên gia Dịch tễ:**\n\n{res.get('expert_summary') or ''}")

        d_left, d_right = st.columns(2, gap="medium")
        with d_left:
            with st.container(border=True):
                st.markdown("##### 🔬 Động lực lây truyền & Véc-tơ")
                st.markdown(str(res.get("transmission_analysis") or ""))
                st.markdown("##### 📊 Đối chiếu dữ liệu nền")
                st.markdown(str(res.get("benchmark_comparison") or ""))

        with d_right:
            with st.container(border=True):
                st.markdown("##### 🏥 Gánh nặng ca nặng & Năng lực thu dung")
                st.markdown(str(res.get("severity_and_capacity_assessment") or ""))
                st.markdown("##### 🚨 Tín hiệu cảnh báo đỏ (Red Flags)")
                for rf in res.get("red_flags") or []:
                    st.markdown(f"- 🔺 {rf}")
                st.markdown("##### 🧩 Khoảng trống dữ liệu cần bổ sung")
                for dg in res.get("data_gaps") or []:
                    st.markdown(f"- ❔ {dg}")

        plan = res.get("action_plan") or {}
        st.markdown("##### 🛡️ Kế hoạch Ứng phó Phân tầng theo Mốc Thời gian")
        p1, p2, p3 = st.columns(3, gap="medium")
        with p1:
            with st.container(border=True):
                st.markdown("**⚡ Khẩn cấp 24–48 giờ**")
                for item in plan.get("immediate_24_48h") or []:
                    st.markdown(f"- {item}")
        with p2:
            with st.container(border=True):
                st.markdown("**📅 Ngắn hạn 1–2 tuần**")
                for item in plan.get("short_term_1_2_weeks") or []:
                    st.markdown(f"- {item}")
        with p3:
            with st.container(border=True):
                st.markdown("**🩺 Lâm sàng & Cộng đồng**")
                for item in plan.get("clinical_and_community_guidance") or []:
                    st.markdown(f"- {item}")

        corrob = str(res.get("search_corroboration") or "").strip()
        sources = res.get("search_sources") or []
        if corrob or sources:
            with st.expander("🔎 Đối chiếu thông tin trực tuyến & Nguồn tham khảo chuyên môn", expanded=False):
                if corrob:
                    st.markdown(corrob)
                queries = res.get("search_queries") or []
                if queries:
                    st.caption("Từ khóa tra cứu: " + " · ".join(f"`{q}`" for q in queries[:5]))
                for src_item in sources[:8]:
                    raw_url = str(src_item.get("url") or "").strip()
                    if not raw_url.lower().startswith(("http://", "https://")):
                        continue
                    raw_title = str(src_item.get("title") or "Nguồn tham khảo").replace("[", "(").replace("]", ")")
                    pub = str(src_item.get("publisher") or "Nguồn tin").strip()
                    st.markdown(f"- [{raw_title}]({raw_url}) — {pub}")

        dl_c1, dl_c2 = st.columns([1.8, 2.2], gap="medium")
        with dl_c1:
            md_report = ai_prediction_service.format_epidemiological_report_markdown(res)
            st.download_button(
                "📥 Tải Báo cáo Chuyên gia Dịch tễ (.md)",
                data=md_report.encode("utf-8"),
                file_name="bao_cao_chuyen_gia_dich_te_sxh.md",
                mime="text/markdown",
                use_container_width=True,
                key="btn_dl_epi_expert_md",
            )
        with dl_c2:
            st.caption(f"Nguồn xử lý: {res.get('source', 'Gemini AI')} · Thời điểm: {res.get('timestamp', '')}")


def _plot_yoy_2024_2025(hist_df: pd.DataFrame, selected_region: str = "TP. Hồ Chí Minh") -> None:
    if hist_df is None or hist_df.empty or not {"year", "month", "cases"}.issubset(hist_df.columns):
        st.info("Chưa đủ dữ liệu lịch sử để vẽ biểu đồ so sánh.")
        return

    df_w = hist_df.copy()
    if selected_region != "Toàn hệ thống" and "province" in df_w.columns:
        sub = df_w[df_w["province"].astype(str) == selected_region]
        if not sub.empty:
            df_w = sub

    years = sorted([int(y) for y in df_w["year"].dropna().unique() if int(y) >= 2024])
    if not years:
        years = sorted([int(y) for y in df_w["year"].dropna().unique()])
    if not years:
        st.info("Chưa có dữ liệu theo năm để vẽ biểu đồ.")
        return

    latest_y = max(years)
    latest_max_m = int(df_w[df_w["year"] == latest_y]["month"].max())

    year_styles = {
        2024: dict(color="#64748B", width=2.5, dash="dash"),
        2025: dict(color="#0F6E66", width=3.2, dash="solid"),
        2026: dict(color="#DC2626", width=4.0, dash="solid"),
    }
    fallback_colors = ["#2563EB", "#D97706", "#7C3AED"]

    months = [f"T{m}" for m in range(1, 13)]
    fig = go.Figure()
    series_by_year = {}
    for idx, yr in enumerate(years):
        df_y = df_w[df_w["year"] == yr].groupby("month")["cases"].sum()
        y_vals = []
        for m in range(1, 13):
            if yr == latest_y and m > latest_max_m:
                y_vals.append(None)
            else:
                y_vals.append(int(df_y.get(m, 0)))
        series_by_year[yr] = y_vals
        style = year_styles.get(yr, dict(color=fallback_colors[idx % len(fallback_colors)], width=3, dash="solid"))
        fig.add_trace(go.Scatter(x=months, y=y_vals, mode="lines+markers", name=f"Năm {yr}", line=style))

    fig.update_layout(height=340, margin=dict(l=20, r=20, t=20, b=20), legend=dict(orientation="h", y=1.12))
    ui.style_fig(fig)
    st.plotly_chart(fig, use_container_width=True, key=f"v2_chart_yoy_{selected_region}")
    if latest_y == 2026 and latest_max_m == 11:
        st.caption("Ghi chú: Dữ liệu năm 2026 ghi nhận đến ngày 23/11/2026 (tháng 11 có hồ sơ nhập mới đến 19/11).")

    y_range_lbl = f"{years[0]}–{years[-1]}" if len(years) > 1 else str(years[0])
    with st.expander(f"📋 Xem bảng số liệu từng tháng ({y_range_lbl})"):
        table_dict = {"Tháng": months}
        for yr in years:
            table_dict[f"Ca năm {yr}"] = [v if v is not None else "-" for v in series_by_year[yr]]
        if len(years) >= 2:
            prev_y, cur_y = years[-2], years[-1]
            diffs = []
            for pv, cv in zip(series_by_year[prev_y], series_by_year[cur_y]):
                if cv is None or pv is None:
                    diffs.append("-")
                else:
                    diffs.append(f"{cv - pv:+d}")
            table_dict[f"Chênh lệch ({cur_y} vs {prev_y})"] = diffs
        st.dataframe(pd.DataFrame(table_dict), use_container_width=True, hide_index=True)


def _extract_top5_districts(dist_pred_df: pd.DataFrame, district_df: pd.DataFrame) -> pd.DataFrame:
    if dist_pred_df is not None and not dist_pred_df.empty and "district" in dist_pred_df.columns:
        val_col = "predicted_cases" if "predicted_cases" in dist_pred_df.columns else ("cases" if "cases" in dist_pred_df.columns else None)
        if val_col:
            grp = dist_pred_df.groupby("district", as_index=False)[val_col].sum().rename(columns={val_col: "cases_val"})
            return grp.sort_values("cases_val", ascending=False)
    if district_df is not None and not district_df.empty and "district" in district_df.columns and "cases" in district_df.columns:
        grp = district_df.groupby("district", as_index=False)["cases"].sum().rename(columns={"cases": "cases_val"})
        return grp.sort_values("cases_val", ascending=False)
    return pd.DataFrame()


def _render_ai_insight_pair(
    hist_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    c1, c2 = st.columns(2, gap="medium")
    eval_data = st.session_state.get("ai_notebook_eval")
    expected_version = getattr(ai_prediction_service, "ANALYSIS_VERSION", "notebook_v2_search_v1")

    if not isinstance(eval_data, dict) or eval_data.get("analysis_version") != expected_version:
        cached = ai_prediction_service.load_cached_notebook_assessment(
            experiment_summary=experiment_summary,
        )
        if isinstance(cached, dict):
            eval_data = cached
            st.session_state["ai_notebook_eval"] = cached
        else:
            eval_data = ai_prediction_service.build_notebook_baseline_insight(
                experiment_summary=experiment_summary,
            )

    with c1:
        with st.container(border=True):
            st.markdown("#### 🧠 Nhận định AI ngắn gọn")
            search_used = bool(eval_data.get("search_engine_used"))
            search_lbl = str(eval_data.get("search_engine_label") or "Ngoại tuyến (dữ liệu nội bộ)")
            risk_lbl = str(eval_data.get("epidemiological_risk_level") or "Theo dõi dịch tễ")
            search_chip_cls = "dw-v2-chip dw-v2-chip--accent" if search_used else "dw-v2-chip"

            st.markdown(
                (
                    '<div class="dw-ai-meta-row">'
                    '<span class="dw-v2-chip">📊 Dữ liệu phân tích TP.HCM</span>'
                    f'<span class="{search_chip_cls}">🔎 {_esc(search_lbl)}</span>'
                    f'<span class="dw-v2-chip">⚠️ {_esc(risk_lbl)}</span>'
                    "</div>"
                ),
                unsafe_allow_html=True,
            )

            short_text = (
                eval_data.get("short_assessment")
                or eval_data.get("executive_summary")
                or eval_data.get("summary")
                or "Số liệu đang được tổng hợp từ mô hình dự báo dịch tễ TP.HCM."
            )
            st.markdown(str(short_text))

            src_name = str(eval_data.get("source") or "Mô hình Dự báo Dịch tễ TP.HCM")
            ts_str = str(eval_data.get("timestamp") or "").strip()
            if ts_str:
                st.caption(f"Nguồn phân tích: {src_name} · Cập nhật: {ts_str}")
            else:
                st.caption(f"Nguồn phân tích: {src_name}")

            with st.expander("📊 Xem chi tiết số liệu phân tích, đối chiếu tin tức & nguồn tham khảo", expanded=False):
                st.markdown("**1. Điểm định lượng từ mô hình dự báo TP.HCM**")
                highlights = eval_data.get("notebook_data_highlights") or []
                for h_item in highlights:
                    st.markdown(f"- {h_item}")
                climate_txt = str(eval_data.get("climate_correlation_insight") or "").strip()
                if climate_txt:
                    st.markdown(f"- **Khí hậu & độ trễ:** {climate_txt}")

                st.markdown("**2. Đối chiếu thông tin thực tế tại TP.HCM**")
                corrob_txt = str(eval_data.get("search_engine_corroboration") or "").strip()
                if corrob_txt:
                    st.markdown(corrob_txt)
                queries = eval_data.get("search_queries") or []
                if queries:
                    st.caption("Từ khóa tra cứu: " + " · ".join(f"`{q}`" for q in queries[:5]))
                sources = eval_data.get("search_sources") or []
                if sources:
                    st.markdown("**Nguồn tham khảo:**")
                    for src_item in sources[:8]:
                        raw_url = str(src_item.get("url") or "").strip()
                        if not raw_url.lower().startswith(("http://", "https://")):
                            continue
                        raw_title = str(src_item.get("title") or "Nguồn tham khảo").replace("[", "(").replace("]", ")")
                        pub = str(src_item.get("publisher") or "Nguồn tin").strip()
                        pdate = str(src_item.get("published_at") or "").strip()
                        meta_suffix = f" — {pub}" + (f" · {pdate}" if pdate else "")
                        st.markdown(f"- [{raw_title}]({raw_url}){meta_suffix}")

                st.markdown("**3. Đánh giá khách quan & độ bất định**")
                caveat_txt = str(eval_data.get("objectivity_caveats") or "").strip()
                if caveat_txt:
                    st.markdown(caveat_txt)
                conf_txt = str(eval_data.get("confidence_note") or "").strip()
                if conf_txt:
                    st.caption(conf_txt)

            if st.button(
                "🔍 Phân tích dữ liệu & tra cứu thông tin mới nhất (Gemini AI)",
                key="btn_refresh_ai_insight",
                type="primary",
                use_container_width=True,
            ):
                with st.spinner("🔍 Đang phân tích dữ liệu dịch tễ & đối chiếu thông tin mới nhất cho TP.HCM..."):
                    try:
                        fresh_eval = ai_prediction_service.analyze_hcmc_dengue_with_notebook_and_search(
                            "TP. Hồ Chí Minh",
                            experiment_summary=experiment_summary,
                            force_refresh=True,
                        )
                        st.session_state["ai_notebook_eval"] = fresh_eval
                        st.session_state["ai_existing_eval"] = fresh_eval
                        st.rerun()
                    except Exception as exc:
                        st.warning(f"Chưa thể làm mới phân tích AI: {exc}")

    with c2:
        with st.container(border=True):
            st.markdown("#### ✅ Khuyến nghị: 3 việc nên làm tuần này")
            recs = (eval_data or {}).get("recommendations") if isinstance(eval_data, dict) else None
            if recs and len(recs) >= 3:
                st.markdown("\n".join(f"{idx}. {item}" for idx, item in enumerate(recs[:3], start=1)))
            else:
                st.markdown(
                    "1. **Kiểm tra & lật úp** các vật dụng chứa nước đọng quanh sân, ban công sau các đợt mưa trễ.\n"
                    "2. **Mặc đồ dài tay & ngủ màn** kể cả ban ngày cho trẻ nhỏ và người cao tuổi tại khu vực mật độ dân cư cao.\n"
                    "3. **Đi khám sớm trong 48 giờ đầu** nếu sốt cao đột ngột 39–40°C không hạ."
                )
            conf_note = str((eval_data or {}).get("confidence_note") or "").strip()
            if conf_note:
                st.caption(conf_note)
