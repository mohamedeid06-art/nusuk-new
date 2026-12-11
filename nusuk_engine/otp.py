"""
قراءة كود OTP من بريد المكتب (IMAP) بدون تداخل:
- مطابقة الرسالة بعنوان المستلم (إيميل المعتمر) وليس فقط بالوقت
- تجاهل أي رسالة وصلت قبل لحظة طلب الكود (حسب وقت استلام السيرفر INTERNALDATE)
- كل رسالة تُستخدم مرة واحدة فقط (سجل دائم في قاعدة البيانات حتى بعد إعادة تشغيل السيرفر)
- عند إعادة الإرسال نأخذ أحدث كود فقط
- البحث في الوارد والسبام، وإعادة اتصال تلقائية لو النت ضعيف، وإيقاف عدّاد المهلة أثناء انقطاع الإنترنت
"""
import email
import email.header
import email.utils
import html
import imaplib
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses
from typing import Callable, Optional

from . import config, store
from .device import host_internet_ok
from .errors import MailAuthError
from .events import check_cancel, log, sleep
from .textutil import mask_email, normalize_arabic_digits

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
OTP_KEYWORDS = ["nusuk", "نسك", "verification", "رمز", "otp"]
_IGNORED_YEARS = {str(y) for y in range(2020, 2036)} | {str(y) for y in range(1440, 1456)}
FOLDERS = ("INBOX", '"[Gmail]/Spam"')
HEADER_FIELDS = "FROM SUBJECT DATE MESSAGE-ID TO CC DELIVERED-TO X-ORIGINAL-TO X-FORWARDED-TO"
SKEW = 25  # ثواني سماحية لفرق الساعة بين الجهاز وسيرفر البريد


def _imap_date(dt: datetime) -> str:
    return f"{dt.day:02d}-{MONTHS[dt.month - 1]}-{dt.year}"


def _html_to_text(raw_html: str) -> str:
    cleaned = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html or "")
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    return html.unescape(cleaned)


def extract_otp_from_body(body: str) -> Optional[str]:
    norm_body = normalize_arabic_digits(body or "")
    ctx_patterns = (
        r"(?:رمز\s*التحقق|كود\s*التحقق|verification\s*code|otp|one[-\s]*time\s*code|passcode|الرمز\s*هو|your\s*code)[^\d]{0,120}\b(\d{4,6})\b",
        r"\b(\d{4,6})\b[^\d]{0,80}(?:رمز\s*التحقق|كود\s*التحقق|verification\s*code|otp)",
    )
    for pat in ctx_patterns:
        for m in re.finditer(pat, norm_body, re.IGNORECASE):
            code = m.group(1)
            if code not in _IGNORED_YEARS:
                return code
    codes = [c for c in re.findall(r"\b(\d{4})\b", norm_body) if c not in _IGNORED_YEARS]
    return codes[0] if codes else None


def message_text(msg) -> str:
    texts = []
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, errors="ignore")
        except LookupError:
            text = payload.decode("utf-8", errors="ignore")
        texts.append(_html_to_text(text) if ctype == "text/html" else text)
    return "\n".join(texts)


def _decode_header(raw) -> str:
    try:
        return str(email.header.make_header(email.header.decode_header(raw or "")))
    except Exception:
        return str(raw or "")


def normalize_address(addr: str) -> str:
    """توحيد العنوان: حروف صغيرة، وفي Gmail نحذف النقاط من اسم المستخدم (مع الإبقاء على +alias لأنه المميِّز)"""
    a = (addr or "").strip().lower()
    if "@" not in a:
        return a
    user, dom = a.rsplit("@", 1)
    if dom in ("gmail.com", "googlemail.com"):
        base, plus, tag = user.partition("+")
        user = base.replace(".", "") + (plus + tag if plus else "")
        dom = "gmail.com"
    return f"{user}@{dom}"


def _recipients(head) -> set:
    vals = []
    for h in ("To", "Cc", "Delivered-To", "X-Original-To", "X-Forwarded-To"):
        vals.extend(head.get_all(h) or [])
    out = set()
    for _name, addr in getaddresses([_decode_header(v) for v in vals]):
        if addr:
            out.add(normalize_address(addr))
    return out


_INTERNALDATE_RE = re.compile(rb'INTERNALDATE "([^"]+)"')


def _internal_ts(meta: bytes) -> Optional[float]:
    m = _INTERNALDATE_RE.search(meta or b"")
    if not m:
        return None
    try:
        return time.mktime(imaplib.Internaldate2tuple(b'INTERNALDATE "' + m.group(1) + b'"'))
    except Exception:
        return None


