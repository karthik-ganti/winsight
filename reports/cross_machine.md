# Cross-machine generalisation

Generated 2026-12-22 03:56. Split unit: **machine**. Machines: karthik (69 sessions), laptop2 (24 sessions), vm-2022 (20 sessions), vm-busy (20 sessions), vm-c7i (20 sessions), vm-m7i (20 sessions), vm-net1 (30 sessions), vm-net2 (30 sessions), vm-smallpf (20 sessions).

## Root cause (XGBoost, macro-F1)

| held-out | features | within-machine CV | trained on other machines | accuracy (transfer) |
|---|---|---|---|---|
| karthik | with machine levels | 0.974 | 0.608 | 0.574 |
| karthik | relative | 0.971 | 0.786 | 0.620 |
| karthik | normalised | 0.974 | 0.770 | 0.856 |
| laptop2 | with machine levels | 0.949 | 0.980 | 0.984 |
| laptop2 | relative | 0.937 | 0.856 | 0.927 |
| laptop2 | normalised | 0.940 | 0.956 | 0.971 |
| vm-2022 | with machine levels | 0.967 | 0.983 | 0.984 |
| vm-2022 | relative | 0.944 | 0.984 | 0.984 |
| vm-2022 | normalised | 0.889 | 0.954 | 0.962 |
| vm-busy | with machine levels | 0.798 | 0.976 | 0.981 |
| vm-busy | relative | 0.817 | 0.959 | 0.962 |
| vm-busy | normalised | 0.764 | 0.978 | 0.983 |
| vm-c7i | with machine levels | 0.838 | 1.000 | 1.000 |
| vm-c7i | relative | 0.910 | 0.999 | 0.999 |
| vm-c7i | normalised | 0.837 | 1.000 | 1.000 |
| vm-m7i | with machine levels | 0.863 | 0.987 | 0.990 |
| vm-m7i | relative | 0.877 | 0.986 | 0.988 |
| vm-m7i | normalised | 0.822 | 0.989 | 0.991 |
| vm-net1 | with machine levels | 0.927 | 0.984 | 0.986 |
| vm-net1 | relative | 0.912 | 0.971 | 0.975 |
| vm-net1 | normalised | 0.928 | 0.985 | 0.988 |
| vm-net2 | with machine levels | 0.968 | 0.920 | 0.961 |
| vm-net2 | relative | 0.937 | 0.683 | 0.745 |
| vm-net2 | normalised | 0.968 | 0.904 | 0.956 |
| vm-smallpf | with machine levels | 0.948 | 0.989 | 0.988 |
| vm-smallpf | relative | 0.966 | 0.988 | 0.987 |
| vm-smallpf | normalised | 0.946 | 0.988 | 0.987 |

Per-class F1 when transferring (normalised features, as deployed):

* karthik: app_crash 1.00, cpu_runaway 0.83, disk_bottleneck 0.98, memory_leak 0.96, normal 0.93, normal_heavy 0.49, resource_leak 0.95, suspicious 0.01
* laptop2: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 0.99, memory_leak 1.00, normal 0.99, normal_heavy 0.85, resource_leak 1.00, suspicious 0.82
* vm-2022: app_crash 0.94, cpu_runaway 1.00, disk_bottleneck 1.00, memory_leak 1.00, normal 0.99, normal_heavy 0.80, resource_leak 1.00, suspicious 0.90
* vm-busy: app_crash 0.98, cpu_runaway 0.99, disk_bottleneck 0.96, memory_leak 0.93, normal 0.99, normal_heavy 0.99, resource_leak 1.00, suspicious 0.97
* vm-c7i: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 1.00, memory_leak 1.00, normal 1.00, normal_heavy 1.00, resource_leak 1.00, suspicious 1.00
* vm-m7i: app_crash 0.98, cpu_runaway 1.00, disk_bottleneck 0.96, memory_leak 1.00, normal 0.99, normal_heavy 0.99, resource_leak 1.00, suspicious 0.99
* vm-net1: disk_bottleneck 1.00, network_scan 1.00, normal 1.00, normal_heavy 0.97, suspicious 1.00, suspicious_upload 0.95
* vm-net2: disk_bottleneck 1.00, network_scan 1.00, normal 0.95, normal_heavy 1.00, suspicious 0.48, suspicious_upload 0.99
* vm-smallpf: app_crash 1.00, cpu_runaway 1.00, disk_bottleneck 1.00, memory_leak 1.00, normal 0.99, normal_heavy 0.96, resource_leak 0.97, suspicious 0.97

## Early warning (H = 60 s, alarm held 2 windows, threshold chosen on the training machines)

