# Software Requirements Specification — WinSight

**Project:** Explainable Machine Learning for Windows Performance Degradation Prediction and
Root-Cause Analysis Using Multi-Signal Telemetry
**Institution:** Aditya College of Engineering & Technology, Dept. of CSE, Batch-6, 2026-27
**Guide:** Dr. Muthevi Anil Kumar
**Version:** 1.0 (Review 2)

---

## 1. Introduction

### 1.1 Purpose
This document specifies the requirements of WinSight, a system that monitors a Windows PC,
predicts performance degradation before the user notices it, explains the most likely root cause,
and lets the owner see alerts and take safe corrective actions remotely. It is written for the
project guide and the review panel, and it is the reference for design, testing and evaluation.

### 1.2 Scope
WinSight consists of:

1. a **Windows agent** that collects multi-signal telemetry and runs the trained models live;
2. a **fault-injection lab** that creates labeled degradation sessions for training and evaluation;
3. an **ML pipeline** (dataset builder, classical and temporal deep models, explanations,
   uncertainty estimation);
4. a **cloud server** (REST API, storage, alerts, signed remote commands);
5. a **Progressive Web App (PWA)** dashboard usable from a phone or a desktop browser.

Out of scope: kernel drivers, real malware detection (only a harmless simulation is used),
automatic actions without user confirmation, and non-Windows operating systems.

### 1.3 Definitions

| Term | Meaning |
|---|---|
| Telemetry | Periodic measurements: performance counters, process activity, event-log records |
| Responsiveness probe | Small timed tasks (compute, disk write+fsync, memory allocation, process launch, memory resume) whose latency represents what the user feels |
| Slowdown incident | Probe latency ≥ 2.5 × the machine's normal value and noticeably higher in absolute terms, sustained for ≥ 60% of an 11 s window |
| Exhaustion incident | Commit charge ≥ 93% of the commit limit |
| Early warning | Prediction, made while the machine is still healthy, that an incident will start within the next H seconds |
| Lead time | Time between the first alarm and the start of the incident |
| Root cause | One of: cpu_runaway, memory_leak, disk_bottleneck, resource_leak, app_crash, suspicious, normal_heavy, normal |
| SHAP | SHapley Additive exPlanations: per-feature contributions to a model's output |
| Conformal prediction | Method that returns a set of plausible classes with a guaranteed coverage level |
| PDH | Windows Performance Data Helper API (performance counters) |
| PWA | Progressive Web App: an installable web application with offline support |

### 1.4 References
* IEEE Std 830-1998, Recommended Practice for Software Requirements Specifications.
* Lundberg & Lee, "A Unified Approach to Interpreting Model Predictions", NeurIPS 2017 (SHAP).
* Angelopoulos & Bates, "A Gentle Introduction to Conformal Prediction", 2021.
* Microsoft documentation: Performance Counters (PDH), Windows Event Log API.
* Project design notes: `docs/DESIGN.md`.

---

## 2. Overall description

### 2.1 Product perspective
```
 Windows PC                                         Cloud                    Owner
┌───────────────────────────────┐   HTTPS (signed) ┌──────────────────┐     ┌───────────────┐
│ Agent                          │ ───────────────► │ FastAPI server    │ ◄── │ PWA dashboard │
│  collectors → SQLite           │  heartbeat,      │  users, devices,  │     │ (phone / PC)  │
│  live engine (ML + SHAP)       │  incidents       │  incidents,       │ ──► │ alerts:       │
│  action executor (allowlist)   │ ◄─────────────── │  signed commands  │     │ Telegram/mail │
└───────────────────────────────┘  signed commands └──────────────────┘     └───────────────┘
 Fault-injection lab + ML pipeline (offline) ──► trained models ──► agent
```
The agent has no listening port: it only makes outbound requests, and it receives commands in
the response to its heartbeat.

