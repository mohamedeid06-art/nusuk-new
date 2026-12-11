"""استيراد شيتات الإكسيل/CSV وتصدير النتائج — على السيرفر (بدون الاعتماد على مكتبات من الإنترنت)"""
import csv
import io
import re
from datetime import datetime
from typing import List

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .textutil import normalize_arabic_digits

NAME_KEYS = ["الاسم", "اسم المعتمر", "الاسم بالكامل", "name", "full name"]
PASSPORT_KEYS = ["رقم الجواز", "الجواز", "passport", "وثيقة", "رقم وثيقة السفر"]
VISA_KEYS = ["رقم التأشيرة", "التأشيرة", "الفيزا", "تاشيره", "visa"]
EMAIL_KEYS = ["البريد", "الايميل", "إيميل", "email", "mail"]
GENDER_KEYS = ["الجنس", "النوع", "نوع المعتمر", "gender", "sex"]
NAT_KEYS = ["الجنسية", "nationality"]
ROLE_KEYS = ["الدور في المجموعة", "الدور"]
NUSUK_KEYS = ["nusuk id", "nusuk"]
STATUS_KEYS = ["حالة التسجيل", "الحالة"]


def _clean_key(k: str) -> str:
    return re.sub(r"\s+", " ", str(k or "")).strip().replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").lower()


def extract_from_row(row: dict, keys) -> str:
    """نفس منطق الواجهة القديمة: تطابق تام أو احتواء جزئي لاسم العمود"""
    cleaned = [_clean_key(k) for k in keys]
    for k, v in row.items():
        ck = _clean_key(k)
        for cs in cleaned:
            if ck == cs or (cs and cs in ck):
                val = "" if v is None else str(v).strip()
                if val.endswith(".0") and val[:-2].isdigit():
                    val = val[:-2]
                return val
    return ""


_MALE = set("""محمد احمد محمود مصطفي مصطفى علي على حسن حسين ابراهيم اسماعيل يوسف عمر عمرو عثمان خالد وليد سعيد سعد رمضان شعبان رجب محرم
عرفات بركات فرحات شحات شحاته شحاتة جمعه جمعة عطيه عطية سلامه سلامة حمزه حمزة طلحه طلحة اسامه اسامة عبيده عبيدة معاويه معاوية حذيفه حذيفة
عكرمه عكرمة قتيبه قتيبة عنتره عنترة عروه عروة موسي موسى عيسي عيسى يحيي يحيى زكريا علاء بهاء ضياء حسام هشام عصام طارق تامر ياسر عامر سامي
سامى رامي رامى هاني هانى شادي شادى فادي فادى مجدي مجدى فتحي فتحى صبحي صبحى صبري صبرى شكري شكرى فكري فكرى حلمي حلمى فهمي فهمى لطفي لطفى
شوقي شوقى رشدي رشدى زكي زكى مرسي مرسى سيد السيد رفعت مدحت طلعت نشات نشأت ثروت صفوت عزت بهجت رافت رأفت جودت طه يس ياسين عبدالله عبدالرحمن
عبدالعزيز عبدالرازق عبدالفتاح عبدالمنعم عبدالحميد عبدالحليم عبداللطيف عبدالتواب عبدالوهاب عبدالستار عبدالجواد عبدالمجيد عبدالكريم عبدالرحيم
عبدالسلام عبدالهادي عبدالهادى عبدالناصر عبدالباسط عبدالباري عبدالصبور عبدالغني
كريم ايمن أيمن اشرف أشرف عادل جمال كمال نبيل ماجد مجدي ممدوح محسن منصور ناصر نادر نصر هيثم وائل ياسر يسري يسرى زياد زين انور أنور
ابراهيم إبراهيم اسلام إسلام ايهاب إيهاب بلال تامر ثابت جابر جلال حازم حاتم حامد حمدي حمدى خليل رضا رشاد رامز ربيع سامح سمير شريف صلاح
صالح صابر صبري طارق عاطف عبده عرفه عرفة عزت عصام عماد عمار غريب فاروق فارس فايز فؤاد قاسم لطفي ماهر مازن مجدى محروس مدحت مراد معتز
منير مؤمن مؤنس نبيه نجيب نشات هاني هشام وليد يونس احمد أحمد أسامة اسامه أمين امين أنس انس إيهاب جودة جوده عوض عيد فرج مبروك متولي""".split())

