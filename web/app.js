/* WinSight dashboard - vanilla JS single-page app (hash routing, no build step).
   Labels, formatting and the building blocks shared with the desktop app are in ui.js. */
"use strict";

const view = $("#view");
let pollTimer = null;
let lastHash = null;
let seenIncidents = new Set(JSON.parse(localStorage.getItem("seenIncidents") || "[]"));

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  const token = localStorage.getItem("token");
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(path, { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (res.status === 401 && !path.startsWith("/api/auth")) {
    localStorage.removeItem("token");
    location.hash = "#/login";
    throw new Error("Please log in again");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    // detail: a message, a list of validation errors, or {code, message, ...} that the page handles
    const d = data.detail;
    const obj = d && typeof d === "object" && !Array.isArray(d);
    const err = new Error(Array.isArray(d) ? d.map((x) => x.msg).join("; ") : (obj ? d.message : d) || res.statusText);
    err.status = res.status;
    if (obj) Object.assign(err, { code: d.code, detail: d });
    throw err;
  }
  return data;
}

// Open incidents: the red badge on the Incidents tab.
function setBadge(n) {
  const b = $("#badge");
  b.textContent = n > 9 ? "9+" : String(n);
  b.hidden = !n;
}

// ----------------------------------------------------------------- router --
const routes = [
  [/^#\/login$/, viewLogin, false], [/^#\/register$/, viewRegister, false],
  [/^#\/$/, viewDevices, true], [/^#\/device\/(\w+)$/, viewDevice, true],
  [/^#\/incidents$/, viewIncidents, true], [/^#\/incident\/(\w+)$/, viewIncident, true],
  [/^#\/settings$/, viewSettings, true],
];
const TAB_OF = { "": "devices", device: "devices", incidents: "incidents", incident: "incidents", settings: "settings" };

async function route() {
  clearInterval(pollTimer);
  const hash = location.hash || "#/";
  const authed = !!localStorage.getItem("token");
  document.body.classList.toggle("authed", authed);
  $("#nav").hidden = !authed;
  $("#account").hidden = !authed;
  const tab = TAB_OF[hash.split("/")[1] || ""];
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
  const changed = hash !== lastHash;
  lastHash = hash;
  for (const [re, fn, needsAuth] of routes) {
    const m = hash.match(re);
    if (!m) continue;
    if (needsAuth && !authed) return (location.hash = "#/login");
    if (changed) window.scrollTo(0, 0);
    const slow = changed ? setTimeout(() => { view.innerHTML = SKELETON; }, 180) : null;
    try {
      await fn(...m.slice(1));
      if (changed) enter(view);
    } catch (e) {
      view.innerHTML = `<div class="card">${emptyState("alert", "Something went wrong", esc(e.message))}</div>`;
    } finally {
      clearTimeout(slow);
    }
    return;
  }
  location.hash = authed ? "#/" : "#/login";
}
window.addEventListener("hashchange", route);
$("#logout").addEventListener("click", () => {
  localStorage.removeItem("token");
  location.hash = "#/login";
});

// ------------------------------------------------------------------- auth --
function authForm(register) {
  view.innerHTML = `
    <div class="auth">
      <div class="auth-brand"><img src="/static/icon.svg" alt="">
        <h1>WinSight</h1><p>See why your PC slows down, and fix it before it does.</p></div>
      <div class="card">
        <h2>${register ? "Create your account" : "Welcome back"}</h2>
        <form id="f">
          ${register ? '<label>Name <input name="name" autocomplete="name"></label>' : ""}
          <label>Email <input name="email" type="email" required autocomplete="email"></label>
          <label>Password <input name="password" type="password" required minlength="8"
            autocomplete="${register ? "new-password" : "current-password"}"></label>
          <button class="primary block">${register ? "Create account" : "Log in"}</button>
        </form>
        <div id="google" class="google" hidden><div class="or">or</div><div id="gbtn"></div></div>
      </div>
      <p>${register ? 'Have an account? <a href="#/login">Log in</a>' : 'New here? <a href="#/register">Create an account</a>'}</p>
    </div>`;
  $("#f").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.target));
    try {
      const r = await api(register ? "/api/auth/register" : "/api/auth/login", { method: "POST", body });
      localStorage.setItem("token", r.access_token);
      location.hash = "#/";
    } catch (err) {
      toast(err.message);
    }
  });
  googleButton(register);
}
// Function declarations (not const) so the routes table above can reference them.
function viewLogin() { return authForm(false); }
function viewRegister() { return authForm(true); }

// ----------------------------------------------------- Sign in with Google --
// Google's own button (Google Identity Services). Google's script is loaded only when the login or
// sign-up page is shown, and only if the server has Google sign-in set up. The ID token goes to the
// same server check as the Android app: POST /api/auth/google.
let googleClientId = null; // the client id Google's script was set up with
function loadGoogleScript() {
  loadGoogleScript.loading ??= new Promise((resolve, reject) => {
    const s = Object.assign(document.createElement("script"),
      { src: "https://accounts.google.com/gsi/client", async: true });
    s.onload = resolve;
    s.onerror = () => { loadGoogleScript.loading = null; s.remove(); reject(new Error("Google sign-in did not load")); };
    document.head.append(s);
  });
  return loadGoogleScript.loading;
}

async function googleButton(register) {
  const box = $("#google");
  try {
    const { google_client_id: id } = await api("/api/config");
    if (!id) return;
    if (!window.google?.accounts?.id) await loadGoogleScript();
    if (!box.isConnected) return; // the page changed while Google's script loaded
    if (googleClientId !== id) {
      google.accounts.id.initialize({ client_id: id, callback: (r) => googleSignIn(r.credential), ux_mode: "popup" });
      googleClientId = id;
    }
    box.hidden = false;
    google.accounts.id.renderButton($("#gbtn"), {
      type: "standard", size: "large", shape: "pill", logo_alignment: "left",
      theme: matchMedia("(prefers-color-scheme: dark)").matches ? "filled_black" : "outline",
      text: register ? "signup_with" : "signin_with",
      width: Math.min(400, Math.max(200, Math.floor(box.clientWidth))),
    });
  } catch {
    box.hidden = true; // offline, or Google blocked by the browser or network: the password form still works
  }
}

// Returns true once signed in. An existing account with the same email asks for its password once.
async function googleSignIn(idToken, password) {
  try {
    const r = await api("/api/auth/google", { method: "POST", body: { id_token: idToken, ...(password ? { password } : {}) } });
    localStorage.setItem("token", r.access_token);
    location.hash = "#/";
    return true;
  } catch (err) {
    if (err.code === "password_required" && !password) connectGoogleDialog(idToken, err.detail.email);
    else toast(err.message);
    return false;
  }
}

function connectGoogleDialog(idToken, email) {
  const close = openModal(`<div class="card" role="dialog" aria-modal="true" aria-labelledby="gt">
    <h2 id="gt">Connect Google to your account</h2>
    <p class="sub">A WinSight account already uses <b>${esc(email)}</b>. Enter its WinSight password once
      to connect your Google account. After that, Sign in with Google is enough.</p>
    <form id="gf">
      <label>WinSight password <input name="password" type="password" required autocomplete="current-password"></label>
      <div class="actions"><button type="button" id="gcancel">Cancel</button>
        <button class="primary" id="gconnect">Connect</button></div>
    </form></div>`);
  $("#gcancel").addEventListener("click", close);
  $("#gf input").focus();
  $("#gf").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#gconnect").disabled = true;
    if (await googleSignIn(idToken, new FormData(e.target).get("password"))) close();
    else if ($("#gconnect")) $("#gconnect").disabled = false; // wrong password: try again
  });
}

