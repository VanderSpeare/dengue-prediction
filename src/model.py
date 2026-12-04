import json
import logging
import unicodedata
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import xgboost as xgb

def mean_squared_error(y_true, y_pred):
    y_true = np.asarray(y_true)
    y_pred = np.asarray(y_pred)
    return float(np.mean((y_true - y_pred) ** 2))

def mean_absolute_error(y_true, y_pred):
    y_true = np.asarray(y_true)
    y_pred = np.asarray(y_pred)
    return float(np.mean(np.abs(y_true - y_pred)))

try:
    from . import paths
except ImportError:
    import paths

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

# Base features (always used)
FEATURES_BASE = ['year', 'month', 'population', 'cases_lag_1', 'cases_lag_2',
                 'month_sin', 'month_cos', 'province']

# Weather features (used only when data contains these columns)
FEATURES_WEATHER = ['rain_lag_1', 'temp_lag_1', 'humidity_lag_1']
FEATURES_WEATHER_EXTENDED = [
    'rain_lag_1', 'rain_lag_2',
    'temp_lag_1', 'temp_lag_2',
    'humidity_lag_1', 'humidity_lag_2',
    'temp_humidity_interaction', 'pm25_lag_1'
]

# Legacy alias — used by older code that references FEATURES directly
FEATURES = FEATURES_BASE


def _strip_vn(text: str) -> str:
    s = str(text or "").replace('đ', 'd').replace('Đ', 'D')
    return ''.join(
        c for c in unicodedata.normalize('NFD', s)
        if unicodedata.category(c) != 'Mn'
    ).lower().strip()


