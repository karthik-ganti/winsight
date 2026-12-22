# WinSight — Design Notes

Explainable Machine Learning for Windows Performance Degradation Prediction and
Root-Cause Analysis Using Multi-Signal Telemetry. Guide: Dr. Muthevi Anil Kumar.

Core scope: telemetry agent, fault-injection lab, ML/DL prediction and root cause,
SHAP explanations with confidence, cloud API, PWA dashboard, alerts
(Telegram / e-mail / web push), allowlisted remote actions.

## 1. Components

```
agent/      Windows telemetry agent (counters, processes, event logs, probe) -> SQLite
injector/   Fault-injection lab: labeled sessions -> data/labels/<machine>.jsonl
ml/         Dataset builder, features, baselines, temporal DL, evaluation   (Review 3)
server/     FastAPI cloud API: auth, ingest, command queue, alerts           (Review 3-4)
web/        PWA dashboard: live status, incident timeline, actions           (Review 4)
```

## 2. Signals collected by the agent

| Table | Rate | Content |
|---|---|---|
| `system` | 1 s | CPU %, processor performance %, run-queue length, context switches, memory %, available, committed, pages/s, page faults/s, disk throughput/IOPS/busy %/queue/latency, free space, network, foreground PID, user idle time, agent overhead |
| `proc_summary` | 2 s | process / thread / handle totals, total private bytes, starts and exits |
| `processes` | 2 s | top-K processes by CPU, private memory, handles, I/O (union); browser sub-process role (tab, extension, GPU, network, ...) read from the command line |
| `proc_events` | 2 s | process start (exe, command line, parent) and exit |
| `events` | 5 s | System and Application event log records (provider, ID, level, message) |
| `probe` | 2 s | responsiveness probe: compute, I/O+fsync, 32 MiB alloc, process spawn latency |
| `network` | 2 s | (agent >= 0.8) TCP established / failed / reset / new connections per second, retransmissions, UDP datagrams to closed ports, packets per second in and out of the network cards, % interrupt and % DPC time, connection counts, most remote addresses of one program in 60 s, most unanswered attempts of one program |
| `net_procs` | 2 s | (agent >= 0.8) the 8 programs with the most remote addresses / unanswered attempts / connections: counts only |

`processes` also records each process's "IO Other Bytes/sec" (agent >= 0.8): Windows counts socket
traffic there, not as file reads or writes (a 50 MB send showed up as 57 MB of "other" I/O), so it
is the per-program network rate. Drivers' device I/O is counted there as well, so it is used only for
programs that hold connections to remote addresses. Remote addresses are held in memory for one
minute to count them; they are never written or sent.

Process data uses the PDH `Process V2(*)` counter set, about 20 ms per sample.
Per-process psutil calls cost about 1 s of CPU per sample on Windows.

## 3. What "degradation" means (prediction target)

An **incident** (`degraded = 1`) is either of two types:

1. **Slowdown**: defined from the **responsiveness probe**, not from CPU or memory
   thresholds, so the label is independent of the input features.
   * The probe baseline per machine is the median of each probe metric (`compute_ms`,
     `io_ms`, `alloc_ms`, `spawn_ms`, `resume_ms`) during calm periods.
   * A second counts as slow if the smoothed probe metric is ≥ 2.5 × baseline
     **and** at least a noticeable amount higher in absolute terms
     (15 / 40 / 15 / 60 / 25 ms), sustained (≥ 60% of an 11 s window).
2. **Exhaustion**: commit charge ≥ 93% of the commit limit (RAM plus page file),
   sustained. This is the state where Windows starts failing allocations.

* **Prediction task:** at time *t*, using the window [t − W, t] and only while the
  machine is still healthy, predict whether an incident occurs within (t, t + H].
  W = 60 s, H ∈ {30, 60, 120} s.
* **Lead time** = degradation onset − time of the first alarm in the H seconds before it.

### Pilot findings that shaped these definitions (11 Dec 2026, 24 sessions)

