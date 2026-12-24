/* WinSight shared UI: labels, formatting and the building blocks of both dashboards (the website
   and the desktop app). Builders return HTML strings; every value goes through esc(). */
"use strict";

const $ = (sel) => document.querySelector(sel);

// ----------------------------------------------------------------- labels --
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
// The one-line headline for a PC with an open incident of this kind.
const HEADLINES = {
  predicted: "May slow down soon", slowdown: "Slowing down", exhaustion: "Running out of memory",
  failure: "Programs keep failing", suspicious: "Suspicious activity", network: "Unusual network activity",
};
const KIND_ICONS = { predicted: "trend", slowdown: "gauge", exhaustion: "memory", failure: "alert",
  suspicious: "shield", network: "wifi" };
const STATUS = { open: "Open", acknowledged: "Acknowledged", resolved: "Resolved", interrupted: "Agent stopped" };
const STATES = { ok: "Healthy", warning: "Warning", incident: "Problem", offline: "Offline" };
const RESOURCE = { cpu: "High CPU use", memory: "High memory use", disk: "Heavy disk use",
  network: "Heavy network use" };
// Remote actions: [what the button says, what it does]
const ACTIONS = {
  close_tab: ["Close the browser tab", "Closes only that tab. The rest of the browser keeps running."],
  discard_tab: ["Discard the tab", "Frees the tab's memory. It stays in the tab bar and reloads when opened."],
  suspend: ["Pause it", "Suspends the program: it stops using the CPU until you resume it."],
  lower_priority: ["Lower its priority", "It keeps running, but other programs go first."],
  terminate: ["End it", "Closes the program at once. Unsaved work in it is lost."],
  resume: ["Resume it", "Lets a paused program run again."],
};
const DONE = { close_tab: "Closed a tab of", discard_tab: "Discarded a tab of", suspend: "Paused",
  lower_priority: "Lowered the priority of", terminate: "Ended", resume: "Resumed" };
const COMMAND = { pending: "Waiting for the PC", delivered: "Sent to the PC", succeeded: "Done", failed: "Failed",
  rejected: "Refused by the PC", expired: "Expired" };
const TAB_ACTIONS = ["close_tab", "discard_tab"];
const ADMIN_NOTE = "Programs marked Windows or Admin only are part of Windows or run with administrator "
  + "(SYSTEM) rights. WinSight runs without those rights on purpose, so it only reports them.";

