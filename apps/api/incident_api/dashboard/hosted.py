"""Hosted GitHub identity, browser state, and revocable PostgreSQL sessions."""

import base64
import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx
import psycopg
from fastapi import Request, Response
from pydantic import BaseModel, Field

from .auth import SESSION_SECONDS
from .store import DashboardStore, hosted_dsn

AUTH_COOKIE = "__Host-incident_session"
FLOW_COOKIE = "__Host-incident_oauth"
CALLBACK = "/api/live/oauth/callback"
TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)


def hosted_mode() -> bool:
    return os.getenv("DASHBOARD_HOSTED") == "1"


def live_enabled() -> bool:
    return os.getenv("DASHBOARD_LIVE_ENABLED") == "1"


def public_origin() -> str:
    origin = os.environ["DASHBOARD_PUBLIC_ORIGIN"].rstrip("/")
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Expected a public HTTPS origin")
    return origin


class OAuthError(Exception):
    """A safe OAuth failure with no upstream response details."""


class GitHubProfile(BaseModel):
    id: int = Field(gt=0, strict=True)
    login: str = Field(pattern=r"^[A-Za-z0-9-]{1,39}$")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


@dataclass(frozen=True, repr=False)
class HostedSessions:
    origin: str
    client_id: str
    client_secret: str
    allowed_ids: frozenset[int]
    store: DashboardStore
    transport: httpx.AsyncBaseTransport | None = None

    @classmethod
    def from_env(cls) -> "HostedSessions | None":
        if not hosted_mode():
            return None
        try:
            identities = frozenset(
                map(int, os.environ["DASHBOARD_GITHUB_USER_IDS"].split(","))
            )
            client_id = os.environ["GITHUB_OAUTH_CLIENT_ID"]
            secret = os.environ["GITHUB_OAUTH_CLIENT_SECRET"]
            dsn = os.environ["DATABASE_URL"]
            if (
                not all((identities, client_id, secret, dsn))
                or min(identities) < 1
                or len(os.getenv("DASHBOARD_PROXY_SECRET", "")) < 32
            ):
                return None
            return cls(
                public_origin(),
                client_id,
                secret,
                identities,
                DashboardStore(hosted_dsn(dsn)),
            )
        except (KeyError, ValueError, psycopg.Error):
            return None

    def authorize(self) -> tuple[str, str]:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(32)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        query = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.origin + CALLBACK,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "allow_signup": "false",
            }
        )
        return (
            "https://github.com/login/oauth/authorize?" + query,
            f"{state}.{verifier}",
        )

    async def exchange(self, code: str, state: str, flow: str) -> GitHubProfile:
        expected, _, verifier = flow.partition(".")
        if (
            not TOKEN_FORMAT.fullmatch(state)
            or not TOKEN_FORMAT.fullmatch(verifier)
            or not hmac.compare_digest(state, expected)
            or not (1 <= len(code) <= 256)
        ):
            raise OAuthError("invalid_state")
        try:
            async with httpx.AsyncClient(
                timeout=5,
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
                headers={"Accept": "application/json"},
            ) as client:
                response = await client.post(
                    "https://github.com/login/oauth/access_token",
                    data={
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "code": code,
                        "code_verifier": verifier,
                        "redirect_uri": self.origin + CALLBACK,
                    },
                )
                response.raise_for_status()
                token = response.json()["access_token"]
                if not isinstance(token, str) or not re.fullmatch(
                    r"[A-Za-z0-9_]{1,256}", token
                ):
                    raise ValueError("Invalid provider token")
                response = await client.get(
                    "https://api.github.com/user",
                    headers={"Authorization": "Bearer " + token},
                )
                response.raise_for_status()
                profile = GitHubProfile.model_validate(response.json())
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
            raise OAuthError("provider_unavailable") from error
        if profile.id not in self.allowed_ids:
            raise OAuthError("access_denied")
        return profile

    async def identity(self, request: Request) -> tuple[str, str] | None:
        token = request.cookies.get(AUTH_COOKIE, "")
        if not TOKEN_FORMAT.fullmatch(token):
            return None
        row = await self.store.read_login(digest(token))
        if row and row[0] in self.allowed_ids:
            return f"github:{row[0]}", row[1]
        return None

    async def issue(
        self,
        request: Request,
        response: Response,
        profile: GitHubProfile,
    ) -> None:
        previous = request.cookies.get(AUTH_COOKIE, "")
        token = secrets.token_urlsafe(32)
        await self.store.write_login(
            digest(token),
            profile.id,
            profile.login,
            SESSION_SECONDS,
            previous=digest(previous) if TOKEN_FORMAT.fullmatch(previous) else None,
        )
        response.set_cookie(
            AUTH_COOKIE,
            token,
            max_age=SESSION_SECONDS,
            path="/",
            httponly=True,
            secure=True,
            samesite="lax",
        )

    async def revoke(self, request: Request, response: Response) -> None:
        token = request.cookies.get(AUTH_COOKIE, "")
        if TOKEN_FORMAT.fullmatch(token):
            await self.store.revoke_login(digest(token))
        response.delete_cookie(
            AUTH_COOKIE,
            path="/",
            httponly=True,
            secure=True,
            samesite="lax",
        )