* **CPU:** with busy workers ≤ logical CPUs (16 on the i5-12500H), short tasks got
  *faster* (turbo boost, free cores). Responsiveness only suffers once runnable
  threads outnumber cores, so `cpu_hog` now oversubscribes the CPU (1–3× logical CPUs).
  Process-launch latency then rises 70–83×.
* **Memory:** with memory compression and an SSD, a leak at 95% RAM caused no
  measurable slowdown. On a machine with a small page file, commit headroom runs out
  first (2.8 GB normal minimum → 0.96 GB). That is why exhaustion is an incident type.
  The `resume_ms` probe (touching memory idle for 30 s) is kept for machines where
  paging does occur.
* **Crashes and handle leaks** cause failures and hidden growth, not slowdowns.
  They are covered by root-cause analysis, not by early warning.
* **Lab confounders removed from features:** user idle time (only reflects whether
  the operator was at the keyboard), and disk free space (changed by the disk
  injector's temp files).

### Results on the first full dataset (12 Dec 2026: 60 sessions, 5805 windows, 1 machine)

Full tables: `reports/baselines.md` and `reports/temporal.md`. All scores are out-of-fold with
session-grouped folds.

* **Root cause is strong.** Macro-F1: XGBoost 0.980, LSTM 0.986, TCN 0.972 (8 classes).
  Multi-signal fusion helps every model: XGBoost M 0.910 → M+P 0.969 → M+P+E 0.980;
  LSTM 0.835 → 0.961 → 0.986. Calibration is good (top-label ECE 0.009).
* **Explanations are faithful.** Resetting the top-3 SHAP features of a held-out fault window
  to normal-state values lowers the predicted-class probability by 0.77 on average, versus
  0.003 for 3 random features (deletion test, 775 windows).
* **Uncertainty.** Split-conformal LAC sets reach 90.4% ± 4.2% coverage (target 90%) over 20
  random session splits; 90.5% of diagnoses are a single cause and those are 99.9% correct.
  The remaining ~10% are empty sets (no cause passes the threshold), which the agent reports as
  *uncertain* with the top two candidates. APS is unsuitable for this very confident model
  (average set size about 5).
* **Early warning is the hard part.** PR-AUC at H = 60 s: threshold rule 0.406, XGBoost 0.456,
  TCN 0.473, LSTM 0.491, logistic regression 0.527. Gradual faults are predictable (logistic
  regression warns 9/9 disk and 7/7 memory onsets, median lead about 55 s, but at 12 false
  alarms/h); abrupt CPU saturation much less so. Longer horizons are easier (PR-AUC 0.553 at 120 s).
* **With the deployed alarm rule the static rule is not beaten.** Evaluated exactly as the agent
  alarms (2 consecutive high-risk windows) and tuned for <= 2 false alarms/h: static 90% rule
  17/40 onsets warned (21 s lead, 1.8% of healthy time in alarm), XGBoost 11/40 (32 s, 0.9%);
  logistic regression, LSTM and TCN cannot reach the budget at all (best about 4.5-10 false
  alarms/h). 16 further variants (feature subsets, regularisation, score smoothing, rule as a
  feature) stayed within ±3 onsets of these numbers, which is noise at 40 onsets.
* **Early warning does not transfer, root cause does.** Training on the earlier agent runs and
  testing on the overnight run (`python -m ml.cross_machine --split-by run`): root-cause
  macro-F1 0.94-0.99, but early warning warns only 1-5 of 15-25 onsets versus 6-11 for the
  static rule. The early-warning models fit session-specific patterns.
* **Deployed design: hybrid early warning, ML for diagnosis** (`ml/hybrid.py`, no training).
  Sudden faults: CPU or disk busy >= 90% for at least 60% of the last 8 s. Gradual faults: a
  least-squares trend of commit charge over the last 90 s is extrapolated to the exhaustion level
  (93%); it alarms when exhaustion is <= 60 s away, growth is >= 1 %/min and the trend is steady
  (R² >= 0.8). Every alarm carries a plain-language reason ("memory use is growing 6.4% per
  minute and will run out in about 48 s"). Same 2-window alarm rule and metrics as above:
  19/40 onsets warned, 23 s median lead, 2.1 false alarms/h, 1.5% of healthy time in alarm
  (static rule 17/40, 21 s, 1.6/h). The gain is in memory leaks: 7/7 warned at 41 s median lead
  versus 5/7 at 21 s; CPU (5/8) and disk (6/9) match the static rule, and heavy legitimate work
  is never warned as an incident (0/8). It transfers across runs where the ML models did not
  (8/15 and 11/25 onsets vs 1/15 and 5/25 for XGBoost). Sensitivity: busy >= 85% gives 20/40 at
  2.4/h, >= 95% gives 14/40 at 1.9/h. An earlier variant that required run-queue or disk-latency
  saturation fired only 3-13 s ahead (13/40) and was dropped; gating alarms with the ML root
  cause changed nothing and is not used. Replaying a recorded memory-leak session through the
  live agent produced the warning 48 s before exhaustion with a countdown of 48 → 32 → 16 → 3 s.
* **Crashes and handle leaks never caused a slowdown** (0% degraded seconds), confirming that
  they belong to root-cause analysis, not early warning.
* **Data-quality note.** A system service (svchost) doing steady 21 MB/s bursts all night drops
  in and out of the top-K process sample, which makes `p__top_io_bps__std` noisy; it is
  nevertheless the second most important early-warning feature. Process I/O features should be
  computed from all processes, not only the top-K.

### Results on two machines (13 Dec 2026: 84 sessions, 9774 windows)

Second machine: a 12-thread laptop with 7.6 GB RAM and a large page file (laptop 1: 16 threads),
24 sessions (3 per fault type) plus about 2 h of ordinary use. Full tables:
`reports/cross_machine.md` (leave-one-machine-out) and `reports/baselines.md` (both machines pooled).

* **Two labeling fixes found by the new data.** (1) The laptop slept for about 17 h of the 23 h
  recording; windows are now used only if at least 80% of their seconds have samples (12,464 empty
  windows dropped). (2) The probe slows down while Windows suspends and resumes; slowdowns within
  30 s before or 60 s after a sampling gap of 10 s or more are no longer counted as incidents. This
  removed 7 false "incidents" on laptop 2 and changed nothing on laptop 1 (still 40 onsets).
* **Root cause does not transfer well across machines.** Within-machine macro-F1 is 0.95-0.98, but
  trained on one laptop and tested on the other it falls to 0.83 (laptop 1 → 2) and 0.52
  (laptop 2 → 1; deviation-from-normal features: 0.68 both ways). Two concrete reasons: (a) memory
  leaks filled RAM to 96-97% on both machines, but laptop 2's large page file kept commit charge at
  62-64% (laptop 1: 92-96%), so a model that learned "high commit = leak" misses leaks there
  (memory_leak F1 0.05); (b) 24 sessions from laptop 2 are too few to learn normal, heavy and
  suspicious activity (F1 0 when tested on laptop 1). The earlier cross-run test on one PC (0.94-0.99)
  overstated transfer.
* **Early warning on the unseen laptop 2** (8 incident onsets: 3 CPU, 3 disk, 1 resource leak, 1
  during ordinary use): hybrid 4/8 with 0.0 false alarms/h, static 90% rule 5/8 at 0.6/h, XGBoost
  trained on laptop 1 only 1/8 (3/8 with deviation features). On laptop 1 as the unseen machine
  XGBoost warns 9/40 vs hybrid 19/40. The memory-trend detector had nothing to detect on laptop 2:
  no leak there caused a slowdown or commit exhaustion.
* **With both machines in training** (session-grouped CV, deployed 2-window rule, ≤ 2 false
  alarms/h): XGBoost 27/48 onsets, 39 s median lead, 1.9 false alarms/h; hybrid 23/48, 23 s, 1.2/h;
  static rule 22/48, 18 s, 1.2/h. LSTM and TCN (GPU) warn 32-33/48 at 44 s lead but cannot reach the
  budget (3.4-3.5 false alarms/h). Root cause pooled: macro-F1 XGBoost 0.988, LSTM 0.991, TCN 0.983
  (fusion again helps: LSTM M 0.85 → M+P 0.97 → M+P+E 0.99), LAC coverage 89.5% ± 3.0%, deletion
  test top-3 drop 0.78 vs 0.004 random.
* **Conclusion.** ML early warning only helps on machines whose own data is in the training set;
  on a new machine it is worse than a static threshold. The hybrid detector needs no training, keeps
  its accuracy and produced no false alarms on the new machine, so it is the right default for a
  newly enrolled PC. Root-cause diagnosis also needs data from more machines, or features that are
  normalised to the machine (RAM-relative memory, page-file-aware commit).

Next steps: make the memory signals machine-relative (RAM in use and commit both, as a share of
their limits) and add a RAM-pressure trend next to the commit trend; scale injected leaks to the
machine; more sessions and a third machine; per-process I/O totals instead of top-K statistics; a
trend detector for disk-space and handle exhaustion. The event-level trade-off curve is in
`reports/figures/ew_tradeoff_h60.png`.

### Machine-normalised features and browser tabs (13 Dec 2026: 93 sessions, 10,662 windows)

Changes: memory features as a share of physical RAM (commit / RAM, available / RAM, private bytes of
the top and of all processes / RAM); absolute count and size levels (process, thread and handle
totals, MB, top-process I/O) are no longer model inputs, only their deviation from the machine's own
recent normal and their trends; browser sub-process roles; three browser features (browser CPU
share, top CPU process is a tab, top CPU process belongs to the foreground app); 9 new sessions on
laptop 1 (3 × hidden mining tab, 3 × heavy foreground tab, 3 × normal). Tables:
`reports/baselines.md` (per-fault table), `reports/cross_machine.md`.

* **Browser tabs are diagnosed.** During the faults the top CPU process was a browser tab 86-93% of
  the time; the decisive difference is whether it belongs to the window the user is looking at
  (heavy tab: 93%, hidden mining tab: 0%). Out of fold: hidden mining tab → `suspicious` 100% of
  windows, heavy foreground tab → `normal_heavy` 99.1%. The mining tab never slowed the machine (no
  incident, so early warning has nothing to warn about: it is a diagnosis case); the heavy tab
  caused 3 incidents. The PWA shows the role ("Edge tab", "Chrome extension") next to the process.
* **Pooled results** (both machines, session-grouped CV): root cause macro-F1 XGBoost 0.988,
  LSTM 0.988, TCN 0.987; LAC coverage 88.5% ± 3.2%. Early warning with the deployed 2-window rule:
  XGBoost 29/51 onsets, 35 s lead, 2.0 false alarms/h; logistic regression 31/51, 27 s, 1.8/h;
  hybrid 23/51, 23 s, 1.1/h; static rule 22/51, 18 s, 1.1/h. LSTM/TCN 34-35/51 but 3.5-4.3 false
  alarms/h.
* **RAM-relative memory fixed the leak transfer** (laptop 1 → 2, memory_leak F1 0.05 → 0.82, macro-F1
  0.94 on the 84 original sessions; laptop 2 → 1: 0.52 → 0.71).
* **But single-machine transfer is unstable.** Adding the 3 new *normal* sessions to laptop 1 drops
  laptop 1 → 2 from 0.94 to 0.71-0.75 (disk_bottleneck F1 1.00 → 0.23); the browser sessions and
  features themselves do not (0.945 with them, without the 3 normal sessions). SHAP shows why: the
  model separates "normal" from "disk" partly by the machine's resting levels (commit 79% on laptop
  1 vs 52% on laptop 2, idle CPU 18% vs 5%, absolute disk throughput), and laptop 2's disk faults sit
  outside laptop 1's normal range. Removing those level features only moves the errors (disk
  recovers, memory leak and suspicious drop to F1 0), and choosing features by the score on the
  held-out laptop would be tuning on the test set, so the deployed set is unchanged. Training on a
  few normal-only sessions from the new machine does not help either (laptop 2: 0.75 → 0.68-0.80;
  laptop 1: 0.68 → 0.32-0.37): the model learns "looks like this machine = normal".
