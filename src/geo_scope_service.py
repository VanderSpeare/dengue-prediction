"""
geo_scope_service.py
====================
Dịch vụ chuẩn hóa danh mục hành chính TP.HCM, định vị không gian (Point-in-Polygon)
trên ranh giới GeoJSON (`hcmc_wards.geojson`, `hcmc_districts.geojson`,
`vietnam_34_provinces_2025.geojson`) và kiểm soát phạm vi phân quyền RBAC cho
tài khoản Admin, Bác sĩ, Quản lý Khu vực và Quản lý Phường/Xã.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from shapely.geometry import Point, shape
    from shapely.prepared import prep

    _HAS_SHAPELY = True
except Exception:
    Point = None
    shape = None
    prep = None
    _HAS_SHAPELY = False

try:
    from . import paths
    from .data_processor import HCMC_DISTRICT_COORDS
    from .gis_mapper import normalize_hcmc_district_name
    from .mongo_data_service import mongo_data_service
except ImportError:
    import paths
    try:
        from data_processor import HCMC_DISTRICT_COORDS
    except ImportError:
        HCMC_DISTRICT_COORDS = {}
    try:
        from gis_mapper import normalize_hcmc_district_name
    except ImportError:
        def normalize_hcmc_district_name(name: str) -> str:
            s = str(name or "").strip()
            return "Thủ Đức" if s == "Thành Phố Thủ Đức" else s
    try:
        from mongo_data_service import mongo_data_service
    except ImportError:
        mongo_data_service = None

logger = logging.getLogger("geo_scope_service")

HCMC_PROVINCE_NAME = "TP. Hồ Chí Minh"
CITY_WIDE_ZONE_LABEL = "Toàn ranh giới TP.HCM"

HCMC_ZONE_PRESETS: Dict[str, List[str]] = {
    CITY_WIDE_ZONE_LABEL: [],
    "Khu Trung tâm": [
        "Quận 1",
        "Quận 3",
        "Quận 4",
        "Quận 5",
        "Quận 6",
        "Quận 10",
        "Quận 11",
        "Phú Nhuận",
    ],
    "Khu Đông (TP. Thủ Đức)": ["Thủ Đức"],
    "Khu Bắc & Tây Bắc": ["Gò Vấp", "Bình Thạnh", "Quận 12", "Hóc Môn", "Củ Chi"],
    "Khu Tây": ["Tân Bình", "Tân Phú", "Bình Tân", "Bình Chánh"],
    "Khu Nam": ["Quận 7", "Quận 8", "Nhà Bè", "Cần Giờ"],
    "Khu Mở rộng TP.HCM (Sáp nhập 2025)": [
        "Thành Phố Dĩ An",
        "Thành Phố Thuận An",
        "Thành Phố Thủ Dầu Một",
        "Thị Xã Tân Uyên",
        "Thị Xã Bến Cát",
        "Thành Phố Vũng Tàu",
        "Thị Xã Phú Mỹ",
        "Huyện Châu Đức",
        "Huyện Xuyên Mộc",
    ],
}

_BUILTIN_FALLBACK_DISTRICTS: List[str] = [
    "Quận 1", "Quận 3", "Quận 4", "Quận 5", "Quận 6", "Quận 7", "Quận 8",
    "Quận 10", "Quận 11", "Quận 12", "Bình Thạnh", "Gò Vấp", "Phú Nhuận",
    "Tân Bình", "Tân Phú", "Bình Tân", "Thủ Đức", "Bình Chánh", "Cần Giờ",
    "Củ Chi", "Hóc Môn", "Nhà Bè",
    "Thành Phố Dĩ An", "Thành Phố Thuận An", "Thành Phố Thủ Dầu Một",
    "Thị Xã Tân Uyên", "Thị Xã Bến Cát", "Thành Phố Vũng Tàu",
    "Thị Xã Phú Mỹ", "Huyện Châu Đức", "Huyện Xuyên Mộc",
]

_BUILTIN_FALLBACK_WARDS: Dict[str, List[str]] = {
    "Quận 1": ["Phường Bến Nghé", "Phường Bến Thành", "Phường Cô Giang", "Phường Cầu Kho", "Phường Đa Kao", "Phường Tân Định"],
    "Quận 3": ["Phường 1", "Phường 2", "Phường 3", "Phường 4", "Phường 5", "Phường Võ Thị Sáu"],
    "Quận 7": ["Phường Tân Phong", "Phường Tân Phú", "Phường Phú Mỹ", "Phường Bình Thuận", "Phường Tân Hưng"],
    "Bình Thạnh": ["Phường 1", "Phường 2", "Phường 11", "Phường 13", "Phường 14", "Phường 17", "Phường 19", "Phường 22", "Phường 24", "Phường 25", "Phường 26", "Phường 27", "Phường 28"],
    "Gò Vấp": ["Phường 1", "Phường 3", "Phường 5", "Phường 7", "Phường 10", "Phường 11", "Phường 14", "Phường 15", "Phường 16", "Phường 17"],
    "Thủ Đức": ["Phường Linh Trung", "Phường Linh Xuân", "Phường Hiệp Bình Chánh", "Phường Hiệp Bình Phước", "Phường Trường Thọ", "Phường Thảo Điền", "Phường Bình Trưng Đông", "Phường Long Thạnh Mỹ"],
    "Tân Bình": ["Phường 1", "Phường 2", "Phường 4", "Phường 10", "Phường 12", "Phường 13", "Phường 14", "Phường 15"],
    "Tân Phú": ["Phường Hiệp Tân", "Phường Hòa Thạnh", "Phường Phú Thọ Hòa", "Phường Sơn Kỳ", "Phường Tân Quý", "Phường Tây Thạnh"],
    "Bình Tân": ["Phường An Lạc", "Phường Bình Hưng Hòa", "Phường Bình Hưng Hòa A", "Phường Bình Trị Đông", "Phường Tân Tạo"],
    "Bình Chánh": ["Xã Bình Hưng", "Xã Phong Phú", "Xã Vĩnh Lộc A", "Xã Vĩnh Lộc B", "Thị trấn Tân Túc"],
    "Hóc Môn": ["Xã Bà Điểm", "Xã Đông Thạnh", "Xã Xuân Thới Thượng", "Thị trấn Hóc Môn"],
    "Củ Chi": ["Xã Tân An Hội", "Xã Phước Vĩnh An", "Thị trấn Củ Chi"],
}

# Expanded bounding box covering merged HCMC (incl. Bình Dương / BR-VT border area)
_HCMC_BBOX = (10.30, 11.35, 106.30, 107.60)  # (min_lat, max_lat, min_lon, max_lon)

# Prepared geometry caches keyed by (kind, id_or_len)
_PREP_CACHE: Dict[Tuple[str, int, int], List[Tuple[Any, Dict[str, Any]]]] = {}
_HCMC_PROV_CACHE: Dict[Tuple[int, int], Any] = {}


def strip_accents(text: str) -> str:
    """Chuyển chuỗi tiếng Việt sang dạng không dấu chữ thường để so khớp bền vững."""
    s = str(text or "").replace("đ", "d").replace("Đ", "D")
    s = "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s).strip().lower()


def _profile_field(profile: Any, key: str, default: Any = None) -> Any:
    if profile is None:
        return default
    if isinstance(profile, dict):
        return profile.get(key, default)
    return getattr(profile, key, default)


def _all_known_districts() -> List[str]:
    names: Set[str] = set(_BUILTIN_FALLBACK_DISTRICTS)
    for raw_k in (HCMC_DISTRICT_COORDS or {}).keys():
        norm = normalize_hcmc_district_name(raw_k)
        if norm:
            names.add(norm)
    for zone_dists in HCMC_ZONE_PRESETS.values():
        names.update(zone_dists)
    return sorted(names)


def normalize_district(name: str) -> str:
    """Chuẩn hóa tên Quận/Huyện TP.HCM (hỗ trợ cả viết tắt như Q.1, Q1, TP. Thủ Đức)."""
    raw = str(name or "").strip()
    if not raw:
        return ""
    norm = normalize_hcmc_district_name(raw)
    ascii_low = strip_accents(norm)

    if ascii_low in ("", "chua ro", "chua xac dinh", "tat ca", "tat ca quan/huyen", "none", "nan"):
        return ""

    # Shorthand "q1", "q. 1", "q 12", "quan 1"
    m_q = re.fullmatch(r"(?:q|quan)\.?\s*(\d{1,2})", ascii_low)
    if m_q:
        num = int(m_q.group(1))
        if num in (1, 3, 4, 5, 6, 7, 8, 10, 11, 12):
            return f"Quận {num}"
        if num in (2, 9):
            return "Thủ Đức"

    if "thu duc" in ascii_low:
        return "Thủ Đức"

    cleaned_low = re.sub(r"^(?:quan|huyen|thanh pho|thi xa|tp\.?|tx\.?)\s+", "", ascii_low).strip()
    known = _all_known_districts()
    for cand in known:
        cand_low = strip_accents(cand)
        cand_stripped = re.sub(r"^(?:quan|huyen|thanh pho|thi xa|tp\.?|tx\.?)\s+", "", cand_low).strip()
        if ascii_low == cand_low or (cleaned_low and cleaned_low == cand_stripped):
            return cand

    return norm


def normalize_ward_key(name: str) -> str:
    """Chuẩn hóa tên Phường/Xã thành khóa so sánh không dấu (VD: 'P.26', 'Phường 26' -> 'phuong 26')."""
    raw = strip_accents(name)
    if not raw or raw in ("chua ro", "chua xac dinh", "tat ca", "tat ca phuong/xa", "none", "nan"):
        return ""
    raw = re.sub(r"^p\.?\s*(\d+[a-z]?)$", r"phuong \1", raw)
    raw = re.sub(r"^p\.?\s+", "phuong ", raw)
    raw = re.sub(r"^x\.?\s+", "xa ", raw)
    raw = re.sub(r"^tt\.?\s+", "thi tran ", raw)
    raw = re.sub(r"\bphuong\s+0+(\d+[a-z]?)\b", r"phuong \1", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw


def format_ward_display(name: str) -> str:
    """Định dạng tên Phường/Xã dễ đọc (VD: 'P.26' -> 'Phường 26')."""
    raw = str(name or "").strip()
    if not raw:
        return ""
    m_p = re.fullmatch(r"[Pp]\.?\s*(\d+[A-Za-z]?)", raw)
    if m_p:
        val = m_p.group(1)
        if val.isdigit():
            val = str(int(val))
        return f"Phường {val}"
    m_p2 = re.fullmatch(r"(?:Phường|phường|PHƯỜNG)\s+0*(\d+[A-Za-z]?)", raw)
    if m_p2:
        return f"Phường {m_p2.group(1)}"
    return raw


def get_zone_for_district(district: str) -> str:
    """Trả về tên Cụm Khu vực chứa Quận/Huyện tương ứng."""
    dn = normalize_district(district)
    if not dn:
        return ""
    dn_low = strip_accents(dn)
    for zone_name, dists in HCMC_ZONE_PRESETS.items():
        if not dists:
            continue
        if any(strip_accents(d) == dn_low for d in dists):
            return zone_name
    return "Khu vực khác TP.HCM"


def _load_geojson_safe(mongo_key: str, file_path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if mongo_data_service and getattr(mongo_data_service, "is_connected", False):
        try:
            gj = mongo_data_service.load_geojson(mongo_key, file_path)
            if isinstance(gj, dict) and gj.get("features"):
                return gj
        except Exception:
            pass
    if file_path and Path(file_path).exists():
        try:
            return json.loads(Path(file_path).read_text(encoding="utf-8"))
        except Exception as exc:
            logger.debug("Không đọc được GeoJSON %s: %s", file_path, exc)
    return None


def get_hcmc_admin_catalog(
    districts_gj: Optional[Dict[str, Any]] = None,
    wards_gj: Optional[Dict[str, Any]] = None,
    ward_df: Any = None,
) -> Dict[str, Any]:
    """
    Tổng hợp danh mục Quận/Huyện, Phường/Xã theo Quận và Cụm Khu vực TP.HCM
    để phục vụ form phân quyền Admin và bộ lọc bình luận.
    """
    districts: Set[str] = set(_all_known_districts())
    wards_by_dist: Dict[str, Set[str]] = {
        d: set(ws) for d, ws in _BUILTIN_FALLBACK_WARDS.items()
    }

    if districts_gj is None:
        districts_gj = _load_geojson_safe(
            "hcmc_districts",
            getattr(paths, "HCMC_BOUNDARY_FILE", paths.DATA_DIR / "population" / "hcmc_districts.geojson"),
        )
    if wards_gj is None:
        wards_gj = _load_geojson_safe(
            "hcmc_wards",
            getattr(paths, "HCMC_WARDS_BOUNDARY_FILE", paths.DATA_DIR / "population" / "hcmc_wards.geojson"),
        )

    if isinstance(districts_gj, dict):
        for feat in districts_gj.get("features") or []:
            props = feat.get("properties") or {}
            dn = normalize_district(props.get("district") or props.get("adm1_name1") or "")
            if dn:
                districts.add(dn)

    if isinstance(wards_gj, dict):
        for feat in wards_gj.get("features") or []:
            props = feat.get("properties") or {}
            dn = normalize_district(props.get("district") or "")
            wn = format_ward_display(props.get("ward") or "")
            if dn:
                districts.add(dn)
            if dn and wn and strip_accents(wn) != strip_accents(dn):
                wards_by_dist.setdefault(dn, set()).add(wn)

    if ward_df is not None and hasattr(ward_df, "empty") and not ward_df.empty:
        try:
            sub = ward_df
            if "province" in sub.columns:
                sub = sub[sub["province"].astype(str).str.contains("Hồ Chí Minh|HCM", case=False, na=False)]
            for _, row in sub[["district", "ward"]].dropna().drop_duplicates().iterrows():
                dn = normalize_district(str(row["district"]))
                wn = format_ward_display(str(row["ward"]))
                if dn and wn and strip_accents(wn) not in ("chua ro", "tat ca cac phuong"):
                    districts.add(dn)
                    wards_by_dist.setdefault(dn, set()).add(wn)
        except Exception:
            pass

    sorted_districts = sorted(districts)
    sorted_wards_map: Dict[str, List[str]] = {}
    for d in sorted_districts:
        wset = wards_by_dist.get(d, set())
        # Deduplicate by normalized ward key while keeping readable display name
        by_key: Dict[str, str] = {}
        for w in sorted(wset):
            wk = normalize_ward_key(w)
            if wk and wk not in by_key:
                by_key[wk] = w
        sorted_wards_map[d] = sorted(by_key.values())

    return {
        "districts": sorted_districts,
        "wards_by_district": sorted_wards_map,
        "zones": {k: list(v) for k, v in HCMC_ZONE_PRESETS.items()},
    }


def _get_prepared_features(kind: str, gj: Optional[Dict[str, Any]]) -> List[Tuple[Any, Dict[str, Any]]]:
    if not _HAS_SHAPELY or not isinstance(gj, dict):
        return []
    feats = gj.get("features") or []
    if not feats:
        return []
    cache_key = (kind, id(gj), len(feats))
    cached = _PREP_CACHE.get(cache_key)
    if cached is not None:
        return cached
    items: List[Tuple[Any, Dict[str, Any]]] = []
    for feat in feats:
        geom = feat.get("geometry")
        props = feat.get("properties") or {}
        if not geom:
            continue
        try:
            g_obj = shape(geom)
            if not g_obj.is_empty:
                items.append((prep(g_obj), props))
        except Exception:
            continue
    # Keep cache bounded
    if len(_PREP_CACHE) > 8:
        _PREP_CACHE.clear()
    _PREP_CACHE[cache_key] = items
    return items


def _get_hcmc_province_geom(vn_gj: Optional[Dict[str, Any]]) -> Any:
    if not _HAS_SHAPELY or not isinstance(vn_gj, dict):
        return None
    feats = vn_gj.get("features") or []
    if not feats:
        return None
    cache_key = (id(vn_gj), len(feats))
    if cache_key in _HCMC_PROV_CACHE:
        return _HCMC_PROV_CACHE[cache_key]
    matched = None
    for feat in feats:
        props = feat.get("properties") or {}
        pname = strip_accents(props.get("adm1_name1") or props.get("adm1_name") or props.get("name") or "")
        if "ho chi minh" in pname:
            try:
                g_obj = shape(feat.get("geometry"))
                if not g_obj.is_empty:
                    matched = prep(g_obj)
                    break
            except Exception:
                continue
    if len(_HCMC_PROV_CACHE) > 4:
        _HCMC_PROV_CACHE.clear()
    _HCMC_PROV_CACHE[cache_key] = matched
    return matched


def _extract_geo_from_text(area_name: str) -> Tuple[str, str]:
    """Phân tích tên địa điểm tự do để trích xuất (district, ward) làm fallback."""
    txt = str(area_name or "").strip()
    if not txt:
        return "", ""
    ascii_txt = strip_accents(txt)

    found_district = ""
    # Check explicit Quận / Q. patterns first
    m_q = re.search(r"\b(?:q|quan)\.?\s*(\d{1,2})\b", ascii_txt)
    if m_q:
        found_district = normalize_district(f"Quận {m_q.group(1)}")

    if not found_district:
        # Sort longest first so "Bình Thạnh" / "Thành Phố Thủ Đức" match cleanly
        candidates = sorted(_all_known_districts(), key=len, reverse=True)
        for cand in candidates:
            cand_norm = strip_accents(cand)
            cand_short = re.sub(r"^(?:quan|huyen|thanh pho|thi xa|tp\.?|tx\.?)\s+", "", cand_norm).strip()
            if cand_norm and cand_norm in ascii_txt:
                found_district = cand
                break
            if cand_short and len(cand_short) >= 4 and re.search(rf"\b{re.escape(cand_short)}\b", ascii_txt):
                found_district = cand
                break

    found_ward = ""
    m_w_num = re.search(r"\b(?:p|phuong)\.?\s*(\d{1,2}[a-z]?)\b", ascii_txt)
    if m_w_num:
        found_ward = format_ward_display(f"Phường {m_w_num.group(1)}")
    else:
        m_w_named = re.search(r"\b(?:phuong|xa|thi tran)\s+([a-z0-9\s]+?)(?:,|-|\(|$)", txt, flags=re.IGNORECASE)
        if m_w_named:
            # Slice prefix from original string to preserve Vietnamese accents
            raw_seg = m_w_named.group(0).rstrip(",- (").strip()
            if len(raw_seg) <= 40:
                found_ward = format_ward_display(raw_seg)

    return found_district, found_ward


def resolve_pin_geography(
    lat: Optional[float],
    lon: Optional[float],
    area_name: str = "",
    *,
    districts_gj: Optional[Dict[str, Any]] = None,
    wards_gj: Optional[Dict[str, Any]] = None,
    vn_gj: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Xác định vị trí hành chính (Tỉnh, Quận/Huyện, Phường/Xã, Cụm Khu vực và
    cờ nằm trong/ngoài ranh giới TP.HCM) bằng Point-in-Polygon trên GeoJSON,
    kết hợp fallback theo văn bản `area_name`.
    """
    txt_dist, txt_ward = _extract_geo_from_text(area_name)
    province = ""
    district = ""
    ward = ""
    within_hcmc: Optional[bool] = None

    has_coords = False
    lat_f, lon_f = 0.0, 0.0
    try:
        if lat is not None and lon is not None:
            lat_f = float(lat)
            lon_f = float(lon)
            if -90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0:
                has_coords = True
    except Exception:
        has_coords = False

    if has_coords and _HAS_SHAPELY:
        pt = Point(lon_f, lat_f)

        # 1. Check HCMC wards GeoJSON
        if wards_gj is not None:
            for prep_geom, props in _get_prepared_features("wards", wards_gj):
                try:
                    if prep_geom.covers(pt):
                        within_hcmc = True
                        province = HCMC_PROVINCE_NAME
                        district = normalize_district(props.get("district") or "")
                        raw_w = format_ward_display(props.get("ward") or "")
                        is_split = bool(props.get("is_ward_split", True))
                        if raw_w and is_split and strip_accents(raw_w) != strip_accents(district):
                            ward = raw_w
                        break
                except Exception:
                    continue

        # 2. Check HCMC districts GeoJSON if not matched in wards
        if (not district) and districts_gj is not None:
            for prep_geom, props in _get_prepared_features("districts", districts_gj):
                try:
                    if prep_geom.covers(pt):
                        within_hcmc = True
                        province = HCMC_PROVINCE_NAME
                        district = normalize_district(props.get("district") or props.get("adm1_name1") or "")
                        break
                except Exception:
                    continue

        # 3. Check Vietnam province polygon if still unsure about HCMC boundary
        if within_hcmc is None and vn_gj is not None:
            hcmc_geom = _get_hcmc_province_geom(vn_gj)
            if hcmc_geom is not None:
                try:
                    within_hcmc = bool(hcmc_geom.covers(pt))
                    if within_hcmc:
                        province = HCMC_PROVINCE_NAME
                except Exception:
                    pass

    # Merge text-extracted district/ward when missing or when polygon wasn't ward-split
    if not district and txt_dist:
        district = txt_dist
    if not ward and txt_ward:
        ward = txt_ward

    # Fallback boundary check via HCMC district match or expanded HCMC bounding box
    if within_hcmc is None:
        if has_coords:
            in_bbox = (
                _HCMC_BBOX[0] <= lat_f <= _HCMC_BBOX[1]
                and _HCMC_BBOX[2] <= lon_f <= _HCMC_BBOX[3]
            )
            if in_bbox:
                within_hcmc = True
                province = province or HCMC_PROVINCE_NAME
            else:
                within_hcmc = False
                province = province or "Ngoài TP.HCM"
        elif district:
            within_hcmc = True
            province = HCMC_PROVINCE_NAME
        elif any(k in strip_accents(area_name) for k in ("ho chi minh", "tp.hcm", "tphcm", "sai gon")):
            within_hcmc = True
            province = HCMC_PROVINCE_NAME
        else:
            within_hcmc = False
            province = province or "Chưa xác định"

    if within_hcmc and not province:
        province = HCMC_PROVINCE_NAME
    elif not within_hcmc and not province:
        province = "Ngoài TP.HCM"

    zone_group = get_zone_for_district(district) if (within_hcmc and district) else (
        "TP. Hồ Chí Minh" if within_hcmc else "Ngoài TP.HCM"
    )

    return {
        "province": province,
        "district": district,
        "ward": ward,
        "zone_group": zone_group,
        "within_hcmc_boundary": bool(within_hcmc),
    }


