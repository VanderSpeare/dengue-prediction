"""
map_export_service.py
=====================
Dịch vụ dựng và xuất bản đồ ArcGIS đa lớp hoàn chỉnh (làm nổi bật TP. Hồ Chí Minh)
cho Cổng Cán bộ Y tế HCDC:
- Kết hợp ranh giới hành chính (Quận/Huyện, Phường/Xã TP.HCM, 34 Tỉnh/Thành),
  dữ liệu dịch tễ thực tế, dự báo AI, khí tượng, chỉ số muỗi Aedes, mật độ dân số 3 năm,
  điểm nóng HCDC, vùng đệm Geodesic, ổ dịch lịch sử, phản ánh cộng đồng và lớp GeoJSON tùy chỉnh.
- Xuất 4 định dạng chuẩn:
  1. Bản đồ ArcGIS tương tác độc lập (.html — ArcGIS Maps SDK 4.29, 2D/3D, LayerList, PNG/PDF)
  2. Bản đồ GeoJSON đa lớp có thuộc tính màu & ký hiệu (.geojson — simplestyle-spec + metadata)
  3. Gói dữ liệu ArcGIS Pro / ArcGIS Online / QGIS (.zip — tách từng lớp chuẩn hình học)
  4. Báo cáo tổng hợp kèm bản đồ vector SVG TP.HCM offline (.html — in PDF trực tiếp)
"""
from __future__ import annotations

import copy
import datetime
import html
import io
import json
import math
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd
from shapely.geometry import Point, box, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

try:
    from . import gis_metrics, paths
    from .data_processor import HCMC_DISTRICT_COORDS, VN_PROVINCE_COORDS
    from .gis_mapper import normalize_hcmc_district_name
    from .mongo_data_service import mongo_data_service
except ImportError:
    import gis_metrics
    import paths
    from data_processor import HCMC_DISTRICT_COORDS, VN_PROVINCE_COORDS
    from gis_mapper import normalize_hcmc_district_name
    try:
        from mongo_data_service import mongo_data_service
    except ImportError:
        mongo_data_service = None


EXPORT_LEVEL_OPTIONS: Dict[str, str] = {
    "Quận / Huyện TP.HCM": "district",
    "Phường / Xã TP.HCM": "ward",
    "Tuyến phố & Điểm nóng TP.HCM": "street",
    "Toàn quốc (34 Tỉnh/Thành — Nổi bật TP.HCM)": "national",
    "Toàn bộ ghim cộng đồng (trên nền TP.HCM)": "pins",
}

EXPORT_PERIOD_OPTIONS: Dict[str, str] = {
    "Tháng mới nhất có dữ liệu": "latest_month",
    "Quý gần nhất (3 tháng)": "latest_quarter",
    "Cả năm 2025–2026": "full_year",
}

EXPORT_THEME_OPTIONS: Dict[str, str] = {
    "Phân tầng Nguy cơ 4 mức": "risk",
    "Chỉ số thuận lợi muỗi Aedes": "aedes",
    "Mật độ dân số": "density",
    "Dự báo AI (+1 tháng)": "forecast",
    "Lượng mưa": "rain",
    "Nhiệt độ TB": "temp",
}

ARCGIS_BASEMAP_OPTIONS: Dict[str, str] = {
    "Đường phố (Navigation)": "streets-navigation-vector",
    "Địa hình (Topographic)": "topo-vector",
    "Ảnh vệ tinh (Satellite)": "satellite",
    "Nền tối (Dark Gray)": "dark-gray-vector",
}

DEFAULT_ENABLED_LAYERS: Dict[str, bool] = {
    "hcmc_highlight": True,
    "choropleth": True,
    "boundaries_labels": True,
    "case_circles": True,
    "hotspots": True,
    "outbreak_buffers": True,
    "historical_outbreaks": True,
    "weather_stations": True,
    "community_pins": True,
    "custom_geojson": True,
}

_RISK_TIER_PALETTE = {
    "low": ("Thấp", "#22c55e"),
    "medium": ("Trung bình", "#eab308"),
    "high": ("Cao", "#f97316"),
    "very_high": ("Rất cao", "#dc2626"),
}

_THEME_RAMPS = {
    "aedes": {
        "label": "Chỉ số thuận lợi muỗi Aedes",
        "unit": "/100",
        "colors": ["#edf8fb", "#b3cde3", "#8c96c6", "#8856a7", "#810f7c"],
    },
    "density": {
        "label": "Mật độ dân số",
        "unit": "người/km²",
        "colors": ["#f0f9e8", "#bae4bc", "#7bccc4", "#43a2ca", "#0868ac"],
    },
    "forecast": {
        "label": "Dự báo AI (+1 tháng)",
        "unit": "ca",
        "colors": ["#f2f0f7", "#cbc9e2", "#9e9ac8", "#756bb1", "#54278f"],
    },
    "rain": {
        "label": "Lượng mưa",
        "unit": "mm/tháng",
        "colors": ["#eff3ff", "#bdd7e7", "#6baed6", "#3182bd", "#08519c"],
    },
    "temp": {
        "label": "Nhiệt độ TB",
        "unit": "°C",
        "colors": ["#ffffcc", "#fed976", "#feb24c", "#fd8d3c", "#d95f0e"],
    },
}

_PIN_STATUS_COLORS = {
    "pending": "#2563eb",
    "verified": "#d97706",
    "spraying": "#dc2626",
    "resolved": "#16a34a",
    "spam": "#64748b",
}

_NO_DATA_COLOR = "#cbd5e1"


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or pd.isna(val):
            return default
        return int(round(float(val)))
    except Exception:
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or pd.isna(val):
            return default
        return float(val)
    except Exception:
        return default


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _load_json_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if path and path.exists():
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        return None
    return None


def _load_csv_safe(path: Path) -> pd.DataFrame:
    try:
        if path and path.exists():
            return pd.read_csv(path)
    except Exception:
        pass
    return pd.DataFrame()


def _simplify_geojson(raw: Optional[Dict[str, Any]], tolerance: float = 0.015) -> Optional[Dict[str, Any]]:
    if not raw or not isinstance(raw.get("features"), list):
        return raw
    feats = []
    for feat in raw["features"]:
        geom = feat.get("geometry")
        props = dict(feat.get("properties") or {})
        if not geom:
            continue
        try:
            shp = shape(geom)
            if not shp.is_valid:
                shp = shp.buffer(0)
            simp = shp.simplify(tolerance, preserve_topology=True)
            if simp.is_empty:
                continue
            feats.append({
                "type": "Feature",
                "properties": {"adm1_name1": props.get("adm1_name1") or props.get("adm1_name") or ""},
                "geometry": mapping(simp),
            })
        except Exception:
            feats.append(feat)
    return {"type": "FeatureCollection", "features": feats}


def _clean_shapely_geom(geom_dict: Optional[Dict[str, Any]]):
    if not geom_dict:
        return None
    try:
        shp = shape(geom_dict)
        if not shp.is_valid:
            shp = shp.buffer(0)
        return shp if not shp.is_empty else None
    except Exception:
        return None


def _orient_clockwise_exterior(shp):
    """Orient Polygon/MultiPolygon clockwise exterior + CCW holes for ArcGIS JS."""
    if shp is None or shp.is_empty:
        return shp
    if shp.geom_type == "Polygon":
        return orient(shp, sign=-1.0)
    if shp.geom_type == "MultiPolygon":
        from shapely.geometry import MultiPolygon
        parts = [orient(g, sign=-1.0) for g in shp.geoms if not g.is_empty]
        return MultiPolygon(parts) if parts else shp
    return shp


def _representative_lon_lat(geom_dict: Optional[Dict[str, Any]], fallback_lat: float = 10.7769, fallback_lon: float = 106.7009) -> Tuple[float, float]:
    shp = _clean_shapely_geom(geom_dict)
    if shp is None:
        return fallback_lon, fallback_lat
    try:
        if shp.geom_type == "MultiPolygon":
            # Prefer largest mainland ring above lat 10.1 when available (avoids Con Dao center drift)
            mainland = [g for g in shp.geoms if g.bounds[3] >= 10.1]
            target = max(mainland, key=lambda g: g.area) if mainland else max(shp.geoms, key=lambda g: g.area)
        else:
            target = shp
        pt = target.representative_point()
        return round(float(pt.x), 6), round(float(pt.y), 6)
    except Exception:
        return fallback_lon, fallback_lat


def _classify_risk_tier(val: float, scope: str = "district") -> Dict[str, str]:
    v = float(val or 0.0)
    if scope == "province":
        if v >= 25.0:
            key = "very_high"
            rec = "Phun hóa chất diện rộng & kích hoạt đội phản ứng nhanh"
        elif v >= 5.0:
            key = "high"
            rec = "Diệt bọ gậy tăng cường & khoanh vùng ổ dịch nguy cơ"
        elif v >= 2.0:
            key = "medium"
            rec = "Kiểm tra điểm nguy cơ hàng tuần & truyền thông cộng đồng"
        else:
            key = "low"
            rec = "Giám sát dịch tễ định kỳ & duy trì vệ sinh môi trường"
    elif scope == "local":
        if v >= 8.0:
            key = "very_high"
            rec = "Phun ULV khẩn cấp & khoanh vùng bán kính 300–500m"
        elif v >= 4.0:
            key = "high"
            rec = "Tổng vệ sinh diệt lăng quăng & giám sát ca bệnh hằng ngày"
        elif v >= 1.5:
            key = "medium"
            rec = "Giám sát lăng quăng tuần & cảnh báo hộ dân lân cận"
        else:
            key = "low"
            rec = "Theo dõi định kỳ & phòng muỗi đốt"
    else:
        if v >= 25.0:
            key = "very_high"
            rec = "Phun hóa chất khẩn cấp toàn địa bàn trọng điểm"
        elif v >= 8.0:
            key = "high"
            rec = "Diệt lăng quăng quy mô quận/huyện & kiểm tra ổ dịch mới"
        elif v >= 0.5:
            key = "medium"
            rec = "Tăng cường giám sát véc-tơ & điểm nước đọng"
        else:
            key = "low"
            rec = "Giám sát định kỳ & duy trì mức kiểm soát"
    lbl, col = _RISK_TIER_PALETTE[key]
    return {"tier_key": key, "tier_label": lbl, "color": col, "recommendation": rec}


def _quantile_breaks(vals: List[float], n_bins: int = 5) -> Optional[List[float]]:
    clean = sorted(float(v) for v in vals if v is not None and math.isfinite(float(v)) and float(v) >= 0.0)
    if not clean:
        return None
    mn, mx = clean[0], clean[-1]
    if mx <= mn:
        return [mn, mn + 1.0]
    br = [mn]
    for i in range(1, n_bins):
        q = clean[min(len(clean) - 1, int((i * len(clean)) / n_bins))]
        if q > br[-1]:
            br.append(q)
    if br[-1] < mx:
        br.append(mx)
    return br


def _pick_ramp_color(val: Optional[float], breaks: Optional[List[float]], colors: List[str]) -> str:
    if val is None or not math.isfinite(float(val)) or float(val) < 0.0 or not breaks or len(breaks) < 2:
        return _NO_DATA_COLOR
    v = float(val)
    k = len(breaks) - 1
    idx = k - 1
    for i in range(k):
        if v <= breaks[i + 1]:
            idx = i
            break
    color_idx = round((idx * (len(colors) - 1)) / max(1, k - 1))
    return colors[max(0, min(len(colors) - 1, color_idx))]


def _resolve_period_yms(
    df: Optional[pd.DataFrame],
    period_key: str,
    *,
    min_provinces_per_ym: int = 1,
) -> Tuple[List[Tuple[int, int]], str]:
    """Select active (year, month) tuples anchored to actual available granular data."""
    if df is None or df.empty or "year" not in df.columns or "month" not in df.columns:
        return [], "Không có dữ liệu"
    tmp = df.dropna(subset=["year", "month"]).copy()
    if tmp.empty:
        return [], "Không có dữ liệu"
    tmp["_y"] = tmp["year"].astype(int)
    tmp["_m"] = tmp["month"].astype(int)

    if period_key == "full_year":
        sub = tmp[tmp["_y"] >= 2025]
        if sub.empty:
            sub = tmp
        yms = sorted({(int(r["_y"]), int(r["_m"])) for _, r in sub[["_y", "_m"]].drop_duplicates().iterrows()})
        if not yms:
            return [], "2025–2026"
        return yms, f"T{yms[0][1]:02d}/{yms[0][0]} – T{yms[-1][1]:02d}/{yms[-1][0]}"

    if min_provinces_per_ym > 1 and "province" in tmp.columns:
        counts = tmp.groupby(["_y", "_m"])["province"].nunique()
        valid_yms = sorted((int(y), int(m)) for (y, m), cnt in counts.items() if cnt >= min_provinces_per_ym)
        if not valid_yms:
            valid_yms = sorted((int(y), int(m)) for (y, m) in counts.index)
    else:
        valid_yms = sorted({(int(r["_y"]), int(r["_m"])) for _, r in tmp[["_y", "_m"]].drop_duplicates().iterrows()})

    if not valid_yms:
        return [], "Không có dữ liệu"

    if period_key == "latest_quarter":
        picked = valid_yms[-3:]
        if len(picked) == 1:
            return picked, f"T{picked[0][1]:02d}/{picked[0][0]}"
        return picked, f"T{picked[0][1]:02d}/{picked[0][0]} – T{picked[-1][1]:02d}/{picked[-1][0]}"

    latest = valid_yms[-1]
    return [latest], f"T{latest[1]:02d}/{latest[0]}"


def _filter_by_yms(df: Optional[pd.DataFrame], yms: List[Tuple[int, int]]) -> pd.DataFrame:
    if df is None or df.empty or not yms:
        return pd.DataFrame()
    ym_set = set(yms)
    mask = df.apply(lambda r: (int(_safe_int(r.get("year"))), int(_safe_int(r.get("month")))) in ym_set, axis=1)
    return df[mask].copy()


