"""The browser version: signing in, what's reachable without it, and the window mirrored as data."""
import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from valueworkbench.web import server as srv  # noqa: E402
from valueworkbench.web.auth import Auth  # noqa: E402

PW = "correct horse"


# ----- sign-in -----
def test_password_rules(tmp_path):
    with pytest.raises(ValueError):
        Auth("short", tmp_path)
    a = Auth(PW, tmp_path)
    assert a.check(PW, "me") and not a.check("wrong", "me")


def test_tokens(tmp_path):
    a = Auth(PW, tmp_path)
    t = a.token()
    assert a.valid(t) and not a.valid(t, "sync")                 # a browser cookie can't sync, nor the reverse
    assert not a.valid(t[:-1] + ("0" if t[-1] != "0" else "1"))
    assert not a.valid(a.token(days=-1)) and not a.valid("é.é") and not a.valid(None)
    assert Auth(PW, tmp_path).valid(t)                           # survives a restart
    assert not Auth(PW + "2", tmp_path).valid(t)                 # a new password signs everyone out


def test_guessing_gets_slow(tmp_path):
    a = Auth(PW, tmp_path)
    for _ in range(5):
        assert a.wait("x") == 0
        a.check("wrong", "x")
    assert a.wait("x") > 20 and a.wait("y") == 0
    for i in range(40):
        a.check("wrong", f"ip{i}")
    assert a.wait("new") > 0                                     # changing address doesn't help


# ----- routes (called directly: no extra test packages needed) -----
def call(app, method, path, headers=None, body=b""):
    """One request through the ASGI app -> (status, headers, body)."""
    import asyncio
    out = []
    path, _, query = path.partition("?")
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(), "query_string": query.encode(),
             "headers": [(k.lower().encode(), v.encode()) for k, v in {"host": "app.test", **(headers or {})}.items()],
             "client": ("9.9.9.9", 1), "server": ("app.test", 443), "scheme": "https", "http_version": "1.1",
             "root_path": ""}

    async def go():
        sent = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            return sent.pop() if sent else await asyncio.sleep(3600)

        async def send(m):
            out.append(m)
        await app(scope, receive, send)
    asyncio.run(go())
    heads = {k.decode(): v.decode() for k, v in out[0]["headers"]}
    return out[0]["status"], heads, b"".join(m.get("body", b"") for m in out[1:])


@pytest.fixture
def web(tmp_path):
    hub = srv.Hub()
    up = tmp_path / "up"
    up.mkdir()
    return srv.build_app(hub, Auth(PW, tmp_path), up), hub, up


def sign_in(app, **extra):
    return call(app, "POST", "/login", {"content-type": "application/json", **extra},
                json.dumps({"password": PW}).encode())


def test_nothing_without_signing_in(web, tmp_path):
    app, hub, up = web
    secret = tmp_path / "memo.txt"
    secret.write_text("private")
    link = hub.share(secret, "memo.txt")
    hub.images["k"] = b"png"
    assert call(app, "GET", "/")[0] == 303
    assert call(app, "GET", link)[0] == 303
    assert call(app, "GET", "/img/k")[0] == 401
    assert call(app, "POST", "/upload?name=x", body=b"x")[0] == 401 and not list(up.iterdir())
    assert call(app, "POST", "/api/sync/start", body=b"{}")[0] == 401
    for p in ("/s/../server.py", "/s/%2e%2e/auth.py", "/s/app.py"):
        assert call(app, "GET", p)[0] == 404
    status, heads, _ = call(app, "GET", "/login")
    assert status == 200 and "default-src 'self'" in heads["content-security-policy"]


def test_sign_in_and_use(web, tmp_path):
    app, hub, up = web
    assert sign_in(app, origin="https://evil.test")[0] == 403
    status, heads, _ = sign_in(app, origin="https://app.test")
    cookie = heads["set-cookie"]
    assert status == 200 and "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    me = {"cookie": cookie.split(";")[0]}
    assert call(app, "GET", "/", me)[0] == 200
    page = tmp_path / "filing.htm"
    page.write_text("<script>alert(1)</script>")
    status, heads, body = call(app, "GET", hub.share(page, "filing.htm"), me)
    assert status == 200 and heads["content-security-policy"].startswith("sandbox") and b"alert" in body
    assert call(app, "POST", "/upload?name=../../evil.txt", {**me, "origin": "https://evil.test"}, b"x")[0] == 401
    status, _, body = call(app, "POST", "/upload?name=../../evil.txt", me, b"hello")
    where = json.loads(body)["path"]
    assert status == 200 and str(up) in where and where.endswith("evil.txt") and ".." not in where
    assert call(app, "POST", "/api/sync/start", {"authorization": "Bearer " + me["cookie"][4:]}, b"{}")[0] == 401


def test_setup_steps(monkeypatch):
    for k in ("VWB_PASSWORD", "RAILWAY_PROJECT_ID", "RAILWAY_VOLUME_MOUNT_PATH"):
        monkeypatch.delenv(k, raising=False)
    assert srv.still_missing()[0].startswith("Add a variable named VWB_PASSWORD")
    monkeypatch.setenv("VWB_PASSWORD", "short")
    assert "too short" in srv.still_missing()[0]
    monkeypatch.setenv("VWB_PASSWORD", PW)
    assert srv.still_missing() == []
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "p")
    assert "volume" in srv.still_missing()[0]
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", "/data")
    assert srv.still_missing() == []


# ----- the mirrored window -----
@pytest.fixture
def mirrored(tmp_path, monkeypatch):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from valueworkbench.config import Settings
    from valueworkbench.ui.main_window import MainWindow
    from valueworkbench.web.mirror import Mirror
    app = QApplication.instance() or QApplication([])
    Settings(sec_user_agent="Test test@example.com").save()
    win = MainWindow()
    win.resize(1600, 2200)
    win.show()
    app.processEvents()
    sent = []
    m = Mirror(win, sent.append)
    m.clients = 1
    m.full_state()
    yield win, m, sent, app
    win.close()


def nodes(sent):
    out = {}
    for msg in sent:
        if msg.get("k") == "p":
            out.update({int(k): v for k, v in msg["n"].items()})
    return out


def test_every_tab_is_sent_and_buttons_work(mirrored):
    win, m, sent, app = mirrored
    json.dumps(sent)                                             # plain data only
    n = nodes(sent)
    text = json.dumps(n)
    for word in ("BUSINESS", "VALUATION", "OVERVIEW", "Export to Excel"):
        assert word in text
    group = next(i for i, d in n.items() if d.get("t") == "btn" and d.get("x") == "VALUATION")
    m.handle({"a": "click", "i": group, "seq": 1})
    app.processEvents()
    m.flush()
    assert win.tabs.tabText(win.tabs.currentIndex()) == "BUFFETT STYLE"
    assert any(x.get("seq") == 1 for x in sent)


def test_bad_messages_are_ignored(mirrored):
    win, m, sent, app = mirrored
    for msg in ({"a": "click", "i": 999999}, {"a": "nope", "i": 1}, {"a": "text", "i": "x", "v": None},
                {"a": "cell", "i": 1, "r": -5, "c": "z"}, {}):
        m.handle(dict(msg, seq=1))
    app.processEvents()
