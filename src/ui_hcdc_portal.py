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
    from . import map_export_service, map_pins_service, paths
    from .booking.doctor_auth import DoctorAuthService, PREDEFINED_DOCTORS
    from .data_processor import load_and_process_new_data
except ImportError:
    import map_export_service
    import map_pins_service
    import paths
    from booking.doctor_auth import DoctorAuthService, PREDEFINED_DOCTORS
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
                      Không gian làm việc chuyên biệt cho Cán bộ Y tế Dự phòng:
                    </p>
                    <ul style="font-size:16px;line-height:1.8;padding-left:20px;">
                      <li><strong>Xác minh nhanh phản ánh người dân</strong> trên bản đồ OpenStreetMap &amp; ArcGIS.</li>
                      <li><strong>Điều phối đội phun hóa chất &amp; xử lý ổ dịch trọng điểm</strong> theo từng quận/phường.</li>
                      <li><strong>Nhập liệu Excel / GeoJSON an toàn</strong> với kiểm tra trùng và xuất báo cáo tức thì.</li>
                      <li><strong>Ghi nhận nhật ký thao tác (Audit Log)</strong> minh bạch toàn bộ quy trình.</li>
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
                st.markdown("### 🔐 Đăng nhập Cán bộ Y tế")
                st.caption("Sử dụng tài khoản nội bộ HCDC được cấp để vào trang quản trị.")

                locked_until = float(st.session_state.get("hcdc_locked_until", 0.0) or 0.0)
                now_ts = datetime.datetime.now().timestamp()
                if now_ts < locked_until:
                    rem_sec = int(locked_until - now_ts) + 1
                    st.warning(f"⏳ Tài khoản tạm khóa do nhập sai nhiều lần. Vui lòng thử lại sau **{rem_sec} giây**.")

                show_pw = st.checkbox("👁️ Hiện mật khẩu", key="hcdc_login_show_pw")
                with st.form("hcdc_split_login_form", clear_on_submit=False):
                    u_name = st.text_input("Tên đăng nhập công vụ", placeholder="VD: bs_nguyenvana")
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
                            res = auth_svc.authenticate_doctor(u_name.strip(), u_pass, mongo_db=_db_conn)
                            if res:
                                token, profile = res
                                st.session_state["auth_token"] = token
                                st.session_state["hcdc_session_token"] = token
                                st.session_state["auth_doctor"] = profile
                                st.session_state["hcdc_doctor_profile"] = profile
                                st.session_state["auth_role"] = "Cán bộ Y tế / Bác sĩ (HCDC)"
                                st.session_state["hcdc_failed_attempts"] = 0
                                st.session_state["hcdc_locked_until"] = 0.0
                                st.session_state["hcdc_remember_user"] = u_name.strip() if remember_me else ""
                                st.session_state["active_view"] = "hcdc_portal"
                                st.session_state["hcdc_active_page"] = "pins"
                                map_pins_service.log_audit_event(
                                    actor=profile.full_name,
                                    action="Đăng nhập cổng cán bộ HCDC",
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
                                st.warning(f"⚠️ Sai tên đăng nhập hoặc mật khẩu (Lần thử {fails}/5). Vui lòng kiểm tra lại.")

                with st.expander("ℹ️ Tài khoản thử nghiệm HCDC", expanded=False):
                    st.markdown(
                        "- **BS. Nguyễn Văn A**: `bs_nguyenvana` / `Bacsi@123`\n"
                        "- **ThS.BS Trần Thị B**: `bs_tranthib` / `Bacsi@123`\n"
                        "- **BS. Lê Hoàng C**: `bs_lehoangc` / `Bacsi@123`"
                    )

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
) -> None:
    """Render full HCDC Officer workspace matching Hinh_2_11_6 and Hinh_2_11_7."""
    officer_name = _doc_field(doctor_profile, "full_name", "Cán bộ HCDC")
    pins = map_pins_service.load_pins()
    cluster_actions = map_pins_service.load_cluster_actions()

    with hcdc_container:
        if hcdc_page == "overview":
            _render_hcdc_overview(pins, clusters_df, cluster_actions, hist_df, officer_name)
        elif hcdc_page == "pins":
            _render_hcdc_moderation_page(pins, clusters_df, cluster_actions, officer_name)
        elif hcdc_page == "data":
            _render_hcdc_data_export_page(
                pins,
                hist_df,
                dist_pred_df,
                officer_name,
                clusters_df=clusters_df,
                district_df=district_df,
                ward_df=ward_df,
                pred_df=pred_df,
                gis_api=gis_api,
                cluster_actions=cluster_actions,
            )
        else:
            _render_hcdc_account_page(doctor_profile)


