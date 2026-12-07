"""
test_ai_notebook_search_insight.py
==================================
Kiểm thử tích hợp tính năng phân tích `notebooks/hcmc_dengue_forecasting_benchmark.ipynb`,
tra cứu Search Engine (Google Search Grounding + Google/Bing News RSS), kiểm tra cache
và giao diện `_render_ai_insight_pair`.
"""
import json
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src import ai_prediction_service, experiment_v2_service, paths  # noqa: E402


_MOCK_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Google News</title>
    <item>
      <title>HCDC cảnh báo dịch sốt xuất huyết TP.HCM tăng vào cuối mùa mưa - HCDC</title>
      <link>https://hcdc.vn/tin-tuc/sot-xuat-huyet-tphcm-canh-bao</link>
      <pubDate>Tue, 01 Dec 2026 08:30:00 GMT</pubDate>
      <source url="https://hcdc.vn">HCDC</source>
    </item>
    <item>
      <title>Sở Y tế TP.HCM triển khai diệt lăng quăng trọng điểm - Báo Tuổi Trẻ</title>
      <link>https://tuoitre.vn/so-y-te-tphcm-diet-lang-quang</link>
      <pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate>
      <source url="https://tuoitre.vn">Báo Tuổi Trẻ</source>
    </item>
    <item>
      <title>Liên kết không an toàn cần bị lọc - Nguồn lạ</title>
      <link>javascript:alert(1)</link>
      <pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate>
      <source url="https://example.com">Nguồn lạ</source>
    </item>
  </channel>
