"""
src/booking/doctor_auth.py - Admin RBAC, Doctor & Scoped Account Management (SHA-256)
======================================================================================
Quản lý xác thực, phân quyền RBAC và cấp tài khoản cho:
1. Admin HCDC (`admin`): toàn quyền quản trị, cấp/khóa/sửa/xóa tài khoản, duyệt số liệu HCDC.
2. Bác sĩ / Cán bộ Y tế (`doctor`): giữ nguyên 4 tài khoản bác sĩ mặc định (`PREDEFINED_DOCTORS`).
3. Quản lý Khu vực theo ranh giới TP.HCM (`area_manager`): toàn TP.HCM, Cụm Khu vực, hoặc Quận/Huyện.
4. Quản lý Phường/Xã (`ward_manager`): giới hạn trong 1 hoặc nhiều Phường/Xã cụ thể.

Lưu trữ hai lớp: ưu tiên MongoDB collection `doctors` và fallback tệp JSON cục bộ
(`data/processed/hcdc_accounts.json`) khi mất kết nối MongoDB hoặc bật cache local.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

logger = logging.getLogger("booking.doctor_auth")

# Resolve default local accounts JSON file path safely
try:
    from .. import paths as _paths

    DEFAULT_ACCOUNTS_FILE: Path = getattr(
        _paths, "HCDC_ACCOUNTS_FILE", _paths.PROCESSED_DIR / "hcdc_accounts.json"
    )
except Exception:
    try:
        import paths as _paths

        DEFAULT_ACCOUNTS_FILE = getattr(
            _paths, "HCDC_ACCOUNTS_FILE", _paths.PROCESSED_DIR / "hcdc_accounts.json"
        )
    except Exception:
        DEFAULT_ACCOUNTS_FILE = (
            Path(__file__).resolve().parent.parent.parent / "data" / "processed" / "hcdc_accounts.json"
        )


def hash_password_sha256(password: str) -> str:
    """Mã hóa mật khẩu bằng thuật toán SHA-256 (SHA2)."""
    return hashlib.sha256(password.strip().encode("utf-8")).hexdigest()


# =============================================================================
# RBAC ROLES & PERMISSIONS
# =============================================================================
ROLE_ADMIN = "admin"
ROLE_DOCTOR = "doctor"
ROLE_AREA_MANAGER = "area_manager"
ROLE_WARD_MANAGER = "ward_manager"

VALID_ROLES = (ROLE_ADMIN, ROLE_DOCTOR, ROLE_AREA_MANAGER, ROLE_WARD_MANAGER)

ROLE_LABELS: Dict[str, str] = {
    ROLE_ADMIN: "🛡️ Quản trị viên (Admin HCDC)",
    ROLE_DOCTOR: "🩺 Bác sĩ / Cán bộ Y tế",
    ROLE_AREA_MANAGER: "🗺️ Quản lý Khu vực (Ranh giới TP.HCM)",
    ROLE_WARD_MANAGER: "🏘️ Quản lý Phường / Xã",
}

ALL_PERMISSIONS: Dict[str, str] = {
    "manage_accounts": "Tạo, phân quyền & quản lý tài khoản",
    "moderate_comments": "Quản lý, lọc, ẩn/xóa phản ánh & bình luận",
    "post_official_reply": "Đăng phản hồi chính thức gắn huy hiệu",
    "manage_clusters": "Điều phối ổ dịch & đội phun thuốc",
    "manage_data_export": "Nhập liệu Excel/GeoJSON & Xuất bản đồ/báo cáo",
    "manage_hcdc_updates": "Cấu hình & kích hoạt cập nhật dịch tễ HCDC",
    "approve_official_cases": "Duyệt áp dụng số liệu tuần mới vào dữ liệu chính thức",
    "view_audit_logs": "Xem nhật ký thao tác hệ thống (Audit Log)",
}

DEFAULT_ROLE_PERMISSIONS: Dict[str, List[str]] = {
    ROLE_ADMIN: list(ALL_PERMISSIONS.keys()),
    ROLE_DOCTOR: [
        "moderate_comments",
        "post_official_reply",
        "manage_clusters",
        "manage_data_export",
        "view_audit_logs",
    ],
    ROLE_AREA_MANAGER: [
        "moderate_comments",
        "post_official_reply",
        "manage_clusters",
        "manage_data_export",
        "view_audit_logs",
    ],
    ROLE_WARD_MANAGER: [
        "moderate_comments",
        "post_official_reply",
        "manage_clusters",
    ],
}


def _profile_attr(profile: Any, key: str, default: Any = None) -> Any:
    if profile is None:
        return default
    if isinstance(profile, dict):
        return profile.get(key, default)
    return getattr(profile, key, default)


def is_admin(profile: Any) -> bool:
    """Kiểm tra tài khoản có phải Admin đang hoạt động không."""
    if profile is None:
        return False
    active = bool(_profile_attr(profile, "is_active", True))
    role = str(_profile_attr(profile, "role", ROLE_DOCTOR) or ROLE_DOCTOR).strip().lower()
    return active and role == ROLE_ADMIN


def has_permission(profile: Any, permission: str) -> bool:
    """Kiểm tra tài khoản có quyền cụ thể `permission` hay không."""
    if profile is None:
        return False
    if not bool(_profile_attr(profile, "is_active", True)):
        return False
    role = str(_profile_attr(profile, "role", ROLE_DOCTOR) or ROLE_DOCTOR).strip().lower()
    if role == ROLE_ADMIN:
        return True
    perms = _profile_attr(profile, "permissions", None) or []
    return str(permission) in set(perms)


def get_role_label(profile: Any) -> str:
    """Trả về nhãn hiển thị vai trò kèm biểu tượng cho UI và huy hiệu bình luận."""
    if profile is None:
        return "Người dân"
    role = str(_profile_attr(profile, "role", ROLE_DOCTOR) or ROLE_DOCTOR).strip().lower()
    return ROLE_LABELS.get(role, ROLE_LABELS[ROLE_DOCTOR])


# =============================================================================
# PROFILE MODEL & PREDEFINED ACCOUNTS
# =============================================================================
class DoctorProfile(BaseModel):
    doctor_id: str
    username: str
    password_hash: str
    full_name: str
    title: str = "Cán bộ Y tế"
    specialty: str = "Y tế Dự phòng - Dịch tễ học"
    room: str = "HCDC TP.HCM"
    phone: str = ""
    email: str = ""
    avatar_url: str = ""
    created_at: str = ""
    # RBAC & Geographic Scope extensions (safe defaults for backward compatibility)
    role: str = ROLE_DOCTOR
    permissions: List[str] = Field(
        default_factory=lambda: list(DEFAULT_ROLE_PERMISSIONS[ROLE_DOCTOR])
    )
    scope_type: str = "city"  # "all" | "city" | "area" | "ward"
    managed_zone: str = ""
    managed_districts: List[str] = Field(default_factory=list)
    managed_wards: List[Dict[str, str]] = Field(default_factory=list)
    hospital: str = "Trung tâm Kiểm soát Bệnh tật TP.HCM"
    is_active: bool = True
    created_by: str = "system"
    updated_at: str = ""


DEFAULT_PASSWORD_PLAIN = "Bacsi@123"
DEFAULT_PASSWORD_HASH = hash_password_sha256(DEFAULT_PASSWORD_PLAIN)

ADMIN_DEFAULT_PASSWORD_PLAIN = (
    os.getenv("ADMIN_DEFAULT_PASSWORD", "AdminHCDC@2026").strip() or "AdminHCDC@2026"
)
ADMIN_DEFAULT_PASSWORD_HASH = hash_password_sha256(ADMIN_DEFAULT_PASSWORD_PLAIN)

# Keep exact 4 original doctors intact for backward compatibility with tests
PREDEFINED_DOCTORS: List[Dict[str, Any]] = [
    {
        "doctor_id": "doc_01",
        "username": "bs_nguyenvana",
        "password_hash": DEFAULT_PASSWORD_HASH,
        "full_name": "BS. CKI Nguyễn Văn A",
        "title": "Bác sĩ Chuyên khoa I",
        "specialty": "Bệnh Truyền Nhiễm & Sốt Xuất Huyết Dengue",
        "room": "Phòng 302, Tầng 3",
        "phone": "0903112233",
        "email": "dr.nguyenvana@clinic.vn",
        "avatar_url": "https://images.unsplash.com/photo-1622253692010-333f2da6031d?w=150&auto=format&fit=crop&q=80",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_DOCTOR,
        "permissions": list(DEFAULT_ROLE_PERMISSIONS[ROLE_DOCTOR]),
        "scope_type": "city",
        "managed_zone": "Toàn ranh giới TP.HCM",
        "managed_districts": [],
        "managed_wards": [],
        "hospital": "Trung tâm Kiểm soát Bệnh tật TP.HCM",
        "is_active": True,
        "created_by": "system",
    },
    {
        "doctor_id": "doc_02",
        "username": "bs_tranthib",
        "password_hash": DEFAULT_PASSWORD_HASH,
        "full_name": "BS. CKII Trần Thị B",
        "title": "Bác sĩ Chuyên khoa II",
        "specialty": "Truyền Nhiễm & Dịch Tễ Học Lâm Sàng",
        "room": "Phòng 304, Tầng 3",
        "phone": "0903223344",
        "email": "dr.tranthib@clinic.vn",
        "avatar_url": "https://images.unsplash.com/photo-1594824813589-3221e537c352?w=150&auto=format&fit=crop&q=80",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_DOCTOR,
        "permissions": list(DEFAULT_ROLE_PERMISSIONS[ROLE_DOCTOR]),
        "scope_type": "city",
        "managed_zone": "Toàn ranh giới TP.HCM",
        "managed_districts": [],
        "managed_wards": [],
        "hospital": "Trung tâm Kiểm soát Bệnh tật TP.HCM",
        "is_active": True,
        "created_by": "system",
    },
    {
        "doctor_id": "doc_03",
        "username": "bs_lehoangc",
        "password_hash": DEFAULT_PASSWORD_HASH,
        "full_name": "ThS. BS Lê Hoàng C",
        "title": "Thạc sĩ - Bác sĩ Điều trị",
        "specialty": "Hồi Sức Cấp Cứu Nhi & Sốt Xuất Huyết Nặng",
        "room": "Phòng 306, Tầng 3",
        "phone": "0903334455",
        "email": "dr.lehoangc@clinic.vn",
        "avatar_url": "https://images.unsplash.com/photo-1537368910025-700350fe46c7?w=150&auto=format&fit=crop&q=80",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_DOCTOR,
        "permissions": list(DEFAULT_ROLE_PERMISSIONS[ROLE_DOCTOR]),
        "scope_type": "city",
        "managed_zone": "Toàn ranh giới TP.HCM",
        "managed_districts": [],
        "managed_wards": [],
        "hospital": "Trung tâm Kiểm soát Bệnh tật TP.HCM",
        "is_active": True,
        "created_by": "system",
    },
    {
        "doctor_id": "doc_04",
        "username": "bs_phamminhd",
        "password_hash": DEFAULT_PASSWORD_HASH,
        "full_name": "BS. CKI Phạm Minh D",
        "title": "Bác sĩ Chuyên khoa I",
        "specialty": "Nội Tổng Quát & Chẩn Đoán Sớm Sốt Xuất Huyết",
        "room": "Phòng 308, Tầng 3",
        "phone": "0903445566",
        "email": "dr.phamminhd@clinic.vn",
        "avatar_url": "https://images.unsplash.com/photo-1612349317150-e413f6a5b16d?w=150&auto=format&fit=crop&q=80",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_DOCTOR,
        "permissions": list(DEFAULT_ROLE_PERMISSIONS[ROLE_DOCTOR]),
        "scope_type": "city",
        "managed_zone": "Toàn ranh giới TP.HCM",
        "managed_districts": [],
        "managed_wards": [],
        "hospital": "Trung tâm Kiểm soát Bệnh tật TP.HCM",
        "is_active": True,
        "created_by": "system",
    },
]

PREDEFINED_ADMIN_AND_SCOPED_ACCOUNTS: List[Dict[str, Any]] = [
    {
        "doctor_id": "admin_01",
        "username": "admin_hcdc",
        "password_hash": ADMIN_DEFAULT_PASSWORD_HASH,
        "full_name": "Quản trị viên Hệ thống HCDC",
        "title": "Quản trị viên Tối cao",
        "specialty": "Điều hành & Phân quyền Hệ thống Giám sát SXH",
        "room": "Phòng Điều hành Trung tâm",
        "phone": "02839234629",
        "email": "admin@hcdc.vn",
        "avatar_url": "",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_ADMIN,
        "permissions": list(ALL_PERMISSIONS.keys()),
        "scope_type": "all",
        "managed_zone": "",
        "managed_districts": [],
        "managed_wards": [],
        "hospital": "Trung tâm Kiểm soát Bệnh tật TP.HCM (HCDC)",
        "is_active": True,
        "created_by": "system",
    },
    {
        "doctor_id": "area_01",
        "username": "ql_khuvuc_dong",
        "password_hash": DEFAULT_PASSWORD_HASH,
        "full_name": "Cán bộ Quản lý Khu Đông",
        "title": "Quản lý Khu vực",
        "specialty": "Giám sát Dịch tễ & Điều phối Khu vực TP. Thủ Đức",
        "room": "Trung tâm Y tế TP. Thủ Đức",
        "phone": "0903556677",
        "email": "khudong@hcdc.vn",
        "avatar_url": "",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_AREA_MANAGER,
        "permissions": list(DEFAULT_ROLE_PERMISSIONS[ROLE_AREA_MANAGER]),
        "scope_type": "area",
        "managed_zone": "Khu Đông (TP. Thủ Đức)",
        "managed_districts": ["Thủ Đức"],
        "managed_wards": [],
        "hospital": "Trung tâm Y tế TP. Thủ Đức",
        "is_active": True,
        "created_by": "system",
    },
    {
        "doctor_id": "ward_01",
        "username": "ql_phuong_bt26",
        "password_hash": DEFAULT_PASSWORD_HASH,
        "full_name": "Cán bộ Quản lý Phường 26",
        "title": "Phụ trách Trạm Y tế Phường",
        "specialty": "Kiểm duyệt phản ánh & Dập dịch cấp Phường",
        "room": "Trạm Y tế Phường 26, Bình Thạnh",
        "phone": "0903667788",
        "email": "phuong26.bt@hcdc.vn",
        "avatar_url": "",
        "created_at": "2026-01-01T00:00:00",
        "role": ROLE_WARD_MANAGER,
        "permissions": list(DEFAULT_ROLE_PERMISSIONS[ROLE_WARD_MANAGER]),
        "scope_type": "ward",
        "managed_zone": "",
        "managed_districts": ["Bình Thạnh"],
        "managed_wards": [{"district": "Bình Thạnh", "ward": "Phường 26"}],
        "hospital": "Trạm Y tế Phường 26, Q. Bình Thạnh",
        "is_active": True,
        "created_by": "system",
    },
]

ALL_PREDEFINED_ACCOUNTS: List[Dict[str, Any]] = (
    PREDEFINED_ADMIN_AND_SCOPED_ACCOUNTS + PREDEFINED_DOCTORS
)


def _normalize_account_doc(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Chuẩn hóa document tài khoản cũ/mới để tương thích hoàn toàn với DoctorProfile."""
    doc = dict(raw)
    doc.pop("_id", None)
    role = str(doc.get("role") or ROLE_DOCTOR).strip().lower()
    if role not in VALID_ROLES:
        role = ROLE_DOCTOR
    doc["role"] = role
    if not isinstance(doc.get("permissions"), list) or (role == ROLE_ADMIN and not doc.get("permissions")):
        doc["permissions"] = list(DEFAULT_ROLE_PERMISSIONS[role])
    if role == ROLE_ADMIN:
        doc["permissions"] = list(ALL_PERMISSIONS.keys())
        doc["scope_type"] = "all"
    scope_type = str(doc.get("scope_type") or ("all" if role == ROLE_ADMIN else ("ward" if role == ROLE_WARD_MANAGER else ("area" if role == ROLE_AREA_MANAGER else "city")))).strip().lower()
    if scope_type not in ("all", "city", "area", "ward"):
        scope_type = "city"
    doc["scope_type"] = scope_type
    doc.setdefault("managed_zone", "")
    if not isinstance(doc.get("managed_districts"), list):
        doc["managed_districts"] = []
    if not isinstance(doc.get("managed_wards"), list):
        doc["managed_wards"] = []
    doc.setdefault("title", "Cán bộ Y tế")
    doc.setdefault("specialty", "Y tế Dự phòng - Dịch tễ học")
    doc.setdefault("room", "HCDC TP.HCM")
    doc.setdefault("phone", "")
    doc.setdefault("email", "")
    doc.setdefault("avatar_url", "")
    doc.setdefault("hospital", "Trung tâm Kiểm soát Bệnh tật TP.HCM")
    doc["is_active"] = bool(doc.get("is_active", True))
    doc.setdefault("created_by", "system")
    doc.setdefault("created_at", "")
    doc.setdefault("updated_at", "")
    return doc


