# WinSight — Explainable Windows Performance Degradation Prediction

Final-year B.Tech project, Aditya College of Engineering & Technology (CSE, Batch-6, 2026-27).

WinSight watches a Windows PC through multi-signal telemetry (system counters, per-process
activity, Windows event logs), predicts slowdowns and resource exhaustion before the user feels
them, explains the likely root cause with SHAP, and reports to a cloud dashboard (PWA) from which
the owner can get alerts and take safe remote actions, in the browser or the Android app.

See [docs/DESIGN.md](docs/DESIGN.md) for the design, label definitions and experiment plan, and
[server/README.md](server/README.md) for the cloud server.

## Repository layout

| Path | What |
|---|---|
| `agent/` | Windows agent: collectors (PDH, processes, event log, responsiveness probe), live inference, cloud client, safe action executor |
| `injector/` | Fault-injection lab used to generate labeled data |
| `ml/` | Dataset builder, classical baselines (+SHAP, conformal), temporal deep models (LSTM/TCN) |
| `server/` | FastAPI cloud API: accounts, device enrollment, incidents, alerts, signed remote commands |
| `web/` | Progressive Web App dashboard served by the server |
| `mobile/` | Native Android app (Flutter): devices, explained incidents, remote actions, instant push alerts ([mobile/README.md](mobile/README.md)) |
| `browser_extension/` | Optional Chrome / Edge extension that names the tab behind a busy browser process |
| `protocol/` | Request signing (HMAC) and command signing (Ed25519) shared by agent and server |
| `docs/` | Design document |

## Setup

```powershell
pip install -r requirements.txt
```

## Collect data

Terminal 1, start the agent (runs until Ctrl+C):

```powershell
python -m agent
```

Terminal 2, run labeled fault sessions:

```powershell
python -m injector list                                   # available faults
python -m injector run cpu_hog --intensity 0.8            # one session (~8 min)
python -m injector campaign --repeats 3 --seed 1          # randomized batch, unattended
python -m injector mark normal_heavy --duration 900 --note "game"   # label a real activity
python -m injector cleanup                                # remove temp files if a run was killed
```

Outputs:

* `data/raw/<machine_id>/<run_id>.db`: telemetry (SQLite)
* `data/labels/<machine_id>.jsonl`: one ground-truth record per session

## Build the dataset and train

```powershell
python -m ml.dataset            # data/raw + data/labels -> data/processed/*.parquet
python -m ml.train_baselines    # models/ + reports/baselines.md + reports/figures/
python -m ml.train_temporal     # LSTM / TCN comparison -> reports/temporal.md
```

The deep models run on an NVIDIA GPU when PyTorch is a CUDA build, e.g. in a separate environment:

```powershell
python -m venv .venv-gpu
.venv-gpu\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu128
.venv-gpu\Scripts\pip install -r requirements.txt "pandas<3"
.venv-gpu\Scripts\python -m ml.train_temporal
```

Once `models/` exists, `python -m agent` also runs live inference every 5 s and writes
assessments and incidents (`data/raw/<machine_id>/incidents.jsonl`).

## Cloud dashboard

```powershell
uvicorn server.main:app --host 0.0.0.0 --port 8000                     # server + PWA
python -m agent enroll --server http://<host>:8000 --code <CODE>       # once per PC
python -m agent                                                        # now reports to the cloud
```

Details, configuration and the security model are in [server/README.md](server/README.md).

To keep the agent running in the background on a monitored PC (hidden, starts at every logon,
keeps 72 h of telemetry in `%LOCALAPPDATA%\WinSight`):

```powershell
python -m agent install      # also: status, uninstall
```

On a borrowed PC, give it a neutral name; it then replaces the hostname in the recorded data, on the
dashboard and in the data folder:

```powershell
python -m agent enroll --server https://<host> --code <CODE> --machine-id laptop2
python -m agent install --machine-id laptop2
```

## Windows installer (for other users)

Users without Python install the agent with `WinSight-Agent-Setup-<version>.exe`: no administrator
rights, a privacy notice to accept, remote actions off unless ticked, then the enrollment code from
the dashboard (Devices > Add device). The agent starts at every logon; uninstall from Windows
Settings > Apps. Unattended: `/VERYSILENT /SUPPRESSMSGBOXES /SERVER=https://<host> /CODE=<CODE>`.

**Why some programs cannot be paused or ended.** The agent deliberately runs without administrator
rights, so Windows lets it change only the signed-in user's own programs. Parts of Windows (such as
the `svchost.exe` service hosts) and background services that run with administrator (SYSTEM)
rights are reported but marked **Windows** or **Admin only** in the dashboards and the app, with
no action button. Programs are shown by plain name ("Google Chrome, 21 processes") instead of
only their file name.