// ---------------------------------------------------------------- devices --
async function viewDevices() {
  const render = async () => {
    const [devices, open] = await Promise.all([api("/api/devices"), api("/api/incidents?status=open&limit=20")]);
    notifyNew(open);
    setBadge(open.length);
    const names = Object.fromEntries(devices.map((d) => [d.id, d.name]));
    const byDevice = {};
    for (const i of open) byDevice[i.device_id] ??= i;
    const looks = devices.map((d) => [d, health({ state: d.state, online: d.online, risk: d.risk,
      programs: d.status?.programs, incident: byDevice[d.id], lastSeen: d.last_seen })]);
    const online = devices.filter((d) => d.online).length;
    const attention = looks.filter(([, h]) => h.tone === "warn" || h.tone === "bad").length;
    view.innerHTML = `
      <div class="page-head"><div><h1>Devices</h1>
        <p class="lede">${devices.length ? `${online} of ${plural(devices.length, "PC")} online · ${attention
          ? `${attention} need${attention === 1 ? "s" : ""} attention` : "all healthy"}` : "Watch your Windows PCs from anywhere."}</p></div>
        <a class="btn" href="#/settings">${icon("plus")}Add a PC</a></div>
      ${open.length ? `<section class="card"><div class="card-head"><h2>${icon("alert")}Needs attention</h2>
        ${chip("open", `${open.length} open`)}</div><div class="list">${incidentRows(open, { names })}</div></section>` : ""}
      ${devices.length ? `<div class="devices">${looks.map(([d, h]) => deviceCard(d, h)).join("")}</div>`
        : `<div class="card">${emptyState("laptop", "No PCs yet", "Install WinSight on a Windows PC and link it with a one-time code.",
          `<a class="btn primary" href="#/settings">${icon("plus")}Add your first PC</a>`)}</div>`}`;
  };
  await render();
  pollTimer = setInterval(() => render().catch(() => {}), 10000);
}

