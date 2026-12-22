"""
test_hcdc_epidemic_updater.py
=============================
Unit tests cho dịch vụ tự động cập nhật diễn biến dịch sốt xuất huyết HCDC TP.HCM:
1. Parser Regex tiếng Việt trích xuất tuần dịch tễ, số ca tuần, tích lũy, % tăng/giảm, quận/huyện.
2. Thu thập đa nguồn có mock, khử trùng lặp, xếp hạng uy tín & tạo hàng đợi bản nháp.
3. Chịu lỗi an toàn khi mất mạng hoàn toàn.
4. Cấu hình lịch tự động & Admin duyệt 1 chạm ghi nhận vào `hcmc_official_cases`.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

from src import hcdc_epidemic_updater, hcmc_official_cases_service, map_pins_service  # noqa: E402


class TestHcdcEpidemicUpdater(unittest.TestCase):
    def test_parse_vietnamese_hcdc_bulletin_text(self):
        sample_up = (
            "TP.HCM tuần 48 ghi nhận 1.842 ca mắc sốt xuất huyết, tăng 18,5% so với trung bình 4 tuần trước",
            "Từ đầu năm đến nay tích lũy 53.335 ca mắc, tập trung cao tại Bình Thạnh, Thủ Đức và Q.7.",
        )
        m_up = hcdc_epidemic_updater.parse_hcdc_metrics_from_text(sample_up[0], sample_up[1], "02/12/2026")
        self.assertEqual(m_up["epi_week"], 48)
        self.assertEqual(m_up["year"], 2026)
        self.assertEqual(m_up["weekly_cases"], 1842)
        self.assertEqual(m_up["ytd_cumulative"], 53335)
        self.assertAlmostEqual(m_up["pct_vs_4w_avg"], 18.5, places=1)
        self.assertIn("Bình Thạnh", m_up["hotspot_areas"])
        self.assertIn("Thủ Đức", m_up["hotspot_areas"])
        self.assertIn("Quận 7", m_up["hotspot_areas"])

        sample_down = (
            "HCDC: Tuần 10/2026 TP.HCM có 315 ca sốt xuất huyết mới, giảm 12,4% so với tuần trước",
            "Tổng cộng dồn 4.120 ca.",
        )
        m_dn = hcdc_epidemic_updater.parse_hcdc_metrics_from_text(sample_down[0], sample_down[1], "10/03/2026")
        self.assertEqual(m_dn["epi_week"], 10)
        self.assertEqual(m_dn["weekly_cases"], 315)
        self.assertEqual(m_dn["ytd_cumulative"], 4120)
        self.assertAlmostEqual(m_dn["pct_vs_4w_avg"], -12.4, places=1)
        self.assertIn("giảm", m_dn["alert_level"].lower())

    def test_update_runner_offline_resilience_and_admin_approve(self):
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            state_file = tp / "hcdc_updates.json"
            overlay_file = tp / "hcmc_overlay.json"
            audit_file = tp / "audit.json"
            offline_mongo = SimpleNamespace(is_connected=False, db=None)

            mock_bulletin = [
                {
                    "id": "b1",
                    "title": "HCDC TP.HCM tuần 49/2026 ghi nhận 1.450 ca mắc sốt xuất huyết",
                    "snippet": "Tích lũy 54.785 ca tại Bình Thạnh và Gò Vấp, tăng 9,2%.",
                    "url": "https://hcdc.vn/thong-bao-tuan-49-2026",
                    "source": "HCDC TP.HCM (hcdc.vn)",
                    "source_key": "hcdc_direct",
                    "published_at": "08/12/2026",
                    "authority": 40,
                    "metrics": hcdc_epidemic_updater.parse_hcdc_metrics_from_text(
                        "HCDC TP.HCM tuần 49/2026 ghi nhận 1.450 ca mắc sốt xuất huyết",
                        "Tích lũy 54.785 ca tại Bình Thạnh và Gò Vấp, tăng 9,2%.",
                        "08/12/2026",
                    ),
                }
            ]

            with patch.object(hcdc_epidemic_updater, "mongo_data_service", offline_mongo), \
                 patch.object(hcmc_official_cases_service, "mongo_data_service", offline_mongo), \
                 patch.object(map_pins_service, "mongo_data_service", offline_mongo), \
                 patch.object(map_pins_service, "AUDIT_LOGS_FILE", audit_file):

                # 1. Offline resilience (all fetchers return empty)
                with patch.object(hcdc_epidemic_updater, "fetch_hcdc_direct_bulletins", return_value=[]), \
                     patch.object(hcdc_epidemic_updater, "fetch_soyte_direct_bulletins", return_value=[]), \
                     patch.object(hcdc_epidemic_updater, "fetch_rss_hcdc_bulletins", return_value=[]):
                    st_off = hcdc_epidemic_updater.run_hcdc_update_now(actor="Test", state_file=state_file)
                    self.assertEqual(st_off["last_status"], "offline_fallback")
                    self.assertIn("latest_brief", st_off)

                # 2. Successful fetch creates bulletin + pending draft
                with patch.object(hcdc_epidemic_updater, "fetch_hcdc_direct_bulletins", return_value=mock_bulletin), \
                     patch.object(hcdc_epidemic_updater, "fetch_soyte_direct_bulletins", return_value=[]), \
                     patch.object(hcdc_epidemic_updater, "fetch_rss_hcdc_bulletins", return_value=mock_bulletin):
                    st_ok = hcdc_epidemic_updater.run_hcdc_update_now(actor="Admin HCDC", state_file=state_file)
                    self.assertEqual(st_ok["last_status"], "success")
                    self.assertEqual(len(st_ok["bulletins"]), 1)  # deduplicated
                    self.assertEqual(len(st_ok["pending_drafts"]), 1)
                    draft = st_ok["pending_drafts"][0]
                    self.assertEqual(draft["epi_week"], 49)
                    self.assertEqual(draft["weekly_cases"], 1450)
                    self.assertEqual(draft["ytd_cumulative"], 54785)

                # 3. Config update persists
                st_cfg = hcdc_epidemic_updater.update_scheduler_config(
                    actor="Admin HCDC",
                    auto_enabled=True,
                    interval_hours=3,
                    sources=["hcdc_direct", "rss_hcdc"],
                    state_file=state_file,
                )
                self.assertEqual(st_cfg["config"]["interval_hours"], 3)

                # 4. Admin 1-click approve upserts official week cleanly
                app_res = hcdc_epidemic_updater.approve_official_draft(
                    draft["id"],
                    actor="Admin HCDC",
                    override_year=2026,
                    override_month=12,
                    override_week=49,
                    override_cases=1450,
                    override_cum=54785,
                    state_file=state_file,
                    overlay_path=overlay_file,
                )
                self.assertEqual(app_res["draft"]["status"], "approved")
                self.assertTrue(overlay_file.exists())

                upserted_ds = app_res["upsert_result"]["dataset"]
                dec26 = hcmc_official_cases_service.get_hcmc_month_case_summary(2026, 12, dataset=upserted_ds)
                self.assertTrue(dec26["has_data"])
                self.assertEqual(dec26["cases"], 1450)
                self.assertEqual(dec26["ytd_cumulative"], 54785)


if __name__ == "__main__":
    unittest.main()
