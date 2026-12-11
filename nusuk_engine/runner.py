"""
منفّذ الطابور على السيرفر:
- الطابور يعمل داخل السيرفر نفسه، فقفل المتصفح أو انقطاع الواي فاي عن اللوحة لا يوقف التشغيل
- ترتيب تلقائي: النساء ثم الرجال داخل كل فوج، وإغلاق المجموعة عند تغيير الجنس أو الفوج
- إعادة محاولة تلقائية للأخطاء العابرة، وإيقاف مؤقت تلقائي عند تكرار الفشل أو سقوط الإنترنت
- إيقاف بعد المعتمر الحالي، أو إلغاء فوري آمن
"""
import itertools
import threading
import time
import traceback
from contextlib import contextmanager
from typing import List, Optional

from . import config, errors_kb, state, store, validate
from .device import get_device, host_internet_ok, save_failure_artifacts
from .errors import DataError, FlowError, MailAuthError
from .events import JobCancelled, JobTimeout, bus, ctx, log, sleep
from .flows import Task, close_leader_group, run_recovery, run_register
from .screens import force_clean_login_state, is_add_friend_dialog_open
from .textutil import extract_field, mask_email

# قفل واحد لكل العمليات على المحاكيات (الطابور + الأوامر اليدوية + الواجهة القديمة)
ENGINE_LOCK = threading.Lock()


@contextmanager
def engine_lock(wait: float = 0.0):
    got = ENGINE_LOCK.acquire(timeout=wait) if wait > 0 else ENGINE_LOCK.acquire(blocking=False)
    try:
        yield got
    finally:
        if got:
            ENGINE_LOCK.release()


PASSWORD_KEYS = ["password", "الباسورد", "كلمة المرور", "Password", "pass"]
NAT_Y_DEFAULT = 323
_run_ids = itertools.count(1)


class Run:
    def __init__(self, kind: str, pilgrim_ids: List[int], options: dict):
        self.id = next(_run_ids)
        self.kind = kind  # register | recover
        self.ids = list(pilgrim_ids)
        self.options = options
        self.status = "queued"
        self.created_at = time.time()
        self.start_at = float(options.get("start_at") or 0) or None
        self.started_at = None
        self.finished_at = None
        self.done = 0
        self.ok = 0
        self.failed = 0
        self.ineligible = 0
        self.stop_requested = False
        self.note = ""
        self.batch_ids: List[int] = []

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "status": self.status, "total": len(self.ids),
            "done": self.done, "ok": self.ok, "failed": self.failed, "ineligible": self.ineligible,
            "created_at": self.created_at, "started_at": self.started_at, "finished_at": self.finished_at,
            "start_at": self.start_at, "stop_requested": self.stop_requested, "note": self.note,
            "batch_ids": self.batch_ids, "ids": self.ids,
            "options": {k: v for k, v in self.options.items() if k != "start_at"},
        }


