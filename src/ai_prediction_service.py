"""
ai_prediction_service.py — AI-Powered Dengue Evaluation & Expert Epidemiology Analysis
======================================================================================
Tích hợp Google Gemini AI API từ .env để:
1. Phân tích dữ liệu định lượng từ `notebooks/hcmc_dengue_forecasting_benchmark.ipynb` và tra cứu Search Engine
   để đưa ra đánh giá khách quan về tình hình dịch Sốt xuất huyết tại TP.HCM.
2. Đóng vai Chuyên gia Cao cấp về Dịch tễ học phân tích hồ sơ, số liệu giám sát và báo cáo thực địa
   do người dùng / cán bộ y tế gửi vào (tính chỉ số dịch tễ, cảnh báo dấu hiệu đỏ, lập kế hoạch ứng phó).
3. Hoàn toàn độc lập, không làm ảnh hưởng đến các service hay mô hình dự báo chính.
"""

import os
import re
import sys
import json
import logging
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Dict, Any, List, Optional
import pandas as pd

try:
    import requests
except ImportError:
    requests = None

# Path setup
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_ROOT))

import paths

try:
    import experiment_v2_service
except ImportError:
    from src import experiment_v2_service

try:
    from config import settings
    GEMINI_API_KEY = settings.GEMINI_API_KEY
    GEMINI_MODEL = settings.GEMINI_MODEL
except Exception:
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# MongoDB service
try:
    from mongo_data_service import mongo_data_service
except ImportError:
    from src.mongo_data_service import mongo_data_service

# Weather service
try:
    import weather_service
except ImportError:
    from src import weather_service

logger = logging.getLogger("ai_prediction_service")
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

_client = None
CACHE_FILE = paths.PROCESSED_DIR / "ai_evaluation_cache.json"
ANALYSIS_VERSION = "notebook_v2_search_v1"
NOTEBOOK_SEARCH_CACHE_FILE = getattr(
    paths,
    "AI_NOTEBOOK_SEARCH_CACHE_FILE",
    paths.PROCESSED_DIR / "ai_notebook_search_eval_cache.json",
)
NOTEBOOK_SEARCH_MONGO_KEY = "notebook_v2_search_eval"
DEFAULT_SEARCH_QUERIES = [
    "sốt xuất huyết TP.HCM HCDC",
    "dịch sốt xuất huyết Thành phố Hồ Chí Minh Sở Y tế",
    "ổ dịch sốt xuất huyết TP.HCM cảnh báo mới nhất",
]
_TARGET_NOTEBOOK_CELL_IDS = (
    "p2-load-audit",
    "p3-mom-backtest",
    "p3-impute-pop",
    "p4-eda-relationships",
    "p4-diagnostics",
    "p5-benchmark-ablation",
    "p5-sensitivity",
    "p5-xai-shap",
    "p6-forecast-alert-export",
)


def load_cached_existing_prediction() -> Optional[Dict[str, Any]]:
    """Tải kết quả đánh giá AI đã lưu trước đó từ MongoDB hoặc file JSON cục bộ."""
    if mongo_data_service and mongo_data_service.is_connected:
        try:
            coll = mongo_data_service.db["ai_evaluation_cache"]
            doc = coll.find_one({"key": "existing_data_eval"}, {"_id": 0})
            if doc and "data" in doc:
                logger.info("Đã tải kết quả đánh giá AI từ MongoDB collection 'ai_evaluation_cache'.")
                return doc["data"]
        except Exception:
            pass

    if CACHE_FILE.exists():
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                logger.info("Đã tải kết quả đánh giá AI từ file cache JSON.")
                return data
        except Exception:
            pass
    return None


def save_cached_existing_prediction(data: Dict[str, Any]) -> None:
    """Lưu kết quả đánh giá AI vào MongoDB (và file JSON cục bộ nếu bật cache local hoặc mất kết nối)."""
    mongo_ok = False
    if mongo_data_service and mongo_data_service.is_connected:
        try:
            coll = mongo_data_service.db["ai_evaluation_cache"]
            coll.replace_one(
                {"key": "existing_data_eval"},
                {"key": "existing_data_eval", "data": data, "updated_at": datetime.now().isoformat()},
                upsert=True
            )
            mongo_ok = True
            logger.info("Đã lưu kết quả đánh giá AI vào MongoDB collection 'ai_evaluation_cache'.")
        except Exception as e:
            logger.warning(f"Lỗi lưu MongoDB cache AI: {e}")

    if not mongo_ok or getattr(mongo_data_service, "write_local_cache", False):
        try:
            paths.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Lỗi lưu file cache AI: {e}")


def _get_gemini_client():
    """Khởi tạo Google GenAI Client nếu chưa có."""
    global _client
    if _client is not None:
        return _client
    key = GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
    if not key or key == "your_gemini_api_key_here":
        return None
    try:
        from google import genai
        _client = genai.Client(api_key=key)
        return _client
    except Exception as e:
        logger.warning(f"Lỗi khởi tạo Gemini Client: {e}")
        return None


def _load_merged_hcmc_weather() -> pd.DataFrame:
    """Kết hợp weather_cache.csv và weatherdata_hcmc_monthly.csv cho TP. Hồ Chí Minh."""
    frames = []
    cache_csv = paths.PROCESSED_DIR / "weather_cache.csv"
    try:
        if hasattr(weather_service, "load_weather_cache"):
            wc = weather_service.load_weather_cache()
        elif cache_csv.exists():
            wc = pd.read_csv(cache_csv)
        else:
            wc = pd.DataFrame()
        if not wc.empty and "province" in wc.columns:
            wc_hcm = wc[wc["province"].astype(str).str.contains("Hồ Chí Minh|Ho Chi Minh|HCM", na=False, case=False)].copy()
            if not wc_hcm.empty:
                frames.append(wc_hcm)
    except Exception:
        pass

    try:
        if hasattr(weather_service, "load_local_weatherdata_monthly"):
            wm = weather_service.load_local_weatherdata_monthly()
        elif getattr(paths, "WEATHERDATA_MONTHLY_CSV", None) and paths.WEATHERDATA_MONTHLY_CSV.exists():
            wm = pd.read_csv(paths.WEATHERDATA_MONTHLY_CSV)
        else:
            wm = pd.DataFrame()
        if not wm.empty:
            frames.append(wm)
    except Exception:
        pass

    if not frames:
        return pd.DataFrame()

    merged = pd.concat(frames, ignore_index=True)
    merged["year"] = pd.to_numeric(merged["year"], errors="coerce")
    merged["month"] = pd.to_numeric(merged["month"], errors="coerce")
    merged = merged.dropna(subset=["year", "month"]).copy()
    merged["year"] = merged["year"].astype(int)
    merged["month"] = merged["month"].astype(int)
    merged = (
        merged.sort_values(["year", "month"])
        .groupby(["year", "month"], as_index=False)
        .last()
    )
    return merged


def get_current_dengue_weather_context(province: str = "TP. Hồ Chí Minh") -> Dict[str, Any]:
    """
    Trích xuất và tổng hợp ngữ cảnh số liệu thực tế gồm:
    - Số ca SXH các năm (2024, 2025, 2026+) theo từng tháng
    - Số liệu khí tượng & PM2.5 tháng
    - Thông tin tháng chưa đủ ngày (nếu có) và dự báo nền XGBoost cho 2027
    """
    # 1. Đọc dữ liệu lịch sử SXH
    dengue_df = pd.DataFrame()
    if mongo_data_service and mongo_data_service.is_connected:
        dengue_df = mongo_data_service.load_dataset("historical", paths.HISTORICAL_CSV)
    elif paths.HISTORICAL_CSV.exists():
        dengue_df = pd.read_csv(paths.HISTORICAL_CSV)

    hcm_df = pd.DataFrame()
    if not dengue_df.empty and "province" in dengue_df.columns:
        hcm_df = dengue_df[dengue_df["province"].str.contains("Hồ Chí Minh|HCM", na=False, case=False)].copy()

    cases_by_year: Dict[int, Dict[int, int]] = {}
    latest_year = 2026
    latest_month = 11
    latest_actual_cases = 0
    if not hcm_df.empty and {"year", "month", "cases"}.issubset(hcm_df.columns):
        hcm_df["year"] = pd.to_numeric(hcm_df["year"], errors="coerce").astype("Int64")
        hcm_df["month"] = pd.to_numeric(hcm_df["month"], errors="coerce").astype("Int64")
        hcm_df = hcm_df.dropna(subset=["year", "month"]).copy()
        for yr, grp in hcm_df.groupby("year"):
            y_int = int(yr)
            s_yr = grp.groupby("month")["cases"].sum()
            cases_by_year[y_int] = {int(m): int(c) for m, c in s_yr.items()}
        hcm_sorted = hcm_df.sort_values(["year", "month"])
        if not hcm_sorted.empty:
            last_row = hcm_sorted.iloc[-1]
            latest_year = int(last_row["year"])
            latest_month = int(last_row["month"])
            latest_actual_cases = int(hcm_df[(hcm_df["year"] == latest_year) & (hcm_df["month"] == latest_month)]["cases"].sum())

    cases_2024 = cases_by_year.get(2024, {})
    cases_2025 = cases_by_year.get(2025, {})
    cases_2026 = cases_by_year.get(2026, {})
    latest_year_cases = cases_by_year.get(latest_year, {})

    # 2. Đọc thời tiết tháng (kết hợp weather_cache + weatherdata_hcmc_monthly)
    weather_df = _load_merged_hcmc_weather()

    def _build_weather_summary(target_y: int, cases_map: Dict[int, int]) -> List[Dict[str, Any]]:
        out = []
        if weather_df.empty:
            return out
        wy = weather_df[weather_df["year"] == target_y].sort_values("month")
        for _, r in wy.iterrows():
            m = int(r["month"])
            if target_y == latest_year and m not in cases_map and m > latest_month:
                continue
            out.append({
                "month": m,
                "cases": cases_map.get(m, 0),
                "precipitation_mm": round(float(r.get("precipitation_sum", 0) or 0), 1),
                "temp_c": round(float(r.get("temp_mean", 0) or 0), 2),
                "humidity_pct": round(float(r.get("humidity_mean", 0) or 0), 1),
                "pm25": round(float(r["pm25_mean"]), 2) if pd.notna(r.get("pm25_mean")) else None,
            })
        return out

    weather_summary_2025 = _build_weather_summary(2025, cases_2025)
    weather_summary_latest = _build_weather_summary(latest_year, latest_year_cases)

    # 3. Partial month metadata (nếu tháng gần nhất chưa đủ ngày)
    partial_info = None
    partial_path = paths.PROCESSED_DIR / "partial_months.json"
    plist = None
    if mongo_data_service and mongo_data_service.is_connected:
        plist = mongo_data_service.load_json_document("partial_months", partial_path)
    elif partial_path.exists():
        try:
            plist = json.loads(partial_path.read_text(encoding="utf-8"))
        except Exception:
            plist = None
    if isinstance(plist, list):
        for item in plist:
            if isinstance(item, dict) and "Hồ Chí Minh" in str(item.get("province", "")):
                partial_info = item
                break

    # 4. XGBoost predictions
    preds_df = pd.DataFrame()
    if mongo_data_service and mongo_data_service.is_connected:
        preds_df = mongo_data_service.load_dataset("latest_predictions", paths.PREDICTIONS_CSV)
    elif paths.PREDICTIONS_CSV.exists():
        preds_df = pd.read_csv(paths.PREDICTIONS_CSV)

    xgb_preds = []
    if not preds_df.empty and "province" in preds_df.columns:
        p_hcm = preds_df[preds_df["province"].str.contains("Hồ Chí Minh|HCM", na=False, case=False)].sort_values(["year", "month"]).head(3)
        for _, r in p_hcm.iterrows():
            xgb_preds.append({
                "year": int(r["year"]),
                "month_num": int(r["month"]),
                "month": f"Tháng {int(r['month']):02d}/{int(r['year'])}",
                "xgb_cases": round(float(r.get("predicted_cases", 0)), 1),
            })

    return {
        "province": province,
        "cases_2024_total": sum(cases_2024.values()),
        "cases_2025_total": sum(cases_2025.values()),
        "cases_2026_total": sum(cases_2026.values()),
        "cases_2024": cases_2024,
        "cases_2025": cases_2025,
        "cases_2026": cases_2026,
        "latest_year": latest_year,
        "latest_month": latest_month,
        "latest_actual_cases": latest_actual_cases,
        "partial_month_info": partial_info,
        "weather_dengue_2025": weather_summary_2025,
        "weather_dengue_latest": weather_summary_latest,
        "xgb_baseline_predictions": xgb_preds,
    }


def _is_safe_http_url(url: str) -> bool:
    """Validate that a citation URL uses http:// or https:// only."""
    if not isinstance(url, str):
        return False
    return url.strip().lower().startswith(("http://", "https://"))


