import json
import sys
from datetime import datetime
import pandas as pd

# Set stdout to UTF-8
sys.stdout.reconfigure(encoding='utf-8')

from src import paths
from src.data_processor import load_and_process_new_data, merge_weather_features
from src.model import (
    train_model,
    predict_future,
    train_district_model,
    predict_future_districts,
)
from src.gis_mapper import (
    create_map_data,
    create_cluster_geojson,
    ensure_hcmc_districts_geojson,
    create_hcmc_district_map_data,
)

try:
    from src.mongo_data_service import mongo_data_service
except ImportError:
    mongo_data_service = None

try:
    from src import weather_service
except ImportError:
    weather_service = None

# Number of trailing months of history to feed predict_future so it can
# compute real lag_1/lag_2 features instead of falling back to 0.
LAG_MONTHS_NEEDED = 3


def _load_hcmc_weather_df() -> pd.DataFrame:
    if mongo_data_service:
        return mongo_data_service.load_dataset("weatherdata_hcmc_monthly", paths.WEATHERDATA_MONTHLY_CSV)
    if paths.WEATHERDATA_MONTHLY_CSV.exists():
        return pd.read_csv(paths.WEATHERDATA_MONTHLY_CSV)
    return pd.DataFrame()


def _sync_hcmc_2026_weather_if_needed() -> None:
    """Bổ sung thời tiết 2026 cho TP. Hồ Chí Minh nếu cache thiếu tháng 11 hoặc T10 bị hụt ngày."""
    weather_cache_path = paths.PROCESSED_DIR / "weather_cache.csv"
    if weather_service is None:
        return

    try:
        wc = mongo_data_service.load_dataset("weather_cache", weather_cache_path) if mongo_data_service else (
            pd.read_csv(weather_cache_path) if weather_cache_path.exists() else pd.DataFrame()
        )
    except Exception as exc:
        print(f"⚠️ Could not inspect weather_cache: {exc}")
        return

    if wc.empty or not {'province', 'year', 'month'}.issubset(wc.columns):
        return

    wc['province'] = wc['province'].astype(str).str.strip()
    wc.loc[wc['province'] == 'TP. Ho Chi Minh', 'province'] = 'TP. Hồ Chí Minh'

    hcm26 = wc[(wc['province'] == 'TP. Hồ Chí Minh') & (wc['year'] == 2026)]
    has_nov26 = not hcm26[hcm26['month'] == 11].empty
    oct26_row = hcm26[hcm26['month'] == 10]
    oct26_incomplete = (
        oct26_row.empty
        or float(oct26_row['precipitation_sum'].iloc[0] or 0.0) < 60.0
    )

    if has_nov26 and not oct26_incomplete:
        return

    print("🌦️ Syncing 2026 HCMC weather (missing T11/2026 or partial T10/2026)...")
    try:
        fresh_2026 = weather_service.fetch_province_weather(
            "TP. Hồ Chí Minh", start_year=2026, end_year=2026
        )
        if fresh_2026.empty:
            print("⚠️  2026 weather fetch returned empty; continuing with existing weather cache.")
            return

        fresh_2026 = fresh_2026.copy()
        fresh_2026['province'] = 'TP. Hồ Chí Minh'
        merged = pd.concat([wc, fresh_2026], ignore_index=True)
        merged = (
            merged.sort_values(['province', 'year', 'month'])
            .drop_duplicates(subset=['province', 'year', 'month'], keep='last')
            .reset_index(drop=True)
        )
        if mongo_data_service:
            mongo_data_service.save_dataset("weather_cache", merged, weather_cache_path)
        else:
            merged.to_csv(weather_cache_path, index=False)
        print(f"✅ Updated HCMC 2026 weather cache ({len(fresh_2026)} month rows).")
    except Exception as exc:
        print(f"⚠️  Could not sync 2026 weather ({exc}); continuing with existing cache.")


