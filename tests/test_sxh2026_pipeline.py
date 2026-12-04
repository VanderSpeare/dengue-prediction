import sys
import tempfile
import unittest
import unicodedata
from pathlib import Path

import pandas as pd
import xgboost as xgb

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from src.data_processor import process_patient_data  # noqa: E402
from src.model import predict_future, train_model  # noqa: E402


class TestSxh2026Pipeline(unittest.TestCase):

    def test_addressless_nfc_dedup_partial_month_and_no_subprovince_pollution(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            xlsx_path = tmp_path / "sxh2026_sample.xlsx"

            nfd_dengue = unicodedata.normalize("NFD", "Theo dõi Sốt xuất huyết Dengue N4")
            rows = [
                # Patient 1 spans Oct -> Nov: must count ONLY in Oct (earliest NgayKham)
                {
                    "KhamBenh_Id": 1,
                    "BenhAn_Id": 1001,
                    "LanKham": 1,
                    "NgayKham": "2026-10-30",
                    "DinhBenh": "Sốt xuất huyết Dengue (A97)",
                    "PhuongPhapXuTri": "",
                },
                {
                    "KhamBenh_Id": 2,
                    "BenhAn_Id": 1001,
                    "LanKham": 1,
                    "NgayKham": "2026-11-02",
                    "DinhBenh": "Sốt xuất huyết Dengue (A97)",
                    "PhuongPhapXuTri": "",
                },
                # Non-dengue row should be filtered out
                {
                    "KhamBenh_Id": 3,
                    "BenhAn_Id": 1002,
                    "LanKham": 1,
                    "NgayKham": "2026-10-15",
                    "DinhBenh": "Viêm họng cấp (J02)",
                    "PhuongPhapXuTri": "",
                },
            ]
            # Add 20 unique dengue records in Nov 2026 up to day 19 (including NFD Unicode text)
            for i in range(20):
                day = 1 + (i % 19)
                rows.append({
                    "KhamBenh_Id": 100 + i,
                    "BenhAn_Id": 2000 + i,
                    "LanKham": 1,
                    "NgayKham": f"2026-11-{day:02d}",
                    "DinhBenh": nfd_dengue if i == 0 else "Sốt xuất huyết Dengue (A97.1)",
                    "PhuongPhapXuTri": "",
                })
                # Duplicate visit for same BenhAn_Id on same month
                rows.append({
                    "KhamBenh_Id": 500 + i,
                    "BenhAn_Id": 2000 + i,
                    "LanKham": 1,
                    "NgayKham": f"2026-11-{min(day + 1, 19):02d}",
                    "DinhBenh": nfd_dengue,
                    "PhuongPhapXuTri": "",
                })

            pd.DataFrame(rows).to_excel(xlsx_path, index=False)

            agg_prov, agg_dist, agg_ward, agg_street, clusters_df = process_patient_data(xlsx_path)

            self.assertTrue(agg_dist.empty)
            self.assertTrue(agg_ward.empty)
            self.assertTrue(agg_street.empty)
            self.assertTrue(clusters_df.empty)

            self.assertEqual(agg_prov["province"].unique().tolist(), ["TP. Hồ Chí Minh"])
            oct_cases = int(agg_prov[agg_prov["date"].dt.month == 10]["cases"].iloc[0])
            nov_cases = int(agg_prov[agg_prov["date"].dt.month == 11]["cases"].iloc[0])
            self.assertEqual(oct_cases, 1)
            self.assertEqual(nov_cases, 20)

            partial_months = agg_prov.attrs.get("partial_months", [])
            self.assertEqual(len(partial_months), 1)
            pm = partial_months[0]
            self.assertEqual(pm["province"], "TP. Hồ Chí Minh")
            self.assertEqual(pm["year"], 2026)
            self.assertEqual(pm["month"], 11)
            self.assertEqual(pm["observed_days"], 19)
            self.assertEqual(pm["actual_cases"], 20)
            self.assertEqual(pm["prorated_cases"], round(20 * 30 / 19))

    def test_train_log1p_refit_and_predict_with_partial_override(self):
        rows = []
        weather_rows = []
        dates = pd.date_range("2025-01-31", "2026-11-30", freq="ME")
        for idx, dt in enumerate(dates):
            base_cases = 100 + idx * 35 if idx < len(dates) - 1 else 598
            rows.append({
                "province": "TP. Hồ Chí Minh",
                "date": dt,
                "year": dt.year,
                "month": dt.month,
                "cases": base_cases,
                "population": 14_092_602,
                "rain_lag_1": 150.0 if 5 <= dt.month <= 10 else 30.0,
                "temp_lag_1": 27.5,
                "humidity_lag_1": 82.0 if 5 <= dt.month <= 10 else 70.0,
            })
            weather_rows.append({
                "province": "TP. Hồ Chí Minh",
                "year": dt.year,
                "month": dt.month,
                "precipitation_sum": 150.0 if 5 <= dt.month <= 10 else 30.0,
                "temp_mean": 27.5,
                "humidity_mean": 82.0 if 5 <= dt.month <= 10 else 70.0,
            })

        hist_df = pd.DataFrame(rows)
        weather_df = pd.DataFrame(weather_rows)
        partial_months = [{
            "province": "TP. Hồ Chí Minh",
            "year": 2026,
            "month": 11,
            "observed_days": 19,
            "days_in_month": 30,
            "actual_cases": 598,
            "prorated_cases": 944,
        }]

        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "prov_xgb.pkl"
            bundle = train_model(
                hist_df,
                model_path=model_path,
                test_months=3,
                exclude_partial_months=partial_months,
                use_log_target=True,
            )
            self.assertIsNotNone(bundle)
            self.assertEqual(bundle["target_transform"], "log1p")
            self.assertIsInstance(bundle["model"], xgb.Booster)
            self.assertEqual(bundle["metrics"]["n_all_refit"], len(dates) - 1)
            self.assertEqual(bundle["metrics"]["train_date_max"], "2026-10-31")

            recent = hist_df.tail(3).copy()
            preds = predict_future(
                bundle,
                recent,
                n_months=4,
                weather_df=weather_df,
                partial_month_overrides=partial_months,
            )
            self.assertEqual(len(preds), 4)
            self.assertTrue((preds["predicted_cases"] >= 0).all())
            # Step 1 (12/2026) must receive prorated 944 as cases_lag_1
            step1 = preds[preds["step"] == 1].iloc[0]
            self.assertEqual(int(step1["year"]), 2026)
            self.assertEqual(int(step1["month"]), 12)
            self.assertEqual(float(step1["cases_lag_1"]), 944.0)

            preds_2027 = preds[preds["year"] == 2027]
            self.assertEqual(preds_2027["month"].tolist(), [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
