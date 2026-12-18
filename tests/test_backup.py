from datetime import date, timedelta

from valueworkbench import backup as B
from valueworkbench.config import data_dir
from valueworkbench.store import Store


def test_backup_run_and_prune(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path / "home"))
    s = Store()
    s.save_assumptions("1", "notes", {"text": "hello"})
    lib = data_dir() / "library" / "1"
    lib.mkdir(parents=True)
    (lib / "a.txt").write_text("x")
    out = tmp_path / "Dropbox"
    assert B.due(out)
    r = B.run(out, today=date(2026, 12, 18))
    assert r["library_files"] == 1 and not B.due(out, date(2026, 12, 18)) and B.due(out, date(2026, 12, 19))
    import sqlite3
    db = sqlite3.connect(r["db"])
    assert "hello" in db.execute("SELECT body FROM assumptions").fetchone()[0]
    db.close()
    assert B.run(out, today=date(2026, 12, 18))["library_files"] == 0      # mirror copies only changes
    d0 = date(2025, 1, 1)
    for i in range(400):
        B.run(out, today=d0 + timedelta(days=i))
    kept = B.copies(out)
    assert len(kept) <= B.KEEP_DAILY + B.KEEP_MONTHLY and kept[-1].stem.endswith("2026-12-18")


def test_theoretical_loss():
    from test_scores_ratios_comps import BASE, make_st
    from valueworkbench.analysis import theoretical_loss as T
    st = make_st({"FY2025": BASE})
    sugg = T.suggestions(st, price=50.0)
    assert sugg["assets"] == 2000 and sugg["receivables"] == 100
    sugg.update(assets=1000e6, liabilities=600e6, gw_intang=200e6, preferred=None, off_bs=None, shares=10e6,
                cash=100e6, receivables=200e6, inventory=100e6, prepaid=20e6, other_current=10e6,
                drawdown=-0.5, var=-0.2, cvar=-0.3)
    r = T.compute(sugg, T.TLInputs(position=100000))
    assert abs(r["tbvps"] - 20.0) < 1e-9 and abs(r["tbv_loss"] + 0.6) < 1e-9
    # fire sale: 100 + 150 + 50 + 0 + 0 = 300 vs claims 600 -> residual 0 -> loss -100%
    assert r["recoverable"] == 300e6 and r["liq_loss"] == -1.0
    assert abs(r["expected_loss_pct"] + 1 / 3) < 1e-9 and r["shares_bought"] == 2000
    assert abs(r["expected_loss_pos"] + 1 / 3) < 1e-9
    r2 = T.compute(sugg, T.TLInputs(overrides={"hc_receivables": 0.0}))
    assert r2["recoverable"] == 350e6