class Runner:
    def __init__(self):
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self.runs: List[Run] = []
        self.current: Optional[Run] = None
        self.current_pilgrim: Optional[dict] = None
        self.cancel_event = threading.Event()
        self.paused = False
        self.pause_reason = ""
        self.waiting_network = False
        self.consecutive_fails = 0
        self._thread = threading.Thread(target=self._loop, name="nusuk-runner", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ API
    def enqueue(self, kind: str, pilgrim_ids: List[int], options: dict = None) -> Run:
        options = dict(options or {})
        ordered = self._order(kind, pilgrim_ids, options)
        run = Run(kind, ordered, options)
        run.batch_ids = list(dict.fromkeys(p["batch_id"] for p in store.pilgrims_by_ids(ordered)))
        for pid in ordered:
            p = store.pilgrim(pid)
            if p and p["status"] not in ("processing",):
                store.pilgrim_update(pid, publish=False, status="queued", message="في الطابور")
        with self._lock:
            self.runs.append(run)
        bus.publish("pilgrims", {"action": "queued"})
        store.activity_add(
            f"تمت إضافة {'تسجيل' if kind == 'register' else 'فحص روضة'} {len(ordered)} معتمر للطابور", kind="run",
        )
        self._publish()
        self._wake.set()
        return run

    def stop(self, run_id: int = None, immediate: bool = False):
        with self._lock:
            targets = [r for r in self.runs if run_id is None or r.id == run_id]
            for r in targets:
                r.stop_requested = True
                if r is not self.current and r.status == "queued":
                    r.status = "cancelled"
                    self._release_queued(r)
            if immediate and self.current and (run_id is None or self.current.id == run_id):
                self.cancel_event.set()
        if immediate:
            log.warning("⛔ طلب إلغاء فوري للتشغيل الحالي...")
        else:
            log.info("⏸ سيتم الإيقاف بعد انتهاء المعتمر الحالي")
        self.paused = False
        self._wake.set()
        self._publish()

    def pause(self, reason: str = "إيقاف مؤقت يدوي"):
        self.paused = True
        self.pause_reason = reason
        self._publish()

    def resume(self):
        self.paused = False
        self.pause_reason = ""
        self.consecutive_fails = 0
        self._wake.set()
        self._publish()

    def clear_finished(self):
        with self._lock:
            self.runs = [r for r in self.runs if r.status in ("queued", "running", "waiting")]
        self._publish()

    def busy(self) -> bool:
        return self.current is not None

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "busy": self.current is not None or ENGINE_LOCK.locked(),
                "paused": self.paused,
                "pause_reason": self.pause_reason,
                "waiting_network": self.waiting_network,
                "current_run": self.current.to_dict() if self.current else None,
                "current_pilgrim": self.current_pilgrim,
                "runs": [r.to_dict() for r in self.runs[-20:]],
                "consecutive_fails": self.consecutive_fails,
            }

    # ------------------------------------------------------------ internals
    def _publish(self):
        bus.publish("runner", self.snapshot())

    def _release_queued(self, run: Run):
        for pid in run.ids:
            p = store.pilgrim(pid)
            if p and p["status"] == "queued":
                store.pilgrim_update(pid, publish=False, status="pending", message="في الانتظار")
        bus.publish("pilgrims", {"action": "released"})

    @staticmethod
    def _order(kind: str, ids: List[int], options: dict) -> List[int]:
        items = store.pilgrims_by_ids(list(dict.fromkeys(ids)))
        if kind != "register" or not options.get("gender_order", True):
            return [p["id"] for p in items]
        batch_order = {b["id"]: b["position"] for b in store.batches(include_archived=True)}
        women_first = options.get("women_first", True)

        def key(p):
            g = 0 if (p.get("gender") == "female") == women_first else 1
            return (batch_order.get(p["batch_id"], 0), p["batch_id"], g, p.get("position") or 0, p["id"])

        return [p["id"] for p in sorted(items, key=key)]

    def _loop(self):
        while True:
            self._wake.wait(1.0)
            self._wake.clear()
            run = None
            with self._lock:
                for r in self.runs:
                    if r.status in ("queued", "waiting"):
                        run = r
                        break
            if run is None:
                continue
            if run.start_at and time.time() < run.start_at:
                if run.status != "waiting":
                    run.status = "waiting"
                    self._publish()
                continue
            try:
                self._execute(run)
            except Exception as e:
                log.error(f"خطأ غير متوقع في المنفّذ: {e}\n{traceback.format_exc()}")
                run.status = "failed"
                run.note = str(e)
            finally:
                with self._lock:
                    self.current = None
                    self.current_pilgrim = None
                self._publish()

    def _wait_while_paused(self, run: Run) -> bool:
        while self.paused and not run.stop_requested:
            time.sleep(0.5)
        return not run.stop_requested

    def _wait_network(self, run: Run) -> bool:
        if host_internet_ok():
            return True
        self.waiting_network = True
        self._publish()
        log.warning("[🌐] الإنترنت مقطوع - الطابور في انتظار عودة الاتصال...")
        store.activity_add("الإنترنت مقطوع - الطابور متوقف مؤقتاً لحين عودة الاتصال", level="warning", kind="network")
        start = time.time()
        delay = 3.0
        try:
            while not run.stop_requested:
                time.sleep(delay)
                if host_internet_ok():
                    log.info("[🌐] عاد الإنترنت - استكمال الطابور ✓")
                    store.activity_add("عاد الإنترنت - تم استكمال الطابور", kind="network")
                    time.sleep(2)
                    return True
                delay = min(delay * 1.4, 20)
                if time.time() - start > config.NETWORK_WAIT_MAX:
                    self.pause("الإنترنت مقطوع لفترة طويلة")
                    return self._wait_while_paused(run) and self._wait_network(run)
            return False
        finally:
            self.waiting_network = False
            self._publish()

    def _execute(self, run: Run):
        with self._lock:
            self.current = run
        run.status = "running"
        run.started_at = time.time()
        self.cancel_event.clear()
        self.consecutive_fails = 0
        self._publish()
        log.info(f"▶ بدء تشغيل #{run.id} ({'تسجيل' if run.kind == 'register' else 'فحص روضة'}) لعدد {len(run.ids)} معتمر")

        last_batch = None
        for pid in run.ids:
            if run.stop_requested:
                break
            if not self._wait_while_paused(run):
                break
            p = store.pilgrim(pid)
            if p is None:
                continue
            allowed = ("queued", "pending", "error") if run.kind == "register" else ("queued", "pending", "error", "ineligible", "completed")
            if p["status"] not in allowed:
                continue  # تم تنفيذه من مكان آخر أو أُلغي
            if run.kind == "register" and validate.blocking(p) and not run.options.get("force"):
                store.pilgrim_update(pid, status="pending", message="اتخطى: فيه مشكلة في البيانات لازم تتصلح الأول")
                continue
            # إغلاق المجموعة عند الانتقال لفوج آخر
            if run.kind == "register" and last_batch is not None and p["batch_id"] != last_batch and run.options.get("close_between_batches", True):
                self._close_group_if_active("انتقال لفوج جديد")
            last_batch = p["batch_id"]

            if not self._wait_network(run):
                break
            outcome = self._process(run, p)
            run.done += 1
            if outcome == "ok":
                run.ok += 1
                self.consecutive_fails = 0
            elif outcome == "ineligible":
                run.ineligible += 1
                self.consecutive_fails = 0
            elif outcome == "cancelled":
                break
            else:
                run.failed += 1
                self.consecutive_fails += 1
                if config.PAUSE_AFTER_FAILS and self.consecutive_fails >= config.PAUSE_AFTER_FAILS:
                    msg = f"{self.consecutive_fails} أخطاء متتالية - تم الإيقاف المؤقت للتأكد من المحاكيات/الإنترنت"
                    log.error(f"⚠️ {msg}")
                    store.activity_add(msg, level="error", kind="run")
                    self.pause(msg)
            self._publish()

        if run.kind == "register" and run.options.get("close_group_at_end") and not run.stop_requested:
            self._close_group_if_active("انتهاء التشغيل")

        if run.stop_requested:
            run.status = "stopped"
            self._release_queued(run)
        else:
            run.status = "finished"
        run.finished_at = time.time()
        summary = f"انتهى التشغيل #{run.id}: نجاح {run.ok} · غير مؤهل {run.ineligible} · أخطاء {run.failed}"
        log.info(summary)
        store.activity_add(summary, level="success" if run.failed == 0 else "warning", kind="run_end")
        bus.publish("run_end", run.to_dict())

    def _close_group_if_active(self, why: str):
        if not state.leader_active():
            return
        log.info(f"إغلاق المجموعة الحالية ({why})...")
        with engine_lock(wait=600) as got:
            if not got:
                return
            self._run_guarded(lambda: close_leader_group(), timeout=240)

    def _run_guarded(self, fn, timeout: float, pilgrim_id: int = None):
        ctx.cancel_event = self.cancel_event
        ctx.deadline = time.time() + timeout
        ctx.pilgrim_id = pilgrim_id
        try:
            return fn()
        finally:
            ctx.cancel_event = None
            ctx.deadline = None
            ctx.pilgrim_id = None

    # ----------------------------------------------------------- per pilgrim
    def _build_task(self, p: dict, kind: str, run_options: dict) -> Task:
        creds = store.batch_credentials(p["batch_id"])
        if not creds:
            raise DataError("الفوج ليس له إيميل OTP محدد - اختر إيميل المكتب من إعدادات الفوج", code="no_mailbox")
        raw = p.get("raw") or {}
        email_val = (p.get("email") or "").strip() or creds["email"]
        if not config.EMAIL_RE.fullmatch(email_val):
            raise DataError(f"إيميل المعتمر غير صالح: {email_val}", code="invalid_email")
        password = extract_field(raw, PASSWORD_KEYS) or store.default_password()
        if not password:
            raise DataError("لا توجد كلمة مرور لحساب المعتمر - حددها من الإعدادات", code="no_password")
        if not p.get("passport") or not p.get("visa"):
            raise DataError("رقم الجواز أو التأشيرة فارغ", code="missing_ids")
        batch = store.batch(p["batch_id"]) or {}
        nationality = (p.get("nationality") or batch.get("nationality") or config.DEFAULT_NATIONALITY).strip()
        try:
            nat_y = int(store.setting_get("nationality_y", str(NAT_Y_DEFAULT)))
        except ValueError:
            nat_y = NAT_Y_DEFAULT
        return Task(
            email=email_val, password=password, passport=p["passport"].strip(), visa=p["visa"].strip(),
            inbox_email=creds["email"], inbox_pass=creds["app_password"], nationality=nationality, nat_y=nat_y,
            mult=state.get_speed(), pilgrim_id=p["id"], batch_id=p["batch_id"],
            name=p.get("name") or "", gender=p.get("gender") or "male",
        )

    def _decide_role(self, p: dict, run_options: dict) -> Optional[str]:
        """يحدد الدور، ويغلق المجموعة الحالية لو لزم (جنس مختلف / فوج مختلف / رئيسي إجباري)"""
        grp = state.group()
        gender = p.get("gender") or "male"
        if grp["leader_active"]:
            reason = None
            if p.get("force_role") == "leader":
                reason = "المعتمر محدد كرئيسي"
            elif grp.get("leader_gender") and grp["leader_gender"] != gender and run_options.get("gender_order", True):
                reason = "بدء مجموعة " + ("نساء" if gender == "female" else "رجال")
            elif grp.get("batch_id") and grp["batch_id"] != p["batch_id"] and run_options.get("close_between_batches", True):
                reason = "المعتمر من فوج آخر"
            if reason:
                store.pilgrim_update(p["id"], message=f"إغلاق المجموعة السابقة ({reason})...")
                self._run_guarded(lambda: close_leader_group(), timeout=240, pilgrim_id=p["id"])
        grp = state.group()
        return "companion" if grp["leader_active"] else "leader"

    def _process(self, run: Run, p: dict) -> str:
        pid = p["id"]
        name = p.get("name") or p.get("passport")
        t0 = time.time()
        self.current_pilgrim = {"id": pid, "name": name, "batch_id": p["batch_id"], "started_at": t0, "kind": run.kind}
        self._publish()
        store.pilgrim_update(pid, status="processing", message="جاري التنفيذ...", attempts=(p.get("attempts") or 0) + 1)

        retries = int(run.options.get("retries", store.setting_get("retries", str(config.DEFAULT_RETRIES))) or 0)
        last_error = None
        result = None
        with engine_lock(wait=900) as got:
            if not got:
                store.pilgrim_update(pid, status="error", message="المحاكيات مشغولة بعملية أخرى")
                return "error"
            for attempt in range(retries + 1):
                if run.stop_requested and attempt > 0:
                    break
                task = None
                try:
                    task = self._build_task(p, run.kind, run.options)
                    role = self._decide_role(p, run.options)
                    grp = state.group()
                    task.role = role
                    task.emu_key = "emu1" if role == "leader" else "emu2"
                    task.comp_num = len(grp["companions"]) + 1
                    self.current_pilgrim.update(role=role, emu=task.emu_key, comp_num=task.comp_num, attempt=attempt + 1)
                    self._publish()
                    store.pilgrim_update(
                        pid,
                        message=("جاري التسجيل" if run.kind == "register" else "جاري الاسترجاع وفحص الروضة")
                        + f" ({'رئيسي' if role == 'leader' else 'مرافق ' + str(task.comp_num)})"
                        + (f" - محاولة {attempt + 1}" if attempt else ""),
                    )
                    fn = run_register if run.kind == "register" else run_recovery
                    result = self._run_guarded(lambda: fn(task), timeout=config.JOB_TIMEOUT, pilgrim_id=pid)
                    break
                except JobCancelled:
                    self._cleanup_after_error(task, pid, "cancelled")
                    store.pilgrim_update(pid, status="pending", message="تم الإلغاء - في الانتظار")
                    return "cancelled"
                except MailAuthError as e:
                    last_error = e
                    self._cleanup_after_error(task, pid, "mail_auth")
                    self.pause(str(e))
                    break
                except DataError as e:
                    last_error = e
                    self._cleanup_after_error(task, pid, e.code)
                    break
                except (FlowError, JobTimeout, RuntimeError, Exception) as e:
                    last_error = e
                    shot = self._cleanup_after_error(task, pid, getattr(e, "code", type(e).__name__))
                    if shot:
                        store.pilgrim_update(pid, publish=False, screenshot=shot)
                    # لو الرئيسي اتسجل فعلاً قبل الخطأ، نعتبره نجاح ولا نعيد (حتى لا يتحول لمرافق)
                    recovered = self._leader_already_open_for(pid)
                    if recovered:
                        result = recovered
                        break
                    retryable = getattr(e, "retryable", True)
                    if attempt < retries and retryable and not run.stop_requested:
                        log.warning(f"🔁 إعادة المحاولة تلقائياً للمعتمر ({name}) بعد خطأ: {e}")
                        store.pilgrim_update(pid, message=f"إعادة المحاولة بعد خطأ: {e}")
                        sleep_s = 3 + attempt * 4
                        time.sleep(sleep_s)
                        if not host_internet_ok():
                            self._wait_network(run)
                        continue
                    break

        duration = round(time.time() - t0, 1)
        if result is not None:
            return self._apply_result(p, result, duration)
        msg = str(last_error) if last_error else "خطأ غير معروف"
        code = "mail_auth" if isinstance(last_error, MailAuthError) else (getattr(last_error, "code", None) or type(last_error).__name__ if last_error else None)
        cat = errors_kb.classify(msg, code)
        store.pilgrim_update(pid, status="error", message=msg, reason=msg, duration=duration, error_code=code, error_cat=cat["key"])
        store.activity_add(f"فشل: {name} — [{cat['title']}] {msg}", level="error", kind="pilgrim", batch_id=p["batch_id"], pilgrim_id=pid)
        bus.publish("toast", {"level": "error", "text": f"فشل {name}: {cat['title']}"})
        return "error"

    def _leader_already_open_for(self, pid: int) -> Optional[dict]:
        grp = state.group()
        if not grp.get("leader_active") or not grp.get("group_db_id"):
            return None
        g = store.group(grp["group_db_id"])
        if g and g.get("leader_pilgrim_id") == pid:
            log.info("الرئيسي مسجل بالفعل قبل الخطأ - اعتماده بدون إعادة")
            return {
                "success": True, "status": "leader_registered", "role": "leader",
                "leader_name": grp["leader_name"], "leader_id": grp["leader_id"], "group_db_id": grp["group_db_id"],
                "used_email": grp.get("leader_email"), "message": "تم تسجيل الحساب الرئيسي (بعد تجاوز خطأ لاحق)",
            }
        return None

    def _cleanup_after_error(self, task: Optional[Task], pid: int, tag: str) -> Optional[str]:
        """تنظيف المحاكي بعد الفشل (بدون أن يلغيه طلب الإلغاء نفسه)"""
        if task is None:
            return None
        ctx.cancel_event = None
        ctx.deadline = time.time() + 120
        shot = None
        try:
            dev = get_device(task.emu_key, timeout=20)
            shot = save_failure_artifacts(dev, f"{task.emu_key}_{task.role}_{tag}")
            if task.role == "companion":
                try:
                    dev1 = get_device("emu1", timeout=10)
                    if is_add_friend_dialog_open(dev1):
                        dev1.press("back")
                except Exception:
                    pass
            keep_leader = task.emu_key == "emu1" and state.leader_active()
            if not keep_leader:
                force_clean_login_state(dev, task.emu_key)
        except Exception as e:
            log.warning(f"تعذر تنظيف المحاكي بعد الخطأ: {e}")
        finally:
            ctx.deadline = None
        return shot

    def _apply_result(self, p: dict, data: dict, duration: float) -> str:
        pid = p["id"]
        name = p.get("name") or p.get("passport")
        now = time.time()
        common = {"duration": duration, "screenshot": None, "error_code": None, "error_cat": None, "issues": None}
        if data.get("status") == "ineligible_permit" or data.get("eligible") is False:
            det = data.get("details") or {}
            if data.get("unconfirmed") or det.get("unconfirmed"):
                appt = data.get("appointment") or det.get("appointment") or ""
                msg = f"حاجز ولم يؤكد بعد — الموعد: {appt}" if appt and appt != "غير محدد" else (data.get("reason") or "حاجز ولم يؤكد بعد")
            else:
                msg = data.get("reason") or "غير مؤهل لحجز الروضة"
            store.pilgrim_update(
                pid, status="ineligible", eligible=False, reason=data.get("reason"), message=msg, details=det,
                nusuk_id=data.get("nusuk_id"), extracted_name=data.get("pilgrim_name"), role=None, group_id=None,
                completed_at=now, used_email=None, **common,
            )
            store.activity_add(f"غير مؤهل: {name} — {msg}", level="warning", kind="pilgrim", batch_id=p["batch_id"], pilgrim_id=pid)
            bus.publish("toast", {"level": "warning", "text": f"غير مؤهل: {name}"})
            return "ineligible"

        if data.get("success"):
            role = data.get("role")
            fields = dict(
                status="completed", completed_at=now, role=role, eligible=data.get("eligible"),
                reason=data.get("reason"), details=data.get("details"), group_id=data.get("group_db_id"),
                used_email=data.get("used_email"), force_role=None, **common,
            )
            if role == "leader":
                fields.update(
                    nusuk_id=data.get("leader_id"), extracted_name=data.get("leader_name"), companion_slot=0,
                    message=("مؤهل وأصبح رئيسي: " + data["reason"]) if data.get("reason") else "تم التسجيل كرئيسي للمجموعة",
                )
            else:
                fields.update(
                    nusuk_id=data.get("companion_id"), extracted_name=data.get("companion_name"),
                    companion_slot=data.get("companion_slot"),
                    message=(f"مرافق {data.get('companion_slot')} مع {data.get('leader_name') or 'الرئيسي'}"
                             + (f" — {data['reason']}" if data.get("reason") else "")),
                )
            store.pilgrim_update(pid, **fields)
            store.activity_add(
                f"نجاح: {name} ({'رئيسي' if role == 'leader' else 'مرافق ' + str(data.get('companion_slot'))}) — ID {fields['nusuk_id']}",
                level="success", kind="pilgrim", batch_id=p["batch_id"], pilgrim_id=pid,
            )
            bus.publish("toast", {"level": "success", "text": f"تم: {name}"})
            return "ok"

        msg = data.get("error") or data.get("message") or "خطأ أثناء التنفيذ"
        store.pilgrim_update(pid, status="error", message=msg, reason=msg, **common)
        return "error"


runner: Optional[Runner] = None


def get_runner() -> Runner:
    global runner
    if runner is None:
        runner = Runner()
    return runner


def recover_interrupted():
    """بعد إعادة تشغيل السيرفر: أي معتمر كان (قيد التنفيذ/في الطابور) يرجع للانتظار"""
    n = 0
    for r in store.q("SELECT id FROM pilgrims WHERE status IN ('processing', 'queued')"):
        store.pilgrim_update(r["id"], publish=False, status="pending", message="توقف بسبب إعادة تشغيل السيرفر - في الانتظار")
        n += 1
    if n:
        log.warning(f"تمت إعادة {n} معتمر لحالة الانتظار بعد إعادة تشغيل السيرفر")
