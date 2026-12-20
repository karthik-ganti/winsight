# Baseline results

Generated 2026-12-21 03:04. Out-of-fold, folds grouped by session.

Dataset: 15118 windows, 133 sessions, machines: ['karthik', 'laptop2', 'vm-c7i', 'vm-m7i']

## Early warning (horizon 60 s)

13430 non-degraded windows, 7.8% positive, 72 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.393 | 0.750 | 0.361 | 0.500 | 0.282 | 42/72 | 17 | 1.8 |
| xgboost[M] | 0.541 | 0.867 | 0.497 | 0.545 | 0.457 | 49/72 | 40 | 4.5 |
| xgboost[M+P] | 0.578 | 0.876 | 0.536 | 0.618 | 0.474 | 47/72 | 43 | 3.0 |
| logreg[M+P+E] | 0.537 | 0.820 | 0.533 | 0.434 | 0.691 | 60/72 | 54 | 12.0 |
| random_forest[M+P+E] | 0.583 | 0.896 | 0.476 | 0.758 | 0.347 | 38/72 | 38 | 1.7 |
| xgboost[M+P+E] | 0.579 | 0.885 | 0.537 | 0.611 | 0.479 | 46/72 | 49 | 3.3 |

**Onsets warned by root cause** (warned/total, median lead in s):

| cause | threshold_90pct | logreg[M+P+E] | xgboost[M+P+E] |
|---|---|---|---|
| None | 1/8 (21) | 2/8 (52) | 1/8 (57) |
| cpu_runaway | 13/15 (10) | 13/15 (37) | 12/15 (22) |
| disk_bottleneck | 17/17 (50) | 17/17 (54) | 15/17 (58) |
| memory_leak | 6/8 (23) | 8/8 (56) | 4/8 (49) |
| normal | 2/2 (34) | 2/2 (52) | 2/2 (42) |
| normal_heavy | 3/16 (2) | 15/16 (56) | 10/16 (54) |
| resource_leak | 0/3 (-) | 0/3 (-) | 0/3 (-) |
| suspicious | 0/3 (-) | 3/3 (57) | 2/3 (29) |

**Deployed alarm rule** (as in the live agent): alarm only after 2 consecutive high-risk windows; model thresholds tuned to warn as many onsets as possible within 2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm | precision | recall |
|---|---|---|---|---|---|---|
| logreg[M+P+E] @ 0.99 | 39/72 | 30 | 1.6 | 0.9% | 0.746 | 0.319 |
| xgboost[M+P+E] @ 0.70 | 39/72 | 33 | 1.7 | 1.1% | 0.716 | 0.336 |
| threshold_90pct @ 0.90 | 35/72 | 16 | 1.3 | 2.1% | 0.460 | 0.208 |
| hybrid (headroom + memory trend) | 35/72 | 23 | 1.0 | 0.7% | 0.742 | 0.232 |

![tradeoff](figures/ew_tradeoff_h60.png)

### Hybrid early warning (explainable detectors, no training)

Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm rule and metrics as above. See `ml/hybrid.py`.

| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| CPU headroom only | 10/72 | 6 | 0.2 | 0.0% |
| disk headroom only | 18/72 | 38 | 0.6 | 0.2% |
| memory trend only | 7/72 | 41 | 0.2 | 0.4% |
| first design: queue/latency saturation + memory trend | 20/72 | 37 | 0.5 | 0.6% |
| hybrid: headroom + memory trend | 35/72 | 23 | 1.0 | 0.7% |

Per cause (warned/total, median lead s):

| cause | hybrid | static 90% rule |
|---|---|---|
| None | 1/8 (16) | 1/8 (16) |
| cpu_runaway | 10/15 (6) | 11/15 (6) |
| disk_bottleneck | 14/17 (42) | 14/17 (46) |
| memory_leak | 7/8 (41) | 6/8 (18) |
| normal | 2/2 (30) | 2/2 (32) |
| normal_heavy | 1/16 (6) | 1/16 (6) |
| resource_leak | 0/3 (-) | 0/3 (-) |
| suspicious | 0/3 (-) | 0/3 (-) |

Sensitivity to the fixed parameters (one change at a time):

| change | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|
| (defaults) | 35/72 | 23 | 1.0 |
| busy >= 85% | 39/72 | 23 | 1.3 |
| busy >= 95% | 27/72 | 22 | 0.9 |
| trend window 60 s | 35/72 | 32 | 1.2 |
| trend window 120 s | 35/72 | 21 | 1.0 |
| trend R² >= 0.7 | 35/72 | 23 | 1.1 |
| trend R² >= 0.9 | 35/72 | 22 | 1.0 |
| sustain 4 of 8 s | 37/72 | 27 | 1.2 |
| sustain 7 of 8 s | 30/72 | 24 | 0.8 |

