// Sleep Log phone client. Plain JS, no build step.
// Talks to the FastAPI backend at /api. The token lives in localStorage on the phone.

const $ = (id) => document.getElementById(id);
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

const state = { me: null, baby: null, status: null, timer: null };

// ---------------- API ----------------
async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  const token = store.get("token");
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (form) { payload = new URLSearchParams(form); }
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch(path, { method, headers, body: payload });
  if (res.status === 401 && !form) { logout(); throw new Error("Please log in again"); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => x.msg.replace(/^Value error, /, "")).join("; ") : d || res.statusText);
  }
  return data;
}
const babyPath = (p = "") => `/api/babies/${state.baby.id}/sleep${p}`;
const isParent = () => state.baby?.role === "parent";

// ---------------- formatting (in the baby's timezone) ----------------
const tz = () => state.baby?.timezone || undefined;
const fmtTime = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", timeZone: tz() });
const dayKey = (iso) => new Date(iso).toLocaleDateString("en-CA", { timeZone: tz() }); // YYYY-MM-DD
const fmtDay = (iso) => new Date(iso).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", timeZone: tz() });
function fmtDur(min) {
  const m = Math.max(0, Math.round(min));
  const h = Math.floor(m / 60);
  return h ? `${h}h ${String(m % 60).padStart(2, "0")}m` : `${m}m`;
}
function fmtClock(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}
// <input type=datetime-local> <-> ISO (uses the phone's local timezone)
const toLocalInput = (d) => { const x = new Date(d); x.setMinutes(x.getMinutes() - x.getTimezoneOffset()); return x.toISOString().slice(0, 16); };
const fromLocalInput = (v) => new Date(v).toISOString();

function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 3000);
}

// ---------------- views ----------------
function show(view) {
  for (const v of ["login", "main", "log"]) $(`view-${v}`).hidden = v !== view;
  if (view !== "main") stopTimer();
}

async function boot() {
  if (!store.get("token")) return show("login");
  try { state.me = await api("/api/auth/me"); }
  catch { return show("login"); }
  if (!state.me.babies.length) { show("log"); $("log-list").innerHTML = `<p class="empty">No baby is linked to your account yet.</p>`; return; }
  const saved = store.get("babyId");
  state.baby = state.me.babies.find((b) => b.id === saved) || state.me.babies[0];
  fillBabySelects();
  isParent() ? openMain() : openLog();
}

function fillBabySelects() {
  for (const id of ["baby-select", "baby-select-log"]) {
    const sel = $(id);
    sel.innerHTML = state.me.babies.map((b) => `<option value="${b.id}">${escapeHtml(b.name)}</option>`).join("");
    sel.value = state.baby.id;
    sel.disabled = state.me.babies.length < 2;
  }
}

function logout() { store.del("token"); state.me = state.baby = null; show("login"); }

// ---------------- main screen ----------------
async function openMain() { show("main"); await refreshStatus(); }

async function refreshStatus() {
  try { state.status = await api(babyPath("/status")); }
  catch (e) { toast(e.message); return; }
  renderStatus();
}

function renderStatus() {
  const s = state.status, btn = $("big-btn");
  btn.disabled = false;
  btn.classList.toggle("sleeping", s.is_sleeping);
  $("big-text").textContent = s.is_sleeping ? "WAKE UP" : "SLEEP";
  $("big-icon").textContent = s.is_sleeping ? "☀" : "☾";
  btn.setAttribute("aria-label", s.is_sleeping ? "Stop sleep: baby woke up" : "Start sleep");
  stopTimer();
  const since = s.is_sleeping ? s.current.start_at : s.last_woke_at;
  $("status-label").textContent = s.is_sleeping
    ? `Asleep since ${fmtTime(since)}`
    : since ? `Awake since ${fmtTime(since)}` : "No sleep logged yet";
  if (since) {
    const tick = () => ($("status-timer").textContent = fmtClock(Date.now() - new Date(since)));
    tick(); state.timer = setInterval(tick, 1000);
  } else $("status-timer").innerHTML = "&nbsp;";
}
function stopTimer() { clearInterval(state.timer); state.timer = null; }

async function onBigButton() {
  const btn = $("big-btn");
  btn.disabled = true;
  navigator.vibrate?.(40);
  try {
    if (state.status.is_sleeping) { await api(babyPath("/stop"), { method: "POST" }); toast("Woke up — logged"); }
    else { await api(babyPath("/start"), { method: "POST" }); toast("Sleep started"); }
  } catch (e) { toast(e.message); }
  await refreshStatus(); // also picks up a change made by the other parent
}

// ---------------- log ----------------
async function openLog() {
  show("log");
  $("log-back").hidden = !isParent();
  const list = $("log-list");
  list.innerHTML = `<p class="empty">Loading…</p>`;
  const since = new Date(Date.now() - 30 * 864e5).toISOString();
  let rows;
  try { rows = await api(babyPath(`?since=${encodeURIComponent(since)}&limit=500`)); }
  catch (e) { list.innerHTML = `<p class="empty">${escapeHtml(e.message)}</p>`; return; }
  if (!rows.length) { list.innerHTML = `<p class="empty">No sleep logged in the last 30 days.</p>`; return; }

  const byDay = new Map();
  for (const r of rows) {
    const k = dayKey(r.start_at);
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(r);
  }
  const now = Date.now();
  list.innerHTML = [...byDay.values()].map((items) => {
    const total = items.reduce((t, r) => t + (r.duration_minutes ?? (now - new Date(r.start_at)) / 6e4), 0);
    return `<section class="day">
      <h4><span>${fmtDay(items[0].start_at)}</span><span>${fmtDur(total)} total</span></h4>
      <ul>${items.map((r) => entryHtml(r, now)).join("")}</ul>
    </section>`;
  }).join("");

  if (isParent()) {
    list.querySelectorAll(".entry.editable").forEach((li) =>
      li.addEventListener("click", () => openSheet(rows.find((r) => r.id === li.dataset.id))));
  }
}