### 2.2 Product functions (summary)
* Collect system, process, event-log and responsiveness data with low overhead.
* Generate labeled fault sessions for training and evaluation.
* Predict incidents 30–120 s ahead; classify the root cause; explain both.
* Report "uncertain" instead of guessing when the evidence is ambiguous.
* Show live status, incidents and explanations on a dashboard; send alerts.
* Show the same on the PC itself in a desktop window that works without internet.
* Let the owner run a small set of safe actions (suspend, resume, lower priority, end process)
  after explicit confirmation; verify whether the machine recovered.

### 2.3 User classes
| User | Description | Needs |
|---|---|---|
| PC owner | Non-expert user of one or more Windows PCs | Clear alerts, plain-language cause, one-tap safe fixes |
| Administrator / support | Looks after several machines (family, lab, small office) | Device list, incident history, evidence, remote actions |
| Researcher (developer) | Trains and evaluates models | Fault lab, dataset builder, reproducible experiments |

### 2.4 Operating environment
* Agent and lab: Windows 10/11 (x64), Python 3.11+, standard user rights (admin only for the
  optional Security log).
* Server: any OS with Python 3.11+; SQLite for development, PostgreSQL optional.
* Dashboard: any modern browser (Chrome, Edge, Firefox, Safari); installable as a PWA over HTTPS.

### 2.5 Constraints
* The agent must not noticeably slow down the machine it monitors.
* The fault lab must be safe: temp-folder files only, RAM and commit-headroom floors,
  automatic cleanup, no real malware.
* Labels must not be derived from the model's input features (the probe defines slowdowns).
* Evaluation must split data by session, never by overlapping window.
* Developed by one student, so third-party services are limited to free tiers.

### 2.6 Assumptions and dependencies
* The monitored PC has network access to reach the server (for cloud features only; local
  monitoring works offline).
* Telegram alerts require a bot token; e-mail alerts require an SMTP account.
* Models trained in the lab generalise to real use after per-machine baseline adaptation;
  this is tested with additional machines and VMs.

---

## 3. Functional requirements