* **Conclusion.** With one training machine, a root-cause model cannot learn which levels are
  machine-specific; within-machine accuracy stays 0.95-0.98. For a new PC: use the hybrid detector
  for early warning (no training), record a short fault campaign on it, or train on several
  machines. This is the main limitation reported in the thesis.

Next steps: a third (and fourth) machine; browser faults on laptop 2; per-process I/O totals instead
of top-K statistics; a trend detector for disk-space and handle exhaustion.

### Network watch (22 Dec 2026: 2 network lab VMs, 60 sessions; 9 machines, 253 sessions, 27,500 windows)

Lab round 3: two Windows Server VMs (2025 and 2022) and a Linux lab peer in an isolated subnet, 30
sessions each (hidden upload, backup-style upload, scan, 6 each; calm, heavy work, hidden CPU
program, disk load, 3 each); no session failed. Tables: `reports/network_eval.md`,
`reports/baselines.md`, `reports/cross_machine.md`.

* **Network attacks do not slow the PC.** The scan never slowed the VM (0% of windows degraded) and
  the hidden upload barely (3%): the slowdown-driven incidents would never have seen them, which is
  why three rules open a network incident on their own.
* **Rules.** Hidden upload detected in 12/12 sessions (median 74 s: the rule averages a minute),
  scan 12/12 (median 16 s). No rule fired in 2.4 h of calm lab time, 1.2 h of the other faults, or
  6 h of a night on laptop 1, which included a 130 MB upload to the cloud: its acknowledgements
  arrived at 3,186 packets/s, above the flood threshold, and only the "receives 3x more than it
  sends" condition kept that from looking like a flood. The upload rule fires on every backup, by design.
