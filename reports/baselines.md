# Baseline results

Generated 2026-12-12 11:40. Out-of-fold, folds grouped by session.

Dataset: 5805 windows, 60 sessions, machines: ['karthik']

## Early warning (horizon 60 s)

4974 non-degraded windows, 10.3% positive, 40 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.406 | 0.752 | 0.377 | 0.574 | 0.281 | 21/40 | 21 | 3.1 |
| xgboost[M] | 0.485 | 0.858 | 0.433 | 0.528 | 0.367 | 27/40 | 44 | 7.3 |
| xgboost[M+P] | 0.475 | 0.860 | 0.418 | 0.524 | 0.348 | 26/40 | 42 | 5.6 |
| logreg[M+P+E] | 0.527 | 0.836 | 0.541 | 0.464 | 0.648 | 33/40 | 54 | 12.3 |
| random_forest[M+P+E] | 0.523 | 0.895 | 0.435 | 0.638 | 0.330 | 21/40 | 41 | 3.4 |
| xgboost[M+P+E] | 0.456 | 0.853 | 0.415 | 0.519 | 0.346 | 25/40 | 48 | 6.1 |

**Onsets warned by root cause** (warned/total, median lead in s):

| cause | threshold_90pct | logreg[M+P+E] | xgboost[M+P+E] |
|---|---|---|---|
| None | 1/5 (21) | 0/5 (-) | 1/5 (57) |
| cpu_runaway | 6/8 (12) | 7/8 (33) | 4/8 (22) |
| disk_bottleneck | 9/9 (38) | 9/9 (54) | 9/9 (48) |
| memory_leak | 5/7 (26) | 7/7 (56) | 5/7 (42) |
| normal_heavy | 0/8 (-) | 7/8 (56) | 5/8 (56) |
| suspicious | 0/3 (-) | 3/3 (32) | 1/3 (27) |

**Deployed alarm rule** (as in the live agent): alarm only after 2 consecutive high-risk windows; model thresholds tuned to warn as many onsets as possible within 2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm | precision | recall |
|---|---|---|---|---|---|---|
| logreg[M+P+E] @ 0.40 (budget not reachable) | 32/40 | 50 | 9.8 | 7.5% | 0.471 | 0.580 |
| xgboost[M+P+E] @ 0.80 | 11/40 | 32 | 1.6 | 0.9% | 0.647 | 0.150 |
| threshold_90pct @ 0.90 | 17/40 | 21 | 1.6 | 1.8% | 0.554 | 0.199 |
| hybrid (headroom + memory trend) | 19/40 | 23 | 2.1 | 1.5% | 0.668 | 0.260 |

![tradeoff](figures/ew_tradeoff_h60.png)

### Hybrid early warning (explainable detectors, no training)

Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm rule and metrics as above. See `ml/hybrid.py`.

| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| CPU headroom only | 5/40 | 8 | 0.5 | 0.1% |
| disk headroom only | 7/40 | 23 | 1.1 | 0.3% |
| memory trend only | 7/40 | 41 | 0.5 | 1.1% |
| first design: queue/latency saturation + memory trend | 13/40 | 27 | 0.6 | 1.1% |
| hybrid: headroom + memory trend | 19/40 | 23 | 2.1 | 1.5% |

Per cause (warned/total, median lead s):

| cause | hybrid | static 90% rule |
|---|---|---|
| None | 1/5 (16) | 1/5 (16) |
| cpu_runaway | 5/8 (8) | 5/8 (8) |
| disk_bottleneck | 6/9 (34) | 6/9 (35) |
| memory_leak | 7/7 (41) | 5/7 (21) |
| normal_heavy | 0/8 (-) | 0/8 (-) |
| suspicious | 0/3 (-) | 0/3 (-) |

Sensitivity to the fixed parameters (one change at a time):

| change | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|
| (defaults) | 19/40 | 23 | 2.1 |
| busy >= 85% | 20/40 | 29 | 2.4 |
| busy >= 95% | 14/40 | 41 | 1.9 |
| trend window 60 s | 19/40 | 37 | 2.4 |
| trend window 120 s | 19/40 | 21 | 2.1 |
| trend R² >= 0.7 | 19/40 | 27 | 2.3 |
| trend R² >= 0.9 | 19/40 | 22 | 2.1 |
| sustain 4 of 8 s | 20/40 | 34 | 2.4 |
| sustain 7 of 8 s | 15/40 | 27 | 1.5 |

