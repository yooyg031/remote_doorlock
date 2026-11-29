"""로그인 — PBKDF2 해시 비교, IP별 시도 제한 (5회 실패 시 5분 차단)."""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from collections import defaultdict, deque

ITER = 200_000


def hash_password(pw: str, iterations: int = ITER) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, it, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(dk.hex(), digest)
    except (ValueError, TypeError):
        return False


class LoginLimiter:
    def __init__(self, max_fail: int = 5, window_s: float = 300.0):
        self.max_fail, self.window = max_fail, window_s
        self._fails: dict[str, deque] = defaultdict(deque)

    def blocked(self, ip: str) -> bool:
        q = self._fails[ip]
        now = time.monotonic()
        while q and now - q[0] > self.window:
            q.popleft()
        return len(q) >= self.max_fail

    def fail(self, ip: str) -> None:
        self._fails[ip].append(time.monotonic())

    def reset(self, ip: str) -> None:
        self._fails.pop(ip, None)
