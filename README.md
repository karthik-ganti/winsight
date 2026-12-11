# WinSight — Explainable Windows Performance Degradation Prediction

Final-year B.Tech project, Aditya College of Engineering & Technology (CSE, Batch-6, 2026-27).

See [docs/DESIGN.md](docs/DESIGN.md) for the design, label definitions and experiment plan.

## Setup

```powershell
pip install -r requirements.txt
```

## Collect data

Terminal 1, start the agent (runs until Ctrl+C):

```powershell
python -m agent
```

Terminal 2, run labeled fault sessions:

```powershell
python -m injector list                                   # available faults
python -m injector run cpu_hog --intensity 0.8            # one session (~8 min)
python -m injector campaign --repeats 3 --seed 1          # randomized batch, unattended
python -m injector mark normal_heavy --duration 900 --note "game"   # label a real activity
python -m injector cleanup                                # remove temp files if a run was killed
```

Outputs:

* `data/raw/<machine_id>/<run_id>.db`: telemetry (SQLite)
* `data/labels/<machine_id>.jsonl`: one ground-truth record per session

## Safety

The fault injectors only use the temp folder, keep at least 150 MB of RAM and 1 GB of commit headroom free,
cap file sizes, and release everything on finish, Ctrl+C or timeout. Expect the
machine to feel slow during sessions, because that is the point. Save your work first.