</rss>
"""


class TestAiNotebookSearchInsight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = experiment_v2_service.load_experiment_v2_summary()

    def test_load_xgboost_experiment_context_reads_notebook_and_summary(self):
        ctx = ai_prediction_service.load_xgboost_experiment_context(
            notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
            experiment_summary=self.summary,
        )
        meta = ctx.get("notebook_metadata", {})
        self.assertTrue(meta.get("exists"))
        self.assertEqual(meta.get("filename"), "hcmc_dengue_forecasting_benchmark.ipynb")
        self.assertGreater(meta.get("executed_code_cells", 0), 5)

        stdouts = ctx.get("notebook_stdout_sections", {})
        for cid in (
            "p2-load-audit",
            "p4-eda-relationships",
            "p5-benchmark-ablation",
            "p5-sensitivity",
            "p6-forecast-alert-export",
        ):
            self.assertIn(cid, stdouts)
            self.assertTrue(len(stdouts[cid]) > 20)

        expected_best = (self.summary.get("best_model") or {}).get("name")
        self.assertEqual((ctx.get("best_model") or {}).get("name"), expected_best)

        official_fc = ctx.get("official_forecast", [])
        self.assertEqual(len(official_fc), 3)
        self.assertEqual([r["Tháng dự báo"] for r in official_fc], ["12/2026", "01/2027", "02/2027"])
        self.assertEqual(
            [round(float(r["Ca dự báo"])) for r in official_fc],
            [round(float(r["Ca dự báo"])) for r in self.summary.get("official_forecast", [])],
        )

        annual = {int(r["year"]): r.get("annual_total") for r in ctx.get("annual_audit", [])}
        self.assertNotIn(2023, annual)
        expected_annual = {
            int(r["year"]): r.get("annual_total")
            for r in ((self.summary.get("raw_data_audit") or {}).get("annual_summary") or [])
        }
        self.assertEqual(annual, expected_annual)

        comp_ranges = ctx.get("model_comparison_ranges", {})
        self.assertTrue(comp_ranges.get("all_ml_models_decreasing"))
        dec_info = comp_ranges.get("by_month", [])[0]
        high_models = dec_info.get("models_at_high_alert", [])
        comp_map = self.summary.get("model_comparison_forecasts") or {}
        expected_high = [
            m_nm
            for m_nm, rows in comp_map.items()
            if rows and "cao" in str(rows[0].get("Cảnh báo dịch") or "").lower()
        ]
        self.assertEqual(set(high_models), set(expected_high))

    def test_rss_search_parser_and_deduplication_and_offline_safety(self):
        parsed = ai_prediction_service._parse_rss_items(
            _MOCK_RSS_XML,
            origin="Google News Search",
            query="sốt xuất huyết TP.HCM HCDC",
        )
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["publisher"], "HCDC")
        self.assertNotIn(" - HCDC", parsed[0]["title"])
        self.assertEqual(parsed[0]["published_at"], "01/12/2026")
        self.assertTrue(all(item["url"].startswith("https://") for item in parsed))

        fake_resp = SimpleNamespace(status_code=200, text=_MOCK_RSS_XML)
        with patch.object(ai_prediction_service.requests, "get", return_value=fake_resp):
            out = ai_prediction_service.search_hcmc_dengue_news(
                queries=["q1", "q2"],
                max_results=5,
            )
            self.assertEqual(out["engine"], "Google News Search")
            # Deduplicated across 2 identical responses -> 2 unique items, HCDC prioritized first
            self.assertEqual(len(out["results"]), 2)
            self.assertEqual(out["results"][0]["publisher"], "HCDC")

        with patch.object(ai_prediction_service.requests, "get", side_effect=ConnectionError("offline")):
            out_off = ai_prediction_service.search_hcmc_dengue_news(queries=["q1"], max_results=5)
            self.assertEqual(out_off["results"], [])
            self.assertEqual(out_off["engine"], "None")

    def test_gemini_google_search_grounding_and_json_parsing(self):
        captured_calls = []

        class _FakeModels:
            def __init__(self, mode="fenced_json"):
                self.mode = mode

            def generate_content(self, model, contents, config):
                captured_calls.append({"model": model, "contents": contents, "config": config})
                gm = SimpleNamespace(
                    web_search_queries=["sốt xuất huyết TP.HCM mới nhất HCDC"],
                    grounding_chunks=[
                        SimpleNamespace(
                            web=SimpleNamespace(
                                uri="https://hcdc.vn/ban-tin-sxh-tphcm",
                                title="HCDC TP.HCM",
                            )
                        )
                    ],
                )
                if self.mode == "fenced_json":
                    payload = {
                        "evaluation_title": "Đánh giá Khách quan SXH TP.HCM",
                        "short_assessment": (
                            "Notebook ghi nhận 51.493 ca tích lũy 2026 và MLPRegressor dự báo hạ nhiệt "
                            "từ 7.996 ca (12/2026 — mức Cao/Cảnh báo sớm) xuống 3.674 ca (02/2027), khớp cảnh báo kiểm soát cuối mùa của HCDC."
                        ),
                        "executive_summary": "Phân tích chi tiết từ notebook và Google Search Grounding.",
                        "epidemiological_risk_level": "Cao – đang hạ nhiệt dần (Theo dõi sát)",
                        "climate_correlation_insight": "Mưa và ngập trễ 2 tháng ảnh hưởng rõ rệt.",
                        "notebook_data_highlights": ["Điểm 1", "Điểm 2", "Điểm 3", "Điểm 4"],
                        "search_engine_corroboration": "Thông tin HCDC phù hợp xu hướng cuối mùa mưa.",
                        "objectivity_caveats": "Cỡ mẫu N=32 gồm 10 tháng tuần đại diện và 1 tháng suy diễn (02/2026).",
                        "confidence_note": "Holdout MAPE 3,75%, khoảng bất định mở rộng theo tháng.",
                        "recommendations": [
                            "Khuyến nghị 1 từ notebook & HCDC",
                            "Khuyến nghị 2 cho quận mật độ cao",
                            "Khuyến nghị 3 về dấu hiệu nặng",
                        ],
                    }
                    txt = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
                else:
                    txt = "Đoạn văn xuôi ngắn gọn về tình hình dịch SXH TP.HCM từ Search Engine.\n\nChi tiết bổ sung."
                return SimpleNamespace(text=txt, candidates=[SimpleNamespace(grounding_metadata=gm)])

        fake_rss = {
            "queries": ["sốt xuất huyết TP.HCM HCDC"],
            "results": [
                {
                    "title": "Bản tin SXH TP.HCM",
                    "url": "https://tuoitre.vn/ban-tin-sxh",
                    "publisher": "Báo Tuổi Trẻ",
                    "published_at": "01/12/2026",
                    "origin": "Google News Search",
                }
            ],
            "engine": "Google News Search",
        }
        offline_mongo = SimpleNamespace(is_connected=False, db=None)

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "nb_search_cache.json"
            fake_client = SimpleNamespace(models=_FakeModels(mode="fenced_json"))

            with patch.object(ai_prediction_service, "NOTEBOOK_SEARCH_CACHE_FILE", cache_path), \
                 patch.object(ai_prediction_service, "mongo_data_service", offline_mongo), \
                 patch.object(ai_prediction_service, "_get_gemini_client", return_value=fake_client), \
                 patch.object(ai_prediction_service, "search_hcmc_dengue_news", return_value=fake_rss):

                res = ai_prediction_service.analyze_hcmc_dengue_with_notebook_and_search(
                    province="TP. Hồ Chí Minh",
                    experiment_summary=self.summary,
                    notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
                    force_refresh=True,
                )

                self.assertEqual(len(captured_calls), 1)
                call = captured_calls[0]
                cfg = call["config"]
                self.assertTrue(getattr(cfg, "tools", None))
                self.assertNotEqual(getattr(cfg, "response_mime_type", None), "application/json")

                prompt_txt = call["contents"]
                best_name = str((self.summary.get("best_model") or {}).get("name") or "")
                fc0_cases = str(round(float((self.summary.get("official_forecast") or [{}])[0].get("Ca dự báo") or 0)))
                for token in (best_name, fc0_cases, "Persistence (Lag-1)", "hcmc_dengue_forecasting_benchmark.ipynb"):
                    self.assertIn(token, prompt_txt)

                self.assertTrue(res["search_engine_used"])
                self.assertEqual(res["analysis_version"], ai_prediction_service.ANALYSIS_VERSION)
                self.assertIn("sốt xuất huyết TP.HCM mới nhất HCDC", res["search_queries"])
                urls = [s["url"] for s in res["search_sources"]]
                self.assertIn("https://hcdc.vn/ban-tin-sxh-tphcm", urls)
                self.assertIn("https://tuoitre.vn/ban-tin-sxh", urls)
                self.assertTrue(cache_path.exists())

            # Prose fallback test when Gemini does not return JSON
            prose_client = SimpleNamespace(models=_FakeModels(mode="prose"))
            with patch.object(ai_prediction_service, "NOTEBOOK_SEARCH_CACHE_FILE", cache_path), \
                 patch.object(ai_prediction_service, "mongo_data_service", offline_mongo), \
                 patch.object(ai_prediction_service, "_get_gemini_client", return_value=prose_client), \
                 patch.object(ai_prediction_service, "search_hcmc_dengue_news", return_value=fake_rss):
                res_prose = ai_prediction_service.analyze_hcmc_dengue_with_notebook_and_search(
                    province="TP. Hồ Chí Minh",
                    experiment_summary=self.summary,
                    notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
                    force_refresh=True,
                )
                self.assertTrue(res_prose["success"])
                self.assertIn("Đoạn văn xuôi ngắn gọn", res_prose["short_assessment"])
                self.assertEqual(len(res_prose["recommendations"]), 3)

    def test_stale_cache_invalidated_and_custom_scenario_does_not_overwrite(self):
        offline_mongo = SimpleNamespace(is_connected=False, db=None)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            nb_cache = tmp_dir / "nb_cache.json"
            existing_cache = tmp_dir / "existing_cache.json"

            # Legacy cache missing analysis_version
            nb_cache.write_text(json.dumps({"executive_summary": "old 5813"}), encoding="utf-8")
            with patch.object(ai_prediction_service, "NOTEBOOK_SEARCH_CACHE_FILE", nb_cache), \
                 patch.object(ai_prediction_service, "mongo_data_service", offline_mongo):
                self.assertIsNone(
                    ai_prediction_service.load_cached_notebook_assessment(experiment_summary=self.summary)
                )

            # Mismatched summary_generated_at should also invalidate cache
            nb_cache.write_text(
                json.dumps({
                    "analysis_version": ai_prediction_service.ANALYSIS_VERSION,
                    "short_assessment": "cached text",
                    "summary_generated_at": "1999-01-01T00:00:00",
                }),
                encoding="utf-8",
            )
            with patch.object(ai_prediction_service, "NOTEBOOK_SEARCH_CACHE_FILE", nb_cache), \
                 patch.object(ai_prediction_service, "mongo_data_service", offline_mongo):
                self.assertIsNone(
                    ai_prediction_service.load_cached_notebook_assessment(experiment_summary=self.summary)
                )

            # Expert epidemiological analysis must NOT overwrite existing-data or notebook caches
            sentinel = {"marker": "preserve_existing"}
            nb_sentinel = {"analysis_version": ai_prediction_service.ANALYSIS_VERSION, "short_assessment": "keep_me"}
            existing_cache.write_text(json.dumps(sentinel), encoding="utf-8")
            nb_cache.write_text(json.dumps(nb_sentinel), encoding="utf-8")
            expert_json = json.dumps({
                "analysis_title": "Phân tích Chuyên gia Dịch tễ — Bình Thạnh",
                "risk_level": "Cao – Cần can thiệp sớm",
                "urgency_level": "Tăng cường (trong 3–5 ngày)",
                "expert_summary": "Phân tích chuyên môn ổ dịch Bình Thạnh.",
                "transmission_analysis": "Tăng nhanh tại khu nhà trọ.",
                "severity_and_capacity_assessment": "Tỷ lệ ca nặng trong tầm kiểm soát.",
                "benchmark_comparison": "Phù hợp xu hướng nền.",
                "red_flags": ["Tăng > 50%"],
                "data_gaps": ["Thiếu týp virus"],
                "action_plan": {
                    "immediate_24_48h": ["A1", "A2", "A3"],
                    "short_term_1_2_weeks": ["B1", "B2", "B3"],
                    "clinical_and_community_guidance": ["C1", "C2", "C3"],
                },
                "search_corroboration": "",
            })
            fake_expert_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(text=expert_json))
            )
            with patch.object(ai_prediction_service, "CACHE_FILE", existing_cache), \
                 patch.object(ai_prediction_service, "NOTEBOOK_SEARCH_CACHE_FILE", nb_cache), \
                 patch.object(ai_prediction_service, "mongo_data_service", offline_mongo), \
                 patch.object(ai_prediction_service, "_get_gemini_client", return_value=fake_expert_client):
                ai_prediction_service.analyze_epidemiological_report(
                    {
                        "location": "Quận Bình Thạnh",
                        "period": "Tuần 48/2026",
                        "current_cases": 48,
                        "previous_cases": 22,
                        "severe_cases": 4,
                        "deaths": 0,
                        "active_outbreaks": 3,
                        "include_notebook_context": False,
                        "use_search_engine": False,
                    }
                )
                self.assertEqual(json.loads(existing_cache.read_text(encoding="utf-8")), sentinel)
                self.assertEqual(json.loads(nb_cache.read_text(encoding="utf-8")), nb_sentinel)

    def test_baseline_insight_and_ui_wiring(self):
        base = ai_prediction_service.build_notebook_baseline_insight(
            experiment_summary=self.summary,
            notebook_path=paths.DENGUE_EXPERIMENT_NOTEBOOK,
        )
        self.assertEqual(base["analysis_version"], ai_prediction_service.ANALYSIS_VERSION)
        self.assertTrue(len(base["short_assessment"]) > 60)
        self.assertEqual(len(base["recommendations"]), 3)
        self.assertTrue(len(base["objectivity_caveats"]) > 20)
        self.assertEqual(len(base["monthly_predictions"]), 3)

        for rel in (
            "src/paths.py",
            "src/ai_prediction_service.py",
            "src/ui_forecast_section.py",
            "src/dashboard.py",
        ):
            py_compile.compile(str(_ROOT / rel), doraise=True)

        ui_txt = (_ROOT / "src" / "ui_forecast_section.py").read_text(encoding="utf-8")
        for sym in (
            "analyze_hcmc_dengue_with_notebook_and_search",
            "build_notebook_baseline_insight",
            "short_assessment",
            "search_sources",
        ):
            self.assertIn(sym, ui_txt)


if __name__ == "__main__":
    unittest.main()
