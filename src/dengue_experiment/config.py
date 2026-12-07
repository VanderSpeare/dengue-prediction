"""
config.py
=========
Cấu hình hằng số, tập đặc trưng rút gọn S2 (5 biến), lý giải khoa học
và các hàm thuần miền dịch tễ – khí hậu – GIS cho thực nghiệm dự báo SXH TP.HCM.
"""
from __future__ import annotations

import datetime
import math
from typing import Any, Dict, Iterable, List, Tuple

import numpy as np
import pandas as pd

START_YEAR: int = 2024
RANDOM_STATE: int = 42
MULTI_SEEDS: Tuple[int, ...] = (42, 101, 202, 303, 404, 505, 606, 707, 808, 909)
MIN_TRAIN_MONTHS: int = 12
CV_STEP_MONTHS: int = 3
OLD_AREA_KM2: float = 2095.0
FORECAST_TARGETS: List[Tuple[int, int]] = [(2026, 12), (2027, 1), (2027, 2)]

# Tham số lan truyền sai số nhãn & khoảng dự báo trên thang log
LABEL_WEIGHT_SIGMA0: float = 0.05
PI_PRIMARY_LEVEL: float = 0.80
PI_OUTER_LEVEL: float = 0.95
THRESHOLD_PROXIMITY_PCT: float = 0.15

PRIMARY_FEATURES: List[str] = [
    "log_inc_lag1",
    "log_inc_lag2",
    "month_sin",
    "month_cos",
    "rain_lag1",
]

FEATURE_SETS: Dict[str, List[str]] = {
    "F0_AR2 (2)": [
        "log_inc_lag1",
        "log_inc_lag2",
    ],
    "S1_Epi_Season (4)": [
        "log_inc_lag1",
        "log_inc_lag2",
        "month_sin",
        "month_cos",
    ],
    "S2_RainLag1 (5)": list(PRIMARY_FEATURES),
    "S2_Rain_Aedes (6)": [
        "log_inc_lag1",
        "log_inc_lag2",
        "month_sin",
        "month_cos",
        "rain_lag1",
        "aedes_score_lag1",
    ],
    "S2_Rain_Flood (6)": [
        "log_inc_lag1",
        "log_inc_lag2",
        "month_sin",
        "month_cos",
        "rain_lag1",
        "flood_risk_lag1",
    ],
    "S2_Rain_Merged (6)": [
        "log_inc_lag1",
        "log_inc_lag2",
        "month_sin",
        "month_cos",
        "rain_lag1",
        "is_merged",
    ],
    "S4_Legacy_All (10)": [
        "log_inc_lag1",
        "log_inc_lag2",
        "month_sin",
        "month_cos",
        "rain_lag1",
        "rain_lag2",
        "heavy_rain_days_lag1",
        "aedes_score_lag1",
        "flood_risk_lag1",
        "pop_density",
    ],
}

FEATURE_SELECTION_RATIONALE: Dict[str, Any] = {
    "primary_set": "S2_RainLag1 (5)",
    "primary_features": list(PRIMARY_FEATURES),
    "kept_reason": (
        "Giữ lại 2 độ trễ dịch tễ (log_inc_lag1, log_inc_lag2), cặp mùa vụ điều hòa "
        "(month_sin, month_cos) và 1 tín hiệu khí hậu gốc trực tiếp là rain_lag1 "
        "tính đồng nhất trên 13 trạm TP.HCM lõi — giúp mọi VIF ngoại sinh dưới 7.5."
    ),
    "dropped_features": {
        "pop_density": (
            "Loại bỏ: biến mục tiêu log(inc_pw) đã chuẩn hóa theo quy mô dân số; mật độ toàn thành "
            "chỉ nhảy bậc một lần tại 07/2025 (4.720 -> 2.078 người/km²) nên đóng vai biến giả sáp nhập "
            "gây trùng lặp với hiệu ứng thời gian."
        ),
        "flood_risk_lag1": (
            "Loại bỏ: flood_risk được tổng hợp tất định từ lượng mưa, ngày mưa lớn và triều cường theo tháng, "
            "tạo đa cộng tuyến mạnh với rain_lag1 (đẩy Max Exog VIF lên 16.12 ở S2_Rain_Flood và 38.21 ở tập 10 biến S4_Legacy_All) "
            "trên mẫu nhỏ."
        ),
        "aedes_score_lag1": (
            "Loại khỏi tập chính (đối chứng ở S2_Rain_Aedes): dù ổn định hơn flood_risk vì kết hợp thêm nhiệt độ–độ ẩm "
            "(Max Exog VIF = 8.63 so với 16.12), biến này vẫn suy ra từ rain_w mà không cải thiện CV MAPE so với tập gọn S2_RainLag1 "
            "(Max Exog VIF = 7.47)."
        ),
        "rain_lag2 & heavy_rain_days_lag1": (
            "Loại khỏi tập chính S2 để tránh phình số chiều (EPV thấp trên N=28 tháng huấn luyện) và giữ "
            "độ gọn S1/S2; đóng góp vẫn được báo cáo trong Ablation Study."
        ),
    },
}

