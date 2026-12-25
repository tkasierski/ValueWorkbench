"""Two databases, one set of work: the merge itself, then the real server and client talking over http."""
import json
import threading
from pathlib import Path

import pytest

from valueworkbench import sync
from valueworkbench.store import Store


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path / "home"))
    a, b = Store(tmp_path / "a.db"), Store(tmp_path / "b.db")
    yield a, b
    a.close()
    b.close()


class Pipe:
    """What Client and sync_http do, without the web in between."""

    def __init__(self, pc, web):
        self.pc, self.web = pc, web
        self.pulled, self.pushed = {}, {}

    def go(self, full=False):
        since, seen = ({}, {}) if full else (self.pulled, self.pushed)
        rows, self.pulled, _ = sync.outgoing(self.web, None if full else "pc", since)
        m = sync.merge(self.pc, json.loads(json.dumps(rows)), self.web.companies(), "web", seen, full)
        rows, self.pushed, _ = sync.outgoing(self.pc, None if full else "web", seen)
        sync.merge(self.web, json.loads(json.dumps(rows)), self.pc.companies(), "pc", self.pulled, full)
        return m, sum(len(v) for v in rows.values())


def test_rows_travel_both_ways_once(pair):
    pc, web = pair
    pipe = Pipe(pc, web)
    pc.upsert_company("1", "ROL", "ROLLINS")
    pc.save_assumptions("1", "buffett", {"growth": 5})
    pc.save_version("1", "buffett", {"growth": 5}, "base")
    pc.set_override("1", "Capex", "FY2025", 3.0)
    pc.add_note("1", "journal", "bought")
    web.set_tag_map("1", "x_Dep", "DA")
    m, sent = pipe.go()
    assert ("1", "tag_map") in m.changed and sent == 4
    for s in pair:
        assert s.load_assumptions("1", "buffett") == {"growth": 5}
        assert s.current_overrides("1")[("Capex", "FY2025")][0] == 3.0
        assert s.tag_map("1") == {"x_Dep": "DA"}
        assert s.companies()[0][1] == "ROL"
        assert [v[0] for v in s.versions("1", "buffett")].count("saved") == 1
    m, sent = pipe.go()
    assert not m.added and not m.changed and not sent          # nothing echoes back
    m, sent = pipe.go(full=True)                               # starting over changes nothing either
    assert not m.added and web.db.execute("SELECT COUNT(*) FROM assumptions").fetchone()[0] == 2


def test_later_edit_wins_whatever_the_row_order(pair):
    pc, web = pair
    pipe = Pipe(pc, web)
    pc.save_assumptions("1", "model", {"g": 1})
    pipe.go()
    web.save_assumptions("1", "model", {"g": 2})
    pipe.go()
    pc.save_assumptions("1", "model", {"g": 3})
    pc.save_assumptions("1", "model", {"g": 2})                 # back to an earlier value, straight away
    pipe.go()
    assert pc.load_assumptions("1", "model") == web.load_assumptions("1", "model") == {"g": 2}
    web.save_assumptions("1", "model", {"g": 9})
    pipe.go()
    assert pc.load_assumptions("1", "model") == {"g": 9}


def test_edits_on_both_sides_are_combined(pair):
    pc, web = pair
    pipe = Pipe(pc, web)
    pc.save_assumptions("1", "model", {"growth": [5, 5, 5], "wacc": 8, "kd": 4})
    pipe.go()
    pc.save_assumptions("1", "model", {"growth": [7, 5, 5], "wacc": 8, "kd": 5})
    web.save_assumptions("1", "model", {"growth": [5, 5, 3], "wacc": 9, "kd": 6})
    m, _ = pipe.go()
    want = {"growth": [7, 5, 3], "wacc": 9, "kd": 6}            # kd clashed: the newer edit
    assert pc.load_assumptions("1", "model") == web.load_assumptions("1", "model") == want
    assert m.clashes == [("1", "model")]
    kept = [b for k, _, b in web.versions("1", "model") if k == "saved"]
    assert kept[0]["kd"] == 5 and "both devices" in kept[0]["_version_note"]


