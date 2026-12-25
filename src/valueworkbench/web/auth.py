"""One password, one user. The password comes from the VWB_PASSWORD setting on the host.

Signing in sets a cookie signed with a key made from the password and a random secret kept in the
data folder, so changing the password signs every device out. Wrong guesses are slowed down.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

DAYS = 60
MIN_LENGTH = 10


class Auth:
    def __init__(self, password: str, folder: Path):
        if len(password) < MIN_LENGTH:
            raise ValueError(f"The password must be at least {MIN_LENGTH} characters.")
        f = folder / "web_secret"
        if not f.exists():
            f.write_bytes(secrets.token_bytes(32))
            try:
                os.chmod(f, 0o600)
            except OSError:
                pass
        salt = f.read_bytes()
        self._hash = self._derive(password, salt)
        self._salt = salt
        self._key = hmac.new(salt, self._hash, hashlib.sha256).digest()
        self._fails: dict[str, list[float]] = {}

    @staticmethod
    def _derive(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)

    # ----- signing in -----
    def wait(self, who: str) -> int:
        """Seconds this address has to wait before another try (0 = go ahead). A shared limit for
        everybody together stops a guesser who keeps changing address."""
        now = time.time()
        worst = 0.0
        for key, free, window in ((who, 5, 900), ("*", 40, 900)):
            t = [x for x in self._fails.get(key, []) if now - x < window]
            self._fails[key] = t
            if len(t) >= free:
                worst = max(worst, t[-1] + min(30 * 2 ** (len(t) - free), window) - now)
        return max(0, int(worst + .99))

    def check(self, password: str, who: str) -> bool:
        ok = hmac.compare_digest(self._derive(password[:500], self._salt), self._hash)
        if ok:
            self._fails.pop(who, None)
        else:
            now = time.time()
            self._fails.setdefault(who, []).append(now)
            self._fails.setdefault("*", []).append(now)
            if len(self._fails) > 5000:
                self._fails = {"*": self._fails["*"]}
        return ok

    # ----- tokens -----
    def token(self, kind: str = "web", days: int = DAYS) -> str:
        body = base64.urlsafe_b64encode(json.dumps({"k": kind, "e": int(time.time()) + days * 86400,
                                                    "n": secrets.token_hex(6)}).encode()).decode().rstrip("=")
        return body + "." + self._sign(body)

    def _sign(self, body: str) -> str:
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def valid(self, token: str | None, kind: str = "web") -> bool:
        if not token or "." not in token:
            return False
        body, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig.encode(), self._sign(body).encode()):
            return False
        try:
            d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except ValueError:
            return False
        return d.get("k") == kind and d.get("e", 0) > time.time()
