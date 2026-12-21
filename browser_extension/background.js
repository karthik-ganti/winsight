/* WinSight Tab Monitor - background service worker.
 *
 * The WinSight agent sees every browser process and its CPU and memory use, but not which web
 * page runs inside a tab process. This extension tells it: for every tab, the site it shows and
 * the browser's internal ID of the process that renders each of its frames. The agent matches
 * that ID with the "--renderer-client-id" in the tab process's command line, which gives an
 * exact tab <-> Windows process mapping (no guessing from timing).
 *
 * Link: Chrome "native messaging". The browser starts the small WinSight helper program
 * (WinSightBrowserHost.exe) and connects it to this worker over stdin/stdout; the helper passes
 * the data to the agent through files in %LOCALAPPDATA%\WinSight\browser. Nothing goes to the
 * network. An open native port also keeps this service worker alive.
 *
 * Privacy: only the site name (host, e.g. "www.youtube.com") leaves the extension, never the
 * full address. Page titles are off unless switched on in the popup. Incognito tabs are skipped.
 */
"use strict";

const HOST = "com.winsight.browser";
let port = null;
let linked = false;          // the helper answered at least once on this port
let lastError = "";
let usage = null;            // per-tab CPU / memory, measured by the agent

function siteOf(url) {
  try {
    const u = new URL(url);
    if (u.protocol === "http:" || u.protocol === "https:") return u.hostname;
    if (u.protocol === "chrome:" || u.protocol === "edge:") return `${u.protocol}//${u.hostname}`;
    if (u.protocol === "chrome-extension:" || u.protocol === "extension:") return `extension:${u.hostname}`;
    return u.protocol.replace(":", "");   // file, about, data, blob ...
  } catch {
    return "";
  }
}

async function snapshot() {
  const { titles = false } = await chrome.storage.local.get("titles");
  const [tabs, wins] = await Promise.all([chrome.tabs.query({}), chrome.windows.getAll()]);
  const focusedWin = wins.find((w) => w.focused)?.id;
  const minimized = new Set(wins.filter((w) => w.state === "minimized").map((w) => w.id));
  const out = [];
  for (const t of tabs) {
    if (t.incognito) continue;
    let frames = [];
    try {
      frames = (await chrome.webNavigation.getAllFrames({ tabId: t.id })) || [];
    } catch {
      frames = [];   // discarded or still loading
    }
    const byProc = new Map();
    for (const f of frames) {
      if (f.processId == null || f.processId < 0) continue;
      const p = byProc.get(f.processId) || { main: false, sites: new Set() };
      if (f.frameId === 0) p.main = true;
      else if (siteOf(f.url) && !["about", "data", "blob", "javascript"].includes(siteOf(f.url))) p.sites.add(siteOf(f.url));
      byProc.set(f.processId, p);
    }
    const tab = {
      id: t.id, window: t.windowId, site: siteOf(t.url || t.pendingUrl || ""),
      active: !!t.active, minimized: minimized.has(t.windowId),
      focused: !!t.active && t.windowId === focusedWin && !minimized.has(t.windowId),
      audible: !!t.audible, discarded: !!t.discarded, frozen: !!t.frozen, pinned: !!t.pinned,
      last_accessed: t.lastAccessed ? t.lastAccessed / 1000 : null,
      frames: [...byProc].map(([id, p]) => ({ process_id: id, main: p.main, sites: [...p.sites].slice(0, 5) })),
    };
    if (titles) tab.title = (t.title || "").slice(0, 120);
    out.push(tab);
  }
  return { type: "snapshot", ts: Date.now() / 1000, tabs: out, titles,
           ext_version: chrome.runtime.getManifest().version };
}

async function runCommand(msg) {
  const res = { type: "result", id: msg.id };
  try {
    const t = await chrome.tabs.get(msg.tab_id);
    if (msg.site && siteOf(t.url || "") !== msg.site) throw new Error("the tab now shows a different site");
    if (msg.action === "close_tab") {
      await chrome.tabs.remove(t.id);
      res.detail = `closed the ${siteOf(t.url)} tab`;
    } else if (msg.action === "discard_tab") {
      if (t.active) throw new Error("this tab is in front; only background tabs can be discarded - close it instead");
      await chrome.tabs.discard(t.id);
      res.detail = `discarded the ${siteOf(t.url)} tab (it reloads when you click it)`;
    } else {
      throw new Error(`unknown action ${msg.action}`);
    }
    res.status = "succeeded";
  } catch (e) {
    res.status = "failed";
    res.detail = String(e?.message || e);
  }
  return res;
}

async function onHostMessage(msg) {
  linked = true;
  try {
    if (msg.type === "snapshot") port?.postMessage(await snapshot());
    else if (msg.type === "usage") usage = msg;
    else if (msg.type === "command") port?.postMessage(await runCommand(msg));
  } catch (e) {
    lastError = String(e?.message || e);
  }
}

function connect() {
  if (port) return;
  try {
    port = chrome.runtime.connectNative(HOST);
  } catch (e) {
    lastError = String(e?.message || e);
    port = null;
    return;
  }
  lastError = "";
  port.onMessage.addListener(onHostMessage);
  port.onDisconnect.addListener(() => {
    lastError = chrome.runtime.lastError?.message || "the WinSight helper stopped";
    port = null;
    linked = false;
  });
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.alarms.create("winsight-reconnect", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener(connect);
connect();

// The popup asks for the link status and the latest per-tab usage.
chrome.runtime.onMessage.addListener((m, _sender, reply) => {
  if (m?.type === "status") {
    connect();
    reply({ linked: !!port && linked, error: lastError, usage });
  }
  return false;
});