def expand_account_managed_districts(profile: Any) -> Set[str]:
    """Mở rộng danh sách Quận/Huyện được giao (gồm cả Quận trực tiếp lẫn Cụm Khu vực)."""
    out: Set[str] = set()
    raw_dists = _profile_field(profile, "managed_districts", None) or []
    for d in raw_dists:
        dn = normalize_district(str(d))
        if dn:
            out.add(dn)
    zone = str(_profile_field(profile, "managed_zone", "") or "").strip()
    if zone and zone in HCMC_ZONE_PRESETS:
        for d in HCMC_ZONE_PRESETS[zone]:
            dn = normalize_district(d)
            if dn:
                out.add(dn)
    return out


def expand_account_managed_wards(profile: Any) -> Set[Tuple[str, str]]:
    """Trả về tập cặp (district_ascii_norm, ward_key) của tài khoản quản lý Phường/Xã."""
    out: Set[Tuple[str, str]] = set()
    raw_wards = _profile_field(profile, "managed_wards", None) or []
    for item in raw_wards:
        if isinstance(item, dict):
            dn = normalize_district(item.get("district", ""))
            wk = normalize_ward_key(item.get("ward", ""))
            if wk:
                out.add((strip_accents(dn), wk))
        elif isinstance(item, str) and "-" in item:
            parts = item.split("-", 1)
            dn = normalize_district(parts[1])
            wk = normalize_ward_key(parts[0])
            if wk:
                out.add((strip_accents(dn), wk))
    return out


