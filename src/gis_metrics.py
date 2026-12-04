"""
gis_metrics.py
==============
Hàm thuần (không phụ thuộc Streamlit) phục vụ bản đồ ArcGIS:
- Chỉ số thuận lợi muỗi Aedes (0-100) từ mưa / độ ẩm / nhiệt độ.
- Dịch tháng (lag) khí tượng.
- Khớp khóa Phường/Xã giữa dữ liệu ca bệnh và GeoJSON, tách riêng ca "chưa gắn phường".
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

UNKNOWN_WARD_LABELS = {"", "Chưa rõ", "Chưa xác định", "Tất cả các phường", "nan", "None"}

ENV_METRICS = {
    "rain": "Bản đồ mưa đẳng trị (mm/tháng)",
    "flood": "Bản đồ ngập lụt & triều cường",
    "aedes": "Chỉ số thuận lợi muỗi Aedes (0–100)",
    "density": "Mật độ dân số (người/km²)",
    "temp": "Nhiệt độ TB (°C)",
    "humidity": "Độ ẩm TB (%)",
    "forecast": "Dự báo AI (ca)",
}


def shift_ym(year: int, month: int, delta: int) -> Tuple[int, int]:
    """Dịch (năm, tháng) đi `delta` tháng (âm = lùi)."""
    idx = int(year) * 12 + (int(month) - 1) + int(delta)
    return idx // 12, idx % 12 + 1


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def aedes_score(temp_c: float, humidity_pct: float, rain_mm: float) -> float:
    """Điểm thuận lợi sinh sản Aedes 0-100.

    Nhiệt độ tối ưu 26–30°C (giảm tuyến tính về 0 tại 20°C và 36°C);
    độ ẩm 60% -> 0, >=80% -> 1; mưa tháng 0 -> 0, >=200mm -> 1 (tạo nước đọng).
    """
    t = float(temp_c or 0.0)
    if 26.0 <= t <= 30.0:
        t_s = 1.0
    elif t < 26.0:
        t_s = _clamp01((t - 20.0) / 6.0)
    else:
        t_s = _clamp01((36.0 - t) / 6.0)
    h_s = _clamp01((float(humidity_pct or 0.0) - 60.0) / 20.0)
    r_s = _clamp01(float(rain_mm or 0.0) / 200.0)
    return round(100.0 * (0.4 * t_s + 0.3 * h_s + 0.3 * r_s), 1)


def aedes_label(score: float) -> str:
    s = float(score or 0.0)
    if s >= 75:
        return "Rất thuận lợi cho muỗi Aedes"
    if s >= 50:
        return "Thuận lợi"
    if s >= 25:
        return "Ít thuận lợi"
    return "Không thuận lợi (khô / mát)"


def ward_feature_key(ward: Any, district_norm: str) -> str:
    """Khóa khớp với properties.adm1_name1 của hcmc_wards.geojson."""
    return f"{str(ward).strip()} - {district_norm}"


def build_ward_case_maps(
    rows: Iterable[Dict[str, Any]],
    features: Iterable[Dict[str, Any]],
    normalize_dist,
) -> Tuple[Dict[str, int], Dict[str, int], Dict[str, Tuple[float, float]]]:
    """Gắn số ca vào đa giác phường.

    rows: [{'ward','district','cases'}]; features: GeoJSON features phường.
    Trả về (cases_by_feature_key, unmatched_by_district, district_centers).
    - Phường tách được: cộng ca theo khóa "Phường X - Quận Y".
    - Ca có phường 'Chưa rõ' hoặc tên không có trong GeoJSON -> unmatched_by_district.
    - Quận chỉ có 1 đa giác (is_ward_split = False): gán toàn bộ ca của quận vào đa giác đó.
    """
    split_keys: Dict[str, str] = {}
    nonsplit_key: Dict[str, str] = {}
    centers_acc: Dict[str, List[Tuple[float, float]]] = {}
    for f in features:
        p = f.get("properties") or {}
        dn = normalize_dist(p.get("district", ""))
        key = str(p.get("adm1_name1") or p.get("ward") or "")
        if p.get("is_ward_split"):
            split_keys[key] = dn
        else:
            nonsplit_key[dn] = key
        if p.get("center_lat") is not None and p.get("center_lon") is not None:
            centers_acc.setdefault(dn, []).append((float(p["center_lat"]), float(p["center_lon"])))

    cases: Dict[str, int] = {}
    unmatched: Dict[str, int] = {}
    district_total: Dict[str, int] = {}
    for r in rows:
        dn = normalize_dist(r.get("district", ""))
        cs = int(round(float(r.get("cases") or 0)))
        district_total[dn] = district_total.get(dn, 0) + cs
        ward = str(r.get("ward") or "").strip()
        key = ward_feature_key(ward, dn)
        if ward not in UNKNOWN_WARD_LABELS and key in split_keys:
            cases[key] = cases.get(key, 0) + cs
        else:
            unmatched[dn] = unmatched.get(dn, 0) + cs

    for dn, key in nonsplit_key.items():
        if dn in district_total:
            cases[key] = district_total[dn]
            unmatched.pop(dn, None)

    unmatched = {d: n for d, n in unmatched.items() if n > 0 and d in centers_acc}
    centers = {
        d: (sum(c[0] for c in v) / len(v), sum(c[1] for c in v) / len(v))
        for d, v in centers_acc.items()
    }
    return cases, unmatched, centers


_TIDE_BY_MONTH = {
    1: 0.72, 2: 0.58, 3: 0.44, 4: 0.40, 5: 0.42, 6: 0.44,
    7: 0.52, 8: 0.68, 9: 0.86, 10: 0.98, 11: 0.98, 12: 0.86,
}

_FLOOD_PRONE_PROVINCES = {
    "TP. Hồ Chí Minh", "Cần Thơ", "Cà Mau", "An Giang", "Đồng Tháp", "Vĩnh Long",
    "Hà Nội", "Hải Phòng", "Huế", "Đà Nẵng", "Quảng Ngãi", "Quảng Trị",
    "Hà Tĩnh", "Nghệ An", "Thanh Hóa",
}


def seasonal_tide_factor(month: int) -> float:
    """Hệ số triều cường theo mùa tại TP.HCM (đỉnh triều T9–T12)."""
    m = max(1, min(12, int(month or 1)))
    return _TIDE_BY_MONTH.get(m, 0.5)


def compute_flood_zone_status(
    zone_props: Dict[str, Any],
    rain_mm: float,
    max_daily_rain_mm: float,
    month: int,
    heavy_rain_days: int = 0,
) -> Dict[str, Any]:
    """Đánh giá mức ngập (0–100), độ sâu ước tính (cm) và trạng thái từ mưa + triều + địa hình."""
    cause = str(zone_props.get("cause") or "rain_tide")
    threshold = max(20.0, float(zone_props.get("rain_threshold_mm") or 45.0))
    elev = float(zone_props.get("elevation_m") or 1.2)
    tide = seasonal_tide_factor(month)

    monthly_r = _clamp01(float(rain_mm or 0.0) / max(140.0, threshold * 4.2))
    daily_r = _clamp01(float(max_daily_rain_mm or 0.0) / max(30.0, threshold * 1.45))
    heavy_r = _clamp01(float(heavy_rain_days or 0) / 8.0)
    rain_factor = 0.45 * monthly_r + 0.40 * daily_r + 0.15 * heavy_r
    elev_bonus = _clamp01((1.8 - elev) / 1.2)

    if cause == "tide":
        raw = 100.0 * (0.55 * tide + 0.30 * rain_factor + 0.15 * elev_bonus)
    elif cause == "rain":
        raw = 100.0 * (0.72 * rain_factor + 0.14 * tide + 0.14 * elev_bonus)
    else:
        raw = 100.0 * (0.48 * rain_factor + 0.38 * tide + 0.14 * elev_bonus)

    score = round(max(5.0, min(100.0, raw)), 1)
    max_depth = 58.0 if cause != "rain" else 46.0
    depth_cm = int(round(max(4.0, (score / 100.0) * max_depth)))
    if score >= 65.0:
        s_key, s_lbl = "severe", "Ngập nặng"
    elif score >= 38.0:
        s_key, s_lbl = "moderate", "Ngập cục bộ"
    else:
        s_key, s_lbl = "low", "Nguy cơ thấp"

    return {
        "flood_score": score,
        "est_depth_cm": depth_cm,
        "status_key": s_key,
        "status_label": s_lbl,
        "tide_factor": round(tide, 2),
    }


def idw_interpolate(
    lat: float,
    lon: float,
    stations: Iterable[Dict[str, Any]],
    value_key: str = "rain_mm",
    power: float = 2.4,
) -> Optional[float]:
    """Nội suy nghịch đảo khoảng cách (IDW) tại tọa độ (lat, lon)."""
    num_acc = 0.0
    den_acc = 0.0
    half_p = power / 2.0
    for st in stations or []:
        slat = st.get("lat")
        slon = st.get("lon")
        val = st.get(value_key)
        if slat is None or slon is None or val is None:
            continue
        try:
            f_lat, f_lon, f_val = float(slat), float(slon), float(val)
        except (TypeError, ValueError):
            continue
        d2 = (float(lat) - f_lat) ** 2 + (float(lon) - f_lon) ** 2
        if d2 < 1e-8:
            return round(f_val, 2)
        w = 1.0 / (d2 ** half_p)
        num_acc += w * f_val
        den_acc += w
    if den_acc <= 0.0:
        return None
    return round(num_acc / den_acc, 2)


def province_flood_score(
    province: str,
    rain_mm: float,
    max_daily_rain_mm: float,
    month: int,
) -> float:
    """Điểm nguy cơ ngập cấp tỉnh (0–100) cho bản đồ toàn quốc."""
    m_ratio = _clamp01(float(rain_mm or 0.0) / 360.0)
    d_ratio = _clamp01(float(max_daily_rain_mm or 0.0) / 85.0)
    tide = seasonal_tide_factor(month)
    terrain = 1.15 if str(province or "") in _FLOOD_PRONE_PROVINCES else 0.95
    raw = 100.0 * terrain * (0.52 * m_ratio + 0.33 * d_ratio + 0.15 * tide)
    return round(max(4.0, min(100.0, raw)), 1)

