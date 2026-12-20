# Cross-machine generalisation

Generated 2026-12-21 02:59. Split unit: **machine**. Machines: karthik (69 sessions), laptop2 (24 sessions), vm-c7i (20 sessions), vm-m7i (20 sessions).

## Root cause (XGBoost, macro-F1)

| held-out | features | within-machine CV | trained on other machines | accuracy (transfer) |
|---|---|---|---|---|
| karthik | with machine levels | 0.974 | 0.771 | 0.851 |
| karthik | relative | 0.971 | 0.742 | 0.529 |
| karthik | normalised | 0.975 | 0.820 | 0.906 |
| laptop2 | with machine levels | 0.948 | 0.967 | 0.973 |
| laptop2 | relative | 0.939 | 0.837 | 0.927 |
| laptop2 | normalised | 0.953 | 0.970 | 0.975 |
| vm-c7i | with machine levels | 0.833 | 0.967 | 0.973 |
| vm-c7i | relative | 0.916 | 0.945 | 0.951 |
| vm-c7i | normalised | 0.835 | 0.951 | 0.959 |
| vm-m7i | with machine levels | 0.872 | 0.976 | 0.980 |
| vm-m7i | relative | 0.874 | 0.955 | 0.959 |
| vm-m7i | normalised | 0.840 | 0.958 | 0.967 |

Per-class F1 when transferring (normalised features, as deployed):

* karthik: app_crash 0.97, cpu_runaway 0.99, disk_bottleneck 0.98, memory_leak 0.94, normal 0.98, normal_heavy 0.73, resource_leak 0.97, suspicious 0.00
* laptop2: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 0.99, memory_leak 1.00, normal 0.98, normal_heavy 0.90, resource_leak 1.00, suspicious 0.89
* vm-c7i: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 0.79, memory_leak 1.00, normal 0.98, normal_heavy 0.91, resource_leak 1.00, suspicious 0.94
* vm-m7i: app_crash 1.00, cpu_runaway 0.86, disk_bottleneck 0.92, memory_leak 1.00, normal 0.99, normal_heavy 0.91, resource_leak 1.00, suspicious 0.98

## Early warning (H = 60 s, alarm held 2 windows, threshold chosen on the training machines)

| held-out | features | PR-AUC | onsets warned | median lead (s) | false alarms/h | time in alarm | static rule: warned / FA/h |
|---|---|---|---|---|---|---|---|
| karthik | with machine levels | 0.409 | 9/43 | 49 | 1.1 | 0.6% | 17/43 / 1.4 |
| karthik | relative | 0.333 | 8/43 | 52 | 0.7 | 0.3% | 17/43 / 1.4 |
| karthik | normalised | 0.389 | 9/43 | 49 | 0.8 | 0.5% | 17/43 / 1.4 |
| karthik | **hybrid (no training)** | - | 19/43 | 23 | 1.8 | 1.3% | |
| laptop2 | with machine levels | 0.615 | 4/8 | 50 | 0.2 | 0.0% | 5/8 / 0.6 |
| laptop2 | relative | 0.565 | 4/8 | 30 | 0.0 | 0.0% | 5/8 / 0.6 |
| laptop2 | normalised | 0.573 | 3/8 | 58 | 0.2 | 0.0% | 5/8 / 0.6 |
| laptop2 | **hybrid (no training)** | - | 4/8 | 16 | 0.0 | 0.0% | |
| vm-c7i | with machine levels | 0.518 | 5/10 | 57 | 3.4 | 2.7% | 8/10 / 1.9 |
| vm-c7i | relative | 0.481 | 6/10 | 36 | 1.9 | 1.7% | 8/10 / 1.9 |
| vm-c7i | normalised | 0.466 | 6/10 | 36 | 1.5 | 3.0% | 8/10 / 1.9 |
| vm-c7i | **hybrid (no training)** | - | 8/10 | 20 | 0.8 | 0.2% | |
| vm-m7i | with machine levels | 0.506 | 2/11 | 51 | 1.2 | 0.6% | 5/11 / 1.6 |
| vm-m7i | relative | 0.454 | 2/11 | 56 | 0.4 | 0.3% | 5/11 / 1.6 |
| vm-m7i | normalised | 0.510 | 2/11 | 51 | 0.8 | 0.6% | 5/11 / 1.6 |
| vm-m7i | **hybrid (no training)** | - | 4/11 | 32 | 1.2 | 0.9% | |
