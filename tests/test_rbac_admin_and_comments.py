"""
test_rbac_admin_and_comments.py
===============================
Unit tests cho:
1. Tài khoản Admin (`admin_hcdc`), phân quyền RBAC & cấp tài khoản (Bác sĩ, Quản lý Khu vực, Quản lý Phường/Xã).
2. Kiểm tra bảo vệ quyền hạn & không khóa/xóa Admin hoạt động cuối cùng.
3. Định vị không gian Point-in-Polygon (GeoJSON Phường/Quận/Ranh giới TP.HCM) & fallback văn bản.
4. Gộp, lọc đa tiêu chí & kiểm duyệt bình luận/phản hồi con đúng theo ranh giới tài khoản.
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

from src import geo_scope_service, map_pins_service  # noqa: E402
from src.booking.doctor_auth import (  # noqa: E402
    ADMIN_DEFAULT_PASSWORD_PLAIN,
    DoctorAuthService,
    ROLE_ADMIN,
    ROLE_AREA_MANAGER,
    ROLE_DOCTOR,
    ROLE_WARD_MANAGER,
    has_permission,
    is_admin,
)


def _rect_poly(min_lon, min_lat, max_lon, max_lat):
    return {
        "type": "Polygon",
        "coordinates": [[
            [min_lon, min_lat],
            [max_lon, min_lat],
            [max_lon, max_lat],
            [min_lon, max_lat],
            [min_lon, min_lat],
        ]],
    }


class TestRbacAdminAndComments(unittest.TestCase):
    def test_admin_login_provisioning_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            acc_file = Path(tmp) / "hcdc_accounts.json"
            svc = DoctorAuthService(accounts_file=acc_file)

            # 1. Admin login works
            ok, tok, admin_prof, err = svc.authenticate_account_detailed(
                "admin_hcdc", ADMIN_DEFAULT_PASSWORD_PLAIN, mongo_db=None
            )
            self.assertTrue(ok, err)
            self.assertIsNotNone(tok)
            self.assertTrue(is_admin(admin_prof))
            self.assertTrue(has_permission(admin_prof, "manage_accounts"))

            # 2. Admin creates doctor, area_manager (zone & districts), and ward_manager
            doc = svc.create_account(
                admin_prof,
                {
                    "username": "bs_new_test",
                    "password": "Password@123",
                    "full_name": "BS. Test Mới",
                    "role": ROLE_DOCTOR,
                    "scope_type": "city",
                },
                mongo_db=None,
            )
            self.assertEqual(doc.role, ROLE_DOCTOR)
            self.assertFalse(has_permission(doc, "manage_accounts"))

            area_mgr = svc.create_account(
                admin_prof,
                {
                    "username": "ql_trungtam",
                    "password": "Password@123",
                    "full_name": "Quản lý Khu Trung tâm",
                    "role": ROLE_AREA_MANAGER,
                    "scope_type": "area",
                    "managed_zone": "Khu Trung tâm",
                    "managed_districts": ["Quận 1", "Quận 3"],
                },
                mongo_db=None,
            )
            self.assertEqual(area_mgr.scope_type, "area")

            ward_mgr = svc.create_account(
                admin_prof,
                {
                    "username": "ql_p26_test",
                    "password": "Password@123",
                    "full_name": "Quản lý Phường 26",
                    "role": ROLE_WARD_MANAGER,
                    "scope_type": "ward",
                    "managed_wards": [{"district": "Bình Thạnh", "ward": "Phường 26"}],
                },
                mongo_db=None,
            )
            self.assertEqual(ward_mgr.scope_type, "ward")

            # Verify newly provisioned accounts persist & authenticate across service instances
            svc2 = DoctorAuthService(accounts_file=acc_file)
            self.assertIsNotNone(svc2.authenticate_doctor("bs_new_test", "Password@123", mongo_db=None))
            self.assertIsNotNone(svc2.authenticate_doctor("ql_trungtam", "Password@123", mongo_db=None))
            self.assertIsNotNone(svc2.authenticate_doctor("ql_p26_test", "Password@123", mongo_db=None))

            # 3. Non-admin cannot create/delete accounts
            with self.assertRaises(PermissionError):
                svc2.create_account(doc, {"username": "hack", "password": "Password@123", "full_name": "Hack", "role": ROLE_ADMIN})
            with self.assertRaises(PermissionError):
                svc2.delete_account(ward_mgr, "bs_new_test")

            # 4. Cannot deactivate/demote/delete last active admin
            with self.assertRaises(ValueError):
                svc2.update_account(admin_prof, "admin_hcdc", {"is_active": False}, mongo_db=None)
            with self.assertRaises(ValueError):
                svc2.update_account(admin_prof, "admin_hcdc", {"role": ROLE_DOCTOR}, mongo_db=None)
            with self.assertRaises(ValueError):
                svc2.delete_account(admin_prof, "admin_hcdc", mongo_db=None)

            # 5. Locking account prevents login
            svc2.update_account(admin_prof, "ql_p26_test", {"is_active": False}, mongo_db=None)
            ok_locked, _, _, err_locked = svc2.authenticate_account_detailed("ql_p26_test", "Password@123", mongo_db=None)
            self.assertFalse(ok_locked)
            self.assertIn("khóa", err_locked.lower())

            # 6. Reset password & self-change password
            self.assertTrue(svc2.reset_password(admin_prof, "bs_new_test", "Reset@456", mongo_db=None))
            self.assertIsNotNone(svc2.authenticate_doctor("bs_new_test", "Reset@456", mongo_db=None))
            self.assertTrue(svc2.change_own_password("bs_new_test", "Reset@456", "Mine@789", mongo_db=None))
            self.assertIsNotNone(svc2.authenticate_doctor("bs_new_test", "Mine@789", mongo_db=None))

            # 7. Validation enforces scope for area_manager & ward_manager
            with self.assertRaises(ValueError):
                svc2.create_account(admin_prof, {"username": "bad_area", "password": "Password@123", "full_name": "Bad", "role": ROLE_AREA_MANAGER, "scope_type": "area"})
            with self.assertRaises(ValueError):
                svc2.create_account(admin_prof, {"username": "bad_ward", "password": "Password@123", "full_name": "Bad", "role": ROLE_WARD_MANAGER, "scope_type": "ward"})

    def test_geo_scope_resolution_and_comment_filtering(self):
        wards_gj = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"district": "Bình Thạnh", "ward": "Phường 26", "is_ward_split": True},
                    "geometry": _rect_poly(106.70, 10.80, 106.72, 10.82),
                },
                {
                    "type": "Feature",
                    "properties": {"district": "Bình Thạnh", "ward": "Phường 14", "is_ward_split": True},
                    "geometry": _rect_poly(106.68, 10.80, 106.70, 10.82),
                },
            ],
        }
        districts_gj = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"district": "Quận 1"},
                    "geometry": _rect_poly(106.69, 10.76, 106.71, 10.79),
                }
            ],
        }

        g_p26 = geo_scope_service.resolve_pin_geography(10.81, 106.71, "", districts_gj=districts_gj, wards_gj=wards_gj)
        self.assertTrue(g_p26["within_hcmc_boundary"])
        self.assertEqual(g_p26["district"], "Bình Thạnh")
        self.assertEqual(g_p26["ward"], "Phường 26")

        g_q1 = geo_scope_service.resolve_pin_geography(10.775, 106.70, "", districts_gj=districts_gj, wards_gj=wards_gj)
        self.assertEqual(g_q1["district"], "Quận 1")

        # Outside HCMC boundary
        g_hn = geo_scope_service.resolve_pin_geography(21.0285, 105.8542, "Hà Nội", districts_gj=districts_gj, wards_gj=wards_gj)
        self.assertFalse(g_hn["within_hcmc_boundary"])

        # Text fallback
        g_txt = geo_scope_service.resolve_pin_geography(None, None, "Hẻm 123, P.26, Bình Thạnh")
        self.assertEqual(g_txt["district"], "Bình Thạnh")
        self.assertEqual(g_txt["ward"], "Phường 26")

        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            offline_mongo = SimpleNamespace(is_connected=False, db=None)
            with patch.object(map_pins_service, "LOCAL_PINS_FILE", tp / "pins.json"), \
                 patch.object(map_pins_service, "AUDIT_LOGS_FILE", tp / "audit.json"), \
                 patch.object(map_pins_service, "mongo_data_service", offline_mongo):

                p_bt26 = map_pins_service.add_pin(
                    10.81, 106.71, "Nước đọng nhiều muỗi", author="Dân BT26", area_name="P.26 Bình Thạnh",
                    geo_resolver_kwargs={"districts_gj": districts_gj, "wards_gj": wards_gj},
                )
                r_bt26_spam = map_pins_service.add_pin_reply(p_bt26["id"], "Spammer", "Vay tiền nhanh http://spam.test")
                p_bt14 = map_pins_service.add_pin(
                    10.81, 106.69, "Ổ lăng quăng gần chợ", author="Dân BT14", area_name="P.14 Bình Thạnh",
                    geo_resolver_kwargs={"districts_gj": districts_gj, "wards_gj": wards_gj},
                )
                p_q1 = map_pins_service.add_pin(
                    10.775, 106.70, "Cần phun thuốc Q1", author="Dân Q1", area_name="Quận 1",
                    geo_resolver_kwargs={"districts_gj": districts_gj, "wards_gj": wards_gj},
                )
                p_out = map_pins_service.add_pin(
                    21.0285, 105.8542, "Bình luận ngoài TP.HCM", author="Khách HN", area_name="Hà Nội",
                    geo_resolver_kwargs={"districts_gj": districts_gj, "wards_gj": wards_gj},
                )

                all_comments = map_pins_service.flatten_all_comments(map_pins_service.load_pins())
                admin_prof = {"role": ROLE_ADMIN, "scope_type": "all", "is_active": True}
                area_bt = {"role": ROLE_AREA_MANAGER, "scope_type": "area", "managed_districts": ["Bình Thạnh"], "is_active": True}
                ward_26 = {"role": ROLE_WARD_MANAGER, "scope_type": "ward", "managed_wards": [{"district": "Bình Thạnh", "ward": "Phường 26"}], "is_active": True}

                self.assertEqual(len(map_pins_service.filter_comments(all_comments, account_profile=admin_prof)), 5)
                self.assertEqual(
                    len(map_pins_service.filter_comments(all_comments, account_profile=admin_prof, boundary_filter="out_hcmc")),
                    1,
                )
                self.assertEqual(len(map_pins_service.filter_comments(all_comments, account_profile=area_bt)), 3)
                self.assertEqual(len(map_pins_service.filter_comments(all_comments, account_profile=ward_26)), 2)

                # Spam flag filter
                flagged = map_pins_service.filter_comments(all_comments, account_profile=ward_26, only_flagged=True)
                self.assertEqual(len(flagged), 1)
                self.assertEqual(flagged[0]["reply_id"], r_bt26_spam["id"])

                # Moderate single reply & bulk delete
                self.assertTrue(map_pins_service.moderate_pin_reply(p_bt26["id"], r_bt26_spam["id"], hidden=True, status="spam", actor="QL P26"))
                refreshed = map_pins_service.flatten_all_comments(map_pins_service.load_pins())
                hidden_only = map_pins_service.filter_comments(refreshed, account_profile=ward_26, status_filter="Đã ẩn")
                self.assertEqual(len(hidden_only), 1)

                del_n = map_pins_service.bulk_moderate_replies([(p_bt26["id"], r_bt26_spam["id"])], delete=True, actor="QL P26")
                self.assertEqual(del_n, 1)
                self.assertEqual(len(map_pins_service.filter_comments(map_pins_service.flatten_all_comments(map_pins_service.load_pins()), account_profile=ward_26)), 1)


if __name__ == "__main__":
    unittest.main()
