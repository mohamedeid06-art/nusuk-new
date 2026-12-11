"""
مسارات الأتمتة الكاملة: تسجيل حساب جديد، استرجاع حساب مسجل، ربط المرافق بالرئيسي، وإغلاق المجموعة.
"""
import time
from dataclasses import dataclass, field
from typing import Optional

from . import config, state, store
from .device import (
    click_text, edit_count, get_device, hide_keyboard, is_offline_screen, restart_and_randomize_ldplayer,
    safe_dump, safe_set_text, screen_error, smart_sleep, wait_edits, wait_for_network_loading,
    wait_network_recovery,
)
from .errors import DataError, FlowError
from .events import check_cancel, log, set_step, sleep
from .otp import fetch_otp
from .permits import evaluate_rawdah_permits_from_xml
from .screens import (
    click_resend_otp, dismiss_popups, ensure_leader_on_friends_page, ensure_visa_radio_selected, enter_otp_code,
    force_clean_login_state, is_add_friend_dialog_open, is_on_friends_show_all_page, is_on_home, is_on_otp_screen,
    is_on_permits, is_on_profile, on_login_screen, open_active_permits_screen, open_add_friend_and_send_request,
    open_registration_form, pass_welcome_screen_if_needed, perform_safe_logout, reach_profile_and_extract_id,
    refresh_and_accept_friend_request, reopen_nusuk_app, select_and_confirm_nationality,
    submit_and_wait_otp_screen, wait_country_picker_open,
)
from .textutil import mask, mask_email, normalize_text, strip_arabic_diacritics


@dataclass
class Task:
    email: str
    password: str
    passport: str
    visa: str
    inbox_email: str
    inbox_pass: str
    nationality: str = config.DEFAULT_NATIONALITY
    nat_y: int = 323
    role: str = "leader"
    comp_num: int = 1
    emu_key: str = "emu1"
    mult: float = 1.0
    pilgrim_id: Optional[int] = None
    batch_id: Optional[int] = None
    name: str = ""
    gender: Optional[str] = None
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return "المحاكي الأول (رئيسي)" if self.role == "leader" else f"المحاكي الثاني (مرافق {self.comp_num})"


# ==========================================
# عداد البصمة وإغلاق المجموعة
# ==========================================
def bump_counter(emu_key: str):
    n = state.bump_counter_value(emu_key)
    log.info(f"عداد {config.EMUS[emu_key]['label']}: {n}/{config.FINGERPRINT_EVERY}")
    if n >= config.FINGERPRINT_EVERY:
        set_step("إعادة تشغيل المحاكي")
        if restart_and_randomize_ldplayer(emu_key, after_boot=pass_welcome_screen_if_needed):
            state.reset_counter(emu_key)


def close_leader_group(dev1=None, bump: bool = True) -> bool:
    """تسجيل خروج الرئيسي من المحاكي الأول وإغلاق المجموعة في الحالة وقاعدة البيانات"""
    set_step("إغلاق المجموعة")
    log.info("إنهاء مجموعة الحساب الرئيسي من المحاكي الأول...")
    grp = state.group()
    ok = False
    try:
        dev1 = dev1 or get_device("emu1")
        if is_add_friend_dialog_open(dev1):
            dev1.press("back")
            sleep(0.8)
        for _ in range(2):
            d = safe_dump(dev1)
            if is_on_friends_show_all_page(d):
                dev1.click(52, 103)
                sleep(1.2)
                if is_on_friends_show_all_page(safe_dump(dev1, retries=1)):
                    dev1.press("back")
                    sleep(1.0)
            else:
                break
        ok = perform_safe_logout(dev1, slow=True)
        if not ok and not on_login_screen(dev1):
            ok = force_clean_login_state(dev1, "emu1")
    except FlowError:
        raise
    except Exception as e:
        log.error(f"فشل خروج الحساب الرئيسي: {e}")
        try:
            ok = force_clean_login_state(get_device("emu1"), "emu1")
        except Exception:
            ok = False
    store.group_close(grp.get("group_db_id"))
    state.reset_group()
    if ok:
        if bump:
            bump_counter("emu1")
    else:
        state.set_health("emu1", False, "leader_logout_failed")
    store.activity_add(
        f"تم إغلاق مجموعة {grp.get('leader_name') or ''} ({len(grp.get('companions') or [])} مرافقين)",
        level="info" if ok else "warning", kind="group", batch_id=grp.get("batch_id"),
    )
    return ok


