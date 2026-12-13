# Baseline results

Generated 2026-12-13 10:12. Out-of-fold, folds grouped by session.

Dataset: 9774 windows, 84 sessions, machines: ['karthik', 'laptop2']

## Early warning (horizon 60 s)

8625 non-degraded windows, 7.4% positive, 48 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.369 | 0.798 | 0.353 | 0.470 | 0.282 | 27/48 | 20 | 2.0 |
| xgboost[M] | 0.582 | 0.893 | 0.509 | 0.632 | 0.426 | 32/48 | 39 | 4.1 |
| xgboost[M+P] | 0.581 | 0.903 | 0.510 | 0.652 | 0.418 | 30/48 | 41 | 2.3 |
| logreg[M+P+E] | 0.370 | 0.851 | 0.524 | 0.409 | 0.729 | 43/48 | 56 | 9.9 |
| random_forest[M+P+E] | 0.609 | 0.923 | 0.504 | 0.790 | 0.370 | 28/48 | 38 | 1.0 |
| xgboost[M+P+E] | 0.580 | 0.902 | 0.509 | 0.644 | 0.421 | 29/48 | 44 | 2.3 |

**Onsets warned by root cause** (warned/total, median lead in s):

| cause | threshold_90pct | logreg[M+P+E] | xgboost[M+P+E] |
|---|---|---|---|
| None | 1/6 (21) | 2/6 (42) | 1/6 (57) |
| cpu_runaway | 9/11 (10) | 11/11 (50) | 8/11 (29) |
| disk_bottleneck | 12/12 (33) | 12/12 (56) | 9/12 (57) |
| memory_leak | 5/7 (26) | 7/7 (56) | 4/7 (34) |
| normal_heavy | 0/8 (-) | 8/8 (56) | 6/8 (50) |
| resource_leak | 0/1 (-) | 1/1 (59) | 0/1 (-) |
| suspicious | 0/3 (-) | 2/3 (49) | 1/3 (32) |

**Deployed alarm rule** (as in the live agent): alarm only after 2 consecutive high-risk windows; model thresholds tuned to warn as many onsets as possible within 2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm | precision | recall |
|---|---|---|---|---|---|---|
| logreg[M+P+E] @ 0.70 (budget not reachable) | 41/48 | 49 | 5.2 | 5.4% | 0.465 | 0.580 |
| xgboost[M+P+E] @ 0.55 | 27/48 | 39 | 1.9 | 1.3% | 0.682 | 0.342 |
| threshold_90pct @ 0.90 | 22/48 | 18 | 1.2 | 2.2% | 0.421 | 0.200 |
| hybrid (headroom + memory trend) | 23/48 | 23 | 1.2 | 0.8% | 0.704 | 0.245 |

![tradeoff](figures/ew_tradeoff_h60.png)

### Hybrid early warning (explainable detectors, no training)

Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm rule and metrics as above. See `ml/hybrid.py`.

| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| CPU headroom only | 6/48 | 8 | 0.3 | 0.1% |
| disk headroom only | 10/48 | 23 | 0.6 | 0.2% |
| memory trend only | 7/48 | 41 | 0.3 | 0.6% |
| first design: queue/latency saturation + memory trend | 13/48 | 27 | 0.4 | 0.6% |
| hybrid: headroom + memory trend | 23/48 | 23 | 1.2 | 0.8% |

Per cause (warned/total, median lead s):

| cause | hybrid | static 90% rule |
|---|---|---|
| None | 1/6 (16) | 1/6 (16) |
| cpu_runaway | 6/11 (8) | 7/11 (8) |
| disk_bottleneck | 9/12 (23) | 9/12 (23) |
| memory_leak | 7/7 (41) | 5/7 (21) |
| normal_heavy | 0/8 (-) | 0/8 (-) |
| resource_leak | 0/1 (-) | 0/1 (-) |
| suspicious | 0/3 (-) | 0/3 (-) |

Sensitivity to the fixed parameters (one change at a time):

