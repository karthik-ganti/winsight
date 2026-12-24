/* WinSight desktop dashboard: this PC's data, read locally through window.pywebview.api.
   Labels, formatting and the building blocks shared with the website are in web/ui.js. */
"use strict";

const view = $("#view");
let timer = null;
let lastPage = null;
let historyMinutes = 60;
let incidentFilter = "all";

const api = () => window.pywebview.api;
const incHref = (i) => `#/incident/${encodeURIComponent(i.agent_incident_id)}`;

// ----------------------------------------------------------------- banner --
function banner(agent) {
  const b = $("#banner");
  if (agent.running) { b.hidden = true; return; }
  b.innerHTML = `<div class="row spread"><span>${icon("alert")}The WinSight agent is not running, so nothing new is
    being recorded${agent.last_seen ? ` (last data ${esc(ago(agent.last_seen))})` : ""}.</span>
    <button class="sm" id="start">${icon("play")}Start agent</button></div>`;
  b.hidden = false;
  $("#start").addEventListener("click", async () => toast(await api().start_agent()));
}

// -------------------------------------------------------------------- now --
async function viewNow() {
  const [s, incs, h] = await Promise.all([api().status(), api().incidents(), api().history(15)]);
  banner(s.agent);
  const sys = s.system || {}, a = s.assessment || {};
  const procs = s.top_processes || [], progs = s.programs || [], paused = s.suspended || [];
  if (!s.system) {
    view.innerHTML = `<div class="card">${emptyState("pulse", "No recordings yet",
      `Nothing found in ${esc(s.data_dir)}. Start the agent and come back in a minute.`)}</div>`;
    return;
  }
  const open = incs.find((i) => i.status === "open");
  const look = health({ state: a.state || "ok", online: s.agent.running, risk: a.risk, programs: progs, incident: open,
    lastSeen: sys.ts });
  if (!s.agent.running) Object.assign(look, { title: "Not recording", text: `The agent stopped ${ago(sys.ts)}. These numbers are from then.` });
  const facts = [s.agent.os, s.agent.ram_gb ? `${num(s.agent.ram_gb)} GB RAM` : "", sys.disk_free_gb != null ? `${num(sys.disk_free_gb)} GB disk free` : "",
    `agent ${s.agent.version || "-"}`, `WinSight itself: CPU ${pct(sys.agent_cpu_pct)}, ${num(sys.agent_rss_mb)} MB`].filter(Boolean);
  view.innerHTML = `
    <div class="page-head"><div><h1>This PC right now</h1>
      <p class="lede">${esc(s.agent.machine_id || "")}${a.cause && a.cause !== "normal" && !open ? ` · diagnosis: ${esc(CAUSES[a.cause] || a.cause)}` : ""}</p></div>
      ${toneChip(look)}</div>
    <section class="card status-card tone-${look.tone}">
      <div class="hero">${tile(look.icon)}<div><div class="hero-title">${esc(look.title)}</div>
        <div class="hero-text">${esc(look.text)}${open ? ` <a href="${incHref(open)}">See why</a>` : ""}</div></div></div>
      ${meters([["CPU", sys.cpu_pct], ["Memory", sys.mem_pct], ["Commit", sys.commit_pct], ["Disk busy", sys.disk_busy_pct],
        ["Slowdown risk", a.risk == null ? null : a.risk * 100, look.tone]])}
      <div>${h.system.length > 1 ? `<div class="chart-cap"><span>Last 15 minutes</span><a href="#/history">History</a></div>${trendChart(h, 150, false)}`
        : '<p class="muted small">The chart appears after a minute of recording.</p>'}</div>
      <div class="facts">${facts.map((f) => `<span>${esc(f)}</span>`).join("")}
        <span>${s.agent.running ? '<span class="live">Live</span> · ' : ""}updated ${esc(ago(sys.ts))}</span></div>
    </section>
    <div class="cols">
      <div><section class="card"><div class="card-head"><h2>${icon("chart")}Busiest programs</h2></div>
        ${progs.length ? `${programList(progs)}${adminNote(progs)}<details><summary>Individual processes</summary>${procTable(procs)}</details>`
          : procTable(procs)}</section></div>
      <div>
        ${pausedCard(paused)}
        ${networkCard(sys.net_sent_bps, sys.net_recv_bps, s.top_network)}
        <section class="card"><div class="card-head"><h2>${icon("bell")}Recent incidents</h2><a class="small" href="#/incidents">All</a></div>
          ${incs.length ? `<div class="list">${incidentRows(incs.slice(0, 5), { href: incHref })}</div>` : '<p class="muted">None recorded.</p>'}</section>
      </div>
    </div>`;
  bindCharts(view);
  view.querySelectorAll("[data-proc]").forEach((b) => b.addEventListener("click", () => actionDialog(procs[+b.dataset.proc])));
  view.querySelectorAll("[data-prog]").forEach((b) => b.addEventListener("click", () => actionDialog(progs[+b.dataset.prog])));
  view.querySelectorAll("[data-resume]").forEach((b) =>
    b.addEventListener("click", () => actionDialog(paused[+b.dataset.resume], "resume")));
  view.querySelectorAll("[data-end]").forEach((b) =>
    b.addEventListener("click", () => actionDialog(paused[+b.dataset.end], "terminate")));
}

