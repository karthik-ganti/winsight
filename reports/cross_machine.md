# Cross-machine generalisation

Generated 2026-12-21 07:09. Split unit: **machine**. Machines: karthik (69 sessions), laptop2 (24 sessions), vm-2022 (20 sessions), vm-busy (20 sessions), vm-c7i (20 sessions), vm-m7i (20 sessions), vm-smallpf (20 sessions).

## Root cause (XGBoost, macro-F1)

| held-out | features | within-machine CV | trained on other machines | accuracy (transfer) |
|---|---|---|---|---|
| karthik | with machine levels | 0.974 | 0.497 | 0.297 |
| karthik | relative | 0.971 | 0.747 | 0.513 |
| karthik | normalised | 0.975 | 0.792 | 0.863 |
| laptop2 | with machine levels | 0.948 | 0.967 | 0.972 |
| laptop2 | relative | 0.939 | 0.838 | 0.921 |
| laptop2 | normalised | 0.953 | 0.968 | 0.971 |
| vm-2022 | with machine levels | 0.954 | 0.978 | 0.980 |
| vm-2022 | relative | 0.942 | 0.986 | 0.986 |
| vm-2022 | normalised | 0.893 | 0.977 | 0.980 |
| vm-busy | with machine levels | 0.795 | 0.958 | 0.963 |
| vm-busy | relative | 0.815 | 0.945 | 0.950 |
| vm-busy | normalised | 0.768 | 0.950 | 0.955 |
| vm-c7i | with machine levels | 0.833 | 1.000 | 1.000 |
| vm-c7i | relative | 0.916 | 0.999 | 0.999 |
| vm-c7i | normalised | 0.835 | 1.000 | 1.000 |
| vm-m7i | with machine levels | 0.872 | 0.988 | 0.991 |
| vm-m7i | relative | 0.874 | 0.988 | 0.990 |
| vm-m7i | normalised | 0.840 | 0.995 | 0.996 |
| vm-smallpf | with machine levels | 0.948 | 0.987 | 0.985 |
| vm-smallpf | relative | 0.966 | 0.986 | 0.985 |
| vm-smallpf | normalised | 0.943 | 0.987 | 0.985 |

Per-class F1 when transferring (normalised features, as deployed):

* karthik: app_crash 0.98, cpu_runaway 0.82, disk_bottleneck 1.00, memory_leak 0.95, normal 0.93, normal_heavy 0.52, resource_leak 0.99, suspicious 0.14
* laptop2: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 0.99, memory_leak 1.00, normal 0.97, normal_heavy 0.90, resource_leak 0.98, suspicious 0.90
* vm-2022: app_crash 0.94, cpu_runaway 1.00, disk_bottleneck 1.00, memory_leak 1.00, normal 0.99, normal_heavy 0.93, resource_leak 1.00, suspicious 0.95
* vm-busy: app_crash 0.98, cpu_runaway 0.99, disk_bottleneck 0.97, memory_leak 0.73, normal 0.96, normal_heavy 0.98, resource_leak 1.00, suspicious 0.98
* vm-c7i: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 1.00, memory_leak 1.00, normal 1.00, normal_heavy 1.00, resource_leak 1.00, suspicious 1.00
* vm-m7i: app_crash 0.97, cpu_runaway 1.00, disk_bottleneck 1.00, memory_leak 1.00, normal 1.00, normal_heavy 0.99, resource_leak 1.00, suspicious 1.00
* vm-smallpf: app_crash 1.00, cpu_runaway 0.99, disk_bottleneck 1.00, memory_leak 1.00, normal 0.99, normal_heavy 0.95, resource_leak 0.99, suspicious 0.97

## Early warning (H = 60 s, alarm held 2 windows, threshold chosen on the training machines)

| held-out | features | PR-AUC | onsets warned | median lead (s) | false alarms/h | time in alarm | static rule: warned / FA/h |
|---|---|---|---|---|---|---|---|
| karthik | with machine levels | 0.459 | 8/43 | 49 | 0.8 | 0.3% | 17/43 / 1.4 |
| karthik | relative | 0.427 | 5/43 | 29 | 0.1 | 0.0% | 17/43 / 1.4 |
| karthik | normalised | 0.454 | 6/43 | 32 | 0.1 | 0.1% | 17/43 / 1.4 |
| karthik | **hybrid (no training)** | - | 19/43 | 23 | 1.8 | 1.3% | |
| laptop2 | with machine levels | 0.569 | 6/8 | 44 | 0.6 | 0.3% | 5/8 / 0.6 |
| laptop2 | relative | 0.591 | 2/8 | 50 | 0.2 | 0.0% | 5/8 / 0.6 |
| laptop2 | normalised | 0.556 | 4/8 | 53 | 0.4 | 0.2% | 5/8 / 0.6 |
| laptop2 | **hybrid (no training)** | - | 4/8 | 16 | 0.0 | 0.0% | |
| vm-2022 | with machine levels | 0.693 | 3/5 | 57 | 1.1 | 0.3% | 3/5 / 1.5 |
| vm-2022 | relative | 0.671 | 5/5 | 45 | 1.9 | 1.9% | 3/5 / 1.5 |
| vm-2022 | normalised | 0.648 | 4/5 | 34 | 1.9 | 1.4% | 3/5 / 1.5 |
| vm-2022 | **hybrid (no training)** | - | 3/5 | 27 | 1.1 | 0.7% | |
| vm-busy | with machine levels | 0.589 | 5/8 | 41 | 2.5 | 1.4% | 4/8 / 1.7 |
| vm-busy | relative | 0.633 | 5/8 | 31 | 0.8 | 1.0% | 4/8 / 1.7 |
| vm-busy | normalised | 0.614 | 4/8 | 38 | 1.7 | 1.2% | 4/8 / 1.7 |
| vm-busy | **hybrid (no training)** | - | 5/8 | 17 | 3.0 | 2.8% | |
| vm-c7i | with machine levels | 0.520 | 8/10 | 18 | 2.3 | 2.4% | 8/10 / 1.9 |
| vm-c7i | relative | 0.537 | 7/10 | 38 | 2.3 | 1.9% | 8/10 / 1.9 |
| vm-c7i | normalised | 0.535 | 9/10 | 21 | 2.3 | 2.8% | 8/10 / 1.9 |
| vm-c7i | **hybrid (no training)** | - | 8/10 | 20 | 0.8 | 0.2% | |
| vm-m7i | with machine levels | 0.616 | 2/11 | 48 | 1.2 | 0.5% | 5/11 / 1.6 |
| vm-m7i | relative | 0.571 | 0/11 | - | 0.0 | 0.0% | 5/11 / 1.6 |
| vm-m7i | normalised | 0.635 | 4/11 | 25 | 0.8 | 0.4% | 5/11 / 1.6 |
| vm-m7i | **hybrid (no training)** | - | 4/11 | 32 | 1.2 | 0.9% | |
| vm-smallpf | with machine levels | 0.690 | 5/10 | 43 | 0.9 | 0.3% | 5/10 / 1.8 |
| vm-smallpf | relative | 0.656 | 5/10 | 34 | 0.4 | 0.1% | 5/10 / 1.8 |
| vm-smallpf | normalised | 0.692 | 5/10 | 36 | 0.4 | 0.1% | 5/10 / 1.8 |
| vm-smallpf | **hybrid (no training)** | - | 5/10 | 2 | 0.9 | 0.2% | |