Calibration of XGBoost [M+P+E] risk scores: Brier 0.080, ECE 0.064.

### Prediction horizon sweep

| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|
| 30 | threshold_90pct | 0.370 | 5.8% | 21/40 | 20 | 4.3 |
| 30 | xgboost[M+P+E] | 0.449 | 5.8% | 18/40 | 24 | 1.8 |
| 60 | threshold_90pct | 0.406 | 10.3% | 21/40 | 21 | 3.1 |
| 60 | xgboost[M+P+E] | 0.456 | 10.3% | 25/40 | 48 | 6.1 |
| 120 | threshold_90pct | 0.417 | 18.3% | 21/40 | 26 | 2.7 |
| 120 | xgboost[M+P+E] | 0.553 | 18.3% | 31/40 | 90 | 8.1 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, normal, normal_heavy, resource_leak, suspicious. 3642 windows, 5 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.910 | 0.935 | 96.1% | 0.951 |
| xgboost[M+P] | 0.969 | 0.976 | 97.8% | 0.985 |
| logreg[M+P+E] | 0.953 | 0.966 | 99.0% | 0.972 |
| random_forest[M+P+E] | 0.980 | 0.988 | 96.3% | 0.999 |
| xgboost[M+P+E] | 0.980 | 0.985 | 98.5% | 0.991 |

**Confidence-aware diagnosis (split conformal, alpha = 0.1, 20 random session splits):**

| method | coverage (target 90%) | avg set size | single-cause rate | empty sets | accuracy when single |
|---|---|---|---|---|---|
| LAC (deployed) | 90.4% ± 4.2% | 0.90 | 90.5% | 9.5% | 0.999 |
| APS | 100.0% ± 0.0% | 4.98 | 16.3% | 0.0% | 1.000 |

Deployed method: LAC. When the set holds more than one cause, or none (no cause passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis is reported as *uncertain* together with the candidate causes (top two if the set is empty). APS is shown for comparison: with this very confident model its sets grow to almost all classes, which would make nearly every diagnosis uncertain.

**Calibration:** top-label ECE 0.009 (mean confidence 0.977 vs accuracy 0.985).

**Explanation faithfulness (deletion test, 775 held-out fault windows):** mean drop in the predicted-class probability when the top-k SHAP features are reset to normal-state values, versus k random features.

| k | 1 | 3 | 5 | 10 | 20 |
|---|---|---|---|---|---|
| top-k SHAP | 0.293 | 0.769 | 0.884 | 0.928 | 0.939 |
| random k | 0.003 | 0.003 | 0.006 | 0.012 | 0.037 |

![deletion](figures/rca_deletion_test.png)

![confusion](figures/rca_confusion_xgb.png)

![reliability](figures/rca_reliability_xgb.png)

## Top early-warning features (SHAP)

1. `m__cpu_perf_pct__last` (0.7756)
2. `p__top_io_bps__std` (0.2614)
3. `m__cpu_pct__slope` (0.2307)
4. `p__n_handles__min` (0.2287)
5. `p__top1_cpu__min` (0.2217)
6. `e__total` (0.217)
7. `m__disk_sec_per_transfer__std` (0.1851)
8. `p__n_threads__dev` (0.1685)
9. `p__top1_share__z` (0.1667)
10. `m__proc_queue_len__max` (0.1578)

## Top root-cause features (SHAP)

1. `e__error` (0.2867)
2. `p__n_handles__dev` (0.2479)
3. `m__cpu_perf_pct__min` (0.2378)
4. `p__n_busy__last` (0.2298)
5. `m__proc_queue_len__last` (0.1966)
6. `p__top_io_bps__max` (0.161)
7. `p__top_private_mb__last` (0.1523)
8. `p__top1_share__min` (0.144)
9. `m__page_faults_ps__min` (0.1187)
10. `p__n_handles__last` (0.1093)