_FEMALE = set("""وسام دولت ايمان تقي تقى نعمات عفاف دنيا ناديه نادية حياه حياة مريم زينب فاطمه فاطمة سعاد صباح ابتسام احلام امل اماني امال انصاف
انتصار اعتدال اعتماد افراح اكرام الهام انعام انوار ايناس انشراح بدور بشري بشرى تغريد تهاني تيسير ثريا ثناء جمالات جملات جهاد جواهر جيهان
حسناء حكمت حنان حنين خلود داليا دعاء دلال دينا ذكري ذكرى رانيا رباب رحاب رغد رنا رهف روان ريم ريهام رشا سمر سحر سلوي سلوى سماح سناء سندس
سهي سهى سهير سهام سوزان سوسن شيرين شيماء شربات صابرين ضحي ضحى عبير عليات عطيات علا عنايات عهود عواطف غفران فاتن فريال فردوس فيفي قمر كوكب
لبني لبنى لمياء ليلي ليلى لواحظ ماريا مرفت ميرفت منال منار مني منى مها مواهب مي ميساء ناهد نجاح نجلاء نجوي نجوى ندي ندى نرجس نرمين نسرين
نشوي نشوى نفين نيفين نهال نهاد نهي نهى نوال نور نورا نورهان هاجر هند هدي هدى هدير هناء هنادي هانم هيام هيفاء وداد وفاء ولاء ياسمين يسرا يمني
يمنى زينات صفاء سها هالة هاله شهد ملك جنى جنا لجين ريتاج تسنيم بسمة بسمه بسنت شروق غادة غاده أمل منة منه نادين ياسمينا كاميليا اسراء علياء غيداء سمراء عفراء زهراء شذي شذى رؤي رؤى رضوي رضوى اروي اروى تقوي تقوى فدوي فدوى ناريمان شريهان نوران اشجان
افنان اسماء عائشه عائشة خديجه خديجة حفصه حفصة رقيه رقية امنه آمنة امينه أمينة سميه سمية ساره سارة مروه مروة هبه هبة آيه ايه آية اميره أميرة
سميره سميرة منيره منيرة نبيله نبيلة جميله جميلة لطيفه لطيفة شريفه شريفة فهيمه فهيمة حليمه حليمة كريمه كريمة سليمه سليمة نعيمه نعيمة حبيبه
حبيبة فتحيه فتحية فوزيه فوزية بدريه بدرية قدريه قدرية صبريه صبرية خيريه خيرية سعديه سعدية حمديه حمدية حسنيه حسنية روحيه روحية نبويه نبوية
مرضيه مرضية راضيه راضية شاديه شادية هاديه هادية فاديه فادية ساميه سامية غاليه غالية عاليه عالية داليه دالية رانيه رانية دانيه دانية توحيده
توحيدة حميده حميدة رشيده رشيدة سعيده سعيدة مجيده مجيدة مديحه مديحة سميحه سميحة عايده عايدة ماجده ماجدة ساجده ساجدة فايزه فايزة فائزه فائزة
عزه عزة مشيره مشيرة شهيره شهيرة اميمه أميمة بثينه بثينة ردينه ردينة سكينه سكينة زينه زينة ياسمينه نجاه نجاة ورده وردة غاده غادة مياده ميادة
هاله هالة نهله نهلة عبله عبلة بسمه بسمة نسمه نسمة رحمه رحمة نعمه نعمة حكمه حكمة بركه بركة فرحه فرحة بهيه بهية زكيه زكية صفيه صفية عزيزه
عزيزة فريده فريدة سيده سيدة انيسه أنيسة ونيسه خضره خضرة فكيهه فكيهة فضيله فضيلة عقيله جليله""".split())


