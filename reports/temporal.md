# Temporal deep models vs. feature-based baselines

Generated 2026-12-13 13:05 on cuda, 25 epochs. Same samples, labels and session-grouped folds as `baselines.md`.

## Early warning (horizon 60 s)

| model [signals] | PR-AUC | ROC-AUC | F1 | onsets warned | median lead (s) | false alarms/h | train s |
|---|---|---|---|---|---|---|---|
| lstm[M] | 0.428 | 0.845 | 0.426 | 30/51 | 48 | 7.8 | 64.0 |
| tcn[M] | 0.455 | 0.797 | 0.482 | 35/51 | 51 | 8.5 | 112.3 |
| lstm[M+P] | 0.385 | 0.838 | 0.490 | 36/51 | 42 | 4.8 | 61.4 |
| tcn[M+P] | 0.452 | 0.800 | 0.487 | 36/51 | 43 | 6.8 | 109.3 |
| lstm[M+P+E] | 0.438 | 0.871 | 0.497 | 36/51 | 44 | 5.1 | 57.7 |
| tcn[M+P+E] | 0.446 | 0.824 | 0.495 | 38/51 | 49 | 7.5 | 86.0 |
| threshold_90pct (baseline) | 0.370 | 0.799 | 0.324 | 27/51 | 20 | 1.8 | - |
| xgboost[M+P+E] (baseline) | 0.602 | 0.895 | 0.549 | 37/51 | 43 | 4.9 | 12.4 |

**Deployed alarm rule** (2 consecutive high-risk windows, threshold tuned for <= 2 false alarms/h):

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| lstm[M+P+E] @ 0.45 (budget not reachable) | 34/51 | 40 | 3.5 | 4.1% |
| tcn[M+P+E] @ 0.75 (budget not reachable) | 35/51 | 38 | 4.3 | 4.4% |
| logreg[M+P+E] @ 0.99 (baseline) | 31/51 | 27 | 1.8 | 1.5% |
| xgboost[M+P+E] @ 0.65 (baseline) | 29/51 | 35 | 2.0 | 1.2% |
| threshold_90pct @ 0.90 (baseline) | 22/51 | 18 | 1.1 | 2.0% |
| hybrid (headroom + memory trend) (baseline) | 23/51 | 23 | 1.1 | 0.8% |

## Root cause

| model [signals] | macro-F1 | accuracy |
|---|---|---|
| lstm[M] | 0.853 | 0.890 |
| tcn[M] | 0.854 | 0.888 |
| lstm[M+P] | 0.966 | 0.971 |
| tcn[M+P] | 0.963 | 0.968 |
| lstm[M+P+E] | 0.988 | 0.991 |
| tcn[M+P+E] | 0.987 | 0.989 |
| xgboost[M+P+E] (baseline) | 0.988 | 0.990 |
