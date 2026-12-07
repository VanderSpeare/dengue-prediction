"""
map_pins_service.py - Persistence for User Map Pins & Community Comments
========================================================================
Lưu trữ và truy xuất các điểm ghim trên bản đồ kèm ý kiến / bình luận
của người dân về tình hình dịch sốt xuất huyết tại khu vực.
Ưu tiên lưu trên MongoDB (collection `map_pins`) và luôn đồng bộ fallback
về tệp JSON cục bộ (`data/processed/map_pins.json`) khi mất kết nối.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from . import paths
    from .mongo_data_service import mongo_data_service
except ImportError:
    import paths
    from mongo_data_service import mongo_data_service

logger = logging.getLogger("map_pins_service")

LOCAL_PINS_FILE: Path = getattr(paths, "PROCESSED_DIR", Path("data/processed")) / "map_pins.json"
COLLECTION_NAME = "map_pins"

CLUSTER_ACTIONS_FILE: Path = getattr(
    paths,
    "CLUSTER_ACTIONS_FILE",
    getattr(paths, "PROCESSED_DIR", Path("data/processed")) / "cluster_actions.json",
)
CLUSTER_COLLECTION_NAME = "cluster_actions"

PIN_STATUS_OPTIONS: Dict[str, str] = {
    "pending": "⏳ Chờ xác minh",
    "verified": "✅ Đã xác minh ổ dịch",
    "spraying": "🚒 Đang điều phối phun thuốc",
    "resolved": "🛡️ Đã xử lý / An toàn",
    "spam": "🚫 Nghi spam / Trùng lặp",
}

DISPATCH_TEAMS: List[str] = [
    "Đội cơ động chống dịch HCDC",
    "Đội phun hóa chất Quận/Huyện",
    "Trạm Y tế Phường/Xã",
    "Đội giám sát véc-tơ cộng đồng",
]


def _normalize_pin_record(pin: Dict[str, Any]) -> Dict[str, Any]:
    """Đảm bảo mọi bản ghi pin cũ/mới đều có đủ các trường trạng thái quản lý dịch."""
    item = dict(pin)
    st_code = item.get("status") or "pending"
    if st_code not in PIN_STATUS_OPTIONS:
        st_code = "pending"
    item["status"] = st_code
    item["status_label"] = item.get("status_label") or PIN_STATUS_OPTIONS[st_code]
    item.setdefault("verified_by", "")
    item.setdefault("assigned_team", "")
    item.setdefault("action_note", "")
    item.setdefault("updated_at", item.get("created_at", ""))
    item["upvotes"] = int(item.get("upvotes") or 0)
    item["downvotes"] = int(item.get("downvotes") or 0)
    if not isinstance(item.get("replies"), list):
        item["replies"] = []
    if not isinstance(item.get("history"), list):
        item["history"] = []
    item["hidden"] = bool(item.get("hidden", False))
    item.setdefault("image_b64", "")
    return item


def _should_write_local() -> bool:
    """Chỉ ghi file JSON cục bộ khi mất kết nối MongoDB hoặc bật MONGO_WRITE_LOCAL_CACHE."""
    if getattr(mongo_data_service, "is_connected", False) and getattr(mongo_data_service, "db", None) is not None:
        return bool(getattr(mongo_data_service, "write_local_cache", False))
    return True


def _read_local_pins() -> List[Dict[str, Any]]:
    if not LOCAL_PINS_FILE.exists():
        return []
    try:
        data = json.loads(LOCAL_PINS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning("Không đọc được %s: %s", LOCAL_PINS_FILE, exc)
        return []


def _write_local_pins(pins: List[Dict[str, Any]]) -> None:
    if not _should_write_local():
        return
    try:
        LOCAL_PINS_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_PINS_FILE.write_text(
            json.dumps(pins, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Không ghi được %s: %s", LOCAL_PINS_FILE, exc)


def load_pins() -> List[Dict[str, Any]]:
    """Tải danh sách điểm ghim & bình luận (ưu tiên MongoDB, fallback JSON cục bộ)."""
    if mongo_data_service.is_connected and mongo_data_service.db is not None:
        try:
            docs = list(
                mongo_data_service.db[COLLECTION_NAME]
                .find({}, {"_id": 0})
                .sort("created_at", -1)
            )
            if docs:
                normalized = [_normalize_pin_record(d) for d in docs]
                if _should_write_local():
                    _write_local_pins(normalized)
                return normalized
            # Nếu MongoDB chưa có dữ liệu nhưng local có, đồng bộ lên
            local = [_normalize_pin_record(d) for d in _read_local_pins()]
            if local:
                mongo_data_service.db[COLLECTION_NAME].insert_many(
                    [dict(item) for item in local]
                )
            return local
        except Exception as exc:
            logger.warning("Lỗi đọc map_pins từ MongoDB, dùng local fallback: %s", exc)

    pins = [_normalize_pin_record(d) for d in _read_local_pins()]
    pins.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return pins


def add_pin(
    lat: float,
    lon: float,
    comment: str,
    author: str = "Người dân",
    area_name: str = "",
    category: str = "💬 Ý kiến khác",
) -> Dict[str, Any]:
    """Thêm một điểm ghim mới kèm ý kiến/bình luận và lưu bền vững."""
    clean_comment = (comment or "").strip()
    if not clean_comment:
        raise ValueError("Nội dung bình luận không được để trống.")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pin: Dict[str, Any] = {
        "id": str(uuid.uuid4())[:8],
        "lat": round(float(lat), 6),
        "lon": round(float(lon), 6),
        "area_name": (area_name or "").strip(),
        "author": (author or "Người dân").strip() or "Người dân",
        "category": (category or "💬 Ý kiến khác").strip(),
        "comment": clean_comment,
        "status": "pending",
        "status_label": PIN_STATUS_OPTIONS["pending"],
        "verified_by": "",
        "assigned_team": "",
        "action_note": "",
        "created_at": now_str,
        "updated_at": now_str,
        "upvotes": 0,
        "downvotes": 0,
        "replies": [],
        "history": [
            {
                "at": now_str,
                "actor": (author or "Người dân").strip() or "Người dân",
                "action": "Tạo phản ánh mới trên bản đồ",
            }
        ],
        "hidden": False,
        "image_b64": "",
    }

    if _should_write_local():
        pins = _read_local_pins()
        pins.insert(0, pin)
        _write_local_pins(pins)

    if mongo_data_service.is_connected and mongo_data_service.db is not None:
        try:
            mongo_data_service.db[COLLECTION_NAME].insert_one(dict(pin))
        except Exception as exc:
            logger.warning("Không lưu được pin lên MongoDB: %s", exc)

    return pin


def update_pin_status(
    pin_id: str,
    status: str,
    verified_by: str = "",
    assigned_team: str = "",
    action_note: str = "",
) -> bool:
    """Cập nhật trạng thái xác minh & điều phối xử lý cho một điểm phản ánh cộng đồng."""
    if not pin_id:
        return False
    if status not in PIN_STATUS_OPTIONS:
        raise ValueError(f"Trạng thái không hợp lệ: {status}")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status_label = PIN_STATUS_OPTIONS[status]
    updated = False

    if _should_write_local():
        pins = [_normalize_pin_record(p) for p in _read_local_pins()]
        for p in pins:
            if p.get("id") == pin_id:
                p["status"] = status
                p["status_label"] = status_label
                p["verified_by"] = (verified_by or p.get("verified_by", "")).strip()
                p["assigned_team"] = (assigned_team or "").strip()
                p["action_note"] = (action_note or "").strip()
                p["updated_at"] = now_str
                updated = True
                break
        if updated:
            _write_local_pins(pins)

    if mongo_data_service.is_connected and mongo_data_service.db is not None:
        try:
            res = mongo_data_service.db[COLLECTION_NAME].update_one(
                {"id": pin_id},
                {
                    "$set": {
                        "status": status,
                        "status_label": status_label,
                        "verified_by": (verified_by or "").strip(),
                        "assigned_team": (assigned_team or "").strip(),
                        "action_note": (action_note or "").strip(),
                        "updated_at": now_str,
                    }
                },
            )
            if res.matched_count > 0:
                updated = True
        except Exception as exc:
            logger.warning("Không cập nhật được trạng thái pin trên MongoDB: %s", exc)

    return updated


def delete_pin(pin_id: str) -> bool:
    """Xóa một điểm ghim theo id."""
    if not pin_id:
        return False

    deleted = False
    if _should_write_local():
        pins = _read_local_pins()
        new_pins = [p for p in pins if p.get("id") != pin_id]
        deleted = len(new_pins) < len(pins)
        if deleted:
            _write_local_pins(new_pins)

    if mongo_data_service.is_connected and mongo_data_service.db is not None:
        try:
            res = mongo_data_service.db[COLLECTION_NAME].delete_one({"id": pin_id})
            if res.deleted_count > 0:
                deleted = True
        except Exception as exc:
            logger.warning("Không xóa được pin trên MongoDB: %s", exc)

    return deleted


def _read_local_cluster_actions() -> Dict[str, Dict[str, Any]]:
    if not CLUSTER_ACTIONS_FILE.exists():
        return {}
    try:
        data = json.loads(CLUSTER_ACTIONS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Không đọc được %s: %s", CLUSTER_ACTIONS_FILE, exc)
        return {}


def _write_local_cluster_actions(actions: Dict[str, Dict[str, Any]]) -> None:
    if not _should_write_local():
        return
    try:
        CLUSTER_ACTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        CLUSTER_ACTIONS_FILE.write_text(
            json.dumps(actions, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("Không ghi được %s: %s", CLUSTER_ACTIONS_FILE, exc)


def load_cluster_actions() -> Dict[str, Dict[str, Any]]:
    """Tải trạng thái điều phối & xử lý các ổ dịch (ưu tiên MongoDB, fallback JSON cục bộ)."""
    if mongo_data_service.is_connected and mongo_data_service.db is not None:
        try:
            docs = list(mongo_data_service.db[CLUSTER_COLLECTION_NAME].find({}, {"_id": 0}))
            if docs:
                actions = {d["cluster_id"]: d for d in docs if d.get("cluster_id")}
                if _should_write_local():
                    _write_local_cluster_actions(actions)
                return actions
            local = _read_local_cluster_actions()
            if local:
                mongo_data_service.db[CLUSTER_COLLECTION_NAME].insert_many(
                    [dict(v) for v in local.values()]
                )
            return local
        except Exception as exc:
            logger.warning("Lỗi đọc cluster_actions từ MongoDB, dùng local fallback: %s", exc)

    return _read_local_cluster_actions()


def update_cluster_action(
    cluster_id: str,
    status: str,
    assigned_team: str = "",
    action_note: str = "",
    updated_by: str = "",
) -> Dict[str, Any]:
    """Cập nhật trạng thái xử lý & điều phối đội dập dịch cho một ổ dịch (cluster_id)."""
    clean_id = (cluster_id or "").strip()
    if not clean_id:
        raise ValueError("cluster_id không được để trống.")
    if status not in PIN_STATUS_OPTIONS:
        raise ValueError(f"Trạng thái không hợp lệ: {status}")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    record: Dict[str, Any] = {
        "cluster_id": clean_id,
        "status": status,
        "status_label": PIN_STATUS_OPTIONS[status],
        "assigned_team": (assigned_team or "").strip(),
        "action_note": (action_note or "").strip(),
        "updated_by": (updated_by or "").strip(),
        "updated_at": now_str,
    }

    if _should_write_local():
        actions = _read_local_cluster_actions()
        actions[clean_id] = record
        _write_local_cluster_actions(actions)

    if mongo_data_service.is_connected and mongo_data_service.db is not None:
        try:
            mongo_data_service.db[CLUSTER_COLLECTION_NAME].update_one(
                {"cluster_id": clean_id},
                {"$set": dict(record)},
                upsert=True,
            )
        except Exception as exc:
            logger.warning("Không cập nhật được cluster_action lên MongoDB: %s", exc)

    return record


# ==============================================================================
# X-Style Community Reactions, Threaded Replies, Bulk Moderation & Audit Logs
# ==============================================================================
import datetime as _dt
import json as _json
import uuid as _uuid
from typing import Any as _Any, Dict as _Dict, List as _List, Optional as _Optional

try:
    from . import paths as _paths
except ImportError:
    import paths as _paths

AUDIT_LOGS_FILE = _paths.PROCESSED_DIR / "hcdc_audit_logs.json"


def _get_mongo_db():
    """Return active MongoDB database handle if connected, else None."""
    try:
        _mds = globals().get("mongo_data_service")
        if _mds is None:
            try:
                from .mongo_data_service import mongo_data_service as _mds
            except ImportError:
                from mongo_data_service import mongo_data_service as _mds
        if getattr(_mds, "is_connected", False) and _mds.db is not None:
            return _mds.db
    except Exception:
        pass
    return None


def _persist_all_pins(pins: _List[_Dict[str, _Any]], removed_ids: _Optional[_List[str]] = None) -> None:
    """Persist full normalized pin list to MongoDB (and local JSON only if needed)."""
    normalized = [_normalize_pin_record(p) for p in pins]
    if _should_write_local():
        try:
            LOCAL_PINS_FILE.parent.mkdir(parents=True, exist_ok=True)
            LOCAL_PINS_FILE.write_text(
                _json.dumps(normalized, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    db = _get_mongo_db()
    if db is not None:
        try:
            coll = db["map_pins"]
            for doc in normalized:
                pid = str(doc.get("id", "")).strip()
                if pid:
                    coll.replace_one({"id": pid}, dict(doc), upsert=True)
            if removed_ids:
                coll.delete_many({"id": {"$in": list(removed_ids)}})
        except Exception:
            pass


def attach_pin_image(pin_id: str, image_b64: str) -> bool:
    """Attach a base64 thumbnail/photo to an existing map pin."""
    if not pin_id or not image_b64:
        return False
    pins = load_pins()
    updated = False
    for p in pins:
        if p.get("id") == pin_id:
            p["image_b64"] = image_b64
            updated = True
            break
    if updated:
        _persist_all_pins(pins)
    return updated


def vote_pin(pin_id: str, delta_up: int = 0, delta_down: int = 0) -> bool:
    """Increment/decrement community helpfulness votes for a pin (X-style)."""
    if not pin_id:
        return False
    pins = load_pins()
    updated = False
    for p in pins:
        if p.get("id") == pin_id:
            p["upvotes"] = max(0, int(p.get("upvotes") or 0) + int(delta_up))
            p["downvotes"] = max(0, int(p.get("downvotes") or 0) + int(delta_down))
            updated = True
            break
    if updated:
        _persist_all_pins(pins)
    return updated


def add_pin_reply(
    pin_id: str,
    author: str,
    content: str,
    is_hcdc: bool = False,
) -> _Optional[_Dict[str, _Any]]:
    """Add a community or verified HCDC comment reply under a pin post."""
    clean_text = (content or "").strip()
    if not pin_id or not clean_text:
        return None
    now_str = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    reply: _Dict[str, _Any] = {
        "id": str(_uuid.uuid4())[:8],
        "author": (author or ("Cán bộ HCDC" if is_hcdc else "Người dân")).strip(),
        "content": clean_text,
        "is_hcdc": bool(is_hcdc),
        "upvotes": 0,
        "created_at": now_str,
    }
    pins = load_pins()
    found = False
    for p in pins:
        if p.get("id") == pin_id:
            replies = list(p.get("replies") or [])
            replies.append(reply)
            p["replies"] = replies
            found = True
            break
    if found:
        _persist_all_pins(pins)
        return reply
    return None


def vote_pin_reply(pin_id: str, reply_id: str, delta: int = 1) -> bool:
    """Upvote a specific reply inside a pin's comment thread."""
    if not pin_id or not reply_id:
        return False
    pins = load_pins()
    updated = False
    for p in pins:
        if p.get("id") == pin_id:
            for rep in p.get("replies") or []:
                if rep.get("id") == reply_id:
                    rep["upvotes"] = max(0, int(rep.get("upvotes") or 0) + int(delta))
                    updated = True
                    break
            break
    if updated:
        _persist_all_pins(pins)
    return updated


