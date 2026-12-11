"""
تصنيف الأخطاء + قواعد يتعلمها البرنامج من المستخدم.

- كل خطأ يتصنف لفئة (كود OTP ماوصلش، الجواز مسجل قبل كده، النت ...) ومعاها شرح وإجراء مقترح.
- المستخدم يقدر «يعلّم» البرنامج: نص معين في رسالة الخطأ = سبب معين + شرح + إجراء.
  القواعد دي محفوظة في قاعدة البيانات وبتتطبق على الأخطاء القديمة والجديدة.
"""
import re
import time
from typing import Dict, List, Optional

from . import store
from .events import bus

# action: retry | recover | edit | settings | emulator | none
BUILTIN: List[dict] = [
    {"key": "already_registered", "title": "الحساب مسجل قبل كده", "action": "recover",
     "hint": "الجواز/التأشيرة دول عليهم حساب نسك بالفعل — استخدم «استرجاع + فحص الروضة» بدل التسجيل.",
     "codes": [], "patterns": ["مسجل مسبق", "مسجل بالفعل", "موجود مسبق", "موجود بالفعل", "already", "exists", "سبق تسجيل", "لديه حساب", "registered"]},
    {"key": "mail_auth", "title": "إيميل المكتب مش بيفتح", "action": "settings",
     "hint": "الدخول على إيميل الـ OTP فشل — راجع الإيميل وكلمة مرور التطبيقات (App Password) من الإعدادات.",
     "codes": ["mail_auth"], "patterns": ["App Password", "كلمة مرور التطبيقات", "فشل الدخول لإيميل"]},
    {"key": "otp_timeout", "title": "كود OTP ماوصلش", "action": "retry",
     "hint": "الكود ماوصلش للإيميل في الوقت المحدد. غالباً تأخير من نسك أو الرسالة راحت Spam — أعد المحاولة، ولو اتكرر راجع إن الإيميل بيتحول لإيميل المكتب.",
     "codes": ["otp_timeout"], "patterns": ["لم يصل كود OTP", "OTP في الوقت"]},
    {"key": "otp_rejected", "title": "نسك رفض كود OTP", "action": "retry",
     "hint": "الكود اتكتب بس التطبيق رفضه (منتهي أو كود قديم). إعادة المحاولة بتطلب كود جديد.",
     "codes": ["otp_rejected", "otp_stuck"], "patterns": ["رفض كود", "كود OTP غير صالح", "رمز التحقق غير صحيح", "لم يقبل التطبيق كود"]},
    {"key": "passport_visa", "title": "بيانات الجواز/التأشيرة مرفوضة", "action": "edit",
     "hint": "نسك رفض الجواز أو التأشيرة (رقم غلط، تأشيرة ملغية أو مش مطابقة للجواز). راجع الأرقام في الشيت.",
     "codes": ["missing_ids"], "patterns": ["التحقق من الجواز", "التحقق من بيانات الجواز", "رقم الجواز", "رقم التأشيرة", "التأشيرة غير", "visa", "passport"]},
    {"key": "email_data", "title": "مشكلة في إيميل المعتمر", "action": "edit",
     "hint": "إيميل المعتمر غلط أو مرفوض — صححه من «تعديل البيانات».",
     "codes": ["invalid_email"], "patterns": ["إيميل المعتمر غير صالح", "البريد الإلكتروني غير", "email"]},
    {"key": "config", "title": "إعدادات ناقصة", "action": "settings",
     "hint": "فيه إعداد ناقص (إيميل OTP للفوج أو كلمة مرور الحسابات).",
     "codes": ["no_mailbox", "no_password"], "patterns": ["ليس له إيميل OTP", "لا توجد كلمة مرور"]},
    {"key": "network", "title": "مشكلة إنترنت", "action": "retry",
     "hint": "النت ضعف أو قطع أثناء التسجيل. أعد المحاولة بعد ما النت يستقر.",
     "codes": ["network"], "patterns": ["الإنترنت", "انترنت", "network", "اتصال", "connection", "timed out", "Max retries"]},
    {"key": "friend_link", "title": "فشل ربط المرافق بالقائد", "action": "retry",
     "hint": "طلب الصداقة ماوصلش أو ماتقبلش. الحساب نفسه غالباً اتعمل — إعادة المحاولة هتعمله استرجاع وتربطه.",
     "codes": ["friend_request_missing", "friend_accept_stuck", "add_friend_dialog", "add_friend_error"], "patterns": ["طلب الصداقة", "طلب الإضافة", "إضافة صديق"]},
    {"key": "nationality", "title": "مشكلة في اختيار الجنسية", "action": "edit",
     "hint": "التطبيق مالقاش الجنسية أو ماقدرش يختارها. راجع كتابة الجنسية في الفوج/المعتمر.",
     "codes": ["nat_picker"], "patterns": ["الجنسية", "الدولة"]},
    {"key": "emulator", "title": "مشكلة في المحاكي / التطبيق", "action": "emulator",
     "hint": "المحاكي علّق أو شاشة متوقعة ماظهرتش. افحص المحاكي من غرفة العمليات وأعد المحاولة.",
     "codes": ["not_clean", "passport_fields", "recover_cred_screen", "no_nusuk_id", "permits_parse", "JobTimeout", "DeviceError"],
     "patterns": ["المحاكي", "لم تظهر", "لم يظهر", "تعذر", "uiautomator", "adb", "device"]},
    {"key": "unknown", "title": "خطأ غير مصنف", "action": "none",
     "hint": "البرنامج لسه مايعرفش الخطأ ده — علّمه سببه من زرار «علّم البرنامج السبب» وهو هيفتكره بعد كده.", "codes": [], "patterns": []},
]
BY_KEY = {c["key"]: c for c in BUILTIN}

