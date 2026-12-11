# Temporal deep models vs. feature-based baselines

Generated 2026-12-12 04:32 on cuda, 25 epochs. Same samples, labels and session-grouped folds as `baselines.md`.

## Early warning (horizon 60 s)

| model [signals] | PR-AUC | ROC-AUC | F1 | onsets warned | median lead (s) | false alarms/h | train s |
|---|---|---|---|---|---|---|---|
| lstm[M] | 0.412 | 0.858 | 0.487 | 27/40 | 48 | 6.9 | 26.8 |
| tcn[M] | 0.451 | 0.789 | 0.497 | 29/40 | 39 | 8.7 | 38.6 |
| lstm[M+P] | 0.425 | 0.867 | 0.537 | 29/40 | 48 | 6.0 | 22.0 |
| tcn[M+P] | 0.440 | 0.763 | 0.537 | 28/40 | 50 | 5.5 | 37.1 |
| lstm[M+P+E] | 0.491 | 0.869 | 0.565 | 29/40 | 51 | 7.1 | 23.6 |
| lstm[M+P+E] @ tuned 0.50 | 0.491 | 0.869 | 0.565 | 29/40 | 51 | 7.1 | - |
| tcn[M+P+E] | 0.473 | 0.780 | 0.536 | 27/40 | 54 | 7.4 | 44.1 |
| tcn[M+P+E] @ tuned 0.35 | 0.473 | 0.780 | 0.546 | 27/40 | 56 | 8.6 | - |
| threshold_90pct (baseline) | 0.406 | 0.752 | 0.377 | 21/40 | 21 | 3.1 | - |
| xgboost[M+P+E] (baseline) | 0.456 | 0.853 | 0.415 | 25/40 | 48 | 6.1 | 8.1 |
| xgboost[M+P+E] @ tuned 0.85 (baseline) | 0.456 | 0.853 | 0.292 | 11/40 | 34 | 1.3 | - |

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