def append_pin_history(pin_id: str, actor: str, action: str) -> bool:
    """Append a processing log item to a specific pin's history array."""
    if not pin_id or not action:
        return False
    pins = load_pins()
    updated = False
    now_str = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    for p in pins:
        if p.get("id") == pin_id:
            hist = list(p.get("history") or [])
            hist.append(
                {
                    "at": now_str,
                    "actor": (actor or "Hệ thống").strip(),
                    "action": action.strip(),
                }
            )
            p["history"] = hist[-30:]
            updated = True
            break
    if updated:
        _persist_all_pins(pins)
    return updated


def load_audit_logs(limit: int = 50) -> _List[_Dict[str, _Any]]:
    """Load recent HCDC administrative audit log entries."""
    records: _List[_Dict[str, _Any]] = []
    from_file = False
    db = _get_mongo_db()
    if db is not None:
        try:
            records = list(
                db["hcdc_audit_logs"]
                .find({}, {"_id": 0})
                .sort("created_at", -1)
                .limit(int(limit))
            )
        except Exception:
            records = []

    if not records and AUDIT_LOGS_FILE.exists():
        try:
            loaded = _json.loads(AUDIT_LOGS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                records = loaded
                from_file = True
        except Exception:
            records = []

    if from_file:
        return list(reversed(records[-int(limit):]))
    return records[: int(limit)]


def log_audit_event(actor: str, action: str, target: str) -> _Dict[str, _Any]:
    """Record an officer/system action into audit log (MongoDB + local JSON)."""
    now_str = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry: _Dict[str, _Any] = {
        "id": str(_uuid.uuid4())[:8],
        "created_at": now_str,
        "actor": (actor or "Cán bộ HCDC").strip(),
        "action": (action or "").strip(),
        "target": (target or "").strip(),
    }

    if _should_write_local():
        existing: _List[_Dict[str, _Any]] = []
        if AUDIT_LOGS_FILE.exists():
            try:
                loaded = _json.loads(AUDIT_LOGS_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    existing = loaded
            except Exception:
                existing = []
        existing.append(entry)
        existing = existing[-200:]
        try:
            AUDIT_LOGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            AUDIT_LOGS_FILE.write_text(
                _json.dumps(existing, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    db = _get_mongo_db()
    if db is not None:
        try:
            db["hcdc_audit_logs"].insert_one(dict(entry))
        except Exception:
            pass
    return entry


_orig_update_pin_status = update_pin_status


def update_pin_status(*args: _Any, **kwargs: _Any) -> _Any:
    """Wrap update_pin_status to append pin history & HCDC audit logs."""
    result = _orig_update_pin_status(*args, **kwargs)
    try:
        pin_id = kwargs.get("pin_id") or (args[0] if len(args) > 0 else "")
        status = kwargs.get("status") or (args[1] if len(args) > 1 else "")
        verified_by = kwargs.get("verified_by") or (args[2] if len(args) > 2 else "") or "Cán bộ HCDC"
        assigned_team = kwargs.get("assigned_team") or (args[3] if len(args) > 3 else "")
        action_note = kwargs.get("action_note") or (args[4] if len(args) > 4 else "")
        if result and pin_id:
            status_txt = PIN_STATUS_OPTIONS.get(status, status)
            detail_parts = [f"Cập nhật: {status_txt}"]
            if assigned_team:
                detail_parts.append(f"Đội: {assigned_team}")
            if action_note:
                detail_parts.append(f"Ghi chú: {action_note}")
            summary = " · ".join(detail_parts)
            append_pin_history(str(pin_id), actor=str(verified_by), action=summary)
            log_audit_event(actor=str(verified_by), action=summary, target=f"Phản ánh #{pin_id}")
    except Exception:
        pass
    return result


def bulk_update_pins(
    pin_ids: _List[str],
    status: _Optional[str] = None,
    assigned_team: _Optional[str] = None,
    hidden: _Optional[bool] = None,
    delete: bool = False,
    updated_by: str = "Cán bộ HCDC",
) -> int:
    """Bulk verify, dispatch, hide, mark spam, or delete selected map pins."""
    id_set = {str(pid).strip() for pid in (pin_ids or []) if str(pid).strip()}
    if not id_set:
        return 0

    pins = load_pins()
    now_str = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    kept: _List[_Dict[str, _Any]] = []
    removed_ids: _List[str] = []
    changed = 0

    for p in pins:
        pid = str(p.get("id", ""))
        if pid not in id_set:
            kept.append(p)
            continue

        changed += 1
        if delete:
            removed_ids.append(pid)
            continue

        changes_desc: _List[str] = []
        if status and status in PIN_STATUS_OPTIONS:
            p["status"] = status
            p["status_label"] = PIN_STATUS_OPTIONS[status]
            p["verified_by"] = updated_by
            changes_desc.append(f"Trạng thái -> {PIN_STATUS_OPTIONS[status]}")
        if assigned_team is not None:
            p["assigned_team"] = assigned_team
            if assigned_team:
                changes_desc.append(f"Giao đội -> {assigned_team}")
        if hidden is not None:
            p["hidden"] = bool(hidden)
            changes_desc.append("Ẩn khỏi bản đồ" if hidden else "Hiển thị lại")

        p["updated_at"] = now_str
        hist = list(p.get("history") or [])
        hist.append(
            {
                "at": now_str,
                "actor": updated_by,
                "action": " · ".join(changes_desc) or "Cập nhật hàng loạt",
            }
        )
        p["history"] = hist[-30:]
        kept.append(p)

    if changed > 0:
        _persist_all_pins(kept, removed_ids=removed_ids if delete else None)
        action_label = (
            f"Xóa hàng loạt ({len(removed_ids)} ghim)"
            if delete
            else f"Cập nhật hàng loạt {changed} ghim"
            + (f" [{PIN_STATUS_OPTIONS.get(status, status)}]" if status else "")
        )
        log_audit_event(actor=updated_by, action=action_label, target=", ".join(sorted(id_set)[:6]))

    return changed


def get_pin_storage_status() -> _Dict[str, _Any]:
    """Return quick storage diagnostic info for HCDC Data & Settings panel."""
    db = _get_mongo_db()
    pins = load_pins()
    return {
        "mongodb_connected": db is not None,
        "total_pins": len(pins),
        "visible_pins": sum(1 for p in pins if not p.get("hidden")),
        "local_pins_file": str(LOCAL_PINS_FILE),
        "audit_logs_file": str(AUDIT_LOGS_FILE),
    }