NEW_ONLY_SUBREGIONS = {"Bắc Bình Dương", "Nam Bình Dương", "Bà Rịa - Vũng Tàu"}
NEW_ONLY_DISTRICTS = {
    "Thành Phố Dĩ An",
    "Thành Phố Thuận An",
    "Thành Phố Thủ Dầu Một",
    "Thị Xã Tân Uyên",
    "Thị Xã Bến Cát",
    "Thành Phố Vũng Tàu",
    "Thị Xã Phú Mỹ",
    "Huyện Châu Đức",
    "Huyện Xuyên Mộc",
}

_TIDE_BY_MONTH: Dict[int, float] = {
    1: 0.72, 2: 0.58, 3: 0.44, 4: 0.40, 5: 0.42, 6: 0.44,
    7: 0.52, 8: 0.68, 9: 0.86, 10: 0.98, 11: 0.98, 12: 0.86,
}


def count_iso_weeks(year: int, month: int) -> int:
    """Đếm số tuần ISO thuộc tháng (số ngày Thứ Năm nằm trong tháng)."""
    next_month = datetime.date(year + 1, 1, 1) if month == 12 else datetime.date(year, month + 1, 1)
    days_in_month = (next_month - datetime.date(year, month, 1)).days
    return sum(1 for d in range(1, days_in_month + 1) if datetime.date(year, month, d).weekday() == 3)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Khoảng cách mặt cầu WGS84 (km)."""
    r = 6371.0088
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp = math.radians(float(lat2) - float(lat1))
    dl = math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def aedes_score(temp_c: float, humidity_pct: float, rain_mm: float) -> float:
    """Chỉ số thuận lợi sinh sản muỗi Aedes (0–100): tối ưu 26–30°C, ẩm >=80%, mưa >=200mm."""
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


def seasonal_tide_factor(month: int) -> float:
    """Hệ số triều cường theo mùa tại TP.HCM (đỉnh triều T9–T12)."""
    m = max(1, min(12, int(month or 1)))
    return float(_TIDE_BY_MONTH.get(m, 0.5))


def idw_interpolate(
    lat: float,
    lon: float,
    stations: Iterable[dict],
    value_key: str,
    power: float = 2.4,
) -> float:
    """Nội suy nghịch đảo khoảng cách (IDW) tại tọa độ (lat, lon)."""
    num_acc = 0.0
    den_acc = 0.0
    half_p = power / 2.0
    for st in stations:
        slat, slon, val = st.get("lat"), st.get("lon"), st.get(value_key)
        if slat is None or slon is None or val is None:
            continue
        d2 = (float(lat) - float(slat)) ** 2 + (float(lon) - float(slon)) ** 2
        if d2 < 1e-12:
            return float(val)
        w = 1.0 / (d2 ** half_p)
        num_acc += w * float(val)
        den_acc += w
    return float(num_acc / den_acc) if den_acc > 0.0 else 0.0


def compute_flood_zone_status(
    zone_props: dict,
    rain_mm: float,
    max_daily_rain_mm: float,
    month: int,
    heavy_rain_days: float = 0.0,
) -> dict:
    """Đánh giá mức ngập (5–100) của một vùng ngập dựa trên mưa IDW, triều cường và cao độ."""
    cause = str(zone_props.get("cause") or "rain_tide")
    threshold = max(20.0, float(zone_props.get("rain_threshold_mm") or 45.0))
    elev = float(zone_props.get("elevation_m") or 1.2)
    tide = seasonal_tide_factor(month)

    monthly_r = _clamp01(float(rain_mm or 0.0) / max(140.0, threshold * 4.2))
    daily_r = _clamp01(float(max_daily_rain_mm or 0.0) / max(30.0, threshold * 1.45))
    heavy_r = _clamp01(float(heavy_rain_days or 0.0) / 8.0)
    rain_factor = 0.45 * monthly_r + 0.40 * daily_r + 0.15 * heavy_r
    elev_bonus = _clamp01((1.8 - elev) / 1.2)

    if cause == "tide":
        raw = 100.0 * (0.55 * tide + 0.30 * rain_factor + 0.15 * elev_bonus)
    elif cause == "rain":
        raw = 100.0 * (0.72 * rain_factor + 0.14 * tide + 0.14 * elev_bonus)
    else:
        raw = 100.0 * (0.48 * rain_factor + 0.38 * tide + 0.14 * elev_bonus)

    score = round(max(5.0, min(100.0, raw)), 1)
    return {"flood_score": score, "tide_factor": round(tide, 2)}


def compute_smape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Symmetric Mean Absolute Percentage Error (%)."""
    yt = np.asarray(y_true, dtype=float)
    yp = np.asarray(y_pred, dtype=float)
    return float(100.0 * np.mean(2.0 * np.abs(yt - yp) / (np.abs(yt) + np.abs(yp) + 1e-9)))


def to_json_safe(obj: Any) -> Any:
    """Chuyển đệ quy đối tượng NumPy/Pandas/Datetime về JSON thuần chuẩn Python."""
    if isinstance(obj, dict):
        return {str(k): to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json_safe(v) for v in obj]
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        val = float(obj)
        return None if (math.isnan(val) or math.isinf(val)) else round(val, 4)
    if isinstance(obj, (pd.Timestamp, datetime.date, datetime.datetime)):
        return obj.isoformat()
    if pd.isna(obj):
        return None
    return obj
