/* =========================================================
   Nusuk Ops Console — V8 (vanilla JS, no external deps)
   ========================================================= */
"use strict";

const S = {
  version: "",
  engine: null,
  runner: null,
  health: null,
  settings: {},
  batches: [],
  mail: [],
  stats: { counts: {}, total: 0 },
  logs: [],
  activity: [],
  page: localStorage.getItem("nusuk_page") || "dashboard",
  batchId: Number(localStorage.getItem("nusuk_batch")) || null,
  pilgrims: [],
  opsBatchId: null,
  opsPilgrims: [],
  roomScreens: {},
  groups: [],
  groupsBatchId: null,
  filter: "all",
  search: "",
  selected: new Set(),
  lastClicked: null,
  steps: [],
  stepsFor: null,
  liveScreens: localStorage.getItem("nusuk_live_screens") === "1",
  muted: localStorage.getItem("nusuk_muted") === "1",
  sseOk: false,
};

const STATUS = {
  pending: { t: "في الانتظار", c: "s-pending" },
  queued: { t: "في الطابور", c: "s-queued" },
  processing: { t: "قيد التنفيذ", c: "s-processing" },
  completed: { t: "تم بنجاح", c: "s-completed" },
  ineligible: { t: "غير مؤهل", c: "s-ineligible" },
  error: { t: "خطأ", c: "s-error" },
};
const PAGES = {
  dashboard: ["لوحة التشغيل", "متابعة حية للمحاكيات والطابور"],
  ops: ["غرفة العمليات", "متابعة الفوج الشغال والمحاكيين لحظة بلحظة"],
  pilgrims: ["الأفواج والمعتمرين", "استيراد البيانات وتشغيل التسجيل وفحص الروضة"],
  groups: ["المجموعات", "كروت المجموعات العائلية — جاهزة للطباعة"],
  activity: ["سجل النشاط", "كل ما حدث على المحرك بالترتيب"],
  settings: ["الإعدادات", "البريد، كلمة المرور، المرونة، والصيانة"],
};

/* ---------------- helpers ---------------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (n, cls = "") => `<svg class="i ${cls}"><use href="#i-${n}"/></svg>`;
const fmtNum = (n) => Number(n || 0).toLocaleString("ar-EG-u-nu-latn");
const fmtDur = (s) => {
  s = Math.max(0, Math.round(s || 0));
  if (s < 60) return `${s} ث`;
  const m = Math.floor(s / 60), r = s % 60;
  if (m < 60) return `${m}د ${r ? r + "ث" : ""}`.trim();
  return `${Math.floor(m / 60)}س ${m % 60}د`;
};
const fmtTime = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString("ar-EG-u-nu-latn", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");
const fmtDateTime = (ts) => (ts ? new Date(ts * 1000).toLocaleString("ar-EG-u-nu-latn", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "");
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const pName = (p) => p.extracted_name || p.name || p.passport || "معتمر";

async function api(path, opts = {}) {
  const o = { method: "GET", headers: {}, ...opts };
  if (o.body && !(o.body instanceof FormData) && typeof o.body !== "string") {
    o.headers["Content-Type"] = "application/json";
    o.body = JSON.stringify(o.body);
  }
  let res;
  try {
    res = await fetch(path, o);
  } catch (e) {
    toast("تعذر الاتصال بالسيرفر — تأكد أنه يعمل", "error");
    throw e;
  }
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("json") ? await res.json() : await res.text();
  if (!res.ok) {
    const msg = (data && data.detail) || (typeof data === "string" ? data : "حدث خطأ");
    toast(typeof msg === "string" ? msg : JSON.stringify(msg), "error");
    throw new Error(msg);
  }
  if (data && data.status === "busy") toast(data.error || "المحاكيات مشغولة", "warning");
  return data;
}

function toast(text, level = "info", ms = 4200) {
  const el = document.createElement("div");
  el.className = `toast ${level}`;
  el.innerHTML = `<span class="ti"></span><span>${esc(text)}</span>`;
  $("#toasts").appendChild(el);
  setTimeout(() => { el.style.opacity = "0"; el.style.transition = "opacity .3s"; setTimeout(() => el.remove(), 300); }, ms);
}

let _audio;
function tone(freq = 660, dur = 0.12) {
  if (S.muted) return;
  try {
    _audio = _audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = _audio.createOscillator(), g = _audio.createGain();
    o.frequency.value = freq; o.type = "sine";
    g.gain.setValueAtTime(0.08, _audio.currentTime);
    g.gain.exponentialRampToValueAtTime(0.0001, _audio.currentTime + dur);
    o.connect(g); g.connect(_audio.destination); o.start(); o.stop(_audio.currentTime + dur);
  } catch (e) { /* ignore */ }
}

function notifyDesktop(title, body) {
  if (!("Notification" in window)) return;
  if (Notification.permission === "granted") new Notification(title, { body });
}

/* ---------------- modal & menu ---------------- */
function openModal({ title, body, foot = "", wide = false, onMount }) {
  const root = $("#modalRoot");
  const back = document.createElement("div");
  back.className = "modal-back";
  back.innerHTML = `<div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true">
      <div class="modal-head"><div class="modal-title">${title}</div><div class="grow"></div>
        <button class="btn icon sm ghost" data-close>${icon("x", "sm")}</button></div>
      <div class="modal-body">${body}</div>
      ${foot ? `<div class="modal-foot">${foot}</div>` : ""}
    </div>`;
  const close = () => { back.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  back.addEventListener("mousedown", (e) => { if (e.target === back) close(); });
  back.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", close));
  document.addEventListener("keydown", onKey);
  root.appendChild(back);
  if (onMount) onMount(back.querySelector(".modal"), close);
  const first = back.querySelector("input, select, textarea");
  if (first) setTimeout(() => first.focus(), 50);
  return close;
}

function confirmBox(title, text, okLabel = "تأكيد", danger = false) {
  return new Promise((resolve) => {
    let done = false;
    openModal({
      title,
      body: `<p style="margin:0;line-height:1.8">${text}</p>`,
      foot: `<button class="btn" data-close>إلغاء</button><button class="btn ${danger ? "danger" : "primary"}" id="cfOk">${okLabel}</button>`,
      onMount: (m, close) => {
        $("#cfOk", m).addEventListener("click", () => { done = true; close(); resolve(true); });
        const obs = new MutationObserver(() => { if (!m.isConnected) { obs.disconnect(); if (!done) resolve(false); } });
        obs.observe(document.body, { childList: true, subtree: true });
      },
    });
  });
}

let _menu;
function closeMenu() { if (_menu) { _menu.remove(); _menu = null; } }
function openMenu(anchor, items) {
  closeMenu();
  const m = document.createElement("div");
  m.className = "menu";
  m.innerHTML = items.map((it, i) => it === "-" ? "<hr>" :
    `<button data-i="${i}" class="${it.danger ? "danger" : ""}" ${it.disabled ? "disabled style='opacity:.45'" : ""}>${it.icon ? icon(it.icon, "sm") : ""}<span>${esc(it.label)}</span></button>`).join("");
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  const mw = m.offsetWidth, mh = m.offsetHeight;
  let left = r.left, top = r.bottom + 4;
  if (left + mw > innerWidth - 8) left = innerWidth - mw - 8;
  if (top + mh > innerHeight - 8) top = r.top - mh - 4;
  m.style.left = Math.max(8, left) + "px";
  m.style.top = Math.max(8, top) + "px";
  m.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-i]");
    if (!b || b.disabled) return;
    const it = items[Number(b.dataset.i)];
    closeMenu();
    it.action && it.action();
  });
  _menu = m;
}
document.addEventListener("mousedown", (e) => { if (_menu && !_menu.contains(e.target) && !e.target.closest("[data-menu]")) closeMenu(); });
window.addEventListener("scroll", closeMenu, true);

/* =========================================================
   DATA
   ========================================================= */
async function bootstrap() {
  const d = await api("/api/bootstrap");
  S.version = d.version;
  S.engine = d.engine;
  S.runner = d.runner;
  S.health = d.health;
  S.settings = d.settings;
  S.batches = d.batches;
  S.mail = d.mail_accounts;
  S.stats = d.stats;
  if (!S.logs.length) S.logs = d.logs || [];
  S.errorKb = d.error_kb || S.errorKb;
  if (d.steps?.length && d.runner?.current_pilgrim) {
    const pid = d.runner.current_pilgrim.id;
    S.steps = d.steps.filter((x) => x.pilgrim_id === pid).map((x) => ({ step: x.step, at: x.at }));
    S.stepsFor = pid;
  }
  if (!S.batches.find((b) => b.id === S.batchId)) S.batchId = S.batches[0]?.id || null;
  $("#verText").textContent = "v" + S.version;
}

const refreshSummary = debounce(async () => {
  try {
    const d = await api("/api/bootstrap");
    S.engine = d.engine; S.runner = d.runner; S.settings = d.settings;
    S.batches = d.batches; S.mail = d.mail_accounts; S.stats = d.stats;
    updateChrome();
    if (S.page === "dashboard") { updateKpis(); updateQuickStart(); }
    if (S.page === "ops") updateOpsHeader();
    if (S.page === "pilgrims") { renderBatchList(); renderBatchHeader(); }
  } catch (e) { /* ignore */ }
}, 700);

async function loadPilgrims() {
  if (!S.batchId) { S.pilgrims = []; return; }
  S.pilgrims = await api(`/api/batches/${S.batchId}/pilgrims`);
  const ids = new Set(S.pilgrims.map((p) => p.id));
  S.selected.forEach((id) => { if (!ids.has(id)) S.selected.delete(id); });
}

async function loadGroups(batchId) {
  S.groupsBatchId = batchId;
  S.groups = batchId ? await api(`/api/batches/${batchId}/groups`) : [];
}

/* =========================================================
   SSE (live updates)
   ========================================================= */
function connectSSE() {
  const es = new EventSource("/api/events");
  const setConn = (ok) => {
    S.sseOk = ok;
    $("#sseDot").className = "dot " + (ok ? "ok" : "bad pulse");
    $("#sseText").textContent = ok ? "متصل" : "إعادة اتصال...";
  };
  es.addEventListener("open", () => setConn(true));
  es.addEventListener("error", () => setConn(false));
  es.addEventListener("hello", (e) => {
    setConn(true);
    const d = JSON.parse(e.data);
    if (S.version && d.version !== S.version) location.reload();
    refreshSummary();
    if (S.page === "pilgrims") loadPilgrims().then(renderTable);
    if (S.page === "ops") loadOps().then(() => { updateOpsHeader(); updateQueue(); });
  });
  const on = (kind, fn) => es.addEventListener(kind, (e) => { try { fn(JSON.parse(e.data).data); } catch (err) { console.error(err); } });

  on("log", (d) => { S.logs.push(d); if (S.logs.length > 800) S.logs.splice(0, 200); appendLog(d); });
  on("engine", (d) => { S.engine = d; updateChrome(); updateGroupLive(); updateEmus(); updateRoom(); });
  on("runner", (d) => {
    const prevPid = S.runner?.current_pilgrim?.id;
    S.runner = d;
    const pid = d.current_pilgrim?.id;
    if (pid !== prevPid) { S.steps = []; S.stepsFor = pid || null; }
    updateChrome();
    updateLive(); updateBanners(); updateRoom();
    if (S.page === "ops") { const nb = opsDefaultBatch(); if (nb && nb !== S.opsBatchId && d.current_run) { S.opsBatchId = nb; renderOps(); } else { updateOpsHeader(); updateQueue(); } }
    if (S.page === "pilgrims") renderBatchHeader();
  });
  on("health", (d) => { S.health = d; updateChrome(); updateEmus(); updateRoom(); updateBanners(); });
  on("step", (d) => {
    if (d.pilgrim_id && S.stepsFor !== d.pilgrim_id) { S.steps = []; S.stepsFor = d.pilgrim_id; }
    const last = S.steps[S.steps.length - 1];
    if (!last || last.step !== d.step) S.steps.push({ step: d.step, at: Date.now() / 1000 });
    updateLive(); updateRoom();
  });
  on("pilgrim", (p) => {
    const i = S.pilgrims.findIndex((x) => x.id === p.id);
    if (i >= 0) { S.pilgrims[i] = p; scheduleTable(); }
    const j = S.opsPilgrims.findIndex((x) => x.id === p.id);
    if (j >= 0) { S.opsPilgrims[j] = p; scheduleOps(); }
    refreshSummary();
    if (S.page === "groups" && S.groupsBatchId === p.batch_id && p.status === "completed") loadGroups(p.batch_id).then(renderGroupsPage);
  });
  on("pilgrims", (d) => {
    if (S.page === "pilgrims" && (!d.batch_id || d.batch_id === S.batchId)) loadPilgrims().then(scheduleTable);
    if (S.page === "ops") loadOps().then(scheduleOps);
    refreshSummary();
  });
  on("batches", () => refreshSummary());
  on("groups", () => { if (S.page === "groups") loadGroups(S.groupsBatchId).then(renderGroupsPage); refreshSummary(); });
  on("mail_accounts", (d) => { S.mail = d; if (S.page === "settings") renderSettings(); if (S.page === "pilgrims") renderBatchHeader(); });
  on("settings", (d) => { S.settings = d; updateChrome(); });
  on("error_kb", (d) => { S.errorKb = d; if (S.page === "settings") renderRulesCard(); });
  on("activity", (a) => {
    S.activity.unshift(a);
    if (S.page === "activity") renderFeed();
    if (a.level === "error") bumpErrorsBadge();
  });
  on("toast", (t) => {
    if (t.level === "success") tone(780, 0.1);
    else if (t.level === "error") tone(260, 0.25);
    else if (t.level === "warning") tone(420, 0.18);
  });
  on("run_end", (r) => {
    tone(880, 0.3);
    const txt = `نجاح ${r.ok} · غير مؤهل ${r.ineligible} · أخطاء ${r.failed}`;
    toast(`انتهى التشغيل — ${txt}`, r.failed ? "warning" : "success", 7000);
    notifyDesktop("انتهى التشغيل", txt);
  });
}

let _errBadge = 0;
function bumpErrorsBadge() {
  if (S.page === "activity") return;
  _errBadge++;
  const b = $("#navErrors");
  b.textContent = _errBadge;
  b.classList.remove("hidden");
}

/* =========================================================
   CHROME (topbar + nav)
   ========================================================= */
function setPage(page) {
  S.page = page;
  localStorage.setItem("nusuk_page", page);
  $$(".nav-item").forEach((b) => b.classList.toggle("on", b.dataset.page === page));
  Object.keys(PAGES).forEach((k) => {
    const el = $(`#page-${k}`);
    el.classList.toggle("hidden", k !== page);
    if (k !== page) el.innerHTML = ""; // لا تتكرر المعرفات بين الصفحات
  });
  $("#pageTitle").textContent = PAGES[page][0];
  $("#pageSub").textContent = PAGES[page][1];
  if (page === "activity") { _errBadge = 0; $("#navErrors").classList.add("hidden"); }
  render();
}

function chip(el, state, text) {
  if (!el) return;
  el.querySelector(".dot").className = "dot " + state;
  if (text !== undefined) el.lastElementChild.textContent = text;
}

function updateChrome() {
  const h = S.health || {};
  chip($("#chipNet"), h.host_internet === false ? "bad pulse" : h.host_internet ? "ok" : "");
  ["emu1", "emu2"].forEach((k) => {
    const e = h.emulators?.[k];
    const st = !e ? "" : e.connected === false || e.adb_port_open === false ? "bad" : !e.healthy ? "warn" : "ok";
    chip($("#chip" + k[0].toUpperCase() + k.slice(1)), st);
  });
  const r = S.runner || {};
  const runEl = $("#chipRun");
  let st = "ok", txt = "جاهز";
  if (r.waiting_network) { st = "bad pulse"; txt = "في انتظار الإنترنت"; }
  else if (r.paused) { st = "warn"; txt = "متوقف مؤقتاً"; }
  else if (r.current_run) {
    st = "ok pulse";
    txt = `يعمل ${r.current_run.done}/${r.current_run.total}`;
  } else if (r.busy) { st = "warn pulse"; txt = "عملية يدوية"; }
  chip(runEl, st, txt);
  const active = !!r.current_run;
  $("#btnPause").innerHTML = icon(r.paused ? "play" : "pause", "sm");
  $("#btnPause").title = r.paused ? "استئناف" : "إيقاف مؤقت";
  $("#btnPause").disabled = !active && !r.paused;
  $("#btnStop").disabled = !active && !(r.runs || []).some((x) => x.status === "queued" || x.status === "waiting");
  $("#navLive")?.classList.toggle("hidden", !active);
  const pend = S.stats?.counts?.pending || 0;
  const np = $("#navPending");
  np.textContent = pend > 999 ? "999+" : pend;
  np.classList.toggle("hidden", !pend);
}

async function stopRun(immediate = false) {
  if (immediate) {
    const ok = await confirmBox("إلغاء فوري", "سيتم إلغاء المعتمر الحالي فوراً وتنظيف المحاكي، وإرجاعه لحالة الانتظار. متأكد؟", "إلغاء فوري", true);
    if (!ok) return;
  }
  await api("/api/runs/stop", { method: "POST", body: { immediate } });
  toast(immediate ? "تم طلب الإلغاء الفوري" : "سيتوقف التشغيل بعد انتهاء المعتمر الحالي", "warning");
}

/* =========================================================
   DASHBOARD
   ========================================================= */
function renderDashboard() {
  const el = $("#page-dashboard");
  el.innerHTML = `
    <div id="banners" class="stack"></div>
    <div class="grid kpis" id="kpis"></div>
    <div class="grid dash">
      <div class="stack" style="gap:18px">
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("activity")} التشغيل الحالي</div><div class="grow"></div>
            <div class="row" id="liveCtl"></div></div>
          <div class="card-body" id="liveBody"></div>
        </section>
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("info")} سجل المحرك المباشر</div><div class="grow"></div>
            <label class="switch small"><input type="checkbox" id="autoScroll" checked><span class="track"></span><span>تمرير تلقائي</span></label></div>
          <div class="card-body" style="padding:10px"><div class="console" id="console"></div></div>
        </section>
      </div>
      <div class="stack" style="gap:18px">
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("play")} تشغيل سريع</div></div>
          <div class="card-body" id="quickStart"></div>
        </section>
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("crown")} المجموعة المفتوحة</div><div class="grow"></div>
            <button class="btn sm" id="btnCloseGroup">${icon("lock", "sm")} إغلاق المجموعة</button></div>
          <div class="card-body" id="groupLive"></div>
        </section>
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("phone")} المحاكيات</div><div class="grow"></div>
            <label class="switch small"><input type="checkbox" id="liveScreens" ${S.liveScreens ? "checked" : ""}><span class="track"></span><span>بث الشاشة</span></label></div>
          <div class="card-body"><div class="emus" id="emus"></div></div>
        </section>
      </div>
    </div>`;
  $("#btnCloseGroup").addEventListener("click", closeGroupAction);
  $("#liveScreens").addEventListener("change", (e) => {
    S.liveScreens = e.target.checked;
    localStorage.setItem("nusuk_live_screens", S.liveScreens ? "1" : "0");
    updateEmus();
  });
  const con = $("#console");
  con.innerHTML = S.logs.slice(-300).map(logLine).join("");
  con.scrollTop = con.scrollHeight;
  updateBanners(); updateKpis(); updateLive(); updateQuickStart(); updateGroupLive(); updateEmus();
}

