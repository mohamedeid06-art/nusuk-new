"""
التعرف على شاشات تطبيق نسك والتنقل بينها (منقولة من النسخة السابقة مع تحسين المرونة).
كل نقرة تعتمد على النص أولاً، والإحداثيات احتياط فقط.
"""
import re
import time
from typing import Optional, Tuple

from . import config, state
from .device import (
    click_text, edit_count, get_sorted_edits, hide_keyboard, is_offline_screen, launch_nusuk_app,
    safe_dump, safe_set_text, screen_error, smart_sleep, wait_app_foreground, wait_edits,
    wait_for_network_loading, wait_network_recovery,
)
from .errors import DataError, FlowError
from .events import JobCancelled, JobTimeout, log, sleep
from .textutil import (
    normalize_arabic_digits, normalize_text, parse_bounds, parse_xml, strip_arabic_diacritics,
    visible_text_without_inputs,
)

PKG = config.PACKAGE_NAME


# ==========================================
# التعرف على الشاشات
# ==========================================
def is_on_friends_show_all_page(xml_str: str) -> bool:
    if not xml_str:
        return False
    norm = normalize_text(xml_str)
    profile_only = ("عرض الكل", "show all", "بطاقاتي", "my cards", "البطاقات والتصاريح", "التصاريح الساريه", "active permits", "الحجوزات")
    if any(pm in norm for pm in profile_only):
        return False
    markers = ("جميع الاصدقاء", "all friends", "المفضله", "favorites", "اضف للمفضله", "اداره علاقاتك", "manage your", "طلبات مرسله", "sent requests", "في انتظار القبول")
    return any(sm in norm for sm in markers)


def is_on_profile(xml_str: str, nusuk_id: str = "") -> bool:
    if not xml_str or is_on_friends_show_all_page(xml_str):
        return False
    norm = normalize_text(xml_str)
    if nusuk_id and nusuk_id in xml_str:
        return True
    return any(m in norm for m in (
        "بطاقاتي", "my cards", "البطاقات والتصاريح", "عرض الكل", "show all",
        "العائله والاصدقاء", "family & friends", "الخدمات والطلبات", "رقم هويه نسك",
    ))


def is_on_home(xml_str: str) -> bool:
    if not xml_str or is_on_profile(xml_str) or is_on_friends_show_all_page(xml_str):
        return False
    norm = normalize_text(xml_str)
    return any(m in norm for m in ("المحفظه", "العمره", "الروضه", "نسك ai", "حجز تصريح", "wallet", "umrah", "rawdah"))


def is_on_permits(xml_str: str) -> bool:
    if not xml_str or is_on_profile(xml_str):
        return False
    norm = normalize_text(xml_str)
    return any(m in norm for m in (
        "طلباتي", "رقم الحجز", "المواعيد", "لا توجد تصاريح", "لا توجد مواعيد", "لا توجد طلبات",
        "تصريح الروضه", "تصاريح", "السابقه", "القادمه", "لم يقم المستخدم بالتاكيد",
        "reservation", "appointments", "my requests", "no permits", "no appointments", "active permits", "rawdah",
    ))


def on_login_screen(dev) -> bool:
    try:
        if dev.app_current().get("package") != PKG:
            return False
        dump = safe_dump(dev, retries=1)
        return any(t in dump for t in config.LOGIN_MARKERS) or edit_count(dev) >= 3
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        return False


