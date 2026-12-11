"""
فحص بيانات المعتمرين قبل التشغيل (بدون لمس المحاكيات):
نواقص، تنسيق الجواز/التأشيرة، تكرار داخل الشيت، تسجيل سابق في أفواج أخرى، الإيميل، والجنس غير الواضح.
كل مشكلة: {"code", "level": "error"|"warning", "text"} — الـ error يمنع التسجيل، والـ warning للتنبيه فقط.
"""
import re
from collections import defaultdict
from typing import Dict, List, Optional

from . import config, store

PASSPORT_RE = re.compile(r"^[A-Z0-9]{6,12}$")
VISA_RE = re.compile(r"^\d{8,12}$")

STATUS_AR = {"pending": "في الانتظار", "queued": "في الطابور", "processing": "قيد التنفيذ",
             "completed": "تم بنجاح", "ineligible": "غير مؤهل", "error": "خطأ"}

ISSUE_TITLES = {
    "missing_passport": "الجواز ناقص",
    "missing_visa": "التأشيرة ناقصة",
    "bad_passport": "شكل الجواز غريب",
    "bad_visa": "شكل التأشيرة غريب",
    "dup_passport": "جواز مكرر في الشيت",
    "dup_visa": "تأشيرة مكررة في الشيت",
    "exists_done": "اتسجل قبل كده",
    "exists_other": "موجود في فوج تاني",
    "same_batch": "موجود في نفس الفوج",
    "bad_email": "إيميل غلط",
    "no_email": "بدون إيميل",
    "dup_email": "إيميل مكرر",
    "gender_guess": "الجنس مش واضح",
    "no_name": "بدون اسم",
    "bad_nat": "جنسية غير معروفة",
}


def _issue(code: str, level: str, text: str) -> dict:
    return {"code": code, "level": level, "title": ISSUE_TITLES.get(code, code), "text": text}


def _known_nationality(nat: str) -> bool:
    try:
        from .screens import NAT_TO_ARABIC, NAT_TO_ENGLISH
    except Exception:
        return True
    n = (nat or "").strip()
    if not n:
        return True
    return n in NAT_TO_ENGLISH or n.lower() in {k.lower() for k in NAT_TO_ARABIC} or n in NAT_TO_ENGLISH.values()


def _db_matches(passports: List[str], visas: List[str], exclude_ids) -> Dict[str, List[dict]]:
    """كل المعتمرين المسجلين في قاعدة البيانات بنفس الجواز أو التأشيرة"""
    out: Dict[str, List[dict]] = defaultdict(list)
    keys_p = sorted({p for p in passports if p})
    keys_v = sorted({v for v in visas if v})
    exclude = set(exclude_ids or ())
    for col, keys in (("passport", keys_p), ("visa", keys_v)):
        for i in range(0, len(keys), 400):
            chunk = keys[i:i + 400]
            marks = ",".join("?" * len(chunk))
            rows = store.q(
                f"SELECT p.id, p.batch_id, p.name, p.status, p.nusuk_id, p.passport, p.visa, b.name AS batch_name"
                f" FROM pilgrims p LEFT JOIN batches b ON b.id = p.batch_id WHERE UPPER(p.{col}) IN ({marks})",
                chunk,
            )
            for r in rows:
                if r["id"] in exclude:
                    continue
                out[f"{col}:{(r[col] or '').upper()}"].append(dict(r))
    return out