// CPU, memory, slowdown risk and disk over a period, with incidents shaded.
function trendChart(h, height, ticks = true) {
  const t0 = h.since, t1 = h.now, n = 5;
  return lineChart({ t0, t1, height, label: "CPU, memory, slowdown risk and disk busy time over time",
    bands: h.incidents.map((i) => [i.started_at, i.ended_at || t1]),
    axis: ticks ? Array.from({ length: n + 1 }, (_, k) => clock(t0 + (k / n) * (t1 - t0))) : [clock(t0), clock(t1)],
    series: [{ key: "cpu_pct", label: "CPU", color: "var(--s-cpu)", rows: h.system },
             { key: "mem_pct", label: "Memory", color: "var(--s-mem)", rows: h.system },
             { key: "risk", label: "Risk", color: "var(--s-risk)", rows: h.risk, scale: 100 },
             { key: "disk_busy_pct", label: "Disk", color: "var(--s-disk)", rows: h.system }] });
}

// ---------------------------------------------------------------- history --
async function viewHistory() {
  const h = await api().history(historyMinutes);
  const ranges = [[15, "15 min"], [60, "1 hour"], [360, "6 hours"], [1440, "24 hours"]];
  const lasted = (i) => (!i.ended_at ? "still going" : i.status === "interrupted" ? "the agent stopped"
    : `lasted ${dur(i.started_at, i.ended_at)}`);
  view.innerHTML = `
    <div class="page-head"><div><h1>History</h1><p class="lede">CPU, memory, slowdown risk and disk on this PC. Point at the chart to see the values.</p></div>
      <div class="seg">${ranges.map(([m, l]) => `<button data-min="${m}" class="${m === historyMinutes ? "on" : ""}">${l}</button>`).join("")}</div></div>
    <section class="card">${h.system.length > 1 ? `${trendChart(h, 280)}
      <div class="key"><span><i class="band"></i>An incident was open</span><span>All values 0-100%</span></div>`
      : emptyState("chart", "Not enough data yet", "Nothing was recorded in this period.")}</section>
    <section class="card"><div class="card-head"><h2>${icon("bell")}Incidents in this period</h2></div>
      ${h.incidents.length ? `<div class="list">${h.incidents.map((i) => `<a class="item" href="${incHref(i)}">
        ${tile(KIND_ICONS[i.kind] || "alert", incidentTone(i))}
        <span class="main"><span class="title">${esc(i.cause ? causeText(i) : KINDS[i.kind] || i.kind)}</span>
          <span class="meta">${esc(KINDS[i.kind] || i.kind)} · ${esc(when(i.started_at))} · ${esc(lasted(i))}</span></span>
        <span class="end">${statusChip(i.status)}${icon("chev", "chev")}</span></a>`).join("")}</div>`
        : '<p class="muted">None. The PC ran smoothly.</p>'}</section>`;
  view.querySelectorAll("[data-min]").forEach((b) => b.addEventListener("click", () => {
    historyMinutes = +b.dataset.min;
    route();
  }));
  bindCharts(view);
}

