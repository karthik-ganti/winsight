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
| `processes` | 2 s | top-K processes by CPU, private memory, handles, I/O (union) |
| `proc_events` | 2 s | process start (exe, command line, parent) and exit |
| `events` | 5 s | System and Application event log records (provider, ID, level, message) |
| `probe` | 2 s | responsiveness probe: compute, I/O+fsync, 32 MiB alloc, process spawn latency |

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
