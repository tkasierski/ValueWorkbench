"""The server's half of sync.py: the desktop app calls these after signing in from its Settings.

Web requests arrive on the web thread, but the database belongs to the window, so every read and merge is handed
to the Qt thread and waited for. A merge first writes any typing still pending in the browser, then reloads the
open company, all in one go: the page can't save an old copy over what just arrived.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import os
import re
import secrets
import zlib

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.responses import FileResponse, JSONResponse, Response

from .. import sync

MAX_BODY = 64 * 1024 * 1024            # unpacked; the PC sends about 4 MB at a time


async def on_window(hub, fn, timeout: float = 90):
    """Run fn(window) on the Qt thread and return what it returns."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def settle(result, err):
        if not fut.done():
            fut.set_exception(err) if err is not None else fut.set_result(result)

    def call():
        try:
            result, err = fn(hub.window), None
        except Exception as e:  # noqa: BLE001
            result, err = None, e
        loop.call_soon_threadsafe(settle, result, err)
    hub.to_qt({"a": "_call", "fn": call})
    return await asyncio.wait_for(fut, timeout)


class TooBig(Exception):
    pass


async def read_json(request) -> dict:
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise TooBig
    if request.headers.get("content-encoding") == "gzip":
        d = zlib.decompressobj(31)
        raw = d.decompress(raw, MAX_BODY)
        if d.unconsumed_tail:
            raise TooBig
    body = json.loads(raw or b"{}")
    if not isinstance(body, dict):
        raise ValueError
    return body


def packed(data: dict) -> Response:
    return Response(gzip.compress(json.dumps(data).encode(), 5), media_type="application/json",
                    headers={"Content-Encoding": "gzip"})


async def handle(request, hub):
    what = request.path_params["what"]
    try:
        if what.startswith("file/"):
            return await _file(request, hub, what[5:])
        if request.method != "POST":
            return Response(status_code=405)
        body = await read_json(request)
    except TooBig:
        return JSONResponse({"error": "That's too much to send at once."}, 413)
    except (ValueError, zlib.error):
        return JSONResponse({"error": "Bad request."}, 400)
    except ClientDisconnect:
        return Response(status_code=400)
    if body.get("protocol") != sync.PROTOCOL:
        return JSONResponse({"error": "The PC app and the browser version are different releases. Update both."}, 409)
    device = str(body.get("device", ""))
    if not re.fullmatch(r"[\w-]{4,40}", device):
        return JSONResponse({"error": "Bad request."}, 400)
    try:
        return await _answer(what, body, device, hub)
    except (ValueError, TypeError, KeyError) as e:
        return JSONResponse({"error": str(e) or "Bad request."}, 400)
    except asyncio.TimeoutError:
        return JSONResponse({"error": "Busy, try again in a moment."}, 503)


async def _answer(what: str, body: dict, device: str, hub):
    full = bool(body.get("full"))

    def start(win):
        win._flush_pending()
        s = win.store
        sync.prepare(s)
        me = s.meta("server_id")
        if not me:
            me = "web-" + secrets.token_hex(6)
            s.set_meta("server_id", me)
        return {"server": me, "seq": sync.last_ids(s), "round": s.meta("device:" + device)}

    def pull(win):
        rows, since, more = sync.outgoing(win.store, None if full else device, body.get("since") or {})
        return {"rows": rows, "since": since, "more": more, "companies": win.store.companies()}

    def push(win):
        win._flush_pending()
        m = sync.merge(win.store, body.get("rows") or {}, body.get("companies") or [], device,
                       body.get("seen") or {}, full)
        win.show_synced(m.changed, "your PC")
        return {"added": m.added}

    if what == "start":
        return packed(await on_window(hub, start))
    if what == "pull":
        return packed(await on_window(hub, pull))
    if what == "push":
        return packed(await on_window(hub, push))
    if what == "missing":
        return packed({"missing": await on_window(hub, lambda w: sync.missing_files(w.store))})
    if what == "finish":
        await on_window(hub, lambda w: w.store.set_meta("device:" + device, int(body["round"])))
        return packed({"ok": True})
    return Response(status_code=404)


async def _file(request, hub, key: str):
    path = (await on_window(hub, lambda w: sync.documents(w.store))).get(key)
    if path is None:
        return Response(status_code=204)
    if request.method == "GET":
        return FileResponse(path) if path.is_file() else Response(status_code=204)
    if request.method != "PUT":
        return Response(status_code=405)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp, size = path.with_name(path.name + f".{secrets.token_hex(4)}.part"), 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > sync.MAX_FILE:
                    raise TooBig
                await run_in_threadpool(f.write, chunk)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return JSONResponse({"ok": True})
