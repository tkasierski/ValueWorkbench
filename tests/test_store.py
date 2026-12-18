from valueworkbench.edgar import facts as factmod
from valueworkbench.store import Store


def test_store_roundtrip(tmp_path, rol_payload):
    s = Store(tmp_path / "t.db")
    f = factmod.flatten(rol_payload)
    a = s.save_facts("0000084839", f, "2026-12-18T00:00:00+00:00", "u", "abc")
    b = s.save_facts("0000084839", f, "2026-12-18T00:00:00+00:00", "u", "abc")
    assert a == b  # same content is stored once
    assert s.db.execute("SELECT COUNT(*) FROM facts").fetchone()[0] == len(f)
    s.set_override("0000084839", "Capex", "FY2025", 30e6, "include leases")
    s.set_override("0000084839", "Capex", "FY2024", 1.0)
    s.set_override("0000084839", "Capex", "FY2024", None)  # removed
    ov = s.current_overrides("0000084839")
    assert set(ov) == {("Capex", "FY2025")}
    assert s.db.execute("SELECT COUNT(*) FROM overrides").fetchone()[0] == 3  # history kept
