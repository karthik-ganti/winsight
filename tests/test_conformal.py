"""Conformal prediction sets used for the 'uncertain' diagnosis."""
import numpy as np

from ml import conformal as cp


def _calibrated(n, k=4, seed=0):
    """Synthetic classifier whose probabilities are calibrated by construction."""
    rng = np.random.default_rng(seed)
    p = rng.dirichlet(np.ones(k) * 0.7, size=n)
    y = np.array([rng.choice(k, p=row) for row in p])
    return p, y


def test_coverage_close_to_target():
    p, y = _calibrated(6000)
    for method in ("lac", "aps"):
        q = cp.calibrate(cp.scores(p[:3000], y[:3000], method), alpha=0.1)
        s = cp.sets(p[3000:], q, method)
        cov = s[np.arange(3000), y[3000:]].mean()
        assert 0.87 <= cov <= 0.94, (method, cov)


def test_aps_never_empty_lac_can_be():
    p = np.array([[0.90, 0.06, 0.04], [0.99, 0.005, 0.005]])
    assert (cp.sets(p, 0.5, "aps").sum(1) >= 1).all()
    assert cp.sets(p, 0.02, "lac").sum(1).tolist() == [0, 1]


def test_aps_set_grows_with_ambiguity():
    p = np.array([[0.98, 0.01, 0.01], [0.40, 0.35, 0.25]])
    assert cp.sets(p, 0.9, "aps").sum(1).tolist() == [1, 3]
