"""When the PC app syncs with the browser version (see ../sync.py for how).

  * when the app opens, and when it closes
  * half a minute after you save something
  * when you come back to the app after ten minutes or more away
  * when you press Sync now

There is no steady polling: the cloud server sleeps while nobody uses it, and polling would keep it (and its
bill) running. Web calls run on a worker thread; the database is only touched on the main one.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication

from ..sync import Client, Link, SyncError

AFTER_SAVE = 30_000
AWAY = 600
INPUT = (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel)


class Syncer(QObject):
    status = Signal(str, bool)                 # text, ok
    _main = Signal(object)

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.link = Link.load()
        self.text, self.ok = "", True
        self.again = self.merging = self.stopping = False
        self.failed = 0
        self._last_input = time.monotonic()
        self._worker: threading.Thread | None = None
        self._main.connect(lambda fn: fn(), Qt.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(AFTER_SAVE)
        self.timer.timeout.connect(self.start)
        win.store.listeners.append(self._saved)
        QApplication.instance().installEventFilter(self)
        if self.link.on:
            QTimer.singleShot(1500, self.start)

    # ----- when -----
    def _saved(self):
        if self.link.on and not self.merging:
            self.timer.start()

    def eventFilter(self, obj, ev):
        if ev.type() in INPUT:
            now = time.monotonic()
            if now - self._last_input > AWAY and self.link.on:
                self.start()
            self._last_input = now
        return False

    @property
    def busy(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    # ----- linking -----
    def connect_to(self, url: str, password: str, done):
        """Sign in (off the main thread), remember the key, and start the first sync. done(error text or '')."""
        def work():
            link = Link(url=url, device=self.link.device)
            err = ""
            try:
                Client(link, None).sign_in(password)
            except SyncError as e:
                err = str(e)
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"

            def finish():
                if not err:
                    self.link = link
                    link.save()
                    self._backup_first()
                    self.start()
                done(err)
            self._main.emit(finish)
        threading.Thread(target=work, name="sync-sign-in", daemon=True).start()

    def disconnect_from(self):
        self.timer.stop()
        self.link = Link(device=self.link.device)
        self.link.save()
        self._say("", True)

    def _backup_first(self):
        """A copy of your work from just before the first merge."""
        from .. import backup
        if self.win.settings.backups_enabled:
            try:
                backup.run(self.win.settings.backup_dir or None)
            except Exception:  # noqa: BLE001
                pass

    # ----- syncing -----
    def start(self):
        if not self.link.on or self.stopping:
            return
        if self.busy:
            self.again = True
            return
        self.timer.stop()
        self.again = False
        self._say("Syncing with the browser version…", True)
        client = Client(self.link, self._on_main, stop=lambda: self.stopping)
        self._worker = threading.Thread(target=self._work, args=(client,), name="sync", daemon=True)
        self._worker.start()

    def _work(self, client):
        try:
            r = client.run(self._merged)
            msg, ok = self._summary(r), True
        except SyncError as e:
            msg, ok = f"Not synced: {e}", False
        except Exception as e:  # noqa: BLE001
            msg, ok = f"Not synced: {type(e).__name__}: {e}", False
        try:
            self._main.emit(lambda: self._finished(msg, ok))
        except RuntimeError:                     # the app closed meanwhile
            pass

    def _finished(self, msg, ok):
        self._worker.join(2)
        self._say(msg, ok)
        self.failed = 0 if ok else self.failed + 1
        if self.again:
            QTimer.singleShot(500, self.start)
        elif not ok and self.failed <= 3:        # offline, or the server is restarting: try again later
            QTimer.singleShot(300_000 * self.failed, lambda: self.failed and self.start())

    def _on_main(self, fn):
        """Run fn(store) on the main thread, with your pending typing saved first; wait for the answer."""
        if threading.current_thread() is threading.main_thread():
            return self._db(fn)
        box, ready = {}, threading.Event()

        def call():
            try:
                box["r"] = self._db(fn)
            except Exception as e:  # noqa: BLE001
                box["e"] = e
            ready.set()
        self._main.emit(call)
        while not ready.wait(0.2):
            if self.stopping:
                raise SyncError("Sync stopped.")
        if "e" in box:
            raise box["e"]
        return box["r"]

    def _db(self, fn):
        self.win._flush_pending()
        self.merging = True                      # what sync writes shouldn't schedule another sync
        try:
            return fn(self.win.store)
        finally:
            self.merging = False

    def _merged(self, m):
        if self.win.isVisible():
            self.win.show_synced(m.changed, "the browser version")

    @staticmethod
    def _summary(r: dict) -> str:
        msg = "Synced " + datetime.now().strftime("%I:%M %p").lstrip("0")
        if r["clashes"]:
            n = len(r["clashes"])
            msg += (f". {n} page{'s were' if n > 1 else ' was'} edited on both devices: the newer edit is showing"
                    ", and the other is kept (Versions, or below the text)")
        if r["skipped"]:
            msg += f". Too big to sync: {', '.join(r['skipped'][:3])}"
        return msg

    def _say(self, text: str, ok: bool):
        self.text, self.ok = text, ok
        self.status.emit(text, ok)
        if text:
            self.win.statusBar().showMessage(text, 0 if not ok else 8000)

    def close(self):
        """The window is closing. If something is unsent, hide it and take up to a minute to send it."""
        if not self.link.on:
            return
        waiting = self.timer.isActive() or self.again
        self.timer.stop()
        if waiting or self.busy:
            self.win.hide()
        end = time.monotonic() + 60
        while self.busy and time.monotonic() < end:      # let a running sync finish
            QApplication.processEvents()
            time.sleep(0.02)
        if waiting and not self.busy:
            try:
                Client(self.link, self._on_main, patience=45, stop=lambda: time.monotonic() > end).run()
            except Exception:  # noqa: BLE001          # nothing is lost: it goes with the next sync
                pass
        self.stopping = True
