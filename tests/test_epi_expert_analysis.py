"""
test_epi_expert_analysis.py
===========================
Kiểm thử chức năng Phân tích Dịch tễ (Chuyên gia Gemini):
- Tính toán chỉ số dịch tễ học (`compute_epidemiological_indicators`)
- Phân tầng nguy cơ & fallback chuyên môn (`_fallback_epidemiological_analysis`)
- Phân tích qua Gemini + bật/tắt Notebook 4 trụ cột & Google Search Grounding (`analyze_epidemiological_report`)
- Xuất báo cáo Markdown (`format_epidemiological_report_markdown`)
- Xác nhận đã loại bỏ hoàn toàn kịch bản mưa - độ ẩm cũ ở UI & backend.
"""
import json
import py_compile
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src import ai_prediction_service, experiment_v2_service, paths  # noqa: E402


class TestEpiExpertAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = experiment_v2_service.load_experiment_v2_summary()

    def test_compute_epidemiological_indicators_math_and_zero_safety(self):
        ind = ai_prediction_service.compute_epidemiological_indicators({
            "current_cases": 120,
            "previous_cases": 80,
            "severe_cases": 12,
            "deaths": 1,
            "active_outbreaks": 5,
            "vector_serotype_info": "BI = 35.5, HI = 22%, DENV-2",
            "report_notes": "Tập trung nhiều tại khu nhà trọ.",
        })
        self.assertEqual(ind["current_cases"], 120)
        self.assertEqual(ind["previous_cases"], 80)
        self.assertEqual(ind["delta_cases"], 40)
        self.assertEqual(ind["growth_rate_pct"], 50.0)
        self.assertEqual(ind["severe_rate_pct"], 10.0)
        self.assertEqual(ind["cfr_pct"], 0.833)
        self.assertEqual(ind["cases_per_outbreak"], 24.0)
        self.assertEqual(ind["breteau_index"], 35.5)
        self.assertTrue(ind["has_free_text"])

        # Zero denominators must not raise ZeroDivisionError
        ind_zero = ai_prediction_service.compute_epidemiological_indicators({
            "current_cases": 0,
            "previous_cases": 0,
            "severe_cases": 0,
            "deaths": 0,
            "active_outbreaks": 0,
        })
        self.assertIsNone(ind_zero["growth_rate_pct"])
        self.assertIsNone(ind_zero["severe_rate_pct"])
        self.assertIsNone(ind_zero["cfr_pct"])
        self.assertIsNone(ind_zero["cases_per_outbreak"])
        self.assertIsNone(ind_zero["breteau_index"])
        self.assertFalse(ind_zero["has_free_text"])

    def test_fallback_epidemiological_triage_levels(self):
        # 1. Rất cao – Khẩn cấp (có tử vong)
        r_crit = ai_prediction_service._fallback_epidemiological_analysis(
            {"location": "TP. Thủ Đức", "period": "Tuần 48/2026", "current_cases": 100, "previous_cases": 80, "severe_cases": 10, "deaths": 1, "active_outbreaks": 5},
            ai_prediction_service.compute_epidemiological_indicators({"current_cases": 100, "previous_cases": 80, "severe_cases": 10, "deaths": 1, "active_outbreaks": 5}),
            nb_ctx=None,
        )
        self.assertEqual(r_crit["risk_level"], "Rất cao – Khẩn cấp")
        self.assertIn("24–48", r_crit["urgency_level"])
        self.assertTrue(any("tử vong" in rf.lower() for rf in r_crit["red_flags"]))
        self.assertTrue(len(r_crit["data_gaps"]) >= 1)
        self.assertEqual(set(r_crit["action_plan"].keys()), {"immediate_24_48h", "short_term_1_2_weeks", "clinical_and_community_guidance"})

        # 2. Cao – Cần can thiệp sớm (BI >= 20 & tăng >= 20%)
        r_high = ai_prediction_service._fallback_epidemiological_analysis(
            {"location": "Bình Thạnh", "current_cases": 30, "previous_cases": 24, "severe_cases": 1, "deaths": 0, "active_outbreaks": 2, "vector_serotype_info": "BI=25"},
            ai_prediction_service.compute_epidemiological_indicators({"current_cases": 30, "previous_cases": 24, "severe_cases": 1, "deaths": 0, "active_outbreaks": 2, "vector_serotype_info": "BI=25"}),
        )
        self.assertEqual(r_high["risk_level"], "Cao – Cần can thiệp sớm")

        # 3. Trung bình – Theo dõi sát
        r_med = ai_prediction_service._fallback_epidemiological_analysis(
            {"location": "Quận 3", "current_cases": 10, "previous_cases": 12, "severe_cases": 0, "deaths": 0, "active_outbreaks": 1},
            ai_prediction_service.compute_epidemiological_indicators({"current_cases": 10, "previous_cases": 12, "severe_cases": 0, "deaths": 0, "active_outbreaks": 1}),
        )
        self.assertEqual(r_med["risk_level"], "Trung bình – Theo dõi sát")

        # 4. Thấp – Giám sát thường quy
        r_low = ai_prediction_service._fallback_epidemiological_analysis(
            {"location": "Cần Giờ", "current_cases": 0, "previous_cases": 0, "severe_cases": 0, "deaths": 0, "active_outbreaks": 0},
            ai_prediction_service.compute_epidemiological_indicators({"current_cases": 0, "previous_cases": 0, "severe_cases": 0, "deaths": 0, "active_outbreaks": 0}),
        )
        self.assertEqual(r_low["risk_level"], "Thấp – Giám sát thường quy")

    def test_analyze_epidemiological_report_with_gemini_and_search_toggle(self):
        captured = []

        class _FakeModels:
            def __init__(self, prose=False):
                self.prose = prose

            def generate_content(self, model, contents, config):
                captured.append({"model": model, "contents": contents, "config": config})
                gm = SimpleNamespace(
                    web_search_queries=["HCDC quy trình xử lý ổ dịch sốt xuất huyết 200m"],
                    grounding_chunks=[
                        SimpleNamespace(
                            web=SimpleNamespace(
                                uri="https://hcdc.vn/xu-ly-o-dich-sxh",
                                title="HCDC TP.HCM",
                            )
                        )
                    ],
                )
                if self.prose:
                    return SimpleNamespace(
                        text="Nhận định chuyên môn dạng văn xuôi cho hồ sơ Bình Thạnh.",
                        candidates=[SimpleNamespace(grounding_metadata=gm)],
                    )
                payload = {
                    "analysis_title": "Thẩm định Chuyên gia — Bình Thạnh (Tuần 48/2026)",
                    "risk_level": "Rất cao – Khẩn cấp",
                    "urgency_level": "Khẩn cấp (trong 24–48 giờ)",
                    "expert_summary": "Số ca tăng +118.2% kèm BI=35 đòi hỏi khoanh vùng và phun ULV khẩn cấp.",
                    "transmission_analysis": "Lây truyền thứ phát mạnh trong cụm nhà trọ mật độ cao.",
                    "severity_and_capacity_assessment": "4 ca cảnh báo cần theo dõi sát Hct và tiểu cầu.",
                    "benchmark_comparison": "Cao hơn đà giảm chung cấp thành phố, cần dập ổ cục bộ.",
                    "red_flags": ["Tăng +118.2% trong 1 tuần", "BI = 35 vượt ngưỡng 20"],
                    "data_gaps": ["Chưa phân lập týp DENV"],
                    "action_plan": {
                        "immediate_24_48h": ["Khoanh vùng 200m", "Phun ULV vòng 1", "Truy tìm ca sốt quanh nhà trọ"],
                        "short_term_1_2_weeks": ["Phun ULV vòng 2 sau 7 ngày", "Kiểm tra lại BI", "Diệt lăng quăng hàng tuần"],
                        "clinical_and_community_guidance": ["Theo dõi dấu hiệu cảnh báo", "Không dùng Ibuprofen", "Ngủ màn ban ngày"],
                    },
                    "search_corroboration": "Phù hợp hướng dẫn xử lý ổ dịch diện rộng của HCDC và QĐ 2760/QĐ-BYT.",
                }
                return SimpleNamespace(
                    text="```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```",
                    candidates=[SimpleNamespace(grounding_metadata=gm)],
                )

        dossier = {
            "location": "Quận Bình Thạnh (Phường 25)",
            "period": "Tuần 48/2026",
            "current_cases": 48,
            "previous_cases": 22,
            "severe_cases": 4,
            "deaths": 0,
            "active_outbreaks": 3,
            "vector_serotype_info": "BI = 35, HI = 22%",
            "demographics_context": "Khu nhà trọ mật độ cao",
            "current_interventions": "Đã phun ULV lần 1",
            "report_notes": "Số ca tăng nhanh trong 10 ngày.",
            "include_notebook_context": True,
            "use_search_engine": True,
        }

        fake_client = SimpleNamespace(models=_FakeModels(prose=False))
        with patch.object(ai_prediction_service, "_get_gemini_client", return_value=fake_client):
            res = ai_prediction_service.analyze_epidemiological_report(
                dossier,
                experiment_summary=self.summary,
                notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
            )

        self.assertEqual(len(captured), 1)
        cfg = captured[0]["config"]
        self.assertTrue(getattr(cfg, "tools", None))
        self.assertNotEqual(getattr(cfg, "response_mime_type", None), "application/json")
        self.assertIn("hcmc_dengue_forecasting_benchmark.ipynb", captured[0]["contents"])
        self.assertIn("48", captured[0]["contents"])

        self.assertTrue(res["success"])
        self.assertTrue(res["search_engine_used"])
        self.assertTrue(res["notebook_context_used"])
        self.assertEqual(res["computed_indicators"]["growth_rate_pct"], 118.2)
        self.assertIn("https://hcdc.vn/xu-ly-o-dich-sxh", [s["url"] for s in res["search_sources"]])

        md = ai_prediction_service.format_epidemiological_report_markdown(res)
        self.assertIn("Thẩm định Chuyên gia — Bình Thạnh", md)
        self.assertIn("Khoanh vùng 200m", md)

        # Now toggle BOTH notebook context & Google Search OFF
        captured.clear()
        dossier_off = dict(dossier, include_notebook_context=False, use_search_engine=False)
        with patch.object(ai_prediction_service, "_get_gemini_client", return_value=fake_client):
            res_off = ai_prediction_service.analyze_epidemiological_report(
                dossier_off,
                experiment_summary=self.summary,
                notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
            )

        self.assertEqual(len(captured), 1)
        self.assertFalse(getattr(captured[0]["config"], "tools", None))
        self.assertNotIn("DỮ LIỆU NỀN 4 TRỤ CỘT TP.HCM", captured[0]["contents"])
        self.assertFalse(res_off["notebook_context_used"])
        self.assertFalse(res_off["search_engine_used"])
        self.assertEqual(res_off["search_sources"], [])
        self.assertEqual(res_off["search_corroboration"], "")

        # Prose fallback handling when model returns plain text instead of JSON
        prose_client = SimpleNamespace(models=_FakeModels(prose=True))
        with patch.object(ai_prediction_service, "_get_gemini_client", return_value=prose_client):
            res_prose = ai_prediction_service.analyze_epidemiological_report(
                dossier,
                experiment_summary=self.summary,
                notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
            )
        self.assertTrue(res_prose["success"])
        self.assertIn("Nhận định chuyên môn dạng văn xuôi", res_prose["expert_summary"])
        self.assertEqual(len(res_prose["action_plan"]["immediate_24_48h"]), 3)

    def test_rain_humidity_scenario_completely_removed(self):
        removed_tokens = (
            "sc_rain_mm",
            "sc_hum_pct",
            "sc_temp_c",
            "Thử kịch bản",
            "_render_gemini_scenario_view",
            "predict_from_custom_statistics",
            "_fallback_custom_prediction",
            '"gemini_scenario"',
            "form_custom_scenario",
        )
        files = (
            "src/ui_forecast_section.py",
            "src/experiment_v2_service.py",
            "src/ai_prediction_service.py",
            "src/dashboard.py",
        )
        for rel in files:
            p = _ROOT / rel
            py_compile.compile(str(p), doraise=True)
            txt = p.read_text(encoding="utf-8")
            for tok in removed_tokens:
                self.assertNotIn(tok, txt, msg=f"Removed scenario token {tok!r} still found in {rel}")

        ui_txt = (_ROOT / "src" / "ui_forecast_section.py").read_text(encoding="utf-8")
        self.assertIn("_render_epi_expert_analysis_view", ui_txt)
        self.assertIn("analyze_epidemiological_report", ui_txt)
        self.assertIn("format_epidemiological_report_markdown", ui_txt)
        self.assertIn("epi_expert_analysis", (_ROOT / "src" / "experiment_v2_service.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
