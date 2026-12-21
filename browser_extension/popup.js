"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function render() {
  const st = await chrome.runtime.sendMessage({ type: "status" });
  const status = $("status");
  if (st?.linked) {
    status.innerHTML = '<span class="ok">Linked to the WinSight agent.</span>';
  } else {
    status.innerHTML = `<span class="bad">Not linked to the WinSight agent.</span>
      <span class="muted">${esc(st?.error || "")} - install or start WinSight on this PC.</span>`;
  }
  const u = st?.usage;
  const fresh = u && Date.now() / 1000 - u.ts < 30;
  const rows = fresh ? (u.tabs || []).filter((t) => t.cpu_pct != null).slice(0, 8) : [];
  $("tabs").innerHTML = rows.length ? `<table>
      <tr><th>Tab</th><th class="num">CPU</th><th class="num">Memory</th><th></th></tr>
      ${rows.map((t) => `<tr><td class="site" title="${esc(t.site)}">${esc(t.site || "(new tab)")}
          ${t.hidden ? '<span class="muted">hidden</span>' : ""}${t.shared > 1 ? `<span class="muted"> · shares its process with ${t.shared - 1} more</span>` : ""}</td>
        <td class="num">${t.cpu_pct.toFixed(1)}%</td><td class="num">${Math.round(t.private_mb)} MB</td>
        <td><button data-close="${t.tab_id}" title="Close this tab">Close</button></td></tr>`).join("")}
    </table><p class="muted">CPU as a share of the whole PC, measured by the WinSight agent.</p>`
    : (st?.linked ? '<p class="muted">Waiting for the first measurement...</p>' : "");
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", async () => {
    try { await chrome.tabs.remove(+b.dataset.close); } catch {}
    setTimeout(render, 300);
  }));
}

(async () => {
  const { titles = false } = await chrome.storage.local.get("titles");
  $("titles").checked = titles;
  $("titles").addEventListener("change", (e) => chrome.storage.local.set({ titles: e.target.checked }));
  await render();
  setInterval(render, 3000);
})();
