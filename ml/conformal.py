"""Split-conformal prediction sets for the root-cause diagnosis (shared by trainer and agent).

Two non-conformity scores:

* LAC  ("least ambiguous"): score = 1 - p(true class); set = {c : p(c) >= 1 - qhat}.
  Smallest sets on average, but can be EMPTY when the model is very confident
  (qhat close to 0) and a window gets a slightly lower top probability.
* APS  ("adaptive prediction sets"): score = total probability of the classes ranked
  at or above the true class; set = top-ranked classes whose cumulative probability
  stays within qhat (always at least the top class). Never empty, and sets grow where
  the model is unsure.

The system reports a diagnosis as *certain* only when the set holds exactly one cause.
"""
import numpy as np


def scores(p: np.ndarray, y: np.ndarray, method: str = "aps") -> np.ndarray:
    p_true = p[np.arange(len(y)), y]
    if method == "lac":
        return 1 - p_true
    # APS: mass of all classes at least as probable as the true one (ties count fully)
    return (p * (p >= p_true[:, None])).sum(1)


def calibrate(s: np.ndarray, alpha: float) -> float:
    n = len(s)
    level = min(1.0, np.ceil((n + 1) * (1 - alpha)) / n)
    return float(np.quantile(s, level, method="higher"))


def sets(p: np.ndarray, qhat: float, method: str = "aps") -> np.ndarray:
    """Boolean (n, classes) membership matrix."""
    p = np.atleast_2d(p)
    if method == "lac":
        return p >= 1 - qhat
    order = np.argsort(-p, axis=1)
    sorted_p = np.take_along_axis(p, order, axis=1)
    # Class kept iff its APS score (mass ranked at or above it) <= qhat, which matches
    # scores() exactly, so coverage is 1 - alpha; the top class is always kept (never empty).
    keep_sorted = np.cumsum(sorted_p, axis=1) <= qhat
    keep_sorted[:, 0] = True
    out = np.zeros_like(p, dtype=bool)
    np.put_along_axis(out, order, keep_sorted, axis=1)
    return out
