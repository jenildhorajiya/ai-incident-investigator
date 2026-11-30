"""Opt-in development identities and expiring signed sessions."""

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from time import time

OWNER = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}", re.ASCII)
SESSION_SECONDS = 3600
COOKIE = "incident_dev_session"


@dataclass(frozen=True, repr=False)
class DevSessions:
    accounts: dict[str, str]
    signing_key: bytes
    secure: bool

    @classmethod
    def from_env(cls) -> "DevSessions | None":
        if os.getenv("DASHBOARD_LIVE_ENABLED") != "1":
            return None
        try:
            accounts = json.loads(os.environ["DASHBOARD_DEV_ACCOUNTS"])
            secret = os.environ["DASHBOARD_SESSION_SECRET"].encode()
            if (
                not isinstance(accounts, dict)
                or not 1 <= len(accounts) <= 10
                or not all(
                    OWNER.fullmatch(owner)
                    and isinstance(token, str)
                    and 24 <= len(token) <= 256
                    for owner, token in accounts.items()
                )
                or len(secret) < 32
            ):
                return None
        except (ValueError, KeyError):
            return None
        return cls(accounts, secret, os.getenv("DASHBOARD_COOKIE_SECURE") == "1")

    def authenticate(self, owner: str, token: str) -> bool:
        expected = self.accounts.get(owner)
        matches = hmac.compare_digest((expected or "").encode(), token.encode())
        return expected is not None and matches

    def _signature(self, payload: str) -> str:
        return hmac.new(self.signing_key, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, owner: str) -> str:
        payload = f"{owner}.{int(time()) + SESSION_SECONDS}"
        return f"{payload}.{self._signature(payload)}"

    def owner(self, cookie: str) -> str | None:
        parts = cookie.split(".")
        if len(parts) != 3:
            return None
        owner, expiry, signature = parts
        if (
            owner not in self.accounts
            or not re.fullmatch(r"[0-9]{1,12}", expiry)
            or int(expiry) <= time()
            or not re.fullmatch(r"[0-9a-f]{64}", signature)
            or not hmac.compare_digest(self._signature(f"{owner}.{expiry}"), signature)
        ):
            return None
        return owner
