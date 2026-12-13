# Temporal deep models vs. feature-based baselines

Generated 2026-12-13 10:21 on cuda, 25 epochs. Same samples, labels and session-grouped folds as `baselines.md`.

## Early warning (horizon 60 s)

| model [signals] | PR-AUC | ROC-AUC | F1 | onsets warned | median lead (s) | false alarms/h | train s |
|---|---|---|---|---|---|---|---|
| lstm[M] | 0.407 | 0.820 | 0.500 | 36/48 | 44 | 6.1 | 39.5 |
| tcn[M] | 0.483 | 0.801 | 0.530 | 38/48 | 49 | 6.0 | 67.9 |
| lstm[M+P] | 0.492 | 0.869 | 0.539 | 33/48 | 50 | 3.0 | 43.2 |
| tcn[M+P] | 0.511 | 0.780 | 0.573 | 35/48 | 54 | 4.8 | 79.9 |
| lstm[M+P+E] | 0.524 | 0.880 | 0.533 | 33/48 | 48 | 4.2 | 40.7 |
| tcn[M+P+E] | 0.513 | 0.813 | 0.558 | 35/48 | 49 | 6.1 | 79.9 |
| threshold_90pct (baseline) | 0.369 | 0.798 | 0.353 | 27/48 | 20 | 2.0 | - |
| xgboost[M+P+E] (baseline) | 0.580 | 0.902 | 0.509 | 29/48 | 44 | 2.3 | 10.3 |

**Deployed alarm rule** (2 consecutive high-risk windows, threshold tuned for <= 2 false alarms/h):

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| lstm[M+P+E] @ 0.45 (budget not reachable) | 32/48 | 44 | 3.4 | 3.1% |
| tcn[M+P+E] @ 0.40 (budget not reachable) | 33/48 | 44 | 3.5 | 2.5% |
| logreg[M+P+E] @ 0.70 (budget not reachable) (baseline) | 41/48 | 49 | 5.2 | 5.4% |
| xgboost[M+P+E] @ 0.55 (baseline) | 27/48 | 39 | 1.9 | 1.3% |
| threshold_90pct @ 0.90 (baseline) | 22/48 | 18 | 1.2 | 2.2% |
| hybrid (headroom + memory trend) (baseline) | 23/48 | 23 | 1.2 | 0.8% |

## Root cause

| model [signals] | macro-F1 | accuracy |
|---|---|---|
| lstm[M] | 0.852 | 0.892 |
| tcn[M] | 0.831 | 0.877 |
| lstm[M+P] | 0.965 | 0.968 |
| tcn[M+P] | 0.964 | 0.966 |
| lstm[M+P+E] | 0.991 | 0.993 |
| tcn[M+P+E] | 0.983 | 0.987 |
| xgboost[M+P+E] (baseline) | 0.988 | 0.991 |