def is_record_in_scope(record: Dict[str, Any], profile: Any) -> bool:
    """
    Kiểm tra một bản ghi (pin / bình luận / ổ dịch) có thuộc phạm vi quản lý
    của tài khoản đang đăng nhập hay không.
    """
    if profile is None or not isinstance(record, dict):
        return False

    role = str(_profile_field(profile, "role", "doctor") or "doctor").strip().lower()
    scope_type = str(_profile_field(profile, "scope_type", "city") or "city").strip().lower()
    if role == "admin" or scope_type == "all":
        return True

    # Ensure geography metadata exists
    rec_dist = str(record.get("district") or "").strip()
    rec_ward = str(record.get("ward") or "").strip()
    rec_prov = str(record.get("province") or "").strip()
    rec_within = record.get("within_hcmc_boundary")

    if rec_within is None or (not rec_dist and (record.get("lat") is not None or record.get("area_name"))):
        geo = resolve_pin_geography(
            record.get("lat"),
            record.get("lon"),
            str(record.get("area_name") or ""),
        )
        if not rec_dist:
            rec_dist = geo["district"]
        if not rec_ward:
            rec_ward = geo["ward"]
        if not rec_prov:
            rec_prov = geo["province"]
        if rec_within is None:
            rec_within = geo["within_hcmc_boundary"]

    within_city = bool(rec_within) or ("ho chi minh" in strip_accents(rec_prov))
    dist_norm = normalize_district(rec_dist)
    dist_ascii = strip_accents(dist_norm)
    ward_key = normalize_ward_key(rec_ward)

    if scope_type == "city":
        return within_city

    if scope_type == "area":
        managed_zone = str(_profile_field(profile, "managed_zone", "") or "").strip()
        allowed_dists = expand_account_managed_districts(profile)
        if managed_zone == CITY_WIDE_ZONE_LABEL and not allowed_dists:
            return within_city
        if not allowed_dists:
            return within_city
        allowed_ascii = {strip_accents(d) for d in allowed_dists}
        return within_city and bool(dist_ascii) and (dist_ascii in allowed_ascii)

    if scope_type == "ward":
        allowed_wards = expand_account_managed_wards(profile)
        if not allowed_wards:
            return False
        if not ward_key and record.get("area_name"):
            td, tw = _extract_geo_from_text(str(record.get("area_name")))
            if not dist_ascii and td:
                dist_ascii = strip_accents(td)
            ward_key = normalize_ward_key(tw)
        if not ward_key:
            return False
        for d_acc, w_acc in allowed_wards:
            if w_acc == ward_key and (not d_acc or d_acc == dist_ascii):
                return True
        return False

    return within_city


