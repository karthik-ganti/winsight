# Baseline results

Generated 2026-12-21 07:14. Out-of-fold, folds grouped by session.

Dataset: 21382 windows, 193 sessions, machines: ['karthik', 'laptop2', 'vm-2022', 'vm-busy', 'vm-c7i', 'vm-m7i', 'vm-smallpf']

## Early warning (horizon 60 s)

18994 non-degraded windows, 7.4% positive, 95 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.378 | 0.732 | 0.370 | 0.497 | 0.295 | 56/95 | 16 | 1.9 |
| xgboost[M] | 0.585 | 0.903 | 0.572 | 0.592 | 0.553 | 70/95 | 44 | 4.2 |
| xgboost[M+P] | 0.628 | 0.911 | 0.601 | 0.624 | 0.579 | 70/95 | 47 | 3.9 |
| logreg[M+P+E] | 0.504 | 0.817 | 0.498 | 0.395 | 0.675 | 79/95 | 53 | 10.6 |
| random_forest[M+P+E] | 0.617 | 0.920 | 0.529 | 0.729 | 0.414 | 51/95 | 43 | 1.5 |
| xgboost[M+P+E] | 0.611 | 0.913 | 0.602 | 0.615 | 0.590 | 74/95 | 47 | 4.3 |

**Onsets warned by root cause** (warned/total, median lead in s):

| cause | threshold_90pct | logreg[M+P+E] | xgboost[M+P+E] |
|---|---|---|---|
| None | 1/8 (21) | 2/8 (36) | 3/8 (11) |
| cpu_runaway | 19/21 (10) | 18/21 (46) | 18/21 (34) |
| disk_bottleneck | 22/22 (49) | 21/22 (54) | 22/22 (57) |
| memory_leak | 6/8 (23) | 8/8 (51) | 5/8 (56) |
| normal | 4/7 (24) | 6/7 (36) | 6/7 (18) |
| normal_heavy | 3/21 (2) | 18/21 (56) | 16/21 (47) |
| resource_leak | 0/3 (-) | 2/3 (58) | 1/3 (54) |
| suspicious | 1/5 (2) | 4/5 (44) | 3/5 (46) |

**Deployed alarm rule** (as in the live agent): alarm only after 2 consecutive high-risk windows; model thresholds tuned to warn as many onsets as possible within 2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm | precision | recall |
|---|---|---|---|---|---|---|
| logreg[M+P+E] @ 0.98 | 52/95 | 28 | 1.9 | 1.2% | 0.666 | 0.289 |
| xgboost[M+P+E] @ 0.70 | 58/95 | 41 | 1.8 | 1.3% | 0.704 | 0.402 |
| threshold_90pct @ 0.90 | 47/95 | 16 | 1.4 | 2.0% | 0.462 | 0.220 |
| hybrid (headroom + memory trend) | 48/95 | 22 | 1.2 | 0.8% | 0.694 | 0.240 |

![tradeoff](figures/ew_tradeoff_h60.png)

### Hybrid early warning (explainable detectors, no training)

Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm rule and metrics as above. See `ml/hybrid.py`.

| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| CPU headroom only | 16/95 | 5 | 0.2 | 0.0% |
| disk headroom only | 24/95 | 40 | 0.8 | 0.3% |
| memory trend only | 8/95 | 41 | 0.3 | 0.5% |
| first design: queue/latency saturation + memory trend | 28/95 | 37 | 0.7 | 0.7% |
| hybrid: headroom + memory trend | 48/95 | 22 | 1.2 | 0.8% |

Per cause (warned/total, median lead s):

| cause | hybrid | static 90% rule |
|---|---|---|
| None | 1/8 (16) | 1/8 (16) |
| cpu_runaway | 15/21 (5) | 16/21 (6) |
| disk_bottleneck | 19/22 (43) | 19/22 (45) |
| memory_leak | 7/8 (41) | 6/8 (18) |
| normal | 5/7 (17) | 4/7 (19) |
| normal_heavy | 1/21 (6) | 1/21 (6) |
| resource_leak | 0/3 (-) | 0/3 (-) |
| suspicious | 0/5 (-) | 0/5 (-) |

Sensitivity to the fixed parameters (one change at a time):

| change | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|
| (defaults) | 48/95 | 22 | 1.2 |
| busy >= 85% | 52/95 | 22 | 1.4 |
| busy >= 95% | 39/95 | 17 | 1.1 |
| trend window 60 s | 48/95 | 30 | 1.3 |
| trend window 120 s | 47/95 | 21 | 1.2 |
| trend R² >= 0.7 | 48/95 | 23 | 1.3 |
| trend R² >= 0.9 | 48/95 | 22 | 1.2 |
| sustain 4 of 8 s | 50/95 | 25 | 1.4 |
| sustain 7 of 8 s | 41/95 | 23 | 1.0 |

