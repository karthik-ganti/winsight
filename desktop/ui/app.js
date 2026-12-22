/* WinSight desktop dashboard: this PC's data, read locally through window.pywebview.api. */
"use strict";

const $ = (sel) => document.querySelector(sel);
const view = $("#view");
let timer = null;
let historyMinutes = 60;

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
const STATES = { ok: "Healthy", warning: "Warning", incident: "Incident" };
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
const others = (i) => ((i.evidence || {}).candidates || []).filter((c) => c !== i.cause);

// ------------------------------------------------------------------ utils --
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
    '"': "&quot;", "'": "&#39;" }[c]));
}
const pct = (v) => (v == null ? "-" : `${Math.round(v)}%`);
const num = (v, d = 0) => (v == null ? "-" : Number(v).toFixed(d));
const ago = (ts) => {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleString();
};
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : "-");
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const dur = (a, b) => {
  const s = Math.max(0, (b || Date.now() / 1000) - a);
  return s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
};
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
    <ul class="recs">${at.consumers.map((c) => `<li><b>${esc(c.name)}</b>${c.count > 1 ? ` (${c.count} processes)` : ""}
      - ${esc(amount(c))}${c.what ? `<div class="small muted">${esc(c.what)}</div>` : ""}
      ${c.services?.length ? `<div class="small muted">Windows services: ${esc(c.services.join(", "))}</div>` : ""}
      ${c.tab ? `<div class="small">Mostly the browser tab <b>${esc(c.tab.label)}</b></div>` : ""}</li>`).join("")}</ul>
  </div>`;
}

// "Chrome tab", plus the site in it when the WinSight browser extension is linked.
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

const roleTag = (p) => (p && p.role_label ? ` <span class="small muted">· ${esc(p.role_label)}</span>` +
  (p.tab_label ? `<span class="small">: <b>${esc(p.tab_label)}</b></span>` : "") : "");

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 4000);
}

const api = () => window.pywebview.api;

// ----------------------------------------------------------------- banner --
function banner(agent) {
  const b = $("#banner");
  if (agent.running) { b.hidden = true; return; }
  b.innerHTML = `<div class="row spread"><span>The WinSight agent is not running, so nothing new is being
    recorded${agent.last_seen ? ` (last data ${ago(agent.last_seen)})` : ""}.</span>
    <button id="start">Start agent</button></div>`;
  b.hidden = false;
  $("#start").addEventListener("click", async () => toast(await api().start_agent()));
}

// -------------------------------------------------------------------- now --
async function viewNow() {
  const s = await api().status();
  const incs = (await api().incidents()).slice(0, 5);
  banner(s.agent);
  const sys = s.system || {}, a = s.assessment || {};
  const state = a.state || "ok";
  const procs = s.top_processes || [], progs = s.programs || [], paused = s.suspended || [];
  if (!s.system) {
    view.innerHTML = `<div class="card empty">No recordings found in ${esc(s.data_dir)}.<br>
      Start the agent and come back in a minute.</div>`;
    return;
  }
  view.innerHTML = `
    <div class="row spread"><h1>This PC right now</h1>
      <span class="pill ${esc(state)}">${esc(STATES[state] || state)}</span></div>
    <div class="card">
      <div class="small muted">${esc(s.agent.machine_id || "")} · ${esc(s.agent.os || "")}
        ${s.agent.ram_gb ? ` · ${num(s.agent.ram_gb, 0)} GB RAM` : ""} · agent ${esc(s.agent.version || "-")}
        · updated ${ago(sys.ts)}</div>
      <div class="metrics six">
        <div class="metric"><b>${pct(sys.cpu_pct)}</b><span>CPU</span></div>
        <div class="metric"><b>${pct(sys.mem_pct)}</b><span>Memory</span></div>
        <div class="metric"><b>${pct(sys.commit_pct)}</b><span>Commit</span></div>
        <div class="metric"><b>${pct(sys.disk_busy_pct)}</b><span>Disk busy</span></div>
        <div class="metric"><b>${num(sys.disk_free_gb)} GB</b><span>Disk free</span></div>
        <div class="metric ${esc(state)}"><b>${a.risk == null ? "-" : pct(a.risk * 100)}</b><span>Slowdown risk</span></div>
      </div>
      <p class="small">Diagnosis: <b>${esc(CAUSES[a.cause] || a.cause || "-")}</b>
        ${a.confidence != null ? ` (${pct(a.confidence * 100)} confident)` : ""}
        ${a.uncertain ? ' <span class="muted">- not certain</span>' : ""}
        <span class="muted"> · WinSight itself uses ${pct(sys.agent_cpu_pct)} CPU, ${num(sys.agent_rss_mb)} MB</span></p>
    </div>
    <div class="cols">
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
      <div>
        ${paused.length ? `<div class="card"><h2>Paused by WinSight</h2>
          <div class="table-wrap"><table><tr><th>Process</th><th class="num">PID</th><th></th></tr>
            ${paused.map((p, i) => `<tr><td>${esc(progName(p))}${roleTag(p)}${p.count > 1
            ? ` <span class="small muted">(${p.count} processes)</span>` : ""}</td><td class="num">${p.pid}</td>
              <td class="row"><button data-resume="${i}">Resume</button>
                <button class="danger" data-end="${i}">End</button></td></tr>`).join("")}
          </table></div></div>` : ""}
        ${networkCard(sys.net_sent_bps, sys.net_recv_bps, s.top_network)}
        <div class="card"><h2>Recent incidents</h2>
          ${incs.length ? incidentTable(incs) : '<p class="muted">None recorded.</p>'}
          <p class="small"><a href="#/incidents">All incidents</a></p></div>
      </div>
    </div>`;
  view.querySelectorAll("[data-proc]").forEach((b) =>
    b.addEventListener("click", () => actionDialog(procs[+b.dataset.proc])));
  view.querySelectorAll("[data-prog]").forEach((b) =>
    b.addEventListener("click", () => actionDialog(progs[+b.dataset.prog])));
  view.querySelectorAll("[data-resume]").forEach((b) =>
    b.addEventListener("click", () => actionDialog(paused[+b.dataset.resume], "resume")));
  view.querySelectorAll("[data-end]").forEach((b) =>
    b.addEventListener("click", () => actionDialog(paused[+b.dataset.end], "terminate")));
  bindRows();
}

// ---------------------------------------------------------------- history --
async function viewHistory() {
  const h = await api().history(historyMinutes);
  const ranges = [[15, "15 min"], [60, "1 hour"], [360, "6 hours"], [1440, "24 hours"]];
  view.innerHTML = `
    <div class="row spread"><h1>History</h1>
      <div class="seg">${ranges.map(([m, l]) => `<button data-min="${m}" class="${m === historyMinutes ? "on" : ""}">${l}</button>`).join("")}</div></div>
    <div class="card">${chart(h)}</div>
    <div class="card"><h2>Incidents in this period</h2>
      ${h.incidents.length ? `<div class="table-wrap"><table>
        <tr><th>What</th><th>Started</th><th>Lasted</th></tr>
        ${h.incidents.map((i) => `<tr class="click" data-inc="${esc(i.agent_incident_id)}">
          <td>${esc(KINDS[i.kind] || i.kind)}</td><td class="small">${when(i.started_at)}</td>
          <td class="small">${dur(i.started_at, i.ended_at)}${!i.ended_at ? " (ongoing)" : i.status === "interrupted" ? " (agent stopped)" : ""}</td></tr>`).join("")}
      </table></div>` : '<p class="muted">None.</p>'}</div>`;
  view.querySelectorAll("[data-min]").forEach((b) => b.addEventListener("click", () => {
    historyMinutes = +b.dataset.min;
    route();
  }));
  bindRows();
  bindChart(h);
}

const SERIES = [["cpu_pct", "CPU", "var(--brand)", "system"], ["mem_pct", "Memory", "var(--muted)", "system"],
                ["disk_busy_pct", "Disk busy", "var(--warn)", "system"], ["risk", "Slowdown risk", "var(--bad)", "risk"]];
const W = 1000, H = 240;

function chart(h) {
  if (h.system.length < 2) return '<p class="muted">Not enough data in this period yet.</p>';
  const t0 = h.since, t1 = h.now;
  const x = (t) => ((t - t0) / (t1 - t0)) * W;
  const y = (v) => H - 2 - (Math.min(100, Math.max(0, v)) / 100) * (H - 4);
  const path = (rows, key, scale) => {
    let d = "", last = null;
    for (const r of rows) {
      if (r[key] == null) continue;
      // Break the line across gaps (agent stopped / PC asleep) instead of drawing a ramp.
      d += `${last == null || r.ts - last > 120 ? "M" : "L"}${x(r.ts).toFixed(1)},${y(r[key] * scale).toFixed(1)}`;
      last = r.ts;
    }
    return d;
  };
  const bands = h.incidents.map((i) => {
    const a = Math.max(t0, i.started_at), b = Math.min(t1, i.ended_at || t1);
    return `<rect class="band" x="${x(a)}" y="0" width="${Math.max(2, x(b) - x(a))}" height="${H}"/>`;
  }).join("");
  const ticks = 5;
  return `<div class="chart-wrap"><svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img"
      aria-label="CPU, memory, disk and slowdown risk over time">
      <g class="grid">${[25, 50, 75].map((v) => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>
      ${bands}
      ${SERIES.map(([k, , c, src]) => `<path d="${path(h[src], k, k === "risk" ? 100 : 1)}" style="stroke:${c}"/>`).join("")}
      <line class="cursor" id="cur" x1="-10" x2="-10" y1="0" y2="${H}"/>
    </svg><div class="chart-tip" id="tip" hidden></div></div>
    <div class="axis">${Array.from({ length: ticks + 1 }, (_, i) => `<span>${clock(t0 + (i / ticks) * (t1 - t0))}</span>`).join("")}</div>
    <div class="legend" style="margin-top:8px">${SERIES.map(([, l, c]) => `<span><i style="background:${c}"></i>${l}</span>`).join("")}
      <span><i style="background:var(--bad);opacity:.3;height:10px"></i>Incident</span><span>0-100%</span></div>`;
}

function nearest(rows, ts) {
  let lo = 0, hi = rows.length - 1;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (rows[mid].ts < ts) lo = mid + 1; else hi = mid; }
  const c = [rows[lo], rows[lo - 1]].filter(Boolean);
  return c.sort((a, b) => Math.abs(a.ts - ts) - Math.abs(b.ts - ts))[0];
}

function bindChart(h) {
  const svg = view.querySelector(".chart"), tip = $("#tip"), cur = $("#cur");
  if (!svg) return;
  svg.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect(), f = (e.clientX - r.left) / r.width;
    const ts = h.since + f * (h.now - h.since);
    const s = nearest(h.system, ts), k = h.risk.length ? nearest(h.risk, ts) : null;
    if (!s || Math.abs(s.ts - ts) > 120) { tip.hidden = true; return; }
    cur.setAttribute("x1", f * W); cur.setAttribute("x2", f * W);
    tip.innerHTML = `<b>${new Date(s.ts * 1000).toLocaleTimeString()}</b><br>CPU ${pct(s.cpu_pct)} · Memory ${pct(s.mem_pct)}
      · Disk ${pct(s.disk_busy_pct)}${k && Math.abs(k.ts - ts) < 120 ? `<br>Risk ${pct(k.risk * 100)} · ${esc(STATES[k.state] || k.state)}` : ""}`;
    tip.hidden = false;
    tip.style.left = `${Math.min(e.clientX - r.left + 12, r.width - tip.offsetWidth - 4)}px`;
  });
  svg.addEventListener("mouseleave", () => { tip.hidden = true; cur.setAttribute("x1", -10); cur.setAttribute("x2", -10); });
}

// -------------------------------------------------------------- incidents --
function incidentTable(incs) {
  return `<div class="table-wrap"><table><tr><th>What</th><th>Likely cause</th><th>Status</th><th>Started</th></tr>
    ${incs.map((i) => `<tr class="click" data-inc="${esc(i.agent_incident_id)}">
      <td><a href="#/incident/${esc(i.agent_incident_id)}">${esc(KINDS[i.kind] || i.kind)}</a></td>
      <td>${esc(causeText(i))}${uncertainTag(i)}</td>
      <td><span class="pill ${esc(i.status)}">${esc(i.status)}</span></td>
      <td class="small">${ago(i.started_at)}</td></tr>`).join("")}</table></div>`;
}

function bindRows() {
  view.querySelectorAll("tr[data-inc]").forEach((r) =>
    r.addEventListener("click", () => (location.hash = `#/incident/${r.dataset.inc}`)));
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

async function viewIncidents() {
  const incs = await api().incidents();
  view.innerHTML = `<h1>Incidents</h1>
    <p class="small muted">Everything the agent detected on this PC, newest first. Kept for as long as the
      agent keeps its recordings; nothing here needs the internet.</p>
    <div class="card">${incs.length ? incidentTable(incs) : '<p class="empty">No incidents recorded.</p>'}</div>`;
  bindRows();
}

async function viewIncident(id) {
  const i = await api().incident(id);
  if (!i) { view.innerHTML = '<div class="card empty">Incident not found.</div>'; return; }
  const ev = i.evidence || {};
  const top = ev.top_process, group = ev.process_group;
  const maxAbs = Math.max(1e-9, ...(i.explanation || []).map((f) => Math.abs(f.shap)));
  view.innerHTML = `
    <p><a href="#/incidents">&larr; All incidents</a></p>
    <div class="row spread"><h1>${esc(KINDS[i.kind] || i.kind)}</h1><span class="pill ${esc(i.status)}">${esc(i.status)}</span></div>
    <div class="card">
      <p><b>${esc(i.summary)}</b></p>
      <div class="row small muted"><span>Started ${when(i.started_at)}</span>
        ${i.status === "interrupted" ? `<span>The agent stopped while this was open (last check ${when(i.ended_at)})</span>`
          : i.ended_at ? `<span>Ended ${when(i.ended_at)} (${dur(i.started_at, i.ended_at)})</span>` : "<span>Ongoing</span>"}</div>
      <div class="metrics">
        <div class="metric"><b>${esc(causeText(i))}</b><span>${i.cause === "normal" ? "Cause" : "Likely cause"}</span></div>
        <div class="metric"><b>${i.confidence == null ? "-" : pct(i.confidence * 100)}</b><span>Confidence</span></div>
        <div class="metric"><b>${i.risk == null ? "-" : pct(i.risk * 100)}</b><span>Slowdown risk</span></div>
        <div class="metric"><b>${i.cause === "normal" ? "-" : i.uncertain ? "Not certain" : "Clear"}</b><span>Diagnosis</span></div>
      </div>
      ${i.uncertain && i.cause !== "normal" ? `<p class="small">Most likely <b>${esc(CAUSES[i.cause] || i.cause)}</b>${
        others(i).length ? `, but the evidence also fits <b>${others(i).map((c) => esc(CAUSES[c] || c)).join(" or ")}</b>` : ""}.
        Treat it as a strong hint, not a verdict.</p>` : ""}
    </div>
    ${ev.warning_reasons?.length ? `<div class="card"><h2>Why WinSight warned</h2>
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
      : top && top.pid && i.status === "open" ? `<p><button class="primary" id="act">Take action on ${esc(progName(top))}...</button></p>` : ""}
    </div>`;
  $("#act")?.addEventListener("click", () => actionDialog({ ...top, group }));
}

function timelineTable(tl) {
  if (!tl || !tl.length) return "";
  return `<details><summary class="small">Timeline (${tl.length} checks)</summary><div class="table-wrap"><table>
    <tr><th>Time</th><th>State</th><th class="num">Risk</th><th>Cause</th></tr>
    ${tl.slice(-12).map((r) => `<tr><td class="small">${new Date(r.ts * 1000).toLocaleTimeString()}</td>
      <td>${esc(r.state)}</td><td class="num">${pct(r.risk * 100)}</td><td>${esc(CAUSES[r.cause] || r.cause)}</td></tr>`).join("")}
  </table></div></details>`;
}

// ----------------------------------------------------------------- action --
function actionDialog(proc, preset = null) {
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
      <p class="small muted">Protected Windows processes, other users' programs and WinSight itself are
        always refused. WinSight runs without administrator rights, so Windows itself blocks changes to
        administrator programs. Ending a program can lose its unsaved work.</p>
      <label class="row" style="font-weight:400"><input type="checkbox" name="confirm" required>
        I understand this changes a running program on this PC.</label>
      <div class="row"><button type="button" id="cancel">Cancel</button>
        <button class="danger" id="send">Apply</button></div>
    </form></div>`;
  m.hidden = false;
  const close = () => { m.hidden = true; m.innerHTML = ""; };
  $("#cancel").addEventListener("click", close);
  m.addEventListener("click", (e) => { if (e.target === m) close(); }, { once: true });
  $("#af").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    $("#send").disabled = true;
    const tab = tabs[+(f.get("tab") || 0)];
    const isTab = TAB_ACTIONS.includes(f.get("action")) && tab;
    const r = await api().act(f.get("action"), proc.pid, proc.name, proc.create_time ?? null, pool || f.get("tree") === "on",
                              isTab ? tab.tab_id : null, isTab ? tab.site : null);
    close();
    toast(r.ok ? r.detail : `Not done: ${r.detail}`);
    route();
  });
}

// ----------------------------------------------------------------- router --
async function route() {
  clearInterval(timer);
  const [, page, arg] = (location.hash || "#/now").split("/");
  document.querySelectorAll("#nav a").forEach((a) =>
    a.classList.toggle("active", a.dataset.tab === (page === "incident" ? "incidents" : page)));
  const pages = { now: [viewNow, 5000], history: [viewHistory, 30000], incidents: [viewIncidents, 15000],
                  incident: [() => viewIncident(decodeURIComponent(arg || "")), 15000] };
  const [fn, every] = pages[page] || pages.now;
  const run = () => fn().catch((err) => toast(`Could not read the local data: ${err.message || err}`));
  await run();
  // Refresh in place, but never while a dialog is open, the pointer is over the chart or a timeline is expanded.
  timer = setInterval(() => { if ($("#modal").hidden && !view.querySelector(".chart:hover, details[open]")) run(); }, every);
  if (page !== "now") api().status().then((s) => banner(s.agent)).catch(() => {});
}

window.addEventListener("hashchange", route);
if (window.pywebview && window.pywebview.api) route();
else window.addEventListener("pywebviewready", route, { once: true });
