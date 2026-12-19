"""
mongo_data_service.py - MongoDB Persistence & Data Layer for Dengue Datasets
=============================================================================
Cung cấp cơ chế:
1. Backup toàn bộ dữ liệu từ thư mục data/processed lên MongoDB.
2. Sử dụng MongoDB làm Nguồn Dữ Liệu Chính (Primary Source).
3. Fallback / Callback về Local CSV khi mất kết nối MongoDB để đảm bảo hệ thống không bị gián đoạn.
4. Tự động đồng bộ hai chiều (MongoDB <-> Local Cache).
"""

import os
import sys
import gzip
import hashlib
import json
import math
import logging
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Any, Union
import numpy as np
import pandas as pd
from dotenv import load_dotenv
import pymongo
import gridfs
from pymongo import MongoClient, ReplaceOne, UpdateOne

try:
    from . import paths
except ImportError:
    import paths

logger = logging.getLogger("mongo_data_service")
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

# Load environment
_ROOT = paths.PROJECT_ROOT
load_dotenv(_ROOT / ".env", override=True)


COLLECTION_MAPPING = {
    "historical": "historical_cases",
    "district_breakdown": "district_breakdown",
    "ward_breakdown": "ward_breakdown",
    "street_hotspots": "street_hotspots",
    "epidemic_clusters": "epidemic_clusters",
    "hcmc_hotspots": "hcmc_hotspots",
    "historical_weather": "historical_weather",
    "latest_predictions": "latest_predictions",
    "hcmc_district_predictions": "hcmc_district_predictions",
    "weather_cache": "weather_cache",
    "vector_store": "vector_store",
    "weatherdata_hcmc_monthly": "weatherdata_hcmc_monthly",
    "weatherdata_cleaned": "weatherdata_cleaned",
    "weatherdata_raw_meteo": "weatherdata_raw_meteo",
    "hcmc_station_rain_multisource": "hcmc_station_rain_multisource",
    "vietnam_rain_multisource": "vietnam_rain_multisource",
    "population_adm1_2024": "population_adm1_2024",
    "population_density_3years": "population_density_3years",
    "weatherdata_raw_openaq": "weatherdata_raw_openaq",
    "weatherdata_train_clean": "weatherdata_train_clean",
    "weatherdata_val_clean": "weatherdata_val_clean",
    "weatherdata_test_clean": "weatherdata_test_clean",
    "weatherdata_train_features": "weatherdata_train_features",
    "weatherdata_val_features": "weatherdata_val_features",
    "weatherdata_test_features": "weatherdata_test_features",
    "raw_patients_2024_2025": "raw_patients_2024_2025",
    "raw_icd_codes": "raw_icd_codes",
    "raw_sxh_2026": "raw_sxh_2026",
}

