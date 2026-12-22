"""
ui_redesign_components.py
=========================
Các khối giao diện thiết kế lại theo hướng thân thiện người cao tuổi, tương thích
đa thiết bị (Desktop / Tablet / Mobile) và luồng tương tác mạng xã hội X cho phản ánh bản đồ.
"""
from __future__ import annotations

import base64
import html
import math
from typing import Any, Callable, Dict, List, Optional

import pandas as pd
import streamlit as st

try:
    from . import experiment_v2_service, geo_scope_service, kaf_layout, map_pins_service, ui_theme as ui
    from .booking.doctor_auth import DoctorAuthService, get_role_label, has_permission
except ImportError:
    import experiment_v2_service
    import geo_scope_service
    import kaf_layout
    import map_pins_service
    import ui_theme as ui
    from booking.doctor_auth import DoctorAuthService, get_role_label, has_permission


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _fmt_int(val: Any) -> str:
    try:
        n = int(round(float(val)))
        return f"{n:,}".replace(",", ".")
    except Exception:
        return "0"


def _initials(name: str) -> str:
    parts = [p for p in (name or "ND").strip().split() if p]
    if not parts:
        return "ND"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _status_css_modifier(status_code: str) -> str:
    mapping = {
        "verified": "x-status-pill--verified",
        "pending": "x-status-pill--pending",
        "spraying": "x-status-pill--spraying",
        "resolved": "x-status-pill--resolved",
        "spam": "x-status-pill--spam",
    }
    return mapping.get(status_code, "x-status-pill--pending")


def _encode_uploaded_image(uploaded_file) -> str:
    """Read uploaded photo safely into compact base64 data URI."""
    if uploaded_file is None:
        return ""
    try:
        raw = uploaded_file.getvalue()
        if len(raw) > 1_500_000:
            raw = raw[:1_500_000]
        mime = getattr(uploaded_file, "type", "") or "image/png"
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    except Exception:
        return ""