// A laptop or a desktop PC, going by its name (the agent does not report the case type).
const pcIcon = (d) => (/lap|book|note/i.test(`${d.name} ${d.hostname}`) ? "laptop" : "pc");

function deviceCard(d, h) {
  const s = d.status || {};
  return `
    <a class="card device tone-${h.tone}" href="#/device/${esc(d.id)}">
      <div class="device-top">${tile(pcIcon(d))}
        <div><div class="device-name">${esc(d.name)}</div>
          <div class="device-meta">${d.online ? `<span class="live">Live</span> · ` : ""}seen ${esc(ago(d.last_seen))}</div></div>
        ${toneChip(h)}</div>
      <div class="device-say"><b>${esc(h.title)}</b><span>${esc(h.text)}</span></div>
      ${meters([["CPU", s.cpu_pct], ["Memory", s.mem_pct], ["Disk", s.disk_busy_pct]], true)}
    </a>`;
}

async function viewDevice(id) {
  const render = async () => {
    const [d, snaps, incs, cmds] = await Promise.all([
      api(`/api/devices/${id}`), api(`/api/devices/${id}/snapshots?minutes=60`),
      api(`/api/incidents?device_id=${id}&limit=10`), api(`/api/devices/${id}/commands`)]);
    const s = d.status || {};
    const procs = s.top_processes || [], progs = s.programs || [], paused = s.suspended || [];
    const open = incs.find((i) => i.status === "open" || i.status === "acknowledged");
    const h = health({ state: d.state, online: d.online, risk: d.risk, programs: progs, incident: open, lastSeen: d.last_seen });
    const t1 = d.online ? Date.now() / 1000 : (snaps[snaps.length - 1]?.ts || Date.now() / 1000);
    view.innerHTML = `
      <a class="back" href="#/">${icon("back")}Devices</a>
      <div class="page-head"><div><h1>${esc(d.name)}</h1></div>${toneChip(h)}</div>
      <section class="card status-card tone-${h.tone}">
        <div class="hero">${tile(h.icon)}<div><div class="hero-title">${esc(h.title)}</div>
          <div class="hero-text">${esc(h.text)}${open ? ` <a href="#/incident/${esc(open.id)}">See why</a>` : ""}</div></div></div>
        ${meters([["CPU", s.cpu_pct], ["Memory", s.mem_pct], ["Commit", s.commit_pct], ["Disk", s.disk_busy_pct],
          ["Slowdown risk", d.risk == null ? null : d.risk * 100, h.tone]])}
        <div>${snaps.length > 1 ? lineChart({ t0: t1 - 3600, t1, height: 150,
          axis: d.online ? ["1 h ago", "30 min ago", "now"] : [clock(t1 - 3600), clock(t1 - 1800), clock(t1)],
          label: "CPU, memory and slowdown risk over the last hour", series: [
            { key: "cpu_pct", label: "CPU", color: "var(--s-cpu)", rows: snaps },
            { key: "mem_pct", label: "Memory", color: "var(--s-mem)", rows: snaps },
            { key: "risk", label: "Risk", color: "var(--s-risk)", rows: snaps, scale: 100 }] })
          : '<p class="muted small">The chart appears after a few heartbeats.</p>'}</div>
        <div class="facts"><span>${esc(d.os || "Windows")}</span><span>${esc(d.hostname)}</span><span>agent ${esc(d.agent_version)}</span>
          <span>${d.online ? '<span class="live">Live</span> · ' : ""}updated ${esc(ago(d.last_seen))}</span></div>
      </section>
      <div class="cols">
        <div>
          <section class="card"><div class="card-head"><h2>${icon("chart")}Busiest programs</h2></div>
            ${progs.length ? `${programList(progs)}${adminNote(progs)}
              <details><summary>Individual processes</summary>${procTable(procs)}</details>` : procTable(procs)}
          </section>
        </div>
        <div>
          ${pausedCard(paused)}
          ${networkCard(s.net_sent_bps, s.net_recv_bps, s.top_network)}
          <section class="card"><div class="card-head"><h2>${icon("bell")}Recent incidents</h2>
            <a class="small" href="#/incidents">All</a></div>
            ${incs.length ? `<div class="list">${incidentRows(incs.slice(0, 5))}</div>` : '<p class="muted">None so far.</p>'}</section>
          ${cmds.length ? `<section class="card"><div class="card-head"><h2>${icon("bolt")}Remote actions</h2></div>${commandList(cmds.slice(0, 6))}</section>` : ""}
        </div>
      </div>
      <div class="foot"><button class="quiet red sm" id="del">${icon("trash")}Remove this device</button></div>`;
    bindCharts(view);
    view.querySelectorAll("[data-proc]").forEach((b) =>
      b.addEventListener("click", () => actionDialog(id, procs[+b.dataset.proc], null)));
    view.querySelectorAll("[data-prog]").forEach((b) =>
      b.addEventListener("click", () => actionDialog(id, progs[+b.dataset.prog], null)));
    view.querySelectorAll("[data-resume]").forEach((b) =>
      b.addEventListener("click", () => actionDialog(id, paused[+b.dataset.resume], null, "resume")));
    view.querySelectorAll("[data-end]").forEach((b) =>
      b.addEventListener("click", () => actionDialog(id, paused[+b.dataset.end], null, "terminate")));
    $("#del").addEventListener("click", async () => {
      if (!confirm(`Remove ${d.name}? The agent will stop reporting.`)) return;
      await api(`/api/devices/${id}`, { method: "DELETE" });
      location.hash = "#/";
    });
  };
  await render();
  // refresh in place, but not while a dialog is open or a list is expanded
  pollTimer = setInterval(() => { if ($("#modal").hidden && !view.querySelector("details[open]")) render().catch(() => {}); }, 10000);
}