def _build_hcmc_highlight_geoms(
    hcmc_districts_gj: Optional[Dict[str, Any]],
    vn_gj: Optional[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Compute outer HCMC boundary MultiLineString and spotlight inverse Polygon mask."""
    parts = []
    if hcmc_districts_gj and isinstance(hcmc_districts_gj.get("features"), list):
        for f in hcmc_districts_gj["features"]:
            shp = _clean_shapely_geom(f.get("geometry"))
            if shp is not None:
                parts.append(shp)
    if not parts and vn_gj and isinstance(vn_gj.get("features"), list):
        for f in vn_gj["features"]:
            nm = str((f.get("properties") or {}).get("adm1_name1") or "")
            if "Hồ Chí Minh" in nm:
                shp = _clean_shapely_geom(f.get("geometry"))
                if shp is not None:
                    parts.append(shp)

    if not parts:
        return None, None

    try:
        hcmc_union = unary_union(parts)
        if not hcmc_union.is_valid:
            hcmc_union = hcmc_union.buffer(0)
        hcmc_union = hcmc_union.simplify(0.0012, preserve_topology=True)
        if not hcmc_union.is_valid:
            hcmc_union = hcmc_union.buffer(0)

        boundary_geom = mapping(hcmc_union.boundary)

        # Build inverse spotlight mask (oriented CW outer ring, CCW interior holes for ArcGIS)
        outer_box = box(98.0, 5.0, 115.0, 25.0)
        mask_shp = outer_box.difference(hcmc_union)
        if not mask_shp.is_valid:
            mask_shp = mask_shp.buffer(0)
        mask_shp = _orient_clockwise_exterior(mask_shp)
        spotlight_geom = mapping(mask_shp)
        return boundary_geom, spotlight_geom
    except Exception:
        return None, None


def _build_pop_lookups(pop3_df: Optional[pd.DataFrame]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    prov: Dict[str, Dict[str, Any]] = {}
    dist: Dict[str, Dict[str, Any]] = {}
    if pop3_df is None or pop3_df.empty:
        return prov, dist
    keys = (
        "area_km2", "pop_2023", "pop_2024", "pop_2025",
        "density_2023", "density_2024", "density_2025",
        "growth_3y_pct", "child_ratio_pct",
    )
    for _, r in pop3_df.iterrows():
        rec = {k: _safe_float(r.get(k)) for k in keys}
        lvl = str(r.get("level") or "")
        name = str(r.get("region_name") or "")
        if lvl == "province" and name:
            prov[name] = rec
        elif lvl == "district" and name:
            dist[normalize_hcmc_district_name(name)] = rec
    return prov, dist


def _build_weather_context(
    weather_hcmc_df: Optional[pd.DataFrame],
    weather_hist_df: Optional[pd.DataFrame],
    yms: List[Tuple[int, int]],
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """Compute period-averaged HCMC weather + per-province weather lookup."""
    hcmc_wx: Dict[str, Any] = {
        "name": "Trạm Khí tượng & PM2.5 TP.HCM",
        "temp_mean": 27.4,
        "humidity_mean": 79.0,
        "rain_mm": 180.0,
        "pm25_mean": 34.0,
        "wind_speed_mean": 6.2,
    }
    if weather_hcmc_df is not None and not weather_hcmc_df.empty:
        sub = _filter_by_yms(weather_hcmc_df, yms)
        if sub.empty and yms:
            last_m = yms[-1][1]
            sub = weather_hcmc_df[weather_hcmc_df["month"] == last_m]
        if sub.empty:
            sub = weather_hcmc_df.sort_values(["year", "month"], ascending=False).head(1)
        if not sub.empty:
            pm_series = sub["pm25_mean"].dropna() if "pm25_mean" in sub.columns else pd.Series(dtype=float)
            ws_series = sub["wind_speed_mean"].dropna() if "wind_speed_mean" in sub.columns else pd.Series(dtype=float)
            hcmc_wx = {
                "name": "Trạm Khí tượng & PM2.5 TP.HCM",
                "temp_mean": round(_safe_float(sub["temp_mean"].mean(), 27.4), 1),
                "humidity_mean": round(_safe_float(sub["humidity_mean"].mean(), 79.0), 1),
                "rain_mm": round(_safe_float(sub["precipitation_sum"].mean(), 150.0), 1),
                "pm25_mean": round(float(pm_series.mean()), 1) if not pm_series.empty else None,
                "wind_speed_mean": round(float(ws_series.mean()), 1) if not ws_series.empty else None,
            }
    hcmc_wx["aedes_score"] = gis_metrics.aedes_score(
        hcmc_wx["temp_mean"], hcmc_wx["humidity_mean"], hcmc_wx["rain_mm"]
    )
    hcmc_wx["aedes_label"] = gis_metrics.aedes_label(hcmc_wx["aedes_score"])

    prov_wx: Dict[str, Dict[str, Any]] = {"TP. Hồ Chí Minh": dict(hcmc_wx)}
    if weather_hist_df is not None and not weather_hist_df.empty and "province" in weather_hist_df.columns:
        for prov, grp in weather_hist_df.groupby("province"):
            p_name = str(prov)
            if p_name == "TP. Hồ Chí Minh":
                continue
            sub = _filter_by_yms(grp, yms)
            if sub.empty and yms:
                sub = grp[grp["month"] == yms[-1][1]]
            if sub.empty:
                sub = grp.sort_values(["year", "month"], ascending=False).head(1)
            if not sub.empty:
                t_v = round(_safe_float(sub["temp_lag_1"].mean(), 26.5), 1)
                h_v = round(_safe_float(sub["humidity_lag_1"].mean(), 78.0), 1)
                r_v = round(_safe_float(sub["rain_lag_1"].mean(), 100.0), 1)
                if t_v > 0 or h_v > 0:
                    a_s = gis_metrics.aedes_score(t_v, h_v, r_v)
                    prov_wx[p_name] = {
                        "name": f"Trạm Khí tượng {p_name}",
                        "temp_mean": t_v,
                        "humidity_mean": h_v,
                        "rain_mm": r_v,
                        "pm25_mean": None,
                        "wind_speed_mean": None,
                        "aedes_score": a_s,
                        "aedes_label": gis_metrics.aedes_label(a_s),
                    }
    return hcmc_wx, prov_wx


def _resolve_option(raw_val: Optional[str], options_map: Dict[str, str], default_key: str) -> str:
    if not raw_val:
        return default_key
    if raw_val in options_map:
        return options_map[raw_val]
    if raw_val in options_map.values():
        return raw_val
    return default_key


def _point_circle_polygon(lon: float, lat: float, radius_m: float, num_points: int = 28) -> Dict[str, Any]:
    r_m = max(120.0, min(2000.0, float(radius_m or 350.0)))
    deg_lat = r_m / 111320.0
    deg_lon = r_m / (111320.0 * max(0.15, math.cos(math.radians(lat))))
    ring = []
    for i in range(num_points):
        ang = (2.0 * math.pi * i) / num_points
        ring.append([round(lon + deg_lon * math.cos(ang), 6), round(lat + deg_lat * math.sin(ang), 6)])
    ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def _polygon_to_boundary_geom(geom_dict: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    shp = _clean_shapely_geom(geom_dict)
    if shp is None:
        return None
    try:
        return mapping(shp.boundary)
    except Exception:
        return None


def _build_region_description(props: Dict[str, Any]) -> str:
    lines = [
        f"Khu vực: {props.get('region_name', '')}",
        f"Số ca SXH: {int(props.get('cases', 0)):,} ca | Nguy cơ: {props.get('risk_label', 'Thấp')}",
    ]
    if props.get("incidence_rate") is not None:
        lines.append(f"Suất mắc: {float(props['incidence_rate']):.2f} /100k dân")
    if props.get("predicted_cases") is not None:
        lines.append(f"Dự báo AI (+1 tháng): {float(props['predicted_cases']):.1f} ca")
    if props.get("density_2025"):
        lines.append(f"Mật độ dân số 2025: {float(props['density_2025']):,.0f} người/km²")
    lines.append(
        f"Khí tượng: {props.get('temp_mean', '—')}°C · Mưa {props.get('rain_mm', '—')} mm · "
        f"Ẩm {props.get('humidity_mean', '—')}% · Aedes {props.get('aedes_score', '—')}/100"
    )
    if props.get("recommendation"):
        lines.append(f"Khuyến cáo: {props['recommendation']}")
    return "\n".join(lines)


_CACHED_VN_SIMPLIFIED: Dict[Tuple[str, int], Dict[str, Any]] = {}


def _load_simplified_vn_geojson(path: Path, tolerance: float = 0.015) -> Optional[Dict[str, Any]]:
    try:
        if not path or not path.exists():
            return None
        key = (str(path.resolve()), path.stat().st_mtime_ns)
        if key in _CACHED_VN_SIMPLIFIED:
            return _CACHED_VN_SIMPLIFIED[key]
        raw = _load_json_file(path)
        simp = _simplify_geojson(raw, tolerance=tolerance)
        if simp is not None:
            _CACHED_VN_SIMPLIFIED[key] = simp
        return simp
    except Exception:
        return None


def _load_df_mongo_or_csv(dataset_key: str, path_obj: Path) -> pd.DataFrame:
    if mongo_data_service and mongo_data_service.is_connected:
        df = mongo_data_service.load_dataset(dataset_key, path_obj)
        if not df.empty:
            return df
    return _load_csv_safe(path_obj)


def _load_geojson_mongo_or_file(mongo_key: str, path_obj: Path) -> Optional[Dict[str, Any]]:
    if mongo_data_service and mongo_data_service.is_connected:
        gj = mongo_data_service.load_geojson(mongo_key, path_obj)
        if isinstance(gj, dict) and gj.get("features"):
            return gj
    return _load_json_file(path_obj)


def _load_default_sources(
    *,
    level_key: str = "district",
    hist_df: Optional[pd.DataFrame],
    district_df: Optional[pd.DataFrame],
    ward_df: Optional[pd.DataFrame],
    clusters_df: Optional[pd.DataFrame],
    dist_pred_df: Optional[pd.DataFrame],
    pred_df: Optional[pd.DataFrame],
    pop3_df: Optional[pd.DataFrame],
    weather_hcmc_df: Optional[pd.DataFrame],
    weather_hist_df: Optional[pd.DataFrame],
    hcmc_districts_gj: Optional[Dict[str, Any]],
    hcmc_wards_gj: Optional[Dict[str, Any]],
    vn_gj: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    hist = hist_df if hist_df is not None else _load_df_mongo_or_csv("historical", paths.HISTORICAL_CSV)
    dist = district_df if district_df is not None else _load_df_mongo_or_csv("district_breakdown", paths.DISTRICT_CSV)
    ward = ward_df if ward_df is not None else (_load_df_mongo_or_csv("ward_breakdown", paths.WARD_CSV) if level_key in ("ward", "street") else pd.DataFrame())
    clust = clusters_df if clusters_df is not None else _load_df_mongo_or_csv("epidemic_clusters", paths.EPIDEMIC_CLUSTERS_CSV)
    dpred = dist_pred_df if dist_pred_df is not None else _load_df_mongo_or_csv("hcmc_district_predictions", paths.DISTRICT_PREDICTIONS_CSV)
    ppred = pred_df if pred_df is not None else _load_df_mongo_or_csv("latest_predictions", paths.PREDICTIONS_CSV)
    pop3 = pop3_df if pop3_df is not None else _load_df_mongo_or_csv("population_density_3years", paths.DATA_DIR / "population" / "population_density_3years.csv")
    w_hcmc = weather_hcmc_df if weather_hcmc_df is not None else _load_df_mongo_or_csv("weatherdata_hcmc_monthly", paths.WEATHERDATA_MONTHLY_CSV)
    w_hist = weather_hist_df if weather_hist_df is not None else (
        _load_df_mongo_or_csv("historical_weather", paths.PROCESSED_DIR / "historical_weather.csv") if level_key == "national" else pd.DataFrame()
    )

    hd_gj = hcmc_districts_gj or _load_geojson_mongo_or_file("hcmc_districts", paths.HCMC_BOUNDARY_FILE)
    hw_gj = hcmc_wards_gj or (
        _load_geojson_mongo_or_file("hcmc_wards", paths.DATA_DIR / "population" / "hcmc_wards.geojson")
        if level_key in ("ward", "street")
        else None
    )
    vn_raw = vn_gj
    if vn_raw is None and (level_key == "national" or hd_gj is None):
        if mongo_data_service and mongo_data_service.is_connected:
            vn_raw = mongo_data_service.load_geojson("vietnam_34_provinces_2025_simplified")
        if vn_raw is None:
            vn_raw = _load_simplified_vn_geojson(paths.BOUNDARY_FILE, tolerance=0.015)

    return {
        "hist_df": hist,
        "district_df": dist,
        "ward_df": ward,
        "clusters_df": clust,
        "dist_pred_df": dpred,
        "pred_df": ppred,
        "pop3_df": pop3,
        "weather_hcmc_df": w_hcmc,
        "weather_hist_df": w_hist,
        "hcmc_districts_gj": hd_gj,
        "hcmc_wards_gj": hw_gj,
        "vn_gj": vn_raw,
    }


def _build_legend_manifest(
    *,
    level_key: str,
    theme_key: str,
    theme_breaks: Optional[List[float]],
    include_hcmc_highlight: bool,
    layer_counts: Dict[str, int],
    max_cases: int,
    officer_name: str,
    period_label: str,
    exported_at: str,
) -> Dict[str, Any]:
    if theme_key == "risk":
        classes = [
            {"label": "Thấp", "color": "#22c55e"},
            {"label": "Trung bình", "color": "#eab308"},
            {"label": "Cao", "color": "#f97316"},
            {"label": "Rất cao", "color": "#dc2626"},
        ]
        theme_title = "Phân tầng Nguy cơ 4 mức"
        theme_unit = "mức"
    else:
        meta = _THEME_RAMPS[theme_key]
        theme_title = meta["label"]
        theme_unit = meta["unit"]
        classes = []
        if theme_breaks and len(theme_breaks) >= 2:
            k = len(theme_breaks) - 1
            for i in range(k):
                col = _pick_ramp_color(theme_breaks[i + 1], theme_breaks, meta["colors"])
                classes.append({
                    "label": f"{theme_breaks[i]:,.1f} – {theme_breaks[i + 1]:,.1f}".replace(".0", ""),
                    "color": col,
                })
        else:
            for c in meta["colors"]:
                classes.append({"label": "", "color": c})

    symbols = []
    if include_hcmc_highlight:
        symbols.append({
            "key": "hcmc_highlight",
            "label": "Ranh giới Nổi bật TP. Hồ Chí Minh (Viền Đỏ-Vàng)",
            "shape": "double-line",
            "color": "#b91c1c",
            "accent": "#f59e0b",
            "count": layer_counts.get("01_hcmc_highlight_boundary", 0),
        })
    symbols.extend([
        {
            "key": "case_circles",
            "label": f"Vòng tròn tỷ lệ số ca (tối đa {max_cases:,} ca)",
            "shape": "circle",
            "color": "#be123c",
            "count": layer_counts.get("05_case_centroids", 0),
        },
        {
            "key": "hotspots",
            "label": "Điểm nóng Dịch tễ HCDC (Chữ thập đỏ)",
            "shape": "cross",
            "color": "#dc2626",
            "count": layer_counts.get("06_hcdc_hotspots", 0),
        },
        {
            "key": "outbreak_buffers",
            "label": "Vùng đệm Geodesic khoanh vùng ổ dịch",
            "shape": "buffer",
            "color": "#dc2626",
            "count": layer_counts.get("04_outbreak_buffers", 0),
        },
        {
            "key": "historical_outbreaks",
            "label": "Ổ dịch Lịch sử tích lũy (Tam giác đỏ sẫm)",
            "shape": "triangle",
            "color": "#991b1b",
            "count": layer_counts.get("07_historical_outbreaks", 0),
        },
        {
            "key": "weather_stations",
            "label": "Trạm Khí tượng & Chỉ số Aedes (KT)",
            "shape": "kt",
            "color": "#0284c7",
            "count": layer_counts.get("08_weather_stations", 0),
        },
        {
            "key": "community_pins",
            "label": "Ghim Phản ánh Cộng đồng",
            "shape": "pin",
            "color": "#312e81",
            "count": layer_counts.get("09_community_pins", 0),
        },
    ])
    if layer_counts.get("10_custom_geojson", 0) > 0:
        symbols.append({
            "key": "custom_geojson",
            "label": "Lớp GeoJSON Tùy chỉnh HCDC",
            "shape": "polygon",
            "color": "#0f766e",
            "count": layer_counts["10_custom_geojson"],
        })

    return {
        "level": level_key,
        "period": period_label,
        "theme_key": theme_key,
        "theme_title": theme_title,
        "theme_unit": theme_unit,
        "classes": classes,
        "symbols": symbols,
        "hcdc_signature": {
            "organization": "Trung tâm Kiểm soát Bệnh tật TP. Hồ Chí Minh (HCDC)",
            "exported_by": officer_name or "Cán bộ Y tế HCDC",
            "exported_at": exported_at,
        },
    }


def build_arcgis_export_bundle(
    *,
    level: str = "district",
    period: str = "latest_month",
    theme_metric: str = "risk",
    basemap: str = "streets-navigation-vector",
    include_legend: bool = True,
    enabled_layers: Optional[Dict[str, bool]] = None,
    officer_name: str = "Cán bộ HCDC",
    pins: Optional[List[Dict[str, Any]]] = None,
    cluster_actions: Optional[Dict[str, Any]] = None,
    custom_geojson: Optional[Dict[str, Any]] = None,
    hist_df: Optional[pd.DataFrame] = None,
    district_df: Optional[pd.DataFrame] = None,
    ward_df: Optional[pd.DataFrame] = None,
    clusters_df: Optional[pd.DataFrame] = None,
    dist_pred_df: Optional[pd.DataFrame] = None,
    pred_df: Optional[pd.DataFrame] = None,
    pop3_df: Optional[pd.DataFrame] = None,
    weather_hcmc_df: Optional[pd.DataFrame] = None,
    weather_hist_df: Optional[pd.DataFrame] = None,
    hcmc_districts_gj: Optional[Dict[str, Any]] = None,
    hcmc_wards_gj: Optional[Dict[str, Any]] = None,
    vn_gj: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a complete multi-layer ArcGIS export bundle highlighting TP. Hồ Chí Minh."""
    level_key = _resolve_option(level, EXPORT_LEVEL_OPTIONS, "district")
    period_key = _resolve_option(period, EXPORT_PERIOD_OPTIONS, "latest_month")
    theme_key = _resolve_option(theme_metric, EXPORT_THEME_OPTIONS, "risk")
    basemap_id = _resolve_option(basemap, ARCGIS_BASEMAP_OPTIONS, "streets-navigation-vector")

    layers_cfg = dict(DEFAULT_ENABLED_LAYERS)
    if enabled_layers:
        for k, v in enabled_layers.items():
            layers_cfg[k] = bool(v)

    src = _load_default_sources(
        level_key=level_key,
        hist_df=hist_df, district_df=district_df, ward_df=ward_df,
        clusters_df=clusters_df, dist_pred_df=dist_pred_df, pred_df=pred_df,
        pop3_df=pop3_df, weather_hcmc_df=weather_hcmc_df, weather_hist_df=weather_hist_df,
        hcmc_districts_gj=hcmc_districts_gj, hcmc_wards_gj=hcmc_wards_gj, vn_gj=vn_gj,
    )
    d_hist = src["hist_df"]
    d_dist = src["district_df"]
    d_ward = src["ward_df"]
    d_clust = src["clusters_df"]
    d_dpred = src["dist_pred_df"]
    d_ppred = src["pred_df"]
    hd_gj = src["hcmc_districts_gj"]
    hw_gj = src["hcmc_wards_gj"]
    vn_raw = src["vn_gj"]

    pop_prov, pop_dist = _build_pop_lookups(src["pop3_df"])

    # Determine resolved (year, month) window anchored to granular dataset
    if level_key == "national":
        yms, period_label = _resolve_period_yms(d_hist, period_key, min_provinces_per_ym=5)
    elif level_key in ("ward", "street"):
        yms, period_label = _resolve_period_yms(d_ward if not d_ward.empty else d_dist, period_key)
    else:
        yms, period_label = _resolve_period_yms(d_dist if not d_dist.empty else d_hist, period_key)

    n_months = max(1, len(yms))
    hcmc_wx, prov_wx = _build_weather_context(src["weather_hcmc_df"], src["weather_hist_df"], yms)

    # Latest 2026 TP.HCM province-level status note (when available in historical.csv)
    latest_hcmc_2026_note = ""
    if not d_hist.empty and "province" in d_hist.columns:
        h_2026 = d_hist[d_hist["province"].astype(str).str.contains("Hồ Chí Minh", na=False) & (d_hist["year"] >= 2026)]
        if not h_2026.empty:
            r_last = h_2026.sort_values(["year", "month"]).iloc[-1]
            latest_hcmc_2026_note = (
                f"Cập nhật toàn thành T{int(r_last['month']):02d}/{int(r_last['year'])}: "
                f"{_safe_int(r_last.get('cases')):,} ca"
            )

    # Step-1 AI predictions lookup
    dist_pred_map: Dict[str, float] = {}
    if not d_dpred.empty and "district" in d_dpred.columns:
        sp = d_dpred[d_dpred["step"] == 1] if "step" in d_dpred.columns else d_dpred
        for _, r in sp.iterrows():
            dn = normalize_hcmc_district_name(r.get("district", ""))
            dist_pred_map[dn] = dist_pred_map.get(dn, 0.0) + _safe_float(r.get("predicted_cases"), 0.0)

    prov_pred_map: Dict[str, float] = {}
    if not d_ppred.empty and "province" in d_ppred.columns:
        sp = d_ppred[d_ppred["step"] == 1] if "step" in d_ppred.columns else d_ppred
        for _, r in sp.iterrows():
            pn = str(r.get("province", ""))
            prov_pred_map[pn] = prov_pred_map.get(pn, 0.0) + _safe_float(r.get("predicted_cases"), 0.0)

    # Build HCMC highlight outer boundary & spotlight mask
    hcmc_boundary_geom, hcmc_spotlight_geom = _build_hcmc_highlight_geoms(hd_gj, vn_raw)

    # 1. Layer 01: HCMC Highlight Boundary (MultiLineString)
    highlight_features: List[Dict[str, Any]] = []
    if layers_cfg.get("hcmc_highlight", True) and hcmc_boundary_geom:
        highlight_features.append({
            "type": "Feature",
            "geometry": hcmc_boundary_geom,
            "properties": {
                "layer_id": "hcmc_highlight",
                "layer_name": "Ranh giới Nổi bật TP.HCM",
                "region_name": "TP. Hồ Chí Minh",
                "is_hcmc": True,
                "highlight_hcmc": True,
                "stroke": "#b91c1c",
                "stroke-width": 4.5,
                "stroke-opacity": 1.0,
                "accent_stroke": "#f59e0b",
                "title": "★ Ranh giới Nổi bật TP. Hồ Chí Minh",
                "description": f"Trọng tâm giám sát dịch sốt xuất huyết HCDC ({period_label}).",
            },
        })

    # 2. Layer 02: Choropleth Polygons + 03: Admin Boundaries + 05: Case Centroids
    region_rows: List[Dict[str, Any]] = []
    boundary_features: List[Dict[str, Any]] = []
    hcmc_overlay_features: List[Dict[str, Any]] = []
    unknown_ward_badges: List[Dict[str, Any]] = []

    def _prepare_district_cases() -> Dict[str, int]:
        out_c: Dict[str, int] = {}
        if d_dist.empty:
            return out_c
        sub = _filter_by_yms(d_dist, yms)
        sub = sub[sub["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
        for _, r in sub.iterrows():
            dn = normalize_hcmc_district_name(r.get("district", ""))
            out_c[dn] = out_c.get(dn, 0) + _safe_int(r.get("cases"), 0)
        return out_c

    dist_cases_map = _prepare_district_cases()

    if level_key in ("district", "pins") and hd_gj and isinstance(hd_gj.get("features"), list):
        for feat in hd_gj["features"]:
            props = dict(feat.get("properties") or {})
            dn = normalize_hcmc_district_name(props.get("district") or props.get("adm1_name1") or "")
            if not dn:
                continue
            cases_val = dist_cases_map.get(dn, 0)
            p_rec = pop_dist.get(dn, {})
            pop_val = int(p_rec.get("pop_2025") or p_rec.get("pop_2024") or 0)
            inc_val = round(cases_val / pop_val * 100000.0, 2) if pop_val > 0 else 0.0
            pred_val = round(dist_pred_map.get(dn, 0.0), 1)
            lon_c, lat_c = _representative_lon_lat(
                feat.get("geometry"),
                _safe_float(props.get("center_lat"), 10.7769),
                _safe_float(props.get("center_lon"), 106.7009),
            )
            monthly_eq = cases_val / float(n_months)
            tier = _classify_risk_tier(monthly_eq, scope="district")
            region_rows.append({
                "geometry": feat.get("geometry"),
                "region_name": dn,
                "district": dn,
                "ward": "",
                "province": "TP. Hồ Chí Minh",
                "is_hcmc": True,
                "cases": cases_val,
                "incidence_rate": inc_val,
                "predicted_cases": pred_val,
                "population": pop_val,
                "area_km2": round(_safe_float(p_rec.get("area_km2")), 2),
                "density_2023": round(_safe_float(p_rec.get("density_2023")), 1),
                "density_2024": round(_safe_float(p_rec.get("density_2024")), 1),
                "density_2025": round(_safe_float(p_rec.get("density_2025")), 1),
                "growth_3y_pct": round(_safe_float(p_rec.get("growth_3y_pct")), 2),
                "child_ratio_pct": round(_safe_float(p_rec.get("child_ratio_pct")), 1),
                "temp_mean": hcmc_wx["temp_mean"],
                "humidity_mean": hcmc_wx["humidity_mean"],
                "rain_mm": hcmc_wx["rain_mm"],
                "pm25_mean": hcmc_wx["pm25_mean"],
                "aedes_score": hcmc_wx["aedes_score"],
                "aedes_label": hcmc_wx["aedes_label"],
                "risk_tier": tier["tier_key"],
                "risk_label": tier["tier_label"],
                "risk_color": tier["color"],
                "recommendation": tier["recommendation"],
                "label_lat": lat_c,
                "label_lon": lon_c,
                "is_emphasized": level_key != "pins",
            })

    elif level_key in ("ward", "street") and hw_gj and isinstance(hw_gj.get("features"), list):
        w_sub = _filter_by_yms(d_ward, yms) if not d_ward.empty else pd.DataFrame()
        if not w_sub.empty:
            w_sub = w_sub[w_sub["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
        w_rows = (
            w_sub.groupby(["ward", "district"], as_index=False)["cases"].sum().to_dict("records")
            if not w_sub.empty else []
        )
        ward_cases_map, unmatched_dist, dist_centers = gis_metrics.build_ward_case_maps(
            w_rows, hw_gj["features"], normalize_hcmc_district_name
        )
        for d_name, cnt in unmatched_dist.items():
            if d_name in dist_centers and cnt > 0:
                unknown_ward_badges.append({
                    "name": d_name,
                    "cases": int(cnt),
                    "lat": round(dist_centers[d_name][0], 6),
                    "lon": round(dist_centers[d_name][1], 6),
                })

        for feat in hw_gj["features"]:
            props = dict(feat.get("properties") or {})
            dn = normalize_hcmc_district_name(props.get("district") or "")
            r_key = str(props.get("adm1_name1") or props.get("ward") or dn)
            cases_val = int(ward_cases_map.get(r_key, 0))
            p_rec = pop_dist.get(dn, {})
            pop_val = int(p_rec.get("pop_2025") or p_rec.get("pop_2024") or 0)
            pred_val = round(dist_pred_map.get(dn, 0.0), 1)
            lon_c, lat_c = _representative_lon_lat(
                feat.get("geometry"),
                _safe_float(props.get("center_lat"), 10.7769),
                _safe_float(props.get("center_lon"), 106.7009),
            )
            monthly_eq = cases_val / float(n_months)
            tier = _classify_risk_tier(monthly_eq, scope="local" if props.get("is_ward_split") else "district")
            region_rows.append({
                "geometry": feat.get("geometry"),
                "region_name": r_key,
                "district": dn,
                "ward": str(props.get("ward") or ""),
                "province": "TP. Hồ Chí Minh",
                "is_hcmc": True,
                "cases": cases_val,
                "incidence_rate": None,
                "predicted_cases": pred_val,
                "population": pop_val,
                "area_km2": round(_safe_float(p_rec.get("area_km2")), 2),
                "density_2023": round(_safe_float(p_rec.get("density_2023")), 1),
                "density_2024": round(_safe_float(p_rec.get("density_2024")), 1),
                "density_2025": round(_safe_float(p_rec.get("density_2025")), 1),
                "growth_3y_pct": round(_safe_float(p_rec.get("growth_3y_pct")), 2),
                "child_ratio_pct": round(_safe_float(p_rec.get("child_ratio_pct")), 1),
                "temp_mean": hcmc_wx["temp_mean"],
                "humidity_mean": hcmc_wx["humidity_mean"],
                "rain_mm": hcmc_wx["rain_mm"],
                "pm25_mean": hcmc_wx["pm25_mean"],
                "aedes_score": hcmc_wx["aedes_score"],
                "aedes_label": hcmc_wx["aedes_label"],
                "risk_tier": tier["tier_key"],
                "risk_label": tier["tier_label"],
                "risk_color": tier["color"],
                "recommendation": tier["recommendation"],
                "label_lat": lat_c,
                "label_lon": lon_c,
                "is_emphasized": True,
            })

    elif level_key == "national" and vn_raw and isinstance(vn_raw.get("features"), list):
        h_sub = _filter_by_yms(d_hist, yms) if not d_hist.empty else pd.DataFrame()
        p_cases: Dict[str, int] = {}
        p_inc: Dict[str, float] = {}
        if not h_sub.empty:
            for _, r in h_sub.groupby("province", as_index=False).agg(
                cases=("cases", "sum"),
                incidence_rate=("incidence_rate", "sum"),
            ).iterrows():
                pn = str(r["province"])
                p_cases[pn] = _safe_int(r["cases"], 0)
                p_inc[pn] = round(_safe_float(r["incidence_rate"], 0.0), 2)

        for feat in vn_raw["features"]:
            props = dict(feat.get("properties") or {})
            pn = str(props.get("adm1_name1") or props.get("adm1_name") or "").strip()
            if not pn:
                continue
            is_hcmc = "Hồ Chí Minh" in pn
            cases_val = p_cases.get(pn, 0)
            p_rec = pop_prov.get(pn, {})
            pop_val = int(p_rec.get("pop_2025") or p_rec.get("pop_2024") or 0)
            inc_val = p_inc.get(pn, round(cases_val / pop_val * 100000.0, 2) if pop_val > 0 else 0.0)
            pred_val = round(prov_pred_map.get(pn, 0.0), 1)
            wx = prov_wx.get(pn, hcmc_wx if is_hcmc else {
                "temp_mean": 26.0, "humidity_mean": 77.0, "rain_mm": 80.0,
                "pm25_mean": None, "aedes_score": 45.0, "aedes_label": "Ít thuận lợi",
            })
            vc = VN_PROVINCE_COORDS.get(pn) or {}
            lon_c, lat_c = _representative_lon_lat(
                feat.get("geometry"),
                _safe_float(vc.get("lat"), 16.0),
                _safe_float(vc.get("lon"), 107.0),
            )
            monthly_eq = cases_val / float(n_months)
            tier = _classify_risk_tier(monthly_eq, scope="province")
            region_rows.append({
                "geometry": feat.get("geometry"),
                "region_name": pn,
                "district": "",
                "ward": "",
                "province": pn,
                "is_hcmc": is_hcmc,
                "cases": cases_val,
                "incidence_rate": inc_val,
                "predicted_cases": pred_val,
                "population": pop_val,
                "area_km2": round(_safe_float(p_rec.get("area_km2")), 2),
                "density_2023": round(_safe_float(p_rec.get("density_2023")), 1),
                "density_2024": round(_safe_float(p_rec.get("density_2024")), 1),
                "density_2025": round(_safe_float(p_rec.get("density_2025")), 1),
                "growth_3y_pct": round(_safe_float(p_rec.get("growth_3y_pct")), 2),
                "child_ratio_pct": round(_safe_float(p_rec.get("child_ratio_pct")), 1),
                "temp_mean": wx.get("temp_mean"),
                "humidity_mean": wx.get("humidity_mean"),
                "rain_mm": wx.get("rain_mm"),
                "pm25_mean": wx.get("pm25_mean"),
                "aedes_score": wx.get("aedes_score"),
                "aedes_label": wx.get("aedes_label"),
                "risk_tier": tier["tier_key"],
                "risk_label": tier["tier_label"],
                "risk_color": tier["color"],
                "recommendation": tier["recommendation"],
                "label_lat": lat_c,
                "label_lon": lon_c,
                "is_emphasized": is_hcmc,
            })

        # Add HCMC internal 31-district overlay so HCMC remains rich and detailed in National mode
        if hd_gj and isinstance(hd_gj.get("features"), list):
            for feat in hd_gj["features"]:
                props = dict(feat.get("properties") or {})
                dn = normalize_hcmc_district_name(props.get("district") or props.get("adm1_name1") or "")
                if not dn:
                    continue
                d_cases = dist_cases_map.get(dn, 0)
                d_tier = _classify_risk_tier(d_cases / float(n_months), scope="district")
                lon_c, lat_c = _representative_lon_lat(
                    feat.get("geometry"),
                    _safe_float(props.get("center_lat"), 10.7769),
                    _safe_float(props.get("center_lon"), 106.7009),
                )
                hcmc_overlay_features.append({
                    "type": "Feature",
                    "geometry": feat.get("geometry"),
                    "properties": {
                        "layer_id": "hcmc_district_overlay",
                        "layer_name": "Chi tiết Quận/Huyện TP.HCM",
                        "region_name": dn,
                        "district": dn,
                        "province": "TP. Hồ Chí Minh",
                        "is_hcmc": True,
                        "cases": d_cases,
                        "predicted_cases": round(dist_pred_map.get(dn, 0.0), 1),
                        "risk_tier": d_tier["tier_key"],
                        "risk_label": d_tier["tier_label"],
                        "risk_color": d_tier["color"],
                        "label_lat": lat_c,
                        "label_lon": lon_c,
                        "fill": d_tier["color"],
                        "fill-opacity": 0.72,
                        "stroke": "#7f1d1d",
                        "stroke-width": 1.3,
                        "stroke-opacity": 0.95,
                        "title": f"{dn} ({d_cases:,} ca · {d_tier['tier_label']})",
                    },
                })

    # Apply theme coloring across region_rows
    def _theme_value(row: Dict[str, Any]) -> Optional[float]:
        if theme_key == "aedes":
            return row.get("aedes_score")
        if theme_key == "density":
            return row.get("density_2025")
        if theme_key == "forecast":
            return row.get("predicted_cases")
        if theme_key == "rain":
            return row.get("rain_mm")
        if theme_key == "temp":
            return row.get("temp_mean")
        return float(row.get("cases") or 0)

    theme_breaks: Optional[List[float]] = None
    if theme_key != "risk":
        raw_vals = [_theme_value(r) for r in region_rows]
        theme_breaks = _quantile_breaks([float(v) for v in raw_vals if v is not None], n_bins=5)

    choropleth_features: List[Dict[str, Any]] = []
    centroid_features: List[Dict[str, Any]] = []
    max_cases = max([int(r.get("cases") or 0) for r in region_rows] or [1])

    for r in region_rows:
        t_val = _theme_value(r)
        if theme_key == "risk":
            t_col = r["risk_color"]
        else:
            t_col = _pick_ramp_color(t_val, theme_breaks, _THEME_RAMPS[theme_key]["colors"])

        is_hcmc = bool(r["is_hcmc"])
        if level_key == "national":
            fill_op = 0.84 if is_hcmc else 0.34
            stroke_col = "#b91c1c" if is_hcmc else "#94a3b8"
            stroke_w = 3.2 if is_hcmc else 0.9
        elif level_key == "pins":
            fill_op = 0.42
            stroke_col = "#475569"
            stroke_w = 1.4
        else:
            fill_op = 0.72
            stroke_col = "#ffffff" if level_key == "district" else "#475569"
            stroke_w = 1.4 if level_key == "district" else 1.0

        props_out = {
            "layer_id": "choropleth",
            "layer_name": "Nền Choropleth Dịch tễ & Môi trường",
            "region_name": r["region_name"],
            "district": r["district"],
            "ward": r["ward"],
            "province": r["province"],
            "is_hcmc": is_hcmc,
            "cases": int(r["cases"]),
            "incidence_rate": r["incidence_rate"],
            "predicted_cases": r["predicted_cases"],
            "population": r["population"],
            "area_km2": r["area_km2"],
            "density_2023": r["density_2023"],
            "density_2024": r["density_2024"],
            "density_2025": r["density_2025"],
            "growth_3y_pct": r["growth_3y_pct"],
            "child_ratio_pct": r["child_ratio_pct"],
            "temp_mean": r["temp_mean"],
            "humidity_mean": r["humidity_mean"],
            "rain_mm": r["rain_mm"],
            "pm25_mean": r["pm25_mean"],
            "aedes_score": r["aedes_score"],
            "aedes_label": r["aedes_label"],
            "risk_tier": r["risk_tier"],
            "risk_label": r["risk_label"],
            "risk_color": r["risk_color"],
            "recommendation": r["recommendation"],
            "theme_metric": theme_key,
            "theme_value": t_val,
            "theme_color": t_col,
            "label_lat": r["label_lat"],
            "label_lon": r["label_lon"],
            "fill": t_col,
            "fill-opacity": fill_op,
            "stroke": stroke_col,
            "stroke-width": stroke_w,
            "stroke-opacity": 0.95,
            "title": f"{r['region_name']} ({int(r['cases']):,} ca · {r['risk_label']})",
        }
        props_out["description"] = _build_region_description(props_out)

        if layers_cfg.get("choropleth", True) and r.get("geometry"):
            choropleth_features.append({
                "type": "Feature",
                "geometry": r["geometry"],
                "properties": props_out,
            })

        if layers_cfg.get("case_circles", True) and int(r["cases"]) > 0:
            ratio = math.sqrt(max(0.0, float(r["cases"])) / max(1.0, float(max_cases)))
            circle_px = round(12.0 + 34.0 * ratio, 1)
            m_size = "large" if ratio >= 0.65 else ("medium" if ratio >= 0.3 else "small")
            centroid_features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [r["label_lon"], r["label_lat"]]},
                "properties": {
                    "layer_id": "case_circles",
                    "layer_name": "Vòng tròn tỷ lệ số ca",
                    "region_name": r["region_name"],
                    "province": r["province"],
                    "is_hcmc": is_hcmc,
                    "cases": int(r["cases"]),
                    "risk_label": r["risk_label"],
                    "circle_px": circle_px,
                    "marker-color": "#be123c" if is_hcmc else "#ea580c",
                    "marker-size": m_size,
                    "marker-symbol": "circle",
                    "title": f"{r['region_name']}: {int(r['cases']):,} ca",
                    "description": props_out["description"],
                },
            })

    # Layer 03: Admin Boundary lines (District crisp lines over wards/districts, or Province lines)
    if layers_cfg.get("boundaries_labels", True):
        bnd_src = hd_gj if level_key != "national" else vn_raw
        if bnd_src and isinstance(bnd_src.get("features"), list):
            for feat in bnd_src["features"]:
                props = dict(feat.get("properties") or {})
                nm = str(props.get("district") or props.get("adm1_name1") or "")
                line_geom = _polygon_to_boundary_geom(feat.get("geometry"))
                if not line_geom:
                    continue
                lon_c, lat_c = _representative_lon_lat(
                    feat.get("geometry"),
                    _safe_float(props.get("center_lat"), 10.7769),
                    _safe_float(props.get("center_lon"), 106.7009),
                )
                is_hcmc = level_key != "national" or ("Hồ Chí Minh" in nm)
                boundary_features.append({
                    "type": "Feature",
                    "geometry": line_geom,
                    "properties": {
                        "layer_id": "admin_boundaries",
                        "layer_name": "Ranh giới Hành chính",
                        "region_name": nm,
                        "is_hcmc": is_hcmc,
                        "label_lat": lat_c,
                        "label_lon": lon_c,
                        "stroke": "#1e293b" if level_key in ("ward", "street") else "#334155",
                        "stroke-width": 1.6 if level_key in ("ward", "street") else 1.2,
                        "stroke-opacity": 0.85,
                        "title": f"Ranh giới {nm}",
                    },
                })

    # 3. Layer 06 & 04: HCDC Hotspots + Geodesic Buffers (from clusters_df filtered to HCMC & period)
    hotspot_features: List[Dict[str, Any]] = []
    buffer_features: List[Dict[str, Any]] = []
    actions_map = cluster_actions or {}

    if not d_clust.empty and "lat" in d_clust.columns and "lon" in d_clust.columns:
        c_sub = _filter_by_yms(d_clust, yms)
        if c_sub.empty:
            # Fallback to latest available HCMC cluster months
            hcmc_all_c = d_clust[d_clust["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
            c_yms, _ = _resolve_period_yms(hcmc_all_c if not hcmc_all_c.empty else d_clust, period_key)
            c_sub = _filter_by_yms(d_clust, c_yms)

        if level_key != "national" and "province" in c_sub.columns:
            c_sub = c_sub[c_sub["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
        c_sub = c_sub.dropna(subset=["lat", "lon"]).copy()

        if not c_sub.empty:
            c_sub["_lat"] = c_sub["lat"].astype(float).round(5)
            c_sub["_lon"] = c_sub["lon"].astype(float).round(5)
            c_sub["_name"] = c_sub["name"].fillna("Điểm nóng SXH").astype(str)
            c_sub["_dist"] = c_sub["district"].fillna("").astype(str)
            c_sub["_ward"] = c_sub["ward"].fillna("").astype(str)
            c_sub["_prov"] = c_sub["province"].fillna("TP. Hồ Chí Minh").astype(str)
            c_sub["_cid"] = c_sub.get("cluster_id", c_sub["_name"]).fillna(c_sub["_name"]).astype(str)
            c_sub["_rec"] = c_sub.get("recommendation", "").fillna("").astype(str)

            agg_c = (
                c_sub.groupby(["_name", "_prov", "_dist", "_ward", "_lat", "_lon"], as_index=False)
                .agg(
                    cases=("cases", "sum"),
                    radius_meters=("radius_meters", "max"),
                    cluster_id=("_cid", "first"),
                    recommendation=("_rec", "first"),
                )
                .sort_values("cases", ascending=False)
                .head(80)
            )
            for _, r in agg_c.iterrows():
                lat_v = float(r["_lat"])
                lon_v = float(r["_lon"])
                cases_v = _safe_int(r.get("cases"), 1)
                rad_m = int(max(150, min(1500, _safe_float(r.get("radius_meters"), 350.0))))
                cid = str(r["cluster_id"])
                act = actions_map.get(cid, {})
                st_lbl = act.get("status_label", "⏳ Theo dõi HCDC")
                team = act.get("assigned_team", "")
                tier = _classify_risk_tier(cases_v / float(n_months), scope="local")
                nm = str(r["_name"])
                is_hcmc = "Hồ Chí Minh" in str(r["_prov"])

                if layers_cfg.get("hotspots", True):
                    hotspot_features.append({
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [lon_v, lat_v]},
                        "properties": {
                            "layer_id": "hcdc_hotspots",
                            "layer_name": "Điểm nóng Dịch tễ HCDC",
                            "cluster_id": cid,
                            "name": nm,
                            "province": str(r["_prov"]),
                            "district": str(r["_dist"]),
                            "ward": str(r["_ward"]),
                            "is_hcmc": is_hcmc,
                            "cases": cases_v,
                            "radius_meters": rad_m,
                            "risk_label": tier["tier_label"],
                            "status_label": st_lbl,
                            "assigned_team": team,
                            "recommendation": str(r.get("recommendation") or tier["recommendation"]),
                            "symbol_icon": "hcdcCross",
                            "marker-color": tier["color"],
                            "marker-size": "medium" if cases_v < 15 else "large",
                            "marker-symbol": "hospital",
                            "title": f"✚ {nm} ({cases_v:,} ca · {st_lbl})",
                            "description": (
                                f"Địa bàn: {r['_ward']}, {r['_dist']} ({r['_prov']})\n"
                                f"Số ca: {cases_v:,} ca · Bán kính khoanh vùng: {rad_m}m\n"
                                f"Điều phối HCDC: {st_lbl}" + (f" · {team}" if team else "")
                            ),
                        },
                    })

                if layers_cfg.get("outbreak_buffers", True):
                    buffer_features.append({
                        "type": "Feature",
                        "geometry": _point_circle_polygon(lon_v, lat_v, rad_m),
                        "properties": {
                            "layer_id": "outbreak_buffers",
                            "layer_name": "Vùng đệm Geodesic khoanh vùng ổ dịch",
                            "name": nm,
                            "district": str(r["_dist"]),
                            "is_hcmc": is_hcmc,
                            "cases": cases_v,
                            "radius_meters": rad_m,
                            "fill": "#dc2626",
                            "fill-opacity": 0.16,
                            "stroke": "#dc2626",
                            "stroke-width": 1.8,
                            "stroke-opacity": 0.85,
                            "title": f"⭕ Vùng đệm {rad_m}m — {nm} ({cases_v} ca)",
                        },
                    })

    # 4. Layer 07: Historical Outbreaks (cumulative recurring hotspots across all months)
    historical_features: List[Dict[str, Any]] = []
    if layers_cfg.get("historical_outbreaks", True) and not d_clust.empty and "lat" in d_clust.columns:
        hc = d_clust.dropna(subset=["lat", "lon"]).copy()
        if level_key != "national" and "province" in hc.columns:
            hc = hc[hc["province"].astype(str).str.contains("Hồ Chí Minh", case=False, na=False)]
        if not hc.empty:
            hc["_ym"] = hc["year"].astype(int) * 100 + hc["month"].astype(int)
            hc["_rlat"] = hc["lat"].astype(float).round(4)
            hc["_rlon"] = hc["lon"].astype(float).round(4)
            hc["name"] = hc["name"].fillna("Ổ dịch lịch sử").astype(str)
            hc["province"] = hc["province"].fillna("TP. Hồ Chí Minh").astype(str)
            hc["district"] = hc["district"].fillna("").astype(str)
            agg_hc = (
                hc.groupby(["name", "province", "district", "_rlat", "_rlon"], as_index=False)
                .agg(
                    total_cases=("cases", "sum"),
                    peak_cases=("cases", "max"),
                    outbreak_months=("_ym", "nunique"),
                )
                .sort_values(["outbreak_months", "total_cases"], ascending=[False, False])
                .head(40)
            )
            for _, r in agg_hc.iterrows():
                historical_features.append({
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [float(r["_rlon"]), float(r["_rlat"])]},
                    "properties": {
                        "layer_id": "historical_outbreaks",
                        "layer_name": "Ổ dịch Lịch sử tích lũy",
                        "name": str(r["name"]),
                        "province": str(r["province"]),
                        "district": str(r["district"]),
                        "total_cases": _safe_int(r.get("total_cases"), 0),
                        "peak_cases": _safe_int(r.get("peak_cases"), 0),
                        "outbreak_months": max(1, _safe_int(r.get("outbreak_months"), 1)),
                        "symbol_icon": "outbreakTriangle",
                        "marker-color": "#991b1b",
                        "marker-size": "medium",
                        "marker-symbol": "danger",
                        "title": f"🔺 {r['name']} ({int(r['total_cases']):,} ca / {int(r['outbreak_months'])} tháng)",
                        "description": (
                            f"Ổ dịch lịch sử tại {r['district']}, {r['province']}: "
                            f"{int(r['total_cases']):,} ca tích lũy trong {int(r['outbreak_months'])} tháng "
                            f"(đỉnh {int(r['peak_cases']):,} ca/tháng)."
                        ),
                    },
                })

    # 5. Layer 08: Weather Stations (KT + Aedes)
    weather_features: List[Dict[str, Any]] = []
    if layers_cfg.get("weather_stations", True):
        if level_key == "national":
            for prov, coords in VN_PROVINCE_COORDS.items():
                wx = prov_wx.get(prov)
                if not wx:
                    continue
                weather_features.append({
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [float(coords["lon"]), float(coords["lat"])]},
                    "properties": {
                        "layer_id": "weather_stations",
                        "layer_name": "Trạm Khí tượng & Chỉ số Aedes (KT)",
                        "name": wx["name"],
                        "province": prov,
                        "temp_mean": wx["temp_mean"],
                        "humidity_mean": wx["humidity_mean"],
                        "rain_mm": wx["rain_mm"],
                        "pm25_mean": wx.get("pm25_mean"),
                        "aedes_score": wx["aedes_score"],
                        "aedes_label": wx["aedes_label"],
                        "symbol_icon": "weatherKT",
                        "marker-color": "#0284c7",
                        "marker-size": "small",
                        "marker-symbol": "water",
                        "title": f"KT {prov}: {wx['temp_mean']}°C · Mưa {wx['rain_mm']} mm · Aedes {wx['aedes_score']}/100",
                    },
                })
        else:
            # HCMC central weather & PM2.5 station
            weather_features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [106.7009, 10.7769]},
                "properties": {
                    "layer_id": "weather_stations",
                    "layer_name": "Trạm Khí tượng & Chỉ số Aedes (KT)",
                    "name": hcmc_wx["name"],
                    "province": "TP. Hồ Chí Minh",
                    "temp_mean": hcmc_wx["temp_mean"],
                    "humidity_mean": hcmc_wx["humidity_mean"],
                    "rain_mm": hcmc_wx["rain_mm"],
                    "pm25_mean": hcmc_wx.get("pm25_mean"),
                    "aedes_score": hcmc_wx["aedes_score"],
                    "aedes_label": hcmc_wx["aedes_label"],
                    "symbol_icon": "weatherKT",
                    "marker-color": "#0284c7",
                    "marker-size": "medium",
                    "marker-symbol": "water",
                    "title": f"KT TP.HCM: {hcmc_wx['temp_mean']}°C · Mưa {hcmc_wx['rain_mm']} mm · Ẩm {hcmc_wx['humidity_mean']}% · Aedes {hcmc_wx['aedes_score']}/100",
                    "description": (
                        f"Trạm Quan trắc TP.HCM ({period_label}): Nhiệt độ {hcmc_wx['temp_mean']}°C, "
                        f"Độ ẩm {hcmc_wx['humidity_mean']}%, Mưa {hcmc_wx['rain_mm']} mm, "
                        f"PM2.5 {hcmc_wx.get('pm25_mean') or '—'} µg/m³, Chỉ số Aedes {hcmc_wx['aedes_score']}/100 ({hcmc_wx['aedes_label']})."
                    ),
                },
            })

    # 6. Layer 09: Community Pins
    pin_features: List[Dict[str, Any]] = []
    if layers_cfg.get("community_pins", True) and pins:
        for p in pins:
            if p.get("hidden") or p.get("status") == "spam":
                continue
            lat_v = _safe_float(p.get("lat"), None)
            lon_v = _safe_float(p.get("lon"), None)
            if lat_v is None or lon_v is None or (lat_v == 0.0 and lon_v == 0.0):
                continue
            st_code = str(p.get("status") or "pending")
            col_hex = _PIN_STATUS_COLORS.get(st_code, "#312e81")
            area_nm = str(p.get("area_name") or "").strip() or f"{lat_v:.4f}, {lon_v:.4f}"
            pin_features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon_v, lat_v]},
                "properties": {
                    "layer_id": "community_pins",
                    "layer_name": "Ghim Phản ánh Cộng đồng",
                    "id": p.get("id", ""),
                    "area_name": area_nm,
                    "author": p.get("author", "Người dân"),
                    "category": p.get("category", "Phản ánh cộng đồng"),
                    "comment": p.get("comment", ""),
                    "status": st_code,
                    "status_label": p.get("status_label", "⏳ Chờ xác minh"),
                    "assigned_team": p.get("assigned_team", ""),
                    "action_note": p.get("action_note", ""),
                    "upvotes": _safe_int(p.get("upvotes"), 0),
                    "created_at": p.get("created_at", ""),
                    "symbol_icon": "communityPin",
                    "marker-color": col_hex,
                    "marker-size": "medium" if level_key != "pins" else "large",
                    "marker-symbol": "marker",
                    "title": f"📌 {area_nm} ({p.get('status_label', 'Chờ xác minh')})",
                    "description": (
                        f"Người gửi: {p.get('author', 'Người dân')} · {p.get('category', '')}\n"
                        f"Nội dung: {p.get('comment', '')}\n"
                        f"Trạng thái HCDC: {p.get('status_label', '')}"
                    ),
                },
            })

    # 7. Layer 10: Custom Uploaded GeoJSON
    custom_features: List[Dict[str, Any]] = []
    if layers_cfg.get("custom_geojson", True) and custom_geojson and isinstance(custom_geojson.get("features"), list):
        for idx_cf, cf in enumerate(custom_geojson["features"]):
            if not isinstance(cf, dict) or not cf.get("geometry"):
                continue
            cprops = dict(cf.get("properties") or {})
            gtype = str((cf.get("geometry") or {}).get("type") or "")
            cprops.setdefault("title", cprops.get("name") or cprops.get("adm1_name1") or f"Đối tượng tùy chỉnh #{idx_cf + 1}")
            cprops["layer_id"] = "custom_geojson"
            cprops["layer_name"] = "Lớp GeoJSON Tùy chỉnh HCDC"
            if "Polygon" in gtype:
                cprops.setdefault("fill", "#0f766e")
                cprops.setdefault("fill-opacity", 0.38)
                cprops.setdefault("stroke", "#0f766e")
                cprops.setdefault("stroke-width", 2.0)
            elif "Line" in gtype:
                cprops.setdefault("stroke", "#7c3aed")
                cprops.setdefault("stroke-width", 2.5)
            else:
                cprops.setdefault("marker-color", "#0f766e")
                cprops.setdefault("marker-size", "medium")
                cprops.setdefault("marker-symbol", "star")
            custom_features.append({
                "type": "Feature",
                "geometry": copy.deepcopy(cf["geometry"]),
                "properties": cprops,
            })

    # Assemble per-layer FeatureCollections
    layers_dict: Dict[str, Dict[str, Any]] = {
        "01_hcmc_highlight_boundary": {"type": "FeatureCollection", "features": highlight_features},
        "02_choropleth_regions": {"type": "FeatureCollection", "features": choropleth_features},
        "03_admin_boundaries": {"type": "FeatureCollection", "features": boundary_features},
        "04_outbreak_buffers": {"type": "FeatureCollection", "features": buffer_features},
        "05_case_centroids": {"type": "FeatureCollection", "features": centroid_features},
        "06_hcdc_hotspots": {"type": "FeatureCollection", "features": hotspot_features},
        "07_historical_outbreaks": {"type": "FeatureCollection", "features": historical_features},
        "08_weather_stations": {"type": "FeatureCollection", "features": weather_features},
        "09_community_pins": {"type": "FeatureCollection", "features": pin_features},
    }
    if hcmc_overlay_features:
        layers_dict["02b_hcmc_district_overlay"] = {"type": "FeatureCollection", "features": hcmc_overlay_features}
    if custom_features:
        layers_dict["10_custom_geojson"] = {"type": "FeatureCollection", "features": custom_features}

    layer_counts = {k: len(v["features"]) for k, v in layers_dict.items()}
    exported_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    hcmc_total_cases = sum(int(r["cases"]) for r in region_rows if r["is_hcmc"])
    all_total_cases = sum(int(r["cases"]) for r in region_rows)

    legend_manifest = _build_legend_manifest(
        level_key=level_key,
        theme_key=theme_key,
        theme_breaks=theme_breaks,
        include_hcmc_highlight=bool(highlight_features),
        layer_counts=layer_counts,
        max_cases=max_cases,
        officer_name=officer_name,
        period_label=period_label,
        exported_at=exported_at,
    )

    level_display = next((k for k, v in EXPORT_LEVEL_OPTIONS.items() if v == level_key), level_key)
    theme_display = next((k for k, v in EXPORT_THEME_OPTIONS.items() if v == theme_key), theme_key)

    metadata: Dict[str, Any] = {
        "title": f"Bản đồ ArcGIS Giám sát Sốt Xuất Huyết — {level_display}",
        "organization": "Trung tâm Kiểm soát Bệnh tật TP. Hồ Chí Minh (HCDC)",
        "level": level_key,
        "level_label": level_display,
        "period": period_key,
        "resolved_period": period_label,
        "theme_metric": theme_key,
        "theme_label": theme_display,
        "basemap": basemap_id,
        "latest_hcmc_2026_note": latest_hcmc_2026_note,
        "exported_by": officer_name or "Cán bộ Y tế HCDC",
        "exported_at": exported_at,
        "include_legend": bool(include_legend),
        "hcmc_summary": {
            "total_cases": hcmc_total_cases,
            "all_regions_cases": all_total_cases,
            "regions_count": len(choropleth_features),
            "hotspots_count": len(hotspot_features),
            "buffers_count": len(buffer_features),
            "historical_outbreaks_count": len(historical_features),
            "weather_stations_count": len(weather_features),
            "community_pins_count": len(pin_features),
            "custom_features_count": len(custom_features),
            "weather": hcmc_wx,
        },
        "layers_count": layer_counts,
    }
    if include_legend:
        metadata["legend"] = legend_manifest
        metadata["arcgis_symbology"] = {
            "hcmc_highlight": {"stroke": "#b91c1c", "accent": "#f59e0b", "width_px": 4.5},
            "risk_palette": {k: {"label": v[0], "color": v[1]} for k, v in _RISK_TIER_PALETTE.items()},
            "point_icons": {
                "hcdcCross": "Chữ thập đỏ nền trắng viền #dc2626",
                "outbreakTriangle": "Tam giác đỏ sẫm nền trắng #991b1b",
                "weatherKT": "Ký hiệu KT xanh dương #0284c7",
                "communityPin": "Ghim cộng đồng xanh tím #312e81",
            },
        }
        metadata["hcdc_signature"] = legend_manifest["hcdc_signature"]

    # Combined Z-ordered GeoJSON (polygons -> overlays -> buffers -> boundaries -> highlight -> points -> custom)
    combined_features: List[Dict[str, Any]] = []
    z_order = [
        "02_choropleth_regions",
        "02b_hcmc_district_overlay",
        "04_outbreak_buffers",
        "03_admin_boundaries",
        "01_hcmc_highlight_boundary",
        "05_case_centroids",
        "07_historical_outbreaks",
        "06_hcdc_hotspots",
        "08_weather_stations",
        "09_community_pins",
        "10_custom_geojson",
    ]
    for lkey in z_order:
        if lkey in layers_dict:
            combined_features.extend(layers_dict[lkey]["features"])

    combined_geojson = {
        "type": "FeatureCollection",
        "metadata": metadata,
        "features": combined_features,
    }

    camera = (
        {"center_lon": 106.8, "center_lat": 14.5, "zoom": 6}
        if level_key == "national"
        else {"center_lon": 106.7009, "center_lat": 10.795, "zoom": 11}
    )

    top_regions = sorted(
        [
            {
                "region_name": r["region_name"],
                "district": r["district"],
                "province": r["province"],
                "is_hcmc": r["is_hcmc"],
                "cases": int(r["cases"]),
                "predicted_cases": r["predicted_cases"],
                "risk_label": r["risk_label"],
                "risk_color": r["risk_color"],
                "density_2025": r["density_2025"],
                "recommendation": r["recommendation"],
            }
            for r in region_rows
        ],
        key=lambda x: (-int(x["cases"]), -float(x["predicted_cases"] or 0.0)),
    )

    return {
        "level": level_key,
        "period": period_key,
        "resolved_period": period_label,
        "theme_metric": theme_key,
        "basemap": basemap_id,
        "include_legend": bool(include_legend),
        "enabled_layers": layers_cfg,
        "camera": camera,
        "spotlight_mask": hcmc_spotlight_geom if layers_cfg.get("hcmc_highlight", True) else None,
        "unknown_ward_badges": unknown_ward_badges,
        "layers": layers_dict,
        "combined_geojson": combined_geojson,
        "metadata": metadata,
        "legend_manifest": legend_manifest,
        "summary": metadata["hcmc_summary"],
        "top_regions": top_regions,
    }