Calibration of XGBoost [M+P+E] risk scores: Brier 0.051, ECE 0.030.

### Prediction horizon sweep

| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|
| 30 | threshold_90pct | 0.374 | 4.5% | 42/72 | 14 | 2.4 |
| 30 | xgboost[M+P+E] | 0.524 | 4.5% | 38/72 | 26 | 2.9 |
| 60 | threshold_90pct | 0.393 | 7.8% | 42/72 | 17 | 1.8 |
| 60 | xgboost[M+P+E] | 0.579 | 7.8% | 46/72 | 49 | 3.3 |
| 120 | threshold_90pct | 0.385 | 13.1% | 43/72 | 17 | 1.4 |
| 120 | xgboost[M+P+E] | 0.535 | 13.1% | 55/72 | 82 | 7.6 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, normal, normal_heavy, resource_leak, suspicious. 8432 windows, 5 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.934 | 0.951 | 98.0% | 0.958 |
| xgboost[M+P] | 0.966 | 0.973 | 98.5% | 0.978 |
| logreg[M+P+E] | 0.948 | 0.959 | 98.6% | 0.967 |
| random_forest[M+P+E] | 0.977 | 0.982 | 93.0% | 0.998 |
| xgboost[M+P+E] | 0.986 | 0.989 | 99.2% | 0.992 |

**Diagnosis per injected fault** (XGBoost [M+P+E], out-of-fold):

| injected fault | expected cause | sessions | windows | diagnosed correctly | most confused with |
|---|---|---|---|---|---|
| (baseline) | normal | 133 | 4053 | 99.6% | disk_bottleneck |
| browser_heavy | normal_heavy | 7 | 296 | 99.3% | suspicious |
| browser_miner_sim | suspicious | 7 | 301 | 94.4% | normal_heavy |
| cpu_hog | cpu_runaway | 15 | 564 | 100.0% | - |
| crash_loop | app_crash | 14 | 510 | 99.0% | normal_heavy |
| disk_io | disk_bottleneck | 14 | 578 | 99.8% | normal |
| heavy_workload | normal_heavy | 14 | 576 | 98.4% | normal |
| memory_leak | memory_leak | 17 | 580 | 100.0% | - |
| resource_leak | resource_leak | 14 | 513 | 99.2% | disk_bottleneck |
| suspicious_sim | suspicious | 12 | 461 | 91.1% | normal_heavy |

**Confidence-aware diagnosis (split conformal, alpha = 0.1, 20 random session splits):**

| method | coverage (target 90%) | avg set size | single-cause rate | empty sets | accuracy when single |
|---|---|---|---|---|---|
| LAC (deployed) | 89.9% ± 2.4% | 0.90 | 89.9% | 10.1% | 1.000 |
| APS | 100.0% ± 0.0% | 4.29 | 18.1% | 0.0% | 1.000 |

Deployed method: LAC. When the set holds more than one cause, or none (no cause passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis is reported as *uncertain* together with the candidate causes (top two if the set is empty). APS is shown for comparison: with this very confident model its sets grow to almost all classes, which would make nearly every diagnosis uncertain.

**Calibration:** top-label ECE 0.005 (mean confidence 0.986 vs accuracy 0.989).

**Explanation faithfulness (deletion test, 802 held-out fault windows):** mean drop in the predicted-class probability when the top-k SHAP features are reset to normal-state values, versus k random features.

| k | 1 | 3 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| top-k SHAP | 0.263 | 0.787 | 0.908 | 0.953 | 0.965 |
| random k | 0.001 | 0.006 | 0.006 | 0.014 | 0.035 |

![deletion](figures/rca_deletion_test.png)

![confusion](figures/rca_confusion_xgb.png)

![reliability](figures/rca_reliability_xgb.png)

## Top early-warning features (SHAP)

1. `p__n_busy__std` (0.4501)
2. `m__cpu_pct__dev` (0.2512)
3. `m__cpu_perf_pct__last` (0.2334)
4. `m__disk_busy_pct__mean` (0.2065)
5. `m__cpu_pct__last` (0.2053)
6. `p__n_handles__z` (0.161)
7. `p__top_cpu_age_log__max` (0.1541)
8. `p__n_threads__dev` (0.1539)
9. `m__commit_pct__std` (0.1526)
10. `p__top_private_ram_pct__mean` (0.15)

## Top root-cause features (SHAP)

1. `m__cpu_pct__last` (0.695)
2. `p__n_handles__dev` (0.3773)
3. `e__error` (0.3274)
4. `m__cpu_pct__min` (0.2907)
5. `p__top_private_ram_pct__last` (0.2519)
6. `m__cpu_pct__mean` (0.2108)
7. `m__disk_queue_len__last` (0.2098)
8. `e__crash` (0.1597)
9. `m__disk_write_bps__mean` (0.1527)
10. `m__cpu_pct__max` (0.1242)