def _finalize_leader(dev, task: Task, name: str, nid: str, extra: dict = None) -> dict:
    log.info(f"[✓] الرئيسي جاهز: {name} | ID: {nid}")
    gid = store.group_create(task.batch_id, task.gender, task.pilgrim_id, name, nid, task.email)
    state.open_group(name, nid, task.email, gender=task.gender, batch_id=task.batch_id, group_db_id=gid)
    set_step("فتح صفحة الأصدقاء")
    ensure_leader_on_friends_page(dev, mult=task.mult)
    res = {
        "success": True, "status": "leader_registered", "role": "leader",
        "leader_name": name, "leader_id": nid, "used_email": task.email, "leader_email": task.email,
        "group_db_id": gid, "companion_slot": 0,
        "message": "تم تسجيل الحساب الرئيسي بنجاح",
    }
    if extra:
        res.update(extra)
    return res


def _link_companion(dev2, task: Task, comp_name: str, comp_id: str, from_recovery: bool, extra: dict = None) -> dict:
    set_step("إرسال طلب الإضافة من الرئيسي")
    dev1 = get_device("emu1")
    try:
        if dev1.app_current().get("package") != config.PACKAGE_NAME:
            log.warning("المحاكي الأول خرج من تطبيق نسك - إعادة فتحه قبل إرسال الطلب...")
            reopen_nusuk_app(dev1, "emu1", mult=task.mult)
    except FlowError:
        raise
    except Exception:
        pass
    open_add_friend_and_send_request(dev1, comp_id, task.comp_num, mult=task.mult)

    grp = state.group()
    set_step("قبول الطلب على المحاكي الثاني")
    refresh_and_accept_friend_request(dev2, comp_id, mult=task.mult)
    count = state.add_companion(comp_name, comp_id)

    set_step("تسجيل خروج المرافق")
    if not perform_safe_logout(dev2, slow=True, mult=task.mult):
        force_clean_login_state(dev2, "emu2")
    log.info(f"[✓] تم ربط المرافق {task.comp_num} ({comp_name}) بنجاح")
    if not from_recovery:
        bump_counter("emu2")

    res = {
        "success": True, "status": "companion_linked", "role": "companion",
        "companion_name": comp_name, "companion_id": comp_id,
        "leader_name": grp.get("leader_name") or "", "leader_id": grp.get("leader_id") or "",
        "group_db_id": grp.get("group_db_id"),
        "companion_slot": count, "group_count": count, "used_email": task.email,
        "message": f"تم ربط المرافق {task.comp_num} وقبول الطلب بنجاح",
    }
    if extra:
        res.update(extra)
    if count >= config.MAX_COMPANIONS:
        log.info("اكتملت المجموعة (4 أفراد) - إغلاق مجموعة المحاكي الأول...")
        close_leader_group(dev1)
        res["group_closed"] = True
    return res


def _otp_flow(dev, task: Task, sent_at: float):
    set_step("انتظار كود OTP")
    otp = fetch_otp(
        task.inbox_email, task.inbox_pass, target_email=task.email, sent_after=sent_at,
        on_resend=lambda: click_resend_otp(dev),
    )
    if not otp:
        raise FlowError("لم يصل كود OTP في الوقت المحدد", retryable=True, code="otp_timeout")
    set_step("إدخال كود OTP")
    enter_otp_code(dev, otp, mult=task.mult)


