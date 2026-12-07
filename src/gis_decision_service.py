"""
gis_decision_service.py
=======================
Lõi tính toán Hỗ trợ Ra quyết định Không gian (GIS-SDSS) cho giám sát & phòng chống
Sốt xuất huyết (không phụ thuộc Streamlit để kiểm thử đơn vị độc lập):
- Phân rã không gian đa nhân tố (Dasymetric Risk Allocation) cho dữ liệu 2026 ẩn danh địa chỉ.
- Tổng hợp HUD số liệu ca mắc 2026 (tích lũy năm, tháng hiện tại, % thay đổi & tháng partial).
- Phân tích giao cắt không gian khoanh vùng ổ dịch chuẩn 3711/QĐ-BYT (200m lõi / 500m đệm).
- Mô phỏng hiệu quả can thiệp "What-if" 48 giờ (Re sau phun ULV & diệt lăng quăng).
- Sinh câu hỏi ngữ cảnh GIS gửi sang Trợ lý AI Gemini.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd

try:
    from . import gis_metrics, paths
    from .gis_mapper import normalize_hcmc_district_name
    from .mongo_data_service import mongo_data_service
except ImportError:
    import gis_metrics
    import paths
    from gis_mapper import normalize_hcmc_district_name
    try:
        from mongo_data_service import mongo_data_service
    except ImportError:
        mongo_data_service = None

try:
    from shapely.geometry import Point as _ShapelyPoint, shape as _shapely_shape
    from shapely.ops import transform as _shapely_transform
    _HAS_SHAPELY = True
except Exception:
    _HAS_SHAPELY = False


_EARTH_RADIUS_M = 6371008.8
_DEFAULT_HOUSEHOLD_SIZE = 3.6
_ULV_LITERS_PER_HA_PER_ROUND = 0.5
_ULV_ROUNDS = 2
_HOUSEHOLDS_PER_LARVICIDE_TEAM = 50


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or pd.isna(val):
            return default
        return float(val)
    except Exception:
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or pd.isna(val):
            return default
        return int(round(float(val)))
    except Exception:
        return default


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Khoảng cách đường chim bay (mét) trên mặt cầu WGS84."""
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    d_phi = math.radians(float(lat2) - float(lat1))
    d_lam = math.radians(float(lon2) - float(lon1))
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lam / 2.0) ** 2)
    )
    return 2.0 * _EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def classify_risk_score_100(score: float) -> Dict[str, str]:
    """Phân tầng điểm nguy cơ tổng hợp (0–100) thành 4 mức màu & nhãn rõ ràng."""
    s = float(score or 0.0)
    if s >= 75.0:
        return {
            "tier_key": "very_high",
            "risk_label": "Rất cao",
            "risk_color": "#B91C1C",
            "badge": "🔴 Rất cao",
        }
    if s >= 55.0:
        return {
            "tier_key": "high",
            "risk_label": "Cao",
            "risk_color": "#EA580C",
            "badge": "🟠 Cao",
        }
    if s >= 35.0:
        return {
            "tier_key": "medium",
            "risk_label": "Trung bình",
            "risk_color": "#D97706",
            "badge": "🟡 Trung bình",
        }
    return {
        "tier_key": "low",
        "risk_label": "Thấp",
        "risk_color": "#0F766E",
        "badge": "🟢 Thấp",
    }