FILE_PATH_MAPPING = {
    "historical": paths.HISTORICAL_CSV,
    "district_breakdown": paths.DISTRICT_CSV,
    "ward_breakdown": getattr(paths, 'WARD_CSV', paths.PROCESSED_DIR / "ward_breakdown.csv"),
    "street_hotspots": getattr(paths, 'STREET_HOTSPOTS_CSV', paths.PROCESSED_DIR / "street_hotspots.csv"),
    "epidemic_clusters": getattr(paths, 'EPIDEMIC_CLUSTERS_CSV', paths.PROCESSED_DIR / "epidemic_clusters.csv"),
    "hcmc_hotspots": paths.HCMC_HOTSPOTS_CSV,
    "historical_weather": paths.PROCESSED_DIR / "historical_weather.csv",
    "latest_predictions": paths.PREDICTIONS_CSV,
    "hcmc_district_predictions": getattr(paths, 'DISTRICT_PREDICTIONS_CSV', paths.PROCESSED_DIR / "hcmc_district_predictions.csv"),
    "weather_cache": paths.PROCESSED_DIR / "weather_cache.csv",
    "vector_store": paths.VECTOR_STORE_FILE,
    "weatherdata_hcmc_monthly": getattr(paths, 'WEATHERDATA_MONTHLY_CSV', paths.PROCESSED_DIR / "weatherdata_hcmc_monthly.csv"),
    "weatherdata_cleaned": getattr(paths, 'WEATHERDATA_CLEANED_CSV', paths.DATA_DIR / "weatherdata" / "processed" / "cleaned_final.csv"),
    "weatherdata_raw_meteo": getattr(paths, 'WEATHERDATA_RAW_METEO_CSV', paths.DATA_DIR / "weatherdata" / "raw" / "raw_openmeteo.csv"),
    "hcmc_station_rain_multisource": getattr(paths, 'HCMC_STATION_RAIN_CSV', paths.PROCESSED_DIR / "hcmc_station_rain_multisource.csv"),
    "vietnam_rain_multisource": getattr(paths, 'VN_RAIN_MULTISOURCE_CSV', paths.PROCESSED_DIR / "vietnam_rain_multisource.csv"),
    "population_adm1_2024": paths.POP_DATA_FILE,
    "population_density_3years": paths.DATA_DIR / "population" / "population_density_3years.csv",
    "weatherdata_raw_openaq": paths.WEATHERDATA_DIR / "raw" / "raw_openaq.csv",
    "weatherdata_train_clean": paths.WEATHERDATA_DIR / "clean_and_features" / "train_clean.csv",
    "weatherdata_val_clean": paths.WEATHERDATA_DIR / "clean_and_features" / "val_clean.csv",
    "weatherdata_test_clean": paths.WEATHERDATA_DIR / "clean_and_features" / "test_clean.csv",
    "weatherdata_train_features": paths.WEATHERDATA_DIR / "clean_and_features" / "train_features.csv",
    "weatherdata_val_features": paths.WEATHERDATA_DIR / "clean_and_features" / "val_features.csv",
    "weatherdata_test_features": paths.WEATHERDATA_DIR / "clean_and_features" / "test_features.csv",
    "raw_patients_2024_2025": paths.RAW_DATA_FILE,
    "raw_icd_codes": paths.RAW_DATA_FILE,
    "raw_sxh_2026": paths.RAW_DATA_DIR / "sxh2026.xlsx",
}