function entryHtml(r, now) {
  const ongoing = !r.end_at;
  const dur = ongoing ? (now - new Date(r.start_at)) / 6e4 : r.duration_minutes;
  const editable = isParent() && !ongoing ? "editable" : "";
  const meta = [r.source === "manual" ? "added manually" : null, r.notes ? escapeHtml(r.notes) : null].filter(Boolean).join(" · ");
  return `<li class="entry ${ongoing ? "ongoing" : ""} ${editable}" data-id="${r.id}">
    <span class="range">${fmtTime(r.start_at)} – ${ongoing ? "now" : fmtTime(r.end_at)}</span>
    <span class="dur">${fmtDur(dur)}${ongoing ? " …" : ""}</span>
    ${meta ? `<span class="meta">${meta}</span>` : ""}
  </li>`;
}

// ---------------- manual add / edit ----------------
let editing = null;
function openSheet(entry = null) {
  editing = entry;
  const f = $("manual-form");
  $("manual-title").textContent = entry ? "Edit sleep" : "Add sleep";
  $("manual-delete").hidden = !entry;
  $("manual-error").textContent = "";
  const end = entry ? new Date(entry.end_at) : new Date();
  const start = entry ? new Date(entry.start_at) : new Date(end - 60 * 6e4);
  f.start_at.value = toLocalInput(start);
  f.end_at.value = toLocalInput(end);
  f.end_at.max = toLocalInput(new Date());
  f.notes.value = entry?.notes || "";
  $("manual-dialog").showModal();
}

async function onSaveManual(ev) {
  ev.preventDefault();
  const f = ev.target;
  const body = { start_at: fromLocalInput(f.start_at.value), end_at: fromLocalInput(f.end_at.value), notes: f.notes.value.trim() || null };
  try {
    if (editing) await api(babyPath(`/${editing.id}`), { method: "PATCH", body });
    else await api(babyPath(""), { method: "POST", body });
  } catch (e) { $("manual-error").textContent = e.message; return; }
  $("manual-dialog").close();
  toast(editing ? "Updated" : "Added");
  $("view-log").hidden ? refreshStatus() : openLog();
}

async function onDelete() {
  if (!editing) return;
  const btn = $("manual-delete");
  if (btn.dataset.confirm !== "1") { btn.dataset.confirm = "1"; btn.textContent = "Tap again to delete"; return; }
  btn.dataset.confirm = ""; btn.textContent = "Delete";
  try { await api(babyPath(`/${editing.id}`), { method: "DELETE" }); }
  catch (e) { $("manual-error").textContent = e.message; return; }
  $("manual-dialog").close(); toast("Deleted"); openLog();
}

// ---------------- account ----------------
function openAccount() {
  $("password-form").reset();
  $("password-error").textContent = "";
  $("account-email").textContent = state.me ? `${state.me.display_name} · ${state.me.email}` : "";
  $("account-dialog").showModal();
}

async function onChangePassword(ev) {
  ev.preventDefault();
  const f = ev.target;
  if (f.new_password.value !== f.new_password2.value) {
    $("password-error").textContent = "New passwords don't match";
    return;
  }
  try {
    await api("/api/auth/change-password", {
      method: "POST",
      body: { current_password: f.current_password.value, new_password: f.new_password.value },
    });
  } catch (e) { $("password-error").textContent = e.message; return; }
  $("account-dialog").close();
  toast("Password changed");
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// ---------------- wiring ----------------
$("login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("login-error").textContent = "";
  const fd = new FormData(ev.target);
  try {
    const t = await api("/api/auth/token", { method: "POST", form: { username: fd.get("username"), password: fd.get("password") } });
    store.set("token", t.access_token);
    ev.target.reset();
    await boot();
  } catch (e) { $("login-error").textContent = e.message; }
});
$("big-btn").addEventListener("click", onBigButton);
$("manual-btn").addEventListener("click", () => openSheet());
$("log-btn").addEventListener("click", openLog);
$("log-back").addEventListener("click", openMain);
for (const id of ["account-btn", "account-btn-log"]) $(id).addEventListener("click", openAccount);
$("account-cancel").addEventListener("click", () => $("account-dialog").close());
$("logout-btn").addEventListener("click", () => { $("account-dialog").close(); logout(); });
$("password-form").addEventListener("submit", onChangePassword);
$("manual-form").addEventListener("submit", onSaveManual);
$("manual-cancel").addEventListener("click", () => $("manual-dialog").close());
$("manual-delete").addEventListener("click", onDelete);
for (const id of ["baby-select", "baby-select-log"]) {
  $(id).addEventListener("change", (ev) => {
    state.baby = state.me.babies.find((b) => b.id === ev.target.value);
    store.set("babyId", state.baby.id);
    fillBabySelects();
    $("view-log").hidden ? openMain() : openLog();
  });
}
// Coming back to the app (e.g. the other parent pressed the button) -> refresh.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible" || !state.baby) return;
  if (!$("view-main").hidden) refreshStatus();
  else if (!$("view-log").hidden) openLog();
});

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
boot();
