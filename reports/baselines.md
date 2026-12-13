# Baseline results

Generated 2026-12-13 12:57. Out-of-fold, folds grouped by session.

Dataset: 10662 windows, 93 sessions, machines: ['karthik', 'laptop2']

## Early warning (horizon 60 s)

9463 non-degraded windows, 7.8% positive, 51 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.370 | 0.799 | 0.324 | 0.473 | 0.247 | 27/51 | 20 | 1.8 |
| xgboost[M] | 0.598 | 0.888 | 0.543 | 0.592 | 0.502 | 36/51 | 52 | 5.2 |
| xgboost[M+P] | 0.614 | 0.893 | 0.549 | 0.611 | 0.498 | 36/51 | 42 | 4.5 |
| logreg[M+P+E] | 0.494 | 0.844 | 0.530 | 0.430 | 0.692 | 42/51 | 56 | 10.0 |
| random_forest[M+P+E] | 0.618 | 0.913 | 0.509 | 0.747 | 0.386 | 29/51 | 43 | 1.7 |
| xgboost[M+P+E] | 0.602 | 0.895 | 0.549 | 0.607 | 0.501 | 37/51 | 43 | 4.9 |

**Onsets warned by root cause** (warned/total, median lead in s):

| cause | threshold_90pct | logreg[M+P+E] | xgboost[M+P+E] |
|---|---|---|---|
| None | 1/6 (21) | 1/6 (57) | 1/6 (57) |
| cpu_runaway | 9/11 (10) | 9/11 (33) | 8/11 (24) |
| disk_bottleneck | 12/12 (33) | 12/12 (56) | 12/12 (56) |
| memory_leak | 5/7 (26) | 7/7 (56) | 4/7 (37) |
| normal_heavy | 0/11 (-) | 10/11 (56) | 10/11 (52) |
| resource_leak | 0/1 (-) | 0/1 (-) | 0/1 (-) |
| suspicious | 0/3 (-) | 3/3 (56) | 2/3 (34) |

**Deployed alarm rule** (as in the live agent): alarm only after 2 consecutive high-risk windows; model thresholds tuned to warn as many onsets as possible within 2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm | precision | recall |
|---|---|---|---|---|---|---|
| logreg[M+P+E] @ 0.99 | 31/51 | 27 | 1.8 | 1.5% | 0.689 | 0.379 |
| xgboost[M+P+E] @ 0.65 | 29/51 | 35 | 2.0 | 1.2% | 0.709 | 0.343 |
| threshold_90pct @ 0.90 | 22/51 | 18 | 1.1 | 2.0% | 0.421 | 0.173 |
| hybrid (headroom + memory trend) | 23/51 | 23 | 1.1 | 0.8% | 0.704 | 0.212 |

![tradeoff](figures/ew_tradeoff_h60.png)

### Hybrid early warning (explainable detectors, no training)

Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm rule and metrics as above. See `ml/hybrid.py`.

| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| CPU headroom only | 6/51 | 8 | 0.2 | 0.0% |
| disk headroom only | 10/51 | 23 | 0.6 | 0.2% |
| memory trend only | 7/51 | 41 | 0.2 | 0.5% |
| first design: queue/latency saturation + memory trend | 13/51 | 27 | 0.3 | 0.6% |
| hybrid: headroom + memory trend | 23/51 | 23 | 1.1 | 0.8% |

Per cause (warned/total, median lead s):

| cause | hybrid | static 90% rule |
|---|---|---|
| None | 1/6 (16) | 1/6 (16) |
| cpu_runaway | 6/11 (8) | 7/11 (8) |
| disk_bottleneck | 9/12 (23) | 9/12 (23) |
| memory_leak | 7/7 (41) | 5/7 (21) |
| normal_heavy | 0/11 (-) | 0/11 (-) |
| resource_leak | 0/1 (-) | 0/1 (-) |
| suspicious | 0/3 (-) | 0/3 (-) |

Sensitivity to the fixed parameters (one change at a time):

| change | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|
| (defaults) | 23/51 | 23 | 1.1 |
| busy >= 85% | 27/51 | 23 | 1.2 |
| busy >= 95% | 17/51 | 27 | 1.0 |
| trend window 60 s | 23/51 | 32 | 1.2 |
| trend window 120 s | 23/51 | 21 | 1.1 |
| trend R² >= 0.7 | 23/51 | 23 | 1.2 |
| trend R² >= 0.9 | 23/51 | 22 | 1.1 |
| sustain 4 of 8 s | 25/51 | 27 | 1.2 |
| sustain 7 of 8 s | 19/51 | 25 | 0.7 |

Calibration of XGBoost [M+P+E] risk scores: Brier 0.049, ECE 0.030.

### Prediction horizon sweep

| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|
| 30 | threshold_90pct | 0.351 | 4.6% | 27/51 | 17 | 2.6 |
| 30 | xgboost[M+P+E] | 0.494 | 4.6% | 24/51 | 20 | 2.5 |
| 60 | threshold_90pct | 0.370 | 7.8% | 27/51 | 20 | 1.8 |
| 60 | xgboost[M+P+E] | 0.602 | 7.8% | 37/51 | 43 | 4.9 |
| 120 | threshold_90pct | 0.371 | 13.4% | 27/51 | 20 | 1.6 |
| 120 | xgboost[M+P+E] | 0.611 | 13.4% | 43/51 | 83 | 6.9 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, normal, normal_heavy, resource_leak, suspicious. 5742 windows, 5 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.906 | 0.938 | 97.2% | 0.953 |
| xgboost[M+P] | 0.979 | 0.983 | 98.3% | 0.990 |
| logreg[M+P+E] | 0.949 | 0.962 | 98.3% | 0.970 |
| random_forest[M+P+E] | 0.978 | 0.983 | 93.3% | 0.998 |
| xgboost[M+P+E] | 0.988 | 0.990 | 99.0% | 0.994 |

**Diagnosis per injected fault** (XGBoost [M+P+E], out-of-fold):

| injected fault | expected cause | sessions | windows | diagnosed correctly | most confused with |
|---|---|---|---|---|---|
| (baseline) | normal | 93 | 2823 | 99.3% | suspicious |
| browser_heavy | normal_heavy | 3 | 114 | 99.1% | suspicious |
| browser_miner_sim | suspicious | 3 | 106 | 100.0% | - |
| cpu_hog | cpu_runaway | 11 | 379 | 100.0% | - |
| crash_loop | app_crash | 10 | 350 | 100.0% | - |
| disk_io | disk_bottleneck | 10 | 421 | 99.8% | normal_heavy |
| heavy_workload | normal_heavy | 10 | 440 | 99.3% | normal |
| memory_leak | memory_leak | 13 | 461 | 99.8% | normal |
| resource_leak | resource_leak | 10 | 356 | 99.4% | normal |
| suspicious_sim | suspicious | 8 | 292 | 89.7% | memory_leak |

**Confidence-aware diagnosis (split conformal, alpha = 0.1, 20 random session splits):**

| method | coverage (target 90%) | avg set size | single-cause rate | empty sets | accuracy when single |
|---|---|---|---|---|---|
| LAC (deployed) | 88.5% ± 3.2% | 0.89 | 88.6% | 11.4% | 1.000 |
| APS | 100.0% ± 0.0% | 4.39 | 18.0% | 0.0% | 1.000 |

Deployed method: LAC. When the set holds more than one cause, or none (no cause passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis is reported as *uncertain* together with the candidate causes (top two if the set is empty). APS is shown for comparison: with this very confident model its sets grow to almost all classes, which would make nearly every diagnosis uncertain.

**Calibration:** top-label ECE 0.006 (mean confidence 0.984 vs accuracy 0.990).

**Explanation faithfulness (deletion test, 776 held-out fault windows):** mean drop in the predicted-class probability when the top-k SHAP features are reset to normal-state values, versus k random features.

| k | 1 | 3 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| top-k SHAP | 0.248 | 0.763 | 0.893 | 0.943 | 0.954 |
| random k | 0.001 | 0.010 | 0.009 | 0.012 | 0.044 |

![deletion](figures/rca_deletion_test.png)

![confusion](figures/rca_confusion_xgb.png)

![reliability](figures/rca_reliability_xgb.png)

## Top early-warning features (SHAP)

1. `m__cpu_perf_pct__dev` (0.3948)
2. `p__n_busy__std` (0.283)
3. `m__cpu_perf_pct__last` (0.1999)
4. `m__cpu_pct__slope` (0.1923)
5. `e__total` (0.1763)
6. `m__disk_sec_per_transfer__std` (0.176)
7. `m__commit_pct__std` (0.1724)
8. `p__top_cpu_age_log__dev` (0.1556)
9. `m__page_faults_ps__min` (0.1547)
10. `m__interrupts_ps__std` (0.1521)

## Top root-cause features (SHAP)

1. `p__n_handles__dev` (0.3473)
2. `e__error` (0.3079)
3. `m__cpu_pct__last` (0.2876)
4. `m__disk_write_bps__mean` (0.2435)
5. `m__cpu_pct__dev` (0.207)
6. `m__cpu_pct__min` (0.1827)
7. `m__proc_queue_len__last` (0.1689)
8. `m__page_faults_ps__min` (0.1509)
9. `p__top1_share__last` (0.1485)
10. `m__page_faults_ps__mean` (0.1429)
