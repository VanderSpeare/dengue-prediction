"""
hcmc_official_cases_service.py
==============================
Dịch vụ chuẩn hóa số liệu ca mắc Sốt xuất huyết thực tế TP.HCM từ file Excel tổng hợp
tuần/tháng (2023–2026) và tính toán % tăng/giảm so với tháng trước (MoM) cho các
điểm nóng dịch tễ cũ (không phụ thuộc Streamlit để kiểm thử đơn vị độc lập).
"""
from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

try:
    from . import gis_metrics, paths
    from .gis_mapper import normalize_hcmc_district_name
    from .mongo_data_service import mongo_data_service
except ImportError:
    import gis_metrics
    import paths
    from gis_mapper import normalize_hcmc_district_name
    try:
        from mongo_data_service import mongo_data_service
    except ImportError:
        mongo_data_service = None

_EXCEL_EPOCH = datetime(1899, 12, 30)
_HCMC_CENTER = (10.7769, 106.7009)
_UNKNOWN_REGIONS = {"", "chưa rõ", "chưa xác định", "nan", "none", "tất cả các phường"}


def format_vi_int(val: Optional[float]) -> str:
    """Định dạng số nguyên kiểu Việt Nam (dấu chấm ngăn cách hàng nghìn, VD: 8.558)."""
    if val is None:
        return "—"
    try:
        if pd.isna(val):
            return "—"
        n = int(round(float(val)))
        return f"{n:,}".replace(",", ".")
    except Exception:
        return "—"


def format_vi_pct(val: Optional[float], *, is_new: bool = False) -> str:
    """Định dạng phần trăm tăng/giảm kiểu Việt Nam (dấu phẩy thập phân, VD: +128,6%)."""
    if is_new or val is None:
        return "Mới xuất hiện"
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return "Mới xuất hiện"
        if f > 0:
            return f"+{f:.1f}%".replace(".", ",")
        if f < 0:
            return f"{f:.1f}%".replace(".", ",")
        return "0,0%"
    except Exception:
        return "Mới xuất hiện"


def _to_opt_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    try:
        if pd.isna(val):
            return None
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except Exception:
        s = str(val).strip().replace(",", "")
        if not s:
            return None
        try:
            return float(s)
        except Exception:
            return None


def _to_opt_int(val: Any) -> Optional[int]:
    f = _to_opt_float(val)
    if f is None:
        return None
    return int(round(f))


