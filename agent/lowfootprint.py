"""Keep the agent's memory small: one thread for the numeric libraries.

NumPy's OpenBLAS (and OpenMP in XGBoost) start one worker per CPU thread and reserve a buffer
for each. On a 16-thread laptop that is about 1 GB of committed memory (private bytes) the agent
never uses: it scores one small window every 5 seconds. Committed memory is exactly what runs
out in a memory-exhaustion incident, so the monitor must not add to it.

Call before numpy, pandas, scikit-learn or xgboost are imported (entry points only; model
training keeps all threads).
"""
import os

VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")


def limit_math_threads(n: int = 1) -> None:
    for v in VARS:
        os.environ.setdefault(v, str(n))
