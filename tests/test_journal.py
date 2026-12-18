from valueworkbench.analysis import journal as J


def test_kill_criteria():
    m = {"roic_ltm": 0.10, "price_vs_buy": 0.95, "altman_z": None}
    roic = dict(J.blank(), text="ROIC falls below 12%", metric="roic_ltm", op="<", threshold=12)
    buy = dict(J.blank(), text="Price above buy target", metric="price_vs_buy", op=">", threshold=1.0)
    z = dict(J.blank(), text="Distress", metric="altman_z", op="<", threshold=1.8)
    mgmt = dict(J.blank(), text="CEO leaves", manual="TRIPPED")
    assert J.evaluate(roic, m)["status"] == "TRIPPED" and J.evaluate(roic, m)["text"] == "10.0%"
    assert J.evaluate(buy, m)["status"] == "OK"
    assert J.evaluate(z, m)["status"] == "NO DATA"
    assert J.evaluate(mgmt, m)["status"] == "TRIPPED"
    assert J.tripped([roic, buy, z, mgmt], m) == [0, 3]
