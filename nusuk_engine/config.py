"""الإعدادات العامة: المسارات، المحاكيات، والثوابت. كل قيمة يمكن تغييرها من ملف .env"""
import os
import re
from typing import Optional

try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
except ImportError:  # pragma: no cover
    pass


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# ==========================================
# المسارات
# ==========================================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.getenv("NUSUK_DATA_DIR", os.path.join(BASE_DIR, "data"))
LOG_DIR = os.path.join(DATA_DIR, "logs")
SHOTS_DIR = os.path.join(DATA_DIR, "fail_shots")
STATIC_DIR = os.path.join(BASE_DIR, "static")
DB_FILE = os.path.join(DATA_DIR, "nusuk.db")
STATE_FILE = os.path.join(DATA_DIR, "engine_state.json")
LEGACY_STATE_FILE = os.path.join(BASE_DIR, "nusuk_state.json")
LOG_FILE = os.path.join(LOG_DIR, "nusuk_engine.log")
for _d in (DATA_DIR, LOG_DIR, SHOTS_DIR):
    os.makedirs(_d, exist_ok=True)

MAX_SHOT_FILES = _env_int("NUSUK_MAX_SHOT_FILES", 200)


# ==========================================
# LDPlayer
# ==========================================
def find_console_exe(folder: str) -> Optional[str]:
    if not folder:
        return None
    folder = folder.strip().strip('"')
    for exe_name in ("ldconsole.exe", "dnconsole.exe"):
        candidate = os.path.join(folder, exe_name)
        if os.path.isfile(candidate):
            return candidate
    return None


def discover_ldplayer_dir() -> str:
    """اكتشاف مسار LDPlayer: متغير البيئة ثم الريجستري ثم PATH ثم الأقراص"""
    env_dir = os.getenv("LDPLAYER_PATH", "").strip().strip('"')
    if env_dir and find_console_exe(env_dir):
        return env_dir

    if os.name == "nt":
        try:
            import winreg

            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for sub in (
                    r"Software\XuanZhi\LDPlayer9",
                    r"Software\XuanZhi\LDPlayer64",
                    r"Software\XuanZhi\LDPlayer",
                    r"Software\LDPlayer\LDPlayer9",
                    r"Software\WOW6432Node\XuanZhi\LDPlayer9",
                    r"Software\WOW6432Node\XuanZhi\LDPlayer",
                ):
                    try:
                        with winreg.OpenKey(root, sub) as k:
                            install_dir, _ = winreg.QueryValueEx(k, "InstallDir")
                            if install_dir and find_console_exe(str(install_dir)):
                                return str(install_dir).rstrip("\\/")
                    except OSError:
                        continue
        except Exception:
            pass

    import shutil

    for exe_name in ("ldconsole.exe", "dnconsole.exe"):
        found = shutil.which(exe_name)
        if found and os.path.isfile(found):
            return os.path.dirname(os.path.abspath(found))

    rel_dirs = (
        r"LDPlayer\LDPlayer9", r"LDPlayer9", r"LDPlayer\LDPlayer4.0", r"LDPlayer\LDPlayer64",
        r"LDPlayer", r"XuanZhi\LDPlayer9", r"XuanZhi\LDPlayer", r"Program Files\LDPlayer\LDPlayer9",
        r"Program Files\LDPlayer9", r"Program Files (x86)\LDPlayer\LDPlayer9",
    )
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = f"{letter}:\\"
        if not os.path.exists(drive):
            continue
        for rel in rel_dirs:
            cand = os.path.join(drive, rel)
            if find_console_exe(cand):
                return cand
    return env_dir or r"C:\LDPlayer\LDPlayer9"


LDPLAYER_PATH = discover_ldplayer_dir()
LDCONSOLE = find_console_exe(LDPLAYER_PATH) or os.path.join(LDPLAYER_PATH, "ldconsole.exe")
ADB_EXE = os.path.join(LDPLAYER_PATH, "adb.exe")

# توحيد نسخة adb بين uiautomator2 و LDPlayer لمنع قتل سيرفر ADB على 5037
if os.path.isfile(ADB_EXE) and not os.getenv("ADBUTILS_ADB_PATH"):
    os.environ["ADBUTILS_ADB_PATH"] = ADB_EXE


def refresh_ldplayer_paths():
    global LDPLAYER_PATH, LDCONSOLE, ADB_EXE
    if not os.path.isfile(LDCONSOLE):
        LDPLAYER_PATH = discover_ldplayer_dir()
        LDCONSOLE = find_console_exe(LDPLAYER_PATH) or os.path.join(LDPLAYER_PATH, "ldconsole.exe")
        ADB_EXE = os.path.join(LDPLAYER_PATH, "adb.exe")
    return LDCONSOLE


# ==========================================
# المحاكيات والتطبيق
# ==========================================
PACKAGE_NAME = os.getenv("NUSUK_PACKAGE", "com.moh.nusukapp")

EMUS = {
    "emu1": {
        "serial": os.getenv("EMU1_SERIAL", "emulator-5596"),
        "index": os.getenv("EMU1_INDEX", "21"),
        "label": "المحاكي الأول (الرئيسي)",
        "short": "الرئيسي",
    },
    "emu2": {
        "serial": os.getenv("EMU2_SERIAL", "emulator-5594"),
        "index": os.getenv("EMU2_INDEX", "20"),
        "label": "المحاكي الثاني (المرافق)",
        "short": "المرافق",
    },
}