* **Diagnosis.** Root cause macro-F1 stays 0.984 with the two new classes (10 classes); hidden
  upload 94% of windows (else "normal"), scan 100%, backup upload → `normal_heavy` 99%. The
  network counters do not improve it (0.984 with, 0.986 without; hidden upload 94% vs 97%): the
  model recognises the uploader by its process (hidden, started from %TEMP%), as for the hidden CPU
  program. The network features are what the *rules* need.
* **Upload alarm = rule + diagnosis, held for a minute.** Replaying the recordings through the live
  agent showed that the first evaluations of a backup often look suspicious. With the 10 s
  persistence used for scans, 6 of 12 backups raised an alarm (the offline table, 2 of 12, skipped
  the start of each fault). Requiring the diagnosis to agree for one minute, the upload rule's own
  window: 0 of 12 backups (one backup did slow the VM and was reported as a slowdown, diagnosed
  `normal_heavy`), every hidden upload caught (11 network incidents, median 115 s; one reported as the
  slowdown it also caused); scans 12/12 after 15 s; no incident in calm or heavy-work sessions.
  Persistence 4 / 8 evaluations: 4 / 2 backups. Measured on the training sessions with the final
  model, so optimistic.
* **Which program.** Windows' per-process "other I/O" is not a measure of network traffic: a hidden
  upload of 2.5 MB/s showed 0.8 KB/s, a loopback test counted 1 MB of one 30 MB send (all of it in
  1 MB pieces), and a svchost showed 60-144% of the PC's whole upload (device I/O). Scans are named
  from the connection table (right in 100% of checks). Uploads list the programs that held a
  connection all minute, busiest first (the uploader is first 83-86% of the time and in the list
  98-100%), and name none, so the dashboard never offers to end the wrong program.
