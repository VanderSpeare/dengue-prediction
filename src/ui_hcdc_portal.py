"""
ui_hcdc_portal.py
================
Cổng Cán bộ Y tế HCDC (Desktop & Mobile responsive):
- Màn hình đăng nhập chia 2 cột (Hinh_2_11_5) với Hiện/Ẩn mật khẩu, Ghi nhớ, Khóa chống dò mật khẩu & Quay lại trang người dân
- Giao diện Quản lý phản ánh cộng đồng & Ổ dịch trọng điểm (Hinh_2_11_6): lọc, hành động hàng loạt, phân trang, bảng chi tiết & lịch sử
- Giao diện Dữ liệu, Nhập Excel/GeoJSON có kiểm tra trước khi nhập, Xuất file đa định dạng & 4 thẻ cài đặt nâng cao + Nhật ký hoạt động (Hinh_2_11_7)
"""
from __future__ import annotations

import datetime
import html
import io
import json
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

try:
    from . import geo_scope_service, hcdc_epidemic_updater, map_export_service, map_pins_service, paths
    from .booking.doctor_auth import (
        ALL_PERMISSIONS,
        DEFAULT_ROLE_PERMISSIONS,
        DoctorAuthService,
        PREDEFINED_DOCTORS,
        ROLE_ADMIN,
        ROLE_AREA_MANAGER,
        ROLE_DOCTOR,
        ROLE_LABELS,
        ROLE_WARD_MANAGER,
        get_role_label,
        has_permission,
        is_admin,
    )
    from .data_processor import load_and_process_new_data
except ImportError:
    import geo_scope_service
    import hcdc_epidemic_updater
    import map_export_service
    import map_pins_service
    import paths
    from booking.doctor_auth import (
        ALL_PERMISSIONS,
        DEFAULT_ROLE_PERMISSIONS,
        DoctorAuthService,
        PREDEFINED_DOCTORS,
        ROLE_ADMIN,
        ROLE_AREA_MANAGER,
        ROLE_DOCTOR,
        ROLE_LABELS,
        ROLE_WARD_MANAGER,
        get_role_label,
        has_permission,
        is_admin,
    )
    from data_processor import load_and_process_new_data


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