### 3.1 Telemetry agent
| ID | Requirement |
|---|---|
| FR-A1 | Sample system counters every 1 s: CPU, processor performance, run queue, context switches, memory and commit, paging, disk throughput/IOPS/busy/queue/latency, network, foreground process, user idle time. |
| FR-A2 | Every 2 s, record the top-K processes by CPU, private memory, handles and I/O, plus process start/exit events with executable path and command line. |
| FR-A3 | Every 5 s, read new System and Application event-log records (provider, event ID, level, message). |
| FR-A4 | Every 2 s, run the responsiveness probe (compute, I/O+fsync, 32 MiB allocation, process spawn; memory resume every 30 s). |
| FR-A5 | Store everything in a local SQLite database per run, and record its own CPU and RAM use. |
| FR-A6 | When trained models are present, assess the machine every 5 s: risk of an incident, current state, root cause, confidence, uncertainty, SHAP explanation, evidence and recommendations. |
| FR-A7 | Track incidents with a state machine (predicted → slowdown / exhaustion / suspicious → resolved after 60 s healthy). |
| FR-A8 | Enroll with the cloud using a one-time code; then send a heartbeat every 15 s and push incidents, retrying when offline. |
| FR-A9 | Execute remote commands only after verifying the signature, device ID, expiry, nonce, allowlist and target safety; report the result and whether the machine recovered. |
| FR-A10 | Provide a switch (`--no-actions`) that disables remote actions completely. |
| FR-A11 | Optionally start hidden at every logon (`python -m agent install`) and keep telemetry for a limited time (default 72 h) so disk use stays bounded. |
| FR-A12 | Raise early warnings with the hybrid detector: sustained CPU or disk saturation, and commit-charge trend extrapolated to a time-to-exhaustion; each warning carries a plain-language reason and, for memory, the expected time to impact. |
| FR-A13 | Remember processes it suspended (across restarts) and report them in every heartbeat so they can be resumed or ended remotely. |
| FR-A14 | Identify the role of browser sub-processes (tab, extension, GPU, network, ...) for Chromium browsers and Firefox, and show it with the process (e.g. "Edge tab"). |
| FR-A15 | Install on Windows without Python or administrator rights (installer with privacy notice, opt-in remote actions, enrollment code, start at logon, clean uninstall). |
| FR-A16 | Provide a local dashboard window on the PC that works without internet: live load, history, incidents with explanations, and pausing/resuming/ending a process with the same safety checks as remote actions. |
| FR-A17 | Keep incidents that could not be sent (offline) on disk and send their latest state when the server is reachable again, also after a restart. |
| FR-A18 | When an incident matches none of the trained fault types, attribute it instead of reporting "no cause": name the bottleneck resource (CPU, memory or disk) and the processes that used most of it over the last minute, describe them in plain language (including the Windows services inside each service host), and give advice for them. |
| FR-A19 | With the optional WinSight browser extension (Chrome, Edge, Brave), name the tab behind a busy browser process: map every tab to its Windows process exactly (the extension's frame process id equals the tab process's --renderer-client-id), show the site in process lists, attributions, recommendations and incident summaries, and let the user close or discard one tab locally or remotely. Only site names leave the extension (titles opt-in, incognito never); the link is local (native messaging and files), with no network port. |
| FR-A20 | Watch the network without administrator rights: TCP/UDP counters (failed and reset connections, retransmissions, datagrams to closed ports), packets per second on the network cards, CPU time in interrupts/DPCs, and per program the number of connections, unanswered connection attempts and distinct remote addresses in the last minute, plus its network traffic (Windows' per-process "other I/O", counted only for programs with remote connections). Detect a sustained upload, scan-like behaviour and a packet flood with documented rules (ml/netwatch.py) and open a "network" incident even when the PC is not slow; an upload becomes an alarm only when the root-cause model's top cause is a suspicious upload for one minute (backups and cloud sync upload too). Name the program behind a scan; for an upload list the programs that held a connection all minute, most likely first, without naming one (the per-program counter is unreliable for network traffic); none for a flood, which comes from another machine. Only counts are stored or sent; remote addresses are kept in memory for one minute to count them. |
| FR-A21 | Report programs in plain words: a friendly name (from the program file or the names of the Windows services it hosts), its publisher, whether it is part of Windows, and the busiest programs with all their processes together. Mark the programs WinSight may not change (part of Windows, security software, services with administrator rights, other users) with the reason, and never advise pausing them. |
| FR-A22 | Keep one diagnosis per incident: recovery ("normal") never replaces a diagnosed fault; another fault replaces it only when at least as confident or seen 3 times in a row. For a worker pool name the program that started the workers and act on it with all its workers. |
| FR-A23 | Name programs by the name people know them by, with a few words on what each is, and show the processes of one maker's background software as one program. An action on a process always includes its workers of the same program, even when the request does not ask for them, and the paused list shows one row per program. |

### 3.2 Fault-injection lab
| ID | Requirement |
|---|---|
| FR-L1 | Provide faults: cpu_hog, memory_leak, disk_io, resource_leak, crash_loop, heavy_workload (legitimate load), suspicious_sim (harmless), browser_miner_sim (harmless hidden mining tab), browser_heavy (legitimate heavy foreground tab), none; network faults against a lab peer (injector/peer.py): bot_upload (hidden program uploading, "suspicious_upload"), bulk_upload (legitimate backup-style upload, normal_heavy), scan_sim (worm/scanner-like connection attempts, "network_scan") and packet_flood (sent by the peer at the PC, "network_flood"). |
| FR-L6 | Network faults send traffic only to the lab peer and the lab's own subnet; floods only on a private home LAN, refused on cloud VMs (provider policy) and only when the peer is started with --allow-flood. A fault that fails (e.g. the peer refuses) is marked failed and left out of the dataset. |
| FR-L2 | Each session has baseline, ramp, hold and recovery phases with configurable intensity; write a ground-truth label record per session. |
| FR-L3 | Campaign mode runs randomised sessions (fault, intensity, duration, order) unattended and keeps the machine awake. |
| FR-L4 | Allow labeling real activities (e.g. gaming) as normal_heavy with `mark`. |
| FR-L5 | Enforce safety floors (free RAM ≥ 150 MB, commit headroom ≥ 1 GB), size caps, and cleanup on finish, interrupt or timeout. |

### 3.3 ML pipeline
| ID | Requirement |
|---|---|
| FR-M1 | Build a per-second timeline and 60 s sliding windows (5 s step) with system, process, event and deviation-from-normal features. |
| FR-M2 | Label slowdown and exhaustion incidents from the probe and commit charge; derive early-warning targets for horizons 30/60/120 s. |
| FR-M3 | Train and compare a threshold rule, logistic regression, random forest, XGBoost, LSTM and TCN with session-grouped cross-validation. |
| FR-M4 | Run a fusion ablation: metrics only → + process features → + event features. |
| FR-M5 | Produce SHAP explanations (global and per-prediction). |
| FR-M6 | Produce calibrated uncertainty with split-conformal prediction sets; output "uncertain" when the set does not contain exactly one class. |
| FR-M7 | Tune the alarm threshold for a false-alarm budget (≤ 2 per hour) and export the models and metadata for the agent. |
| FR-M8 | Evaluate early warning event-wise with the deployed alarm rule (onsets warned, median lead, false alarms/h), compare the hybrid detector with the static rule and the ML models, and test transfer to unseen runs/machines. |

### 3.4 Cloud server
| ID | Requirement |
|---|---|
| FR-S1 | User registration and login (JWT), with a login attempt limit. |
| FR-S2 | Issue one-time enrollment codes (8 characters, valid 15 minutes) and register devices. |
| FR-S3 | Authenticate every agent request by HMAC signature with a replay window. |
| FR-S4 | Store heartbeats (snapshots, 7-day retention), devices and incidents; show online/offline status. |
| FR-S5 | Send Telegram and/or e-mail alerts for new incidents, with a cooldown per device and cause. |
| FR-S6 | Accept remote action requests only with explicit confirmation, rate-limit them (5/min/device), sign them with Ed25519, deliver them on the next heartbeat, and expire them after 5 minutes. |
| FR-S7 | Let users acknowledge incidents and view command history and results. |
| FR-S8 | Send Android app alerts through Firebase Cloud Messaging with only the headline (kind, PC, likely cause), drop phone tokens Google reports as gone, offer 30-day sessions to clients that ask to stay signed in, and serve the app at `/download/app`. |
| FR-S9 | Sign users in with a Google ID token: verify its signature against Google's keys, its audience (the server's client id), issuer, expiry and verified email; connect an existing account with the same email only after its password is given once (same attempt limit as login); create an account only where registration is open. |