// -------------------------------------------------------------- incidents --
let incidentFilter = "all";
async function viewIncidents() {
  const [incs, devices] = await Promise.all([api("/api/incidents?limit=100"), api("/api/devices")]);
  const names = Object.fromEntries(devices.map((d) => [d.id, d.name]));
  const open = incs.filter((i) => i.status === "open");
  setBadge(open.length);
  const show = () => {
    const list = incs.filter((i) => incidentFilter === "all" || (incidentFilter === "open"
      ? i.status === "open" || i.status === "acknowledged" : i.status === "resolved"));
    view.innerHTML = `
      <div class="page-head"><div><h1>Incidents</h1>
        <p class="lede">${incs.length ? `${plural(incs.length, "incident")} · ${open.length} open` : "Everything WinSight finds shows up here."}</p></div>
        <div class="seg" role="tablist">${[["all", "All"], ["open", "Open"], ["resolved", "Resolved"]].map(([k, l]) =>
          `<button role="tab" data-f="${k}" class="${k === incidentFilter ? "on" : ""}" aria-selected="${k === incidentFilter}">${l}</button>`).join("")}</div></div>
      <section class="card">${list.length ? incidentGroups(list, { names })
        : emptyState("check", incs.length ? "Nothing here" : "No incidents yet", incs.length ? "No incidents match this filter."
          : "When a PC slows down or WinSight predicts it will, the details appear here.")}</section>`;
    view.querySelectorAll("[data-f]").forEach((b) => b.addEventListener("click", () => { incidentFilter = b.dataset.f; show(); }));
  };
  show();
}