def _load_partial_months(new_data: pd.DataFrame) -> list:
    partial_months = new_data.attrs.get('partial_months', [])
    if partial_months:
        return list(partial_months)
    partial_path = paths.PROCESSED_DIR / "partial_months.json"
    if mongo_data_service and mongo_data_service.is_connected:
        loaded = mongo_data_service.load_json_document("partial_months", partial_path)
        if isinstance(loaded, list):
            return loaded
    if partial_path.exists():
        try:
            loaded = json.loads(partial_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                return loaded
        except Exception:
            pass
    return []


def _save_df(dataset_key: str, df: pd.DataFrame, local_path) -> None:
    if mongo_data_service:
        mongo_data_service.save_dataset(dataset_key, df, local_path)
    else:
        df.to_csv(local_path, index=False)


def _load_combined_weather_data() -> pd.DataFrame:
    """Nạp dữ liệu thời tiết từ weather_cache và bổ sung trạm HCMC (weatherdata_hcmc_monthly)."""
    frames = []
    weather_cache_path = paths.PROCESSED_DIR / "weather_cache.csv"
    try:
        wc = mongo_data_service.load_dataset("weather_cache", weather_cache_path) if mongo_data_service else (
            pd.read_csv(weather_cache_path) if weather_cache_path.exists() else pd.DataFrame()
        )
        if not wc.empty:
            frames.append(wc)
    except Exception as exc:
        print(f"⚠️ Could not read weather_cache: {exc}")

    try:
        wm = _load_hcmc_weather_df()
        if not wm.empty:
            keep_cols = [
                c for c in ['province', 'year', 'month', 'precipitation_sum', 'temp_mean', 'humidity_mean', 'pm25_mean']
                if c in wm.columns
            ]
            frames.append(wm[keep_cols])
    except Exception as exc:
        print(f"⚠️ Could not read weatherdata_hcmc_monthly: {exc}")

    if not frames:
        return pd.DataFrame()

    combined = pd.concat(frames, ignore_index=True)
    if 'province' in combined.columns:
        combined['province'] = combined['province'].astype(str).str.strip()
        combined.loc[combined['province'] == 'TP. Ho Chi Minh', 'province'] = 'TP. Hồ Chí Minh'
    if {'province', 'year', 'month'}.issubset(combined.columns):
        combined = (
            combined.sort_values(['province', 'year', 'month'])
            .drop_duplicates(subset=['province', 'year', 'month'], keep='last')
            .reset_index(drop=True)
        )
    return combined


def main():
    print("🚀 Starting Dengue Outbreak Processing Pipeline...")

    raw_source = paths.RAW_DATA_DIR if paths.RAW_DATA_DIR.exists() and any(paths.RAW_DATA_DIR.glob("*.xlsx")) else paths.RAW_DATA_FILE
    if not raw_source.exists():
        print(f"❌ Raw data {raw_source} not found. Please place the patient data there.")
        return

    print(f"\n--- 1. Processing Data from {raw_source} ---")
    new_data = load_and_process_new_data(raw_source, paths.POP_DATA_FILE)

    if new_data.empty:
        print("❌ No data processed.")
        return

    print(f"✅ Processed {len(new_data)} aggregated records.")

    # Sync 2026 HCMC weather before merging features
    _sync_hcmc_2026_weather_if_needed()

    # Merge monthly weather lag features (rain_lag_1, temp_lag_1, humidity_lag_1)
    weather_cache_df = _load_combined_weather_data()
    if not weather_cache_df.empty:
        new_data = merge_weather_features(new_data, weather_cache_df)
    else:
        print("⚠️  No weather cache found; province model will use base features.")

    partial_months = _load_partial_months(new_data)
    if partial_months:
        print(f"ℹ️  Detected partial trailing month(s): {partial_months}")

    # Save to MongoDB (and processed folder only if configured/offline)
    _save_df("historical", new_data, paths.HISTORICAL_CSV)
    _save_df("historical_weather", new_data, paths.PROCESSED_DIR / "historical_weather.csv")

    # 2. Train Model and Predict (Province Level - 34 Provinces)
    print("\n--- 2. Training Predictive Model (Province Level) ---")
    model_bundle = train_model(
        new_data,
        exclude_partial_months=partial_months,
        use_log_target=True,
    )

    map_df = new_data
    if model_bundle:
        print("\n--- 3. Generating 2027 Province Predictions (via bridge month) ---")

        latest_year = int(new_data['year'].max())
        latest_year_df = new_data[new_data['year'] == latest_year]
        active_provs = sorted(latest_year_df['province'].unique())
        latest_month = int(latest_year_df['month'].max())
        months_to_end_of_year = max(0, 12 - latest_month)
        target_year = latest_year + 1
        n_steps = months_to_end_of_year + 3

        recent_frames = [
            new_data[new_data['province'] == prov].sort_values('date').tail(LAG_MONTHS_NEEDED)
            for prov in active_provs
        ]
        recent_history = pd.concat(recent_frames, ignore_index=True) if recent_frames else new_data.copy()

        predictions_all = predict_future(
            model_bundle,
            recent_history,
            n_months=n_steps,
            weather_df=weather_cache_df,
            partial_month_overrides=partial_months,
        )

        bridge_preds = predictions_all[predictions_all['year'] == latest_year].copy()
        target_preds = predictions_all[
            (predictions_all['year'] == target_year) & (predictions_all['month'].isin([1, 2, 3]))
        ].copy()
        if target_preds.empty:
            target_preds = predictions_all.copy()

        target_preds = target_preds.sort_values(['province', 'year', 'month']).reset_index(drop=True)
        target_preds['step'] = target_preds.groupby('province').cumcount() + 1

        out_cols = [c for c in ['province', 'year', 'month', 'step', 'month_label', 'predicted_cases'] if c in target_preds.columns]
        predictions_out = target_preds[out_cols].copy()
        predictions_path = paths.PREDICTIONS_CSV
        _save_df("latest_predictions", predictions_out, predictions_path)
        print(f"✅ Province predictions saved to {predictions_path} ({len(predictions_out)} rows)")

        latest_date = new_data['date'].max()
        latest_data_subset = new_data[new_data['date'] == latest_date]
        step1_preds = predictions_out[predictions_out['step'] == 1] if 'step' in predictions_out.columns else predictions_out
        map_df = pd.merge(
            latest_data_subset,
            step1_preds[['province', 'predicted_cases']],
            on='province',
            how='left'
        )

        summary_payload = {
            "updated_at": datetime.now().isoformat(),
            "source_2026_file": "data/raw/sxh2026.xlsx" if (paths.RAW_DATA_DIR / "sxh2026.xlsx").exists() else None,
            "total_cases_2026": int(new_data[new_data['year'] == 2026]['cases'].sum()),
            "partial_months": partial_months,
            "bridge_predictions": [
                {
                    "province": str(r['province']),
                    "year": int(r['year']),
                    "month": int(r['month']),
                    "month_label": str(r['month_label']),
                    "predicted_cases": round(float(r['predicted_cases']), 2),
                }
                for _, r in bridge_preds.iterrows()
            ],
            "target_predictions_2027": [
                {
                    "province": str(r['province']),
                    "year": int(r['year']),
                    "month": int(r['month']),
                    "step": int(r['step']),
                    "month_label": str(r['month_label']),
                    "predicted_cases": round(float(r['predicted_cases']), 2),
                }
                for _, r in predictions_out.iterrows()
            ],
            "province_model_metrics": model_bundle.get('metrics', {}),
        }
        summary_path = paths.PROCESSED_DIR / "forecast_2027_summary.json"
        if mongo_data_service and mongo_data_service.is_connected:
            mongo_data_service.save_json_document("forecast_2027_summary", summary_payload, summary_path)
            print("✅ 2027 forecast summary saved to MongoDB")
        else:
            paths.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
            summary_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"✅ 2027 forecast summary saved to {summary_path}")
    else:
        print("⚠️  Skipping province predictions - not enough historical data to train a model yet.")

    # 3.5. HCMC District-Level XGBoost Model & Predictions
    print("\n--- 3.5. Training & Predicting HCMC District Model ---")
    dist_df = mongo_data_service.load_dataset("district_breakdown", paths.DISTRICT_CSV) if mongo_data_service else (
        pd.read_csv(paths.DISTRICT_CSV) if paths.DISTRICT_CSV.exists() else pd.DataFrame()
    )
    dist_predictions = pd.DataFrame()
    if not dist_df.empty:
        hcmc_weather_df = None
        if not weather_cache_df.empty and 'province' in weather_cache_df.columns:
            hcmc_w = weather_cache_df[weather_cache_df['province'].astype(str).str.contains('Hồ Chí Minh', case=False, na=False)]
            hcmc_weather_df = hcmc_w if not hcmc_w.empty else None
        else:
            wm_fallback = _load_hcmc_weather_df()
            hcmc_weather_df = wm_fallback if not wm_fallback.empty else None

        dist_bundle = train_district_model(dist_df, weather_df=hcmc_weather_df)
        if dist_bundle:
            dist_predictions = predict_future_districts(dist_bundle, dist_df, weather_df=hcmc_weather_df, n_months=3)
            if not dist_predictions.empty:
                _save_df("hcmc_district_predictions", dist_predictions, paths.DISTRICT_PREDICTIONS_CSV)
                print(f"✅ HCMC district predictions saved ({len(dist_predictions)} rows)")
        else:
            print("⚠️  Skipping HCMC district predictions - insufficient district data.")
    else:
        print("⚠️  District data not found; skipping HCMC district model.")

    # 4. GIS Mapping (Province + HCMC Districts + Epidemic Clusters)
    print("\n--- 4. Creating GIS GeoJSON Layers ---")
    create_map_data(map_df)
    ensure_hcmc_districts_geojson()
    if not dist_df.empty:
        create_hcmc_district_map_data(dist_df, predictions_df=dist_predictions)
    clusters_df = mongo_data_service.load_dataset("epidemic_clusters", paths.EPIDEMIC_CLUSTERS_CSV) if mongo_data_service else (
        pd.read_csv(paths.EPIDEMIC_CLUSTERS_CSV) if paths.EPIDEMIC_CLUSTERS_CSV.exists() else pd.DataFrame()
    )
    if not clusters_df.empty:
        create_cluster_geojson(clusters_df)

    # 5. Summary of Saved Model Metrics & Artifacts
    print("\n--- 5. Model Metrics & Pipeline Summary ---")
    metrics_summary_path = paths.MODELS_DIR / "xgboost_metrics_summary.json"
    if metrics_summary_path.exists():
        print(f"✅ XGBoost metrics summary saved to {metrics_summary_path}")
    else:
        print("ℹ️ Metrics summary JSON will be created once model evaluation completes.")

    print("\n🎉 Pipeline Complete! To run the dashboard, use:")
    print("streamlit run src/dashboard.py")



if __name__ == "__main__":
    main()