# ==========================================
# مسار التسجيل الجديد
# ==========================================
def run_register(task: Task) -> dict:
    mult = task.mult
    dev = get_device(task.emu_key)
    log.info("=" * 55)
    log.info(f"بدء تسجيل [{task.label}] (السرعة {mult}x) | جواز {mask(task.passport)} | تأشيرة {mask(task.visa)} | {mask_email(task.email)}")

    set_step("تجهيز المحاكي")
    if not force_clean_login_state(dev, task.emu_key):
        raise FlowError(f"{task.label} ليس على شاشة الدخول وتعذر تنظيفه تلقائياً", code="not_clean")

    if task.role == "companion":
        set_step("التأكد من جاهزية الرئيسي")
        dev1 = get_device("emu1")
        if dev1.app_current().get("package") != config.PACKAGE_NAME:
            log.warning("المحاكي الأول خرج من تطبيق نسك - إعادة فتحه قبل تسجيل المرافق...")
            reopen_nusuk_app(dev1, "emu1", mult=mult)
        ensure_leader_on_friends_page(dev1, mult=mult)

    # 1. فتح شاشة إنشاء الحساب
    set_step("فتح شاشة إنشاء الحساب")
    smart_sleep(0.4, mult)
    inputs = open_registration_form(dev, mult=mult)
    if inputs is None:
        if is_offline_screen(safe_dump(dev, retries=1)):
            wait_network_recovery(dev)
            inputs = open_registration_form(dev, mult=mult)
        if inputs is None:
            raise FlowError("لم تظهر شاشة التسجيل (تأكد من اتصال الإنترنت)", code="register_form")
    smart_sleep(0.3, mult)

    # 2. البيانات الأساسية
    set_step("كتابة البريد وكلمة المرور")
    safe_set_text(dev, inputs[0], "Ab", mult=mult)
    smart_sleep(0.15, mult)
    safe_set_text(dev, inputs[1], task.email, mult=mult)
    smart_sleep(0.15, mult)
    safe_set_text(dev, inputs[2], task.password, mult=mult, is_password=True)
    smart_sleep(0.2, mult)
    hide_keyboard(dev, mult)

    # 3. إنشاء الحساب + OTP
    set_step("إنشاء الحساب")
    sent_at = submit_and_wait_otp_screen(
        dev, ("أنشئ حسابك", "انشئ حسابك", "Create Account", "Create"), (559, 1122),
        "فشل إنشاء الحساب (الإيميل/كلمة المرور)", mult, min_y=700, max_y=1400,
    )
    _otp_flow(dev, task, sent_at)

    # 4. بعد OTP
    smart_sleep(1.8, mult)
    wait_for_network_loading(dev, max_wait=15.0)
    dismiss_popups(dev, mult=mult)

    # 5. البروفايل -> التصاريح السارية -> أكمل الملف الشخصي
    set_step("إكمال الملف الشخصي")
    sheet = open_active_permits_screen(dev, mult=mult, expect_complete_sheet=True)
    if not click_text(dev, sheet, ("أكمل الملف الشخصي", "اكمل الملف الشخصي", "Complete Profile"), min_y=1600, max_y=1890):
        dev.click(540, 1796)
    smart_sleep(1.3, mult)

    # 6. زائر دولي
    d = safe_dump(dev)
    if not click_text(dev, d, ("كافة الزوار", "زائر دولي", "International"), min_y=700, max_y=1050):
        dev.click(540, 852)
    smart_sleep(1.3, mult)
    wait_for_network_loading(dev, max_wait=8.0)

    # 7. الجنسية
    set_step("اختيار الجنسية")
    dev.click(540, 457)
    if not wait_country_picker_open(dev, timeout=4.5 * mult):
        d = safe_dump(dev)
        if "نوع الهويه" in normalize_text(d) or "زائر دولي" in d or "International" in d:
            if not click_text(dev, d, ("كافة الزوار", "زائر دولي", "International"), min_y=700, max_y=1050):
                dev.click(540, 852)
            smart_sleep(1.2, mult)
        dev.click(540, 457)
        if not wait_country_picker_open(dev, timeout=6.0 * mult):
            raise FlowError("لم تظهر قائمة الجنسية (بطء استجابة)", code="nat_picker")
    smart_sleep(0.3, mult)
    select_and_confirm_nationality(dev, task.nationality, task.nat_y, mult=mult, confirm_fallback_y=1854)

    # 8. الجواز والتأشيرة
    set_step("كتابة الجواز والتأشيرة")
    all_inputs = wait_edits(dev, 2, timeout=6.0 * mult)
    if all_inputs is None:
        d = safe_dump(dev)
        if not click_text(dev, d, ("أكد اختيارك", "أكّد اختيارك", "تأكيد الاختيار", "Confirm"), min_y=1700, max_y=1910):
            dev.click(560, 1854)
        all_inputs = wait_edits(dev, 2, timeout=5.0 * mult)
    if all_inputs is None:
        raise FlowError("لم تظهر خانات الجواز والتأشيرة", code="passport_fields")
    smart_sleep(0.2, mult)
    ensure_visa_radio_selected(dev, mult=mult)
    all_inputs = wait_edits(dev, 2, timeout=3.0 * mult) or all_inputs
    safe_set_text(dev, all_inputs[0], task.passport, mult=mult)
    smart_sleep(0.15, mult)
    safe_set_text(dev, all_inputs[1], task.visa, mult=mult)
    smart_sleep(0.15, mult)
    hide_keyboard(dev, mult)

    # 9. التحقق وفحص النتيجة
    set_step("التحقق من الجواز والتأشيرة")
    outcome, last_err = _verify_passport(dev, mult)

    if outcome == "already":
        log.warning("الحساب مسجل مسبقاً - الانتقال لمسار استرجاع الحساب...")
        d = safe_dump(dev)
        if not click_text(dev, d, ("سجل الخروج واستعد حسابك", "استعد حسابك", "سجل الخروج"), min_y=1500, max_y=1850):
            dev.click(540, 1770)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=10.0)
        dev.click(540, 300)
        smart_sleep(0.5, mult)
        dev.click(540, 300)
        smart_sleep(0.8, mult)
        res = run_recovery(task, dev=dev, from_register=True)
        res["was_already_registered"] = True
        return res

    if outcome is None:
        d = safe_dump(dev, retries=1)
        if not is_on_profile(d) and not is_on_home(d):
            msg = last_err or screen_error(d) or "لم تظهر رسالة نجاح التحقق من الجواز والتأشيرة"
            raise DataError(f"فشل التحقق من بيانات الجواز والتأشيرة: {msg}")

    # 10. تابع واستكشف -> البروفايل
    d = safe_dump(dev)
    if not click_text(dev, d, ("تابع واستكشف", "Continue Exploring", "استكشف"), min_y=1650, max_y=1880):
        if any(normalize_text(k) in normalize_text(d) for k in config.SUCCESS_KEYS):
            dev.click(540, 1796)
    smart_sleep(1.3, mult)
    wait_for_network_loading(dev, max_wait=8.0)
    if not is_on_profile(safe_dump(dev, retries=1)):
        dev.click(1019, 91)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=8.0)

    set_step("قراءة Nusuk ID")
    nid, pname = reach_profile_and_extract_id(dev, mult=mult)
    if not nid:
        raise FlowError(f"لم يظهر Nusuk ID في {task.label}", code="no_nusuk_id")

    if task.role == "leader":
        return _finalize_leader(dev, task, pname, nid)
    log.info(f"التقاط المرافق {task.comp_num}: {nid} ({pname})")
    return _link_companion(dev, task, pname, nid, from_recovery=False)