The installer also adds **WinSight Dashboard** (Start menu, optional desktop shortcut): a window
that shows this PC's live load, history chart, incidents with their SHAP explanations, and lets the
user pause, resume or end a process. It reads the agent's local files, so it works without internet
and opens no network port. Incidents that happen offline are queued (`outbox.json`) and reach the
phone dashboard once the PC is back online, even after a restart. From a checkout:

```powershell
pip install pywebview        # uses Windows' built-in WebView2 runtime
python -m desktop            # or: python -m desktop --data data\raw
```

Build it (one-time setup in [packaging/build.ps1](packaging/build.ps1)):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Server https://<host>
# -> build\installer\WinSight-Agent-Setup-0.7.0.exe (about 120 MB, includes the trained models)
```

## Browser extension: which tab is it?

Browsers run each site's tabs in separate processes all called `chrome.exe` / `msedge.exe`, and
from outside the browser WinSight can only say "Chrome tab process". The optional **WinSight Tab
Monitor** extension ([browser_extension/](browser_extension/)) closes that gap:

- For every tab it reports the site and, per frame, the browser's internal render-process id
  (`chrome.webNavigation`). The tab process carries the same number in its command line
  (`--renderer-client-id`), so the agent maps tabs to Windows processes exactly, not by timing.
- The link is Chrome's native messaging: the browser starts `WinSightBrowserHost.exe`
  ([agent/browser_host.py](agent/browser_host.py)), which exchanges small JSON files with the agent
  in `%LOCALAPPDATA%\WinSight\browser`. Nothing listens on a port.
- Incidents, attributions and process lists then say e.g. "High CPU use by www.example.com
  (hidden tab) in chrome", and the dashboards offer **Close tab** / **Discard tab** for that one tab.
- Privacy: site names only; page titles are opt-in in the popup; incognito tabs are skipped.

Setup: the installer registers the helper (`winsight browser setup`); the user then loads the
extension once (Developer mode > Load unpacked > `%LOCALAPPDATA%\Programs\WinSight\browser_extension`,
see `HOW-TO-ADD.txt`). From a checkout: `python -m agent browser setup`, then load
`browser_extension/` the same way. `python -m agent browser status` shows whether a browser is linked.

Evaluation (separate browser instances with throwaway profiles, the user's browser is not touched):

```powershell
python -m ml.eval_tab_attribution --trials 6   # -> reports/tab_attribution.md
```

## Network watch: uploads, scans, floods

Network attacks often do not slow a PC, so WinSight watches the network separately
([agent/collectors/network.py](agent/collectors/network.py), [ml/netwatch.py](ml/netwatch.py)):

- Every 2 s, without administrator rights: TCP/UDP counters, packets per second on the network
  cards, CPU time in interrupts/DPCs, and per program its connections, unanswered connection
  attempts and the number of different remote addresses in the last minute. Only counts are kept.
- Three rules open a **network** incident even without a slowdown: a sustained **upload**
  (>= 0.5 MB/s for a minute, mostly sending), **scan-like** behaviour (one program contacting many
  addresses while its connections fail), and a **packet flood** (thousands of small packets per
  second). An upload is only an alarm when the root-cause model also says "suspicious upload"
  for a full minute, because backups and cloud sync upload too.
- A scan incident names the program (counted from the connection table). An upload incident lists
  the programs that held a connection all minute, most likely first, but names none: Windows' per-program
  counter misses socket traffic and counts device I/O, so naming one would risk ending the wrong
  program. The dashboards show upload/download and the programs on the network.

Lab faults (need a lab peer on another machine: `python -m injector peer`):

```powershell
python -m injector --peer 10.0.0.5 run bot_upload      # hidden program uploading (suspicious_upload)
python -m injector --peer 10.0.0.5 run bulk_upload     # backup-style upload (legitimate)
python -m injector --peer 10.0.0.5 run scan_sim        # worm/scanner-like attempts (network_scan)
python -m injector --peer 192.168.1.20 run packet_flood   # peer floods this PC; HOME LAN ONLY,
                                                          # peer started with --allow-flood
python -m ml.eval_network --real <recordings>          # -> reports/network_eval.md
```

Traffic goes only to the lab peer and the lab's own subnet. Floods are refused on cloud VMs:
AWS (like other providers) forbids flood tests even against your own instances.

## Tests

```powershell
python -m pytest tests -q
```

## Safety

The fault injectors only use the temp folder, keep at least 150 MB of RAM and 1 GB of commit headroom free,
cap file sizes, and release everything on finish, Ctrl+C or timeout. Expect the
machine to feel slow during sessions, because that is the point. Save your work first.
Network faults never contact anyone outside the lab (see "Network watch" above).
