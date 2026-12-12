# Temporal deep models vs. feature-based baselines

Generated 2026-12-12 10:58 on cuda, 25 epochs. Same samples, labels and session-grouped folds as `baselines.md`.

## Early warning (horizon 60 s)

| model [signals] | PR-AUC | ROC-AUC | F1 | onsets warned | median lead (s) | false alarms/h | train s |
|---|---|---|---|---|---|---|---|
| lstm[M] | 0.412 | 0.858 | 0.487 | 27/40 | 48 | 6.9 | 21.3 |
| tcn[M] | 0.451 | 0.790 | 0.503 | 29/40 | 47 | 8.7 | 53.9 |
| lstm[M+P] | 0.425 | 0.867 | 0.537 | 29/40 | 48 | 6.0 | 29.1 |
| tcn[M+P] | 0.439 | 0.762 | 0.537 | 28/40 | 52 | 5.5 | 43.1 |
| lstm[M+P+E] | 0.491 | 0.869 | 0.565 | 29/40 | 51 | 7.1 | 21.3 |
| tcn[M+P+E] | 0.474 | 0.780 | 0.539 | 27/40 | 56 | 7.4 | 38.8 |
| threshold_90pct (baseline) | 0.406 | 0.752 | 0.377 | 21/40 | 21 | 3.1 | - |
| xgboost[M+P+E] (baseline) | 0.456 | 0.853 | 0.415 | 25/40 | 48 | 6.1 | 9.3 |

**Deployed alarm rule** (2 consecutive high-risk windows, threshold tuned for <= 2 false alarms/h):

| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |
|---|---|---|---|---|
| lstm[M+P+E] @ 0.50 (budget not reachable) | 27/40 | 46 | 5.0 | 4.5% |
| tcn[M+P+E] @ 0.30 (budget not reachable) | 27/40 | 49 | 4.5 | 4.3% |
| logreg[M+P+E] @ 0.40 (budget not reachable) (baseline) | 32/40 | 50 | 9.8 | 7.5% |
| xgboost[M+P+E] @ 0.80 (baseline) | 11/40 | 32 | 1.6 | 0.9% |
| threshold_90pct @ 0.90 (baseline) | 17/40 | 21 | 1.6 | 1.8% |

## Root cause

| model [signals] | macro-F1 | accuracy |
|---|---|---|
| lstm[M] | 0.835 | 0.869 |
| tcn[M] | 0.853 | 0.880 |
| lstm[M+P] | 0.961 | 0.964 |
| tcn[M+P] | 0.944 | 0.946 |
| lstm[M+P+E] | 0.986 | 0.988 |
| tcn[M+P+E] | 0.972 | 0.977 |
| xgboost[M+P+E] (baseline) | 0.980 | 0.985 |
