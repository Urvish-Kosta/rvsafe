#!/usr/bin/env python3
"""Unit tests for the fault classifier and metric formulas (analysis/metrics.py).

Run directly (python3 tests/test_metrics.py) or with pytest.
"""
import math, sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analysis"))
import metrics as m   # noqa: E402


def row(div, alarm):
    return {"first_div": "120" if div else "-1", "alarm_cyc": "118" if alarm else "-1"}


def test_classes():
    assert m.classify(row(False, False), "mission") == "safe"
    assert m.classify(row(False, False), "sm") == "latent"
    assert m.classify(row(False, True), "mission") == "detected_safe"
    assert m.classify(row(False, True), "sm") == "detected_safe"
    assert m.classify(row(True, True), "mission") == "detected"
    assert m.classify(row(True, False), "mission") == "residual"
    assert m.classify(row(True, False), "sm") == "residual"


def test_metric_formulas():
    c = Counter(safe=900, detected=60, residual=10, latent=20, detected_safe=10)
    n, spfm, lfm, dc = m.metrics(c)
    assert n == 1000
    assert math.isclose(spfm[0], 1 - 10 / 1000)
    assert math.isclose(lfm[0], 1 - 20 / 990)
    assert math.isclose(dc[0], (60 + 10) / (60 + 10 + 10))
    assert spfm[1] < spfm[0] < spfm[2]


def test_no_mechanism_has_no_lfm():
    c = Counter(safe=95, residual=5)
    _, spfm, lfm, dc = m.metrics(c, has_sm=False)
    assert math.isclose(spfm[0], 0.95)
    assert lfm[0] != lfm[0]          # NaN
    assert dc[0] == 0.0              # nothing detected


def test_wilson_bounds():
    p, lo, hi = m.wilson(0, 300)
    assert p == 0 and lo < 1e-12 and 0 < hi < 0.02
    p, lo, hi = m.wilson(300, 300)
    assert p == 1 and hi > 1 - 1e-12 and 0.98 < lo < 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS  {name}")