### 3.5 PWA dashboard
| ID | Requirement |
|---|---|
| FR-W1 | Device list with live state, risk and online status; device detail with recent trends. |
| FR-W2 | Incident list and detail: cause, confidence, "uncertain" with candidate causes, SHAP factor chart, evidence (top processes), recommendations, and for early warnings the reason ("Why we warned") and expected time to impact. |
| FR-W3 | Action dialog with a confirmation step and an optional "include child processes" choice. |
| FR-W4 | Settings: create enrollment codes, configure Telegram chat ID and e-mail alerts. |
| FR-W5 | Installable (manifest + service worker), usable on a phone, works offline for the app shell, receives Web Push notifications. |
| FR-W6 | Device page lists processes paused by WinSight with Resume and End buttons. |
| FR-W8 | Show upload/download and the programs talking to the network (traffic, addresses per minute, unanswered attempts), and for network incidents the detector reasons and the programs involved. |
| FR-W7 | Show the site of browser tab processes (when the extension is linked) and offer "Close tab" and "Discard tab" for one tab of that process. |
| FR-W9 | On Android phones, offer the Android app in a dismissible banner (hidden for 30 days after dismissing) and under Settings, when the server hosts it. |
| FR-W10 | Show the busiest programs by plain name with their process count and totals (individual processes on request); mark programs WinSight may not change as "Windows" or "Admin only" with the reason, without an Act / Take action button. |
| FR-W11 | Log in or create an account with Google's own "Sign in with Google" button when the server has Google sign-in set up (Google's script is loaded only on those pages); the server check of FR-S9 applies, so an existing account's password is asked once to connect it; Settings shows whether Google is connected. |