def _get_attr_or_key(obj: Any, *names: str) -> Any:
    """Safely read an attribute or dictionary key across multiple alias names."""
    if obj is None:
        return None
    for name in names:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
        if hasattr(obj, name):
            return getattr(obj, name)
    return None


def _fmt_vi_int(val: Any) -> str:
    try:
        return f"{int(round(float(val))):,}".replace(",", ".")
    except Exception:
        return "0"


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object from raw model text, handling code fences or surrounding prose."""
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        escape = False
        for i in range(start, len(text)):
            ch = text[i]
            if escape:
                escape = False
                continue
            if ch == "\\" and in_str:
                escape = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidate = text[start : i + 1]
                        try:
                            parsed = json.loads(candidate)
                            if isinstance(parsed, dict):
                                return parsed
                        except Exception:
                            break
        start = text.find("{", start + 1)
    return None


def load_xgboost_experiment_context(
    notebook_path: Optional[Path] = None,
    experiment_summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Trích xuất ngữ cảnh định lượng & kết quả thực thi trực tiếp từ
    `notebooks/hcmc_dengue_forecasting_benchmark.ipynb` và `hcmc_experiment_v2_summary.json`.
    """
    nb_path = Path(notebook_path) if notebook_path else getattr(
        paths,
        "DENGUE_EXPERIMENT_NOTEBOOK",
        _ROOT / "notebooks" / "hcmc_dengue_forecasting_benchmark.ipynb",
    )

    notebook_metadata: Dict[str, Any] = {
        "path": str(nb_path),
        "filename": nb_path.name,
        "exists": nb_path.exists(),
        "modified_at": None,
        "total_cells": 0,
        "executed_code_cells": 0,
        "phase_titles": [],
    }
    notebook_stdout_sections: Dict[str, str] = {}

    if nb_path.exists():
        try:
            notebook_metadata["modified_at"] = datetime.fromtimestamp(nb_path.stat().st_mtime).isoformat()
            nb_json = json.loads(nb_path.read_text(encoding="utf-8"))
            cells = nb_json.get("cells") or []
            notebook_metadata["total_cells"] = len(cells)

            phase_titles: List[str] = []
            executed_count = 0
            target_set = set(_TARGET_NOTEBOOK_CELL_IDS)

            for cell in cells:
                if not isinstance(cell, dict):
                    continue
                ctype = cell.get("cell_type")
                cid = str(cell.get("id") or "")
                src_raw = cell.get("source") or []
                src_text = "".join(src_raw) if isinstance(src_raw, list) else str(src_raw)

                if ctype == "markdown":
                    for line in src_text.splitlines():
                        s_line = line.strip()
                        if s_line.startswith("#"):
                            phase_titles.append(s_line.lstrip("#").strip())
                            break
                elif ctype == "code":
                    if cell.get("execution_count") is not None:
                        executed_count += 1
                    if cid in target_set:
                        stdout_parts: List[str] = []
                        for out in cell.get("outputs") or []:
                            if not isinstance(out, dict):
                                continue
                            # Bỏ qua Plotly JSON nặng; chỉ lấy stream stdout thuần túy
                            if out.get("output_type") == "stream" and out.get("name", "stdout") == "stdout":
                                raw_out = out.get("text") or []
                                out_str = "".join(raw_out) if isinstance(raw_out, list) else str(raw_out)
                                if out_str:
                                    stdout_parts.append(out_str)
                        merged_out = "".join(stdout_parts).strip()
                        if merged_out:
                            if len(merged_out) > 1400:
                                merged_out = merged_out[:1400].rstrip() + "\n...[truncated]"
                            notebook_stdout_sections[cid] = merged_out

            notebook_metadata["executed_code_cells"] = executed_count
            notebook_metadata["phase_titles"] = phase_titles
        except Exception as exc:
            logger.warning(f"Không thể phân tích notebook {nb_path}: {exc}")

    summary: Dict[str, Any] = (
        experiment_summary
        if isinstance(experiment_summary, dict)
        else (experiment_v2_service.load_experiment_v2_summary() or {})
    )

    hist_rows = sorted(
        list(summary.get("historical_series_2024_2026") or []),
        key=lambda r: (int(r.get("year", 0)), int(r.get("month", 0))),
    )
    recent_6_months: List[Dict[str, Any]] = []
    for r in hist_rows[-6:]:
        recent_6_months.append({
            "date": r.get("date"),
            "year": int(r.get("year", 0)),
            "month": int(r.get("month", 0)),
            "cases": round(float(r.get("cases") or 0), 1),
            "is_imputed": bool(r.get("is_imputed", False)),
            "err_abs": None if r.get("err_abs") is None else round(float(r.get("err_abs") or 0), 1),
            "inc_pw": round(float(r.get("inc_pw") or 0), 2),
            "rain_w": round(float(r.get("rain_w") or 0), 1),
            "temp_w": round(float(r.get("temp_w") or 0), 2),
            "hum_w": round(float(r.get("hum_w") or 0), 1),
            "flood_risk": round(float(r.get("flood_risk") or 0), 1),
            "aedes_score": round(float(r.get("aedes_score") or 0), 1),
            "tide_factor": round(float(r.get("tide_factor") or 0), 2),
            "n_stations_used": int(r.get("n_stations_used") or 0),
        })

    yearly_standardized = {}
    for yr in (2024, 2025, 2026):
        yearly_standardized[yr] = round(
            sum(float(r.get("cases") or 0) for r in hist_rows if int(r.get("year", 0)) == yr),
            1,
        )

    latest_month_snapshot = dict(recent_6_months[-1]) if recent_6_months else {}
    latest_month_snapshot["total_cases_2024_standardized"] = yearly_standardized.get(2024, 0.0)
    latest_month_snapshot["total_cases_2025_standardized"] = yearly_standardized.get(2025, 0.0)
    latest_month_snapshot["total_cases_2026_standardized"] = yearly_standardized.get(2026, 0.0)

    benchmark_compact = [
        {
            "Mô hình": r.get("Mô hình"),
            "Loại": r.get("Loại"),
            "CV_Real_MAPE (%)": r.get("CV_Real_MAPE (%)"),
            "CV_Real_MAPE_std (%)": r.get("CV_Real_MAPE_std (%)"),
            "CV_hstep_MAPE (%)": r.get("CV_hstep_MAPE (%)"),
            "CV_Complete_MAPE (%)": r.get("CV_Complete_MAPE (%)"),
            "CV_Real_R2": r.get("CV_Real_R2"),
            "Holdout_MAPE (%)": r.get("Holdout_MAPE (%)"),
            "Holdout_MAPE_std (%)": r.get("Holdout_MAPE_std (%)"),
            "Combined_MAPE (%)": (
                r.get("Combined_MAPE (%)")
                if r.get("Combined_MAPE (%)") is not None
                else r.get("CV_Real_MAPE (%)")
            ),
        }
        for r in (summary.get("benchmark_6_models") or [])
    ]

    top_vif_features = sorted(
        list(summary.get("feature_diagnostics") or []),
        key=lambda r: float(r.get("VIF") or 0.0),
        reverse=True,
    )[:5]

    eda_rel = summary.get("eda_relationships") or {}
    official_forecast = list(summary.get("official_forecast") or [])
    comp_map = summary.get("model_comparison_forecasts") or {}

    month_order = [str(r.get("Tháng dự báo") or "") for r in official_forecast if r.get("Tháng dự báo")]
    if not month_order and comp_map:
        first_rows = next(iter(comp_map.values()), [])
        month_order = [str(r.get("Tháng dự báo") or "") for r in first_rows if r.get("Tháng dự báo")]

    by_month_ranges: List[Dict[str, Any]] = []
    for ml in month_order:
        vals: List[float] = []
        high_models: List[str] = []
        for m_name, rows in comp_map.items():
            for row in rows or []:
                if str(row.get("Tháng dự báo") or "") == ml:
                    cval = float(row.get("Ca dự báo") or 0.0)
                    vals.append(cval)
                    alert_txt = str(row.get("Cảnh báo dịch") or "").lower()
                    if "cao" in alert_txt:
                        high_models.append(str(m_name))
        if vals:
            by_month_ranges.append({
                "month_label": ml,
                "min_cases": round(min(vals), 1),
                "max_cases": round(max(vals), 1),
                "mean_cases": round(sum(vals) / len(vals), 1),
                "models_at_high_alert": high_models,
            })

    all_decreasing = bool(comp_map)
    for rows in comp_map.values():
        seq = [float(r.get("Ca dự báo") or 0.0) for r in (rows or [])]
        if len(seq) >= 2 and not (all(seq[i] >= seq[i + 1] for i in range(len(seq) - 1)) and seq[0] > seq[-1]):
            all_decreasing = False
            break

    bench_type_map = {
        str(r.get("Mô hình")): str(r.get("Loại") or "")
        for r in (summary.get("benchmark_6_models") or [])
    }
    ml_comp_items = [
        (m_name, rows)
        for m_name, rows in comp_map.items()
        if bench_type_map.get(str(m_name), "ML") != "Baseline"
    ]
    all_ml_models_decreasing = bool(ml_comp_items)
    for _, rows in ml_comp_items:
        seq = [float(r.get("Ca dự báo") or 0.0) for r in (rows or [])]
        if len(seq) >= 2 and not (all(seq[i] >= seq[i + 1] for i in range(len(seq) - 1)) and seq[0] > seq[-1]):
            all_ml_models_decreasing = False
            break

    return {
        "notebook_metadata": notebook_metadata,
        "notebook_stdout_sections": notebook_stdout_sections,
        "summary_generated_at": summary.get("generated_at"),
        "methodology": summary.get("methodology") or {},
        "selection_protocol": summary.get("selection_protocol") or {},
        "climate_13_vs_28_audit": summary.get("climate_13_vs_28_audit") or {},
        "annual_audit": (summary.get("raw_data_audit") or {}).get("annual_summary") or [],
        "population_merger": summary.get("population_merger_summary") or {},
        "imputation_backtest": summary.get("imputation_backtest") or {},
        "imputed_months_count": len(summary.get("imputed_months_detail") or []),
        "recent_6_months": recent_6_months,
        "latest_month_snapshot": latest_month_snapshot,
        "best_model": summary.get("best_model") or {},
        "benchmark_6_models": benchmark_compact,
        "ablation_study": summary.get("ablation_study") or [],
        "merger_sensitivity": summary.get("merger_sensitivity") or {},
        "label_uncertainty_sensitivity": summary.get("label_uncertainty_sensitivity") or {},
        "model_significance": summary.get("model_significance") or {},
        "prediction_interval_meta": summary.get("prediction_interval_meta") or {},
        "top_vif_features": top_vif_features,
        "eda_correlations": eda_rel.get("correlations") or {},
        "flood_tier_lag_summary": eda_rel.get("flood_tier_lag_summary") or [],
        "top5_districts_density": list(eda_rel.get("district_density_cases") or [])[:5],
        "xai_global_top5": list(summary.get("xai_global") or [])[:5],
        "xai_local_forecast": summary.get("xai_local_forecast") or {},
        "alert_thresholds": summary.get("outbreak_alert_thresholds_inc_pw") or {},
        "official_forecast": official_forecast,
        "model_comparison_ranges": {
            "all_models_decreasing": all_decreasing,
            "all_ml_models_decreasing": all_ml_models_decreasing,
            "by_month": by_month_ranges,
        },
    }


def _clean_rss_title_and_publisher(raw_title: str, source_name: str, link: str) -> tuple[str, str]:
    title = re.sub(r"\s+", " ", (raw_title or "")).strip()
    publisher = re.sub(r"\s+", " ", (source_name or "")).strip()
    if publisher and title.endswith(f" - {publisher}"):
        title = title[: -len(f" - {publisher}")].strip()
    elif not publisher and " - " in title:
        left, right = title.rsplit(" - ", 1)
        if 2 <= len(right.strip()) <= 45 and len(left.strip()) >= 12:
            title = left.strip()
            publisher = right.strip()
    if not publisher and link:
        try:
            publisher = urllib.parse.urlparse(link).netloc.replace("www.", "")
        except Exception:
            publisher = "Nguồn tin"
    return title, publisher or "Nguồn tin"


def _parse_pub_date(raw_date: str) -> tuple[str, float]:
    raw_clean = (raw_date or "").strip()
    if not raw_clean:
        return "", 0.0
    try:
        dt = parsedate_to_datetime(raw_clean)
        return dt.strftime("%d/%m/%Y"), dt.timestamp()
    except Exception:
        return raw_clean[:25], 0.0


def _parse_rss_items(xml_text: str, origin: str, query: str) -> List[Dict[str, Any]]:
    """Parse RSS XML items safely into normalized search source records."""
    if not xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []

    parsed: List[Dict[str, Any]] = []
    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None else ""

        if not _is_safe_http_url(link):
            continue
        title, publisher = _clean_rss_title_and_publisher(raw_title, source_name, link)
        if not title:
            continue
        published_at, published_ts = _parse_pub_date(pub_raw)
        parsed.append({
            "title": title,
            "url": link,
            "publisher": publisher,
            "published_at": published_at,
            "origin": origin,
            "query": query,
            "_published_ts": published_ts,
        })
    return parsed


