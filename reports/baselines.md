# Baseline results

Generated 2026-12-22 03:36. Out-of-fold, folds grouped by session.

Dataset: 27500 windows, 253 sessions, machines: ['karthik', 'laptop2', 'vm-2022', 'vm-busy', 'vm-c7i', 'vm-m7i', 'vm-net1', 'vm-net2', 'vm-smallpf']

## Early warning (horizon 60 s)

24862 non-degraded windows, 6.4% positive, 108 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.378 | 0.748 | 0.382 | 0.518 | 0.302 | 65/108 | 17 | 1.6 |
| xgboost[M] | 0.562 | 0.889 | 0.561 | 0.546 | 0.576 | 82/108 | 44 | 4.5 |
| xgboost[M+P] | 0.531 | 0.898 | 0.553 | 0.537 | 0.571 | 82/108 | 46 | 3.5 |
| logreg[M+P+E] | 0.418 | 0.863 | 0.477 | 0.357 | 0.719 | 99/108 | 56 | 11.4 |
| random_forest[M+P+E] | 0.581 | 0.911 | 0.496 | 0.696 | 0.385 | 58/108 | 37 | 1.4 |
| xgboost[M+P+E] | 0.535 | 0.898 | 0.554 | 0.537 | 0.572 | 80/108 | 44 | 3.9 |

**Onsets warned by root cause** (warned/total, median lead in s):

| cause | threshold_90pct | logreg[M+P+E] | xgboost[M+P+E] |
|---|---|---|---|
| None | 1/9 (21) | 3/9 (55) | 2/9 (52) |
| cpu_runaway | 19/21 (10) | 21/21 (42) | 18/21 (28) |
| disk_bottleneck | 28/28 (43) | 28/28 (57) | 26/28 (55) |
| memory_leak | 6/8 (23) | 7/8 (56) | 4/8 (49) |
| normal | 5/9 (11) | 9/9 (42) | 6/9 (44) |
| normal_heavy | 3/22 (2) | 21/22 (56) | 17/22 (42) |
| resource_leak | 0/3 (-) | 2/3 (58) | 1/3 (59) |
| suspicious | 1/6 (2) | 6/6 (57) | 5/6 (43) |
| suspicious_upload | 2/2 (7) | 2/2 (14) | 1/2 (11) |

**Deployed alarm rule** (as in the live agent): alarm only after 2 consecutive high-risk windows; model thresholds tuned to warn as many onsets as possible within 2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm | precision | recall |
|---|---|---|---|---|---|---|
| logreg[M+P+E] @ 0.98 | 65/108 | 27 | 1.9 | 2.0% | 0.536 | 0.334 |
| xgboost[M+P+E] @ 0.65 | 69/108 | 38 | 1.9 | 1.9% | 0.594 | 0.412 |
| threshold_90pct @ 0.90 | 54/108 | 18 | 1.2 | 1.6% | 0.486 | 0.227 |
| hybrid (headroom + memory trend) | 56/108 | 22 | 1.1 | 0.7% | 0.693 | 0.244 |

![tradeoff](figures/ew_tradeoff_h60.png)

### Hybrid early warning (explainable detectors, no training)

Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm rule and metrics as above. See `ml/hybrid.py`.

| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| CPU headroom only | 18/108 | 4 | 0.1 | 0.0% |
| disk headroom only | 30/108 | 34 | 0.7 | 0.4% |
| memory trend only | 8/108 | 41 | 0.2 | 0.4% |
| first design: queue/latency saturation + memory trend | 36/108 | 27 | 0.6 | 0.7% |
| hybrid: headroom + memory trend | 56/108 | 22 | 1.1 | 0.7% |

Per cause (warned/total, median lead s):

| cause | hybrid | static 90% rule |
|---|---|---|
| None | 1/9 (16) | 1/9 (16) |
| cpu_runaway | 15/21 (5) | 16/21 (6) |
| disk_bottleneck | 25/28 (40) | 25/28 (41) |
| memory_leak | 7/8 (41) | 6/8 (18) |
| normal | 5/9 (17) | 4/9 (19) |
| normal_heavy | 1/22 (6) | 1/22 (6) |
| resource_leak | 0/3 (-) | 0/3 (-) |
| suspicious | 0/6 (-) | 0/6 (-) |
| suspicious_upload | 2/2 (2) | 1/2 (3) |

Sensitivity to the fixed parameters (one change at a time):

| change | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|
| (defaults) | 56/108 | 22 | 1.1 |
| busy >= 85% | 60/108 | 22 | 1.2 |
| busy >= 95% | 44/108 | 16 | 1.0 |
| trend window 60 s | 56/108 | 25 | 1.1 |
| trend window 120 s | 55/108 | 21 | 1.1 |
| trend R² >= 0.7 | 56/108 | 22 | 1.1 |
| trend R² >= 0.9 | 56/108 | 22 | 1.1 |
| sustain 4 of 8 s | 58/108 | 22 | 1.2 |
| sustain 7 of 8 s | 47/108 | 23 | 0.9 |

Calibration of XGBoost [M+P+E] risk scores: Brier 0.046, ECE 0.027.