async function viewIncident(id) {
  const i = await api(`/api/incidents/${id}`);
  const ev = i.evidence || {}, top = ev.top_process;
  const device = await api(`/api/devices/${i.device_id}`).catch(() => null);
  const canAct = top && top.pid && top.can_act !== false;
  view.innerHTML = `<div class="narrow"><a class="back" href="#/incidents">${icon("back")}Incidents</a>
    ${incidentStory(i, { deviceName: device?.name,
      actions: `${canAct ? `<button class="primary" id="act">${icon("bolt")}Take action on ${esc(progName(top))}...</button>` : ""}
        ${i.status === "open" ? `<button id="ack">${icon("check")}Acknowledge</button>` : ""}
        ${device ? `<a class="btn quiet" href="#/device/${esc(device.id)}">${icon("laptop")}Open ${esc(device.name)}</a>` : ""}`,
      commands: commandList(i.commands) })}</div>`;
  bindCharts(view);
  $("#ack")?.addEventListener("click", async () => {
    await api(`/api/incidents/${id}/ack`, { method: "POST" });
    toast("Acknowledged. WinSight keeps watching.");
    route();
  });
  $("#act")?.addEventListener("click", async () => {
    // act on what the agent reports now, not on what this page loaded minutes ago
    let ev2 = ev;
    try { ev2 = (await api(`/api/incidents/${id}`)).evidence || ev; } catch { /* keep what is shown */ }
    const top2 = ev2.top_process || {};
    if (!top2.pid || top2.can_act === false) { toast("The incident has changed. Check the updated details."); route(); return; }
    actionDialog(i.device_id, { ...top2, group: ev2.process_group }, id);
  });
}

// ----------------------------------------------------------------- action --
function actionDialog(deviceId, proc, incidentId, preset = null) {
  const close = openModal(actionForm(proc, { preset, where: "my PC", send: "Send",
    note: "The agent double-checks the request: protected system processes, other users' processes and the agent "
      + "itself are always refused. Windows itself blocks changes to administrator programs. Commands expire after 5 minutes." }));
  const tabs = mainTabs(proc);
  $("#cancel").addEventListener("click", close);
  $("#af").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    $("#send").disabled = true;
    try {
      const tab = tabs[+(f.get("tab") || 0)];
      const isTab = TAB_ACTIONS.includes(f.get("action"));
      await api(`/api/devices/${deviceId}/commands`, { method: "POST", body: {
        action: f.get("action"), pid: proc.pid, process_name: proc.name, create_time: proc.create_time ?? null,
        tree: !!proc.tree || f.get("tree") === "on", incident_id: incidentId, confirm: f.get("confirm") === "on",
        ...(isTab && tab ? { tab_id: tab.tab_id, site: tab.site } : {}) } });
      close();
      toast("Sent. The PC picks it up within about 15 seconds.");
      route();
    } catch (err) {
      $("#send").disabled = false;
      toast(err.message);
    }
  });
}

