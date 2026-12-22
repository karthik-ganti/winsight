# Network watch: evaluation

Generated 2026-12-22 05:04. Lab: vm-net1, vm-net2.
Network faults are harmless imitations run against a lab peer (injector/peer.py); see the notes.

## 1. Detectors (rules)

| fault | rule | sessions detected | median time to detect |
|---|---|---|---|
| bot_upload | upload | 12/12 | 74 s |
| scan_sim | scan | 12/12 | 16 s |

False-alarm episodes per hour (a flag lasting >= 10 s):

| period | hours | upload | scan | flood |
|---|---|---|---|---|
| calm | 2.37 | 0.0 | 0.0 | 0.0 |
| other faults | 1.19 | 0.0 | 0.0 | 0.0 |
| legitimate upload | 0.88 | 31.66 | 0.0 | 0.0 |

The upload rule is meant to fire on legitimate uploads too: whether that becomes an alarm is decided by the diagnosis (section 3).

## 2. Diagnosis with and without network signals

XGBoost, out-of-fold, folds grouped by session (5 folds). Features: 455 with network signals, 281 without.

| feature set | macro-F1 (all causes) | accuracy |
|---|---|---|
| with network | 0.984 | 0.987 |
| without network | 0.986 | 0.987 |

| injected fault | windows | correct with network | correct without | most confused with (with network) |
|---|---|---|---|---|
| bot_upload | 427 | 94% | 97% | normal |
| bulk_upload | 458 | 99% | 100% | suspicious_upload |
| scan_sim | 470 | 100% | 100% | - |
| suspicious_sim | 923 | 96% | 96% | normal_heavy |
| heavy_workload | 999 | 99% | 99% | normal |
| (baseline) | 7432 | 99% | 99% | memory_leak |

## 3. Deployed alarm (rule + diagnosis)

An upload raises an alarm only when the model also diagnoses a suspicious upload; scans and floods raise one by the rule alone. Sessions with at least one alarm during the fault (out-of-fold diagnosis, 10 s persistence, only the windows of section 2, which skip the start of each fault):

| injected fault | sessions | with an alarm | upload rule fired |
|---|---|---|---|
| bot_upload | 12 | 12 | 12 |
| scan_sim | 12 | 12 | 0 |
| bulk_upload | 12 | 2 | 12 |
| none | 31 | 0 | 0 |
| heavy_workload | 26 | 0 | 0 |
| suspicious_sim | 24 | 0 | 0 |
| disk_io | 26 | 0 | 0 |

This table understates false alarms on legitimate uploads: replaying the lab recordings through the live agent (every 5 s, all windows) with a 10 s persistence alarmed on 6 of 12 backups, because the start of an upload looks suspicious to the model. The agent therefore requires the diagnosis to agree for one minute (agent/live.py UPLOAD_CONFIRM). Replay of the deployed agent: 0 of 12 backups, every hidden upload caught (11 network incidents, median 115 s after the upload started; 1 reported as the slowdown it also caused) (docs/DESIGN.md).

## 4. A machine the model has never seen

- held out **vm-net1**: macro-F1 0.847; correct per fault: bot_upload 90%, bulk_upload 100%, scan_sim 100%, (baseline) 100%
- held out **vm-net2**: macro-F1 0.901; correct per fault: bot_upload 100%, bulk_upload 99%, scan_sim 99%, (baseline) 100%

## 5. Real use (unlabeled recordings): rule flags

| recording | hours | user active | upload | scan | flood | max upload MB/s | max addresses/min | max packets/s |
|---|---|---|---|---|---|---|---|---|
| 20261221-230448 | 6.05 | 0% | 0 | 0 | 0 | 0.86 | 6 | 3186 |

## 6. Threshold sensitivity

| parameter | value | detected | false alarms per hour (calm: upload/scan/flood) |
|---|---|---|---|
| upload_bps | 250000 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| upload_bps | 500000 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| upload_bps | 1000000 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| upload_bps | 2000000 | bot_upload 11/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| scan_ips | 15 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| scan_ips | 30 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| scan_ips | 60 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| scan_fail_ps | 0.5 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| scan_fail_ps | 1.0 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| scan_fail_ps | 3.0 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| flood_pps | 1500 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| flood_pps | 3000 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |
| flood_pps | 6000 | bot_upload 12/12, scan_sim 12/12 | 0.0/0.0/0.0 |

## 7. Which program the incident points at

Every 5 s from one minute into each fault, against the process the injector started. A scan names one program (from the connection table). An upload lists up to three programs that held a connection all minute, the one with the most measured traffic first, and names none: *busiest* shows how often naming that first program would have been right.

| fault | checks | scan: program named right | upload: busiest right | upload: uploader in the list | list length |
|---|---|---|---|---|---|
| bot_upload | 483 | - | 86% | 98% | 2.5 |
| bulk_upload | 499 | - | 83% | 100% | 2.6 |
| scan_sim | 509 | 100% | - | - | - |

Windows' per-program 'other I/O' counter is no measure of network traffic: it missed most of the lab uploads and counts device I/O (a svchost showed 60-144% of the PC's whole upload), so an upload incident never names one program or offers to end it.

## Notes and limits

- Lab traffic never left the lab: uploads went to the lab peer, the scan probed the peer and unused addresses of the lab's own subnet, and no flood was ever sent from or to a cloud machine (AWS forbids flood tests, even against your own instances).
- packet_flood needs a second machine on a home network; it is implemented (injector packet_flood, injector peer --allow-flood) but its sessions are only included when recorded.
- Lab uploads and scans come from two Windows Server VMs (the account's vCPU limit allowed two); the older recordings of the other machines have no network signals and contribute the other causes.
- Per-program network traffic is estimated from Windows' per-process 'other I/O' counter, counted only for programs holding connections to remote addresses (no administrator rights or packet capture). That counter misses much socket traffic and includes device I/O (section 7): a loopback test counted 1 MB of a 30 MB single send and 4 MB of 30 MB sent in 64 KB pieces, but all of it in 1 MB pieces.
- Only counts are recorded; remote addresses are kept in memory for one minute to count them and are never stored or sent.