def _render_hcdc_overview(
    pins: List[Dict[str, Any]],
    clusters_df: pd.DataFrame,
    cluster_actions: Dict[str, Any],
    hist_df: pd.DataFrame,
    officer_name: str,
) -> None:
    st.markdown(f"## 📊 Tổng quan Điều hành HCDC — Xin chào, {officer_name}")
    pending_n = sum(1 for p in pins if p.get("status") == "pending")
    spraying_n = sum(1 for p in pins if p.get("status") == "spraying")
    resolved_n = sum(1 for p in pins if p.get("status") == "resolved")
    cluster_n = len(clusters_df) if clusters_df is not None else 0

    st.markdown(
        f"""
        <div class="hcdc-stat-row">
          <div class="hcdc-stat-card"><div style="color:#92400E;font-weight:700;">⏳ Chờ xác minh</div><div class="hcdc-stat-num">{pending_n}</div></div>
          <div class="hcdc-stat-card"><div style="color:#1E40AF;font-weight:700;">🚒 Đang phun thuốc</div><div class="hcdc-stat-num">{spraying_n}</div></div>
          <div class="hcdc-stat-card"><div style="color:#0F5E59;font-weight:700;">🛡️ Đã xử lý an toàn</div><div class="hcdc-stat-num">{resolved_n}</div></div>
          <div class="hcdc-stat-card"><div style="color:#B91C1C;font-weight:700;">🔥 Điểm nóng dịch tễ</div><div class="hcdc-stat-num">{cluster_n}</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    q1, q2, q3 = st.columns(3, gap="medium")
    with q1:
        if st.button("📍 Vào duyệt phản ánh cộng đồng →", key="ov_go_pins", type="primary", use_container_width=True):
            st.session_state["hcdc_active_page"] = "pins"
            st.rerun()
    with q2:
        if st.button("📂 Nhập Excel / GeoJSON & Xuất báo cáo →", key="ov_go_data", use_container_width=True):
            st.session_state["hcdc_active_page"] = "data"
            st.rerun()
    with q3:
        if st.button("🗺️ Quay lại xem bản đồ công khai", key="ov_go_public", use_container_width=True):
            st.session_state["active_view"] = "public"
            st.rerun()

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
) -> None:
    st.markdown("## 📍 Quản lý Phản ánh & Điều phối Ổ dịch (HCDC)")
    tab_pins, tab_clusters = st.tabs(["📌 Phản ánh cộng đồng trên bản đồ", "🔥 Điều phối ổ dịch trọng điểm"])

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
            st.markdown("#### 👥 Danh sách tài khoản cán bộ HCDC")
            rows = [
                {
                    "Tài khoản": p.get("username", ""),
                    "Họ tên": p.get("full_name", ""),
                    "Chuyên khoa": p.get("specialty", "HCDC"),
                }
                for p in PREDEFINED_DOCTORS
            ]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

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
    st.markdown("## ⚙️ Thông tin Tài khoản Cán bộ HCDC")
    with st.container(border=True):
        st.markdown(f"- **Họ tên:** {_doc_field(doctor_profile, 'full_name', 'Cán bộ HCDC')}")
        st.markdown(f"- **Tên đăng nhập:** `{_doc_field(doctor_profile, 'username', 'hcdc_staff')}`")
        st.markdown(f"- **Đơn vị:** {_doc_field(doctor_profile, 'hospital', 'Trung tâm Kiểm soát Bệnh tật TP.HCM')}")
        st.markdown(f"- **Chuyên môn:** {_doc_field(doctor_profile, 'specialty', 'Y tế Dự phòng - Dịch tễ học')}")