# =============================================================================
# 1. STICKY TOP NAVIGATION BAR (PUBLIC / HCDC LOGIN / HCDC PORTAL)
# =============================================================================
def render_top_navbar(
    navbar_container,
    *,
    view_mode: str = "public",
    doctor_profile: Any = None,
    hcdc_page: str = "overview",
) -> None:
    """Render fixed responsive navigation bar for citizen or HCDC officer views."""
    with navbar_container:
        if view_mode == "hcdc_login":
            c_brand, c_back = st.columns([6.0, 2.0], gap="small")
            with c_brand:
                st.markdown(
                    """
                    <div class="dw-brand-box">
                        <span class="dw-brand-mark">HCDC</span>
                        <div>
                            <div class="dw-brand-text">Cổng Cán bộ Y tế · Giám sát SXH</div>
                            <div class="dw-brand-sub">Xác minh ổ dịch · Điều phối phun thuốc · Xuất báo cáo</div>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with c_back:
                if st.button("← Quay lại trang người dân", key="nav_back_public_login", use_container_width=True):
                    st.session_state["active_view"] = "public"
                    st.rerun()
            return

        if view_mode == "hcdc_portal":
            c_brand, c_tabs, c_user, c_out = st.columns([1.85, 5.1, 1.85, 1.1], gap="small")
            with c_brand:
                st.markdown(
                    """
                    <div class="dw-brand-box">
                        <span class="dw-brand-mark">HCDC</span>
                        <div>
                            <div class="dw-brand-text">SXH · Quản trị HCDC</div>
                            <div class="dw-brand-sub">Điều hành &amp; Phân quyền</div>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with c_tabs:
                nav_items = [("overview", "📊 Tổng quan")]
                if has_permission(doctor_profile, "moderate_comments") or has_permission(doctor_profile, "manage_clusters"):
                    nav_items.append(("pins", "📍 Phản ánh"))
                nav_items.append(("hcdc_updates", "📡 HCDC"))
                if has_permission(doctor_profile, "manage_accounts"):
                    nav_items.append(("admin_users", "👥 Phân quyền"))
                if has_permission(doctor_profile, "manage_data_export"):
                    nav_items.append(("data", "📂 Dữ liệu"))
                nav_items.append(("account", "⚙️ Tài khoản"))

                tab_cols = st.columns(len(nav_items), gap="small")
                for col_w, (page_key, page_label) in zip(tab_cols, nav_items):
                    with col_w:
                        btn_type = "primary" if hcdc_page == page_key else "secondary"
                        if st.button(page_label, key=f"hcdc_nav_{page_key}", type=btn_type, use_container_width=True):
                            st.session_state["hcdc_active_page"] = page_key
                            st.rerun()
            with c_user:
                doc_name = (
                    doctor_profile.get("full_name") if isinstance(doctor_profile, dict) else getattr(doctor_profile, "full_name", "")
                ) or st.session_state.get("auth_doctor_name", "Cán bộ HCDC")
                role_lbl = get_role_label(doctor_profile) if doctor_profile else "🛡️ Cán bộ HCDC"
                scope_txt = geo_scope_service.format_scope_summary(doctor_profile) if doctor_profile else "Toàn TP.HCM"
                st.markdown(
                    f"""
                    <div style="background:#E6F4F1;border:1px solid #99F6E4;border-radius:12px;
                                padding:7px 10px;font-size:13px;font-weight:700;color:#0F5E59;line-height:1.25;">
                        {_esc(doc_name)}<br/>
                        <span style="font-size:11px;font-weight:600;color:#0F766E;">{_esc(role_lbl)}</span><br/>
                        <span style="font-size:11px;font-weight:500;color:#334155;">{_esc(scope_txt)}</span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with c_out:
                if st.button("🚪 Thoát", key="hcdc_nav_logout", use_container_width=True):
                    try:
                        auth_svc = st.session_state.get("hcdc_auth_service") or DoctorAuthService()
                        token = st.session_state.get("auth_token") or st.session_state.get("hcdc_session_token")
                        if token:
                            auth_svc.logout_doctor(token)
                    except Exception:
                        pass
                    st.session_state["auth_token"] = None
                    st.session_state["hcdc_session_token"] = None
                    st.session_state["auth_doctor"] = None
                    st.session_state["hcdc_doctor_profile"] = None
                    st.session_state["auth_role"] = "Người dân / Bệnh nhân"
                    st.session_state["auth_role_code"] = ""
                    st.session_state["hcdc_active_page"] = "overview"
                    st.session_state["active_view"] = "public"
                    st.rerun()
            return

        # Citizen Public Top Bar
        c_brand, c_links, c_login = st.columns([1.9, 5.1, 2.0], gap="small")
        with c_brand:
            st.markdown(
                """
                <div class="dw-brand-box">
                    <span class="dw-brand-mark">SXH</span>
                    <div>
                        <div class="dw-brand-text">SXH · TP.HCM</div>
                        <div class="dw-brand-sub">Giám sát &amp; Cảnh báo</div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with c_links:
            st.markdown(
                """
                <div class="dw-nav-links">
                    <a class="dw-nav-pill" href="#sec-tong-quan">Tổng quan</a>
                    <a class="dw-nav-pill" href="#sec-dien-bien-hcdc">Diễn biến HCDC</a>
                    <a class="dw-nav-pill" href="#sec-ban-do">Bản đồ</a>
                    <a class="dw-nav-pill" href="#sec-du-bao">Sơ đồ &amp; Dự báo</a>
                    <a class="dw-nav-pill" href="#sec-tro-ly">Hỏi trợ lý</a>
                    <a class="dw-nav-pill" href="#sec-cam-nang">Cẩm nang</a>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with c_login:
            if st.button("🔐 Đăng nhập cán bộ", key="btn_nav_hcdc_login", type="primary", use_container_width=True):
                st.session_state["active_view"] = "hcdc_login"
                st.rerun()


# =============================================================================
# 2. MINIMAL HERO + 3 LARGE KPI CARDS + SECTION 1 ACTION TILES
# =============================================================================
@_dialog_deco if False else (lambda fn: fn)
def _noop(x):
    return x


@st.dialog("⚠️ Dấu hiệu nguy hiểm cần đi viện ngay")
def _show_emergency_dialog() -> None:
    st.error("Nếu người bệnh có BẤT KỲ dấu hiệu nào sau đây (thường từ ngày thứ 3–7 khi bắt đầu hết sốt), cần gọi **115** hoặc đến khoa Cấp cứu ngay:")
    st.markdown(
        """
        - 🩸 **Chảy máu bất thường**: chảy máu chân răng, chảy máu cam, nôn ra máu, đi tiêu phân đen, kinh nguyệt ra ồ ạt.
        - 🤢 **Đau bụng dữ dội** vùng hạ sườn phải hoặc quanh rốn, **nôn ói liên tục** không uống được nước.
        - 🥶 **Tay chân lạnh ngắt, vã mồ hôi, bứt rứt, vật vã hoặc ngủ li bì** khó đánh thức.
        - 💧 **Tiểu ít hẳn** trong nhiều giờ liên tục.

        > 🚫 **Tuyệt đối không** tự ý uống **Aspirin** hoặc **Ibuprofen** để hạ sốt vì làm tăng nguy cơ xuất huyết nặng. Chỉ dùng **Paracetamol** đúng liều bác sĩ hướng dẫn.
        """
    )
    st.markdown('<a class="dw-call-115-btn" href="tel:115">📞 Bấm gọi Cấp cứu 115 ngay</a>', unsafe_allow_html=True)


@st.dialog("🛡️ 4 việc phòng ngừa muỗi vằn tại nhà")
def _show_prevention_dialog() -> None:
    st.markdown(
        """
        ### Cách phòng chống sốt xuất huyết đơn giản, hiệu quả:
        1. **Đậy kín** tất cả lu, khạp, bồn chứa nước để muỗi vằn không vào đẻ trứng.
        2. **Thay nước bình hoa, chén nước chân tủ** ít nhất mỗi tuần 1 lần; thả cá bảy màu vào hòn non bộ/bể cảnh.
        3. **Lật úp các vật phế thải** có thể đọng nước (vỏ xe, gáo dừa, chai lọ) quanh nhà.
        4. **Ngủ màn kể cả ban ngày** (muỗi *Aedes* thường đốt vào sáng sớm và chiều tối), mặc quần áo dài tay sáng màu.
        """
    )


def render_home_hero_and_actions(
    hero_container,
    actions_container,
    *,
    hist_df: pd.DataFrame,
    clusters_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> None:
    """Render citizen hero with 3 large KPI cards and 4 quick-action elderly-friendly tiles."""
    latest_cases = 0
    latest_period = "Hôm nay"
    if hist_df is not None and not hist_df.empty:
        df_s = hist_df.copy()
        if "province" in df_s.columns:
            hcm_s = df_s[df_s["province"].astype(str).str.contains("Hồ Chí Minh|HCM", case=False, na=False)]
            if not hcm_s.empty:
                df_s = hcm_s
        if "year" in df_s.columns and "month" in df_s.columns:
            df_s = df_s.sort_values(["year", "month"])
            last = df_s.iloc[-1]
            latest_cases = int(float(last.get("cases", 0) or 0))
            latest_period = f"Tháng {int(last['month']):02d}/{int(last['year'])}"
        elif "cases" in df_s.columns:
            latest_cases = int(float(df_s["cases"].iloc[-1] or 0))

    red_alerts = 0
    if clusters_df is not None and not clusters_df.empty:
        col_risk = next((c for c in ["risk_level", "muc_nguy_co", "canh_bao", "severity"] if c in clusters_df.columns), None)
        if col_risk:
            red_alerts = int(
                clusters_df[col_risk]
                .astype(str)
                .str.lower()
                .str.contains("rất cao|báo động đỏ|khẩn cấp|cao")
                .sum()
            )
        else:
            red_alerts = int(len(clusters_df))

    forecast_val = 0
    forecast_pct_str = "Đang cập nhật"
    forecast_note = "Dự báo từ mô hình AI 3 tháng tới"
    if pred_df is not None and not pred_df.empty and "predicted_cases" in pred_df.columns:
        p_s = pred_df.copy()
        if "province" in p_s.columns:
            p_hcm = p_s[p_s["province"].astype(str).str.contains("Hồ Chí Minh|HCM", case=False, na=False)]
            if not p_hcm.empty:
                p_s = p_hcm
        if {"year", "month"}.issubset(p_s.columns):
            p_s = p_s.sort_values(["year", "month"])
        first_p = p_s.iloc[0]
        forecast_val = int(round(float(first_p.get("predicted_cases", 0) or 0)))
        first_lbl = str(first_p.get("month_label") or "").strip()
        if not first_lbl and {"month", "year"}.issubset(p_s.columns):
            first_lbl = f"Tháng {int(first_p['month']):02d}/{int(first_p['year'])}"
        lbl_suffix = f" ({first_lbl})" if first_lbl else " tháng tới"
        if latest_cases > 0:
            diff_pct = ((forecast_val - latest_cases) / latest_cases) * 100.0
            sign = "+" if diff_pct >= 0 else ""
            forecast_pct_str = f"{sign}{diff_pct:.1f}%"
            forecast_note = f"Ước tính ~{_fmt_int(forecast_val)} ca{lbl_suffix}"
        else:
            forecast_pct_str = f"~{_fmt_int(forecast_val)} ca"
            forecast_note = f"Dự báo{lbl_suffix}"

    latest_note = f"Ghi nhận tại kỳ {latest_period}"
    v2_snap = experiment_v2_service.get_v2_kpi_snapshot(
        experiment_summary if experiment_summary is not None else experiment_v2_service.load_experiment_v2_summary()
    )
    if v2_snap and v2_snap.get("official_forecast"):
        if v2_snap["latest_cases"] > 0:
            latest_cases = int(v2_snap["latest_cases"])
            latest_period = str(v2_snap["latest_period"])
            if v2_snap.get("latest_is_imputed"):
                latest_note = f"HCDC chuẩn hóa 3/4 tuần thật (±{_fmt_int(v2_snap.get('latest_err_abs', 0))} ca)"
            else:
                latest_note = f"Số liệu chính thức HCDC kỳ {latest_period}"
        first_fc = v2_snap["official_forecast"][0]
        forecast_val = int(round(float(first_fc.get("Ca dự báo") or 0)))
        fc_label = str(first_fc.get("Tháng dự báo") or "12/2026")
        n_w = int(first_fc.get("Số tuần ISO") or 4)
        best_m = str(v2_snap.get("best_model_name") or "MLPRegressor")
        if latest_cases > 0:
            diff_pct = ((forecast_val - latest_cases) / latest_cases) * 100.0
            sign = "+" if diff_pct >= 0 else ""
            forecast_pct_str = f"{sign}{diff_pct:.1f}%"
            forecast_note = f"Ước tính ~{_fmt_int(forecast_val)} ca (T{fc_label} · {best_m} · {n_w} tuần ISO)"
        else:
            forecast_pct_str = f"~{_fmt_int(forecast_val)} ca"
            forecast_note = f"Dự báo T{fc_label} · {best_m}"

    with hero_container:
        st.markdown(
            ui.render_html(
                "dw_hero",
                badge="Cập nhật hôm nay · TP.HCM",
                updated=f"Dữ liệu gần nhất: {latest_period}",
                title="Tình hình sốt xuất huyết hôm nay",
                subtitle="Theo dõi điểm nóng quanh nhà bạn, xem dự báo 3 tháng tới và hỏi đáp cùng Trợ lý Y tế.",
                kpi1_label="Ca đang theo dõi",
                kpi1_value=f"{_fmt_int(latest_cases)} ca",
                kpi1_note=latest_note,
                kpi2_label="Ổ dịch báo động đỏ",
                kpi2_value=f"{_fmt_int(red_alerts)} điểm",
                kpi2_note="Cần ưu tiên diệt lăng quăng & phun thuốc",
                kpi3_label="Dự báo tháng tới",
                kpi3_value=forecast_pct_str,
                kpi3_note=forecast_note,
            ),
            unsafe_allow_html=True,
        )

    with actions_container:
        kaf_layout.render_section_header(
            "1",
            "Bạn cần gì hôm nay?",
            "Chọn một ô bên dưới để đi thẳng tới thông tin bạn quan tâm.",
            anchor="sec-hanh-dong",
        )
        c1, c2, c3, c4 = st.columns(4, gap="medium")
        with c1:
            st.markdown(
                """
                <a href="#sec-ban-do" style="text-decoration:none;">
                  <div style="background:#FFFFFF;border:1.5px solid #CBD5E1;border-radius:16px;padding:18px;min-height:112px;">
                    <div style="font-size:26px;">🗺️</div>
                    <div style="font-weight:800;font-size:18px;color:#0F172A;margin:6px 0 4px 0;">Xem bản đồ dịch</div>
                    <div style="font-size:15px;color:#475569;">Kiểm tra quanh nhà có ổ dịch không</div>
                  </div>
                </a>
                """,
                unsafe_allow_html=True,
            )
        with c2:
            st.markdown(
                """
                <a href="#sec-tro-ly" style="text-decoration:none;">
                  <div style="background:#FFFFFF;border:1.5px solid #CBD5E1;border-radius:16px;padding:18px;min-height:112px;">
                    <div style="font-size:26px;">✨</div>
                    <div style="font-weight:800;font-size:18px;color:#0F172A;margin:6px 0 4px 0;">Hỏi trợ lý AI</div>
                    <div style="font-size:15px;color:#475569;">Hỏi nhanh triệu chứng &amp; cách chăm sóc</div>
                  </div>
                </a>
                """,
                unsafe_allow_html=True,
            )
        with c3:
            if st.button("🚨 Dấu hiệu nguy hiểm\nCần đi viện ngay", key="tile_emergency_signs", use_container_width=True):
                _show_emergency_dialog()
        with c4:
            if st.button("🛡️ Cách phòng ngừa\nDiệt lăng quăng tại nhà", key="tile_prevention_guide", use_container_width=True):
                _show_prevention_dialog()


def render_hcdc_live_bulletin_strip(
    bulletin_container,
    update_state: Optional[Dict[str, Any]] = None,
) -> None:
    """Hiển thị khối diễn biến dịch sốt xuất huyết mới nhất tự động cập nhật từ HCDC TP.HCM."""
    if not isinstance(update_state, dict):
        return
    brief = update_state.get("latest_brief") or {}
    bulletins = list(update_state.get("bulletins") or [])
    last_run = str(update_state.get("last_run_at") or "").strip()
    cfg = update_state.get("config") or {}
    interval_h = int(cfg.get("interval_hours") or 6)
    auto_on = bool(cfg.get("auto_enabled", True))

    wk = brief.get("epi_week")
    yr = brief.get("year")
    wc = brief.get("weekly_cases")
    cum = brief.get("ytd_cumulative")
    pct = brief.get("pct_vs_4w_avg")
    alert_lvl = str(brief.get("alert_level") or "🟡 Đang theo dõi")
    hotspots = list(brief.get("hotspot_areas") or [])
    summary_pts = list(brief.get("summary_points") or [])
    src_name = str(brief.get("source") or "HCDC TP.HCM")
    src_url = str(brief.get("url") or "https://hcdc.vn")

    wk_str = f"Tuần {wk}/{yr}" if wk else "Mới nhất"
    wc_str = f"{_fmt_int(wc)} ca" if wc is not None else "Đang cập nhật"
    cum_str = f"{_fmt_int(cum)} ca" if cum is not None else "—"
    pct_str = ""
    if pct is not None:
        sign = "+" if float(pct) > 0 else ""
        pct_str = f" ({sign}{float(pct):.1f}% so TB 4 tuần)".replace(".", ",")

    status_pill = (
        f"🔄 Tự động cập nhật mỗi {interval_h}h · Lần quét gần nhất: {last_run}"
        if (auto_on and last_run)
        else (f"🔄 Tự động cập nhật mỗi {interval_h}h · Sẵn sàng quét" if auto_on else "⏸️ Đang tạm dừng quét tự động")
    )

    with bulletin_container:
        st.markdown('<div id="sec-dien-bien-hcdc"></div>', unsafe_allow_html=True)
        with st.container(border=True):
            st.markdown(
                f"""
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
                  <div>
                    <div style="font-size:19px;font-weight:800;color:#0F172A;">
                      📢 Diễn biến Dịch Sốt xuất huyết Mới nhất — Thông báo HCDC TP.HCM
                    </div>
                    <div style="font-size:13px;color:#475569;margin-top:2px;">
                      Nguồn chính thức: <strong>{_esc(src_name)}</strong>
                    </div>
                  </div>
                  <span style="background:#EFF6FF;color:#1E40AF;border:1px solid #BFDBFE;border-radius:999px;
                               padding:5px 12px;font-size:13px;font-weight:700;">
                    {_esc(status_pill)}
                  </span>
                </div>
                <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:10px;margin-bottom:12px;">
                  <div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:12px;padding:10px 12px;">
                    <div style="font-size:12px;color:#64748B;font-weight:700;">KỲ BÁO CÁO</div>
                    <div style="font-size:18px;font-weight:800;color:#0F172A;">{_esc(wk_str)}</div>
                  </div>
                  <div style="background:#FEF2F2;border:1px solid #FECACA;border-radius:12px;padding:10px 12px;">
                    <div style="font-size:12px;color:#991B1B;font-weight:700;">CA MẮC TUẦN</div>
                    <div style="font-size:18px;font-weight:800;color:#B91C1C;">{_esc(wc_str)}</div>
                    <div style="font-size:12px;color:#7F1D1D;">{_esc(pct_str)}</div>
                  </div>
                  <div style="background:#F0FDFA;border:1px solid #99F6E4;border-radius:12px;padding:10px 12px;">
                    <div style="font-size:12px;color:#0F5E59;font-weight:700;">TÍCH LŨY NĂM</div>
                    <div style="font-size:18px;font-weight:800;color:#0F766E;">{_esc(cum_str)}</div>
                  </div>
                  <div style="background:#FFFBEB;border:1px solid #FDE68A;border-radius:12px;padding:10px 12px;">
                    <div style="font-size:12px;color:#92400E;font-weight:700;">MỨC CẢNH BÁO</div>
                    <div style="font-size:17px;font-weight:800;color:#B45309;">{_esc(alert_lvl)}</div>
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if summary_pts:
                st.markdown("\n".join(f"- {pt}" for pt in summary_pts[:3]))
            if hotspots:
                st.caption(f"📍 **Khu vực HCDC lưu ý trong thông báo:** {', '.join(hotspots)}")
            if src_url.startswith(("http://", "https://")):
                st.markdown(f"🔗 [Xem thông báo gốc từ {_esc(src_name)}]({src_url})")

            if bulletins:
                with st.expander(f"📰 Xem danh sách thông báo chính thức ({len(bulletins)} bản tin gần nhất)", expanded=False):
                    for b in bulletins[:10]:
                        b_title = str(b.get("title") or "").strip()
                        b_url = str(b.get("url") or "").strip()
                        b_src = str(b.get("source") or "HCDC").strip()
                        b_pub = str(b.get("published_at") or "").strip()
                        if b_url.startswith(("http://", "https://")):
                            st.markdown(f"- **[{_esc(b_title)}]({b_url})** — _{_esc(b_src)}_ ({_esc(b_pub)})")
                        else:
                            st.markdown(f"- **{_esc(b_title)}** — _{_esc(b_src)}_ ({_esc(b_pub)})")


# =============================================================================
# 3. SECTION 2 TOP-5 STRIP (SWAPPED ABOVE MAP) & 3 LEGEND CARDS
# =============================================================================
def render_top5_attention_bar(
    rows: List[Dict[str, Any]],
    *,
    unit: str = "ca",
    section_title: str = "TOP 5 — 5 khu vực cần chú ý",
    table_key: str = "dw_show_all_regions",
    subtitle_note: str = "",
) -> None:
    """Render the swapped horizontal Top-5 attention bar above the Map section."""
    clean_rows = sorted(
        [r for r in rows if r.get("name")],
        key=lambda x: float(x.get("value") if x.get("value") is not None else 0),
        reverse=True,
    )
    top5 = clean_rows[:5]
    sub_label = subtitle_note.strip() or "Xếp từ cao xuống thấp · Màu kèm chữ rõ ràng"

    c_title, c_btn = st.columns([4.2, 1.5], gap="small")
    with c_title:
        st.markdown(
            f"""
            <div style="display:flex;align-items:center;gap:10px;padding:6px 0;flex-wrap:wrap;">
                <span style="background:#B91C1C;color:#FFFFFF;font-weight:800;font-size:14px;
                             padding:5px 12px;border-radius:999px;">TOP 5</span>
                <span style="font-weight:800;font-size:20px;color:#0F172A;">{_esc(section_title)}</span>
                <span style="font-size:15px;color:#475569;">({_esc(sub_label)})</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c_btn:
        show_all = bool(st.session_state.get(table_key, False))
        btn_lbl = "Thu gọn danh sách" if show_all else f"Xem tất cả ({len(clean_rows)})"
        if st.button(btn_lbl, key=f"btn_{table_key}", use_container_width=True):
            st.session_state[table_key] = not show_all
            st.rerun()

    if top5:
        cards_html = ['<div class="dw-top5-grid">']
        for idx, item in enumerate(top5, start=1):
            val = float(item.get("value", 0) or 0)
            sev = str(item.get("level", "")).strip()
            if not sev:
                sev = "🔴 Báo động đỏ" if idx <= 2 else ("🟠 Cần chú ý" if idx <= 4 else "🟡 Theo dõi")
            if item.get("is_pct_hotspot"):
                t_dir = str(item.get("trend_dir") or "")
                mod_cls = "dw-top5-pill--high" if t_dir in ("up", "new") else "dw-top5-pill--med"
            else:
                mod_cls = "dw-top5-pill--high" if idx <= 2 else "dw-top5-pill--med"
            stat_text = str(item.get("stat_text") or "").strip() or f"{_fmt_int(val)} {unit}"
            sub_text = str(item.get("sub_text") or "").strip()
            sub_html = f'<div style="font-size:12px;color:#475569;margin-top:2px;font-weight:600;">{_esc(sub_text)}</div>' if sub_text else ""
            cards_html.append(
                f'<div class="dw-top5-pill {mod_cls}">'
                f'<div class="dw-top5-rank">Hạng #{idx} · {_esc(sev)}</div>'
                f'<div class="dw-top5-name">{_esc(item["name"])}</div>'
                f'<div class="dw-top5-stat">{_esc(stat_text)}</div>'
                f"{sub_html}"
                f"</div>"
            )
        cards_html.append("</div>")
        st.markdown("".join(cards_html), unsafe_allow_html=True)
    else:
        st.info("Chưa có dữ liệu xếp hạng khu vực cho bộ lọc đang chọn.")

    if st.session_state.get(table_key, False) and clean_rows:
        is_pct_rows = any(bool(r.get("is_pct_hotspot")) for r in clean_rows)
        is_dasymetric_rows = any(bool(r.get("stat_text")) for r in clean_rows)
        with st.container(border=True):
            if is_pct_rows:
                df_show = pd.DataFrame(
                    [
                        {
                            "Hạng": i + 1,
                            "Khu vực": r["name"],
                            "Biến động so tháng trước": r.get("stat_text") or "—",
                            "Kỳ đối chiếu": r.get("compare_period") or r.get("sub_text") or "",
                            "Mức cảnh báo": r.get("level") or "—",
                        }
                        for i, r in enumerate(clean_rows)
                    ]
                )
            elif is_dasymetric_rows:
                df_show = pd.DataFrame(
                    [
                        {
                            "Hạng": i + 1,
                            "Khu vực": r["name"],
                            "Điểm nguy cơ (/100)": round(float(r.get("value", 0) or 0), 1),
                            "Ước lượng phân bổ": r.get("sub_text") or "",
                            "Yếu tố chính": r.get("drivers") or "",
                            "Mức cảnh báo": r.get("level") or ("🔴 Rất cao" if i < 2 else "🟠 Cao"),
                        }
                        for i, r in enumerate(clean_rows)
                    ]
                )
            else:
                df_show = pd.DataFrame(
                    [
                        {
                            "Hạng": i + 1,
                            "Khu vực": r["name"],
                            f"Số lượng ({unit})": int(round(float(r.get("value", 0) or 0))),
                            "Mức cảnh báo": r.get("level") or ("🔴 Báo động đỏ" if i < 2 else "🟠 Cần chú ý"),
                        }
                        for i, r in enumerate(clean_rows)
                    ]
                )
            st.dataframe(df_show, use_container_width=True, hide_index=True)


def render_map_bottom_legend_cards() -> None:
    """Render 3 concise bottom cards below the interactive map."""
    st.markdown(
        """
        <div class="dw-legend-3grid">
          <div class="dw-legend-card">
            <h4>🌐 ArcGIS — Phân tích &amp; Khoanh vùng 3711</h4>
            <p>Hiển thị vòng tròn lớn cam đỏ tổng ca TP.HCM (HCDC), điểm nóng theo % tăng/giảm, mưa đẳng trị, ngập lụt, Aedes và <strong>🎯 Khoanh vùng 3711 (200m/500m)</strong>.</p>
          </div>
          <div class="dw-legend-card">
            <h4>🍃 OpenStreetMap — Tổng ca &amp; Radar cộng đồng</h4>
            <p>Vòng tròn cam đỏ tổng ca TP.HCM đến tuần hiện tại/cuối tháng kèm điểm nóng % tăng/giảm, quét <strong>Radar 500m/1km</strong>, hỏi <strong>AI Gemini</strong> hoặc ghim phản ánh.</p>
          </div>
          <div class="dw-legend-card">
            <h4>💬 Ghim &amp; Bình luận cộng đồng</h4>
            <p>Phản ánh tạo trên OpenStreetMap; tự động đóng góp trọng số cảnh báo 2026 và có thể khoanh vùng 3711 trực tiếp trên ArcGIS.</p>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# =============================================================================
# 4. X (TWITTER)-STYLE SOCIAL FEED FOR MAP PINS & THREADED COMMENTS
# =============================================================================
def _sort_replies(replies: List[Dict[str, Any]], sort_mode: str) -> List[Dict[str, Any]]:
    if sort_mode == "Mới nhất":
        return list(reversed(replies))
    return sorted(
        replies,
        key=lambda r: (1 if r.get("is_hcdc") else 0, int(r.get("upvotes") or 0)),
        reverse=True,
    )


def render_social_x_feed(
    pins: List[Dict[str, Any]],
    *,
    is_officer: bool = False,
    officer_name: str = "",
    officer_profile: Any = None,
) -> None:
    """Render X-style community feed for pinned map reports with dynamic top-rated comments."""
    st.markdown("---")
    st.markdown(
        """
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
          <div>
            <h3 style="margin:0;font-weight:800;color:#0F172A;">💬 Cộng đồng phản ánh &amp; Đánh giá</h3>
            <p style="margin:2px 0 0 0;color:#475569;font-size:16px;">Nhấn vào <strong>Bình luận</strong> ở mỗi bài ghim để tải các đánh giá hữu ích nhất từ người dân &amp; cán bộ y tế.</p>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    visible_pins = [p for p in pins if is_officer or (not p.get("hidden") and p.get("status") != "spam")]

    c_sort, c_stat, c_add = st.columns([1.8, 1.8, 1.9], gap="small")
    with c_sort:
        feed_sort = st.selectbox(
            "Sắp xếp bài phản ánh",
            ["Hữu ích nhất", "Mới nhất", "Nhiều bình luận nhất"],
            key="x_feed_sort_mode",
        )
    with c_stat:
        status_opts = ["Tất cả trạng thái"] + list(map_pins_service.PIN_STATUS_OPTIONS.values())
        status_filter = st.selectbox("Lọc theo trạng thái", status_opts, key="x_feed_status_filter")
    with c_add:
        if st.button("📍 + Tạo bài phản ánh mới", key="x_toggle_create_post", use_container_width=True, type="primary"):
            st.session_state["x_show_create_box"] = not bool(st.session_state.get("x_show_create_box", False))
            st.rerun()

    # Optional inline Pin Composer (works seamlessly alongside direct click-to-pin on map)
    if st.session_state.get("x_show_create_box", False):
        sel_pin = st.session_state.get("selected_pin")
        u_loc = st.session_state.get("user_location")
        default_lat = float((sel_pin or {}).get("lat") or (u_loc or {}).get("lat") or 10.7769)
        default_lon = float((sel_pin or {}).get("lon") or (u_loc or {}).get("lon") or 106.7009)
        default_area = str((sel_pin or {}).get("area_name") or (u_loc or {}).get("label") or "")

        with st.container(border=True):
            st.markdown("#### ✍️ Đăng phản ánh mới lên bản đồ & bảng tin cộng đồng")
            st.caption("Mẹo: Bạn cũng có thể bấm/giữ chuột trực tiếp lên bản đồ OpenStreetMap hoặc ArcGIS phía trên để tự điền tọa độ.")
            with st.form("x_new_pin_form", clear_on_submit=True):
                fc1, fc2 = st.columns(2, gap="medium")
                with fc1:
                    f_author = st.text_input("Tên người đăng", value="Người dân TP.HCM")
                    f_area = st.text_input("Địa điểm / Tuyến đường / Phường", value=default_area, placeholder="VD: Đường Nguyễn Xí, P.26, Bình Thạnh")
                with fc2:
                    f_cat = st.selectbox(
                        "Phân loại vấn đề",
                        [
                            "🦟 Điểm nước đọng / lăng quăng",
                            "🤒 Có ca nghi sốt xuất huyết",
                            "🚒 Đề nghị phun thuốc diệt muỗi",
                            "💬 Ý kiến cảnh báo khác",
                        ],
                    )
                    f_photo = st.file_uploader("Đính kèm ảnh hiện trường (tùy chọn)", type=["png", "jpg", "jpeg"])
                lc1, lc2 = st.columns(2, gap="small")
                with lc1:
                    f_lat = st.number_input("Vĩ độ (Lat)", value=default_lat, format="%.6f")
                with lc2:
                    f_lon = st.number_input("Kinh độ (Lon)", value=default_lon, format="%.6f")
                f_comment = st.text_area("Nội dung phản ánh chi tiết", placeholder="Mô tả tình trạng nước đọng, muỗi nhiều hoặc ổ dịch...")
                submitted = st.form_submit_button("📌 Gửi phản ánh & Ghim lên bản đồ", type="primary", use_container_width=True)
                if submitted:
                    if not (f_comment or "").strip():
                        st.warning("Vui lòng nhập nội dung phản ánh.")
                    else:
                        new_pin = map_pins_service.add_pin(
                            lat=f_lat,
                            lon=f_lon,
                            area_name=f_area,
                            author=f_author,
                            category=f_cat,
                            comment=f_comment,
                        )
                        img_b64 = _encode_uploaded_image(f_photo)
                        if img_b64:
                            map_pins_service.attach_pin_image(new_pin["id"], img_b64)
                        st.session_state["x_show_create_box"] = False
                        st.success("Đã ghim phản ánh lên bản đồ và bảng tin cộng đồng!")
                        st.rerun()

    if status_filter != "Tất cả trạng thái":
        visible_pins = [p for p in visible_pins if p.get("status_label") == status_filter]

    if "Hữu ích" in feed_sort:
        visible_pins = sorted(
            visible_pins,
            key=lambda p: (int(p.get("upvotes") or 0) - int(p.get("downvotes") or 0), len(p.get("replies") or [])),
            reverse=True,
        )
    elif "Nhiều bình luận" in feed_sort:
        visible_pins = sorted(visible_pins, key=lambda p: len(p.get("replies") or []), reverse=True)
    else:
        visible_pins = sorted(visible_pins, key=lambda p: str(p.get("created_at") or ""), reverse=True)

    if not visible_pins:
        st.info("Chưa có phản ánh cộng đồng nào phù hợp bộ lọc. Hãy chạm trực tiếp vào bản đồ hoặc bấm '+ Tạo bài phản ánh mới'!")
        return

    show_limit = int(st.session_state.get("x_feed_limit", 5))
    for pin in visible_pins[:show_limit]:
        pid = str(pin.get("id", ""))
        author = pin.get("author") or "Người dân"
        area = pin.get("area_name") or f"{pin.get('lat')}, {pin.get('lon')}"
        created = pin.get("created_at") or ""
        st_code = pin.get("status") or "pending"
        st_label = pin.get("status_label") or map_pins_service.PIN_STATUS_OPTIONS.get(st_code, "⏳ Chờ xác minh")
        cat = pin.get("category") or "💬 Phản ánh"
        comment = pin.get("comment") or ""
        upvotes = int(pin.get("upvotes") or 0)
        downvotes = int(pin.get("downvotes") or 0)
        all_replies = list(pin.get("replies") or [])
        replies = [
            r for r in all_replies
            if is_officer or (not r.get("hidden") and r.get("status") != "spam")
        ]
        dist_txt = str(pin.get("district") or "").strip()
        ward_txt = str(pin.get("ward") or "").strip()
        geo_tag = f" · 🏙️ {ward_txt + ', ' if ward_txt else ''}{dist_txt}" if dist_txt else ""
        verified_badge = (
            ' <span style="background:#DCFCE7;color:#166534;font-size:13px;font-weight:700;padding:2px 8px;border-radius:999px;">✓ Đã xác minh HCDC</span>'
            if st_code in ("verified", "spraying", "resolved")
            else ""
        )
        team_note = (
            f'<div style="margin-top:8px;font-size:14px;color:#0F5E59;font-weight:600;">🚒 Đội xử lý: {_esc(pin.get("assigned_team"))}</div>'
            if pin.get("assigned_team")
            else ""
        )

        st.markdown(
            f"""
            <div class="x-post-card">
              <div class="x-post-head">
                <div class="x-author-wrap">
                  <div class="x-avatar">{_esc(_initials(author))}</div>
                  <div>
                    <div class="x-author-name">{_esc(author)}{verified_badge}</div>
                    <div class="x-author-meta">📍 {_esc(area)}{_esc(geo_tag)} · 🕒 {_esc(created)} · {_esc(cat)}</div>
                  </div>
                </div>
                <span class="x-status-pill {_status_css_modifier(st_code)}">{_esc(st_label)}</span>
              </div>
              <div class="x-post-body">{_esc(comment)}</div>
              {team_note}
            </div>
            """,
            unsafe_allow_html=True,
        )

        if pin.get("image_b64"):
            st.image(pin["image_b64"], caption=f"Ảnh thực tế tại {area}", width=340)

        a1, a2, a3, a4 = st.columns([1.4, 1.2, 1.3, 1.4], gap="small")
        is_open = bool(st.session_state.get(f"x_open_comments_{pid}", False))
        with a1:
            lbl_cmt = f"💬 Thu gọn ({len(replies)})" if is_open else f"💬 Bình luận ({len(replies)})"
            if st.button(lbl_cmt, key=f"x_btn_cmt_{pid}", use_container_width=True):
                st.session_state[f"x_open_comments_{pid}"] = not is_open
                st.rerun()
        with a2:
            if st.button(f"👍 Hữu ích ({upvotes})", key=f"x_btn_up_{pid}", use_container_width=True):
                map_pins_service.vote_pin(pid, delta_up=1)
                st.rerun()
        with a3:
            if st.button(f"👎 Chưa đúng ({downvotes})", key=f"x_btn_dn_{pid}", use_container_width=True):
                map_pins_service.vote_pin(pid, delta_down=1)
                st.rerun()
        with a4:
            if st.button("📍 Xem trên bản đồ", key=f"x_btn_fly_{pid}", use_container_width=True):
                st.session_state["selected_pin"] = {
                    "id": pid,
                    "lat": float(pin.get("lat", 10.7769)),
                    "lon": float(pin.get("lon", 106.7009)),
                    "area_name": area,
                }
                st.toast(f"Đã định tâm bản đồ tới {area} ({pin.get('lat')}, {pin.get('lon')}).")
                st.rerun()

        if is_open:
            with st.container(border=True):
                cs_1, cs_2 = st.columns([3.0, 1.6], gap="small")
                with cs_1:
                    st.markdown(f"**💬 Các bình luận & đánh giá ({len(replies)})**")
                with cs_2:
                    r_sort = st.selectbox(
                        "Xếp bình luận",
                        ["Hữu ích nhất", "Mới nhất"],
                        key=f"x_reply_sort_{pid}",
                        label_visibility="collapsed",
                    )

                sorted_reps = _sort_replies(replies, r_sort)
                if not sorted_reps:
                    st.caption("Chưa có bình luận nào. Hãy là người đầu tiên xác nhận hoặc cập nhật khu vực này!")
                else:
                    for rep in sorted_reps:
                        rid = str(rep.get("id", ""))
                        r_auth = rep.get("author") or "Người dân"
                        r_is_hcdc = bool(rep.get("is_hcdc", False))
                        r_mod = "x-reply-card--hcdc" if r_is_hcdc else ""
                        r_role_txt = str(rep.get("author_role") or "").strip()
                        r_badge = f" {r_role_txt}" if r_role_txt else (" 🛡️ Cán bộ HCDC" if r_is_hcdc else "")
                        if rep.get("hidden") and is_officer:
                            r_badge += " · [ĐÃ ẨN]"
                        rc_txt, rc_vote = st.columns([4.5, 1.2], gap="small")
                        with rc_txt:
                            st.markdown(
                                f"""
                                <div class="x-reply-card {r_mod}">
                                  <div style="font-weight:700;font-size:15px;color:#0F172A;">
                                    {_esc(r_auth)}{r_badge}
                                    <span style="font-weight:400;color:#64748B;font-size:13px;"> · {_esc(rep.get("created_at", ""))}</span>
                                  </div>
                                  <div style="margin-top:4px;font-size:16px;color:#1E293B;">{_esc(rep.get("content", ""))}</div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                        with rc_vote:
                            st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)
                            if st.button(f"👍 {int(rep.get('upvotes') or 0)}", key=f"x_rep_up_{pid}_{rid}", use_container_width=True):
                                map_pins_service.vote_pin_reply(pid, rid, delta=1)
                                st.rerun()

                with st.form(f"x_add_reply_form_{pid}", clear_on_submit=True):
                    rf1, rf2 = st.columns([1.4, 3.2], gap="small")
                    with rf1:
                        rep_author = st.text_input(
                            "Tên bạn",
                            value=officer_name if is_officer and officer_name else "Người dân",
                            key=f"x_rep_auth_{pid}",
                        )
                    with rf2:
                        rep_text = st.text_input(
                            "Bình luận đánh giá",
                            placeholder="VD: Hẻm nhà tôi cũng thấy nhiều muỗi / Đội y tế đã phun hôm qua...",
                            key=f"x_rep_txt_{pid}",
                        )
                    if st.form_submit_button("Gửi bình luận", use_container_width=True):
                        if (rep_text or "").strip():
                            off_role = get_role_label(officer_profile) if (is_officer and officer_profile) else ("🛡️ Cán bộ HCDC" if is_officer else "")
                            map_pins_service.add_pin_reply(
                                pid,
                                author=rep_author,
                                content=rep_text,
                                is_hcdc=is_officer,
                                author_role=off_role,
                            )
                            st.rerun()

    if len(visible_pins) > show_limit:
        if st.button(f"Xem thêm phản ánh ({len(visible_pins) - show_limit} bài còn lại)", key="x_feed_load_more", use_container_width=True):
            st.session_state["x_feed_limit"] = show_limit + 5
            st.rerun()


# =============================================================================
# 5. SECTION 4B: HANDBOOK + EMERGENCY BANNER + DARK HCDC CTA FOOTER
# =============================================================================
_CURATED_GUIDES = [
    {
        "icon": "🌡️",
        "title": "Triệu chứng theo từng ngày",
        "short": "3 giai đoạn bệnh: Sốt (1-3), Nguy hiểm (3-7), Hồi phục",
        "body": (
            "### 3 Giai đoạn diễn biến của Sốt xuất huyết\n\n"
            "1. **Giai đoạn sốt (Ngày 1–3):** Sốt cao đột ngột 39–40°C, đau đầu vùng trán, đau sau hốc mắt, nhức mỏi cơ khớp.\n"
            "2. **Giai đoạn nguy hiểm (Ngày 3–7):** Thân nhiệt có thể GIẢM bớt — nhiều người tưởng đã khỏi nhưng đây mới là lúc dễ tụt tiểu cầu, thoát huyết tương, xuất huyết.\n"
            "3. **Giai đoạn hồi phục (Ngày 7–10):** Hết sốt hẳn, thèm ăn lại, đi tiểu nhiều hơn, mạch huyết áp ổn định."
        ),
    },
    {
        "icon": "💊",
        "title": "Chăm sóc an toàn tại nhà",
        "short": "Dùng thuốc hạ sốt đúng & bù nước đủ",
        "body": (
            "### Hướng dẫn chăm sóc người bệnh nhẹ tại nhà\n\n"
            "- **Thuốc hạ sốt:** CHỈ dùng **Paracetamol** đơn chất (10–15 mg/kg/lần, cách 4–6 giờ). **TUYỆT ĐỐI KHÔNG** dùng Aspirin hay Ibuprofen.\n"
            "- **Bù nước liên tục:** Uống Oresol pha đúng tỷ lệ hướng dẫn, nước dừa, nước cam, súp loãng.\n"
            "- **Theo dõi mỗi ngày:** Tái khám xét nghiệm máu theo hẹn của bác sĩ."
        ),
    },
    {
        "icon": "🦟",
        "title": "Diệt lăng quăng hàng tuần",
        "short": "Xóa sạch nơi muỗi vằn đẻ trứng quanh nhà",
        "body": (
            "### Chiến dịch 10 phút mỗi cuối tuần\n\n"
            "- Chà rửa thành trong lu, vại, xô chậu chứa nước (trứng muỗi bám trên thành).\n"
            "- Thay nước bình bông, chén nước kê chân tủ, khay nước tủ lạnh.\n"
            "- Dọn dẹp vật phế thải đọng nước mưa ngoài sân thượng và quanh nhà."
        ),
    },
    {
        "icon": "🏥",
        "title": "Khi nào cần nhập viện",
        "short": "Nhận biết 6 dấu hiệu cảnh báo chuyển nặng",
        "body": (
            "### Đến bệnh viện NGAY khi có 1 trong 6 dấu hiệu:\n\n"
            "1. Vật vã, lừ đừ hoặc ngủ li bì.\n"
            "2. Đau bụng nhiều vùng gan hoặc đau khắp bụng.\n"
            "3. Nôn ói liên tục (≥ 3 lần trong 1 giờ).\n"
            "4. Chảy máu cam, chảy máu chân răng, nôn ra máu, tiêu phân đen.\n"
            "5. Tay chân lạnh, ẩm, da nổi vân tím.\n"
            "6. Trẻ em bỏ bú, bỏ ăn, tiểu ít trên 6 giờ."
        ),
    },
    {
        "icon": "💉",
        "title": "Vắc-xin & Phòng tái nhiễm",
        "short": "4 chủng virus Dengue & lưu ý khi mắc lại",
        "body": (
            "### Có thể mắc Sốt xuất huyết nhiều lần?\n\n"
            "- Virus Dengue có **4 tuýp huyết thanh (DEN-1, DEN-2, DEN-3, DEN-4)**.\n"
            "- Mắc 1 lần chỉ tạo miễn dịch bền với tuýp đó; khi mắc tuýp khác bệnh có thể nặng hơn.\n"
            "- Hãy trao đổi với bác sĩ tại cơ sở tiêm chủng/y tế dự phòng về tiêm ngừa phù hợp độ tuổi."
        ),
    },
]


@st.dialog("📖 Cẩm nang Sốt xuất huyết", width="large")
def _open_guide_modal(title: str, body: str, page_obj: Optional[dict] = None) -> None:
    if page_obj:
        ui.render_article(page_obj, toc=False)
    else:
        st.subheader(title)
        st.markdown(body)


def render_handbook_and_footer(handbook_container, footer_container) -> None:
    """Render Handbook emergency banner, 5 guide cards, 2x2 FAQ, and HCDC login footer bar."""
    pages = []
    try:
        pages = ui.load_pages() or []
    except Exception:
        pages = []

    with handbook_container:
        st.markdown('<div id="sec-cam-nang"></div>', unsafe_allow_html=True)
        kaf_layout.render_section_header(
            "4",
            "Cẩm nang phòng chống sốt xuất huyết",
            "Kiến thức ngắn gọn, dễ hiểu dành cho mọi gia đình.",
            anchor="sec-cam-nang-head",
        )

        st.markdown(
            """
            <div class="dw-emergency-banner">
              <div>
                <div style="font-size:20px;font-weight:800;color:#B91C1C;">🚨 Dấu hiệu nguy hiểm: Đi viện ngay!</div>
                <div style="font-size:16px;color:#7F1D1D;margin-top:4px;">
                  Đau bụng dữ dội · Nôn liên tục · Chảy máu cam/chân răng · Tay chân lạnh, li bì
                </div>
              </div>
              <a class="dw-call-115-btn" style="width:auto;min-width:190px;" href="tel:115">📞 Gọi cấp cứu 115</a>
            </div>
            """,
            unsafe_allow_html=True,
        )

        cols = st.columns(5, gap="small")
        for idx, g in enumerate(_CURATED_GUIDES):
            matched_page = pages[idx] if idx < len(pages) else None
            with cols[idx]:
                with st.container(border=True):
                    st.markdown(
                        f"<div style='font-size:28px;margin-bottom:4px;'>{g['icon']}</div>"
                        f"<div style='font-weight:800;font-size:17px;color:#0F172A;min-height:46px;'>{_esc(g['title'])}</div>"
                        f"<div style='font-size:14px;color:#475569;min-height:60px;margin-bottom:8px;'>{_esc(g['short'])}</div>",
                        unsafe_allow_html=True,
                    )
                    if st.button("Đọc bài →", key=f"btn_read_guide_{idx}", use_container_width=True):
                        _open_guide_modal(g["title"], g["body"], matched_page)

        st.markdown("#### ❓ Hỏi nhanh đáp gọn")
        fq1, fq2 = st.columns(2, gap="medium")
        faq_items = [
            ("Tôi hết sốt ở ngày thứ 4, có phải đã khỏi bệnh?", "Chưa hẳn! Ngày 3–7 khi hạ sốt chính là giai đoạn nguy hiểm dễ tụt tiểu cầu nhất. Cần tiếp tục theo dõi sát các dấu hiệu chảy máu và đau bụng."),
            ("Được uống thuốc giảm đau hạ sốt loại nào?", "Chỉ dùng Paracetamol đúng liều theo cân nặng. TUYỆT ĐỐI tránh Aspirin, Ibuprofen vì gây xuất huyết tiêu hóa nặng."),
            ("Muỗi truyền sốt xuất huyết đốt vào giờ nào?", "Muỗi vằn Aedes đốt mạnh vào ban ngày, đặc biệt sáng sớm và chiều tối. Cần ngủ màn cả ban ngày và mặc quần áo dài tay."),
            ("Nguồn thông tin y khoa được tham khảo từ đâu?", "Tài liệu đối chiếu từ Hướng dẫn Chẩn đoán & Điều trị của Bộ Y tế Việt Nam, WHO, WHO Việt Nam, HCDC TP.HCM và Vinmec."),
        ]
        for i, (q_txt, a_txt) in enumerate(faq_items):
            target_col = fq1 if i % 2 == 0 else fq2
            with target_col:
                with st.container(border=True):
                    st.markdown(f"**{q_txt}**\n\n{a_txt}")

    with footer_container:
        st.markdown("---")
        st.caption("© 2026 Hệ thống Giám sát & Dự báo Dịch Sốt xuất huyết TP.HCM.")