def validate_items(items: List[dict], batch_id: Optional[int] = None, exclude_ids=(), office_email: str = "") -> List[List[dict]]:
    """يرجع قائمة مشاكل لكل عنصر بنفس الترتيب"""
    from .importer import infer_gender_ex

    norm = []
    for it in items:
        norm.append({
            "passport": str(it.get("passport") or "").strip().replace(" ", "").upper(),
            "visa": str(it.get("visa") or "").strip().replace(" ", ""),
            "email": str(it.get("email") or "").strip().lower(),
            "email_raw": str(it.get("email_raw") or it.get("email") or "").strip(),
        })
    db = _db_matches([n["passport"] for n in norm], [n["visa"] for n in norm], exclude_ids)

    seen_p: Dict[str, int] = {}
    seen_v: Dict[str, int] = {}
    email_count: Dict[str, int] = defaultdict(int)
    office = (office_email or "").strip().lower()
    for n in norm:
        eff = n["email"] or office
        if eff:
            email_count[eff] += 1

    result = []
    for idx, (it, n) in enumerate(zip(items, norm)):
        iss: List[dict] = []
        row_no = idx + 1
        p, v = n["passport"], n["visa"]

        if not p:
            iss.append(_issue("missing_passport", "error", "رقم الجواز فاضي"))
        elif not PASSPORT_RE.match(p):
            iss.append(_issue("bad_passport", "warning", f"«{p}» — المتوقع حروف وأرقام إنجليزي من 6 لـ 12 خانة"))
        if not v:
            iss.append(_issue("missing_visa", "error", "رقم التأشيرة فاضي"))
        elif not VISA_RE.match(v):
            iss.append(_issue("bad_visa", "warning", f"«{v}» — المتوقع أرقام بس من 8 لـ 12 خانة"))

        if p:
            if p in seen_p:
                iss.append(_issue("dup_passport", "error", f"نفس الجواز موجود في الصف {seen_p[p]}"))
            else:
                seen_p[p] = row_no
        if v:
            if v in seen_v:
                iss.append(_issue("dup_visa", "error", f"نفس التأشيرة موجودة في الصف {seen_v[v]}"))
            else:
                seen_v[v] = row_no

        # تسجيل سابق في قاعدة البيانات
        matches = {m["id"]: m for m in db.get(f"passport:{p}", []) + db.get(f"visa:{v}", [])}.values() if (p or v) else []
        flagged_done = False
        for m in matches:
            where = f"فوج «{m['batch_name'] or '—'}»"
            if batch_id and m["batch_id"] == batch_id:
                iss.append(_issue("same_batch", "error", f"موجود بالفعل في نفس الفوج ({m['name'] or m['passport']}) — هيتخطى"))
            elif m["status"] == "completed" and not flagged_done:
                flagged_done = True
                iss.append(_issue("exists_done", "error",
                                  f"اتسجل بنجاح قبل كده في {where}" + (f" — ID {m['nusuk_id']}" if m.get("nusuk_id") else "")
                                  + " (استخدم «استرجاع» بدل التسجيل)"))
            elif m["status"] != "completed":
                iss.append(_issue("exists_other", "warning", f"موجود في {where} — حالته: {STATUS_AR.get(m['status'], m['status'])}"))

        # الإيميل
        if n["email_raw"] and not config.EMAIL_RE.fullmatch(n["email_raw"]):
            iss.append(_issue("bad_email", "error", f"«{n['email_raw']}» مش إيميل صحيح"))
        elif not n["email"]:
            iss.append(_issue("no_email", "warning", "مفيش إيميل في الشيت — هيتسجل بإيميل المكتب"))
        eff = n["email"] or office
        if eff and email_count.get(eff, 0) > 1 and not (n["email_raw"] and not n["email"]):
            iss.append(_issue("dup_email", "warning",
                              f"نفس الإيميل هيتستخدم لـ {email_count[eff]} معتمرين — غالباً نسك مش هيقبل أكتر من حساب على نفس الإيميل"))

        # الاسم والجنس
        name = (it.get("name") or "").strip()
        if not name:
            iss.append(_issue("no_name", "warning", "الاسم فاضي — مش هتعرف تميّزه في الكروت"))
        if not it.get("gender_manual"):
            g, sure = infer_gender_ex(it.get("raw") or {}, name)
            if not sure and name:
                iss.append(_issue("gender_guess", "warning",
                                  f"اتحط «{'أنثى' if g == 'female' else 'ذكر'}» تخمين — راجع الجنس (مهم لتوزيع المجموعات)"))

        if it.get("nationality") and not _known_nationality(it["nationality"]):
            iss.append(_issue("bad_nat", "warning", f"الجنسية «{it['nationality']}» مش في القائمة المعروفة — ممكن يفشل اختيارها في التطبيق"))

        result.append(iss)
    return result


def summarize(issues_list: List[List[dict]]) -> dict:
    by_code: Dict[str, dict] = {}
    err_rows = warn_rows = 0
    for iss in issues_list:
        levels = {i["level"] for i in iss}
        if "error" in levels:
            err_rows += 1
        elif "warning" in levels:
            warn_rows += 1
        for i in iss:
            d = by_code.setdefault(i["code"], {"code": i["code"], "title": i["title"], "level": i["level"], "count": 0})
            d["count"] += 1
    return {"ok": len(issues_list) - err_rows - warn_rows, "warnings": warn_rows, "errors": err_rows,
            "codes": sorted(by_code.values(), key=lambda d: (d["level"] != "error", -d["count"]))}


def validate_batch(batch_id: int, publish: bool = True) -> dict:
    """فحص الفوج كله وحفظ المشاكل على كل معتمر (للمعتمرين اللي لسه ماخلصوش)"""
    ps = store.pilgrims(batch_id)
    creds = store.batch_credentials(batch_id) or {}
    issues = validate_items(ps, batch_id=None, exclude_ids=[p["id"] for p in ps], office_email=creds.get("email", ""))
    active = []
    for p, iss in zip(ps, issues):
        if p["status"] in ("completed", "ineligible"):
            iss = []
        else:
            active.append(iss)
        if (p.get("issues") or []) != iss:
            store.pilgrim_update(p["id"], publish=False, issues=iss or None)
    if publish:
        store.bus.publish("pilgrims", {"batch_id": batch_id, "action": "validated"})
    return summarize(active)


def blocking(p: dict) -> bool:
    return any(i.get("level") == "error" for i in (p.get("issues") or []))