def _doc_to_profile(doc: Dict[str, Any], *, mask_password: bool = True) -> DoctorProfile:
    norm = _normalize_account_doc(doc)
    if mask_password:
        norm["password_hash"] = "[PROTECTED_SHA256]"
    return DoctorProfile(**norm)


class DoctorAuthService:
    """Service xử lý Đăng nhập, Session Token, Phân quyền RBAC & Quản trị Tài khoản."""

    def __init__(self, accounts_file: Optional[Path] = None):
        self._active_sessions: Dict[str, Dict[str, Any]] = {}
        self.accounts_file: Path = Path(accounts_file) if accounts_file is not None else DEFAULT_ACCOUNTS_FILE
        self._doctors_cache: Dict[str, DoctorProfile] = {
            acc["username"].lower(): _doc_to_profile(acc, mask_password=False)
            for acc in ALL_PREDEFINED_ACCOUNTS
        }

    # ------------------------------------------------------------------
    # Persistence helpers (MongoDB `doctors` + local JSON fallback)
    # ------------------------------------------------------------------
    def _read_local_accounts(self) -> Tuple[Dict[str, Dict[str, Any]], set]:
        """Trả về (active_records_by_username, deleted_usernames)."""
        records: Dict[str, Dict[str, Any]] = {}
        deleted: set = set()
        if not self.accounts_file or not self.accounts_file.exists():
            return records, deleted
        try:
            payload = json.loads(self.accounts_file.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and "accounts" in payload:
                acc_list = payload.get("accounts") or []
                deleted = {str(u).strip().lower() for u in (payload.get("deleted_usernames") or []) if u}
            elif isinstance(payload, list):
                acc_list = payload
            else:
                acc_list = []
            for item in acc_list:
                if isinstance(item, dict) and item.get("username"):
                    uname = str(item["username"]).strip().lower()
                    records[uname] = _normalize_account_doc(item)
        except Exception as exc:
            logger.warning("Không đọc được file tài khoản cục bộ %s: %s", self.accounts_file, exc)
        return records, deleted

    def _write_local_accounts(self, records: Dict[str, Dict[str, Any]], deleted: set) -> None:
        if not self.accounts_file:
            return
        try:
            self.accounts_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "accounts": list(records.values()),
                "deleted_usernames": sorted(deleted),
                "updated_at": datetime.now().isoformat(),
            }
            self.accounts_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning("Không ghi được file tài khoản cục bộ %s: %s", self.accounts_file, exc)

    def _load_all_account_docs(self, mongo_db=None) -> Dict[str, Dict[str, Any]]:
        """Tải toàn bộ tài khoản (Predefined -> Local JSON -> MongoDB override)."""
        merged: Dict[str, Dict[str, Any]] = {
            acc["username"].lower(): _normalize_account_doc(acc)
            for acc in ALL_PREDEFINED_ACCOUNTS
        }
        local_recs, local_deleted = self._read_local_accounts()
        for uname in local_deleted:
            merged.pop(uname, None)
        for uname, doc in local_recs.items():
            if uname not in local_deleted:
                merged[uname] = doc

        if mongo_db is not None:
            try:
                mongo_docs = list(mongo_db.doctors.find({}, {"_id": 0}))
                for item in mongo_docs:
                    if isinstance(item, dict) and item.get("username"):
                        uname = str(item["username"]).strip().lower()
                        if item.get("_deleted"):
                            merged.pop(uname, None)
                        else:
                            merged[uname] = _normalize_account_doc(item)
            except Exception as exc:
                logger.warning("Lỗi đọc MongoDB doctors: %s", exc)

        return merged

    def _save_account_doc(self, doc: Dict[str, Any], mongo_db=None) -> None:
        norm = _normalize_account_doc(doc)
        uname = norm["username"].strip().lower()
        norm["username"] = uname

        if mongo_db is not None:
            try:
                save_payload = dict(norm)
                save_payload["_deleted"] = False
                mongo_db.doctors.replace_one({"username": uname}, save_payload, upsert=True)
            except Exception as exc:
                logger.warning("Không lưu được tài khoản '%s' lên MongoDB: %s", uname, exc)

        # Always keep local cache synced when MongoDB unavailable or local file already used
        if mongo_db is None or self.accounts_file.exists():
            local_recs, local_deleted = self._read_local_accounts()
            local_recs[uname] = norm
            local_deleted.discard(uname)
            self._write_local_accounts(local_recs, local_deleted)

        self._doctors_cache[uname] = _doc_to_profile(norm, mask_password=False)

    def _delete_account_doc(self, username: str, mongo_db=None) -> None:
        uname = username.strip().lower()
        if mongo_db is not None:
            try:
                if any(a["username"].lower() == uname for a in ALL_PREDEFINED_ACCOUNTS):
                    mongo_db.doctors.update_one(
                        {"username": uname},
                        {"$set": {"_deleted": True, "is_active": False}},
                        upsert=True,
                    )
                else:
                    mongo_db.doctors.delete_one({"username": uname})
            except Exception as exc:
                logger.warning("Không xóa được tài khoản '%s' trên MongoDB: %s", uname, exc)

        if mongo_db is None or self.accounts_file.exists():
            local_recs, local_deleted = self._read_local_accounts()
            local_recs.pop(uname, None)
            local_deleted.add(uname)
            self._write_local_accounts(local_recs, local_deleted)

        self._doctors_cache.pop(uname, None)

    def seed_doctors_to_mongo(self, mongo_db) -> None:
        """Đồng bộ tài khoản Admin, Bác sĩ & Quản lý phạm vi mẫu vào MongoDB `doctors`."""
        if mongo_db is None:
            return
        try:
            for acc in ALL_PREDEFINED_ACCOUNTS:
                mongo_db.doctors.update_one(
                    {"username": acc["username"].lower()},
                    {"$setOnInsert": _normalize_account_doc(acc)},
                    upsert=True,
                )
            logger.info(
                "Đã đồng bộ %d tài khoản (Admin/Bác sĩ/Quản lý khu vực & phường) vào MongoDB collection 'doctors'.",
                len(ALL_PREDEFINED_ACCOUNTS),
            )
        except Exception as e:
            logger.error("Lỗi khi đồng bộ tài khoản lên MongoDB: %s", e)

    # ------------------------------------------------------------------
    # Authentication & Session Management
    # ------------------------------------------------------------------
    def authenticate_account_detailed(
        self, username: str, password_plain: str, mongo_db=None
    ) -> Tuple[bool, Optional[str], Optional[DoctorProfile], str]:
        """Xác thực đăng nhập và trả về (ok, token, profile, error_message)."""
        clean_user = (username or "").strip().lower()
        if not clean_user or not password_plain:
            return False, None, None, "Vui lòng nhập đầy đủ tên đăng nhập và mật khẩu."

        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        account_data = all_docs.get(clean_user)
        if not account_data:
            return False, None, None, "Sai tên đăng nhập hoặc mật khẩu."

        pass_hash = hash_password_sha256(password_plain)
        if account_data.get("password_hash") != pass_hash:
            return False, None, None, "Sai tên đăng nhập hoặc mật khẩu."

        if not bool(account_data.get("is_active", True)):
            return False, None, None, "Tài khoản đã bị tạm khóa bởi Quản trị viên."

        session_token = f"doc_sec_{uuid.uuid4().hex}"
        doc_profile = _doc_to_profile(account_data, mask_password=True)
        self._active_sessions[session_token] = {
            "doctor": doc_profile,
            "logged_in_at": datetime.now().isoformat(),
        }
        return True, session_token, doc_profile, ""

    def authenticate_doctor(
        self, username: str, password_plain: str, mongo_db=None
    ) -> Optional[Tuple[str, DoctorProfile]]:
        """Xác thực đăng nhập (tương thích ngược trả về `(token, DoctorProfile)` hoặc `None`)."""
        ok, token, profile, _err = self.authenticate_account_detailed(
            username, password_plain, mongo_db=mongo_db
        )
        if ok and token and profile:
            return token, profile
        return None

    def get_doctor_from_token(self, token: str) -> Optional[DoctorProfile]:
        """Lấy thông tin tài khoản từ Session Token."""
        if not token:
            return None
        session = self._active_sessions.get(token.strip())
        if session:
            return session["doctor"]
        return None

    def logout_doctor(self, token: str) -> bool:
        """Đăng xuất và hủy Session Token."""
        if token in self._active_sessions:
            del self._active_sessions[token]
            return True
        return False

    # ------------------------------------------------------------------
    # Admin Account Provisioning & RBAC CRUD
    # ------------------------------------------------------------------
    def _require_admin_actor(self, actor: Any) -> str:
        if not has_permission(actor, "manage_accounts"):
            raise PermissionError("Bạn không có quyền quản trị tài khoản và phân quyền.")
        return str(_profile_attr(actor, "username", None) or _profile_attr(actor, "full_name", "admin"))

    @staticmethod
    def _count_active_admins(all_docs: Dict[str, Dict[str, Any]], exclude_username: str = "") -> int:
        ex = exclude_username.strip().lower()
        return sum(
            1
            for uname, d in all_docs.items()
            if uname != ex and d.get("role") == ROLE_ADMIN and bool(d.get("is_active", True))
        )

    @staticmethod
    def _validate_scope_for_role(
        role: str,
        scope_type: str,
        managed_zone: str,
        managed_districts: List[str],
        managed_wards: List[Dict[str, str]],
    ) -> Tuple[str, str, List[str], List[Dict[str, str]]]:
        zone = (managed_zone or "").strip()
        dists = [str(d).strip() for d in (managed_districts or []) if str(d).strip()]
        wards: List[Dict[str, str]] = []
        for item in managed_wards or []:
            if isinstance(item, dict) and str(item.get("ward", "")).strip():
                wards.append(
                    {
                        "district": str(item.get("district", "")).strip(),
                        "ward": str(item.get("ward", "")).strip(),
                    }
                )

        if role == ROLE_ADMIN:
            return "all", "", [], []

        if role == ROLE_AREA_MANAGER:
            st_eff = scope_type if scope_type in ("city", "area") else "area"
            if st_eff == "city":
                return "city", zone or "Toàn ranh giới TP.HCM", [], []
            if not zone and not dists:
                raise ValueError(
                    "Vui lòng chọn Cụm Khu vực hoặc ít nhất một Quận/Huyện cho Quản lý Khu vực."
                )
            return "area", zone, sorted(set(dists)), []

        if role == ROLE_WARD_MANAGER:
            if not wards:
                raise ValueError("Vui lòng chọn ít nhất một Phường/Xã cho Quản lý cấp Phường.")
            ward_dists = sorted({w["district"] for w in wards if w.get("district")} | set(dists))
            return "ward", "", ward_dists, wards

        # ROLE_DOCTOR
        st_eff = scope_type if scope_type in ("city", "area", "ward") else "city"
        if st_eff == "city":
            return "city", zone or "Toàn ranh giới TP.HCM", [], []
        return st_eff, zone, sorted(set(dists)), wards

    def list_accounts(self, mongo_db=None, include_inactive: bool = True) -> List[DoctorProfile]:
        """Lấy danh sách tất cả tài khoản (đã ẩn password_hash)."""
        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        role_order = {ROLE_ADMIN: 0, ROLE_DOCTOR: 1, ROLE_AREA_MANAGER: 2, ROLE_WARD_MANAGER: 3}
        profiles = [
            _doc_to_profile(doc, mask_password=True)
            for doc in all_docs.values()
            if include_inactive or bool(doc.get("is_active", True))
        ]
        profiles.sort(key=lambda p: (role_order.get(p.role, 9), p.username))
        return profiles

    def create_account(
        self, actor: Any, data: Dict[str, Any], mongo_db=None
    ) -> DoctorProfile:
        """Admin tạo mới tài khoản Bác sĩ / Quản lý Khu vực / Quản lý Phường / Admin."""
        actor_name = self._require_admin_actor(actor)
        username = str(data.get("username") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,31}", username):
            raise ValueError(
                "Tên đăng nhập phải dài 3–32 ký tự, chỉ gồm chữ thường không dấu, số, dấu '_' hoặc '-'."
            )
        password_plain = str(data.get("password") or "").strip()
        if len(password_plain) < 6:
            raise ValueError("Mật khẩu phải có ít nhất 6 ký tự.")

        full_name = str(data.get("full_name") or "").strip()
        if not full_name:
            raise ValueError("Họ tên không được để trống.")

        role = str(data.get("role") or ROLE_DOCTOR).strip().lower()
        if role not in VALID_ROLES:
            raise ValueError(f"Vai trò không hợp lệ: {role}")

        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        if username in all_docs:
            raise ValueError(f"Tên đăng nhập '{username}' đã tồn tại.")

        scope_type, zone, dists, wards = self._validate_scope_for_role(
            role=role,
            scope_type=str(data.get("scope_type") or ("all" if role == ROLE_ADMIN else ("ward" if role == ROLE_WARD_MANAGER else ("area" if role == ROLE_AREA_MANAGER else "city")))),
            managed_zone=str(data.get("managed_zone") or ""),
            managed_districts=list(data.get("managed_districts") or []),
            managed_wards=list(data.get("managed_wards") or []),
        )

        raw_perms = data.get("permissions")
        if role == ROLE_ADMIN:
            perms = list(ALL_PERMISSIONS.keys())
        elif isinstance(raw_perms, list):
            perms = [p for p in raw_perms if p in ALL_PERMISSIONS]
        else:
            perms = list(DEFAULT_ROLE_PERMISSIONS[role])

        now_iso = datetime.now().isoformat()
        doc: Dict[str, Any] = {
            "doctor_id": f"{role[:3]}_{uuid.uuid4().hex[:6]}",
            "username": username,
            "password_hash": hash_password_sha256(password_plain),
            "full_name": full_name,
            "title": str(data.get("title") or ROLE_LABELS.get(role, "Cán bộ Y tế")).strip(),
            "specialty": str(data.get("specialty") or "Y tế Dự phòng - Dịch tễ học").strip(),
            "room": str(data.get("room") or "HCDC TP.HCM").strip(),
            "phone": str(data.get("phone") or "").strip(),
            "email": str(data.get("email") or "").strip(),
            "avatar_url": str(data.get("avatar_url") or "").strip(),
            "hospital": str(data.get("hospital") or "Trung tâm Kiểm soát Bệnh tật TP.HCM").strip(),
            "role": role,
            "permissions": perms,
            "scope_type": scope_type,
            "managed_zone": zone,
            "managed_districts": dists,
            "managed_wards": wards,
            "is_active": bool(data.get("is_active", True)),
            "created_by": actor_name,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        self._save_account_doc(doc, mongo_db=mongo_db)
        return _doc_to_profile(doc, mask_password=True)

    def update_account(
        self, actor: Any, username: str, updates: Dict[str, Any], mongo_db=None
    ) -> DoctorProfile:
        """Admin cập nhật thông tin, vai trò, phạm vi ranh giới, quyền & trạng thái khóa."""
        self._require_admin_actor(actor)
        uname = (username or "").strip().lower()
        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        if uname not in all_docs:
            raise ValueError(f"Không tìm thấy tài khoản '{uname}'.")

        doc = dict(all_docs[uname])
        new_role = str(updates.get("role", doc.get("role", ROLE_DOCTOR))).strip().lower()
        if new_role not in VALID_ROLES:
            raise ValueError(f"Vai trò không hợp lệ: {new_role}")
        new_active = bool(updates.get("is_active", doc.get("is_active", True)))

        # Protect the last active admin account
        if doc.get("role") == ROLE_ADMIN and (new_role != ROLE_ADMIN or not new_active):
            if self._count_active_admins(all_docs, exclude_username=uname) == 0:
                raise ValueError("Không thể hạ quyền hoặc khóa tài khoản Admin hoạt động cuối cùng.")

        scope_type, zone, dists, wards = self._validate_scope_for_role(
            role=new_role,
            scope_type=str(updates.get("scope_type", doc.get("scope_type", "city"))),
            managed_zone=str(updates.get("managed_zone", doc.get("managed_zone", ""))),
            managed_districts=list(updates.get("managed_districts", doc.get("managed_districts", []))),
            managed_wards=list(updates.get("managed_wards", doc.get("managed_wards", []))),
        )

        for field_name in ("full_name", "title", "specialty", "hospital", "room", "phone", "email", "avatar_url"):
            if field_name in updates and updates[field_name] is not None:
                val = str(updates[field_name]).strip()
                if field_name == "full_name" and not val:
                    raise ValueError("Họ tên không được để trống.")
                doc[field_name] = val

        doc["role"] = new_role
        doc["is_active"] = new_active
        doc["scope_type"] = scope_type
        doc["managed_zone"] = zone
        doc["managed_districts"] = dists
        doc["managed_wards"] = wards

        if new_role == ROLE_ADMIN:
            doc["permissions"] = list(ALL_PERMISSIONS.keys())
        elif "permissions" in updates and isinstance(updates["permissions"], list):
            doc["permissions"] = [p for p in updates["permissions"] if p in ALL_PERMISSIONS]

        doc["updated_at"] = datetime.now().isoformat()
        self._save_account_doc(doc, mongo_db=mongo_db)
        return _doc_to_profile(doc, mask_password=True)

    def reset_password(
        self, actor: Any, username: str, new_password_plain: str, mongo_db=None
    ) -> bool:
        """Admin đặt lại mật khẩu cho bất kỳ tài khoản nào."""
        self._require_admin_actor(actor)
        uname = (username or "").strip().lower()
        new_pw = str(new_password_plain or "").strip()
        if len(new_pw) < 6:
            raise ValueError("Mật khẩu mới phải có ít nhất 6 ký tự.")
        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        if uname not in all_docs:
            raise ValueError(f"Không tìm thấy tài khoản '{uname}'.")
        doc = dict(all_docs[uname])
        doc["password_hash"] = hash_password_sha256(new_pw)
        doc["updated_at"] = datetime.now().isoformat()
        self._save_account_doc(doc, mongo_db=mongo_db)
        return True

    def change_own_password(
        self, username: str, old_password_plain: str, new_password_plain: str, mongo_db=None
    ) -> bool:
        """Người dùng tự đổi mật khẩu của chính mình sau khi xác thực mật khẩu cũ."""
        uname = (username or "").strip().lower()
        new_pw = str(new_password_plain or "").strip()
        if len(new_pw) < 6:
            raise ValueError("Mật khẩu mới phải có ít nhất 6 ký tự.")
        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        if uname not in all_docs:
            raise ValueError("Không tìm thấy tài khoản.")
        doc = dict(all_docs[uname])
        if doc.get("password_hash") != hash_password_sha256(old_password_plain or ""):
            raise ValueError("Mật khẩu hiện tại không chính xác.")
        doc["password_hash"] = hash_password_sha256(new_pw)
        doc["updated_at"] = datetime.now().isoformat()
        self._save_account_doc(doc, mongo_db=mongo_db)
        return True

    def delete_account(self, actor: Any, username: str, mongo_db=None) -> bool:
        """Admin xóa tài khoản (chặn tự xóa bản thân & xóa Admin hoạt động cuối cùng)."""
        actor_uname = str(_profile_attr(actor, "username", "") or "").strip().lower()
        self._require_admin_actor(actor)
        uname = (username or "").strip().lower()
        if uname == actor_uname:
            raise ValueError("Bạn không thể tự xóa chính tài khoản đang đăng nhập.")
        all_docs = self._load_all_account_docs(mongo_db=mongo_db)
        if uname not in all_docs:
            raise ValueError(f"Không tìm thấy tài khoản '{uname}'.")
        if all_docs[uname].get("role") == ROLE_ADMIN:
            if self._count_active_admins(all_docs, exclude_username=uname) == 0:
                raise ValueError("Không thể xóa tài khoản Admin hoạt động cuối cùng.")
        self._delete_account_doc(uname, mongo_db=mongo_db)
        return True

    def list_public_doctors(self) -> List[Dict[str, Any]]:
        """Lấy danh sách thông tin công khai của 4 bác sĩ (tương thích ngược)."""
        return [
            {
                "doctor_id": doc["doctor_id"],
                "username": doc["username"],
                "full_name": doc["full_name"],
                "title": doc["title"],
                "specialty": doc["specialty"],
                "room": doc["room"],
                "avatar_url": doc["avatar_url"],
                "default_password": DEFAULT_PASSWORD_PLAIN,
            }
            for doc in PREDEFINED_DOCTORS
        ]


doctor_auth_service = DoctorAuthService()
