"""Run ValueWorkbench as a web page:  python -m valueworkbench.web

Two threads: Qt (the window, all your data) on the main one, the web server on the other. They only
talk through a queued Qt signal (browser -> window) and thread-safe queues (window -> browser).

Settings (environment variables):
  VWB_PASSWORD          required, at least 10 characters
  PORT                  default 8765
  VALUEWORKBENCH_HOME   data folder (on Railway: the volume, /data)
  VWB_SEC_USER_AGENT    "Name email@example.com" for SEC, if not set in Settings
  VWB_INSECURE_COOKIE   set to 1 only for local http testing
"""
from __future__ import annotations

import asyncio
import ctypes
import gc
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlparse

STATIC = Path(__file__).parent / "static"
ASSETS = Path(__file__).parent.parent / "ui" / "assets"
COOKIE = "vwb"
MAX_UPLOAD = 100 * 1024 * 1024
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    "Strict-Transport-Security": "max-age=31536000",
}


class Hub:
    """What the web thread and the Qt thread share."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.queues: dict[str, asyncio.Queue] = {}
        self.files: dict[str, tuple[Path, str, bool]] = {}
        self.to_qt = lambda _m: None          # set once the window exists
        self.images: dict[str, bytes] = {}
        self.sync = lambda _req: {}
        self.ready = threading.Event()

    def broadcast(self, msg: dict):
        if self.loop is None:
            return
        text = json.dumps(msg, separators=(",", ":"), ensure_ascii=False)
        self.loop.call_soon_threadsafe(self._put, text)

    def _put(self, text: str):
        for q in self.queues.values():
            q.put_nowait(text)

    def share(self, path: Path, name: str, download: bool = False) -> str:
        key = secrets.token_urlsafe(16)
        self.files[key] = (Path(path), name, download)
        while len(self.files) > 200:
            self.files.pop(next(iter(self.files)))
        return f"/file/{key}/{quote(name)}"


def build_app(hub: Hub, auth, upload_dir: Path, secure: bool = True):
    from starlette.applications import Starlette
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
    from starlette.routing import Route, WebSocketRoute
    from starlette.websockets import WebSocketDisconnect

    def signed_in(conn) -> bool:
        return auth.valid(conn.cookies.get(COOKIE))

    def who(request) -> str:
        # Railway's proxy adds the real address as the last entry; earlier ones can be faked by the caller.
        fwd = request.headers.get("x-forwarded-for", "")
        return fwd.split(",")[-1].strip() or (request.client.host if request.client else "?")

    def same_site(conn) -> bool:
        origin = conn.headers.get("origin")
        return origin is None or urlparse(origin).netloc == conn.headers.get("host")

    def page(name: str) -> HTMLResponse:
        return HTMLResponse((STATIC / name).read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})

    async def home(request):
        return page("index.html") if signed_in(request) else RedirectResponse("/login", 303)

    async def login(request):
        if request.method == "GET":
            return RedirectResponse("/", 303) if signed_in(request) else page("login.html")
        if not same_site(request):
            return JSONResponse({"error": "Wrong site."}, 403)
        try:
            body = await request.json()
            pw = str(body.get("password", ""))
        except Exception:  # noqa: BLE001
            return JSONResponse({"error": "Bad request."}, 400)
        w = auth.wait(who(request))
        if w:
            return JSONResponse({"error": f"Too many tries. Wait {w} seconds."}, 429)
        if not await run_in_threadpool(auth.check, pw, who(request)):
            return JSONResponse({"error": "That password isn't right."}, 401)
        if body.get("device"):                 # the desktop app: gets a sync key instead of a cookie
            return JSONResponse({"token": auth.token("sync", 3650)})
        r = JSONResponse({"ok": True})
        r.set_cookie(COOKIE, auth.token("web"), max_age=60 * 86400, httponly=True, secure=secure, samesite="lax")
        return r

    async def logout(request):
        if not same_site(request):
            return Response(status_code=403)
        r = RedirectResponse("/login", 303)
        r.delete_cookie(COOKIE)
        return r

    async def static(request):
        name = request.path_params["name"]
        f = STATIC / name
        if name in ("icon.png", "icon.svg"):
            f = ASSETS / name
        if not re.fullmatch(r"[\w\-]+\.(js|css|png|svg|webmanifest)", name) or not f.is_file():
            return Response(status_code=404)
        kind = "application/manifest+json" if name.endswith("webmanifest") else mimetypes.guess_type(name)[0]
        return FileResponse(f, media_type=kind, headers={"Cache-Control": "no-cache"})

    async def image(request):
        if not signed_in(request):
            return Response(status_code=401)
        raw = hub.images.get(request.path_params["key"])
        if raw is None:
            return Response(status_code=404)
        return Response(raw, media_type="image/png", headers={"Cache-Control": "private, max-age=86400, immutable"})

    async def file(request):
        if not signed_in(request):
            return RedirectResponse("/login", 303)
        hit = hub.files.get(request.path_params["key"])
        if hit is None or not hit[0].is_file():
            return HTMLResponse("This link has expired. Open the file again from the app.", 404)
        path, name, download = hit
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        # Saved filings are web pages written by other people: shown with scripts off, cut off from this site.
        guard = {"Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"} \
            if kind != "application/pdf" else {}
        return FileResponse(path, media_type=kind, filename=name, headers=guard,
                            content_disposition_type="attachment" if download else "inline")

    async def upload(request):
        if not signed_in(request) or not same_site(request):
            return Response(status_code=401)
        name = re.sub(r"[^\w.\- ()&,']", "_", Path(request.query_params.get("name", "file")).name).strip(". ") or "file"
        d = upload_dir / secrets.token_hex(8)
        d.mkdir(parents=True)
        dest, size = d / name[-150:], 0
        with open(dest, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    break
                f.write(chunk)
        if size > MAX_UPLOAD:
            dest.unlink()
            return JSONResponse({"error": "That file is over 100 MB."}, 413)
        return JSONResponse({"path": str(dest)})

    async def sync(request):
        tok = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not auth.valid(tok, "sync"):
            return JSONResponse({"error": "Sign in again from Settings."}, 401)
        if not hub.ready.is_set():
            return JSONResponse({"error": "Starting up, try again in a moment."}, 503)
        from . import sync_http
        return await sync_http.handle(request, hub)

    async def health(_request):
        return JSONResponse({"ok": True, "ready": hub.ready.is_set()})

    async def socket(ws):
        if not signed_in(ws) or not same_site(ws):
            await ws.close(code=4401)
            return
        await ws.accept()
        key, q = secrets.token_hex(6), asyncio.Queue()
        hub.queues[key] = q
        uploads = str(upload_dir.resolve())

        async def pump():
            while True:
                await ws.send_text(await q.get())
        task = asyncio.create_task(pump())
        hub.to_qt({"a": "_hello"})
        try:
            while True:
                m = json.loads(await ws.receive_text())
                if not isinstance(m, dict) or str(m.get("a", "")).startswith("_"):
                    continue
                if m.get("a") == "ping":
                    q.put_nowait('{"k":"pong"}')
                    continue
                if m.get("a") == "files":     # only files this server stored a moment ago
                    m["paths"] = [p for p in m.get("paths", []) if str(Path(p).resolve()).startswith(uploads + os.sep)]
                hub.to_qt(m)
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            task.cancel()
            hub.queues.pop(key, None)
            hub.to_qt({"a": "_bye"})

    app = Starlette(routes=[
        Route("/", home), Route("/login", login, methods=["GET", "POST"]), Route("/logout", logout, methods=["POST"]),
        Route("/s/{name}", static), Route("/img/{key}", image), Route("/file/{key}/{name}", file),
        Route("/upload", upload, methods=["POST"]), Route("/health", health),
        Route("/api/sync/{what:path}", sync, methods=["GET", "POST", "PUT"]), WebSocketRoute("/ws", socket),
    ])

    async def with_headers(scope, receive, send):
        async def send2(msg):
            if msg["type"] == "http.response.start":
                have = {k.lower() for k, _ in msg["headers"]}
                msg["headers"] = list(msg["headers"]) + [
                    (k.lower().encode(), v.encode()) for k, v in HEADERS.items() if k.lower().encode() not in have]
            await send(msg)
        await app(scope, receive, send2 if scope["type"] == "http" else send)
    return with_headers


def serve(hub: Hub, app, host: str, port: int):
    import uvicorn
    cfg = uvicorn.Config(app, host=host, port=port, log_level="warning", ws="websockets-sansio", ws_max_size=20_000_000,
                         lifespan="off", server_header=False)
    server = uvicorn.Server(cfg)
    server.install_signal_handlers = lambda: None

    def run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        hub.loop = loop
        try:
            loop.run_until_complete(server.serve())
        except SystemExit:
            pass
        if not server.started:                 # e.g. the port is taken: don't linger with no web page
            print(f"Couldn't open port {port}.", file=sys.stderr, flush=True)
            os._exit(1)
    t = threading.Thread(target=run, name="web", daemon=True)
    t.start()
    return server


def still_missing() -> list[str]:
    """What the host still needs before the app can run, as steps to follow."""
    from .auth import MIN_LENGTH
    out = []
    pw = os.environ.get("VWB_PASSWORD", "")
    if pw and len(pw) < MIN_LENGTH:
        out.append(f"VWB_PASSWORD is set, but it's too short. Change it to at least {MIN_LENGTH} characters.")
    elif not pw:
        out.append(f"Add a variable named VWB_PASSWORD: the password you'll sign in with, at least {MIN_LENGTH} characters.")
    if os.environ.get("RAILWAY_PROJECT_ID") and not os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"):
        out.append("Attach a volume with the mount path /data. Without one, every update would erase your work.")
    return out


def serve_steps(steps: list[str], host: str, port: int) -> int:
    """Instead of crashing over and over, say what's missing. The host restarts us once it's added."""
    import uvicorn
    items = "".join(f"<li>{s}</li>" for s in steps)
    page = ("<!DOCTYPE html><meta name=viewport content='width=device-width'><title>Almost there</title>"
            "<style>body{background:#0a0b0d;color:#e8eaed;font:17px/1.6 system-ui;max-width:34em;margin:12vh auto;padding:0 20px}"
            f"h1{{color:#3ddc84}}</style><h1>Almost there</h1><p>The server is running. It still needs:</p><ol>{items}</ol>"
            "<p>Then deploy again and reload this page.</p>").encode()

    async def app(scope, _receive, send):
        if scope["type"] != "http":
            return
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": page})
    print("Waiting for: " + " ".join(steps), flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning", lifespan="off", server_header=False)
    return 0


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"):         # wherever the volume was put, that's what survives
        os.environ["VALUEWORKBENCH_HOME"] = os.environ["RAILWAY_VOLUME_MOUNT_PATH"]
    host, port = os.environ.get("VWB_HOST", "0.0.0.0"), int(os.environ.get("PORT", "8765"))
    steps = still_missing()
    if steps:
        return serve_steps(steps, host, port)
    from ..config import Settings, data_dir
    from .auth import Auth
    root = data_dir()
    auth = Auth(os.environ["VWB_PASSWORD"], root)
    settings = Settings.load()
    if not settings.sec_user_agent and os.environ.get("VWB_SEC_USER_AGENT"):
        settings.sec_user_agent = os.environ["VWB_SEC_USER_AGENT"].strip()
        settings.save()

    from PySide6.QtCore import QObject, Qt, QTimer, Signal
    from PySide6.QtWidgets import QApplication

    from ..ui import theme
    from ..ui.main_window import MainWindow
    from . import dialogs
    from .mirror import Mirror

    app = QApplication(sys.argv[:1])
    app.setApplicationName("ValueWorkbench")
    app.setQuitOnLastWindowClosed(False)
    theme.apply(app)

    hub = Hub()
    uploads = root / "uploads"                 # files on their way into the library; leftovers aren't needed
    shutil.rmtree(uploads, ignore_errors=True)
    uploads.mkdir(exist_ok=True)
    for old in (root / "exports").glob("*"):   # workbooks you've already downloaded
        if old.is_file() and time.time() - old.stat().st_mtime > 7 * 86400:
            old.unlink()
    server = serve(hub, build_app(hub, auth, uploads, secure=os.environ.get("VWB_INSECURE_COOKIE") != "1"),
                   host, port)

    # The first-run Settings box would block start-up here; it opens once the page can show it.
    ask = MainWindow.open_settings
    MainWindow.open_settings = lambda self: ask(self) if hub.ready.is_set() else False
    win = MainWindow()
    win.resize(1600, 2200)
    win.show()

    class Inbox(QObject):
        got = Signal(object)
    inbox = Inbox()
    mirror = Mirror(win, hub.broadcast)
    hub.images = mirror.images
    dialogs.install(mirror, hub.share, hub.broadcast)

    def receive(m):
        a = m.get("a")
        if a == "_hello":
            mirror.clients += 1
            mirror.full_state()
            mirror.poke()
        elif a == "_bye":
            mirror.clients = max(0, mirror.clients - 1)
            win._flush_pending()               # you walked away: write anything still waiting
        elif a == "_call":
            m["fn"]()
        else:
            mirror.handle(m)
    inbox.got.connect(receive, Qt.QueuedConnection)

    def to_qt(m):
        try:
            inbox.got.emit(m)
        except RuntimeError:                   # shutting down
            pass
    hub.to_qt = to_qt
    hub.window = win
    hub.ready.set()

    if not settings.sec_user_agent:
        QTimer.singleShot(0, win.open_settings)
    else:
        last = win.store.companies()
        if last and last[0][1]:
            QTimer.singleShot(0, lambda: win.open_ticker(last[0][1]))

    tidied = [None]

    def tidy():
        """Give the memory used while loading a company back to the server (it's billed by the minute)."""
        t = win._thread
        if win.data is tidied[0] or (t is not None and t.isRunning()):
            return
        tidied[0] = win.data
        gc.collect()
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except (OSError, AttributeError):      # not Linux
            pass
    broom = QTimer()
    broom.timeout.connect(tidy)
    broom.start(15_000)

    def stop(*_):
        QTimer.singleShot(0, lambda: (win.close(), app.quit()))
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    beat = QTimer()
    beat.timeout.connect(lambda: None)         # lets Python see signals while Qt idles
    beat.start(500)
    print(f"ValueWorkbench is on http://localhost:{port}", flush=True)
    code = app.exec()
    server.should_exit = True
    return code