* **Early warning** fell from PR-AUC 0.611 to 0.535 (onsets warned 78% → 74%, false alarms 4.3 →
  3.9/h). An ablation separates the causes: without network features 0.552 on the same data, and on
  the old 7 machines the empty network columns alone move it 0.611 → 0.597 (random variation), so
  the drop comes mainly from the new VMs' slowdowns, which are harder to predict; F1 is the same
  with and without network features (0.554).
* **New machine.** Trained on the other 8 machines, vm-net1 / vm-net2 reach macro-F1 0.985 / 0.904
  (normalised features); laptop 1 0.770 (0.792 before).
* **Limits.** No flood data: AWS forbids flood tests even between your own instances, so
  `packet_flood` needs a second PC on a home LAN (`python -m injector peer --allow-flood`). Two VMs
  only (account vCPU limit), both Windows Server; uploads went to a peer in the same subnet.

## 4. Root-cause classes

| Injector fault | Root-cause label | Notes |
|---|---|---|
| `cpu_hog` | `cpu_runaway` | background busy loop, no window, no I/O |
| `memory_leak` | `memory_leak` | steady growth toward commit exhaustion (paging on machines with large page files) |
| `disk_io` | `disk_bottleneck` | random writes with fsync and reads |
| `resource_leak` | `resource_leak` | handle and thread growth |
| `crash_loop` | `app_crash` | Event 1000/1001 APPCRASH and WerFault activity |
| `heavy_workload`, `mark normal_heavy` | `normal_heavy` | **legitimate** load; it must not be flagged as a fault |
| `none` | `normal` | negative sessions |
| `suspicious_sim` | `suspicious` | harmless simulation: hidden `pythonw` script in %TEMP%, duty-cycled CPU, beacons to a closed localhost port |
| `browser_miner_sim` | `suspicious` | harmless simulation of a hidden mining tab: a minimised Edge window (temporary profile) runs a duty-cycled JavaScript hashing loop in Web Workers, page served from 127.0.0.1 |
| `browser_heavy` | `normal_heavy` | the same page in a foreground window the user is looking at (legitimate heavy web app) |
| `bot_upload` | `suspicious_upload` | harmless data-theft imitation: hidden `pythonw` script in %TEMP% sends random data to the lab peer (0.6-3 MB/s, new connection every 30 s) |
| `bulk_upload` | `normal_heavy` | **legitimate** backup-style upload by the injector itself: reads a local file, uploads it in 20-120 MB "files" (2-8 MB/s) |
| `scan_sim` | `network_scan` | hidden script tries 5-50 connections per second to the lab peer's ports and unused addresses of the lab subnet, giving up after 3 s |
| `packet_flood` | `network_flood` | the lab peer floods this PC with small UDP packets (3,000-40,000 per second); home LAN only, refused on cloud VMs |

