"""طبقة الاتصال بالمحاكيات: إعادة اتصال تلقائية بالـ ADB، انتظار ذكي للشبكة، ولقطات الفشل"""
import os
import re
import socket
import subprocess
import threading
import time
from datetime import datetime
from typing import Optional

import adbutils
import requests
import uiautomator2 as u2
from uiautomator2 import exceptions as u2exc

from . import config, state
from .events import JobCancelled, JobTimeout, check_cancel, log, sleep
from .textutil import extract_screen_error, find_text_center, normalize_text

# أخطاء تعني انقطاع الاتصال بالمحاكي (تستحق إعادة اتصال ومحاولة ثانية) — ليست أخطاء منطق
TRANSIENT_DEVICE_ERRORS = (
    u2exc.DeviceError,          # ConnectError / HTTPError / AdbShellError / UiAutomationError ...
    u2exc.HierarchyEmptyError,
    u2exc.SessionBrokenError,
    u2exc.RPCUnknownError,
    adbutils.AdbError,
    adbutils.AdbTimeout,
    requests.exceptions.RequestException,
    ConnectionError,
    TimeoutError,
    OSError,
)

_cache = {}
_cache_lock = threading.RLock()
_connect_locks = {k: threading.Lock() for k in config.EMUS}


def emu_key_for_serial(serial: str) -> Optional[str]:
    for k, e in config.EMUS.items():
        if e["serial"] == serial:
            return k
    return None