def filter_records_by_scope(records: List[Dict[str, Any]], profile: Any) -> List[Dict[str, Any]]:
    """Lọc danh sách bản ghi theo đúng phạm vi quyền địa lý của tài khoản."""
    if not records:
        return []
    return [r for r in records if is_record_in_scope(r, profile)]


def format_scope_summary(profile: Any) -> str:
    """Trả về chuỗi mô tả ngắn gọn phạm vi ranh giới quản lý của tài khoản."""
    if profile is None:
        return "Chưa xác định"
    role = str(_profile_field(profile, "role", "doctor") or "doctor").strip().lower()
    scope_type = str(_profile_field(profile, "scope_type", "city") or "city").strip().lower()
    if role == "admin" or scope_type == "all":
        return "Toàn hệ thống (Admin)"
    if scope_type == "city":
        return CITY_WIDE_ZONE_LABEL
    if scope_type == "area":
        zone = str(_profile_field(profile, "managed_zone", "") or "").strip()
        dists = sorted(expand_account_managed_districts(profile))
        if zone == CITY_WIDE_ZONE_LABEL and not dists:
            return CITY_WIDE_ZONE_LABEL
        if zone and dists:
            if len(dists) <= 3:
                return f"{zone}: {', '.join(dists)}"
            return f"{zone} ({len(dists)} Quận/Huyện)"
        if dists:
            return ", ".join(dists[:4]) + (f" (+{len(dists)-4})" if len(dists) > 4 else "")
        return CITY_WIDE_ZONE_LABEL
    if scope_type == "ward":
        raw_wards = _profile_field(profile, "managed_wards", None) or []
        labels = []
        for item in raw_wards:
            if isinstance(item, dict):
                w = format_ward_display(item.get("ward", ""))
                d = normalize_district(item.get("district", ""))
                if w:
                    labels.append(f"{w} ({d})" if d else w)
        if labels:
            return ", ".join(labels[:3]) + (f" (+{len(labels)-3})" if len(labels) > 3 else "")
        return "Chưa gán Phường/Xã"
    return CITY_WIDE_ZONE_LABEL