### 3.6 Android app

| ID | Requirement |
|---|---|
| FR-P1 | Sign in to the user's WinSight server over HTTPS, with email and password or with Google (Android's account picker; the password is asked once to connect an existing account), and stay signed in for 30 days, with the session token in Android's encrypted storage. |
| FR-P2 | Show devices (live metrics, one-hour chart, busiest programs by plain name with "Windows" / "Admin only" marks, network, paused programs) and incidents (cause, confidence, uncertainty, why we warned, SHAP factors, evidence, network details, recommendations), refreshing while on screen. |
| FR-P3 | Send remote actions (including tab actions) only after the user confirms, with the same choices as the web dashboard. |
| FR-P4 | Receive incident alerts while the app is closed; tapping an alert opens that incident, with its details loaded from the WinSight server. |
| FR-P5 | Create enrollment codes for new PCs and change the Telegram and e-mail alert settings. |
| FR-P6 | Tell the user when the server offers a newer app build than the installed one, with a one-tap download. Reload an incident before acting on it, so the action targets what the agent reports now. |

---

## 4. Non-functional requirements

| ID | Category | Requirement | Measured so far |
|---|---|---|---|
| NFR-1 | Overhead | Agent CPU ≤ 2% average on a 16-thread laptop | 0.17% (collect only), 0.49% (with live inference) |
| NFR-2 | Overhead | Agent RAM ≤ 150 MB collect-only; ≤ 400 MB with live ML | 44 MB; about 285 MB peak working set (built-in TreeSHAP instead of the shap package). Committed memory (private bytes) was 1.3 GB on a 16-thread laptop because OpenBLAS/OpenMP reserve a buffer per CPU thread; limited to one thread in 0.7.1: about 350 MB |
| NFR-3 | Latency | One live assessment (with explanation) ≤ 500 ms | 130–200 ms |
| NFR-4 | Prediction quality | Early warning PR-AUC clearly above the threshold-rule baseline; median lead time ≥ 30 s; ≤ 2 false alarms per hour | 9 machines, 253 sessions, 108 degradation onsets: PR-AUC 0.54 (XGBoost) vs 0.38 (threshold rule). Deployed hybrid (no training) 56/108 onsets, 22 s median lead (memory leaks 7/8 at 41 s), 1.1 false alarms/h; static 90% rule 54/108, 18 s, 1.2/h. XGBoost 69/108, 38 s, 1.9/h when the machine is in training, but 54/108 on machines left out of training (laptop 1: 8/43, hybrid 19/43) (partly met: hybrid lead time below 30 s) |
| NFR-5 | Diagnosis quality | Root-cause macro-F1 ≥ 0.80 on unseen sessions; conformal coverage ≥ 90% | 253 sessions, 9 machines: 0.984 (XGBoost, session-grouped); LAC coverage 89.7% ± 2.1%, every single-cause answer correct; browser sessions (13 Dec): hidden mining tab 100%, heavy tab 99%. On a machine left out of training (normalised features, as deployed): 0.90-1.00 on 8 of 9 machines, 0.77 on laptop 1 (met on unseen sessions; across machines met on 8 of 9) |
| NFR-6 | Explainability | Every incident carries its top contributing factors in plain language | done (SHAP top-6) |
| NFR-7 | Security | Passwords bcrypt-hashed; agent requests HMAC-signed; commands Ed25519-signed, single-use, expiring; protected processes cannot be targeted | done; 44 automated tests (server API, Google sign-in, signing, action executor) |
| NFR-8 | Privacy | Telemetry stays on the PC; only summaries (state, risk, cause, top processes) go to the cloud | done |
| NFR-9 | Reliability | Agent keeps collecting when the server is unreachable and resends incidents later | done (outbox with retry) |
| NFR-10 | Usability | Dashboard readable on a 360 px wide phone screen | done |
| NFR-11 | Maintainability | Modular packages, automated tests for the server, reproducible experiments (fixed seeds) | done |
| NFR-12 | Lab safety | Fault sessions never crash the OS or leave files behind | done (floors, cleanup) |