class MongoDataService:
    """Quản lý đọc / ghi / backup dữ liệu dịch tễ với MongoDB là nguồn chính."""

    def __init__(self):
        self.uri = os.getenv("MONGODB_URI") or os.getenv("MONGO_URI")
        self.db_name = os.getenv("MONGODB_DB_NAME", "dengue_clinic_db")
        self.write_local_cache = os.getenv("MONGO_WRITE_LOCAL_CACHE", "false").lower() in ("1", "true", "yes")
        self.client: Optional[MongoClient] = None
        self.db = None
        self.fs: Optional[gridfs.GridFS] = None
        self._is_connected = False
        self._connection_error = None
        self.connect()

    def connect(self) -> bool:
        """Kết nối tới MongoDB an toàn với nhiều phương thức TLS fallback."""
        load_dotenv(_ROOT / ".env", override=True)
        self.uri = os.getenv("MONGODB_URI") or os.getenv("MONGO_URI")
        self.db_name = os.getenv("MONGODB_DB_NAME", "dengue_clinic_db")
        self.write_local_cache = os.getenv("MONGO_WRITE_LOCAL_CACHE", "false").lower() in ("1", "true", "yes")

        if not self.uri or self.uri == "your_mongodb_uri_here":
            self._is_connected = False
            self.fs = None
            self._connection_error = "Chưa cấu hình MONGODB_URI trong .env"
            return False

        # Thử các phương thức kết nối an toàn
        attempts = []
        try:
            import certifi
            attempts.append({"tlsCAFile": certifi.where(), "serverSelectionTimeoutMS": 3000, "connectTimeoutMS": 3000})
        except Exception:
            pass

        attempts.append({"tlsAllowInvalidCertificates": True, "serverSelectionTimeoutMS": 3000, "connectTimeoutMS": 3000})
        attempts.append({"serverSelectionTimeoutMS": 3000, "connectTimeoutMS": 3000})

        for opts in attempts:
            client = None
            try:
                client = MongoClient(self.uri, **opts)
                client.admin.command("ping")
                self.client = client
                self.db = self.client.get_database(self.db_name)
                self.fs = gridfs.GridFS(self.db)
                self._is_connected = True
                self._connection_error = None
                logger.info(f"MongoDataService kết nối thành công Database: '{self.db_name}'")
                return True
            except Exception as e:
                self._connection_error = str(e)
                try:
                    if client:
                        client.close()
                except Exception:
                    pass

        self._is_connected = False
        self.fs = None
        logger.warning(
            f"MongoDataService không thể kết nối tới MongoDB: {self._connection_error}. "
            "Kích hoạt cơ chế Local Fallback."
        )
        return False

    @property
    def is_connected(self) -> bool:
        if not self._is_connected or self.db is None:
            return False
        return True

    @staticmethod
    def _sanitize_value(v: Any) -> Any:
        """Chuẩn hóa giá trị Python/NumPy/Pandas sang kiểu tương thích BSON."""
        if v is None:
            return None
        if isinstance(v, (pd.Timestamp, datetime)):
            return None if pd.isna(v) else v.isoformat()
        if isinstance(v, np.bool_):
            return bool(v)
        if isinstance(v, np.integer):
            return int(v)
        if isinstance(v, np.floating):
            fv = float(v)
            return None if (math.isnan(fv) or math.isinf(fv)) else fv
        if isinstance(v, float):
            return None if (math.isnan(v) or math.isinf(v)) else v
        try:
            if pd.isna(v):
                return None
        except Exception:
            pass
        return v

    def backup_dataframe_to_mongo(self, dataset_key: str, df: pd.DataFrame, chunk_size: int = 2000) -> bool:
        """Lưu toàn bộ DataFrame vào MongoDB collection tương ứng theo batch."""
        if not self.is_connected or df.empty:
            return False

        coll_name = COLLECTION_MAPPING.get(dataset_key, dataset_key)
        try:
            coll = self.db[coll_name]
            raw_records = df.to_dict(orient="records")
            records = [
                {str(k): self._sanitize_value(v) for k, v in r.items()}
                for r in raw_records
            ]

            coll.delete_many({})  # Thay thế dữ liệu mới nhất
            if records:
                step = max(1, int(chunk_size))
                for i in range(0, len(records), step):
                    coll.insert_many(records[i : i + step], ordered=False)

            # Cập nhật metadata
            self.db["backup_metadata"].replace_one(
                {"dataset": dataset_key},
                {
                    "dataset": dataset_key,
                    "collection": coll_name,
                    "row_count": len(records),
                    "last_backup": datetime.now().isoformat(),
                    "status": "SUCCESS"
                },
                upsert=True
            )
            logger.info(f"Đã backup thành công {len(records)} dòng từ '{dataset_key}' lên MongoDB collection '{coll_name}'.")
            return True
        except Exception as e:
            logger.error(f"Lỗi backup '{dataset_key}' lên MongoDB: {e}")
            return False

    def backup_json_to_mongo(self, dataset_key: str, json_file_path: Path) -> bool:
        """Backup file JSON (ví dụ vector_store) lên MongoDB."""
        if not self.is_connected or not json_file_path.exists():
            return False

        coll_name = COLLECTION_MAPPING.get(dataset_key, dataset_key)
        try:
            with open(json_file_path, "r", encoding="utf-8") as f:
                content = json.load(f)

            coll = self.db[coll_name]
            coll.delete_many({})
            if isinstance(content, list):
                if content:
                    coll.insert_many(content)
            elif isinstance(content, dict):
                coll.insert_one(content)

            self.db["backup_metadata"].replace_one(
                {"dataset": dataset_key},
                {
                    "dataset": dataset_key,
                    "collection": coll_name,
                    "last_backup": datetime.now().isoformat(),
                    "status": "SUCCESS"
                },
                upsert=True
            )
            logger.info(f"Đã backup file JSON '{dataset_key}' lên MongoDB collection '{coll_name}'.")
            return True
        except Exception as e:
            logger.error(f"Lỗi backup JSON '{dataset_key}': {e}")
            return False

    def backup_all_processed_files(self) -> Dict[str, Any]:
        """Đọc toàn bộ file trong data/processed và đẩy lên MongoDB."""
        logger.info("=== Bắt đầu Backup toàn bộ data/processed lên MongoDB ===")
        results = {}
        for key, path in FILE_PATH_MAPPING.items():
            if not path.exists():
                results[key] = "FILE_NOT_FOUND"
                continue

            if path.suffix == ".csv":
                try:
                    df = pd.read_csv(path)
                    ok = self.backup_dataframe_to_mongo(key, df)
                    results[key] = "BACKED_UP" if ok else "FALLBACK_LOCAL"
                except Exception as e:
                    results[key] = f"ERROR: {e}"
            elif path.suffix == ".json":
                ok = self.backup_json_to_mongo(key, path)
                results[key] = "BACKED_UP" if ok else "FALLBACK_LOCAL"

        logger.info(f"Kết quả backup MongoDB: {results}")
        return results

    def load_dataset(self, dataset_key: str, local_path: Optional[Path] = None) -> pd.DataFrame:
        """
        Đọc dataset với MONGODB LÀ NGUỒN CHÍNH (SRC CHÍNH).
        Nếu MongoDB có data -> load từ MongoDB.
        Nếu không -> fallback sang file Local CSV.
        """
        coll_name = COLLECTION_MAPPING.get(dataset_key, dataset_key)
        if local_path is None:
            local_path = FILE_PATH_MAPPING.get(dataset_key)

        # 1. Thử load từ MongoDB làm nguồn chính
        if self.is_connected:
            try:
                coll = self.db[coll_name]
                cursor = coll.find({}, {"_id": 0})
                records = list(cursor)
                if records:
                    df = pd.DataFrame(records)
                    logger.info(f"[MongoDB Primary] Đã tải {len(df)} dòng từ MongoDB collection '{coll_name}'.")
                    # Chỉ ghi cache cục bộ nếu MONGO_WRITE_LOCAL_CACHE=true
                    if local_path and self.write_local_cache:
                        try:
                            local_path.parent.mkdir(parents=True, exist_ok=True)
                            df.to_csv(local_path, index=False)
                        except Exception:
                            pass
                    return df
            except Exception as e:
                logger.warning(f"Lỗi khi đọc từ MongoDB collection '{coll_name}': {e}. Chuyển sang Fallback Local.")

        # 2. Callback / Fallback đọc từ Local file
        if local_path and local_path.exists():
            try:
                df = pd.read_csv(local_path)
                logger.info(f"[Local Fallback] Đã tải {len(df)} dòng từ local file '{local_path.name}'.")
                return df
            except Exception as e:
                logger.error(f"Lỗi đọc local file '{local_path}': {e}")

        logger.warning(f"Dataset '{dataset_key}' không có dữ liệu trên cả MongoDB và Local.")
        return pd.DataFrame()

    def save_dataset(self, dataset_key: str, df: pd.DataFrame, local_path: Optional[Path] = None) -> None:
        """
        Lưu dataset: Ưu tiên lưu lên MongoDB (Nguồn chính); chỉ ghi file Local khi
        MONGO_WRITE_LOCAL_CACHE=true hoặc khi mất kết nối MongoDB.
        """
        if local_path is None:
            local_path = FILE_PATH_MAPPING.get(dataset_key)

        # 1. Lưu lên MongoDB (Nguồn chính)
        mongo_ok = False
        if self.is_connected and not df.empty:
            mongo_ok = self.backup_dataframe_to_mongo(dataset_key, df)

        # 2. Chỉ lưu Local file khi bật write_local_cache hoặc MongoDB không khả dụng
        if local_path and not df.empty and (self.write_local_cache or not mongo_ok):
            try:
                local_path.parent.mkdir(parents=True, exist_ok=True)
                df.to_csv(local_path, index=False)
                logger.info(f"Đã lưu {len(df)} dòng ra local file '{local_path.name}'.")
            except Exception as e:
                logger.error(f"Lỗi lưu local file '{local_path}': {e}")

    def save_json_document(
        self,
        key: str,
        data: Any,
        local_path: Optional[Path] = None,
        collection_name: str = "app_json_documents",
    ) -> bool:
        """Lưu tài liệu JSON tùy ý lên MongoDB; chỉ ghi file local nếu mất kết nối hoặc bật write_local_cache."""
        mongo_ok = False
        if self.is_connected and self.db is not None:
            try:
                self.db[collection_name].replace_one(
                    {"key": key},
                    {
                        "key": key,
                        "data": data,
                        "updated_at": datetime.now().isoformat(),
                    },
                    upsert=True,
                )
                self.db["backup_metadata"].replace_one(
                    {"dataset": key},
                    {
                        "dataset": key,
                        "collection": collection_name,
                        "last_backup": datetime.now().isoformat(),
                        "status": "SUCCESS",
                    },
                    upsert=True,
                )
                mongo_ok = True
                logger.info(f"Đã lưu JSON document '{key}' vào MongoDB collection '{collection_name}'.")
            except Exception as e:
                logger.error(f"Lỗi lưu JSON document '{key}' lên MongoDB: {e}")

        if local_path and (self.write_local_cache or not mongo_ok):
            try:
                Path(local_path).parent.mkdir(parents=True, exist_ok=True)
                Path(local_path).write_text(
                    json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception as e:
                logger.warning(f"Lỗi lưu local JSON '{local_path}': {e}")

        return mongo_ok

    def load_json_document(
        self,
        key: str,
        local_path: Optional[Path] = None,
        collection_name: str = "app_json_documents",
    ) -> Optional[Any]:
        """Đọc tài liệu JSON từ MongoDB (ưu tiên) hoặc fallback từ file local."""
        if self.is_connected and self.db is not None:
            try:
                doc = self.db[collection_name].find_one({"key": key}, {"_id": 0})
                if doc and "data" in doc:
                    return doc["data"]
            except Exception as e:
                logger.warning(f"Lỗi đọc JSON document '{key}' từ MongoDB: {e}")

        if local_path and Path(local_path).exists():
            try:
                return json.loads(Path(local_path).read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning(f"Lỗi đọc local JSON '{local_path}': {e}")
        return None

    def save_geojson(
        self,
        key: str,
        geojson_obj: Dict[str, Any],
        use_gridfs: bool = False,
    ) -> bool:
        """Lưu GeoJSON lên MongoDB (dùng GridFS nén gzip cho file > 10MB hoặc khi use_gridfs=True)."""
        if not self.is_connected or self.db is None:
            return False
        try:
            raw_bytes = json.dumps(geojson_obj, ensure_ascii=False).encode("utf-8")
            if use_gridfs or len(raw_bytes) > 10 * 1024 * 1024:
                if self.fs is None:
                    self.fs = gridfs.GridFS(self.db)
                gz_bytes = gzip.compress(raw_bytes, compresslevel=6)
                gz_name = f"{key}.geojson.gz"
                for old_file in self.fs.find({"filename": gz_name}):
                    self.fs.delete(old_file._id)
                self.fs.put(
                    gz_bytes,
                    filename=gz_name,
                    contentType="application/gzip",
                    metadata={
                        "key": key,
                        "encoding": "gzip+json",
                        "uncompressed_bytes": len(raw_bytes),
                        "compressed_bytes": len(gz_bytes),
                        "updated_at": datetime.now().isoformat(),
                    },
                )
                self.db["backup_metadata"].replace_one(
                    {"dataset": key},
                    {
                        "dataset": key,
                        "collection": "fs.files",
                        "filename": gz_name,
                        "uncompressed_bytes": len(raw_bytes),
                        "compressed_bytes": len(gz_bytes),
                        "last_backup": datetime.now().isoformat(),
                        "status": "SUCCESS",
                    },
                    upsert=True,
                )
                logger.info(
                    f"Đã lưu GeoJSON '{key}' vào MongoDB GridFS ({len(raw_bytes)}B -> {len(gz_bytes)}B gzip)."
                )
                return True

            self.db["gis_geojson_documents"].replace_one(
                {"key": key},
                {
                    "key": key,
                    "data": geojson_obj,
                    "feature_count": len(geojson_obj.get("features") or []),
                    "updated_at": datetime.now().isoformat(),
                },
                upsert=True,
            )
            self.db["backup_metadata"].replace_one(
                {"dataset": key},
                {
                    "dataset": key,
                    "collection": "gis_geojson_documents",
                    "feature_count": len(geojson_obj.get("features") or []),
                    "last_backup": datetime.now().isoformat(),
                    "status": "SUCCESS",
                },
                upsert=True,
            )
            logger.info(f"Đã lưu GeoJSON '{key}' vào MongoDB collection 'gis_geojson_documents'.")
            return True
        except Exception as e:
            logger.error(f"Lỗi lưu GeoJSON '{key}' lên MongoDB: {e}")
            return False

    def load_geojson(
        self,
        key: str,
        local_path: Optional[Path] = None,
    ) -> Optional[Dict[str, Any]]:
        """Đọc GeoJSON từ MongoDB (gis_geojson_documents hoặc GridFS) với fallback về local file."""
        if self.is_connected and self.db is not None:
            try:
                doc = self.db["gis_geojson_documents"].find_one({"key": key}, {"_id": 0})
                if doc and isinstance(doc.get("data"), dict):
                    return doc["data"]
            except Exception as e:
                logger.warning(f"Lỗi đọc GeoJSON '{key}' từ gis_geojson_documents: {e}")

            try:
                if self.fs is None:
                    self.fs = gridfs.GridFS(self.db)
                gz_out = self.fs.find_one({"filename": f"{key}.geojson.gz"})
                if gz_out is not None:
                    raw = gzip.decompress(gz_out.read())
                    return json.loads(raw.decode("utf-8"))
                plain_out = self.fs.find_one({"filename": f"{key}.geojson"})
                if plain_out is not None:
                    return json.loads(plain_out.read().decode("utf-8"))
            except Exception as e:
                logger.warning(f"Lỗi đọc GeoJSON '{key}' từ GridFS: {e}")

        if local_path and Path(local_path).exists():
            try:
                return json.loads(Path(local_path).read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning(f"Lỗi đọc local GeoJSON '{local_path}': {e}")
        return None

    def save_binary_file(
        self,
        filename: str,
        data_bytes: bytes,
        content_type: str = "application/octet-stream",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Lưu nguyên vẹn file nhị phân (byte-for-byte) vào MongoDB GridFS kèm SHA-256."""
        if not self.is_connected or self.db is None:
            raise RuntimeError("MongoDB chưa kết nối để lưu GridFS binary.")
        if self.fs is None:
            self.fs = gridfs.GridFS(self.db)

        sha256 = hashlib.sha256(data_bytes).hexdigest()
        for old_file in self.fs.find({"filename": filename}):
            self.fs.delete(old_file._id)

        meta = {
            **(metadata or {}),
            "sha256": sha256,
            "size_bytes": len(data_bytes),
            "updated_at": datetime.now().isoformat(),
        }
        self.fs.put(
            data_bytes,
            filename=filename,
            contentType=content_type,
            metadata=meta,
        )
        self.db["backup_metadata"].replace_one(
            {"dataset": f"gridfs::{filename}"},
            {
                "dataset": f"gridfs::{filename}",
                "collection": "fs.files",
                "filename": filename,
                "sha256": sha256,
                "size_bytes": len(data_bytes),
                "last_backup": datetime.now().isoformat(),
                "status": "SUCCESS",
            },
            upsert=True,
        )
        logger.info(
            f"Đã lưu binary '{filename}' vào MongoDB GridFS ({len(data_bytes)}B, sha256={sha256[:12]}...)."
        )
        return {"filename": filename, "sha256": sha256, "size_bytes": len(data_bytes)}

    def load_binary_file(self, filename: str) -> Optional[bytes]:
        """Đọc nguyên vẹn file nhị phân từ MongoDB GridFS."""
        if not self.is_connected or self.db is None:
            return None
        try:
            if self.fs is None:
                self.fs = gridfs.GridFS(self.db)
            grid_out = self.fs.find_one({"filename": filename})
            if grid_out is not None:
                return grid_out.read()
        except Exception as e:
            logger.warning(f"Lỗi đọc binary '{filename}' từ GridFS: {e}")
        return None


# Khởi tạo singleton service
mongo_data_service = MongoDataService()