def _save_metrics_summary(section_key: str, metrics: dict, summary_path: Path) -> None:
    """Lưu hoặc cập nhật báo cáo chỉ số thực nghiệm XGBoost ra file JSON."""
    if not metrics:
        return
    try:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        existing = {}
        if summary_path.exists():
            try:
                loaded = json.loads(summary_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        existing[section_key] = metrics
        existing["updated_at"] = datetime.now().isoformat()
        summary_path.write_text(
            json.dumps(existing, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info(f"Metrics summary updated at {summary_path} [{section_key}]")
    except Exception as exc:
        logger.warning(f"Could not save metrics summary to {summary_path}: {exc}")


def _compute_province_climatology(data: pd.DataFrame) -> dict:
    """
    Tính trung bình khí hậu theo (tỉnh, tháng thời tiết) từ các cột lag_1 trong dữ liệu huấn luyện.
    Lưu ý: lag_1 tại tháng m phản ánh thời tiết của tháng prev_m = 12 if m == 1 else m - 1.
    """
    if data.empty or 'province' not in data.columns or 'month' not in data.columns:
        return {}
    w_cols = [c for c in FEATURES_WEATHER if c in data.columns]
    if not w_cols:
        return {}

    df_tmp = data[['province', 'month'] + w_cols].copy()
    df_tmp['prov_str'] = df_tmp['province'].astype(str)
    df_tmp['weather_month'] = df_tmp['month'].astype(int).apply(lambda m: 12 if m == 1 else m - 1)
    has_any = (df_tmp[w_cols] != 0).any(axis=1)
    df_valid = df_tmp[has_any]
    if df_valid.empty:
        return {}

    clim = {}
    grouped = df_valid.groupby(['prov_str', 'weather_month'], as_index=False)[w_cols].mean()
    for _, row in grouped.iterrows():
        key = (str(row['prov_str']), int(row['weather_month']))
        clim[key] = {c: float(row[c]) for c in w_cols if pd.notna(row[c])}
    return clim


def _build_weather_lookup(weather_df: pd.DataFrame) -> dict:
    """Chuẩn bị bảng tra cứu thời tiết theo (prov_key, year, month) và trung bình tháng lịch sử."""
    empty_res = {'exact': {}, 'monthly': {}, 'overall': {}}
    if weather_df is None or weather_df.empty:
        return empty_res

    w = weather_df.copy()
    if 'province' not in w.columns or 'year' not in w.columns or 'month' not in w.columns:
        return empty_res

    w['_prov_key'] = w['province'].apply(_strip_vn)
    w['year'] = pd.to_numeric(w['year'], errors='coerce')
    w['month'] = pd.to_numeric(w['month'], errors='coerce')
    w = w.dropna(subset=['year', 'month']).copy()
    w['year'] = w['year'].astype(int)
    w['month'] = w['month'].astype(int)

    val_cols = [c for c in ('precipitation_sum', 'temp_mean', 'humidity_mean', 'pm25_mean') if c in w.columns]
    if not val_cols:
        return empty_res

    w = w.sort_values(['_prov_key', 'year', 'month']).drop_duplicates(
        subset=['_prov_key', 'year', 'month'], keep='last'
    )

    exact = {}
    for _, row in w.iterrows():
        key = (row['_prov_key'], int(row['year']), int(row['month']))
        exact[key] = {c: float(row[c]) for c in val_cols if pd.notna(row[c])}

    monthly = {}
    m_grp = w.groupby(['_prov_key', 'month'], as_index=False)[val_cols].mean()
    for _, row in m_grp.iterrows():
        key = (row['_prov_key'], int(row['month']))
        monthly[key] = {c: float(row[c]) for c in val_cols if pd.notna(row[c])}

    overall = {}
    o_grp = w.groupby(['_prov_key'], as_index=False)[val_cols].mean()
    for _, row in o_grp.iterrows():
        overall[row['_prov_key']] = {c: float(row[c]) for c in val_cols if pd.notna(row[c])}

    return {'exact': exact, 'monthly': monthly, 'overall': overall}


def _get_active_features(df: pd.DataFrame) -> list:
    """
    Tự động phát hiện feature set phù hợp với DataFrame.
    Nếu weather columns mở rộng có mặt và không toàn 0 → dùng FEATURES_BASE + các cột weather có dữ liệu.
    Ngược lại nếu weather cơ bản có mặt → dùng FEATURES_BASE + FEATURES_WEATHER.
    Ngược lại → chỉ dùng FEATURES_BASE (backward compatible).
    """
    ext_present = [col for col in FEATURES_WEATHER_EXTENDED if col in df.columns and (df[col] != 0).any()]
    if len(ext_present) > len(FEATURES_WEATHER):
        logger.info(f"Extended weather features detected ({len(ext_present)}): {ext_present}")
        return FEATURES_BASE + ext_present

    has_weather = all(col in df.columns for col in FEATURES_WEATHER)
    if has_weather:
        non_zero = sum((df[col] != 0).any() for col in FEATURES_WEATHER)
        if non_zero > 0:
            logger.info(f"Weather features detected ({non_zero}/{len(FEATURES_WEATHER)} non-zero). Using extended feature set.")
            return FEATURES_BASE + FEATURES_WEATHER
    return FEATURES_BASE


def prepare_features(historical_data, province_categories=None):
    """
    Adds temporal + lag features. Automatically includes weather lag features
    if they are present in the data (rain_lag_1, temp_lag_1, humidity_lag_1).

    province_categories: if provided, 'province' is cast to a category dtype
    with exactly these categories (so train-time and predict-time encodings
    always match, even if a given batch doesn't contain every province).
    """
    df = historical_data.copy()
    df = df.sort_values(by=['province', 'date'])

    # Create temporal features
    df['month_sin'] = np.sin(2 * np.pi * df['month'] / 12)
    df['month_cos'] = np.cos(2 * np.pi * df['month'] / 12)

    # Create lag features (previous month's cases)
    df['cases_lag_1'] = df.groupby('province')['cases'].shift(1)
    df['cases_lag_2'] = df.groupby('province')['cases'].shift(2)
    df[['cases_lag_1', 'cases_lag_2']] = df[['cases_lag_1', 'cases_lag_2']].fillna(0)

    # Ensure weather cols exist (fill with 0 if not present — backward compat)
    for w_col in FEATURES_WEATHER:
        if w_col not in df.columns:
            df[w_col] = 0.0

    if province_categories is not None:
        df['province'] = pd.Categorical(df['province'], categories=province_categories)
    else:
        df['province'] = df['province'].astype('category')

    return df



def train_model(
    historical_data,
    model_path=None,
    test_months=3,
    exclude_partial_months=None,
    use_log_target=True,
):
    """
    Trains an XGBoost regressor to predict monthly dengue cases per province.
    Automatically uses weather features (rain_lag_1, temp_lag_1, humidity_lag_1)
    if they are present and non-zero in historical_data.

    test_months: number of most-recent months held out as a time-based test set.
    exclude_partial_months: optional list of partial month dicts/tuples to exclude from training y.
    use_log_target: if True, train on log1p(cases) so seasonal effects scale multiplicatively.
    """
    if model_path is None:
        model_path = paths.MODEL_FILE

    logger.info("Preparing features for model training...")
    province_categories = sorted(historical_data['province'].unique())

    train_source = historical_data.copy()
    excluded_partial = []
    if exclude_partial_months:
        partial_keys = set()
        for item in exclude_partial_months:
            if isinstance(item, dict) and {'province', 'year', 'month'}.issubset(item.keys()):
                partial_keys.add((str(item['province']).strip(), int(item['year']), int(item['month'])))
            elif isinstance(item, (tuple, list)) and len(item) >= 3:
                partial_keys.add((str(item[0]).strip(), int(item[1]), int(item[2])))
        if partial_keys and {'province', 'year', 'month'}.issubset(train_source.columns):
            mask_partial = train_source.apply(
                lambda r: (str(r['province']).strip(), int(r['year']), int(r['month'])) in partial_keys,
                axis=1,
            )
            if mask_partial.any() and int((~mask_partial).sum()) >= 10:
                excluded_partial = [f"{p} {int(m):02d}/{int(y)}" for p, y, m in sorted(partial_keys)]
                logger.info(f"Excluding {int(mask_partial.sum())} partial month row(s) from training: {excluded_partial}")
                train_source = train_source[~mask_partial].copy()

    data = prepare_features(train_source, province_categories=province_categories)

    if len(data) < 10:
        logger.warning("Not enough data to train a meaningful model yet. Need at least 10 records.")
        return None

    # Auto-detect which features to use based on available data
    active_features = _get_active_features(data)
    logger.info(f"Active features ({len(active_features)}): {active_features}")

    unique_dates = sorted(data['date'].unique())
    if len(unique_dates) <= test_months:
        logger.warning(
            f"Only {len(unique_dates)} distinct months available; falling back to a random split "
            f"since a time-based holdout of {test_months} months isn't possible yet."
        )
        train_data = data.sample(frac=0.8, random_state=42)
        test_data = data.drop(train_data.index)
    else:
        cutoff_date = unique_dates[-test_months]
        train_data = data[data['date'] < cutoff_date]
        test_data = data[data['date'] >= cutoff_date]

    target_transform = 'log1p' if use_log_target else 'identity'
    X_train, y_train = train_data[active_features], train_data['cases']
    X_test, y_test = test_data[active_features], test_data['cases']
    y_train_fit = np.log1p(np.clip(y_train, a_min=0, a_max=None)) if use_log_target else y_train

    logger.info(f"Training XGBoost Booster on {len(X_train)} rows, testing on {len(X_test)} rows (target={target_transform})...")
    params = {
        'objective': 'reg:squarederror',
        'learning_rate': 0.05,
        'max_depth': 4,
        'subsample': 0.8,
        'colsample_bytree': 0.8,
        'seed': 42
    }

    dtrain = xgb.DMatrix(X_train, label=y_train_fit, enable_categorical=True)
    dtest = xgb.DMatrix(X_test, label=y_test, enable_categorical=True) if len(X_test) > 0 else None

    eval_model = xgb.train(params, dtrain, num_boost_round=200)

    # Refit final production model on 100% of complete months so peak months remain in training memory
    X_all, y_all = data[active_features], data['cases']
    y_all_fit = np.log1p(np.clip(y_all, a_min=0, a_max=None)) if use_log_target else y_all
    dall = xgb.DMatrix(X_all, label=y_all_fit, enable_categorical=True)
    model = xgb.train(params, dall, num_boost_round=200)
    logger.info(f"Refitted final production XGBoost Booster on all {len(X_all)} complete rows.")

    metrics = {}
    if dtest is not None:
        raw_preds = eval_model.predict(dtest)
        preds = np.expm1(raw_preds) if use_log_target else raw_preds
        preds = np.clip(preds, a_min=0, a_max=None)
        rmse = float(np.sqrt(mean_squared_error(y_test, preds)))
        mae = float(mean_absolute_error(y_test, preds))

        baseline_rmse = rmse
        baseline_mae = mae
        rmse_improvement_pct = 0.0
        if len(active_features) > len(FEATURES_BASE) and len(X_train) > 0:
            dtrain_base = xgb.DMatrix(train_data[FEATURES_BASE], label=y_train_fit, enable_categorical=True)
            dtest_base = xgb.DMatrix(test_data[FEATURES_BASE], label=y_test, enable_categorical=True)
            base_model = xgb.train(params, dtrain_base, num_boost_round=200)
            raw_base_preds = base_model.predict(dtest_base)
            base_preds = np.expm1(raw_base_preds) if use_log_target else raw_base_preds
            base_preds = np.clip(base_preds, a_min=0, a_max=None)
            baseline_rmse = float(np.sqrt(mean_squared_error(y_test, base_preds)))
            baseline_mae = float(mean_absolute_error(y_test, base_preds))
            if baseline_rmse > 0:
                rmse_improvement_pct = round((baseline_rmse - rmse) / baseline_rmse * 100.0, 2)

        feature_importance = {
            k: round(float(v), 4)
            for k, v in model.get_score(importance_type='gain').items()
        }
        metrics = {
            'rmse': round(rmse, 4),
            'mae': round(mae, 4),
            'baseline_rmse': round(baseline_rmse, 4),
            'baseline_mae': round(baseline_mae, 4),
            'rmse_improvement_pct': rmse_improvement_pct,
            'n_train': int(len(X_train)),
            'n_test': int(len(X_test)),
            'n_all_refit': int(len(X_all)),
            'n_features': int(len(active_features)),
            'active_features': list(active_features),
            'target_transform': target_transform,
            'excluded_partial_months': excluded_partial,
            'train_date_max': str(pd.to_datetime(data['date'].max()).strftime('%Y-%m-%d')) if not data.empty else None,
            'feature_importance_gain': feature_importance,
        }
        logger.info(
            f"Model Evaluation (time-based holdout) - RMSE: {rmse:.2f} (Baseline: {baseline_rmse:.2f}, "
            f"Δ={rmse_improvement_pct:+.2f}%), MAE: {mae:.2f}"
        )

    climatology = _compute_province_climatology(data)

    # Save model bundled with province categories, active features, metrics, climatology, and transform
    model_path = Path(model_path)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    bundle = {
        'model': model,
        'province_categories': province_categories,
        'active_features': active_features,    # store which features were used
        'metrics': metrics,
        'climatology': climatology,
        'target_transform': target_transform,
    }
    joblib.dump(bundle, model_path)
    logger.info(f"Model saved to {model_path}")
    if metrics:
        _save_metrics_summary("province_model", metrics, model_path.parent / "xgboost_metrics_summary.json")

    return bundle



def predict_future(model_bundle, recent_history, n_months=3, weather_df=None, partial_month_overrides=None):
    """
    Predict future cases per province for the next `n_months` (default 3 months).

    IMPORTANT: `recent_history` must contain at least the last 3 months of
    data per province so that cases_lag_1/cases_lag_2 are computed from real history.

    If `weather_df` is provided (or climatology was stored in `model_bundle`),
    weather lag features are rolled forward per forecast month using observed
    weather for (prev_year, prev_month) or historical monthly climatological mean.

    partial_month_overrides: optional dict {(province, year, month): cases} or list of
    partial month dicts with 'prorated_cases' to normalize incomplete trailing months as lag inputs.
    """
    model = model_bundle['model']
    province_categories = model_bundle['province_categories']
    # Use the feature set the model was actually trained with
    active_features = model_bundle.get('active_features', FEATURES_BASE)
    bundle_climatology = model_bundle.get('climatology', {})
    target_transform = model_bundle.get('target_transform', 'identity')
    weather_lookup = _build_weather_lookup(weather_df)

    hist_for_fc = recent_history.copy()
    if partial_month_overrides and not hist_for_fc.empty and {'province', 'year', 'month', 'cases'}.issubset(hist_for_fc.columns):
        override_map = {}
        if isinstance(partial_month_overrides, dict):
            for k, v in partial_month_overrides.items():
                if isinstance(k, (tuple, list)) and len(k) >= 3:
                    override_map[(str(k[0]).strip(), int(k[1]), int(k[2]))] = float(v)
        elif isinstance(partial_month_overrides, list):
            for item in partial_month_overrides:
                if isinstance(item, dict) and 'prorated_cases' in item and {'province', 'year', 'month'}.issubset(item.keys()):
                    override_map[(str(item['province']).strip(), int(item['year']), int(item['month']))] = float(item['prorated_cases'])
        if override_map:
            for idx in hist_for_fc.index:
                key = (
                    str(hist_for_fc.at[idx, 'province']).strip(),
                    int(hist_for_fc.at[idx, 'year']),
                    int(hist_for_fc.at[idx, 'month']),
                )
                if key in override_map:
                    hist_for_fc.at[idx, 'cases'] = override_map[key]
                    logger.info(f"Applied partial-month lag override for {key}: {override_map[key]:.0f} cases")

    prepared = prepare_features(hist_for_fc, province_categories=province_categories)
    if not bundle_climatology:
        bundle_climatology = _compute_province_climatology(prepared)

    # Keep only the latest month per province as baseline
    latest_idx = prepared.groupby('province', observed=True)['date'].idxmax()
    baseline = prepared.loc[latest_idx].copy()

    all_steps = []
    current_state = baseline.copy()

    lag1_pairs = (
        ('rain_lag_1', 'precipitation_sum'),
        ('temp_lag_1', 'temp_mean'),
        ('humidity_lag_1', 'humidity_mean'),
        ('pm25_lag_1', 'pm25_mean'),
    )
    lag2_pairs = (
        ('rain_lag_2', 'rain_lag_1'),
        ('temp_lag_2', 'temp_lag_1'),
        ('humidity_lag_2', 'humidity_lag_1'),
    )

    for step in range(1, n_months + 1):
        pred_data = current_state.copy()
        pred_data['step'] = step

        # Roll forward one month
        next_month = current_state['month'] + 1
        next_year = current_state['year'].copy()
        # Handle wrap around
        wrapped = next_month > 12
        next_year[wrapped] = next_year[wrapped] + 1
        next_month[wrapped] = 1

        pred_data['month'] = next_month
        pred_data['year'] = next_year

        # Recompute sin/cos for the forecast month
        pred_data['month_sin'] = np.sin(2 * np.pi * pred_data['month'] / 12)
        pred_data['month_cos'] = np.cos(2 * np.pi * pred_data['month'] / 12)

        # Shift case lags:
        if step == 1:
            pred_data['cases_lag_2'] = baseline['cases_lag_1'].values
            pred_data['cases_lag_1'] = baseline['cases'].values
        else:
            pred_data['cases_lag_2'] = current_state['cases_lag_1'].values
            pred_data['cases_lag_1'] = current_state['predicted_cases'].values

        # Shift lag_1 -> lag_2 if extended lag_2 features exist
        src_df_for_lag2 = baseline if step == 1 else current_state
        for lag2_col, lag1_col in lag2_pairs:
            if lag2_col in pred_data.columns and lag1_col in src_df_for_lag2.columns:
                pred_data[lag2_col] = src_df_for_lag2[lag1_col].values

        # Resolve weather lag_1 from (prev_y, prev_m) or monthly climatology
        for row_idx in pred_data.index:
            prov_name = str(pred_data.at[row_idx, 'province'])
            prov_key = _strip_vn(prov_name)
            tgt_m = int(pred_data.at[row_idx, 'month'])
            tgt_y = int(pred_data.at[row_idx, 'year'])
            prev_m = 12 if tgt_m == 1 else tgt_m - 1
            prev_y = tgt_y - 1 if tgt_m == 1 else tgt_y

            exact_vals = weather_lookup['exact'].get((prov_key, prev_y, prev_m), {})
            monthly_vals = weather_lookup['monthly'].get((prov_key, prev_m), {})
            clim_vals = bundle_climatology.get((prov_name, prev_m), {})
            overall_vals = weather_lookup['overall'].get(prov_key, {})

            for lag_col, src_col in lag1_pairs:
                if lag_col not in pred_data.columns and lag_col not in active_features:
                    continue
                resolved = exact_vals.get(src_col)
                if resolved is None:
                    resolved = monthly_vals.get(src_col)
                if resolved is None:
                    resolved = clim_vals.get(lag_col)
                if resolved is None:
                    resolved = overall_vals.get(src_col)
                if resolved is not None:
                    pred_data.at[row_idx, lag_col] = float(resolved)

        if 'temp_humidity_interaction' in pred_data.columns or 'temp_humidity_interaction' in active_features:
            if 'temp_lag_1' in pred_data.columns and 'humidity_lag_1' in pred_data.columns:
                pred_data['temp_humidity_interaction'] = (
                    pred_data['temp_lag_1'] * pred_data['humidity_lag_1']
                ) / 100.0

        # Generate predictions
        X_pred = pred_data[active_features]
        if hasattr(model, 'predict'):
            try:
                dpred = xgb.DMatrix(X_pred, enable_categorical=True)
                predictions = model.predict(dpred)
            except Exception:
                predictions = model.predict(X_pred)
            if target_transform == 'log1p':
                predictions = np.expm1(predictions)
        else:
            predictions = [0] * len(pred_data)

        pred_data['predicted_cases'] = np.clip(predictions, a_min=0, a_max=None)
        pred_data['month_label'] = pred_data.apply(lambda r: f"Tháng {int(r['month']):02d}/{int(r['year'])}", axis=1)

        all_steps.append(pred_data)
        current_state = pred_data.copy()

    result_df = pd.concat(all_steps, ignore_index=True)
    return result_df


# ===========================================================================
# HCMC DISTRICT-LEVEL XGBOOST MODEL (Cấp Quận / Huyện TP. Hồ Chí Minh)
# ===========================================================================

FEATURES_DISTRICT_BASE = [
    'year', 'month', 'cases_lag_1', 'cases_lag_2',
    'month_sin', 'month_cos', 'district'
]


def _normalize_district_name(name: str) -> str:
    s = str(name or "").strip()
    if s == "Thành Phố Thủ Đức":
        return "Thủ Đức"
    return s


def prepare_district_features(
    district_data: pd.DataFrame,
    weather_df: pd.DataFrame = None,
    district_categories: list = None,
    province: str = "TP. Hồ Chí Minh"
) -> pd.DataFrame:
    """
    Chuẩn hóa dữ liệu ca bệnh cấp Quận/Huyện thành chuỗi thời gian liên tục (dense monthly panel),
    tạo đặc trưng chu kỳ sin/cos, độ trễ ca bệnh (cases_lag_1, cases_lag_2) và ghép dữ liệu
    khí tượng (rain_lag_1/2, temp_lag_1/2, humidity_lag_1/2, temp_humidity_interaction, pm25_lag_1).
    """
    df = district_data.copy()
    if 'province' in df.columns and province:
        df = df[df['province'].astype(str).str.contains('Hồ Chí Minh', case=False, na=False)].copy()

    if df.empty or 'district' not in df.columns:
        return pd.DataFrame()

    df['district'] = df['district'].apply(_normalize_district_name)
    df = df[~df['district'].isin(['', 'Chưa xác định', 'nan', 'None'])].copy()
    if df.empty:
        return pd.DataFrame()

    if 'date' in df.columns:
        df['date'] = pd.to_datetime(df['date'])
    else:
        df['date'] = pd.to_datetime(
            df['year'].astype(int).astype(str) + '-' + df['month'].astype(int).astype(str).str.zfill(2) + '-01'
        ) + pd.offsets.MonthEnd(0)

    df['year'] = df['date'].dt.year.astype(int)
    df['month'] = df['date'].dt.month.astype(int)

    # Gom tổng ca theo (district, year, month)
    grouped = (
        df.groupby(['district', 'year', 'month'], as_index=False)['cases']
        .sum()
    )
    grouped['ym_period'] = pd.PeriodIndex.from_fields(year=grouped['year'], month=grouped['month'], freq='M')

    min_p = grouped['ym_period'].min()
    max_p = grouped['ym_period'].max()
    all_periods = pd.period_range(min_p, max_p, freq='M')
    districts = district_categories if district_categories is not None else sorted(grouped['district'].unique())

    panel_idx = pd.MultiIndex.from_product([districts, all_periods], names=['district', 'ym_period'])
    panel = pd.DataFrame(index=panel_idx).reset_index()
    panel['year'] = panel['ym_period'].dt.year.astype(int)
    panel['month'] = panel['ym_period'].dt.month.astype(int)
    panel['date'] = panel['ym_period'].dt.to_timestamp('M')

    panel = panel.merge(
        grouped[['district', 'year', 'month', 'cases']],
        on=['district', 'year', 'month'],
        how='left'
    )
    panel['cases'] = panel['cases'].fillna(0.0)
    panel['province'] = province

    panel = panel.sort_values(['district', 'date']).reset_index(drop=True)
    panel['month_sin'] = np.sin(2 * np.pi * panel['month'] / 12.0)
    panel['month_cos'] = np.cos(2 * np.pi * panel['month'] / 12.0)
    panel['cases_lag_1'] = panel.groupby('district')['cases'].shift(1).fillna(0.0)
    panel['cases_lag_2'] = panel.groupby('district')['cases'].shift(2).fillna(0.0)

    # Ghép đặc trưng khí hậu TP.HCM theo tháng nếu có
    if weather_df is not None and not weather_df.empty:
        w = weather_df.copy()
        if 'province' in w.columns:
            w_hcm = w[w['province'].astype(str).str.contains('Hồ Chí Minh', case=False, na=False)]
            if not w_hcm.empty:
                w = w_hcm
        w = w.sort_values(['year', 'month']).drop_duplicates(subset=['year', 'month'], keep='last').copy()

        # Tính độ trễ khí hậu trước khi merge vào panel
        if 'precipitation_sum' in w.columns:
            w['rain_lag_1'] = w['precipitation_sum'].shift(1).fillna(w['precipitation_sum'])
            w['rain_lag_2'] = w['precipitation_sum'].shift(2).fillna(w['rain_lag_1'])
        if 'temp_mean' in w.columns:
            w['temp_lag_1'] = w['temp_mean'].shift(1).fillna(w['temp_mean'])
            w['temp_lag_2'] = w['temp_mean'].shift(2).fillna(w['temp_lag_1'])
        if 'humidity_mean' in w.columns:
            w['humidity_lag_1'] = w['humidity_mean'].shift(1).fillna(w['humidity_mean'])
            w['humidity_lag_2'] = w['humidity_mean'].shift(2).fillna(w['humidity_lag_1'])
        if 'pm25_mean' in w.columns:
            w['pm25_lag_1'] = w['pm25_mean'].shift(1).fillna(w['pm25_mean'].median() if w['pm25_mean'].notna().any() else 0.0)
            w['pm25_lag_1'] = w['pm25_lag_1'].fillna(0.0)
        if 'temp_lag_1' in w.columns and 'humidity_lag_1' in w.columns:
            w['temp_humidity_interaction'] = (w['temp_lag_1'] * w['humidity_lag_1']) / 100.0

        w_cols = ['year', 'month'] + [c for c in FEATURES_WEATHER_EXTENDED if c in w.columns]
        panel = panel.merge(w[w_cols], on=['year', 'month'], how='left')

    for w_col in FEATURES_WEATHER_EXTENDED:
        if w_col not in panel.columns:
            panel[w_col] = 0.0
        else:
            panel[w_col] = panel[w_col].fillna(panel[w_col].median() if panel[w_col].notna().any() else 0.0)

    panel['district'] = pd.Categorical(panel['district'], categories=districts)
    return panel


def train_district_model(
    district_data: pd.DataFrame,
    weather_df: pd.DataFrame = None,
    model_path=None,
    province: str = "TP. Hồ Chí Minh",
    test_months: int = 3
):
    """
    Huấn luyện mô hình XGBoost Regressor dự báo số ca Sốt xuất huyết hàng tháng
    cho từng Quận/Huyện tại TP. Hồ Chí Minh.
    """
    if model_path is None:
        model_path = getattr(paths, 'DISTRICT_MODEL_FILE', paths.MODELS_DIR / "dengue_xgboost_hcmc_districts.pkl")

    raw_hcm = district_data.copy()
    if 'province' in raw_hcm.columns:
        raw_hcm = raw_hcm[raw_hcm['province'].astype(str).str.contains('Hồ Chí Minh', case=False, na=False)]
    if raw_hcm.empty:
        logger.warning("Không có dữ liệu cấp Quận/Huyện cho TP. Hồ Chí Minh.")
        return None

    district_categories = sorted(
        {
            _normalize_district_name(d)
            for d in raw_hcm['district'].dropna().unique()
            if _normalize_district_name(d) not in ('', 'Chưa xác định', 'nan', 'None')
        }
    )

    data = prepare_district_features(
        raw_hcm,
        weather_df=weather_df,
        district_categories=district_categories,
        province=province,
    )
    if len(data) < 12:
        logger.warning("Chưa đủ bản ghi cấp Quận/Huyện để huấn luyện XGBoost.")
        return None

    weather_active = [c for c in FEATURES_WEATHER_EXTENDED if c in data.columns and (data[c] != 0).any()]
    active_features = FEATURES_DISTRICT_BASE + weather_active
    logger.info(f"District XGBoost active features ({len(active_features)}): {active_features}")

    unique_dates = sorted(data['date'].unique())
    if len(unique_dates) <= test_months:
        train_data = data.sample(frac=0.8, random_state=42)
        test_data = data.drop(train_data.index)
    else:
        cutoff_date = unique_dates[-test_months]
        train_data = data[data['date'] < cutoff_date]
        test_data = data[data['date'] >= cutoff_date]

    X_train, y_train = train_data[active_features], train_data['cases']
    X_test, y_test = test_data[active_features], test_data['cases']

    params = {
        'objective': 'reg:squarederror',
        'learning_rate': 0.05,
        'max_depth': 4,
        'subsample': 0.85,
        'colsample_bytree': 0.85,
        'seed': 42
    }

    dtrain = xgb.DMatrix(X_train, label=y_train, enable_categorical=True)
    dtest = xgb.DMatrix(X_test, label=y_test, enable_categorical=True) if len(X_test) > 0 else None
    model = xgb.train(params, dtrain, num_boost_round=220)

    metrics = {}
    if dtest is not None:
        preds = np.clip(model.predict(dtest), a_min=0, a_max=None)
        rmse = float(np.sqrt(mean_squared_error(y_test, preds)))
        mae = float(mean_absolute_error(y_test, preds))

        baseline_rmse = rmse
        baseline_mae = mae
        rmse_improvement_pct = 0.0
        if len(weather_active) > 0 and len(X_train) > 0:
            dtrain_base = xgb.DMatrix(train_data[FEATURES_DISTRICT_BASE], label=y_train, enable_categorical=True)
            dtest_base = xgb.DMatrix(test_data[FEATURES_DISTRICT_BASE], label=y_test, enable_categorical=True)
            base_model = xgb.train(params, dtrain_base, num_boost_round=220)
            base_preds = np.clip(base_model.predict(dtest_base), a_min=0, a_max=None)
            baseline_rmse = float(np.sqrt(mean_squared_error(y_test, base_preds)))
            baseline_mae = float(mean_absolute_error(y_test, base_preds))
            if baseline_rmse > 0:
                rmse_improvement_pct = round((baseline_rmse - rmse) / baseline_rmse * 100.0, 2)

        feature_importance = {
            k: round(float(v), 4)
            for k, v in model.get_score(importance_type='gain').items()
        }
        metrics = {
            'rmse': round(rmse, 4),
            'mae': round(mae, 4),
            'baseline_rmse': round(baseline_rmse, 4),
            'baseline_mae': round(baseline_mae, 4),
            'rmse_improvement_pct': rmse_improvement_pct,
            'n_train': int(len(X_train)),
            'n_test': int(len(X_test)),
            'n_features': int(len(active_features)),
            'active_features': list(active_features),
            'feature_importance_gain': feature_importance,
        }
        logger.info(
            f"HCMC District Model Evaluation - RMSE: {rmse:.2f} (Baseline: {baseline_rmse:.2f}, "
            f"Δ={rmse_improvement_pct:+.2f}%), MAE: {mae:.2f}"
        )

    w_lookup_source = None
    if weather_df is not None and not weather_df.empty:
        w_tmp = weather_df.copy()
        if 'province' not in w_tmp.columns:
            w_tmp['province'] = province
        else:
            w_hcm = w_tmp[w_tmp['province'].astype(str).str.contains('Hồ Chí Minh|Ho Chi Minh|HCM', case=False, na=False)]
            if not w_hcm.empty:
                w_tmp = w_hcm.copy()
                w_tmp['province'] = province
        w_lookup_source = _build_weather_lookup(w_tmp)

    model_path = Path(model_path)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    bundle = {
        'model': model,
        'district_categories': district_categories,
        'active_features': active_features,
        'metrics': metrics,
        'province': province,
        'weather_lookup': w_lookup_source,
    }
    joblib.dump(bundle, model_path)
    logger.info(f"✅ HCMC District XGBoost model saved to {model_path}")
    if metrics:
        _save_metrics_summary("hcmc_district_model", metrics, model_path.parent / "xgboost_metrics_summary.json")
    return bundle


def predict_future_districts(
    model_bundle: dict,
    recent_district_history: pd.DataFrame,
    weather_df: pd.DataFrame = None,
    n_months: int = 3
) -> pd.DataFrame:
    """
    Dự báo đệ quy số ca Sốt xuất huyết n_months kế tiếp cho từng Quận/Huyện tại TP. Hồ Chí Minh,
    có trượt biến trễ thời tiết (lag_1 -> lag_2) và tra cứu thời tiết thực tế / trung bình tháng.
    """
    if not model_bundle:
        return pd.DataFrame()

    model = model_bundle['model']
    district_categories = model_bundle['district_categories']
    active_features = model_bundle.get('active_features', FEATURES_DISTRICT_BASE)
    province = model_bundle.get('province', 'TP. Hồ Chí Minh')

    prepared = prepare_district_features(
        recent_district_history,
        weather_df=weather_df,
        district_categories=district_categories,
        province=province,
    )
    if prepared.empty:
        return pd.DataFrame()

    weather_lookup = {'exact': {}, 'monthly': {}, 'overall': {}}
    if weather_df is not None and not weather_df.empty:
        w_tmp = weather_df.copy()
        if 'province' not in w_tmp.columns:
            w_tmp['province'] = province
        else:
            w_hcm = w_tmp[w_tmp['province'].astype(str).str.contains('Hồ Chí Minh|Ho Chi Minh|HCM', case=False, na=False)]
            if not w_hcm.empty:
                w_tmp = w_hcm.copy()
                w_tmp['province'] = province
        weather_lookup = _build_weather_lookup(w_tmp)
    elif isinstance(model_bundle.get('weather_lookup'), dict):
        weather_lookup = model_bundle['weather_lookup']

    prov_key = _strip_vn(province)
    latest_date = prepared['date'].max()
    baseline = prepared[prepared['date'] == latest_date].copy()
    if baseline.empty:
        return pd.DataFrame()

    all_steps = []
    current_state = baseline.copy()

    lag1_pairs = (
        ('rain_lag_1', 'precipitation_sum'),
        ('temp_lag_1', 'temp_mean'),
        ('humidity_lag_1', 'humidity_mean'),
        ('pm25_lag_1', 'pm25_mean'),
    )
    lag2_pairs = (
        ('rain_lag_2', 'rain_lag_1'),
        ('temp_lag_2', 'temp_lag_1'),
        ('humidity_lag_2', 'humidity_lag_1'),
    )

    for step in range(1, n_months + 1):
        pred_data = current_state.copy()
        pred_data['step'] = step

        next_month = current_state['month'] + 1
        next_year = current_state['year'].copy()
        wrapped = next_month > 12
        next_year[wrapped] = next_year[wrapped] + 1
        next_month[wrapped] = 1

        pred_data['month'] = next_month
        pred_data['year'] = next_year
        pred_data['month_sin'] = np.sin(2 * np.pi * pred_data['month'] / 12.0)
        pred_data['month_cos'] = np.cos(2 * np.pi * pred_data['month'] / 12.0)

        if step == 1:
            pred_data['cases_lag_2'] = baseline['cases_lag_1'].values
            pred_data['cases_lag_1'] = baseline['cases'].values
        else:
            pred_data['cases_lag_2'] = current_state['cases_lag_1'].values
            pred_data['cases_lag_1'] = current_state['predicted_cases'].values

        # Trượt biến trễ thời tiết: lag_1 -> lag_2
        src_df_for_lag2 = baseline if step == 1 else current_state
        for lag2_col, lag1_col in lag2_pairs:
            if lag2_col in pred_data.columns and lag1_col in src_df_for_lag2.columns:
                pred_data[lag2_col] = src_df_for_lag2[lag1_col].values

        # Cập nhật lag_1 theo tháng liền trước (prev_y, prev_m) hoặc trung bình khí hậu tháng prev_m
        tgt_m = int(pred_data['month'].iloc[0])
        tgt_y = int(pred_data['year'].iloc[0])
        prev_m = 12 if tgt_m == 1 else tgt_m - 1
        prev_y = tgt_y - 1 if tgt_m == 1 else tgt_y

        exact_vals = weather_lookup['exact'].get((prov_key, prev_y, prev_m), {})
        monthly_vals = weather_lookup['monthly'].get((prov_key, prev_m), {})
        overall_vals = weather_lookup['overall'].get(prov_key, {})

        for lag_col, src_col in lag1_pairs:
            resolved = exact_vals.get(src_col)
            if resolved is None:
                resolved = monthly_vals.get(src_col)
            if resolved is None:
                resolved = overall_vals.get(src_col)
            if resolved is not None:
                pred_data[lag_col] = float(resolved)

        if 'temp_lag_1' in pred_data.columns and 'humidity_lag_1' in pred_data.columns:
            pred_data['temp_humidity_interaction'] = (
                pred_data['temp_lag_1'] * pred_data['humidity_lag_1']
            ) / 100.0

        X_pred = pred_data[active_features]
        dpred = xgb.DMatrix(X_pred, enable_categorical=True)
        preds = model.predict(dpred)
        pred_data['predicted_cases'] = np.clip(preds, a_min=0, a_max=None)
        pred_data['month_label'] = pred_data.apply(
            lambda r: f"Tháng {int(r['month']):02d}/{int(r['year'])}", axis=1
        )
        pred_data['province'] = province

        all_steps.append(pred_data)
        current_state = pred_data.copy()

    result_df = pd.concat(all_steps, ignore_index=True)
    return result_df[['province', 'district', 'year', 'month', 'step', 'predicted_cases', 'month_label']]