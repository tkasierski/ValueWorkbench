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


def test_delete_version(tmp_path):
    from valueworkbench.store import Store
    s = Store(tmp_path / "d.db")
    s.save_assumptions("1", "model", {"a": 1})
    s.save_assumptions("1", "model", {"a": 2})
    s.save_version("1", "model", {"a": 2}, "keep me")
    s.save_version("1", "model", {"a": 3}, "delete me")
    s.save_version("2", "model", {"a": 9}, "other company")
    s.save_version("1", "buffett", {"a": 9}, "other analysis")
    before = s.db.execute("SELECT COUNT(*) FROM assumptions").fetchone()[0]
    saved = {b["_version_note"]: b["_version_ids"][0] for k, _, b in s.versions("1", "model") if k == "saved"}
    vid = saved["delete me"]
    assert not s.delete_version("2", "model", vid)          # wrong company: nothing goes
    assert not s.delete_version("1", "buffett", vid)        # wrong analysis: nothing goes
    assert s.delete_version("1", "model", vid)
    assert s.db.execute("SELECT COUNT(*) FROM assumptions").fetchone()[0] == before - 1
    assert s.db.execute("SELECT COUNT(*) FROM assumptions WHERE id=?", (vid,)).fetchone()[0] == 0
    notes = [b["_version_note"] for k, _, b in s.versions("1", "model") if k == "saved"]
    assert notes == ["keep me"]
    assert [b["_version_note"] for k, _, b in s.versions("2", "model") if k == "saved"] == ["other company"]
    # the current working copy is never deleted; an older auto state can be
    auto = [b for k, _, b in s.versions("1", "model") if k == "auto"][0]
    assert auto["_current"] and len(auto["_version_ids"]) == 2
    cur, older = auto["_version_ids"]
    assert not s.delete_version("1", "model", cur)
    assert s.load_assumptions("1", "model") == {"a": 2}
    assert s.delete_version("1", "model", older)
    assert s.load_assumptions("1", "model") == {"a": 2}


def test_versions_panel_delete():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from valueworkbench.ui.versions import VersionsPanel
    p = VersionsPanel()
    p.set_versions([("auto", "2026-12-19T10:00", {"_version_ids": [5, 4], "_current": True}),
                    ("saved", "2026-12-18T10:00", {"_version_note": "a", "_version_ids": [3]}),
                    ("auto", "2026-12-17T10:00", {"_version_ids": [2, 1]})])
    got, asked = [], []
    p.delete_requested.connect(got.append)
    p.confirm_delete = lambda msg: asked.append(msg) or True
    p.table.selectRow(0)
    assert not p.delete_btn.isEnabled()                       # working copy alone: can't delete
    p.table.selectAll()
    assert p.delete_btn.isEnabled()
    p._delete()
    assert got == [[3, 2, 1]] and "2 versions" in asked[0] and "can't be undone" in asked[0]
    p.confirm_delete = lambda msg: False
    p._delete()
    assert len(got) == 1                                      # cancelled: nothing emitted
