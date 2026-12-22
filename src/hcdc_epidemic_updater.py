"""
hcdc_epidemic_updater.py
========================
Dịch vụ tự động cập nhật diễn biến mới nhất của dịch Sốt xuất huyết TP.HCM
theo thông báo từ Trung tâm Kiểm soát Bệnh tật TP.HCM (HCDC), Sở Y tế TP.HCM
và nguồn RSS báo chí chính thống.

Tính năng:
1. Thu thập đa lớp an toàn (HCDC trực tiếp -> Sở Y tế TP.HCM -> Google/Bing News RSS).
2. Trích xuất cấu trúc bằng Regex tiếng Việt (tuần dịch tễ, số ca tuần, tích lũy,
   % tăng/giảm so TB 4 tuần, quận/huyện cảnh báo, mức cảnh báo) + tóm tắt Gemini tùy chọn.
3. Lưu trữ bền vững MongoDB `hcdc_epidemic_updates` + fallback JSON cục bộ.
4. Lập lịch nền singleton bằng APScheduler (chu kỳ mặc định 6 giờ, Admin bật/tắt & chỉnh).
5. Hàng đợi bản nháp số liệu tuần mới chờ **Admin duyệt 1 chạm** trước khi ghi vào
   bảng số liệu chính thức `hcmc_official_cases`.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import os
import re
import threading
import urllib.parse
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import requests
except ImportError:
    requests = None

try:
    from apscheduler.schedulers.background import BackgroundScheduler

    _HAS_APSCHEDULER = True
except Exception:
    BackgroundScheduler = None
    _HAS_APSCHEDULER = False

try:
    from . import ai_prediction_service, geo_scope_service, hcmc_official_cases_service, map_pins_service, paths
    from .mongo_data_service import mongo_data_service
except ImportError:
    import ai_prediction_service
    import geo_scope_service
    import hcmc_official_cases_service
    import map_pins_service
    import paths
    from mongo_data_service import mongo_data_service

logger = logging.getLogger("hcdc_epidemic_updater")

COLLECTION_NAME = "hcdc_epidemic_updates"
MONGO_DOC_KEY = "latest_state"
JOB_ID = "hcdc_auto_update_job"

DEFAULT_UPDATES_FILE: Path = getattr(
    paths,
    "HCDC_EPIDEMIC_UPDATES_FILE",
    paths.PROCESSED_DIR / "hcdc_epidemic_updates.json",
)

SOURCE_LABELS: Dict[str, str] = {
    "hcdc_direct": "Trang chính thức HCDC (hcdc.vn)",
    "soyte_direct": "Sở Y tế TP.HCM (medinet)",
    "rss_hcdc": "RSS Chính thống (ưu tiên HCDC / Sở Y tế)",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "auto_enabled": True,
    "interval_hours": 6,
    "use_gemini_summary": True,
    "sources": ["hcdc_direct", "soyte_direct", "rss_hcdc"],
}

_REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.7",
}

_scheduler = None
_scheduler_lock = threading.Lock()
_update_lock = threading.Lock()


# =============================================================================
# 1. DETERMINISTIC VIETNAMESE EPIDEMIOLOGY PARSER
# =============================================================================
def _parse_vi_number(raw: str) -> Optional[int]:
    """Chuyển chuỗi số kiểu Việt Nam (VD: '1.234', '51.493', '856') sang int."""
    s = re.sub(r"[^\d.,]", "", str(raw or "").strip())
    if not s:
        return None
    # Remove thousand separators (dots or commas followed by 3 digits)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
        s_clean = re.sub(r"[.,]", "", s)
    else:
        s_clean = s.replace(",", "").replace(".", "")
    try:
        val = int(s_clean)
        return val if val >= 0 else None
    except Exception:
        return None


def _parse_vi_float(raw: str) -> Optional[float]:
    s = str(raw or "").strip().replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None


def _estimate_month_from_iso_week(year: int, epi_week: Optional[int]) -> int:
    if not epi_week or epi_week < 1 or epi_week > 53:
        return dt.datetime.now().month
    try:
        # Use Thursday of the ISO week (standard ISO month attribution)
        jan4 = dt.date(int(year), 1, 4)
        start_w1 = jan4 - dt.timedelta(days=jan4.isoweekday() - 1)
        thu = start_w1 + dt.timedelta(weeks=int(epi_week) - 1, days=3)
        return int(thu.month)
    except Exception:
        return min(12, max(1, int(round((epi_week / 52.0) * 12))))


def _extract_year(text: str, published_at: str = "") -> int:
    m_yr = re.search(r"\b(202[4-9]|203\d)\b", text)
    if m_yr:
        return int(m_yr.group(1))
    m_pub = re.search(r"\b(202[4-9]|203\d)\b", published_at or "")
    if m_pub:
        return int(m_pub.group(1))
    return dt.datetime.now().year


def parse_hcdc_metrics_from_text(
    title: str, snippet: str = "", published_at: str = ""
) -> Dict[str, Any]:
    """
    Trích xuất có cấu trúc các chỉ số dịch tễ Sốt xuất huyết TP.HCM từ thông báo HCDC:
    tuần dịch tễ, số ca tuần, tích lũy năm, % so trung bình 4 tuần, ca tử vong,
    quận/huyện cảnh báo và mức cảnh báo.
    """
    combined = f"{title or ''} . {snippet or ''}".strip()
    low = combined.lower()

    # 1. Epidemiological week
    epi_week: Optional[int] = None
    m_week = re.search(
        r"tuần\s*(?:lễ\s*|thứ\s*)?(\d{1,2})\b(?:\s*/\s*(202\d))?",
        low,
    )
    if m_week:
        w_val = int(m_week.group(1))
        if 1 <= w_val <= 53:
            epi_week = w_val

    year = _extract_year(combined, published_at=published_at)
    if m_week and m_week.group(2):
        year = int(m_week.group(2))

    # 2. Date range string (e.g. "từ 24/11 đến 30/11/2026")
    date_range = ""
    m_rng = re.search(
        r"(?:từ\s*(?:ngày\s*)?)?(\d{1,2}/\d{1,2}(?:/\d{4})?\s*(?:đến|-)\s*(?:ngày\s*)?\d{1,2}/\d{1,2}(?:/\d{4})?)",
        low,
    )
    if m_rng:
        date_range = m_rng.group(1).strip()

    # 3. Weekly cases
    weekly_cases: Optional[int] = None
    weekly_patterns = [
        r"(?:ghi nhận|có|phát hiện|mắc thêm|với)\s*(\d{1,3}(?:[.,]\d{3})+|\d{2,5})\s*ca(?:\s*(?:mắc|bệnh|sốt xuất huyết|sxh|mới))",
        r"(\d{1,3}(?:[.,]\d{3})+|\d{2,5})\s*ca\s*(?:mắc\s*)?(?:sốt xuất huyết|sxh)\s*(?:mới|trong tuần)",
        r"sốt xuất huyết[^\d]{0,30}(\d{1,3}(?:[.,]\d{3})+|\d{2,5})\s*ca\s*(?:trong tuần|mới)",
    ]
    for pat in weekly_patterns:
        m = re.search(pat, low)
        if m:
            cand = _parse_vi_number(m.group(1))
            if cand is not None and 1 <= cand <= 25000:
                weekly_cases = cand
                break

    # 4. YTD cumulative cases
    ytd_cumulative: Optional[int] = None
    cum_patterns = [
        r"(?:tích lũy|cộng dồn|từ đầu năm(?:\s*đến nay)?)\s*(?:đã\s*ghi nhận\s*|ghi nhận\s*|là\s*|có\s*|đạt\s*|lên\s*|hơn\s*|khoảng\s*)?(\d{1,3}(?:[.,]\d{3})+|\d{3,6})\s*ca",
        r"tổng\s*(?:số|cộng)\s*(?:đạt|là|lên)?\s*(\d{1,3}(?:[.,]\d{3})+|\d{3,6})\s*ca",
    ]
    for pat in cum_patterns:
        m = re.search(pat, low)
        if m:
            cand = _parse_vi_number(m.group(1))
            if cand is not None and cand >= (weekly_cases or 0):
                ytd_cumulative = cand
                break

    # 5. % change vs 4-week average or previous week
    pct_vs_4w: Optional[float] = None
    m_pct = re.search(
        r"(tăng|giảm)\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%",
        low,
    )
    if m_pct:
        mag = _parse_vi_float(m_pct.group(2))
        if mag is not None and mag <= 500.0:
            pct_vs_4w = round(mag if m_pct.group(1) == "tăng" else -mag, 1)

    # 6. Deaths
    deaths: Optional[int] = None
    m_death = re.search(r"(\d{1,3})\s*(?:ca|trường hợp)\s*tử vong", low)
    if m_death:
        deaths = int(m_death.group(1))

    # 7. Mentioned HCMC hotspot districts
    mentioned_hotspots: List[str] = []
    ascii_txt = geo_scope_service.strip_accents(combined)
    catalog = geo_scope_service.get_hcmc_admin_catalog()
    for d_name in catalog.get("districts") or []:
        d_ascii = geo_scope_service.strip_accents(d_name)
        d_short = re.sub(r"^(?:quan|huyen|thanh pho|thi xa)\s+", "", d_ascii).strip()
        if d_ascii in ascii_txt or (
            len(d_short) >= 4
            and not d_short.isdigit()
            and re.search(rf"\b{re.escape(d_short)}\b", ascii_txt)
        ):
            mentioned_hotspots.append(d_name)
    # Check "Quận 1", "Quận 12", etc. explicitly
    for m_q in re.finditer(r"\b(?:q|quan)\.?\s*(\d{1,2})\b", ascii_txt):
        qn = geo_scope_service.normalize_district(f"Quận {m_q.group(1)}")
        if qn and qn not in mentioned_hotspots:
            mentioned_hotspots.append(qn)
    mentioned_hotspots = sorted(set(mentioned_hotspots))[:8]

    # 8. Alert level classification
    if (pct_vs_4w is not None and pct_vs_4w >= 25.0) or any(
        k in low for k in ("báo động", "bùng phát", "tăng mạnh", "diễn biến phức tạp", "tử vong")
    ):
        alert_level = "🔴 Báo động cao"
    elif (pct_vs_4w is not None and pct_vs_4w > 5.0) or any(
        k in low for k in ("gia tăng", "cảnh báo", "ổ dịch", "tăng so với")
    ):
        alert_level = "🟠 Cảnh báo tăng"
    elif pct_vs_4w is not None and pct_vs_4w < -5.0:
        alert_level = "🟢 Xu hướng giảm"
    else:
        alert_level = "🟡 Đang theo dõi"

    return {
        "epi_week": epi_week,
        "year": year,
        "month_est": _estimate_month_from_iso_week(year, epi_week),
        "date_range": date_range,
        "weekly_cases": weekly_cases,
        "ytd_cumulative": ytd_cumulative,
        "pct_vs_4w_avg": pct_vs_4w,
        "deaths": deaths,
        "hotspot_areas": mentioned_hotspots,
        "alert_level": alert_level,
    }


# =============================================================================
# 2. RESILIENT MULTI-SOURCE FETCHERS
# =============================================================================
class _SimpleLinkParser(HTMLParser):
    """Parser HTML nhẹ trích xuất thẻ <a> có tiêu đề rõ ràng."""

    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self._in_a = False
        self._cur_href = ""
        self._cur_text: List[str] = []
        self.links: List[Tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = str(attr_map.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                self._in_a = True
                self._cur_href = urllib.parse.urljoin(self.base_url, href)
                self._cur_text = []

    def handle_data(self, data: str) -> None:
        if self._in_a and data:
            self._cur_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            title = re.sub(r"\s+", " ", html.unescape("".join(self._cur_text))).strip()
            if len(title) >= 24:
                self.links.append((title, self._cur_href))
            self._in_a = False
            self._cur_href = ""
            self._cur_text = []


def _is_dengue_title(title: str) -> bool:
    low = geo_scope_service.strip_accents(title)
    return any(
        kw in low
        for kw in ("sot xuat huyet", "sxh", "dengue", "muoi van", "lang quang")
    )


def _source_rank(item: Dict[str, Any]) -> int:
    hay = f"{item.get('source', '')} {item.get('url', '')} {item.get('title', '')}".lower()
    if "hcdc.vn" in hay or "trung tâm kiểm soát bệnh tật" in hay:
        return 40
    if "medinet" in hay or "sở y tế" in hay:
        return 30
    if any(k in hay for k in ("bộ y tế", "suckhoedoisong", "baochinhphu")):
        return 20
    return 10


def fetch_hcdc_direct_bulletins(timeout: float = 6.0) -> List[Dict[str, Any]]:
    """Quét thông báo sốt xuất huyết trực tiếp từ HCDC TP.HCM (`hcdc.vn`)."""
    if requests is None:
        return []
    urls = [
        "https://hcdc.vn/public/index.php/tim-kiem?tukhoa=s%E1%BB%91t+xu%E1%BA%A5t+huy%E1%BA%BFt",
        "https://hcdc.vn",
    ]
    out: List[Dict[str, Any]] = []
    now_str = dt.datetime.now().strftime("%d/%m/%Y")
    for url in urls:
        try:
            resp = requests.get(url, headers=_REQUEST_HEADERS, timeout=timeout)
            if getattr(resp, "status_code", 0) != 200 or not getattr(resp, "text", ""):
                continue
            parser = _SimpleLinkParser(base_url="https://hcdc.vn")
            parser.feed(resp.text)
            for title, href in parser.links:
                if _is_dengue_title(title):
                    metrics = parse_hcdc_metrics_from_text(title, "", now_str)
                    out.append(
                        {
                            "id": str(uuid.uuid4())[:8],
                            "title": title,
                            "snippet": "",
                            "url": href,
                            "source": "HCDC TP.HCM (hcdc.vn)",
                            "source_key": "hcdc_direct",
                            "published_at": now_str,
                            "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "metrics": metrics,
                            "authority": 40,
                        }
                    )
            if out:
                break
        except Exception as exc:
            logger.debug("HCDC direct fetch error (%s): %s", url, exc)
    return out[:12]


def fetch_soyte_direct_bulletins(timeout: float = 6.0) -> List[Dict[str, Any]]:
    """Quét thông báo sốt xuất huyết trực tiếp từ Sở Y tế TP.HCM (`medinet`)."""
    if requests is None:
        return []
    url = "https://medinet.hochiminhcity.gov.vn"
    out: List[Dict[str, Any]] = []
    now_str = dt.datetime.now().strftime("%d/%m/%Y")
    try:
        resp = requests.get(url, headers=_REQUEST_HEADERS, timeout=timeout)
        if getattr(resp, "status_code", 0) == 200 and getattr(resp, "text", ""):
            parser = _SimpleLinkParser(base_url=url)
            parser.feed(resp.text)
            for title, href in parser.links:
                if _is_dengue_title(title):
                    metrics = parse_hcdc_metrics_from_text(title, "", now_str)
                    out.append(
                        {
                            "id": str(uuid.uuid4())[:8],
                            "title": title,
                            "snippet": "",
                            "url": href,
                            "source": "Sở Y tế TP.HCM (medinet)",
                            "source_key": "soyte_direct",
                            "published_at": now_str,
                            "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "metrics": metrics,
                            "authority": 30,
                        }
                    )
    except Exception as exc:
        logger.debug("Sở Y tế TP.HCM fetch error: %s", exc)
    return out[:10]


def fetch_rss_hcdc_bulletins(timeout: float = 6.0) -> List[Dict[str, Any]]:
    """Thu thập tin & thông báo HCDC TP.HCM qua RSS (tái sử dụng `ai_prediction_service`)."""
    queries = [
        'site:hcdc.vn "sốt xuất huyết"',
        '"HCDC" "sốt xuất huyết" "TP.HCM" tuần',
        '"Sở Y tế TP.HCM" "sốt xuất huyết" ca mắc',
    ]
    try:
        res = ai_prediction_service.search_hcmc_dengue_news(
            queries=queries, max_results=12, timeout=timeout
        )
        items = (res or {}).get("results") or []
    except Exception as exc:
        logger.debug("RSS HCDC fetch error: %s", exc)
        return []

    out: List[Dict[str, Any]] = []
    for it in items:
        title = str(it.get("title") or "").strip()
        if not title or not _is_dengue_title(title):
            continue
        snippet = str(it.get("snippet") or "").strip()
        pub = str(it.get("published_at") or "").strip()
        url = str(it.get("url") or "").strip()
        src = str(it.get("publisher") or it.get("origin") or "RSS Chính thống").strip()
        metrics = parse_hcdc_metrics_from_text(title, snippet, pub)
        rec = {
            "id": str(uuid.uuid4())[:8],
            "title": title,
            "snippet": snippet,
            "url": url,
            "source": src,
            "source_key": "rss_hcdc",
            "published_at": pub,
            "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "metrics": metrics,
        }
        rec["authority"] = _source_rank(rec)
        out.append(rec)
    return out


def _summarize_bulletins_with_gemini(bulletins: List[Dict[str, Any]]) -> Optional[List[str]]:
    """Tùy chọn dùng Gemini tóm tắt ngắn gọn 3 ý diễn biến từ danh sách thông báo HCDC."""
    if not bulletins:
        return None
    try:
        client = ai_prediction_service._get_gemini_client()
        if client is None:
            return None
        lines = [
            f"- [{b.get('published_at', '')}] ({b.get('source', '')}): {b.get('title', '')}"
            for b in bulletins[:6]
        ]
        prompt = (
            "Bạn là biên tập viên y tế công cộng HCDC TP.HCM.\n"
            "Hãy tóm tắt đúng 3 gạch đầu dòng ngắn gọn, dễ hiểu cho người dân về diễn biến "
            "mới nhất của dịch sốt xuất huyết TP.HCM từ các tiêu đề sau (chỉ dựa trên thông tin có sẵn, không bịa số liệu):\n"
            + "\n".join(lines)
        )
        model_name = getattr(ai_prediction_service, "GEMINI_MODEL", "gemini-3.5-flash-lite")
        resp = client.models.generate_content(model=model_name, contents=prompt)
        text = str(getattr(resp, "text", "") or "").strip()
        if not text:
            return None
        bullets = [
            re.sub(r"^[-•*\d.\s]+", "", ln).strip()
            for ln in text.splitlines()
            if ln.strip()
        ]
        bullets = [b for b in bullets if len(b) >= 12][:3]
        return bullets or None
    except Exception as exc:
        logger.debug("Gemini summary skipped: %s", exc)
        return None


# =============================================================================
# 3. STATE PERSISTENCE (MongoDB + Local JSON Fallback)
# =============================================================================
def _build_default_state() -> Dict[str, Any]:
    """Khởi tạo trạng thái mặc định từ số liệu chính thức sẵn có để giao diện luôn hữu ích."""
    epi_week = None
    year = dt.datetime.now().year
    weekly_cases = None
    ytd_cum = None
    date_label = ""
    try:
        ds = hcmc_official_cases_service.load_hcmc_official_excel()
        months = ds.get("months") or {}
        if months:
            latest_ym = sorted(months.keys())[-1]
            year = int(latest_ym[0])
            rec = months[latest_ym]
            weeks = [w for w in (rec.get("weeks") or []) if w.get("week_cases_agg") is not None]
            if weeks:
                lw = weeks[-1]
                epi_week = int(lw["week"])
                weekly_cases = int(round(float(lw["week_cases_agg"]))) if lw.get("week_cases_agg") is not None else None
                ytd_cum = int(round(float(lw["cum_agg"]))) if lw.get("cum_agg") is not None else None
                date_label = str(lw.get("to_date") or "")
    except Exception:
        pass

    summary_points = [
        "Hệ thống đang sẵn sàng tự động quét thông báo dịch tễ mới nhất từ HCDC TP.HCM (hcdc.vn) và Sở Y tế TP.HCM.",
        "Chủ động diệt lăng quăng hàng tuần, đậy kín dụng cụ chứa nước và ngủ màn cả ban ngày.",
        "Khi sốt cao ≥ 2 ngày hoặc có dấu hiệu cảnh báo (đau bụng nhiều, chảy máu, nôn ói liên tục), cần đi khám ngay.",
    ]
    if epi_week and weekly_cases is not None:
        wk_fmt = hcmc_official_cases_service.format_vi_int(weekly_cases)
        cum_part = (
            f", tích lũy {hcmc_official_cases_service.format_vi_int(ytd_cum)} ca từ đầu năm"
            if ytd_cum is not None
            else ""
        )
        summary_points[0] = (
            f"Dữ liệu chính thức gần nhất trong hệ thống: Tuần {epi_week}/{year} ghi nhận "
            f"{wk_fmt} ca mắc{cum_part}."
        )

    return {
        "config": dict(DEFAULT_CONFIG),
        "last_run_at": "",
        "next_run_at": "",
        "last_status": "idle",
        "last_error": "",
        "last_actor": "system",
        "latest_brief": {
            "title": (
                f"Số liệu tham chiếu gần nhất HCDC TP.HCM (Tuần {epi_week}/{year})"
                if epi_week
                else "Chưa thực hiện quét thông báo trực tuyến HCDC TP.HCM"
            ),
            "source": "HCDC & Sở Y tế TP.HCM (dữ liệu nền hệ thống)",
            "url": "https://hcdc.vn",
            "published_at": date_label,
            "epi_week": epi_week,
            "year": year,
            "weekly_cases": weekly_cases,
            "ytd_cumulative": ytd_cum,
            "pct_vs_4w_avg": None,
            "alert_level": "🟡 Đang theo dõi",
            "hotspot_areas": [],
            "summary_points": summary_points,
            "recommendations": [
                "Duy trì chiến dịch 10 phút diệt lăng quăng mỗi cuối tuần.",
                "Không tự ý dùng Aspirin hoặc Ibuprofen khi sốt nghi sốt xuất huyết.",
            ],
        },
        "bulletins": [],
        "pending_drafts": [],
    }


def _should_write_local() -> bool:
    if getattr(mongo_data_service, "is_connected", False) and getattr(mongo_data_service, "db", None) is not None:
        return bool(getattr(mongo_data_service, "write_local_cache", False))
    return True


def load_hcdc_update_state(state_file: Optional[Path] = None) -> Dict[str, Any]:
    """Đọc trạng thái cập nhật HCDC (ưu tiên MongoDB, fallback JSON cục bộ)."""
    sf = Path(state_file) if state_file is not None else DEFAULT_UPDATES_FILE
    data = None
    if getattr(mongo_data_service, "is_connected", False):
        try:
            doc = mongo_data_service.load_json_document(
                MONGO_DOC_KEY, collection_name=COLLECTION_NAME
            )
            if isinstance(doc, dict) and "config" in doc:
                data = doc
        except Exception:
            pass
    if data is None and sf.exists():
        try:
            loaded = json.loads(sf.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception as exc:
            logger.warning("Không đọc được file cập nhật HCDC %s: %s", sf, exc)

    if not isinstance(data, dict):
        return _build_default_state()

    default = _build_default_state()
    merged_cfg = dict(DEFAULT_CONFIG)
    if isinstance(data.get("config"), dict):
        merged_cfg.update(data["config"])
    data["config"] = merged_cfg
    for k, v in default.items():
        data.setdefault(k, v)
    return data


def save_hcdc_update_state(state: Dict[str, Any], state_file: Optional[Path] = None) -> bool:
    """Lưu trạng thái cập nhật HCDC vào MongoDB và/hoặc file JSON cục bộ."""
    sf = Path(state_file) if state_file is not None else DEFAULT_UPDATES_FILE
    mongo_ok = False
    if getattr(mongo_data_service, "is_connected", False):
        try:
            mongo_ok = bool(
                mongo_data_service.save_json_document(
                    MONGO_DOC_KEY, state, collection_name=COLLECTION_NAME
                )
            )
        except Exception as exc:
            logger.warning("Không lưu được trạng thái HCDC lên MongoDB: %s", exc)

    if (not mongo_ok) or state_file is not None or _should_write_local():
        try:
            sf.parent.mkdir(parents=True, exist_ok=True)
            sf.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Không ghi được file trạng thái HCDC %s: %s", sf, exc)
    return mongo_ok


# =============================================================================
# 4. UPDATE RUNNER & ADMIN 1-CLICK APPROVAL QUEUE
# =============================================================================
def _deduplicate_and_rank(items: List[Dict[str, Any]], max_items: int = 25) -> List[Dict[str, Any]]:
    ranked = sorted(
        items,
        key=lambda x: (int(x.get("authority") or _source_rank(x)), str(x.get("published_at") or "")),
        reverse=True,
    )
    out: List[Dict[str, Any]] = []
    seen_urls: set = set()
    seen_titles: set = set()
    for it in ranked:
        u_key = str(it.get("url") or "").strip().lower()
        t_key = re.sub(r"\s+", " ", geo_scope_service.strip_accents(it.get("title", "")))
        if (u_key and u_key in seen_urls) or (t_key and t_key in seen_titles):
            continue
        if u_key:
            seen_urls.add(u_key)
        if t_key:
            seen_titles.add(t_key)
        out.append(it)
        if len(out) >= max_items:
            break
    return out


def _build_latest_brief(
    bulletins: List[Dict[str, Any]], use_gemini: bool = False
) -> Dict[str, Any]:
    """Tạo thẻ tóm tắt diễn biến mới nhất từ danh sách thông báo đã xếp hạng."""
    if not bulletins:
        return _build_default_state()["latest_brief"]

    # Prefer the newest high-authority bulletin that has numeric weekly cases or epi week
    primary = next(
        (
            b
            for b in bulletins
            if (b.get("metrics") or {}).get("epi_week")
            and (
                (b.get("metrics") or {}).get("weekly_cases") is not None
                or (b.get("metrics") or {}).get("ytd_cumulative") is not None
            )
        ),
        bulletins[0],
    )
    m = primary.get("metrics") or {}
    summary_points = _summarize_bulletins_with_gemini(bulletins) if use_gemini else None
    if not summary_points:
        summary_points = [b.get("title", "") for b in bulletins[:3] if b.get("title")]

    return {
        "title": primary.get("title", ""),
        "source": primary.get("source", "HCDC TP.HCM"),
        "url": primary.get("url", "https://hcdc.vn"),
        "published_at": primary.get("published_at", ""),
        "epi_week": m.get("epi_week"),
        "year": m.get("year") or dt.datetime.now().year,
        "weekly_cases": m.get("weekly_cases"),
        "ytd_cumulative": m.get("ytd_cumulative"),
        "pct_vs_4w_avg": m.get("pct_vs_4w_avg"),
        "deaths": m.get("deaths"),
        "alert_level": m.get("alert_level") or "🟡 Đang theo dõi",
        "hotspot_areas": list(m.get("hotspot_areas") or []),
        "summary_points": summary_points,
        "recommendations": [
            "Chủ động loại bỏ vật chứa nước đọng, diệt lăng quăng hàng tuần theo khuyến cáo HCDC.",
            "Theo dõi sát dấu hiệu cảnh báo từ ngày thứ 3–7 khi bắt đầu hạ sốt; đến cơ sở y tế ngay khi có dấu hiệu nặng.",
        ],
    }


def _merge_pending_drafts(
    existing_drafts: List[Dict[str, Any]], bulletins: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Tạo bản nháp tuần mới từ các thông báo có trích xuất số ca tuần/tích lũy để Admin duyệt 1 chạm."""
    drafts = [dict(d) for d in (existing_drafts or [])]
    seen_sig = {
        (
            int(d.get("year") or 0),
            int(d.get("epi_week") or 0),
            d.get("weekly_cases"),
            d.get("ytd_cumulative"),
        )
        for d in drafts
    }
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for b in bulletins:
        m = b.get("metrics") or {}
        wk = m.get("epi_week")
        yr = int(m.get("year") or dt.datetime.now().year)
        wc = m.get("weekly_cases")
        cum = m.get("ytd_cumulative")
        if not wk or (wc is None and cum is None):
            continue
        sig = (yr, int(wk), wc, cum)
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        drafts.insert(
            0,
            {
                "id": f"drf_{uuid.uuid4().hex[:8]}",
                "year": yr,
                "month": int(m.get("month_est") or _estimate_month_from_iso_week(yr, int(wk))),
                "epi_week": int(wk),
                "weekly_cases": wc,
                "ytd_cumulative": cum,
                "pct_vs_4w_avg": m.get("pct_vs_4w_avg"),
                "date_range": m.get("date_range") or "",
                "source": b.get("source") or "HCDC TP.HCM",
                "title": b.get("title") or "",
                "url": b.get("url") or "",
                "published_at": b.get("published_at") or "",
                "status": "pending",  # "pending" | "approved" | "dismissed"
                "created_at": now_str,
                "approved_by": "",
                "approved_at": "",
            },
        )
    return drafts[:40]