# =============================================================================
# 1. SPLIT-SCREEN OFFICER LOGIN (Hinh_2_11_5)
# =============================================================================
def render_hcdc_login_page(hcdc_container) -> None:
    """Render clean 2-column split login page for HCDC medical officers."""
    with hcdc_container:
        c_left, c_right = st.columns([1.15, 1.0], gap="large")

        with c_left:
            st.markdown(
                """
                <div class="hcdc-split-hero">
                  <div>
                    <span style="background:rgba(255,255,255,0.18);padding:6px 14px;border-radius:999px;font-size:14px;font-weight:700;">
                      🛡️ CỔNG NGHIỆP VỤ HCDC TP.HCM
                    </span>
                    <h2 style="font-size:2rem;font-weight:800;margin:18px 0 12px 0;line-height:1.25;">
                      Hệ thống Điều hành Phòng Chống Sốt Xuất Huyết
                    </h2>
                    <p style="font-size:17px;opacity:0.95;line-height:1.6;">
                      Không gian làm việc phân quyền cho Admin, Bác sĩ, Quản lý Khu vực &amp; Quản lý Phường/Xã:
                    </p>
                    <ul style="font-size:16px;line-height:1.8;padding-left:20px;">
                      <li><strong>Admin phân quyền &amp; cấp tài khoản</strong> Bác sĩ, Quản lý Khu vực theo ranh giới TP.HCM và Quản lý Phường/Xã.</li>
                      <li><strong>Quản lý &amp; lọc bình luận theo ranh giới</strong> địa chính TP.HCM / Quận / Phường an toàn.</li>
                      <li><strong>Tự động cập nhật diễn biến HCDC TP.HCM</strong> và duyệt 1 chạm vào số liệu chính thức.</li>
                      <li><strong>Nhập liệu Excel / GeoJSON &amp; Audit Log</strong> minh bạch toàn bộ quy trình.</li>
                    </ul>
                  </div>
                  <div style="font-size:14px;opacity:0.85;border-top:1px solid rgba(255,255,255,0.22);padding-top:14px;">
                    Lưu ý bảo mật: Phiên làm việc của cán bộ được ghi nhật ký truy cập.
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with c_right:
            with st.container(key="hcdc_login_card"):
                st.markdown("### 🔐 Đăng nhập Quản trị & Cán bộ HCDC")
                st.caption("Hỗ trợ tài khoản Admin, Bác sĩ, Quản lý Khu vực TP.HCM và Quản lý Phường/Xã.")

                locked_until = float(st.session_state.get("hcdc_locked_until", 0.0) or 0.0)
                now_ts = datetime.datetime.now().timestamp()
                if now_ts < locked_until:
                    rem_sec = int(locked_until - now_ts) + 1
                    st.warning(f"⏳ Tài khoản tạm khóa do nhập sai nhiều lần. Vui lòng thử lại sau **{rem_sec} giây**.")

                show_pw = st.checkbox("👁️ Hiện mật khẩu", key="hcdc_login_show_pw")
                with st.form("hcdc_split_login_form", clear_on_submit=False):
                    u_name = st.text_input("Tên đăng nhập công vụ", placeholder="Nhập tên đăng nhập...")
                    u_pass = st.text_input(
                        "Mật khẩu",
                        type="default" if show_pw else "password",
                        placeholder="Nhập mật khẩu...",
                    )
                    remember_me = st.checkbox("Ghi nhớ tên đăng nhập trên máy này", value=True)
                    btn_login = st.form_submit_button("🔓 Đăng nhập hệ thống HCDC", type="primary", use_container_width=True)

                    if btn_login:
                        if datetime.datetime.now().timestamp() < float(st.session_state.get("hcdc_locked_until", 0.0) or 0.0):
                            st.error("Hệ thống đang tạm khóa bảo mật. Vui lòng chờ hết thời gian khóa.")
                        else:
                            auth_svc = st.session_state.get("hcdc_auth_service") or DoctorAuthService()
                            st.session_state["hcdc_auth_service"] = auth_svc
                            try:
                                try:
                                    from .mongo_data_service import mongo_data_service as _mds
                                except ImportError:
                                    from mongo_data_service import mongo_data_service as _mds
                                _db_conn = _mds.db if getattr(_mds, "is_connected", False) else None
                            except Exception:
                                _db_conn = None
                            ok_login, token, profile, err_msg = auth_svc.authenticate_account_detailed(
                                u_name.strip(), u_pass, mongo_db=_db_conn
                            )
                            if ok_login and token and profile:
                                role_lbl = get_role_label(profile)
                                st.session_state["auth_token"] = token
                                st.session_state["hcdc_session_token"] = token
                                st.session_state["auth_doctor"] = profile
                                st.session_state["hcdc_doctor_profile"] = profile
                                st.session_state["auth_role"] = role_lbl
                                st.session_state["auth_role_code"] = profile.role
                                st.session_state["hcdc_failed_attempts"] = 0
                                st.session_state["hcdc_locked_until"] = 0.0
                                st.session_state["hcdc_remember_user"] = u_name.strip() if remember_me else ""
                                st.session_state["active_view"] = "hcdc_portal"
                                st.session_state["hcdc_active_page"] = "overview"
                                map_pins_service.log_audit_event(
                                    actor=profile.full_name,
                                    action=f"Đăng nhập cổng HCDC ({role_lbl})",
                                    target=profile.username,
                                )
                                st.rerun()
                            else:
                                fails = int(st.session_state.get("hcdc_failed_attempts", 0)) + 1
                                st.session_state["hcdc_failed_attempts"] = fails
                                if fails >= 5:
                                    st.session_state["hcdc_locked_until"] = datetime.datetime.now().timestamp() + 60.0
                                    map_pins_service.log_audit_event(
                                        actor=u_name.strip() or "Ẩn danh",
                                        action="Khóa đăng nhập tạm 60s (5 lần sai)",
                                        target="Cổng HCDC",
                                    )
                                st.warning(f"⚠️ {err_msg or 'Sai tên đăng nhập hoặc mật khẩu.'} (Lần thử {fails}/5)")

                if st.button("← Quay lại trang dành cho Người dân", key="hcdc_login_back_bottom", use_container_width=True):
                    st.session_state["active_view"] = "public"
                    st.rerun()


# =============================================================================
# 2. OFFICER PORTAL SUBPAGES (OVERVIEW / PINS & CLUSTERS / DATA / ACCOUNT)
# =============================================================================
def _doc_field(profile: Any, field: str, default: str = "") -> str:
    if isinstance(profile, dict):
        return str(profile.get(field) or default)
    return str(getattr(profile, field, None) or default)


def _get_mongo_db_conn():
    try:
        try:
            from .mongo_data_service import mongo_data_service as _mds
        except ImportError:
            from mongo_data_service import mongo_data_service as _mds
        return _mds.db if getattr(_mds, "is_connected", False) else None
    except Exception:
        return None


def _render_scope_banner(doctor_profile: Any) -> None:
    role_lbl = get_role_label(doctor_profile)
    scope_txt = geo_scope_service.format_scope_summary(doctor_profile)
    perms = _doc_list(doctor_profile, "permissions")
    st.markdown(
        f"""
        <div style="background:#F0FDFA;border:1.5px solid #99F6E4;border-radius:12px;
                    padding:10px 14px;margin-bottom:12px;display:flex;flex-wrap:wrap;
                    align-items:center;justify-content:space-between;gap:8px;">
          <div>
            <strong style="color:#0F5E59;">{_esc(role_lbl)}</strong>
            <span style="color:#334155;margin-left:10px;">📍 Phạm vi ranh giới: <strong>{_esc(scope_txt)}</strong></span>
          </div>
          <span style="background:#CCFBF1;color:#115E59;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;">
            {len(perms)} quyền được cấp
          </span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _doc_list(profile: Any, field: str) -> List[Any]:
    val = profile.get(field) if isinstance(profile, dict) else getattr(profile, field, None)
    return list(val) if isinstance(val, list) else []


def _scope_filter_clusters_df(clusters_df: Optional[pd.DataFrame], doctor_profile: Any) -> pd.DataFrame:
    if clusters_df is None or clusters_df.empty:
        return pd.DataFrame()
    if is_admin(doctor_profile) or _doc_field(doctor_profile, "scope_type", "city") in ("all", "city"):
        return clusters_df
    keep_idx = []
    for idx, row in clusters_df.iterrows():
        rec = {
            "lat": row.get("lat"),
            "lon": row.get("lon"),
            "province": row.get("province", "TP. Hồ Chí Minh"),
            "district": row.get("district", ""),
            "ward": row.get("ward", ""),
            "area_name": f"{row.get('ward', '')} {row.get('district', '')}".strip(),
        }
        if geo_scope_service.is_record_in_scope(rec, doctor_profile):
            keep_idx.append(idx)
    return clusters_df.loc[keep_idx].copy()


def render_hcdc_portal(
    hcdc_container,
    *,
    doctor_profile: Any,
    hcdc_page: str,
    clusters_df: pd.DataFrame,
    hist_df: pd.DataFrame,
    dist_pred_df: pd.DataFrame,
    district_df: Optional[pd.DataFrame] = None,
    ward_df: Optional[pd.DataFrame] = None,
    pred_df: Optional[pd.DataFrame] = None,
    gis_api: Optional[Dict[str, Any]] = None,
    hcdc_update_state: Optional[Dict[str, Any]] = None,
    on_official_cases_updated: Any = None,
) -> None:
    """Render full HCDC Officer / Admin workspace with RBAC & boundary scoping."""
    officer_name = _doc_field(doctor_profile, "full_name", "Cán bộ HCDC")
    all_pins = map_pins_service.load_pins()
    scoped_pins = geo_scope_service.filter_records_by_scope(all_pins, doctor_profile)
    scoped_clusters = _scope_filter_clusters_df(clusters_df, doctor_profile)
    cluster_actions = map_pins_service.load_cluster_actions()
    update_state = hcdc_update_state if isinstance(hcdc_update_state, dict) else hcdc_epidemic_updater.load_hcdc_update_state()

    with hcdc_container:
        if hcdc_page == "overview":
            _render_hcdc_overview(scoped_pins, scoped_clusters, cluster_actions, hist_df, officer_name, doctor_profile, update_state)
        elif hcdc_page == "pins":
            if not (has_permission(doctor_profile, "moderate_comments") or has_permission(doctor_profile, "manage_clusters")):
                st.warning("⛔ Tài khoản của bạn chưa được cấp quyền kiểm duyệt phản ánh & bình luận.")
                _render_hcdc_overview(scoped_pins, scoped_clusters, cluster_actions, hist_df, officer_name, doctor_profile, update_state)
            else:
                _render_hcdc_moderation_page(
                    scoped_pins,
                    scoped_clusters,
                    cluster_actions,
                    officer_name,
                    doctor_profile=doctor_profile,
                    ward_df=ward_df,
                    gis_api=gis_api,
                )
        elif hcdc_page == "hcdc_updates":
            _render_hcdc_updates_page(
                doctor_profile,
                officer_name,
                update_state=update_state,
                on_official_cases_updated=on_official_cases_updated,
            )
        elif hcdc_page == "admin_users":
            if not has_permission(doctor_profile, "manage_accounts"):
                st.error("⛔ Chỉ tài khoản Quản trị viên (Admin) mới có quyền truy cập trang Phân quyền & Cấp tài khoản.")
                _render_hcdc_overview(scoped_pins, scoped_clusters, cluster_actions, hist_df, officer_name, doctor_profile, update_state)
            else:
                _render_hcdc_admin_users_page(doctor_profile, ward_df=ward_df, gis_api=gis_api)
        elif hcdc_page == "data":
            if not has_permission(doctor_profile, "manage_data_export"):
                st.warning("⛔ Tài khoản của bạn chưa được cấp quyền Nhập/Xuất dữ liệu.")
                _render_hcdc_overview(scoped_pins, scoped_clusters, cluster_actions, hist_df, officer_name, doctor_profile, update_state)
            else:
                _render_hcdc_data_export_page(
                    scoped_pins,
                    hist_df,
                    dist_pred_df,
                    officer_name,
                    clusters_df=scoped_clusters,
                    district_df=district_df,
                    ward_df=ward_df,
                    pred_df=pred_df,
                    gis_api=gis_api,
                    cluster_actions=cluster_actions,
                    doctor_profile=doctor_profile,
                )
        else:
            _render_hcdc_account_page(doctor_profile)


def _render_hcdc_overview(
    pins: List[Dict[str, Any]],
    clusters_df: pd.DataFrame,
    cluster_actions: Dict[str, Any],
    hist_df: pd.DataFrame,
    officer_name: str,
    doctor_profile: Any = None,
    update_state: Optional[Dict[str, Any]] = None,
) -> None:
    st.markdown(f"## 📊 Tổng quan Điều hành HCDC — Xin chào, {officer_name}")
    if doctor_profile is not None:
        _render_scope_banner(doctor_profile)
    pending_n = sum(1 for p in pins if p.get("status") == "pending")
    spraying_n = sum(1 for p in pins if p.get("status") == "spraying")
    resolved_n = sum(1 for p in pins if p.get("status") == "resolved")
    cluster_n = len(clusters_df) if clusters_df is not None else 0
    total_replies = sum(len(p.get("replies") or []) for p in pins)

    st.markdown(
        f"""
        <div class="hcdc-stat-row">
          <div class="hcdc-stat-card"><div style="color:#92400E;font-weight:700;">⏳ Chờ xác minh (trong phạm vi)</div><div class="hcdc-stat-num">{pending_n}</div></div>
          <div class="hcdc-stat-card"><div style="color:#1E40AF;font-weight:700;">💬 Bình luận phản hồi</div><div class="hcdc-stat-num">{total_replies}</div></div>
          <div class="hcdc-stat-card"><div style="color:#0F5E59;font-weight:700;">🛡️ Đã xử lý an toàn</div><div class="hcdc-stat-num">{resolved_n}</div></div>
          <div class="hcdc-stat-card"><div style="color:#B91C1C;font-weight:700;">🔥 Điểm nóng dịch tễ</div><div class="hcdc-stat-num">{cluster_n}</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if isinstance(update_state, dict):
        brief = update_state.get("latest_brief") or {}
        pending_drafts_n = sum(1 for d in (update_state.get("pending_drafts") or []) if d.get("status") == "pending")
        st.info(
            f"📡 **Cập nhật HCDC TP.HCM:** {brief.get('alert_level', '🟡 Đang theo dõi')} · "
            f"Lần quét gần nhất: **{update_state.get('last_run_at') or 'Chưa quét'}**"
            + (f" · **{pending_drafts_n} bản nháp số liệu tuần mới chờ Admin duyệt**" if pending_drafts_n and is_admin(doctor_profile) else "")
        )

    q_cols = st.columns(4, gap="medium")
    with q_cols[0]:
        if st.button("📍 Phản ánh & Lọc bình luận →", key="ov_go_pins", type="primary", use_container_width=True):
            st.session_state["hcdc_active_page"] = "pins"
            st.rerun()
    with q_cols[1]:
        if st.button("📡 Diễn biến HCDC tự động →", key="ov_go_updates", use_container_width=True):
            st.session_state["hcdc_active_page"] = "hcdc_updates"
            st.rerun()
    with q_cols[2]:
        if has_permission(doctor_profile, "manage_accounts"):
            if st.button("👥 Phân quyền & Cấp tài khoản →", key="ov_go_admin_users", use_container_width=True):
                st.session_state["hcdc_active_page"] = "admin_users"
                st.rerun()
        elif has_permission(doctor_profile, "manage_data_export"):
            if st.button("📂 Dữ liệu & Báo cáo →", key="ov_go_data", use_container_width=True):
                st.session_state["hcdc_active_page"] = "data"
                st.rerun()
        else:
            if st.button("⚙️ Thông tin tài khoản →", key="ov_go_acc", use_container_width=True):
                st.session_state["hcdc_active_page"] = "account"
                st.rerun()
    with q_cols[3]:
        if st.button("🗺️ Quay lại trang Người dân", key="ov_go_public", use_container_width=True):
            st.session_state["active_view"] = "public"
            st.rerun()

    if has_permission(doctor_profile, "view_audit_logs"):
        st.markdown("### 📜 Nhật ký thao tác gần nhất")
        logs = map_pins_service.load_audit_logs(limit=10)
        if logs:
            st.dataframe(pd.DataFrame(logs), use_container_width=True, hide_index=True)
        else:
            st.info("Chưa có thao tác nào được ghi nhận trong phiên.")


def _render_hcdc_moderation_page(
    pins: List[Dict[str, Any]],
    clusters_df: pd.DataFrame,
    cluster_actions: Dict[str, Any],
    officer_name: str,
    *,
    doctor_profile: Any = None,
    ward_df: Optional[pd.DataFrame] = None,
    gis_api: Optional[Dict[str, Any]] = None,
) -> None:
    st.markdown("## 📍 Quản lý Phản ánh, Lọc Bình luận & Điều phối Ổ dịch")
    if doctor_profile is not None:
        _render_scope_banner(doctor_profile)
    tab_pins, tab_comments, tab_clusters = st.tabs([
        "📌 Phản ánh cộng đồng trên bản đồ",
        "💬 Quản lý & Lọc Bình luận",
        "🔥 Điều phối ổ dịch trọng điểm",
    ])

    with tab_pins:
        cnt_pending = sum(1 for p in pins if p.get("status") == "pending")
        cnt_active = sum(1 for p in pins if p.get("status") in ("verified", "spraying"))
        cnt_done = sum(1 for p in pins if p.get("status") == "resolved")
        cnt_spam = sum(1 for p in pins if p.get("status") == "spam" or p.get("hidden"))

        st.markdown(
            f"""
            <div class="hcdc-stat-row">
              <div class="hcdc-stat-card" style="background:#FFFBEB;"><div style="font-weight:700;color:#92400E;">⏳ Chờ xác minh</div><div class="hcdc-stat-num">{cnt_pending}</div></div>
              <div class="hcdc-stat-card" style="background:#EFF6FF;"><div style="font-weight:700;color:#1E40AF;">🚒 Đang xử lý / Phun</div><div class="hcdc-stat-num">{cnt_active}</div></div>
              <div class="hcdc-stat-card" style="background:#F0FDFA;"><div style="font-weight:700;color:#0F5E59;">🛡️ Đã xử lý an toàn</div><div class="hcdc-stat-num">{cnt_done}</div></div>
              <div class="hcdc-stat-card" style="background:#FEF2F2;"><div style="font-weight:700;color:#991B1B;">🚫 Nghi spam / Ẩn</div><div class="hcdc-stat-num">{cnt_spam}</div></div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Search + Filters
        f1, f2, f3 = st.columns([2.2, 1.4, 1.4], gap="small")
        with f1:
            q_search = st.text_input("🔎 Tìm theo địa điểm, nội dung hoặc tên người đăng", key="hcdc_pin_search")
        with f2:
            st_opts = ["Tất cả"] + list(map_pins_service.PIN_STATUS_OPTIONS.values())
            f_status = st.selectbox("Trạng thái", st_opts, key="hcdc_pin_filter_st")
        with f3:
            cats = sorted({str(p.get("category") or "Khác") for p in pins})
            f_cat = st.selectbox("Loại phản ánh", ["Tất cả"] + cats, key="hcdc_pin_filter_cat")

        filtered = list(pins)
        if q_search.strip():
            kw = q_search.strip().lower()
            filtered = [
                p for p in filtered
                if kw in str(p.get("area_name", "")).lower()
                or kw in str(p.get("comment", "")).lower()
                or kw in str(p.get("author", "")).lower()
            ]
        if f_status != "Tất cả":
            filtered = [p for p in filtered if p.get("status_label") == f_status]
        if f_cat != "Tất cả":
            filtered = [p for p in filtered if p.get("category") == f_cat]

        col_list, col_detail = st.columns([1.45, 1.0], gap="medium")

        with col_list:
            page_size = 6
            total_pages = max(1, (len(filtered) + page_size - 1) // page_size)
            curr_page = min(int(st.session_state.get("hcdc_pins_page", 1)), total_pages)
            start = (curr_page - 1) * page_size
            page_rows = filtered[start : start + page_size]

            # Bulk action toolbar
            selected_ids: List[str] = list(st.session_state.get("hcdc_bulk_selected_ids", []))
            valid_id_set = {str(p.get("id")) for p in filtered}
            selected_ids = [pid for pid in selected_ids if pid in valid_id_set]

            b1, b2, b3, b4 = st.columns(4, gap="small")
            with b1:
                if st.button("✅ Xác minh chọn", key="bulk_verify", use_container_width=True, disabled=not selected_ids):
                    n = map_pins_service.bulk_update_pins(selected_ids, status="verified", updated_by=officer_name)
                    st.toast(f"Đã xác minh {n} phản ánh.")
                    st.rerun()
            with b2:
                if st.button("🚒 Giao đội phun", key="bulk_spray", use_container_width=True, disabled=not selected_ids):
                    team_default = map_pins_service.DISPATCH_TEAMS[1] if len(map_pins_service.DISPATCH_TEAMS) > 1 else "Đội 1"
                    n = map_pins_service.bulk_update_pins(
                        selected_ids, status="spraying", assigned_team=team_default, updated_by=officer_name
                    )
                    st.toast(f"Đã giao đội cho {n} phản ánh.")
                    st.rerun()
            with b3:
                if st.button("🙈 Ẩn khỏi bản đồ", key="bulk_hide", use_container_width=True, disabled=not selected_ids):
                    n = map_pins_service.bulk_update_pins(selected_ids, hidden=True, updated_by=officer_name)
                    st.toast(f"Đã ẩn {n} phản ánh.")
                    st.rerun()
            with b4:
                if st.button("🗑️ Xóa spam", key="bulk_del", use_container_width=True, disabled=not selected_ids):
                    n = map_pins_service.bulk_update_pins(selected_ids, delete=True, updated_by=officer_name)
                    st.session_state["hcdc_bulk_selected_ids"] = []
                    st.toast(f"Đã xóa {n} phản ánh spam.")
                    st.rerun()

            if not page_rows:
                st.info("Không có phản ánh nào khớp điều kiện lọc.")
            else:
                new_selected = set(selected_ids)
                for row in page_rows:
                    pid = str(row.get("id", ""))
                    with st.container(border=True):
                        rc1, rc2, rc3 = st.columns([0.5, 3.3, 1.2], gap="small")
                        with rc1:
                            checked = st.checkbox(
                                "Chọn",
                                value=pid in new_selected,
                                key=f"chk_bulk_{pid}",
                                label_visibility="collapsed",
                            )
                            if checked:
                                new_selected.add(pid)
                            else:
                                new_selected.discard(pid)
                        with rc2:
                            hidden_tag = " · [ĐÃ ẨN]" if row.get("hidden") else ""
                            st.markdown(
                                f"**#{_esc(pid)} · {_esc(row.get('area_name') or 'Chưa rõ địa chỉ')}**{hidden_tag}\n\n"
                                f"{row.get('status_label')} | 👍 {int(row.get('upvotes') or 0)} | 💬 {len(row.get('replies') or [])}\n\n"
                                f"<span style='font-size:14px;color:#475569;'>{_esc(str(row.get('comment', ''))[:120])}</span>",
                                unsafe_allow_html=True,
                            )
                        with rc3:
                            if st.button("Xem chi tiết", key=f"btn_inspect_{pid}", use_container_width=True):
                                st.session_state["hcdc_active_pin_id"] = pid
                                st.rerun()
                st.session_state["hcdc_bulk_selected_ids"] = list(new_selected)

                pg1, pg2, pg3 = st.columns([1.2, 2.0, 1.2], gap="small")
                with pg1:
                    if st.button("◀ Trang trước", key="hcdc_pg_prev", disabled=curr_page <= 1, use_container_width=True):
                        st.session_state["hcdc_pins_page"] = curr_page - 1
                        st.rerun()
                with pg2:
                    st.markdown(f"<div style='text-align:center;padding-top:12px;font-weight:700;'>Trang {curr_page} / {total_pages} ({len(filtered)} mục)</div>", unsafe_allow_html=True)
                with pg3:
                    if st.button("Trang sau ▶", key="hcdc_pg_next", disabled=curr_page >= total_pages, use_container_width=True):
                        st.session_state["hcdc_pins_page"] = curr_page + 1
                        st.rerun()

        with col_detail:
            with st.container(border=True):
                active_pid = st.session_state.get("hcdc_active_pin_id")
                target_pin = next((p for p in pins if p.get("id") == active_pid), None) or (filtered[0] if filtered else None)
                if not target_pin:
                    st.info("Chọn một phản ánh bên trái để kiểm tra chi tiết & điều phối.")
                else:
                    tpid = str(target_pin.get("id"))
                    st.markdown(f"### 📋 Chi tiết phản ánh #{tpid}")
                    st.markdown(
                        f"- **Người gửi:** {target_pin.get('author')}\n"
                        f"- **Khu vực:** {target_pin.get('area_name') or 'N/A'}\n"
                        f"- **Tọa độ GPS:** `{target_pin.get('lat')}, {target_pin.get('lon')}`\n"
                        f"- **Thời gian:** {target_pin.get('created_at')}\n"
                        f"- **Nội dung:** {target_pin.get('comment')}"
                    )
                    if target_pin.get("image_b64"):
                        st.image(target_pin["image_b64"], caption="Ảnh đính kèm từ người dân", use_container_width=True)

                    status_keys = list(map_pins_service.PIN_STATUS_OPTIONS.keys())
                    status_labels = list(map_pins_service.PIN_STATUS_OPTIONS.values())
                    cur_idx = status_keys.index(target_pin.get("status")) if target_pin.get("status") in status_keys else 0
                    new_st_lbl = st.selectbox("Trạng thái xử lý", status_labels, index=cur_idx, key=f"det_st_{tpid}")
                    new_st_code = status_keys[status_labels.index(new_st_lbl)]

                    teams = list(map_pins_service.DISPATCH_TEAMS)
                    cur_t = target_pin.get("assigned_team") or teams[0]
                    t_idx = teams.index(cur_t) if cur_t in teams else 0
                    new_team = st.selectbox("Điều phối đội phản ứng nhanh", teams, index=t_idx, key=f"det_tm_{tpid}")
                    new_note = st.text_area("Ghi chú thực địa của cán bộ", value=target_pin.get("action_note", ""), key=f"det_nt_{tpid}")

                    if st.button("💾 Lưu & Cập nhật bản đồ", key=f"det_save_{tpid}", type="primary", use_container_width=True):
                        map_pins_service.update_pin_status(
                            tpid,
                            status=new_st_code,
                            verified_by=officer_name,
                            assigned_team=new_team,
                            action_note=new_note,
                        )
                        st.success("Đã cập nhật trạng thái lên bản đồ & ghi nhật ký!")
                        st.rerun()

                    with st.expander("🕒 Lịch sử xử lý của điểm này", expanded=False):
                        hist = list(target_pin.get("history") or [])
                        if not hist:
                            st.caption("Chưa có lịch sử cập nhật chi tiết.")
                        else:
                            for h in reversed(hist):
                                st.markdown(f"- **{h.get('at')}** ({h.get('actor')}): {h.get('action')}")

    with tab_comments:
        _render_comments_filter_tab(
            pins=pins,
            officer_name=officer_name,
            doctor_profile=doctor_profile,
            ward_df=ward_df,
            gis_api=gis_api,
        )

    with tab_clusters:
        st.markdown("### 🔥 Điều phối Ổ dịch trọng điểm (Tuyến phố / Khu vực)")
        if clusters_df is None or clusters_df.empty:
            st.info("Chưa tải được dữ liệu cụm ổ dịch trọng điểm.")
            return

        area_col = next((c for c in ["street_name", "ten_duong", "area_name", "district", "quan_huyen"] if c in clusters_df.columns), clusters_df.columns[0])
        for idx, row in clusters_df.head(15).iterrows():
            cid = str(row.get("cluster_id") or row.get("id") or f"CL_{idx}")
            cname = str(row.get(area_col, cid))
            existing = cluster_actions.get(cid, {})
            with st.expander(f"🔥 {cname} — {existing.get('status_label', '⏳ Theo dõi HCDC')}", expanded=False):
                st_keys = list(map_pins_service.PIN_STATUS_OPTIONS.keys())
                st_lbls = list(map_pins_service.PIN_STATUS_OPTIONS.values())
                c_idx = st_keys.index(existing.get("status")) if existing.get("status") in st_keys else 0
                c_st_lbl = st.selectbox("Trạng thái ổ dịch", st_lbls, index=c_idx, key=f"cl_st_{cid}_{idx}")
                c_st_code = st_keys[st_lbls.index(c_st_lbl)]
                teams = list(map_pins_service.DISPATCH_TEAMS)
                t_idx = teams.index(existing.get("assigned_team")) if existing.get("assigned_team") in teams else 0
                c_team = st.selectbox("Đội điều phối", teams, index=t_idx, key=f"cl_tm_{cid}_{idx}")
                c_note = st.text_input("Ghi chú chiến dịch", value=existing.get("action_note", ""), key=f"cl_nt_{cid}_{idx}")
                if st.button("Lưu điều phối ổ dịch", key=f"cl_sv_{cid}_{idx}", type="primary"):
                    map_pins_service.update_cluster_action(
                        cluster_id=cid,
                        cluster_name=cname,
                        status=c_st_code,
                        assigned_team=c_team,
                        action_note=c_note,
                        updated_by=officer_name,
                    )
                    map_pins_service.log_audit_event(officer_name, f"Điều phối ổ dịch: {st_lbls[c_idx]} -> {c_st_lbl}", cname)
                    st.success(f"Đã cập nhật ổ dịch {cname}!")
                    st.rerun()


def _render_comments_filter_tab(
    *,
    pins: List[Dict[str, Any]],
    officer_name: str,
    doctor_profile: Any,
    ward_df: Optional[pd.DataFrame],
    gis_api: Optional[Dict[str, Any]],
) -> None:
    """Tab Quản lý & Lọc Bình luận đa tiêu chí theo ranh giới TP.HCM / Quận / Phường."""
    districts_gj = _safe_call_gis(gis_api, "load_hcmc_dist_gj")
    wards_gj = _safe_call_gis(gis_api, "load_hcmc_ward_gj")
    catalog = geo_scope_service.get_hcmc_admin_catalog(
        districts_gj=districts_gj, wards_gj=wards_gj, ward_df=ward_df
    )

    all_comments = map_pins_service.flatten_all_comments(pins)
    scoped_comments = (
        geo_scope_service.filter_records_by_scope(all_comments, doctor_profile)
        if doctor_profile is not None
        else all_comments
    )

    cnt_total = len(scoped_comments)
    cnt_pins = sum(1 for c in scoped_comments if c.get("comment_type") == "pin")
    cnt_reps = sum(1 for c in scoped_comments if c.get("comment_type") == "reply")
    cnt_flag = sum(1 for c in scoped_comments if c.get("is_flagged") or c.get("hidden") or c.get("status") == "spam")

    st.markdown(
        f"""
        <div class="hcdc-stat-row">
          <div class="hcdc-stat-card"><div style="font-weight:700;color:#0F5E59;">💬 Tổng bình luận</div><div class="hcdc-stat-num">{cnt_total}</div></div>
          <div class="hcdc-stat-card"><div style="font-weight:700;color:#1E40AF;">📌 Bài phản ánh gốc</div><div class="hcdc-stat-num">{cnt_pins}</div></div>
          <div class="hcdc-stat-card"><div style="font-weight:700;color:#475569;">↩️ Bình luận trả lời</div><div class="hcdc-stat-num">{cnt_reps}</div></div>
          <div class="hcdc-stat-card" style="background:#FEF2F2;"><div style="font-weight:700;color:#991B1B;">🚩 Nghi spam / Đã ẩn</div><div class="hcdc-stat-num">{cnt_flag}</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Restrict district/ward dropdown choices to account scope
    account_admin = is_admin(doctor_profile)
    scope_type = _doc_field(doctor_profile, "scope_type", "city")
    allowed_dists = sorted(geo_scope_service.expand_account_managed_districts(doctor_profile))
    if account_admin or scope_type in ("all", "city") or not allowed_dists:
        dist_options = ["Tất cả"] + sorted(
            set(catalog["districts"]) | {str(c.get("district")) for c in scoped_comments if c.get("district")}
        )
    else:
        dist_options = ["Tất cả"] + allowed_dists

    cf1, cf2, cf3, cf4 = st.columns([2.0, 1.4, 1.4, 1.4], gap="small")
    with cf1:
        kw = st.text_input("🔎 Từ khóa (nội dung, người đăng, địa chỉ)", key="cmt_flt_kw")
    with cf2:
        if account_admin:
            bnd_label = st.selectbox(
                "Ranh giới TP.HCM",
                ["Tất cả", "Trong ranh giới TP.HCM", "Ngoài ranh giới TP.HCM"],
                key="cmt_flt_bnd",
            )
            bnd_code = "in_hcmc" if "Trong" in bnd_label else ("out_hcmc" if "Ngoài" in bnd_label else "all")
        else:
            st.text_input("Ranh giới khóa theo quyền", value=geo_scope_service.format_scope_summary(doctor_profile), disabled=True)
            bnd_code = "all"
    with cf3:
        sel_dist = st.selectbox("Quận / Huyện", dist_options, key="cmt_flt_dist")
    with cf4:
        ward_pool = set()
        if sel_dist != "Tất cả":
            ward_pool.update(catalog["wards_by_district"].get(sel_dist, []))
            ward_pool.update(str(c.get("ward")) for c in scoped_comments if geo_scope_service.normalize_district(c.get("district", "")) == sel_dist and c.get("ward"))
        else:
            ward_pool.update(str(c.get("ward")) for c in scoped_comments if c.get("ward"))
        if scope_type == "ward":
            allowed_w = geo_scope_service.expand_account_managed_wards(doctor_profile)
            ward_pool = {w for w in ward_pool if any(wk == geo_scope_service.normalize_ward_key(w) for _d, wk in allowed_w)}
        sel_ward = st.selectbox("Phường / Xã", ["Tất cả"] + sorted(ward_pool), key="cmt_flt_ward")

    cf5, cf6, cf7, cf8, cf9 = st.columns([1.3, 1.3, 1.2, 1.2, 1.4], gap="small")
    with cf5:
        c_type = st.selectbox("Loại", ["Tất cả", "Bài phản ánh gốc", "Bình luận trả lời"], key="cmt_flt_type")
    with cf6:
        c_status = st.selectbox(
            "Trạng thái",
            ["Tất cả", "Hiển thị / Bình thường", "Chờ xác minh", "Đã xác minh", "Nghi spam", "Đã ẩn"],
            key="cmt_flt_st",
        )
    with cf7:
        c_src = st.selectbox("Nguồn đăng", ["Tất cả", "Người dân", "Cán bộ / Bác sĩ"], key="cmt_flt_src")
    with cf8:
        c_time = st.selectbox("Thời gian", ["Tất cả", "24 giờ qua", "7 ngày qua", "30 ngày qua"], key="cmt_flt_time")
        days_win = 1 if "24" in c_time else (7 if "7" in c_time else (30 if "30" in c_time else None))
    with cf9:
        st.markdown("<div style='height:26px'></div>", unsafe_allow_html=True)
        only_flagged = st.checkbox("🚩 Chỉ hiện nghi spam", key="cmt_flt_flag")

    filtered = map_pins_service.filter_comments(
        scoped_comments,
        account_profile=doctor_profile,
        boundary_filter=bnd_code,
        district_filter=sel_dist,
        ward_filter=sel_ward,
        status_filter=c_status,
        source_filter=c_src,
        comment_type_filter=c_type,
        keyword=kw,
        only_flagged=only_flagged,
        days_window=days_win,
    )

    # Bulk toolbar
    selected_keys: List[str] = [k for k in st.session_state.get("cmt_bulk_keys", []) if k in {x["item_key"] for x in filtered}]

    def _apply_bulk(mode: str) -> None:
        pin_ids = [k.split("::", 1)[1] for k in selected_keys if k.startswith("pin::")]
        rep_targets = [
            (k.split("::", 2)[1], k.split("::", 2)[2])
            for k in selected_keys
            if k.startswith("reply::") and len(k.split("::")) == 3
        ]
        n = 0
        if mode == "hide":
            if pin_ids:
                n += map_pins_service.bulk_update_pins(pin_ids, hidden=True, updated_by=officer_name)
            if rep_targets:
                n += map_pins_service.bulk_moderate_replies(rep_targets, hidden=True, actor=officer_name)
        elif mode == "show":
            if pin_ids:
                n += map_pins_service.bulk_update_pins(pin_ids, hidden=False, status="verified", updated_by=officer_name)
            if rep_targets:
                n += map_pins_service.bulk_moderate_replies(rep_targets, hidden=False, status="visible", actor=officer_name)
        elif mode == "spam":
            if pin_ids:
                n += map_pins_service.bulk_update_pins(pin_ids, status="spam", hidden=True, updated_by=officer_name)
            if rep_targets:
                n += map_pins_service.bulk_moderate_replies(rep_targets, status="spam", hidden=True, actor=officer_name)
        elif mode == "delete":
            if pin_ids:
                n += map_pins_service.bulk_update_pins(pin_ids, delete=True, updated_by=officer_name)
            if rep_targets:
                n += map_pins_service.bulk_moderate_replies(rep_targets, delete=True, actor=officer_name)
            st.session_state["cmt_bulk_keys"] = []
        st.toast(f"Đã xử lý {n} mục bình luận.")
        st.rerun()

    bk1, bk2, bk3, bk4, bk5 = st.columns([1.2, 1.2, 1.3, 1.2, 1.6], gap="small")
    with bk1:
        if st.button("🙈 Ẩn đã chọn", key="cmt_bk_hide", disabled=not selected_keys, use_container_width=True):
            _apply_bulk("hide")
    with bk2:
        if st.button("👁️ Hiện/Duyệt", key="cmt_bk_show", disabled=not selected_keys, use_container_width=True):
            _apply_bulk("show")
    with bk3:
        if st.button("🚫 Gắn Spam", key="cmt_bk_spam", disabled=not selected_keys, use_container_width=True):
            _apply_bulk("spam")
    with bk4:
        if st.button("🗑️ Xóa chọn", key="cmt_bk_del", disabled=not selected_keys, use_container_width=True):
            _apply_bulk("delete")
    with bk5:
        st.caption(f"Khớp bộ lọc: **{len(filtered)}** bình luận · Đang chọn: **{len(selected_keys)}**")

    if not filtered:
        st.info("Không có bình luận nào phù hợp bộ lọc trong phạm vi địa bàn của bạn.")
        return

    page_size = 10
    total_pages = max(1, (len(filtered) + page_size - 1) // page_size)
    cur_pg = min(int(st.session_state.get("cmt_mod_page", 1)), total_pages)
    slice_rows = filtered[(cur_pg - 1) * page_size : cur_pg * page_size]

    new_sel = set(selected_keys)
    can_reply = has_permission(doctor_profile, "post_official_reply")
    role_badge = get_role_label(doctor_profile) if doctor_profile else "🛡️ Cán bộ HCDC"

    for c in slice_rows:
        ckey = c["item_key"]
        is_pin = c["comment_type"] == "pin"
        pid = c["pin_id"]
        rid = c["reply_id"]
        with st.container(border=True):
            r1, r2, r3 = st.columns([0.4, 3.8, 1.8], gap="small")
            with r1:
                chk = st.checkbox("Chọn", value=ckey in new_sel, key=f"chk_cmt_{ckey}", label_visibility="collapsed")
                if chk:
                    new_sel.add(ckey)
                else:
                    new_sel.discard(ckey)
            with r2:
                kind_lbl = "📌 Phản ánh gốc" if is_pin else f"💬 Trả lời (của #{pid})"
                bnd_pill = (
                    "<span style='background:#DCFCE7;color:#166534;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:700;'>Trong TP.HCM</span>"
                    if c.get("within_hcmc_boundary")
                    else "<span style='background:#FEE2E2;color:#991B1B;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:700;'>Ngoài TP.HCM</span>"
                )
                loc_str = " · ".join(x for x in [c.get("ward"), c.get("district")] if x) or c.get("area_name") or "Chưa rõ khu vực"
                role_str = f" · <strong>{_esc(c['author_role'])}</strong>" if c.get("author_role") else ""
                flag_html = (
                    f"<div style='color:#B91C1C;font-size:12px;font-weight:700;margin-top:3px;'>🚩 {_esc(c.get('flag_reason'))}</div>"
                    if c.get("is_flagged")
                    else ""
                )
                hidden_html = " <span style='color:#991B1B;font-weight:700;'>[ĐÃ ẨN]</span>" if c.get("hidden") else ""
                st.markdown(
                    f"<div style='font-size:13px;color:#475569;'>"
                    f"<strong>{kind_lbl}</strong> · {_esc(c['author'])}{role_str} · 🕒 {_esc(c['created_at'])} · {bnd_pill}{hidden_html}"
                    f"</div>"
                    f"<div style='font-size:13px;color:#0F766E;font-weight:600;margin-top:2px;'>📍 {_esc(loc_str)} | {_esc(c['status_label'])} | 👍 {c['upvotes']} 👎 {c['downvotes']}</div>"
                    f"<div style='margin-top:5px;font-size:15px;color:#0F172A;'>{_esc(c['content'])}</div>"
                    f"{flag_html}",
                    unsafe_allow_html=True,
                )
            with r3:
                ac1, ac2 = st.columns(2, gap="small")
                with ac1:
                    if st.button("✅ Duyệt", key=f"cmt_ok_{ckey}", use_container_width=True):
                        if is_pin:
                            map_pins_service.bulk_update_pins([pid], status="verified", hidden=False, updated_by=officer_name)
                        else:
                            map_pins_service.moderate_pin_reply(pid, rid, hidden=False, status="visible", actor=officer_name)
                        st.rerun()
                with ac2:
                    if c.get("hidden"):
                        if st.button("👁️ Hiện", key=f"cmt_unhide_{ckey}", use_container_width=True):
                            if is_pin:
                                map_pins_service.bulk_update_pins([pid], hidden=False, updated_by=officer_name)
                            else:
                                map_pins_service.moderate_pin_reply(pid, rid, hidden=False, actor=officer_name)
                            st.rerun()
                    else:
                        if st.button("🙈 Ẩn", key=f"cmt_hide_{ckey}", use_container_width=True):
                            if is_pin:
                                map_pins_service.bulk_update_pins([pid], hidden=True, updated_by=officer_name)
                            else:
                                map_pins_service.moderate_pin_reply(pid, rid, hidden=True, actor=officer_name)
                            st.rerun()
                ac3, ac4 = st.columns(2, gap="small")
                with ac3:
                    if st.button("🚫 Spam", key=f"cmt_sp_{ckey}", use_container_width=True):
                        if is_pin:
                            map_pins_service.bulk_update_pins([pid], status="spam", hidden=True, updated_by=officer_name)
                        else:
                            map_pins_service.moderate_pin_reply(pid, rid, status="spam", hidden=True, actor=officer_name)
                        st.rerun()
                with ac4:
                    if st.button("🗑️ Xóa", key=f"cmt_dl_{ckey}", use_container_width=True):
                        if is_pin:
                            map_pins_service.bulk_update_pins([pid], delete=True, updated_by=officer_name)
                        else:
                            map_pins_service.moderate_pin_reply(pid, rid, delete=True, actor=officer_name)
                        st.rerun()

            if is_pin and can_reply:
                with st.expander(f"💬 Trả lời chính thức phản ánh #{pid}", expanded=False):
                    with st.form(f"cmt_off_reply_{pid}", clear_on_submit=True):
                        rep_msg = st.text_input("Nội dung phản hồi chính thức", key=f"cmt_off_txt_{pid}")
                        if st.form_submit_button("Gửi phản hồi gắn huy hiệu", type="primary"):
                            if (rep_msg or "").strip():
                                map_pins_service.add_pin_reply(
                                    pid,
                                    author=officer_name,
                                    content=rep_msg,
                                    is_hcdc=True,
                                    author_role=role_badge,
                                )
                                map_pins_service.log_audit_event(officer_name, f"Phản hồi chính thức ({role_badge})", f"Phản ánh #{pid}")
                                st.success("Đã gửi phản hồi chính thức!")
                                st.rerun()

    st.session_state["cmt_bulk_keys"] = list(new_sel)
    pg1, pg2, pg3 = st.columns([1.2, 2.0, 1.2], gap="small")
    with pg1:
        if st.button("◀ Trang trước", key="cmt_pg_prev", disabled=cur_pg <= 1, use_container_width=True):
            st.session_state["cmt_mod_page"] = cur_pg - 1
            st.rerun()
    with pg2:
        st.markdown(f"<div style='text-align:center;padding-top:10px;font-weight:700;'>Trang {cur_pg} / {total_pages}</div>", unsafe_allow_html=True)
    with pg3:
        if st.button("Trang sau ▶", key="cmt_pg_next", disabled=cur_pg >= total_pages, use_container_width=True):
            st.session_state["cmt_mod_page"] = cur_pg + 1
            st.rerun()


def _render_hcdc_admin_users_page(
    doctor_profile: Any,
    *,
    ward_df: Optional[pd.DataFrame] = None,
    gis_api: Optional[Dict[str, Any]] = None,
) -> None:
    """Trang Quản trị Tài khoản & Phân quyền RBAC (chỉ Admin)."""
    st.markdown("## 👥 Quản trị Tài khoản & Phân quyền (Admin HCDC)")
    _render_scope_banner(doctor_profile)

    auth_svc = st.session_state.get("hcdc_auth_service") or DoctorAuthService()
    st.session_state["hcdc_auth_service"] = auth_svc
    db_conn = _get_mongo_db_conn()
    admin_name = _doc_field(doctor_profile, "full_name", "Admin HCDC")

    districts_gj = _safe_call_gis(gis_api, "load_hcmc_dist_gj")
    wards_gj = _safe_call_gis(gis_api, "load_hcmc_ward_gj")
    catalog = geo_scope_service.get_hcmc_admin_catalog(
        districts_gj=districts_gj, wards_gj=wards_gj, ward_df=ward_df
    )
    all_districts = catalog["districts"]
    wards_by_dist = catalog["wards_by_district"]
    zone_names = list(catalog["zones"].keys())

    tab_list, tab_create = st.tabs(["📋 Danh sách & Chỉnh sửa Tài khoản", "➕ Cấp Tài khoản Mới"])

    with tab_list:
        accounts = auth_svc.list_accounts(mongo_db=db_conn, include_inactive=True)
        fc1, fc2 = st.columns([2, 1.5], gap="small")
        with fc1:
            role_opts = ["Tất cả"] + list(ROLE_LABELS.values())
            f_role = st.selectbox("Lọc theo vai trò", role_opts, key="adm_flt_role")
        with fc2:
            f_act = st.selectbox("Trạng thái", ["Tất cả", "Đang hoạt động", "Đã khóa"], key="adm_flt_act")

        filtered_acc = []
        for a in accounts:
            if f_role != "Tất cả" and ROLE_LABELS.get(a.role) != f_role:
                continue
            if f_act == "Đang hoạt động" and not a.is_active:
                continue
            if f_act == "Đã khóa" and a.is_active:
                continue
            filtered_acc.append(a)

        rows = [
            {
                "Tài khoản": a.username,
                "Họ tên": a.full_name,
                "Vai trò": ROLE_LABELS.get(a.role, a.role),
                "Phạm vi ranh giới": geo_scope_service.format_scope_summary(a),
                "Số quyền": len(a.permissions),
                "Trạng thái": "🟢 Hoạt động" if a.is_active else "🔴 Đã khóa",
            }
            for a in filtered_acc
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        if accounts:
            st.markdown("### ✏️ Chỉnh sửa / Phân quyền / Khóa / Xóa Tài khoản")
            sel_uname = st.selectbox(
                "Chọn tài khoản cần thao tác",
                [a.username for a in accounts],
                format_func=lambda u: next((f"{a.username} — {a.full_name} ({ROLE_LABELS.get(a.role, a.role)})" for a in accounts if a.username == u), u),
                key="adm_edit_sel",
            )
            target = next(a for a in accounts if a.username == sel_uname)

            with st.container(border=True):
                e_role_keys = list(ROLE_LABELS.keys())
                e_role_idx = e_role_keys.index(target.role) if target.role in e_role_keys else 1
                new_role_lbl = st.selectbox(
                    "Vai trò",
                    list(ROLE_LABELS.values()),
                    index=e_role_idx,
                    key=f"adm_e_role_{sel_uname}",
                )
                new_role = e_role_keys[list(ROLE_LABELS.values()).index(new_role_lbl)]

                e_name = st.text_input("Họ và tên", value=target.full_name, key=f"adm_e_name_{sel_uname}")
                ec1, ec2 = st.columns(2, gap="small")
                with ec1:
                    e_hosp = st.text_input("Đơn vị / Trạm Y tế", value=target.hospital, key=f"adm_e_hosp_{sel_uname}")
                    e_spec = st.text_input("Chuyên môn", value=target.specialty, key=f"adm_e_spec_{sel_uname}")
                with ec2:
                    e_phone = st.text_input("Số điện thoại", value=target.phone, key=f"adm_e_phone_{sel_uname}")
                    e_active = st.checkbox("Tài khoản đang hoạt động (bỏ chọn để tạm khóa)", value=target.is_active, key=f"adm_e_act_{sel_uname}")

                # Scope editor based on selected role
                e_scope_type = target.scope_type
                e_zone = target.managed_zone
                e_dists = list(target.managed_districts)
                e_wards = list(target.managed_wards)

                if new_role == ROLE_ADMIN:
                    e_scope_type = "all"
                    e_zone, e_dists, e_wards = "", [], []
                    st.info("Tài khoản Admin có toàn quyền trên toàn hệ thống.")
                elif new_role == ROLE_AREA_MANAGER:
                    mode_opts = ["Toàn ranh giới TP.HCM", "Theo Cụm Khu vực định sẵn", "Chọn Quận/Huyện cụ thể"]
                    cur_mode_idx = 0 if target.scope_type == "city" else (1 if target.managed_zone in zone_names[1:] else 2)
                    area_mode = st.radio("Hình thức quản lý khu vực", mode_opts, index=cur_mode_idx, horizontal=True, key=f"adm_e_am_{sel_uname}")
                    if area_mode == "Toàn ranh giới TP.HCM":
                        e_scope_type, e_zone, e_dists, e_wards = "city", geo_scope_service.CITY_WIDE_ZONE_LABEL, [], []
                    elif area_mode == "Theo Cụm Khu vực định sẵn":
                        z_pool = [z for z in zone_names if z != geo_scope_service.CITY_WIDE_ZONE_LABEL]
                        z_idx = z_pool.index(target.managed_zone) if target.managed_zone in z_pool else 0
                        e_zone = st.selectbox("Chọn Cụm Khu vực TP.HCM", z_pool, index=z_idx, key=f"adm_e_zn_{sel_uname}")
                        e_dists = list(catalog["zones"].get(e_zone, []))
                        e_scope_type, e_wards = "area", []
                    else:
                        e_scope_type, e_zone, e_wards = "area", "", []
                        e_dists = st.multiselect("Chọn các Quận/Huyện phụ trách", all_districts, default=[d for d in target.managed_districts if d in all_districts], key=f"adm_e_ds_{sel_uname}")
                elif new_role == ROLE_WARD_MANAGER:
                    e_scope_type, e_zone = "ward", ""
                    cur_wdists = sorted({w.get("district", "") for w in target.managed_wards if w.get("district")} | set(target.managed_districts))
                    sel_wdists = st.multiselect("Chọn Quận/Huyện chứa Phường phụ trách", all_districts, default=[d for d in cur_wdists if d in all_districts], key=f"adm_e_wds_{sel_uname}")
                    ward_choices = []
                    for d in sel_wdists:
                        for w in wards_by_dist.get(d, []):
                            ward_choices.append(f"{w} | {d}")
                    cur_wlabels = [f"{w.get('ward')} | {w.get('district')}" for w in target.managed_wards if f"{w.get('ward')} | {w.get('district')}" in ward_choices]
                    sel_wlabels = st.multiselect("Chọn các Phường/Xã phụ trách", sorted(set(ward_choices)), default=cur_wlabels, key=f"adm_e_wl_{sel_uname}")
                    e_wards = [{"ward": lbl.split(" | ", 1)[0], "district": lbl.split(" | ", 1)[1]} for lbl in sel_wlabels if " | " in lbl]
                    e_dists = sel_wdists
                else:
                    e_scope_type = "city"
                    opt_dists = st.multiselect("Giới hạn Quận/Huyện (để trống = Toàn TP.HCM)", all_districts, default=[d for d in target.managed_districts if d in all_districts], key=f"adm_e_dd_{sel_uname}")
                    if opt_dists:
                        e_scope_type, e_dists, e_zone = "area", opt_dists, ""
                    else:
                        e_scope_type, e_dists, e_zone = "city", [], geo_scope_service.CITY_WIDE_ZONE_LABEL

                # Permissions multiselect
                perm_keys = list(ALL_PERMISSIONS.keys())
                cur_perms = list(ALL_PERMISSIONS.keys()) if new_role == ROLE_ADMIN else [p for p in target.permissions if p in perm_keys]
                new_perms = st.multiselect(
                    "Quyền chi tiết",
                    perm_keys,
                    default=cur_perms,
                    format_func=lambda k: ALL_PERMISSIONS[k],
                    disabled=(new_role == ROLE_ADMIN),
                    key=f"adm_e_pr_{sel_uname}",
                )

                sb1, sb2 = st.columns([2, 1], gap="small")
                with sb1:
                    if st.button("💾 Lưu thay đổi phân quyền", key=f"adm_save_{sel_uname}", type="primary", use_container_width=True):
                        try:
                            auth_svc.update_account(
                                doctor_profile,
                                sel_uname,
                                {
                                    "full_name": e_name,
                                    "hospital": e_hosp,
                                    "specialty": e_spec,
                                    "phone": e_phone,
                                    "role": new_role,
                                    "is_active": e_active,
                                    "scope_type": e_scope_type,
                                    "managed_zone": e_zone,
                                    "managed_districts": e_dists,
                                    "managed_wards": e_wards,
                                    "permissions": new_perms,
                                },
                                mongo_db=db_conn,
                            )
                            map_pins_service.log_audit_event(admin_name, f"Cập nhật phân quyền tài khoản ({ROLE_LABELS.get(new_role)})", sel_uname)
                            st.success(f"Đã cập nhật tài khoản `{sel_uname}`!")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

                with st.expander("🔑 Đặt lại mật khẩu / 🗑️ Xóa tài khoản", expanded=False):
                    rp1, rp2 = st.columns([3, 1.5], gap="small")
                    with rp1:
                        rst_pw = st.text_input("Mật khẩu mới (tối thiểu 6 ký tự)", type="password", key=f"adm_rst_{sel_uname}")
                    with rp2:
                        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                        if st.button("Đặt lại mật khẩu", key=f"adm_rst_btn_{sel_uname}", use_container_width=True):
                            try:
                                auth_svc.reset_password(doctor_profile, sel_uname, rst_pw, mongo_db=db_conn)
                                map_pins_service.log_audit_event(admin_name, "Đặt lại mật khẩu tài khoản", sel_uname)
                                st.success(f"Đã đặt lại mật khẩu cho `{sel_uname}`!")
                            except Exception as exc:
                                st.error(str(exc))
                    st.divider()
                    cfm_del = st.checkbox(f"Tôi xác nhận xóa vĩnh viễn tài khoản `{sel_uname}`", key=f"adm_del_cfm_{sel_uname}")
                    if st.button("🗑️ Xóa tài khoản", key=f"adm_del_btn_{sel_uname}", disabled=not cfm_del):
                        try:
                            auth_svc.delete_account(doctor_profile, sel_uname, mongo_db=db_conn)
                            map_pins_service.log_audit_event(admin_name, "Xóa tài khoản", sel_uname)
                            st.success(f"Đã xóa tài khoản `{sel_uname}`.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

    with tab_create:
        st.markdown("### ➕ Cấp Tài khoản & Phân quyền Mới")
        # Role selector outside form so scope pickers update immediately
        c_role_keys = [ROLE_DOCTOR, ROLE_AREA_MANAGER, ROLE_WARD_MANAGER, ROLE_ADMIN]
        c_role_lbl = st.selectbox(
            "1. Chọn vai trò cần cấp",
            [ROLE_LABELS[k] for k in c_role_keys],
            key="adm_new_role",
        )
        c_role = c_role_keys[[ROLE_LABELS[k] for k in c_role_keys].index(c_role_lbl)]

        n_scope_type = "city"
        n_zone = ""
        n_dists: List[str] = []
        n_wards: List[Dict[str, str]] = []

        if c_role == ROLE_ADMIN:
            n_scope_type = "all"
            st.info("Tài khoản Admin sẽ nhận toàn bộ quyền quản trị hệ thống.")
        elif c_role == ROLE_AREA_MANAGER:
            area_mode = st.radio(
                "2. Phạm vi ranh giới TP.HCM",
                ["Toàn ranh giới TP.HCM", "Theo Cụm Khu vực định sẵn", "Chọn Quận/Huyện cụ thể"],
                horizontal=True,
                key="adm_new_area_mode",
            )
            if area_mode == "Toàn ranh giới TP.HCM":
                n_scope_type = "city"
                n_zone = geo_scope_service.CITY_WIDE_ZONE_LABEL
            elif area_mode == "Theo Cụm Khu vực định sẵn":
                z_pool = [z for z in zone_names if z != geo_scope_service.CITY_WIDE_ZONE_LABEL]
                n_zone = st.selectbox("Chọn Cụm Khu vực", z_pool, key="adm_new_zone")
                n_dists = list(catalog["zones"].get(n_zone, []))
                n_scope_type = "area"
                st.caption(f"Bao gồm các Quận/Huyện: {', '.join(n_dists)}")
            else:
                n_scope_type = "area"
                n_dists = st.multiselect("Chọn các Quận/Huyện phụ trách", all_districts, key="adm_new_dists")
        elif c_role == ROLE_WARD_MANAGER:
            n_scope_type = "ward"
            w_dists = st.multiselect("2. Chọn Quận/Huyện chứa Phường/Xã", all_districts, default=["Bình Thạnh"] if "Bình Thạnh" in all_districts else [], key="adm_new_wdists")
            w_choices = []
            for d in w_dists:
                for w in wards_by_dist.get(d, []):
                    w_choices.append(f"{w} | {d}")
            sel_ws = st.multiselect("3. Chọn các Phường/Xã phụ trách", sorted(set(w_choices)), key="adm_new_wlabels")
            n_wards = [{"ward": lbl.split(" | ", 1)[0], "district": lbl.split(" | ", 1)[1]} for lbl in sel_ws if " | " in lbl]
            n_dists = w_dists
        else:
            opt_d = st.multiselect("2. Phạm vi Quận/Huyện (để trống = Toàn ranh giới TP.HCM)", all_districts, key="adm_new_doc_dists")
            if opt_d:
                n_scope_type, n_dists = "area", opt_d
            else:
                n_scope_type, n_zone = "city", geo_scope_service.CITY_WIDE_ZONE_LABEL

        with st.form("adm_create_account_form", clear_on_submit=True):
            nc1, nc2 = st.columns(2, gap="medium")
            with nc1:
                n_user = st.text_input("Tên đăng nhập *", placeholder="vd: bs_minhe hoặc ql_phuong_p14")
                n_pass = st.text_input("Mật khẩu khởi tạo * (tối thiểu 6 ký tự)", type="password")
                n_name = st.text_input("Họ và tên *", placeholder="vd: BS. Nguyễn Minh E")
                n_title = st.text_input("Chức danh / Học hàm", value=ROLE_LABELS[c_role])
            with nc2:
                n_hosp = st.text_input("Đơn vị / Bệnh viện / Trạm Y tế", value="Trung tâm Kiểm soát Bệnh tật TP.HCM")
                n_spec = st.text_input("Chuyên môn / Bộ phận", value="Y tế Dự phòng - Dịch tễ học")
                n_phone = st.text_input("Số điện thoại")
                n_email = st.text_input("Email công vụ")

            n_perms = st.multiselect(
                "Quyền chi tiết",
                list(ALL_PERMISSIONS.keys()),
                default=list(DEFAULT_ROLE_PERMISSIONS[c_role]),
                format_func=lambda k: ALL_PERMISSIONS[k],
                disabled=(c_role == ROLE_ADMIN),
            )
            submitted = st.form_submit_button("✅ Cấp tài khoản mới", type="primary", use_container_width=True)
            if submitted:
                try:
                    created = auth_svc.create_account(
                        doctor_profile,
                        {
                            "username": n_user,
                            "password": n_pass,
                            "full_name": n_name,
                            "title": n_title,
                            "specialty": n_spec,
                            "hospital": n_hosp,
                            "phone": n_phone,
                            "email": n_email,
                            "role": c_role,
                            "scope_type": n_scope_type,
                            "managed_zone": n_zone,
                            "managed_districts": n_dists,
                            "managed_wards": n_wards,
                            "permissions": list(ALL_PERMISSIONS.keys()) if c_role == ROLE_ADMIN else n_perms,
                        },
                        mongo_db=db_conn,
                    )
                    map_pins_service.log_audit_event(
                        admin_name,
                        f"Cấp tài khoản mới ({ROLE_LABELS[c_role]} · {geo_scope_service.format_scope_summary(created)})",
                        created.username,
                    )
                    st.success(f"Đã cấp tài khoản `{created.username}` ({ROLE_LABELS[created.role]}) thành công!")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))


def _render_hcdc_updates_page(
    doctor_profile: Any,
    officer_name: str,
    *,
    update_state: Optional[Dict[str, Any]] = None,
    on_official_cases_updated: Any = None,
) -> None:
    """Trang theo dõi, cấu hình tự động cập nhật & duyệt số liệu diễn biến HCDC TP.HCM."""
    st.markdown("## 📡 Tự động Cập nhật Diễn biến Dịch Sốt xuất huyết (HCDC TP.HCM)")
    state = update_state if isinstance(update_state, dict) else hcdc_epidemic_updater.load_hcdc_update_state()
    cfg = state.get("config") or dict(hcdc_epidemic_updater.DEFAULT_CONFIG)
    sch_status = hcdc_epidemic_updater.get_scheduler_status()
    brief = state.get("latest_brief") or {}
    bulletins = list(state.get("bulletins") or [])
    drafts = list(state.get("pending_drafts") or [])
    pending_drafts = [d for d in drafts if d.get("status") == "pending"]

    can_manage_upd = has_permission(doctor_profile, "manage_hcdc_updates")
    can_approve = has_permission(doctor_profile, "approve_official_cases")

    st.markdown(
        f"""
        <div class="hcdc-stat-row">
          <div class="hcdc-stat-card"><div style="font-weight:700;color:#0F5E59;">🔄 Tự động quét</div><div class="hcdc-stat-num" style="font-size:1.35rem;">{'Đang bật' if cfg.get('auto_enabled') else 'Tạm dừng'} ({cfg.get('interval_hours', 6)}h)</div></div>
          <div class="hcdc-stat-card"><div style="font-weight:700;color:#1E40AF;">🕒 Lần quét gần nhất</div><div class="hcdc-stat-num" style="font-size:1.15rem;">{_esc(state.get('last_run_at') or 'Chưa quét')}</div></div>
          <div class="hcdc-stat-card"><div style="font-weight:700;color:#475569;">📰 Bản tin đã lưu</div><div class="hcdc-stat-num">{len(bulletins)}</div></div>
          <div class="hcdc-stat-card" style="background:#FFFBEB;"><div style="font-weight:700;color:#92400E;">⏳ Nháp chờ duyệt</div><div class="hcdc-stat-num">{len(pending_drafts)}</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if can_manage_upd:
        c_btn, c_info = st.columns([1.6, 3.4], gap="small")
        with c_btn:
            if st.button("🔄 Quét & Cập nhật ngay", key="btn_hcdc_scan_now", type="primary", use_container_width=True):
                with st.spinner("Đang quét thông báo mới nhất từ HCDC TP.HCM, Sở Y tế & RSS..."):
                    hcdc_epidemic_updater.run_hcdc_update_now(actor=officer_name)
                if callable(on_official_cases_updated):
                    try:
                        on_official_cases_updated()
                    except Exception:
                        pass
                st.success("Đã hoàn tất quét cập nhật diễn biến HCDC TP.HCM!")
                st.rerun()
        with c_info:
            sch_txt = "APScheduler đang chạy nền" if sch_status.get("scheduler_running") else "Chế độ quét theo yêu cầu / khởi động"
            st.caption(f"Trạng thái bộ lập lịch: **{sch_txt}** · Kế tiếp: **{state.get('next_run_at') or '—'}** · Trạng thái lượt cuối: `{state.get('last_status', 'idle')}`")

    # Latest brief summary
    with st.container(border=True):
        st.markdown(f"### 📢 Bản tin diễn biến nổi bật: {brief.get('alert_level', '🟡 Đang theo dõi')}")
        st.markdown(f"**{brief.get('title') or 'Chưa có tiêu đề'}** — _{brief.get('source', 'HCDC')}_")
        pts = list(brief.get("summary_points") or [])
        if pts:
            st.markdown("\n".join(f"- {p}" for p in pts))
        if brief.get("hotspot_areas"):
            st.caption(f"📍 Khu vực được nhắc tới: {', '.join(brief['hotspot_areas'])}")

    # Admin 1-Click Approval Queue
    if can_approve:
        st.markdown("### ✅ Hàng đợi Phê duyệt Số liệu Tuần mới (Admin 1 chạm)")
        if not pending_drafts:
            st.info("Hiện chưa có bản nháp số liệu tuần mới nào đang chờ duyệt.")
        else:
            for d in pending_drafts:
                did = str(d.get("id"))
                with st.container(border=True):
                    st.markdown(f"**{d.get('title') or 'Thông báo HCDC'}** — _{d.get('source')}_ ({d.get('published_at')})")
                    if d.get("url"):
                        st.markdown(f"🔗 [{d['url']}]({d['url']})")
                    dc1, dc2, dc3, dc4, dc5 = st.columns(5, gap="small")
                    with dc1:
                        dy = st.number_input("Năm", min_value=2024, max_value=2035, value=int(d.get("year") or 2026), key=f"drf_y_{did}")
                    with dc2:
                        dm = st.number_input("Tháng", min_value=1, max_value=12, value=int(d.get("month") or 1), key=f"drf_m_{did}")
                    with dc3:
                        dw = st.number_input("Tuần", min_value=1, max_value=53, value=int(d.get("epi_week") or 1), key=f"drf_w_{did}")
                    with dc4:
                        dwc = st.number_input("Ca tuần", min_value=0, max_value=50000, value=int(d.get("weekly_cases") or 0), key=f"drf_c_{did}")
                    with dc5:
                        dcum = st.number_input("Tích lũy năm", min_value=0, max_value=500000, value=int(d.get("ytd_cumulative") or 0), key=f"drf_cum_{did}")
                    db1, db2 = st.columns([2.2, 1.0], gap="small")
                    with db1:
                        if st.button("✅ Duyệt & Ghi vào Số liệu Chính thức TP.HCM", key=f"drf_ok_{did}", type="primary", use_container_width=True):
                            hcdc_epidemic_updater.approve_official_draft(
                                did,
                                actor=officer_name,
                                override_year=int(dy),
                                override_month=int(dm),
                                override_week=int(dw),
                                override_cases=float(dwc) if dwc > 0 else None,
                                override_cum=float(dcum) if dcum > 0 else None,
                            )
                            if callable(on_official_cases_updated):
                                try:
                                    on_official_cases_updated()
                                except Exception:
                                    pass
                            st.success(f"Đã duyệt & cập nhật Tuần {int(dw)}/{int(dy)} vào số liệu chính thức TP.HCM!")
                            st.rerun()
                    with db2:
                        if st.button("❌ Bỏ qua", key=f"drf_no_{did}", use_container_width=True):
                            hcdc_epidemic_updater.dismiss_official_draft(did, actor=officer_name)
                            st.rerun()

    # Scheduler configuration (Admin / authorized)
    if can_manage_upd:
        with st.expander("⚙️ Cấu hình lịch tự động cập nhật & nguồn thông báo HCDC", expanded=False):
            with st.form("hcdc_upd_cfg_form"):
                auto_en = st.checkbox("Bật tự động cập nhật nền theo chu kỳ", value=bool(cfg.get("auto_enabled", True)))
                interval_opts = [1, 3, 6, 12, 24]
                cur_ih = int(cfg.get("interval_hours") or 6)
                ih_idx = interval_opts.index(cur_ih) if cur_ih in interval_opts else 2
                sel_ih = st.selectbox("Chu kỳ quét (giờ/lần)", interval_opts, index=ih_idx)
                use_gem = st.checkbox("Tóm tắt diễn biến bằng Gemini AI (nếu đã cấu hình GEMINI_API_KEY)", value=bool(cfg.get("use_gemini_summary", True)))
                cur_srcs = list(cfg.get("sources") or list(hcdc_epidemic_updater.SOURCE_LABELS.keys()))
                sel_srcs = st.multiselect(
                    "Nguồn thông báo chính thống",
                    list(hcdc_epidemic_updater.SOURCE_LABELS.keys()),
                    default=[s for s in cur_srcs if s in hcdc_epidemic_updater.SOURCE_LABELS],
                    format_func=lambda k: hcdc_epidemic_updater.SOURCE_LABELS[k],
                )
                if st.form_submit_button("Lưu cấu hình tự động cập nhật", type="primary"):
                    try:
                        hcdc_epidemic_updater.update_scheduler_config(
                            actor=officer_name,
                            auto_enabled=auto_en,
                            interval_hours=int(sel_ih),
                            sources=sel_srcs,
                            use_gemini_summary=use_gem,
                        )
                        if callable(on_official_cases_updated):
                            try:
                                on_official_cases_updated()
                            except Exception:
                                pass
                        st.success("Đã lưu cấu hình & đồng bộ APScheduler!")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    st.markdown("### 📰 Danh sách thông báo HCDC & Sở Y tế TP.HCM đã thu thập")
    if not bulletins:
        st.info("Chưa có thông báo trực tuyến nào. Bấm 'Quét & Cập nhật ngay' để tải tin mới nhất.")
    else:
        for b in bulletins[:20]:
            bm = b.get("metrics") or {}
            wk_tag = f" · Tuần {bm['epi_week']}/{bm['year']}" if bm.get("epi_week") else ""
            ca_tag = f" · {bm['weekly_cases']} ca" if bm.get("weekly_cases") is not None else ""
            st.markdown(
                f"- **[{_esc(b.get('title'))}]({b.get('url')})** — _{_esc(b.get('source'))}_ ({_esc(b.get('published_at'))}){wk_tag}{ca_tag}"
                if str(b.get("url") or "").startswith(("http://", "https://"))
                else f"- **{_esc(b.get('title'))}** — _{_esc(b.get('source'))}_ ({_esc(b.get('published_at'))}){wk_tag}{ca_tag}"
            )


def _safe_call_gis(gis_api: Optional[Dict[str, Any]], key: str, *args, default: Any = None) -> Any:
    if not isinstance(gis_api, dict):
        return default
    fn = gis_api.get(key)
    if not callable(fn):
        return default
    try:
        return fn(*args)
    except Exception:
        return default


def _render_hcdc_data_export_page(
    pins: List[Dict[str, Any]],
    hist_df: pd.DataFrame,
    dist_pred_df: pd.DataFrame,
    officer_name: str,
    *,
    clusters_df: Optional[pd.DataFrame] = None,
    district_df: Optional[pd.DataFrame] = None,
    ward_df: Optional[pd.DataFrame] = None,
    pred_df: Optional[pd.DataFrame] = None,
    gis_api: Optional[Dict[str, Any]] = None,
    cluster_actions: Optional[Dict[str, Any]] = None,
    doctor_profile: Any = None,
) -> None:
    st.markdown("## 📂 Quản lý Bản đồ ArcGIS, Nhập Dữ liệu & Báo cáo HCDC")

    # -------------------------------------------------------------------------
    # TOP WORKSPACE: MULTI-LAYER ARCGIS MAP MANAGER & PREVIEW (TP.HCM FOCUS)
    # -------------------------------------------------------------------------
    with st.container(border=True):
        st.markdown("### 🗺️ Quản lý Lớp & Xuất Bản đồ ArcGIS HCDC (Nổi bật TP. Hồ Chí Minh)")
        st.caption(
            "Xuất bản đồ ArcGIS đầy đủ ranh giới hành chính, phân tầng dịch tễ – môi trường, "
            "điểm nóng HCDC, vùng đệm Geodesic, ổ dịch lịch sử, trạm khí tượng và phản ánh cộng đồng."
        )
        col_cfg, col_prev = st.columns([1.0, 1.65], gap="large")

        with col_cfg:
            exp_lvl_lbl = st.selectbox(
                "Cấp bản đồ cần xuất",
                list(map_export_service.EXPORT_LEVEL_OPTIONS.keys()),
                index=0,
                key="hcdc_exp_lvl",
            )
            exp_period_lbl = st.selectbox(
                "Mốc thời gian",
                list(map_export_service.EXPORT_PERIOD_OPTIONS.keys()),
                index=0,
                key="hcdc_exp_period",
            )
            exp_theme_lbl = st.selectbox(
                "Lớp nền phân tích (Choropleth)",
                list(map_export_service.EXPORT_THEME_OPTIONS.keys()),
                index=0,
                key="hcdc_exp_theme",
            )
            exp_basemap_lbl = st.selectbox(
                "Nền bản đồ ArcGIS mặc định",
                list(map_export_service.ARCGIS_BASEMAP_OPTIONS.keys()),
                index=0,
                key="hcdc_exp_basemap",
            )

            st.markdown("**Lớp dữ liệu & Ký hiệu hiển thị / xuất:**")
            lyr_highlight = st.checkbox("🌟 Làm nổi bật TP.HCM (Spotlight & Viền phát sáng)", value=True, key="hcdc_lyr_hl")
            lyr_choro = st.checkbox("🎨 Nền Choropleth & Ranh giới hành chính + Nhãn", value=True, key="hcdc_lyr_choro")
            lyr_circles = st.checkbox("⭕ Vòng tròn tỷ lệ số ca nhiễm", value=True, key="hcdc_lyr_circles")
            lyr_hotspots = st.checkbox("✚ Điểm nóng dịch tễ HCDC", value=True, key="hcdc_lyr_hotspots")
            lyr_buffers = st.checkbox("⭕ Vùng đệm Geodesic khoanh vùng ổ dịch", value=True, key="hcdc_lyr_buffers")
            lyr_hist = st.checkbox("🔺 Ổ dịch lịch sử tích lũy", value=True, key="hcdc_lyr_hist")
            lyr_weather = st.checkbox("🌦️ Trạm khí tượng & chỉ số Aedes (KT)", value=True, key="hcdc_lyr_weather")
            lyr_pins = st.checkbox("📌 Ghim phản ánh cộng đồng", value=True, key="hcdc_lyr_pins")

            custom_gj = st.session_state.get("hcdc_custom_geojson")
            lyr_custom = False
            if isinstance(custom_gj, dict) and custom_gj.get("features"):
                c_col1, c_col2 = st.columns([3.0, 1.3], gap="small")
                with c_col1:
                    lyr_custom = st.checkbox(
                        f"📁 Lớp GeoJSON tùy chỉnh ({len(custom_gj['features'])} đối tượng)",
                        value=True,
                        key="hcdc_lyr_custom",
                    )
                with c_col2:
                    if st.button("🗑️ Gỡ lớp", key="btn_clear_custom_geojson", use_container_width=True):
                        st.session_state.pop("hcdc_custom_geojson", None)
                        st.rerun()

            include_legend = st.checkbox("Kèm chú giải, ký hiệu & chữ ký HCDC", value=True, key="hcdc_exp_legend")

        enabled_layers = {
            "hcmc_highlight": bool(lyr_highlight),
            "choropleth": bool(lyr_choro),
            "boundaries_labels": bool(lyr_choro),
            "case_circles": bool(lyr_circles),
            "hotspots": bool(lyr_hotspots),
            "outbreak_buffers": bool(lyr_buffers),
            "historical_outbreaks": bool(lyr_hist),
            "weather_stations": bool(lyr_weather),
            "community_pins": bool(lyr_pins),
            "custom_geojson": bool(lyr_custom),
        }

        hcmc_dist_gj = _safe_call_gis(gis_api, "load_hcmc_dist_gj")
        hcmc_ward_gj = _safe_call_gis(gis_api, "load_hcmc_ward_gj")
        vn_gj_path = gis_api.get("vn_geojson_path") if isinstance(gis_api, dict) else None
        vn_gj = _safe_call_gis(gis_api, "load_vn_gj", vn_gj_path) if vn_gj_path else None
        pop3_df = _safe_call_gis(gis_api, "load_pop3")
        weather_hcmc_df = _safe_call_gis(gis_api, "load_hcmc_wx")
        weather_hist_df = _safe_call_gis(gis_api, "load_hist_wx")

        export_bundle = map_export_service.build_arcgis_export_bundle(
            level=exp_lvl_lbl,
            period=exp_period_lbl,
            theme_metric=exp_theme_lbl,
            basemap=exp_basemap_lbl,
            include_legend=bool(include_legend),
            enabled_layers=enabled_layers,
            officer_name=officer_name,
            pins=pins,
            cluster_actions=cluster_actions,
            custom_geojson=custom_gj if lyr_custom else None,
            hist_df=hist_df,
            district_df=district_df,
            ward_df=ward_df,
            clusters_df=clusters_df,
            dist_pred_df=dist_pred_df,
            pred_df=pred_df,
            pop3_df=pop3_df,
            weather_hcmc_df=weather_hcmc_df,
            weather_hist_df=weather_hist_df,
            hcmc_districts_gj=hcmc_dist_gj,
            hcmc_wards_gj=hcmc_ward_gj,
            vn_gj=vn_gj,
        )
        arcgis_html = map_export_service.build_arcgis_standalone_html(export_bundle, height_px=580)
        combined_gj_bytes = json.dumps(
            export_bundle["combined_geojson"], ensure_ascii=False, indent=2
        ).encode("utf-8")
        zip_bytes = map_export_service.build_arcgis_zip_package(export_bundle, standalone_html=arcgis_html)

        with col_prev:
            summ = export_bundle["summary"]
            st.info(
                f"📊 **Thành phần bản đồ ({export_bundle['resolved_period']}):** "
                f"**{summ['regions_count']}** vùng hành chính · "
                f"**{summ['hotspots_count']}** điểm nóng HCDC · "
                f"**{summ['buffers_count']}** vùng đệm Geodesic · "
                f"**{summ['historical_outbreaks_count']}** ổ dịch lịch sử · "
                f"**{summ['weather_stations_count']}** trạm KT · "
                f"**{summ['community_pins_count']}** phản ánh · "
                f"Tổng **{len(export_bundle['combined_geojson']['features'])} đối tượng (features)**."
            )

            components.html(arcgis_html, height=585, scrolling=False)

            d1, d2, d3 = st.columns(3, gap="small")
            with d1:
                st.download_button(
                    "🌐 Tải Bản đồ ArcGIS (.html)",
                    data=arcgis_html.encode("utf-8"),
                    file_name="hcdc_ban_do_arcgis_tphcm.html",
                    mime="text/html",
                    type="primary",
                    use_container_width=True,
                    key="dl_hcdc_arcgis_html",
                    on_click=lambda: map_pins_service.log_audit_event(
                        officer_name,
                        f"Xuất bản đồ ArcGIS HTML ({exp_lvl_lbl} · {export_bundle['resolved_period']})",
                        "hcdc_ban_do_arcgis_tphcm.html",
                    ),
                )
            with d2:
                st.download_button(
                    "🗺️ Tải Bản đồ Đa lớp (.geojson)",
                    data=combined_gj_bytes,
                    file_name="hcdc_ban_do_sxh.geojson",
                    mime="application/geo+json",
                    use_container_width=True,
                    key="dl_hcdc_multilayer_geojson",
                    on_click=lambda: map_pins_service.log_audit_event(
                        officer_name,
                        f"Xuất GeoJSON đa lớp ({len(export_bundle['combined_geojson']['features'])} features)",
                        "hcdc_ban_do_sxh.geojson",
                    ),
                )
            with d3:
                st.download_button(
                    "📦 Tải Gói ArcGIS (.zip)",
                    data=zip_bytes,
                    file_name="hcdc_goi_ban_do_arcgis.zip",
                    mime="application/zip",
                    use_container_width=True,
                    key="dl_hcdc_arcgis_zip",
                    on_click=lambda: map_pins_service.log_audit_event(
                        officer_name,
                        f"Xuất gói ArcGIS ZIP ({exp_lvl_lbl})",
                        "hcdc_goi_ban_do_arcgis.zip",
                    ),
                )
            st.caption(
                "💡 **.html**: Mở trực tiếp trên trình duyệt như bản đồ ArcGIS hoàn chỉnh (hỗ trợ 2D/3D, LayerList, lưu PNG/PDF). "
                "**.geojson**: Mở ngay trên geojson.io / QGIS với đầy đủ màu & ký hiệu. "
                "**.zip**: Chứa từng lớp tách riêng (layers/*.geojson) chuẩn nhập ArcGIS Online / ArcGIS Pro."
            )

    c_import, c_export = st.columns(2, gap="large")

    # Left: Pre-Import Validation (Excel/CSV + GeoJSON)
    with c_import:
        with st.container(border=True):
            st.markdown("### 📥 Nhập dữ liệu ca bệnh (Excel / CSV)")
            st.caption("Hệ thống tự động kiểm tra dòng hợp lệ, dòng lỗi và dòng trùng trước khi ghi nhận.")
            up_excel = st.file_uploader("Kéo thả hoặc chọn file (.xlsx, .csv)", type=["xlsx", "csv"], key="hcdc_excel_upload")

            # Sample template download
            sample_df = pd.DataFrame(
                [
                    {"year": 2026, "month": 1, "district": "Bình Thạnh", "cases": 145, "temp": 29.4, "humidity": 78.0, "rain": 45.0},
                    {"year": 2026, "month": 2, "district": "Gò Vấp", "cases": 112, "temp": 30.1, "humidity": 74.5, "rain": 22.0},
                ]
            )
            st.download_button(
                "📄 Tải file mẫu chuẩn (.csv)",
                data=sample_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="mau_nhap_lieu_sxh_hcdc.csv",
                mime="text/csv",
                use_container_width=True,
            )

            if up_excel is not None:
                try:
                    raw_df = pd.read_excel(up_excel) if up_excel.name.lower().endswith(".xlsx") else pd.read_csv(up_excel)
                    total_rows = len(raw_df)
                    null_rows = int(raw_df.isna().any(axis=1).sum())
                    dup_rows = int(raw_df.duplicated().sum())
                    valid_rows = max(0, total_rows - null_rows - dup_rows)
                    st.success(f"Kiểm tra sơ bộ: **{valid_rows} dòng hợp lệ** · **{null_rows} dòng thiếu/lỗi** · **{dup_rows} dòng trùng**")
                    st.dataframe(raw_df.head(5), use_container_width=True, hide_index=True)

                    if st.button("✅ Xác nhận nhập vào hệ thống", key="btn_commit_excel", type="primary", use_container_width=True):
                        up_excel.seek(0)
                        processed_df = load_and_process_new_data(up_excel, paths.POP_DATA_FILE)
                        st.session_state["uploaded_data"] = processed_df
                        map_pins_service.log_audit_event(officer_name, f"Nhập dữ liệu ca bệnh ({total_rows} dòng)", up_excel.name)
                        st.success("Đã nạp dữ liệu mới vào bộ nhớ phân tích & dự báo!")
                except Exception as exc:
                    st.error(f"Không thể đọc file vừa tải lên: {exc}")

        with st.container(border=True):
            st.markdown("### 🗺️ Nhập lớp ranh giới / ổ dịch GeoJSON")
            up_geo = st.file_uploader("Chọn file .geojson", type=["geojson", "json"], key="hcdc_geojson_upload")
            if up_geo is not None:
                try:
                    gobj = json.loads(up_geo.getvalue().decode("utf-8"))
                    feats = gobj.get("features") or []
                    st.success(f"GeoJSON hợp lệ: Tìm thấy **{len(feats)} đối tượng (Features)**.")
                    if st.button("Lưu lớp GeoJSON tùy chỉnh", key="btn_save_custom_geojson"):
                        st.session_state["hcdc_custom_geojson"] = gobj
                        map_pins_service.log_audit_event(officer_name, f"Nạp lớp GeoJSON ({len(feats)} features)", up_geo.name)
                        st.success("Đã kích hoạt lớp GeoJSON trong bản đồ xem trước & tải xuống!")
                        st.rerun()
                except Exception as exc:
                    st.error(f"File GeoJSON không hợp lệ: {exc}")

    # Right: Tabular CSV Reports & Printable Vector-SVG Report
    with c_export:
        with st.container(border=True):
            st.markdown("### 📊 Xuất bộ báo cáo số liệu (CSV / Excel-ready / In PDF)")
            st.caption("Bao gồm báo cáo tổng hợp có sẵn bản đồ vector SVG TP.HCM dùng in PDF ngay cả khi ngoại tuyến.")

            pins_df = pd.DataFrame(pins) if pins else pd.DataFrame(columns=["id", "area_name", "status_label", "comment", "created_at"])
            st.download_button(
                "📌 Tải Nhật ký Phản ánh Cộng đồng (.csv)",
                data=pins_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="hcdc_phan_anh_cong_dong.csv",
                mime="text/csv",
                use_container_width=True,
            )

            if hist_df is not None and not hist_df.empty:
                st.download_button(
                    "📈 Tải Lịch sử Ca bệnh Sốt Xuất Huyết (.csv)",
                    data=hist_df.to_csv(index=False).encode("utf-8-sig"),
                    file_name="hcdc_lich_su_ca_benh.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

            if dist_pred_df is not None and not dist_pred_df.empty:
                st.download_button(
                    "🔮 Tải Bảng Dự báo 3 Tháng Theo Quận (.csv)",
                    data=dist_pred_df.to_csv(index=False).encode("utf-8-sig"),
                    file_name="hcdc_du_bao_quan_3_thang.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

            summary_html = map_export_service.build_hcdc_summary_report_html(export_bundle)
            st.download_button(
                "🖨️ Xuất Báo cáo Kèm Bản đồ SVG (HTML / In PDF)",
                data=summary_html.encode("utf-8"),
                file_name="hcdc_bao_cao_tong_hop.html",
                mime="text/html",
                type="primary",
                use_container_width=True,
                key="dl_hcdc_summary_report_html",
            )

    # Bottom 4 Advanced Settings Cards (Hinh_2_11_7)
    st.markdown("### ⚙️ Thiết lập Quản trị Nâng cao (HCDC)")
    a1, a2 = st.columns(2, gap="medium")
    a3, a4 = st.columns(2, gap="medium")

    with a1:
        with st.container(border=True):
            st.markdown("#### 🚨 Cảnh báo tự động")
            thr_red = st.number_input("Ngưỡng Báo động đỏ (ca/phường/tháng)", min_value=5, max_value=500, value=int(st.session_state.get("cfg_thr_red", 30)), key="inp_cfg_red")
            if st.button("Lưu ngưỡng cảnh báo", key="btn_save_thr"):
                st.session_state["cfg_thr_red"] = int(thr_red)
                map_pins_service.log_audit_event(officer_name, f"Cập nhật ngưỡng đỏ = {thr_red} ca", "Cài đặt cảnh báo")
                st.success("Đã lưu ngưỡng cảnh báo tự động!")

    with a2:
        with st.container(border=True):
            st.markdown("#### 🛡️ Bộ lọc spam phản ánh")
            auto_hide = st.checkbox("Tự động ẩn bài bị ≥ 3 đánh giá 'Chưa đúng'", value=bool(st.session_state.get("cfg_auto_hide_spam", False)), key="inp_cfg_spam")
            if st.button("Áp dụng bộ lọc", key="btn_save_spam"):
                st.session_state["cfg_auto_hide_spam"] = bool(auto_hide)
                map_pins_service.log_audit_event(officer_name, f"Tự động ẩn spam = {auto_hide}", "Bộ lọc cộng đồng")
                st.success("Đã cập nhật quy tắc lọc spam!")

    with a3:
        with st.container(border=True):
            st.markdown("#### 👥 Thống kê tài khoản & phân quyền")
            auth_svc = st.session_state.get("hcdc_auth_service") or DoctorAuthService()
            all_accs = auth_svc.list_accounts(mongo_db=_get_mongo_db_conn(), include_inactive=True)
            role_counts: Dict[str, int] = {}
            for acc in all_accs:
                lbl = ROLE_LABELS.get(acc.role, acc.role)
                role_counts[lbl] = role_counts.get(lbl, 0) + 1
            rows = [{"Vai trò": k, "Số lượng": v} for k, v in role_counts.items()]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
            if has_permission(doctor_profile, "manage_accounts"):
                if st.button("Quản lý & Cấp tài khoản →", key="data_go_admin_users", use_container_width=True):
                    st.session_state["hcdc_active_page"] = "admin_users"
                    st.rerun()

    with a4:
        with st.container(border=True):
            st.markdown("#### 🗄️ Kết nối Cơ sở dữ liệu & Sao lưu")
            st_info = map_pins_service.get_pin_storage_status()
            db_badge = "🟢 Đang kết nối MongoDB Atlas" if st_info["mongodb_connected"] else "🟡 Chế độ Dự phòng JSON Local"
            st.markdown(f"**Trạng thái:** {db_badge}\n\n- Tổng phản ánh lưu trữ: **{st_info['total_pins']}**\n- Hiển thị công khai: **{st_info['visible_pins']}**")

    st.markdown("### 📜 Nhật ký Hoạt động Quản trị (Audit Log)")
    logs = map_pins_service.load_audit_logs(limit=40)
    if logs:
        st.dataframe(pd.DataFrame(logs), use_container_width=True, hide_index=True)
    else:
        st.caption("Chưa có nhật ký hoạt động nào.")


def _render_hcdc_account_page(doctor_profile: Any) -> None:
    st.markdown("## ⚙️ Thông tin Tài khoản & Phân quyền")
    role_lbl = get_role_label(doctor_profile)
    scope_txt = geo_scope_service.format_scope_summary(doctor_profile)
    perms = _doc_list(doctor_profile, "permissions")
    uname = _doc_field(doctor_profile, "username", "hcdc_staff")

    with st.container(border=True):
        st.markdown(f"- **Họ tên:** {_doc_field(doctor_profile, 'full_name', 'Cán bộ HCDC')}")
        st.markdown(f"- **Tên đăng nhập:** `{uname}`")
        st.markdown(f"- **Vai trò:** {role_lbl}")
        st.markdown(f"- **Phạm vi ranh giới quản lý:** {scope_txt}")
        st.markdown(f"- **Đơn vị:** {_doc_field(doctor_profile, 'hospital', 'Trung tâm Kiểm soát Bệnh tật TP.HCM')}")
        st.markdown(f"- **Chuyên môn:** {_doc_field(doctor_profile, 'specialty', 'Y tế Dự phòng - Dịch tễ học')}")
        if perms:
            st.markdown("**Quyền được cấp:**")
            for p_code in perms:
                st.markdown(f"  - ✅ {ALL_PERMISSIONS.get(p_code, p_code)}")

    with st.container(border=True):
        st.markdown("### 🔑 Đổi mật khẩu cá nhân")
        if uname == "admin_hcdc":
            st.caption("Khuyến nghị: Đổi mật khẩu mặc định của tài khoản Admin ngay lần đầu sử dụng.")
        with st.form("hcdc_self_change_pw_form", clear_on_submit=True):
            old_pw = st.text_input("Mật khẩu hiện tại", type="password")
            new_pw = st.text_input("Mật khẩu mới (tối thiểu 6 ký tự)", type="password")
            cfm_pw = st.text_input("Xác nhận mật khẩu mới", type="password")
            if st.form_submit_button("Cập nhật mật khẩu", type="primary"):
                if new_pw != cfm_pw:
                    st.error("Mật khẩu xác nhận không khớp.")
                else:
                    try:
                        auth_svc = st.session_state.get("hcdc_auth_service") or DoctorAuthService()
                        auth_svc.change_own_password(uname, old_pw, new_pw, mongo_db=_get_mongo_db_conn())
                        map_pins_service.log_audit_event(uname, "Tự đổi mật khẩu cá nhân", uname)
                        st.success("Đã đổi mật khẩu thành công!")
                    except Exception as exc:
                        st.error(str(exc))
