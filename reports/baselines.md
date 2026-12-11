# Baseline results

Generated 2026-12-11 20:15. Out-of-fold, folds grouped by session.

Dataset: 1934 windows, 24 sessions, machines: ['karthik']

## Early warning (horizon 60 s)

1587 non-degraded windows, 10.5% positive, 13 degradation onsets, 5 folds.

| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |
|---|---|---|---|---|---|---|---|---|
| threshold_90pct | 0.370 | 0.838 | 0.351 | 0.434 | 0.295 | 10/13 | 26 | 13.7 |
| xgboost[M] | 0.534 | 0.862 | 0.481 | 0.640 | 0.386 | 8/13 | 44 | 8.6 |
| xgboost[M+P] | 0.602 | 0.894 | 0.563 | 0.643 | 0.500 | 9/13 | 46 | 6.6 |
| logreg[M+P+E] | 0.429 | 0.848 | 0.463 | 0.376 | 0.602 | 13/13 | 43 | 11.1 |
| random_forest[M+P+E] | 0.630 | 0.905 | 0.409 | 0.898 | 0.265 | 6/13 | 35 | 1.0 |
| xgboost[M+P+E] | 0.623 | 0.894 | 0.587 | 0.677 | 0.518 | 10/13 | 46 | 4.6 |

## Root-cause classification

Classes: app_crash, cpu_runaway, disk_bottleneck, memory_leak, normal, normal_heavy, resource_leak. 1210 windows, 2 folds.

| model [features] | macro-F1 | accuracy | coverage (conf >= 0.6) | accuracy when confident |
|---|---|---|---|---|
| xgboost[M] | 0.685 | 0.804 | 89.9% | 0.835 |
| xgboost[M+P] | 0.700 | 0.823 | 88.1% | 0.876 |
| logreg[M+P+E] | 0.867 | 0.921 | 98.5% | 0.927 |
| random_forest[M+P+E] | 0.754 | 0.850 | 83.6% | 0.957 |
| xgboost[M+P+E] | 0.783 | 0.867 | 87.9% | 0.908 |

![confusion](figures/rca_confusion_xgb.png)

## Top early-warning features (SHAP)

1. `m__cpu_perf_pct__slope` (0.8018)
2. `p__n_handles__min` (0.5705)
3. `p__n_handles__mean` (0.5343)
4. `m__mem_avail_mb__last` (0.5111)
5. `p__top1_share__std` (0.4197)
6. `m__mem_avail_mb__max` (0.4073)
7. `p__max_private_growth` (0.3791)
8. `p__top1_cpu__max` (0.3277)
9. `m__cpu_perf_pct__mean` (0.3176)
10. `m__disk_sec_per_transfer__std` (0.2782)

## Top root-cause features (SHAP)

1. `m__page_faults_ps__mean` (0.3224)
2. `e__error` (0.2468)
3. `m__cpu_perf_pct__min` (0.2269)
4. `m__mem_pct__last` (0.1889)
5. `p__top1_share__last` (0.1793)
6. `m__cpu_perf_pct__last` (0.1724)
7. `m__commit_pct__last` (0.1512)
8. `p__n_busy__last` (0.1415)
9. `e__crash` (0.1309)
10. `p__n_handles__last` (0.1265)