| change | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|
| (defaults) | 23/48 | 23 | 1.2 |
| busy >= 85% | 26/48 | 23 | 1.4 |
| busy >= 95% | 17/48 | 27 | 1.1 |
| trend window 60 s | 23/48 | 32 | 1.4 |
| trend window 120 s | 23/48 | 21 | 1.2 |
| trend R² >= 0.7 | 23/48 | 23 | 1.3 |
| trend R² >= 0.9 | 23/48 | 22 | 1.2 |
| sustain 4 of 8 s | 25/48 | 27 | 1.4 |
| sustain 7 of 8 s | 19/48 | 25 | 0.8 |

Calibration of XGBoost [M+P+E] risk scores: Brier 0.048, ECE 0.034.

### Prediction horizon sweep

| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|
| 30 | threshold_90pct | 0.358 | 4.2% | 27/48 | 17 | 2.8 |
| 30 | xgboost[M+P+E] | 0.448 | 4.2% | 23/48 | 23 | 1.7 |
| 60 | threshold_90pct | 0.369 | 7.4% | 27/48 | 20 | 2.0 |
| 60 | xgboost[M+P+E] | 0.580 | 7.4% | 29/48 | 44 | 2.3 |
| 120 | threshold_90pct | 0.367 | 13.1% | 27/48 | 20 | 1.7 |
| 120 | xgboost[M+P+E] | 0.498 | 13.1% | 35/48 | 81 | 5.2 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, normal, normal_heavy, resource_leak, suspicious. 5176 windows, 5 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.919 | 0.941 | 96.9% | 0.957 |
| xgboost[M+P] | 0.977 | 0.983 | 98.3% | 0.991 |
| logreg[M+P+E] | 0.952 | 0.966 | 98.8% | 0.972 |
| random_forest[M+P+E] | 0.987 | 0.991 | 95.9% | 1.000 |
| xgboost[M+P+E] | 0.988 | 0.991 | 98.7% | 0.995 |

**Confidence-aware diagnosis (split conformal, alpha = 0.1, 20 random session splits):**

| method | coverage (target 90%) | avg set size | single-cause rate | empty sets | accuracy when single |
|---|---|---|---|---|---|
| LAC (deployed) | 89.5% ± 3.0% | 0.89 | 89.5% | 10.5% | 1.000 |
| APS | 100.0% ± 0.0% | 4.67 | 16.1% | 0.0% | 1.000 |

Deployed method: LAC. When the set holds more than one cause, or none (no cause passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis is reported as *uncertain* together with the candidate causes (top two if the set is empty). APS is shown for comparison: with this very confident model its sets grow to almost all classes, which would make nearly every diagnosis uncertain.

**Calibration:** top-label ECE 0.008 (mean confidence 0.983 vs accuracy 0.991).

**Explanation faithfulness (deletion test, 767 held-out fault windows):** mean drop in the predicted-class probability when the top-k SHAP features are reset to normal-state values, versus k random features.

| k | 1 | 3 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| top-k SHAP | 0.217 | 0.781 | 0.903 | 0.947 | 0.956 |
| random k | 0.002 | 0.004 | 0.008 | 0.012 | 0.035 |

![deletion](figures/rca_deletion_test.png)

![confusion](figures/rca_confusion_xgb.png)

![reliability](figures/rca_reliability_xgb.png)

## Top early-warning features (SHAP)

1. `p__n_busy__std` (0.3427)
2. `m__cpu_pct__slope` (0.2345)
3. `p__top1_cpu__min` (0.2297)
4. `e__total` (0.1979)
5. `m__cpu_perf_pct__z` (0.1823)
6. `p__n_procs__mean` (0.1567)
7. `p__top_private_mb__min` (0.1506)
8. `m__commit_pct__std` (0.1427)
9. `p__top_io_bps__mean` (0.1375)
10. `m__cpu_pct__dev` (0.1346)

## Top root-cause features (SHAP)

1. `e__error` (0.3074)
2. `m__disk_write_bps__mean` (0.2475)
3. `p__top_private_mb__dev` (0.242)
4. `p__n_handles__mean` (0.2092)
5. `p__n_handles__dev` (0.2054)
6. `p__top1_share__max` (0.2023)
7. `p__n_busy__last` (0.1924)
8. `m__proc_queue_len__last` (0.1691)
9. `m__mem_pct__last` (0.1537)
10. `p__top1_share__last` (0.1402)
