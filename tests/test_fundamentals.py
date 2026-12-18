import pytest

from tests.test_workspace_ui import FakeClient
from valueworkbench.analysis import fundamentals as F
from valueworkbench.config import Settings
from valueworkbench.store import Store
from valueworkbench.workspace import load_company


@pytest.fixture
def st(tmp_path, monkeypatch, rol_payload):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    return load_company("ROL", Settings(sec_user_agent="T t@example.com"), Store(tmp_path / "w.db"),
                        client=FakeClient(rol_payload), filings_fetcher=False).statements


def test_cagr_rules():
    assert F.cagr(121, 100, 2) == pytest.approx(0.10)
    assert F.cagr(100, -5, 3) is None and F.cagr(-1, 5, 3) is None and F.cagr(None, 5, 3) is None


def test_growth_table_rol(st):
    rows = {r["label"]: r for r in F.growth_table(st)}
    rev = rows["Revenue"]
    v = lambda p: st.value("Revenue", p)
    assert rev["ltm"] == v("LTM Sep-2026")
    assert rev["yoy"] == pytest.approx(v("FY2025") / v("FY2024") - 1)
    assert rev["cagr5"] == pytest.approx((v("FY2025") / v("FY2020")) ** 0.2 - 1)
    fps = rows["FCF / share"]
    fcf, sh = st.value("FCF", "FY2025"), st.value("DilutedShares", "FY2025")
    assert fps["per_share"]
    if fcf is not None:
        assert fps["fy"] == pytest.approx(fcf / sh)


def test_oe_roic(st):
    from types import SimpleNamespace
    ltm = "LTM Sep-2026"
    r = SimpleNamespace(normalized_oe=480e6, rows=[SimpleNamespace(period=ltm, owner_earnings=500e6)])
    out = F.oe_roic(st, r)
    ic = st.value("Equity", ltm) + (st.value("TotalDebt", ltm) or 0) - st.value("Cash", ltm) \
        - (st.value("STInvestments", ltm) or 0)
    assert out["ic"] == pytest.approx(ic)
    expected = (r.normalized_oe + F.after_tax_interest(st, ltm)) / ic
    assert out["normalized"] == pytest.approx(expected)
    assert out["ltm"] == pytest.approx((500e6 + F.after_tax_interest(st, ltm)) / ic)
    assert F.oe_roic(st, None)["ltm"] is None