def infer_gender_ex(row: dict, name: str):
    """يرجع (الجنس, متأكد؟) — متأكد لو من عمود الجنس أو من قوائم الأسماء أو أنماط واضحة"""
    g = extract_from_row(row or {}, GENDER_KEYS)
    if g:
        c = g.strip().replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي").lower()
        if c in ("f", "female") or any(k in c for k in ("انث", "امرا", "بنت", "نساء", "حريم", "مدام", "انسه")) or ("سيد" in c and "السيد" not in c):
            return "female", True
        if c in ("m", "male") or any(k in c for k in ("ذكر", "رجل", "رجال", "شاب")):
            return "male", True
    raw = str(name or "").strip()
    if not raw:
        return "male", False
    cleaned = re.sub(r"[ً-ٰٟ]", "", raw).replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ؤ", "و").replace("ئ", "ي")
    parts = cleaned.split()
    if not parts:
        return "male", False
    first = parts[0]
    if first in ("ام", "ست", "بنت", "الحاجه", "الحاجة") and len(parts) > 1:
        return "female", True
    if first in ("ابو", "ابن", "الحاج", "الشيخ", "سيد", "السيد", "عبد") and len(parts) > 1:
        return "male", True
    if first.startswith("عبد") and len(first) > 4:
        return "male", True
    low = first.lower()
    th = low.replace("ة", "ه").replace("ى", "ي")
    if low in _MALE or th in _MALE:
        return "male", True
    if low in _FEMALE or th in _FEMALE:
        return "female", True
    if first.endswith("ة"):
        return "female", True
    if (th.endswith("يه") and len(th) >= 4) or (th.endswith("ات") and len(th) >= 4):
        return "female", False
    return "male", False


def infer_gender(row: dict, name: str) -> str:
    return infer_gender_ex(row, name)[0]


def _status_from_sheet(status_col: str) -> str:
    if "تم" in status_col:
        return "completed"
    if "غير مؤهل" in status_col:
        return "ineligible"
    return "pending"


def rows_to_pilgrims(rows: List[dict]) -> List[dict]:
    out = []
    for row in rows:
        passport = normalize_arabic_digits(extract_from_row(row, PASSPORT_KEYS)).replace(" ", "")
        visa = normalize_arabic_digits(extract_from_row(row, VISA_KEYS)).replace(" ", "")
        if not passport and not visa:
            continue
        name = extract_from_row(row, NAME_KEYS)
        email_v = extract_from_row(row, EMAIL_KEYS).replace(" ", "")
        status_col = extract_from_row(row, STATUS_KEYS)
        st = _status_from_sheet(status_col) if status_col else "pending"
        out.append({
            "raw": {str(k): ("" if v is None else str(v)) for k, v in row.items()},
            "name": name,
            "gender": infer_gender(row, name),
            "passport": passport,
            "visa": visa,
            "email": email_v if "@" in email_v else "",
            "email_raw": email_v,
            "nationality": extract_from_row(row, NAT_KEYS) or None,
            "status": st if st != "completed" else "pending",  # النتائج القديمة لا تُعتمد بدون مجموعة حقيقية
            "message": status_col or "في الانتظار",
            "nusuk_id": extract_from_row(row, NUSUK_KEYS) or None,
        })
    return out


def read_rows(filename: str, content: bytes) -> List[dict]:
    name = (filename or "").lower()
    if name.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="ignore")
        return list(csv.DictReader(io.StringIO(text)))
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows_iter = ws.iter_rows(values_only=True)
    header = None
    rows = []
    for values in rows_iter:
        if header is None:
            if values and any(v not in (None, "") for v in values):
                header = [str(v).strip() if v is not None else f"col{i}" for i, v in enumerate(values)]
            continue
        if not values or all(v in (None, "") for v in values):
            continue
        rows.append({header[i]: values[i] for i in range(min(len(header), len(values)))})
    wb.close()
    return rows