// -------------------------------------------------------------- incidents --
async function viewIncidents() {
  const incs = await api().incidents();
  const open = incs.filter((i) => i.status === "open").length;
  const show = () => {
    const list = incs.filter((i) => incidentFilter === "all" || (incidentFilter === "open" ? i.status === "open"
      : i.status !== "open"));
    view.innerHTML = `
      <div class="page-head"><div><h1>Incidents</h1>
        <p class="lede">${incs.length ? `${plural(incs.length, "incident")} · ${open} open · ` : ""}everything the agent found on this PC, kept on this PC.</p></div>
        <div class="seg" role="tablist">${[["all", "All"], ["open", "Open"], ["closed", "Closed"]].map(([k, l]) =>
          `<button role="tab" data-f="${k}" class="${k === incidentFilter ? "on" : ""}" aria-selected="${k === incidentFilter}">${l}</button>`).join("")}</div></div>
      <section class="card">${list.length ? incidentGroups(list, { href: incHref })
        : emptyState("check", incs.length ? "Nothing here" : "No incidents yet", incs.length ? "No incidents match this filter."
          : "When this PC slows down, or WinSight predicts it will, the details appear here.")}</section>`;
    view.querySelectorAll("[data-f]").forEach((b) => b.addEventListener("click", () => { incidentFilter = b.dataset.f; show(); }));
  };
  show();
}

async function viewIncident(id) {
  const i = await api().incident(id);
  if (!i) { view.innerHTML = `<div class="card">${emptyState("alert", "Incident not found", "It may have been removed with old recordings.")}</div>`; return; }
  const ev = i.evidence || {}, top = ev.top_process, group = ev.process_group;
  const canAct = top && top.pid && top.can_act !== false && i.status === "open";
  view.innerHTML = `<div class="narrow"><a class="back" href="#/incidents">${icon("back")}Incidents</a>
    ${incidentStory(i, { deviceName: "This PC",
      actions: canAct ? `<button class="primary" id="act">${icon("bolt")}Take action on ${esc(progName(top))}...</button>` : "" })}</div>`;
  bindCharts(view);
  $("#act")?.addEventListener("click", () => actionDialog({ ...top, group }));
}

// ----------------------------------------------------------------- action --
function actionDialog(proc, preset = null) {
  const close = openModal(actionForm(proc, { preset, where: "this PC", send: "Apply",
    note: "Protected Windows processes, other users' programs and WinSight itself are always refused. Windows itself "
      + "blocks changes to administrator programs. Ending a program can lose its unsaved work." }));
  const tabs = mainTabs(proc);
  $("#cancel").addEventListener("click", close);
  $("#af").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    $("#send").disabled = true;
    const tab = tabs[+(f.get("tab") || 0)];
    const isTab = TAB_ACTIONS.includes(f.get("action")) && tab;
    const r = await api().act(f.get("action"), proc.pid, proc.name, proc.create_time ?? null, !!proc.tree || f.get("tree") === "on",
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
    a.classList.toggle("active", a.dataset.tab === (page === "incident" ? "incidents" : page || "now")));
  const pages = { now: [viewNow, 5000], history: [viewHistory, 30000], incidents: [viewIncidents, 15000],
                  incident: [() => viewIncident(decodeURIComponent(arg || "")), 15000] };
  const [fn, every] = pages[page] || pages.now;
  const changed = location.hash !== lastPage;
  lastPage = location.hash;
  if (changed) window.scrollTo(0, 0);
  const run = () => fn().catch((err) => toast(`Could not read the local data: ${err.message || err}`));
  await run();
  if (changed) enter(view);
  // Refresh in place, but never while a dialog is open, the pointer is on a chart or a list is expanded.
  timer = setInterval(() => { if ($("#modal").hidden && !view.querySelector(".lc.hover, details[open]")) run(); }, every);
  if (page !== "now") api().status().then((s) => banner(s.agent)).catch(() => {});
}

fillIcons();
window.addEventListener("hashchange", route);
if (window.pywebview && window.pywebview.api) route();
else window.addEventListener("pywebviewready", route, { once: true });