function logLine(d) {
  const lvl = d.level === "warning" ? "warning" : d.level === "error" ? "error" : /✓|✅|نجاح/.test(d.msg) ? "ok" : "";
  return `<div class="l ${lvl}"><span class="t">${esc(d.time || "")}</span><span>${esc(d.msg)}</span></div>`;
}
function appendLog(d) {
  const con = $("#console");
  if (!con) return;
  con.insertAdjacentHTML("beforeend", logLine(d));
  while (con.childElementCount > 400) con.firstElementChild.remove();
  if ($("#autoScroll")?.checked) con.scrollTop = con.scrollHeight;
}

function updateBanners() {
  const el = $("#banners");
  if (!el) return;
  const r = S.runner || {};
  const out = [];
  if (r.waiting_network) out.push(`<div class="run-banner bad">${icon("wifi")}<span>الإنترنت مقطوع — الطابور متوقف تلقائياً وسيستكمل وحده فور عودة الاتصال.</span></div>`);
  if (r.paused) out.push(`<div class="run-banner warn">${icon("pause")}<span class="grow">التشغيل متوقف مؤقتاً${r.pause_reason ? ": " + esc(r.pause_reason) : ""}</span><button class="btn sm primary" id="bnResume">${icon("play", "sm")} استئناف</button></div>`);
  const h = S.health?.emulators || {};
  Object.values(h).forEach((e) => {
    if (e.connected === false || e.adb_port_open === false) out.push(`<div class="run-banner bad">${icon("alert")}<span>${esc(e.label)} غير متصل — تأكد أنه شغال وADB مفعّل.</span></div>`);
    else if (e.healthy === false) out.push(`<div class="run-banner warn">${icon("alert")}<span class="grow">${esc(e.label)} يحتاج متابعة (${esc(e.reason)})</span></div>`);
  });
  el.innerHTML = out.join("");
  $("#bnResume")?.addEventListener("click", () => api("/api/runs/resume", { method: "POST" }));
}

function updateKpis() {
  const el = $("#kpis");
  if (!el) return;
  const c = S.stats.counts || {};
  const done = c.completed || 0, inel = c.ineligible || 0, err = c.error || 0;
  const pend = (c.pending || 0) + (c.queued || 0) + (c.processing || 0);
  const total = S.stats.total || 0;
  const avg = S.stats.avg_duration || 0;
  const remaining = (S.runner?.current_run ? S.runner.current_run.total - S.runner.current_run.done : 0);
  const eta = avg && remaining ? fmtDur(avg * remaining) : "—";
  const pct = (n) => (total ? Math.round((n / total) * 100) : 0);
  el.innerHTML = `
    <div class="kpi k-total"><div class="kpi-label">${icon("users", "sm")} إجمالي المعتمرين</div><div class="kpi-value">${fmtNum(total)}</div>
      <div class="progress"><span class="p-ok" style="width:${pct(done)}%"></span><span class="p-inel" style="width:${pct(inel)}%"></span><span class="p-err" style="width:${pct(err)}%"></span></div></div>
    <div class="kpi k-ok" data-filter="completed"><div class="kpi-label">${icon("check", "sm")} تم بنجاح</div><div class="kpi-value">${fmtNum(done)}</div><div class="kpi-foot">اليوم: ${fmtNum(S.stats.done_today || 0)}</div></div>
    <div class="kpi k-inel" data-filter="ineligible"><div class="kpi-label">${icon("mosque", "sm")} غير مؤهل للروضة</div><div class="kpi-value">${fmtNum(inel)}</div><div class="kpi-foot">${pct(inel)}% من الإجمالي</div></div>
    <div class="kpi k-err" data-filter="error"><div class="kpi-label">${icon("alert", "sm")} أخطاء</div><div class="kpi-value">${fmtNum(err)}</div><div class="kpi-foot">قابلة لإعادة المحاولة</div></div>
    <div class="kpi k-pend" data-filter="pending"><div class="kpi-label">${icon("clock", "sm")} في الانتظار</div><div class="kpi-value">${fmtNum(pend)}</div><div class="kpi-foot">${c.queued ? fmtNum(c.queued) + " في الطابور" : "—"}</div></div>
    <div class="kpi k-time"><div class="kpi-label">${icon("clock", "sm")} متوسط المعتمر</div><div class="kpi-value">${avg ? fmtDur(avg) : "—"}</div><div class="kpi-foot">المتبقي المتوقع: ${eta}</div></div>`;
  $$(".kpi[data-filter]", el).forEach((k) => k.addEventListener("click", () => { S.filter = k.dataset.filter; setPage("pilgrims"); }));
}

let _liveTimer;
function updateLive() {
  const body = $("#liveBody"), ctl = $("#liveCtl");
  if (!body) return;
  const r = S.runner || {};
  const run = r.current_run;
  const cur = r.current_pilgrim;
  ctl.innerHTML = run || r.paused ? `
      <button class="btn sm" id="lvPause">${icon(r.paused ? "play" : "pause", "sm")} ${r.paused ? "استئناف" : "إيقاف مؤقت"}</button>
      <button class="btn sm" id="lvStop">${icon("stop", "sm")} إيقاف بعد الحالي</button>
      <button class="btn sm danger-ghost" id="lvAbort">${icon("x", "sm")} إلغاء فوري</button>` : "";
  $("#lvPause")?.addEventListener("click", () => api(r.paused ? "/api/runs/resume" : "/api/runs/pause", { method: "POST" }));
  $("#lvStop")?.addEventListener("click", () => stopRun(false));
  $("#lvAbort")?.addEventListener("click", () => stopRun(true));

  const queued = (r.runs || []).filter((x) => x.status === "queued" || x.status === "waiting");
  if (!run) {
    body.innerHTML = `<div class="live-idle"><div class="big-icon">${icon("play", "lg")}</div>
      <div><div style="font-weight:700;color:var(--text)">لا يوجد تشغيل الآن</div>
      <div class="small">${queued.length ? `${queued.length} تشغيل في الانتظار${queued[0].start_at ? " — يبدأ " + fmtDateTime(queued[0].start_at) : ""}` : "ابدأ من «تشغيل سريع» أو من صفحة الأفواج. التشغيل يستمر على السيرفر حتى لو قفلت الصفحة."}</div></div></div>`;
    clearInterval(_liveTimer);
    return;
  }
  const pct = run.total ? Math.round((run.done / run.total) * 100) : 0;
  const elapsed = cur ? Date.now() / 1000 - cur.started_at : 0;
  const stepsHtml = S.steps.map((s, i) => {
    const isLast = i === S.steps.length - 1;
    const dur = isLast ? Date.now() / 1000 - s.at : S.steps[i + 1].at - s.at;
    return `<li class="${isLast ? "cur" : "done"}"><span class="s-dot"></span><span>${esc(s.step)}</span><span class="s-time">${fmtDur(dur)}</span></li>`;
  }).join("");
  body.innerHTML = `
    <div class="live">
      <div>
        <div class="row" style="justify-content:space-between;align-items:flex-start">
          <div>
            <div class="small muted">المعتمر الحالي ${cur ? "" : "—"}</div>
            <div class="now-name">${cur ? esc(cur.name) : "تجهيز..."}</div>
            <div class="now-meta"><span>${run.kind === "register" ? "تسجيل جديد" : "استرجاع + فحص روضة"}</span>${cur ? `<span>· منذ <b class="num" id="lvElapsed">${fmtDur(elapsed)}</b></span>` : ""}</div>
          </div>
          <button class="btn sm ghost" id="lvJump">${icon("search", "sm")} عرض في الجدول</button>
        </div>
        <ul class="steps" id="lvSteps">${stepsHtml || `<li class="cur"><span class="s-dot"></span><span>بدء التنفيذ</span></li>`}</ul>
      </div>
      <div class="stack" style="gap:10px">
        <div class="small muted">تقدم التشغيل #${run.id}</div>
        <div class="row" style="justify-content:space-between"><b class="num" style="font-size:22px">${run.done}<span class="muted" style="font-size:14px"> / ${run.total}</span></b><span class="num muted">${pct}%</span></div>
        <div class="progress"><span class="p-ok" style="width:${run.total ? (run.ok / run.total) * 100 : 0}%"></span><span class="p-inel" style="width:${run.total ? (run.ineligible / run.total) * 100 : 0}%"></span><span class="p-err" style="width:${run.total ? (run.failed / run.total) * 100 : 0}%"></span></div>
        <div class="row wrap small" style="gap:6px">
          <span class="badge s-completed">نجاح ${run.ok}</span><span class="badge s-ineligible">غير مؤهل ${run.ineligible}</span><span class="badge s-error">أخطاء ${run.failed}</span>
        </div>
        ${run.stop_requested ? `<div class="run-banner warn small">سيتوقف بعد المعتمر الحالي</div>` : ""}
        ${queued.length ? `<div class="small muted">${queued.length} تشغيل آخر في الطابور</div>` : ""}
      </div>
    </div>`;
  $("#lvJump")?.addEventListener("click", () => {
    if (!cur) return;
    S.batchId = cur.batch_id; S.filter = "all"; localStorage.setItem("nusuk_batch", S.batchId);
    setPage("pilgrims");
    setTimeout(() => document.querySelector(`tr[data-id="${cur.id}"]`)?.scrollIntoView({ block: "center" }), 400);
  });
  const st = $("#lvSteps"); if (st) st.scrollTop = st.scrollHeight;
  clearInterval(_liveTimer);
  _liveTimer = setInterval(() => {
    const c = S.runner?.current_pilgrim;
    const e = $("#lvElapsed");
    if (!c || !e) return clearInterval(_liveTimer);
    e.textContent = fmtDur(Date.now() / 1000 - c.started_at);
    const lastT = $("#lvSteps li.cur .s-time");
    const last = S.steps[S.steps.length - 1];
    if (lastT && last) lastT.textContent = fmtDur(Date.now() / 1000 - last.at);
  }, 1000);
}

function updateQuickStart() {
  const el = $("#quickStart");
  if (!el) return;
  if (!S.batches.length) {
    el.innerHTML = `<div class="empty" style="padding:20px"><div>لا توجد أفواج بعد</div><button class="btn primary" id="qsImport">${icon("upload", "sm")} استيراد شيت إكسيل</button></div>`;
    $("#qsImport").addEventListener("click", () => { setPage("pilgrims"); setTimeout(startImport, 200); });
    return;
  }
  const opts = S.batches.map((b) => `<option value="${b.id}" ${b.id === S.batchId ? "selected" : ""}>${esc(b.name)} — ${b.counts.pending || 0} منتظر</option>`).join("");
  const b = S.batches.find((x) => x.id === S.batchId) || S.batches[0];
  const pend = b?.counts?.pending || 0, err = b?.counts?.error || 0;
  el.innerHTML = `
    <div class="stack">
      <div class="field"><label>الفوج</label><select class="input" id="qsBatch">${opts}</select></div>
      <div class="row small muted">${icon("mail", "sm")}<span class="ltr">${esc(b?.mail_email || "لم يُحدد إيميل OTP")}</span></div>
      <div class="row wrap">
        <button class="btn primary grow" id="qsRun" ${pend ? "" : "disabled"}>${icon("play", "sm")} تسجيل ${fmtNum(pend)} منتظر</button>
        <button class="btn" id="qsRetry" ${err ? "" : "disabled"} title="إعادة الأخطاء">${icon("refresh", "sm")} ${fmtNum(err)}</button>
      </div>
      <div class="small muted">الترتيب: ${S.settings.women_first ? "النساء أولاً ثم الرجال" : "الرجال أولاً ثم النساء"} — والمجموعة تُغلق تلقائياً عند تغيير الجنس.</div>
    </div>`;
  $("#qsBatch").addEventListener("change", (e) => { S.batchId = Number(e.target.value); localStorage.setItem("nusuk_batch", S.batchId); updateQuickStart(); });
  $("#qsRun").addEventListener("click", () => startBatchRun(b.id, "pending"));
  $("#qsRetry").addEventListener("click", () => startBatchRun(b.id, "failed"));
}

function updateGroupLive() {
  const el = $("#groupLive");
  if (!el) return;
  const g = S.engine?.group || {};
  $("#btnCloseGroup").disabled = !g.leader_active;
  if (!g.leader_active) {
    el.innerHTML = `<div class="muted small" style="padding:6px 0">لا توجد مجموعة مفتوحة — أول معتمر في التشغيل يصبح الرئيسي على المحاكي الأول.</div>`;
    return;
  }
  const max = S.settings.max_companions || 3;
  const comps = g.companions || [];
  let html = `<div class="group-live">
    <div class="slot leader filled"><span class="slot-n">${icon("crown", "sm")}</span><div class="grow"><div style="font-weight:700">${esc(g.leader_name || "")}</div>
      <div class="small muted mono">${esc(g.leader_id || "")}</div></div>
      ${g.leader_gender ? `<span class="badge g-${g.leader_gender}">${g.leader_gender === "female" ? "نساء" : "رجال"}</span>` : ""}</div>`;
  for (let i = 0; i < max; i++) {
    const c = comps[i];
    html += c ? `<div class="slot filled"><span class="slot-n">${i + 1}</span><div class="grow"><div style="font-weight:600">${esc(c.name)}</div><div class="small muted mono">${esc(c.id)}</div></div></div>`
      : `<div class="slot"><span class="slot-n">${i + 1}</span><span>مكان مرافق فارغ</span></div>`;
  }
  el.innerHTML = html + `</div>`;
}

let _screenTimer;
function updateEmus() {
  const el = $("#emus");
  if (!el) return;
  const h = S.health?.emulators || {};
  const counters = S.engine?.counters || {};
  el.innerHTML = ["emu1", "emu2"].map((k) => {
    const e = h[k] || {};
    const st = e.connected === false || e.adb_port_open === false ? "bad" : e.healthy === false ? "warn" : e.connected ? "ok" : "";
    const fpE = S.settings.fingerprint_every || 5;
    const cnt = counters[k] ?? e.counter ?? 0;
    return `<div class="emu">
      <div class="emu-head"><span class="dot ${st}"></span><span class="emu-name">${k === "emu1" ? "الأول · الرئيسي" : "الثاني · المرافق"}</span><div class="grow"></div>
        <button class="btn icon xs ghost" data-menu data-emu="${k}">${icon("dots", "sm")}</button></div>
      ${S.liveScreens ? `<div class="emu-screen"><img data-screen="${k}" alt=""></div>` : ""}
      <div class="small"><span class="muted">الشاشة: </span>${esc(e.screen || (e.connected === false ? "غير متصل" : "—"))}</div>
      <div class="emu-stats"><span>عداد إعادة التشغيل</span><span class="num">${cnt}/${fpE}</span></div>
      <div class="fp-bar"><span style="width:${Math.min(100, (cnt / fpE) * 100)}%"></span></div>
    </div>`;
  }).join("");
  $$("[data-emu]", el).forEach((b) => b.addEventListener("click", () => emuMenu(b, b.dataset.emu)));
  clearInterval(_screenTimer);
  if (S.liveScreens) {
    const tick = () => {
      if (S.page !== "dashboard" || document.hidden) return;
      $$("img[data-screen]").forEach((img) => {
        const nu = new Image();
        nu.onload = () => { img.src = nu.src; };
        nu.src = `/api/emulators/${img.dataset.screen}/screen?t=${Date.now()}`;
      });
    };
    tick();
    _screenTimer = setInterval(tick, 2500);
  }
}

function emuMenu(anchor, key) {
  const label = key === "emu1" ? "المحاكي الأول" : "المحاكي الثاني";
  openMenu(anchor, [
    { label: "إرجاع لشاشة الدخول (تنظيف)", icon: "broom", action: async () => { toast("جاري تنظيف " + label + "..."); const r = await api(`/api/emulators/${key}/clean`, { method: "POST" }); if (r.message) toast(r.message, r.success ? "success" : "warning"); } },
    { label: "إعادة تشغيل المحاكي", icon: "power", action: async () => {
      if (!(await confirmBox("إعادة تشغيل", `سيتم إعادة تشغيل ${label} وفتح تطبيق نسك من جديد. يستغرق حوالي دقيقة.`))) return;
      toast("جاري إعادة تشغيل " + label + "...");
      const r = await api(`/api/emulators/${key}/restart`, { method: "POST" });
      if (r.message) toast(r.message, r.success ? "success" : "error");
    } },
    { label: "لقطة شاشة الآن", icon: "image", action: () => showShot(`/api/emulators/${key}/screen?t=${Date.now()}`, label) },
    { label: "تحديث الحالة", icon: "refresh", action: () => api("/api/health?refresh=true") },
  ]);
}

async function closeGroupAction() {
  const g = S.engine?.group || {};
  if (!(await confirmBox("إغلاق المجموعة", `سيتم تسجيل خروج الرئيسي (${esc(g.leader_name || "")}) وإغلاق المجموعة بـ ${(g.companions || []).length} مرافقين. المعتمر التالي سيبدأ مجموعة جديدة.`))) return;
  toast("جاري إغلاق المجموعة...");
  const r = await api("/api/group/close", { method: "POST" });
  if (r.message) toast(r.message, r.success ? "success" : "warning");
}

function showShot(src, title = "لقطة الشاشة") {
  openModal({ title, wide: true, body: `<img class="shot-img" src="${esc(src)}" alt="">`, foot: `<a class="btn" href="${esc(src)}" target="_blank">${icon("download", "sm")} فتح في نافذة</a><button class="btn primary" data-close>إغلاق</button>` });
}

/* =========================================================
   PILGRIMS PAGE
   ========================================================= */