def parse_file(filename: str, content: bytes) -> List[dict]:
    return rows_to_pilgrims(read_rows(filename, content))


# ==========================================
# التصدير
# ==========================================
STATUS_AR = {
    "pending": "في الانتظار", "queued": "في الطابور", "processing": "قيد التنفيذ", "completed": "تم بنجاح",
    "ineligible": "غير مؤهل", "error": "خطأ", "skipped": "تم تخطيه",
}


def export_batch(batch: dict, pilgrims: List[dict], groups: List[dict]) -> bytes:
    gnum = {}
    seq = {"female": 0, "male": 0}
    for i, g in enumerate(groups, 1):
        seq[g.get("gender") or "male"] = seq.get(g.get("gender") or "male", 0) + 1
        gnum[g["id"]] = (i, g)
    wb = Workbook()
    ws = wb.active
    ws.title = "المعتمرين"
    ws.sheet_view.rightToLeft = True
    headers = [
        "م", "الاسم", "الجنس", "رقم الجواز", "رقم التأشيرة", "الحالة", "أحقية الروضة", "التفاصيل / السبب",
        "رقم المجموعة", "الدور", "تابع للرئيسي", "Nusuk ID", "البريد الإلكتروني", "وقت التنفيذ (ث)",
    ]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="0F3D2E")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
    for i, p in enumerate(pilgrims, 1):
        g = gnum.get(p.get("group_id"))
        if p.get("eligible") is True:
            elig = "مؤهل (ينفع)"
        elif (p.get("details") or {}).get("unconfirmed"):
            elig = "حاجز ولم يؤكد"
        elif p.get("eligible") is False:
            elig = "غير مؤهل (مينفعش)"
        else:
            elig = "غير مفحوص"
        role = "رئيسي" if p.get("role") == "leader" else (f"مرافق {p.get('companion_slot') or ''}".strip() if p.get("role") == "companion" else "-")
        leader = "هو الرئيسي" if p.get("role") == "leader" else ((g[1].get("leader_name") if g else "") or "-")
        ws.append([
            i, p.get("extracted_name") or p.get("name") or "", "أنثى" if p.get("gender") == "female" else "ذكر",
            p.get("passport") or "", p.get("visa") or "", STATUS_AR.get(p.get("status"), p.get("status")), elig,
            p.get("reason") or p.get("message") or "", f"مجموعة #{g[0]}" if g else "-", role, leader,
            p.get("nusuk_id") or "-", p.get("used_email") or p.get("email") or batch.get("mail_email") or "",
            p.get("duration") or "",
        ])
    widths = [6, 28, 8, 16, 16, 14, 18, 44, 14, 12, 24, 20, 30, 12]
    for idx, w in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = w

    ws2 = wb.create_sheet("المجموعات")
    ws2.sheet_view.rightToLeft = True
    ws2.append(["رقم المجموعة", "النوع", "الرئيسي", "Nusuk ID الرئيسي", "إيميل الرئيسي", "المرافق 1", "المرافق 2", "المرافق 3", "الحالة"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    for i, g in enumerate(groups, 1):
        comps = [m for m in g.get("members", []) if m.get("role") == "companion"]
        names = [(m.get("extracted_name") or m.get("name") or "") for m in comps][:3]
        names += [""] * (3 - len(names))
        ws2.append([
            f"#{i}", "نساء" if g.get("gender") == "female" else "رجال", g.get("leader_name") or "",
            g.get("leader_nusuk_id") or "", g.get("leader_email") or "", *names,
            "مفتوحة" if g.get("status") == "open" else "مغلقة",
        ])
    for col, w in zip("ABCDEFGHI", (12, 8, 26, 20, 30, 24, 24, 24, 10)):
        ws2.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_filename(batch_name: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|]+', "_", batch_name or "nusuk")
    return f"{safe}_{datetime.now().strftime('%Y-%m-%d')}.xlsx"