def _verify_passport(dev, mult: float):
    """الضغط على تحقق من حسابك وانتظار: مسجل مسبقاً / نجاح / خطأ (مع التعامل مع انقطاع الشبكة)"""
    outcome, last_err = None, None
    for round_ in range(3):
        d = safe_dump(dev)
        if not click_text(dev, d, ("تحقق من حسابك", "التحقق من حسابك", "Verify"), min_y=880, max_y=1150):
            dev.click(559, 992)
        smart_sleep(1.2, mult)
        wait_for_network_loading(dev, max_wait=15.0)
        offline = False
        for _ in range(16):
            raw = safe_dump(dev, retries=1)
            norm = normalize_text(raw)
            if any(normalize_text(k) in norm for k in config.ALREADY_KEYS):
                return "already", None
            if any(normalize_text(k) in norm for k in config.SUCCESS_KEYS):
                return "success", None
            if is_offline_screen(raw):
                offline = True
                wait_network_recovery(dev)
                break
            err = screen_error(raw)
            if err:
                last_err = err
                break
            sleep(0.5)
        if outcome is None and not offline and (last_err or edit_count(dev) < 2):
            break
        hide_keyboard(dev, mult)
        log.warning(f"إعادة الضغط على زر التحقق ({round_ + 2}/3)...")
    return outcome, last_err