async function renderPilgrimsPage() {
  const el = $("#page-pilgrims");
  el.innerHTML = `
    <div class="workspace">
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("users")} الأفواج</div><div class="grow"></div>
          <button class="btn sm" id="bNew" title="فوج جديد">${icon("plus", "sm")}</button>
          <button class="btn sm primary" id="bImport">${icon("upload", "sm")} استيراد</button></div>
        <div class="batch-list" id="batchList"></div>
      </section>
      <section class="card" id="batchPanel" style="min-width:0">
        <div class="card-body" id="batchHeader"></div>
        <div style="padding:0 18px 12px" class="toolbar" id="tableToolbar"></div>
        <div id="catBar"></div>
        <div class="table-wrap" id="tableWrap"></div>
      </section>
    </div>
    <div id="bulkbarHost"></div>`;
  $("#bNew").addEventListener("click", newBatch);
  $("#bImport").addEventListener("click", startImport);
  renderBatchList();
  renderBatchHeader();
  renderToolbar();
  $("#tableWrap").innerHTML = `<div class="empty">جاري التحميل...</div>`;
  await loadPilgrims(); renderToolbarCounts();
  renderTable();
}

function batchProgress(b) {
  const t = b.total || 0, c = b.counts || {};
  const w = (n) => (t ? ((n || 0) / t) * 100 : 0);
  return `<div class="progress"><span class="p-ok" style="width:${w(c.completed)}%"></span><span class="p-inel" style="width:${w(c.ineligible)}%"></span><span class="p-err" style="width:${w(c.error)}%"></span></div>`;
}

function renderBatchList() {
  const el = $("#batchList");
  if (!el) return;
  if (!S.batches.length) {
    el.innerHTML = `<div class="empty" style="padding:24px 8px"><div class="big-icon">${icon("upload", "lg")}</div><div>ابدأ باستيراد شيت إكسيل للمعتمرين</div></div>`;
    return;
  }
  const curRun = S.runner?.current_pilgrim?.batch_id;
  el.innerHTML = S.batches.map((b) => {
    const c = b.counts || {};
    return `<div class="batch-item ${b.id === S.batchId ? "on" : ""}" data-id="${b.id}">
      <div class="row"><span class="b-name grow ellipsis">${esc(b.name)}</span>${curRun === b.id ? `<span class="dot ok pulse" title="يعمل الآن"></span>` : ""}</div>
      <div class="b-meta"><span>${fmtNum(b.total)} معتمر</span><span>· تم ${fmtNum(c.completed || 0)}</span>${c.error ? `<span style="color:var(--danger)">· أخطاء ${fmtNum(c.error)}</span>` : ""}</div>
      ${batchProgress(b)}
    </div>`;
  }).join("");
  $$(".batch-item", el).forEach((it) => it.addEventListener("click", async () => {
    S.batchId = Number(it.dataset.id);
    localStorage.setItem("nusuk_batch", S.batchId);
    S.selected.clear();
    renderBatchList(); renderBatchHeader(); renderToolbar();
    await loadPilgrims(); renderTable(); renderToolbarCounts();
  }));
}

function mailOptions(selectedId) {
  return `<option value="">— اختر إيميل OTP —</option>` +
    S.mail.map((m) => `<option value="${m.id}" ${m.id === selectedId ? "selected" : ""}>${esc(m.label && m.label !== m.email ? m.label + " · " : "")}${esc(m.email)}</option>`).join("") +
    `<option value="__new">+ إضافة إيميل جديد...</option>`;
}

function renderBatchHeader() {
  const el = $("#batchHeader");
  if (!el) return;
  const b = S.batches.find((x) => x.id === S.batchId);
  if (!b) {
    el.innerHTML = `<div class="empty"><div class="big-icon">${icon("users", "lg")}</div><div>اختر فوجاً من القائمة أو استورد شيت جديد</div></div>`;
    return;
  }
  const c = b.counts || {};
  const running = !!S.runner?.current_run;
  el.innerHTML = `
    <div class="batch-head">
      <div class="grow stack" style="gap:6px;min-width:260px">
        <input class="batch-name-input" id="bName" value="${esc(b.name)}" title="اسم الفوج (اضغط للتعديل)">
        <div class="row wrap small muted" style="gap:14px">
          <span>${fmtNum(b.total)} معتمر</span><span>تم ${fmtNum(c.completed || 0)}</span><span>غير مؤهل ${fmtNum(c.ineligible || 0)}</span>
          <span>أخطاء ${fmtNum(c.error || 0)}</span><span>منتظر ${fmtNum((c.pending || 0) + (c.queued || 0))}</span>
        </div>
        <div style="max-width:420px">${batchProgress(b)}</div>
      </div>
      <div class="stack" style="gap:8px;min-width:300px">
        <div class="row"><span class="small muted" style="width:76px">إيميل OTP</span><select class="input" id="bMail" style="height:32px">${mailOptions(b.mail_account_id)}</select></div>
        <div class="row"><span class="small muted" style="width:76px">الجنسية</span><input class="input" id="bNat" style="height:32px" value="${esc(b.nationality || "")}" placeholder="مصر"></div>
      </div>
    </div>
    <div class="row wrap" style="margin-top:14px;gap:8px">
      <div class="btn-group">
        <button class="btn primary" id="bRun" ${c.pending ? "" : "disabled"}>${icon("play", "sm")} تسجيل المنتظرين (${fmtNum(c.pending || 0)})</button>
        <button class="btn primary" id="bRunMenu" data-menu title="خيارات التشغيل" style="padding:0 8px" ${c.pending || c.error ? "" : "disabled"}>${icon("dots", "sm")}</button>
      </div>
      <button class="btn" id="bRetry" ${c.error ? "" : "disabled"}>${icon("refresh", "sm")} إعادة الأخطاء (${fmtNum(c.error || 0)})</button>
      <button class="btn" id="bAdd">${icon("plus", "sm")} إضافة معتمر</button>
      <div class="grow"></div>
      <button class="btn" id="bExport">${icon("download", "sm")} تصدير Excel</button>
      <button class="btn" id="bPrint">${icon("print", "sm")} كروت المجموعات</button>
      <button class="btn icon" id="bMore" data-menu>${icon("dots", "sm")}</button>
    </div>
    ${running ? `<div class="small muted" style="margin-top:8px">${icon("info", "sm")} يوجد تشغيل جاري — أي تشغيل جديد سيُضاف للطابور ويبدأ بعده تلقائياً.</div>` : ""}`;
  const nameIn = $("#bName");
  nameIn.addEventListener("change", () => api(`/api/batches/${b.id}`, { method: "PATCH", body: { name: nameIn.value.trim() || b.name } }).then(refreshSummary));
  nameIn.addEventListener("keydown", (e) => { if (e.key === "Enter") nameIn.blur(); });
  $("#bMail").addEventListener("change", async (e) => {
    if (e.target.value === "__new") { e.target.value = b.mail_account_id || ""; return addMailModal((id) => api(`/api/batches/${b.id}`, { method: "PATCH", body: { mail_account_id: id } }).then(refreshSummary)); }
    await api(`/api/batches/${b.id}`, { method: "PATCH", body: { mail_account_id: e.target.value ? Number(e.target.value) : null } });
    toast("تم تحديث إيميل OTP للفوج", "success"); refreshSummary();
  });
  $("#bNat").addEventListener("change", (e) => api(`/api/batches/${b.id}`, { method: "PATCH", body: { nationality: e.target.value.trim() } }).then(() => toast("تم تحديث الجنسية", "success")));
  $("#bRun").addEventListener("click", () => startBatchRun(b.id, "pending"));
  $("#bRunMenu").addEventListener("click", (e) => openMenu(e.currentTarget, [
    { label: "تسجيل النساء فقط", icon: "female", action: () => startBatchRun(b.id, "pending", { gender: "female" }) },
    { label: "تسجيل الرجال فقط", icon: "male", action: () => startBatchRun(b.id, "pending", { gender: "male" }) },
    { label: "تسجيل المنتظرين + الأخطاء", icon: "refresh", action: () => startBatchRun(b.id, "all") },
    "-",
    { label: "جدولة التشغيل لوقت لاحق...", icon: "clock", action: () => scheduleRunModal(b.id) },
  ]));
  $("#bRetry").addEventListener("click", () => startBatchRun(b.id, "failed"));
  $("#bAdd").addEventListener("click", () => pilgrimModal());
  $("#bExport").addEventListener("click", () => { location.href = `/api/batches/${b.id}/export`; });
  $("#bPrint").addEventListener("click", () => window.open(`/api/batches/${b.id}/print`, "_blank"));
  $("#bMore").addEventListener("click", (e) => openMenu(e.currentTarget, [
    { label: "استيراد شيت لهذا الفوج", icon: "upload", action: () => startImport(b.id) },
    { label: "فحص بيانات الفوج", icon: "shield", action: recheckBatch },
    { label: "إرجاع كل الأخطاء للانتظار", icon: "refresh", action: () => bulkAction(S.pilgrims.filter((p) => p.status === "error").map((p) => p.id), "reset") },
    "-",
    { label: "أرشفة الفوج", icon: "lock", action: async () => { await api(`/api/batches/${b.id}`, { method: "PATCH", body: { archived: true } }); S.batchId = null; toast("تمت الأرشفة"); await refreshSummaryNow(); renderPilgrimsPage(); } },
    { label: "حذف الفوج نهائياً", icon: "trash", danger: true, action: async () => {
      if (!(await confirmBox("حذف الفوج", `سيتم حذف الفوج «${esc(b.name)}» وكل معتمريه (${b.total}) نهائياً.`, "حذف", true))) return;
      await api(`/api/batches/${b.id}`, { method: "DELETE" }); S.batchId = null; await refreshSummaryNow(); renderPilgrimsPage();
    } },
  ]));
}

async function refreshSummaryNow() {
  const d = await api("/api/bootstrap");
  S.engine = d.engine; S.runner = d.runner; S.settings = d.settings; S.batches = d.batches; S.mail = d.mail_accounts; S.stats = d.stats;
  if (!S.batches.find((b) => b.id === S.batchId)) S.batchId = S.batches[0]?.id || null;
  updateChrome();
}

function filterCounts() {
  const c = { all: S.pilgrims.length, pending: 0, completed: 0, ineligible: 0, error: 0, female: 0, male: 0, issues: 0 };
  S.pilgrims.forEach((p) => {
    if (p.issues?.length && !["completed", "ineligible"].includes(p.status)) c.issues++;
    if (p.status === "pending" || p.status === "queued" || p.status === "processing") c.pending++;
    else if (c[p.status] !== undefined) c[p.status]++;
    c[p.gender === "female" ? "female" : "male"]++;
  });
  return c;
}

function renderToolbar() {
  const el = $("#tableToolbar");
  if (!el) return;
  const b = S.batches.find((x) => x.id === S.batchId);
  if (!b) { el.innerHTML = ""; return; }
  const c = filterCounts();
  const pills = [["all", "الكل"], ["pending", "في الانتظار"], ["completed", "تم"], ["ineligible", "غير مؤهل"], ["error", "أخطاء"], ["issues", "فيها مشاكل"], ["female", "نساء"], ["male", "رجال"]];
  el.innerHTML = `<div class="filters">${pills.map(([k, t]) => `<button class="fpill ${S.filter === k ? "on" : ""}" data-f="${k}">${t} <span class="n">${fmtNum(c[k])}</span></button>`).join("")}</div>
    <div class="grow"></div>
    <div class="search" style="width:260px">${icon("search", "sm")}<input class="input" id="tSearch" placeholder="بحث بالاسم / الجواز / التأشيرة / ID" value="${esc(S.search)}"></div>`;
  $$(".fpill", el).forEach((p) => p.addEventListener("click", () => { S.filter = p.dataset.f; S.errCat = ""; S.issueCode = ""; renderToolbar(); renderTable(); }));
  $("#tSearch").addEventListener("input", debounce((e) => { S.search = e.target.value.trim(); renderTable(); }, 200));
}