---

## 5. External interfaces

### 5.1 User interfaces
PWA pages: Login/Register (password or Google), Devices, Device detail, Incidents, Incident detail (with action
dialog), Settings. Alerts in Telegram, e-mail and browser notifications.
Desktop window (WinSight Dashboard, offline): Now, History, Incidents, Incident detail, action dialog.
Android app: Login, Devices, Device detail, Incidents, Incident detail (with action sheet), Settings.

All three share one look (website, desktop window and app 1.2.0): white cards on a soft background, an
automatic dark mode, one brand blue, and colour only for status, always next to a word. Each PC opens with a
plain-language status line (for example "May slow down soon: memory is filling up"), programs are shown as usage
bars, and an incident reads as four steps: what happened, why WinSight thinks so (the SHAP chart), what is
involved, and what you can do. Charts name each line at its end and give exact values on hover or touch. On a
phone, the website and the app switch pages with tabs at the bottom.

### 5.2 Software interfaces
* Windows: PDH, Event Log (`EvtQuery`), Win32 (foreground window, idle time, memory status).
* Libraries: psutil, pywin32, pandas, scikit-learn, XGBoost, SHAP, PyTorch, FastAPI, SQLAlchemy,
  pywebview (desktop window on the WebView2 runtime).
* Telegram Bot API, SMTP; Firebase Cloud Messaging and Google Sign-In (Android Credential Manager;
  Google Identity Services on the website's login page; Google's public keys for checking ID tokens).

### 5.3 Communication interfaces
HTTPS REST/JSON. Agent endpoints under `/api/agent/*` (enroll, heartbeat, incidents, command
result); dashboard endpoints under `/api/*` with bearer tokens.

---

## 6. Use cases

**UC-1 Enroll a PC.** The owner signs in → Settings → gets a code → runs
`python -m agent enroll --server … --code …` → the device appears online.

**UC-2 Early warning.** A background process starts leaking memory → the agent's
trend detector sees commit charge growing steadily → a "predicted" incident is pushed with the
reason "memory use is growing 6.4% per minute and will run out in about 48 s", cause
memory_leak and the top processes → the owner gets a phone notification before the PC becomes
slow.

**UC-3 Remote fix.** The owner opens the incident on the phone → sees the evidence (process name,
CPU/RAM share) → chooses "Suspend" → confirms → the agent verifies and suspends the process →
after 15 s it reports whether the machine recovered → the incident resolves.

**UC-4 Uncertain diagnosis.** Heavy legitimate work looks like a CPU runaway → the conformal set
contains {cpu_runaway, normal_heavy} → the dashboard shows "uncertain" with both candidates and
asks the owner to judge, instead of recommending to end the process.

**UC-5 Protected target.** A command targets explorer.exe → the agent refuses
("explorer.exe is protected") and reports the refusal. A command that targets a service running
with administrator (SYSTEM) rights is refused with the reason ("runs with administrator rights;
WinSight runs without administrator rights"), and the dashboards do not offer it in the first place.

**UC-6 Data collection.** The researcher starts the agent and a campaign → the lab runs randomised
labeled sessions unattended → the dataset builder and training scripts produce models and reports.

---

## 7. Hardware and software requirements

| | Minimum | Development machine |
|---|---|---|
| Monitored PC | Windows 10/11 x64, 4 GB RAM, dual-core | Windows 11, Intel i5-12500H (16 threads), 16 GB RAM, NVMe SSD |
| Training | Any x64 CPU, 8 GB RAM | Same laptop; NVIDIA RTX 3050 4 GB for LSTM/TCN |
| Server | 1 vCPU, 512 MB RAM | Local / free-tier VM |
| Software | Python 3.11+, browser | Python 3.12, VS Code, Git |