def test_defaults_never_beat_real_work(pair):
    """Opening a company saves the Buffett page with its defaults and today's price, before the first sync."""
    from valueworkbench.analysis.buffett import BuffettAssumptions
    pc, web = pair
    pc.save_assumptions("1", "buffett", dict(BuffettAssumptions().to_dict(), growth=.04, price=10.0))
    web.save_assumptions("1", "buffett", dict(BuffettAssumptions().to_dict(), price=11.0))
    m, _ = Pipe(pc, web).go()
    b = web.load_assumptions("1", "buffett")
    assert b == pc.load_assumptions("1", "buffett") and (b["growth"], b["price"]) == (.04, 11.0)
    assert not m.clashes


def test_notes_keep_the_lines_of_both(pair):
    pc, web = pair
    pipe = Pipe(pc, web)

    def note(*lines, q=()):
        return {"html": "<html><body>" + "".join(f"<p>{x}</p>" for x in lines) + "</body></html>",
                "text": "\n".join(lines), "updated": str(lines), "collapsed": [],
                "questions": [{"text": x, "done": False} for x in q]}
    pc.save_assumptions("1", "notes", note("moat", "old line", q=["why?"]))
    pipe.go()
    pc.save_assumptions("1", "notes", note("moat", "old line", "from <pc>", q=["why?", "pc q"]))
    web.save_assumptions("1", "notes", note("moat", "from web", q=["why?"]))
    pipe.go()
    n = pc.load_assumptions("1", "notes")
    assert n == web.load_assumptions("1", "notes")
    assert "from web" in n["html"] and "<p>from &lt;pc&gt;</p></body>" in n["html"]
    assert "old line" not in n["html"]                          # deleted on purpose: stays deleted
    assert [q["text"] for q in n["questions"]] == ["why?", "pc q"]


def test_merge3():
    m = sync.merge3
    assert m([1, 2], [1, 2, 3], [9, 2]) == [9, 2]                # number series are never spliced
    assert m(["a"], ["a", "b"], ["a", "c"]) == ["a", "c", "b"]
    assert m(None, [1, 2], [3, 4]) == [3, 4]
    assert m({"a": 1, "b": 1}, {"a": 1}, {"a": 2, "b": 1}) == {"a": 2}     # removed on one side
    long = "a sentence that is long enough to count as writing, not a choice"
    assert m(long, long + "\npc", long + "\nweb").splitlines() == [long, "web", "", sync.OTHER, "pc"]


def test_deletions_travel(pair, tmp_path):
    pc, web = pair
    pipe = Pipe(pc, web)
    pc.save_version("1", "model", {"g": 1}, "bad idea")
    pc.save_assumptions("1", "model", {"g": 2})
    pc.add_document("1", "C:\\lib\\1\\memo.pdf", "memo", "file", "C:\\memo.pdf", "", "text")
    pipe.go()
    from valueworkbench.library import folder
    assert Path(web.documents("1")[0]["path"]) == folder("1") / "memo.pdf"      # its own folder, not the PC's
    vid = [b for k, _, b in web.versions("1", "model") if k == "saved"][0]["_version_ids"][0]
    assert web.delete_version("1", "model", vid)
    web.remove_document(web.documents("1")[0]["id"])
    pipe.go()
    assert not pc.documents("1") and [k for k, *_ in pc.versions("1", "model")] == ["auto"]
    pipe.go(full=True)
    assert not web.documents("1") and [k for k, *_ in web.versions("1", "model")] == ["auto"]


def test_news_edits(pair):
    pc, web = pair
    pc.save_news("1", [{"key": "k", "title": "t"}])
    pc.db.execute("UPDATE news_items SET override='{\"zone\": \"moat\"}'")      # made before sync existed
    sync.prepare(pc)
    pipe = Pipe(pc, web)
    pipe.go()
    assert web.news("1")[1]["k"]["zone"] == "moat"
    web.set_news_override("1", "k", None, None)
    pipe.go()
    assert not pc.news("1")[1]