function visiblePilgrims() {
  const q = S.search.toLowerCase();
  return S.pilgrims.filter((p) => {
    if (S.filter === "pending" && !["pending", "queued", "processing"].includes(p.status)) return false;
    if (["completed", "ineligible", "error"].includes(S.filter) && p.status !== S.filter) return false;
    if (S.filter === "female" && p.gender !== "female") return false;
    if (S.filter === "male" && p.gender === "female") return false;
    if (S.filter === "error" && S.errCat && catOf(p).key !== S.errCat) return false;
    if (S.filter === "issues") {
      if (!p.issues?.length || ["completed", "ineligible"].includes(p.status)) return false;
      if (S.issueCode && !p.issues.some((i) => i.code === S.issueCode)) return false;
    }
    if (q) {
      const hay = `${p.name} ${p.extracted_name || ""} ${p.passport} ${p.visa} ${p.nusuk_id || ""} ${p.email || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

let _tableRaf;
function scheduleTable() {
  if (S.page !== "pilgrims") return;
  cancelAnimationFrame(_tableRaf);
  _tableRaf = requestAnimationFrame(() => { renderTable(); renderToolbarCounts(); });
}
function renderToolbarCounts() {
  const c = filterCounts();
  $$(".fpill").forEach((p) => { const n = p.querySelector(".n"); if (n) n.textContent = fmtNum(c[p.dataset.f]); });
}

function statusBadge(p) {
  const s = STATUS[p.status] || { t: p.status, c: "" };
  return `<span class="badge ${s.c}">${p.status === "processing" ? `<span class="spin"></span>` : ""}${s.t}</span>`;
}

function roleCell(p) {
  if (p.role === "leader") return `<span class="badge r-leader">${icon("crown", "sm")} رئيسي</span>`;
  if (p.role === "companion") return `<span class="badge r-companion">مرافق ${p.companion_slot || ""}</span>`;
  if (p.force_role === "leader") return `<span class="badge" title="محدد يدوياً">رئيسي (إجباري)</span>`;
  return `<span class="muted">—</span>`;
}

function renderTable() {
  const wrap = $("#tableWrap");
  if (!wrap) return;
  if (!S.batchId) { wrap.innerHTML = ""; renderBulkbar(); return; }
  renderCatBar();
  const list = visiblePilgrims();
  if (!S.pilgrims.length) {
    wrap.innerHTML = `<div class="empty"><div class="big-icon">${icon("upload", "lg")}</div><div>الفوج فارغ</div>
      <div class="row"><button class="btn primary" id="eImport">${icon("upload", "sm")} استيراد شيت</button><button class="btn" id="eAdd">${icon("plus", "sm")} إضافة يدوية</button></div></div>`;
    $("#eImport").addEventListener("click", () => startImport(S.batchId));
    $("#eAdd").addEventListener("click", () => pilgrimModal());
    renderBulkbar();
    return;
  }
  const curId = S.runner?.current_pilgrim?.id;
  const allSel = list.length && list.every((p) => S.selected.has(p.id));
  const rows = list.map((p) => {
    const idx = S.pilgrims.indexOf(p) + 1;
    const sel = S.selected.has(p.id);
    const msg = p.message || "";
    return `<tr data-id="${p.id}" class="${sel ? "sel" : ""} ${p.id === curId ? "live" : ""}">
      <td class="c-check"><input type="checkbox" class="cb" data-cb="${p.id}" ${sel ? "checked" : ""}></td>
      <td class="c-idx">${idx}</td>
      <td><div class="row" style="gap:8px"><span class="badge g-${p.gender === "female" ? "female" : "male"}" title="اضغط للتبديل" data-gender="${p.id}" style="cursor:pointer">${p.gender === "female" ? "ن" : "ر"}</span>
        ${issuesFlag(p)}<div style="min-width:0"><div class="p-name ellipsis" style="max-width:220px">${esc(pName(p))}</div>${p.email ? `<div class="p-sub ltr ellipsis" style="max-width:220px">${esc(p.email)}</div>` : ""}</div></div></td>
      <td class="mono">${esc(p.passport)}</td>
      <td class="mono">${esc(p.visa)}</td>
      <td>${statusBadge(p)}</td>
      <td>${roleCell(p)}</td>
      <td class="mono">${esc(p.nusuk_id || "—")}</td>
      <td class="msg">${p.status === "error" ? `<div class="row" style="gap:6px"><span class="ecat ${catOf(p).key === "unknown" ? "unknown" : ""}" data-ecat="${p.id}" title="${esc(catOf(p).hint)}">${esc(catOf(p).title)}</span><span class="ellipsis muted" title="${esc(msg)}">${esc(msg)}</span></div>` : `<div class="ellipsis" title="${esc(msg)}">${esc(msg)}</div>`}</td>
      <td class="actions">${p.screenshot ? `<button class="btn icon xs ghost" data-shot="${esc(p.screenshot)}" title="لقطة الخطأ">${icon("image", "sm")}</button>` : ""}
        <button class="btn icon xs ghost" data-menu data-row="${p.id}">${icon("dots", "sm")}</button></td>
    </tr>`;
  }).join("");
  wrap.innerHTML = list.length ? `<table class="tbl">
    <thead><tr><th class="c-check"><input type="checkbox" class="cb" id="cbAll" ${allSel ? "checked" : ""}></th><th>#</th><th>المعتمر</th><th>الجواز</th><th>التأشيرة</th><th>الحالة</th><th>الدور</th><th>Nusuk ID</th><th>آخر رسالة</th><th></th></tr></thead>
    <tbody>${rows}</tbody></table>` : `<div class="empty">لا توجد نتائج لهذا الفلتر</div>`;

  $("#cbAll")?.addEventListener("change", (e) => { list.forEach((p) => e.target.checked ? S.selected.add(p.id) : S.selected.delete(p.id)); renderTable(); });
  wrap.querySelector("tbody")?.addEventListener("click", onTableClick);
  renderBulkbar();
}

function onTableClick(e) {
  const cb = e.target.closest("[data-cb]");
  if (cb) {
    const id = Number(cb.dataset.cb);
    const list = visiblePilgrims();
    if (e.shiftKey && S.lastClicked != null) {
      const a = list.findIndex((p) => p.id === S.lastClicked), b = list.findIndex((p) => p.id === id);
      const [lo, hi] = a < b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i++) cb.checked ? S.selected.add(list[i].id) : S.selected.delete(list[i].id);
    } else cb.checked ? S.selected.add(id) : S.selected.delete(id);
    S.lastClicked = id;
    renderTable();
    return;
  }
  const g = e.target.closest("[data-gender]");
  if (g) {
    const p = S.pilgrims.find((x) => x.id === Number(g.dataset.gender));
    if (p && p.status !== "processing") api(`/api/pilgrims/${p.id}`, { method: "PATCH", body: { gender: p.gender === "female" ? "male" : "female" } });
    return;
  }
  const shot = e.target.closest("[data-shot]");
  if (shot) return showShot(shot.dataset.shot, "لقطة لحظة الخطأ");
  const ec = e.target.closest("[data-ecat]");
  if (ec) return errorModal(S.pilgrims.find((x) => x.id === Number(ec.dataset.ecat)));
  const fl = e.target.closest("[data-flag]");
  if (fl) return issuesModal(S.pilgrims.find((x) => x.id === Number(fl.dataset.flag)));
  const m = e.target.closest("[data-row]");
  if (m) return rowMenu(m, S.pilgrims.find((x) => x.id === Number(m.dataset.row)));
}

function rowMenu(anchor, p) {
  if (!p) return;
  const busy = p.status === "processing" || p.status === "queued";
  openMenu(anchor, [
    { label: "تسجيل الآن", icon: "play", disabled: busy || p.status === "completed", action: () => startRun("register", [p.id]) },
    { label: "استرجاع + فحص الروضة", icon: "mosque", disabled: busy, action: () => startRun("recover", [p.id]) },
    { label: "إرجاع للانتظار", icon: "refresh", disabled: busy, action: () => bulkAction([p.id], "reset") },
    "-",
    { label: "تعديل البيانات", icon: "edit", disabled: busy, action: () => pilgrimModal(p) },
    { label: p.force_role === "leader" ? "إلغاء تحديده كرئيسي" : "تحديده كرئيسي (يبدأ مجموعة جديدة)", icon: "crown", disabled: busy, action: () => bulkAction([p.id], "role", p.force_role === "leader" ? "" : "leader") },
    { label: "نسخ Nusuk ID", icon: "copy", disabled: !p.nusuk_id, action: () => copy(p.nusuk_id) },
    p.details ? { label: "تفاصيل فحص الروضة", icon: "info", action: () => detailsModal(p) } : null,
    p.status === "error" ? { label: "تفاصيل الخطأ وسببه", icon: "alert", action: () => errorModal(p) } : null,
    p.status === "error" ? { label: "علّم البرنامج سبب الخطأ ده", icon: "edit", action: () => teachModal(p) } : null,
    p.issues?.length ? { label: "مشاكل البيانات", icon: "alert", action: () => issuesModal(p) } : null,
    "-",
    { label: "حذف", icon: "trash", danger: true, disabled: busy, action: async () => { if (await confirmBox("حذف معتمر", `حذف ${esc(pName(p))} من الفوج؟`, "حذف", true)) bulkAction([p.id], "delete"); } },
  ].filter(Boolean));
}

function detailsModal(p) {
  const d = p.details || {};
  const rows = [["الحالة", d.status], ["الموعد", d.appointment || d.date], ["رقم الحجز", d.reservation_id], ["البوابة", d.gate], ["أيام منذ آخر زيارة", d.days_passed], ["السبب", p.reason]]
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `<div class="set-row"><div class="set-text"><div class="set-desc">${k}</div><div class="set-title">${esc(v)}</div></div></div>`).join("");
  openModal({ title: `فحص الروضة — ${esc(pName(p))}`, body: rows || "لا توجد تفاصيل", foot: `<button class="btn primary" data-close>إغلاق</button>` });
}

function copy(text) {
  navigator.clipboard?.writeText(String(text)).then(() => toast("تم النسخ", "success", 1500));
}

function renderBulkbar() {
  const host = $("#bulkbarHost");
  if (!host) return;
  const ids = Array.from(S.selected);
  if (!ids.length) { host.innerHTML = ""; return; }
  host.innerHTML = `<div class="bulkbar">
    <b class="num">${fmtNum(ids.length)} محدد</b>
    <button class="btn sm" id="blRun">${icon("play", "sm")} تسجيل</button>
    <button class="btn sm" id="blRec">${icon("mosque", "sm")} فحص الروضة</button>
    <button class="btn sm" id="blReset">${icon("refresh", "sm")} إرجاع للانتظار</button>
    <button class="btn sm" id="blMore" data-menu>${icon("dots", "sm")} المزيد</button>
    <button class="btn sm danger" id="blDel">${icon("trash", "sm")}</button>
    <button class="btn sm" id="blClear">${icon("x", "sm")}</button></div>`;
  $("#blRun").addEventListener("click", () => startRun("register", ids));
  $("#blRec").addEventListener("click", () => startRun("recover", ids));
  $("#blReset").addEventListener("click", () => bulkAction(ids, "reset"));
  $("#blMore").addEventListener("click", (e) => openMenu(e.currentTarget, [
    { label: "تحويل إلى نساء", icon: "female", action: () => bulkAction(ids, "gender", "female") },
    { label: "تحويل إلى رجال", icon: "male", action: () => bulkAction(ids, "gender", "male") },
    { label: "إلغاء تحديد الدور", icon: "swap", action: () => bulkAction(ids, "role", "") },
    { label: "تعيين إيميل للمحددين...", icon: "mail", action: () => promptValue("تعيين إيميل", "الإيميل الذي سيُسجَّل به المحددون", "email").then((v) => v !== null && bulkAction(ids, "email", v)) },
    { label: "تعيين جنسية للمحددين...", icon: "edit", action: () => promptValue("تعيين جنسية", "مثال: مصر أو Egypt", "text").then((v) => v !== null && bulkAction(ids, "nationality", v)) },
  ]));
  $("#blDel").addEventListener("click", async () => { if (await confirmBox("حذف المحددين", `حذف ${ids.length} معتمر نهائياً؟`, "حذف", true)) bulkAction(ids, "delete"); });
  $("#blClear").addEventListener("click", () => { S.selected.clear(); renderTable(); });
}

function promptValue(title, label, type = "text", value = "") {
  return new Promise((resolve) => {
    let done = false;
    openModal({
      title,
      body: `<div class="field"><label>${label}</label><input class="input ${type === "email" ? "ltr" : ""}" id="pvIn" type="${type}" value="${esc(value)}"></div>`,
      foot: `<button class="btn" data-close>إلغاء</button><button class="btn primary" id="pvOk">حفظ</button>`,
      onMount: (m, close) => {
        const ok = () => { done = true; const v = $("#pvIn", m).value.trim(); close(); resolve(v); };
        $("#pvOk", m).addEventListener("click", ok);
        $("#pvIn", m).addEventListener("keydown", (e) => e.key === "Enter" && ok());
        const obs = new MutationObserver(() => { if (!m.isConnected) { obs.disconnect(); if (!done) resolve(null); } });
        obs.observe(document.body, { childList: true, subtree: true });
      },
    });
  });
}

async function bulkAction(ids, action, value) {
  if (!ids.length) return;
  const r = await api("/api/pilgrims/bulk", { method: "POST", body: { ids, action, value } });
  if (action === "delete") ids.forEach((i) => S.selected.delete(i));
  toast(`تم تنفيذ الإجراء على ${r.count} معتمر`, "success", 2000);
  await loadPilgrims(); renderTable(); renderToolbarCounts(); refreshSummary();
}

async function startRun(kind, ids, extra = {}) {
  if (!ids.length) return toast("لا يوجد معتمرين للتشغيل", "warning");
  try {
    const r = await api("/api/runs", { method: "POST", body: { kind, pilgrim_ids: ids, ...extra } });
    const busy = S.runner?.current_run;
    toast(busy ? `تمت إضافة ${r.run.total} للطابور — سيبدأ بعد التشغيل الحالي` : `بدأ ${kind === "register" ? "التسجيل" : "فحص الروضة"} لـ ${r.run.total} معتمر`, "success");
    if (r.skipped) toast(`اتخطى ${r.skipped} معتمر عندهم أخطاء في البيانات — شوف فلتر «فيها مشاكل»`, "warning", 6000);
    S.selected.clear(); renderBulkbar();
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
  } catch (e) { /* toast shown */ }
}

async function startBatchRun(batchId, scope, extra = {}) {
  const b = S.batches.find((x) => x.id === batchId);
  if (b && !b.mail_account_id) {
    toast("حدد إيميل OTP للفوج أولاً", "warning");
    if (S.page !== "pilgrims") { S.batchId = batchId; setPage("pilgrims"); }
    return;
  }
  try {
    const r = await api("/api/runs", { method: "POST", body: { kind: "register", batch_ids: [batchId], scope, ...extra } });
    toast(S.runner?.current_run ? `تمت إضافة ${r.run.total} للطابور` : `بدأ تسجيل ${r.run.total} معتمر`, "success");
    if (r.skipped) toast(`اتخطى ${r.skipped} معتمر عندهم أخطاء في البيانات — شوف فلتر «فيها مشاكل»`, "warning", 6000);
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
  } catch (e) { /* toast shown */ }
}

function scheduleRunModal(batchId) {
  const d = new Date(Date.now() + 30 * 60000);
  const pad = (n) => String(n).padStart(2, "0");
  const val = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  openModal({
    title: "جدولة التشغيل",
    body: `<div class="field"><label>يبدأ تسجيل المنتظرين في</label><input class="input" type="datetime-local" id="schAt" value="${val}"><div class="hint">لازم السيرفر يفضل شغال لحد الموعد.</div></div>`,
    foot: `<button class="btn" data-close>إلغاء</button><button class="btn primary" id="schOk">${icon("clock", "sm")} جدولة</button>`,
    onMount: (m, close) => $("#schOk", m).addEventListener("click", async () => {
      const ts = new Date($("#schAt", m).value).getTime() / 1000;
      if (!ts || ts < Date.now() / 1000) return toast("اختر وقتاً في المستقبل", "warning");
      close();
      await startBatchRun(batchId, "pending", { options: { start_at: ts } });
    }),
  });
}

/* ---------------- batches: new / import ---------------- */
function newBatch() {
  openModal({
    title: "فوج جديد",
    body: `<div class="stack"><div class="field"><label>اسم الفوج</label><input class="input" id="nbName" placeholder="مثال: فوج ١٥ ديسمبر"></div>
      <div class="field"><label>إيميل OTP (إيميل المكتب)</label><select class="input" id="nbMail">${mailOptions(S.mail[0]?.id)}</select></div>
      <div class="field"><label>الجنسية</label><input class="input" id="nbNat" value="${esc(S.settings.default_nationality || "مصر")}"></div></div>`,
    foot: `<button class="btn" data-close>إلغاء</button><button class="btn primary" id="nbOk">إنشاء</button>`,
    onMount: (m, close) => {
      $("#nbMail", m).addEventListener("change", (e) => { if (e.target.value === "__new") { e.target.value = ""; addMailModal((id) => { S.mail.push({ id }); }); } });
      $("#nbOk", m).addEventListener("click", async () => {
        const mail = $("#nbMail", m).value;
        const b = await api("/api/batches", { method: "POST", body: { name: $("#nbName", m).value.trim() || "فوج جديد", mail_account_id: mail && mail !== "__new" ? Number(mail) : null, nationality: $("#nbNat", m).value.trim() } });
        close(); S.batchId = b.id; localStorage.setItem("nusuk_batch", b.id);
        await refreshSummaryNow(); renderPilgrimsPage();
      });
    },
  });
}

let _importTarget = null;
function startImport(targetBatchId = null) {
  _importTarget = typeof targetBatchId === "number" ? targetBatchId : null;
  const fi = $("#fileInput");
  fi.value = "";
  fi.click();
}

$("#fileInput").addEventListener("change", async (e) => {
  const files = Array.from(e.target.files || []);
  if (!files.length) return;
  await parseAndPreview(files);
});

async function parseAndPreview(files) {
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  toast("جاري قراءة الملفات...", "info", 1500);
  const parsed = await api("/api/import/parse", { method: "POST", body: fd });
  importPreview(parsed);
}

function issueBadges(issues, withText = true) {
  return (issues || []).map((i) => `<span class="iss ${i.level === "error" ? "e" : "w"}" title="${esc(i.text)}">${icon(i.level === "error" ? "x" : "alert", "sm")}${esc(i.title)}${withText ? `<span class="iss-t">${esc(i.text)}</span>` : ""}</span>`).join("");
}
function issueLevel(issues) {
  if (!issues?.length) return "";
  return issues.some((i) => i.level === "error") ? "error" : "warning";
}

function importPreview(parsed) {
  const curBatch = S.batches.find((b) => b.id === (_importTarget || S.batchId));
  let codeFilter = "", levelFilter = "problems";
  openModal({
    title: `فحص الشيت قبل الاستيراد`,
    wide: true,
    body: `<div class="stack">
      <div id="imSummary"></div>
      <div class="form-grid">
        <div class="field"><label>وجهة الاستيراد</label><select class="input" id="imMode">
          <option value="new">فوج جديد لكل ملف</option>
          ${curBatch ? `<option value="append" ${_importTarget ? "selected" : ""}>إضافة للفوج: ${esc(curBatch.name)}</option>` : ""}
        </select></div>
        <div class="field" id="imMailField"><label>إيميل OTP للأفواج الجديدة</label><select class="input" id="imMail">${mailOptions(S.mail[0]?.id)}</select></div>
      </div>
      <div id="imIssues"></div>
    </div>`,
    foot: `<label class="switch small" style="margin-inline-end:auto"><input type="checkbox" id="imSkip" checked><span class="track"></span><span>تخطي الصفوف اللي فيها أخطاء</span></label>
      <button class="btn" data-close>إلغاء</button><button class="btn primary" id="imOk">${icon("check", "sm")} استيراد</button>`,
    onMount: (m, close) => {
      const all = () => parsed.flatMap((f, fi) => f.pilgrims.map((p, pi) => ({ p, fi, pi })));
      const revalidate = async () => {
        const mode = $("#imMode", m).value;
        const mail = $("#imMail", m).value;
        const body = {
          files: parsed.map((f) => ({ filename: f.filename, name: f.name, error: f.error, pilgrims: f.pilgrims })),
          batch_id: mode === "append" ? curBatch?.id : null,
          mail_account_id: mode === "new" && mail && mail !== "__new" ? Number(mail) : null,
        };
        $("#imIssues", m).style.opacity = ".5";
        try {
          const res = await api("/api/import/validate", { method: "POST", body });
          res.forEach((f, i) => { parsed[i].pilgrims = f.pilgrims; parsed[i].summary = f.summary; });
        } finally { $("#imIssues", m).style.opacity = ""; }
        draw();
      };
      const revalidateSoon = debounce(revalidate, 450);

      const draw = () => {
        const items = all();
        const tot = items.length;
        const errs = items.filter((x) => issueLevel(x.p.issues) === "error").length;
        const warns = items.filter((x) => issueLevel(x.p.issues) === "warning").length;
        const codes = {};
        items.forEach((x) => (x.p.issues || []).forEach((i) => { codes[i.code] = codes[i.code] || { ...i, count: 0 }; codes[i.code].count++; }));
        const codeList = Object.values(codes).sort((a, b) => (a.level !== b.level ? (a.level === "error" ? -1 : 1) : b.count - a.count));
        const filesHtml = parsed.map((f, i) => {
          const w = f.pilgrims.filter((p) => p.gender === "female").length;
          const s = f.summary || { ok: f.pilgrims.length, warnings: 0, errors: 0 };
          return `<tr><td class="ellipsis" style="max-width:220px">${esc(f.filename)}</td>
            <td class="num">${f.error ? `<span style="color:var(--danger)">${esc(f.error)}</span>` : fmtNum(f.pilgrims.length)}</td>
            <td class="num">${fmtNum(w)} / ${fmtNum(f.pilgrims.length - w)}</td>
            <td><span class="badge s-completed">${fmtNum(s.ok)} سليم</span> ${s.warnings ? `<span class="badge s-ineligible">${fmtNum(s.warnings)} تحذير</span>` : ""} ${s.errors ? `<span class="badge s-error">${fmtNum(s.errors)} خطأ</span>` : ""}</td>
            <td><input class="input" style="height:30px" data-bname="${i}" value="${esc(f.name || "")}" ${$("#imMode", m).value === "append" ? "disabled" : ""}></td></tr>`;
        }).join("");
        $("#imSummary", m).innerHTML = `
          <div class="chk-tiles">
            <div class="chk-tile ok"><div class="v">${fmtNum(tot - errs - warns)}</div><div class="l">${icon("check", "sm")} سليم وجاهز</div></div>
            <div class="chk-tile warn"><div class="v">${fmtNum(warns)}</div><div class="l">${icon("alert", "sm")} فيه تحذير (هيستورد)</div></div>
            <div class="chk-tile bad"><div class="v">${fmtNum(errs)}</div><div class="l">${icon("x", "sm")} فيه خطأ (لازم يتصلح)</div></div>
          </div>
          <table class="tbl" style="margin-top:12px"><thead><tr><th>الملف</th><th>العدد</th><th>نساء / رجال</th><th>نتيجة الفحص</th><th>اسم الفوج</th></tr></thead><tbody>${filesHtml}</tbody></table>`;
        $$("[data-bname]", m).forEach((inp) => inp.addEventListener("input", () => { parsed[Number(inp.dataset.bname)].name = inp.value; }));

        let rows = items.filter((x) => levelFilter === "all" || x.p.issues?.length);
        if (codeFilter) rows = rows.filter((x) => (x.p.issues || []).some((i) => i.code === codeFilter));
        const shown = rows.slice(0, 300);
        const multi = parsed.length > 1;
        $("#imIssues", m).innerHTML = `
          <div class="row wrap" style="gap:6px;margin-bottom:8px">
            <button class="fpill ${!codeFilter && levelFilter === "problems" ? "on" : ""}" data-cf="">كل المشاكل <span class="n">${fmtNum(errs + warns)}</span></button>
            ${codeList.map((c) => `<button class="fpill ${codeFilter === c.code ? "on" : ""}" data-cf="${c.code}"><span class="dot ${c.level === "error" ? "bad" : "warn"}" style="box-shadow:none"></span>${esc(c.title)} <span class="n">${fmtNum(c.count)}</span></button>`).join("")}
            <div class="grow"></div>
            <button class="fpill ${levelFilter === "all" ? "on" : ""}" data-lf="all">عرض الكل <span class="n">${fmtNum(tot)}</span></button>
          </div>
          ${!rows.length ? `<div class="chk-clean">${icon("check")} ${tot ? "مفيش مشاكل — الشيت جاهز للاستيراد" : "مفيش معتمرين في الملفات"}</div>` : `
          <div class="table-wrap" style="max-height:44vh;border:1px solid var(--border);border-radius:10px">
          <table class="tbl"><thead><tr><th>#</th>${multi ? "<th>الملف</th>" : ""}<th>الاسم</th><th>الجنس</th><th>الجواز</th><th>التأشيرة</th><th>الإيميل</th><th>المشاكل</th></tr></thead>
          <tbody>${shown.map((x) => `<tr class="${issueLevel(x.p.issues) === "error" ? "row-err" : ""}">
            <td class="c-idx">${x.pi + 1}</td>${multi ? `<td class="small ellipsis" style="max-width:110px">${esc(parsed[x.fi].filename)}</td>` : ""}
            <td><input class="cell-in" data-ed="name" data-k="${x.fi}:${x.pi}" value="${esc(x.p.name)}"></td>
            <td><button class="badge g-${x.p.gender === "female" ? "female" : "male"}" data-tg="${x.fi}:${x.pi}" title="اضغط للتبديل" style="border:0;cursor:pointer">${x.p.gender === "female" ? "أنثى" : "ذكر"}</button></td>
            <td><input class="cell-in mono" data-ed="passport" data-k="${x.fi}:${x.pi}" value="${esc(x.p.passport)}"></td>
            <td><input class="cell-in mono" data-ed="visa" data-k="${x.fi}:${x.pi}" value="${esc(x.p.visa)}"></td>
            <td><input class="cell-in ltr" data-ed="email" data-k="${x.fi}:${x.pi}" value="${esc(x.p.email_raw || x.p.email || "")}" placeholder="إيميل المكتب"></td>
            <td class="iss-cell">${issueBadges(x.p.issues) || `<span class="small" style="color:var(--success)">✓ سليم</span>`}</td></tr>`).join("")}</tbody></table></div>
          ${rows.length > shown.length ? `<div class="small muted">معروض أول ${shown.length} من ${rows.length}</div>` : ""}
          <div class="small muted" style="margin-top:6px">${icon("edit", "sm")} تقدر تصحح الاسم والجواز والتأشيرة والإيميل والجنس من هنا مباشرة — الفحص بيتعاد تلقائياً.</div>`}`;
        $$("[data-cf]", m).forEach((b) => b.addEventListener("click", () => { codeFilter = b.dataset.cf; levelFilter = "problems"; draw(); }));
        $$("[data-lf]", m).forEach((b) => b.addEventListener("click", () => { levelFilter = "all"; codeFilter = ""; draw(); }));
        const get = (k) => { const [fi, pi] = k.split(":").map(Number); return parsed[fi].pilgrims[pi]; };
        $$("[data-ed]", m).forEach((inp) => inp.addEventListener("change", () => {
          const p = get(inp.dataset.k), f = inp.dataset.ed, v = inp.value.trim();
          if (f === "email") { p.email_raw = v; p.email = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v) ? v : ""; }
          else if (f === "passport") p.passport = v.toUpperCase().replace(/\s/g, "");
          else if (f === "visa") p.visa = v.replace(/\s/g, "");
          else p[f] = v;
          revalidateSoon();
        }));
        $$("[data-tg]", m).forEach((b) => b.addEventListener("click", () => {
          const p = get(b.dataset.tg);
          p.gender = p.gender === "female" ? "male" : "female"; p.gender_manual = true;
          revalidateSoon();
        }));
        const skip = $("#imSkip", m).checked;
        const n = skip ? tot - errs : tot;
        $("#imOk", m).disabled = !n;
        $("#imOk", m).innerHTML = `${icon("check", "sm")} استيراد ${fmtNum(n)}${skip && errs ? ` (تخطي ${fmtNum(errs)})` : ""}`;
      };

      $("#imSkip", m).addEventListener("change", draw);
      $("#imMode", m).addEventListener("change", () => { $("#imMailField", m).style.display = $("#imMode", m).value === "append" ? "none" : ""; revalidate(); });
      $("#imMail", m).addEventListener("change", (e) => {
        if (e.target.value === "__new") { e.target.value = ""; addMailModal(async () => { await refreshSummaryNow(); $("#imMail", m).innerHTML = mailOptions(S.mail[S.mail.length - 1]?.id); revalidate(); }); return; }
        revalidate();
      });
      $("#imMailField", m).style.display = $("#imMode", m).value === "append" ? "none" : "";
      if ($("#imMode", m).value === "append" || $("#imMail", m).value) revalidate(); else draw();

      $("#imOk", m).addEventListener("click", async () => {
        const mode = $("#imMode", m).value;
        const mail = $("#imMail", m).value;
        const skip = $("#imSkip", m).checked;
        $("#imOk", m).disabled = true;
        let added = 0, dups = 0, skipped = 0, lastBatch = null, warnLeft = 0;
        for (let i = 0; i < parsed.length; i++) {
          const f = parsed[i];
          let items = f.pilgrims;
          if (skip) { const keep = items.filter((p) => issueLevel(p.issues) !== "error"); skipped += items.length - keep.length; items = keep; }
          if (!items.length) continue;
          let bid = curBatch?.id;
          if (mode === "new") {
            const b = await api("/api/batches", { method: "POST", body: { name: (f.name || "").trim() || "فوج جديد", mail_account_id: mail && mail !== "__new" ? Number(mail) : null } });
            bid = b.id;
          }
          const r = await api(`/api/batches/${bid}/pilgrims`, { method: "POST", body: items });
          added += r.added; dups += r.duplicates; lastBatch = bid;
          warnLeft += (r.check?.warnings || 0) + (r.check?.errors || 0);
        }
        close();
        toast(`تم استيراد ${fmtNum(added)} معتمر${skipped ? ` — اتخطى ${fmtNum(skipped)} فيهم أخطاء` : ""}${dups ? ` — ${fmtNum(dups)} مكرر` : ""}`, "success", 6000);
        if (warnLeft) setTimeout(() => toast(`${fmtNum(warnLeft)} معتمر عليهم ملاحظات — شوف فلتر «فيها مشاكل»`, "warning", 6000), 400);
        if (lastBatch) { S.batchId = lastBatch; localStorage.setItem("nusuk_batch", lastBatch); }
        await refreshSummaryNow();
        if (S.page !== "pilgrims") setPage("pilgrims"); else renderPilgrimsPage();
      });
    },
  });
}

// السحب والإفلات لملفات الإكسيل على الصفحة
document.addEventListener("dragover", (e) => { if (e.dataTransfer?.types?.includes("Files")) e.preventDefault(); });
document.addEventListener("drop", (e) => {
  const files = Array.from(e.dataTransfer?.files || []).filter((f) => /\.(xlsx|xls|csv)$/i.test(f.name));
  if (!files.length) return;
  e.preventDefault();
  _importTarget = null;
  parseAndPreview(files);
});

function pilgrimModal(p = null) {
  const edit = !!p;
  const v = (k) => esc(p ? p[k] || "" : "");
  openModal({
    title: edit ? `تعديل — ${esc(pName(p))}` : "إضافة معتمر",
    body: `<div class="form-grid">
      <div class="field full"><label>الاسم</label><input class="input" id="pmName" value="${v("name")}"></div>
      <div class="field"><label>رقم الجواز *</label><input class="input ltr" id="pmPass" value="${v("passport")}"></div>
      <div class="field"><label>رقم التأشيرة *</label><input class="input ltr" id="pmVisa" value="${v("visa")}"></div>
      <div class="field"><label>الإيميل</label><input class="input ltr" id="pmEmail" value="${v("email")}" placeholder="اتركه فارغاً لاستخدام إيميل المكتب"></div>
      <div class="field"><label>الجنس</label><select class="input" id="pmGender">
        ${edit ? "" : `<option value="auto">تلقائي من الاسم</option>`}
        <option value="male" ${p?.gender === "male" ? "selected" : ""}>ذكر</option><option value="female" ${p?.gender === "female" ? "selected" : ""}>أنثى</option></select></div>
      <div class="field"><label>الجنسية</label><input class="input" id="pmNat" value="${v("nationality")}" placeholder="جنسية الفوج"></div>
      <div class="field"><label>الدور</label><select class="input" id="pmRole"><option value="">تلقائي</option><option value="leader" ${p?.force_role === "leader" ? "selected" : ""}>رئيسي (يبدأ مجموعة جديدة)</option></select></div>
    </div>`,
    foot: `<button class="btn" data-close>إلغاء</button><button class="btn primary" id="pmOk">${edit ? "حفظ" : "إضافة"}</button>`,
    onMount: (m, close) => $("#pmOk", m).addEventListener("click", async () => {
      const body = {
        name: $("#pmName", m).value.trim(), passport: $("#pmPass", m).value.trim(), visa: $("#pmVisa", m).value.trim(),
        email: $("#pmEmail", m).value.trim(), nationality: $("#pmNat", m).value.trim() || null, force_role: $("#pmRole", m).value || "",
      };
      const g = $("#pmGender", m).value;
      if (!body.passport || !body.visa) return toast("الجواز والتأشيرة مطلوبين", "warning");
      if (body.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(body.email)) return toast("الإيميل غير صالح", "warning");
      if (edit) {
        if (g !== p.gender) body.gender = g;
        await api(`/api/pilgrims/${p.id}`, { method: "PATCH", body });
      } else {
        if (g !== "auto") { body.gender = g; body.gender_manual = true; }
        const r = await api(`/api/batches/${S.batchId}/pilgrims`, { method: "POST", body: [body] });
        if (r.duplicates) return toast("الجواز موجود بالفعل في الفوج", "warning");
      }
      close(); toast(edit ? "تم الحفظ" : "تمت الإضافة", "success");
      await loadPilgrims(); renderTable(); renderToolbarCounts(); refreshSummary();
    }),
  });
}

function addMailModal(onSaved) {
  openModal({
    title: "إضافة إيميل OTP",
    body: `<div class="stack">
      <div class="field"><label>الإيميل (Gmail)</label><input class="input ltr" id="amEmail" placeholder="office@gmail.com"></div>
      <div class="field"><label>كلمة مرور التطبيقات (App Password)</label><input class="input ltr" id="amPass" type="password" placeholder="xxxx xxxx xxxx xxxx">
        <div class="hint">من حساب جوجل ← الأمان ← التحقق بخطوتين ← كلمات مرور التطبيقات. مش كلمة سر الإيميل العادية.</div></div>
      <div class="field"><label>اسم مختصر (اختياري)</label><input class="input" id="amLabel" placeholder="إيميل المكتب الرئيسي"></div>
      <div id="amResult" class="small"></div></div>`,
    foot: `<button class="btn" data-close>إلغاء</button><button class="btn" id="amTest">${icon("shield", "sm")} اختبار الدخول</button><button class="btn primary" id="amOk">حفظ</button>`,
    onMount: (m, close) => {
      const vals = () => ({ email: $("#amEmail", m).value.trim(), app_password: $("#amPass", m).value.replace(/\s/g, ""), label: $("#amLabel", m).value.trim() || null });
      $("#amTest", m).addEventListener("click", async () => {
        const r = $("#amResult", m);
        r.innerHTML = `<span class="muted">جاري الاختبار...</span>`;
        const t = await api("/api/mail-accounts/test", { method: "POST", body: vals() });
        r.innerHTML = t.ok ? `<span style="color:var(--success)">✓ الدخول ناجح (${fmtNum(t.messages)} رسالة في الوارد)</span>` : `<span style="color:var(--danger)">✗ ${esc(t.error)}</span>`;
      });
      $("#amOk", m).addEventListener("click", async () => {
        const body = vals();
        if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(body.email) || !body.app_password) return toast("أدخل الإيميل وكلمة مرور التطبيقات", "warning");
        const r = await api("/api/mail-accounts", { method: "POST", body });
        close(); toast("تم حفظ الإيميل", "success");
        S.mail = await api("/api/mail-accounts");
        onSaved && onSaved(r.id);
      });
    },
  });
}

/* =========================================================
   ERROR INTELLIGENCE + DATA ISSUES
   ========================================================= */
const ACTION_LABEL = { retry: "إعادة المحاولة", recover: "استرجاع + فحص الروضة", edit: "تعديل البيانات", settings: "فتح الإعدادات", emulator: "افحص المحاكيات", none: "" };
const ACTION_ICON = { retry: "refresh", recover: "mosque", edit: "edit", settings: "settings", emulator: "phone" };

function catOf(p) {
  const key = p.error_cat || "unknown";
  return (S.errorKb?.categories || []).find((c) => c.key === key) || { key, title: "خطأ غير مصنف", hint: "", action: "none" };
}

function issuesFlag(p) {
  if (!p.issues?.length || ["completed", "ineligible"].includes(p.status)) return "";
  const lvl = issueLevel(p.issues) === "error" ? "e" : "w";
  const tip = p.issues.map((i) => `• ${i.title}: ${i.text}`).join("\n");
  return `<span class="flag ${lvl}" data-flag="${p.id}" title="${esc(tip)}">${icon(lvl === "e" ? "x" : "alert")}</span>`;
}

function runCatAction(action, ids) {
  if (!ids.length) return;
  if (action === "retry") return startRun("register", ids);
  if (action === "recover") return startRun("recover", ids);
  if (action === "edit") return pilgrimModal(S.pilgrims.find((p) => p.id === ids[0]));
  if (action === "settings") return setPage("settings");
  if (action === "emulator") return setPage("ops");
}

function renderCatBar() {
  const el = $("#catBar");
  if (!el) return;
  if (S.filter === "error") {
    const errs = S.pilgrims.filter((p) => p.status === "error");
    if (!errs.length) { el.innerHTML = ""; return; }
    const groups = {};
    errs.forEach((p) => { const c = catOf(p); (groups[c.key] = groups[c.key] || { c, ids: [] }).ids.push(p.id); });
    const list = Object.values(groups).sort((a, b) => (a.c.key === "unknown") - (b.c.key === "unknown") || b.ids.length - a.ids.length);
    if (S.errCat && !groups[S.errCat]) S.errCat = "";
    const sel = S.errCat ? groups[S.errCat] : null;
    el.innerHTML = `<div class="cat-bar">
      <div class="row wrap" style="gap:6px"><span class="small muted" style="font-weight:700">أسباب الأخطاء:</span>
        <button class="cat-chip ${!S.errCat ? "on" : ""}" data-cat="">الكل <span class="n">${fmtNum(errs.length)}</span></button>
        ${list.map((g) => `<button class="cat-chip ${S.errCat === g.c.key ? "on" : ""} ${g.c.key === "unknown" ? "unknown" : ""}" data-cat="${esc(g.c.key)}">${esc(g.c.title)} <span class="n">${fmtNum(g.ids.length)}</span></button>`).join("")}
      </div>
      ${sel ? `<div class="cat-hint">${icon("info")}<div class="grow">${esc(sel.c.hint || "مفيش شرح للسبب ده لسه.")}</div></div>
        <div class="row wrap">
          ${ACTION_LABEL[sel.c.action] ? `<button class="btn sm primary" id="catAct">${icon(ACTION_ICON[sel.c.action] || "play", "sm")} ${ACTION_LABEL[sel.c.action]}${["retry", "recover"].includes(sel.c.action) ? ` للكل (${fmtNum(sel.ids.length)})` : ""}</button>` : ""}
          <button class="btn sm" id="catSel">${icon("check", "sm")} تحديد الـ ${fmtNum(sel.ids.length)}</button>
          ${sel.c.key === "unknown" ? `<button class="btn sm warn" id="catTeach">${icon("edit", "sm")} علّم البرنامج السبب</button>` : ""}
        </div>` : `<div class="small muted">اختار سبب عشان تشوف شرحه وتحل كل اللي عندهم نفس المشكلة مرة واحدة.</div>`}
    </div>`;
    $$("[data-cat]", el).forEach((b) => b.addEventListener("click", () => { S.errCat = b.dataset.cat; renderTable(); }));
    if (sel) {
      $("#catAct")?.addEventListener("click", () => runCatAction(sel.c.action, sel.ids));
      $("#catSel").addEventListener("click", () => { sel.ids.forEach((i) => S.selected.add(i)); renderTable(); });
      $("#catTeach")?.addEventListener("click", () => teachModal(S.pilgrims.find((p) => p.id === sel.ids[0])));
    }
    return;
  }
  if (S.filter === "issues") {
    const ps = S.pilgrims.filter((p) => p.issues?.length && !["completed", "ineligible"].includes(p.status));
    if (!ps.length) { el.innerHTML = ""; return; }
    const codes = {};
    ps.forEach((p) => p.issues.forEach((i) => { (codes[i.code] = codes[i.code] || { i, ids: [] }).ids.push(p.id); }));
    const list = Object.values(codes).sort((a, b) => (a.i.level !== b.i.level ? (a.i.level === "error" ? -1 : 1) : b.ids.length - a.ids.length));
    if (S.issueCode && !codes[S.issueCode]) S.issueCode = "";
    const sel = S.issueCode ? codes[S.issueCode] : null;
    const errN = ps.filter((p) => issueLevel(p.issues) === "error").length;
    el.innerHTML = `<div class="cat-bar">
      <div class="row wrap" style="gap:6px"><span class="small muted" style="font-weight:700">مشاكل البيانات:</span>
        <button class="cat-chip ${!S.issueCode ? "on" : ""}" data-ic="">الكل <span class="n">${fmtNum(ps.length)}</span></button>
        ${list.map((g) => `<button class="cat-chip ${S.issueCode === g.i.code ? "on" : ""}" data-ic="${g.i.code}"><span class="dot ${g.i.level === "error" ? "bad" : "warn"}" style="box-shadow:none"></span>${esc(g.i.title)} <span class="n">${fmtNum(g.ids.length)}</span></button>`).join("")}
        <div class="grow"></div><button class="btn sm" id="reCheck">${icon("shield", "sm")} فحص الفوج من جديد</button>
      </div>
      <div class="cat-hint">${icon("info")}<div class="grow">${errN ? `<b style="color:var(--danger)">${fmtNum(errN)} معتمر عندهم أخطاء بتمنع تسجيلهم</b> — هيتخطوا تلقائياً لحد ما تصلحهم. ` : ""}التحذيرات مش بتمنع التسجيل، بس راجعها.
        ${sel ? `<br>${esc(sel.i.title)}: ${esc(sel.i.text)}` : ""}</div></div>
      ${sel ? `<div class="row wrap">
        <button class="btn sm" id="icSel">${icon("check", "sm")} تحديد الـ ${fmtNum(sel.ids.length)}</button>
        ${sel.i.code === "gender_guess" ? `<button class="btn sm primary" id="icGender">${icon("check", "sm")} الجنس الحالي صح — اعتمده للكل</button>` : ""}
        ${sel.i.code === "exists_done" ? `<button class="btn sm primary" id="icRecover">${icon("mosque", "sm")} استرجاع + فحص روضة للكل</button>` : ""}
        ${["missing_passport", "missing_visa", "bad_passport", "bad_visa", "bad_email", "dup_passport", "dup_visa", "no_name"].includes(sel.i.code) ? `<button class="btn sm primary" id="icEdit">${icon("edit", "sm")} تعديل أول واحد</button>` : ""}
        ${["dup_passport", "dup_visa", "same_batch"].includes(sel.i.code) ? `<button class="btn sm danger-ghost" id="icDel">${icon("trash", "sm")} حذف المكررين (${fmtNum(sel.ids.length)})</button>` : ""}
      </div>` : ""}
    </div>`;
    $$("[data-ic]", el).forEach((b) => b.addEventListener("click", () => { S.issueCode = b.dataset.ic; renderTable(); }));
    $("#reCheck").addEventListener("click", recheckBatch);
    if (sel) {
      $("#icSel").addEventListener("click", () => { sel.ids.forEach((i) => S.selected.add(i)); renderTable(); });
      $("#icGender")?.addEventListener("click", async () => {
        const fem = sel.ids.filter((i) => S.pilgrims.find((p) => p.id === i)?.gender === "female");
        const mal = sel.ids.filter((i) => !fem.includes(i));
        if (fem.length) await bulkAction(fem, "gender", "female");
        if (mal.length) await bulkAction(mal, "gender", "male");
      });
      $("#icRecover")?.addEventListener("click", () => startRun("recover", sel.ids));
      $("#icEdit")?.addEventListener("click", () => pilgrimModal(S.pilgrims.find((p) => p.id === sel.ids[0])));
      $("#icDel")?.addEventListener("click", async () => { if (await confirmBox("حذف المكررين", `حذف ${sel.ids.length} صف مكرر؟ (الصف الأصلي بيفضل)`, "حذف", true)) bulkAction(sel.ids, "delete"); });
    }
    return;
  }
  el.innerHTML = "";
}

async function recheckBatch() {
  if (!S.batchId) return;
  const r = await api(`/api/batches/${S.batchId}/validate`);
  toast(r.errors || r.warnings ? `الفحص: ${fmtNum(r.ok)} سليم · ${fmtNum(r.warnings)} تحذير · ${fmtNum(r.errors)} خطأ` : `الفحص: كل المعتمرين سليمين (${fmtNum(r.ok)}) ✓`, r.errors ? "warning" : "success", 5000);
  await loadPilgrims(); renderTable(); renderToolbarCounts();
}

function issuesModal(p) {
  openModal({
    title: `مشاكل البيانات — ${esc(pName(p))}`,
    body: `<div class="stack">${(p.issues || []).map((i) => `<div class="iss ${i.level === "error" ? "e" : "w"}" style="display:flex;padding:8px 10px">${icon(i.level === "error" ? "x" : "alert", "sm")}<div><b>${esc(i.title)}</b><div style="font-weight:500">${esc(i.text)}</div></div></div>`).join("")}
      <div class="small muted">${issueLevel(p.issues) === "error" ? "المعتمر ده هيتخطى في التسجيل لحد ما المشكلة تتصلح." : "تحذيرات بس — التسجيل هيمشي عادي."}</div></div>`,
    foot: `<button class="btn" data-close>إغلاق</button><button class="btn primary" id="isEdit">${icon("edit", "sm")} تعديل البيانات</button>`,
    onMount: (m, close) => $("#isEdit", m).addEventListener("click", () => { close(); pilgrimModal(p); }),
  });
}

function errorModal(p) {
  const c = catOf(p);
  openModal({
    title: `${esc(c.title)} — ${esc(pName(p))}`,
    body: `<div class="stack">
      <div class="cat-hint">${icon("info")}<div>${esc(c.hint || "مفيش شرح للسبب ده لسه.")}</div></div>
      <div><div class="small muted" style="margin-bottom:4px">رسالة الخطأ الأصلية</div><div class="teach-msg">${esc(p.message || "")}</div></div>
      <div class="row small muted" style="gap:14px"><span>كود: <span class="mono">${esc(p.error_code || "—")}</span></span><span>محاولات: ${fmtNum(p.attempts || 0)}</span>${p.duration ? `<span>المدة: ${fmtDur(p.duration)}</span>` : ""}</div>
      ${p.screenshot ? `<img class="shot-img" style="max-height:46vh" src="${esc(p.screenshot)}" alt="">` : ""}
    </div>`,
    foot: `<button class="btn" id="emTeach" style="margin-inline-end:auto">${icon("edit", "sm")} ${c.key === "unknown" ? "علّم البرنامج السبب" : "السبب غلط؟ علّمه الصح"}</button>
      <button class="btn" data-close>إغلاق</button>
      ${ACTION_LABEL[c.action] ? `<button class="btn primary" id="emAct">${icon(ACTION_ICON[c.action] || "play", "sm")} ${ACTION_LABEL[c.action]}</button>` : ""}`,
    onMount: (m, close) => {
      $("#emTeach", m).addEventListener("click", () => { close(); teachModal(p); });
      $("#emAct", m)?.addEventListener("click", () => { close(); runCatAction(c.action, [p.id]); });
    },
  });
}

async function teachModal(p) {
  if (!p) return;
  const sug = await api(`/api/error-kb/suggest?pid=${p.id}`);
  const cats = (S.errorKb?.categories || []).filter((c) => c.key !== "unknown");
  openModal({
    title: "علّم البرنامج سبب الخطأ",
    body: `<div class="stack">
      <div><div class="small muted" style="margin-bottom:4px">رسالة الخطأ (${esc(pName(p))})</div><div class="teach-msg">${esc(p.message || "")}</div></div>
      <div class="field"><label>لما رسالة الخطأ يكون فيها النص ده...</label>
        <input class="input" id="tPat" value="${esc(sug.pattern)}">
        <div class="hint">اكتب جزء ثابت من الرسالة (من غير أسماء أو أرقام). للمحترفين: ابدأ بـ <span class="mono">re:</span> لـ Regex.</div>
        <div class="match-note" id="tMatch"></div></div>
      <div class="field"><label>...يبقى السبب</label><select class="input" id="tCat">
        ${cats.map((c) => `<option value="${esc(c.key)}" ${c.key === sug.current?.key ? "selected" : ""}>${esc(c.title)}</option>`).join("")}
        <option value="__new">+ سبب جديد...</option></select></div>
      <div class="field hidden" id="tTitleF"><label>اسم السبب الجديد</label><input class="input" id="tTitle" placeholder="مثال: التأشيرة منتهية"></div>
      <div class="field"><label>الشرح — السبب إيه وأعمل إيه؟ (اختياري)</label><textarea class="input" id="tHint" rows="3" placeholder="مثال: التأشيرة دي اتلغت من الشركة، لازم تأشيرة جديدة قبل التسجيل"></textarea></div>
      <div class="field"><label>الإجراء المقترح</label><select class="input" id="tAct">
        <option value="">الافتراضي للسبب ده</option>
        ${Object.entries(ACTION_LABEL).map(([k, v]) => `<option value="${k}">${v || "مفيش إجراء"}</option>`).join("")}</select></div>
    </div>`,
    foot: `<button class="btn" data-close>إلغاء</button><button class="btn primary" id="tSave">${icon("check", "sm")} احفظ واتعلم</button>`,
    onMount: (m, close) => {
      const preview = debounce(async () => {
        const v = $("#tPat", m).value.trim();
        if (v.length < 3) { $("#tMatch", m).innerHTML = ""; return; }
        const r = await api("/api/error-kb/preview", { method: "POST", body: { pattern: v } });
        $("#tMatch", m).innerHTML = r.count ? `<span style="color:var(--success)">✓ هيطابق ${fmtNum(r.count)} خطأ حالي</span>` : `<span style="color:var(--warning)">مش بيطابق أي خطأ حالي — راجع النص</span>`;
      }, 300);
      $("#tPat", m).addEventListener("input", preview);
      preview();
      $("#tCat", m).addEventListener("change", (e) => $("#tTitleF", m).classList.toggle("hidden", e.target.value !== "__new"));
      $("#tSave", m).addEventListener("click", async () => {
        const body = { pattern: $("#tPat", m).value.trim(), category: $("#tCat", m).value, title: $("#tTitle", m).value.trim(), hint: $("#tHint", m).value.trim(), action: $("#tAct", m).value };
        if (body.category !== "__new") body.title = body.title || "";
        const r = await api("/api/error-kb/rules", { method: "POST", body });
        S.errorKb = { categories: r.categories, rules: r.rules };
        close();
        toast(`اتعلمت ✓ — القاعدة طابقت ${fmtNum(r.hits)} خطأ، وهتتطبق على أي خطأ جديد`, "success", 6000);
        await loadPilgrims(); renderTable(); renderToolbarCounts();
      });
    },
  });
}

function renderRulesCard() {
  const el = $("#rulesList");
  if (!el) return;
  const rules = S.errorKb?.rules || [];
  const cats = Object.fromEntries((S.errorKb?.categories || []).map((c) => [c.key, c]));
  el.innerHTML = rules.length ? rules.map((r) => `<div class="rule-item"><div class="grow" style="min-width:0">
      <div class="row wrap" style="gap:6px"><span class="pat">${esc(r.pattern)}</span><span class="muted">←</span><b>${esc(r.title || cats[r.category]?.title || r.category)}</b></div>
      ${r.hint ? `<div class="small muted" style="margin-top:4px">${esc(r.hint)}</div>` : ""}</div>
      <span class="small muted num" title="عدد الأخطاء الحالية المطابقة">${fmtNum(r.hits)} مطابق</span>
      <button class="btn sm icon danger-ghost" data-rdel="${r.id}">${icon("trash", "sm")}</button></div>`).join("")
    : `<div class="small muted">البرنامج لسه ماتعلمش أي سبب منك. من أي خطأ اضغط «علّم البرنامج السبب»، وهو هيفتكره ويطبقه على كل الأخطاء الجاية.</div>`;
  $$("[data-rdel]", el).forEach((b) => b.addEventListener("click", async () => {
    if (!(await confirmBox("حذف القاعدة", "الأخطاء اللي كانت متصنفة بيها هترجع للتصنيف التلقائي.", "حذف", true))) return;
    const r = await api(`/api/error-kb/rules/${b.dataset.rdel}`, { method: "DELETE" });
    S.errorKb = { categories: r.categories, rules: r.rules }; renderRulesCard();
  }));
}

/* =========================================================
   OPERATIONS ROOM
   ========================================================= */
function opsDefaultBatch() {
  const r = S.runner || {};
  if (r.current_pilgrim?.batch_id) return r.current_pilgrim.batch_id;
  if (r.current_run?.batch_ids?.length) return r.current_run.batch_ids[0];
  const q = (r.runs || []).find((x) => x.status === "queued" || x.status === "waiting");
  return q?.batch_ids?.[0] || null;
}

async function loadOps() {
  S.opsPilgrims = S.opsBatchId ? await api(`/api/batches/${S.opsBatchId}/pilgrims`) : [];
}

let _opsRaf;
function scheduleOps() {
  if (S.page !== "ops") return;
  cancelAnimationFrame(_opsRaf);
  _opsRaf = requestAnimationFrame(() => { updateOpsHeader(); updateQueue(); });
}

async function renderOps() {
  const el = $("#page-ops");
  if (!S.batches.find((b) => b.id === S.opsBatchId)) S.opsBatchId = null;
  S.opsBatchId = S.opsBatchId || opsDefaultBatch() || S.batchId || S.batches[0]?.id || null;
  el.innerHTML = `
    <div id="banners" class="stack"></div>
    <section class="card"><div class="card-body" id="opsHeader"></div></section>
    <section class="card room-card">
      <div class="card-head">
        <div class="room-icon">${icon("phone")}</div>
        <div class="card-title" style="font-size:15.5px">غرفة المحاكيين</div>
        <span class="live-tag" id="liveTag"><span class="dot"></span>LIVE</span>
        <div class="grow"></div>
        <button class="btn sm ghost" id="roomCheck" title="فحص اتصال المحاكيين والتطبيق">${icon("heart", "sm")} فحص</button>
        <button class="btn sm ghost" id="roomReset" title="تصفير حالة المجموعة">${icon("refresh", "sm")} تصفير</button>
      </div>
      <div class="room" id="room"></div>
    </section>
    <div class="grid dash">
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("activity")} المعتمر الحالي</div><div class="grow"></div><div class="row" id="liveCtl"></div></div>
        <div class="card-body" id="liveBody"></div>
      </section>
      <div class="stack" style="gap:18px">
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("clock")} الطابور التالي</div><div class="grow"></div><span class="small muted" id="qCount"></span></div>
          <div class="qlist" id="opsQueue"></div>
        </section>
        <section class="card">
          <div class="card-head"><div class="card-title">${icon("check")} آخر النتائج</div></div>
          <div class="qlist" id="opsRecent"></div>
        </section>
      </div>
    </div>
    <section class="card">
      <div class="card-head"><div class="card-title">${icon("info")} سجل المحرك المباشر</div><div class="grow"></div>
        <label class="switch small"><input type="checkbox" id="autoScroll" checked><span class="track"></span><span>تمرير تلقائي</span></label></div>
      <div class="card-body" style="padding:10px"><div class="console" id="console" style="height:260px"></div></div>
    </section>`;
  $("#roomCheck").addEventListener("click", async () => {
    toast("جاري فحص المحاكيين...", "info", 1500);
    const h = await api("/api/health?refresh=true");
    S.health = h; updateRoom(); updateChrome(); updateBanners();
    const bad = Object.values(h.emulators || {}).filter((e) => !e.healthy);
    toast(bad.length ? `${bad.map((e) => e.label).join("، ")}: ${bad.map((e) => e.reason).join(" / ")}` : "المحاكيين متصلين وجاهزين ✓", bad.length ? "warning" : "success");
  });
  $("#roomReset").addEventListener("click", () => openMenu($("#roomReset"), [
    { label: "إغلاق المجموعة (مع تسجيل خروج الرئيسي)", icon: "lock", disabled: !S.engine?.group?.leader_active, action: closeGroupAction },
    { label: "تصفير حالة المجموعة فقط", icon: "refresh", action: async () => {
      if (!(await confirmBox("تصفير الحالة", "سيتم اعتبار المجموعة مغلقة بدون تسجيل خروج من المحاكي. استخدمه فقط لو خرجت الحساب يدوياً.", "تصفير", true))) return;
      const r = await api("/api/reset-state", { method: "POST" }); if (r.message) toast(r.message, "success");
    } },
    { label: "تصفير عدادات البصمة", icon: "finger", action: async () => { await api("/api/reset-state?reset_counters=true", { method: "POST" }); toast("تم تصفير العدادات", "success"); } },
  ]));
  $("#roomReset").setAttribute("data-menu", "");
  const con = $("#console");
  con.innerHTML = S.logs.slice(-300).map(logLine).join("");
  con.scrollTop = con.scrollHeight;
  updateBanners(); updateRoom(); updateLive();
  $("#opsHeader").innerHTML = `<div class="muted">جاري التحميل...</div>`;
  await loadOps();
  updateOpsHeader(); updateQueue();
}

function updateOpsHeader() {
  const el = $("#opsHeader");
  if (!el) return;
  if (!S.batches.length) {
    el.innerHTML = `<div class="empty" style="padding:20px"><div>لا توجد أفواج بعد</div><button class="btn primary" id="opImport">${icon("upload", "sm")} استيراد شيت</button></div>`;
    $("#opImport").addEventListener("click", () => { setPage("pilgrims"); setTimeout(startImport, 200); });
    return;
  }
  const b = S.batches.find((x) => x.id === S.opsBatchId) || {};
  const r = S.runner || {};
  const run = r.current_run;
  const runningHere = run && (run.batch_ids || []).includes(b.id);
  const list = S.opsPilgrims;
  const c = { completed: 0, ineligible: 0, error: 0, pending: 0, queued: 0, processing: 0 };
  list.forEach((p) => { c[p.status] = (c[p.status] || 0) + 1; });
  const total = list.length;
  const left = c.pending + c.queued + c.processing;
  const pct = (n) => (total ? (n / total) * 100 : 0);
  const avg = S.stats.avg_duration || 0;
  const eta = avg && (c.queued + c.processing) ? fmtDur(avg * (c.queued + c.processing)) : "—";
  const opts = S.batches.map((x) => `<option value="${x.id}" ${x.id === b.id ? "selected" : ""}>${esc(x.name)}</option>`).join("");
  let status, ctl;
  if (runningHere) {
    status = r.waiting_network ? `<span class="chip"><span class="dot bad pulse"></span>في انتظار الإنترنت</span>`
      : r.paused ? `<span class="chip"><span class="dot warn"></span>متوقف مؤقتاً</span>`
      : `<span class="chip"><span class="dot ok pulse"></span>${run.kind === "register" ? "تسجيل جاري" : "فحص روضة جاري"} · ${run.done}/${run.total}</span>`;
    ctl = `<button class="btn" id="opPause">${icon(r.paused ? "play" : "pause", "sm")} ${r.paused ? "استئناف" : "إيقاف مؤقت"}</button>
      <button class="btn" id="opStop" ${run.stop_requested ? "disabled" : ""}>${icon("stop", "sm")} ${run.stop_requested ? "سيتوقف بعد الحالي" : "إيقاف بعد الحالي"}</button>
      <button class="btn danger-ghost" id="opAbort">${icon("x", "sm")} إلغاء فوري</button>`;
  } else {
    status = run ? `<span class="chip"><span class="dot warn"></span>يوجد تشغيل لفوج آخر</span>` : `<span class="chip"><span class="dot"></span>متوقف</span>`;
    ctl = `<button class="btn primary" id="opRun" ${c.pending ? "" : "disabled"}>${icon("play", "sm")} تسجيل المنتظرين (${fmtNum(c.pending)})</button>
      <button class="btn" id="opRetry" ${c.error ? "" : "disabled"}>${icon("refresh", "sm")} إعادة الأخطاء (${fmtNum(c.error)})</button>`;
  }
  el.innerHTML = `
    <div class="ops-head">
      <div class="stack" style="gap:8px;min-width:260px">
        <select class="input" id="opBatch" style="height:32px;width:280px">${opts}</select>
        <div class="row wrap">${status}<span class="small muted ltr">${esc(b.mail_email || "")}</span></div>
      </div>
      <div class="ops-stats">
        <div class="ops-stat"><div class="v">${fmtNum(total)}</div><div class="l">الإجمالي</div></div>
        <div class="ops-stat ok"><div class="v">${fmtNum(c.completed)}</div><div class="l">تم بنجاح</div></div>
        <div class="ops-stat inel"><div class="v">${fmtNum(c.ineligible)}</div><div class="l">غير مؤهل</div></div>
        <div class="ops-stat err"><div class="v">${fmtNum(c.error)}</div><div class="l">أخطاء</div></div>
        <div class="ops-stat"><div class="v">${fmtNum(left)}</div><div class="l">متبقي · ${eta}</div></div>
      </div>
    </div>
    <div class="progress" style="margin:14px 0 12px;height:10px"><span class="p-ok" style="width:${pct(c.completed)}%"></span><span class="p-inel" style="width:${pct(c.ineligible)}%"></span><span class="p-err" style="width:${pct(c.error)}%"></span></div>
    <div class="row wrap">${ctl}<div class="grow"></div>
      <button class="btn sm ghost" id="opTable">${icon("users", "sm")} فتح الجدول</button>
      <button class="btn sm ghost" id="opPrint">${icon("print", "sm")} كروت المجموعات</button></div>`;
  $("#opBatch").addEventListener("change", async (e) => { S.opsBatchId = Number(e.target.value); await loadOps(); updateOpsHeader(); updateQueue(); });
  $("#opPause")?.addEventListener("click", () => api(r.paused ? "/api/runs/resume" : "/api/runs/pause", { method: "POST" }));
  $("#opStop")?.addEventListener("click", () => stopRun(false));
  $("#opAbort")?.addEventListener("click", () => stopRun(true));
  $("#opRun")?.addEventListener("click", () => startBatchRun(b.id, "pending"));
  $("#opRetry")?.addEventListener("click", () => startBatchRun(b.id, "failed"));
  $("#opTable").addEventListener("click", () => { S.batchId = b.id; localStorage.setItem("nusuk_batch", b.id); setPage("pilgrims"); });
  $("#opPrint").addEventListener("click", () => window.open(`/api/batches/${b.id}/print`, "_blank"));
}

function ring(cnt, max) {
  const R = 19, C = 2 * Math.PI * R, f = Math.min(1, cnt / (max || 1));
  return `<div class="ring" title="إعادة تشغيل وتغيير البصمة كل ${max} حسابات"><svg viewBox="0 0 46 46"><circle class="bg" cx="23" cy="23" r="${R}"/>
    <circle class="fg" cx="23" cy="23" r="${R}" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - f)}"/></svg><span>${cnt}/${max}</span></div>`;
}