### Prediction horizon sweep

| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|
| 30 | threshold_90pct | 0.373 | 3.8% | 64/108 | 14 | 2.1 |
| 30 | xgboost[M+P+E] | 0.575 | 3.8% | 75/108 | 26 | 3.5 |
| 60 | threshold_90pct | 0.378 | 6.4% | 65/108 | 17 | 1.6 |
| 60 | xgboost[M+P+E] | 0.535 | 6.4% | 80/108 | 44 | 3.9 |
| 120 | threshold_90pct | 0.364 | 10.9% | 67/108 | 17 | 1.3 |
| 120 | xgboost[M+P+E] | 0.617 | 10.9% | 97/108 | 76 | 7.5 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, network_scan, normal, normal_heavy, resource_leak, suspicious, suspicious_upload. 15907 windows, 5 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.947 | 0.959 | 98.5% | 0.968 |
| xgboost[M+P] | 0.970 | 0.976 | 98.6% | 0.983 |
| logreg[M+P+E] | 0.959 | 0.964 | 98.8% | 0.970 |
| random_forest[M+P+E] | 0.986 | 0.987 | 94.5% | 0.999 |
| xgboost[M+P+E] | 0.984 | 0.987 | 99.0% | 0.992 |

**Diagnosis per injected fault** (XGBoost [M+P+E], out-of-fold):

| injected fault | expected cause | sessions | windows | diagnosed correctly | most confused with |
|---|---|---|---|---|---|
| (baseline) | normal | 253 | 7432 | 99.4% | memory_leak |
| bot_upload | suspicious_upload | 12 | 427 | 94.4% | normal |
| browser_heavy | normal_heavy | 13 | 499 | 97.8% | normal |
| browser_miner_sim | suspicious | 13 | 557 | 93.7% | normal_heavy |
| bulk_upload | normal_heavy | 12 | 458 | 99.3% | suspicious_upload |
| cpu_hog | cpu_runaway | 21 | 835 | 100.0% | - |
| crash_loop | app_crash | 20 | 723 | 99.7% | normal |
| disk_io | disk_bottleneck | 26 | 1033 | 99.9% | normal_heavy |
| heavy_workload | normal_heavy | 26 | 999 | 98.8% | normal |
| memory_leak | memory_leak | 23 | 787 | 97.5% | normal |
| resource_leak | resource_leak | 20 | 764 | 97.6% | normal |
| scan_sim | network_scan | 12 | 470 | 100.0% | - |
| suspicious_sim | suspicious | 24 | 923 | 95.6% | normal_heavy |

**Confidence-aware diagnosis (split conformal, alpha = 0.1, 20 random session splits):**

| method | coverage (target 90%) | avg set size | single-cause rate | empty sets | accuracy when single |
|---|---|---|---|---|---|
| LAC (deployed) | 89.7% ± 2.1% | 0.90 | 89.7% | 10.3% | 1.000 |
| APS | 100.0% ± 0.0% | 4.78 | 18.1% | 0.0% | 1.000 |

Deployed method: LAC. When the set holds more than one cause, or none (no cause passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis is reported as *uncertain* together with the candidate causes (top two if the set is empty). APS is shown for comparison: with this very confident model its sets grow to almost all classes, which would make nearly every diagnosis uncertain.

**Calibration:** top-label ECE 0.002 (mean confidence 0.988 vs accuracy 0.987).

**Explanation faithfulness (deletion test, 813 held-out fault windows):** mean drop in the predicted-class probability when the top-k SHAP features are reset to normal-state values, versus k random features.

| k | 1 | 3 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| top-k SHAP | 0.213 | 0.730 | 0.899 | 0.955 | 0.967 |
| random k | 0.001 | 0.002 | 0.004 | 0.009 | 0.022 |

![deletion](figures/rca_deletion_test.png)

![confusion](figures/rca_confusion_xgb.png)

![reliability](figures/rca_reliability_xgb.png)

## Top early-warning features (SHAP)

1. `p__n_busy__std` (0.5689)
2. `p__max_cpu_mean` (0.2351)
3. `m__cpu_pct__last` (0.1962)
4. `p__top_cpu_age_log__max` (0.1753)
5. `m__disk_busy_pct__last` (0.1634)
6. `p__n_threads__dev` (0.1629)
7. `m__disk_busy_pct__mean` (0.1585)
8. `m__disk_write_bps__max` (0.1537)
9. `p__top_cpu_age_log__dev` (0.1263)
10. `m__commit_pct__std` (0.1232)

## Top root-cause features (SHAP)

1. `m__cpu_pct__last` (0.4027)
2. `p__n_handles__dev` (0.3327)
3. `e__error` (0.2886)
4. `m__cpu_pct__min` (0.2234)
5. `m__cpu_pct__mean` (0.2131)
6. `e__crash` (0.208)
7. `m__tcp_fail_ps__mean` (0.185)
8. `m__disk_write_bps__mean` (0.176)
9. `m__disk_queue_len__last` (0.1617)
10. `p__top_private_ram_pct__max` (0.1279)
