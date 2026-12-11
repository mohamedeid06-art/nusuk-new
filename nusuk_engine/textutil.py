"""أدوات تطبيع النصوص العربية وقراءة شجرة الواجهة (XML) بدون أي اعتماد على الجهاز"""
import re
import xml.etree.ElementTree as ET
from typing import Iterator, List, Optional, Tuple

ARABIC_DIACRITICS_RE = re.compile(r"[ً-ٰٟ]")
_AR_DIGITS_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def strip_arabic_diacritics(text: str) -> str:
    return ARABIC_DIACRITICS_RE.sub("", text or "")


def normalize_arabic_digits(text: str) -> str:
    return (text or "").translate(_AR_DIGITS_TRANS)


def normalize_text(text: str) -> str:
    s = strip_arabic_diacritics(normalize_arabic_digits(text))
    return (
        s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
        .replace("ة", "ه").replace("ى", "ي")
        .strip().lower()
    )


def norm_key(s) -> str:
    return str(s).strip().replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").lower()


def extract_field(p: dict, keys) -> str:
    """قراءة قيمة من صف إكسيل/قاموس بأي اسم عمود مكافئ"""
    wanted = {norm_key(k) for k in keys}
    for k, v in (p or {}).items():
        if norm_key(k) in wanted and v is not None and str(v).strip():
            return str(v).strip()
    return ""


def parse_bounds(b: str) -> Optional[Tuple[int, int, int, int]]:
    m = BOUNDS_RE.match(b or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def parse_xml(xml_str: str):
    if not xml_str:
        return None
    try:
        return ET.fromstring(xml_str.encode("utf-8"))
    except Exception:
        return None


def iter_nodes(xml_str: str) -> Iterator:
    root = parse_xml(xml_str)
    if root is None:
        return iter(())
    return root.iter()


def contains_any(xml_or_text: str, keys) -> bool:
    norm = normalize_text(xml_or_text or "")
    return any(normalize_text(k) in norm for k in keys)


def visible_text_without_inputs(xml_str: str, min_y: int = 0, max_y: int = 1920) -> str:
    root = parse_xml(xml_str)
    if root is None:
        return (xml_str or "").lower()
    parts: List[str] = []
    for node in root.iter():
        if node.attrib.get("class") == "android.widget.EditText":
            continue
        if min_y > 0 or max_y < 1920:
            b = parse_bounds(node.attrib.get("bounds"))
            if not b:
                continue
            cy = (b[1] + b[3]) // 2
            if not (min_y <= cy <= max_y):
                continue
        t = node.attrib.get("text") or ""
        d = node.attrib.get("content-desc") or ""
        if t:
            parts.append(t)
        if d:
            parts.append(d)
    return " ".join(parts).lower()


def find_text_center(xml_str: str, targets, min_y: int = 0, max_y: int = 1920, skip_edits: bool = True) -> Optional[Tuple[int, int]]:
    """إيجاد مركز أول عنصر يطابق أحد النصوص (تطابق تام بالأولوية ثم احتواء جزئي بأقصر نص)"""
    root = parse_xml(xml_str)
    if root is None:
        return None
    lowered = [normalize_text(t) for t in targets if t]
    candidates = []
    for node in root.iter():
        if skip_edits and node.attrib.get("class") == "android.widget.EditText":
            continue
        if node.attrib.get("enabled") == "false" or node.attrib.get("visible-to-user") == "false":
            continue
        t = normalize_text(node.attrib.get("text") or "")
        d = normalize_text(node.attrib.get("content-desc") or "")
        if not t and not d:
            continue
        b = parse_bounds(node.attrib.get("bounds"))
        if not b:
            continue
        cy = (b[1] + b[3]) // 2
        if min_y <= cy <= max_y:
            candidates.append((t, d, (b[0] + b[2]) // 2, cy))
    for lt in lowered:
        for t, d, cx, cy in candidates:
            if t == lt or d == lt:
                return cx, cy
    for lt in lowered:
        hits = []
        for t, d, cx, cy in candidates:
            if lt in t or lt in d:
                hits.append((len(t) if lt in t else len(d), cx, cy))
        if hits:
            hits.sort(key=lambda h: h[0])
            return hits[0][1], hits[0][2]
    return None


def extract_screen_error(xml_str: str, keywords) -> Optional[str]:
    """استخراج نص رسالة خطأ ظاهرة (مع تجاهل خانات الإدخال وجملة المساعدة)"""
    root = parse_xml(xml_str)
    if root is None:
        return None
    for node in root.iter():
        if node.attrib.get("class") == "android.widget.EditText":
            continue
        raw_t = (node.attrib.get("text") or "").strip()
        if not raw_t or len(raw_t) < 4:
            continue
        norm_t = normalize_text(raw_t)
        if "لديك مشكله" in norm_t or "having trouble" in norm_t:
            continue
        if any(k in norm_t for k in keywords):
            return raw_t
    return None


def mask(value: str, keep: int = 3) -> str:
    """إخفاء جزء من البيانات الحساسة في السجلات"""
    v = str(value or "")
    if len(v) <= keep * 2:
        return v[:1] + "***" if v else ""
    return v[:keep] + "***" + v[-keep:]


def mask_email(email: str) -> str:
    e = str(email or "")
    if "@" not in e:
        return mask(e)
    user, dom = e.split("@", 1)
    return (user[:2] + "***" if len(user) > 2 else user[:1] + "***") + "@" + dom