let _roomTimer;
function updateRoom() {
  const el = $("#room");
  if (!el) return;
  const r = S.runner || {};
  const cur = r.current_pilgrim;
  const g = S.engine?.group || {};
  const comps = g.companions || [];
  const max = S.settings.max_companions || 3;
  const fp = S.settings.fingerprint_every || 5;
  const counters = S.engine?.counters || {};
  const H = S.health?.emulators || {};
  const lastStep = S.steps.length && S.stepsFor === cur?.id ? S.steps[S.steps.length - 1].step : "";
  const stepHtml = (txt) => `<div class="step-now"><span class="spin"></span><span class="ellipsis">${esc(txt || "جاري التنفيذ...")}</span></div>`;
  const busyEmu = cur?.emu || (cur ? (g.leader_active ? "emu2" : "emu1") : null);
  $("#liveTag")?.classList.toggle("on", !!r.current_run);

  const emuCard = (k, inner, opts) => {
    const e = H[k] || {};
    const down = e.connected === false || e.adb_port_open === false;
    const st = down ? "bad" : e.healthy === false ? "warn" : e.connected ? "ok" : "";
    const cnt = counters[k] ?? e.counter ?? 0;
    const showScreen = !!S.roomScreens[k];
    return `<div class="ecard ${opts.cls} ${busyEmu === k ? "active" : ""} ${down ? "down" : ""}">
      <div class="ecard-head">
        <div class="ecard-ico">${icon(opts.icon)}</div>
        <div class="grow" style="min-width:0">
          <div class="ecard-title">${opts.title} <span class="dot ${st}" title="${esc(e.reason || e.screen || "")}"></span></div>
          <div class="ecard-sub ellipsis">${opts.sub} · Index ${e.index ?? "—"}${e.screen ? " · " + esc(e.screen) : ""}</div>
        </div>
        ${ring(cnt, fp)}
      </div>
      <div class="ecard-body">
        ${showScreen ? `<div class="ecard-screen"><img data-rscreen="${k}" src="${S.roomScreens[k] === true ? "" : esc(S.roomScreens[k])}" alt=""></div>` : inner}
      </div>
      <div class="ecard-foot">${icon("finger", "sm")}<span class="grow">بصمة الجهاز · تتغير بعد ${Math.max(0, fp - cnt)} حساب</span>
        <button class="btn xs ghost" data-rshot="${k}" title="${showScreen ? "عرض الخانات" : "عرض شاشة المحاكي"}">${icon(showScreen ? "groups" : "eye", "sm")}</button>
        <button class="btn xs" data-rfp="${k}" ${r.current_run || r.busy ? "disabled title='متاح بعد انتهاء التشغيل'" : ""}>${icon("shuffle", "sm")} تغيير البصمة</button>
      </div>
    </div>`;
  };

  // ---- المحاكي الأول (الرئيسي)
  let lead;
  if (cur && busyEmu === "emu1") {
    lead = `<div class="lead-box working"><div class="lead-avatar">${icon("crown", "lg")}</div>
      <div class="small muted">جاري ${cur.kind === "register" ? "تسجيل" : "استرجاع"} القائد</div>
      <div class="lead-name">${esc(cur.name)}</div>${stepHtml(lastStep)}</div>`;
  } else if (g.leader_active) {
    lead = `<div class="lead-box filled"><div class="lead-avatar">${icon("crown", "lg")}</div>
      <div class="lead-name">${esc(g.leader_name || "")}</div>
      <div class="lead-id">Nusuk ID: ${esc(g.leader_id || "—")}</div>
      <div class="row">${g.leader_gender ? `<span class="badge g-${g.leader_gender}">${g.leader_gender === "female" ? "مجموعة نساء" : "مجموعة رجال"}</span>` : ""}
      ${g.opened_at ? `<span class="small muted">مفتوحة منذ ${fmtDur(Date.now() / 1000 - g.opened_at)}</span>` : ""}</div></div>`;
  } else {
    lead = `<div class="lead-box"><div class="lead-avatar">${icon("user-plus", "lg")}</div>
      <div class="lead-name">في انتظار تسجيل قائد المجموعة</div>
      <div class="lead-id">Nusuk ID: —</div>
      <span class="next-tag">الدور القادم: تسجيل رئيسي</span></div>`;
  }

  // ---- المحاكي الثاني (المرافقين)
  let slots = "";
  for (let i = 0; i < max; i++) {
    const c = comps[i];
    const working = cur && busyEmu === "emu2" && (cur.comp_num || comps.length + 1) === i + 1;
    if (c) slots += `<div class="cslot filled"><span class="n">${i + 1}</span><div class="grow" style="min-width:0"><div class="t ellipsis">${esc(c.name)}</div><div class="id">ID: ${esc(c.id || "—")}</div></div><span class="st">مرتبط ✓</span></div>`;
    else if (working) slots += `<div class="cslot working"><span class="n">${i + 1}</span><div class="grow" style="min-width:0"><div class="t ellipsis">${esc(cur.name)}</div>${stepHtml(lastStep)}</div><span class="st">جاري...</span></div>`;
    else slots += `<div class="cslot"><span class="n">${i + 1}</span><div class="grow"><div class="t">خانة مرافق ${i + 1}</div><div class="id">ID: —</div></div><span class="st">فارغ</span></div>`;
  }

  // ---- خط الربط
  let label, flow = false;
  if (cur && busyEmu === "emu2") { label = `جاري ربط المرافق ${cur.comp_num || comps.length + 1}`; flow = true; }
  else if (cur && busyEmu === "emu1") label = "جاري تجهيز القائد";
  else if (!g.leader_active) label = "في انتظار القائد";
  else if (comps.length >= max) label = "المجموعة مكتملة";
  else label = "جاهز لاستقبال مرافق";

  el.innerHTML =
    emuCard("emu1", lead, { cls: "leader", icon: "crown", title: "محاكي 1", sub: "الرئيسي" }) +
    `<div class="link-col ${flow ? "flow" : ""}"><div class="link-line"></div><div class="link-count">${comps.length}/${max}</div><div class="link-label">${label}</div></div>` +
    emuCard("emu2", slots, { cls: "comp", icon: "users", title: "محاكي 2", sub: "المرافقين" });

  $$("[data-rshot]", el).forEach((b) => b.addEventListener("click", () => {
    const k = b.dataset.rshot;
    if (S.roomScreens[k]) delete S.roomScreens[k]; else S.roomScreens[k] = true;
    updateRoom();
  }));
  $$("[data-rfp]", el).forEach((b) => b.addEventListener("click", async () => {
    const k = b.dataset.rfp;
    const label = k === "emu1" ? "المحاكي الأول" : "المحاكي الثاني";
    if (k === "emu1" && S.engine?.group?.leader_active) return toast("أغلق المجموعة المفتوحة أولاً — الرئيسي مسجل دخول على المحاكي الأول", "warning");
    if (!(await confirmBox("تغيير البصمة", `سيتم إغلاق ${label} وتغيير بصمته (Android ID / MAC / IMEI) ثم تشغيله وفتح نسك. يستغرق حوالي دقيقة.`, "تغيير البصمة"))) return;
    toast(`جاري تغيير بصمة ${label}...`);
    const r2 = await api(`/api/emulators/${k}/restart`, { method: "POST" });
    if (r2.message) toast(r2.message, r2.success ? "success" : "error");
  }));

  clearInterval(_roomTimer);
  if (Object.keys(S.roomScreens).length) {
    const tick = () => {
      if (S.page !== "ops" || document.hidden) return;
      $$("img[data-rscreen]").forEach((img) => {
        const k = img.dataset.rscreen;
        const nu = new Image();
        nu.onload = () => { img.src = nu.src; S.roomScreens[k] = nu.src; };
        nu.src = `/api/emulators/${k}/screen?t=${Date.now()}`;
      });
    };
    tick();
    _roomTimer = setInterval(tick, 2500);
  }
}