Calibration of XGBoost [M+P+E] risk scores: Brier 0.046, ECE 0.026.

### Prediction horizon sweep

| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|
| 30 | threshold_90pct | 0.366 | 4.3% | 55/95 | 13 | 2.5 |
| 30 | xgboost[M+P+E] | 0.576 | 4.3% | 60/95 | 26 | 4.1 |
| 60 | threshold_90pct | 0.378 | 7.4% | 56/95 | 16 | 1.9 |
| 60 | xgboost[M+P+E] | 0.611 | 7.4% | 74/95 | 47 | 4.3 |
| 120 | threshold_90pct | 0.363 | 12.5% | 57/95 | 17 | 1.6 |
| 120 | xgboost[M+P+E] | 0.569 | 12.5% | 83/95 | 73 | 7.7 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, normal, normal_heavy, resource_leak, suspicious. 12192 windows, 5 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.931 | 0.947 | 97.9% | 0.959 |
| xgboost[M+P] | 0.966 | 0.973 | 98.6% | 0.980 |
| logreg[M+P+E] | 0.948 | 0.958 | 98.6% | 0.964 |
| random_forest[M+P+E] | 0.975 | 0.978 | 93.8% | 0.998 |
| xgboost[M+P+E] | 0.984 | 0.987 | 98.8% | 0.992 |

**Diagnosis per injected fault** (XGBoost [M+P+E], out-of-fold):

| injected fault | expected cause | sessions | windows | diagnosed correctly | most confused with |
|---|---|---|---|---|---|
| (baseline) | normal | 193 | 5727 | 99.4% | app_crash |
| browser_heavy | normal_heavy | 13 | 499 | 99.6% | suspicious |
| browser_miner_sim | suspicious | 13 | 557 | 94.3% | normal_heavy |
| cpu_hog | cpu_runaway | 21 | 835 | 99.9% | suspicious |
| crash_loop | app_crash | 20 | 723 | 99.2% | normal_heavy |
| disk_io | disk_bottleneck | 20 | 800 | 99.9% | normal_heavy |
| heavy_workload | normal_heavy | 20 | 798 | 99.0% | normal |
| memory_leak | memory_leak | 23 | 787 | 97.7% | normal |
| resource_leak | resource_leak | 20 | 764 | 99.6% | normal |
| suspicious_sim | suspicious | 18 | 702 | 92.3% | normal_heavy |

**Confidence-aware diagnosis (split conformal, alpha = 0.1, 20 random session splits):**

| method | coverage (target 90%) | avg set size | single-cause rate | empty sets | accuracy when single |
|---|---|---|---|---|---|
| LAC (deployed) | 89.0% ± 1.8% | 0.89 | 89.1% | 10.9% | 0.999 |
| APS | 100.0% ± 0.0% | 3.92 | 19.2% | 0.0% | 1.000 |

Deployed method: LAC. When the set holds more than one cause, or none (no cause passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis is reported as *uncertain* together with the candidate causes (top two if the set is empty). APS is shown for comparison: with this very confident model its sets grow to almost all classes, which would make nearly every diagnosis uncertain.

**Calibration:** top-label ECE 0.003 (mean confidence 0.984 vs accuracy 0.987).

**Explanation faithfulness (deletion test, 785 held-out fault windows):** mean drop in the predicted-class probability when the top-k SHAP features are reset to normal-state values, versus k random features.

| k | 1 | 3 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| top-k SHAP | 0.254 | 0.764 | 0.896 | 0.955 | 0.966 |
| random k | 0.001 | 0.005 | 0.009 | 0.011 | 0.038 |

![deletion](figures/rca_deletion_test.png)

![confusion](figures/rca_confusion_xgb.png)

![reliability](figures/rca_reliability_xgb.png)

## Top early-warning features (SHAP)

1. `p__n_busy__std` (0.481)
2. `m__cpu_pct__last` (0.266)
3. `m__disk_busy_pct__mean` (0.238)
4. `p__max_cpu_mean` (0.2099)
5. `m__commit_pct__std` (0.1941)
6. `m__mem_pct__z` (0.1898)
7. `p__top_private_ram_pct__mean` (0.1879)
8. `m__disk_write_bps__max` (0.1735)
9. `m__cpu_pct__dev` (0.169)
10. `p__n_threads__dev` (0.1662)

## Top root-cause features (SHAP)

1. `m__cpu_pct__last` (0.632)
2. `p__n_handles__dev` (0.4352)
3. `e__error` (0.35)
4. `m__cpu_pct__mean` (0.3041)
5. `m__cpu_pct__min` (0.2686)
6. `e__crash` (0.2131)
7. `m__disk_write_bps__mean` (0.2009)
8. `m__disk_queue_len__last` (0.1913)
9. `p__total_private_ram_pct__dev` (0.1643)
10. `m__cpu_pct__max` (0.1291)
