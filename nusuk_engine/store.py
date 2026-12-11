"""
قاعدة بيانات محلية (SQLite) لكل شيء: الأفواج، المعتمرين، المجموعات، سجل النشاط، أكواد OTP المستخدمة والإعدادات.
البيانات محفوظة في السيرفر نفسه، فقفل المتصفح أو تحديث الصفحة لا يضيّع أي تقدم.
"""
import json
import sqlite3
import threading
import time
from typing import Iterable, List, Optional

from . import config
from .events import bus

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS mail_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT, email TEXT UNIQUE NOT NULL, app_password TEXT NOT NULL,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    mail_account_id INTEGER REFERENCES mail_accounts(id) ON DELETE SET NULL,
    nationality TEXT,
    notes TEXT,
    position INTEGER DEFAULT 0,
    archived INTEGER DEFAULT 0,
    created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS pilgrims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    position INTEGER DEFAULT 0,
    name TEXT, gender TEXT DEFAULT 'male', gender_manual INTEGER DEFAULT 0,
    passport TEXT, visa TEXT, email TEXT, nationality TEXT,
    raw_json TEXT,
    force_role TEXT,
    status TEXT DEFAULT 'pending',
    message TEXT, reason TEXT,
    eligible INTEGER,
    details_json TEXT,
    role TEXT,
    nusuk_id TEXT, extracted_name TEXT,
    group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
    companion_slot INTEGER,
    used_email TEXT,
    screenshot TEXT,
    attempts INTEGER DEFAULT 0,
    duration REAL,
    completed_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS ix_pilgrims_batch ON pilgrims(batch_id, position);
CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER REFERENCES batches(id) ON DELETE CASCADE,
    gender TEXT,
    leader_pilgrim_id INTEGER REFERENCES pilgrims(id) ON DELETE SET NULL,
    leader_name TEXT, leader_nusuk_id TEXT, leader_email TEXT,
    status TEXT DEFAULT 'open',
    opened_at REAL, closed_at REAL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL, level TEXT, kind TEXT,
    batch_id INTEGER, pilgrim_id INTEGER,
    message TEXT
);
CREATE INDEX IF NOT EXISTS ix_activity_ts ON activity(ts);
CREATE TABLE IF NOT EXISTS otp_used (key TEXT PRIMARY KEY, ts REAL);
"""

PILGRIM_FIELDS = {
    "batch_id", "position", "name", "gender", "gender_manual", "passport", "visa", "email", "nationality",
    "raw_json", "force_role", "status", "message", "reason", "eligible", "details_json", "role", "nusuk_id",
    "extracted_name", "group_id", "companion_slot", "used_email", "screenshot", "attempts", "duration",
    "completed_at", "updated_at", "issues_json", "error_code", "error_cat",
}

MIGRATIONS = [
    "ALTER TABLE pilgrims ADD COLUMN issues_json TEXT",
    "ALTER TABLE pilgrims ADD COLUMN error_code TEXT",
    "ALTER TABLE pilgrims ADD COLUMN error_cat TEXT",
]


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        with _lock:
            if _conn is None:
                c = sqlite3.connect(config.DB_FILE, check_same_thread=False, timeout=30)
                c.row_factory = sqlite3.Row
                c.executescript(SCHEMA)
                for m in MIGRATIONS:
                    try:
                        c.execute(m)
                    except sqlite3.OperationalError:
                        pass  # العمود موجود بالفعل
                c.commit()
                _conn = c
    return _conn


def q(sql: str, params: Iterable = ()) -> List[sqlite3.Row]:
    with _lock:
        cur = conn().execute(sql, tuple(params))
        return cur.fetchall()


def x(sql: str, params: Iterable = ()) -> int:
    with _lock:
        c = conn()
        cur = c.execute(sql, tuple(params))
        c.commit()
        return cur.lastrowid


def xmany(sql: str, rows: List[tuple]):
    with _lock:
        c = conn()
        c.executemany(sql, rows)
        c.commit()


# ==========================================
# الإعدادات
# ==========================================
def setting_get(key: str, default: str = None) -> Optional[str]:
    rows = q("SELECT value FROM settings WHERE key=?", (key,))
    return rows[0]["value"] if rows else default


def setting_set(key: str, value):
    x("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def settings_all() -> dict:
    return {r["key"]: r["value"] for r in q("SELECT key, value FROM settings")}


def default_password() -> str:
    return setting_get("default_password") or config.DEFAULT_PASSWORD


# ==========================================
# OTP المستخدمة
# ==========================================
def otp_is_used(key: str) -> bool:
    return bool(q("SELECT 1 FROM otp_used WHERE key=?", (key,)))


def otp_mark_used(key: str):
    x("INSERT OR IGNORE INTO otp_used(key, ts) VALUES(?, ?)", (key, time.time()))


def otp_cleanup(days: int = 7):
    x("DELETE FROM otp_used WHERE ts < ?", (time.time() - days * 86400,))


def known_pilgrim_emails() -> List[str]:
    return [r["email"] for r in q("SELECT DISTINCT email FROM pilgrims WHERE email LIKE '%@%'")]


# ==========================================
# حسابات البريد (إيميل المكتب + App Password)
# ==========================================
def mail_accounts(include_secret: bool = False) -> List[dict]:
    out = []
    for r in q("SELECT * FROM mail_accounts ORDER BY id"):
        d = dict(r)
        if not include_secret:
            d["has_password"] = bool(d.pop("app_password", ""))
        out.append(d)
    return out


def mail_account(acc_id: int) -> Optional[dict]:
    rows = q("SELECT * FROM mail_accounts WHERE id=?", (acc_id,))
    return dict(rows[0]) if rows else None


def mail_account_save(email_addr: str, app_password: str = None, label: str = None) -> int:
    email_addr = email_addr.strip()
    rows = q("SELECT id, app_password FROM mail_accounts WHERE lower(email)=lower(?)", (email_addr,))
    if rows:
        acc_id = rows[0]["id"]
        pw = app_password.replace(" ", "") if app_password else rows[0]["app_password"]
        x("UPDATE mail_accounts SET app_password=?, label=COALESCE(?, label) WHERE id=?", (pw, label, acc_id))
        return acc_id
    if not app_password:
        raise ValueError("كلمة مرور التطبيقات مطلوبة لإيميل جديد")
    return x(
        "INSERT INTO mail_accounts(label, email, app_password, created_at) VALUES(?,?,?,?)",
        (label or email_addr, email_addr, app_password.replace(" ", ""), time.time()),
    )


def mail_account_delete(acc_id: int):
    x("DELETE FROM mail_accounts WHERE id=?", (acc_id,))


# ==========================================
# الأفواج
# ==========================================
def _batch_row(r) -> dict:
    d = dict(r)
    acc = mail_account(d["mail_account_id"]) if d.get("mail_account_id") else None
    d["mail_email"] = acc["email"] if acc else None
    counts = {row["status"]: row["n"] for row in q("SELECT status, COUNT(*) n FROM pilgrims WHERE batch_id=? GROUP BY status", (d["id"],))}
    d["counts"] = counts
    d["total"] = sum(counts.values())
    return d


def batches(include_archived: bool = False) -> List[dict]:
    sql = "SELECT * FROM batches" + ("" if include_archived else " WHERE archived=0") + " ORDER BY position, id"
    return [_batch_row(r) for r in q(sql)]


def batch(batch_id: int) -> Optional[dict]:
    rows = q("SELECT * FROM batches WHERE id=?", (batch_id,))
    return _batch_row(rows[0]) if rows else None


def batch_create(name: str, mail_account_id: int = None, nationality: str = None) -> int:
    pos = (q("SELECT COALESCE(MAX(position), 0) + 1 p FROM batches")[0]["p"])
    now = time.time()
    bid = x(
        "INSERT INTO batches(name, mail_account_id, nationality, position, created_at, updated_at) VALUES(?,?,?,?,?,?)",
        (name, mail_account_id, nationality or config.DEFAULT_NATIONALITY, pos, now, now),
    )
    bus.publish("batches", {"action": "created", "id": bid})
    return bid


def batch_update(batch_id: int, **fields):
    allowed = {k: v for k, v in fields.items() if k in ("name", "mail_account_id", "nationality", "notes", "position", "archived")}
    if not allowed:
        return
    allowed["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in allowed)
    x(f"UPDATE batches SET {cols} WHERE id=?", (*allowed.values(), batch_id))
    bus.publish("batches", {"action": "updated", "id": batch_id})


def batch_delete(batch_id: int):
    x("DELETE FROM batches WHERE id=?", (batch_id,))
    bus.publish("batches", {"action": "deleted", "id": batch_id})


def batch_credentials(batch_id: int) -> Optional[dict]:
    b = q("SELECT mail_account_id FROM batches WHERE id=?", (batch_id,))
    if not b or not b[0]["mail_account_id"]:
        return None
    return mail_account(b[0]["mail_account_id"])


# ==========================================
# المعتمرين
# ==========================================
def pilgrim_to_dict(r) -> dict:
    d = dict(r)
    for k in ("raw_json", "details_json", "issues_json"):
        v = d.pop(k, None)
        try:
            d[k.replace("_json", "")] = json.loads(v) if v else None
        except Exception:
            d[k.replace("_json", "")] = None
    if d.get("eligible") is not None:
        d["eligible"] = bool(d["eligible"])
    return d


def pilgrims(batch_id: int) -> List[dict]:
    return [pilgrim_to_dict(r) for r in q("SELECT * FROM pilgrims WHERE batch_id=? ORDER BY position, id", (batch_id,))]


def pilgrim(pid: int) -> Optional[dict]:
    rows = q("SELECT * FROM pilgrims WHERE id=?", (pid,))
    return pilgrim_to_dict(rows[0]) if rows else None


def pilgrims_by_ids(ids: List[int]) -> List[dict]:
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = q(f"SELECT * FROM pilgrims WHERE id IN ({marks})", ids)
    by_id = {r["id"]: pilgrim_to_dict(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def pilgrims_add(batch_id: int, items: List[dict]) -> int:
    start = q("SELECT COALESCE(MAX(position), 0) p FROM pilgrims WHERE batch_id=?", (batch_id,))[0]["p"]
    now = time.time()
    rows = []
    for i, it in enumerate(items, 1):
        rows.append((
            batch_id, start + i, it.get("name") or "", it.get("gender") or "male", int(bool(it.get("gender_manual"))),
            (it.get("passport") or "").strip(), (it.get("visa") or "").strip(), (it.get("email") or "").strip(),
            it.get("nationality") or None,
            json.dumps(it.get("raw") or {}, ensure_ascii=False, default=str),
            it.get("force_role") or None, it.get("status") or "pending", it.get("message") or "في الانتظار",
            it.get("nusuk_id") or None, now,
            json.dumps(it["issues"], ensure_ascii=False) if it.get("issues") else None,
        ))
    xmany(
        "INSERT INTO pilgrims(batch_id, position, name, gender, gender_manual, passport, visa, email, nationality, raw_json,"
        " force_role, status, message, nusuk_id, updated_at, issues_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    bus.publish("pilgrims", {"batch_id": batch_id, "action": "added", "count": len(rows)})
    return len(rows)


def pilgrim_update(pid: int, publish: bool = True, **fields) -> Optional[dict]:
    data = {}
    for k, v in fields.items():
        if k in ("raw", "details", "issues"):
            data[k + "_json"] = json.dumps(v, ensure_ascii=False, default=str) if v is not None else None
        elif k == "eligible":
            data[k] = None if v is None else int(bool(v))
        elif k in PILGRIM_FIELDS:
            data[k] = v
    if not data:
        return pilgrim(pid)
    data["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in data)
    x(f"UPDATE pilgrims SET {cols} WHERE id=?", (*data.values(), pid))
    p = pilgrim(pid)
    if publish and p:
        bus.publish("pilgrim", p)
    return p


def pilgrims_bulk_update(ids: List[int], **fields):
    for pid in ids:
        pilgrim_update(pid, publish=False, **fields)
    if ids:
        p = pilgrim(ids[0])
        bus.publish("pilgrims", {"batch_id": p["batch_id"] if p else None, "action": "bulk"})


def pilgrims_delete(ids: List[int]):
    if not ids:
        return
    p = pilgrim(ids[0])
    marks = ",".join("?" * len(ids))
    x(f"DELETE FROM pilgrims WHERE id IN ({marks})", ids)
    bus.publish("pilgrims", {"batch_id": p["batch_id"] if p else None, "action": "deleted"})


def pilgrims_reset(ids: List[int]):
    """إرجاع معتمرين لحالة الانتظار (مع مسح نتائجهم السابقة)"""
    for pid in ids:
        pilgrim_update(
            pid, publish=False, status="pending", message="في الانتظار", reason=None, eligible=None, details=None,
            role=None, group_id=None, companion_slot=None, screenshot=None, attempts=0, completed_at=None, duration=None,
            error_code=None, error_cat=None,
        )
    if ids:
        p = pilgrim(ids[0])
        bus.publish("pilgrims", {"batch_id": p["batch_id"] if p else None, "action": "reset"})


def pilgrim_find_by_nusuk_id(nusuk_id: str) -> Optional[dict]:
    rows = q("SELECT * FROM pilgrims WHERE nusuk_id=? ORDER BY completed_at DESC LIMIT 1", (nusuk_id,))
    return pilgrim_to_dict(rows[0]) if rows else None


# ==========================================
# المجموعات
# ==========================================
def group_create(batch_id, gender, leader_pilgrim_id, leader_name, leader_nusuk_id, leader_email) -> int:
    gid = x(
        "INSERT INTO groups(batch_id, gender, leader_pilgrim_id, leader_name, leader_nusuk_id, leader_email, status, opened_at)"
        " VALUES(?,?,?,?,?,?, 'open', ?)",
        (batch_id, gender, leader_pilgrim_id, leader_name, leader_nusuk_id, leader_email, time.time()),
    )
    bus.publish("groups", {"action": "created", "id": gid, "batch_id": batch_id})
    return gid


def group_close(group_id: int):
    if not group_id:
        return
    x("UPDATE groups SET status='closed', closed_at=? WHERE id=? AND status='open'", (time.time(), group_id))
    bus.publish("groups", {"action": "closed", "id": group_id})


def close_all_open_groups():
    x("UPDATE groups SET status='closed', closed_at=? WHERE status='open'", (time.time(),))
    bus.publish("groups", {"action": "closed_all"})


def groups(batch_id: int = None) -> List[dict]:
    if batch_id:
        rows = q("SELECT * FROM groups WHERE batch_id=? ORDER BY opened_at", (batch_id,))
    else:
        rows = q("SELECT * FROM groups ORDER BY opened_at")
    out = []
    for r in rows:
        g = dict(r)
        g["members"] = [
            pilgrim_to_dict(m)
            for m in q("SELECT * FROM pilgrims WHERE group_id=? ORDER BY CASE role WHEN 'leader' THEN 0 ELSE 1 END, companion_slot, completed_at", (g["id"],))
        ]
        out.append(g)
    return out


def group(group_id: int) -> Optional[dict]:
    rows = q("SELECT * FROM groups WHERE id=?", (group_id,))
    return dict(rows[0]) if rows else None


def _group_companions(group_id: int) -> List[dict]:
    return [dict(r) for r in q(
        "SELECT id, companion_slot FROM pilgrims WHERE group_id=? AND role='companion' ORDER BY companion_slot, completed_at, id",
        (group_id,),
    )]


def _renumber(group_id: int):
    for i, m in enumerate(_group_companions(group_id), 1):
        if m["companion_slot"] != i:
            x("UPDATE pilgrims SET companion_slot=? WHERE id=?", (i, m["id"]))


def group_move_companion(pilgrim_id: int, direction: str) -> bool:
    """تحريك مرافق لأعلى/لأسفل داخل كارت المجموعة (ترتيب العرض والطباعة فقط)"""
    p = q("SELECT group_id FROM pilgrims WHERE id=? AND role='companion'", (pilgrim_id,))
    if not p or not p[0]["group_id"]:
        return False
    gid = p[0]["group_id"]
    _renumber(gid)
    comps = _group_companions(gid)
    idx = next((i for i, m in enumerate(comps) if m["id"] == pilgrim_id), None)
    j = idx - 1 if direction == "up" else idx + 1
    if idx is None or j < 0 or j >= len(comps):
        return False
    a, b = comps[idx], comps[j]
    x("UPDATE pilgrims SET companion_slot=? WHERE id=?", (b["companion_slot"], a["id"]))
    x("UPDATE pilgrims SET companion_slot=? WHERE id=?", (a["companion_slot"], b["id"]))
    bus.publish("groups", {"action": "reordered", "id": gid})
    return True


def group_transfer_companion(pilgrim_id: int, target_group_id: int, max_companions: int) -> str:
    """نقل مرافق لكارت مجموعة أخرى - يرجع رسالة خطأ أو '' عند النجاح"""
    p = q("SELECT group_id FROM pilgrims WHERE id=? AND role='companion'", (pilgrim_id,))
    if not p:
        return "المعتمر ليس مرافقاً في مجموعة"
    src = p[0]["group_id"]
    if src == target_group_id:
        return "المعتمر في نفس المجموعة بالفعل"
    if not group(target_group_id):
        return "المجموعة غير موجودة"
    if len(_group_companions(target_group_id)) >= max_companions:
        return "المجموعة المستهدفة مكتملة"
    x("UPDATE pilgrims SET group_id=?, companion_slot=? WHERE id=?", (target_group_id, 999, pilgrim_id))
    _renumber(target_group_id)
    if src:
        _renumber(src)
    bus.publish("groups", {"action": "transferred", "id": target_group_id})
    return ""


def groups_fix_order(batch_id: int) -> int:
    """إعادة ترقيم المرافقين 1..n في كل مجموعات الفوج بدون فراغات"""
    n = 0
    for g in q("SELECT id FROM groups WHERE batch_id=?", (batch_id,)):
        _renumber(g["id"])
        n += 1
    bus.publish("groups", {"action": "fixed", "batch_id": batch_id})
    return n


# ==========================================
# سجل النشاط
# ==========================================
def activity_add(message: str, level: str = "info", kind: str = "info", batch_id: int = None, pilgrim_id: int = None):
    aid = x(
        "INSERT INTO activity(ts, level, kind, batch_id, pilgrim_id, message) VALUES(?,?,?,?,?,?)",
        (time.time(), level, kind, batch_id, pilgrim_id, message),
    )
    bus.publish("activity", {"id": aid, "ts": time.time(), "level": level, "kind": kind, "batch_id": batch_id, "pilgrim_id": pilgrim_id, "message": message})


def activity_list(limit: int = 300, batch_id: int = None) -> List[dict]:
    if batch_id:
        rows = q("SELECT * FROM activity WHERE batch_id=? ORDER BY id DESC LIMIT ?", (batch_id, limit))
    else:
        rows = q("SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def activity_clear():
    x("DELETE FROM activity")


def stats() -> dict:
    rows = q("SELECT status, COUNT(*) n FROM pilgrims p JOIN batches b ON b.id=p.batch_id WHERE b.archived=0 GROUP BY status")
    counts = {r["status"]: r["n"] for r in rows}
    today0 = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    done_today = q("SELECT COUNT(*) n FROM pilgrims WHERE status='completed' AND completed_at>=?", (today0,))[0]["n"]
    avg = q("SELECT AVG(duration) a FROM (SELECT duration FROM pilgrims WHERE status='completed' AND duration>0 ORDER BY completed_at DESC LIMIT 20)")[0]["a"]
    return {"counts": counts, "total": sum(counts.values()), "done_today": done_today, "avg_duration": round(avg or 0, 1)}