def _header_ts(head) -> Optional[float]:
    try:
        dt = email.utils.parsedate_to_datetime(head.get("Date"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


# ==========================================
# اتصالات IMAP مُعاد استخدامها (أسرع وأقل عرضة للحظر)
# ==========================================
class _Pool:
    def __init__(self):
        self._conns = {}
        self._lock = threading.Lock()

    def get(self, user: str, password: str):
        key = user.lower()
        with self._lock:
            conn = self._conns.get(key)
        if conn is not None:
            try:
                status, _ = conn.noop()
                if status == "OK":
                    return conn
            except Exception:
                pass
            self.drop(user)
        try:
            conn = imaplib.IMAP4_SSL(config.IMAP_HOST, timeout=20)
        except TypeError:
            conn = imaplib.IMAP4_SSL(config.IMAP_HOST)
        try:
            conn.login(user, password)
        except imaplib.IMAP4.error as e:
            text = str(e)
            try:
                conn.logout()
            except Exception:
                pass
            if "AUTHENTICATIONFAILED" in text.upper() or "invalid credentials" in text.lower() or "LOGIN" in text.upper():
                raise MailAuthError("فشل الدخول لإيميل الـ OTP - تأكد من الإيميل وكلمة مرور التطبيقات (App Password)")
            raise
        with self._lock:
            self._conns[key] = conn
        return conn

    def drop(self, user: str):
        with self._lock:
            conn = self._conns.pop(user.lower(), None)
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


pool = _Pool()


def test_mailbox(user: str, password: str) -> dict:
    """تجربة الدخول للبريد قبل التشغيل لتجنب ضياع معتمرين بسبب كلمة مرور خاطئة"""
    t0 = time.time()
    try:
        conn = pool.get(user.strip(), password.replace(" ", ""))
        status, data = conn.select("INBOX", readonly=True)
        count = int(data[0]) if status == "OK" and data and data[0] else 0
        return {"ok": True, "messages": count, "ms": int((time.time() - t0) * 1000)}
    except MailAuthError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        pool.drop(user)
        return {"ok": False, "error": f"تعذر الاتصال بسيرفر البريد: {e}"}


def _scan_folder(conn, folder: str, inbox: str, target_norm: str, min_ts: float, strict: bool, seen: set, exclude: set = None):
    """يرجع قائمة (ts, key, otp) للرسائل المطابقة في مجلد واحد"""
    status, _ = conn.select(folder, readonly=False)
    if status != "OK":
        return []
    since = _imap_date(datetime.now(timezone.utc) - timedelta(days=1))
    status, data = conn.uid("SEARCH", None, "SINCE", since)
    uids = data[0].split() if status == "OK" and data and data[0] else []
    found = []
    for uid in reversed(uids[-40:]):
        key_uid = f"{folder}|{uid.decode(errors='ignore')}"
        if key_uid in seen:
            continue
        status, d = conn.uid("FETCH", uid, f"(INTERNALDATE BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})])")
        if status != "OK" or not d or not isinstance(d[0], tuple):
            continue
        meta, raw_head = d[0][0], d[0][1]
        head = email.message_from_bytes(raw_head)
        ts = _internal_ts(meta) or _header_ts(head)
        if ts is not None and ts < min_ts:
            seen.add(key_uid)
            # الرسائل مرتبة تصاعدياً: لو وصلنا لرسالة أقدم من الطلب فكل ما قبلها أقدم
            break
        msgid = (head.get("Message-ID") or "").strip() or key_uid
        used_key = f"{inbox.lower()}|{msgid}"
        if store.otp_is_used(used_key):
            seen.add(key_uid)
            continue
        sender = (head.get("From") or "").lower()
        subject = _decode_header(head.get("Subject")).lower()
        rcpts = _recipients(head)
        if strict and target_norm and target_norm not in rcpts:
            # رسالة لمعتمر آخر - نتركها له
            seen.add(key_uid)
            continue
        if not strict and exclude and target_norm not in rcpts and (rcpts & exclude):
            # حتى في المطابقة المرنة: لا نأخذ أبداً رسالة موجهة صراحةً لمعتمر آخر معروف
            seen.add(key_uid)
            continue
        status, d2 = conn.uid("FETCH", uid, "(BODY.PEEK[])")
        if status != "OK" or not d2 or not isinstance(d2[0], tuple):
            continue
        msg = email.message_from_bytes(d2[0][1])
        body = message_text(msg)
        seen.add(key_uid)
        if not any(k in sender or k in subject or k in body.lower() for k in OTP_KEYWORDS):
            continue
        code = extract_otp_from_body(body)
        if code:
            found.append((ts or time.time(), used_key, code, uid, folder))
    return found


def fetch_otp(
    inbox_email: str,
    inbox_pass: str,
    target_email: str,
    sent_after: float,
    timeout: Optional[float] = None,
    on_resend: Optional[Callable[[], bool]] = None,
) -> Optional[str]:
    """
    انتظار كود OTP المرسل لـ target_email داخل صندوق inbox_email.
    on_resend: دالة تضغط "إعادة إرسال الرمز" في التطبيق (تُستدعى لو تأخر الكود).
    """
    timeout = timeout or config.OTP_TIMEOUT
    inbox = inbox_email.strip()
    password = inbox_pass.replace(" ", "")
    target_norm = normalize_address(target_email or inbox)
    inbox_norm = normalize_address(inbox)
    # لو المعتمر يستخدم نفس إيميل المكتب بالضبط، فالمطابقة بالمستلم لا تفرّق: نعتمد على الوقت فقط
    strict = config.OTP_STRICT_RECIPIENT and target_norm != inbox_norm
    min_ts = sent_after - SKEW
    log.info(f"[OTP] انتظار كود {mask_email(target_email)} على صندوق {mask_email(inbox)} (مطابقة المستلم: {'نعم' if strict else 'لا'})")

    seen: set = set()
    started = time.time()
    effective_elapsed = 0.0
    last_tick = started
    resends = 0
    last_err = None
    poll = config.OTP_POLL_INTERVAL
    lenient_used = False
    exclude = {normalize_address(e) for e in store.known_pilgrim_emails()} - {target_norm, inbox_norm}

    while effective_elapsed < timeout:
        check_cancel()
        now = time.time()
        online = True
        try:
            conn = pool.get(inbox, password)
            candidates = []
            for folder in FOLDERS:
                try:
                    candidates.extend(_scan_folder(conn, folder, inbox, target_norm, min_ts, strict, seen, exclude))
                except imaplib.IMAP4.error as fe:
                    if "nonexistent" in str(fe).lower() or "unknown" in str(fe).lower():
                        continue
                    raise
                if candidates:
                    break
            if candidates:
                candidates.sort(key=lambda c: c[0], reverse=True)  # أحدث كود (بعد إعادة الإرسال يصبح القديم غير صالح)
                ts, used_key, code, uid, folder = candidates[0]
                for c in candidates:
                    store.otp_mark_used(c[1])
                try:
                    conn.select(folder)
                    conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
                except Exception:
                    pass
                log.info(f"[✓] [OTP] تم التقاط الكود {code} لـ {mask_email(target_email)} بعد {int(time.time() - started)} ث")
                return code
            last_err = None
        except MailAuthError:
            raise
        except Exception as e:
            pool.drop(inbox)
            text = f"{type(e).__name__}: {e}"
            if text != last_err:
                log.warning(f"[OTP] خطأ في قراءة البريد ({text}) - إعادة الاتصال...")
                last_err = text
            online = host_internet_ok()
            if not online:
                log.warning("[OTP] الإنترنت مقطوع - إيقاف عداد المهلة حتى يعود الاتصال...")

        # عداد المهلة لا يحسب أثناء انقطاع الإنترنت (حتى حد أقصى NETWORK_WAIT_MAX)
        delta = now - last_tick
        last_tick = now
        if online or (now - started) > config.NETWORK_WAIT_MAX:
            effective_elapsed += delta

        if on_resend and resends < 2 and effective_elapsed >= config.OTP_RESEND_AFTER * (resends + 1):
            resends += 1
            log.warning(f"[OTP] تأخر الكود - الضغط على إعادة إرسال الرمز ({resends}/2)...")
            try:
                on_resend()
            except Exception as e:
                log.warning(f"[OTP] تعذر الضغط على إعادة الإرسال: {e}")

        # خطة احتياطية: لو التحويل (Forwarding) يغيّر خانة المستلم ولم نجد أي تطابق بعد 60% من المهلة
        if strict and not lenient_used and config.OTP_STRICT_RECIPIENT and effective_elapsed > timeout * 0.6:
            if store.setting_get("otp_lenient_fallback", "1") == "1":
                log.warning("[OTP] لم تصل رسالة باسم المعتمر - تفعيل المطابقة بالوقت فقط كخطة احتياطية")
                strict = False
                lenient_used = True
                seen.clear()

        sleep(poll)
    log.error(f"[X] [OTP] لم يصل كود التحقق لـ {mask_email(target_email)} خلال {int(timeout)} ث")
    return None