Network incidents are opened by three transparent rules (`ml/netwatch.py`: upload, scan, flood),
because network abuse often does not slow the PC and the slowdown-driven state machine would never
see it. The model then diagnoses the cause. An upload is only an alarm when the diagnosis is
`suspicious_upload` (its top cause, not merely a candidate in an uncertain set) for one minute:
legitimate uploads look the same to a rate rule, and their first seconds can look suspicious.

The diagnosis outputs **uncertain** when calibrated confidence is below a
threshold, or when the conformal prediction set has more than one class.

## 5. Dataset rules (to avoid inflated results)

1. **Split by session, never by window.** Overlapping windows leak information.
   Report: (a) unseen sessions, (b) leave-one-machine-out.
2. **Randomise** intensity, ramp, hold and session order (campaign mode does this).
3. **Name-agnostic features.** Fault processes are all `python.exe`, so the model
   must use behaviour features (CPU share, growth slopes, handle deltas), not
   process names. Otherwise it will learn "python = fault".
4. Record real `normal_heavy` sessions too (`injector mark`): games, video export,
   compiling, many browser tabs.
5. Machines: this laptop, plus VirtualBox VMs with different CPU/RAM settings,
   plus friends' laptops if possible. Agent and injector need only Python, psutil and pywin32.

## 6. Experiments (for the thesis)