def _source_authority_score(item: Dict[str, Any]) -> int:
    haystack = " ".join([
        str(item.get("title") or ""),
        str(item.get("publisher") or ""),
        str(item.get("url") or ""),
    ]).lower()
    score = 0
    if any(k in haystack for k in ("hcdc", "sở y tế", "medinet", "trung tâm kiểm soát bệnh tật")):
        score += 30
    elif any(k in haystack for k in ("bộ y tế", "moh.gov", "suckhoedoisong", "sức khỏe", "chính phủ", "baochinhphu", "who")):
        score += 20
    elif any(k in haystack for k in ("tuổi trẻ", "tuoitre", "vnexpress", "thanh niên", "thanhnien", "sài gòn giải phóng", "sggp", "vietnamplus", "vtv", "nhân dân", "nhandan", "người lao động", "nld")):
        score += 10
    if any(k in str(item.get("title") or "").lower() for k in ("tp.hcm", "tp hcm", "tphcm", "hồ chí minh")):
        score += 5
    return score


def search_hcmc_dengue_news(
    queries: Optional[List[str]] = None,
    max_results: int = 6,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """
    Tra cứu tin tức & thông báo dịch sốt xuất huyết TP.HCM từ Google News RSS
    (fallback sang Bing News RSS nếu Google News trả về rỗng). Luôn an toàn khi offline.
    """
    active_queries = [str(q).strip() for q in (queries or DEFAULT_SEARCH_QUERIES) if str(q).strip()]
    if not active_queries or requests is None:
        return {"queries": active_queries, "results": [], "engine": "None"}

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }

    def _fetch_one(url: str, origin: str, q_text: str) -> List[Dict[str, Any]]:
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            if getattr(resp, "status_code", 0) == 200 and getattr(resp, "text", ""):
                return _parse_rss_items(resp.text, origin=origin, query=q_text)
        except Exception as exc:
            logger.debug(f"Search fetch error ({origin} | {q_text}): {exc}")
        return []

    collected: List[Dict[str, Any]] = []
    engine_used = "None"

    with ThreadPoolExecutor(max_workers=max(1, min(3, len(active_queries)))) as pool:
        futs = [
            pool.submit(
                _fetch_one,
                f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl=vi&gl=VN&ceid=VN:vi",
                "Google News Search",
                q,
            )
            for q in active_queries
        ]
        for fut in futs:
            try:
                items = fut.result()
                if items:
                    engine_used = "Google News Search"
                    collected.extend(items)
            except Exception:
                pass

    if not collected:
        bing_queries = active_queries[:2]
        with ThreadPoolExecutor(max_workers=max(1, len(bing_queries))) as pool:
            futs = [
                pool.submit(
                    _fetch_one,
                    f"https://www.bing.com/news/search?q={urllib.parse.quote_plus(q)}&format=rss&setlang=vi",
                    "Bing News Search",
                    q,
                )
                for q in bing_queries
            ]
            for fut in futs:
                try:
                    items = fut.result()
                    if items:
                        engine_used = "Bing News Search"
                        collected.extend(items)
                except Exception:
                    pass

    if not collected:
        return {"queries": active_queries, "results": [], "engine": "None"}

    collected.sort(
        key=lambda x: (_source_authority_score(x), float(x.get("_published_ts") or 0.0)),
        reverse=True,
    )

    deduped: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for item in collected:
        u_norm = item["url"].strip()
        t_norm = re.sub(r"\s+", " ", item["title"].lower()).strip()
        if u_norm in seen_urls or t_norm in seen_titles:
            continue
        seen_urls.add(u_norm)
        seen_titles.add(t_norm)
        clean_item = {k: v for k, v in item.items() if k != "_published_ts"}
        deduped.append(clean_item)
        if len(deduped) >= max_results:
            break

    return {
        "queries": active_queries,
        "results": deduped,
        "engine": engine_used,
    }


def _extract_grounding_metadata(resp: Any) -> Dict[str, Any]:
    """Safely extract web search queries and citation sources from Gemini Google Search grounding."""
    queries: List[str] = []
    sources: List[Dict[str, str]] = []
    candidates = _get_attr_or_key(resp, "candidates") or []
    if not candidates:
        return {"queries": queries, "sources": sources}

    gm = _get_attr_or_key(candidates[0], "grounding_metadata", "groundingMetadata")
    if gm is None:
        return {"queries": queries, "sources": sources}

    raw_queries = _get_attr_or_key(gm, "web_search_queries", "webSearchQueries") or []
    for q in raw_queries:
        qs = str(q or "").strip()
        if qs and qs not in queries:
            queries.append(qs)

    chunks = _get_attr_or_key(gm, "grounding_chunks", "groundingChunks") or []
    seen_urls: set[str] = set()
    for chunk in chunks:
        web = _get_attr_or_key(chunk, "web")
        if web is None:
            continue
        uri = str(_get_attr_or_key(web, "uri") or "").strip()
        title = str(_get_attr_or_key(web, "title") or "").strip()
        if not _is_safe_http_url(uri) or uri in seen_urls:
            continue
        seen_urls.add(uri)
        try:
            host = urllib.parse.urlparse(uri).netloc.replace("www.", "")
        except Exception:
            host = ""
        sources.append({
            "title": title or host or "Nguồn tham khảo Google Search",
            "url": uri,
            "publisher": title if (title and "." in title and " " not in title) else (host or "Google Search"),
            "published_at": "",
            "origin": "Google Search Grounding",
        })

    return {"queries": queries, "sources": sources}


