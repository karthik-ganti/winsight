# Cross-machine generalisation

Generated 2026-12-13 13:00. Split unit: **machine**. Machines: karthik (69 sessions), laptop2 (24 sessions).

## Root cause (XGBoost, macro-F1)

| held-out | features | within-machine CV | trained on other machines | accuracy (transfer) |
|---|---|---|---|---|
| karthik | with machine levels | 0.974 | 0.508 | 0.327 |
| karthik | relative | 0.971 | 0.641 | 0.744 |
| karthik | normalised | 0.975 | 0.678 | 0.810 |
| laptop2 | with machine levels | 0.948 | 0.749 | 0.850 |
| laptop2 | relative | 0.939 | 0.669 | 0.832 |
| laptop2 | normalised | 0.953 | 0.748 | 0.851 |

Per-class F1 when transferring (normalised features, as deployed):

* karthik: app_crash 1.00, cpu_runaway 0.90, disk_bottleneck 1.00, memory_leak 0.69, normal 0.89, normal_heavy 0.00, resource_leak 0.94, suspicious 0.00
* laptop2: app_crash 1.00, cpu_runaway 0.81, disk_bottleneck 0.23, memory_leak 0.72, normal 0.96, normal_heavy 0.58, resource_leak 1.00, suspicious 0.68

## Early warning (H = 60 s, alarm held 2 windows, threshold chosen on the training machines)

| held-out | features | PR-AUC | onsets warned | median lead (s) | false alarms/h | time in alarm | static rule: warned / FA/h |
|---|---|---|---|---|---|---|---|
| karthik | with machine levels | 0.404 | 8/43 | 42 | 0.4 | 0.3% | 17/43 / 1.4 |
| karthik | relative | 0.346 | 9/43 | 49 | 1.2 | 0.6% | 17/43 / 1.4 |
| karthik | normalised | 0.403 | 2/43 | 44 | 0.0 | 0.0% | 17/43 / 1.4 |
| karthik | **hybrid (no training)** | - | 19/43 | 23 | 1.8 | 1.3% | |
| laptop2 | with machine levels | 0.376 | 2/8 | 22 | 0.0 | 0.0% | 5/8 / 0.6 |
| laptop2 | relative | 0.479 | 3/8 | 25 | 0.0 | 0.0% | 5/8 / 0.6 |
| laptop2 | normalised | 0.370 | 0/8 | - | 0.0 | 0.0% | 5/8 / 0.6 |
| laptop2 | **hybrid (no training)** | - | 4/8 | 16 | 0.0 | 0.0% | |
