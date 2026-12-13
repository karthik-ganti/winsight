# Cross-machine generalisation

Generated 2026-12-13 10:08. Split unit: **machine**. Machines: karthik (60 sessions), laptop2 (24 sessions).

## Root cause (XGBoost, macro-F1)

| held-out | features | within-machine CV | trained on other machines | accuracy (transfer) |
|---|---|---|---|---|
| karthik | all | 0.980 | 0.518 | 0.378 |
| karthik | relative | 0.981 | 0.688 | 0.832 |
| laptop2 | all | 0.951 | 0.825 | 0.882 |
| laptop2 | relative | 0.937 | 0.682 | 0.841 |

Per-class F1 when transferring (all features):

* karthik: app_crash 0.99, cpu_runaway 0.99, disk_bottleneck 1.00, memory_leak 0.98, normal 0.00, normal_heavy 0.00, resource_leak 0.18, suspicious 0.00
* laptop2: app_crash 1.00, cpu_runaway 0.96, disk_bottleneck 1.00, memory_leak 0.05, normal 0.90, normal_heavy 0.86, resource_leak 1.00, suspicious 0.84

## Early warning (H = 60 s, alarm held 2 windows, threshold chosen on the training machines)

| held-out | features | PR-AUC | onsets warned | median lead (s) | false alarms/h | time in alarm | static rule: warned / FA/h |
|---|---|---|---|---|---|---|---|
| karthik | all | 0.428 | 9/40 | 49 | 0.6 | 0.5% | 17/40 / 1.6 |
| karthik | relative | 0.343 | 20/40 | 50 | 14.5 | 9.2% | 17/40 / 1.6 |
| karthik | **hybrid (no training)** | - | 19/40 | 23 | 2.1 | 1.5% | |
| laptop2 | all | 0.328 | 1/8 | 15 | 0.0 | 0.0% | 5/8 / 0.6 |
| laptop2 | relative | 0.479 | 3/8 | 48 | 0.2 | 0.1% | 5/8 / 0.6 |
| laptop2 | **hybrid (no training)** | - | 4/8 | 16 | 0.0 | 0.0% | |
