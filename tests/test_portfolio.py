import math

import numpy as np
import pandas as pd

from valueworkbench.analysis import portfolio as P


def _daily(seed, n=1900, vol=0.012, beta_to=None):
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0004, vol, n) if beta_to is None else beta_to + rng.normal(0, vol / 2, n)
    idx = pd.bdate_range("2019-01-01", periods=n)
    return dict(zip(idx.strftime("%Y-%m-%d"), 100 * np.cumprod(1 + r))), r


def test_portfolio_risk_maths():
    spy, r = _daily(1)
    a, _ = _daily(2, beta_to=r)          # tracks the market
    b, _ = _daily(3)                     # independent
    rets = P.returns_frame({"AAA": a, "BBB": b, "SPY": spy})
    w, total = P.weights([{"ticker": "AAA", "shares": 100}, {"ticker": "BBB", "shares": 100}],
                         {"AAA": 50.0, "BBB": 50.0}, cash=10000)
    assert total == 20000 and w == {"AAA": 0.25, "BBB": 0.25}
    out = P.analyse(rets, w, {"AAA": 60.0, "BBB": None}, {"AAA": 50.0, "BBB": 50.0})
    assert abs(sum(out["rc"].values()) - 1) < 1e-9
    assert out["beta"] > 0.2 and out["div_ratio"] >= 1
    assert abs(out["weighted_upside"] - 0.25 * 0.2) < 1e-12
    assert out["eff_n"] == 2
    w2 = P.with_candidate(w, "CCC", 0.10)
    assert math.isclose(sum(w2.values()) + 0.5 * 0.9, 1.0)   # cash 0.5 scaled to 0.45
