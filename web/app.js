/* WinSight dashboard - vanilla JS single-page app (hash routing, no build step). */
"use strict";

const $ = (sel) => document.querySelector(sel);
const view = $("#view");
let pollTimer = null;
let seenIncidents = new Set(JSON.parse(localStorage.getItem("seenIncidents") || "[]"));

const CAUSES = {
  cpu_runaway: "Runaway CPU process", memory_leak: "Memory leak / exhaustion",
  disk_bottleneck: "Disk bottleneck", resource_leak: "Handle / thread leak",
  app_crash: "Application crashes", normal_heavy: "Legitimate heavy workload",
  suspicious: "Suspicious activity", normal: "No known fault pattern",
  suspicious_upload: "Suspicious upload (data leaving the PC)", network_scan: "Network scan / worm-like",
  network_flood: "Packet flood from the network",
};
const KINDS = {
  predicted: "Slowdown predicted", slowdown: "Slowdown", exhaustion: "Memory exhaustion",
  failure: "Failures", suspicious: "Suspicious activity", network: "Unusual network activity",
};
const ACTIONS = {
  suspend: "Suspend (pause) the process", lower_priority: "Lower its priority",
  resume: "Resume a suspended process", terminate: "End the process",
  close_tab: "Close the browser tab", discard_tab: "Discard the tab (frees its memory, stays in the tab bar)",
};
const TAB_ACTIONS = ["close_tab", "discard_tab"];
// Tabs the WinSight browser extension found in a process (main frames only: those can be closed).
const mainTabs = (p) => (p?.tabs || []).filter((t) => t.frame !== "embedded" && t.tab_id != null);
// Plain program names (agent >= 0.8.1): "Google Chrome" instead of chrome.exe, and which programs
// WinSight may not change (part of Windows, or services with administrator rights).
const progName = (p) => p?.display_name || p?.name || "?";
const exeName = (p) => (p?.display_name && p.display_name.toLowerCase() !== String(p.name || "").toLowerCase()
  .replace(/\.exe$/, "") ? p.name : "");
const lockTag = (p) => (p?.can_act === false
  ? ` <span class="lock" title="${esc(p.note || ADMIN_NOTE)}">${p.category === "windows" ? "Windows" : "Admin only"}</span>` : "");
const ADMIN_NOTE = "Some programs are part of Windows or background services with administrator (SYSTEM) rights. "
  + "WinSight runs without administrator rights on purpose, so it cannot pause or end them; it only reports them.";