// ------------------------------------------------------------ formatting --
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
    '"': "&quot;", "'": "&#39;" }[c]));
}
const cap = (s) => (s ? String(s).charAt(0).toUpperCase() + String(s).slice(1) : "");
const pct = (v) => (v == null ? "-" : `${Math.round(v)}%`);
const num = (v, d = 0) => (v == null ? "-" : Number(v).toFixed(d));
const mem = (mb) => (mb == null ? "-" : mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`);
const rate = (bps) => (bps == null ? "-" : bps >= 1048576 ? `${(bps / 1048576).toFixed(1)} MB/s`
  : `${Math.round(bps / 1024)} KB/s`);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
// "today 23:35", "yesterday 09:10", "21 Dec, 18:02"
function when(ts) {
  if (!ts) return "-";
  const d = new Date(ts * 1000), today = new Date();
  const days = Math.round((new Date(today.toDateString()) - new Date(d.toDateString())) / 86400000);
  if (days === 0) return `today ${clock(ts)}`;
  if (days === 1) return `yesterday ${clock(ts)}`;
  return `${d.toLocaleDateString([], { day: "numeric", month: "short" })}, ${clock(ts)}`;
}
function ago(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return when(ts);
}
function dur(a, b) {
  const s = Math.max(0, (b || Date.now() / 1000) - a);
  return s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
}
// SHAP inputs come in many units; show them the way a person would write them.
function fmtVal(v) {
  if (v == null) return "";
  if (typeof v !== "number") return String(v);
  const a = Math.abs(v);
  return a >= 1000 ? Math.round(v).toLocaleString() : a >= 100 ? String(Math.round(v)) : a >= 10 ? String(+v.toFixed(1))
    : String(+v.toFixed(2));
}

// ------------------------------------------------------------- programs --
// Plain program names (agent >= 0.8.1): "Google Chrome" instead of chrome.exe, and which programs
// WinSight may not change (part of Windows, or services with administrator rights).
const progName = (p) => p?.display_name || p?.name || "?";
const exeName = (p) => (p?.display_name && p.display_name.toLowerCase() !== String(p.name || "").toLowerCase()
  .replace(/\.exe$/, "") ? p.name : "");
// Tabs the WinSight browser extension found in a process (main frames only: those can be closed).
const mainTabs = (p) => (p?.tabs || []).filter((t) => t.frame !== "embedded" && t.tab_id != null);
const lockTag = (p) => (p?.can_act === false ? ` <span class="lock" title="${esc(p.note || ADMIN_NOTE)}">${icon("lock")}${
  p.category === "windows" ? "Windows" : "Admin only"}</span>` : "");
// Browser sub-process label ("Chrome tab"), and the site in the tab when the browser extension is linked.
const roleTag = (p) => (p && p.role_label ? ` · ${esc(p.role_label)}${p.tab_label ? `: <b>${esc(p.tab_label)}</b>` : ""}` : "");
function avatar(p) {
  const name = progName(p);
  const glyph = p?.category === "browser" ? icon("globe") : p?.category === "windows" ? icon("windows")
    : esc((name.match(/[A-Za-z0-9]/) || ["?"])[0].toUpperCase());
  return `<span class="avatar" aria-hidden="true">${glyph}</span>`;
}

// -------------------------------------------------------------- causes --
// What caused an incident: the model's diagnosis or, when it sees no known fault pattern
// ("normal"), the bottleneck resource and the processes the load came from.
const consumerLabel = (c) => c.tab ? `${c.tab.label} in ${c.name}`
  : c.name + (c.services?.length ? ` (${c.services[0]})` : "") + (c.count > 1 ? ` ×${c.count}` : "");
function causeText(i) {
  if (i.cause !== "normal") return CAUSES[i.cause] || i.cause || "-";
  const ev = i.evidence || {};
  const at = ev.attribution;
  if (at?.consumers?.length) return `${RESOURCE[at.resource] || "Load"}: ${at.consumers.map(consumerLabel).join(", ")}`;
  return ev.top_process?.name ? `Busiest process: ${ev.top_process.name}` : CAUSES.normal;
}
const others = (i) => ((i.evidence || {}).candidates || []).filter((c) => c !== i.cause);
// The plain sentence behind an incident: who is doing what.
function incidentLine(i) {
  const top = (i.evidence || {}).top_process, p = top ? progName(top) : "";
  switch (i.cause) {
    case "cpu_runaway": return p ? `${p} is using most of the CPU.` : "One program is using most of the CPU.";
    case "memory_leak": return p ? `Memory is filling up. ${p} is growing fastest.` : "Memory is filling up.";
    case "disk_bottleneck": return p ? `The disk is overloaded, mostly by ${p}.` : "The disk is overloaded.";
    case "resource_leak": return `${p || "A program"} keeps opening handles or threads.`;
    case "app_crash": return `${p || "A program"} keeps crashing.`;
    case "normal_heavy": return p ? `A heavy but normal workload: ${p}.` : "A heavy but normal workload.";
    case "suspicious": return p ? `${p} is behaving like malware might.` : "Activity that looks suspicious.";
    case "suspicious_upload": return "Data is leaving the PC in the background.";
    case "network_scan": return "A program is contacting many other computers.";
    case "network_flood": return "A flood of packets is arriving from the network.";
    case "normal": return `${causeText(i)}.`;
    default: return i.summary || causeText(i);
  }
}
const incidentTone = (i) => (i.status === "resolved" ? "ok" : i.status === "interrupted" ? "off"
  : i.kind === "predicted" ? "warn" : "bad");
const TONE_CHIP = { ok: "ok", warn: "warning", bad: "incident", off: "offline" };

// The headline for a PC: one line that says how it is doing, with a tone (ok / warn / bad / off).
function health({ state, online, risk, programs, incident, lastSeen }) {
  if (online === false) {
    return { tone: "off", icon: "unplug", chip: "Offline", title: "Offline",
      text: `Last seen ${ago(lastSeen)}. The numbers below are from then.` };
  }
  if (incident) {
    const tone = incident.kind === "predicted" ? "warn" : "bad";
    return { tone, icon: KIND_ICONS[incident.kind] || "alert", chip: tone === "warn" ? "Warning" : "Problem",
      title: HEADLINES[incident.kind] || KINDS[incident.kind] || "Needs attention", text: incidentLine(incident) };
  }
  if (state === "incident") return { tone: "bad", icon: "gauge", chip: "Problem", title: "Slowing down",
    text: `Slowdown risk is ${pct(risk * 100)}. WinSight is working out why.` };
  if (state === "warning") return { tone: "warn", icon: "trend", chip: "Warning", title: "May slow down soon",
    text: `Slowdown risk is ${pct(risk * 100)}, and rising.` };
  const top = (programs || [])[0];
  return { tone: "ok", icon: "check", chip: "Healthy", title: "Running smoothly",
    text: top ? `Nothing unusual. Busiest program: ${progName(top)}.` : "Nothing unusual." };
}

// --------------------------------------------------------------- pieces --
const chip = (cls, text) => `<span class="chip ${esc(cls)}">${esc(text)}</span>`;
const statusChip = (s) => chip(s, STATUS[s] || cap(s));
const toneChip = (h) => chip(TONE_CHIP[h.tone], h.chip);
const tile = (name, tone = "") => `<span class="tile ${tone}">${icon(name)}</span>`;
const emptyState = (iconName, title, text, action = "") => `<div class="empty">${tile(iconName, "brand")}
  <b>${esc(title)}</b>${text ? `<div>${text}</div>` : ""}${action}</div>`;
const SKELETON = '<div class="skeleton short"></div><div class="skeleton"></div><div class="skeleton"></div>';

// Bars for CPU / memory / disk... A bar turns amber from 85% and red from 95%, unless a tone is given.
function meters(items, compact = false) {
  return `<div class="meters${compact ? " compact" : ""}">${items.map(([label, v, tone]) => {
    const level = tone ? `tone-${tone}` : v >= 95 ? "max" : v >= 85 ? "hi" : "";
    const w = v == null ? 0 : Math.max(v > 0 ? 1.5 : 0, Math.min(100, v));
    return `<div class="meter ${level}"><span>${esc(label)}</span>
      <div class="track" role="img" aria-label="${esc(label)} ${pct(v)}"><i style="width:${w}%"></i></div><b>${pct(v)}</b></div>`;
  }).join("")}</div>`;
}

// Busiest programs: name, what it is, and a CPU bar. act: show the Actions button.
function programList(progs, { act = true } = {}) {
  return `<div class="progs">${progs.map((g, i) => {
    const cpu = g.total_cpu_pct ?? g.cpu_pct, ram = g.total_private_mb ?? g.private_mb;
    const meta = [g.about, g.name, g.count > 1 ? plural(g.count, "process", "processes") : ""].filter(Boolean);
    return `<div class="prog">${avatar(g)}
      <div><div class="name">${esc(progName(g))}${lockTag(g)}</div>
        <div class="meta">${meta.map(esc).join(" · ")}${roleTag(g)}</div>
        <div class="usage"><div class="track"><i style="width:${Math.min(100, cpu || 0)}%"></i></div>
          <span>CPU <b>${pct(cpu)}</b></span><span>Memory <b>${mem(ram)}</b></span></div></div>
      ${act && g.can_act !== false ? `<div class="prog-actions"><button class="sm" data-prog="${i}"
        aria-label="Actions for ${esc(progName(g))}">${icon("bolt")}<span>Actions</span></button></div>` : ""}
    </div>`;
  }).join("")}</div>`;
}
const adminNote = (list) => (list.some((g) => g.can_act === false) ? `<p class="note">${icon("lock")}<span>${esc(ADMIN_NOTE)}</span></p>` : "");

// Individual processes (the detail behind the programs list)
function procTable(procs, { act = true } = {}) {
  if (!procs.length) return '<p class="muted">No data yet.</p>';
  return `<div class="table-wrap"><table>
    <tr><th>Process</th><th class="num">PID</th><th class="num">CPU</th><th class="num">Memory</th>${act ? "<th></th>" : ""}</tr>
    ${procs.map((p, i) => `<tr><td>${esc(progName(p))}${lockTag(p)}${roleTag(p)}
        ${exeName(p) ? `<div class="small muted">${esc(exeName(p))}</div>` : ""}</td><td class="num">${p.pid}</td>
      <td class="num">${pct(p.cpu_pct)}</td><td class="num">${mem(p.private_mb)}</td>
      ${act ? `<td>${p.can_act === false ? "" : `<button class="sm" data-proc="${i}">Actions</button>`}</td>` : ""}</tr>`).join("")}
  </table></div>`;
}

function pausedCard(paused) {
  if (!paused.length) return "";
  return `<section class="card"><div class="card-head"><h2>${icon("pause")}Paused by WinSight</h2></div>
    <p class="sub">Resume them when the PC has recovered, or end them.</p>
    <div class="progs">${paused.map((p, i) => `<div class="prog">${avatar(p)}
      <div><div class="name">${esc(progName(p))}</div>
        <div class="meta">${esc(p.name)}${p.count > 1 ? ` · ${plural(p.count, "process", "processes")}` : ""}${roleTag(p)}</div></div>
      <div class="prog-actions"><button class="sm" data-resume="${i}">${icon("play")}Resume</button>
        <button class="sm quiet red" data-end="${i}">End</button></div></div>`).join("")}</div></section>`;
}

// Network (agent >= 0.8): upload/download and the programs talking to the network.
function networkCard(up, down, talkers) {
  talkers = talkers || [];
  if (up == null && down == null && !talkers.length) return "";
  return `<section class="card"><div class="card-head"><h2>${icon("wifi")}Network</h2></div>
    <div class="split"><div class="stat"><span>${icon("up")}Upload</span><b>${rate(up)}</b></div>
      <div class="stat"><span>${icon("down")}Download</span><b>${rate(down)}</b></div></div>
    ${talkers.length ? `<div class="list">${talkers.map((t) => `<div class="item">${avatar(t)}
      <div class="main"><span class="title">${esc(progName(t))}</span>
        <span class="meta">${plural(t.remote_ips_60s ?? 0, "address", "addresses")} a minute${t.half_open
          ? ` · ${t.half_open} unanswered` : ""}</span></div>
      <div class="end num">${rate(t.net_bps)}</div></div>`).join("")}</div>
    <p class="note">${icon("shield")}<span>Only counts leave this PC, never the addresses themselves.</span></p>` : ""}
  </section>`;
}

// Incidents as rows: what it was, where and when, and its status. href(i) gives the link.
function incidentRows(incs, { names = {}, href = (i) => `#/incident/${i.id}` } = {}) {
  return incs.map((i) => `<a class="item" href="${esc(href(i))}">
      ${tile(KIND_ICONS[i.kind] || "alert", incidentTone(i))}
      <span class="main"><span class="title">${esc(causeText(i))}</span>
        <span class="meta">${esc(KINDS[i.kind] || i.kind)}${names[i.device_id] ? ` · ${esc(names[i.device_id])}` : ""}
          · ${esc(ago(i.started_at))}${i.uncertain && i.cause !== "normal" ? " · not certain" : ""}</span></span>
      <span class="end">${statusChip(i.status)}${icon("chev", "chev")}</span></a>`).join("");
}
// Rows grouped by day: "Today", "Yesterday", "21 Dec"
function incidentGroups(incs, opts) {
  const day = (ts) => { const w = when(ts); return w.startsWith("today") ? "Today" : w.startsWith("yesterday") ? "Yesterday" : w.split(",")[0]; };
  const groups = [];
  for (const i of incs) {
    const d = day(i.started_at);
    if (!groups.length || groups[groups.length - 1][0] !== d) groups.push([d, []]);
    groups[groups.length - 1][1].push(i);
  }
  return groups.map(([d, list]) => `<div class="group-label">${esc(d)}</div><div class="list">${incidentRows(list, opts)}</div>`).join("");
}