function updateQueue() {
  const qEl = $("#opsQueue"), rEl = $("#opsRecent");
  if (!qEl) return;
  const run = S.runner?.current_run;
  const order = new Map((run?.ids || []).map((id, i) => [id, i]));
  const queued = S.opsPilgrims.filter((p) => p.status === "processing" || p.status === "queued")
    .sort((a, b) => (a.status === "processing" ? -1 : b.status === "processing" ? 1 : 0) || ((order.get(a.id) ?? 1e9) - (order.get(b.id) ?? 1e9)) || (a.position - b.position));
  $("#qCount").textContent = queued.length ? `${fmtNum(queued.length)} في الطابور` : "";
  const gBadge = (p) => `<span class="badge g-${p.gender === "female" ? "female" : "male"}">${p.gender === "female" ? "ن" : "ر"}</span>`;
  qEl.innerHTML = queued.length ? queued.slice(0, 8).map((p, i) => `<div class="qitem ${p.status === "processing" ? "now" : ""}">
      <span class="qn">${p.status === "processing" ? "▶" : i}</span>${gBadge(p)}<span class="grow ellipsis" style="font-weight:600">${esc(pName(p))}</span>
      <span class="qm mono">${esc(p.passport)}</span></div>`).join("") + (queued.length > 8 ? `<div class="qitem muted small">+ ${fmtNum(queued.length - 8)} آخرين</div>` : "")
    : `<div class="qitem muted">${S.opsPilgrims.some((p) => p.status === "pending") ? "لا يوجد طابور — اضغط «تسجيل المنتظرين» للبدء" : "لا يوجد معتمرين في الانتظار"}</div>`;
  const recent = S.opsPilgrims.filter((p) => ["completed", "ineligible", "error"].includes(p.status))
    .sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0)).slice(0, 7);
  rEl.innerHTML = recent.length ? recent.map((p) => `<div class="qitem">${statusBadge(p)}<div class="grow" style="min-width:0"><div class="ellipsis" style="font-weight:600">${esc(pName(p))}</div>
      <div class="qm ellipsis" title="${esc(p.message || "")}">${p.status === "error" ? `<b>${esc(catOf(p).title)}</b> · ${esc(p.message || "")}` : esc(p.nusuk_id || "")}${p.role === "leader" ? " · رئيسي" : p.role === "companion" ? ` · مرافق ${p.companion_slot || ""}` : ""}</div></div>
      <span class="qm num">${p.duration ? fmtDur(p.duration) : ""}</span></div>`).join("")
    : `<div class="qitem muted">لا توجد نتائج بعد</div>`;
}