def _format_excel_date(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y")
    if isinstance(val, date):
        return val.strftime("%d/%m/%Y")
    f = _to_opt_float(val)
    if f is not None and 20000 <= f <= 80000:
        dt = _EXCEL_EPOCH + timedelta(days=int(round(f)))
        return dt.strftime("%d/%m/%Y")
    return str(val).strip()


def _col_letters_to_idx(col_ref: str) -> int:
    idx = 0
    for ch in col_ref:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
        elif "a" <= ch <= "z":
            idx = idx * 26 + (ord(ch) - ord("a") + 1)
        else:
            break
    return max(0, idx - 1)


def _read_excel_rows_stdlib(xlsx_path: Path) -> List[List[Any]]:
    """Fallback đọc trực tiếp XML bên trong file .xlsx nếu thiếu openpyxl."""
    ns_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns = {"x": ns_main}
    rows_out: List[List[Any]] = []
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall("x:si", ns):
                parts = [t.text or "" for t in si.iter(f"{{{ns_main}}}t")]
                shared_strings.append("".join(parts))

        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in zf.namelist():
            candidates = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not candidates:
                return []
            sheet_name = candidates[0]

        root = ET.fromstring(zf.read(sheet_name))
        for r_el in root.findall(".//x:sheetData/x:row", ns):
            row_vals: Dict[int, Any] = {}
            max_idx = -1
            for c_el in r_el.findall("x:c", ns):
                ref = c_el.attrib.get("r", "")
                col_idx = _col_letters_to_idx(ref) if ref else (max_idx + 1)
                max_idx = max(max_idx, col_idx)
                ctype = c_el.attrib.get("t", "")
                val: Any = None
                if ctype == "inlineStr":
                    parts = [t.text or "" for t in c_el.iter(f"{{{ns_main}}}t")]
                    val = "".join(parts)
                else:
                    v_el = c_el.find("x:v", ns)
                    if v_el is not None and v_el.text is not None:
                        raw_txt = v_el.text
                        if ctype == "s":
                            try:
                                val = shared_strings[int(raw_txt)]
                            except Exception:
                                val = raw_txt
                        elif ctype in ("str", "b", "e"):
                            val = raw_txt
                        else:
                            try:
                                num = float(raw_txt)
                                val = int(num) if num.is_integer() else num
                            except Exception:
                                val = raw_txt
                row_vals[col_idx] = val
            if max_idx >= 0:
                rows_out.append([row_vals.get(i) for i in range(max_idx + 1)])
    return rows_out


def _read_excel_rows(xlsx_path: Path) -> List[List[Any]]:
    """Đọc các dòng giá trị (data_only=True) từ sheet đầu tiên của file Excel."""
    try:
        import openpyxl  # type: ignore

        wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
        try:
            ws = wb.active
            return [list(row) for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    except ImportError:
        return _read_excel_rows_stdlib(xlsx_path)


def _cell(row: List[Any], idx: int) -> Any:
    return row[idx] if idx < len(row) else None


def _str_cell(row: List[Any], idx: int) -> str:
    val = _cell(row, idx)
    if val is None:
        return ""
    return str(val).strip()


def _deserialize_official_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Chuyển payload JSON lưu trên MongoDB (key 'YYYY-MM') về tuple key (year, month)."""
    raw_months = payload.get("months") or {}
    months: Dict[Tuple[int, int], Dict[str, Any]] = {}
    if isinstance(raw_months, dict):
        for k, rec in raw_months.items():
            if isinstance(k, tuple) and len(k) == 2:
                months[(int(k[0]), int(k[1]))] = rec
            elif isinstance(k, str) and "-" in k:
                parts = k.split("-", 1)
                months[(int(parts[0]), int(parts[1]))] = rec
            elif isinstance(rec, dict) and rec.get("year") and rec.get("month"):
                months[(int(rec["year"]), int(rec["month"]))] = rec
    elif isinstance(raw_months, list):
        for rec in raw_months:
            if isinstance(rec, dict) and rec.get("year") and rec.get("month"):
                months[(int(rec["year"]), int(rec["month"]))] = rec

    return {
        "months": months,
        "years": [int(y) for y in (payload.get("years") or [])],
        "max_monthly_cases": int(payload.get("max_monthly_cases") or 0),
        "source_path": str(payload.get("source_path") or "mongodb://hcmc_official_cases/hcmc_official_2023_2026"),
    }


def _apply_local_overlay(ds: Dict[str, Any], overlay_path: Optional[Path] = None) -> Dict[str, Any]:
    """Áp dụng các bản nháp tuần mới đã được Admin duyệt từ file JSON cục bộ (khi ngoại tuyến)."""
    ov_p = Path(
        overlay_path
        if overlay_path is not None
        else getattr(
            paths,
            "HCMC_OFFICIAL_OVERLAY_FILE",
            paths.PROCESSED_DIR / "hcmc_official_cases_overlay.json",
        )
    )
    if not ov_p.exists():
        return ds
    try:
        ov_data = json.loads(ov_p.read_text(encoding="utf-8"))
        if isinstance(ov_data, dict) and ov_data.get("months"):
            ov_ds = _deserialize_official_payload(ov_data)
            months = dict(ds.get("months") or {})
            years = set(ds.get("years") or [])
            max_mc = int(ds.get("max_monthly_cases") or 0)
            for key, ov_rec in (ov_ds.get("months") or {}).items():
                years.add(int(key[0]))
                months[key] = ov_rec
                sr = ov_rec.get("summary_row") or {}
                cand = sr.get("m_total") if sr.get("m_total") is not None else sr.get("j_sum")
                if cand is not None and float(cand) > max_mc:
                    max_mc = int(round(float(cand)))
            return {
                "months": months,
                "years": sorted(years, reverse=True),
                "max_monthly_cases": max_mc,
                "source_path": str(ds.get("source_path") or "") + " + overlay",
            }
    except Exception:
        pass
    return ds


def _serialize_official_payload(ds: Dict[str, Any]) -> Dict[str, Any]:
    raw_months = ds.get("months") or {}
    ser_months: Dict[str, Dict[str, Any]] = {}
    for k, rec in raw_months.items():
        if isinstance(k, tuple) and len(k) == 2:
            key_str = f"{int(k[0]):04d}-{int(k[1]):02d}"
        else:
            key_str = str(k)
        ser_months[key_str] = dict(rec)
    return {
        "months": ser_months,
        "years": sorted({int(y) for y in (ds.get("years") or [])}, reverse=True),
        "max_monthly_cases": int(ds.get("max_monthly_cases") or 0),
        "source_path": str(ds.get("source_path") or "hcmc_official_2023_2026"),
        "updated_at": datetime.now().isoformat(),
    }


def upsert_hcmc_official_week_record(
    year: int,
    month: int,
    week: int,
    week_cases: Optional[float],
    *,
    cum_cases: Optional[float] = None,
    from_date: str = "",
    to_date: str = "",
    boundary_scope: str = "Địa giới mới (sau sáp nhập)",
    source: str = "Thông báo HCDC TP.HCM (Admin duyệt)",
    notes: str = "",
    overlay_path: Optional[Path] = None,
    base_dataset: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Thêm hoặc cập nhật an toàn số liệu một tuần mới đã được Admin duyệt vào
    bộ số liệu chính thức `hcmc_official_cases` (không ghi đè mất các tuần lịch sử).
    """
    yr = int(year)
    mo = int(month)
    wk = int(week)
    if mo < 1 or mo > 12:
        raise ValueError(f"Tháng không hợp lệ: {mo}")
    if wk < 1 or wk > 53:
        raise ValueError(f"Tuần dịch tễ không hợp lệ: {wk}")

    ds = dict(base_dataset) if base_dataset is not None else load_hcmc_official_excel()
    months: Dict[Tuple[int, int], Dict[str, Any]] = {
        k: dict(v) for k, v in (ds.get("months") or {}).items()
    }
    years_set = {int(y) for y in (ds.get("years") or [])}
    years_set.add(yr)

    key = (yr, mo)
    rec = dict(
        months.get(key)
        or {
            "year": yr,
            "month": mo,
            "weeks": [],
            "total_weeks": 0,
            "summary_row": {},
        }
    )
    weeks = [dict(w) for w in (rec.get("weeks") or [])]

    w_val = _to_opt_float(week_cases)
    c_val = _to_opt_float(cum_cases)
    new_entry = {
        "week": wk,
        "from_date": str(from_date or "").strip(),
        "to_date": str(to_date or "").strip(),
        "week_cases_reported": w_val,
        "cum_reported": c_val,
        "week_cases_inferred": None,
        "cum_inferred": None,
        "week_cases_agg": w_val,
        "cum_agg": c_val,
        "data_type": "Báo cáo HCDC (Admin duyệt)",
        "boundary_scope": boundary_scope,
        "source": source,
        "notes": notes or f"Cập nhật tự động & duyệt lúc {datetime.now().strftime('%d/%m/%Y %H:%M')}",
    }

    replaced = False
    for idx, existing in enumerate(weeks):
        if _to_opt_int(existing.get("week")) == wk:
            merged_w = dict(existing)
            if w_val is not None:
                merged_w["week_cases_reported"] = w_val
                merged_w["week_cases_agg"] = w_val
            if c_val is not None:
                merged_w["cum_reported"] = c_val
                merged_w["cum_agg"] = c_val
            if from_date:
                merged_w["from_date"] = from_date
            if to_date:
                merged_w["to_date"] = to_date
            merged_w["boundary_scope"] = boundary_scope or merged_w.get("boundary_scope", "")
            merged_w["source"] = source
            merged_w["notes"] = new_entry["notes"]
            merged_w["data_type"] = "Báo cáo HCDC (Admin duyệt)"
            weeks[idx] = merged_w
            replaced = True
            break
    if not replaced:
        weeks.append(new_entry)

    weeks.sort(key=lambda x: _to_opt_int(x.get("week")) or 0)
    rec["weeks"] = weeks
    rec["total_weeks"] = max(int(rec.get("total_weeks") or 0), len(weeks))

    # Recompute summary j_sum and k_end safely without wiping historical m_total unless incomplete
    summary = dict(rec.get("summary_row") or {})
    avail_cases = [float(w["week_cases_agg"]) for w in weeks if w.get("week_cases_agg") is not None]
    if avail_cases:
        summary["j_sum"] = round(sum(avail_cases), 0)
    avail_cums = [float(w["cum_agg"]) for w in weeks if w.get("cum_agg") is not None]
    if avail_cums:
        summary["k_end"] = round(avail_cums[-1], 0)
    if not summary.get("boundary_scope"):
        summary["boundary_scope"] = boundary_scope
    rec["summary_row"] = summary
    months[key] = rec

    max_mc = int(ds.get("max_monthly_cases") or 0)
    for m_rec in months.values():
        sr = m_rec.get("summary_row") or {}
        cand = sr.get("m_total") if sr.get("m_total") is not None else sr.get("j_sum")
        if cand is not None and float(cand) > max_mc:
            max_mc = int(round(float(cand)))

    updated_ds = {
        "months": months,
        "years": sorted(years_set, reverse=True),
        "max_monthly_cases": max_mc,
        "source_path": str(ds.get("source_path") or "hcmc_official_2023_2026"),
    }
    serialized = _serialize_official_payload(updated_ds)

    mongo_ok = False
    if mongo_data_service and getattr(mongo_data_service, "is_connected", False):
        try:
            mongo_ok = bool(
                mongo_data_service.save_json_document(
                    "hcmc_official_2023_2026",
                    serialized,
                    collection_name="hcmc_official_cases",
                )
            )
        except Exception:
            mongo_ok = False

    if (not mongo_ok) or overlay_path is not None or getattr(mongo_data_service, "write_local_cache", False):
        ov_p = Path(
            overlay_path
            if overlay_path is not None
            else getattr(
                paths,
                "HCMC_OFFICIAL_OVERLAY_FILE",
                paths.PROCESSED_DIR / "hcmc_official_cases_overlay.json",
            )
        )
        try:
            ov_p.parent.mkdir(parents=True, exist_ok=True)
            ov_p.write_text(
                json.dumps(serialized, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    return {
        "year": yr,
        "month": mo,
        "week": wk,
        "replaced": replaced,
        "mongo_saved": mongo_ok,
        "week_record": new_entry,
        "dataset": updated_ds,
    }


def load_hcmc_official_excel(xlsx_path: Optional[Path] = None) -> Dict[str, Any]:
    """Đọc & chuẩn hóa số liệu ca mắc SXH TP.HCM theo tuần/tháng (ưu tiên MongoDB, fallback Excel local)."""
    if xlsx_path is not None:
        explicit = Path(xlsx_path)
        if explicit.exists():
            target = explicit
        elif mongo_data_service and mongo_data_service.is_connected:
            doc = mongo_data_service.load_json_document(
                "hcmc_official_2023_2026",
                collection_name="hcmc_official_cases",
            )
            if isinstance(doc, dict) and doc.get("months"):
                return _deserialize_official_payload(doc)
            return {"months": {}, "years": [], "max_monthly_cases": 0, "source_path": str(explicit)}
        else:
            return {"months": {}, "years": [], "max_monthly_cases": 0, "source_path": str(explicit)}
    else:
        if mongo_data_service and mongo_data_service.is_connected:
            doc = mongo_data_service.load_json_document(
                "hcmc_official_2023_2026",
                collection_name="hcmc_official_cases",
            )
            if isinstance(doc, dict) and doc.get("months"):
                return _deserialize_official_payload(doc)

        target = Path(
            getattr(
                paths,
                "HCMC_OFFICIAL_CASES_XLSX",
                paths.RAW_DATA_DIR / "sot_xuat_huyet_tphcm_tuan_thang_gop_2023_2026.xlsx",
            )
        )
        if not target.exists():
            return {"months": {}, "years": [], "max_monthly_cases": 0, "source_path": str(target)}

    raw_rows = _read_excel_rows(target)
    header_idx = None
    for idx, row in enumerate(raw_rows):
        c0 = _str_cell(row, 0).lower()
        c1 = _str_cell(row, 1).lower()
        if c0 == "năm" and c1 == "tháng":
            header_idx = idx
            break

    if header_idx is None:
        return {"months": {}, "years": [], "max_monthly_cases": 0, "source_path": str(target)}

    months: Dict[Tuple[int, int], Dict[str, Any]] = {}
    years_set = set()
    max_monthly_cases = 0

    for row in raw_rows[header_idx + 1 :]:
        c0_raw = _cell(row, 0)
        c0_txt = _str_cell(row, 0)
        if not c0_txt or c0_txt.upper().startswith("GHI CHÚ"):
            if months:
                break
            continue

        year_val = _to_opt_int(c0_raw)
        if year_val is None or year_val < 2000 or year_val > 2100:
            continue

        month_val = _to_opt_int(_cell(row, 1))
        col_c = _str_cell(row, 2)
        if col_c.upper().startswith("TỔNG CẢ NĂM") or month_val is None:
            continue
        if month_val < 1 or month_val > 12:
            continue

        years_set.add(year_val)
        key = (year_val, month_val)
        rec = months.setdefault(
            key,
            {
                "year": year_val,
                "month": month_val,
                "weeks": [],
                "total_weeks": 0,
                "summary_row": {},
            },
        )

        if col_c.upper().startswith("TỔNG THÁNG"):
            j_sum = _to_opt_float(_cell(row, 9))
            k_end = _to_opt_float(_cell(row, 10))
            m_total = _to_opt_float(_cell(row, 12))
            calc_note = _str_cell(row, 13)
            boundary_scope = _str_cell(row, 14)
            rec["summary_row"] = {
                "j_sum": j_sum,
                "k_end": k_end,
                "m_total": m_total,
                "calc_note": calc_note,
                "boundary_scope": boundary_scope,
            }
            if m_total is not None and m_total > max_monthly_cases:
                max_monthly_cases = int(round(m_total))
            elif j_sum is not None and j_sum > max_monthly_cases:
                max_monthly_cases = int(round(j_sum))
        else:
            week_num = _to_opt_int(_cell(row, 2))
            if week_num is None:
                continue
            w_rep = _to_opt_float(_cell(row, 5))
            c_rep = _to_opt_float(_cell(row, 6))
            w_inf = _to_opt_float(_cell(row, 7))
            c_inf = _to_opt_float(_cell(row, 8))
            w_agg = _to_opt_float(_cell(row, 9))
            if w_agg is None:
                w_agg = w_rep if w_rep is not None else w_inf
            c_agg = _to_opt_float(_cell(row, 10))
            if c_agg is None:
                c_agg = c_rep if c_rep is not None else c_inf

            rec["weeks"].append(
                {
                    "week": week_num,
                    "from_date": _format_excel_date(_cell(row, 3)),
                    "to_date": _format_excel_date(_cell(row, 4)),
                    "week_cases_reported": w_rep,
                    "cum_reported": c_rep,
                    "week_cases_inferred": w_inf,
                    "cum_inferred": c_inf,
                    "week_cases_agg": w_agg,
                    "cum_agg": c_agg,
                    "data_type": _str_cell(row, 11),
                    "boundary_scope": _str_cell(row, 14),
                    "source": _str_cell(row, 15),
                    "notes": _str_cell(row, 16),
                }
            )
            rec["total_weeks"] = len(rec["weeks"])

    ds_out = {
        "months": months,
        "years": sorted(years_set, reverse=True),
        "max_monthly_cases": max_monthly_cases,
        "source_path": str(target),
    }
    if xlsx_path is None:
        return _apply_local_overlay(ds_out)
    return ds_out


def _evaluate_month_record(rec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not rec:
        return {
            "display_mode": "no_data",
            "display_cases": None,
            "has_data": False,
            "is_complete": False,
            "ytd_cumulative": None,
            "latest_week": None,
            "latest_date_str": "",
            "weeks_with_data": 0,
            "total_weeks": 0,
            "calc_note": "",
            "boundary_scope": "",
            "sublabel": "Chưa có số liệu",
            "weeks_detail": [],
        }

    weeks: List[Dict[str, Any]] = rec.get("weeks") or []
    summary = rec.get("summary_row") or {}
    total_weeks = int(rec.get("total_weeks") or len(weeks))
    m_total = summary.get("m_total")
    j_sum = summary.get("j_sum")
    k_end = summary.get("k_end")
    calc_note = str(summary.get("calc_note") or "").strip()

    boundary_scope = str(summary.get("boundary_scope") or "").strip()
    if not boundary_scope and weeks:
        scopes = [str(w.get("boundary_scope") or "").strip() for w in weeks if w.get("boundary_scope")]
        if scopes:
            boundary_scope = scopes[-1]

    weeks_with_cases = [w for w in weeks if w.get("week_cases_agg") is not None]
    weeks_with_any = [
        w for w in weeks if w.get("week_cases_agg") is not None or w.get("cum_agg") is not None
    ]

    latest_week_cases = weeks_with_cases[-1] if weeks_with_cases else None
    latest_week_any = weeks_with_any[-1] if weeks_with_any else None

    ytd_cum = k_end
    if ytd_cum is None:
        cums = [w.get("cum_agg") for w in weeks if w.get("cum_agg") is not None]
        if cums:
            ytd_cum = cums[-1]

    sum_avail = None
    if weeks_with_cases:
        sum_avail = float(j_sum) if j_sum is not None else sum(float(w["week_cases_agg"]) for w in weeks_with_cases)

    if m_total is not None:
        display_mode = "monthly_complete"
        display_cases: Optional[int] = int(round(float(m_total)))
        has_data = True
        is_complete = True
        latest_week_num = (
            int(latest_week_any["week"])
            if latest_week_any
            else (int(weeks[-1]["week"]) if weeks else None)
        )
        latest_date_str = str((latest_week_any or (weeks[-1] if weeks else {})).get("to_date") or "")
        if "chênh lệch" in calc_note.lower():
            sublabel = "Cuối tháng · chênh lệch tích lũy"
        elif "cũ + mới" in boundary_scope.lower():
            sublabel = f"Đủ {total_weeks} tuần · gồm địa giới cũ & mới"
        else:
            sublabel = f"Cuối tháng · đủ {total_weeks} tuần"
    elif sum_avail is not None and weeks_with_cases:
        display_mode = "monthly_partial"
        display_cases = int(round(sum_avail))
        has_data = True
        is_complete = False
        latest_week_num = int(latest_week_cases["week"])
        latest_date_str = str(latest_week_cases.get("to_date") or "")
        sublabel = f"Đến tuần {latest_week_num} ({len(weeks_with_cases)}/{total_weeks} tuần)"
    elif ytd_cum is not None:
        display_mode = "cumulative_only"
        display_cases = int(round(float(ytd_cum)))
        has_data = True
        is_complete = False
        latest_week_num = int(latest_week_any["week"]) if latest_week_any else None
        latest_date_str = str((latest_week_any or {}).get("to_date") or "")
        sublabel = (
            f"Tích lũy đến tuần {latest_week_num}"
            if latest_week_num is not None
            else "Tích lũy từ đầu năm"
        )
    else:
        display_mode = "no_data"
        display_cases = None
        has_data = False
        is_complete = False
        latest_week_num = None
        latest_date_str = ""
        sublabel = "Chưa có số liệu"

    weeks_detail = [
        {
            "week": int(w["week"]),
            "from_date": w.get("from_date", ""),
            "to_date": w.get("to_date", ""),
            "cases": _to_opt_int(w.get("week_cases_agg")),
            "cases_formatted": format_vi_int(w.get("week_cases_agg")),
            "cumulative": _to_opt_int(w.get("cum_agg")),
            "cum_formatted": format_vi_int(w.get("cum_agg")),
            "data_type": w.get("data_type", ""),
            "source": w.get("source", ""),
        }
        for w in weeks
    ]

    return {
        "display_mode": display_mode,
        "display_cases": display_cases,
        "has_data": has_data,
        "is_complete": is_complete,
        "ytd_cumulative": _to_opt_int(ytd_cum),
        "latest_week": latest_week_num,
        "latest_date_str": latest_date_str,
        "weeks_with_data": len(weeks_with_cases),
        "total_weeks": total_weeks,
        "calc_note": calc_note,
        "boundary_scope": boundary_scope,
        "sublabel": sublabel,
        "weeks_detail": weeks_detail,
    }


def get_hcmc_month_case_summary(
    year: int,
    month: int,
    dataset: Optional[Dict[str, Any]] = None,
    xlsx_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Trả về dữ liệu vòng tròn lớn màu cam đỏ hiển thị tổng ca SXH thực tế TP.HCM."""
    ds = dataset if dataset is not None else load_hcmc_official_excel(xlsx_path)
    months_map = ds.get("months") or {}
    yr = int(year)
    mo = int(month)

    cur_ev = _evaluate_month_record(months_map.get((yr, mo)))
    py, pm = gis_metrics.shift_ym(yr, mo, -1)
    prev_ev = _evaluate_month_record(months_map.get((py, pm)))

    mom_change_pct: Optional[float] = None
    mom_note = ""
    if cur_ev["display_mode"] == "no_data":
        mom_note = "Chưa có số liệu công bố cho tháng này"
    elif cur_ev["display_mode"] == "cumulative_only":
        mom_note = "Chỉ có mốc tích lũy đầu năm — chưa đủ số liệu tuần để tính tổng tháng"
    elif cur_ev["display_mode"] == "monthly_partial":
        mom_note = f"Tháng chưa đủ tuần ({cur_ev['weeks_with_data']}/{cur_ev['total_weeks']} tuần)"
    else:
        cur_scope = cur_ev["boundary_scope"].lower()
        prev_scope = prev_ev["boundary_scope"].lower()
        if (
            not cur_scope
            or not prev_scope
            or cur_scope != prev_scope
            or "cũ + mới" in cur_scope
            or "cũ + mới" in prev_scope
        ):
            mom_note = "Không so trực tiếp tháng trước (thay đổi địa giới sáp nhập từ tuần 26/2025)"
        elif prev_ev["display_mode"] == "monthly_complete" and (prev_ev["display_cases"] or 0) > 0:
            prev_c = float(prev_ev["display_cases"])
            cur_c = float(cur_ev["display_cases"] or 0)
            mom_change_pct = round(((cur_c - prev_c) / prev_c) * 100.0, 1)
            mom_note = (
                f"{format_vi_pct(mom_change_pct)} so với T{pm:02d}/{py} "
                f"({format_vi_int(prev_c)} ca)"
            )
        else:
            mom_note = f"Tháng trước (T{pm:02d}/{py}) chưa đủ số liệu tổng tháng"

    ref_max = max(float(ds.get("max_monthly_cases") or 11591), 1.0)
    if cur_ev["has_data"] and cur_ev["display_cases"] is not None:
        ratio = min(1.0, max(0.0, float(cur_ev["display_cases"]) / ref_max))
        radius_px = int(round(50.0 + 24.0 * math.sqrt(ratio)))
    else:
        radius_px = 52

    ytd_val = cur_ev["ytd_cumulative"]
    return {
        "lat": _HCMC_CENTER[0],
        "lon": _HCMC_CENTER[1],
        "year": yr,
        "month": mo,
        "period_label": f"T{mo:02d}/{yr}",
        "has_data": cur_ev["has_data"],
        "is_complete": cur_ev["is_complete"],
        "display_mode": cur_ev["display_mode"],
        "cases": cur_ev["display_cases"],
        "cases_formatted": format_vi_int(cur_ev["display_cases"]) if cur_ev["has_data"] else "Chưa có số liệu",
        "ytd_cumulative": ytd_val,
        "ytd_formatted": format_vi_int(ytd_val) if ytd_val is not None else "—",
        "radius_px": radius_px,
        "sublabel": cur_ev["sublabel"],
        "latest_week": cur_ev["latest_week"],
        "latest_date_str": cur_ev["latest_date_str"],
        "weeks_with_data": cur_ev["weeks_with_data"],
        "total_weeks": cur_ev["total_weeks"],
        "calc_note": cur_ev["calc_note"],
        "boundary_scope": cur_ev["boundary_scope"],
        "mom_change_pct": mom_change_pct,
        "mom_note": mom_note,
        "weeks_detail": cur_ev["weeks_detail"],
        "source_label": "HCDC & Sở Y tế TP.HCM (số liệu tuần/tháng tổng hợp 2023–2026)",
    }


def _aggregate_hotspot_period(
    df: pd.DataFrame,
    year: int,
    month: int,
    *,
    level: str,
    norm_fn,
) -> Dict[Any, Dict[str, Any]]:
    sub = df[(df["_y"] == int(year)) & (df["_m"] == int(month))]
    if sub.empty:
        return {}

    out: Dict[Any, Dict[str, Any]] = {}
    for _, r in sub.iterrows():
        cs = float(_to_opt_float(r.get("cases")) or 0.0)
        dist_raw = str(r.get("district") or "").strip()
        dist_norm = norm_fn(dist_raw)
        ward_raw = str(r.get("ward") or "").strip()
        lat = _to_opt_float(r.get("lat"))
        lon = _to_opt_float(r.get("lon"))

        if level == "cluster":
            name = str(r.get("name") or r.get("street_name") or ward_raw or dist_norm).strip()
            if not name:
                continue
            if dist_norm.lower() in _UNKNOWN_REGIONS and ward_raw.lower() in _UNKNOWN_REGIONS:
                continue
            key: Any = name
            display_name = name
        elif level == "ward":
            if ward_raw.lower() in _UNKNOWN_REGIONS or dist_norm.lower() in _UNKNOWN_REGIONS:
                continue
            key = (dist_norm, ward_raw.lower())
            display_name = f"{ward_raw} ({dist_norm})"
        else:
            if dist_norm.lower() in _UNKNOWN_REGIONS:
                continue
            key = dist_norm
            display_name = dist_norm

        rec = out.get(key)
        if rec is None:
            out[key] = {
                "key": key,
                "name": display_name,
                "district": dist_raw or dist_norm,
                "norm_district": dist_norm,
                "ward": ward_raw,
                "level_label": str(r.get("level") or ""),
                "risk_level": str(r.get("risk_level") or ""),
                "radius_meters": _to_opt_float(r.get("radius_meters")) or 450.0,
                "recommendation": str(r.get("recommendation") or ""),
                "cluster_id": str(r.get("cluster_id") or display_name),
                "cases": cs,
                "_lats": [lat] if lat is not None else [],
                "_lons": [lon] if lon is not None else [],
            }
        else:
            rec["cases"] += cs
            if lat is not None:
                rec["_lats"].append(lat)
            if lon is not None:
                rec["_lons"].append(lon)

    for rec in out.values():
        lats = rec.pop("_lats", [])
        lons = rec.pop("_lons", [])
        rec["lat"] = (sum(lats) / len(lats)) if lats else None
        rec["lon"] = (sum(lons) / len(lons)) if lons else None
    return out


def _classify_mom_trend(curr_cases: float, prev_cases: float) -> Dict[str, Any]:
    if prev_cases > 0.0:
        mom_pct = round(((curr_cases - prev_cases) / prev_cases) * 100.0, 1)
        if mom_pct > 0.0:
            trend_dir = "up"
            trend_badge = f"▲ {format_vi_pct(mom_pct)}"
            color = "#B91C1C" if mom_pct >= 50.0 else "#DC2626"
            trend_level = "🔴 Tăng mạnh" if mom_pct >= 50.0 else "🟠 Tăng"
        elif mom_pct < 0.0:
            trend_dir = "down"
            trend_badge = f"▼ {format_vi_pct(mom_pct)}"
            color = "#0F766E"
            trend_level = "🟢 Giảm"
        else:
            trend_dir = "flat"
            trend_badge = "● 0,0%"
            color = "#D97706"
            trend_level = "🟡 Ổn định"
        sort_value = float(mom_pct)
        trend_magnitude = round(max(1.0, mom_pct + 100.0), 1)
    else:
        mom_pct = None
        trend_dir = "new"
        trend_badge = "🆕 Mới xuất hiện"
        color = "#EA580C"
        trend_level = "🆕 Điểm nóng mới"
        # Xếp sau các điểm tăng dương thực sự, trước các điểm 0% và giảm âm
        sort_value = 0.0001 + min(0.00009, float(curr_cases) * 1e-6)
        trend_magnitude = 125.0

    return {
        "mom_pct": mom_pct,
        "trend_dir": trend_dir,
        "trend_badge": trend_badge,
        "color": color,
        "trend_level": trend_level,
        "sort_value": sort_value,
        "trend_magnitude": trend_magnitude,
    }


def compute_hotspot_mom_changes(
    df: Optional[pd.DataFrame],
    sel_year: int,
    sel_month: int,
    *,
    level: str,
    province: str = "TP. Hồ Chí Minh",
    district_filter: str = "Tất cả Quận/Huyện",
    ward_filter: str = "Tất cả Phường/Xã",
    risk_filter: str = "Tất cả mức",
    normalize_dist=None,
) -> Dict[str, Any]:
    """Tính % tăng/giảm của các điểm nóng từ dữ liệu cũ so với tháng liền trước."""
    yr = int(sel_year)
    mo = int(sel_month)
    norm_fn = normalize_dist or normalize_hcmc_district_name

    if df is None or df.empty or "cases" not in df.columns:
        py, pm = gis_metrics.shift_ym(yr, mo, -1)
        return {
            "items": [],
            "ref_year": yr,
            "ref_month": mo,
            "prev_year": py,
            "prev_month": pm,
            "ref_label": f"T{mo:02d}/{yr}",
            "prev_label": f"T{pm:02d}/{py}",
            "is_historical_fallback": False,
        }

    work = df.copy()
    if "province" in work.columns and province:
        work = work[work["province"].astype(str) == province]
    work["_y"] = pd.to_numeric(work.get("year"), errors="coerce")
    work["_m"] = pd.to_numeric(work.get("month"), errors="coerce")
    work = work.dropna(subset=["_y", "_m"]).copy()
    if work.empty:
        py, pm = gis_metrics.shift_ym(yr, mo, -1)
        return {
            "items": [],
            "ref_year": yr,
            "ref_month": mo,
            "prev_year": py,
            "prev_month": pm,
            "ref_label": f"T{mo:02d}/{yr}",
            "prev_label": f"T{pm:02d}/{py}",
            "is_historical_fallback": False,
        }

    work["_y"] = work["_y"].astype(int)
    work["_m"] = work["_m"].astype(int)

    has_exact = not work[(work["_y"] == yr) & (work["_m"] == mo)].empty
    is_historical_fallback = False
    if has_exact:
        ref_year, ref_month = yr, mo
    elif yr >= 2026:
        prior = work[(work["_y"] < yr) & (work["_m"] == mo)]
        if not prior.empty:
            ref_year = int(prior["_y"].max())
            ref_month = mo
            is_historical_fallback = True
        else:
            latest = work.sort_values(["_y", "_m"]).iloc[-1]
            ref_year = int(latest["_y"])
            ref_month = int(latest["_m"])
            is_historical_fallback = True
    else:
        py, pm = gis_metrics.shift_ym(yr, mo, -1)
        return {
            "items": [],
            "ref_year": yr,
            "ref_month": mo,
            "prev_year": py,
            "prev_month": pm,
            "ref_label": f"T{mo:02d}/{yr}",
            "prev_label": f"T{pm:02d}/{py}",
            "is_historical_fallback": False,
        }

    prev_year, prev_month = gis_metrics.shift_ym(ref_year, ref_month, -1)
    curr_map = _aggregate_hotspot_period(work, ref_year, ref_month, level=level, norm_fn=norm_fn)
    prev_map = _aggregate_hotspot_period(work, prev_year, prev_month, level=level, norm_fn=norm_fn)

    dist_filter_norm = norm_fn(district_filter) if district_filter and district_filter != "Tất cả Quận/Huyện" else ""
    ward_filter_low = ward_filter.strip().lower() if ward_filter and ward_filter != "Tất cả Phường/Xã" else ""
    risk_filter_low = risk_filter.strip().lower() if risk_filter and risk_filter != "Tất cả mức" else ""

    items: List[Dict[str, Any]] = []
    for key, rec in curr_map.items():
        if dist_filter_norm and rec["norm_district"] != dist_filter_norm and rec["district"] != district_filter:
            continue
        if ward_filter_low and rec["ward"].strip().lower() != ward_filter_low:
            continue
        if risk_filter_low and risk_filter_low not in rec["risk_level"].strip().lower():
            continue

        prev_rec = prev_map.get(key)
        prev_cases = float(prev_rec["cases"]) if prev_rec else 0.0
        trend = _classify_mom_trend(float(rec["cases"]), prev_cases)

        item = dict(rec)
        item.update(trend)
        item["ref_label"] = f"T{ref_month:02d}/{ref_year}"
        item["prev_label"] = f"T{prev_month:02d}/{prev_year}"
        item["is_historical_fallback"] = is_historical_fallback
        items.append(item)

    items.sort(key=lambda it: (float(it["sort_value"]), float(it["cases"])), reverse=True)
    return {
        "items": items,
        "ref_year": ref_year,
        "ref_month": ref_month,
        "prev_year": prev_year,
        "prev_month": prev_month,
        "ref_label": f"T{ref_month:02d}/{ref_year}",
        "prev_label": f"T{prev_month:02d}/{prev_year}",
        "is_historical_fallback": is_historical_fallback,
    }


def build_hcmc_region_trend_choro(
    geojson: Optional[Dict[str, Any]],
    hotspot_result: Dict[str, Any],
    *,
    wx_lookup: Optional[Dict[str, Any]] = None,
    normalize_dist=None,
    is_ward_level: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """Tạo thuộc tính vùng GeoJSON TP.HCM chỉ mang xu hướng % điểm nóng (ẩn số ca cũ)."""
    if not geojson or not isinstance(geojson.get("features"), list):
        return {}

    norm_fn = normalize_dist or normalize_hcmc_district_name
    wx = wx_lookup or {}
    def_w = wx.get("TP. Hồ Chí Minh") or {"temp_mean": 27.5, "humidity_mean": 78.0, "rain_mm": 0.0}
    items = hotspot_result.get("items") or []
    ref_label = str(hotspot_result.get("ref_label") or "")
    prev_label = str(hotspot_result.get("prev_label") or "")
    is_hist_fb = bool(hotspot_result.get("is_historical_fallback"))

    # Gom nhóm theo (norm_dist, ward_low) và norm_dist để khớp chính xác các đa giác
    by_ward: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    by_dist: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        dn = str(it.get("norm_district") or norm_fn(it.get("district") or ""))
        wn = str(it.get("ward") or "").strip().lower()
        if dn:
            by_dist.setdefault(dn, []).append(it)
            if wn and wn not in _UNKNOWN_REGIONS:
                by_ward.setdefault((dn, wn), []).append(it)

    out: Dict[str, Dict[str, Any]] = {}
    for feat in geojson["features"]:
        props = feat.get("properties") or {}
        has_ward_prop = bool(props.get("ward"))
        r_key = str(props.get("adm1_name1") or props.get("ward") or "") if has_ward_prop else str(
            props.get("district") or props.get("adm1_name1") or "Khu vực"
        )
        if not r_key:
            continue

        dn = norm_fn(props.get("district") or r_key)
        wn = str(props.get("ward") or "").strip().lower()
        is_split = bool(props.get("is_ward_split", True)) if has_ward_prop else False

        matched: List[Dict[str, Any]] = []
        if (is_ward_level or has_ward_prop) and is_split and wn and wn not in _UNKNOWN_REGIONS:
            matched = by_ward.get((dn, wn), [])
        elif not has_ward_prop or not is_split:
            matched = by_dist.get(dn, [])

        if matched:
            if len(matched) == 1:
                m0 = matched[0]
                trend_meta = {
                    "mom_pct": m0.get("mom_pct"),
                    "trend_dir": m0.get("trend_dir"),
                    "trend_badge": m0.get("trend_badge"),
                    "color": m0.get("color"),
                    "trend_level": m0.get("trend_level"),
                    "trend_magnitude": m0.get("trend_magnitude", 100.0),
                }
            else:
                # Nếu một đa giác chứa nhiều tuyến phố, lấy điểm nóng biến động mạnh nhất theo sort_value
                best = max(matched, key=lambda x: float(x.get("sort_value", 0.0)))
                trend_meta = {
                    "mom_pct": best.get("mom_pct"),
                    "trend_dir": best.get("trend_dir"),
                    "trend_badge": best.get("trend_badge"),
                    "color": best.get("color"),
                    "trend_level": best.get("trend_level"),
                    "trend_magnitude": best.get("trend_magnitude", 100.0),
                }
            risk_color = trend_meta["color"]
            risk_label = trend_meta["trend_level"]
            rec_txt = (
                f"Biến động điểm nóng {trend_meta['trend_badge']} ({ref_label} so {prev_label}). "
                "Duy trì kiểm tra lăng quăng và xử lý điểm đọng nước."
            )
        else:
            trend_meta = {
                "mom_pct": None,
                "trend_dir": "none",
                "trend_badge": "Chưa ghi nhận điểm nóng",
                "color": "#CBD5E1",
                "trend_level": "Theo dõi",
                "trend_magnitude": 0.0,
            }
            risk_color = "#E2E8F0"
            risk_label = "Theo dõi"
            rec_txt = "Chưa ghi nhận điểm nóng trong kỳ đối chiếu; tiếp tục giám sát định kỳ."

        w_info = wx.get(r_key) or wx.get("TP. Hồ Chí Minh") or def_w
        out[r_key] = {
            "cases": 0,
            "hide_region_cases": True,
            "trend_magnitude": float(trend_meta["trend_magnitude"]),
            "mom_pct": trend_meta["mom_pct"],
            "trend_dir": trend_meta["trend_dir"],
            "trend_badge": trend_meta["trend_badge"],
            "trend_color": trend_meta["color"],
            "risk_tier": trend_meta["trend_dir"],
            "risk_label": risk_label,
            "risk_color": risk_color,
            "ref_label": ref_label,
            "prev_label": prev_label,
            "is_historical_fallback": is_hist_fb,
            "recommendation": rec_txt,
            "incidence_rate": None,
            "temp_mean": _to_opt_float(w_info.get("temp_mean")) or float(def_w.get("temp_mean", 27.5)),
            "humidity_mean": _to_opt_float(w_info.get("humidity_mean")) or float(def_w.get("humidity_mean", 78.0)),
            "rain_mm": _to_opt_float(w_info.get("rain_mm")) or float(def_w.get("rain_mm", 0.0)),
        }

    return out