def _merge_search_sources(
    grounding_sources: List[Dict[str, str]],
    rss_sources: List[Dict[str, str]],
    max_items: int = 8,
) -> List[Dict[str, str]]:
    """Merge Gemini Grounding sources first, followed by deduplicated RSS search sources."""
    merged: List[Dict[str, str]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for item in list(grounding_sources or []) + list(rss_sources or []):
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not _is_safe_http_url(url) or not title:
            continue
        t_norm = re.sub(r"\s+", " ", title.lower()).strip()
        if url in seen_urls or t_norm in seen_titles:
            continue
        seen_urls.add(url)
        seen_titles.add(t_norm)
        merged.append({
            "title": title,
            "url": url,
            "publisher": str(item.get("publisher") or "Nguồn tin"),
            "published_at": str(item.get("published_at") or ""),
            "origin": str(item.get("origin") or "Search Engine"),
        })
        if len(merged) >= max_items:
            break
    return merged


def _is_valid_notebook_cache(data: Any, expected_summary_generated_at: Optional[str] = None) -> bool:
    """Validate version and notebook summary freshness of cached AI assessment."""
    if not isinstance(data, dict):
        return False
    if data.get("analysis_version") != ANALYSIS_VERSION:
        return False
    if not (str(data.get("short_assessment") or "").strip() or str(data.get("executive_summary") or "").strip()):
        return False
    cached_gen = data.get("summary_generated_at")
    if expected_summary_generated_at and cached_gen and str(cached_gen) != str(expected_summary_generated_at):
        return False
    return True


def load_cached_notebook_assessment(
    experiment_summary: Optional[Dict[str, Any]] = None,
    notebook_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Load cached notebook+search AI evaluation if version and summary timestamp match."""
    summary = (
        experiment_summary
        if isinstance(experiment_summary, dict)
        else experiment_v2_service.load_experiment_v2_summary()
    )
    expected_gen = summary.get("generated_at") if isinstance(summary, dict) else None

    if mongo_data_service and mongo_data_service.is_connected:
        try:
            coll = mongo_data_service.db["ai_evaluation_cache"]
            doc = coll.find_one({"key": NOTEBOOK_SEARCH_MONGO_KEY}, {"_id": 0})
            if doc and _is_valid_notebook_cache(doc.get("data"), expected_gen):
                return doc["data"]
        except Exception:
            pass

    if NOTEBOOK_SEARCH_CACHE_FILE.exists():
        try:
            data = json.loads(NOTEBOOK_SEARCH_CACHE_FILE.read_text(encoding="utf-8"))
            if _is_valid_notebook_cache(data, expected_gen):
                return data
        except Exception:
            pass
    return None


def save_cached_notebook_assessment(data: Dict[str, Any]) -> None:
    """Persist notebook+search AI assessment to MongoDB (and local JSON cache only if needed)."""
    mongo_ok = False
    if mongo_data_service and mongo_data_service.is_connected:
        try:
            coll = mongo_data_service.db["ai_evaluation_cache"]
            coll.replace_one(
                {"key": NOTEBOOK_SEARCH_MONGO_KEY},
                {"key": NOTEBOOK_SEARCH_MONGO_KEY, "data": data, "updated_at": datetime.now().isoformat()},
                upsert=True,
            )
            mongo_ok = True
        except Exception as exc:
            logger.warning(f"Lỗi lưu MongoDB cache notebook+search AI: {exc}")

    if not mongo_ok or getattr(mongo_data_service, "write_local_cache", False):
        try:
            NOTEBOOK_SEARCH_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            NOTEBOOK_SEARCH_CACHE_FILE.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"Lỗi lưu cache notebook+search AI: {exc}")


def build_notebook_baseline_insight(
    experiment_summary: Optional[Dict[str, Any]] = None,
    notebook_path: Optional[Path] = None,
    search_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Xây dựng đánh giá khách quan chuẩn hóa trực tiếp từ dữ liệu `hcmc_dengue_forecasting_benchmark.ipynb`
    và tin tức Search Engine (nếu có), dùng làm nền mặc định và fallback ngoại tuyến.
    """
    nb_ctx = load_xgboost_experiment_context(
        notebook_path=notebook_path,
        experiment_summary=experiment_summary,
    )
    annual = {int(r.get("year", 0)): r for r in nb_ctx.get("annual_audit") or [] if r.get("year") is not None}
    c24_obs = (annual.get(2024) or {}).get("annual_total") or 16342
    c25_obs = (annual.get(2025) or {}).get("annual_total") or 69386
    c26_obs = (annual.get(2026) or {}).get("annual_total") or 51493

    latest = nb_ctx.get("latest_month_snapshot") or {}
    latest_m = int(latest.get("month") or 11)
    latest_y = int(latest.get("year") or 2026)
    latest_cases = float(latest.get("cases") or 8918.7)
    latest_inc = float(latest.get("inc_pw") or 15.28)
    latest_err = float(latest.get("err_abs") or 340.0)

    best = nb_ctx.get("best_model") or {}
    best_name = str(best.get("name") or "Ridge Regression")
    best_comb = float(
        best.get("cv_real_mape_pct")
        if best.get("cv_real_mape_pct") is not None
        else (best.get("combined_mape_pct") or 22.32)
    )
    best_ho = float(best.get("holdout_mape_pct") or 7.92)
    best_cv_std = float(best.get("cv_real_mape_std") or 0.0)

    thr = nb_ctx.get("alert_thresholds") or {}
    q50 = float(thr.get("q50_medium") or 5.10)
    q75 = float(thr.get("q75_high") or 9.90)
    q90 = float(thr.get("q90_very_high") or 15.25)

    official_fc = list(nb_ctx.get("official_forecast") or [])
    if len(official_fc) >= 3:
        f1, f2, f3 = official_fc[0], official_fc[1], official_fc[2]
    else:
        f1 = {"Tháng dự báo": "12/2026", "Ca dự báo": 7732, "Tỷ suất inc_pw (/100k/tuần)": 10.60, "lower": 4641, "upper": 12879, "Sai số (± %)": 53.27, "Cảnh báo dịch": "Cao (Cảnh báo sớm)", "near_threshold": True}
        f2 = {"Tháng dự báo": "01/2027", "Ca dự báo": 5026, "Tỷ suất inc_pw (/100k/tuần)": 8.46, "lower": 2454, "upper": 10296, "Sai số (± %)": 78.02, "Cảnh báo dịch": "Trung bình (Theo dõi)", "near_threshold": True}
        f3 = {"Tháng dự báo": "02/2027", "Ca dự báo": 3348, "Tỷ suất inc_pw (/100k/tuần)": 5.64, "lower": 1376, "upper": 8149, "Sai số (± %)": 101.14, "Cảnh báo dịch": "Trung bình (Theo dõi)", "near_threshold": True}

    f1_lbl = str(f1.get("Tháng dự báo") or "12/2026")
    f2_lbl = str(f2.get("Tháng dự báo") or "01/2027")
    f3_lbl = str(f3.get("Tháng dự báo") or "02/2027")
    f1_c = _fmt_vi_int(f1.get("Ca dự báo"))
    f2_c = _fmt_vi_int(f2.get("Ca dự báo"))
    f3_c = _fmt_vi_int(f3.get("Ca dự báo"))
    f1_inc = float(f1.get("Tỷ suất inc_pw (/100k/tuần)") or 10.96)

    ranges_info = nb_ctx.get("model_comparison_ranges") or {}
    by_month = ranges_info.get("by_month") or []
    dec_range = by_month[0] if by_month else {}
    high_models = dec_range.get("models_at_high_alert") or []
    high_note = (
        f"({', '.join(high_models)} vẫn chạm ngưỡng Cao ở T{f1_lbl})"
        if high_models
        else ""
    )

    eda_corr = nb_ctx.get("eda_correlations") or {}
    rain_lag2_r = float(eda_corr.get("rain_lag2_vs_inc") or 0.7543)
    flood_lag2_r = float(eda_corr.get("flood_lag2_vs_inc") or 0.7744)
    temp_lag0_r = float(eda_corr.get("temp_lag0_vs_inc") or -0.6574)

    flood_tiers = nb_ctx.get("flood_tier_lag_summary") or []
    low_t1 = next((float(t.get("mean_inc_t1") or 2.88) for t in flood_tiers if "Thấp" in str(t.get("tier") or "")), 2.88)
    high_t1 = next((float(t.get("mean_inc_t1") or 11.85) for t in flood_tiers if "Cao" in str(t.get("tier") or "")), 11.85)
    flood_ratio = round(high_t1 / max(low_t1, 0.01), 1)

    top_dists = [str(d.get("district")) for d in (nb_ctx.get("top5_districts_density") or []) if d.get("district")]
    dist_str = ", ".join(top_dists[:5]) if top_dists else "Bình Thạnh, Gò Vấp, Thủ Đức, Quận 12, Phú Nhuận"

    imput_bt = nb_ctx.get("imputation_backtest") or {}
    imput_mape = float(imput_bt.get("mape_pct") or 20.08)
    n_imputed = int(nb_ctx.get("imputed_months_count") or 11)
    meth = nb_ctx.get("methodology") or {}
    n_clean = int(meth.get("n_df_clean") or 32)
    pop_m = nb_ctx.get("population_merger") or {}
    pop_old_m = float(pop_m.get("pop_old_2024") or 9888878) / 1_000_000.0
    pop_new_m = float(pop_m.get("pop_new_2024") or 14092602) / 1_000_000.0

    search_results = (search_payload or {}).get("results") or []
    search_queries = (search_payload or {}).get("queries") or []
    search_engine_name = str((search_payload or {}).get("engine") or "None")
    has_search = bool(search_results)

    if has_search:
        top_titles = "; ".join(f"{r.get('title')} ({r.get('publisher')})" for r in search_results[:2])
        search_corroboration = (
            f"Tra cứu thực tế qua {search_engine_name} ghi nhận {len(search_results)} tin/cảnh báo liên quan TP.HCM "
            f"(tiêu biểu: {top_titles}). Các khuyến cáo thực địa vẫn nhấn mạnh duy trì diệt lăng quăng cuối mùa mưa và cảnh giác ca nặng."
        )
    else:
        search_corroboration = (
            "Chưa có kết quả tra cứu Search Engine trực tuyến tại thời điểm hiển thị (chế độ ngoại tuyến hoặc chưa bấm cập nhật). "
            "Nhấn nút phân tích bên dưới để Gemini AI truy vấn Google Search & báo chí y tế mới nhất."
        )

    short_assessment = (
        f"Số liệu HCDC trong `hcmc_dengue_forecasting_benchmark.ipynb` ghi nhận năm 2026 đạt {_fmt_vi_int(c26_obs)} ca tích lũy "
        f"(sau chuẩn hóa sáp nhập từ {pop_old_m:.2f} lên {pop_new_m:.2f} triệu dân; khí hậu tính đồng nhất trên 13 trạm lõi); riêng T{latest_m:02d}/{latest_y} ước tính "
        f"~{_fmt_vi_int(latest_cases)} ca (±{_fmt_vi_int(latest_err)}, tỷ suất {latest_inc:.2f}/100k/tuần, "
        f"{'đạt/vượt' if latest_inc >= q90 else 'sát'} ngưỡng Rất cao P90={q90:.2f}). "
        f"Trên 10 mô hình đối chứng (5 Baselines + 5 ML với tập gọn S2 gồm 5 biến), {best_name} dẫn đầu lựa chọn thuần Expanding-Window CV "
        f"(CV MAPE {best_comb:.2f}% ± {best_cv_std:.2f}%, Holdout khóa 1 lần {best_ho:.2f}%) với quỹ đạo hạ nhiệt qua {f1_lbl} ({f1_c} ca) → {f2_lbl} ({f2_c} ca) → {f3_lbl} ({f3_c} ca). "
        f"Tuy nhiên, T{f1_lbl} ({f1_inc:.2f}/100k) vẫn {'vượt' if f1_inc >= q75 else 'áp sát'} ngưỡng Cao P75={q75:.2f} {high_note} "
        f"và khoảng dự báo Student-t 80% trên thang log còn rộng nên nhãn cảnh báo chỉ mang tính tham khảo."
    )

    executive_summary = (
        f"{short_assessment} Phân tích tương quan EDA trên {n_clean} tháng sạch (13 trạm đồng nhất) cho thấy tỷ suất ca bệnh chịu chi phối chính bởi "
        f"quán tính dịch 2 tháng (`log_inc_lag1`, `log_inc_lag2`), nhịp mùa vụ điều hòa, lượng mưa trễ (`rain_lag1`, Spearman trễ 2 tháng r={rain_lag2_r:+.3f}), "
        f"ngập lụt hậu triều cường (r={flood_lag2_r:+.3f}) và nền mật độ tại các điểm nóng ({dist_str}). "
        f"Khoảng dự báo bất đối xứng Student-t 80% trên thang log có nửa biên rộng ±{float(f1.get('Sai số (± %)') or 53.3):.1f}% tại T{f1_lbl} "
        f"và mở rộng tới ±{float(f3.get('Sai số (± %)') or 101.1):.1f}% tại T{f3_lbl}, do đó các mức phân tầng quanh ngưỡng P50={q50:.2f}/P75={q75:.2f} chỉ mang tính tham khảo."
    )

    other_parts: List[str] = []
    for row in (nb_ctx.get("benchmark_6_models") or []):
        m_nm = str(row.get("Mô hình") or "")
        cv_val = row.get("CV_Real_MAPE (%)") if row.get("CV_Real_MAPE (%)") is not None else row.get("Combined_MAPE (%)")
        if m_nm and m_nm != best_name and cv_val is not None:
            short_nm = (
                m_nm.replace(" Regression", "")
                .replace(" Regressor", "")
                .replace("Regressor", "")
                .replace(" (Lag-1)", "")
                .replace(" (Lag-12)", "")
                .replace(" (AICc)", "")
                .replace(" Baseline", "")
            )
            other_parts.append(f"{short_nm} ({float(cv_val):.2f}%)".replace(".", ","))
    other_models_txt = ", ".join(other_parts) if other_parts else "MLP (25,93%), Persistence (28,21%), ETS (29,77%), ARIMA (31,35%), RandomForest (40,85%), SVR (41,14%), XGBoost (44,22%)"

    n_rep_w = sum(int(r.get("rep_week_months") or 0) for r in (nb_ctx.get("annual_audit") or [])) or max(n_imputed - 1, 0)
    n_miss_w = sum(int(r.get("missing_months") or 0) for r in (nb_ctx.get("annual_audit") or [])) or max(n_imputed - n_rep_w, 1)
    ms_sens = nb_ctx.get("merger_sensitivity") or {}
    pre_best = str(ms_sens.get("best_model_pre_merger") or "Persistence (Lag-1)")
    clim_audit = nb_ctx.get("climate_13_vs_28_audit") or {}
    clim_r = float(clim_audit.get("rain_pearson_r") or 0.9993)
    top_vif = max((float(r.get("VIF") or 0.0) for r in (nb_ctx.get("top_vif_features") or [])), default=7.47)
    local_method = str(((nb_ctx.get("xai_local_forecast") or {}).get("method")) or "Ridge LinearSHAP")

    notebook_highlights = [
        f"Chuẩn hóa HCDC 2024–11/2026: 2024 ({_fmt_vi_int(c24_obs)} ca), 2025 ({_fmt_vi_int(c25_obs)} ca), 2026 ({_fmt_vi_int(c26_obs)} ca quan sát); khí hậu đồng nhất 13 trạm TP.HCM lõi (r={clim_r:.4f} so với mạng 28 trạm).",
        f"Benchmark 10 mô hình thuần Expanding-Window CV (5 Baselines + 5 ML, 10 seeds): `{best_name}` dẫn đầu CV MAPE {best_comb:.2f}% (Holdout khóa {best_ho:.2f}%), vượt {other_models_txt}.",
        f"Đặc trưng gọn S2 (5 biến, Max VIF={top_vif:.2f}) & EDA: ngập Cao (≥65) cho tỷ suất sau 1 tháng cao gấp {flood_ratio:.1f} lần ngập Thấp ({high_t1:.2f} vs {low_t1:.2f}/100k/tuần); mưa trễ 2 tháng r={rain_lag2_r:+.3f}.",
        f"Dự báo & XAI ({local_method}): {f1_lbl} đạt {f1_c} ca → {f2_lbl} {f2_c} ca → {f3_lbl} {f3_c} ca kèm Student-t PI 80% trên thang log; 3 biến chính là `log_inc_lag1`, `log_inc_lag2` và `rain_lag1`.",
    ]

    objectivity_caveats = (
        f"Cỡ mẫu huấn luyện còn gọn (N={n_clean} tháng sạch, gồm {n_rep_w} tháng tuần đại diện và {n_miss_w} tháng ước lượng tích lũy 02/2026; kiểm chứng LOYO % MoM MAPE={imput_mape:.2f}%). "
        f"Nhờ cắt giảm S4→S2 (loại pop_density, flood_risk, aedes_score khỏi tập chính), đa cộng tuyến ngoại sinh hạ xuống Max VIF={top_vif:.2f}; "
        f"tuy nhiên khi loại hẳn giai đoạn hậu sáp nhập (<=05/2025), baseline đơn giản (`{pre_best}`) cạnh tranh ngang/vượt ML và "
        f"khoảng Student-t 80% trên thang log vắt qua ranh giới ngưỡng P50/P75/P90 nên nhãn cảnh báo chỉ mang tính tham khảo."
    )

    confidence_note = (
        f"Độ tin cậy: {(nb_ctx.get('model_significance') or {}).get('verdict_text') or 'Chưa có kiểm định ghép cặp.'} "
        f"CV MAPE {best_comb:.2f}% ({best_name}), Holdout khóa {best_ho:.2f}% (n=3, chỉ minh họa); "
        f"PI 80% trên thang log từ [{_fmt_vi_int(f1.get('lower'))}–{_fmt_vi_int(f1.get('upper'))}] → "
        f"[{_fmt_vi_int(f3.get('lower'))}–{_fmt_vi_int(f3.get('upper'))}] ca (nhãn cảnh báo gần ngưỡng chỉ mang tính tham khảo)."
    )

    climate_insight = (
        f"EDA TP.HCM (13 trạm đồng nhất) cho thấy nắng nóng khô (r={temp_lag0_r:+.3f}) làm giảm muỗi, trong khi mưa lớn trễ 1–2 tháng (r={rain_lag2_r:+.3f}) "
        f"và ngập lụt triều cường (r={flood_lag2_r:+.3f}) làm tăng tỷ suất dịch. "
        f"{local_method} chỉ ra quán tính từ T{latest_m:02d}/{latest_y} còn giữ mức ca T{f1_lbl} khá cao trước khi hạ nhiệt qua T{f2_lbl}–T{f3_lbl}."
    )

    monthly_preds: List[Dict[str, Any]] = []
    for row in official_fc[:3]:
        pv = int(round(float(row.get("Ca dự báo") or 0)))
        lo = int(round(float(row.get("lower") or pv * 0.75)))
        hi = int(round(float(row.get("upper") or pv * 1.25)))
        inc_val = float(row.get("Tỷ suất inc_pw (/100k/tuần)") or 0.0)
        alert_str = str(row.get("Cảnh báo dịch") or "Trung bình (Theo dõi)")
        near_thr = bool(row.get("near_threshold"))
        risk_display = f"{alert_str} (tham khảo — gần ngưỡng)" if near_thr else alert_str
        diff_str = str(row.get("So với T11/2026") or "")
        adv_note = str(row.get("advisory_note") or "")
        monthly_preds.append({
            "month_label": f"Tháng {row.get('Tháng dự báo')}",
            "predicted_cases": pv,
            "lower_bound": lo,
            "upper_bound": hi,
            "inc_pw": round(inc_val, 3),
            "trend": f"Giảm dần theo mùa khô ({diff_str} so với T{latest_m:02d}/{latest_y})".strip(),
            "risk_level": risk_display,
            "rationale": f"Dự báo {best_name}: {pv:,} ca ({inc_val:.2f}/100k/tuần, {int(row.get('Số tuần ISO') or 4)} tuần ISO, PI 80% [{lo:,}–{hi:,}]), phân tầng {risk_display}. {adv_note}".strip(),
        })

    risk_level = (
        "Cao – đang hạ nhiệt dần (Theo dõi sát)"
        if f1_inc >= (q75 * 0.95)
        else "Trung bình (Theo dõi mùa khô)"
    )

    recommendations = [
        "Tổng vệ sinh và xử lý nước đọng hậu ngập – triều cường quanh 20 điểm ngập trọng yếu sau mưa cuối mùa để cắt lứa lăng quăng trễ 1–2 tháng.",
        f"Duy trì giám sát trọng điểm và diệt bọ gậy hàng tuần tại các địa bàn mật độ cao ({dist_str}) trong tháng {f1_lbl} khi tỷ suất dự báo vẫn sát ngưỡng Cao P75.",
        "Đi khám sớm trong 48 giờ đầu khi sốt cao đột ngột 39–40°C (không tự dùng Aspirin/Ibuprofen) và theo dõi bản tin dịch hàng tuần của HCDC.",
    ]

    search_label = search_engine_name if has_search else "Offline (chỉ dữ liệu Notebook)"
    src_desc = (
        f"Notebook 4 Trụ Cột ({best_name}) + {search_engine_name}"
        if has_search
        else f"Notebook 4 Trụ Cột ({best_name} · Offline Baseline)"
    )

    return {
        "analysis_version": ANALYSIS_VERSION,
        "success": has_search,
        "is_fallback": not has_search,
        "evaluation_title": f"Đánh giá Khách quan Dịch SXH TP.HCM (Notebook 4 Trụ Cột: {f1_lbl}–{f3_lbl})",
        "short_assessment": short_assessment,
        "summary": short_assessment,
        "executive_summary": executive_summary,
        "notebook_data_highlights": notebook_highlights,
        "search_engine_corroboration": search_corroboration,
        "objectivity_caveats": objectivity_caveats,
        "confidence_note": confidence_note,
        "epidemiological_risk_level": risk_level,
        "climate_correlation_insight": climate_insight,
        "monthly_predictions": monthly_preds,
        "recommendations": recommendations,
        "notebook_metadata": nb_ctx.get("notebook_metadata") or {},
        "summary_generated_at": nb_ctx.get("summary_generated_at"),
        "search_engine_used": has_search,
        "search_engine_label": search_label,
        "search_queries": search_queries if has_search else [],
        "search_sources": search_results,
        "source": src_desc,
        "timestamp": datetime.now().strftime("%d/%m/%Y %H:%M"),
    }


def analyze_hcmc_dengue_with_notebook_and_search(
    province: str = "TP. Hồ Chí Minh",
    experiment_summary: Optional[Dict[str, Any]] = None,
    notebook_path: Optional[Path] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Phân tích khách quan tình hình dịch Sốt xuất huyết TP.HCM bằng cách kết hợp:
    1. Toàn bộ số liệu định lượng & stdout từ `notebooks/hcmc_dengue_forecasting_benchmark.ipynb`.
    2. Tra cứu thực tế qua Search Engine (Gemini Google Search Grounding + Google/Bing News RSS).
    """
    if not force_refresh:
        cached = load_cached_notebook_assessment(
            experiment_summary=experiment_summary,
            notebook_path=notebook_path,
        )
        if cached:
            return cached

    nb_ctx = load_xgboost_experiment_context(
        notebook_path=notebook_path,
        experiment_summary=experiment_summary,
    )
    rss_payload = search_hcmc_dengue_news()
    baseline = build_notebook_baseline_insight(
        experiment_summary=experiment_summary,
        notebook_path=notebook_path,
        search_payload=rss_payload,
    )

    client = _get_gemini_client()
    if client is None:
        if rss_payload.get("results"):
            save_cached_notebook_assessment(baseline)
        return baseline

    now_str = datetime.now().strftime("%d/%m/%Y")
    structured_for_prompt = {
        "notebook_file": (nb_ctx.get("notebook_metadata") or {}).get("filename"),
        "summary_generated_at": nb_ctx.get("summary_generated_at"),
        "methodology": nb_ctx.get("methodology"),
        "selection_protocol": nb_ctx.get("selection_protocol"),
        "climate_13_vs_28_audit": nb_ctx.get("climate_13_vs_28_audit"),
        "annual_audit": nb_ctx.get("annual_audit"),
        "population_merger": nb_ctx.get("population_merger"),
        "imputation_backtest": nb_ctx.get("imputation_backtest"),
        "latest_month_snapshot": nb_ctx.get("latest_month_snapshot"),
        "recent_6_months": nb_ctx.get("recent_6_months"),
        "best_model": nb_ctx.get("best_model"),
        "benchmark_6_models": nb_ctx.get("benchmark_6_models"),
        "ablation_study": nb_ctx.get("ablation_study"),
        "merger_sensitivity": nb_ctx.get("merger_sensitivity"),
        "label_uncertainty_sensitivity": nb_ctx.get("label_uncertainty_sensitivity"),
        "model_significance": nb_ctx.get("model_significance"),
        "prediction_interval_meta": nb_ctx.get("prediction_interval_meta"),
        "top_vif_features": nb_ctx.get("top_vif_features"),
        "eda_correlations": nb_ctx.get("eda_correlations"),
        "flood_tier_lag_summary": nb_ctx.get("flood_tier_lag_summary"),
        "top5_districts_density": nb_ctx.get("top5_districts_density"),
        "xai_global_top5": nb_ctx.get("xai_global_top5"),
        "xai_local_forecast": nb_ctx.get("xai_local_forecast"),
        "alert_thresholds": nb_ctx.get("alert_thresholds"),
        "official_forecast": nb_ctx.get("official_forecast"),
        "model_comparison_ranges": nb_ctx.get("model_comparison_ranges"),
    }

    stdout_excerpts = {
        k: v
        for k, v in (nb_ctx.get("notebook_stdout_sections") or {}).items()
        if k in ("p2-load-audit", "p4-eda-relationships", "p5-benchmark-ablation", "p5-sensitivity", "p6-forecast-alert-export")
    }
    rss_lines = [
        f"- [{r.get('published_at') or 'Mới'}] {r.get('title')} ({r.get('publisher')}) — {r.get('url')}"
        for r in (rss_payload.get("results") or [])
    ]
    rss_block = "\n".join(rss_lines) if rss_lines else "(Không có kết quả RSS tải trước; hãy dùng Google Search Grounding để kiểm chứng thực tế.)"

    prompt = f"""
Ngày hiện tại: {now_str}.
Bạn là Chuyên gia Phân tích Dịch tễ học Độc lập cho {province}.

NHIỆM VỤ:
1. Đọc và phân tích đầy đủ số liệu định lượng trích xuất từ notebook `notebooks/hcmc_dengue_forecasting_benchmark.ipynb` và kết quả thực thi bên dưới.
2. BẮT BUỘC sử dụng công cụ Google Search (`google_search`) để tra cứu tình hình thực tế mới nhất về dịch sốt xuất huyết tại TP.HCM (từ HCDC, Sở Y tế TP.HCM, Bộ Y tế, báo chí y tế uy tín).
3. Đối chiếu khách quan giữa mô hình 4 trụ cột trong notebook (10 mô hình gồm 5 baselines chuẩn + 5 ML, lựa chọn mô hình hoàn toàn bằng Expanding-Window CV qua 10 seeds trên tập rút gọn S2 với khí hậu đồng nhất 13 trạm) và thông tin thực tế từ Search Engine: chỉ rõ điểm đồng thuận, điểm cần thận trọng (cỡ mẫu gọn, tháng tuần đại diện & ước lượng 02/2026, kết quả sensitivity tiền sáp nhập & lan truyền sai số nhãn, khoảng Student-t PI 80%/95% trên thang log rộng và nhãn phân tầng ngưỡng chỉ mang tính tham khảo). Không phóng đại hay hạ thấp nguy cơ.

=== DỮ LIỆU ĐỊNH LƯỢNG TỪ `hcmc_dengue_forecasting_benchmark.ipynb` ===
{json.dumps(structured_for_prompt, ensure_ascii=False, indent=2)}

=== KẾT QUẢ STDOUT ĐÃ CHẠY TRONG NOTEBOOK ===
{json.dumps(stdout_excerpts, ensure_ascii=False, indent=2)}

=== TIN TỨC SEARCH ENGINE TẢI TRƯỚC ({rss_payload.get("engine", "None")}) ===
{rss_block}

YÊU CẦU ĐẦU RA:
Trả về DUY NHẤT 1 JSON object hợp lệ (bằng tiếng Việt chuẩn xác, không bịa số liệu) với đúng các khóa sau:
{{
  "evaluation_title": "tiêu đề ngắn gọn đánh giá khách quan dịch SXH TP.HCM",
  "short_assessment": "3–4 câu ngắn gọn (~90–130 từ), súc tích, cân bằng, nêu rõ số liệu thực tế & dự báo trong notebook kết hợp đối chiếu thực tế từ Search Engine và mức độ bất định",
  "executive_summary": "đoạn phân tích đầy đủ (150–220 từ) giải thích xu hướng 2024–2026, chuẩn hóa sáp nhập trên 13 trạm đồng nhất, hiệu năng 10 mô hình (5 baselines + 5 ML) chọn bằng CV, EDA/XAI và thực tế từ Search Engine",
  "epidemiological_risk_level": "Nguy cơ Rất cao | Nguy cơ Cao | Cao – đang hạ nhiệt dần (Theo dõi sát) | Nguy cơ Trung bình (Theo dõi) | Nguy cơ Thấp",
  "climate_correlation_insight": "nhận định ngắn về cơ chế mưa trễ 2 tháng, ngập lụt IDW + triều cường, nhiệt độ và quán tính dịch",
  "notebook_data_highlights": [
    "gạch đầu dòng số liệu nổi bật 1 từ notebook",
    "gạch đầu dòng số liệu nổi bật 2 từ notebook",
    "gạch đầu dòng số liệu nổi bật 3 từ notebook",
    "gạch đầu dòng số liệu nổi bật 4 từ notebook"
  ],
  "search_engine_corroboration": "tóm tắt khách quan những gì Search Engine ghi nhận được về tình hình sốt xuất huyết TP.HCM (nêu rõ mức độ khớp hoặc chênh lệch với notebook)",
  "objectivity_caveats": "những giới hạn khoa học & độ bất định cần lưu ý để đánh giá không thiên lệch",
  "confidence_note": "1 câu ghi chú mức độ tin cậy & dải bất định dự báo",
  "recommendations": [
    "khuyến nghị hành động 1 gắn với dữ liệu TP.HCM",
    "khuyến nghị hành động 2 gắn với địa bàn mật độ cao",
    "khuyến nghị hành động 3 về dấu hiệu cảnh báo & theo dõi HCDC"
  ]
}}
"""

    model_name = GEMINI_MODEL or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    resp = None
    grounding_meta: Dict[str, Any] = {"queries": [], "sources": []}
    used_grounding = False

    try:
        from google.genai import types
        # Attempt 1: Native Google Search Grounding (NEVER set response_mime_type="application/json" alongside google_search)
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                    temperature=0.2,
                    max_output_tokens=2048,
                ),
            )
            used_grounding = True
            grounding_meta = _extract_grounding_metadata(resp)
        except Exception as err_ground:
            logger.warning(f"Gemini Google Search Grounding thất bại ({err_ground}), thử lại với kết quả Search RSS.")
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=2048,
                ),
            )
    except Exception as err_api:
        logger.warning(f"Lỗi gọi Gemini API (Notebook+Search): {err_api}. Dùng baseline notebook.")
        if rss_payload.get("results"):
            save_cached_notebook_assessment(baseline)
        return baseline

    raw_text = (getattr(resp, "text", None) or "").strip()
    parsed = _extract_json_object(raw_text)

    result = dict(baseline)
    if isinstance(parsed, dict) and parsed:
        for str_key in (
            "evaluation_title",
            "short_assessment",
            "executive_summary",
            "epidemiological_risk_level",
            "climate_correlation_insight",
            "search_engine_corroboration",
            "objectivity_caveats",
            "confidence_note",
        ):
            val = str(parsed.get(str_key) or "").strip()
            if val:
                result[str_key] = val

        highlights = parsed.get("notebook_data_highlights")
        if isinstance(highlights, list):
            clean_hl = [str(x).strip() for x in highlights if str(x).strip()]
            if len(clean_hl) >= 2:
                result["notebook_data_highlights"] = clean_hl[:5]

        recs = parsed.get("recommendations")
        if isinstance(recs, list):
            clean_recs = [str(x).strip() for x in recs if str(x).strip()]
            if len(clean_recs) >= 3:
                result["recommendations"] = clean_recs[:4]
    elif raw_text:
        cleaned_prose = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", raw_text).strip()
        paragraphs = [p.strip() for p in cleaned_prose.splitlines() if p.strip()]
        if paragraphs:
            result["short_assessment"] = paragraphs[0][:650]
            result["executive_summary"] = cleaned_prose[:1600]

    result["summary"] = result["short_assessment"]

    merged_sources = _merge_search_sources(
        grounding_meta.get("sources") or [],
        rss_payload.get("results") or [],
        max_items=8,
    )
    rss_queries = rss_payload.get("queries") or []
    merged_queries = list(
        dict.fromkeys(
            list(grounding_meta.get("queries") or [])
            + (rss_queries if rss_payload.get("results") else [])
        )
    )

    has_grounding = bool(used_grounding and (grounding_meta.get("queries") or grounding_meta.get("sources")))
    rss_engine = str(rss_payload.get("engine") or "None")
    has_rss = bool(rss_payload.get("results")) and rss_engine != "None"

    if has_grounding and has_rss:
        search_label = f"Google Search Grounding + {rss_engine}"
    elif has_grounding:
        search_label = "Google Search Grounding"
    elif has_rss:
        search_label = rss_engine
    else:
        search_label = "Google Gemini (không có kết quả Search)"

    result["analysis_version"] = ANALYSIS_VERSION
    result["success"] = True
    result["is_fallback"] = False
    result["search_engine_used"] = bool(has_grounding or has_rss)
    result["search_engine_label"] = search_label
    result["search_queries"] = merged_queries
    result["search_sources"] = merged_sources
    result["notebook_metadata"] = nb_ctx.get("notebook_metadata") or {}
    result["summary_generated_at"] = nb_ctx.get("summary_generated_at")
    result["source"] = f"Google Gemini ({model_name}) + {search_label}"
    result["timestamp"] = datetime.now().strftime("%d/%m/%Y %H:%M")

    save_cached_notebook_assessment(result)
    return result


def predict_from_existing_data(province: str = "TP. Hồ Chí Minh", force_refresh: bool = False) -> Dict[str, Any]:
    """
    Gửi request tới Gemini AI để:
    1. Phân tích, đánh giá dịch tễ tổng quan từ `hcmc_dengue_forecasting_benchmark.ipynb` + Search Engine (cho TP.HCM).
    2. Hoặc sử dụng luồng dữ liệu hiện có cho các tỉnh/thành khác.
    """
    prov_low = str(province or "").lower()
    if "hồ chí minh" in prov_low or "ho chi minh" in prov_low or "hcm" in prov_low:
        return analyze_hcmc_dengue_with_notebook_and_search(
            province=province,
            force_refresh=force_refresh,
        )

    if not force_refresh:
        cached = load_cached_existing_prediction()
        if cached:
            return cached

    ctx = get_current_dengue_weather_context(province)
    client = _get_gemini_client()

    xgb_preds = ctx.get("xgb_baseline_predictions") or []
    target_labels = [p["month"] for p in xgb_preds[:3]]
    if len(target_labels) < 3:
        ty = ctx.get("latest_year", 2026) + 1
        target_labels = [f"Tháng 01/{ty}", f"Tháng 02/{ty}", f"Tháng 03/{ty}"]

    partial_info = ctx.get("partial_month_info")
    partial_note = ""
    if partial_info:
        partial_note = (
            f"\n- Lưu ý tháng {int(partial_info['month']):02d}/{int(partial_info['year'])}: "
            f"mới thống kê đến ngày {partial_info.get('observed_days')}/{partial_info.get('days_in_month')} "
            f"({partial_info.get('actual_cases')} ca thực tế, ước tính quy đổi đủ tháng ~{partial_info.get('prorated_cases')} ca)."
        )

    latest_y = ctx.get("latest_year", 2026)
    latest_m = ctx.get("latest_month", 11)
    peak_m_latest = max(ctx["cases_2026"], key=ctx["cases_2026"].get) if ctx.get("cases_2026") else 10
    peak_v_latest = ctx["cases_2026"].get(peak_m_latest, 0) if ctx.get("cases_2026") else 0

    prompt = f"""
Bạn là Chuyên gia Cao cấp về Dịch tễ học và Y tế Dự phòng (AI Senior Epidemiologist).
Nhiệm vụ của bạn: Phân tích đánh giá dịch tễ và dự báo số ca nhiễm Sốt xuất huyết Dengue cho {province} dựa trên dữ liệu chuẩn xác sau:

=== DỮ LIỆU DỊCH TỄ VÀ KHÍ TƯỢNG HIỆN CÓ ===
1. Tổng quan số ca qua các năm:
- Tổng ca năm 2024: {ctx['cases_2024_total']} ca
- Tổng ca năm 2025: {ctx['cases_2025_total']} ca
- Tổng ca năm 2026 (đến tháng {latest_m:02d}/2026): {ctx['cases_2026_total']} ca (đỉnh tháng {peak_m_latest:02d}/2026 đạt {peak_v_latest} ca)
- Ca bệnh ghi nhận kỳ gần nhất (Tháng {latest_m:02d}/{latest_y}): {ctx['latest_actual_cases']} ca{partial_note}

2. Diễn biến chi tiết năm {latest_y} (Ca bệnh & Khí tượng TP.HCM):
{json.dumps(ctx['weather_dengue_latest'], indent=2, ensure_ascii=False)}

3. Dự báo tham chiếu từ mô hình Machine Learning XGBoost cho 3 tháng đầu năm {latest_y + 1}:
{json.dumps(xgb_preds, indent=2, ensure_ascii=False)}

=== YÊU CẦU ĐÁNH GIÁ & DỰ BÁO ===
Hãy phân tích xu hướng tăng từ 2024 → 2025 → 2026, mối tương quan mùa mưa/độ ẩm với đỉnh dịch tháng {peak_m_latest:02d}/{latest_y}.
Sau đó đưa ra dự báo số ca cho đúng 3 tháng mục tiêu: {", ".join(target_labels)}.
Trả về DUY NHẤT một chuỗi JSON hợp lệ không có markdown code blocks bao bọc với các khóa sau:
{{
  "evaluation_title": "tiêu đề tóm tắt đánh giá 2026 và dự báo đầu năm {latest_y + 1}",
  "executive_summary": "đoạn văn đánh giá dịch tễ chuyên sâu (khoảng 150-200 từ)",
  "epidemiological_risk_level": "Nguy cơ Rất cao | Nguy cơ Cao | Nguy cơ Trung bình | Nguy cơ Thấp",
  "climate_correlation_insight": "nhận định cụ thể về tác động của lượng mưa, độ ẩm, nhiệt độ và PM2.5 đến chu kỳ muỗi Aedes",
  "monthly_predictions": [
    {{
      "month_label": "{target_labels[0]}",
      "predicted_cases": 736,
      "lower_bound": 640,
      "upper_bound": 830,
      "trend": "Giảm dần theo mùa khô",
      "risk_level": "Nguy cơ Cao",
      "rationale": "Lý do dự báo dựa trên nền dịch cuối 2026 và điều kiện mùa khô đầu năm"
    }},
    {{
      "month_label": "{target_labels[1]}",
      "predicted_cases": 468,
      "lower_bound": 400,
      "upper_bound": 540,
      "trend": "Giảm",
      "risk_level": "Nguy cơ Cao",
      "rationale": "Mùa khô cao điểm làm giảm ổ bọ gậy nhưng số ca nền vẫn cao hơn cùng kỳ 2024-2025"
    }},
    {{
      "month_label": "{target_labels[2]}",
      "predicted_cases": 353,
      "lower_bound": 300,
      "upper_bound": 410,
      "trend": "Hạ nhiệt cuối mùa khô",
      "risk_level": "Nguy cơ Trung bình",
      "rationale": "Nhiệt độ tăng và mưa thấp giúp thu hẹp vòng đời muỗi"
    }}
  ],
  "recommendations": [
    "khuyến cáo can thiệp y tế dự phòng 1",
    "khuyến cáo can thiệp 2",
    "khuyến cáo can thiệp 3"
  ]
}}
"""

    if client:
        try:
            from google.genai import types
            model_name = GEMINI_MODEL or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2
                )
            )
            raw_text = resp.text.strip()
            # Clean markdown formatting if present
            if raw_text.startswith("```"):
                raw_text = raw_text.split("\n", 1)[1]
                if raw_text.endswith("```"):
                    raw_text = raw_text.rsplit("\n", 1)[0]
            data = json.loads(raw_text)
            data["success"] = True
            data["source"] = f"Google Gemini ({model_name})"
            data["timestamp"] = datetime.now().strftime("%d/%m/%Y %H:%M")
            save_cached_existing_prediction(data)
            return data
        except Exception as e:
            logger.warning(f"Lỗi gọi Gemini API (Existing Data): {e}. Kích hoạt AI Fallback.")

    # Rule-based fallback if API is unreachable
    fallback_data = _fallback_existing_prediction(ctx)
    save_cached_existing_prediction(fallback_data)
    return fallback_data


def _safe_nonneg_int(val: Any) -> int:
    """Coerce an arbitrary numeric input into a non-negative integer."""
    if val is None or val == "":
        return 0
    try:
        return max(0, int(round(float(val))))
    except Exception:
        return 0


def compute_epidemiological_indicators(epi_input: Dict[str, Any]) -> Dict[str, Any]:
    """Tính toán chuẩn xác các chỉ số dịch tễ học từ hồ sơ giám sát người dùng gửi vào."""
    current_cases = _safe_nonneg_int(epi_input.get("current_cases"))
    previous_cases = _safe_nonneg_int(epi_input.get("previous_cases"))
    severe_cases = _safe_nonneg_int(epi_input.get("severe_cases"))
    deaths = _safe_nonneg_int(epi_input.get("deaths"))
    active_outbreaks = _safe_nonneg_int(epi_input.get("active_outbreaks"))

    delta_cases = current_cases - previous_cases
    growth_rate_pct = round((delta_cases / previous_cases) * 100.0, 1) if previous_cases > 0 else None
    severe_rate_pct = round((severe_cases / current_cases) * 100.0, 2) if current_cases > 0 else None
    cfr_pct = round((deaths / current_cases) * 100.0, 3) if current_cases > 0 else None
    cases_per_outbreak = round(current_cases / active_outbreaks, 1) if active_outbreaks > 0 else None

    combined_notes = " ".join([
        str(epi_input.get("vector_serotype_info") or ""),
        str(epi_input.get("report_notes") or ""),
    ])
    bi_match = re.search(r"\bbi\b\s*[:=><]?\s*(\d+(?:\.\d+)?)", combined_notes, flags=re.IGNORECASE)
    breteau_index = round(float(bi_match.group(1)), 1) if bi_match else None
    has_free_text = bool(str(epi_input.get("report_notes") or "").strip())

    return {
        "current_cases": current_cases,
        "previous_cases": previous_cases,
        "delta_cases": delta_cases,
        "growth_rate_pct": growth_rate_pct,
        "severe_cases": severe_cases,
        "severe_rate_pct": severe_rate_pct,
        "deaths": deaths,
        "cfr_pct": cfr_pct,
        "active_outbreaks": active_outbreaks,
        "cases_per_outbreak": cases_per_outbreak,
        "breteau_index": breteau_index,
        "has_free_text": has_free_text,
    }


def _fallback_epidemiological_analysis(
    epi_input: Dict[str, Any],
    indicators: Dict[str, Any],
    nb_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Phân tích & phân tầng nguy cơ dịch tễ theo quy tắc chuyên môn (offline fallback & nền cấu trúc)."""
    location = str(epi_input.get("location") or "TP. Hồ Chí Minh").strip() or "TP. Hồ Chí Minh"
    period = str(epi_input.get("period") or "Kỳ báo cáo hiện tại").strip() or "Kỳ báo cáo hiện tại"
    vector_info = str(epi_input.get("vector_serotype_info") or "").strip()
    demographics = str(epi_input.get("demographics_context") or "").strip()
    interventions = str(epi_input.get("current_interventions") or "").strip()
    report_notes = str(epi_input.get("report_notes") or "").strip()

    cur_c = int(indicators["current_cases"])
    prev_c = int(indicators["previous_cases"])
    delta_c = int(indicators["delta_cases"])
    growth = indicators["growth_rate_pct"]
    sev_c = int(indicators["severe_cases"])
    sev_rate = indicators["severe_rate_pct"]
    deaths = int(indicators["deaths"])
    cfr = indicators["cfr_pct"]
    outbreaks = int(indicators["active_outbreaks"])
    c_per_ob = indicators["cases_per_outbreak"]
    bi = indicators["breteau_index"]
    has_text = bool(indicators["has_free_text"])

    if (
        deaths > 0
        or (sev_rate is not None and sev_rate >= 8.0)
        or (growth is not None and growth >= 50.0 and cur_c >= 20)
        or (outbreaks >= 5 and growth is not None and growth > 0)
    ):
        risk_level = "Rất cao – Khẩn cấp"
        urgency_level = "Khẩn cấp (trong 24–48 giờ)"
    elif (
        (growth is not None and growth >= 20.0)
        or (sev_rate is not None and sev_rate >= 4.0)
        or outbreaks >= 2
        or (bi is not None and bi >= 20.0)
        or cur_c >= 50
    ):
        risk_level = "Cao – Cần can thiệp sớm"
        urgency_level = "Tăng cường (trong 3–5 ngày)"
    elif cur_c > 0 or outbreaks > 0 or has_text:
        risk_level = "Trung bình – Theo dõi sát"
        urgency_level = "Theo dõi chủ động (hàng tuần)"
    else:
        risk_level = "Thấp – Giám sát thường quy"
        urgency_level = "Giám sát thường quy"

    red_flags: List[str] = []
    if deaths > 0:
        red_flags.append(f"Ghi nhận {deaths} ca tử vong (CFR {cfr:.2f}%): cần rà soát hội đồng chuyên môn về tuyến chuyển viện và hồi sức sốc SXH.")
    if sev_rate is not None and sev_rate >= 4.0:
        red_flags.append(f"Tỷ lệ ca nặng/cảnh báo đạt {sev_rate:.1f}% ({sev_c}/{cur_c} ca), vượt ngưỡng cảnh báo lâm sàng sớm (≥ 4%).")
    if growth is not None and growth >= 20.0:
        red_flags.append(f"Tốc độ gia tăng ca mắc tăng {growth:+.1f}% ({delta_c:+d} ca so với kỳ trước {prev_c:,} ca), dấu hiệu khuếch đại lây truyền.")
    if bi is not None and bi >= 20.0:
        red_flags.append(f"Chỉ số bọ gậy Breteau Index (BI={bi:.1f}) vượt ngưỡng nguy cơ bùng phát dịch (BI ≥ 20).")
    if outbreaks >= 5:
        red_flags.append(f"Số ổ dịch hoạt động lớn ({outbreaks} ổ dịch) đòi hỏi phân tầng ưu tiên lực lượng xử lý đồng thời.")
    if c_per_ob is not None and c_per_ob >= 10.0:
        red_flags.append(f"Mật độ trung bình {c_per_ob:.1f} ca/ổ dịch cho thấy ổ dịch có quy mô lớn hoặc phát hiện trễ.")
    if not red_flags:
        if cur_c > 0 or has_text:
            red_flags.append("Chưa ghi nhận chỉ số đột biến vượt ngưỡng khẩn cấp, nhưng vẫn cần duy trì giám sát ca sốt phát ban và chỉ số véc-tơ hàng tuần.")
        else:
            red_flags.append("Chưa có dữ liệu định lượng phát sinh tín hiệu đỏ.")

    data_gaps: List[str] = []
    if prev_c == 0:
        data_gaps.append("Thiếu số ca kỳ liền trước nên chưa tính được tốc độ tăng/giảm (%).")
    if cur_c >= 30 and sev_c == 0:
        data_gaps.append("Chưa ghi nhận số ca có dấu hiệu cảnh báo/nặng (cần xác nhận dữ liệu thực tế bằng 0 hay thiếu báo cáo bệnh viện).")
    if not vector_info:
        data_gaps.append("Thiếu chỉ số giám sát côn trùng (BI, HI, CI) và kết quả phân lập týp huyết thanh (DENV-1/2/3/4).")
    if not demographics:
        data_gaps.append("Chưa rõ phân bố nhóm tuổi, khu nhà trọ/công trường hoặc mật độ dân cư tại khu vực ghi nhận ca.")
    if not interventions:
        data_gaps.append("Chưa nêu các biện pháp đã triển khai (phạm vi diệt lăng quăng, phun ULV bán kính 200m) để lượng giá hiệu lực kiểm soát.")
    if not data_gaps:
        data_gaps.append("Hồ sơ đã có các trường định lượng và ngữ cảnh cơ bản; cần tiếp tục cập nhật chuỗi tuần tiếp theo để theo dõi đáp ứng can thiệp.")

    growth_txt = f"{growth:+.1f}% ({delta_c:+d} ca so với {prev_c:,} ca kỳ trước)" if growth is not None else "chưa có mốc kỳ trước để tính % biến động"
    sev_txt = f"{sev_c:,} ca ({sev_rate:.1f}%)" if sev_rate is not None else f"{sev_c:,} ca"
    ob_txt = f"{outbreaks:,} ổ dịch" + (f" (~{c_per_ob:.1f} ca/ổ dịch)" if c_per_ob is not None else "")

    expert_summary = (
        f"Tại **{location}** ({period}), hồ sơ ghi nhận **{cur_c:,} ca mắc** ({growth_txt}), "
        f"**{sev_txt}** ca nặng/cảnh báo, **{deaths:,} ca tử vong** và **{ob_txt}**. "
        f"Đánh giá chuyên môn phân tầng nguy cơ ở mức **{risk_level}** — mức độ ưu tiên ứng phó: **{urgency_level}**."
    )
    if report_notes:
        note_preview = report_notes[:200].rstrip() + ("..." if len(report_notes) > 200 else "")
        expert_summary += f" Ghi nhận hiện trường: {note_preview}"

    transmission_analysis = (
        f"Quy mô ca kỳ hiện tại là {cur_c:,} ca ({growth_txt}) phân bố trên {ob_txt}. "
        + (f"Thông tin véc-tơ/týp virus: {vector_info}. " if vector_info else "Chưa có dữ liệu định lượng BI/týp virus kèm theo. ")
        + (f"Đặc điểm đối tượng & địa bàn: {demographics}." if demographics else "Cần khoanh vùng các cụm nhà trọ, công trường và điểm nước đọng quanh ca chỉ điểm.")
    )

    severity_assessment = (
        f"Gánh nặng lâm sàng ghi nhận {sev_txt} ca có dấu hiệu cảnh báo/nặng và {deaths:,} ca tử vong"
        + (f" (tỷ lệ tử vong/ca mắc CFR = {cfr:.2f}%)." if cfr is not None else ".")
        + " Cần bảo đảm sàng lọc dấu hiệu cảnh báo từ ngày sốt thứ 3–7, theo dõi dung tích hồng cầu (Hct) và tiểu cầu kịp thời tại tuyến cơ sở."
    )

    if nb_ctx:
        latest = nb_ctx.get("latest_month_snapshot") or {}
        thr = nb_ctx.get("alert_thresholds") or {}
        official_fc = nb_ctx.get("official_forecast") or []
        fc_txt = ""
        if official_fc:
            fc0 = official_fc[0]
            fc_txt = (
                f" Dự báo nền {((nb_ctx.get('best_model') or {}).get('name') or 'Ridge Regression')} "
                f"cho {fc0.get('Tháng dự báo')} là {_fmt_vi_int(fc0.get('Ca dự báo'))} ca "
                f"({float(fc0.get('Tỷ suất inc_pw (/100k/tuần)') or 0):.2f}/100k/tuần)."
            )
        benchmark_comparison = (
            f"Đối chiếu dữ liệu nền 4 trụ cột TP.HCM (`hcmc_dengue_forecasting_benchmark.ipynb`): kỳ gần nhất "
            f"T{int(latest.get('month') or 11):02d}/{int(latest.get('year') or 2026)} ước đạt ~{_fmt_vi_int(latest.get('cases'))} ca "
            f"(tỷ suất {float(latest.get('inc_pw') or 0):.2f}/100k/tuần, ngưỡng Cao P75 = {float(thr.get('q75_high') or 9.90):.2f}, "
            f"ngưỡng Rất cao P90 = {float(thr.get('q90_very_high') or 15.25):.2f}).{fc_txt}"
        )
    else:
        benchmark_comparison = "Chưa bật đối chiếu với dữ liệu nền notebook TP.HCM (người dùng đã tắt tùy chọn đối chiếu)."

    action_plan = {
        "immediate_24_48h": [
            f"Điều tra dịch tễ và khoanh vùng xử lý triệt để {max(1, outbreaks)} ổ dịch theo bán kính 200m trong vòng 24–48 giờ theo hướng dẫn HCDC.",
            "Tổ chức phun hóa chất ULV diệt muỗi trưởng thành 2 lần cách nhau 7–10 ngày tại khu vực có ca thứ phát hoặc chỉ số BI ≥ 20.",
            "Kích hoạt cảnh báo tới trạm y tế và phòng khám tư nhân trên địa bàn để không bỏ sót ca nặng giai đoạn hạ sốt ngày 3–7.",
        ],
        "short_term_1_2_weeks": [
            "Huy động cộng tác viên sức khỏe cộng đồng kiểm tra, loại bỏ vật chứa nước đọng hàng tuần tại khu dân cư đông đúc, nhà trọ và công trường.",
            "Giám sát lại chỉ số BI/HI/CI sau xử lý để đánh giá hiệu lực dập dịch và xác định ổ dịch kéo dài (>14 ngày chưa kết thúc).",
            "Cập nhật chuỗi ca mắc tuần kế tiếp và phân tích lại cơ cấu nhóm tuổi, týp virus DENV nếu có xét nghiệm PCR.",
        ],
        "clinical_and_community_guidance": [
            "Tập huấn lại phác đồ Bộ Y tế (QĐ 2760/QĐ-BYT 2023): nhận diện sớm đau bụng, nôn ói liên tục, xuất huyết niêm mạc, Hct tăng, tiểu cầu giảm.",
            "Truyền thông trực tiếp tại tổ dân phố: chỉ hạ sốt bằng Paracetamol, tuyệt đối không dùng Aspirin/Ibuprofen hay tự truyền dịch tại nhà.",
            "Khuyến cáo người dân ngủ màn kể cả ban ngày, mặc đồ dài tay và báo trạm y tế ngay khi trong nhà có người sốt cao đột ngột.",
        ],
    }

    return {
        "analysis_title": f"Phân tích Chuyên gia Dịch tễ — {location} ({period})",
        "location": location,
        "period": period,
        "computed_indicators": indicators,
        "risk_level": risk_level,
        "urgency_level": urgency_level,
        "expert_summary": expert_summary,
        "transmission_analysis": transmission_analysis,
        "severity_and_capacity_assessment": severity_assessment,
        "benchmark_comparison": benchmark_comparison,
        "red_flags": red_flags,
        "data_gaps": data_gaps,
        "action_plan": action_plan,
        "search_corroboration": "",
        "search_engine_used": False,
        "search_queries": [],
        "search_sources": [],
        "notebook_context_used": bool(nb_ctx),
        "success": False,
        "is_fallback": True,
        "source": "Triage Dịch tễ Chuẩn hóa (Offline Fallback)",
        "timestamp": datetime.now().strftime("%d/%m/%Y %H:%M"),
    }


def analyze_epidemiological_report(
    epi_input: Dict[str, Any],
    experiment_summary: Optional[Dict[str, Any]] = None,
    notebook_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Nhận hồ sơ/số liệu dịch tễ do người dùng gửi lên và để Gemini đóng vai
    Chuyên gia Cao cấp về Dịch tễ học phân tích chuyên sâu, đối chiếu HCDC/WHO/Bộ Y tế.
    Không ghi đè lên các cache đánh giá chính thức.
    """
    include_notebook_context = bool(epi_input.get("include_notebook_context", True))
    use_search_engine = bool(epi_input.get("use_search_engine", True))

    indicators = compute_epidemiological_indicators(epi_input)
    nb_ctx = (
        load_xgboost_experiment_context(
            notebook_path=notebook_path,
            experiment_summary=experiment_summary,
        )
        if include_notebook_context
        else None
    )
    baseline = _fallback_epidemiological_analysis(epi_input, indicators, nb_ctx=nb_ctx)

    client = _get_gemini_client()
    if client is None:
        return baseline

    dossier_payload = {
        "location": baseline["location"],
        "period": baseline["period"],
        "current_cases": indicators["current_cases"],
        "previous_cases": indicators["previous_cases"],
        "severe_cases": indicators["severe_cases"],
        "deaths": indicators["deaths"],
        "active_outbreaks": indicators["active_outbreaks"],
        "computed_indicators": indicators,
        "vector_serotype_info": str(epi_input.get("vector_serotype_info") or "").strip(),
        "demographics_context": str(epi_input.get("demographics_context") or "").strip(),
        "current_interventions": str(epi_input.get("current_interventions") or "").strip(),
        "report_notes": str(epi_input.get("report_notes") or "").strip(),
    }

    notebook_block = ""
    if nb_ctx:
        nb_compact = {
            "latest_month_snapshot": nb_ctx.get("latest_month_snapshot"),
            "annual_audit": nb_ctx.get("annual_audit"),
            "alert_thresholds": nb_ctx.get("alert_thresholds"),
            "official_forecast": nb_ctx.get("official_forecast"),
            "top5_districts_density": nb_ctx.get("top5_districts_density"),
            "eda_correlations": nb_ctx.get("eda_correlations"),
        }
        notebook_block = (
            "\n=== DỮ LIỆU NỀN 4 TRỤ CỘT TP.HCM (từ `hcmc_dengue_forecasting_benchmark.ipynb`) ===\n"
            + json.dumps(nb_compact, ensure_ascii=False, indent=2)
            + "\n"
        )
    else:
        notebook_block = "\n=== DỮ LIỆU NỀN NOTEBOOK ===\n(Người dùng chọn KHÔNG đối chiếu dữ liệu nền notebook; chỉ phân tích độc lập theo hồ sơ gửi lên.)\n"

    search_instruction = (
        "2. BẮT BUỘC sử dụng Google Search (`google_search`) để tra cứu thông tin, cảnh báo dịch tễ mới nhất từ HCDC, Sở Y tế TP.HCM, Bộ Y tế Việt Nam hoặc WHO liên quan tới địa bàn/vấn đề trong hồ sơ và điền nhận định đối chiếu vào `search_corroboration`."
        if use_search_engine
        else "2. Không sử dụng tra cứu web ngoài; tập trung phân tích hoàn toàn trên hồ sơ dịch tễ được cung cấp và hướng dẫn chuyên môn y khoa chuẩn (để `search_corroboration` là chuỗi rỗng)."
    )

    now_str = datetime.now().strftime("%d/%m/%Y")
    prompt = f"""
Ngày hiện tại: {now_str}.
Bạn là Chuyên gia Cao cấp về Dịch tễ học & Kiểm soát Bệnh truyền nhiễm (Senior Epidemiologist — chuyên sâu Sốt xuất huyết Dengue), làm việc theo chuẩn mực chuyên môn của WHO, Bộ Y tế Việt Nam (Quyết định 2760/QĐ-BYT 2023) và quy trình giám sát – xử lý ổ dịch của HCDC TP.HCM.

NHIỆM VỤ:
1. Phân tích sâu, khách quan và chính xác toàn bộ hồ sơ dịch tễ dưới đây (sử dụng đúng các chỉ số đã tính sẵn, không tự bịa hoặc sửa sai số liệu đầu vào).
{search_instruction}
3. Chỉ rõ các dấu hiệu đỏ (`red_flags`), khoảng trống dữ liệu cần bổ sung (`data_gaps`), đánh giá động lực lây truyền & gánh nặng ca nặng/quá tải điều trị, và đề xuất kế hoạch hành động phân tầng theo mốc thời gian thực chiến.

=== HỒ SƠ DỊCH TỄ NGƯỜI DÙNG GỬI VÀO ===
{json.dumps(dossier_payload, ensure_ascii=False, indent=2)}
{notebook_block}
YÊU CẦU ĐẦU RA:
Trả về DUY NHẤT 1 JSON object hợp lệ (bằng tiếng Việt chuyên ngành rõ ràng, mạch lạc, không markdown code block nếu không cần thiết) với đúng cấu trúc khóa sau:
{{
  "analysis_title": "tiêu đề đánh giá chuyên môn gắn với địa bàn & kỳ báo cáo",
  "risk_level": "Rất cao – Khẩn cấp | Cao – Cần can thiệp sớm | Trung bình – Theo dõi sát | Thấp – Giám sát thường quy",
  "urgency_level": "Khẩn cấp (trong 24–48 giờ) | Tăng cường (trong 3–5 ngày) | Theo dõi chủ động (hàng tuần) | Giám sát thường quy",
  "expert_summary": "kết luận chuyên gia súc tích (100–160 từ) nêu rõ mức độ nghiêm trọng, tốc độ biến động, ổ dịch, gánh nặng ca nặng và hướng xử lý cốt lõi",
  "transmission_analysis": "phân tích chuyên sâu về động lực lây truyền, tốc độ gia tăng ca, mật độ ca/ổ dịch, chỉ số véc-tơ (BI/HI/CI), týp virus và nhóm nguy cơ/địa bàn",
  "severity_and_capacity_assessment": "đánh giá tỷ lệ ca nặng/cảnh báo, CFR, nguy cơ chuyển độ sốc SXH và áp lực thu dung tuyến điều trị",
  "benchmark_comparison": "đối chiếu với dữ liệu nền 4 trụ cột TP.HCM (nếu được bật) hoặc nhận xét bối cảnh chuẩn",
  "red_flags": [
    "tín hiệu cảnh báo dịch tễ / lâm sàng nổi bật 1",
    "tín hiệu cảnh báo 2"
  ],
  "data_gaps": [
    "dữ liệu còn thiếu cần bổ sung để tăng độ chắc chắn 1",
    "dữ liệu còn thiếu 2"
  ],
  "action_plan": {{
    "immediate_24_48h": [
      "hành động khẩn 24–48h 1",
      "hành động khẩn 24–48h 2",
      "hành động khẩn 24–48h 3"
    ],
    "short_term_1_2_weeks": [
      "hành động ngắn hạn 1–2 tuần 1",
      "hành động ngắn hạn 1–2 tuần 2",
      "hành động ngắn hạn 1–2 tuần 3"
    ],
    "clinical_and_community_guidance": [
      "hướng dẫn lâm sàng / chuyển tuyến / theo dõi 1",
      "hướng dẫn truyền thông & cộng đồng 2",
      "hướng dẫn giám sát phòng ngừa 3"
    ]
  }},
  "search_corroboration": "tóm tắt đối chiếu từ Google Search (nếu có bật tra cứu, ngược lại để chuỗi rỗng)"
}}
"""

    model_name = GEMINI_MODEL or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    resp = None
    grounding_meta: Dict[str, Any] = {"queries": [], "sources": []}
    used_grounding = False

    try:
        from google.genai import types
        if use_search_engine:
            try:
                # Never combine GoogleSearch tool with response_mime_type="application/json"
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        tools=[types.Tool(google_search=types.GoogleSearch())],
                        temperature=0.2,
                        max_output_tokens=2500,
                    ),
                )
                used_grounding = True
                grounding_meta = _extract_grounding_metadata(resp)
            except Exception as err_ground:
                logger.warning(f"Gemini Google Search Grounding (Epi Expert) thất bại ({err_ground}), thử lại không tool.")
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.2,
                        max_output_tokens=2500,
                    ),
                )
        else:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=2500,
                ),
            )
    except Exception as err_api:
        logger.warning(f"Lỗi gọi Gemini API (Epi Expert): {err_api}. Kích hoạt fallback chuẩn hóa.")
        return baseline

    raw_text = (getattr(resp, "text", None) or "").strip()
    parsed = _extract_json_object(raw_text)

    result = dict(baseline)
    result["computed_indicators"] = indicators

    if isinstance(parsed, dict) and parsed:
        for str_key in (
            "analysis_title",
            "risk_level",
            "urgency_level",
            "expert_summary",
            "transmission_analysis",
            "severity_and_capacity_assessment",
            "benchmark_comparison",
            "search_corroboration",
        ):
            val = str(parsed.get(str_key) or "").strip()
            if val:
                result[str_key] = val

        for list_key in ("red_flags", "data_gaps"):
            items = parsed.get(list_key)
            if isinstance(items, list):
                cleaned = [str(x).strip() for x in items if str(x).strip()]
                if cleaned:
                    result[list_key] = cleaned[:6]

        raw_plan = parsed.get("action_plan")
        if isinstance(raw_plan, dict):
            merged_plan = dict(baseline["action_plan"])
            for p_key in ("immediate_24_48h", "short_term_1_2_weeks", "clinical_and_community_guidance"):
                p_list = raw_plan.get(p_key)
                if isinstance(p_list, list):
                    cleaned_p = [str(x).strip() for x in p_list if str(x).strip()]
                    if cleaned_p:
                        merged_plan[p_key] = cleaned_p[:5]
            result["action_plan"] = merged_plan
    elif raw_text:
        cleaned_prose = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", raw_text).strip()
        if cleaned_prose:
            result["expert_summary"] = cleaned_prose[:1800]

    has_grounding_hits = bool(used_grounding and (grounding_meta.get("queries") or grounding_meta.get("sources")))
    result["search_engine_used"] = has_grounding_hits
    result["search_queries"] = list(grounding_meta.get("queries") or []) if use_search_engine else []
    result["search_sources"] = list(grounding_meta.get("sources") or []) if use_search_engine else []
    if not use_search_engine:
        result["search_corroboration"] = ""

    result["success"] = True
    result["is_fallback"] = False
    result["source"] = (
        f"Google Gemini ({model_name}) + Google Search Grounding"
        if has_grounding_hits
        else f"Google Gemini ({model_name})"
    )
    result["timestamp"] = datetime.now().strftime("%d/%m/%Y %H:%M")
    return result


def format_epidemiological_report_markdown(result: Dict[str, Any]) -> str:
    """Chuyển đổi kết quả phân tích của Chuyên gia Dịch tễ AI thành báo cáo Markdown tải xuống."""
    if not isinstance(result, dict):
        return ""

    ind = result.get("computed_indicators") or {}
    growth = ind.get("growth_rate_pct")
    sev_rate = ind.get("severe_rate_pct")
    cfr = ind.get("cfr_pct")
    c_per_ob = ind.get("cases_per_outbreak")

    growth_str = f"{growth:+.1f}% ({int(ind.get('delta_cases') or 0):+d} ca)" if growth is not None else "Chưa có dữ liệu kỳ trước"
    sev_str = f"{int(ind.get('severe_cases') or 0):,} ca ({sev_rate:.2f}%)" if sev_rate is not None else f"{int(ind.get('severe_cases') or 0):,} ca"
    cfr_str = f"{int(ind.get('deaths') or 0):,} ca ({cfr:.3f}%)" if cfr is not None else f"{int(ind.get('deaths') or 0):,} ca"
    ob_str = f"{int(ind.get('active_outbreaks') or 0):,} ổ dịch" + (f" (~{c_per_ob:.1f} ca/ổ dịch)" if c_per_ob is not None else "")

    lines = [
        f"# {result.get('analysis_title') or 'Báo cáo Phân tích Chuyên gia Dịch tễ'}",
        "",
        f"- **Địa bàn:** {result.get('location', 'N/A')}",
        f"- **Kỳ báo cáo:** {result.get('period', 'N/A')}",
        f"- **Mức độ nguy cơ:** {result.get('risk_level', 'N/A')}",
        f"- **Mức độ ưu tiên ứng phó:** {result.get('urgency_level', 'N/A')}",
        f"- **Nguồn xử lý:** {result.get('source', 'N/A')} · **Thời điểm:** {result.get('timestamp', '')}",
        "",
        "## 1. Chỉ số Dịch tễ Học Tổng hợp",
        f"- **Số ca mắc kỳ báo cáo:** {int(ind.get('current_cases') or 0):,} ca (kỳ trước: {int(ind.get('previous_cases') or 0):,} ca · Biến động: {growth_str})",
        f"- **Số ca nặng / cảnh báo:** {sev_str}",
        f"- **Số ca tử vong / CFR:** {cfr_str}",
        f"- **Ổ dịch hoạt động:** {ob_str}",
    ]
    if ind.get("breteau_index") is not None:
        lines.append(f"- **Chỉ số Breteau (BI) ghi nhận:** {float(ind['breteau_index']):.1f}")

    lines.extend([
        "",
        "## 2. Kết luận Chuyên gia Dịch tễ",
        str(result.get("expert_summary") or ""),
        "",
        "## 3. Phân tích Chuyên sâu",
        "### Động lực lây truyền & Véc-tơ",
        str(result.get("transmission_analysis") or ""),
        "",
        "### Gánh nặng ca nặng & Năng lực thu dung",
        str(result.get("severity_and_capacity_assessment") or ""),
        "",
        "### Đối chiếu dữ liệu nền",
        str(result.get("benchmark_comparison") or ""),
        "",
        "## 4. Tín hiệu Cảnh báo Đỏ (Red Flags)",
    ])
    for rf in result.get("red_flags") or []:
        lines.append(f"- {rf}")

    lines.extend(["", "## 5. Khoảng trống Dữ liệu Cần Bổ sung"])
    for dg in result.get("data_gaps") or []:
        lines.append(f"- {dg}")

    plan = result.get("action_plan") or {}
    lines.extend(["", "## 6. Kế hoạch Ứng phó Khuyến nghị", "### Khẩn cấp trong 24–48 giờ"])
    for item in plan.get("immediate_24_48h") or []:
        lines.append(f"- {item}")

    lines.extend(["", "### Ngắn hạn 1–2 tuần"])
    for item in plan.get("short_term_1_2_weeks") or []:
        lines.append(f"- {item}")

    lines.extend(["", "### Lâm sàng & Hướng dẫn Cộng đồng"])
    for item in plan.get("clinical_and_community_guidance") or []:
        lines.append(f"- {item}")

    corrob = str(result.get("search_corroboration") or "").strip()
    sources = result.get("search_sources") or []
    if corrob or sources:
        lines.extend(["", "## 7. Đối chiếu Search Engine & Nguồn tham khảo"])
        if corrob:
            lines.append(corrob)
        for s in sources:
            url = str(s.get("url") or "").strip()
            title = str(s.get("title") or "Nguồn tham khảo").strip()
            pub = str(s.get("publisher") or "").strip()
            if _is_safe_http_url(url):
                lines.append(f"- [{title}]({url})" + (f" ({pub})" if pub else ""))

    lines.append("")
    return "\n".join(lines)