const mem = (mb) => (mb == null ? "-" : mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`);

// ------------------------------------------------------------------ utils --
// What caused an incident: the model's diagnosis or, when it sees no known fault pattern
// ("normal"), the bottleneck resource and the processes the load came from.
const RESOURCE = { cpu: "High CPU use", memory: "High memory use", disk: "Heavy disk use",
  network: "Heavy network use" };
const consumerLabel = (c) => c.tab ? `${c.tab.label} in ${c.name}`
  : c.name + (c.services?.length ? ` (${c.services[0]})` : "") + (c.count > 1 ? ` ×${c.count}` : "");
function causeText(i) {
  if (i.cause !== "normal") return CAUSES[i.cause] || i.cause || "-";
  const ev = i.evidence || {};
  const at = ev.attribution;
  if (at?.consumers?.length) return `${RESOURCE[at.resource] || "Load"}: ${at.consumers.map(consumerLabel).join(", ")}`;
  return ev.top_process?.name ? `Busiest process: ${ev.top_process.name}` : CAUSES.normal;
}
const uncertainTag = (i) => (i.uncertain && i.cause !== "normal" ? ' <span class="small muted">(not certain)</span>' : "");
function attributionCard(ev) {
  const at = ev.attribution;
  if (!at?.consumers?.length) return "";
  const amount = (c) => at.resource === "memory" ? `${Math.round(c.private_mb)} MB`
    : at.resource === "disk" || at.resource === "network" ? `${(c.value / 1048576).toFixed(1)} MB/s` : `CPU ${pct(c.cpu_pct)}`;
  return `<div class="card"><h2>Where the load came from</h2>
    <p class="small muted">This does not match a fault type WinSight was trained on, so it shows the
      processes that used most of the ${at.resource === "cpu" ? "CPU" : at.resource} in the last minute.</p>
    <ul class="recs">${at.consumers.map((c) => `<li><b>${esc(progName(c))}</b>${lockTag(c)}
      <span class="small muted">${esc(c.name)}${c.count > 1 ? ` · ${c.count} processes` : ""}</span>
      - ${esc(amount(c))}${c.what ? `<div class="small muted">${esc(c.what)}</div>` : ""}
      ${c.services?.length ? `<div class="small muted">Windows services: ${esc(c.services.join(", "))}</div>` : ""}
      ${c.tab ? `<div class="small">Mostly the browser tab <b>${esc(c.tab.label)}</b></div>` : ""}</li>`).join("")}</ul>
  </div>`;
}

// Network (agent >= 0.8): upload/download, programs talking to the network, and network incidents.
const rate = (bps) => (bps == null ? "-" : bps >= 1048576 ? `${(bps / 1048576).toFixed(1)} MB/s`
  : `${Math.round(bps / 1024)} KB/s`);
function networkCard(up, down, talkers) {
  if (up == null && down == null && !(talkers || []).length) return "";
  return `<div class="card"><h2>Network</h2>
    <div class="metrics"><div class="metric"><b>${rate(up)}</b><span>Upload</span></div>
      <div class="metric"><b>${rate(down)}</b><span>Download</span></div></div>
    ${(talkers || []).length ? `<div class="table-wrap"><table>
      <tr><th>Program</th><th class="num">PID</th><th class="num">Traffic</th><th class="num">Addresses/min</th></tr>
      ${talkers.map((t) => `<tr><td>${esc(t.name)}</td><td class="num">${t.pid}</td><td class="num">${rate(t.net_bps)}</td>
        <td class="num">${t.remote_ips_60s}${t.half_open ? ` <span class="small muted">(${t.half_open} unanswered)</span>` : ""}</td></tr>`).join("")}
    </table></div>
    <p class="small muted">Only counts leave this PC, never the addresses themselves.</p>` : ""}
  </div>`;
}
function networkEvidence(ev) {
  const n = ev.network;
  if (!n) return "";
  return `<div class="card"><h2>Network activity</h2>
    ${(n.reasons || []).length ? `<ul class="recs">${n.reasons.map((r) => `<li>${esc(r.charAt(0).toUpperCase() + r.slice(1))}</li>`).join("")}</ul>` : ""}
    <div class="metrics"><div class="metric"><b>${rate(n.up_bps)}</b><span>Upload (1 min)</span></div>
      <div class="metric"><b>${rate(n.down_bps)}</b><span>Download (1 min)</span></div>
      <div class="metric"><b>${n.remote_ips == null ? "-" : Math.round(n.remote_ips)}</b><span>Addresses one program contacted</span></div>
      <div class="metric"><b>${n.rx_pps == null ? "-" : Math.round(n.rx_pps).toLocaleString()}</b><span>Packets in /s</span></div></div>
    ${(n.talkers || []).length ? `<p class="small">Programs on the network: ${n.talkers.map((t) =>
      `<b>${esc(t.name)}</b> (${rate(t.net_bps)}, ${t.remote_ips_60s} addresses)`).join(", ")}</p>` : ""}
    ${(n.candidates || []).length ? `<p class="small">Windows does not report which program sent the data (its per-program counter misses socket traffic and counts device I/O). Programs connected to other computers all minute, most likely first: <b>${n.candidates.map(esc).join(", ")}</b>.</p>` : ""}
    ${(n.kinds || []).includes("flood") ? `<p class="small">The packets come from another device on the network, not from a program on this PC.</p>` : ""}
  </div>`;
}

// Browser sub-process label ("Chrome tab", "Edge extension") next to the process name, and the
// site in the tab when the WinSight browser extension is linked ("Chrome tab: www.example.com").
function roleTag(p) {
  if (!p || !p.role_label) return "";
  return ` <span class="small muted">· ${esc(p.role_label)}</span>` +
    (p.tab_label ? `<span class="small">: <b>${esc(p.tab_label)}</b></span>` : "");
}

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
    '"': "&quot;", "'": "&#39;" }[c]));
}
const pct = (v) => (v == null ? "-" : `${Math.round(v)}%`);
const ago = (ts) => {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleString();
};
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : "-");
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 3500);
}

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

// ----------------------------------------------------------------- router --
const routes = [
  [/^#\/login$/, viewLogin, false], [/^#\/register$/, viewRegister, false],
  [/^#\/$/, viewDevices, true], [/^#\/device\/(\w+)$/, viewDevice, true],
  [/^#\/incidents$/, viewIncidents, true], [/^#\/incident\/(\w+)$/, viewIncident, true],
  [/^#\/settings$/, viewSettings, true],
];

async function route() {
  clearInterval(pollTimer);
  const hash = location.hash || "#/";
  const authed = !!localStorage.getItem("token");
  $("#nav").hidden = !authed;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === hash));
  for (const [re, fn, needsAuth] of routes) {
    const m = hash.match(re);
    if (!m) continue;
    if (needsAuth && !authed) return (location.hash = "#/login");
    try {
      await fn(...m.slice(1));
    } catch (e) {
      view.innerHTML = `<div class="card"><b>Error:</b> ${esc(e.message)}</div>`;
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
function authForm(title, register) {
  view.innerHTML = `
    <div class="card auth">
      <h1>${title}</h1>
      <form id="f">
        ${register ? '<label>Name <input name="name" autocomplete="name"></label>' : ""}
        <label>Email <input name="email" type="email" required autocomplete="email"></label>
        <label>Password <input name="password" type="password" required minlength="8"
          autocomplete="${register ? "new-password" : "current-password"}"></label>
        <button class="primary">${register ? "Create account" : "Log in"}</button>
      </form>
      <div id="google" class="google" hidden><div class="or">or</div><div id="gbtn"></div></div>
      <p class="small muted">${register ? 'Have an account? <a href="#/login">Log in</a>'
                                        : 'New here? <a href="#/register">Create an account</a>'}</p>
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
function viewLogin() { return authForm("Log in", false); }
function viewRegister() { return authForm("Create account", true); }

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
      type: "standard", size: "large", shape: "rectangular", logo_alignment: "left",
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
  const m = $("#modal");
  m.innerHTML = `<div class="card" role="dialog" aria-modal="true" aria-labelledby="gt">
    <h2 id="gt">Connect Google to your account</h2>
    <p class="small">A WinSight account already uses <b>${esc(email)}</b>. Enter its WinSight password once
      to connect your Google account. After that, Sign in with Google is enough.</p>
    <form id="gf">
      <label>WinSight password <input name="password" type="password" required autocomplete="current-password"></label>
      <div class="row"><button type="button" id="gcancel">Cancel</button>
        <button class="primary" id="gconnect">Connect</button></div>
    </form></div>`;
  m.hidden = false;
  const close = () => { m.hidden = true; m.innerHTML = ""; m.onclick = null; };
  m.onclick = (e) => { if (e.target === m) close(); };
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
    const devices = await api("/api/devices");
    const open = await api("/api/incidents?status=open&limit=20");
    notifyNew(open);
    view.innerHTML = `
      <div class="row spread"><h1>Devices</h1><a class="btn" href="#/settings">+ Add device</a></div>
      ${open.length ? `<div class="card"><h2>Open incidents</h2>${incidentTable(open, devices)}</div>` : ""}
      ${devices.length ? `<div class="grid">${devices.map(deviceCard).join("")}</div>`
                       : `<div class="card empty">No devices yet. Go to <a href="#/settings">Settings</a>
                          to get an enrollment code for your PC.</div>`}`;
  };
  await render();
  pollTimer = setInterval(() => render().catch(() => {}), 10000);
}

