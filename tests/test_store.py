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


def test_versions(tmp_path):
    from valueworkbench.store import Store
    s = Store(tmp_path / "v.db")
    s.save_assumptions("1", "model", {"a": 1})
    s.save_assumptions("1", "model", {"a": 2})
    s.save_version("1", "model", {"a": 2}, "base case before Q3")
    v = s.versions("1", "model")
    kinds = [k for k, _, _ in v]
    assert kinds.count("saved") == 1 and kinds.count("auto") == 1      # one auto per day
    saved = [b for k, _, b in v if k == "saved"][0]
    assert saved["a"] == 2 and saved["_version_note"] == "base case before Q3"
    assert s.load_assumptions("1", "model") == {"a": 2}