| held-out | features | PR-AUC | onsets warned | median lead (s) | false alarms/h | time in alarm | static rule: warned / FA/h |
|---|---|---|---|---|---|---|---|
| karthik | with machine levels | 0.458 | 3/43 | 10 | 0.0 | 0.0% | 17/43 / 1.4 |
| karthik | relative | 0.408 | 13/43 | 38 | 0.8 | 0.4% | 17/43 / 1.4 |
| karthik | normalised | 0.467 | 8/43 | 17 | 0.6 | 0.2% | 17/43 / 1.4 |
| karthik | **hybrid (no training)** | - | 19/43 | 23 | 1.8 | 1.3% | |
| laptop2 | with machine levels | 0.530 | 6/8 | 44 | 0.8 | 0.3% | 5/8 / 0.6 |
| laptop2 | relative | 0.589 | 6/8 | 42 | 0.4 | 0.1% | 5/8 / 0.6 |
| laptop2 | normalised | 0.565 | 6/8 | 44 | 0.4 | 0.2% | 5/8 / 0.6 |
| laptop2 | **hybrid (no training)** | - | 4/8 | 16 | 0.0 | 0.0% | |
| vm-2022 | with machine levels | 0.642 | 5/5 | 10 | 1.9 | 0.9% | 3/5 / 1.5 |
| vm-2022 | relative | 0.657 | 5/5 | 45 | 1.9 | 1.9% | 3/5 / 1.5 |
| vm-2022 | normalised | 0.622 | 5/5 | 10 | 1.5 | 1.2% | 3/5 / 1.5 |
| vm-2022 | **hybrid (no training)** | - | 3/5 | 27 | 1.1 | 0.7% | |
| vm-busy | with machine levels | 0.651 | 6/8 | 38 | 2.1 | 1.3% | 4/8 / 1.7 |
| vm-busy | relative | 0.636 | 5/8 | 41 | 2.1 | 1.4% | 4/8 / 1.7 |
| vm-busy | normalised | 0.641 | 5/8 | 36 | 1.7 | 1.2% | 4/8 / 1.7 |
| vm-busy | **hybrid (no training)** | - | 5/8 | 17 | 3.0 | 2.8% | |
| vm-c7i | with machine levels | 0.601 | 9/10 | 21 | 3.0 | 2.7% | 8/10 / 1.9 |
| vm-c7i | relative | 0.605 | 9/10 | 21 | 3.8 | 2.4% | 8/10 / 1.9 |
| vm-c7i | normalised | 0.617 | 9/10 | 21 | 2.6 | 2.5% | 8/10 / 1.9 |
| vm-c7i | **hybrid (no training)** | - | 8/10 | 20 | 0.8 | 0.2% | |
| vm-m7i | with machine levels | 0.649 | 5/11 | 54 | 1.6 | 1.6% | 5/11 / 1.6 |
| vm-m7i | relative | 0.595 | 4/11 | 42 | 2.0 | 0.8% | 5/11 / 1.6 |
| vm-m7i | normalised | 0.657 | 5/11 | 54 | 2.0 | 1.8% | 5/11 / 1.6 |
| vm-m7i | **hybrid (no training)** | - | 4/11 | 32 | 1.2 | 0.9% | |
| vm-net1 | with machine levels | 0.486 | 7/8 | 7 | 1.0 | 0.6% | 4/8 / 0.5 |
| vm-net1 | relative | 0.435 | 7/8 | 13 | 0.8 | 0.6% | 4/8 / 0.5 |
| vm-net1 | normalised | 0.476 | 6/8 | 20 | 1.0 | 0.9% | 4/8 / 0.5 |
| vm-net1 | **hybrid (no training)** | - | 5/8 | 12 | 0.5 | 0.2% | |
| vm-net2 | with machine levels | 0.617 | 3/5 | 11 | 0.2 | 0.3% | 3/5 / 0.5 |
| vm-net2 | relative | 0.521 | 4/5 | 19 | 1.5 | 1.1% | 3/5 / 0.5 |
| vm-net2 | normalised | 0.632 | 4/5 | 12 | 0.7 | 0.5% | 3/5 / 0.5 |
| vm-net2 | **hybrid (no training)** | - | 3/5 | 27 | 0.7 | 0.7% | |
| vm-smallpf | with machine levels | 0.688 | 6/10 | 26 | 1.3 | 1.1% | 5/10 / 1.8 |
| vm-smallpf | relative | 0.658 | 3/10 | 36 | 0.0 | 0.0% | 5/10 / 1.8 |
| vm-smallpf | normalised | 0.697 | 6/10 | 26 | 1.8 | 1.0% | 5/10 / 1.8 |
| vm-smallpf | **hybrid (no training)** | - | 5/10 | 2 | 0.9 | 0.2% | |