def load_partial_months_metadata(path_obj: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Đọc metadata các tháng chưa đủ ngày nhập liệu (MongoDB ưu tiên, fallback partial_months.json)."""
    if path_obj is not None and Path(path_obj).exists():
        try:
            data = json.loads(Path(path_obj).read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    if mongo_data_service and mongo_data_service.is_connected:
        doc = mongo_data_service.load_json_document("partial_months")
        if isinstance(doc, list):
            return doc
    target = path_obj or (getattr(paths, "PROCESSED_DIR", Path("data/processed")) / "partial_months.json")
    try:
        if target and Path(target).exists():
            data = json.loads(Path(target).read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def build_2026_hud_summary(
    hist_df: Optional[pd.DataFrame],
    year: int,
    month: int,
    province: str = "TP. Hồ Chí Minh",
    partial_months: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Tổng hợp số liệu ca mắc thực tế cho HUD nổi 3 bong bóng trên bản đồ Leaflet."""
    yr = int(year)
    mo = int(month)
    prev_y, prev_m = gis_metrics.shift_ym(yr, mo, -1)

    month_cases = 0
    ytd_cases = 0
    prev_cases = 0

    if hist_df is not None and not hist_df.empty and {"year", "month", "cases"}.issubset(hist_df.columns):
        work = hist_df.copy()
        if "province" in work.columns and province:
            work = work[work["province"].astype(str) == province]
        work["year_i"] = pd.to_numeric(work["year"], errors="coerce")
        work["month_i"] = pd.to_numeric(work["month"], errors="coerce")
        work["cases_f"] = pd.to_numeric(work["cases"], errors="coerce").fillna(0.0)

        curr_rows = work[(work["year_i"] == yr) & (work["month_i"] == mo)]
        month_cases = int(round(float(curr_rows["cases_f"].sum())))

        ytd_rows = work[(work["year_i"] == yr) & (work["month_i"] <= mo)]
        ytd_cases = int(round(float(ytd_rows["cases_f"].sum())))

        prev_rows = work[(work["year_i"] == prev_y) & (work["month_i"] == prev_m)]
        prev_cases = int(round(float(prev_rows["cases_f"].sum())))

    if partial_months is None:
        partial_months = load_partial_months_metadata()

    matched_partial = None
    for pm in partial_months or []:
        if (
            str(pm.get("province") or "") == province
            and _safe_int(pm.get("year"), -1) == yr
            and _safe_int(pm.get("month"), -1) == mo
        ):
            matched_partial = pm
            break

    is_partial = matched_partial is not None
    observed_days = _safe_int(matched_partial.get("observed_days"), 0) if matched_partial else None
    days_in_month = _safe_int(matched_partial.get("days_in_month"), 0) if matched_partial else None
    prorated_cases = _safe_int(matched_partial.get("prorated_cases"), 0) if matched_partial else None

    comp_curr = float(prorated_cases) if (is_partial and prorated_cases is not None and prorated_cases > 0) else float(month_cases)
    mom_change_pct: Optional[float] = None
    if prev_cases > 0:
        mom_change_pct = round(((comp_curr - float(prev_cases)) / float(prev_cases)) * 100.0, 1)

    return {
        "province": province,
        "year": yr,
        "month": mo,
        "period_label": f"T{mo:02d}/{yr}",
        "ytd_cases": ytd_cases,
        "month_cases": month_cases,
        "prev_month_label": f"T{prev_m:02d}/{prev_y}",
        "prev_cases": prev_cases,
        "mom_change_pct": mom_change_pct,
        "is_partial": bool(is_partial),
        "observed_days": observed_days,
        "days_in_month": days_in_month,
        "prorated_cases": prorated_cases,
        "is_addressless_mode": True,
    }


def _feature_key_and_center(feat: Dict[str, Any]) -> Tuple[str, bool, float, float]:
    props = feat.get("properties") or {}
    is_ward = bool(props.get("ward"))
    key = str(props.get("adm1_name1") or props.get("ward") or "") if is_ward else str(
        props.get("district") or props.get("adm1_name1") or "Khu vực"
    )
    if props.get("center_lat") is not None and props.get("center_lon") is not None:
        return key, is_ward, float(props["center_lat"]), float(props["center_lon"])

    geom = feat.get("geometry") or {}
    coords = geom.get("coordinates") or []
    gtype = geom.get("type")
    ring = None
    if gtype == "Polygon" and coords:
        ring = coords[0]
    elif gtype == "MultiPolygon" and coords and coords[0]:
        ring = coords[0][0]
    if ring:
        lons = [float(pt[0]) for pt in ring if len(pt) >= 2]
        lats = [float(pt[1]) for pt in ring if len(pt) >= 2]
        if lats and lons:
            return key, is_ward, sum(lats) / len(lats), sum(lons) / len(lons)
    return key, is_ward, 10.7769, 106.7009


def _pin_status_weight(status: Any) -> float:
    st = str(status or "pending").lower().strip()
    if st == "verified":
        return 1.4
    if st == "spraying":
        return 1.2
    if st == "resolved":
        return 0.35
    if st == "spam":
        return 0.0
    return 1.0


def compute_dasymetric_2026_allocation(
    geojson: Optional[Dict[str, Any]],
    *,
    total_city_cases: int,
    sel_year: int,
    sel_month: int,
    ward_df: Optional[pd.DataFrame] = None,
    district_df: Optional[pd.DataFrame] = None,
    pop_dist: Optional[Dict[str, Dict[str, float]]] = None,
    rain_stations: Optional[List[Dict[str, Any]]] = None,
    flood_zones: Optional[Dict[str, Any]] = None,
    pins: Optional[List[Dict[str, Any]]] = None,
    normalize_dist=None,
    gamma: float = 1.5,
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    """Phân rã không gian đa nhân tố (Dasymetric Risk Allocation) bảo toàn tổng ca TP.HCM.

    Kết hợp 4 nhân tố:
    - 40% lịch sử dịch tễ cùng mùa 2024–2025 (làm mượt Laplace; phường thiếu dữ liệu kế thừa quận x0.7)
    - 30% môi trường 2026 trễ 1 tháng (60% Aedes từ IDW 28 trạm + 40% ngập lụt)
    - 15% áp lực mật độ dân số 2025
    - 15% tín hiệu ghim GPS cộng đồng đang hoạt động (suy giảm Gaussian; tự chuẩn hóa lại nếu chưa có ghim)
    """
    feats = (geojson or {}).get("features") or []
    if not feats:
        return {}, []

    norm_fn = normalize_dist or normalize_hcmc_district_name
    yr = int(sel_year)
    mo = int(sel_month)
    _, target_wx_month = gis_metrics.shift_ym(yr, mo, -1)
    season_months = {((mo - 2) % 12) + 1, mo, (mo % 12) + 1}

    # --- 1. Chuẩn bị tra cứu lịch sử Quận/Huyện & Phường/Xã (< sel_year) ---
    dist_h_map: Dict[str, float] = {}
    dist_has_hist: Dict[str, bool] = {}
    if district_df is not None and not district_df.empty and "cases" in district_df.columns:
        d_work = district_df.copy()
        if "province" in d_work.columns:
            d_work = d_work[d_work["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
        if "year" in d_work.columns:
            d_work = d_work[pd.to_numeric(d_work["year"], errors="coerce") < yr]
        if not d_work.empty:
            d_work["_dn"] = d_work["district"].apply(norm_fn)
            d_work["_m"] = pd.to_numeric(d_work["month"], errors="coerce")
            d_work["_y"] = pd.to_numeric(d_work["year"], errors="coerce")
            d_work["_c"] = pd.to_numeric(d_work["cases"], errors="coerce").fillna(0.0)
            all_ym_slots = max(1, int(d_work[["_y", "_m"]].drop_duplicates().shape[0]))
            season_ym_slots = max(
                1,
                int(d_work[d_work["_m"].isin(season_months)][["_y", "_m"]].drop_duplicates().shape[0]),
            )
            for dn, grp in d_work.groupby("_dn"):
                c_season = float(grp[grp["_m"].isin(season_months)]["_c"].sum()) / float(season_ym_slots)
                c_annual = float(grp["_c"].sum()) / float(all_ym_slots)
                dist_h_map[str(dn)] = 0.6 * c_season + 0.4 * c_annual + 0.25
                dist_has_hist[str(dn)] = True

    ward_h_map: Dict[Tuple[str, str], float] = {}
    if ward_df is not None and not ward_df.empty and "cases" in ward_df.columns:
        w_work = ward_df.copy()
        if "province" in w_work.columns:
            w_work = w_work[w_work["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
        if "year" in w_work.columns:
            w_work = w_work[pd.to_numeric(w_work["year"], errors="coerce") < yr]
        w_work["_ward_clean"] = w_work["ward"].fillna("").astype(str).str.strip()
        w_work = w_work[~w_work["_ward_clean"].isin(gis_metrics.UNKNOWN_WARD_LABELS)]
        if not w_work.empty:
            w_work["_dn"] = w_work["district"].apply(norm_fn)
            w_work["_wn"] = w_work["_ward_clean"].str.lower()
            w_work["_m"] = pd.to_numeric(w_work["month"], errors="coerce")
            w_work["_y"] = pd.to_numeric(w_work["year"], errors="coerce")
            w_work["_c"] = pd.to_numeric(w_work["cases"], errors="coerce").fillna(0.0)
            all_w_slots = max(1, int(w_work[["_y", "_m"]].drop_duplicates().shape[0]))
            season_w_slots = max(
                1,
                int(w_work[w_work["_m"].isin(season_months)][["_y", "_m"]].drop_duplicates().shape[0]),
            )
            for (dn, wn), grp in w_work.groupby(["_dn", "_wn"]):
                c_season = float(grp[grp["_m"].isin(season_months)]["_c"].sum()) / float(season_w_slots)
                c_annual = float(grp["_c"].sum()) / float(all_w_slots)
                ward_h_map[(str(dn), str(wn))] = 0.6 * c_season + 0.4 * c_annual + 0.25

    # --- 2. Chuẩn bị vùng ngập & ghim cộng đồng ---
    zone_by_dist: Dict[str, List[Dict[str, Any]]] = {}
    all_flood_pts: List[Dict[str, Any]] = []
    if flood_zones and isinstance(flood_zones.get("features"), list):
        for zf in flood_zones["features"]:
            zp = zf.get("properties") or {}
            dn = norm_fn(zp.get("district", ""))
            if dn:
                zone_by_dist.setdefault(dn, []).append(zp)
            if zp.get("center_lat") is not None and zp.get("center_lon") is not None:
                all_flood_pts.append(zp)

    active_pins: List[Dict[str, Any]] = []
    for p in pins or []:
        if p.get("hidden") or str(p.get("status") or "").lower() == "spam":
            continue
        if p.get("lat") is None or p.get("lon") is None:
            continue
        try:
            active_pins.append({
                "lat": float(p["lat"]),
                "lon": float(p["lon"]),
                "weight": _pin_status_weight(p.get("status")),
            })
        except (TypeError, ValueError):
            continue

    # --- 3. Thu thập thông số thô cho từng đa giác ---
    raw_items: List[Dict[str, Any]] = []
    pop_map = pop_dist or {}
    for feat in feats:
        props = feat.get("properties") or {}
        key, is_ward, c_lat, c_lon = _feature_key_and_center(feat)
        if not key:
            continue
        dist_raw = str(props.get("district") or props.get("adm1_name1") or "")
        dist_norm = norm_fn(dist_raw)
        ward_name = str(props.get("ward") or "").strip()
        is_split = bool(props.get("is_ward_split", True)) if is_ward else False

        # (a) Lịch sử
        has_direct_hist = False
        if is_ward and is_split:
            w_key = (dist_norm, ward_name.lower())
            if w_key in ward_h_map:
                h_raw = ward_h_map[w_key]
                has_direct_hist = True
            else:
                h_raw = 0.7 * dist_h_map.get(dist_norm, 0.25)
                if h_raw < 0.25:
                    h_raw = 0.25
        else:
            h_raw = dist_h_map.get(dist_norm, 0.25)
            has_direct_hist = dist_has_hist.get(dist_norm, False)

        # (b) Môi trường 2026 trễ 1 tháng
        r_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations or [], "rain_mm")
        t_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations or [], "temp_c")
        h_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations or [], "humidity_pct")
        d_idw = gis_metrics.idw_interpolate(c_lat, c_lon, rain_stations or [], "max_daily_rain_mm")

        rain_mm = round(r_idw, 1) if r_idw is not None else 120.0
        temp_mean = round(t_idw, 1) if t_idw is not None else 27.5
        humidity_mean = round(h_idw, 1) if h_idw is not None else 78.0
        max_daily_rain = round(d_idw, 1) if d_idw is not None else round(rain_mm * 0.24, 1)

        aedes = gis_metrics.aedes_score(temp_mean, humidity_mean, rain_mm)
        dist_zones = zone_by_dist.get(dist_norm, [])
        if dist_zones:
            flood_sc = round(max(_safe_float(z.get("flood_score"), 0.0) for z in dist_zones), 1)
        elif all_flood_pts:
            near_f = [
                z for z in all_flood_pts
                if haversine_meters(c_lat, c_lon, float(z["center_lat"]), float(z["center_lon"])) <= 2500.0
            ]
            if near_f:
                flood_sc = round(max(_safe_float(z.get("flood_score"), 0.0) for z in near_f), 1)
            else:
                flood_sc = gis_metrics.compute_flood_zone_status(
                    {"cause": "rain_tide", "rain_threshold_mm": 45, "elevation_m": 1.2},
                    rain_mm, max_daily_rain, int(target_wx_month),
                )["flood_score"]
        else:
            flood_sc = gis_metrics.compute_flood_zone_status(
                {"cause": "rain_tide", "rain_threshold_mm": 45, "elevation_m": 1.2},
                rain_mm, max_daily_rain, int(target_wx_month),
            )["flood_score"]

        e_tilde = _clamp01(0.60 * (aedes / 100.0) + 0.40 * (flood_sc / 100.0))

        # (c) Mật độ dân số
        pop_rec = pop_map.get(dist_norm, {})
        density = _safe_float(pop_rec.get("density_2025") or pop_rec.get("density_2024"), 3000.0)
        population = int(_safe_float(pop_rec.get("pop_2025") or pop_rec.get("pop_2024"), 0.0))

        # (d) Tín hiệu ghim GPS cộng đồng
        pin_signal = 0.0
        nearby_pins_cnt = 0
        for pin in active_pins:
            dist_m = haversine_meters(c_lat, c_lon, pin["lat"], pin["lon"])
            dist_km = dist_m / 1000.0
            if dist_km <= 3.5:
                pin_signal += pin["weight"] * math.exp(-(dist_km ** 2) / (2.0 * (1.0 ** 2)))
            if dist_m <= 1500.0:
                nearby_pins_cnt += 1

        raw_items.append({
            "key": key,
            "is_ward": is_ward,
            "ward": ward_name if is_ward else "",
            "district": dist_norm,
            "c_lat": c_lat,
            "c_lon": c_lon,
            "h_raw": h_raw,
            "has_direct_hist": has_direct_hist,
            "e_tilde": e_tilde,
            "rain_mm": rain_mm,
            "max_daily_rain_mm": max_daily_rain,
            "temp_mean": temp_mean,
            "humidity_mean": humidity_mean,
            "aedes_score": aedes,
            "flood_score": flood_sc,
            "density": density,
            "population": population,
            "pop_rec": pop_rec,
            "pin_signal": pin_signal,
            "nearby_pins_count": nearby_pins_cnt,
        })

    if not raw_items:
        return {}, []

    # --- 4. Chuẩn hóa 4 nhân tố & tính điểm R_{i,t} ---
    max_log_h = max(math.log1p(max(0.0, it["h_raw"])) for it in raw_items) or 1.0
    max_log_d = max(math.log1p(max(0.0, it["density"])) for it in raw_items) or 1.0
    max_pin_sig = max(it["pin_signal"] for it in raw_items)

    if max_pin_sig > 0.0:
        w_h, w_e, w_d, w_c = 0.40, 0.30, 0.15, 0.15
        pin_ref = max(1.5, max_pin_sig)
    else:
        w_h = 0.40 / 0.85
        w_e = 0.30 / 0.85
        w_d = 0.15 / 0.85
        w_c = 0.0
        pin_ref = 1.0

    for it in raw_items:
        h_tilde = _clamp01(math.log1p(max(0.0, it["h_raw"])) / max_log_h)
        e_tilde = it["e_tilde"]
        d_tilde = _clamp01(math.log1p(max(0.0, it["density"])) / max_log_d)
        c_tilde = min(1.0, it["pin_signal"] / pin_ref) if max_pin_sig > 0.0 else 0.0

        c_h = w_h * h_tilde
        c_e = w_e * e_tilde
        c_d = w_d * d_tilde
        c_c = w_c * c_tilde

        risk_score = round(100.0 * (c_h + c_e + c_d + c_c), 1)
        it["risk_score"] = risk_score
        it["raw_alloc_weight"] = (max(risk_score, 1.0)) ** float(gamma)

        # 2 yếu tố đóng góp lớn nhất
        candidates: List[Tuple[float, str]] = [
            (c_h, "Ổ dịch lặp lại 2024–2025"),
            (
                c_e,
                f"Nguy cơ ngập {it['flood_score']:.0f}/100"
                if it["flood_score"] >= 55.0 and it["flood_score"] >= it["aedes_score"]
                else f"Mưa {it['rain_mm']:.0f}mm · Aedes {it['aedes_score']:.0f}/100",
            ),
            (c_d, f"Mật độ dân cao ({int(round(it['density'])):,}/km²)".replace(",", ".")),
        ]
        if it["nearby_pins_count"] > 0 and c_c > 0:
            candidates.append((c_c, f"{it['nearby_pins_count']} ghim cộng đồng gần đây"))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        drivers = [lbl for _, lbl in candidates[:2]]
        it["drivers"] = drivers
        it["drivers_text"] = " + ".join(drivers)

    # --- 5. Phân rã bảo toàn tổng ca (Pycnophylactic integer allocation) ---
    tot_cases = max(0, int(round(float(total_city_cases or 0))))
    sum_raw_w = sum(it["raw_alloc_weight"] for it in raw_items) or 1.0
    floors: List[int] = []
    remainders: List[Tuple[float, int]] = []

    for idx, it in enumerate(raw_items):
        est_f = (it["raw_alloc_weight"] / sum_raw_w) * float(tot_cases)
        it["est_float"] = est_f
        fl = int(math.floor(est_f))
        floors.append(fl)
        remainders.append((est_f - fl, idx))

    deficit = tot_cases - sum(floors)
    if deficit > 0:
        remainders.sort(key=lambda pair: pair[0], reverse=True)
        for _, target_idx in remainders[:deficit]:
            floors[target_idx] += 1

    # --- 6. Tạo choro_map & top5_rows ---
    choro_map: Dict[str, Dict[str, Any]] = {}
    top_rows: List[Dict[str, Any]] = []

    for idx, it in enumerate(raw_items):
        est_int = floors[idx]
        est_f = it["est_float"]
        delta = 0.20 if it["has_direct_hist"] else 0.32
        est_low = max(0, int(math.floor(est_f * (1.0 - delta))))
        est_high = max(est_low, int(math.ceil(est_f * (1.0 + delta))))
        if est_int > est_high:
            est_high = est_int
        if est_int < est_low:
            est_low = est_int
        range_lbl = f"~{est_low}–{est_high} ca"

        risk_meta = classify_risk_score_100(it["risk_score"])
        pop_val = it["population"]
        inc_rate = None if it["is_ward"] else (round(est_int / pop_val * 100000.0, 2) if pop_val > 0 else 0.0)

        entry: Dict[str, Any] = {
            "cases": est_int,
            "est_cases": est_int,
            "est_low": est_low,
            "est_high": est_high,
            "est_range_label": range_lbl,
            "is_dasymetric": True,
            "risk_score": it["risk_score"],
            "risk_tier": risk_meta["tier_key"],
            "risk_label": risk_meta["risk_label"],
            "risk_color": risk_meta["risk_color"],
            "drivers": it["drivers"],
            "drivers_text": it["drivers_text"],
            "recommendation": (
                f"Ưu tiên xử lý ({risk_meta['risk_label']}): {it['drivers_text']}. "
                "Kiểm tra diệt lăng quăng và giám sát ca sốt quanh khu vực."
            ),
            "rain_mm": it["rain_mm"],
            "max_daily_rain_mm": it["max_daily_rain_mm"],
            "temp_mean": it["temp_mean"],
            "humidity_mean": it["humidity_mean"],
            "aedes_score": it["aedes_score"],
            "flood_score": it["flood_score"],
            "density_2025": it["density"],
            "population": pop_val,
            "nearby_pins_count": it["nearby_pins_count"],
            "district": it["district"],
            "ward": it["ward"],
            "center_lat": it["c_lat"],
            "center_lon": it["c_lon"],
            "incidence_rate": inc_rate,
        }
        pop_rec = it["pop_rec"]
        if pop_rec:
            for pk in ("area_km2", "density_2023", "density_2024", "growth_3y_pct", "child_ratio_pct"):
                if pk in pop_rec:
                    entry[pk] = pop_rec[pk]

        choro_map[it["key"]] = entry
        top_rows.append({
            "name": it["key"],
            "value": it["risk_score"],
            "stat_text": f"Nguy cơ {it['risk_score']:.0f}/100",
            "sub_text": f"Ước lượng {range_lbl} (phân bổ)",
            "level": risk_meta["badge"],
            "drivers": it["drivers_text"],
            "est_low": est_low,
            "est_high": est_high,
            "est_cases": est_int,
        })

    top_rows.sort(key=lambda r: float(r.get("value", 0) or 0), reverse=True)
    return choro_map, top_rows


def simulate_intervention_what_if(
    aedes_score: float,
    response_hours: float = 48.0,
    coverage_pct: float = 90.0,
    baseline_monthly_cases: float = 12.0,
) -> Dict[str, Any]:
    """Mô phỏng kịch bản can thiệp 'What-if' theo thời gian đáp ứng (giờ) & tỷ lệ bao phủ (%)."""
    aed = max(0.0, min(100.0, float(aedes_score or 0.0)))
    hrs = max(6.0, float(response_hours or 48.0))
    cov = max(0.0, min(100.0, float(coverage_pct or 0.0)))
    base_cases = max(0.0, float(baseline_monthly_cases or 0.0))

    r0_local = round(1.05 + 1.45 * (aed / 100.0), 2)
    delay_days = max(0.0, (hrs - 24.0) / 24.0)
    eta = 0.68 * (cov / 100.0) * math.exp(-0.22 * delay_days)
    re_after = round(r0_local * (1.0 - eta), 2)
    reduction_pct = round(100.0 * eta, 1)
    cases_averted = round(base_cases * eta, 1)
    controlled = re_after < 1.0

    verdict_label = (
        f"🛡️ Khống chế được ổ dịch (Re = {re_after:.2f} < 1,0)"
        if controlled
        else f"⚠️ Chưa đạt ngưỡng dập dịch (Re = {re_after:.2f} ≥ 1,0) — cần phủ ≥ 90% trong 48h"
    )

    return {
        "r0_local": r0_local,
        "re_after": re_after,
        "eta": round(eta, 4),
        "reduction_pct": reduction_pct,
        "cases_averted": cases_averted,
        "controlled": controlled,
        "verdict_label": verdict_label,
        "response_hours": round(hrs, 1),
        "coverage_pct": round(cov, 1),
        "milestones": [
            {"window": "Ngày 0–2 (≤ 48h)", "task": "Khoanh vùng 200m, diệt lăng quăng & phun ULV lần 1"},
            {"window": "Ngày 7–10", "task": "Phun ULV lần 2 cắt lứa muỗi mới nở & kiểm tra chỉ số BI"},
            {"window": "Ngày 14", "task": "Đánh giá không có ca thứ phát mới → Đóng ổ dịch theo QĐ 3711"},
        ],
    }


def _deg_buffer_circle(lat: float, lon: float, radius_m: float):
    """Tạo đa giác xấp xỉ hình tròn bán kính mét theo WGS84 bằng Shapely."""
    deg_lat = radius_m / 111320.0
    deg_lon = radius_m / (111320.0 * max(0.1, math.cos(math.radians(lat))))
    pt = _ShapelyPoint(lon, lat)
    poly = _shapely_transform(lambda x, y: (x / max(1e-9, deg_lon), y / max(1e-9, deg_lat)), pt).buffer(1.0)
    return _shapely_transform(lambda x, y: (x * deg_lon, y * deg_lat), poly)


def _poly_area_km2(geom) -> float:
    """Tính gần đúng diện tích km² của Shapely polygon WGS84 quanh TP.HCM."""
    if geom is None or geom.is_empty:
        return 0.0
    _, miny, _, maxy = geom.bounds
    mid_lat = 0.5 * (miny + maxy)
    km_per_deg_lat = 111.32
    km_per_deg_lon = 111.32 * max(0.1, math.cos(math.radians(mid_lat)))
    scaled = _shapely_transform(lambda x, y: (x * km_per_deg_lon, y * km_per_deg_lat), geom)
    return float(scaled.area)


def analyze_outbreak_zone_3711(
    lat: float,
    lon: float,
    *,
    region_geojson: Optional[Dict[str, Any]] = None,
    region_values: Optional[Dict[str, Dict[str, Any]]] = None,
    flood_zones: Optional[Dict[str, Any]] = None,
    pins: Optional[Iterable[Dict[str, Any]]] = None,
    historical_outbreaks: Optional[Iterable[Dict[str, Any]]] = None,
    response_hours: float = 48.0,
    coverage_pct: float = 90.0,
) -> Dict[str, Any]:
    """Phân tích giao cắt không gian khoanh vùng 3711/QĐ-BYT (200m lõi / 500m đệm)."""
    c_lat = float(lat)
    c_lon = float(lon)
    area_200_km2 = math.pi * (0.2 ** 2)
    area_500_km2 = math.pi * (0.5 ** 2)
    area_200_ha = round(area_200_km2 * 100.0, 2)
    area_500_ha = round(area_500_km2 * 100.0, 2)

    overlapping_regions: List[Dict[str, Any]] = []
    pop_200 = 0.0
    pop_500 = 0.0
    children_200 = 0.0
    aedes_acc = 0.0
    aedes_w = 0.0
    base_cases = 0.0

    r_vals = region_values or {}
    feats = (region_geojson or {}).get("features") or []

    if _HAS_SHAPELY and feats:
        buf200 = _deg_buffer_circle(c_lat, c_lon, 200.0)
        buf500 = _deg_buffer_circle(c_lat, c_lon, 500.0)
        total_500_geom_area = max(1e-9, _poly_area_km2(buf500))

        for feat in feats:
            geom_dict = feat.get("geometry")
            if not geom_dict:
                continue
            try:
                poly = _shapely_shape(geom_dict)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if not poly.intersects(buf500):
                    continue
                inter500 = poly.intersection(buf500)
                a500 = _poly_area_km2(inter500)
                if a500 <= 0.0:
                    continue
                inter200 = poly.intersection(buf200)
                a200 = _poly_area_km2(inter200) if not inter200.is_empty else 0.0
            except Exception:
                continue

            props = feat.get("properties") or {}
            r_key = str(props.get("adm1_name1") or props.get("ward") or props.get("district") or "Khu vực")
            info = r_vals.get(r_key, {})
            density = _safe_float(info.get("density_2025") or props.get("density_2025"), 12000.0)
            child_pct = _safe_float(info.get("child_ratio_pct"), 19.5)
            aed_val = _safe_float(info.get("aedes_score"), 62.0)

            pop_200 += density * a200
            pop_500 += density * a500
            children_200 += (density * a200) * (child_pct / 100.0)
            aedes_acc += aed_val * a500
            aedes_w += a500
            base_cases = max(base_cases, _safe_float(info.get("cases"), 0.0))

            overlapping_regions.append({
                "region": r_key,
                "district": str(props.get("district") or ""),
                "share_500_pct": round(min(100.0, (a500 / total_500_geom_area) * 100.0), 1),
                "area_200_ha": round(a200 * 100.0, 2),
                "area_500_ha": round(a500 * 100.0, 2),
            })

        overlapping_regions.sort(key=lambda x: x["share_500_pct"], reverse=True)

    if pop_500 <= 0.0:
        fallback_density = 12000.0
        pop_200 = fallback_density * area_200_km2
        pop_500 = fallback_density * area_500_km2
        children_200 = pop_200 * 0.195

    households_200 = max(1, int(math.ceil(pop_200 / _DEFAULT_HOUSEHOLD_SIZE)))
    households_500 = max(1, int(math.ceil(pop_500 / _DEFAULT_HOUSEHOLD_SIZE)))
    ulv_liters = round(area_200_ha * _ULV_LITERS_PER_HA_PER_ROUND * _ULV_ROUNDS, 1)
    larvicide_teams = max(1, int(math.ceil(households_200 / _HOUSEHOLDS_PER_LARVICIDE_TEAM)))

    # Giao cắt vùng ngập lụt
    flood_hits: List[Dict[str, Any]] = []
    fz_feats = (flood_zones or {}).get("features") or []
    buf500_chk = _deg_buffer_circle(c_lat, c_lon, 500.0) if _HAS_SHAPELY else None
    for zf in fz_feats:
        zp = zf.get("properties") or {}
        hit = False
        if buf500_chk is not None and zf.get("geometry"):
            try:
                zpoly = _shapely_shape(zf["geometry"])
                hit = zpoly.intersects(buf500_chk)
            except Exception:
                hit = False
        if not hit and zp.get("center_lat") is not None and zp.get("center_lon") is not None:
            hit = haversine_meters(c_lat, c_lon, float(zp["center_lat"]), float(zp["center_lon"])) <= 650.0
        if hit:
            flood_hits.append({
                "name": str(zp.get("name") or "Điểm ngập"),
                "status_label": str(zp.get("status_label") or ""),
                "est_depth_cm": _safe_int(zp.get("est_depth_cm"), 0),
                "flood_score": _safe_float(zp.get("flood_score"), 0.0),
            })

    # Ghim cộng đồng & ổ dịch lịch sử trong 200m / 500m
    pins_200 = 0
    pins_500 = 0
    pending_pins_500 = 0
    for p in pins or []:
        if p.get("hidden") or str(p.get("status") or "").lower() == "spam":
            continue
        if p.get("lat") is None or p.get("lon") is None:
            continue
        d_m = haversine_meters(c_lat, c_lon, float(p["lat"]), float(p["lon"]))
        if d_m <= 200.0:
            pins_200 += 1
        if d_m <= 500.0:
            pins_500 += 1
            if str(p.get("status") or "pending").lower() in ("pending", "verified"):
                pending_pins_500 += 1

    hist_200 = 0
    hist_500 = 0
    for h in historical_outbreaks or []:
        if h.get("lat") is None or h.get("lon") is None:
            continue
        d_m = haversine_meters(c_lat, c_lon, float(h["lat"]), float(h["lon"]))
        if d_m <= 200.0:
            hist_200 += 1
        if d_m <= 500.0:
            hist_500 += 1

    local_aedes = round(aedes_acc / aedes_w, 1) if aedes_w > 0 else 62.0
    what_if_48h = simulate_intervention_what_if(
        aedes_score=local_aedes,
        response_hours=response_hours,
        coverage_pct=coverage_pct,
        baseline_monthly_cases=max(8.0, base_cases),
    )

    return {
        "center": {"lat": round(c_lat, 6), "lon": round(c_lon, 6)},
        "area_200_ha": area_200_ha,
        "area_500_ha": area_500_ha,
        "pop_200": int(round(pop_200)),
        "pop_500": int(round(pop_500)),
        "households_200": households_200,
        "households_500": households_500,
        "children_200": int(round(children_200)),
        "ulv_liters_2rounds": ulv_liters,
        "larvicide_teams": larvicide_teams,
        "overlapping_regions": overlapping_regions,
        "is_cross_border": len(overlapping_regions) >= 2,
        "flood_hits": flood_hits,
        "pins_200": pins_200,
        "pins_500": pins_500,
        "pending_pins_500": pending_pins_500,
        "hist_outbreaks_200": hist_200,
        "hist_outbreaks_500": hist_500,
        "local_aedes_score": local_aedes,
        "what_if_48h": what_if_48h,
    }


def build_gis_ai_prompt(payload: Dict[str, Any], role_mode: str = "public") -> Tuple[str, str]:
    """Sinh tiêu đề phiên & câu hỏi ngữ cảnh từ bản đồ GIS cho Trợ lý AI Gemini."""
    region_name = str(payload.get("region_name") or payload.get("district") or "TP. Hồ Chí Minh").strip()
    period_label = str(payload.get("period_label") or "").strip()
    if not period_label and payload.get("month") and payload.get("year"):
        period_label = f"T{int(payload['month']):02d}/{int(payload['year'])}"

    raw_title = f"🗺️ Tư vấn: {region_name}" + (f" ({period_label})" if period_label else "")
    session_title = raw_title[:45] + ("…" if len(raw_title) > 45 else "")

    is_dasy = bool(payload.get("is_dasymetric"))
    risk_score = payload.get("risk_score")
    risk_label = str(payload.get("risk_label") or "")
    est_low = payload.get("est_low")
    est_high = payload.get("est_high")
    cases = payload.get("cases")
    drivers = str(payload.get("drivers") or "").strip()
    rain_mm = payload.get("rain_mm")
    aedes = payload.get("aedes_score")
    flood_sc = payload.get("flood_score")
    pins_500 = _safe_int(payload.get("nearby_pins_500m"), 0)

    context_parts: List[str] = [f"Khu vực: {region_name}"]
    if period_label:
        context_parts.append(f"Kỳ dữ liệu: {period_label}")
    if is_dasy and risk_score is not None:
        range_txt = f", ước lượng phân bổ ~{est_low}–{est_high} ca" if (est_low is not None and est_high is not None) else ""
        context_parts.append(f"Điểm nguy cơ 2026: {float(risk_score):.0f}/100 ({risk_label}){range_txt}")
    elif cases is not None:
        context_parts.append(f"Số ca ghi nhận: {int(round(float(cases)))} ca ({risk_label})")
    if drivers:
        context_parts.append(f"Yếu tố nổi bật: {drivers}")

    env_bits: List[str] = []
    if rain_mm is not None:
        env_bits.append(f"Mưa {float(rain_mm):.0f}mm")
    if aedes is not None:
        env_bits.append(f"Chỉ số Aedes {float(aedes):.0f}/100")
    if flood_sc is not None:
        env_bits.append(f"Nguy cơ ngập {float(flood_sc):.0f}/100")
    if env_bits:
        context_parts.append("Môi trường: " + ", ".join(env_bits))
    if pins_500 > 0:
        context_parts.append(f"Có {pins_500} phản ánh cộng đồng trong bán kính 500m")

    ctx_line = " | ".join(context_parts)
    if role_mode == "doctor":
        prompt = (
            f"Phân tích bối cảnh dịch tễ sốt xuất huyết tại {region_name} ({ctx_line}). "
            "Đề xuất phương án khoanh vùng xử lý ổ dịch 200m/500m theo Quyết định 3711/QĐ-BYT, "
            "giám sát ca cảnh báo A97.1/A97.2 và phân bổ đội phun ULV/diệt lăng quăng ưu tiên."
        )
    else:
        prompt = (
            f"Tôi đang xem bản đồ tại {region_name} ({ctx_line}). "
            "Hãy tư vấn ngắn gọn, dễ hiểu 3 việc gia đình tôi cần làm ngay để phòng tránh sốt xuất huyết, "
            "cách diệt lăng quăng phù hợp thời tiết hiện tại và các dấu hiệu cảnh báo cần đi bệnh viện ngay."
        )
    return session_title, prompt