function deviceCard(d) {
  const s = d.status || {};
  return `
    <a class="card" href="#/device/${esc(d.id)}" style="color:inherit">
      <div class="row spread"><b>${esc(d.name)}</b><span class="pill ${esc(d.state)}">${esc(d.state)}</span></div>
      <div class="small muted">${esc(d.hostname)} - seen ${ago(d.last_seen)}</div>
      <div class="metrics">
        <div class="metric"><b>${pct(s.cpu_pct)}</b><span>CPU</span></div>
        <div class="metric"><b>${pct(s.mem_pct)}</b><span>Memory</span></div>
        <div class="metric"><b>${pct(s.disk_busy_pct)}</b><span>Disk</span></div>
        <div class="metric"><b>${d.risk == null ? "-" : pct(d.risk * 100)}</b><span>Risk</span></div>
      </div>
    </a>`;
}

async function viewDevice(id) {
  const render = async () => {
    const [d, snaps, incs, cmds] = await Promise.all([
      api(`/api/devices/${id}`), api(`/api/devices/${id}/snapshots?minutes=60`),
      api(`/api/incidents?device_id=${id}&limit=10`), api(`/api/devices/${id}/commands`)]);
    const s = d.status || {};
    const procs = s.top_processes || [];
    const progs = s.programs || [];
    const paused = s.suspended || [];
    view.innerHTML = `
      <div class="row spread"><h1>${esc(d.name)}</h1><span class="pill ${esc(d.state)}">${esc(d.state)}</span></div>
      <div class="card">
        <div class="small muted">${esc(d.hostname)} - ${esc(d.os)} - agent ${esc(d.agent_version)} - seen ${ago(d.last_seen)}</div>
        <div class="metrics">
          <div class="metric"><b>${pct(s.cpu_pct)}</b><span>CPU</span></div>
          <div class="metric"><b>${pct(s.mem_pct)}</b><span>Memory</span></div>
          <div class="metric"><b>${pct(s.commit_pct)}</b><span>Commit</span></div>
          <div class="metric"><b>${d.risk == null ? "-" : pct(d.risk * 100)}</b><span>Slowdown risk</span></div>
        </div>
        ${sparkline(snaps)}
      </div>
      ${progs.length ? `<div class="card"><h2>Busiest programs</h2>
        <div class="table-wrap"><table>
          <tr><th>Program</th><th class="num">CPU</th><th class="num">Memory</th><th></th></tr>
          ${progs.map((g, i) => `<tr><td><b>${esc(progName(g))}</b>${lockTag(g)}
              ${g.about ? `<div class="small">${esc(g.about)}</div>` : ""}
              <div class="small muted">${esc(g.name)}${g.count > 1 ? ` · ${g.count} processes` : ""}${roleTag(g)}</div></td>
            <td class="num">${pct(g.total_cpu_pct)}</td><td class="num">${mem(g.total_private_mb)}</td>
            <td>${g.can_act === false ? "" : `<button data-prog="${i}">Act</button>`}</td></tr>`).join("")}
        </table></div>
        ${progs.some((g) => g.can_act === false) ? `<p class="small muted"><span class="lock">Windows</span>
          <span class="lock">Admin only</span> ${esc(ADMIN_NOTE)}</p>` : ""}
        <details><summary class="small">Individual processes</summary>${procTable(procs)}</details>
      </div>` : `<div class="card"><h2>Busiest processes</h2>${procTable(procs)}</div>`}
      ${networkCard(s.net_sent_bps, s.net_recv_bps, s.top_network)}
      ${paused.length ? `<div class="card"><h2>Paused by WinSight</h2>
        <p class="small muted">These programs are suspended. Resume them when the PC has recovered, or end them.</p>
        <div class="table-wrap"><table><tr><th>Process</th><th class="num">PID</th><th></th></tr>
          ${paused.map((p, i) => `<tr><td>${esc(progName(p))}${roleTag(p)}${p.count > 1
            ? ` <span class="small muted">(${p.count} processes)</span>` : ""}</td><td class="num">${p.pid}</td>
            <td class="row"><button data-resume="${i}">Resume</button>
              <button class="danger" data-end="${i}">End</button></td></tr>`).join("")}
        </table></div></div>` : ""}
      <div class="card"><h2>Recent incidents</h2>${incs.length ? incidentTable(incs) : '<p class="muted">None.</p>'}</div>
      <div class="card"><h2>Remote actions</h2>${commandTable(cmds)}</div>
      <p><button class="link" id="del">Remove this device</button></p>`;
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
  pollTimer = setInterval(() => { if ($("#modal").hidden) render().catch(() => {}); }, 10000);
}

function procTable(procs) {
  if (!procs.length) return '<p class="muted">No data yet.</p>';
  return `<div class="table-wrap"><table>
    <tr><th>Process</th><th class="num">PID</th><th class="num">CPU</th><th class="num">Memory</th><th></th></tr>
    ${procs.map((p, i) => `<tr><td>${esc(progName(p))}${lockTag(p)}${roleTag(p)}
        ${exeName(p) ? `<div class="small muted">${esc(exeName(p))}</div>` : ""}</td><td class="num">${p.pid}</td>
      <td class="num">${pct(p.cpu_pct)}</td><td class="num">${mem(p.private_mb)}</td>
      <td>${p.can_act === false ? "" : `<button data-proc="${i}">Act</button>`}</td></tr>`).join("")}
  </table></div>`;
}

function sparkline(snaps) {
  if (snaps.length < 2) return '<p class="small muted">The chart appears after a few heartbeats.</p>';
  const W = 600, H = 90, t0 = snaps[0].ts, t1 = snaps[snaps.length - 1].ts || t0 + 1;
  const x = (t) => ((t - t0) / Math.max(1, t1 - t0)) * W;
  const path = (key, scale) => snaps.filter((s) => s[key] != null)
    .map((s, i) => `${i ? "L" : "M"}${x(s.ts).toFixed(1)},${(H - (s[key] * scale / 100) * (H - 4) - 2).toFixed(1)}`)
    .join("");
  const series = [["cpu_pct", 1, "var(--brand)", "CPU"], ["mem_pct", 1, "var(--muted)", "Memory"],
                  ["risk", 100, "var(--bad)", "Risk"]];
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img"
            aria-label="CPU, memory and risk over the last hour">
    ${series.map(([k, sc, c]) => `<path class="line" d="${path(k, sc)}" stroke="${c}"/>`).join("")}</svg>
    <div class="legend">${series.map(([, , c, l]) => `<span><i style="background:${c}"></i>${l}</span>`).join("")}
    <span>last ${Math.round((t1 - t0) / 60)} min</span></div>`;
}

function commandTable(cmds) {
  if (!cmds.length) return '<p class="muted">No actions yet.</p>';
  return `<div class="table-wrap"><table><tr><th>Action</th><th>Target</th><th>Status</th><th>Result</th><th>When</th></tr>
    ${cmds.map((c) => `<tr><td>${esc(c.action)}</td><td>${esc(c.target.name)} (${c.target.pid})${c.target.site ? ` · ${esc(c.target.site)}` : ""}</td>
      <td>${esc(c.status)}</td><td class="small">${esc(c.result?.detail || "")}
      ${c.result?.recovered === true ? " - recovered" : c.result?.recovered === false ? " - not recovered yet" : ""}</td>
      <td class="small">${ago(c.created_at)}</td></tr>`).join("")}</table></div>`;
}

// -------------------------------------------------------------- incidents --
function incidentTable(incs, devices) {
  const names = Object.fromEntries((devices || []).map((d) => [d.id, d.name]));
  return `<div class="table-wrap"><table><tr><th>What</th><th>Likely cause</th><th>Status</th><th>Started</th></tr>
    ${incs.map((i) => `<tr>
      <td><a href="#/incident/${esc(i.id)}">${esc(KINDS[i.kind] || i.kind)}</a>
          ${names[i.device_id] ? `<div class="small muted">${esc(names[i.device_id])}</div>` : ""}</td>
      <td>${esc(causeText(i))}${uncertainTag(i)}</td>
      <td><span class="pill ${esc(i.status)}">${esc(i.status)}</span></td>
      <td class="small">${ago(i.started_at)}</td></tr>`).join("")}</table></div>`;
}

async function viewIncidents() {
  const [incs, devices] = await Promise.all([api("/api/incidents?limit=100"), api("/api/devices")]);
  view.innerHTML = `<h1>Incidents</h1><div class="card">${incs.length ? incidentTable(incs, devices)
    : '<p class="empty">No incidents recorded.</p>'}</div>`;
}

async function viewIncident(id) {
  const i = await api(`/api/incidents/${id}`);
  const ev = i.evidence || {};
  const top = ev.top_process;
  const group = ev.process_group;
  const maxAbs = Math.max(1e-9, ...(i.explanation || []).map((f) => Math.abs(f.shap)));
  view.innerHTML = `
    <div class="row spread"><h1>${esc(KINDS[i.kind] || i.kind)}</h1><span class="pill ${esc(i.status)}">${esc(i.status)}</span></div>
    <div class="card">
      <p><b>${esc(i.summary)}</b></p>
      <div class="row small muted"><span>Started ${when(i.started_at)}</span>
        ${i.ended_at ? `<span>Ended ${when(i.ended_at)}</span>` : ""}</div>
      <div class="metrics">
        <div class="metric"><b>${esc(causeText(i))}</b><span>${i.cause === "normal" ? "Cause" : "Likely cause"}</span></div>
        <div class="metric"><b>${i.confidence == null ? "-" : pct(i.confidence * 100)}</b><span>Confidence</span></div>
        <div class="metric"><b>${i.risk == null ? "-" : pct(i.risk * 100)}</b><span>Slowdown risk</span></div>
        <div class="metric"><b>${i.cause === "normal" ? "-" : i.uncertain ? "Not certain" : "Clear"}</b><span>Diagnosis</span></div>
      </div>
      ${i.uncertain && i.cause !== "normal" ? `<p class="small">Most likely <b>${esc(CAUSES[i.cause] || i.cause)}</b>${
        others(i).length ? `, but the evidence also fits <b>${others(i).map((c) => esc(CAUSES[c] || c)).join(" or ")}</b>` : ""}.
        Treat it as a strong hint, not a verdict.</p>` : ""}
      ${i.status === "open" ? '<button id="ack">Acknowledge</button>' : ""}
    </div>
    ${ev.warning_reasons?.length ? `<div class="card"><h2>Why we warned</h2>
      ${ev.time_to_impact_s != null ? `<p><b>Expected impact in about ${Math.round(ev.time_to_impact_s)} s</b></p>` : ""}
      <ul class="recs">${ev.warning_reasons.map((r) => `<li>${esc(r.charAt(0).toUpperCase() + r.slice(1))}</li>`).join("")}</ul>
    </div>` : ""}
    ${networkEvidence(ev)}
    ${i.cause === "normal" ? attributionCard(ev) : ""}
    <div class="card"><h2>Why the model thinks so</h2>
      <p class="small muted">Signals that pushed the diagnosis towards (red) or away from (green) this cause (SHAP).</p>
      ${(i.explanation || []).map((f) => `<div class="factor">
        <div>${esc(f.label || f.feature)} <span class="small muted">= ${f.value == null ? "-" : esc(typeof f.value === "number" ? +f.value.toFixed(2) : f.value)}</span></div>
        <div class="track"><i class="${f.shap >= 0 ? "up" : "down"}" style="width:${(Math.abs(f.shap) / maxAbs) * 50}%"></i></div>
      </div>`).join("") || '<p class="muted">No explanation available.</p>'}
    </div>
    <div class="card"><h2>Evidence</h2>
      ${top ? `<p>Most involved program: <b>${esc(progName(top))}</b>${lockTag(top)}${roleTag(top)}
        ${top.about ? `<span class="small muted">· ${esc(top.about)}</span>` : ""}
        <span class="small muted">(${esc(top.name)}${top.pid ? `, PID ${top.pid}` : ""})</span>
        ${top.cpu_pct != null ? `- CPU ${pct(top.cpu_pct)}` : ""}
        ${top.mem_growth_mb ? `- memory +${Math.round(top.mem_growth_mb)} MB/min` : ""}
        ${top.handle_growth ? `- handles +${Math.round(top.handle_growth)}/min` : ""}
        ${top.restarts ? `- ${top.restarts} restarts` : ""}</p>` : ""}
      ${top?.tree && top.children ? `<p class="small">It started <b>${top.children} worker processes</b> that
        produce the load; an action on it also applies to all of them.</p>`
      : group ? `<p class="small">${group.count} processes of <b>${esc(group.display_name || group.name)}</b>
        use ${pct(group.cpu_pct_total)} CPU together.</p>` : ""}
      ${mainTabs(top).length ? `<p class="small">Browser tab${mainTabs(top).length > 1 ? "s" : ""} in this process:
        ${mainTabs(top).map((t) => `<b>${esc(t.site || "new tab")}</b>${t.title ? ` "${esc(t.title)}"` : ""}
          <span class="muted">(${t.focused ? "in front" : t.visible ? "visible" : "hidden"}${t.audible ? ", playing audio" : ""})</span>`).join(", ")}.
        Close or discard ${mainTabs(top).length > 1 ? "them" : "it"} with <b>Take action</b>.</p>`
      : top && top.role === "tab" ? `<p class="small">This is one browser tab process (all tabs of one
        site share it). Ending it closes only those tabs; the browser then shows a "page crashed"
        message on exactly the tab(s) that caused the load.</p>` : ""}
      ${timelineTable(ev.timeline)}
    </div>
    <div class="card"><h2>What you can do</h2>
      <ul class="recs">${(i.recommendations || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      ${top && top.pid && top.can_act === false ? `<p class="small note"><span class="lock">${top.category === "windows"
        ? "Windows" : "Admin only"}</span> ${esc(top.note || ADMIN_NOTE)}</p>`
      : top && top.pid ? `<p><button class="primary" id="act">Take action on ${esc(progName(top))}...</button></p>` : ""}
      ${i.commands?.length ? commandTable(i.commands) : ""}
    </div>`;
  $("#ack")?.addEventListener("click", async () => {
    await api(`/api/incidents/${id}/ack`, { method: "POST" });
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

const others = (i) => ((i.evidence || {}).candidates || []).filter((c) => c !== i.cause);

function timelineTable(tl) {
  if (!tl || !tl.length) return "";
  const rows = tl.slice(-12);
  return `<details><summary class="small">Timeline (${tl.length} checks)</summary><div class="table-wrap"><table>
    <tr><th>Time</th><th>State</th><th class="num">Risk</th><th>Cause</th></tr>
    ${rows.map((r) => `<tr><td class="small">${new Date(r.ts * 1000).toLocaleTimeString()}</td>
      <td>${esc(r.state)}</td><td class="num">${pct(r.risk * 100)}</td><td>${esc(CAUSES[r.cause] || r.cause)}</td></tr>`).join("")}
  </table></div></details>`;
}

// ----------------------------------------------------------------- action --
function actionDialog(deviceId, proc, incidentId, preset = null) {
  const m = $("#modal");
  // a worker pool (python.exe that started 42 python.exe workers): always the whole program
  const pool = !!proc.tree;
  const canTree = !pool && proc.group && proc.group.count > 1;
  const workers = proc.children ?? ((proc.count || 1) - 1);
  const tabs = mainTabs(proc);
  const actions = Object.entries(ACTIONS).filter(([k]) => tabs.length || !TAB_ACTIONS.includes(k));
  if (tabs.length && !preset) preset = "close_tab";
  m.innerHTML = `<div class="card" role="dialog" aria-modal="true" aria-labelledby="mt">
    <h2 id="mt">Action on ${esc(progName(proc))}</h2>
    <p class="small muted">${pool ? `${esc(proc.name)}, PID ${proc.pid}: the process that started the others`
      : `${proc.count > 1 ? `Busiest of its ${proc.count} processes: ` : ""}${esc(proc.name)}, PID ${proc.pid}`}</p>
    <form id="af">
      <label>Action <select name="action">${actions
        .map(([k, v]) => `<option value="${k}" ${k === preset ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
      ${tabs.length ? `<label>Tab <select name="tab">${tabs.map((t, i) => `<option value="${i}">${esc(t.site || "new tab")}
        ${t.title ? `- ${esc(t.title.slice(0, 40))}` : ""} (${t.focused ? "in front" : t.visible ? "visible" : "hidden"})</option>`).join("")}</select></label>
        <p class="small muted">Closing or discarding a tab leaves the rest of the browser running. Ending the
          process closes every tab listed here.</p>` : ""}
      ${pool && workers > 0 ? `<p>Applies to <b>${esc(progName(proc))}</b> and all ${workers} of its worker
        processes, so the whole program stops using the CPU.</p>` : ""}
      ${canTree ? `<label class="row" style="font-weight:400"><input type="checkbox" name="tree">
        Also apply to its child processes</label>` : ""}
      <p class="small muted">The agent double-checks the request: protected system processes, other users'
        processes and the agent itself are always refused. WinSight runs without administrator rights, so
        Windows itself blocks changes to administrator programs. Commands expire after 5 minutes.</p>
      <label class="row" style="font-weight:400"><input type="checkbox" name="confirm" required>
        I understand this changes a running program on my PC.</label>
      <div class="row"><button type="button" id="cancel">Cancel</button>
        <button class="danger" id="send">Send</button></div>
    </form></div>`;
  m.hidden = false;
  const close = () => { m.hidden = true; m.innerHTML = ""; };
  $("#cancel").addEventListener("click", close);
  m.addEventListener("click", (e) => { if (e.target === m) close(); }, { once: true });
  $("#af").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      const tab = tabs[+(f.get("tab") || 0)];
      const isTab = TAB_ACTIONS.includes(f.get("action"));
      await api(`/api/devices/${deviceId}/commands`, { method: "POST", body: {
        action: f.get("action"), pid: proc.pid, process_name: proc.name, create_time: proc.create_time ?? null,
        tree: pool || f.get("tree") === "on", incident_id: incidentId, confirm: f.get("confirm") === "on",
        ...(isTab && tab ? { tab_id: tab.tab_id, site: tab.site } : {}) } });
      close();
      toast("Sent. The agent picks it up within ~15 s.");
      route();
    } catch (err) {
      toast(err.message);
    }
  });
}

// --------------------------------------------------------------- settings --
async function viewSettings() {
  const [me, cfg] = await Promise.all([api("/api/me"), api("/api/config")]);
  view.innerHTML = `
    <h1>Settings</h1>
    <div class="card"><h2>Add a device</h2>
      <form id="ef" class="row"><input name="device_name" placeholder="Device name, e.g. My laptop" required>
        <button class="primary">Get enrollment code</button></form>
      <div id="code"></div>
    </div>
    <div class="card"><h2>Alerts</h2>
      <form id="alf">
        <label>Telegram chat ID ${cfg.telegram ? "" : '<span class="small muted">(Telegram is not configured on the server)</span>'}
          <input name="telegram_chat_id" value="${esc(me.telegram_chat_id || "")}" placeholder="e.g. 123456789"></label>
        <p class="small muted">Message the WinSight bot on Telegram, then paste the chat ID it replies with.</p>
        <label class="row" style="font-weight:400"><input type="checkbox" name="email_alerts" ${me.email_alerts ? "checked" : ""}>
          E-mail alerts to ${esc(me.email)} ${cfg.email ? "" : '<span class="small muted">(e-mail is not configured on the server)</span>'}</label>
        <label class="row" style="font-weight:400"><input type="checkbox" id="push">
          Browser notifications on this device</label>
        <button class="primary">Save</button>
      </form>
    </div>
    ${cfg.app_download ? `<div class="card"><h2>Android app</h2>
      <p class="small">Instant phone notifications, the same incidents and explanations, and remote actions.
        Sign in with this account and server address: <code>${esc(location.origin)}</code></p>
      <ol class="steps small">
        <li><a class="btn primary" href="${esc(cfg.app_download)}" download>Download WinSight.apk</a></li>
        <li>Open the file. If Android asks, allow your browser to <b>install unknown apps</b>
          (the app is not on the Play Store), then tap <b>Install</b>.</li>
      </ol>
      ${isAndroid() ? "" : '<p class="small muted">Open this page on your Android phone to download it there.</p>'}
    </div>` : ""}
    ${cfg.google_client_id ? `<div class="card"><h2>Account</h2>
      <p class="small">Logged in as <b>${esc(me.email)}</b></p>
      <p class="small">${me.google ? `Sign in with Google: connected (${esc(me.google)})`
        : "Sign in with Google: not connected. To connect it, log out and choose <b>Sign in with Google</b>."}</p>
    </div>` : ""}`;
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
    $("#code").innerHTML = `<p>Enrollment code (valid 15 minutes, single use):</p><div class="code">${esc(r.code)}</div>
      ${dl ? `<ol class="steps">
        <li><a class="btn primary" href="${esc(dl)}" download>Download WinSight for Windows</a>
          <span class="small muted">about 120 MB, Windows 10 or 11, no administrator rights needed</span></li>
        <li>Run the installer on the PC. If Windows shows "Windows protected your PC", choose
          <b>More info</b> and then <b>Run anyway</b> (the installer is not code-signed).</li>
        <li>When the installer asks, enter the dashboard address <code>${esc(location.origin)}</code>
          and the code above. The PC appears here within a minute.</li>
      </ol>` : `<p class="small muted">No installer is published on this server; use the Python agent below.</p>`}
      <details${dl ? "" : " open"}><summary class="small">Advanced: run the agent from the source code (Python)</summary>
        <p class="small">In the WinSight folder on the PC, run:</p>
        <pre>python -m agent enroll --server ${esc(location.origin)} --code ${esc(r.code)}
python -m agent</pre></details>`;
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
appBanner();
route();