# ==========================================
# مسار استرجاع حساب مسجل مسبقاً + فحص الروضة
# ==========================================
def _goto_recovery_screen(dev, task: Task):
    mult = task.mult
    dump = safe_dump(dev)
    clean = strip_arabic_diacritics(dump)
    if "سجل الخروج واستعد حسابك" in clean or "مسجل مسبق" in clean or "مسجل باسم حساب" in clean:
        if not click_text(dev, dump, ("سجل الخروج واستعد حسابك", "استعد حسابك", "سجل الخروج"), min_y=1500, max_y=1850):
            dev.click(540, 1770)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=10.0)
        dev.click(540, 300)
        smart_sleep(0.5, mult)
        dev.click(540, 300)
        smart_sleep(0.8, mult)
        dump = safe_dump(dev)
        clean = strip_arabic_diacritics(dump)

    def _trouble_then_recover():
        d = safe_dump(dev)
        if not click_text(dev, d, ("لديك مشكلة",), min_y=600, max_y=1200):
            dev.click(540, 846)
        smart_sleep(1.2, mult)
        d2 = safe_dump(dev)
        if not click_text(dev, d2, ("استعد حسابك", "استعادة حسابك"), min_y=1400, max_y=1850):
            dev.click(943, 1657)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=10.0)

    if "تسجيل الحساب من جديد" in clean or "كافة الزوار" in clean or "زائر دولي" in clean:
        return
    if "استعد حسابك" in clean or "استعادة حسابك" in clean:
        if not click_text(dev, dump, ("استعد حسابك", "استعادة حسابك"), min_y=1400, max_y=1850):
            dev.click(943, 1657)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=10.0)
        return
    if "لديك مشكلة" in clean:
        _trouble_then_recover()
        return

    if not (any(m in clean for m in config.WELCOME_MARKERS) or "تسجيل الدخول أو إنشاء حساب" in clean or "الدخول بواسطة البريد" in clean):
        force_clean_login_state(dev, task.emu_key)
        dump = safe_dump(dev)
        clean = strip_arabic_diacritics(dump)
    if any(m in clean for m in config.WELCOME_MARKERS) or "تسجيل الدخول أو إنشاء حساب" in clean:
        if not click_text(dev, dump, ("تسجيل الدخول أو إنشاء حساب", "Login or Sign up", "Log in or Sign up"), min_y=1650, max_y=1860):
            dev.click(540, 1781)
        smart_sleep(1.2, mult)
    sheet = safe_dump(dev)
    sheet_clean = strip_arabic_diacritics(sheet)
    if "الدخول بواسطة البريد" in sheet_clean or "البريد الإلكتروني" in sheet_clean:
        if not click_text(dev, sheet, ("الدخول بواسطة البريد",), min_y=1200, max_y=1700):
            dev.click(869, 1528)
        smart_sleep(1.2, mult)
    _trouble_then_recover()


