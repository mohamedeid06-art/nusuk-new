"""حالة المحرك المحفوظة: المجموعة النشطة على المحاكيات، عدادات البصمة، وسلامة المحاكيات"""
import copy
import json
import os
import threading
import time

from . import config
from .events import bus, log

_lock = threading.RLock()


def _default_group() -> dict:
    return {
        "leader_active": False,
        "leader_name": None,
        "leader_id": None,
        "leader_email": None,
        "leader_gender": None,
        "batch_id": None,
        "group_db_id": None,
        "companions": [],
        "opened_at": None,
    }


def _default_state() -> dict:
    return {
        "counters": {"emu1": 0, "emu2": 0},
        "group": _default_group(),
        "health": {k: {"ok": True, "reason": "", "at": None} for k in config.EMUS},
        "speed_multiplier": 1.0,
    }


def _load() -> dict:
    st = _default_state()
    path = config.STATE_FILE if os.path.isfile(config.STATE_FILE) else config.LEGACY_STATE_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        for k in st["counters"]:
            st["counters"][k] = int((saved.get("counters") or {}).get(k, 0))
        g = saved.get("group") or {}
        for k in st["group"]:
            if k in g:
                st["group"][k] = g[k]
        for k in st["health"]:
            h = (saved.get("health") or {}).get(k)
            if isinstance(h, dict):
                st["health"][k] = {"ok": bool(h.get("ok", True)), "reason": str(h.get("reason", "")), "at": h.get("at")}
        if "speed_multiplier" in saved:
            st["speed_multiplier"] = float(saved["speed_multiplier"])
        log.info("تم تحميل حالة المحرك من %s", path)
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("تعذر قراءة ملف الحالة (%s) - البدء بحالة جديدة", e)
    return st


STATE = _load()


def save():
    with _lock:
        tmp = config.STATE_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(STATE, f, ensure_ascii=False, indent=2)
            for attempt in range(5):
                try:
                    os.replace(tmp, config.STATE_FILE)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.08)
        except Exception as e:
            log.error("فشل حفظ الحالة: %s", e)
    bus.publish("engine", snapshot())


def snapshot() -> dict:
    with _lock:
        return copy.deepcopy(STATE)


def group() -> dict:
    with _lock:
        return copy.deepcopy(STATE["group"])


def leader_active() -> bool:
    with _lock:
        return bool(STATE["group"]["leader_active"])


def reset_group():
    with _lock:
        STATE["group"] = _default_group()
    save()


def open_group(leader_name: str, leader_id: str, leader_email: str, gender=None, batch_id=None, group_db_id=None):
    with _lock:
        STATE["group"] = {
            "leader_active": True,
            "leader_name": leader_name,
            "leader_id": leader_id,
            "leader_email": leader_email,
            "leader_gender": gender,
            "batch_id": batch_id,
            "group_db_id": group_db_id,
            "companions": [],
            "opened_at": time.time(),
        }
    save()


def update_group(**fields):
    with _lock:
        STATE["group"].update(fields)
    save()


def add_companion(name: str, nid: str) -> int:
    with _lock:
        comps = STATE["group"]["companions"]
        if not any(c.get("id") == nid for c in comps):
            comps.append({"name": name, "id": nid})
        n = len(comps)
    save()
    return n


def set_health(emu_key: str, ok: bool, reason: str = ""):
    with _lock:
        STATE["health"][emu_key] = {"ok": ok, "reason": reason, "at": time.time()}
    save()


def get_speed() -> float:
    with _lock:
        return float(STATE.get("speed_multiplier", 1.0))


def set_speed(mult: float) -> float:
    mult = max(0.8, min(3.0, float(mult)))
    with _lock:
        STATE["speed_multiplier"] = mult
    save()
    return mult


def bump_counter_value(emu_key: str) -> int:
    with _lock:
        STATE["counters"][emu_key] += 1
        n = STATE["counters"][emu_key]
    save()
    return n


def reset_counter(emu_key: str):
    with _lock:
        STATE["counters"][emu_key] = 0
    save()