def run_hcdc_update_now(
    actor: str = "Hệ thống tự động",
    state_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Thực thi một lượt quét cập nhật thông báo diễn biến dịch SXH từ HCDC TP.HCM."""
    with _update_lock:
        state = load_hcdc_update_state(state_file=state_file)
        cfg = state.get("config") or dict(DEFAULT_CONFIG)
        enabled_sources = list(cfg.get("sources") or DEFAULT_CONFIG["sources"])
        collected: List[Dict[str, Any]] = []
        errors: List[str] = []

        if "hcdc_direct" in enabled_sources:
            try:
                collected.extend(fetch_hcdc_direct_bulletins())
            except Exception as exc:
                errors.append(f"hcdc_direct: {exc}")

        if "soyte_direct" in enabled_sources:
            try:
                collected.extend(fetch_soyte_direct_bulletins())
            except Exception as exc:
                errors.append(f"soyte_direct: {exc}")

        if "rss_hcdc" in enabled_sources:
            try:
                collected.extend(fetch_rss_hcdc_bulletins())
            except Exception as exc:
                errors.append(f"rss_hcdc: {exc}")

        now_dt = dt.datetime.now()
        interval_h = max(1, int(cfg.get("interval_hours") or 6))
        state["last_run_at"] = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        state["next_run_at"] = (now_dt + dt.timedelta(hours=interval_h)).strftime("%Y-%m-%d %H:%M:%S")
        state["last_actor"] = actor

        if collected:
            merged_raw = collected + list(state.get("bulletins") or [])
            bulletins = _deduplicate_and_rank(merged_raw, max_items=25)
            state["bulletins"] = bulletins
            state["latest_brief"] = _build_latest_brief(
                bulletins, use_gemini=bool(cfg.get("use_gemini_summary", False))
            )
            state["pending_drafts"] = _merge_pending_drafts(
                state.get("pending_drafts") or [], collected
            )
            state["last_status"] = "success"
            state["last_error"] = "; ".join(errors)
            try:
                map_pins_service.log_audit_event(
                    actor=actor,
                    action=f"Cập nhật diễn biến HCDC ({len(collected)} bản tin mới)",
                    target="HCDC Auto-Updater",
                )
            except Exception:
                pass
        else:
            state["last_status"] = "offline_fallback" if not errors else "error"
            state["last_error"] = "; ".join(errors) or "Không lấy được bản tin mới (đang giữ dữ liệu cache gần nhất)."

        save_hcdc_update_state(state, state_file=state_file)
        return state


def approve_official_draft(
    draft_id: str,
    actor: str,
    *,
    override_year: Optional[int] = None,
    override_month: Optional[int] = None,
    override_week: Optional[int] = None,
    override_cases: Optional[float] = None,
    override_cum: Optional[float] = None,
    state_file: Optional[Path] = None,
    overlay_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Admin duyệt 1 chạm bản nháp tuần mới để ghi vào số liệu chính thức `hcmc_official_cases`."""
    state = load_hcdc_update_state(state_file=state_file)
    target = None
    for d in state.get("pending_drafts") or []:
        if str(d.get("id")) == str(draft_id):
            target = d
            break
    if target is None:
        raise ValueError(f"Không tìm thấy bản nháp '{draft_id}'.")

    yr = int(override_year if override_year is not None else target.get("year") or dt.datetime.now().year)
    wk = int(override_week if override_week is not None else target.get("epi_week") or 1)
    mo = int(
        override_month
        if override_month is not None
        else (target.get("month") or _estimate_month_from_iso_week(yr, wk))
    )
    wc = override_cases if override_cases is not None else target.get("weekly_cases")
    cum = override_cum if override_cum is not None else target.get("ytd_cumulative")

    res = hcmc_official_cases_service.upsert_hcmc_official_week_record(
        year=yr,
        month=mo,
        week=wk,
        week_cases=wc,
        cum_cases=cum,
        to_date=str(target.get("published_at") or ""),
        source=str(target.get("source") or "Thông báo HCDC TP.HCM (Admin duyệt)"),
        notes=f"Admin {actor} duyệt từ bản tin: {target.get('title', '')[:120]}",
        overlay_path=overlay_path,
    )

    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    target["status"] = "approved"
    target["year"] = yr
    target["month"] = mo
    target["epi_week"] = wk
    target["weekly_cases"] = wc
    target["ytd_cumulative"] = cum
    target["approved_by"] = actor
    target["approved_at"] = now_str
    save_hcdc_update_state(state, state_file=state_file)

    try:
        map_pins_service.log_audit_event(
            actor=actor,
            action=f"Duyệt số liệu HCDC Tuần {wk}/{yr} (ca tuần={wc}, tích lũy={cum})",
            target="hcmc_official_cases",
        )
    except Exception:
        pass

    return {"draft": target, "upsert_result": res, "state": state}


def dismiss_official_draft(
    draft_id: str, actor: str, state_file: Optional[Path] = None
) -> bool:
    """Admin bỏ qua một bản nháp số liệu không phù hợp."""
    state = load_hcdc_update_state(state_file=state_file)
    found = False
    for d in state.get("pending_drafts") or []:
        if str(d.get("id")) == str(draft_id):
            d["status"] = "dismissed"
            d["approved_by"] = actor
            d["approved_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            found = True
            break
    if found:
        save_hcdc_update_state(state, state_file=state_file)
        try:
            map_pins_service.log_audit_event(
                actor=actor, action=f"Bỏ qua bản nháp HCDC #{draft_id}", target="HCDC Auto-Updater"
            )
        except Exception:
            pass
    return found


# =============================================================================
# 5. SINGLETON APSCHEDULER BACKGROUND JOB
# =============================================================================
def _sync_scheduler_job(cfg: Dict[str, Any]) -> None:
    global _scheduler
    if not _HAS_APSCHEDULER or _scheduler is None:
        return
    auto_on = bool(cfg.get("auto_enabled", True))
    interval_h = max(1, int(cfg.get("interval_hours") or 6))
    try:
        existing = _scheduler.get_job(JOB_ID)
        if auto_on:
            if existing is not None:
                _scheduler.reschedule_job(JOB_ID, trigger="interval", hours=interval_h)
            else:
                _scheduler.add_job(
                    run_hcdc_update_now,
                    trigger="interval",
                    hours=interval_h,
                    id=JOB_ID,
                    replace_existing=True,
                    kwargs={"actor": "Hệ thống tự động (APScheduler)"},
                )
        elif existing is not None:
            _scheduler.remove_job(JOB_ID)
    except Exception as exc:
        logger.debug("Không thể đồng bộ APScheduler job: %s", exc)


def ensure_hcdc_scheduler_started() -> Dict[str, Any]:
    """Khởi động APScheduler nền duy nhất 1 lần cho tiến trình (không chặn luồng UI)."""
    global _scheduler
    state = load_hcdc_update_state()
    cfg = state.get("config") or dict(DEFAULT_CONFIG)

    if _HAS_APSCHEDULER:
        with _scheduler_lock:
            if _scheduler is None:
                _scheduler = BackgroundScheduler(daemon=True)
                _scheduler.start()
            _sync_scheduler_job(cfg)

    # Trigger non-blocking refresh if stale and auto_enabled
    if bool(cfg.get("auto_enabled", True)):
        last_run = str(state.get("last_run_at") or "").strip()
        is_stale = True
        if last_run:
            try:
                last_dt = dt.datetime.strptime(last_run[:19], "%Y-%m-%d %H:%M:%S")
                interval_h = max(1, int(cfg.get("interval_hours") or 6))
                is_stale = (dt.datetime.now() - last_dt).total_seconds() >= interval_h * 3600
            except Exception:
                is_stale = True
        if is_stale and not _update_lock.locked():
            t = threading.Thread(
                target=run_hcdc_update_now,
                kwargs={"actor": "Hệ thống tự động (Khởi động)"},
                daemon=True,
            )
            t.start()

    return get_scheduler_status()


def update_scheduler_config(
    actor: str,
    *,
    auto_enabled: bool,
    interval_hours: int,
    sources: Optional[List[str]] = None,
    use_gemini_summary: Optional[bool] = None,
    state_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Admin cập nhật cấu hình tự động quét HCDC và áp dụng ngay cho APScheduler."""
    state = load_hcdc_update_state(state_file=state_file)
    cfg = dict(state.get("config") or DEFAULT_CONFIG)
    cfg["auto_enabled"] = bool(auto_enabled)
    cfg["interval_hours"] = max(1, min(48, int(interval_hours)))
    if sources is not None:
        valid_sources = [s for s in sources if s in SOURCE_LABELS]
        if not valid_sources:
            raise ValueError("Vui lòng chọn ít nhất một nguồn cập nhật.")
        cfg["sources"] = valid_sources
    if use_gemini_summary is not None:
        cfg["use_gemini_summary"] = bool(use_gemini_summary)
    state["config"] = cfg
    if cfg["auto_enabled"]:
        state["next_run_at"] = (
            dt.datetime.now() + dt.timedelta(hours=cfg["interval_hours"])
        ).strftime("%Y-%m-%d %H:%M:%S")
    else:
        state["next_run_at"] = ""
    save_hcdc_update_state(state, state_file=state_file)
    _sync_scheduler_job(cfg)

    try:
        map_pins_service.log_audit_event(
            actor=actor,
            action=f"Cấu hình Auto-Update HCDC: bật={cfg['auto_enabled']}, chu kỳ={cfg['interval_hours']}h",
            target="HCDC Auto-Updater",
        )
    except Exception:
        pass
    return state


def get_scheduler_status() -> Dict[str, Any]:
    """Lấy trạng thái nhanh của tiến trình APScheduler nền."""
    running = bool(_scheduler is not None and getattr(_scheduler, "running", False))
    job_exists = False
    next_fire = ""
    if running:
        try:
            job = _scheduler.get_job(JOB_ID)
            if job is not None:
                job_exists = True
                if job.next_run_time is not None:
                    next_fire = job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    return {
        "apscheduler_available": _HAS_APSCHEDULER,
        "scheduler_running": running,
        "job_active": job_exists,
        "next_job_fire_at": next_fire,
    }