# ==========================================
# ADB منخفض المستوى
# ==========================================
def adb_cmd(args, timeout: float = 8.0) -> str:
    adb_bin = config.ADB_EXE if os.path.isfile(config.ADB_EXE) else "adb"
    try:
        res = subprocess.run(
            [adb_bin, *args], capture_output=True, text=True, timeout=timeout, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    except Exception as e:
        return f"adb_error: {e}"


def resolve_adb_tcp_port(serial: str) -> Optional[int]:
    s = str(serial or "").strip()
    m_tcp = re.match(r"^[^:]+:(\d+)$", s)
    if m_tcp:
        return int(m_tcp.group(1))
    m_emu = re.match(r"^emulator-(\d+)$", s)
    if m_emu:
        return int(m_emu.group(1)) + 1
    for emu in config.EMUS.values():
        if emu.get("serial") == s:
            try:
                return 5555 + int(emu["index"]) * 2
            except Exception:
                pass
    return None


def is_tcp_port_open(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def host_internet_ok(timeout: float = 3.0) -> bool:
    """فحص إنترنت الجهاز المضيف (سيرفر الإيميل + DNS عام)"""
    for host, port in ((config.IMAP_HOST, 993), ("1.1.1.1", 443), ("8.8.8.8", 53)):
        if is_tcp_port_open(host, port, timeout=timeout):
            return True
    return False


def _connect_raw(serial: str):
    dev = u2.connect(serial)
    info = dev.info
    if info.get("screenOn") is False:
        try:
            dev.screen_on()
        except Exception:
            pass
    if info.get("screenOn") is None:
        raise RuntimeError("uiautomator لم يرجع حالة الشاشة")
    return dev


def _connect_with_fallback(serial: str, timeout: float):
    adb_port = resolve_adb_tcp_port(serial)
    tcp_serial = f"127.0.0.1:{adb_port}" if adb_port else None
    start_t = time.time()
    last_err = ""
    attempt = 0
    while time.time() - start_t < timeout:
        attempt += 1
        try:
            return _connect_raw(serial)
        except Exception as e:
            err_txt = f"{type(e).__name__}: {e}"
            if err_txt != last_err:
                log.warning(f"[ADB] تعذر الاتصال بـ {serial}: {err_txt}")
                last_err = err_txt

        if adb_port:
            if not is_tcp_port_open("127.0.0.1", adb_port):
                last_err = f"منفذ ADB ({adb_port}) مغلق — المحاكي مقفول أو ADB Debugging غير مفعل"
                if timeout <= 8:
                    break
                time.sleep(1.5)
                continue
            if attempt > 2 and attempt % 3 == 0:
                adb_cmd(["disconnect", f"127.0.0.1:{adb_port}"], timeout=4.0)
            adb_cmd(["connect", f"127.0.0.1:{adb_port}"], timeout=6.0)
            if tcp_serial and tcp_serial != serial:
                try:
                    dev = _connect_raw(tcp_serial)
                    log.info(f"[ADB] تم الاتصال بـ {serial} عبر المنفذ المباشر {tcp_serial} ✓")
                    return dev
                except Exception as e:
                    err_txt = f"{type(e).__name__}: {e}"
                    if err_txt != last_err:
                        log.warning(f"[ADB] فشل الاتصال المباشر بـ {tcp_serial}: {err_txt}")
                        last_err = err_txt
        time.sleep(1.5)
    raise RuntimeError(f"تعذر الاتصال بالمحاكي {serial}" + (f" ({last_err})" if last_err else ""))


# ==========================================
# الجهاز المرن: يعيد الاتصال تلقائياً ويعيد تنفيذ الأمر لو ADB وقع في النص
# ==========================================
class ResilientDevice:
    _RETRY_METHODS = {
        "click", "double_click", "long_click", "swipe", "press", "shell", "send_keys", "clear_text",
        "dump_hierarchy", "app_current", "app_start", "app_stop", "screenshot", "window_size",
        "screen_on", "set_input_ime",
    }

    def __init__(self, serial: str, inner):
        object.__setattr__(self, "serial", serial)
        object.__setattr__(self, "emu_key", emu_key_for_serial(serial))
        object.__setattr__(self, "_inner", inner)

    def _reconnect(self):
        with _cache_lock:
            _cache.pop(self.serial, None)
        inner = _connect_with_fallback(self.serial, timeout=60)
        object.__setattr__(self, "_inner", inner)
        with _cache_lock:
            _cache[self.serial] = self
        log.info(f"[ADB] تمت إعادة الاتصال بـ {self.serial} ✓")

    def _with_retry(self, fn_name, *args, **kwargs):
        last = None
        for attempt in range(3):
            check_cancel()
            try:
                return getattr(self._inner, fn_name)(*args, **kwargs)
            except (JobCancelled, JobTimeout):
                raise
            except u2exc.UiObjectNotFoundError:
                raise
            except TRANSIENT_DEVICE_ERRORS as e:
                last = e
                log.warning(f"[ADB] انقطاع أثناء {fn_name} على {self.serial} ({type(e).__name__}) - إعادة اتصال {attempt + 1}/2...")
                if attempt >= 2:
                    break
                time.sleep(1.0 + attempt)
                try:
                    self._reconnect()
                except Exception as re_err:
                    last = re_err
        if self.emu_key:
            state.set_health(self.emu_key, False, "adb_disconnected")
        raise RuntimeError(f"انقطع الاتصال بالمحاكي {self.serial}: {last}")

    @property
    def info(self):
        try:
            return self._inner.info
        except TRANSIENT_DEVICE_ERRORS:
            self._reconnect()
            return self._inner.info

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name in self._RETRY_METHODS and callable(attr):
            return lambda *a, **kw: self._with_retry(name, *a, **kw)
        return attr

    def __call__(self, **kwargs):
        return self._inner(**kwargs)


def get_device(serial_or_key: str, timeout: int = 120) -> ResilientDevice:
    serial = config.EMUS[serial_or_key]["serial"] if serial_or_key in config.EMUS else serial_or_key
    key = emu_key_for_serial(serial)
    lock = _connect_locks.get(key) or threading.Lock()
    with lock:
        with _cache_lock:
            cached = _cache.get(serial)
        if cached is not None:
            try:
                info = cached._inner.info
                if info.get("screenOn") is False:
                    try:
                        cached._inner.screen_on()
                    except Exception:
                        pass
                if info.get("screenOn") is not None:
                    return cached
            except Exception:
                with _cache_lock:
                    _cache.pop(serial, None)
        inner = _connect_with_fallback(serial, timeout)
        dev = ResilientDevice(serial, inner)
        with _cache_lock:
            _cache[serial] = dev
        if key:
            h = state.snapshot()["health"].get(key, {})
            if not h.get("ok", True) and h.get("reason") == "adb_disconnected":
                state.set_health(key, True, "")
        return dev


def drop_device(serial_or_key: str):
    serial = config.EMUS[serial_or_key]["serial"] if serial_or_key in config.EMUS else serial_or_key
    with _cache_lock:
        _cache.pop(serial, None)


# ==========================================
# انتظار وقراءة الشاشة
# ==========================================
def smart_sleep(base_seconds: float, mult: float = 1.0):
    sleep(max(0.1, base_seconds * mult))


def safe_dump(dev, retries: int = 2, delay: float = 0.35) -> str:
    for attempt in range(retries + 1):
        check_cancel()
        try:
            xml_str = dev.dump_hierarchy()
            if xml_str:
                return xml_str
        except (JobCancelled, JobTimeout):
            raise
        except Exception as e:
            if attempt >= retries:
                log.warning(f"تعذر قراءة واجهة المحاكي بعد {retries + 1} محاولات: {e}")
                return ""
            sleep(delay)
    return ""


def is_offline_screen(xml_str: str) -> bool:
    if not xml_str:
        return False
    norm = normalize_text(xml_str)
    return any(normalize_text(k) in norm for k in config.OFFLINE_KEYWORDS)


def screen_error(xml_str: str) -> Optional[str]:
    """رسالة خطأ حقيقية (بيانات خاطئة) - وليس انقطاع شبكة"""
    err = extract_screen_error(xml_str, config.ERROR_BANNER_KEYWORDS)
    if err and is_offline_screen(err):
        return None
    return err


def click_text(dev, xml_str: str, targets, min_y: int = 0, max_y: int = 1920, skip_edits: bool = True) -> bool:
    pt = find_text_center(xml_str, targets, min_y=min_y, max_y=max_y, skip_edits=skip_edits)
    if pt is None:
        return False
    dev.click(pt[0], pt[1])
    return True


def wait_network_recovery(dev, max_wait: float = None) -> bool:
    """لو التطبيق أظهر رسالة انقطاع: انتظار عودة الإنترنت مع ضغط إعادة المحاولة (تصاعدياً)"""
    max_wait = max_wait or config.NETWORK_WAIT_MAX
    start = time.time()
    delay = 2.0
    warned = False
    while time.time() - start < max_wait:
        xml_str = safe_dump(dev, retries=1)
        if not is_offline_screen(xml_str):
            if warned:
                log.info("[🌐] عاد الاتصال - استكمال التنفيذ ✓")
            return True
        if not warned:
            log.warning("[🌐] التطبيق يُظهر انقطاع اتصال - في انتظار عودة الإنترنت...")
            warned = True
        if host_internet_ok():
            click_text(dev, xml_str, config.RETRY_BUTTON_LABELS)
        sleep(delay)
        delay = min(delay * 1.5, 15.0)
    return False


def wait_for_network_loading(dev, max_wait: float = 12.0) -> bool:
    """انتظار اختفاء مؤشر التحميل + معالجة رسائل انقطاع الإنترنت بدل الفشل الفوري"""
    start_t = time.time()
    sleep(0.25)
    extended = False
    while time.time() - start_t < max_wait:
        xml_str = safe_dump(dev, retries=1)
        if xml_str:
            if is_offline_screen(xml_str):
                wait_network_recovery(dev)
                start_t = time.time()  # بعد عودة النت نعطي مهلة تحميل كاملة جديدة
                continue
            if not any(m in xml_str for m in config.LOADING_MARKERS):
                return True
        # شبكة ضعيفة: لو التحميل طوّل نمد المهلة مرة واحدة بدلاً من الفشل
        if not extended and time.time() - start_t > max_wait * 0.85:
            extended = True
            max_wait *= 1.8
            log.info("[🌐] التحميل بطيء (شبكة ضعيفة) - تمديد مهلة الانتظار...")
        sleep(0.6)
    return False


def get_sorted_edits(dev):
    try:
        edits = dev(className="android.widget.EditText")
        count = len(edits)
        items = []
        for i in range(count):
            el = edits[i]
            try:
                b = el.info.get("bounds", {})
                items.append((b.get("top", i * 100), b.get("left", 0), el))
            except Exception:
                items.append((i * 100, 0, el))
        items.sort(key=lambda it: (it[0], it[1]))
        return [it[2] for it in items]
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        return []


def wait_edits(dev, min_count: int, timeout: float = 7.0, interval: float = 0.25):
    end = time.time() + timeout
    while True:
        edits = get_sorted_edits(dev)
        if len(edits) >= min_count:
            return edits
        if time.time() >= end:
            return None
        sleep(interval)


def edit_count(dev) -> int:
    try:
        return len(dev(className="android.widget.EditText"))
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        return 0


def safe_set_text(dev, el, value: str, mult: float = 1.0, is_password: bool = False):
    """كتابة نص مع التحقق، والاحتياط بـ send_keys لو set_text فشل في Compose"""
    text_val = str(value)
    wrote = False
    try:
        el.set_text(text_val)
        wrote = True
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        wrote = False
    if wrote and not is_password and text_val:
        try:
            smart_sleep(0.12, mult)
            if (el.get_text() or "").strip() == "":
                wrote = False
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            pass
    if not wrote:
        try:
            b = el.info.get("bounds", {})
            cx = (b.get("left", 100) + b.get("right", 980)) // 2
            cy = (b.get("top", 300) + b.get("bottom", 400)) // 2
            dev.click(cx, cy)
            smart_sleep(0.2, mult)
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            pass
        dev.send_keys(text_val, clear=True)


def hide_keyboard(dev, mult: float = 1.0):
    dev.shell("input keyevent 111")
    smart_sleep(0.35, mult)


def wait_app_foreground(dev, package: str, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if dev.app_current().get("package") == package:
                return True
        except (JobCancelled, JobTimeout):
            raise
        except Exception:
            pass
        sleep(0.5)
    return False


def launch_nusuk_app(dev, emu_key: str) -> bool:
    idx = config.EMUS[emu_key]["index"]
    try:
        subprocess.run(
            [config.LDCONSOLE, "runapp", "--index", idx, "--packagename", config.PACKAGE_NAME],
            timeout=25, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        log.warning(f"تعذر تشغيل التطبيق عبر ldconsole ({e}) - محاولة app_start مباشرة...")
        try:
            dev.app_start(config.PACKAGE_NAME)
        except Exception:
            pass
    if wait_app_foreground(dev, config.PACKAGE_NAME, 5.0):
        return True
    try:
        dev.app_start(config.PACKAGE_NAME)
        if wait_app_foreground(dev, config.PACKAGE_NAME, 4.0):
            return True
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        pass
    try:
        icon = dev(text="Nusuk")
        if not icon.exists:
            icon = dev(text="نسك")
        if icon.exists:
            icon.click()
        else:
            dev.click(694, 280)
    except (JobCancelled, JobTimeout):
        raise
    except Exception:
        pass
    return wait_app_foreground(dev, config.PACKAGE_NAME, 6.0)


def emulator_internet_ok(dev) -> Optional[bool]:
    try:
        out = dev.shell("ping -c 1 -W 2 8.8.8.8 >/dev/null 2>&1 && echo OK || echo FAIL", timeout=6)
        text = getattr(out, "output", out)
        return "OK" in str(text)
    except Exception:
        return None


# ==========================================
# لقطات الفشل
# ==========================================
def save_failure_artifacts(dev, tag: str) -> Optional[str]:
    if dev is None:
        return None
    try:
        safe_tag = re.sub(r"[^A-Za-z0-9_\-]", "_", tag)[:60]
        fname = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_tag}"
        base = os.path.join(config.SHOTS_DIR, fname)
        inner = getattr(dev, "_inner", dev)
        inner.screenshot(base + ".png")
        try:
            with open(base + ".xml", "w", encoding="utf-8") as f:
                f.write(inner.dump_hierarchy())
        except Exception:
            pass
        files = sorted((os.path.join(config.SHOTS_DIR, n) for n in os.listdir(config.SHOTS_DIR)), key=os.path.getmtime)
        for old in files[: -config.MAX_SHOT_FILES]:
            try:
                os.remove(old)
            except Exception:
                pass
        return f"/fail_shots/{fname}.png"
    except Exception as e:
        log.warning(f"تعذر حفظ لقطة الفشل: {e}")
        return None


def screenshot_bytes(emu_key: str, quality: int = 60) -> bytes:
    """لقطة حية سريعة للواجهة (JPEG) بدون التأثير على التنفيذ الجاري"""
    import io

    dev = get_device(emu_key, timeout=6)
    img = dev._inner.screenshot(format="pillow")
    img = img.convert("RGB")
    w, h = img.size
    if w > 540:
        img = img.resize((540, int(h * 540 / w)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


# ==========================================
# إعادة تشغيل المحاكي وتدوير المعرّفات (منقولة كما هي من النسخة السابقة)
# ==========================================
def restart_and_randomize_ldplayer(emu_key: str, after_boot=None) -> bool:
    emu = config.EMUS[emu_key]
    log.info(f"[*] تغيير البصمة وإعادة التشغيل لـ {emu['label']} (Index: {emu['index']})...")
    drop_device(emu_key)
    ldconsole = config.refresh_ldplayer_paths()
    if not os.path.isfile(ldconsole):
        log.error(f"[X] لم يتم العثور على ldconsole.exe في ({ldconsole}) - حدد LDPLAYER_PATH في .env")
        state.set_health(emu_key, False, "ldconsole_not_found")
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run(
            [ldconsole, "modify", "--index", emu["index"], "--androidid", "auto", "--mac", "auto", "--imei", "auto"],
            check=True, timeout=30, creationflags=flags,
        )
        subprocess.run([ldconsole, "reboot", "--index", emu["index"]], check=True, timeout=45, creationflags=flags)
        log.info(f"[*] في انتظار إقلاع {emu['label']}...")
        sleep(15)
        dev = get_device(emu_key, timeout=180)
        sleep(5)
        launch_nusuk_app(dev, emu_key)
        sleep(8)
        wait_for_network_loading(dev, max_wait=10.0)
        if after_boot:
            after_boot(dev)
        state.set_health(emu_key, True, "")
        log.info(f"[✓] {emu['label']} جاهز والتطبيق مفتوح")
        return True
    except (JobCancelled, JobTimeout):
        raise
    except Exception as e:
        log.error(f"[X] خطأ أثناء إعادة تشغيل {emu['label']}: {e}")
        state.set_health(emu_key, False, "restart_failed")
        return False
