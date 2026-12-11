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

Degradation is defined from the **responsiveness probe**, not from CPU or memory
thresholds. This keeps the label independent of the input features.

* For each machine, compute the probe baseline as the median of `compute_ms`,
  `io_ms`, `alloc_ms` and `spawn_ms` during `none` sessions and baseline phases.
* A time *t* is **degraded** if the rolling 10 s median of any probe metric is
  ≥ k × its baseline (k ≈ 2.5, tuned once and then frozen) for at least 10 s.
* **Prediction task:** at time *t*, using the window [t − W, t], predict whether
  degradation starts within (t, t + H]. Use W = 60 s and H ∈ {30, 60, 120} s.
* **Lead time** = time of the first positive alarm − degradation onset
  (negative values mean the alarm was early).

## 4. Root-cause classes

| Injector fault | Root-cause label | Notes |
|---|---|---|
| `cpu_hog` | `cpu_runaway` | background busy loop, no window, no I/O |
| `memory_leak` | `memory_leak` | steady growth, then paging |
| `disk_io` | `disk_bottleneck` | random writes with fsync and reads |
| `resource_leak` | `resource_leak` | handle and thread growth |
| `crash_loop` | `app_crash` | Event 1000/1001 APPCRASH and WerFault activity |
| `heavy_workload`, `mark normal_heavy` | `normal_heavy` | **legitimate** load; it must not be flagged as a fault |
| `none` | `normal` | negative sessions |
| *(planned)* `suspicious_sim` | `suspicious` | harmless simulation only, never real malware |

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

* The agent only makes outbound HTTPS connections and polls the command queue.
  It has no listening port.
* Commands are signed (HMAC with a per-device key), single-use (nonce + expiry),
  and must be confirmed by the user in the dashboard.
* Allowlisted actions only: suspend/resume, lower priority, end process. Never
  act on system-critical processes (a protected-process denylist plus a session-0 check).
* After every action, the agent checks whether the system recovered and reports
  back, which closes the loop.
