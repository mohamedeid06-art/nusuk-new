"""السجلات + ناقل الأحداث الحي (SSE) + سياق المهمة الحالية (الإلغاء والمهلة)"""
import itertools
import json
import logging
import queue
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from typing import Optional

from . import config


# ==========================================
# ناقل الأحداث (Pub/Sub) للواجهة
# ==========================================
class EventBus:
    def __init__(self, history: int = 600):
        self._subs = set()
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self.history = deque(maxlen=history)

    def subscribe(self) -> "queue.Queue":
        q: "queue.Queue" = queue.Queue(maxsize=2000)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subs.discard(q)

    def publish(self, kind: str, data: dict, keep: bool = False):
        evt = {"id": next(self._seq), "kind": kind, "ts": time.time(), "data": data}
        if keep:
            self.history.append(evt)
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(evt)
            except queue.Full:
                pass  # مشترك بطيء: نتجاهل بدلاً من تعطيل المحرك


bus = EventBus()


# ==========================================
# سياق المهمة الحالية (لكل Thread)
# ==========================================
class JobCancelled(Exception):
    """إلغاء فوري من المستخدم"""


class JobTimeout(Exception):
    """تجاوز المهلة القصوى للمعتمر الواحد"""


class _Ctx(threading.local):
    def __init__(self):
        self.cancel_event: Optional[threading.Event] = None
        self.deadline: Optional[float] = None
        self.pilgrim_id: Optional[int] = None
        self.step: str = ""


ctx = _Ctx()


def check_cancel():
    """تُستدعى داخل كل انتظار: ترمي استثناء لو المستخدم ألغى أو تجاوزنا المهلة"""
    ev = ctx.cancel_event
    if ev is not None and ev.is_set():
        raise JobCancelled("تم الإلغاء بواسطة المستخدم")
    if ctx.deadline is not None and time.time() > ctx.deadline:
        raise JobTimeout("تجاوز المعتمر المهلة القصوى للتنفيذ")


def sleep(seconds: float):
    """انتظار قابل للإلغاء (بدلاً من time.sleep داخل مسارات الأتمتة)"""
    end = time.time() + max(0.0, seconds)
    while True:
        check_cancel()
        left = end - time.time()
        if left <= 0:
            return
        ev = ctx.cancel_event
        if ev is not None:
            if ev.wait(min(left, 0.25)):
                check_cancel()
        else:
            time.sleep(min(left, 0.25))


STEP_TRAIL: deque = deque(maxlen=40)  # خطوات المعتمر الحالي (لاسترجاعها بعد تحديث الصفحة)


def set_step(step: str):
    ctx.step = step
    if STEP_TRAIL and STEP_TRAIL[-1].get("pilgrim_id") != ctx.pilgrim_id:
        STEP_TRAIL.clear()
    item = {"pilgrim_id": ctx.pilgrim_id, "step": step, "at": time.time()}
    STEP_TRAIL.append(item)
    bus.publish("step", item)


# ==========================================
# Logging
# ==========================================
class _BusHandler(logging.Handler):
    def emit(self, record: logging.LogRecord):
        try:
            bus.publish(
                "log",
                {
                    "level": record.levelname.lower(),
                    "msg": record.getMessage(),
                    "pilgrim_id": getattr(ctx, "pilgrim_id", None),
                    "time": time.strftime("%H:%M:%S", time.localtime(record.created)),
                },
                keep=True,
            )
        except Exception:
            pass


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("nusuk")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(config.LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(ch)
    logger.addHandler(_BusHandler())
    logger.propagate = False
    return logger


log = setup_logging()


def to_json(evt: dict) -> str:
    return json.dumps(evt, ensure_ascii=False, default=str)