def wait_login_screen(dev, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if on_login_screen(dev):
            return True
        sleep(0.6)
    return False


def describe_screen(dev) -> dict:
    """وصف الشاشة الحالية (للوحة التحكم وفحص الجاهزية)"""
    try:
        pkg = dev.app_current().get("package")
    except Exception:
        pkg = None
    dump = safe_dump(dev, retries=0) if pkg == PKG else ""
    name = "خارج تطبيق نسك"
    if pkg == PKG:
        if is_offline_screen(dump):
            name = "انقطاع اتصال"
        elif is_on_friends_show_all_page(dump):
            name = "صفحة الأصدقاء"
        elif is_on_profile(dump):
            name = "الملف الشخصي"
        elif is_on_permits(dump):
            name = "التصاريح"
        elif is_on_home(dump):
            name = "الرئيسية"
        elif any(t in dump for t in config.LOGIN_MARKERS):
            name = "شاشة الدخول"
        else:
            name = "شاشة أخرى"
    return {"package": pkg, "screen": name}


# ==========================================
# النوافذ المنبثقة والتنقل العام
# ==========================================
def dismiss_popups(dev, mult: float = 1.0):
    for _ in range(3):
        try:
            dump = safe_dump(dev, retries=1)
            if click_text(dev, dump, ("لاحقًا", "لاحقا", "تخطي", "Later", "Skip"), min_y=1500, max_y=1900):
                smart_sleep(0.9, mult)
                continue
            norm = normalize_text(dump)
            if "فعل الموقع" in norm or "اغلاق الورقه" in norm or "enable location" in norm:
                dev.click(540, 1796)
                smart_sleep(0.9, mult)
                continue
            break
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            break
    for _ in range(2):
        dev.click(1000, 100)
        smart_sleep(0.25, mult)


def pass_welcome_screen_if_needed(dev, mult: float = 1.0) -> bool:
    try:
        dump = safe_dump(dev, retries=1)
        if "تسجيل الدخول للمتابعة" in dump or "أنشئ حسابًا جديدًا" in dump:
            return True
        if any(m in dump for m in config.WELCOME_MARKERS):
            log.info("تخطي شاشة البداية الترحيبية...")
            if not click_text(dev, dump, ("تسجيل الدخول أو إنشاء حساب", "Login or Sign up", "Log in or Sign up"), min_y=1550, max_y=1900):
                dev.click(540, 1781)
            smart_sleep(1.2, mult)
            wait_for_network_loading(dev, max_wait=6.0)
            return True
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        pass
    return False


def open_registration_form(dev, mult: float = 1.0):
    for _ in range(3):
        edits = get_sorted_edits(dev)
        if len(edits) >= 3:
            return edits
        dump = safe_dump(dev)
        if len(edits) == 2 or "مرحبًا بعودتك" in dump or "تسجيل الدخول إلى حسابك" in dump:
            dev.click(1019, 91)
            smart_sleep(1.0, mult)
            dump = safe_dump(dev)
        if ("تسجيل الدخول للمتابعة" not in dump and "أنشئ حسابًا جديدًا" not in dump) and any(m in dump for m in config.WELCOME_MARKERS):
            if not click_text(dev, dump, ("تسجيل الدخول أو إنشاء حساب", "Login or Sign up", "Log in or Sign up"), min_y=1550, max_y=1900):
                dev.click(540, 1781)
            smart_sleep(1.2, mult)
            dump = safe_dump(dev)
        if not click_text(dev, dump, tuple(config.CREATE_MARKERS), min_y=1300, max_y=1900):
            dev.click(519, 1714)
        inputs = wait_edits(dev, 3, timeout=4.5 * mult)
        if inputs is not None:
            return inputs
    return None


# ==========================================
# الخروج من الحساب والتنظيف الذاتي
# ==========================================
def perform_safe_logout(dev, slow: bool = True, mult: float = 1.0) -> bool:
    if on_login_screen(dev):
        return True
    for _ in range(3):
        dump = safe_dump(dev)
        if not dump:
            break
        if on_login_screen(dev):
            return True
        if is_add_friend_dialog_open(dev):
            dev.press("back")
            smart_sleep(0.8, mult)
            continue
        if is_on_friends_show_all_page(dump):
            dev.click(52, 103)
            smart_sleep(1.0, mult)
            if is_on_friends_show_all_page(safe_dump(dev, retries=1)):
                dev.press("back")
                smart_sleep(0.9, mult)
            continue
        if is_on_profile(dump):
            break
        if is_on_home(dump):
            dev.click(61, 101)
            smart_sleep(1.5, mult)
            wait_for_network_loading(dev, max_wait=6.0)
            continue
        dismiss_popups(dev, mult=mult)
        dev.press("back")
        smart_sleep(1.0, mult)

    found = False
    for i in range(3):
        dump_lo = safe_dump(dev)
        if click_text(dev, dump_lo, ("تسجيل خروج", "تسجيل الخروج", "Log out", "Logout"), min_y=1100, max_y=1895):
            found = True
            break
        dev.swipe(0.5, 0.85, 0.5, 0.15, steps=22 if slow else 16)
        smart_sleep(0.9 if i == 0 else 1.0, mult)
    if not found:
        dump_lo = safe_dump(dev)
        if not click_text(dev, dump_lo, ("تسجيل خروج", "تسجيل الخروج", "Log out", "Logout"), min_y=900, max_y=1895):
            dev.click(519, 1733)

    smart_sleep(1.3, mult)
    if on_login_screen(dev):
        return True
    confirmed = False
    for _ in range(4):
        if on_login_screen(dev):
            return True
        dump_cf = safe_dump(dev)
        norm_cf = normalize_text(dump_cf)
        if click_text(dev, dump_cf, ("نعم", "تأكيد", "موافق", "Yes", "Confirm"), min_y=800, max_y=1890):
            confirmed = True
            break
        if any(qs in norm_cf for qs in ("هل انت متاكد", "متاكد", "تود تسجيل", "are you sure", "confirm")):
            if click_text(dev, dump_cf, ("تسجيل خروج", "تسجيل الخروج", "Log out", "Logout"), min_y=900, max_y=1890):
                confirmed = True
                break
        sleep(0.5)
    if not confirmed and not on_login_screen(dev):
        dev.click(540, 1150)
    smart_sleep(2.2, mult)
    wait_for_network_loading(dev, max_wait=6.0)
    return wait_login_screen(dev, timeout=8.0)


def force_clean_login_state(dev, emu_key: str) -> bool:
    label = config.EMUS[emu_key]["label"]
    try:
        if on_login_screen(dev):
            return True
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        pass
    log.warning(f"🛡️ [{label}] الشاشة ليست على نقطة البداية - تنظيف ذاتي...")
    try:
        dev.app_stop(PKG)
        sleep(1.0)
        launch_nusuk_app(dev, emu_key)
        sleep(5.5)
        wait_for_network_loading(dev, max_wait=8.0)
    except (JobCancelled, JobTimeout):
        raise
    except Exception as e:
        log.warning(f"خطأ أثناء إعادة فتح التطبيق: {e}")
    if wait_login_screen(dev, timeout=5.0):
        log.info(f"[✓] [{label}] تم استعادة شاشة الدخول")
        return True
    log.warning(f"[{label}] يوجد حساب عالق بالداخل - إخراجه إجبارياً...")
    try:
        dismiss_popups(dev)
        if perform_safe_logout(dev, slow=True):
            log.info(f"[✓] [{label}] تم إخراج الحساب العالق")
            return True
    except (JobCancelled, JobTimeout):
        raise
    except Exception as e:
        log.warning(f"[{label}] خطأ أثناء إخراج الحساب العالق: {e}")
    if wait_login_screen(dev, timeout=5.0):
        return True
    log.error(f"[{label}] تعذر الوصول لشاشة الدخول بعد التنظيف الذاتي")
    return False


def reopen_nusuk_app(dev, emu_key: str, mult: float = 1.0) -> bool:
    label = config.EMUS[emu_key]["label"]
    log.info(f"🔄 [{label}] إعادة تشغيل تطبيق نسك...")
    try:
        dev.app_stop(PKG)
        sleep(1.0)
        launch_nusuk_app(dev, emu_key)
        sleep(4.5 * mult)
        wait_for_network_loading(dev, max_wait=8.0)
        smart_sleep(1.0, mult)
        for _ in range(10):
            dump = safe_dump(dev)
            norm = normalize_text(dump)
            if "فعل الموقع" in norm or "لاحقا" in norm:
                dismiss_popups(dev, mult=mult)
                continue
            if is_on_home(dump) or is_on_profile(dump):
                return True
            if "تابع واستكشف" in norm or "continue exploring" in norm:
                click_text(dev, dump, ("تابع واستكشف", "Continue Exploring", "استكشف"), min_y=1600, max_y=1900)
                smart_sleep(1.0, mult)
                continue
            if any(m in dump for m in config.WELCOME_MARKERS):
                log.warning(f"[{label}] التطبيق فتح على شاشة الدخول (الحساب غير مسجل دخول)")
                return False
            sleep(0.8)
        return wait_app_foreground(dev, PKG, 2.0)
    except (JobCancelled, JobTimeout):
        raise
    except Exception as e:
        log.warning(f"خطأ أثناء إعادة تشغيل تطبيق نسك: {e}")
        return False


# ==========================================
# الجنسية
# ==========================================
NAT_TO_ENGLISH = {
    "تايلاند": "Thailand", "مصر": "Egypt", "المغرب": "Morocco", "الجزائر": "Algeria", "تونس": "Tunisia",
    "الأردن": "Jordan", "الاردن": "Jordan", "العراق": "Iraq", "السودان": "Sudan", "اليمن": "Yemen",
    "لبنان": "Lebanon", "سوريا": "Syria", "فلسطين": "Palestine", "الكويت": "Kuwait",
    "الإمارات": "United Arab Emirates", "الامارات": "United Arab Emirates", "قطر": "Qatar",
    "البحرين": "Bahrain", "عمان": "Oman", "تركيا": "Turkey", "باكستان": "Pakistan", "الهند": "India",
    "بنغلاديش": "Bangladesh", "بنجلاديش": "Bangladesh", "إندونيسيا": "Indonesia", "اندونيسيا": "Indonesia",
    "ماليزيا": "Malaysia", "بريطانيا": "United Kingdom", "فرنسا": "France", "ألمانيا": "Germany",
    "المانيا": "Germany", "أمريكا": "United States", "امريكا": "United States", "ليبيا": "Libya",
    "موريتانيا": "Mauritania", "الصومال": "Somalia", "نيجيريا": "Nigeria", "أفغانستان": "Afghanistan",
    "افغانستان": "Afghanistan", "إيران": "Iran", "ايران": "Iran", "أوزبكستان": "Uzbekistan", "اوزبكستان": "Uzbekistan",
}
NAT_TO_ARABIC = {
    "thailand": "تايلاند", "egypt": "مصر", "morocco": "المغرب", "algeria": "الجزائر", "tunisia": "تونس",
    "jordan": "الأردن", "iraq": "العراق", "sudan": "السودان", "yemen": "اليمن", "lebanon": "لبنان",
    "syria": "سوريا", "palestine": "فلسطين", "kuwait": "الكويت", "united arab emirates": "الإمارات",
    "qatar": "قطر", "bahrain": "البحرين", "oman": "عمان", "turkey": "تركيا", "pakistan": "باكستان",
    "india": "الهند", "bangladesh": "بنغلاديش", "indonesia": "إندونيسيا", "malaysia": "ماليزيا",
    "united kingdom": "بريطانيا", "france": "فرنسا", "germany": "ألمانيا", "united states": "أمريكا",
    "libya": "ليبيا", "mauritania": "موريتانيا", "somalia": "الصومال", "nigeria": "نيجيريا",
    "afghanistan": "أفغانستان", "iran": "إيران", "uzbekistan": "أوزبكستان",
}


def nat_versions(raw_nat: str, default_y: int):
    clean = (raw_nat or config.DEFAULT_NATIONALITY).strip()
    ar_ver, en_ver = clean, clean
    if clean in NAT_TO_ENGLISH:
        ar_ver, en_ver = clean, NAT_TO_ENGLISH[clean]
    elif clean.lower() in NAT_TO_ARABIC:
        ar_ver, en_ver = NAT_TO_ARABIC[clean.lower()], clean
    mapped = 246 if default_y == 195 else (323 if default_y == 275 else default_y)
    final_y = 323 if (ar_ver == "مصر" or en_ver.lower() == "egypt") else mapped
    return ar_ver, en_ver, final_y


def _picker_open_now(dev) -> bool:
    try:
        for el in dev(className="android.widget.EditText"):
            if el.info.get("bounds", {}).get("top", 9999) < 220:
                return True
        dump = normalize_text(safe_dump(dev, retries=1))
        return any(k in dump for k in ("اكد اختيارك", "تاكيد الاختيار", "confirm selection"))
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        return False


def wait_country_picker_open(dev, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while True:
        if _picker_open_now(dev):
            return True
        if time.time() >= end:
            return False
        sleep(0.25)


def _click_nationality_result(dev, ar_ver: str, en_ver: str, fallback_y: int) -> bool:
    root = parse_xml(safe_dump(dev))
    if root is not None:
        targets = {normalize_text(v) for v in (ar_ver, en_ver) if v and v.strip()}
        exact, partial = None, []
        for node in root.iter():
            if node.attrib.get("class") == "android.widget.EditText":
                continue
            if node.attrib.get("enabled") == "false" or node.attrib.get("visible-to-user") == "false":
                continue
            raw_t = (node.attrib.get("text") or "").strip()
            b = parse_bounds(node.attrib.get("bounds"))
            if not raw_t or not b:
                continue
            cy = (b[1] + b[3]) // 2
            if not (170 <= cy <= 1760):
                continue
            nt = normalize_text(raw_t)
            if nt in targets:
                exact = ((b[0] + b[2]) // 2, cy)
                break
            if any(t in nt for t in targets):
                partial.append((len(nt), (b[0] + b[2]) // 2, cy))
        if exact:
            dev.click(*exact)
            return True
        if partial:
            partial.sort(key=lambda it: it[0])
            dev.click(partial[0][1], partial[0][2])
            return True
    dev.click(540, fallback_y)
    return False


def _type_in_search(dev, box, text: str, mult: float):
    wrote = False
    if box is not None:
        try:
            box.set_text(text)
            wrote = True
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            wrote = False
    if not wrote:
        dev.click(562, 95)
        smart_sleep(0.15, mult)
        dev.send_keys(text, clear=True)


def _search_nationality(dev, raw_nat: str, default_y: int, mult: float = 1.0) -> int:
    ar_ver, en_ver, final_y = nat_versions(raw_nat, default_y)
    listing = visible_text_without_inputs(safe_dump(dev), min_y=170, max_y=1760)
    has_latin = bool(re.search(r"[a-z]{4,}", listing))
    has_ar = bool(re.search(r"[\u0600-\u06FF]{3,}", listing))
    is_ar = has_ar and not has_latin
    first, second = (ar_ver, en_ver) if is_ar else (en_ver, ar_ver)

    box = None
    try:
        edits = dev(className="android.widget.EditText")
        if len(edits) > 0:
            box = min(edits, key=lambda el: el.info.get("bounds", {}).get("top", 9999))
            box.click()
        else:
            dev.click(562, 95)
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        box = None
        dev.click(562, 95)
    smart_sleep(0.25, mult)
    _type_in_search(dev, box, first, mult)
    smart_sleep(0.65, mult)
    visible = normalize_text(visible_text_without_inputs(safe_dump(dev), min_y=170, max_y=1760))
    prefix = normalize_text(first)[:3]
    no_result = any(k in visible for k in ("no result", "not found", "no data", "لا توجد", "لا يوجد", "غير موجود"))
    if (no_result or (prefix and prefix not in visible)) and first != second:
        log.info(f"تبديل لغة البحث عن الجنسية إلى ({second})")
        _type_in_search(dev, box, second, mult)
        smart_sleep(0.65, mult)
    return final_y


def select_and_confirm_nationality(dev, raw_nat: str, default_y: int, mult: float = 1.0, confirm_fallback_y: int = 1854):
    ar_ver, en_ver, _ = nat_versions(raw_nat, default_y)
    nat_y = _search_nationality(dev, raw_nat, default_y, mult=mult)
    hide_keyboard(dev, mult)
    for attempt in range(3):
        _click_nationality_result(dev, ar_ver, en_ver, nat_y)
        smart_sleep(0.45, mult)
        dump_c = safe_dump(dev)
        if not click_text(dev, dump_c, ("أكد اختيارك", "أكّد اختيارك", "تأكيد الاختيار", "Confirm"), min_y=1700, max_y=1910):
            dev.click(559, confirm_fallback_y)
        smart_sleep(0.7, mult)
        wait_for_network_loading(dev, max_wait=8.0)
        if not _picker_open_now(dev):
            return
        log.warning(f"قائمة الجنسية ما زالت مفتوحة - إعادة الاختيار ({attempt + 2}/3)...")
    raise FlowError("تعذر اختيار الجنسية وتأكيدها")


def ensure_visa_radio_selected(dev, mult: float = 1.0):
    try:
        xml_str = safe_dump(dev)
        root = parse_xml(xml_str)
        if root is not None:
            for node in root.iter():
                if node.attrib.get("checkable") == "true":
                    sub = normalize_text(" ".join((c.attrib.get("text") or "") for c in node.iter()))
                    if "رقم التاشيره" in sub or "visa" in sub:
                        if node.attrib.get("checked") == "true":
                            return
                        b = parse_bounds(node.attrib.get("bounds"))
                        if b:
                            dev.click((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
                            smart_sleep(0.4, mult)
                            return
        if "رقم التاشيره" in normalize_text(xml_str):
            if edit_count(dev) >= 2:
                return
            if not click_text(dev, xml_str, ("رقم التأشيرة", "رقم التاشيرة", "Visa"), min_y=650, max_y=815):
                dev.click(949, 745)
            smart_sleep(0.4, mult)
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        pass


# ==========================================
# OTP على الشاشة
# ==========================================
OTP_SCREEN_KEYS = (
    "رمز التحقق", "كود التحقق", "ادخل الرمز", "تحقق من بريدك", "verification code", "enter the code",
    "enter code", "resend code", "اعاده ارسال الرمز",
)


def is_on_otp_screen(dev, xml_str: str = "") -> bool:
    dump = xml_str or safe_dump(dev, retries=1)
    if edit_count(dev) >= 4:
        return True
    norm = normalize_text(dump)
    return any(k in norm for k in OTP_SCREEN_KEYS)


def click_resend_otp(dev) -> bool:
    dump = safe_dump(dev, retries=1)
    if not is_on_otp_screen(dev, dump):
        return False
    return click_text(dev, dump, ("إعادة إرسال الرمز", "اعادة ارسال الرمز", "إعادة الإرسال", "Resend code", "Resend"), min_y=300, max_y=1600)


def enter_otp_code(dev, otp: str, mult: float = 1.0):
    clean = re.sub(r"\D", "", normalize_arabic_digits(str(otp)))
    if not clean:
        raise FlowError("كود OTP غير صالح أو فارغ")
    for attempt in range(3):
        clicked = False
        try:
            edits = dev(className="android.widget.EditText")
            if len(edits) >= 4:
                first_box = min(edits, key=lambda el: el.info.get("bounds", {}).get("left", 9999))
                b = first_box.info.get("bounds", {})
                dev.click((b.get("left", 69) + b.get("right", 252)) // 2, (b.get("top", 416) + b.get("bottom", 500)) // 2)
                clicked = True
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            clicked = False
        if not clicked:
            dev.click(160, 458)
        smart_sleep(0.25, mult)
        dev.shell("input keyevent 67 67 67 67 67 67")
        dev.shell(f"input text {clean}")
        smart_sleep(0.45, mult)
        hide_keyboard(dev, mult)
        smart_sleep(0.5, mult)
        wait_for_network_loading(dev, max_wait=10.0)

        dump_chk = safe_dump(dev, retries=1)
        if not is_on_otp_screen(dev, dump_chk):
            return
        err = screen_error(dump_chk)
        if err and any(k in normalize_text(err) for k in ("الرمز غير صحيح", "كود غير صحيح", "wrong code", "invalid", "انتهت صلاحيه")):
            raise FlowError(f"نسك رفض كود OTP: {err}", retryable=True, code="otp_rejected")
        click_text(dev, dump_chk, ("تحقق", "تأكيد", "Verify", "Confirm"), min_y=550, max_y=1200)
        smart_sleep(0.9, mult)
        wait_for_network_loading(dev, max_wait=10.0)
        if not is_on_otp_screen(dev):
            return
        log.warning(f"شاشة الـ OTP ما زالت مفتوحة - إعادة إدخال الكود ({attempt + 2}/3)...")
    raise FlowError("لم يقبل التطبيق كود OTP بعد 3 محاولات", retryable=True, code="otp_stuck")


def submit_and_wait_otp_screen(dev, button_labels, fallback_xy, label: str, mult: float, min_y: int = 700, max_y: int = 1400) -> float:
    """
    الضغط على زر يرسل الكود (أنشئ حسابك / تأكيد البريد) والتأكد من فتح شاشة OTP.
    يرجع لحظة الإرسال الفعلية (لاستخدامها في فلترة البريد). يتعامل مع انقطاع النت بإعادة المحاولة.
    """
    for attempt in range(3):
        dump = safe_dump(dev)
        sent_at = time.time()
        if not click_text(dev, dump, button_labels, min_y=min_y, max_y=max_y):
            dev.click(*fallback_xy)
        smart_sleep(1.8, mult)
        wait_for_network_loading(dev, max_wait=15.0)
        for _ in range(10):
            d = safe_dump(dev, retries=1)
            if is_on_otp_screen(dev, d):
                return sent_at
            if is_offline_screen(d):
                wait_network_recovery(dev)
                break
            err = screen_error(d)
            if err:
                raise DataError(f"{label}: {err}")
            sleep(0.5)
        log.warning(f"لم تظهر شاشة OTP بعد الضغط ({attempt + 1}/3) - إعادة المحاولة...")
    err = screen_error(safe_dump(dev, retries=1))
    raise FlowError(f"لم تظهر شاشة رمز التحقق (OTP){(': ' + err) if err else ''}")


# ==========================================
# الملف الشخصي واستخراج Nusuk ID
# ==========================================
def fast_extract_id_and_name(dev, max_wait: float = 4.0) -> Tuple[Optional[str], str]:
    start_t = time.time()
    profile_name = "معتمر"
    ignore = ("cards", "nusuk", "بطاقاتي", "البطاقات", "نسك", "ملفي", "profile", "طلب اضافه", "طلب إضافة")
    while time.time() - start_t < max_wait:
        xml_str = safe_dump(dev, retries=1)
        digits = normalize_arabic_digits(xml_str)
        nusuk_id = None
        m = re.search(r"(?:Nusuk ID|رقم\s*هوية\s*نسك)\s*[:：]?\s*(\d{10,16})", digits, re.IGNORECASE)
        if m:
            nusuk_id = m.group(1)
        else:
            m2 = re.search(r"\b(20\d{2}\d{8,12})\b", digits)
            if m2:
                nusuk_id = m2.group(1)
        if nusuk_id:
            root = parse_xml(xml_str)
            card_name = None
            if root is not None:
                for node in root.iter():
                    txt = (node.attrib.get("text") or "").strip()
                    b = parse_bounds(node.attrib.get("bounds"))
                    if not txt or len(txt) <= 2 or not b:
                        continue
                    nt = normalize_text(txt)
                    if any(ig in nt for ig in ignore) or re.fullmatch(r"[\d\s:/.-]+", normalize_arabic_digits(txt)):
                        continue
                    if 140 <= b[1] <= 270:
                        profile_name = txt
                        break
                    if 900 <= b[1] <= 1130 and card_name is None and "هويه نسك" not in nt:
                        card_name = txt
            if profile_name == "معتمر" and card_name:
                profile_name = card_name
            return nusuk_id, profile_name
        sleep(0.35)
    return None, profile_name


def reach_profile_and_extract_id(dev, mult: float = 1.0) -> Tuple[Optional[str], str]:
    nid, pname = fast_extract_id_and_name(dev, max_wait=3.5 * mult)
    if nid:
        return nid, pname
    for _ in range(3):
        dump = safe_dump(dev)
        low = normalize_text(dump)
        if is_offline_screen(dump):
            wait_network_recovery(dev)
        elif any(normalize_text(k) in low for k in config.SUCCESS_KEYS):
            if not click_text(dev, dump, ("تابع واستكشف", "Continue Exploring", "استكشف"), min_y=1650, max_y=1880):
                dev.click(540, 1796)
            smart_sleep(1.3, mult)
            wait_for_network_loading(dev, max_wait=6.0)
            dev.click(1019, 91)
            smart_sleep(1.5, mult)
        elif "نوع الهويه" in low:
            dev.click(58, 91)
            smart_sleep(1.5, mult)
        elif is_on_permits(dump):
            dev.click(1019, 91)
            smart_sleep(1.5, mult)
        elif is_on_friends_show_all_page(dump):
            dev.click(52, 103)
            smart_sleep(1.2, mult)
        else:
            dismiss_popups(dev, mult=mult)
            dev.click(61, 101)
            smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=8.0)
        nid, pname = fast_extract_id_and_name(dev, max_wait=3.5 * mult)
        if nid:
            return nid, pname
    return None, "معتمر"


def open_active_permits_screen(dev, mult: float = 1.0, expect_complete_sheet: bool = False) -> str:
    for _ in range(3):
        if is_on_profile(safe_dump(dev)):
            break
        dismiss_popups(dev, mult=mult)
        dev.click(61, 101)
        smart_sleep(1.6, mult)
        wait_for_network_loading(dev, max_wait=8.0)

    for attempt in range(3):
        dump_cards = safe_dump(dev)
        clicked = click_text(dev, dump_cards, ("التصاريح السارية", "Active Permits"), min_y=900, max_y=1905)
        if not clicked:
            if attempt < 2:
                dev.swipe(0.5, 0.78, 0.5, 0.38, steps=15)
                smart_sleep(0.6, mult)
                clicked = click_text(dev, safe_dump(dev), ("التصاريح السارية", "Active Permits"), min_y=700, max_y=1905)
            if not clicked:
                dev.click(807, 1786)
        smart_sleep(1.6, mult)
        wait_for_network_loading(dev, max_wait=12.0)
        after = safe_dump(dev)
        norm_after = normalize_text(after)
        if expect_complete_sheet:
            if any(k in norm_after for k in ("اكمل الملف الشخصي", "complete profile", "نوع الهويه", "كافه الزوار", "زائر دولي")):
                return after
            if not is_on_profile(after):
                return after
        elif is_on_permits(after) or not is_on_profile(after):
            return after
        log.warning(f"لم تُفتح شاشة التصاريح السارية بعد ({attempt + 1}/3)...")
    after = safe_dump(dev)
    if not expect_complete_sheet and is_on_profile(after):
        raise FlowError("تعذر فتح شاشة التصاريح السارية لفحص أحقية الروضة")
    return after


# ==========================================
# الأصدقاء (ربط المرافق بالرئيسي)
# ==========================================
def get_add_friend_input_box(dev):
    try:
        for el in dev(className="android.widget.EditText"):
            if el.info.get("bounds", {}).get("top", 0) > 200:
                return el
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        pass
    return None


def is_add_friend_dialog_open(dev) -> bool:
    return get_add_friend_input_box(dev) is not None


def wait_add_friend_dialog(dev, timeout: float):
    end_t = time.time() + timeout
    while time.time() < end_t:
        box = get_add_friend_input_box(dev)
        if box is not None:
            return box
        sleep(0.25)
    return None


def has_pending_friend_request_card(dump_xml: str) -> bool:
    norm = normalize_text(dump_xml or "")
    return any(k in norm for k in ("طلب اضافه", "friend request", "add request"))


def click_accept_friend_request(dev2, dump_xml: str = "") -> bool:
    xml_str = dump_xml or safe_dump(dev2)
    if click_text(dev2, xml_str, ("قبول", "موافقة", "Accept", "Approve"), min_y=250, max_y=650):
        return True
    root = parse_xml(xml_str)
    if root is not None:
        req_cx = req_cy = None
        for node in root.iter():
            t = normalize_text(node.attrib.get("text") or "")
            if any(k in t for k in ("طلب اضافه", "friend request", "add request")):
                b = parse_bounds(node.attrib.get("bounds"))
                if b:
                    req_cx, req_cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
                    break
        is_ltr = req_cx is not None and req_cx < 540
        band_min = (req_cy - 60) if req_cy is not None else 320
        band_max = (req_cy + 90) if req_cy is not None else 490
        icons = []
        for node in root.iter():
            if node.attrib.get("class") != "android.widget.Button":
                continue
            b = parse_bounds(node.attrib.get("bounds"))
            if not b:
                continue
            w, h = b[2] - b[0], b[3] - b[1]
            cx, cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
            in_side = (cx > 760) if is_ltr else (cx < 320)
            if band_min <= cy <= band_max and 30 <= w <= 130 and 30 <= h <= 120 and in_side:
                icons.append((cx, cy))
        if len(icons) >= 2:
            icons.sort(key=lambda it: it[0])
            chk = icons[0] if is_ltr else icons[-1]
            log.info(f"المحاكي الثاني: الضغط على علامة الصح ({chk[0]}, {chk[1]})")
            dev2.click(*chk)
            return True
    dev2.click(155, 404)
    return True


def refresh_and_accept_friend_request(dev2, comp_id: str, mult: float = 1.0) -> bool:
    dump = safe_dump(dev2)
    found = has_pending_friend_request_card(dump) or any(k in dump for k in ("قبول", "موافقة", "Accept", "Approve"))
    if not found:
        for attempt in range(5):
            log.info(f"المحاكي الثاني: تحديث البروفايل لاستلام طلب الإضافة ({attempt + 1}/5)...")
            if is_offline_screen(dump):
                wait_network_recovery(dev2)
            if is_on_profile(dump, comp_id):
                dev2.click(1019, 91)
                smart_sleep(1.0, mult)
            elif not is_on_home(dump):
                dismiss_popups(dev2, mult=mult)
                dev2.press("back")
                smart_sleep(0.9, mult)
            dev2.click(61, 101)
            smart_sleep(1.8, mult)
            wait_for_network_loading(dev2, max_wait=12.0)
            dump = safe_dump(dev2)
            if not is_on_profile(dump, comp_id):
                dev2.click(61, 101)
                smart_sleep(1.6, mult)
                wait_for_network_loading(dev2, max_wait=8.0)
                dump = safe_dump(dev2)
            if has_pending_friend_request_card(dump) or any(k in dump for k in ("قبول", "موافقة", "Accept", "Approve")):
                found = True
                break
            smart_sleep(1.0 + attempt * 0.5, mult)
    if not found:
        if "تم قبول" in dump:
            return True
        raise FlowError("لم يصل طلب الإضافة إلى المحاكي الثاني بعد 5 محاولات تحديث", code="friend_request_missing")
    for i in range(3):
        click_accept_friend_request(dev2, dump)
        smart_sleep(1.6, mult)
        wait_for_network_loading(dev2, max_wait=10.0)
        after = safe_dump(dev2)
        if not has_pending_friend_request_card(after):
            log.info("المحاكي الثاني: تم قبول طلب الإضافة ✓")
            return True
        log.warning(f"طلب الإضافة ما زال ظاهراً - إعادة الضغط ({i + 2}/3)...")
        dump = after
    raise FlowError("تعذر قبول طلب الإضافة على المحاكي الثاني", code="friend_accept_stuck")


def ensure_leader_on_friends_page(dev1, mult: float = 1.0) -> bool:
    for attempt in range(4):
        try:
            if dev1.app_current().get("package") != PKG:
                log.warning("المحاكي الأول خرج من تطبيق نسك - إعادة فتحه...")
                reopen_nusuk_app(dev1, "emu1", mult=mult)
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            pass
        if is_add_friend_dialog_open(dev1):
            dev1.press("back")
            smart_sleep(1.0, mult)
        dump1 = safe_dump(dev1)
        if is_on_friends_show_all_page(dump1):
            return True
        if is_offline_screen(dump1):
            wait_network_recovery(dev1)
            continue
        log.info(f"فتح صفحة الأصدقاء في المحاكي الأول ({attempt + 1}/4)...")
        leader_id = state.group().get("leader_id") or ""
        if is_on_profile(dump1, leader_id):
            if not click_text(dev1, dump1, ("عرض الكل", "Show All", "Show all"), min_y=650, max_y=1650):
                dev1.swipe(0.5, 0.35, 0.5, 0.80, steps=15)
                smart_sleep(0.6, mult)
                if not click_text(dev1, safe_dump(dev1), ("عرض الكل", "Show All", "Show all"), min_y=650, max_y=1650):
                    dev1.click(127, 1021)
            smart_sleep(1.3, mult)
            wait_for_network_loading(dev1, max_wait=8.0)
        elif "نوع الهوية" in dump1:
            dev1.click(58, 91)
            smart_sleep(1.3, mult)
            wait_for_network_loading(dev1, max_wait=6.0)
        elif is_on_permits(dump1):
            dev1.click(1019, 91)
            smart_sleep(1.3, mult)
            wait_for_network_loading(dev1, max_wait=6.0)
        elif is_on_home(dump1):
            dev1.click(61, 101)
            smart_sleep(1.5, mult)
            wait_for_network_loading(dev1, max_wait=6.0)
        else:
            dismiss_popups(dev1, mult=mult)
            if attempt >= 2:
                reopen_nusuk_app(dev1, "emu1", mult=mult)
            else:
                dev1.press("back")
                smart_sleep(1.0, mult)
                dev1.click(61, 101)
                smart_sleep(1.4, mult)
                wait_for_network_loading(dev1, max_wait=6.0)
    return is_on_friends_show_all_page(safe_dump(dev1))


def _click_add_friend_on_show_all(dev1, comp_num: int, mult: float = 1.0):
    labels = ("أضف صديق", "إضافة صديق", "اضف صديق", "Add friend", "Add Friend")
    if click_text(dev1, safe_dump(dev1), labels, min_y=350, max_y=1860):
        return
    for _ in range(2):
        dev1.swipe(0.5, 0.78, 0.5, 0.30, steps=14)
        smart_sleep(0.5, mult)
        if click_text(dev1, safe_dump(dev1), labels, min_y=300, max_y=1860):
            return
    dev1.click(*{1: (540, 1118), 2: (804, 943)}.get(comp_num, (804, 1106)))


def open_add_friend_and_send_request(dev1, comp_id: str, comp_num: int, mult: float = 1.0):
    if not comp_id:
        raise FlowError("لا يمكن إرسال طلب إضافة بدون رقم هوية نسك للمرافق", retryable=False)
    box = None
    for attempt in range(3):
        if not ensure_leader_on_friends_page(dev1, mult=mult):
            log.warning(f"تعذر تثبيت المحاكي الأول على صفحة الأصدقاء ({attempt + 1}/3)...")
            continue
        _click_add_friend_on_show_all(dev1, comp_num, mult=mult)
        box = wait_add_friend_dialog(dev1, timeout=(3.0 if attempt == 0 else 4.5) * mult)
        if box is not None:
            break
        log.warning(f"إعادة فتح شاشة إضافة صديق ({attempt + 1}/3)...")
    if box is None:
        raise FlowError("لم تظهر شاشة إضافة صديق في المحاكي الأول", code="add_friend_dialog")

    smart_sleep(0.25, mult)
    safe_set_text(dev1, box, comp_id, mult=mult)
    if comp_id not in safe_dump(dev1, retries=1):
        try:
            b = box.info.get("bounds", {})
            dev1.click((b.get("left", 100) + b.get("right", 980)) // 2, (b.get("top", 368) + b.get("bottom", 455)) // 2)
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            dev1.click(540, 411)
        smart_sleep(0.2, mult)
        dev1.shell(f"input text {re.sub(r'[^0-9]', '', comp_id)}")
    smart_sleep(0.25, mult)
    hide_keyboard(dev1, mult)

    for send_attempt in range(3):
        dump_af = safe_dump(dev1)
        if not click_text(dev1, dump_af, ("أضف صديق", "اضف صديق", "إضافة صديق", "Add friend", "Add Friend"), min_y=1620, max_y=1830):
            dev1.click(540, 1756)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev1, max_wait=12.0)
        if not is_add_friend_dialog_open(dev1):
            return
        still = safe_dump(dev1)
        norm = normalize_text(still)
        if any(k in norm for k in ("مضاف بالفعل", "صديق بالفعل", "مرسل بالفعل", "already", "pending")):
            log.info("الطلب مرسل أو الصديق مضاف مسبقاً ✓")
            dev1.press("back")
            smart_sleep(0.8, mult)
            return
        if is_offline_screen(still):
            wait_network_recovery(dev1)
            continue
        err = screen_error(still)
        if err:
            dev1.press("back")
            smart_sleep(0.6, mult)
            raise FlowError(f"فشل إرسال طلب الصداقة: {err}", code="add_friend_error")
        log.warning(f"نافذة الإضافة ما زالت مفتوحة - إعادة الإرسال ({send_attempt + 2}/3)...")
        hide_keyboard(dev1, mult)
    dev1.press("back")
    smart_sleep(0.8, mult)
    raise FlowError("تعذر إرسال طلب الصداقة (ظلت نافذة الإضافة مفتوحة)", code="add_friend_stuck")