def test_bad_rows_are_refused(pair):
    pc, _ = pair
    for rows in ({"companies": [[1]]}, {"notes": [["1", "x"]]},
                 {"documents": [["../../x", "p", "t", "k", "", "", "", "2026"]]}):
        with pytest.raises(ValueError):
            sync.merge(pc, rows, [], "web", {})
    sync.merge(pc, {"documents": [["1", "../../evil.sh", "t", "k", "", "", "", "2026"]]}, [], "web", {})
    assert pc.documents("1")[0]["path"].replace("\\", "/").endswith("/library/1/evil.sh")


def test_clean_address():
    assert sync.clean_address(" myapp.up.railway.app/ ") == "https://myapp.up.railway.app"
    assert sync.clean_address("http://localhost:8765/x") == "http://localhost:8765"
    with pytest.raises(sync.SyncError):
        sync.clean_address("http://example.com")


# ----- over http -----
class FakeWindow:
    """The parts of the main window the server uses, on a thread of its own like Qt's."""

    def __init__(self, path):
        self.path, self.seen = path, []

    def _flush_pending(self):
        pass

    def show_synced(self, changed, who):
        self.seen.append(set(changed))


@pytest.fixture
def server(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    pytest.importorskip("uvicorn")
    import queue
    import socket
    import time

    from valueworkbench.web.auth import Auth
    from valueworkbench.web.server import Hub, build_app, serve
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path / "web"))
    hub, box = Hub(), queue.Queue()
    win = FakeWindow(tmp_path / "web.db")
    up = threading.Event()

    def window_thread():
        win.store = Store(win.path)
        up.set()
        while (m := box.get()) is not None:
            if m.get("a") == "_call":
                m["fn"]()
        win.store.close()
    t = threading.Thread(target=window_thread, daemon=True)
    t.start()
    up.wait(5)
    hub.to_qt, hub.window = box.put, win
    hub.ready.set()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    up = tmp_path / "up"
    up.mkdir()
    srv = serve(hub, build_app(hub, Auth("correct horse", tmp_path), up), "127.0.0.1", port)
    while not srv.started:
        time.sleep(.02)
    yield f"http://127.0.0.1:{port}", win
    srv.should_exit = True
    box.put(None)
    t.join(5)


def test_client_and_server(server, tmp_path):
    url, win = server
    pc = Store(tmp_path / "pc.db")
    link = sync.Link(url=url, device="pc-test")
    client = sync.Client(link, lambda fn: fn(pc), patience=5)
    with pytest.raises(sync.SyncError, match="isn't right"):
        client.sign_in("wrong password")
    client.sign_in("correct horse")
    memo = tmp_path / "memo.txt"
    memo.write_text("hello")
    pc.add_document("1", str(memo), "memo", "file", str(memo), "", "hello")
    for i in range(1200):                                       # several batches
        pc.add_note("1", "journal", f"entry {i}")
    r = client.run()
    assert (r["sent"], r["files"], r["received"]) == (1201, 1, 0)
    web = Store(win.path)
    assert len(web.notes("1")) == 1200
    assert open(web.documents("1")[0]["path"]).read() == "hello"
    r = client.run()
    assert (r["sent"], r["files"], r["received"]) == (0, 0, 0)

    web.save_assumptions("1", "moat", {"score": 70})
    copy = pc.db.serialize()                                    # a "backup" of the PC
    got = []
    assert client.run(got.append)["received"] == 1 and ("1", "moat") in got[0].changed
    pc.save_assumptions("1", "moat", {"score": 80})
    client.run()
    pc.db.deserialize(copy)                                     # ... put back later: newer work returns
    assert pc.load_assumptions("1", "moat") is None
    client.run()
    assert pc.load_assumptions("1", "moat") == {"score": 80}
    link.token = "nope.nope"
    with pytest.raises(sync.SyncError, match="Sign in again"):
        client.run()
    web.close()
    pc.close()