FINGERPRINT_EVERY = _env_int("NUSUK_FINGERPRINT_EVERY", 5)
MAX_COMPANIONS = _env_int("NUSUK_MAX_COMPANIONS", 3)
DEFAULT_PASSWORD = os.getenv("NUSUK_DEFAULT_PASSWORD", "")
DEFAULT_NATIONALITY = os.getenv("NUSUK_DEFAULT_NATIONALITY", "مصر")
LOCK_WAIT = _env_float("NUSUK_LOCK_WAIT", 0)

# ==========================================
# السيرفر
# ==========================================
HOST = os.getenv("NUSUK_HOST", "127.0.0.1")
PORT = _env_int("NUSUK_PORT", 8000)
_raw_origins = os.getenv("NUSUK_ALLOWED_ORIGINS", "").strip()
ALLOWED_ORIGINS = ["*"] if _raw_origins == "*" else [o.strip() for o in _raw_origins.split(",") if o.strip()]

# ==========================================
# المرونة (الشبكة / OTP / إعادة المحاولة)
# ==========================================
OTP_TIMEOUT = _env_int("NUSUK_OTP_TIMEOUT", 90)              # أقصى انتظار لكود OTP بالثواني
OTP_RESEND_AFTER = _env_int("NUSUK_OTP_RESEND_AFTER", 45)    # بعدها نضغط "إعادة إرسال الرمز"
OTP_POLL_INTERVAL = _env_float("NUSUK_OTP_POLL", 2.0)
OTP_STRICT_RECIPIENT = _env_bool("NUSUK_OTP_STRICT_RECIPIENT", True)
IMAP_HOST = os.getenv("NUSUK_IMAP_HOST", "imap.gmail.com")
NETWORK_WAIT_MAX = _env_int("NUSUK_NETWORK_WAIT_MAX", 600)   # أقصى انتظار لعودة الإنترنت قبل إيقاف التشغيل مؤقتاً
JOB_TIMEOUT = _env_int("NUSUK_JOB_TIMEOUT", 480)             # أقصى زمن لمعتمر واحد
DEFAULT_RETRIES = _env_int("NUSUK_RETRIES", 1)               # إعادة محاولة تلقائية للأخطاء العابرة
PAUSE_AFTER_FAILS = _env_int("NUSUK_PAUSE_AFTER_FAILS", 3)   # إيقاف مؤقت بعد أخطاء متتالية

# ==========================================
# علامات الشاشات
# ==========================================
WELCOME_MARKERS = [
    "هل أنت مستعد", "تسجيل الدخول أو إنشاء حساب", "متابعة كضيف", "Continue as",
    "ready to start", "Login or Sign up", "Log in or Sign up",
]
LOGIN_MARKERS = [
    "هل أنت مستعد", "تسجيل الدخول أو إنشاء حساب", "تسجيل الدخول للمتابعة", "أنشئ حسابًا جديدًا",
    "أنشئ حسابك", "Create", "Sign up", "Register", "تسجيل الدخول", "Login", "Log in",
]
CREATE_MARKERS = ["أنشئ حسابًا جديدًا", "أنشئ حسابك", "Create", "Sign up", "Register"]
ALREADY_KEYS = [
    "مسجل مسبق", "مسجّل مسبق", "مسجل باسم حساب", "مسجّل باسم حساب",
    "سجل الخروج واستعد حسابك", "سجّل الخروج واستعد حسابك", "استعد حسابك",
    "رقم الهوية مسجل", "رقم الهوية مسجّل", "مرتبط بحساب آخر",
    "مسجل بالفعل", "موجود مسبق", "مسجلة مسبق", "لديك حساب",
    "already registered", "already exists", "account already",
]
SUCCESS_KEYS = ["exploring", "استكشاف", "استكشف", "تابع واستكشف", "نجاح", "تم التحقق", "تم انشاء", "تم استعاده"]
ERROR_BANNER_KEYWORDS = [
    "غير صحيح", "غير صحيحه", "غير صالح", "غير صالحه", "بيانات غير",
    "لا يوجد حساب", "لم يتم العثور", "غير مطابق", "تاشيره غير", "تاشيره منتهيه",
    "منتهي الصلاحيه", "منتهيه الصلاحيه", "البريد الالكتروني مستخدم",
    "الرمز غير صحيح", "كود غير صحيح", "انتهت صلاحيه الرمز",
    "حدث خطا", "تعذر", "حاول مره اخري", "حاول لاحقا", "تم تجاوز الحد",
    "invalid", "incorrect", "not found", "expired", "already in use",
    "wrong code", "something went wrong", "try again", "too many attempts",
]
# رسائل انقطاع الشبكة داخل التطبيق: لا نعتبرها فشلاً نهائياً، بل ننتظر ونعيد المحاولة
OFFLINE_KEYWORDS = [
    "لا يوجد اتصال", "لا يوجد انترنت", "تحقق من اتصالك", "تحقق من الاتصال", "انقطع الاتصال",
    "اتصال بالانترنت", "الاتصال بالشبكه", "خطا في الشبكه", "انتهت مهله",
    "no internet", "no connection", "check your connection", "network error",
    "connection lost", "you are offline", "timed out", "timeout",
]
RETRY_BUTTON_LABELS = ("إعادة المحاولة", "اعادة المحاولة", "حاول مرة أخرى", "حاول مره اخري", "Retry", "Try again")
LOADING_MARKERS = ("ProgressBar", "جاري التحميل", "يرجى الانتظار", "Loading", "Please wait")

EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