/* =========================================================
   GROUPS PAGE — family cards
   ========================================================= */
let _gFilter = "all";
function groupInfo(g, i, seq, max) {
  const leader = g.members.find((m) => m.role === "leader") || null;
  const comps = g.members.filter((m) => m.role === "companion").sort((a, b) => (a.companion_slot || 99) - (b.companion_slot || 99));
  const gender = g.gender || leader?.gender || "male";
  const flags = [];
  if (g.status !== "open" && comps.length < max) flags.push(`ناقصة ${max - comps.length} مرافق`);
  if (!(g.leader_nusuk_id || leader?.nusuk_id)) flags.push("القائد بدون ID");
  if (comps.some((c) => !c.nusuk_id)) flags.push("مرافق بدون ID");
  if (comps.some((c) => (c.gender || "male") !== gender)) flags.push("جنس مختلف داخل المجموعة");
  const slots = comps.map((c) => c.companion_slot);
  if (slots.some((s, k) => s !== k + 1)) flags.push("ترتيب غير متسلسل");
  return { g, n: i + 1, seq, leader, comps, gender, flags, size: 1 + comps.length };
}

async function renderGroupsPage() {
  const el = $("#page-groups");
  if (!el) return;
  const bid = (S.batches.find((x) => x.id === S.groupsBatchId) && S.groupsBatchId) || S.batchId || S.batches[0]?.id;
  if (S.groupsBatchId !== bid || !S.groups) await loadGroups(bid);
  if (S.page !== "groups") return;
  const b = S.batches.find((x) => x.id === bid);
  const max = S.settings.max_companions || 3;
  const seq = { female: 0, male: 0 };
  const all = S.groups.filter((g) => (g.members || []).length).map((g, i) => {
    const gk = g.gender || "male";
    seq[gk] = (seq[gk] || 0) + 1;
    return groupInfo(g, i, seq[gk], max);
  });
  const cnt = {
    all: all.length, female: all.filter((x) => x.gender === "female").length, male: all.filter((x) => x.gender !== "female").length,
    review: all.filter((x) => x.flags.length).length,
  };
  const complete = all.filter((x) => x.comps.length >= max).length;
  const people = all.reduce((a, x) => a + x.size, 0);
  const list = all.filter((x) => _gFilter === "all" || (_gFilter === "review" ? x.flags.length : _gFilter === "female" ? x.gender === "female" : x.gender !== "female"));
  const opts = S.batches.map((x) => `<option value="${x.id}" ${x.id === bid ? "selected" : ""}>${esc(x.name)}</option>`).join("");
  const crown = `<svg viewBox="0 0 24 24"><path d="M3 8l4.5 4L12 5l4.5 7L21 8l-2 11H5z"/></svg>`;
  const idChip = (id, cls = "") => id ? `<span class="idchip ${cls}" data-copy="${esc(id)}" title="نسخ">${icon("copy", "sm")}${cls ? "" : "ID: "}${esc(id)}</span>` : `<span class="idchip missing">بدون ID</span>`;

  const card = (x) => {
    const g = x.g;
    const email = g.leader_email || x.leader?.used_email || x.leader?.email || "";
    const lname = g.leader_name || (x.leader && pName(x.leader)) || "";
    let rows = x.comps.map((c, k) => `<div class="fam-c"><span class="cn">${k + 1}</span><span class="cname" title="${esc(pName(c))}">${esc(pName(c))}</span>
        ${idChip(c.nusuk_id, "plain")}
        <span class="ctl"><button data-gup="${c.id}" ${k === 0 ? "disabled" : ""} title="لأعلى">${icon("upload")}</button><button data-gdown="${c.id}" ${k === x.comps.length - 1 ? "disabled" : ""} title="لأسفل">${icon("download")}</button>
        <button data-gmove="${c.id}" data-menu title="نقل لمجموعة أخرى">${icon("swap")}</button></span></div>`).join("");
    for (let k = x.comps.length; k < max; k++) rows += `<div class="fam-c vacant"><span class="cn">${k + 1}</span><span>${g.status === "open" ? "في انتظار مرافق..." : "مكان فارغ"}</span></div>`;
    return `<div class="fam ${x.flags.length ? "review" : ""}">
      <div class="fam-top"><span class="fam-tag">${icon("crown", "sm")} مجموعة #${x.n} · ${x.gender === "female" ? "نساء" : "رجال"} (${x.seq})</span>
        ${g.status === "open" ? `<span class="fam-open"><span class="dot ok pulse"></span>مفتوحة</span>` : ""}
        <span class="fam-size ${x.size < max + 1 ? "part" : ""}">${x.size}/${max + 1} أفراد</span></div>
      <div class="fam-lead"><div class="fam-crown">${crown}</div><div class="grow" style="min-width:0">
        <div class="row" style="justify-content:space-between;gap:6px"><span class="fam-role">الأدمن الرئيسي (القائد)</span>${idChip(g.leader_nusuk_id || x.leader?.nusuk_id)}</div>
        <div class="fam-name ellipsis">${esc(lname)}</div></div></div>
      <div class="fam-mail">${icon("mail", "sm")}<span class="mono" title="${esc(email)}">${esc(email || "—")}</span>
        ${email ? `<button class="btn xs" data-copy="${esc(email)}">${icon("copy", "sm")} نسخ الإيميل</button>` : ""}</div>
      <div class="fam-comps">${rows}</div>
      ${x.flags.length ? `<div class="fam-flags">${x.flags.map((f) => `<span>${esc(f)}</span>`).join("")}</div>` : ""}
    </div>`;
  };

  el.innerHTML = `
    <div class="gp-head">
      <div class="grow">
        <div class="gp-title">كروت المجموعات العائلية <span class="gp-count">${fmtNum(all.length)}</span></div>
        <div class="small muted">كل مجموعة مكتملة تتكون من رئيسي (أدمن) + ${max} مرافقين حسب الترتيب الفعلي للتسجيل</div>
      </div>
      <select class="input" id="gBatch" style="width:240px">${opts}</select>
      ${b ? `<button class="btn" id="gFix">${icon("check", "sm")} إصلاح الترتيب</button>
      <button class="btn" id="gExport">${icon("download", "sm")} تصدير Excel</button>
      <button class="btn violet" id="gPrint">${icon("print", "sm")} طباعة الكروت</button>` : ""}
    </div>
    <div class="gp-bar">
      <div class="filters">
        ${[["all", "الكل"], ["female", "النساء"], ["male", "الرجال"], ["review", "تحتاج مراجعة"]].map(([k, t]) => `<button class="fpill ${_gFilter === k ? "on" : ""} ${k === "review" ? "review" : ""}" data-gf="${k}">${t} <span class="n">${fmtNum(cnt[k])}</span></button>`).join("")}
      </div>
      <div class="grow"></div>
      <div class="gp-sum"><span class="ok">مكتملة: <b>${fmtNum(complete)}</b></span>·<span>إجمالي الأفراد بالكروت: <b>${fmtNum(people)}</b></span>·<span class="${cnt.review ? "bad" : ""}">تحتاج مراجعة: <b>${fmtNum(cnt.review)}</b></span></div>
    </div>
    ${list.length ? `<div class="fam-grid">${list.map(card).join("")}</div>`
      : `<div class="card"><div class="empty"><div class="big-icon">${icon("groups", "lg")}</div><div>${all.length ? "لا توجد مجموعات في هذا الفلتر" : "لا توجد مجموعات مسجلة في هذا الفوج بعد"}</div></div></div>`}`;

  $("#gBatch")?.addEventListener("change", async (e) => { await loadGroups(Number(e.target.value)); renderGroupsPage(); });
  $$("[data-gf]", el).forEach((p) => p.addEventListener("click", () => { _gFilter = p.dataset.gf; renderGroupsPage(); }));
  $("#gPrint")?.addEventListener("click", () => window.open(`/api/batches/${bid}/print`, "_blank"));
  $("#gExport")?.addEventListener("click", () => { location.href = `/api/batches/${bid}/export`; });
  $("#gFix")?.addEventListener("click", async () => {
    await api(`/api/batches/${bid}/groups/fix-order`, { method: "POST" });
    toast("تم إعادة ترقيم المرافقين في كل المجموعات", "success");
    await loadGroups(bid); renderGroupsPage();
  });
  $$("[data-copy]", el).forEach((c) => c.addEventListener("click", () => copy(c.dataset.copy)));
  const move = async (pid, body) => { await api(`/api/groups/members/${pid}/move`, { method: "POST", body }); await loadGroups(bid); renderGroupsPage(); };
  $$("[data-gup]", el).forEach((b2) => b2.addEventListener("click", () => move(Number(b2.dataset.gup), { direction: "up" })));
  $$("[data-gdown]", el).forEach((b2) => b2.addEventListener("click", () => move(Number(b2.dataset.gdown), { direction: "down" })));
  $$("[data-gmove]", el).forEach((b2) => b2.addEventListener("click", () => {
    const pid = Number(b2.dataset.gmove);
    const src = all.find((x) => x.comps.some((c) => c.id === pid));
    const targets = all.filter((x) => x !== src && x.comps.length < max);
    if (!targets.length) return toast("لا توجد مجموعة بها مكان فارغ", "warning");
    openMenu(b2, targets.map((t) => ({
      label: `مجموعة #${t.n} · ${t.gender === "female" ? "نساء" : "رجال"} — ${t.comps.length}/${max}${t.gender !== src?.gender ? " ⚠ جنس مختلف" : ""}`,
      icon: "swap",
      action: async () => {
        if (!(await confirmBox("نقل مرافق", "النقل بيغيّر الكارت والطباعة والتصدير بس — <b>الربط الفعلي (طلب الصداقة) في تطبيق نسك مش بيتغير</b>. استخدمه لتصحيح التوزيع على الورق فقط.", "نقل"))) return;
        move(pid, { group_id: t.g.id });
      },
    })));
  }));
}