def build_arcgis_standalone_html(bundle: Dict[str, Any], height_px: int = 600) -> str:
    """Build a self-contained ArcGIS Maps SDK 4.29 HTML map highlighting TP.HCM."""
    meta = bundle.get("metadata") or {}
    cam = bundle.get("camera") or {"center_lon": 106.7009, "center_lat": 10.795, "zoom": 11}
    basemap_id = bundle.get("basemap") or "streets-navigation-vector"
    include_legend = bool(bundle.get("include_legend", True))

    payload = {
        "level": bundle.get("level", "district"),
        "period_label": bundle.get("resolved_period", ""),
        "theme_metric": bundle.get("theme_metric", "risk"),
        "basemap": basemap_id,
        "include_legend": include_legend,
        "enabled_layers": bundle.get("enabled_layers") or DEFAULT_ENABLED_LAYERS,
        "camera": cam,
        "spotlight_mask": bundle.get("spotlight_mask"),
        "unknown_ward_badges": bundle.get("unknown_ward_badges") or [],
        "layers": bundle.get("layers") or {},
        "legend_manifest": bundle.get("legend_manifest") or {},
        "metadata": meta,
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    title_txt = _esc(meta.get("title", "Bản đồ ArcGIS Dịch tễ Sốt Xuất Huyết TP.HCM"))
    period_txt = _esc(meta.get("resolved_period", ""))
    officer_txt = _esc(meta.get("exported_by", "Cán bộ HCDC"))
    exported_at = _esc(meta.get("exported_at", ""))
    note_2026 = _esc(meta.get("latest_hcmc_2026_note", ""))
    summ = bundle.get("summary") or {}

    basemap_opts_html = "".join(
        f'<option value="{_esc(v)}"{" selected" if v == basemap_id else ""}>{_esc(k)}</option>'
        for k, v in ARCGIS_BASEMAP_OPTIONS.items()
    )
    nat_btn_html = (
        '<button type="button" class="arc-btn" id="btnZoomVN" title="Thu phóng Toàn quốc">🇻🇳 Toàn quốc</button>'
        if bundle.get("level") == "national"
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title_txt}</title>
  <link rel="stylesheet" href="https://js.arcgis.com/4.29/esri/themes/light/main.css" />
  <script src="https://js.arcgis.com/4.29/"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 100%; height: 100%; min-height: {int(height_px)}px;
      font-family: 'Be Vietnam Pro', 'Segoe UI', Roboto, Arial, sans-serif;
      background: #f1f5f9; color: #0f172a;
    }}
    #wrap {{
      position: relative; width: 100%; height: 100vh; min-height: {int(height_px)}px;
      border-radius: 12px; overflow: hidden; border: 1.5px solid #cbd5e1; background: #e2e8f0;
    }}
    #viewDiv {{ width: 100%; height: 100%; }}
    .arc-top-bar {{
      position: absolute; top: 10px; left: 54px; right: 54px; z-index: 40;
      display: flex; flex-direction: column; align-items: flex-start; gap: 6px; pointer-events: none;
    }}
    .arc-toolbar {{
      pointer-events: auto; display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
      background: rgba(255, 255, 255, 0.95); backdrop-filter: blur(8px);
      border: 1px solid #cbd5e1; border-radius: 10px; padding: 6px 10px;
      box-shadow: 0 4px 14px rgba(15, 23, 42, 0.14); font-size: 12px;
    }}
    .arc-badge {{
      font-weight: 800; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca;
      padding: 3px 8px; border-radius: 999px; font-size: 11.5px;
    }}
    .arc-btn {{
      border: 1px solid #cbd5e1; background: #f8fafc; color: #0f172a;
      padding: 4px 9px; border-radius: 7px; font-size: 11.5px; font-weight: 700;
      cursor: pointer; font-family: inherit; transition: all 0.15s ease;
    }}
    .arc-btn:hover {{ background: #e0f2fe; border-color: #0284c7; }}
    .arc-btn.active {{ background: #0284c7; color: #fff; border-color: #0284c7; }}
    .arc-btn.primary {{ background: #0f766e; color: #fff; border-color: #0f766e; }}
    .arc-btn.primary:hover {{ background: #0d605a; }}
    .arc-select {{
      border: 1px solid #cbd5e1; background: #fff; color: #0f172a;
      padding: 4px 7px; border-radius: 7px; font-size: 11.5px; font-weight: 600; font-family: inherit;
    }}
    .arc-panel {{
      pointer-events: auto; background: rgba(255, 255, 255, 0.95); color: #0f172a;
      border: 1px solid #cbd5e1; border-radius: 10px; backdrop-filter: blur(8px);
      box-shadow: 0 4px 16px rgba(15, 23, 42, 0.16); padding: 8px 11px; font-size: 11.5px;
    }}
    .arc-hdr-card {{ max-width: 470px; }}
    .arc-hdr-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
    .arc-hdr-title {{ font-weight: 800; font-size: 12.5px; color: #0f172a; }}
    .arc-hdr-sub {{ font-size: 11px; color: #475569; margin-top: 2px; }}
    .arc-kpis {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }}
    .arc-kpi {{
      background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 7px;
      padding: 3px 8px; font-size: 11px; font-weight: 700;
    }}
    .arc-kpi b {{ color: #b91c1c; }}
    .arc-legend {{
      position: absolute; left: 12px; bottom: 16px; z-index: 40;
      width: 280px; max-height: 62%; overflow-y: auto;
    }}
    .lg-hdr {{ display: flex; justify-content: space-between; align-items: center; font-weight: 800; margin-bottom: 5px; }}
    .lg-toggle {{
      border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 6px;
      padding: 1px 6px; font-size: 10.5px; cursor: pointer; font-weight: 700;
    }}
    .lg-swatches {{ display: flex; flex-wrap: wrap; gap: 5px; margin: 5px 0 7px; }}
    .lg-chip {{ display: inline-flex; align-items: center; gap: 4px; font-size: 11px; }}
    .lg-box {{ width: 12px; height: 12px; border-radius: 3px; border: 1px solid rgba(15,23,42,0.2); display: inline-block; }}
    .lg-sym-row {{ display: flex; align-items: center; gap: 7px; margin: 3.5px 0; font-size: 11px; }}
    .lg-sig {{ margin-top: 6px; padding-top: 5px; border-top: 1px dashed #cbd5e1; font-size: 10.5px; color: #475569; }}
    .arc-inspector {{
      position: absolute; right: 14px; top: 105px; z-index: 50;
      width: 310px; max-height: calc(100% - 140px); overflow-y: auto; display: none;
    }}
    .ins-hdr {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 6px; margin-bottom: 6px; }}
    .ins-title {{ font-weight: 800; font-size: 13.5px; }}
    .ins-pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; color: #fff; font-size: 10.5px; font-weight: 700; margin-top: 3px; }}
    .ins-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px; margin: 6px 0; }}
    .ins-grid div {{ background: #f1f5f9; border-radius: 7px; padding: 5px; text-align: center; }}
    .ins-grid small {{ display: block; font-size: 10px; color: #64748b; }}
    .ins-grid b {{ font-size: 13px; }}
    .ins-sec {{ border-top: 1px dashed #cbd5e1; padding-top: 6px; margin-top: 6px; font-size: 11.5px; }}
    #hoverPill {{
      position: absolute; bottom: 16px; left: 50%; transform: translateX(-50%); z-index: 45;
      display: none; background: rgba(15, 23, 42, 0.92); color: #f8fafc;
      padding: 5px 12px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
      pointer-events: none; box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25);
    }}
    @media print {{
      .arc-toolbar, .esri-ui-top-right, .esri-ui-top-left {{ display: none !important; }}
      #wrap {{ border: none; height: 95vh; }}
    }}
  </style>
</head>
<body>
  <div id="wrap">
    <div id="viewDiv"></div>
    <div class="arc-top-bar">
      <div class="arc-toolbar">
        <span class="arc-badge">★ ArcGIS TP.HCM</span>
        <button type="button" id="btn2D" class="arc-btn active">2D</button>
        <button type="button" id="btn3D" class="arc-btn">3D</button>
        <select id="basemapSel" class="arc-select" title="Chọn nền bản đồ ArcGIS">{basemap_opts_html}</select>
        <button type="button" id="btnZoomUrban" class="arc-btn" title="Phóng vào nội thành TP.HCM">🎯 Nội thành TP.HCM</button>
        <button type="button" id="btnZoomHCMC" class="arc-btn" title="Xem toàn địa bàn TP.HCM">🗺️ Toàn TP.HCM</button>
        {nat_btn_html}
        <button type="button" id="btnPng" class="arc-btn primary" title="Xuất ảnh bản đồ PNG độ phân giải cao">📷 Lưu ảnh PNG</button>
        <button type="button" id="btnPrint" class="arc-btn" title="In hoặc lưu PDF">🖨️ In / PDF</button>
      </div>
      <div id="hdrCard" class="arc-panel arc-hdr-card">
        <div class="arc-hdr-top">
          <div class="arc-hdr-title">🏥 {title_txt}</div>
          <button type="button" id="btnToggleHdr" class="lg-toggle">Thu gọn</button>
        </div>
        <div id="hdrBody">
          <div class="arc-hdr-sub">Kỳ dữ liệu: <b>{period_txt}</b>{(" · " + note_2026) if note_2026 else ""}</div>
          <div class="arc-kpis">
            <span class="arc-kpi">Ca TP.HCM: <b>{_safe_int(summ.get("total_cases")):,}</b></span>
            <span class="arc-kpi">Vùng: <b>{_safe_int(summ.get("regions_count"))}</b></span>
            <span class="arc-kpi">Điểm nóng: <b>{_safe_int(summ.get("hotspots_count"))}</b></span>
            <span class="arc-kpi">Ổ dịch LS: <b>{_safe_int(summ.get("historical_outbreaks_count"))}</b></span>
            <span class="arc-kpi">Phản ánh: <b>{_safe_int(summ.get("community_pins_count"))}</b></span>
          </div>
          <div class="arc-hdr-sub" style="margin-top:4px;">Người xuất: <b>{officer_txt}</b> · {exported_at}</div>
        </div>
      </div>
    </div>

    <div id="legendCard" class="arc-panel arc-legend" style="display:{"block" if include_legend else "none"};"></div>
    <div id="inspectorCard" class="arc-panel arc-inspector"></div>
    <div id="hoverPill"></div>
  </div>

  <script>
    const BUNDLE = {safe_json};

    function escapeHtml(s) {{
      return String(s || "")
        .replace(/&/g, "&amp;").replace(/</g, "&lt;")
        .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
    }}

    function svgUri(svg) {{
      return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    }}

    const ICONS = {{
      hcdcCross: svgUri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 22 22">' +
        '<circle cx="11" cy="11" r="9.5" fill="#ffffff" stroke="#dc2626" stroke-width="1.8"/>' +
        '<path d="M9.4,5.4 H12.6 V9.4 H16.6 V12.6 H12.6 V16.6 H9.4 V12.6 H5.4 V9.4 H9.4 Z" fill="#dc2626"/>' +
        '</svg>'
      ),
      outbreakTriangle: svgUri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 22 22">' +
        '<circle cx="11" cy="11" r="9.5" fill="#ffffff" stroke="#991b1b" stroke-width="1.8"/>' +
        '<polygon points="11,5.3 16.5,15.3 5.5,15.3" fill="#991b1b"/>' +
        '</svg>'
      ),
      weatherKT: svgUri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 22 22">' +
        '<circle cx="11" cy="11" r="9.5" fill="#ffffff" stroke="#0284c7" stroke-width="1.8"/>' +
        '<text x="11" y="14" text-anchor="middle" font-family="Arial,sans-serif" font-size="8.2" font-weight="800" fill="#0284c7">KT</text>' +
        '</svg>'
      ),
      communityPin: svgUri(
        '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 20 20">' +
        '<circle cx="10" cy="10" r="8.6" fill="#ffffff" stroke="#312e81" stroke-width="1.7"/>' +
        '<path d="M10,4.2 C8.1,4.2 6.6,5.7 6.6,7.6 C6.6,10.2 10,15.3 10,15.3 C10,15.3 13.4,10.2 13.4,7.6 C13.4,5.7 11.9,4.2 10,4.2 Z M10,9 A1.4,1.4 0 1,1 10,6.2 A1.4,1.4 0 1,1 10,9 Z" fill="#312e81"/>' +
        '</svg>'
      )
    }};

    function hexToRgba(hex, alpha) {{
      const h = String(hex || "#64748b").replace("#", "");
      if (h.length !== 6) return [100, 116, 139, alpha];
      return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), alpha];
    }}

    function ringSignedArea(ring) {{
      let s = 0;
      for (let i = 0; i < ring.length; i++) {{
        const p1 = ring[i], p2 = ring[(i + 1) % ring.length];
        s += (Number(p2[0]) - Number(p1[0])) * (Number(p2[1]) + Number(p1[1]));
      }}
      return s;
    }}

    function normalizeRingsForArcGIS(geom) {{
      if (!geom || !geom.coordinates) return [];
      const fixPoly = (rings) => rings.map((ring, idx) => {{
        const area = ringSignedArea(ring);
        const wantCw = idx === 0;
        const isCw = area > 0;
        return wantCw === isCw ? ring : ring.slice().reverse();
      }});
      if (geom.type === "Polygon") return fixPoly(geom.coordinates);
      if (geom.type === "MultiPolygon") {{
        const all = [];
        geom.coordinates.forEach((poly) => fixPoly(poly).forEach((r) => all.push(r)));
        return all;
      }}
      return [];
    }}

    function linePathsFromGeom(geom) {{
      if (!geom || !geom.coordinates) return [];
      if (geom.type === "LineString") return [geom.coordinates];
      if (geom.type === "MultiLineString") return geom.coordinates;
      return [];
    }}

    function renderLegend() {{
      const el = document.getElementById("legendCard");
      if (!el || !BUNDLE.include_legend) return;
      const man = BUNDLE.legend_manifest || {{}};
      const classes = man.classes || [];
      const syms = man.symbols || [];
      let html = `<div class="lg-hdr"><span>🗂️ Chú giải Bản đồ (${{escapeHtml(man.theme_title || "")}})</span>` +
        `<button type="button" id="btnToggleLg" class="lg-toggle">Ẩn</button></div><div id="lgBody">`;
      html += `<div class="lg-swatches">`;
      classes.forEach((c) => {{
        html += `<span class="lg-chip"><i class="lg-box" style="background:${{escapeHtml(c.color)}}"></i>${{escapeHtml(c.label)}}</span>`;
      }});
      html += `</div>`;
      syms.forEach((s) => {{
        let iconHtml = "";
        if (s.shape === "double-line") iconHtml = `<span style="display:inline-block;width:18px;height:5px;background:#b91c1c;border-top:2px solid #f59e0b;"></span>`;
        else if (s.shape === "circle") iconHtml = `<span style="display:inline-block;width:13px;height:13px;border-radius:50%;background:rgba(190,18,60,0.65);border:1.5px solid #be123c;"></span>`;
        else if (s.shape === "cross") iconHtml = `<img src="${{ICONS.hcdcCross}}" width="16" height="16" alt="" />`;
        else if (s.shape === "buffer") iconHtml = `<span style="display:inline-block;width:14px;height:14px;border-radius:50%;background:rgba(220,38,38,0.16);border:1.5px dashed #dc2626;"></span>`;
        else if (s.shape === "triangle") iconHtml = `<img src="${{ICONS.outbreakTriangle}}" width="16" height="16" alt="" />`;
        else if (s.shape === "kt") iconHtml = `<img src="${{ICONS.weatherKT}}" width="16" height="16" alt="" />`;
        else if (s.shape === "pin") iconHtml = `<img src="${{ICONS.communityPin}}" width="16" height="16" alt="" />`;
        else iconHtml = `<span class="lg-box" style="background:${{escapeHtml(s.color)}}"></span>`;
        html += `<div class="lg-sym-row">${{iconHtml}}<span>${{escapeHtml(s.label)}} <b>(${{Number(s.count || 0)}})</b></span></div>`;
      }});
      const sig = man.hcdc_signature || {{}};
      html += `<div class="lg-sig"><b>${{escapeHtml(sig.organization || "HCDC TP.HCM")}}</b><br/>` +
        `Cán bộ xuất: ${{escapeHtml(sig.exported_by || "")}}</div></div>`;
      el.innerHTML = html;
      const btn = document.getElementById("btnToggleLg");
      if (btn) btn.addEventListener("click", () => {{
        const b = document.getElementById("lgBody");
        const hidden = b.style.display === "none";
        b.style.display = hidden ? "block" : "none";
        btn.textContent = hidden ? "Ẩn" : "Mở";
      }});
    }}

    function showInspector(p) {{
      const el = document.getElementById("inspectorCard");
      if (!el || !p) return;
      const inc = p.incidence_rate != null ? Number(p.incidence_rate).toFixed(2) + "/100k" : "—";
      const fc = p.predicted_cases != null ? Number(p.predicted_cases).toFixed(1) + " ca" : "—";
      const d23 = Number(p.density_2023 || 0), d24 = Number(p.density_2024 || 0), d25 = Number(p.density_2025 || 0);
      const dMx = Math.max(d23, d24, d25, 1);
      const bar = (v, col, lb) => `<div style="text-align:center;width:30%;"><div style="font-size:9.5px;font-weight:700;color:${{col}}">${{Math.round(v).toLocaleString()}}</div>` +
        `<div style="height:${{Math.max(4, Math.round((v / dMx) * 38))}}px;background:${{col}};width:20px;margin:2px auto 0;border-radius:3px 3px 0 0;"></div>` +
        `<div style="font-size:10px;font-weight:700;">${{lb}}</div></div>`;
      el.innerHTML =
        `<div class="ins-hdr"><div><div class="ins-title">📍 ${{escapeHtml(p.region_name)}}</div>` +
        `<span class="ins-pill" style="background:${{escapeHtml(p.risk_color || "#64748b")}}">${{escapeHtml(p.risk_label || "—")}}</span></div>` +
        `<button type="button" id="insCloseBtn" class="lg-toggle">✕</button></div>` +
        `<div class="ins-grid"><div><small>Số ca</small><b>${{Number(p.cases || 0).toLocaleString()}}</b></div>` +
        `<div><small>Suất mắc</small><b>${{inc}}</b></div>` +
        `<div><small>Dự báo AI</small><b>${{fc}}</b></div></div>` +
        `<div class="ins-sec"><b>🌦️ Khí tượng &amp; Aedes</b><br/>` +
        `🌡️ ${{p.temp_mean != null ? p.temp_mean + "°C" : "—"}} · 🌧️ ${{p.rain_mm != null ? p.rain_mm + " mm" : "—"}} · ` +
        `💧 ${{p.humidity_mean != null ? p.humidity_mean + "%" : "—"}}<br/>` +
        `Aedes: <b>${{p.aedes_score != null ? p.aedes_score + "/100" : "—"}}</b> (${{escapeHtml(p.aedes_label || "")}})</div>` +
        (d25 > 0 ? `<div class="ins-sec"><b>👥 Mật độ dân số 3 năm (người/km²)</b>` +
          `<div style="display:flex;align-items:flex-end;justify-content:space-around;height:60px;border-bottom:1px solid #cbd5e1;margin-top:4px;">` +
          bar(d23, "#6366f1", "23") + bar(d24, "#0284c7", "24") + bar(d25, "#f97316", "25") + `</div></div>` : "") +
        (p.recommendation ? `<div class="ins-sec"><b>🛡️ Khuyến cáo HCDC:</b> ${{escapeHtml(p.recommendation)}}</div>` : "");
      el.style.display = "block";
      const cb = document.getElementById("insCloseBtn");
      if (cb) cb.addEventListener("click", () => {{ el.style.display = "none"; }});
    }}

    require([
      "esri/Map", "esri/views/MapView", "esri/views/SceneView",
      "esri/layers/GraphicsLayer", "esri/Graphic",
      "esri/geometry/Polygon", "esri/geometry/Polyline", "esri/geometry/Point",
      "esri/widgets/LayerList", "esri/widgets/Search", "esri/widgets/ScaleBar",
      "esri/widgets/Compass", "esri/widgets/Expand"
    ], function(
      Map, MapView, SceneView, GraphicsLayer, Graphic,
      Polygon, Polyline, Point, LayerList, Search, ScaleBar, Compass, Expand
    ) {{
      const L = BUNDLE.layers || {{}};
      const en = BUNDLE.enabled_layers || {{}};
      const regStore = {{}};
      let viewMode = "2d";
      let activeView = null;

      const choroLayer = new GraphicsLayer({{ title: "🎨 Nền Dịch tễ / Môi trường (Choropleth)", visible: en.choropleth !== false }});
      const hcmcOverlayLayer = new GraphicsLayer({{ title: "🏙️ Chi tiết 31 Quận/Huyện TP.HCM", visible: BUNDLE.level === "national" }});
      const spotlightLayer = new GraphicsLayer({{ title: "🌟 Làm nổi bật TP.HCM (Spotlight & Viền phát sáng)", visible: en.hcmc_highlight !== false }});
      const boundaryLayer = new GraphicsLayer({{ title: "🗾 Ranh giới Hành chính & Nhãn", visible: en.boundaries_labels !== false }});
      const bufferLayer = new GraphicsLayer({{ title: "⭕ Vùng đệm Geodesic Khoanh vùng Ổ dịch", visible: en.outbreak_buffers !== false }});
      const circleLayer = new GraphicsLayer({{ title: "⭕ Vòng tròn Tỷ lệ Số ca & Nhãn", visible: en.case_circles !== false }});
      const histLayer = new GraphicsLayer({{ title: "🔺 Ổ dịch Lịch sử Tích lũy", visible: en.historical_outbreaks !== false }});
      const hotspotLayer = new GraphicsLayer({{ title: "✚ Điểm nóng Dịch tễ HCDC", visible: en.hotspots !== false }});
      const weatherLayer = new GraphicsLayer({{ title: "🌦️ Trạm Khí tượng & Chỉ số Aedes (KT)", visible: en.weather_stations !== false }});
      const pinsLayer = new GraphicsLayer({{ title: "📌 Phản ánh Cộng đồng", visible: en.community_pins !== false }});
      const customLayer = new GraphicsLayer({{ title: "📁 Lớp GeoJSON Tùy chỉnh", visible: Boolean((L["10_custom_geojson"] || {{}}).features && L["10_custom_geojson"].features.length) }});

      function populateStaticLayers() {{
        // 1. Spotlight mask + glowing border + callout badge
        spotlightLayer.removeAll();
        if (BUNDLE.spotlight_mask) {{
          const mRings = normalizeRingsForArcGIS(BUNDLE.spotlight_mask);
          if (mRings.length) {{
            spotlightLayer.add(new Graphic({{
              geometry: new Polygon({{ rings: mRings, spatialReference: {{ wkid: 4326 }} }}),
              symbol: {{
                type: "simple-fill",
                color: [15, 23, 42, BUNDLE.level === "national" ? 0.30 : 0.24],
                outline: {{ color: [15, 23, 42, 0], width: 0 }}
              }}
            }}));
          }}
        }}
        ((L["01_hcmc_highlight_boundary"] || {{}}).features || []).forEach((f) => {{
          const paths = linePathsFromGeom(f.geometry);
          if (!paths.length) return;
          const line = new Polyline({{ paths: paths, spatialReference: {{ wkid: 4326 }} }});
          spotlightLayer.add(new Graphic({{ geometry: line, symbol: {{ type: "simple-line", color: [220, 38, 38, 0.28], width: 9.5, cap: "round", join: "round" }} }}));
          spotlightLayer.add(new Graphic({{ geometry: line, symbol: {{ type: "simple-line", color: [245, 158, 11, 0.95], width: 4.5, cap: "round", join: "round" }} }}));
          spotlightLayer.add(new Graphic({{ geometry: line, symbol: {{ type: "simple-line", color: [185, 28, 28, 1.0], width: 2.2, cap: "round", join: "round" }} }}));
        }});
        spotlightLayer.add(new Graphic({{
          geometry: new Point({{ longitude: 106.7009, latitude: 10.905 }}),
          symbol: {{
            type: "text", text: "★ TP. HỒ CHÍ MINH", color: [185, 28, 28, 1],
            haloColor: [254, 243, 199, 0.98], haloSize: 2.5,
            font: {{ size: 12, weight: "bold", family: "Arial, sans-serif" }}
          }}
        }}));

        // 2. National HCMC 31-district overlay
        hcmcOverlayLayer.removeAll();
        ((L["02b_hcmc_district_overlay"] || {{}}).features || []).forEach((f) => {{
          const rings = normalizeRingsForArcGIS(f.geometry);
          const p = f.properties || {{}};
          if (!rings.length) return;
          hcmcOverlayLayer.add(new Graphic({{
            geometry: new Polygon({{ rings: rings, spatialReference: {{ wkid: 4326 }} }}),
            symbol: {{ type: "simple-fill", color: hexToRgba(p.fill, 0.72), outline: {{ color: [127, 29, 29, 0.9], width: 1.2 }} }},
            attributes: p,
            popupTemplate: {{ title: "🏙️ " + escapeHtml(p.region_name), content: escapeHtml(p.title || "") }}
          }}));
        }});

        // 3. Admin boundaries & labels
        boundaryLayer.removeAll();
        ((L["03_admin_boundaries"] || {{}}).features || []).forEach((f) => {{
          const paths = linePathsFromGeom(f.geometry);
          const p = f.properties || {{}};
          if (paths.length) {{
            boundaryLayer.add(new Graphic({{
              geometry: new Polyline({{ paths: paths, spatialReference: {{ wkid: 4326 }} }}),
              symbol: {{ type: "simple-line", color: hexToRgba(p.stroke || "#334155", 0.85), width: Number(p["stroke-width"] || 1.2) }}
            }}));
          }}
          if (p.label_lon != null && p.label_lat != null && (BUNDLE.level !== "national" || p.is_hcmc)) {{
            boundaryLayer.add(new Graphic({{
              geometry: new Point({{ longitude: Number(p.label_lon), latitude: Number(p.label_lat) }}),
              symbol: {{
                type: "text", text: String(p.region_name || "").replace(/^Thành Phố\\s+/i, "TP."),
                color: [15, 23, 42, 0.92], haloColor: [255, 255, 255, 0.92], haloSize: 1.8,
                font: {{ size: BUNDLE.level === "ward" ? 8.5 : 9.5, weight: "bold", family: "Arial, sans-serif" }}
              }}
            }}));
          }}
        }});

        // 4. Outbreak geodesic buffers
        bufferLayer.removeAll();
        ((L["04_outbreak_buffers"] || {{}}).features || []).forEach((f) => {{
          const rings = normalizeRingsForArcGIS(f.geometry);
          const p = f.properties || {{}};
          if (!rings.length) return;
          bufferLayer.add(new Graphic({{
            geometry: new Polygon({{ rings: rings, spatialReference: {{ wkid: 4326 }} }}),
            symbol: {{ type: "simple-fill", color: [220, 38, 38, 0.14], outline: {{ color: [220, 38, 38, 0.85], width: 1.4, style: "dash" }} }},
            attributes: p,
            popupTemplate: {{ title: escapeHtml(p.title || "Vùng đệm Geodesic"), content: `Bán kính: <b>${{p.radius_meters || 350}}m</b> · ${{Number(p.cases || 0)}} ca` }}
          }}));
        }});

        // 5. Case centroids + unknown ward badges
        circleLayer.removeAll();
        ((L["05_case_centroids"] || {{}}).features || []).forEach((f) => {{
          const coords = (f.geometry || {{}}).coordinates || [];
          const p = f.properties || {{}};
          if (coords.length < 2) return;
          const pt = new Point({{ longitude: Number(coords[0]), latitude: Number(coords[1]) }});
          const sz = Number(p.circle_px || 16);
          circleLayer.add(new Graphic({{
            geometry: pt,
            symbol: {{ type: "simple-marker", style: "circle", size: sz, color: hexToRgba(p["marker-color"] || "#be123c", 0.58), outline: {{ color: [255, 255, 255, 0.95], width: 1.5 }} }},
            attributes: p
          }}));
          if (p.cases > 0 && (BUNDLE.level !== "ward" || p.cases >= 3)) {{
            circleLayer.add(new Graphic({{
              geometry: pt,
              symbol: {{
                type: "text", text: Number(p.cases).toLocaleString() + " ca",
                color: [127, 0, 32, 1], haloColor: [255, 255, 255, 0.96], haloSize: 2,
                yoffset: -(sz / 2 + 7), font: {{ size: 10, weight: "bold", family: "Arial, sans-serif" }}
              }},
              attributes: p
            }}));
          }}
        }});
        (BUNDLE.unknown_ward_badges || []).forEach((b) => {{
          circleLayer.add(new Graphic({{
            geometry: new Point({{ longitude: Number(b.lon), latitude: Number(b.lat) }}),
            symbol: {{
              type: "text", text: `+${{Number(b.cases).toLocaleString()}} ca chưa rõ phường`,
              color: [146, 64, 14, 1], haloColor: [255, 251, 235, 0.96], haloSize: 2.2, yoffset: 18,
              font: {{ size: 9.5, weight: "bold", family: "Arial, sans-serif" }}
            }}
          }}));
        }});

        // 6. Historical outbreaks
        histLayer.removeAll();
        ((L["07_historical_outbreaks"] || {{}}).features || []).forEach((f) => {{
          const c = (f.geometry || {{}}).coordinates || [];
          const p = f.properties || {{}};
          if (c.length < 2) return;
          histLayer.add(new Graphic({{
            geometry: new Point({{ longitude: Number(c[0]), latitude: Number(c[1]) }}),
            symbol: {{ type: "picture-marker", url: ICONS.outbreakTriangle, width: "20px", height: "20px" }},
            attributes: p,
            popupTemplate: {{ title: "🔺 " + escapeHtml(p.name), content: escapeHtml(p.description || "") }}
          }}));
        }});

        // 7. HCDC hotspots
        hotspotLayer.removeAll();
        ((L["06_hcdc_hotspots"] || {{}}).features || []).forEach((f) => {{
          const c = (f.geometry || {{}}).coordinates || [];
          const p = f.properties || {{}};
          if (c.length < 2) return;
          hotspotLayer.add(new Graphic({{
            geometry: new Point({{ longitude: Number(c[0]), latitude: Number(c[1]) }}),
            symbol: {{ type: "picture-marker", url: ICONS.hcdcCross, width: "20px", height: "20px" }},
            attributes: p,
            popupTemplate: {{ title: escapeHtml(p.title || "Điểm nóng HCDC"), content: escapeHtml(p.description || "").replace(/\\n/g, "<br/>") }}
          }}));
        }});

        // 8. Weather stations
        weatherLayer.removeAll();
        ((L["08_weather_stations"] || {{}}).features || []).forEach((f) => {{
          const c = (f.geometry || {{}}).coordinates || [];
          const p = f.properties || {{}};
          if (c.length < 2) return;
          const pt = new Point({{ longitude: Number(c[0]), latitude: Number(c[1]) }});
          weatherLayer.add(new Graphic({{
            geometry: pt,
            symbol: {{ type: "picture-marker", url: ICONS.weatherKT, width: "22px", height: "22px" }},
            attributes: p,
            popupTemplate: {{ title: "🌦️ " + escapeHtml(p.name), content: escapeHtml(p.description || p.title || "") }}
          }}));
          weatherLayer.add(new Graphic({{
            geometry: pt,
            symbol: {{
              type: "text", text: `${{p.temp_mean}}°C · Aedes ${{p.aedes_score}}/100`,
              color: [3, 105, 161, 1], haloColor: [255, 255, 255, 0.96], haloSize: 2, yoffset: 16,
              font: {{ size: 9.5, weight: "bold", family: "Arial, sans-serif" }}
            }}
          }}));
        }});

        // 9. Community pins
        pinsLayer.removeAll();
        ((L["09_community_pins"] || {{}}).features || []).forEach((f) => {{
          const c = (f.geometry || {{}}).coordinates || [];
          const p = f.properties || {{}};
          if (c.length < 2) return;
          pinsLayer.add(new Graphic({{
            geometry: new Point({{ longitude: Number(c[0]), latitude: Number(c[1]) }}),
            symbol: {{ type: "picture-marker", url: ICONS.communityPin, width: "20px", height: "20px" }},
            attributes: p,
            popupTemplate: {{ title: escapeHtml(p.title || "Phản ánh cộng đồng"), content: escapeHtml(p.description || "").replace(/\\n/g, "<br/>") }}
          }}));
        }});

        // 10. Custom GeoJSON
        customLayer.removeAll();
        ((L["10_custom_geojson"] || {{}}).features || []).forEach((f) => {{
          const g = f.geometry || {{}};
          const p = f.properties || {{}};
          if (g.type && g.type.includes("Polygon")) {{
            const rings = normalizeRingsForArcGIS(g);
            if (rings.length) customLayer.add(new Graphic({{
              geometry: new Polygon({{ rings: rings, spatialReference: {{ wkid: 4326 }} }}),
              symbol: {{ type: "simple-fill", color: hexToRgba(p.fill || "#0f766e", 0.38), outline: {{ color: hexToRgba(p.stroke || "#0f766e", 0.95), width: 2 }} }},
              attributes: p, popupTemplate: {{ title: escapeHtml(p.title || "GeoJSON Tùy chỉnh"), content: JSON.stringify(p) }}
            }}));
          }} else if (g.type && g.type.includes("Line")) {{
            const paths = linePathsFromGeom(g);
            if (paths.length) customLayer.add(new Graphic({{
              geometry: new Polyline({{ paths: paths, spatialReference: {{ wkid: 4326 }} }}),
              symbol: {{ type: "simple-line", color: hexToRgba(p.stroke || "#7c3aed", 0.95), width: 2.5 }},
              attributes: p
            }}));
          }} else if (g.type === "Point" && Array.isArray(g.coordinates)) {{
            customLayer.add(new Graphic({{
              geometry: new Point({{ longitude: Number(g.coordinates[0]), latitude: Number(g.coordinates[1]) }}),
              symbol: {{ type: "simple-marker", style: "diamond", size: 11, color: hexToRgba(p["marker-color"] || "#0f766e", 0.95), outline: {{ color: [255, 255, 255, 1], width: 1.5 }} }},
              attributes: p, popupTemplate: {{ title: escapeHtml(p.title || "Điểm tùy chỉnh"), content: escapeHtml(p.description || "") }}
            }}));
          }}
        }});
      }}

      function renderChoroplethMode(mode) {{
        choroLayer.removeAll();
        const feats = (L["02_choropleth_regions"] || {{}}).features || [];
        const mxCase = Math.max(1, ...feats.map((f) => Number((f.properties || {{}}).cases || 0)));
        feats.forEach((f) => {{
          const rings = normalizeRingsForArcGIS(f.geometry);
          const p = f.properties || {{}};
          if (!rings.length) return;
          regStore[p.region_name] = p;
          const poly = new Polygon({{ rings: rings, spatialReference: {{ wkid: 4326 }} }});
          const fillAlpha = Number(p["fill-opacity"] != null ? p["fill-opacity"] : 0.72);
          if (mode === "3d") {{
            const zScale = BUNDLE.level === "national" ? 12 : 1;
            const h = (Number(p.cases || 0) > 0 ? (320 + 8500 * Math.sqrt(Number(p.cases) / mxCase)) : 120) * zScale;
            choroLayer.add(new Graphic({{
              geometry: poly,
              symbol: {{
                type: "polygon-3d",
                symbolLayers: [{{ type: "extrude", size: h, material: {{ color: hexToRgba(p.fill, 0.85) }}, edges: {{ type: "solid", color: [255, 255, 255, 0.9], size: 1 }} }}]
              }},
              attributes: p
            }}));
          }} else {{
            choroLayer.add(new Graphic({{
              geometry: poly,
              symbol: {{
                type: "simple-fill",
                color: hexToRgba(p.fill, fillAlpha),
                outline: {{ color: hexToRgba(p.stroke || "#ffffff", 0.95), width: Number(p["stroke-width"] || 1.2) }}
              }},
              attributes: p
            }}));
          }}
        }});
      }}

      const map = new Map({{
        basemap: BUNDLE.basemap || "streets-navigation-vector",
        layers: [
          choroLayer, hcmcOverlayLayer, spotlightLayer, boundaryLayer,
          bufferLayer, circleLayer, histLayer, hotspotLayer, weatherLayer, pinsLayer, customLayer
        ]
      }});

      function createView(mode) {{
        if (activeView) {{ try {{ activeView.destroy(); }} catch (_) {{}} }}
        const c = BUNDLE.camera || {{ center_lon: 106.7009, center_lat: 10.795, zoom: 11 }};
        if (mode === "3d") {{
          activeView = new SceneView({{
            container: "viewDiv", map: map,
            camera: {{ position: {{ longitude: c.center_lon, latitude: c.center_lat - 0.16, z: BUNDLE.level === "national" ? 420000 : 28000 }}, tilt: 45, heading: 0 }}
          }});
        }} else {{
          activeView = new MapView({{
            container: "viewDiv", map: map, center: [c.center_lon, c.center_lat], zoom: c.zoom
          }});
        }}
        try {{
          activeView.ui.add(new Compass({{ view: activeView }}), "top-left");
          const ll = new Expand({{ view: activeView, content: new LayerList({{ view: activeView }}), expandTooltip: "Bật / Tắt các lớp bản đồ ArcGIS", expanded: false }});
          const sr = new Expand({{ view: activeView, content: new Search({{ view: activeView }}), expandTooltip: "Tìm địa điểm", expanded: false }});
          activeView.ui.add([ll, sr], "top-right");
          if (mode === "2d") activeView.ui.add(new ScaleBar({{ view: activeView, unit: "metric" }}), "bottom-right");
        }} catch (_) {{}}

        activeView.on("click", (evt) => {{
          activeView.hitTest(evt).then((res) => {{
            const rs = res.results || [];
            const markerHit = rs.find((r) => r && r.graphic && r.graphic.popupTemplate);
            if (markerHit) return;
            const regHit = rs.find((r) => r && r.graphic && r.graphic.attributes && r.graphic.attributes.region_name && regStore[r.graphic.attributes.region_name]);
            if (regHit) showInspector(regStore[regHit.graphic.attributes.region_name]);
          }}).catch(() => {{}});
        }});

        activeView.on("pointer-move", (evt) => {{
          activeView.hitTest(evt).then((res) => {{
            const pill = document.getElementById("hoverPill");
            const hit = (res.results || []).find((r) => r && r.graphic && r.graphic.attributes && r.graphic.attributes.title);
            if (hit) {{
              pill.textContent = hit.graphic.attributes.title;
              pill.style.display = "block";
            }} else {{
              pill.style.display = "none";
            }}
          }}).catch(() => {{}});
        }});
      }}

      populateStaticLayers();
      renderChoroplethMode("2d");
      renderLegend();
      createView("2d");

      document.getElementById("btn2D").addEventListener("click", () => {{
        if (viewMode === "2d") return;
        viewMode = "2d";
        document.getElementById("btn2D").classList.add("active");
        document.getElementById("btn3D").classList.remove("active");
        renderChoroplethMode("2d");
        createView("2d");
      }});
      document.getElementById("btn3D").addEventListener("click", () => {{
        if (viewMode === "3d") return;
        viewMode = "3d";
        document.getElementById("btn3D").classList.add("active");
        document.getElementById("btn2D").classList.remove("active");
        renderChoroplethMode("3d");
        createView("3d");
      }});
      document.getElementById("basemapSel").addEventListener("change", (e) => {{
        map.basemap = e.target.value;
      }});
      document.getElementById("btnZoomUrban").addEventListener("click", () => {{
        if (activeView) activeView.goTo({{ center: [106.7009, 10.795], zoom: 11 }}).catch(() => {{}});
      }});
      document.getElementById("btnZoomHCMC").addEventListener("click", () => {{
        if (activeView) activeView.goTo({{ center: [106.78, 10.82], zoom: 9.5 }}).catch(() => {{}});
      }});
      const btnVN = document.getElementById("btnZoomVN");
      if (btnVN) btnVN.addEventListener("click", () => {{
        if (activeView) activeView.goTo({{ center: [106.8, 15.2], zoom: 6 }}).catch(() => {{}});
      }});
      document.getElementById("btnToggleHdr").addEventListener("click", (e) => {{
        const b = document.getElementById("hdrBody");
        const hide = b.style.display !== "none";
        b.style.display = hide ? "none" : "block";
        e.target.textContent = hide ? "Mở rộng" : "Thu gọn";
      }});
      document.getElementById("btnPrint").addEventListener("click", () => window.print());
      document.getElementById("btnPng").addEventListener("click", async () => {{
        if (!activeView) return;
        try {{
          const shot = await activeView.takeScreenshot({{ format: "png", quality: 95 }});
          const img = new Image();
          img.onload = () => {{
            const padTop = 64;
            const cvs = document.createElement("canvas");
            cvs.width = img.width;
            cvs.height = img.height + padTop;
            const ctx = cvs.getContext("2d");
            ctx.fillStyle = "#0f172a";
            ctx.fillRect(0, 0, cvs.width, padTop);
            ctx.fillStyle = "#ffffff";
            ctx.font = "bold 20px Arial, sans-serif";
            ctx.fillText((BUNDLE.metadata || {{}}).title || "Bản đồ ArcGIS SXH TP.HCM", 18, 28);
            ctx.fillStyle = "#cbd5e1";
            ctx.font = "13px Arial, sans-serif";
            const m = BUNDLE.metadata || {{}};
            ctx.fillText(`Kỳ: ${{m.resolved_period || ""}} | HCDC TP.HCM | Xuất bởi: ${{m.exported_by || ""}} (${{m.exported_at || ""}})`, 18, 50);
            ctx.drawImage(img, 0, padTop);
            const a = document.createElement("a");
            a.download = "hcdc_arcgis_ban_do_tphcm.png";
            a.href = cvs.toDataURL("image/png");
            a.click();
          }};
          img.src = shot.dataUrl;
        }} catch (err) {{
          alert("Không thể chụp ảnh bản đồ: " + err);
        }}
      }});
    }});
  </script>
</body>
</html>"""


def build_arcgis_zip_package(bundle: Dict[str, Any], standalone_html: Optional[str] = None) -> bytes:
    """Bundle standalone ArcGIS HTML, combined GeoJSON, separated single-geometry GeoJSON layers & manifest into a ZIP."""
    html_text = standalone_html if standalone_html is not None else build_arcgis_standalone_html(bundle)
    combined_gj = bundle.get("combined_geojson") or {"type": "FeatureCollection", "features": []}
    layers_dict = bundle.get("layers") or {}
    legend_manifest = bundle.get("legend_manifest") or {}
    meta = bundle.get("metadata") or {}

    readme_txt = (
        "HUONG DAN SU DUNG GOI BAN DO ARCGIS HCDC (NOI BAT TP. HO CHI MINH)\n"
        "=====================================================================\n"
        f"Tieu de: {meta.get('title', '')}\n"
        f"Ky du lieu: {meta.get('resolved_period', '')}\n"
        f"Can bo xuat: {meta.get('exported_by', '')} ({meta.get('exported_at', '')})\n\n"
        "1. ban_do_arcgis_tphcm.html:\n"
        "   Mo truc tiep bang Chrome / Edge de xem ban do ArcGIS Maps SDK 4.29 day du\n"
        "   cac lop, 2D/3D, LayerList, chu giai, ho tro xuat anh PNG va in PDF.\n\n"
        "2. hcdc_ban_do_tong_hop.geojson:\n"
        "   File GeoJSON da lop co san thuoc tinh mau sac va ky hieu (geojson.io / QGIS).\n\n"
        "3. Thu muc layers/*.geojson:\n"
        "   Tach rieng tung lop don hinh hoc (Polygon / MultiLineString / Point) de\n"
        "   nhap truc tiep vao ArcGIS Online, ArcGIS Pro hoac QGIS ma khong bi mat lop.\n\n"
        "4. arcgis_symbology_legend.json:\n"
        "   Bang mo ta thang mau, ky hieu quy hoach va thong ke tong hop.\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ban_do_arcgis_tphcm.html", html_text.encode("utf-8"))
        zf.writestr(
            "hcdc_ban_do_tong_hop.geojson",
            json.dumps(combined_gj, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        zf.writestr(
            "arcgis_symbology_legend.json",
            json.dumps(legend_manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        zf.writestr("HUONG_DAN_MO_ARCGIS.txt", readme_txt.encode("utf-8"))
        for layer_name, fc in layers_dict.items():
            if not fc or not fc.get("features"):
                continue
            zf.writestr(
                f"layers/{layer_name}.geojson",
                json.dumps(fc, ensure_ascii=False, indent=2).encode("utf-8"),
            )
    return buf.getvalue()


def _iter_rings_from_geom(geom: Optional[Dict[str, Any]]) -> Iterable[List[List[float]]]:
    if not geom or not geom.get("coordinates"):
        return
    gtype = geom.get("type")
    if gtype == "Polygon":
        yield geom["coordinates"][0]
    elif gtype == "MultiPolygon":
        for poly in geom["coordinates"]:
            if poly and poly[0]:
                yield poly[0]


def _render_hcmc_vector_svg(bundle: Dict[str, Any], width: int = 820, height: int = 580) -> str:
    """Render an offline crisp SVG choropleth + symbol map highlighting mainland TP.HCM."""
    layers = bundle.get("layers") or {}
    choro_feats = (layers.get("02_choropleth_regions") or {}).get("features") or []
    overlay_feats = (layers.get("02b_hcmc_district_overlay") or {}).get("features") or []
    poly_feats = overlay_feats if (bundle.get("level") == "national" and overlay_feats) else choro_feats
    if not poly_feats:
        return "<p>Chưa có dữ liệu hình học bản đồ.</p>"

    # Filter rings to mainland TP.HCM (lat >= 10.1) so Con Dao doesn't shrink mainland viewport
    valid_rings: List[Tuple[List[List[float]], Dict[str, Any]]] = []
    all_lons: List[float] = []
    all_lats: List[float] = []
    for f in poly_feats:
        p = f.get("properties") or {}
        for ring in _iter_rings_from_geom(f.get("geometry")):
            if max(pt[1] for pt in ring) < 10.1 and bundle.get("level") != "national":
                continue
            valid_rings.append((ring, p))
            for pt in ring:
                all_lons.append(float(pt[0]))
                all_lats.append(float(pt[1]))

    if not all_lons or not all_lats:
        return "<p>Không đủ tọa độ để dựng bản đồ vector.</p>"

    min_x, max_x = min(all_lons), max(all_lons)
    min_y, max_y = min(all_lats), max(all_lats)
    pad_x = max(0.02, (max_x - min_x) * 0.06)
    pad_y = max(0.02, (max_y - min_y) * 0.06)
    min_x -= pad_x
    max_x += pad_x
    min_y -= pad_y
    max_y += pad_y

    span_x = max(1e-6, max_x - min_x)
    span_y = max(1e-6, max_y - min_y)
    inner_w = width - 40
    inner_h = height - 40
    scale = min(inner_w / span_x, inner_h / span_y)
    off_x = (width - span_x * scale) / 2.0
    off_y = (height - span_y * scale) / 2.0

    def proj(lon: float, lat: float) -> Tuple[float, float]:
        x = off_x + (lon - min_x) * scale
        y = height - off_y - (lat - min_y) * scale
        return round(x, 1), round(y, 1)

    svg_parts: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'style="width:100%;max-width:{width}px;height:auto;border:1.5px solid #cbd5e1;border-radius:10px;background:#f8fafc;">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#f8fafc"/>',
    ]

    # Polygons
    for ring, p in valid_rings:
        pts_str = " ".join(f"{proj(pt[0], pt[1])[0]},{proj(pt[0], pt[1])[1]}" for pt in ring)
        fill_col = _esc(p.get("fill") or p.get("risk_color") or "#e2e8f0")
        svg_parts.append(
            f'<polygon points="{pts_str}" fill="{fill_col}" fill-opacity="0.78" '
            f'stroke="#b91c1c" stroke-width="1.0" stroke-opacity="0.75"/>'
        )

    # Outer HCMC highlight polyline
    for f in (layers.get("01_hcmc_highlight_boundary") or {}).get("features") or []:
        g = f.get("geometry") or {}
        paths = [g["coordinates"]] if g.get("type") == "LineString" else (g.get("coordinates") or [])
        for path in paths:
            if not path or max(pt[1] for pt in path) < 10.1:
                continue
            pts_str = " ".join(f"{proj(pt[0], pt[1])[0]},{proj(pt[0], pt[1])[1]}" for pt in path)
            svg_parts.append(f'<polyline points="{pts_str}" fill="none" stroke="#f59e0b" stroke-width="4.2" stroke-linejoin="round"/>')
            svg_parts.append(f'<polyline points="{pts_str}" fill="none" stroke="#b91c1c" stroke-width="2.0" stroke-linejoin="round"/>')

    # Hotspots & pins inside mainland viewport
    for f in ((layers.get("06_hcdc_hotspots") or {}).get("features") or [])[:50]:
        c = (f.get("geometry") or {}).get("coordinates") or []
        if len(c) >= 2 and min_x <= c[0] <= max_x and min_y <= c[1] <= max_y:
            px, py = proj(float(c[0]), float(c[1]))
            svg_parts.append(f'<circle cx="{px}" cy="{py}" r="8" fill="#dc2626" fill-opacity="0.16" stroke="#dc2626" stroke-width="0.9" stroke-dasharray="2,2"/>')
            svg_parts.append(f'<circle cx="{px}" cy="{py}" r="3.4" fill="#dc2626" stroke="#ffffff" stroke-width="1"/>')

    for f in (layers.get("09_community_pins") or {}).get("features") or []:
        c = (f.get("geometry") or {}).get("coordinates") or []
        if len(c) >= 2 and min_x <= c[0] <= max_x and min_y <= c[1] <= max_y:
            px, py = proj(float(c[0]), float(c[1]))
            svg_parts.append(f'<circle cx="{px}" cy="{py}" r="4.5" fill="#312e81" stroke="#ffffff" stroke-width="1.3"/>')

    # District labels for top regions
    labeled = 0
    for f in poly_feats:
        p = f.get("properties") or {}
        lat_l = p.get("label_lat")
        lon_l = p.get("label_lon")
        if lat_l is None or lon_l is None or float(lat_l) < 10.1:
            continue
        if len(poly_feats) > 35 and int(p.get("cases") or 0) <= 0:
            continue
        if labeled >= 28:
            break
        px, py = proj(float(lon_l), float(lat_l))
        nm = _esc(str(p.get("region_name") or "").replace("Thành Phố ", "").split(" - ")[0])
        cs = int(p.get("cases") or 0)
        svg_parts.append(
            f'<text x="{px}" y="{py}" text-anchor="middle" font-size="9" font-weight="700" '
            f'fill="#0f172a" stroke="#ffffff" stroke-width="2.4" paint-order="stroke">{nm} ({cs})</text>'
        )
        labeled += 1

    # North arrow & title corner badge
    svg_parts.append(
        '<g transform="translate(768,36)">'
        '<circle cx="0" cy="0" r="18" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.2"/>'
        '<polygon points="0,-12 5,6 0,2 -5,6" fill="#b91c1c"/>'
        '<text x="0" y="15" text-anchor="middle" font-size="8" font-weight="800" fill="#0f172a">BẮC</text></g>'
    )
    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


def build_hcdc_summary_report_html(bundle: Dict[str, Any]) -> str:
    """Build a complete printable HCDC HTML report with offline vector SVG map & tables."""
    meta = bundle.get("metadata") or {}
    summ = bundle.get("summary") or {}
    wx = summ.get("weather") or {}
    top_regions = (bundle.get("top_regions") or [])[:12]
    layers = bundle.get("layers") or {}
    hotspots = ((layers.get("06_hcdc_hotspots") or {}).get("features") or [])[:12]
    pins = (layers.get("09_community_pins") or {}).get("features") or []
    svg_map = _render_hcmc_vector_svg(bundle)
    man = bundle.get("legend_manifest") or {}

    legend_pills = "".join(
        f'<span style="display:inline-flex;align-items:center;gap:5px;margin-right:12px;font-size:12px;">'
        f'<i style="display:inline-block;width:12px;height:12px;border-radius:3px;background:{_esc(c["color"])};"></i>'
        f'{_esc(c["label"])}</span>'
        for c in (man.get("classes") or [])
    )

    region_rows_html = "".join(
        f"<tr><td>{idx + 1}</td><td><b>{_esc(r['region_name'])}</b></td>"
        f"<td style='text-align:right;font-weight:700;'>{int(r['cases']):,}</td>"
        f"<td style='text-align:right;'>{float(r.get('predicted_cases') or 0):.1f}</td>"
        f"<td><span style='color:{_esc(r['risk_color'])};font-weight:700;'>{_esc(r['risk_label'])}</span></td>"
        f"<td>{_esc(r['recommendation'])}</td></tr>"
        for idx, r in enumerate(top_regions)
    )

    hotspot_rows_html = "".join(
        f"<tr><td>{idx + 1}</td><td><b>{_esc((f['properties'] or {}).get('name'))}</b></td>"
        f"<td>{_esc((f['properties'] or {}).get('district'))}</td>"
        f"<td style='text-align:right;'>{int((f['properties'] or {}).get('cases') or 0):,}</td>"
        f"<td>{_esc((f['properties'] or {}).get('status_label'))}</td></tr>"
        for idx, f in enumerate(hotspots)
    ) or "<tr><td colspan='5'>Không có điểm nóng ghi nhận trong kỳ.</td></tr>"

    pin_rows_html = "".join(
        f"<tr><td>{_esc((f['properties'] or {}).get('id'))}</td>"
        f"<td>{_esc((f['properties'] or {}).get('area_name'))}</td>"
        f"<td>{_esc((f['properties'] or {}).get('comment'))}</td>"
        f"<td>{_esc((f['properties'] or {}).get('status_label'))}</td></tr>"
        for f in pins
    ) or "<tr><td colspan='4'>Chưa có phản ánh cộng đồng nào.</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <title>{_esc(meta.get("title", "Báo cáo Giám sát SXH HCDC"))}</title>
  <style>
    body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 24px auto; max-width: 960px; line-height: 1.5; }}
    .hdr {{ border-bottom: 3px solid #b91c1c; padding-bottom: 12px; margin-bottom: 16px; display: flex; justify-content: space-between; align-items: flex-end; }}
    .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 14px 0; }}
    .kpi {{ border: 1px solid #cbd5e1; border-radius: 10px; padding: 10px 12px; background: #f8fafc; }}
    .kpi small {{ color: #475569; font-weight: 700; display: block; }}
    .kpi b {{ font-size: 20px; color: #b91c1c; }}
    table {{ width: 100%; border-collapse: collapse; margin: 10px 0 20px; font-size: 13px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 7px 9px; text-align: left; }}
    th {{ background: #f1f5f9; font-weight: 700; }}
    .map-box {{ margin: 14px 0 20px; text-align: center; }}
    .sig {{ margin-top: 24px; border-top: 1px dashed #94a3b8; padding-top: 12px; display: flex; justify-content: space-between; font-size: 13px; }}
    @media print {{ body {{ margin: 8mm; }} .no-print {{ display: none; }} }}
  </style>
</head>
<body>
  <div class="hdr">
    <div>
      <div style="font-size:12px;font-weight:800;color:#0f766e;">TRUNG TÂM KIỂM SOÁT BỆNH TẬT TP. HỒ CHÍ MINH (HCDC)</div>
      <h1 style="margin:4px 0 2px;font-size:22px;">{_esc(meta.get("title", "BÁO CÁO GIÁM SÁT SXH HCDC"))}</h1>
      <div style="font-size:13px;color:#475569;">Kỳ dữ liệu: <b>{_esc(meta.get("resolved_period", ""))}</b> · Lớp nền: {_esc(meta.get("theme_label", ""))}</div>
    </div>
    <button class="no-print" onclick="window.print()" style="padding:8px 14px;border-radius:8px;border:none;background:#0f766e;color:#fff;font-weight:700;cursor:pointer;">🖨️ In / Lưu PDF</button>
  </div>

  <div class="kpis">
    <div class="kpi"><small>Tổng ca TP.HCM trong kỳ</small><b>{_safe_int(summ.get("total_cases")):,} ca</b></div>
    <div class="kpi"><small>Điểm nóng dịch tễ</small><b>{_safe_int(summ.get("hotspots_count"))} điểm</b></div>
    <div class="kpi"><small>Ổ dịch lịch sử tích lũy</small><b>{_safe_int(summ.get("historical_outbreaks_count"))} cụm</b></div>
    <div class="kpi"><small>Khí tượng &amp; Aedes TP.HCM</small><b>{wx.get("aedes_score", "—")}/100</b></div>
  </div>

  <h2>1. Bản đồ Phân tầng Nguy cơ &amp; Điểm nóng TP. Hồ Chí Minh</h2>
  <div style="margin-bottom:8px;">{legend_pills}</div>
  <div class="map-box">{svg_map}</div>

  <h2>2. Top Khu vực Trọng điểm theo Số ca &amp; Mức Nguy cơ</h2>
  <table>
    <thead><tr><th>#</th><th>Khu vực</th><th style="text-align:right;">Số ca</th><th style="text-align:right;">Dự báo AI (+1T)</th><th>Nguy cơ</th><th>Khuyến cáo HCDC</th></tr></thead>
    <tbody>{region_rows_html}</tbody>
  </table>

  <h2>3. Điểm nóng Dịch tễ HCDC (Kèm Vùng đệm Geodesic)</h2>
  <table>
    <thead><tr><th>#</th><th>Điểm nóng / Tuyến phố</th><th>Quận / Huyện</th><th style="text-align:right;">Số ca</th><th>Trạng thái điều phối</th></tr></thead>
    <tbody>{hotspot_rows_html}</tbody>
  </table>

  <h2>4. Nhật ký Ghim Phản ánh Cộng đồng</h2>
  <table>
    <thead><tr><th>Mã</th><th>Khu vực</th><th>Nội dung phản ánh</th><th>Trạng thái xử lý</th></tr></thead>
    <tbody>{pin_rows_html}</tbody>
  </table>

  <div class="sig">
    <div><b>Đơn vị phát hành:</b> {_esc(meta.get("organization", "HCDC TP.HCM"))}</div>
    <div><b>Cán bộ xuất báo cáo:</b> {_esc(meta.get("exported_by", ""))} · Ngày xuất: {_esc(meta.get("exported_at", ""))}</div>
  </div>
</body>
</html>"""
