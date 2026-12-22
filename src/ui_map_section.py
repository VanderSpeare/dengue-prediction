"""
ui_map_section.py
=================
Section 2 (Hinh_2_11_2 layout):
- TOP 5 khu vực cần chú ý nằm ngang ở phía trên bản đồ
- Cột trái (~65%): Bản đồ tương tác giữ nguyên 100% OpenStreetMap (Leaflet),
  GIS (ArcGIS) và chế độ Song song + gim trực tiếp lên bản đồ
- Cột phải (~35%): Thanh công cụ bản đồ có thanh cuộn (st.container(key="map_scrollable_toolbar"))
  chứa đầy đủ mốc thời gian, cấp bản đồ, lớp bản đồ, bộ lọc khu vực & GPS
- Phía dưới: 3 thẻ Chú thích/Popup/Ghim và Bảng tin Phản ánh Cộng đồng kiểu X (Twitter)
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

try:
    from . import gis_decision_service, gis_metrics, hcmc_official_cases_service, kaf_layout, ui_redesign_components, ui_theme as ui, weather_multisource_service
except ImportError:
    import gis_decision_service
    import gis_metrics
    import hcmc_official_cases_service
    import kaf_layout
    import ui_redesign_components
    import ui_theme as ui
    import weather_multisource_service

_PLATFORM_ARCGIS = "🌐 ArcGIS — Phân tích Dịch tễ & Môi trường"
_PLATFORM_OSM = "🍃 OpenStreetMap — Cộng đồng & Ghim phản ánh"


_RISK_COLORS = {
    "Rất cao": "#B91C1C",
    "Cao": "#DC2626",
    "Trung bình": "#D97706",
    "Thấp": "#0F766E",
}


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if pd.isna(val):
            return default
        return int(round(float(val)))
    except Exception:
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if pd.isna(val):
            return default
        return float(val)
    except Exception:
        return default


def _extract_lat_lon(coord_entry: Any, default: Tuple[float, float] = (10.7769, 106.7009)) -> Tuple[float, float]:
    """Extract (lat, lon) safely from dict {'lat': ..., 'lon': ...} or tuple/list."""
    if isinstance(coord_entry, dict):
        return float(coord_entry.get("lat", default[0])), float(coord_entry.get("lon", default[1]))
    if isinstance(coord_entry, (tuple, list)) and len(coord_entry) >= 2:
        return float(coord_entry[0]), float(coord_entry[1])
    return default


def _region_key(feat: Dict[str, Any]) -> str:
    """Khóa vùng — phải trùng với dashboard._get_geojson_region_key()."""
    p = feat.get("properties") or {}
    if p.get("ward"):
        return str(p.get("adm1_name1") or p.get("ward") or "")
    return str(p.get("district") or p.get("adm1_name1") or "Khu vực")


def _build_pop_lookup(pop3_df: Optional[pd.DataFrame], normalize_dist) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Dict[str, float]]]:
    prov: Dict[str, Dict[str, float]] = {}
    dist: Dict[str, Dict[str, float]] = {}
    if pop3_df is None or pop3_df.empty:
        return prov, dist
    keys = ("area_km2", "pop_2023", "pop_2024", "pop_2025", "density_2023",
            "density_2024", "density_2025", "growth_3y_pct", "child_ratio_pct")
    for _, r in pop3_df.iterrows():
        rec = {k: _safe_float(r.get(k)) for k in keys}
        name = str(r.get("region_name") or "")
        lvl = str(r.get("level") or "")
        if lvl == "province":
            prov[name] = rec
        elif lvl == "district":
            dist[normalize_dist(name)] = rec
    return prov, dist


def _feature_center(feat: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    """Tìm tọa độ đại diện (center_lat/lon hoặc trung bình đỉnh vòng ngoài) cho IDW."""
    props = feat.get("properties") or {}
    if props.get("center_lat") is not None and props.get("center_lon") is not None:
        return _safe_float(props["center_lat"]), _safe_float(props["center_lon"])
    geom = feat.get("geometry") or {}
    coords = geom.get("coordinates")
    if not coords:
        return None, None
    ring = coords[0] if geom.get("type") == "Polygon" else (coords[0][0] if geom.get("type") == "MultiPolygon" else None)
    if not ring:
        return None, None
    lons = [float(pt[0]) for pt in ring if len(pt) >= 2]
    lats = [float(pt[1]) for pt in ring if len(pt) >= 2]
    if not lats or not lons:
        return None, None
    return sum(lats) / len(lats), sum(lons) / len(lons)


def _enrich_region_values(
    choro: Optional[Dict[str, Any]],
    geojson: Optional[Dict[str, Any]],
    *,
    pop_prov: Dict[str, Dict[str, float]],
    pop_dist: Dict[str, Dict[str, float]],
    normalize_dist,
    rain_stations: Optional[List[Dict[str, Any]]] = None,
    flood_zones: Optional[Dict[str, Any]] = None,
    target_month: int = 10,
    is_national: bool = False,
) -> Dict[str, Any]:
    """Bổ sung dân số/mật độ 3 năm + mưa nội suy IDW + ngập lụt + Aedes + suất mắc vào thuộc tính từng vùng."""
    if not choro or not geojson:
        return choro or {}

    zone_by_dist: Dict[str, List[Dict[str, Any]]] = {}
    if flood_zones and isinstance(flood_zones.get("features"), list):
        for zf in flood_zones["features"]:
            zp = zf.get("properties") or {}
            dn = normalize_dist(zp.get("district", ""))
            if dn:
                zone_by_dist.setdefault(dn, []).append(zp)

    st_by_name = {str(s.get("station") or ""): s for s in (rain_stations or [])}

    for feat in geojson.get("features", []):
        key = _region_key(feat)
        info = choro.get(key)
        if info is None:
            continue
        props = feat.get("properties") or {}
        is_ward = bool(props.get("ward"))
        dist_norm = normalize_dist(props.get("district", ""))
        prov_name = str(props.get("adm1_name1") or props.get("province") or "")

        if is_ward or props.get("district"):
            rec = pop_dist.get(dist_norm)
        else:
            rec = pop_prov.get(prov_name)
        if rec:
            info.update(
                {
                    "population": int(rec["pop_2025"] or rec["pop_2024"]),
                    "area_km2": rec["area_km2"],
                    "density_2023": rec["density_2023"],
                    "density_2024": rec["density_2024"],
                    "density_2025": rec["density_2025"],
                    "growth_3y_pct": rec["growth_3y_pct"],
                    "child_ratio_pct": rec["child_ratio_pct"],
                    "density_scope": "Mật độ cấp quận (áp cho phường)" if is_ward else "Mật độ theo địa bàn",
                }
            )

        # Nội suy lượng mưa / nhiệt / ẩm đa trạm theo tọa độ tâm vùng (chỉ khi có danh sách trạm)
        c_lat, c_lon = _feature_center(feat)
        if is_national and prov_name in st_by_name:
            st = st_by_name[prov_name]
            info["rain_mm"] = st["rain_mm"]
            info["max_daily_rain_mm"] = st.get("max_daily_rain_mm", 0.0)
            info["temp_mean"] = st.get("temp_c", info.get("temp_mean"))
            info["humidity_mean"] = st.get("humidity_pct", info.get("humidity_mean"))
            info["rain_sources"] = st.get("sources", "")
        elif rain_stations and c_lat is not None and c_lon is not None:
            r_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations, "rain_mm")
            t_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations, "temp_c")
            h_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations, "humidity_pct")
            d_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations, "max_daily_rain_mm")
            if r_idw is not None:
                info["rain_mm"] = round(r_idw, 1)
                info["rain_sources"] = "IDW 28 trạm đa nguồn"
            if t_idw is not None:
                info["temp_mean"] = round(t_idw, 1)
            if h_idw is not None:
                info["humidity_mean"] = round(h_idw, 1)
            if d_idw is not None:
                info["max_daily_rain_mm"] = round(d_idw, 1)

        info["aedes_score"] = gis_metrics.aedes_score(
            info.get("temp_mean"), info.get("humidity_mean"), info.get("rain_mm")
        )

        # Điểm ngập theo vùng (ưu tiên tổng hợp từ các điểm ngập trong quận nếu ở TP.HCM)
        dist_zones = zone_by_dist.get(dist_norm, [])
        if dist_zones and not is_national:
            info["flood_score"] = round(max(float(z.get("flood_score") or 0) for z in dist_zones), 1)
            info["flood_zones"] = [
                {
                    "name": z.get("name"),
                    "status_label": z.get("status_label"),
                    "est_depth_cm": z.get("est_depth_cm"),
                    "flood_score": z.get("flood_score"),
                    "cause_label": z.get("cause_label"),
                }
                for z in dist_zones
            ]
        elif is_national:
            info["flood_score"] = gis_metrics.province_flood_score(
                prov_name,
                _safe_float(info.get("rain_mm"), 0.0),
                _safe_float(info.get("max_daily_rain_mm"), 0.0),
                int(target_month),
            )
        else:
            st_fb = gis_metrics.compute_flood_zone_status(
                {"cause": "rain_tide", "rain_threshold_mm": 45, "elevation_m": 1.2},
                _safe_float(info.get("rain_mm"), 0.0),
                _safe_float(info.get("max_daily_rain_mm"), 0.0),
                int(target_month),
            )
            info["flood_score"] = st_fb["flood_score"]

        if is_ward:
            # Dân số theo phường chưa có -> không giả định suất mắc cấp phường
            info["incidence_rate"] = None
        elif not info.get("incidence_rate") and info.get("population") and info.get("cases"):
            info["incidence_rate"] = round(info["cases"] / info["population"] * 100000.0, 2)
    return choro


def _merged_weather(gis_api: Dict[str, Any], year: int, month: int, lag: int) -> Dict[str, Any]:
    """Khí tượng đúng kỳ + lag: TP.HCM lùi `lag` tháng; các tỉnh (cột *_lag_1) dịch 1-lag tháng."""
    hy, hm = gis_metrics.shift_ym(year, month, -int(lag))
    py_, pm_ = gis_metrics.shift_ym(year, month, 1 - int(lag))
    out = dict(gis_api["weather_lookup"](py_, pm_))
    hcmc = gis_api["weather_lookup"](hy, hm).get("TP. Hồ Chí Minh")
    if hcmc:
        out["TP. Hồ Chí Minh"] = hcmc
    return out


def _build_hcmc_hotspot_markers_and_top5(
    hotspot_result: Dict[str, Any],
    *,
    level_code: str,
    cluster_actions: Dict[str, Any],
    show_geodesic: bool,
    sel_year: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Chuyển danh sách điểm nóng % MoM sang markers bản đồ và hàng TOP 5 (ẩn số ca cũ)."""
    markers_out: List[Dict[str, Any]] = []
    top5_out: List[Dict[str, Any]] = []
    ref_lbl = str(hotspot_result.get("ref_label") or "")
    prev_lbl = str(hotspot_result.get("prev_label") or "")
    is_fb = bool(hotspot_result.get("is_historical_fallback"))
    compare_period = f"{ref_lbl} so {prev_lbl}"

    for it in hotspot_result.get("items") or []:
        nm = str(it.get("name") or "")
        badge = str(it.get("trend_badge") or "—")
        trend_dir = str(it.get("trend_dir") or "flat")
        mom_val = it.get("mom_pct")
        sub_txt = f"0 ca {prev_lbl} · {compare_period}" if trend_dir == "new" else compare_period

        top5_out.append(
            {
                "name": nm,
                "value": float(it.get("sort_value") or 0.0),
                "is_pct_hotspot": True,
                "trend_dir": trend_dir,
                "stat_text": badge,
                "sub_text": sub_txt,
                "compare_period": compare_period,
                "level": str(it.get("trend_level") or ""),
            }
        )

        lat_v, lon_v = it.get("lat"), it.get("lon")
        if lat_v is None or lon_v is None:
            continue

        cid = str(it.get("cluster_id") or nm)
        st_lbl = cluster_actions.get(cid, {}).get("status_label", "⏳ Theo dõi HCDC") if level_code == "L1" else ""
        rad_px = 14 if trend_dir == "new" else max(7, min(18, 8 + int(abs(float(mom_val or 0.0)) // 20)))
        rad_m = _safe_float(it.get("radius_meters"), 450.0) if (show_geodesic and level_code == "L1") else 0.0
        risk_lbl = str(it.get("risk_level") or "")
        risk_part = f" · Nguy cơ nền: {risk_lbl}" if risk_lbl else ""
        status_part = f"<br/>Trạng thái: <b>{st_lbl}</b>" if st_lbl else ""
        rec_txt = str(it.get("recommendation") or "").strip()
        rec_part = f"<br/><small>{rec_txt}</small>" if rec_txt else ""
        fb_part = (
            f"<br/><small><i>Đối chiếu dữ liệu điểm nóng năm {hotspot_result.get('ref_year')} "
            f"({compare_period}) do năm {sel_year} chưa có địa chỉ chi tiết.</i></small>"
            if is_fb
            else ""
        )

        popup_html = (
            f"<b>{nm}</b><br/>"
            f"Biến động điểm nóng: <b style='color:{it.get('color', '#DC2626')}'>{badge}</b> "
            f"({compare_period}){risk_part}{status_part}{rec_part}{fb_part}"
        )
        markers_out.append(
            {
                "lat": float(lat_v),
                "lon": float(lon_v),
                "radius_px": rad_px,
                "radius_meters": rad_m,
                "color": str(it.get("color") or "#DC2626"),
                "title": f"{nm} ({badge} · {compare_period})",
                "popup_html": popup_html,
            }
        )

    return markers_out, top5_out


def render_map_section(
    surveillance_container,
    *,
    hist_df: pd.DataFrame,
    district_df: pd.DataFrame,
    ward_df: pd.DataFrame,
    clusters_df: pd.DataFrame,
    hcmc_dist_preds_df: pd.DataFrame,
    gis_api: Dict[str, Any],
    is_officer: bool = False,
    officer_name: str = "",
    officer_profile: Any = None,
) -> None:
    """Render redesigned Section 2 with swapped Top-5 bar, scrollable map toolbar, preserved maps & X feed."""
    if hist_df is None or hist_df.empty:
        with surveillance_container:
            st.warning("Chưa tải được dữ liệu dịch tễ. Vui lòng kiểm tra file dữ liệu nguồn.")
        return

    with surveillance_container:
        st.markdown('<div id="sec-ban-do"></div>', unsafe_allow_html=True)
        kaf_layout.render_section_header(
            "2",
            "Bản đồ dịch sốt xuất huyết & Phản ánh cộng đồng",
            "Chạm điểm bất kỳ trên OpenStreetMap hoặc ArcGIS để xem chi tiết & ghim phản ánh trực tiếp.",
            anchor="sec-ban-do-head",
        )

        # Layout skeleton per Hinh_2_11_2: TOP 5 on top, Map Left + Scrollable Toolbar Right
        top5_slot = st.container()
        col_map, col_toolbar = st.columns([1.85, 1.0], gap="medium")

        # Prepare timeline choices (merge historical & official Excel years >= 2024; no Week selector)
        official_loader = gis_api.get("load_hcmc_official_cases") or hcmc_official_cases_service.load_hcmc_official_excel
        official_hcmc_ds = official_loader()
        official_years = [int(y) for y in (official_hcmc_ds.get("years") or []) if int(y) >= 2024]
        avail_years = sorted(
            set(hist_df["year"].dropna().unique().astype(int).tolist() + official_years),
            reverse=True,
        )
        filter_years = [y for y in avail_years if y >= 2024] or avail_years

        # =====================================================================
        # RIGHT COLUMN: SCROLLABLE MAP TOOLBAR (evaluates before rendering map)
        # =====================================================================
        with col_toolbar:
            with st.container(key="map_scrollable_toolbar"):
                st.markdown('<div class="dw-toolbar-header">🛠️ CÔNG CỤ BẢN ĐỒ</div>', unsafe_allow_html=True)

                platform = st.radio(
                    "Nền tảng bản đồ",
                    [_PLATFORM_ARCGIS, _PLATFORM_OSM],
                    index=0 if is_officer else 1,
                    key="map_engine_mode_radio",
                )
                is_arcgis = "ArcGIS" in platform
                if is_arcgis:
                    st.caption("Chỉ xem & phân tích: đối chiếu số ca nhiễm với yếu tố môi trường. Bấm vào vùng để mở bảng phân tích tương quan.")
                else:
                    st.caption("Bản đồ cộng đồng: chạm vị trí bất kỳ để ghim phản ánh & bình luận.")

                tb_mode = "🗺️ Bản đồ dịch"
                if not is_arcgis:
                    tb_mode = st.radio(
                        "Chế độ trọng tâm",
                        ["🗺️ Bản đồ dịch", "💬 Tập trung phản ánh"],
                        horizontal=True,
                        key="tb_view_mode",
                    )
                    prev_mode = st.session_state.get("_prev_tb_view_mode")
                    if prev_mode != tb_mode:
                        st.session_state["_prev_tb_view_mode"] = tb_mode
                        st.session_state["tb_layer_markers"] = tb_mode != "💬 Tập trung phản ánh"

                st.markdown("**1. Mốc thời gian**")
                sel_year = st.selectbox("📅 Năm:", filter_years, index=0, key="global_year_sel")
                df_y_all = hist_df[hist_df["year"] == sel_year]
                avail_months = sorted(df_y_all["month"].dropna().unique().astype(int)) if not df_y_all.empty else list(range(1, 13))
                default_m = max(avail_months) if avail_months else 12
                sel_month = st.select_slider(
                    "📆 Tháng:",
                    options=list(range(1, 13)),
                    value=default_m if 1 <= default_m <= 12 else 12,
                    key="global_month_sel",
                )

                st.markdown("**2. Cấp độ bản đồ**")
                granularity_level = st.radio(
                    "Chọn cấp độ hiển thị:",
                    [
                        "🛣️ Tuyến phố & Điểm nóng",
                        "🏘️ Phường / Xã",
                        "🏙️ Quận / Huyện",
                        "🇻🇳 Toàn quốc (34 Tỉnh/Thành)",
                    ],
                    index=0,
                    key="tb_granularity_level",
                )

                # Dynamic Level-Specific Region Filters inside Toolbar
                st.markdown("**3. Bộ lọc khu vực & nguy cơ**")
                sel_c_prov = "TP. Hồ Chí Minh"
                sel_c_dist = "Tất cả Quận/Huyện"
                sel_c_ward = "Tất cả Phường/Xã"
                risk_filter = "Tất cả mức"

                sel_w_prov = "TP. Hồ Chí Minh"
                sel_w_dist = "Tất cả Quận/Huyện"
                w_risk_filter = "Tất cả mức"

                sel_d_prov = "TP. Hồ Chí Minh"

                if granularity_level == "🛣️ Tuyến phố & Điểm nóng":
                    c_data = clusters_df.copy() if clusters_df is not None and not clusters_df.empty else pd.DataFrame()
                    c_provs = sorted(c_data["province"].dropna().unique().tolist()) if not c_data.empty and "province" in c_data.columns else ["TP. Hồ Chí Minh"]
                    def_c_idx = c_provs.index("TP. Hồ Chí Minh") if "TP. Hồ Chí Minh" in c_provs else 0
                    sel_c_prov = st.selectbox("📍 Tỉnh/Thành phố:", c_provs, index=def_c_idx, key="cluster_prov_sel")

                    c_in_p = c_data[c_data["province"] == sel_c_prov] if not c_data.empty and "province" in c_data.columns else pd.DataFrame()
                    dist_opts = ["Tất cả Quận/Huyện"] + (sorted(c_in_p["district"].dropna().unique().tolist()) if not c_in_p.empty and "district" in c_in_p.columns else [])
                    sel_c_dist = st.selectbox("🏙️ Quận/Huyện:", dist_opts, index=0, key="cluster_dist_sel")

                    c_in_d = c_in_p if sel_c_dist == "Tất cả Quận/Huyện" or c_in_p.empty else c_in_p[c_in_p["district"] == sel_c_dist]
                    ward_opts = ["Tất cả Phường/Xã"] + (sorted(c_in_d["ward"].dropna().unique().tolist()) if not c_in_d.empty and "ward" in c_in_d.columns else [])
                    sel_c_ward = st.selectbox("🏘️ Phường/Xã:", ward_opts, index=0, key="cluster_ward_sel")
                    risk_filter = st.selectbox("⚠️ Mức nguy cơ:", ["Tất cả mức", "Rất cao", "Cao", "Trung bình", "Thấp"], key="cluster_risk_sel")

                elif granularity_level == "🏘️ Phường / Xã":
                    w_data = ward_df.copy() if ward_df is not None and not ward_df.empty else pd.DataFrame()
                    w_provs = sorted(w_data["province"].dropna().unique().tolist()) if not w_data.empty and "province" in w_data.columns else ["TP. Hồ Chí Minh"]
                    def_w_idx = w_provs.index("TP. Hồ Chí Minh") if "TP. Hồ Chí Minh" in w_provs else 0
                    sel_w_prov = st.selectbox("📍 Tỉnh/Thành phố:", w_provs, index=def_w_idx, key="ward_prov_sel")

                    w_in_p = w_data[w_data["province"] == sel_w_prov] if not w_data.empty and "province" in w_data.columns else pd.DataFrame()
                    w_dist_opts = ["Tất cả Quận/Huyện"] + (sorted(w_in_p["district"].dropna().unique().tolist()) if not w_in_p.empty and "district" in w_in_p.columns else [])
                    sel_w_dist = st.selectbox("🏙️ Quận/Huyện:", w_dist_opts, index=0, key="ward_dist_sel")
                    w_risk_filter = st.selectbox("⚠️ Mức nguy cơ:", ["Tất cả mức", "Rất cao", "Cao", "Trung bình", "Thấp"], key="ward_risk_sel")

                elif granularity_level == "🏙️ Quận / Huyện":
                    d_data = district_df.copy() if district_df is not None and not district_df.empty else pd.DataFrame()
                    d_provs = sorted(d_data["province"].dropna().unique().tolist()) if not d_data.empty and "province" in d_data.columns else ["TP. Hồ Chí Minh"]
                    def_d_idx = d_provs.index("TP. Hồ Chí Minh") if "TP. Hồ Chí Minh" in d_provs else 0
                    sel_d_prov = st.selectbox("📍 Tỉnh/Thành phố:", d_provs, index=def_d_idx, key="dist_prov_sel")

                else:
                    st.caption("Đang hiển thị tổng quan 34 Tỉnh/Thành phố theo tháng đã chọn.")

                is_hcmc_view = (
                    (granularity_level == "🛣️ Tuyến phố & Điểm nóng" and "Hồ Chí Minh" in str(sel_c_prov))
                    or (granularity_level == "🏘️ Phường / Xã" and "Hồ Chí Minh" in str(sel_w_prov))
                    or (granularity_level == "🏙️ Quận / Huyện" and "Hồ Chí Minh" in str(sel_d_prov))
                )

                if is_arcgis:
                    st.markdown("**4. Phân tích Dịch tễ ↔ Môi trường**")
                    if is_hcmc_view:
                        st.info(
                            "🟠 **TP.HCM:** Tổng ca mắc hiển thị bằng **vòng tròn lớn màu cam đỏ** "
                            "(số liệu HCDC 2023–2026); điểm nóng hiển thị **% tăng/giảm** so với tháng trước."
                        )
                        case_metric = "Số ca thực tế"
                    else:
                        case_metric = st.radio(
                            "Chỉ số ca nhiễm (vòng tròn + nhãn)",
                            ["Số ca thực tế", "Suất mắc /100k dân"],
                            horizontal=True,
                            key="arc_case_metric",
                        )
                    env_labels = {
                        "rain": "🌧️ " + gis_metrics.ENV_METRICS["rain"],
                        "flood": "🌊 " + gis_metrics.ENV_METRICS["flood"],
                        "aedes": gis_metrics.ENV_METRICS["aedes"],
                        "density": gis_metrics.ENV_METRICS["density"],
                        "temp": gis_metrics.ENV_METRICS["temp"],
                        "humidity": gis_metrics.ENV_METRICS["humidity"],
                        "forecast": gis_metrics.ENV_METRICS["forecast"],
                    }
                    env_keys = list(env_labels.keys())
                    # Mặc định mở lên là Bản đồ mưa đẳng trị đa nguồn (hoặc Aedes/Mưa ở Toàn quốc)
                    env_default = 0
                    env_metric = st.selectbox(
                        "Lớp nền môi trường (1 lớp / thời điểm)",
                        env_keys,
                        index=env_default,
                        format_func=lambda k: env_labels[k],
                        key="arc_env_metric",
                    )
                    forecast_step = 1
                    if env_metric == "forecast":
                        forecast_step = st.selectbox("Kỳ dự báo AI", [1, 2, 3], format_func=lambda s: f"+{s} tháng", key="arc_forecast_step")
                    compare_label = st.radio(
                        "Cách đối chiếu",
                        ["Tách kênh 2D", "Kéo rèm (Swipe)"],
                        horizontal=True,
                        key="arc_compare_mode",
                        help="Có thể chuyển 3D song biến (cao = ca nhiễm, màu = môi trường) bằng nút 3D trên bản đồ.",
                    )
                    lag_label = st.radio(
                        "Độ trễ khí tượng",
                        ["Cùng tháng", "Trễ 1 tháng"],
                        horizontal=True,
                        index=1,
                        key="arc_lag",
                        help="Muỗi Aedes phản ứng với khí hậu tháng trước; mặc định đối chiếu với khí tượng trễ 1 tháng.",
                    )
                    arc_live = st.checkbox("📡 Nhiệt độ thời gian thực (Open-Meteo)", value=False, key="arc_live",
                                           help="Chỉ dùng để theo dõi hiện tại, không ghép với ca bệnh lịch sử.")
                    st.caption("Lớp tham chiếu (chỉ xem)")
                    arc_flood_overlay = st.checkbox("🌊 Phủ vùng ngập lụt (tím)", value=False, key="arc_ref_flood")
                    arc_rain_stations = st.checkbox(
                        "📍 Hiển thị tên 28 trạm mưa",
                        value=True,
                        key="arc_ref_rain_stations",
                    )
                    arc_hotspot = st.checkbox("✚ Điểm nóng HCDC", value=True, key="arc_ref_hotspot")
                    arc_buffer = st.checkbox("⭕ Vùng đệm Geodesic 500m", value=False, key="arc_ref_buffer")
                    arc_hist = st.checkbox("🔺 Ổ dịch lịch sử", value=False, key="arc_ref_hist")
                    arc_pins = st.checkbox("📌 Phản ánh cộng đồng (chỉ xem)", value=False, key="arc_ref_pins")
                    show_heatmap = True
                    show_geodesic = arc_buffer
                    show_markers = arc_hotspot
                else:
                    st.markdown("**4. Lớp bản đồ (Bật / Tắt)**")
                    st.session_state.setdefault("tb_layer_markers", True)
                    show_heatmap = st.checkbox("🎨 Màu nhiệt (Choropleth / Heatmap)", value=True, key="tb_layer_heat")
                    show_geodesic = st.checkbox("⭕ Vùng đệm Geodesic 500m", value=True, key="tb_layer_geo")
                    show_markers = st.checkbox("📌 Điểm nóng dịch tễ", key="tb_layer_markers")

                if not is_arcgis:
                    st.markdown("**5. Vị trí & Ghim nhanh**")
                    cur_loc = st.session_state.get("user_location") or {}
                    cur_label = str(cur_loc.get("label") or "")
                    loc_res = gis_api["location_btn"](
                        theme=ui.mode(),
                        current_label=cur_label,
                        key="user_loc_btn_comp",
                    )
                    if (
                        isinstance(loc_res, dict)
                        and loc_res.get("lat") is not None
                        and loc_res.get("ts") != st.session_state.get("_last_loc_ts")
                    ):
                        st.session_state["user_location"] = loc_res
                        st.session_state["_last_loc_ts"] = loc_res.get("ts")
                        st.rerun()

                    act_b1, act_b2 = st.columns(2, gap="small")
                    with act_b1:
                        if st.button("📌 Ghim tại đây", key="tb_btn_pin_here", use_container_width=True, type="primary"):
                            st.session_state["x_show_create_box"] = True
                            st.toast("Đã mở khung 'Tạo bài phản ánh mới' ngay bên dưới bản đồ!")
                            st.rerun()
                    with act_b2:
                        if st.button("🔄 Về mặc định", key="tb_btn_reset_map", use_container_width=True):
                            st.session_state.pop("user_location", None)
                            st.session_state.pop("selected_pin", None)
                            st.rerun()

        # =====================================================================
        # COMPUTE MAP LAYER DATA & TOP-5 ROWS FOR SELECTED LEVEL
        # =====================================================================
        province_coords: Dict[str, Tuple[float, float]] = gis_api["province_coords"]
        normalize_dist = gis_api["normalize_dist"]
        pins = gis_api["load_pins"]()
        cluster_actions = gis_api["load_cluster_actions"]()

        if not is_arcgis:
            case_metric, env_metric, forecast_step = "Số ca thực tế", "rain", 1
            compare_label, lag_label = "Tách kênh 2D", "Cùng tháng"
            arc_live = arc_hist = arc_pins = arc_buffer = arc_flood_overlay = arc_rain_stations = False
            arc_hotspot = True
        lag_months = 1 if lag_label == "Trễ 1 tháng" else 0
        _, target_wx_month = gis_metrics.shift_ym(int(sel_year), int(sel_month), -lag_months)
        hcmc_case_circle: Optional[Dict[str, Any]] = None
        if is_hcmc_view:
            hcmc_case_circle = hcmc_official_cases_service.get_hcmc_month_case_summary(
                int(sel_year),
                int(sel_month),
                dataset=official_hcmc_ds,
            )

        leaflet_hud_summary: Optional[Dict[str, Any]] = None
        leaflet_rain_stations: List[Dict[str, Any]] = []
        leaflet_flood_zones: Optional[Dict[str, Any]] = None
        flood_zones_summary: List[Dict[str, Any]] = []

        if is_arcgis:
            wx_lookup = _merged_weather(gis_api, int(sel_year), int(sel_month), lag_months)
            pop_prov, pop_dist = _build_pop_lookup(gis_api["load_pop3"](), normalize_dist)
        else:
            wx_lookup = gis_api["weather_lookup"](int(sel_year), int(sel_month))
            pop_prov, pop_dist = {}, {}
            if int(sel_year) >= 2026:
                pop_prov, pop_dist = _build_pop_lookup(gis_api["load_pop3"](), normalize_dist)
                rain_fn = gis_api.get("get_station_rain") or weather_multisource_service.get_station_rain_for_month
                rf_bundle = rain_fn(int(sel_year), int(sel_month), lag=1, scope="hcmc")
                leaflet_rain_stations = (rf_bundle or {}).get("stations") or []
                leaflet_flood_zones = weather_multisource_service.load_hcmc_flood_zones_enriched(
                    int(sel_year), int(sel_month), lag=1
                )
                if not is_hcmc_view:
                    leaflet_hud_summary = gis_decision_service.build_2026_hud_summary(
                        hist_df,
                        int(sel_year),
                        int(sel_month),
                        province="TP. Hồ Chí Minh",
                        partial_months=gis_decision_service.load_partial_months_metadata(),
                    )
            fz_for_radar = leaflet_flood_zones or weather_multisource_service.load_hcmc_flood_zones_enriched(
                int(sel_year), int(sel_month), lag=1
            )
            if isinstance(fz_for_radar, dict) and isinstance(fz_for_radar.get("features"), list):
                for zf in fz_for_radar["features"]:
                    zp = zf.get("properties") or {}
                    if zp.get("center_lat") is None or zp.get("center_lon") is None:
                        continue
                    flood_zones_summary.append(
                        {
                            "name": str(zp.get("name") or ""),
                            "district": str(zp.get("district") or ""),
                            "lat": float(zp["center_lat"]),
                            "lon": float(zp["center_lon"]),
                            "status_label": str(zp.get("status_label") or ""),
                            "est_depth_cm": _safe_int(zp.get("est_depth_cm"), 0),
                            "flood_score": _safe_float(zp.get("flood_score"), 0.0),
                        }
                    )

        def _ext(level_code: str, prov: str, dist: str = "Tất cả Quận/Huyện"):
            """Dữ liệu lớp mở rộng chỉ dựng cho ArcGIS (OSM không dùng)."""
            if not is_arcgis:
                return None
            return gis_api["build_ext_layers"](
                sel_year=int(sel_year),
                sel_month=int(sel_month),
                level_code=level_code,
                sel_prov=prov,
                sel_dist=dist,
                lag=lag_months,
                live=bool(arc_live),
            )

        def _ward_rows(prov: str) -> pd.DataFrame:
            if ward_df is None or ward_df.empty:
                return pd.DataFrame()
            return ward_df[(ward_df["year"] == sel_year) & (ward_df["month"] == sel_month) & (ward_df["province"] == prov)]

        def _ward_cases_and_badges(geo: Any, rows_df: pd.DataFrame, prov: str):
            """Số ca theo đa giác phường (khớp 'Phường X - Quận Y') + huy hiệu ca chưa gắn được phường."""
            feats = (geo or {}).get("features", [])
            if "Hồ Chí Minh" in prov:
                rows = rows_df[["ward", "district", "cases"]].to_dict("records") if not rows_df.empty else []
                cmap, unk, centers = gis_metrics.build_ward_case_maps(rows, feats, normalize_dist)
                badges = [
                    {"lat": centers[d][0], "lon": centers[d][1], "name": d, "cases": int(n)}
                    for d, n in unk.items()
                ]
                return cmap, badges
            total = int(rows_df["cases"].sum()) if not rows_df.empty else 0
            return {prov: total}, []

        map_title = ""
        center_lat, center_lon, zoom = 10.7769, 106.7009, 11
        view_key = f"MAP_{sel_year}_{sel_month}"
        markers: List[Dict[str, Any]] = []
        geojson_data: Any = None
        choropleth_values: Any = None
        extended_layers: Any = None
        top5_rows: List[Dict[str, Any]] = []
        top5_title = "TOP 5 — 5 khu vực cần chú ý"
        top5_subtitle = ""
        addressless_year_notice: Optional[str] = None

        def _apply_dasymetric_subset(
            full_choro: Dict[str, Dict[str, Any]],
            full_top: List[Dict[str, Any]],
            target_gj: Any,
            risk_f: str = "Tất cả mức",
            ward_f: str = "Tất cả Phường/Xã",
        ) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
            feat_keys = {_region_key(f) for f in (target_gj or {}).get("features", [])}
            sub_choro = {k: v for k, v in full_choro.items() if not feat_keys or k in feat_keys}
            if risk_f and risk_f != "Tất cả mức":
                rf_low = risk_f.strip().lower()
                sub_choro = {
                    k: v for k, v in sub_choro.items()
                    if str(v.get("risk_label") or "").strip().lower() == rf_low
                }
            if ward_f and ward_f != "Tất cả Phường/Xã":
                wf_low = ward_f.strip().lower()
                matched = {
                    k: v for k, v in sub_choro.items()
                    if wf_low in str(v.get("ward") or k).lower()
                }
                if matched:
                    sub_choro = matched
            allowed = set(sub_choro.keys())
            sub_top = [r for r in full_top if r.get("name") in allowed]
            return sub_choro, sub_top

        def _build_hcmc_choro(target_gj: Any, hotspot_res: Dict[str, Any], *, is_ward_level: bool):
            if not (target_gj and show_heatmap):
                return None
            choro = hcmc_official_cases_service.build_hcmc_region_trend_choro(
                target_gj,
                hotspot_res,
                wx_lookup=wx_lookup,
                normalize_dist=normalize_dist,
                is_ward_level=is_ward_level,
            )
            rf_stations = ((extended_layers or {}).get("rain_field") or {}).get("stations") if is_arcgis else leaflet_rain_stations
            f_zones = (extended_layers or {}).get("flood_zones_geojson") if is_arcgis else leaflet_flood_zones
            if is_arcgis or rf_stations or f_zones:
                choro = _enrich_region_values(
                    choro,
                    target_gj,
                    pop_prov=pop_prov,
                    pop_dist=pop_dist,
                    normalize_dist=normalize_dist,
                    rain_stations=rf_stations,
                    flood_zones=f_zones,
                    target_month=target_wx_month,
                )
            return choro

        def _hcmc_circle_subtitle(hotspot_res: Dict[str, Any]) -> str:
            c_txt = (
                f"Tổng TP.HCM: {hcmc_case_circle['cases_formatted']} ca ({hcmc_case_circle['sublabel']})"
                if hcmc_case_circle and hcmc_case_circle.get("has_data")
                else "Tổng TP.HCM: Chưa có số liệu"
            )
            fb_txt = " (đối chiếu lịch sử cùng kỳ)" if hotspot_res.get("is_historical_fallback") else ""
            return f"{c_txt} · Điểm nóng: % tăng/giảm {hotspot_res['ref_label']} so {hotspot_res['prev_label']}{fb_txt}"

        if granularity_level == "🛣️ Tuyến phố & Điểm nóng":
            extended_layers = _ext("L1", sel_c_prov, sel_c_dist)
            l1_base = gis_api["load_hcmc_ward_gj"]() if "Hồ Chí Minh" in sel_c_prov else None
            geojson_data = gis_api["filter_gj"](l1_base, sel_c_prov, sel_c_dist)

            if is_hcmc_view:
                hs_res = hcmc_official_cases_service.compute_hotspot_mom_changes(
                    clusters_df,
                    int(sel_year),
                    int(sel_month),
                    level="cluster",
                    province=sel_c_prov,
                    district_filter=sel_c_dist,
                    ward_filter=sel_c_ward,
                    risk_filter=risk_filter,
                    normalize_dist=normalize_dist,
                )
                markers, top5_rows = _build_hcmc_hotspot_markers_and_top5(
                    hs_res,
                    level_code="L1",
                    cluster_actions=cluster_actions,
                    show_geodesic=show_geodesic,
                    sel_year=int(sel_year),
                )
                choropleth_values = _build_hcmc_choro(geojson_data, hs_res, is_ward_level=True)
                map_title = f"Bản đồ Tổng ca TP.HCM & Biến động Điểm nóng — {sel_c_prov} (T{sel_month:02d}/{sel_year})"
                top5_title = f"TOP 5 — Điểm nóng biến động mạnh nhất ({sel_c_prov})"
                top5_subtitle = _hcmc_circle_subtitle(hs_res)
            else:
                c_sub = clusters_df.copy() if clusters_df is not None and not clusters_df.empty else pd.DataFrame()
                if not c_sub.empty:
                    if "year" in c_sub.columns:
                        has_year_rows = not c_sub[c_sub["year"] == sel_year].empty
                        ym = c_sub[(c_sub["year"] == sel_year) & (c_sub["month"] == sel_month)]
                        if not ym.empty or not has_year_rows:
                            c_sub = ym
                    if c_sub.empty and int(sel_year) >= 2026 and is_arcgis:
                        addressless_year_notice = (
                            f"Dữ liệu năm {sel_year} không có trường địa chỉ chi tiết. Trên ArcGIS, bạn vẫn đối chiếu được lớp môi trường {sel_year} "
                            "và dùng **🎯 Khoanh vùng 3711 (200m/500m)**."
                        )
                    if "province" in c_sub.columns and sel_c_prov:
                        c_sub = c_sub[c_sub["province"] == sel_c_prov]
                    if sel_c_dist != "Tất cả Quận/Huyện" and "district" in c_sub.columns:
                        c_sub = c_sub[c_sub["district"] == sel_c_dist]
                    if sel_c_ward != "Tất cả Phường/Xã" and "ward" in c_sub.columns:
                        c_sub = c_sub[c_sub["ward"] == sel_c_ward]
                    if risk_filter != "Tất cả mức" and "risk_level" in c_sub.columns:
                        c_sub = c_sub[c_sub["risk_level"].astype(str).str.contains(risk_filter, case=False, na=False)]

                    for _, r in c_sub.iterrows():
                        nm = str(r.get("name") or r.get("street_name") or r.get("ward") or "")
                        cs = _safe_int(r.get("cases"), 0)
                        rsk = str(r.get("risk_level", ""))
                        top5_rows.append({"name": nm, "value": cs, "level": rsk})
                        if pd.isna(r.get("lat")) or pd.isna(r.get("lon")):
                            continue
                        cid = str(r.get("cluster_id") or nm)
                        st_lbl = cluster_actions.get(cid, {}).get("status_label", "⏳ Theo dõi HCDC")
                        col_hex = _RISK_COLORS.get(rsk, "#DC2626")
                        rad_m = _safe_float(r.get("radius_meters"), 450.0) if show_geodesic else 0.0
                        rad_px = max(7, min(22, 6 + cs // 6))
                        popup = (
                            f"<b>{nm}</b><br/>Cấp: {r.get('level', '')} · {cs:,} ca<br/>"
                            f"Trạng thái: {st_lbl}<br/><small>{r.get('recommendation', '')}</small>"
                        )
                        markers.append(
                            {
                                "lat": float(r["lat"]),
                                "lon": float(r["lon"]),
                                "radius_px": rad_px,
                                "radius_meters": rad_m,
                                "color": col_hex,
                                "title": f"{nm} ({cs} ca · {st_lbl})",
                                "popup_html": popup,
                            }
                        )

                if geojson_data and show_heatmap:
                    l1_w = _ward_rows(sel_c_prov)
                    cases_map, badges = _ward_cases_and_badges(geojson_data, l1_w, sel_c_prov)
                    choropleth_values = gis_api["build_choro"](
                        geojson_data,
                        cases_map,
                        {},
                        {},
                        wx_lookup,
                        default_weather=wx_lookup.get(sel_c_prov),
                        scope="province",
                    )
                    if is_arcgis:
                        rf_stations = ((extended_layers or {}).get("rain_field") or {}).get("stations")
                        f_zones = (extended_layers or {}).get("flood_zones_geojson")
                        choropleth_values = _enrich_region_values(
                            choropleth_values,
                            geojson_data,
                            pop_prov=pop_prov,
                            pop_dist=pop_dist,
                            normalize_dist=normalize_dist,
                            rain_stations=rf_stations,
                            flood_zones=f_zones,
                            target_month=target_wx_month,
                        )
                        if isinstance(extended_layers, dict):
                            extended_layers = dict(extended_layers, unknown_ward_badges=badges)
                map_title = f"Bản đồ Khoanh vùng Ổ dịch & Tuyến phố — {sel_c_prov} (T{sel_month:02d}/{sel_year})"
                top5_title = f"TOP 5 — Tuyến phố / Điểm nóng cần chú ý ({sel_c_prov})"

            center_lat, center_lon = _extract_lat_lon(province_coords.get(sel_c_prov))
            zoom = 13 if sel_c_dist != "Tất cả Quận/Huyện" else (12 if (is_arcgis and env_metric == "flood") else (10 if (is_arcgis and env_metric == "rain" and "Hồ Chí Minh" in sel_c_prov) else 11))
            if is_arcgis and sel_c_dist == "Tất cả Quận/Huyện" and "Hồ Chí Minh" in sel_c_prov:
                if env_metric == "rain":
                    center_lat, center_lon = 10.82, 106.82
                elif env_metric == "flood":
                    center_lat, center_lon = 10.795, 106.685
            view_key = f"L1_{sel_year}_{sel_month}_{sel_c_prov}_{sel_c_dist}"

        elif granularity_level == "🏘️ Phường / Xã":
            extended_layers = _ext("L2", sel_w_prov, sel_w_dist)
            l2_base = gis_api["load_hcmc_ward_gj"]() if "Hồ Chí Minh" in sel_w_prov else None
            geojson_data = gis_api["filter_gj"](l2_base, sel_w_prov, sel_w_dist)

            if is_hcmc_view:
                hs_res = hcmc_official_cases_service.compute_hotspot_mom_changes(
                    ward_df,
                    int(sel_year),
                    int(sel_month),
                    level="ward",
                    province=sel_w_prov,
                    district_filter=sel_w_dist,
                    risk_filter=w_risk_filter,
                    normalize_dist=normalize_dist,
                )
                markers, top5_rows = _build_hcmc_hotspot_markers_and_top5(
                    hs_res,
                    level_code="L2",
                    cluster_actions=cluster_actions,
                    show_geodesic=False,
                    sel_year=int(sel_year),
                )
                choropleth_values = _build_hcmc_choro(geojson_data, hs_res, is_ward_level=True)
                map_title = f"Bản đồ Tổng ca TP.HCM & Biến động Phường/Xã — {sel_w_prov} (T{sel_month:02d}/{sel_year})"
                top5_title = f"TOP 5 — Phường / Xã biến động mạnh nhất ({sel_w_prov})"
                top5_subtitle = _hcmc_circle_subtitle(hs_res)
            else:
                w_sub = ward_df.copy() if ward_df is not None and not ward_df.empty else pd.DataFrame()
                if not w_sub.empty:
                    w_sub = w_sub[(w_sub["year"] == sel_year) & (w_sub["month"] == sel_month)]
                if w_sub.empty and int(sel_year) >= 2026 and is_arcgis:
                    addressless_year_notice = (
                        f"Dữ liệu năm {sel_year} không có trường địa chỉ chi tiết. Trên ArcGIS, bạn vẫn xem được các lớp môi trường {sel_year} "
                        "và dùng **🎯 Khoanh vùng 3711 (200m/500m)**."
                    )
                if not w_sub.empty:
                    if "province" in w_sub.columns and sel_w_prov:
                        w_sub = w_sub[w_sub["province"] == sel_w_prov]
                    if sel_w_dist != "Tất cả Quận/Huyện" and "district" in w_sub.columns:
                        w_sub = w_sub[w_sub["district"] == sel_w_dist]
                    if w_risk_filter != "Tất cả mức" and "risk_level" in w_sub.columns:
                        w_sub = w_sub[w_sub["risk_level"].astype(str).str.contains(w_risk_filter, case=False, na=False)]

                    for _, r in w_sub.iterrows():
                        wn = str(r.get("ward", ""))
                        cs = _safe_int(r.get("cases"), 0)
                        rsk = str(r.get("risk_level", ""))
                        top5_rows.append({"name": f"{wn} ({r.get('district', '')})", "value": cs, "level": rsk})
                        if pd.isna(r.get("lat")) or pd.isna(r.get("lon")):
                            continue
                        col_hex = _RISK_COLORS.get(rsk, "#EA580C")
                        markers.append(
                            {
                                "lat": float(r["lat"]),
                                "lon": float(r["lon"]),
                                "radius_px": max(6, min(20, 5 + cs // 5)),
                                "radius_meters": 0,
                                "color": col_hex,
                                "title": f"{wn} ({cs} ca)",
                                "popup_html": f"<b>{wn}</b> ({r.get('district', '')})<br/>Số ca: {cs:,} · Nguy cơ: {rsk}",
                            }
                        )

                if geojson_data and show_heatmap:
                    l2_all = _ward_rows(sel_w_prov)
                    w_cases_map, badges = _ward_cases_and_badges(geojson_data, l2_all, sel_w_prov)
                    choropleth_values = gis_api["build_choro"](
                        geojson_data,
                        w_cases_map,
                        {},
                        {},
                        wx_lookup,
                        default_weather=wx_lookup.get(sel_w_prov),
                        scope="province",
                    )
                    if is_arcgis:
                        rf_stations = ((extended_layers or {}).get("rain_field") or {}).get("stations")
                        f_zones = (extended_layers or {}).get("flood_zones_geojson")
                        choropleth_values = _enrich_region_values(
                            choropleth_values,
                            geojson_data,
                            pop_prov=pop_prov,
                            pop_dist=pop_dist,
                            normalize_dist=normalize_dist,
                            rain_stations=rf_stations,
                            flood_zones=f_zones,
                            target_month=target_wx_month,
                        )
                        if isinstance(extended_layers, dict):
                            extended_layers = dict(extended_layers, unknown_ward_badges=badges)
                map_title = f"Bản đồ Ca nhiễm Cấp Phường/Xã — {sel_w_prov} (T{sel_month:02d}/{sel_year})"
                top5_title = f"TOP 5 — Phường / Xã cần chú ý ({sel_w_prov})"

            center_lat, center_lon = _extract_lat_lon(province_coords.get(sel_w_prov))
            zoom = 12 if sel_w_dist != "Tất cả Quận/Huyện" else (12 if (is_arcgis and env_metric == "flood") else (10 if (is_arcgis and env_metric == "rain" and "Hồ Chí Minh" in sel_w_prov) else 11))
            if is_arcgis and sel_w_dist == "Tất cả Quận/Huyện" and "Hồ Chí Minh" in sel_w_prov:
                if env_metric == "rain":
                    center_lat, center_lon = 10.82, 106.82
                elif env_metric == "flood":
                    center_lat, center_lon = 10.795, 106.685
            view_key = f"L2_{sel_year}_{sel_month}_{sel_w_prov}_{sel_w_dist}"

        elif granularity_level == "🏙️ Quận / Huyện":
            extended_layers = _ext("L3", sel_d_prov)
            if is_hcmc_view:
                geojson_data = gis_api["load_hcmc_dist_gj"]()
                hs_res = hcmc_official_cases_service.compute_hotspot_mom_changes(
                    district_df,
                    int(sel_year),
                    int(sel_month),
                    level="district",
                    province=sel_d_prov,
                    normalize_dist=normalize_dist,
                )
                markers, top5_rows = _build_hcmc_hotspot_markers_and_top5(
                    hs_res,
                    level_code="L3",
                    cluster_actions=cluster_actions,
                    show_geodesic=False,
                    sel_year=int(sel_year),
                )
                choropleth_values = _build_hcmc_choro(geojson_data, hs_res, is_ward_level=False)
                map_title = f"Bản đồ Tổng ca TP.HCM & Biến động Quận/Huyện — {sel_d_prov} (T{sel_month:02d}/{sel_year})"
                top5_title = f"TOP 5 — Quận / Huyện biến động mạnh nhất ({sel_d_prov})"
                top5_subtitle = _hcmc_circle_subtitle(hs_res)
            else:
                d_sub = district_df.copy() if district_df is not None and not district_df.empty else pd.DataFrame()
                d_cases_map: Dict[str, int] = {}
                d_inc_map: Dict[str, float] = {}
                if not d_sub.empty:
                    d_sub = d_sub[(d_sub["year"] == sel_year) & (d_sub["month"] == sel_month)]
                if d_sub.empty and int(sel_year) >= 2026 and is_arcgis:
                    addressless_year_notice = (
                        f"Dữ liệu năm {sel_year} không có trường địa chỉ chi tiết. Trên ArcGIS, bạn vẫn xem được các lớp môi trường {sel_year} "
                        "và dùng **🎯 Khoanh vùng 3711 (200m/500m)**."
                    )
                if not d_sub.empty:
                    if "province" in d_sub.columns and sel_d_prov:
                        d_sub = d_sub[d_sub["province"] == sel_d_prov]
                    for _, r in d_sub.iterrows():
                        dname = str(r.get("district", ""))
                        norm_dn = normalize_dist(dname)
                        cs = _safe_int(r.get("cases"), 0)
                        inc = _safe_float(r.get("incidence_rate"), 0.0)
                        d_cases_map[norm_dn] = d_cases_map.get(norm_dn, 0) + cs
                        d_inc_map[norm_dn] = d_inc_map.get(norm_dn, 0.0) + inc
                        top5_rows.append({"name": dname, "value": cs})
                        if pd.isna(r.get("lat")) or pd.isna(r.get("lon")):
                            continue
                        markers.append(
                            {
                                "lat": float(r["lat"]),
                                "lon": float(r["lon"]),
                                "radius_px": max(7, min(22, 6 + cs // 10)),
                                "radius_meters": 0,
                                "color": "#DC2626" if cs >= 40 else "#D97706",
                                "title": f"{dname} ({cs} ca)",
                                "popup_html": f"<b>{dname}</b><br/>Số ca: {cs:,} · Tỷ lệ/100k: {inc:.1f}",
                            }
                        )

                geojson_data = gis_api["filter_gj"](None, sel_d_prov)
                if geojson_data and show_heatmap:
                    tot_c = sum(d_cases_map.values())
                    avg_i = sum(d_inc_map.values()) / max(1, len(d_inc_map))
                    choropleth_values = gis_api["build_choro"](
                        geojson_data,
                        {sel_d_prov: tot_c},
                        {},
                        {sel_d_prov: avg_i},
                        wx_lookup,
                        default_weather=wx_lookup.get(sel_d_prov),
                        scope="province",
                    )

                if is_arcgis and choropleth_values:
                    rf_stations = ((extended_layers or {}).get("rain_field") or {}).get("stations")
                    f_zones = (extended_layers or {}).get("flood_zones_geojson")
                    choropleth_values = _enrich_region_values(
                        choropleth_values,
                        geojson_data,
                        pop_prov=pop_prov,
                        pop_dist=pop_dist,
                        normalize_dist=normalize_dist,
                        rain_stations=rf_stations,
                        flood_zones=f_zones,
                        target_month=target_wx_month,
                    )
                map_title = f"Bản đồ Dịch tễ Cấp Quận/Huyện — {sel_d_prov} (T{sel_month:02d}/{sel_year})"
                top5_title = f"TOP 5 — Quận / Huyện cần chú ý ({sel_d_prov})"

            center_lat, center_lon = _extract_lat_lon(province_coords.get(sel_d_prov))
            zoom = 12 if (is_arcgis and env_metric == "flood" and "Hồ Chí Minh" in sel_d_prov) else 10
            if is_arcgis and "Hồ Chí Minh" in sel_d_prov:
                if env_metric == "rain":
                    center_lat, center_lon = 10.82, 106.82
                elif env_metric == "flood":
                    center_lat, center_lon = 10.795, 106.685
            view_key = f"L3_{sel_year}_{sel_month}_{sel_d_prov}"

        else:
            df_m = hist_df[(hist_df["year"] == sel_year) & (hist_df["month"] == sel_month)]
            p_cases_map: Dict[str, int] = {}
            p_inc_map: Dict[str, float] = {}
            for _, r in df_m.iterrows():
                pn = str(r.get("province", ""))
                cs = _safe_int(r.get("cases"), 0)
                inc = _safe_float(r.get("incidence_rate"), 0.0)
                p_cases_map[pn] = p_cases_map.get(pn, 0) + cs
                p_inc_map[pn] = inc
                top5_rows.append({"name": pn, "value": cs})
                if pn in province_coords:
                    plat, plon = _extract_lat_lon(province_coords[pn])
                    markers.append(
                        {
                            "lat": float(plat),
                            "lon": float(plon),
                            "radius_px": max(6, min(22, 5 + cs // 30)),
                            "radius_meters": 0,
                            "color": "#B91C1C" if cs >= 200 else "#D97706",
                            "title": f"{pn} ({cs:,} ca)",
                            "popup_html": f"<b>{pn}</b><br/>Số ca T{sel_month:02d}/{sel_year}: {cs:,} ca",
                        }
                    )

            vn_gj_path = gis_api["vn_geojson_path"]
            geojson_data = gis_api["load_vn_gj"](vn_gj_path)
            if geojson_data and show_heatmap:
                choropleth_values = gis_api["build_choro"](
                    geojson_data,
                    p_cases_map,
                    {},
                    p_inc_map,
                    wx_lookup,
                    scope="province",
                )
            extended_layers = _ext("L4", "")
            if is_arcgis and choropleth_values:
                rf_stations = ((extended_layers or {}).get("rain_field") or {}).get("stations")
                choropleth_values = _enrich_region_values(
                    choropleth_values,
                    geojson_data,
                    pop_prov=pop_prov,
                    pop_dist=pop_dist,
                    normalize_dist=normalize_dist,
                    rain_stations=rf_stations,
                    target_month=target_wx_month,
                    is_national=True,
                )
            center_lat, center_lon, zoom = 15.5, 107.8, 6
            map_title = f"Bản đồ Ca nhiễm Toàn quốc (34 Tỉnh/Thành) — Tháng {sel_month:02d}/{sel_year}"
            view_key = f"L4_{sel_year}_{sel_month}"
            top5_title = f"TOP 5 — Tỉnh / Thành phố cần chú ý (T{sel_month:02d}/{sel_year})"

        # Respect Toolbar Layer Checkboxes cleanly without altering Map Engines
        if not show_markers:
            markers = []
        if not show_heatmap:
            choropleth_values = None

        arcgis_config: Dict[str, Any] = {}
        if is_arcgis:
            arcgis_config = {
                "env_metric": env_metric,
                "case_metric": "incidence" if case_metric.startswith("Suất") else "cases",
                "compare_mode": "swipe" if compare_label.startswith("Kéo") else "channel",
                "forecast_step": int(forecast_step),
                "lag": lag_months,
                "live": bool(arc_live),
                "period_label": f"T{int(sel_month):02d}/{int(sel_year)}",
                "show": {
                    "hotspot": bool(arc_hotspot),
                    "buffer": bool(arc_buffer),
                    "hist": bool(arc_hist),
                    "pins": bool(arc_pins),
                    "flood_overlay": bool(arc_flood_overlay),
                    "rain_stations": bool(arc_rain_stations),
                },
            }

        # Center map if user clicked "Xem trên bản đồ" on a social pin post
        sel_pin = st.session_state.get("selected_pin")
        if isinstance(sel_pin, dict) and sel_pin.get("lat") and sel_pin.get("lon"):
            center_lat = float(sel_pin["lat"])
            center_lon = float(sel_pin["lon"])
            zoom = max(zoom, 14)

        # =====================================================================
        # RENDER SWAPPED TOP-5 BAR ON TOP + MAP ON LEFT
        # =====================================================================
        with top5_slot:
            ui_redesign_components.render_top5_attention_bar(
                top5_rows,
                unit="ca",
                section_title=top5_title,
                table_key=f"dw_all_regions_{view_key}",
                subtitle_note=top5_subtitle,
            )

        with col_map:
            if addressless_year_notice:
                st.info(f"ℹ️ {addressless_year_notice}")
            with st.container(key="bento_main_map_card"):
                gis_api["render_map"](
                    title=map_title,
                    center_lat=center_lat,
                    center_lon=center_lon,
                    zoom=zoom,
                    view_key=view_key,
                    markers=markers,
                    geojson_data=geojson_data,
                    choropleth_values=choropleth_values,
                    extended_layers=extended_layers,
                    arcgis_config=arcgis_config,
                    hud_summary=leaflet_hud_summary,
                    hcmc_case_circle=hcmc_case_circle,
                    period_meta={
                        "year": int(sel_year),
                        "month": int(sel_month),
                        "period_label": f"T{int(sel_month):02d}/{int(sel_year)}",
                        "level": granularity_level,
                    },
                    flood_zones_summary=flood_zones_summary,
                )

        # =====================================================================
        # BOTTOM: 3 LEGEND CARDS + X-STYLE SOCIAL COMMUNITY FEED
        # =====================================================================
        ui_redesign_components.render_map_bottom_legend_cards()
        ui_redesign_components.render_social_x_feed(
            pins=pins,
            is_officer=is_officer,
            officer_name=officer_name,
            officer_profile=officer_profile,
        )