/* =========================================================
   ACTIVITY PAGE
   ========================================================= */
let _actTab = "feed", _actLevel = "all";
async function renderActivity() {
  const el = $("#page-activity");
  el.innerHTML = `
    <section class="card">
      <div class="card-head">
        <div class="btn-group"><button class="btn sm ${_actTab === "feed" ? "on" : ""}" data-tab="feed">النشاط</button><button class="btn sm ${_actTab === "logs" ? "on" : ""}" data-tab="logs">سجل المحرك التفصيلي</button></div>
        <div class="grow"></div>
        ${_actTab === "feed" ? `<div class="btn-group">${[["all", "الكل"], ["success", "نجاح"], ["warning", "تحذير"], ["error", "أخطاء"]].map(([k, t]) => `<button class="btn sm ${_actLevel === k ? "on" : ""}" data-lvl="${k}">${t}</button>`).join("")}</div>
        <button class="btn sm danger-ghost" id="actClear">${icon("trash", "sm")} مسح</button>` : ""}
      </div>
      <div id="actBody">${_actTab === "feed" ? `<div class="feed" id="feed"></div>` : `<div class="card-body"><div class="console" id="console" style="height:calc(100vh - 230px)"></div></div>`}</div>
    </section>`;
  $$("[data-tab]", el).forEach((b) => b.addEventListener("click", () => { _actTab = b.dataset.tab; renderActivity(); }));
  $$("[data-lvl]", el).forEach((b) => b.addEventListener("click", () => { _actLevel = b.dataset.lvl; renderActivity(); }));
  $("#actClear")?.addEventListener("click", async () => { if (await confirmBox("مسح السجل", "مسح كل سجل النشاط؟", "مسح", true)) { await api("/api/activity", { method: "DELETE" }); S.activity = []; renderFeed(); } });
  if (_actTab === "feed") {
    S.activity = await api("/api/activity?limit=400");
    renderFeed();
  } else {
    const con = $("#console");
    con.innerHTML = S.logs.map(logLine).join("");
    con.scrollTop = con.scrollHeight;
  }
}

function renderFeed() {
  const el = $("#feed");
  if (!el) return;
  const list = S.activity.filter((a) => _actLevel === "all" || a.level === _actLevel);
  const ic = { success: "check", warning: "alert", error: "x", info: "info" };
  el.innerHTML = list.length ? list.map((a) => `<div class="feed-item ${a.level}"><div class="feed-icon">${icon(ic[a.level] || "info", "sm")}</div>
    <div class="grow">${esc(a.message)}</div><div class="feed-time">${fmtDateTime(a.ts)}</div></div>`).join("")
    : `<div class="empty">لا يوجد نشاط</div>`;
}

/* =========================================================
   SETTINGS PAGE
   ========================================================= */
function renderSettings() {
  const el = $("#page-settings");
  const s = S.settings;
  const sw = (id, on, title, desc) => `<div class="set-row"><div class="set-text"><div class="set-title">${title}</div><div class="set-desc">${desc}</div></div>
    <label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span class="track"></span></label></div>`;
  el.innerHTML = `
    <div class="grid two" style="align-items:start">
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("mail")} إيميلات OTP</div><div class="grow"></div><button class="btn sm primary" id="stAddMail">${icon("plus", "sm")} إضافة</button></div>
        <div class="card-body stack" id="mailList"></div>
      </section>
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("lock")} حسابات المعتمرين</div></div>
        <div class="card-body stack">
          <div class="field"><label>كلمة المرور الافتراضية لحسابات نسك</label>
            <div class="row"><input class="input ltr" id="stPass" type="password" placeholder="${s.has_default_password ? "•••••••• (محفوظة — اكتب لتغييرها)" : "غير محددة"}"><button class="btn" id="stPassSave">حفظ</button></div>
            <div class="hint">تُستخدم لكل معتمر ما لم يكن في الشيت عمود «كلمة المرور».</div></div>
          <div class="form-grid">
            <div class="field"><label>الجنسية الافتراضية للأفواج الجديدة</label><input class="input" id="stNat" value="${esc(s.default_nationality || "")}"></div>
            <div class="field"><label>معامل البطء (للأجهزة/الإنترنت البطيء)</label><select class="input" id="stSpeed">
              ${[0.8, 1, 1.25, 1.5, 2, 2.5, 3].map((v) => `<option value="${v}" ${Number(s.speed_multiplier) === v ? "selected" : ""}>${v}x ${v === 1 ? "(عادي)" : v < 1 ? "(أسرع)" : "(أبطأ وأضمن)"}</option>`).join("")}</select></div>
          </div>
        </div>
      </section>
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("shield")} التشغيل والمرونة</div></div>
        <div class="card-body" style="padding-top:4px;padding-bottom:4px">
          ${sw("stWomen", s.women_first, "النساء أولاً", "ترتيب التشغيل داخل الفوج: كل النساء ثم كل الرجال (وكل جنس في مجموعات منفصلة).")}
          ${sw("stCloseEnd", s.close_group_at_end, "إغلاق المجموعة في نهاية التشغيل", "لو مقفول: المجموعة تفضل مفتوحة عشان تقدر تكمّلها بمعتمرين تانيين.")}
          ${sw("stOtpLenient", s.otp_lenient_fallback, "خطة احتياطية لكود OTP", "لو الرسالة مش باسم المعتمر (تحويل بريد)، يقبل أحدث كود بعد ٦٠٪ من المهلة — مع استبعاد أي رسالة لمعتمر آخر معروف.")}
          <div class="set-row"><div class="set-text"><div class="set-title">إعادة المحاولة التلقائية</div><div class="set-desc">عدد مرات إعادة المعتمر تلقائياً عند الأخطاء العابرة (نت ضعيف، تأخر OTP، فصل المحاكي).</div></div>
            <select class="input" id="stRetries" style="width:90px">${[0, 1, 2, 3].map((v) => `<option ${s.retries === v ? "selected" : ""}>${v}</option>`).join("")}</select></div>
          <div class="set-row"><div class="set-text"><div class="set-title">الأصوات والتنبيهات</div><div class="set-desc">نغمة عند النجاح/الخطأ، وإشعار سطح المكتب عند انتهاء التشغيل.</div></div>
            <label class="switch"><input type="checkbox" id="stSound" ${S.muted ? "" : "checked"}><span class="track"></span></label></div>
          <div class="set-row"><div class="set-text"><div class="set-desc">مهلة OTP: ${s.otp_timeout} ث · مهلة المعتمر: ${fmtDur(s.job_timeout)} · إعادة تشغيل المحاكي كل ${s.fingerprint_every} حسابات — تتغير من ملف .env</div></div></div>
        </div>
      </section>
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("edit")} الأخطاء اللي البرنامج اتعلمها</div></div>
        <div class="card-body stack" id="rulesList"></div>
      </section>
      <section class="card">
        <div class="card-head"><div class="card-title">${icon("power")} الصيانة</div></div>
        <div class="card-body" style="padding-top:4px;padding-bottom:4px">
          <div class="set-row"><div class="set-text"><div class="set-title">تصفير حالة المجموعة</div><div class="set-desc">يستخدم لو المحاكي الأول اتقفل يدوياً والمجموعة لسه مسجلة مفتوحة.</div></div><button class="btn warn" id="stReset">تصفير</button></div>
          <div class="set-row"><div class="set-text"><div class="set-title">تصفير عدادات إعادة التشغيل</div><div class="set-desc">يرجع عداد المحاكيين لصفر.</div></div><button class="btn" id="stResetCnt">تصفير العدادات</button></div>
          <div class="set-row"><div class="set-text"><div class="set-title">إعادة تشغيل السيرفر</div><div class="set-desc">البيانات كلها محفوظة؛ أي معتمر كان في الطابور يرجع للانتظار.</div></div><button class="btn" id="stRestart">${icon("refresh", "sm")} إعادة تشغيل</button></div>
          <div class="set-row"><div class="set-text"><div class="set-title">إيقاف السيرفر</div><div class="set-desc">لتشغيله مرة أخرى افتح start.bat</div></div><button class="btn danger-ghost" id="stStop">${icon("power", "sm")} إيقاف</button></div>
        </div>
      </section>
    </div>`;
  renderMailList();
  renderRulesCard();
  const put = (body, msg = "تم الحفظ") => api("/api/settings", { method: "PUT", body }).then((r) => { S.settings = r.settings; toast(msg, "success", 1800); });
  $("#stAddMail").addEventListener("click", () => addMailModal(() => renderMailList()));
  $("#stPassSave").addEventListener("click", () => { const v = $("#stPass").value; if (!v.trim()) return toast("اكتب كلمة المرور", "warning"); put({ default_password: v }, "تم حفظ كلمة المرور").then(() => { $("#stPass").value = ""; renderSettings(); }); });
  $("#stNat").addEventListener("change", (e) => put({ default_nationality: e.target.value.trim() }));
  $("#stSpeed").addEventListener("change", (e) => put({ speed_multiplier: Number(e.target.value) }));
  $("#stWomen").addEventListener("change", (e) => put({ women_first: e.target.checked }));
  $("#stCloseEnd").addEventListener("change", (e) => put({ close_group_at_end: e.target.checked }));
  $("#stOtpLenient").addEventListener("change", (e) => put({ otp_lenient_fallback: e.target.checked }));
  $("#stRetries").addEventListener("change", (e) => put({ retries: Number(e.target.value) }));
  $("#stSound").addEventListener("change", (e) => { S.muted = !e.target.checked; localStorage.setItem("nusuk_muted", S.muted ? "1" : "0"); if (!S.muted) { tone(); if ("Notification" in window) Notification.requestPermission(); } });
  $("#stReset").addEventListener("click", async () => { if (await confirmBox("تصفير الحالة", "سيتم اعتبار المجموعة مغلقة بدون تسجيل خروج من المحاكي. استخدمه فقط لو خرجت الحساب يدوياً.", "تصفير", true)) { const r = await api("/api/reset-state", { method: "POST" }); if (r.message) toast(r.message, "success"); } });
  $("#stResetCnt").addEventListener("click", async () => { const r = await api("/api/reset-state?reset_counters=true", { method: "POST" }); if (r.message) toast("تم تصفير العدادات", "success"); });
  $("#stRestart").addEventListener("click", async () => { const r = await api("/api/server/restart", { method: "POST" }); if (r.success) { toast(r.message, "info"); setTimeout(() => location.reload(), 6000); } });
  $("#stStop").addEventListener("click", async () => { if (await confirmBox("إيقاف السيرفر", "سيتوقف السيرفر واللوحة. لتشغيله مرة أخرى افتح start.bat.", "إيقاف", true)) api("/api/server/stop", { method: "POST" }); });
}

function renderMailList() {
  const el = $("#mailList");
  if (!el) return;
  el.innerHTML = S.mail.length ? S.mail.map((m) => `<div class="acc-item">${icon("mail")}<div class="grow"><div style="font-weight:600" class="ltr" style="text-align:right">${esc(m.email)}</div>
      <div class="small muted">${esc(m.label && m.label !== m.email ? m.label : "")}</div></div>
      <span class="small" data-res="${m.id}"></span>
      <button class="btn sm" data-test="${m.id}">اختبار</button><button class="btn sm icon danger-ghost" data-del="${m.id}">${icon("trash", "sm")}</button></div>`).join("")
    : `<div class="muted small">لم تتم إضافة أي إيميل بعد. أضف إيميل المكتب اللي بتوصله أكواد OTP.</div>`;
  $$("[data-test]", el).forEach((b) => b.addEventListener("click", async () => {
    const r = $(`[data-res="${b.dataset.test}"]`, el);
    r.innerHTML = `<span class="muted">...</span>`;
    const t = await api("/api/mail-accounts/test", { method: "POST", body: { id: Number(b.dataset.test) } });
    r.innerHTML = t.ok ? `<span style="color:var(--success)">✓ يعمل</span>` : `<span style="color:var(--danger)" title="${esc(t.error)}">✗ فشل</span>`;
  }));
  $$("[data-del]", el).forEach((b) => b.addEventListener("click", async () => {
    if (!(await confirmBox("حذف الإيميل", "الأفواج المرتبطة به ستحتاج إيميل جديد.", "حذف", true))) return;
    await api(`/api/mail-accounts/${b.dataset.del}`, { method: "DELETE" });
    S.mail = await api("/api/mail-accounts"); renderMailList();
  }));
}

/* =========================================================
   ROOT
   ========================================================= */
function render() {
  updateChrome();
  if (S.page === "dashboard") renderDashboard();
  else if (S.page === "ops") renderOps();
  else if (S.page === "pilgrims") renderPilgrimsPage();
  else if (S.page === "groups") renderGroupsPage();
  else if (S.page === "activity") renderActivity();
  else if (S.page === "settings") renderSettings();
}

function applyThemeIcon() {
  const dark = document.documentElement.getAttribute("data-theme") === "dark";
  $("#btnTheme").innerHTML = icon(dark ? "sun" : "moon", "sm");
}

async function init() {
  $$(".nav-item").forEach((b) => b.addEventListener("click", () => setPage(b.dataset.page)));
  $("#btnPause").addEventListener("click", () => api(S.runner?.paused ? "/api/runs/resume" : "/api/runs/pause", { method: "POST" }));
  $("#btnStop").addEventListener("click", (e) => openMenu(e.currentTarget, [
    { label: "إيقاف بعد المعتمر الحالي", icon: "stop", action: () => stopRun(false) },
    { label: "إلغاء فوري للمعتمر الحالي", icon: "x", danger: true, action: () => stopRun(true) },
  ]));
  $("#btnStop").setAttribute("data-menu", "");
  $("#btnTheme").addEventListener("click", () => {
    const dark = document.documentElement.getAttribute("data-theme") === "dark";
    document.documentElement.setAttribute("data-theme", dark ? "light" : "dark");
    localStorage.setItem("nusuk_theme", dark ? "light" : "dark");
    applyThemeIcon();
  });
  applyThemeIcon();
  try {
    await bootstrap();
  } catch (e) {
    $("#page-dashboard").innerHTML = `<div class="run-banner bad">${icon("alert")}<span>تعذر الاتصال بالسيرفر. شغّل start.bat ثم حدّث الصفحة.</span></div>`;
    setTimeout(init, 4000);
    return;
  }
  setPage(PAGES[S.page] ? S.page : "dashboard");
  connectSSE();
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select")) return;
    if (e.key === "/" && S.page === "pilgrims") { e.preventDefault(); $("#tSearch")?.focus(); }
    if (e.key === "Escape" && S.selected.size) { S.selected.clear(); renderTable(); }
  });
}

init();