// --------------------------------------------------------------- settings --
async function viewSettings() {
  const [me, cfg] = await Promise.all([api("/api/me"), api("/api/config")]);
  view.innerHTML = `<div class="narrow">
    <div class="page-head"><div><h1>Settings</h1><p class="lede">Add PCs, choose how WinSight reaches you, and manage your account.</p></div></div>
    <section class="card"><div class="card-head"><h2>${icon("plus")}Add a Windows PC</h2></div>
      <p class="sub">Name the PC, get a one-time code, then install WinSight on it.</p>
      <form id="ef" class="inline-form"><input name="device_name" placeholder="PC name, e.g. My laptop" required aria-label="PC name">
        <button class="primary">Get code</button></form>
      <div id="code"></div>
    </section>
    <section class="card"><div class="card-head"><h2>${icon("bell")}Alerts</h2></div>
      <form id="alf">
        <div class="toggles">
          <label class="toggle"><span>E-mail alerts<small>To ${esc(me.email)}${cfg.email ? "" : " (e-mail is not configured on the server)"}</small></span>
            <input type="checkbox" name="email_alerts" ${me.email_alerts ? "checked" : ""}></label>
          <label class="toggle"><span>Browser notifications<small>On this device, even when the page is closed</small></span>
            <input type="checkbox" id="push"></label>
        </div>
        <label><span>Telegram chat ID ${cfg.telegram ? "" : '<span class="small muted" style="font-weight:400">(Telegram is not configured on the server)</span>'}</span>
          <input name="telegram_chat_id" value="${esc(me.telegram_chat_id || "")}" placeholder="e.g. 123456789"></label>
        <p class="small muted" style="margin:-6px 0 0">Message the WinSight bot on Telegram, then paste the chat ID it replies with.</p>
        <div><button class="primary">Save</button></div>
      </form>
    </section>
    ${cfg.app_download ? `<section class="card"><div class="card-head"><h2>${icon("phone")}Android app</h2></div>
      <p class="sub">Instant phone alerts, the same explanations, and remote actions. Sign in with this account.</p>
      <ol class="steps">
        <li><span><a class="btn primary sm" href="${esc(cfg.app_download)}" download>${icon("download")}Download WinSight.apk</a></span></li>
        <li>Open the file. If Android asks, allow your browser to <b>install unknown apps</b>
          (the app is not on the Play Store), then tap <b>Install</b>.</li>
      </ol>
      ${isAndroid() ? "" : '<p class="note">' + icon("info") + "<span>Open this page on your Android phone to download it there.</span></p>"}
    </section>` : ""}
    <section class="card"><div class="card-head"><h2>${icon("user")}Account</h2></div>
      <p style="margin:0">Logged in as <b>${esc(me.email)}</b></p>
      ${cfg.google_client_id ? `<p class="muted small" style="margin:4px 0 0">${me.google ? `Sign in with Google: connected (${esc(me.google)})`
        : "Sign in with Google: not connected. To connect it, log out and choose <b>Sign in with Google</b>."}</p>` : ""}
      <div class="actions"><button id="logout2">${icon("logout")}Log out</button></div>
    </section></div>`;
  $("#logout2").addEventListener("click", () => $("#logout").click());
  const pushBox = $("#push");
  pushBox.checked = !!(await pushSubscription());
  pushBox.addEventListener("change", async (e) => {
    try {
      if (e.target.checked) {
        await enablePush();
        toast("Notifications enabled on this device");
      } else {
        await disablePush();
        toast("Notifications disabled on this device");
      }
    } catch (err) {
      e.target.checked = !!(await pushSubscription());
      toast(err.message);
    }
  });
  $("#ef").addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await api("/api/devices/enroll-code", { method: "POST", body: Object.fromEntries(new FormData(e.target)) });
    const dl = cfg.agent_download;
    $("#code").innerHTML = `<div style="margin-top:16px"><p class="small muted" style="margin:0">Your code (valid for 15 minutes, works once):</p>
      <div class="code">${esc(r.code)}</div>
      ${dl ? `<ol class="steps">
        <li><span><a class="btn primary sm" href="${esc(dl)}" download>${icon("download")}Download WinSight for Windows</a>
          <span class="small muted"> about 120 MB · Windows 10 or 11 · no administrator rights needed</span></span></li>
        <li>Run the installer on the PC. If Windows shows "Windows protected your PC", choose
          <b>More info</b> and then <b>Run anyway</b> (the installer is not code-signed).</li>
        <li>When the installer asks, enter the dashboard address <code>${esc(location.origin)}</code>
          and the code above. The PC appears here within a minute.</li>
      </ol>` : '<p class="small muted">No installer is published on this server; use the Python agent below.</p>'}
      <details${dl ? "" : " open"}><summary>Advanced: run the agent from the source code (Python)</summary>
        <p class="small" style="margin-top:8px">In the WinSight folder on the PC, run:</p>
        <pre>python -m agent enroll --server ${esc(location.origin)} --code ${esc(r.code)}
python -m agent</pre></details></div>`;
  });
  $("#alf").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    await api("/api/me/alerts", { method: "PUT", body: {
      telegram_chat_id: f.get("telegram_chat_id"), email_alerts: f.get("email_alerts") === "on" } });
    toast("Saved");
  });
}

