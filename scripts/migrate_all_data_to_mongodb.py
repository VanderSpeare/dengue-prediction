"""
scripts/migrate_all_data_to_mongodb.py
======================================
Tổng hợp toàn bộ dữ liệu từ thư mục `data/` lên MongoDB Atlas (`dengue_clinic_db`):
- Group 1 (data/raw/*.xlsx): Tổng hợp & loại trùng bệnh án 2024-2025, ẩn danh/hash cột `TenBenhNhan`
  (SHA-256 prefix `ANON_`), nạp mã ICD, nạp `sxh2026.xlsx`, và nạp bảng tuần/tháng HCDC 2023-2026.
- Group 2 (data/processed/): Nạp 13 CSV + 9 JSON (bỏ qua `files.zip`).
- Group 3 (data/population/, data/gis/): Nạp CSV dân số + 3 GeoJSON nhỏ + GridFS gzip cho
  `vietnam_34_provinces_2025.geojson` và bản rút gọn `vietnam_34_provinces_2025_simplified`.
- Group 4 (data/weatherdata/): Nạp 9 CSV khí tượng/PM2.5/ML splits + `Codebook.md` (bỏ qua `archive.zip`).

Mặc định KHÔNG xóa file local. Chỉ xóa toàn bộ nội dung trong `data/` khi truyền `--delete-local`
VÀ tất cả kiểm tra xác thực trên MongoDB đều đạt 100%.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import pandas as pd
from shapely.geometry import mapping, shape

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "src"))
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import hcmc_official_cases_service
import paths
from mongo_data_service import mongo_data_service


def _hash_patient_name(val: Any) -> Optional[str]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    norm = " ".join(str(val).strip().lower().split())
    if not norm or norm in ("nan", "none"):
        return None
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return f"ANON_{digest}"


def _norm_date_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, (pd.Timestamp, datetime)):
        return None if pd.isna(val) else val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if not s or s.lower() in ("nan", "nat", "none"):
        return None
    dt = pd.to_datetime(s, errors="coerce")
    if pd.notna(dt):
        return dt.strftime("%Y-%m-%d")
    return s


def _norm_str(val: Any) -> Optional[str]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    s = " ".join(str(val).strip().split())
    if not s or s.lower() in ("nan", "none", "nat"):
        return None
    return s


def _norm_int(val: Any) -> Optional[int]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    try:
        return int(round(float(val)))
    except Exception:
        return None


def _insert_chunked(coll, records: List[Dict[str, Any]], chunk_size: int = 2000) -> int:
    coll.delete_many({})
    if not records:
        return 0
    for i in range(0, len(records), chunk_size):
        coll.insert_many(records[i : i + chunk_size], ordered=False)
    return len(records)


def migrate_raw_group() -> Dict[str, Any]:
    """Group 1: Tổng hợp, ẩn danh PII và nạp toàn bộ Excel trong data/raw/."""
    raw_dir = paths.RAW_DATA_DIR
    summary: Dict[str, Any] = {}

    # 1A. Bệnh án 2024–2025 (gộp & loại trùng giữa historical_patients.xlsx và 4 file lẻ)
    patient_sources: List[Tuple[Path, Optional[str]]] = [
        (raw_dir / "data2024.xlsx", "Sheet1"),
        (raw_dir / "data2025.xlsx", "Sheet1"),
        (raw_dir / "sot2024.xlsx", "Sheet1"),
        (raw_dir / "sot2025.xlsx", "Sheet1"),
        (raw_dir / "historical_patients.xlsx", "Sot 2024"),
        (raw_dir / "historical_patients.xlsx", "sot xuất huyết 2024"),
        (raw_dir / "historical_patients.xlsx", "sot 2025"),
        (raw_dir / "historical_patients.xlsx", "sốt xuất huyết 2025"),
    ]

    expected_cols = {
        "Idx", "TenKhoa", "TenBenhNhan", "NamSinh", "GioiTinh",
        "NgayVao", "NgayRa", "Chandoanravien", "Maicd", "Diachi",
    }
    raw_row_total = 0
    dedup_map: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    for xlsx_path, sheet_name in patient_sources:
        if not xlsx_path.exists():
            raise FileNotFoundError(f"Thiếu file raw: {xlsx_path}")
        df = pd.read_excel(xlsx_path, sheet_name=sheet_name)
        extra_cols = set(df.columns) - expected_cols
        if extra_cols:
            raise ValueError(f"Phát hiện cột lạ ngoài schema dự kiến trong {xlsx_path.name} [{sheet_name}]: {extra_cols}")

        tag = f"{xlsx_path.name}::{sheet_name}"
        for rec in df.to_dict(orient="records"):
            raw_row_total += 1
            anon_name = _hash_patient_name(rec.get("TenBenhNhan"))
            nam_sinh = _norm_int(rec.get("NamSinh"))
            gioi_tinh = _norm_str(rec.get("GioiTinh"))
            ngay_vao = _norm_date_str(rec.get("NgayVao"))
            ngay_ra = _norm_date_str(rec.get("NgayRa"))
            ma_icd = _norm_str(rec.get("Maicd"))
            dia_chi = _norm_str(rec.get("Diachi"))
            ten_khoa = _norm_str(rec.get("TenKhoa"))
            chan_doan = _norm_str(rec.get("Chandoanravien"))

            comp_key = (
                anon_name, nam_sinh, gioi_tinh, ngay_vao, ngay_ra,
                ma_icd, dia_chi, ten_khoa, chan_doan,
            )
            if comp_key in dedup_map:
                if tag not in dedup_map[comp_key]["source_files"]:
                    dedup_map[comp_key]["source_files"].append(tag)
            else:
                dedup_map[comp_key] = {
                    "Idx": _norm_int(rec.get("Idx")),
                    "TenKhoa": ten_khoa,
                    "TenBenhNhan": anon_name,
                    "NamSinh": nam_sinh,
                    "GioiTinh": gioi_tinh,
                    "NgayVao": ngay_vao,
                    "NgayRa": ngay_ra,
                    "Chandoanravien": chan_doan,
                    "Maicd": ma_icd,
                    "Diachi": dia_chi,
                    "is_anonymized": True,
                    "source_files": [tag],
                }

    dedup_records = list(dedup_map.values())
    n_patients = _insert_chunked(mongo_data_service.db["raw_patients_2024_2025"], dedup_records, chunk_size=2000)
    mongo_data_service.db["backup_metadata"].replace_one(
        {"dataset": "raw_patients_2024_2025"},
        {
            "dataset": "raw_patients_2024_2025",
            "collection": "raw_patients_2024_2025",
            "raw_row_total": raw_row_total,
            "row_count": n_patients,
            "anonymized_field": "TenBenhNhan",
            "last_backup": datetime.now().isoformat(),
            "status": "SUCCESS",
        },
        upsert=True,
    )
    summary["raw_patients_2024_2025"] = {"raw_rows": raw_row_total, "dedup_rows": n_patients}
    print(f"  [raw_patients_2024_2025] raw={raw_row_total} -> dedup={n_patients} (TenBenhNhan hashed)")

    # 1B. Mã ICD SXH (header=None để giữ nguyên dòng đầu 'A90')
    icd_df = pd.read_excel(raw_dir / "historical_patients.xlsx", sheet_name="Ma ICD SXH", header=None)
    icd_records = []
    for val in icd_df.iloc[:, 0].tolist():
        code = _norm_str(val)
        if code:
            icd_records.append({"icd_code": code})
    n_icd = _insert_chunked(mongo_data_service.db["raw_icd_codes"], icd_records, chunk_size=500)
    mongo_data_service.db["backup_metadata"].replace_one(
        {"dataset": "raw_icd_codes"},
        {"dataset": "raw_icd_codes", "collection": "raw_icd_codes", "row_count": n_icd, "last_backup": datetime.now().isoformat(), "status": "SUCCESS"},
        upsert=True,
    )
    summary["raw_icd_codes"] = n_icd
    print(f"  [raw_icd_codes] {n_icd} rows")

    # 1C. sxh2026.xlsx
    sxh26_df = pd.read_excel(raw_dir / "sxh2026.xlsx")
    if "TenBenhNhan" in sxh26_df.columns:
        sxh26_df["TenBenhNhan"] = sxh26_df["TenBenhNhan"].apply(_hash_patient_name)
    if "NgayKham" in sxh26_df.columns:
        sxh26_df["NgayKham"] = pd.to_datetime(sxh26_df["NgayKham"], errors="coerce")
    ok_26 = mongo_data_service.backup_dataframe_to_mongo("raw_sxh_2026", sxh26_df, chunk_size=3000)
    if not ok_26:
        raise RuntimeError("Lỗi backup raw_sxh_2026")
    summary["raw_sxh_2026"] = len(sxh26_df)
    print(f"  [raw_sxh_2026] {len(sxh26_df)} rows")

    # 1D. Bảng tuần/tháng chính thức TP.HCM 2023-2026 + raw_rows cho data_pipeline
    hcdc_xlsx = paths.HCMC_OFFICIAL_CASES_XLSX
    parsed = hcmc_official_cases_service.load_hcmc_official_excel(hcdc_xlsx)
    serialized_months = {
        f"{int(y):04d}-{int(m):02d}": rec
        for (y, m), rec in (parsed.get("months") or {}).items()
    }
    wb = openpyxl.load_workbook(hcdc_xlsx, data_only=True)
    ws = wb["Sốt xuất huyết TP.HCM"]
    raw_rows: List[List[Any]] = []
    for r_idx in range(1, ws.max_row + 1):
        row_out = []
        for c_idx in range(1, 16):
            v = ws.cell(r_idx, c_idx).value
            if isinstance(v, (datetime, date)):
                row_out.append(v.isoformat())
            elif isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                row_out.append(None)
            else:
                row_out.append(v)
        raw_rows.append(row_out)
    wb.close()

    hcdc_payload = {
        "months": serialized_months,
        "years": parsed.get("years") or [],
        "max_monthly_cases": parsed.get("max_monthly_cases") or 0,
        "source_path": f"mongodb://hcmc_official_cases/hcmc_official_2023_2026",
        "raw_rows": raw_rows,
    }
    ok_hcdc = mongo_data_service.save_json_document(
        "hcmc_official_2023_2026",
        hcdc_payload,
        collection_name="hcmc_official_cases",
    )
    if not ok_hcdc:
        raise RuntimeError("Lỗi backup hcmc_official_cases")
    summary["hcmc_official_2023_2026"] = {"months": len(serialized_months), "raw_rows": len(raw_rows)}
    print(f"  [hcmc_official_2023_2026] {len(serialized_months)} months, {len(raw_rows)} raw_rows")

    return summary


def migrate_processed_group() -> Dict[str, Any]:
    """Group 2: Nạp 13 CSV + 9 JSON trong data/processed/ (bỏ qua files.zip)."""
    pdir = paths.PROCESSED_DIR
    summary: Dict[str, Any] = {}

    csv_keys = [
        ("historical", pdir / "historical.csv"),
        ("district_breakdown", pdir / "district_breakdown.csv"),
        ("ward_breakdown", pdir / "ward_breakdown.csv"),
        ("street_hotspots", pdir / "street_hotspots.csv"),
        ("epidemic_clusters", pdir / "epidemic_clusters.csv"),
        ("hcmc_hotspots", pdir / "hcmc_hotspots.csv"),
        ("historical_weather", pdir / "historical_weather.csv"),
        ("latest_predictions", pdir / "latest_predictions.csv"),
        ("hcmc_district_predictions", pdir / "hcmc_district_predictions.csv"),
        ("weather_cache", pdir / "weather_cache.csv"),
        ("weatherdata_hcmc_monthly", pdir / "weatherdata_hcmc_monthly.csv"),
        ("hcmc_station_rain_multisource", pdir / "hcmc_station_rain_multisource.csv"),
        ("vietnam_rain_multisource", pdir / "vietnam_rain_multisource.csv"),
    ]
    for key, fpath in csv_keys:
        df = pd.read_csv(fpath)
        ok = mongo_data_service.backup_dataframe_to_mongo(key, df, chunk_size=2000)
        if not ok:
            raise RuntimeError(f"Lỗi backup CSV {key}")
        summary[key] = len(df)
        print(f"  [{key}] {len(df)} rows")

    # vector_store.json
    vs_path = pdir / "vector_store.json"
    if not mongo_data_service.backup_json_to_mongo("vector_store", vs_path):
        raise RuntimeError("Lỗi backup vector_store.json")
    summary["vector_store"] = "OK"

    # ai_evaluation_cache.json -> upsert key='existing_data_eval' (preserve notebook_v2_search_eval)
    ai_cache_data = json.loads((pdir / "ai_evaluation_cache.json").read_text(encoding="utf-8"))
    mongo_data_service.db["ai_evaluation_cache"].replace_one(
        {"key": "existing_data_eval"},
        {"key": "existing_data_eval", "data": ai_cache_data, "updated_at": datetime.now().isoformat()},
        upsert=True,
    )
    summary["ai_evaluation_cache"] = "upserted(existing_data_eval)"

    # map_pins.json -> upsert by id
    pins_data = json.loads((pdir / "map_pins.json").read_text(encoding="utf-8"))
    for pin in pins_data if isinstance(pins_data, list) else []:
        pid = str(pin.get("id") or "").strip()
        if pid:
            mongo_data_service.db["map_pins"].replace_one({"id": pid}, dict(pin), upsert=True)
    summary["map_pins"] = mongo_data_service.db["map_pins"].count_documents({})

    # hcdc_audit_logs.json -> upsert by id
    logs_data = json.loads((pdir / "hcdc_audit_logs.json").read_text(encoding="utf-8"))
    for entry in logs_data if isinstance(logs_data, list) else []:
        eid = str(entry.get("id") or "").strip()
        if eid:
            mongo_data_service.db["hcdc_audit_logs"].replace_one({"id": eid}, dict(entry), upsert=True)
    summary["hcdc_audit_logs"] = mongo_data_service.db["hcdc_audit_logs"].count_documents({})

    # temperature_anomalies.json -> merge + deduplicate with existing DB records
    local_anom = json.loads((pdir / "temperature_anomalies.json").read_text(encoding="utf-8"))
    existing_anom = list(mongo_data_service.db["temperature_anomalies"].find({}, {"_id": 0}))
    merged_anom: List[Dict[str, Any]] = []
    seen_anom = set()
    for r in (local_anom if isinstance(local_anom, list) else []) + existing_anom:
        if not isinstance(r, dict):
            continue
        k = (
            round(float(r.get("lat") or 0.0), 3),
            round(float(r.get("lon") or 0.0), 3),
            str(r.get("obs_date") or ""),
            str(r.get("anomaly_type") or ""),
        )
        if k not in seen_anom:
            seen_anom.add(k)
            merged_anom.append(r)
    _insert_chunked(mongo_data_service.db["temperature_anomalies"], merged_anom, chunk_size=1000)
    summary["temperature_anomalies"] = len(merged_anom)

    # 4 JSON docs -> app_json_documents
    json_doc_keys = [
        ("partial_months", pdir / "partial_months.json"),
        ("forecast_2027_summary", pdir / "forecast_2027_summary.json"),
        ("hcmc_experiment_v2_summary", pdir / "hcmc_experiment_v2_summary.json"),
        ("hcmc_experiment_v3_summary", pdir / "hcmc_experiment_v3_summary.json"),
    ]
    for jkey, jpath in json_doc_keys:
        content = json.loads(jpath.read_text(encoding="utf-8"))
        if not mongo_data_service.save_json_document(jkey, content):
            raise RuntimeError(f"Lỗi backup JSON {jkey}")
        summary[jkey] = "OK"

    print(f"  [processed JSONs] pins={summary['map_pins']}, logs={summary['hcdc_audit_logs']}, anomalies={summary['temperature_anomalies']}")
    return summary


def migrate_population_gis_group() -> Dict[str, Any]:
    """Group 3: Nạp dân số CSV + GeoJSON (GridFS gzip cho file VN 48MB + bản rút gọn)."""
    pop_dir = paths.DATA_DIR / "population"
    gis_dir = paths.GIS_DIR
    summary: Dict[str, Any] = {}

    for key, fpath in [
        ("population_adm1_2024", pop_dir / "vnm_admpop_adm1_2024.csv"),
        ("population_density_3years", pop_dir / "population_density_3years.csv"),
    ]:
        df = pd.read_csv(fpath)
        if not mongo_data_service.backup_dataframe_to_mongo(key, df, chunk_size=1000):
            raise RuntimeError(f"Lỗi backup {key}")
        summary[key] = len(df)
        print(f"  [{key}] {len(df)} rows")

    for gkey, gpath in [
        ("hcmc_districts", pop_dir / "hcmc_districts.geojson"),
        ("hcmc_wards", pop_dir / "hcmc_wards.geojson"),
        ("hcmc_flood_zones", gis_dir / "hcmc_flood_zones.geojson"),
    ]:
        obj = json.loads(gpath.read_text(encoding="utf-8"))
        if not mongo_data_service.save_geojson(gkey, obj, use_gridfs=False):
            raise RuntimeError(f"Lỗi backup GeoJSON {gkey}")
        summary[gkey] = len(obj.get("features") or [])
        print(f"  [{gkey}] {summary[gkey]} features")

    vn_path = pop_dir / "vietnam_34_provinces_2025.geojson"
    vn_obj = json.loads(vn_path.read_text(encoding="utf-8"))
    if not mongo_data_service.save_geojson("vietnam_34_provinces_2025", vn_obj, use_gridfs=True):
        raise RuntimeError("Lỗi backup vietnam_34_provinces_2025 vào GridFS")
    summary["vietnam_34_provinces_2025"] = len(vn_obj.get("features") or [])

    simp_features = []
    for feat in vn_obj.get("features") or []:
        geom = feat.get("geometry")
        props = feat.get("properties") or {}
        if not geom:
            continue
        simp = shape(geom).simplify(0.015, preserve_topology=True)
        simp_features.append({
            "type": "Feature",
            "properties": {
                "adm1_name1": props.get("adm1_name1", ""),
                "adm1_name": props.get("adm1_name", ""),
                "area_sqkm": props.get("area_sqkm"),
            },
            "geometry": mapping(simp),
        })
    vn_simp = {"type": "FeatureCollection", "features": simp_features}
    if not mongo_data_service.save_geojson("vietnam_34_provinces_2025_simplified", vn_simp, use_gridfs=False):
        raise RuntimeError("Lỗi backup vietnam_34_provinces_2025_simplified")
    summary["vietnam_34_provinces_2025_simplified"] = len(simp_features)
    print(f"  [vietnam_34_provinces_2025] full={summary['vietnam_34_provinces_2025']} (GridFS gzip), simplified={len(simp_features)}")

    return summary


def migrate_weatherdata_group() -> Dict[str, Any]:
    """Group 4: Nạp 9 CSV + Codebook.md trong data/weatherdata/ (bỏ qua archive.zip)."""
    wdir = paths.WEATHERDATA_DIR
    summary: Dict[str, Any] = {}

    w_files = [
        ("weatherdata_cleaned", wdir / "processed" / "cleaned_final.csv"),
        ("weatherdata_raw_meteo", wdir / "raw" / "raw_openmeteo.csv"),
        ("weatherdata_raw_openaq", wdir / "raw" / "raw_openaq.csv"),
        ("weatherdata_train_clean", wdir / "clean_and_features" / "train_clean.csv"),
        ("weatherdata_val_clean", wdir / "clean_and_features" / "val_clean.csv"),
        ("weatherdata_test_clean", wdir / "clean_and_features" / "test_clean.csv"),
        ("weatherdata_train_features", wdir / "clean_and_features" / "train_features.csv"),
        ("weatherdata_val_features", wdir / "clean_and_features" / "val_features.csv"),
        ("weatherdata_test_features", wdir / "clean_and_features" / "test_features.csv"),
    ]
    for key, fpath in w_files:
        df = pd.read_csv(fpath)
        if not mongo_data_service.backup_dataframe_to_mongo(key, df, chunk_size=2000):
            raise RuntimeError(f"Lỗi backup weatherdata {key}")
        summary[key] = len(df)
        print(f"  [{key}] {len(df)} rows")

    cb_text = (wdir / "Codebook.md").read_text(encoding="utf-8")
    if not mongo_data_service.save_json_document("weatherdata_codebook", {"filename": "Codebook.md", "markdown": cb_text}):
        raise RuntimeError("Lỗi backup Codebook.md")
    summary["weatherdata_codebook"] = len(cb_text)
    print(f"  [weatherdata_codebook] {len(cb_text)} chars")
    return summary


def verify_migration() -> Tuple[bool, List[str]]:
    """Xác thực toàn bộ collection, JSON/GeoJSON/GridFS và kiểm tra ẩn danh PII."""
    errors: List[str] = []
    db = mongo_data_service.db

    required_collections = [
        "raw_patients_2024_2025",
        "raw_icd_codes",
        "raw_sxh_2026",
        "hcmc_official_cases",
        "historical_cases",
        "district_breakdown",
        "ward_breakdown",
        "street_hotspots",
        "epidemic_clusters",
        "hcmc_hotspots",
        "historical_weather",
        "latest_predictions",
        "hcmc_district_predictions",
        "weather_cache",
        "weatherdata_hcmc_monthly",
        "hcmc_station_rain_multisource",
        "vietnam_rain_multisource",
        "vector_store",
        "ai_evaluation_cache",
        "map_pins",
        "hcdc_audit_logs",
        "temperature_anomalies",
        "app_json_documents",
        "population_adm1_2024",
        "population_density_3years",
        "gis_geojson_documents",
        "weatherdata_cleaned",
        "weatherdata_raw_meteo",
        "weatherdata_raw_openaq",
        "weatherdata_train_clean",
        "weatherdata_val_clean",
        "weatherdata_test_clean",
        "weatherdata_train_features",
        "weatherdata_val_features",
        "weatherdata_test_features",
    ]
    for c in required_collections:
        cnt = db[c].count_documents({})
        if cnt <= 0:
            errors.append(f"Collection '{c}' rỗng (count={cnt})")

    # PII anonymization check
    unmasked_cnt = db["raw_patients_2024_2025"].count_documents({
        "TenBenhNhan": {"$ne": None, "$not": {"$regex": "^ANON_"}}
    })
    if unmasked_cnt > 0:
        errors.append(f"Phát hiện {unmasked_cnt} bản ghi có TenBenhNhan chưa ẩn danh!")

    # JSON documents check
    for jkey in [
        "partial_months",
        "forecast_2027_summary",
        "hcmc_experiment_v2_summary",
        "hcmc_experiment_v3_summary",
        "weatherdata_codebook",
    ]:
        val = mongo_data_service.load_json_document(jkey)
        if val is None:
            errors.append(f"Thiếu JSON document '{jkey}' trong app_json_documents")

    hcdc_doc = mongo_data_service.load_json_document("hcmc_official_2023_2026", collection_name="hcmc_official_cases")
    if not isinstance(hcdc_doc, dict) or not hcdc_doc.get("months") or not hcdc_doc.get("raw_rows"):
        errors.append("Thiếu dữ liệu months/raw_rows trong hcmc_official_cases/hcmc_official_2023_2026")

    # GeoJSON + GridFS check
    for gkey in [
        "hcmc_districts",
        "hcmc_wards",
        "hcmc_flood_zones",
        "vietnam_34_provinces_2025_simplified",
        "vietnam_34_provinces_2025",
    ]:
        gj = mongo_data_service.load_geojson(gkey)
        if not isinstance(gj, dict) or not gj.get("features"):
            errors.append(f"GeoJSON '{gkey}' không đọc được hoặc không có features")

    return len(errors) == 0, errors


def delete_local_data_contents() -> int:
    """Xóa toàn bộ file và thư mục con bên trong data/."""
    data_dir = paths.DATA_DIR
    if not data_dir.exists():
        return 0
    removed = 0
    for item in list(data_dir.iterdir()):
        if item.is_dir():
            shutil.rmtree(item)
            removed += 1
        else:
            item.unlink()
            removed += 1
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate all data/ files to MongoDB Atlas.")
    parser.add_argument(
        "--delete-local",
        action="store_true",
        help="Xóa toàn bộ nội dung trong data/ SAU KHI mọi kiểm tra xác thực trên MongoDB thành công.",
    )
    args = parser.parse_args()

    print("=" * 70)
    print(" Full Data Migration -> MongoDB Atlas (dengue_clinic_db) ")
    print("=" * 70)

    if not mongo_data_service.is_connected:
        print(f"❌ Không thể kết nối MongoDB: {mongo_data_service._connection_error}")
        return 1
    print(f"✅ Đã kết nối MongoDB database: '{mongo_data_service.db_name}'")

    if not paths.DATA_DIR.exists() or not any(paths.DATA_DIR.iterdir()):
        print("⚠️ Thư mục data/ không tồn tại hoặc đã trống.")
        ok, errs = verify_migration()
        if ok:
            print("✅ Dữ liệu trên MongoDB đã đầy đủ và hợp lệ.")
            return 0
        print("❌ Dữ liệu trên MongoDB chưa đủ:", errs)
        return 1

    print("\n[1/5] Đang nạp Group 1: data/raw/*.xlsx (ẩn danh TenBenhNhan)...")
    g1 = migrate_raw_group()

    print("\n[2/5] Đang nạp Group 2: data/processed/ (13 CSV + 9 JSON, bỏ qua files.zip)...")
    g2 = migrate_processed_group()

    print("\n[3/5] Đang nạp Group 3: data/population/ & data/gis/ (GridFS gzip cho VN GeoJSON)...")
    g3 = migrate_population_gis_group()

    print("\n[4/5] Đang nạp Group 4: data/weatherdata/ (9 CSV + Codebook.md, bỏ qua archive.zip)...")
    g4 = migrate_weatherdata_group()

    manifest = {
        "dataset": "__full_migration_manifest__",
        "migrated_at": datetime.now().isoformat(),
        "skipped_archives": ["data/archive.zip", "data/processed/files.zip", "data/weatherdata/archive.zip"],
        "groups": {
            "raw": g1,
            "processed": g2,
            "population_gis": g3,
            "weatherdata": g4,
        },
        "status": "SUCCESS",
    }
    mongo_data_service.db["backup_metadata"].replace_one(
        {"dataset": "__full_migration_manifest__"},
        manifest,
        upsert=True,
    )

    print("\n[5/5] Đang xác thực toàn bộ collections, GeoJSON/GridFS và kiểm tra ẩn danh PII...")
    ok, errs = verify_migration()
    stats = mongo_data_service.db.command("dbStats")
    data_mb = stats.get("dataSize", 0) / (1024 * 1024)
    storage_mb = stats.get("storageSize", 0) / (1024 * 1024)
    print(f"📊 MongoDB dbStats: dataSize={data_mb:.2f} MB, storageSize={storage_mb:.2f} MB")

    if not ok:
        print("❌ Xác thực THẤT BẠI! Giữ nguyên thư mục data/. Chi tiết lỗi:")
        for e in errs:
            print("  -", e)
        return 1

    print("✅ Xác thực THÀNH CÔNG 100%! (0 bản ghi TenBenhNhan chưa ẩn danh)")

    if args.delete_local:
        print("\n[CLEANUP] Đang xóa toàn bộ file và thư mục con trong data/...")
        removed = delete_local_data_contents()
        remaining = list(paths.DATA_DIR.rglob("*")) if paths.DATA_DIR.exists() else []
        print(f"✅ Đã xóa {removed} mục gốc trong data/. Số mục còn lại trong data/: {len(remaining)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