store.x("""CREATE TABLE IF NOT EXISTS error_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT, hint TEXT, action TEXT,
    hits INTEGER DEFAULT 0,
    created_at REAL
)""")


def rules() -> List[dict]:
    return [dict(r) for r in store.q("SELECT * FROM error_rules ORDER BY id DESC")]


def categories() -> List[dict]:
    """كل الفئات: المدمجة + اللي المستخدم أضافها"""
    out = [{k: v for k, v in c.items() if k not in ("codes", "patterns")} | {"custom": False} for c in BUILTIN]
    seen = set(BY_KEY)
    for r in rules():
        if r["category"] not in seen:
            seen.add(r["category"])
            out.insert(len(out) - 1, {"key": r["category"], "title": r["title"] or r["category"], "hint": r["hint"] or "",
                                      "action": r["action"] or "none", "custom": True})
    return out


def _match(pattern: str, text: str) -> bool:
    if pattern.startswith("re:"):
        try:
            return re.search(pattern[3:], text, re.I) is not None
        except re.error:
            return False
    return pattern.lower() in text.lower()


def classify(message: str, code: Optional[str] = None, _rules: Optional[List[dict]] = None) -> Dict:
    """يرجع {key, title, hint, action, rule_id}"""
    text = message or ""
    for r in (_rules if _rules is not None else rules()):
        if _match(r["pattern"], text):
            base = BY_KEY.get(r["category"], {})
            return {"key": r["category"], "title": r["title"] or base.get("title") or r["category"],
                    "hint": r["hint"] or base.get("hint", ""), "action": r["action"] or base.get("action", "none"), "rule_id": r["id"]}
    if code:
        for c in BUILTIN:
            if code in c["codes"]:
                return _cat(c)
    for c in BUILTIN:
        if any(_match(p, text) for p in c["patterns"]):
            return _cat(c)
    return _cat(BY_KEY["unknown"])


def _cat(c: dict) -> dict:
    return {"key": c["key"], "title": c["title"], "hint": c["hint"], "action": c["action"], "rule_id": None}


def suggest_pattern(message: str) -> str:
    """نص مقترح للقاعدة: الرسالة بعد شيل الأرقام والإيميلات والأسماء بين أقواس"""
    t = re.sub(r"\S+@\S+", "", message or "")
    t = re.sub(r"\([^)]*\)", "", t)
    t = re.sub(r"[\d٠-٩]{3,}", "", t)
    t = t.split(":")[-1] if len(t.split(":")[-1].strip()) >= 8 else t
    return re.sub(r"\s+", " ", t).strip(" -—:.")[:80]


def reclassify_all() -> int:
    """إعادة تصنيف كل الأخطاء الحالية بعد تغيير القواعد"""
    rs = rules()
    hits: Dict[int, int] = {}
    n = 0
    for p in store.q("SELECT id, message, error_code, error_cat FROM pilgrims WHERE status='error'"):
        c = classify(p["message"] or "", p["error_code"], rs)
        if c["rule_id"]:
            hits[c["rule_id"]] = hits.get(c["rule_id"], 0) + 1
        if c["key"] != p["error_cat"]:
            store.x("UPDATE pilgrims SET error_cat=? WHERE id=?", (c["key"], p["id"]))
            n += 1
    for r in rs:
        store.x("UPDATE error_rules SET hits=? WHERE id=?", (hits.get(r["id"], 0), r["id"]))
    bus.publish("pilgrims", {"action": "reclassified"})
    return n


def add_rule(pattern: str, category: str, title: str = "", hint: str = "", action: str = "") -> int:
    pattern = (pattern or "").strip()
    if len(pattern) < 3:
        raise ValueError("النص قصير جداً — اكتب جزء مميز من رسالة الخطأ")
    if pattern.startswith("re:"):
        re.compile(pattern[3:])
    if not category or category == "__new":
        if not title:
            raise ValueError("اكتب اسم للسبب الجديد")
        category = "u_" + str(int(time.time() * 1000))
    rid = store.x("INSERT INTO error_rules(pattern, category, title, hint, action, created_at) VALUES(?,?,?,?,?,?)",
                  (pattern, category, title or None, hint or None, action or None, time.time()))
    reclassify_all()
    return rid


def delete_rule(rule_id: int):
    store.x("DELETE FROM error_rules WHERE id=?", (rule_id,))
    reclassify_all()


def matching_errors(pattern: str) -> List[dict]:
    out = []
    for p in store.q("SELECT id, name, message FROM pilgrims WHERE status='error'"):
        if pattern and _match(pattern, p["message"] or ""):
            out.append(dict(p))
    return out
