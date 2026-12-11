"""فحص أحقية تصاريح الروضة من شاشة (طلباتي -> المواعيد) — دوال نقية بدون جهاز (منقولة كما هي مع إعادة تنظيم)"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Optional, Tuple

from .errors import FlowError
from .textutil import normalize_arabic_digits, normalize_text

AR_MONTHS = {
    "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5, "يونيو": 6,
    "يوليو": 7, "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}


def _is_cancelled_permit_status(status: str) -> bool:
    s = normalize_text(status or "")
    return any(k in s for k in ("ملغي", "ملغاه", "الغاء", "cancel"))


def _is_unconfirmed_permit_status(status: str) -> bool:
    """حجز روضة قام به المعتمر لكن لم يؤكده بعد (مثل: لم يقم المستخدم بالتأكيد / بانتظار التأكيد)"""
    if _is_cancelled_permit_status(status):
        return False
    s = normalize_text(status or "")
    return any(k in s for k in (
        "لم يقم المستخدم بالتاكيد",
        "لم يتم التاكيد",
        "لم يؤكد",
        "لم يوكد",
        "غير مؤكد",
        "غير موكد",
        "منتظر التاكيد",
        "بانتظار التاكيد",
        "في انتظار التاكيد",
        "بانتظار تاكيد",
        "not confirmed",
        "did not confirm",
        "didn't confirm",
        "unconfirmed",
        "awaiting confirmation",
        "pending confirmation",
        "waiting for confirmation",
    ))


def _is_used_or_expired_permit_status(status: str) -> bool:
    if _is_cancelled_permit_status(status) or _is_unconfirmed_permit_status(status):
        return False
    s = normalize_text(status or "")
    # تجاهل عبارة "من قبل المستخدم" أو "المستخدم" حتى لا تختلط مع حالة "مستخدم" (Used)
    s_clean = s.replace("المستخدم", "").strip()
    return any(k in s_clean for k in ("مستخدم", "منتهي", "منته", "used", "expired", "completed"))


def _is_active_permit_status(status: str) -> bool:
    if _is_cancelled_permit_status(status):
        return False
    if _is_unconfirmed_permit_status(status):
        return True
    s = normalize_text(status or "")
    return any(k in s for k in (
        "مؤكد", "موكد", "ساري", "قادم", "فعال",
        "confirmed", "active", "pending", "upcoming", "valid",
    ))


def _is_any_permit_status_text(text: str) -> bool:
    return (
        _is_cancelled_permit_status(text)
        or _is_unconfirmed_permit_status(text)
        or _is_active_permit_status(text)
        or _is_used_or_expired_permit_status(text)
    )


def _parse_permit_date_with_span(text: str) -> Tuple[Optional[datetime], str]:
    """تحليل تاريخ التصريح وإرجاع (datetime, النص النظيف للتاريخ فقط بدون وقت أو زوائد)"""
    t = normalize_arabic_digits((text or "").strip())
    if not t:
        return None, ""
    en_months = {
        "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
        "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
        "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
        "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
    }
    ar_months_norm = {normalize_text(k): v for k, v in AR_MONTHS.items()}

    m_ar = re.search(r"(\d{1,2})\s+([\u0621-\u064A]+)\s+(\d{4})", t)
    if m_ar:
        day, mon_name, yr = int(m_ar.group(1)), normalize_text(m_ar.group(2)), int(m_ar.group(3))
        mon = ar_months_norm.get(mon_name)
        if mon:
            try:
                return datetime(yr, mon, day), m_ar.group(0).strip()
            except ValueError:
                pass

    m_en = re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", t)
    if m_en:
        day, mon_name, yr = int(m_en.group(1)), m_en.group(2).lower(), int(m_en.group(3))
        mon = en_months.get(mon_name)
        if mon:
            try:
                return datetime(yr, mon, day), m_en.group(0).strip()
            except ValueError:
                pass

    m_en2 = re.search(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", t)
    if m_en2:
        mon_name, day, yr = m_en2.group(1).lower(), int(m_en2.group(2)), int(m_en2.group(3))
        mon = en_months.get(mon_name)
        if mon:
            try:
                return datetime(yr, mon, day), m_en2.group(0).strip()
            except ValueError:
                pass

    m_iso = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", t)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))), m_iso.group(0).strip()
        except ValueError:
            pass

    m_dmy = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](20\d{2})\b", t)
    if m_dmy:
        try:
            return datetime(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1))), m_dmy.group(0).strip()
        except ValueError:
            pass
    return None, ""


def _parse_permit_date(text: str) -> Optional[datetime]:
    """تحليل تاريخ التصريح بعدة صيغ عربية وإنجليزية ورقمية (مع دعم الأرقام العربية الهندية)"""
    dt, _ = _parse_permit_date_with_span(text)
    return dt


def _extract_permit_time_str(text: str) -> str:
    """استخراج وقت الحجز (مثل 22:00 أو 10:30 PM أو 09:00 ص) حتى لو كان مدمجاً مع التاريخ في نفس السطر"""
    t = normalize_arabic_digits((text or "").strip())
    if not t:
        return ""
    m = re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?:\s*(?:[APap][Mm]|ص|م))?(?!\d)", t)
    return m.group(0).strip() if m else ""


def _format_permit_appointment(date_str: str, time_str: str) -> str:
    d = (date_str or "").strip()
    tm = (time_str or "").strip()
    if d and tm:
        return f"{d} الساعة {tm}" if tm not in d else d
    if d:
        return d
    if tm:
        return f"الساعة {tm}"
    return "غير محدد"


def _extract_ordered_permit_nodes(xml_str: str) -> list:
    """
    قراءة نصوص شاشة (طلباتي -> المواعيد) بترتيب بصري من الأعلى للأسفل ومن اليمين لليسار داخل نفس السطر
    بحيث لا يضيع أي عنصر في Jetpack Compose (مثل شارة 'لم يقم المستخدم بالتأكيد' على يسار 'رقم الحجز' أو الوقت على يسار التاريخ).
    """
    all_items = []
    bounds_re = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
    for page_idx, chunk in enumerate((xml_str or "").split("\n<!--NEXT_PAGE-->\n")):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            root = ET.fromstring(chunk.encode("utf-8"))
        except Exception:
            continue

        raw_entries = []
        has_any_bounds = False
        seen_in_chunk = set()
        for seq_idx, n in enumerate(root.iter()):
            t_attr = (n.attrib.get("text") or "").strip()
            d_attr = (n.attrib.get("content-desc") or "").strip()
            b_attr = (n.attrib.get("bounds") or "").strip()

            candidates = []
            if t_attr:
                candidates.append(t_attr)
            if d_attr and d_attr != t_attr:
                candidates.append(d_attr)
            if not candidates:
                continue

            cy, cx = None, None
            bm = bounds_re.match(b_attr)
            if bm:
                has_any_bounds = True
                x1, y1, x2, y2 = int(bm.group(1)), int(bm.group(2)), int(bm.group(3)), int(bm.group(4))
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2

            for raw_txt in candidates:
                for sub_idx, line in enumerate(raw_txt.splitlines()):
                    line_s = line.strip()
                    if not line_s:
                        continue
                    dedup_key = (b_attr, line_s) if b_attr else (seq_idx, sub_idx, line_s)
                    if dedup_key in seen_in_chunk:
                        continue
                    seen_in_chunk.add(dedup_key)
                    line_cy = (cy + sub_idx * 2) if cy is not None else None
                    raw_entries.append((line_cy, cx, seq_idx, sub_idx, line_s))

        if has_any_bounds:
            with_b = [e for e in raw_entries if e[0] is not None]
            without_b = [e for e in raw_entries if e[0] is None]
            with_b.sort(key=lambda e: (e[0], -(e[1] or 0), e[2], e[3]))
            # تجميع العناصر التي تقع على نفس السطر الأفقي (فرق Y <= 36px) وترتيبها من اليمين لليسار (-cx)
            grouped_rows = []
            for entry in with_b:
                if not grouped_rows or abs(entry[0] - grouped_rows[-1][0][0]) > 36:
                    grouped_rows.append([entry])
                else:
                    grouped_rows[-1].append(entry)
            ordered = []
            for row in grouped_rows:
                row.sort(key=lambda e: (-(e[1] or 0), e[2], e[3]))
                ordered.extend(row)
            ordered.extend(without_b)
        else:
            ordered = raw_entries

        for e in ordered:
            all_items.append((page_idx, e[0], e[4]))
    return all_items



def evaluate_rawdah_permits_from_xml(xml_str: str, on_profile=None, on_permits=None) -> Tuple[bool, str, dict]:
    """
    فحص تصاريح الروضة الشريفة من شاشة طلباتي -> المواعيد (عربي وإنجليزي):
    - التصريح الملغي (ملغى من قبل المستخدم / Cancelled) لا يمنع الحجز ويُستثنى تماماً
    - لو المعتمر حجز ولم يؤكد بعد (لم يقم المستخدم بالتأكيد / بانتظار التأكيد) -> يحدد أنه حجز بس لسه مأكدش ويكتب الموعد المحجوز (التاريخ والساعة)
    - لو حاجز ومؤكد (مؤكد / ساري) -> مينفعش مع ذكر الموعد
    - لو مستخدم أو منتهي:
      - لو عدى 365 يوم على أحدث تصريح مستخدم/منتهي -> ينفع
      - لو لم يمر 365 يوم (أو تعذر قراءة تاريخه) -> مينفعش
    - لو لا توجد أي تصاريح روضة سارية أو مستخدمة -> ينفع
    """
    if xml_str and on_profile and on_permits and on_profile(xml_str) and not on_permits(xml_str):
        raise FlowError("تعذر فحص التصاريح: الشاشة ما زالت على البروفايل ولم تُفتح شاشة المواعيد/التصاريح")

    ordered_nodes = _extract_ordered_permit_nodes(xml_str)

    permits = []
    seen_keys = set()
    curr = None
    pending_status = ""
    pending_status_cy = None

    def _finalize_card(card: Optional[dict]):
        if not card:
            return
        if not (card.get("type") or card.get("status") or card.get("date") or card.get("reservation_id")):
            return
        dedup_key = (
            card["reservation_id"]
            if card.get("reservation_id")
            else (
                normalize_text(card.get("type", "")),
                normalize_text(card.get("status", "")),
                card.get("date_str", ""),
                card.get("time_str", ""),
            )
        )
        if dedup_key not in seen_keys:
            seen_keys.add(dedup_key)
            permits.append(card)

    for _page_idx, cy, t in ordered_nodes:
        t_clean = normalize_text(t)
        t_digits = normalize_arabic_digits(t).strip()
        is_header = (
            "رقم الحجز" in t_clean
            or "reservation" in t_clean
            or "booking" in t_clean
        )
        if is_header:
            _finalize_card(curr)
            m_res = re.search(r"\b(\d{6,14})\b", t_digits)
            res_id = m_res.group(1) if m_res else ""
            init_status = ""
            if pending_status and (
                cy is None
                or pending_status_cy is None
                or abs(cy - pending_status_cy) <= 75
            ):
                init_status = pending_status
            pending_status = ""
            pending_status_cy = None
            curr = {
                "id": f"رقم الحجز {res_id}".strip() if res_id else t,
                "reservation_id": res_id,
                "header_cy": cy,
                "awaiting_res_id": not bool(res_id),
                "type": "",
                "gate": "",
                "status": init_status,
                "date_str": "",
                "time_str": "",
                "date": None,
            }
            continue

        is_rawdah_type = (
            "تصريح الروضه" in t_clean
            or "الروضه الشريفه" in t_clean
            or ("الروضه" in t_clean and "تفاصيل" not in t_clean)
            or "rawdah" in t_clean
            or "rawda" in t_clean
        )
        is_status_txt = (not is_rawdah_type) and len(t) <= 60 and _is_any_permit_status_text(t)

        # لو ظهر عنوان التصريح مباشرة بدون سطر "رقم الحجز" في بعض الواجهات، ننشئ كرت تلقائياً
        if curr is None and is_rawdah_type:
            curr = {
                "id": f"rawdah_{len(permits) + 1}",
                "reservation_id": "",
                "header_cy": cy,
                "awaiting_res_id": False,
                "type": t,
                "gate": "",
                "status": pending_status,
                "date_str": "",
                "time_str": "",
                "date": None,
            }
            pending_status = ""
            pending_status_cy = None
            continue

        if curr is None:
            if is_status_txt:
                pending_status = t
                pending_status_cy = cy
            continue

        # التقاط رقم الحجز المنفصل في عقدة مستقلة بجوار "رقم الحجز" (مثل "1161647553")
        if curr.get("awaiting_res_id") and re.fullmatch(r"#?\s*\d{6,14}", t_digits):
            res_num = re.sub(r"\D", "", t_digits)
            curr["reservation_id"] = res_num
            curr["id"] = f"رقم الحجز {res_num}"
            curr["awaiting_res_id"] = False
            continue

        # لو الكرت الحالي اكتمل بالفعل وظهرت شارة حالة جديدة في بداية كرت تالٍ قبل "رقم الحجز" (في الواجهات الإنجليزية LTR)
        if is_status_txt:
            if not curr["status"]:
                curr["status"] = t
            elif curr.get("type") or curr.get("date") is not None:
                pending_status = t
                pending_status_cy = cy
            continue

        if is_rawdah_type and not curr["type"]:
            curr["type"] = t
            curr["awaiting_res_id"] = False
            continue

        if ("باب " in t or "gate" in t_clean) and not curr["gate"] and len(t) <= 45:
            curr["gate"] = t

        # فحص التاريخ والوقت بشكل مستقل (حتى لو كانا في نفس العقدة النصية مثل "10 ديسمبر 2026 22:00")
        if curr["date"] is None:
            parsed_dt, clean_date_s = _parse_permit_date_with_span(t)
            if parsed_dt is not None:
                curr["date"] = parsed_dt
                curr["date_str"] = clean_date_s or t
                curr["awaiting_res_id"] = False

        if not curr["time_str"]:
            tm_s = _extract_permit_time_str(t)
            if tm_s:
                curr["time_str"] = tm_s
                curr["awaiting_res_id"] = False

    _finalize_card(curr)

    rawdah_permits = [
        p for p in permits
        if any(k in normalize_text(p.get("type", "")) for k in ("الروضه", "rawdah", "rawda"))
    ]

    # 1-أ. هل المعتمر حجز موعد روضة لكن لم يؤكده بعد (مثل: "لم يقم المستخدم بالتأكيد")؟
    unconfirmed_rawdah = [p for p in rawdah_permits if _is_unconfirmed_permit_status(p.get("status", ""))]
    if unconfirmed_rawdah:
        p = unconfirmed_rawdah[0]
        date_disp = p.get("date_str") or ""
        time_disp = p.get("time_str") or ""
        appt_disp = _format_permit_appointment(date_disp, time_disp)
        stat_disp = p.get("status") or "لم يقم المستخدم بالتأكيد"
        reason = f"المعتمر حجز بس لسه مأكدش — الموعد: {appt_disp}"
        return False, reason, {
            "status": stat_disp,
            "date": date_disp or None,
            "time": time_disp or None,
            "appointment": appt_disp,
            "reservation_id": p.get("reservation_id") or None,
            "gate": p.get("gate") or None,
            "type": p.get("type"),
            "unconfirmed": True,
            "cancelled": False,
        }

    # 1-ب. هل المعتمر حاجز ومؤكد لنفسه حالياً (مؤكد / ساري — مع استثناء الملغي تماماً)؟
    active_rawdah = [p for p in rawdah_permits if _is_active_permit_status(p.get("status", ""))]
    if active_rawdah:
        p = active_rawdah[0]
        date_disp = p.get("date_str") or ""
        time_disp = p.get("time_str") or ""
        appt_disp = _format_permit_appointment(date_disp, time_disp)
        stat_disp = p.get("status") or "مؤكد"
        reason = f"مينفعش - المعتمر حاجز لنفسه تصريح روضة ({stat_disp}) — الموعد: {appt_disp}".strip()
        return False, reason, {
            "status": stat_disp,
            "date": date_disp or None,
            "time": time_disp or None,
            "appointment": appt_disp,
            "reservation_id": p.get("reservation_id") or None,
            "gate": p.get("gate") or None,
            "type": p.get("type"),
            "unconfirmed": False,
            "cancelled": False,
        }

    # 2. فحص التصاريح السابقة المستخدمة / المنتهية فعلياً (مع استثناء "ملغى من قبل المستخدم" تماماً!)
    used_rawdah_all = [p for p in rawdah_permits if _is_used_or_expired_permit_status(p.get("status", ""))]
    used_rawdah_dated = [p for p in used_rawdah_all if p.get("date")]
    now = datetime.now()
    if used_rawdah_dated:
        latest = max(used_rawdah_dated, key=lambda x: x["date"])
        days_passed = (now - latest["date"]).days
        date_disp = latest.get("date_str") or str(latest["date"].date())
        if days_passed >= 365:
            reason = f"ينفع - عدى أكثر من سنة ({days_passed} يوم) على آخر تصريح روضة بتاريخ {date_disp}"
            return True, reason, {"status": latest.get("status"), "date": date_disp, "days_passed": days_passed, "type": latest.get("type"), "unconfirmed": False, "cancelled": False}
        else:
            reason = f"مينفعش - دخل الروضة بتاريخ {date_disp} (مر فقط {days_passed} يوم ولم يكمل سنة)"
            return False, reason, {"status": latest.get("status"), "date": date_disp, "days_passed": days_passed, "type": latest.get("type"), "unconfirmed": False, "cancelled": False}
    if used_rawdah_all:
        p = used_rawdah_all[0]
        stat_disp = p.get("status") or "مستخدم"
        reason = f"مينفعش - يوجد تصريح روضة ({stat_disp}) وتعذر التحقق من تاريخه للتأكد من مرور سنة"
        return False, reason, {"status": stat_disp, "date": None, "type": p.get("type"), "unconfirmed": False, "cancelled": False}

    # 3. هل يوجد فقط تصاريح ملغاة؟
    cancelled_rawdah = [p for p in rawdah_permits if _is_cancelled_permit_status(p.get("status", ""))]
    if cancelled_rawdah:
        p = cancelled_rawdah[0]
        date_disp = p.get("date_str") or ""
        stat_disp = p.get("status") or "ملغى"
        reason = f"ينفع - الحجز ملغي ({stat_disp}{(' بتاريخ ' + date_disp) if date_disp else ''}) ولا توجد تصاريح سارية أو مستخدمة"
        return True, reason, {"status": stat_disp, "date": date_disp or None, "type": p.get("type"), "unconfirmed": False, "cancelled": True}

    # 4. لا توجد تصاريح روضة مستخدمة أو مؤكدة
    reason = "ينفع - لا توجد أي تصاريح روضة سابقة للمعتمر"
    return True, reason, {"status": "none", "date": None, "unconfirmed": False, "cancelled": False}
