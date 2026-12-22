"""
Central path configuration.

Previously, main.py used root-relative paths ('data/raw/...') while
gis_mapper.py, model.py, and dashboard.py used paths relative to being
run from inside src/ ('../data/...'). That only works if every script is
launched from exactly the right working directory. Anchoring everything
to this file's location removes that fragility - it doesn't matter where
you run `python main.py` or `streamlit run src/dashboard.py` from anymore.
"""
from pathlib import Path

# src/paths.py -> project root is one level up
PROJECT_ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = PROJECT_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
RAW_DATA_FILE = RAW_DATA_DIR / "historical_patients.xlsx"
HCMC_OFFICIAL_CASES_XLSX = RAW_DATA_DIR / "sot_xuat_huyet_tphcm_tuan_thang_gop_2023_2026.xlsx"
POP_DATA_FILE = DATA_DIR / "population" / "vnm_admpop_adm1_2024.csv"
BOUNDARY_FILE = DATA_DIR / "population" / "vietnam_34_provinces_2025.geojson"
HCMC_BOUNDARY_FILE = DATA_DIR / "population" / "hcmc_districts.geojson"
HCMC_WARDS_BOUNDARY_FILE = DATA_DIR / "population" / "hcmc_wards.geojson"
PROCESSED_DIR = DATA_DIR / "processed"
HISTORICAL_CSV = PROCESSED_DIR / "historical.csv"
DISTRICT_CSV = PROCESSED_DIR / "district_breakdown.csv"
WARD_CSV = PROCESSED_DIR / "ward_breakdown.csv"
STREET_HOTSPOTS_CSV = PROCESSED_DIR / "street_hotspots.csv"
EPIDEMIC_CLUSTERS_CSV = PROCESSED_DIR / "epidemic_clusters.csv"
HCMC_HOTSPOTS_CSV = PROCESSED_DIR / "hcmc_hotspots.csv"
PREDICTIONS_CSV = PROCESSED_DIR / "latest_predictions.csv"
DISTRICT_PREDICTIONS_CSV = PROCESSED_DIR / "hcmc_district_predictions.csv"
HCMC_EXPERIMENT_V2_SUMMARY_JSON = PROCESSED_DIR / "hcmc_experiment_v2_summary.json"
AI_NOTEBOOK_SEARCH_CACHE_FILE = PROCESSED_DIR / "ai_notebook_search_eval_cache.json"
CLUSTER_ACTIONS_FILE = PROCESSED_DIR / "cluster_actions.json"
HCDC_ACCOUNTS_FILE = PROCESSED_DIR / "hcdc_accounts.json"
HCDC_EPIDEMIC_UPDATES_FILE = PROCESSED_DIR / "hcdc_epidemic_updates.json"
HCMC_OFFICIAL_OVERLAY_FILE = PROCESSED_DIR / "hcmc_official_cases_overlay.json"
VECTOR_STORE_FILE = PROCESSED_DIR / "vector_store.json"
WEATHERDATA_DIR = DATA_DIR / "weatherdata"
WEATHERDATA_PROCESSED_DIR = WEATHERDATA_DIR / "processed"
WEATHERDATA_CLEANED_CSV = WEATHERDATA_PROCESSED_DIR / "cleaned_final.csv"
WEATHERDATA_RAW_METEO_CSV = WEATHERDATA_DIR / "raw" / "raw_openmeteo.csv"
WEATHERDATA_MONTHLY_CSV = PROCESSED_DIR / "weatherdata_hcmc_monthly.csv"

GIS_DIR = DATA_DIR / "gis"
HCMC_FLOOD_ZONES_GEOJSON = GIS_DIR / "hcmc_flood_zones.geojson"
HCMC_STATION_RAIN_CSV = PROCESSED_DIR / "hcmc_station_rain_multisource.csv"
VN_RAIN_MULTISOURCE_CSV = PROCESSED_DIR / "vietnam_rain_multisource.csv"


MODELS_DIR = PROJECT_ROOT / "models"
MODEL_FILE = MODELS_DIR / "dengue_xgboost.pkl"
DISTRICT_MODEL_FILE = MODELS_DIR / "dengue_xgboost_hcmc_districts.pkl"

OUTPUTS_DIR = PROJECT_ROOT / "outputs" / "maps"
MAP_OUTPUT_FILE = OUTPUTS_DIR / "dengue_risk_map.geojson"
HCMC_MAP_OUTPUT_FILE = OUTPUTS_DIR / "hcmc_districts_risk.geojson"
EPIDEMIC_CLUSTERS_GEOJSON = OUTPUTS_DIR / "epidemic_clusters.geojson"

SRC_DIR = PROJECT_ROOT / "src"
NOTEBOOKS_DIR = PROJECT_ROOT / "notebooks"
DENGUE_EXPERIMENT_NOTEBOOK = NOTEBOOKS_DIR / "hcmc_dengue_forecasting_benchmark.ipynb"
# Alias tương thích ngược
XGBOOST_EXPERIMENT_NOTEBOOK = DENGUE_EXPERIMENT_NOTEBOOK
CHATBOT_DIR = SRC_DIR / "chatbot"
KNOWLEDGE_BASE_DIR = CHATBOT_DIR / "knowledge_base"
CHAT_LOGS_DIR = PROJECT_ROOT / "outputs" / "logs"