def run_recovery(task: Task, dev=None, from_register: bool = False) -> dict:
    mult = task.mult
    dev = dev or get_device(task.emu_key)
    log.info(f"🔄 [{task.label}] مسار استرجاع الحساب: جواز {mask(task.passport)} / تأشيرة {mask(task.visa)}")

    if not from_register and task.role == "companion":
        dev1 = get_device("emu1")
        if dev1.app_current().get("package") != config.PACKAGE_NAME:
            reopen_nusuk_app(dev1, "emu1", mult=mult)

    set_step("فتح شاشة استعادة الحساب")
    _goto_recovery_screen(dev, task)

    # كافة الزوار -> قائمة الدولة
    picker = False
    for attempt in range(3):
        d = safe_dump(dev)
        if is_offline_screen(d):
            wait_network_recovery(dev)
            d = safe_dump(dev)
        dc = strip_arabic_diacritics(d)
        if "كافة الزوار" in dc or "زائر دولي" in dc:
            if not click_text(dev, d, ("كافة الزوار", "زائر دولي", "International"), min_y=1550, max_y=1850):
                dev.click(809, 1702)
        else:
            dev.click(809, 1702)
        smart_sleep(1.2, mult)
        wait_for_network_loading(dev, max_wait=8.0)
        if wait_country_picker_open(dev, timeout=4.5 * mult):
            picker = True
            break
        log.warning(f"[{task.label}] لم تفتح قائمة الدولة ({attempt + 1}/3)...")
    if not picker:
        raise FlowError("تعذر فتح قائمة اختيار الدولة في مسار الاسترجاع", code="nat_picker")

    set_step("اختيار الجنسية")
    select_and_confirm_nationality(dev, task.nationality, task.nat_y, mult=mult, confirm_fallback_y=1822)

    set_step("كتابة الجواز والتأشيرة")
    smart_sleep(0.8, mult)
    ensure_visa_radio_selected(dev, mult=mult)
    rec_inputs = wait_edits(dev, 2, timeout=4.5 * mult)
    if rec_inputs is not None and len(rec_inputs) >= 2:
        safe_set_text(dev, rec_inputs[0], task.passport, mult=mult)
        smart_sleep(0.2, mult)
        safe_set_text(dev, rec_inputs[1], task.visa, mult=mult)
        smart_sleep(0.2, mult)
    else:
        dev.click(540, 576)
        smart_sleep(0.3, mult)
        dev.send_keys(task.passport, clear=True)
        smart_sleep(0.3, mult)
        dev.click(540, 859)
        smart_sleep(0.3, mult)
        dev.send_keys(task.visa, clear=True)
        smart_sleep(0.3, mult)
    hide_keyboard(dev, mult)

    # التحقق -> شاشة الإيميل وكلمة المرور
    set_step("التحقق من الجواز والتأشيرة")
    reached = False
    for attempt in range(3):
        d = safe_dump(dev)
        if not click_text(dev, d, ("التحقق من حسابك", "تحقق من حسابك", "Verify"), min_y=880, max_y=1150):
            dev.click(560, 989)
        smart_sleep(1.5, mult)
        wait_for_network_loading(dev, max_wait=15.0)
        for _ in range(12):
            chk = safe_dump(dev, retries=1)
            norm = normalize_text(chk)
            if (any(k in norm for k in ("تاكيد البريد", "البريد الالكتروني", "كلمه المرور", "confirm email", "password"))
                    and "رقم جواز" not in norm and "رقم التاشيره" not in norm):
                reached = True
                break
            if is_offline_screen(chk):
                wait_network_recovery(dev)
                break
            err = screen_error(chk)
            if err:
                raise DataError(f"فشل التحقق من الجواز والتأشيرة أثناء الاسترجاع: {err}")
            sleep(0.5)
        if reached:
            break
        log.warning(f"[{task.label}] إعادة الضغط على زر التحقق ({attempt + 2}/3)...")
    if not reached:
        raise FlowError("تعذر الانتقال لشاشة البريد بعد التحقق من الجواز والتأشيرة", code="recover_cred_screen")

    set_step("كتابة البريد وكلمة المرور")
    cred = wait_edits(dev, 2, timeout=4.5 * mult)
    if cred is not None and len(cred) >= 2:
        safe_set_text(dev, cred[0], task.email, mult=mult)
        smart_sleep(0.2, mult)
        safe_set_text(dev, cred[1], task.password, mult=mult, is_password=True)
        smart_sleep(0.2, mult)
    else:
        dev.click(540, 470)
        smart_sleep(0.3, mult)
        dev.send_keys(task.email, clear=True)
        smart_sleep(0.3, mult)
        dev.click(540, 600)
        smart_sleep(0.3, mult)
        dev.send_keys(task.password, clear=True)
        smart_sleep(0.3, mult)
    hide_keyboard(dev, mult)

    set_step("تأكيد البريد")
    sent_at = submit_and_wait_otp_screen(
        dev, ("تأكيد البريد الإلكتروني", "تأكيد البريد", "Confirm"), (560, 1041),
        "فشل تأكيد البريد الإلكتروني للاسترجاع", mult, min_y=700, max_y=1250,
    )
    _otp_flow(dev, task, sent_at)

    set_step("إتمام الاسترجاع")
    clicked = False
    for _ in range(30):
        d = safe_dump(dev, retries=1)
        norm = normalize_text(d)
        if any(w in norm for w in ("استعاده حسابك بنجاح", "تم استعاده حسابك", "تابع واستكشف", "continue exploring", "account recovered")):
            if not click_text(dev, d, ("تابع واستكشف", "Continue Exploring", "استكشف"), min_y=1650, max_y=1900):
                dev.click(540, 1796)
            clicked = True
            break
        if is_on_home(d) or is_on_profile(d):
            clicked = True
            break
        if is_offline_screen(d):
            wait_network_recovery(dev)
            continue
        if "تاكيد البريد الالكتروني" in norm and is_on_otp_screen(dev, d):
            click_text(dev, d, ("تأكيد البريد الإلكتروني",), min_y=620, max_y=950)
        sleep(0.6)
    if not clicked:
        dev.click(540, 1796)
    smart_sleep(1.5, mult)
    d = safe_dump(dev, retries=1)
    if "تابع واستكشف" in normalize_text(d):
        if not click_text(dev, d, ("تابع واستكشف", "Continue Exploring"), min_y=1650, max_y=1900):
            dev.click(540, 1796)
        smart_sleep(1.2, mult)
    dismiss_popups(dev, mult=mult)
    d = safe_dump(dev)
    if not (is_on_home(d) or is_on_profile(d)):
        reopen_nusuk_app(dev, task.emu_key, mult=mult)
    if not is_on_profile(safe_dump(dev, retries=1)):
        dev.click(61, 101)
        smart_sleep(1.8, mult)
        wait_for_network_loading(dev, max_wait=10.0)

    set_step("قراءة Nusuk ID")
    nid, pname = reach_profile_and_extract_id(dev, mult=mult)
    if not nid:
        raise FlowError("تعذر استخراج رقم هوية نسك بعد استرجاع الحساب", code="no_nusuk_id")
    log.info(f"[{task.label}] تم استرجاع البروفايل: {pname} | ID: {nid}")

    set_step("فحص تصاريح الروضة")
    permits_xml = open_active_permits_screen(dev, mult=mult, expect_complete_sheet=False)
    if "رقم الحجز" in permits_xml or "reservation" in normalize_text(permits_xml):
        dev.swipe(0.5, 0.80, 0.5, 0.28, steps=16)
        smart_sleep(0.7, mult)
        more = safe_dump(dev, retries=1)
        if more and not is_on_profile(more):
            permits_xml = permits_xml + "\n<!--NEXT_PAGE-->\n" + more
    try:
        eligible, reason, details = evaluate_rawdah_permits_from_xml(permits_xml, on_profile=is_on_profile, on_permits=is_on_permits)
    except FlowError:
        raise
    except Exception as e:
        raise FlowError(f"تعذر قراءة شاشة التصاريح: {e}", code="permits_parse")
    log.info(f"📊 [{task.label}] نتيجة فحص الأحقية لـ {pname}: {reason}")

    dev.press("back")
    smart_sleep(1.2, mult)
    if not is_on_profile(safe_dump(dev, retries=1), nid):
        dev.click(1019, 91)
        smart_sleep(1.0, mult)

    if not eligible:
        log.warning(f"❌ [{task.label}] غير مؤهل ({reason}) - تسجيل خروج آمن...")
        set_step("تسجيل الخروج")
        if not perform_safe_logout(dev, slow=True, mult=mult):
            force_clean_login_state(dev, task.emu_key)
        return {
            "success": False, "status": "ineligible_permit", "eligible": False,
            "unconfirmed": bool(details.get("unconfirmed")), "appointment": details.get("appointment") or "",
            "reason": reason, "pilgrim_name": pname, "nusuk_id": nid, "details": details, "message": reason,
        }

    log.info(f"✅ [{task.label}] مؤهل ({reason})")
    extra = {"eligible": True, "reason": reason, "details": details, "recovered": True}
    if task.role == "leader":
        res = _finalize_leader(dev, task, pname, nid, extra)
        res["message"] = f"تم استرجاع الحساب واعتماده كرئيسي ({reason})"
        return res
    res = _link_companion(dev, task, pname, nid, from_recovery=True, extra=extra)
    res["message"] = f"تم استرجاع الحساب وربطه كمرافق {task.comp_num} ({reason})"
    return res


# ==========================================
# فحص جاهزية المحاكيات قبل التشغيل
# ==========================================
def preflight(role: str) -> Optional[str]:
    """يرجع رسالة مشكلة لو المحاكي المطلوب غير جاهز، أو None لو كله تمام"""
    keys = ["emu1"] if role == "leader" else ["emu1", "emu2"]
    for k in keys:
        try:
            dev = get_device(k, timeout=20)
            dev.app_current()
        except Exception as e:
            return f"{config.EMUS[k]['label']} غير متصل: {e}"
    return None