// ------------------------------------------------------------ web push --
// Push reaches the phone even when the app is closed. Falls back to local
// notifications (only while the app is open) where Push is unavailable.
const pushSupported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

async function pushSubscription() {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return reg ? reg.pushManager.getSubscription() : null;
}

function b64urlToBytes(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function enablePush() {
  if (!("Notification" in window)) throw new Error("This browser does not support notifications");
  if ((await Notification.requestPermission()) !== "granted") throw new Error("Notification permission was denied");
  if (!pushSupported()) return; // permission alone enables local notifications
  const reg = await navigator.serviceWorker.ready;
  const { public_key } = await api("/api/push/key");
  const sub = (await reg.pushManager.getSubscription()) ||
    (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64urlToBytes(public_key) }));
  await api("/api/push/subscribe", { method: "POST", body: sub.toJSON() });
}

async function disablePush() {
  const sub = await pushSubscription();
  if (!sub) return;
  await api("/api/push/unsubscribe", { method: "POST", body: { endpoint: sub.endpoint } }).catch(() => {});
  await sub.unsubscribe();
}

async function notifyNew(open) {
  const fresh = open.filter((i) => !seenIncidents.has(i.id));
  fresh.forEach((i) => seenIncidents.add(i.id));
  localStorage.setItem("seenIncidents", JSON.stringify([...seenIncidents].slice(-500)));
  if (!fresh.length || !("Notification" in window) || Notification.permission !== "granted") return;
  if (await pushSubscription()) return; // the server already pushes these
  const reg = await navigator.serviceWorker?.getRegistration();
  for (const i of fresh) {
    const title = `WinSight: ${KINDS[i.kind] || i.kind}`;
    const opts = { body: i.summary, tag: i.id, data: { url: `/#/incident/${i.id}` } };
    reg ? reg.showNotification(title, opts) : new Notification(title, opts);
  }
}

// ------------------------------------------------------------ android app --
// On an Android phone, offer the WinSight app (instant alerts) once the server hosts it.
// Dismissing hides the banner for 30 days; Settings keeps a permanent link.
const isAndroid = () => /Android/i.test(navigator.userAgent);
async function appBanner() {
  const until = +localStorage.getItem("appBannerHiddenUntil") || 0;
  if (!isAndroid() || Date.now() < until) return;
  const cfg = await api("/api/config").catch(() => ({}));
  if (!cfg.app_download) return;
  $("#appget").href = cfg.app_download;
  $("#appbanner").hidden = false;
  const hide = () => {
    $("#appbanner").hidden = true;
    localStorage.setItem("appBannerHiddenUntil", String(Date.now() + 30 * 86400000));
  };
  $("#appclose").addEventListener("click", hide);
  $("#appget").addEventListener("click", () => {
    toast("When the download finishes, open WinSight.apk and allow your browser to install apps.");
    setTimeout(hide, 4000);
  });
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
fillIcons();
appBanner();
route();