function commandList(cmds) {
  if (!cmds?.length) return "";
  return `<div class="done-list">${cmds.map((c) => `<div class="done">${icon(c.status === "succeeded" ? "check"
    : c.status === "failed" || c.status === "rejected" ? "x" : "clock")}<span><b>${esc(DONE[c.action] || c.action)}
    ${esc(progName(c.target))}</b>${c.target.site ? ` (${esc(c.target.site)})` : ""} · ${esc(COMMAND[c.status] || c.status)}${
    c.result?.recovered === true ? ", the PC recovered" : c.result?.recovered === false ? ", not recovered yet" : ""}
    ${c.result?.detail && c.status !== "succeeded" ? `<span class="muted">(${esc(c.result.detail)})</span>` : ""}
    <span class="muted">· ${esc(ago(c.created_at))}</span></span></div>`).join("")}</div>`;
}

// ------------------------------------------------------------- the story --
// One incident as a story: what happened, why WinSight thinks so, what is involved, what to do.
// opts.actions: buttons for the last step (each app has its own); opts.commands: actions already taken.
function incidentStory(i, { actions = "", commands = "", deviceName = "" } = {}) {
  const ev = i.evidence || {}, top = ev.top_process, group = ev.process_group, tabs = mainTabs(top);
  const unsure = i.uncertain && i.cause !== "normal";
  const step = (n, title, body) => `<section class="card"><div class="card-head"><h2><span class="n">${n}</span>${esc(title)}</h2></div>${body}</section>`;
  const head = `<div class="page-head"><div>
      <div class="eyebrow">${icon(KIND_ICONS[i.kind] || "alert")}${esc(KINDS[i.kind] || i.kind)}${deviceName ? ` · ${esc(deviceName)}` : ""}</div>
      <div class="title-row"><h1>${esc(causeText(i))}</h1>${statusChip(i.status)}</div>
      <p class="lede">Started ${esc(when(i.started_at))}${i.status === "interrupted"
        ? ` · the agent stopped while it was open (last check ${esc(when(i.ended_at))})`
        : i.ended_at ? ` · lasted ${dur(i.started_at, i.ended_at)}` : " · still going"}${i.confidence != null && i.cause !== "normal"
        ? ` · ${pct(i.confidence * 100)} confident` : ""}${unsure ? " · not certain" : ""}</p></div></div>`;
  const what = `<p class="lead-text">${esc(i.summary)}</p>
    ${ev.time_to_impact_s != null ? `<div class="callout">${icon("clock")}Expected impact in about ${esc(dur(0, ev.time_to_impact_s))}</div>` : ""}
    ${ev.warning_reasons?.length ? `<ul class="ticks">${ev.warning_reasons.map((r) => `<li>${icon("dot")}<span>${esc(cap(r))}</span></li>`).join("")}</ul>` : ""}
    ${networkFacts(ev.network)}
    ${unsure ? `<p class="note">${icon("info")}<span>Most likely <b>${esc(CAUSES[i.cause] || i.cause)}</b>${others(i).length
      ? `, but the evidence also fits <b>${others(i).map((c) => esc(CAUSES[c] || c)).join(" or ")}</b>` : ""}. Treat it as a strong hint, not a verdict.</span></p>` : ""}`;
  const why = (i.explanation || []).length ? step(2, "Why WinSight thinks so", `<p class="sub">How much each signal pushed the model towards this diagnosis (SHAP).</p>${shapChart(i.explanation)}`) : "";
  const involved = [
    top ? `<div class="focus">${avatar(top)}<div><div class="name">${esc(progName(top))}${lockTag(top)}</div>
      <div class="meta">${[top.about, top.name, top.pid ? `PID ${top.pid}` : "", top.cpu_pct != null ? `CPU ${pct(top.cpu_pct)}` : "",
        top.mem_growth_mb ? `memory +${Math.round(top.mem_growth_mb)} MB/min` : "", top.handle_growth ? `handles +${Math.round(top.handle_growth)}/min` : "",
        top.restarts ? `${top.restarts} restarts` : ""].filter(Boolean).map(esc).join(" · ")}${roleTag(top)}</div></div></div>` : "",
    top?.tree && top.children ? `<p>It started <b>${plural(top.children, "worker process", "worker processes")}</b> that produce the load; an action on it also applies to all of them.</p>`
    : group ? `<p>${group.count} processes of <b>${esc(group.display_name || group.name)}</b> use ${pct(group.cpu_pct_total)} CPU together.</p>` : "",
    tabs.length ? `<p>Browser tab${tabs.length > 1 ? "s" : ""} in this process: ${tabs.map((t) => `<b>${esc(t.site || "new tab")}</b>${t.title
      ? ` "${esc(t.title)}"` : ""} <span class="muted">(${t.focused ? "in front" : t.visible ? "visible" : "hidden"}${t.audible ? ", playing audio" : ""})</span>`).join(", ")}.</p>`
    : top && top.role === "tab" ? `<p class="small muted">This is one browser tab process (all tabs of one site share it). Ending it closes only those tabs; the browser then shows a "page crashed" message on exactly the tab(s) that caused the load.</p>` : "",
    i.cause === "normal" ? attribution(ev) : "",
    ev.network?.candidates?.length ? `<p>Windows does not say which program sent the data. Programs connected to other computers all minute, most likely first: <b>${ev.network.candidates.map(esc).join(", ")}</b>.</p>` : "",
    timeline(ev.timeline),
  ].join("");
  const recs = (i.recommendations || []);
  const todo = `${recs.length ? `<ul class="ticks">${recs.map((r) => `<li>${icon("arrow")}<span>${esc(r)}</span></li>`).join("")}</ul>` : ""}
    ${top && top.pid && top.can_act === false ? `<p class="note">${icon("lock")}<span>${esc(top.note || ADMIN_NOTE)}</span></p>` : ""}
    ${actions ? `<div class="actions">${actions}</div>` : ""}${commands}`;
  let n = 1;
  return `${head}<div class="story">${step(n++, "What happened", what)}${why ? (n++, why) : ""}${
    involved.trim() ? step(n++, "What is involved", involved) : ""}${step(n, "What you can do", todo || '<p class="muted">Nothing to do.</p>')}</div>`;
}
function networkFacts(n) {
  if (!n) return "";
  return `${(n.reasons || []).length ? `<ul class="ticks">${n.reasons.map((r) => `<li>${icon("dot")}<span>${esc(cap(r))}</span></li>`).join("")}</ul>` : ""}
    <div class="split" style="margin-top:12px"><div class="stat"><span>${icon("up")}Upload (1 min)</span><b>${rate(n.up_bps)}</b></div>
      <div class="stat"><span>${icon("down")}Download (1 min)</span><b>${rate(n.down_bps)}</b></div>
      <div class="stat"><span>Addresses one program contacted</span><b>${n.remote_ips == null ? "-" : Math.round(n.remote_ips)}</b></div>
      <div class="stat"><span>Packets in per second</span><b>${n.rx_pps == null ? "-" : Math.round(n.rx_pps).toLocaleString()}</b></div></div>
    ${(n.talkers || []).length ? `<p class="small">Programs on the network: ${n.talkers.map((t) =>
      `<b>${esc(t.name)}</b> (${rate(t.net_bps)}, ${plural(t.remote_ips_60s ?? 0, "address", "addresses")})`).join(", ")}</p>` : ""}
    ${(n.kinds || []).includes("flood") ? '<p class="small">The packets come from another device on the network, not from a program on this PC.</p>' : ""}`;
}
function attribution(ev) {
  const at = ev.attribution;
  if (!at?.consumers?.length) return "";
  const amount = (c) => at.resource === "memory" ? mem(c.private_mb)
    : at.resource === "disk" || at.resource === "network" ? `${(c.value / 1048576).toFixed(1)} MB/s` : `CPU ${pct(c.cpu_pct)}`;
  return `<p class="sub" style="margin:0 0 6px">Where the load came from. This does not match a fault type WinSight was
      trained on, so these are the programs that used most of the ${at.resource === "cpu" ? "CPU" : esc(at.resource)} in the last minute.</p>
    <div class="progs">${at.consumers.map((c) => `<div class="prog">${avatar(c)}<div>
      <div class="name">${esc(progName(c))}${lockTag(c)}</div>
      <div class="meta">${[c.what, c.name, c.count > 1 ? plural(c.count, "process", "processes") : ""].filter(Boolean).map(esc).join(" · ")}</div>
      ${c.services?.length ? `<div class="meta">Windows services: ${esc(c.services.join(", "))}</div>` : ""}
      ${c.tab ? `<div class="meta">Mostly the browser tab <b>${esc(c.tab.label)}</b></div>` : ""}</div>
      <div class="num"><b>${esc(amount(c))}</b></div></div>`).join("")}</div>`;
}
// Diverging bars: right (warm) pushed towards this cause, left (cool) away from it.
function shapChart(expl) {
  const max = Math.max(1e-9, ...expl.map((f) => Math.abs(f.shap)));
  return `<div class="shap">${expl.map((f) => `<div class="shap-row">
      <div class="shap-label">${esc(cap(f.label || f.feature))}<span>${esc(fmtVal(f.value))}</span></div>
      <div class="shap-track" title="${f.shap >= 0 ? "Towards" : "Away from"} this cause: ${Math.abs(f.shap).toFixed(2)}">
        <i class="${f.shap >= 0 ? "to" : "away"}" style="width:${Math.max(1, (Math.abs(f.shap) / max) * 50)}%"></i></div>
    </div>`).join("")}</div>
    <div class="key"><span><i class="to"></i>Points to this cause</span><span><i class="away"></i>Points away from it</span></div>`;
}
// The checks the agent made while the incident was open: risk over time, then the exact values.
function timeline(tl) {
  if (!tl || tl.length < 2) return "";
  const t0 = tl[0].ts, t1 = tl[tl.length - 1].ts;
  return `<div style="margin-top:14px">
    <div class="chart-cap"><span>Slowdown risk while it was open</span><span>${plural(tl.length, "check")}</span></div>
    ${lineChart({ series: [{ key: "risk", label: "Risk", color: "var(--s-risk)", rows: tl, scale: 100 }], t0, t1, height: 90,
      axis: [clock(t0), clock(t1)], label: "Slowdown risk at each check" })}
    <details><summary>Every check</summary><div class="table-wrap"><table>
      <tr><th>Time</th><th>State</th><th class="num">Risk</th><th>Cause</th></tr>
      ${tl.slice(-12).map((r) => `<tr><td>${new Date(r.ts * 1000).toLocaleTimeString()}</td><td>${esc(STATES[r.state] || r.state)}</td>
        <td class="num">${pct(r.risk * 100)}</td><td>${esc(CAUSES[r.cause] || r.cause)}</td></tr>`).join("")}
    </table></div></details></div>`;
}

