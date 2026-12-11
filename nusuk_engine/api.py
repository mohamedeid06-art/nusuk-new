"""واجهة HTTP: لوحة التحكم + API + بث الأحداث الحي (SSE) + توافق مع الواجهة القديمة"""
import asyncio
import html
import os
import subprocess
import sys
import threading
import time
from typing import List, Optional

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, config, state, store
from . import errors_kb, validate
from . import events as events_mod
from .device import (
    get_device, host_internet_ok, is_tcp_port_open, resolve_adb_tcp_port, restart_and_randomize_ldplayer,
    save_failure_artifacts, screenshot_bytes,
)
from .events import bus, ctx, log, to_json
from .flows import Task, close_leader_group, run_recovery, run_register
from .importer import export_batch, export_filename, parse_file
from .otp import test_mailbox
from .runner import engine_lock, get_runner, recover_interrupted
from .screens import describe_screen, force_clean_login_state, pass_welcome_screen_if_needed
from .textutil import extract_field

app = FastAPI(title="Nusuk Ops Engine", version=__version__)
if config.ALLOWED_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=config.ALLOWED_ORIGINS, allow_methods=["*"], allow_headers=["*"])
app.mount("/fail_shots", StaticFiles(directory=config.SHOTS_DIR), name="fail_shots")
os.makedirs(config.STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")

BUSY = {"success": False, "status": "busy", "error": "في عملية أخرى شغالة على المحاكيات حالياً، حاول بعد انتهائها"}


# ==========================================
# مراقب السلامة في الخلفية
# ==========================================
class HealthMonitor:
    def __init__(self):
        self.data = {"host_internet": None, "emulators": {}, "checked_at": None}
        self._lock = threading.Lock()
        self._force = threading.Event()
        threading.Thread(target=self._loop, name="health", daemon=True).start()

    def refresh(self):
        self._force.set()

    def get(self) -> dict:
        with self._lock:
            return dict(self.data)

    def _probe(self, deep: bool) -> dict:
        out = {"host_internet": host_internet_ok(timeout=2.5), "emulators": {}, "checked_at": time.time()}
        st = state.snapshot()
        for key, emu in config.EMUS.items():
            port = resolve_adb_tcp_port(emu["serial"])
            item = {
                "key": key, "label": emu["label"], "short": emu["short"], "serial": emu["serial"], "index": emu["index"],
                "counter": st["counters"].get(key, 0), "fingerprint_every": config.FINGERPRINT_EVERY,
                "healthy": st["health"][key]["ok"], "reason": st["health"][key]["reason"],
                "adb_port_open": is_tcp_port_open("127.0.0.1", port) if port else None,
            }
            if deep:
                try:
                    dev = get_device(key, timeout=6)
                    scr = describe_screen(dev)
                    item.update({"connected": True, "foreground": scr["package"], "screen": scr["screen"],
                                 "nusuk_open": scr["package"] == config.PACKAGE_NAME})
                except Exception as e:
                    item.update({"connected": False, "error": str(e)[:200]})
            else:
                prev = self.data.get("emulators", {}).get(key, {})
                item.update({k: prev.get(k) for k in ("connected", "foreground", "screen", "nusuk_open")})
                if item["adb_port_open"] is False:
                    item["connected"] = False
            out["emulators"][key] = item
        return out

    def _loop(self):
        while True:
            try:
                deep = not get_runner().busy() and not engine_lock_busy()
                data = self._probe(deep)
                with self._lock:
                    self.data = data
                bus.publish("health", data)
            except Exception as e:
                log.debug(f"health probe error: {e}")
            self._force.wait(10)
            self._force.clear()


def engine_lock_busy() -> bool:
    from .runner import ENGINE_LOCK
    return ENGINE_LOCK.locked()


health: Optional[HealthMonitor] = None


@app.on_event("startup")
def _startup():
    global health
    store.conn()
    store.otp_cleanup()
    recover_interrupted()
    errors_kb.reclassify_all()
    get_runner()
    health = HealthMonitor()
    log.info(f"🚀 Nusuk Ops Engine v{__version__} جاهز على http://{config.HOST}:{config.PORT}")


# ==========================================
# الصفحة الرئيسية + الأحداث
# ==========================================
@app.get("/", include_in_schema=False)
def index():
    path = os.path.join(config.STATIC_DIR, "index.html")
    if not os.path.isfile(path):
        return HTMLResponse("<h3>الواجهة غير موجودة (static/index.html)</h3>", status_code=404)
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/api/events")
async def events(request: Request):
    q = bus.subscribe()

    async def gen():
        try:
            yield "retry: 2000\n\n"
            yield f"event: hello\ndata: {to_json({'version': __version__, 'logs': list(bus.history)[-200:]})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.to_thread(q.get, True, 15)
                    yield f"event: {evt['kind']}\ndata: {to_json(evt)}\n\n"
                except Exception:
                    yield ": ping\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _public_settings() -> dict:
    s = store.settings_all()
    return {
        "has_default_password": bool(store.default_password()),
        "retries": int(s.get("retries", config.DEFAULT_RETRIES)),
        "nationality_y": int(s.get("nationality_y", 323)),
        "otp_lenient_fallback": s.get("otp_lenient_fallback", "1") == "1",
        "women_first": s.get("women_first", "1") == "1",
        "close_group_at_end": s.get("close_group_at_end", "0") == "1",
        "default_nationality": s.get("default_nationality", config.DEFAULT_NATIONALITY),
        "speed_multiplier": state.get_speed(),
        "fingerprint_every": config.FINGERPRINT_EVERY,
        "max_companions": config.MAX_COMPANIONS,
        "otp_timeout": config.OTP_TIMEOUT,
        "job_timeout": config.JOB_TIMEOUT,
    }


@app.get("/api/bootstrap")
def bootstrap():
    return {
        "version": __version__,
        "engine": state.snapshot(),
        "runner": get_runner().snapshot(),
        "health": health.get() if health else {},
        "settings": _public_settings(),
        "batches": store.batches(),
        "mail_accounts": store.mail_accounts(),
        "stats": store.stats(),
        "logs": list(bus.history)[-200:],
        "steps": list(events_mod.STEP_TRAIL),
        "error_kb": error_kb(),
    }


# ==========================================
# الإعدادات
# ==========================================
class SettingsIn(BaseModel):
    default_password: Optional[str] = None
    retries: Optional[int] = None
    nationality_y: Optional[int] = None
    otp_lenient_fallback: Optional[bool] = None
    women_first: Optional[bool] = None
    close_group_at_end: Optional[bool] = None
    default_nationality: Optional[str] = None
    speed_multiplier: Optional[float] = None


@app.put("/api/settings")
def update_settings(body: SettingsIn):
    data = body.model_dump(exclude_none=True)
    if "speed_multiplier" in data:
        state.set_speed(data.pop("speed_multiplier"))
    for k, v in data.items():
        if k == "retries":
            v = max(0, min(3, int(v)))
        if isinstance(v, bool):
            v = "1" if v else "0"
        if k == "default_password" and not str(v).strip():
            continue
        store.setting_set(k, v)
    s = _public_settings()
    bus.publish("settings", s)
    return {"success": True, "settings": s}


# ==========================================
# حسابات البريد
# ==========================================
class MailIn(BaseModel):
    email: str
    app_password: Optional[str] = None
    label: Optional[str] = None


@app.get("/api/mail-accounts")
def list_mail():
    return store.mail_accounts()


@app.post("/api/mail-accounts")
def save_mail(body: MailIn):
    if not config.EMAIL_RE.fullmatch(body.email.strip()):
        raise HTTPException(400, "الإيميل غير صالح")
    try:
        acc_id = store.mail_account_save(body.email, body.app_password, body.label)
    except ValueError as e:
        raise HTTPException(400, str(e))
    bus.publish("mail_accounts", store.mail_accounts())
    return {"success": True, "id": acc_id}


@app.delete("/api/mail-accounts/{acc_id}")
def delete_mail(acc_id: int):
    store.mail_account_delete(acc_id)
    bus.publish("mail_accounts", store.mail_accounts())
    return {"success": True}


@app.post("/api/mail-accounts/test")
def test_mail(body: dict = Body(...)):
    if body.get("id"):
        acc = store.mail_account(int(body["id"]))
        if not acc:
            raise HTTPException(404, "الحساب غير موجود")
        return test_mailbox(acc["email"], acc["app_password"])
    return test_mailbox(body.get("email", ""), body.get("app_password", ""))


# ==========================================
# الأفواج والمعتمرين
# ==========================================
class BatchIn(BaseModel):
    name: Optional[str] = None
    mail_account_id: Optional[int] = None
    nationality: Optional[str] = None
    notes: Optional[str] = None
    position: Optional[int] = None
    archived: Optional[bool] = None


@app.get("/api/batches")
def list_batches(archived: bool = False):
    return store.batches(include_archived=archived)


@app.post("/api/batches")
def create_batch(body: BatchIn):
    bid = store.batch_create(body.name or "فوج جديد", body.mail_account_id, body.nationality)
    return store.batch(bid)


@app.patch("/api/batches/{batch_id}")
def patch_batch(batch_id: int, body: BatchIn):
    data = body.model_dump(exclude_unset=True)
    if "archived" in data:
        data["archived"] = int(bool(data["archived"]))
    store.batch_update(batch_id, **data)
    if "mail_account_id" in data:
        validate.validate_batch(batch_id)
    return store.batch(batch_id)


@app.delete("/api/batches/{batch_id}")
def delete_batch(batch_id: int):
    if get_runner().busy():
        cur = get_runner().current_pilgrim or {}
        if cur.get("batch_id") == batch_id:
            raise HTTPException(409, "لا يمكن حذف فوج قيد التشغيل")
    store.batch_delete(batch_id)
    return {"success": True}


@app.get("/api/batches/{batch_id}/pilgrims")
def batch_pilgrims(batch_id: int):
    return store.pilgrims(batch_id)


@app.post("/api/import/parse")
async def import_parse(files: List[UploadFile] = File(...)):
    out = []
    for f in files:
        content = await f.read()
        try:
            items = parse_file(f.filename, content)
            out.append({"filename": f.filename, "name": os.path.splitext(f.filename)[0], "pilgrims": items})
        except Exception as e:
            out.append({"filename": f.filename, "error": f"تعذر قراءة الملف: {e}", "pilgrims": []})
    # فحص كل الملفات مع بعض (التكرار بين ملفين يتكشف برضه)
    _attach_issues(out, batch_id=None)
    return out


def _attach_issues(files: List[dict], batch_id: Optional[int], office_email: str = ""):
    flat = [p for f in files for p in f["pilgrims"]]
    issues = validate.validate_items(flat, batch_id=batch_id, office_email=office_email)
    for p, iss in zip(flat, issues):
        p["issues"] = iss
    for f in files:
        f["summary"] = validate.summarize([p["issues"] for p in f["pilgrims"]])


class ValidateIn(BaseModel):
    files: List[dict]
    batch_id: Optional[int] = None
    mail_account_id: Optional[int] = None


@app.post("/api/import/validate")
def import_validate(body: ValidateIn):
    """إعادة الفحص بعد اختيار الفوج المستهدف أو إيميل المكتب"""
    office = ""
    if body.batch_id:
        office = (store.batch_credentials(body.batch_id) or {}).get("email", "")
    elif body.mail_account_id:
        office = (store.mail_account(body.mail_account_id) or {}).get("email", "")
    files = [{**f, "pilgrims": f.get("pilgrims") or []} for f in body.files]
    _attach_issues(files, batch_id=body.batch_id, office_email=office)
    return files


@app.get("/api/batches/{batch_id}/validate")
def batch_validate(batch_id: int):
    if not store.batch(batch_id):
        raise HTTPException(404, "الفوج غير موجود")
    return validate.validate_batch(batch_id)


class PilgrimIn(BaseModel):
    name: Optional[str] = ""
    gender: Optional[str] = None
    passport: Optional[str] = None
    visa: Optional[str] = None
    email: Optional[str] = None
    nationality: Optional[str] = None
    force_role: Optional[str] = None
    raw: Optional[dict] = None


@app.post("/api/batches/{batch_id}/pilgrims")
def add_pilgrims(batch_id: int, items: List[dict] = Body(...)):
    from .importer import infer_gender

    if not store.batch(batch_id):
        raise HTTPException(404, "الفوج غير موجود")
    clean = []
    existing = {(p["passport"] or "").upper() for p in store.pilgrims(batch_id)}
    dup = 0
    for it in items:
        passport = str(it.get("passport") or "").strip().replace(" ", "")
        visa = str(it.get("visa") or "").strip().replace(" ", "")
        if not passport or not visa:
            continue
        if passport.upper() in existing:
            dup += 1
            continue
        existing.add(passport.upper())
        gender = it.get("gender") if it.get("gender") in ("male", "female") else infer_gender(it.get("raw") or {}, it.get("name"))
        clean.append({**it, "passport": passport, "visa": visa, "gender": gender,
                      "gender_manual": it.get("gender") in ("male", "female") and it.get("gender_manual", False)})
    n = store.pilgrims_add(batch_id, clean)
    summary = validate.validate_batch(batch_id)
    return {"success": True, "added": n, "duplicates": dup, "check": summary}


@app.patch("/api/pilgrims/{pid}")
def patch_pilgrim(pid: int, body: PilgrimIn):
    p = store.pilgrim(pid)
    if not p:
        raise HTTPException(404, "غير موجود")
    if p["status"] == "processing":
        raise HTTPException(409, "المعتمر قيد التنفيذ الآن")
    data = body.model_dump(exclude_unset=True)
    if "gender" in data:
        data["gender_manual"] = 1
    if data.get("force_role") not in (None, "", "leader", "companion"):
        raise HTTPException(400, "force_role غير صحيح")
    if data.get("force_role") == "":
        data["force_role"] = None
    store.pilgrim_update(pid, publish=False, **data)
    validate.validate_batch(p["batch_id"])
    return store.pilgrim(pid)


class BulkIn(BaseModel):
    ids: List[int]
    action: str
    value: Optional[str] = None


@app.post("/api/pilgrims/bulk")
def bulk(body: BulkIn):
    ids = [i for i in body.ids if (store.pilgrim(i) or {}).get("status") != "processing"]
    batches_touched = {(store.pilgrim(i) or {}).get("batch_id") for i in ids} - {None}
    if body.action == "reset":
        store.pilgrims_reset(ids)
    elif body.action == "delete":
        store.pilgrims_delete(ids)
    elif body.action == "gender" and body.value in ("male", "female"):
        store.pilgrims_bulk_update(ids, gender=body.value, gender_manual=1)
    elif body.action == "role":
        store.pilgrims_bulk_update(ids, force_role=body.value if body.value in ("leader", "companion") else None)
    elif body.action == "email":
        store.pilgrims_bulk_update(ids, email=(body.value or "").strip())
    elif body.action == "nationality":
        store.pilgrims_bulk_update(ids, nationality=(body.value or "").strip() or None)
    else:
        raise HTTPException(400, "إجراء غير معروف")
    for b in batches_touched:
        validate.validate_batch(b)
    return {"success": True, "count": len(ids)}


@app.get("/api/batches/{batch_id}/groups")
def batch_groups(batch_id: int):
    return store.groups(batch_id)


@app.get("/api/batches/{batch_id}/export")
def export(batch_id: int):
    b = store.batch(batch_id)
    if not b:
        raise HTTPException(404, "الفوج غير موجود")
    data = export_batch(b, store.pilgrims(batch_id), store.groups(batch_id))
    from urllib.parse import quote

    fname = export_filename(b["name"])
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


class MoveIn(BaseModel):
    direction: Optional[str] = None
    group_id: Optional[int] = None


@app.post("/api/groups/members/{pilgrim_id}/move")
def group_member_move(pilgrim_id: int, body: MoveIn):
    if body.group_id:
        err = store.group_transfer_companion(pilgrim_id, body.group_id, config.MAX_COMPANIONS)
        if err:
            raise HTTPException(400, err)
        p = store.pilgrim(pilgrim_id) or {}
        store.activity_add(f"نقل المرافق {p.get('extracted_name') or p.get('name')} لمجموعة أخرى (في السجل والطباعة فقط)", level="warning", kind="group", batch_id=p.get("batch_id"), pilgrim_id=pilgrim_id)
        return {"success": True}
    if body.direction not in ("up", "down"):
        raise HTTPException(400, "اتجاه غير صالح")
    return {"success": store.group_move_companion(pilgrim_id, body.direction)}


@app.post("/api/batches/{batch_id}/groups/fix-order")
def groups_fix(batch_id: int):
    return {"success": True, "groups": store.groups_fix_order(batch_id)}


@app.get("/api/batches/{batch_id}/print", response_class=HTMLResponse)
def print_cards(batch_id: int):
    b = store.batch(batch_id)
    if not b:
        raise HTTPException(404, "الفوج غير موجود")
    groups = [g for g in store.groups(batch_id) if g.get("members")]
    e = html.escape
    seq = {"female": 0, "male": 0}
    cards = []
    for i, g in enumerate(groups, 1):
        gk = g.get("gender") or "male"
        seq[gk] = seq.get(gk, 0) + 1
        comps = [m for m in g["members"] if m.get("role") == "companion"]
        comp_html = "".join(
            f'<div class="comp"><span class="n">{j}</span><span>{e(m.get("extracted_name") or m.get("name") or "")}</span></div>'
            for j, m in enumerate(comps, 1)
        ) or '<div class="none">لا يوجد مرافقون</div>'
        cards.append(f"""
        <div class="card">
          <div class="head">
            <div class="row"><span class="num">مجموعة #{i} · {'نساء' if gk == 'female' else 'رجال'} ({seq[gk]})</span><span class="cnt">{1 + len(comps)} أفراد</span></div>
            <div class="lbl">الرئيسي · ID: {e(g.get('leader_nusuk_id') or '-')}</div>
            <div class="lead">{e(g.get('leader_name') or '')}</div>
            <div class="mail">{e(g.get('leader_email') or '')}</div>
          </div>
          <div class="body">{comp_html}</div>
        </div>""")
    today = time.strftime("%Y-%m-%d")
    return f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>كروت المجموعات - {e(b['name'])}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}body{{font-family:"Segoe UI",Tahoma,sans-serif;color:#0f172a;padding:24px;background:#f6f7f9;-webkit-print-color-adjust:exact;print-color-adjust:exact}}
.top{{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:3px solid #0f766e;padding-bottom:12px;margin-bottom:20px}}
h1{{font-size:20px}}.sub{{color:#64748b;font-size:13px;margin-top:4px}}
.grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:14px;overflow:hidden;break-inside:avoid}}
.head{{background:#0f3d2e;color:#fff;padding:12px 14px;border-bottom:3px solid #c9a227}}
.row{{display:flex;justify-content:space-between;margin-bottom:6px}}.num{{background:#c9a227;color:#0f172a;font-size:11px;font-weight:700;padding:2px 10px;border-radius:20px}}
.cnt{{font-size:11px;color:#cbd5e1}}.lbl{{font-size:11px;color:#e9d48a}}.lead{{font-size:15px;font-weight:700;margin-top:2px}}.mail{{font-size:11px;color:#cbd5e1;direction:ltr;text-align:right}}
.body{{padding:12px 14px;display:flex;flex-direction:column;gap:6px}}
.comp{{display:flex;gap:8px;align-items:center;background:#f8fafc;border:1px solid #e2e8f0;border-right:4px solid #0f766e;padding:6px 10px;border-radius:8px;font-weight:600;font-size:13px}}
.n{{width:20px;height:20px;border-radius:50%;background:#0f766e;color:#fff;font-size:11px;display:flex;align-items:center;justify-content:center}}
.none{{color:#94a3b8;font-size:12px;text-align:center;padding:8px}}
.bar{{text-align:center;margin-bottom:16px}}.bar button{{background:#0f766e;color:#fff;border:0;padding:10px 26px;border-radius:10px;font-size:15px;cursor:pointer;font-family:inherit}}
@media print{{.bar{{display:none}}body{{background:#fff;padding:0}}@page{{size:A4;margin:10mm}}}}
</style></head><body>
<div class="bar"><button onclick="window.print()">طباعة / حفظ PDF</button></div>
<div class="top"><div><h1>كروت توزيع مجموعات نسك</h1><div class="sub">{e(b['name'])} — {len(groups)} مجموعة</div></div><div class="sub">{today}</div></div>
<div class="grid">{''.join(cards) or '<p>لا توجد مجموعات مسجلة بعد</p>'}</div>
<script>window.onload=()=>setTimeout(()=>window.print(),400)</script></body></html>"""


# ==========================================
# التشغيل (الطابور)
# ==========================================
class RunIn(BaseModel):
    kind: str = "register"
    pilgrim_ids: Optional[List[int]] = None
    batch_ids: Optional[List[int]] = None
    scope: str = "pending"  # pending | failed | all
    gender: Optional[str] = None
    options: dict = {}


@app.post("/api/runs")
def start_run(body: RunIn):
    if body.kind not in ("register", "recover"):
        raise HTTPException(400, "نوع التشغيل غير صحيح")
    ids: List[int] = []
    if body.pilgrim_ids:
        ids = body.pilgrim_ids
    elif body.batch_ids:
        statuses = {"pending": ("pending",), "failed": ("error",), "all": ("pending", "error")}.get(body.scope, ("pending",))
        for bid in body.batch_ids:
            for p in store.pilgrims(bid):
                if p["status"] in statuses and (not body.gender or p.get("gender") == body.gender):
                    ids.append(p["id"])
    if not ids:
        raise HTTPException(400, "لا يوجد معتمرين للتشغيل")
    skipped = []
    if body.kind == "register" and not (body.options or {}).get("force"):
        rows = store.pilgrims_by_ids(ids)
        skipped = [p for p in rows if validate.blocking(p)]
        bad = {p["id"] for p in skipped}
        ids = [i for i in ids if i not in bad]
        if not ids:
            raise HTTPException(400, f"كل المعتمرين المختارين ({len(skipped)}) عندهم مشاكل بيانات لازم تتصلح الأول — شوف فلتر «فيها مشاكل»")
    batches_needed = {p["batch_id"] for p in store.pilgrims_by_ids(ids)}
    missing = [store.batch(b)["name"] for b in batches_needed if not store.batch_credentials(b)]
    if missing:
        raise HTTPException(400, f"حدد إيميل OTP للفوج: {'، '.join(missing)}")
    if not store.default_password() and body.kind == "register":
        raise HTTPException(400, "حدد كلمة مرور الحسابات الافتراضية من الإعدادات أولاً")
    s = _public_settings()
    opts = {"gender_order": True, "women_first": s["women_first"], "close_group_at_end": s["close_group_at_end"],
            "close_between_batches": True, "retries": s["retries"], **(body.options or {})}
    run = get_runner().enqueue(body.kind, ids, opts)
    return {"success": True, "run": run.to_dict(), "skipped": len(skipped)}


# ==========================================
# تصنيف الأخطاء (قواعد يتعلمها البرنامج)
# ==========================================
@app.get("/api/error-kb")
def error_kb():
    return {"categories": errors_kb.categories(), "rules": errors_kb.rules()}


class RuleIn(BaseModel):
    pattern: str
    category: str
    title: Optional[str] = ""
    hint: Optional[str] = ""
    action: Optional[str] = ""


@app.post("/api/error-kb/rules")
def error_rule_add(body: RuleIn):
    try:
        rid = errors_kb.add_rule(body.pattern, body.category, body.title, body.hint, body.action)
    except Exception as e:
        raise HTTPException(400, str(e))
    data = error_kb()
    bus.publish("error_kb", data)
    hits = next((r["hits"] for r in data["rules"] if r["id"] == rid), 0)
    store.activity_add(f"تعلّم سبب خطأ جديد: «{body.pattern}» ← {body.title or body.category} (طابق {hits} خطأ)", kind="error_kb")
    return {"success": True, "id": rid, "hits": hits, **data}


@app.delete("/api/error-kb/rules/{rule_id}")
def error_rule_delete(rule_id: int):
    errors_kb.delete_rule(rule_id)
    data = error_kb()
    bus.publish("error_kb", data)
    return {"success": True, **data}


@app.post("/api/error-kb/preview")
def error_rule_preview(body: dict = Body(...)):
    m = errors_kb.matching_errors(body.get("pattern") or "")
    return {"count": len(m), "items": m[:20]}


@app.get("/api/error-kb/suggest")
def error_rule_suggest(pid: int):
    p = store.pilgrim(pid) or {}
    return {"pattern": errors_kb.suggest_pattern(p.get("message") or ""), "current": errors_kb.classify(p.get("message") or "", p.get("error_code"))}


@app.get("/api/runs")
def list_runs():
    return get_runner().snapshot()


@app.post("/api/runs/stop")
def stop_runs(body: dict = Body(default={})):
    get_runner().stop(run_id=body.get("run_id"), immediate=bool(body.get("immediate")))
    return {"success": True}


@app.post("/api/runs/pause")
def pause_runs():
    get_runner().pause()
    return {"success": True}


@app.post("/api/runs/resume")
def resume_runs():
    get_runner().resume()
    return {"success": True}


@app.post("/api/runs/clear")
def clear_runs():
    get_runner().clear_finished()
    return {"success": True}


# ==========================================
# المحاكيات والمجموعة
# ==========================================
def _manual_op(fn, timeout: float = 300):
    if get_runner().busy():
        return BUSY
    with engine_lock() as got:
        if not got:
            return BUSY
        ctx.deadline = time.time() + timeout
        try:
            return fn()
        except Exception as e:
            log.exception("فشل الأمر اليدوي")
            return {"success": False, "message": str(e)}
        finally:
            ctx.deadline = None
            if health:
                health.refresh()


@app.get("/api/health")
def health_check(refresh: bool = False):
    if refresh and health:
        health.refresh()
    return health.get() if health else {}


@app.get("/api/emulators/{key}/screen")
def emulator_screen(key: str):
    if key not in config.EMUS:
        raise HTTPException(404)
    try:
        return Response(screenshot_bytes(key), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except Exception as e:
        raise HTTPException(503, f"تعذر أخذ لقطة: {e}")


@app.post("/api/emulators/{key}/restart")
def emulator_restart(key: str):
    if key not in config.EMUS:
        raise HTTPException(404)

    def op():
        ok = restart_and_randomize_ldplayer(key, after_boot=pass_welcome_screen_if_needed)
        if ok:
            state.reset_counter(key)
        return {"success": ok, "message": f"تمت إعادة تشغيل {config.EMUS[key]['label']}" if ok else "فشلت إعادة التشغيل"}

    return _manual_op(op, timeout=400)


@app.post("/api/emulators/{key}/clean")
def emulator_clean(key: str):
    if key not in config.EMUS:
        raise HTTPException(404)
    if key == "emu1" and state.leader_active():
        return {"success": False, "message": "الرئيسي عليه مجموعة مفتوحة - أغلق المجموعة أولاً"}

    def op():
        ok = force_clean_login_state(get_device(key), key)
        return {"success": ok, "message": "المحاكي على شاشة الدخول ✓" if ok else "تعذر إرجاع المحاكي لشاشة الدخول"}

    return _manual_op(op)


@app.post("/api/group/close")
def group_close_api():
    if not state.leader_active():
        return {"success": False, "message": "لا توجد مجموعة مفتوحة حالياً"}

    def op():
        ok = close_leader_group()
        return {"success": ok, "message": "تم إغلاق المجموعة وتسجيل خروج الرئيسي" if ok else "تم إغلاق المجموعة لكن المحاكي الأول يحتاج تدخل يدوي"}

    return _manual_op(op)


@app.post("/api/reset-state")
def reset_state_api(reset_counters: bool = False):
    if get_runner().busy():
        return BUSY
    grp = state.group()
    store.group_close(grp.get("group_db_id"))
    state.reset_group()
    for k in config.EMUS:
        state.set_health(k, True, "")
        if reset_counters:
            state.reset_counter(k)
    log.warning(f"تم تصفير حالة المحرك يدوياً (reset_counters={reset_counters})")
    return {"success": True, "message": "تم تصفير المجموعة وحالة السلامة", "counters_reset": reset_counters}


@app.post("/api/set-speed")
def set_speed_api(multiplier: float = 1.0):
    return {"success": True, "speed_multiplier": state.set_speed(multiplier)}


# ==========================================
# السجلات
# ==========================================
@app.get("/api/activity")
def activity(limit: int = 300, batch_id: Optional[int] = None):
    return store.activity_list(limit, batch_id)


@app.delete("/api/activity")
def activity_clear():
    store.activity_clear()
    return {"success": True}


@app.get("/api/logs")
def logs(limit: int = 300):
    return list(bus.history)[-limit:]


# ==========================================
# التحكم في السيرفر
# ==========================================
def _respawn_and_exit(restart: bool):
    time.sleep(0.6)
    if restart:
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen([sys.executable, *sys.argv], cwd=config.BASE_DIR, creationflags=flags)
    os._exit(0)


@app.post("/api/server/restart")
def server_restart():
    if get_runner().busy():
        return BUSY
    threading.Thread(target=_respawn_and_exit, args=(True,), daemon=True).start()
    return {"success": True, "message": "جاري إعادة تشغيل السيرفر..."}


@app.post("/api/server/stop")
def server_stop():
    if get_runner().busy():
        return BUSY
    threading.Thread(target=_respawn_and_exit, args=(False,), daemon=True).start()
    return {"success": True, "message": "تم إيقاف السيرفر"}


# ==========================================
# توافق مع الواجهة القديمة (V6/V7)
# ==========================================
class LegacyRequest(BaseModel):
    client_email: str
    client_pass: str
    pilgrim: dict
    nationality: Optional[str] = None
    nationality_text: Optional[str] = None
    search_text: Optional[str] = None
    nationality_y: Optional[int] = None
    option_y: Optional[int] = None
    choice_y: Optional[int] = None
    force_role: Optional[str] = None
    speed_multiplier: Optional[float] = None


def _legacy_task(req: LegacyRequest):
    p = req.pilgrim or {}
    email_val = extract_field(p, ["email", "البريد الالكتروني", "البريد الإلكتروني", "Email", "الايميل"]) or req.client_email.strip()
    task = Task(
        email=email_val,
        password=extract_field(p, ["password", "الباسورد", "كلمة المرور", "Password", "pass"]) or store.default_password(),
        passport=extract_field(p, ["رقم الجواز", "الجواز", "passport_number", "Passport", "passport", "رقم وثيقة السفر"]),
        visa=extract_field(p, ["رقم الفيزا", "الفيزا", "رقم التاشيره", "رقم التأشيرة", "التاشيره", "التأشيرة", "visa_number", "Visa", "visa"]),
        inbox_email=req.client_email.strip(), inbox_pass=req.client_pass,
        nationality=str(req.nationality or req.nationality_text or req.search_text or p.get("nationality") or config.DEFAULT_NATIONALITY).strip(),
        nat_y=int(req.nationality_y or req.option_y or req.choice_y or 323),
        mult=max(0.8, min(3.0, float(req.speed_multiplier or state.get_speed()))),
    )
    problems = []
    if not config.EMAIL_RE.fullmatch(task.inbox_email):
        problems.append("client_email غير صالح")
    if not config.EMAIL_RE.fullmatch(task.email):
        problems.append("إيميل الحاج غير صالح")
    if not task.password:
        problems.append("لا توجد كلمة مرور")
    if not task.passport or not task.visa:
        problems.append("رقم الجواز أو التأشيرة فارغ")
    force = (req.force_role or "").strip().lower() or None
    leader_on = state.leader_active()
    role = force or ("companion" if leader_on else "leader")
    if role == "companion" and not leader_on:
        role = "leader"
    if role == "leader" and leader_on:
        problems.append("يوجد حساب رئيسي نشط - أنهِ المجموعة أولاً")
    if problems:
        return None, {"success": False, "status": "invalid_input", "error": " | ".join(problems)}
    task.role = role
    task.emu_key = "emu1" if role == "leader" else "emu2"
    task.comp_num = len(state.group()["companions"]) + 1
    return task, None


def _legacy_exec(req: LegacyRequest, fn):
    if get_runner().busy():
        return BUSY
    with engine_lock(config.LOCK_WAIT) as got:
        if not got:
            return BUSY
        task, err = _legacy_task(req)
        if err:
            return err
        ctx.deadline = time.time() + config.JOB_TIMEOUT
        try:
            return fn(task)
        except Exception as e:
            log.exception("خطأ في الطلب القديم")
            ctx.deadline = time.time() + 120
            shot = None
            try:
                dev = get_device(task.emu_key, timeout=15)
                shot = save_failure_artifacts(dev, f"{task.emu_key}_{task.role}")
                if not (task.emu_key == "emu1" and state.leader_active()):
                    force_clean_login_state(dev, task.emu_key)
            except Exception:
                pass
            return {"success": False, "status": "error", "error": str(e), "screenshot": shot}
        finally:
            ctx.deadline = None


@app.post("/api/register")
def legacy_register(req: LegacyRequest):
    return _legacy_exec(req, run_register)


@app.post("/api/recover")
def legacy_recover(req: LegacyRequest):
    return _legacy_exec(req, run_recovery)


@app.get("/api/status")
def legacy_status():
    st = state.snapshot()
    g = st["group"]
    return {
        "status": "ready", "busy": get_runner().busy() or engine_lock_busy(),
        "emu1_counter": st["counters"]["emu1"], "emu2_counter": st["counters"]["emu2"],
        "leader_active": g["leader_active"], "leader_name": g["leader_name"], "leader_id": g["leader_id"],
        "leader_email": g.get("leader_email"), "companions": g["companions"], "companions_count": len(g["companions"]),
        "max_companions": config.MAX_COMPANIONS, "next_role": "companion" if g["leader_active"] else "leader",
        "health": st["health"], "speed_multiplier": st["speed_multiplier"],
    }


@app.post("/api/force-close-group")
def legacy_force_close():
    r = group_close_api()
    return r


@app.post("/api/randomize-emulator")
def legacy_randomize(emu_key: str):
    return emulator_restart(emu_key)


@app.get("/api/capture-screenshot")
def legacy_capture(emu_key: str = "emu1", tag: str = "manual"):
    try:
        return {"screenshot": save_failure_artifacts(get_device(emu_key, timeout=8), tag)}
    except Exception as e:
        return {"screenshot": None, "error": str(e)}


@app.post("/api/restart-server")
def legacy_restart():
    return server_restart()


@app.post("/api/stop-server")
def legacy_stop():
    return server_stop()