* Baselines: static thresholds (Perfmon-style), logistic regression, random forest, XGBoost.
* Temporal models: LSTM, TCN.
* Fusion ablation: metrics → + processes → + event logs.
* Metrics: PR-AUC and F1 for prediction, lead time, false alarms per hour,
  macro-F1 for root cause, calibration (ECE), coverage and accuracy of "uncertain",
  explanation faithfulness (deletion test), and agent overhead (CPU %, RAM).

## 7. Remote actions (safety model)

* The agent only makes outbound HTTPS connections. It has no listening port, and it
  receives commands in the response to its 15 s heartbeat.
* Agent requests are HMAC-SHA256 signed with a per-device secret from enrollment.
* Commands are signed by the server with Ed25519. The agent pins the public key at
  enrollment, so a stolen database or a man-in-the-middle cannot forge commands
  without the server's private key. Each command is single-use (nonce, persisted on
  the agent) and expires after 300 s. The user must confirm it in the dashboard.
* Allowlisted actions only: suspend/resume, lower priority, end process (optionally
  the process tree). The agent refuses to act on protected system processes, PIDs ≤ 4,
  itself or its ancestors, processes owned by another user, and a PID whose name or
  start time no longer matches (PID reuse).
* After every action, the agent waits 15 s, checks whether the system recovered and
  reports back, which closes the loop.
* **No administrator rights, on purpose.** The agent runs as the signed-in user. A monitoring
  tool that can change any program would be a risk of its own: whoever controls it (or a bug)
  could stop security software or Windows itself. Windows therefore lets WinSight pause or end
  only the user's own programs. Parts of Windows (for example `svchost.exe` service hosts) and
  vendor services that run with administrator (SYSTEM) rights are out of reach: the agent
  reports them, marks them "Windows" or "Admin only" in every dashboard (no Act / Take action
  button), and explains why instead of failing with an access error. Their advice says what
  the user can do instead (let Windows finish, or turn off the program that triggers the load
  in its own settings or in Windows Services as an administrator).

### 7.1 Plain program names

People do not recognise `svchost.exe` or `Dell.TechHub.Analytics.SubAgent.exe`. For every process
it reports, the agent adds (agent/programs.py):

| Field | Source |
|---|---|
| `display_name` | the name people know the program by. A built-in list of about 100 common Windows parts and apps ("Microsoft Defender", not "Antimalware Service Executable"; "File Explorer", "Windows Update"); makers that install many small background programs are shown as one ("McAfee antivirus", "Dell software", "Intel software", matched on the file's CompanyName); else the file's ProductName, then its FileDescription (version resource, cached per file); for service hosts the names of the Windows services they run ("Windows service: Windows Update") |
| `about` | what it is in a few words ("Web browser", "Antivirus built into Windows", "App from Zoom Video Communications") |
| `category` | `windows` (file under the Windows folder, or a core process without a file), `browser`, or `app` |
| `publisher` | the file's CompanyName |
| `can_act`, `note` | false, with a plain reason, for protected processes, security software, WinSight itself and processes Windows does not let the user change (SYSTEM services, other users) |

Processes with the same `display_name` form one program row, so all of McAfee's services, or
TiWorker and TrustedInstaller ("Windows Update"), appear once with a process count.

The heartbeat also carries `programs`: all sampled processes grouped by program with totals
("Google Chrome, 21 processes, CPU 14 %, 1.7 GB"). An action on a program row targets its
busiest process. When the load comes from a worker pool (many processes of one program
started by one parent of the same program, e.g. a Python script with 16 workers), the incident
names the parent and an action applies to it and all its workers, instead of naming the single
busiest process, which can be an unrelated Windows service.

### 7.2 One diagnosis per incident

When a fault stops, the last minutes of an incident look "normal" to the model (recovery, not the
cause). The incident therefore keeps the first known fault it diagnosed: "normal" never replaces
it, and another fault replaces it only when the model is at least as confident or names it three
times in a row. An "uncertain" diagnosis (the calibrated set has more than one cause) is shown as
"Most likely X (97 %), but it could also be Y" rather than "uncertain (best guess X)".