// ---------------------------------------------------------------- charts --
// Lines on a 0-100% scale with labels at their ends, a hover crosshair and a tooltip.
// series: [{key, label, color, rows: [{ts, [key]}], scale}] - each series may have its own rows.
const CHARTS = new Map();
let chartSeq = 0;
function lineChart({ series, t0, t1, bands = [], height = 140, axis = null, label = "" }) {
  const id = `lc${++chartSeq}`, W = 1000, H = height;
  CHARTS.set(id, { series, t0, t1 });
  if (CHARTS.size > 20) CHARTS.delete(CHARTS.keys().next().value);
  const x = (t) => ((t - t0) / Math.max(1, t1 - t0)) * W;
  const y = (v) => H - 2 - (Math.max(0, Math.min(100, v)) / 100) * (H - 4);
  const path = (s) => {
    let d = "", last = null;
    for (const r of s.rows) {
      if (r[s.key] == null) continue;
      // break the line across gaps (agent stopped, PC asleep) instead of drawing a ramp
      d += `${last == null || r.ts - last > 180 ? "M" : "L"}${x(r.ts).toFixed(1)},${y(r[s.key] * (s.scale || 1)).toFixed(1)}`;
      last = r.ts;
    }
    return d;
  };
  const ends = series.map((s) => {
    const r = [...s.rows].reverse().find((row) => row[s.key] != null);
    return r ? { s, v: r[s.key] * (s.scale || 1), top: (y(r[s.key] * (s.scale || 1)) / H) * 100 } : null;
  }).filter(Boolean).sort((a, b) => a.top - b.top);
  const gap = (17 / H) * 100; // keep end labels at least one line apart
  for (let k = 1; k < ends.length; k++) ends[k].top = Math.max(ends[k].top, ends[k - 1].top + gap);
  const over = ends.length ? ends[ends.length - 1].top - (100 - gap / 2) : 0;
  if (over > 0) ends.forEach((e) => (e.top -= over));
  return `<div class="lc" id="${id}" style="--h:${H}px"><div class="lc-plot">
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(label)}">
        <g class="grid">${[50, 100].map((v) => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}
          <line class="base" x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}"/></g>
        ${bands.filter(([a, b]) => b >= t0 && a <= t1).map(([a, b]) => `<rect class="band" x="${x(Math.max(t0, a))}" y="0" width="${Math.max(3, x(Math.min(t1, b)) - x(Math.max(t0, a)))}" height="${H}"/>`).join("")}
        ${series.map((s) => `<path d="${path(s)}" style="stroke:${s.color}"/>`).join("")}
        <line class="cursor" x1="-10" x2="-10" y1="0" y2="${H}"/>
      </svg>
      <div class="lc-ends">${ends.map((e) => `<span style="top:${e.top.toFixed(1)}%"><i style="background:${e.s.color}"></i>${esc(e.s.label)} <b>${pct(e.v)}</b></span>`).join("")}</div>
      <div class="chart-tip" hidden></div></div>
    ${axis ? `<div class="lc-axis">${axis.map((a) => `<span>${esc(a)}</span>`).join("")}</div>` : ""}</div>`;
}
function nearest(rows, key, ts) {
  let best = null;
  for (const r of rows) if (r[key] != null && (!best || Math.abs(r.ts - ts) < Math.abs(best.ts - ts))) best = r;
  return best && Math.abs(best.ts - ts) <= 180 ? best : null;
}
// Hover (mouse) or touch-and-drag shows the values at that moment.
function bindCharts(root = document) {
  root.querySelectorAll(".lc").forEach((el) => {
    const c = CHARTS.get(el.id);
    const svg = el.querySelector("svg"), tip = el.querySelector(".chart-tip"), cur = el.querySelector(".cursor");
    if (!c || !svg) return;
    const leave = () => { tip.hidden = true; el.classList.remove("hover"); };
    const move = (e) => {
      const r = svg.getBoundingClientRect(), f = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      const ts = c.t0 + f * (c.t1 - c.t0);
      const vals = c.series.map((s) => [s, nearest(s.rows, s.key, ts)]).filter(([, row]) => row);
      if (!vals.length) { leave(); return; }
      el.classList.add("hover");
      cur.setAttribute("x1", f * 1000); cur.setAttribute("x2", f * 1000);
      tip.innerHTML = `<b>${clock(vals[0][1].ts)}</b>${vals.map(([s, row]) => `<div><i style="background:${s.color}"></i>${esc(s.label)}
        <b>${pct(row[s.key] * (s.scale || 1))}</b></div>`).join("")}`;
      tip.hidden = false;
      const left = e.clientX - r.left + 14;
      tip.style.left = `${left + tip.offsetWidth > r.width ? e.clientX - r.left - tip.offsetWidth - 14 : left}px`;
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointerleave", leave);
    svg.addEventListener("pointercancel", leave);
  });
}

// --------------------------------------------------------------- actions --
// The action dialog's form. where: "my PC" or "this PC"; send: the button text; paused: a program
// WinSight paused (offer Resume first).
function actionForm(proc, { preset = null, where = "my PC", send = "Send", note = "" } = {}) {
  const pool = !!proc.tree; // a worker pool (python.exe that started 42 workers): always the whole program
  const canTree = !pool && proc.group && proc.group.count > 1;
  const workers = proc.children ?? ((proc.count || 1) - 1);
  const tabs = mainTabs(proc);
  const keys = Object.keys(ACTIONS).filter((k) => (tabs.length || !TAB_ACTIONS.includes(k))
    && (k !== "resume" || preset === "resume" || preset === "terminate"));
  const chosen = preset || (tabs.length ? "close_tab" : "suspend");
  return `<div class="card" role="dialog" aria-modal="true" aria-labelledby="mt">
    <h2 id="mt">Action on ${esc(progName(proc))}</h2>
    <p class="sub">${pool ? `${esc(proc.name)}, PID ${proc.pid}: the process that started the others`
      : `${proc.count > 1 ? `Busiest of its ${proc.count} processes: ` : ""}${esc(proc.name)}, PID ${proc.pid}`}</p>
    <form id="af">
      <div class="choices" role="radiogroup" aria-label="Action">${keys.map((k) => `<label class="choice${k === "terminate" ? " risky" : ""}">
        <input type="radio" name="action" value="${k}" ${k === chosen ? "checked" : ""}><span>${esc(ACTIONS[k][0])}
        <small>${esc(ACTIONS[k][1])}</small></span></label>`).join("")}</div>
      ${tabs.length ? `<label>Tab <select name="tab">${tabs.map((t, n) => `<option value="${n}">${esc(t.site || "new tab")}
        ${t.title ? `- ${esc(t.title.slice(0, 40))}` : ""} (${t.focused ? "in front" : t.visible ? "visible" : "hidden"})</option>`).join("")}</select></label>
        <p class="small muted" style="margin:0">Ending the whole process closes every tab listed here.</p>` : ""}
      ${pool && workers > 0 ? `<p class="note" style="margin:0">${icon("info")}<span>Applies to <b>${esc(progName(proc))}</b> and all
        ${workers} of its worker processes, so the whole program stops using the CPU.</span></p>` : ""}
      ${canTree ? '<label class="check"><input type="checkbox" name="tree"> Also apply to its child processes</label>' : ""}
      <p class="small muted" style="margin:0">${esc(note)}</p>
      <label class="check"><input type="checkbox" name="confirm" required>
        I understand this changes a running program on ${esc(where)}.</label>
      <div class="actions"><button type="button" id="cancel">Cancel</button>
        <button class="danger" id="send">${esc(send)}</button></div>
    </form></div>`;
}
// Opens #modal with the given HTML; returns a function that closes it.
function openModal(html) {
  const m = $("#modal");
  m.innerHTML = html;
  m.hidden = false;
  const close = () => { m.hidden = true; m.innerHTML = ""; m.onclick = null; document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  m.onclick = (e) => { if (e.target === m) close(); };
  document.addEventListener("keydown", onKey);
  return close;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 4000);
}

// Page change: fade the new page in (not on the 10-second refreshes).
function enter(view) {
  view.classList.add("enter");
  clearTimeout(enter.timer);
  enter.timer = setTimeout(() => view.classList.remove("enter"), 450);
}

// ----------------------------------------------------------------- icons --
const ICONS = {
  laptop: '<rect x="4" y="5" width="16" height="11" rx="1.8"/><path d="M2 19.5h20"/>',
  pc: '<rect x="3" y="4" width="18" height="12" rx="1.8"/><path d="M8.5 20h7M12 16v4"/>',
  bell: '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
  sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  logout: '<path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4"/><path d="M10 8l-4 4 4 4M6 12h10"/>',
  chev: '<path d="M9.5 6l6 6-6 6"/>',
  back: '<path d="M14.5 6l-6 6 6 6"/>',
  arrow: '<path d="M5 12h13M13 7l5 5-5 5"/>',
  trend: '<path d="M3 17l6-6 4 4 7-7"/><path d="M14 8h6v6"/>',
  gauge: '<path d="M4.5 18a8.5 8.5 0 1 1 15 0"/><path d="M12 14l3.5-4.5"/><circle cx="12" cy="14.5" r="1"/>',
  memory: '<rect x="3" y="7" width="18" height="10" rx="1.5"/><path d="M7 11v2M11 11v2M15 11v2M7 17v2M17 17v2M12 17v2"/>',
  alert: '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4M12 17.2v.3"/>',
  shield: '<path d="M12 3l8 3v6c0 4.8-3.4 8-8 9-4.6-1-8-4.2-8-9V6z"/>',
  wifi: '<path d="M2.5 9a14 14 0 0 1 19 0M5.5 12.5a9.5 9.5 0 0 1 13 0M9 16a4.5 4.5 0 0 1 6 0"/><circle cx="12" cy="19" r=".6"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  bolt: '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 8v.2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  download: '<path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/>',
  pause: '<path d="M9 5.5v13M15 5.5v13"/>',
  play: '<path d="M8 5.5l11 6.5-11 6.5z"/>',
  up: '<path d="M12 19V5M6.5 10.5L12 5l5.5 5.5"/>',
  down: '<path d="M12 5v14M6.5 13.5L12 19l5.5-5.5"/>',
  globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.5 2.6 3.5 5.4 3.5 8.5s-1 5.9-3.5 8.5c-2.5-2.6-3.5-5.4-3.5-8.5s1-5.9 3.5-8.5z"/>',
  windows: '<rect x="4.5" y="4.5" width="6.5" height="6.5" rx="1"/><rect x="13" y="4.5" width="6.5" height="6.5" rx="1"/><rect x="4.5" y="13" width="6.5" height="6.5" rx="1"/><rect x="13" y="13" width="6.5" height="6.5" rx="1"/>',
  unplug: '<path d="M8 8l8 8M9 4v4M15 4v4M7 8h10v3a5 5 0 0 1-5 5 5 5 0 0 1-5-5zM12 16v4"/>',
  phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.2"/><path d="M11 18.5h2"/>',
  user: '<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
  pulse: '<path d="M3 12h4l2.5-6.5 5 13L17 12h4"/>',
  chart: '<path d="M4 4.5v15h16"/><path d="M8 15l3.5-4 3 2.5L19 8"/>',
  trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13"/>',
  dot: '<circle cx="12" cy="12" r="2.6" fill="currentColor" stroke="none"/>',
};
const icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;
// <a data-icon="bell"> in the page markup gets its icon here
function fillIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    if (!el.querySelector("svg.i")) el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon));
  });
}
