"""Who is calling? Supabase signs a token at login; this file checks it."""
import asyncio
import time
import uuid
from dataclasses import dataclass

import httpx
import jwt
from fastapi import Depends, Header, HTTPException

from . import db
from .config import settings

LOCAL_SECRET = "local-development-only-secret-not-used-in-production"
_jwks: jwt.PyJWKClient | None = None


@dataclass
class User:
    id: uuid.UUID
    role: str
    human: bool

    @property
    def is_admin(self) -> bool:
        return self.role in ("admin", "judge")


def _decode(token: str) -> dict:
    global _jwks
    options = {"require": ["exp", "sub"]}
    if settings.is_local:
        return jwt.decode(token, LOCAL_SECRET, ["HS256"], audience="authenticated", options=options)
    issuer = f"{settings.supabase_url}/auth/v1"
    if jwt.get_unverified_header(token).get("alg") == "HS256":
        if not settings.supabase_jwt_secret:
            raise jwt.InvalidTokenError("HS256 tokens are not enabled")
        key, algorithms = settings.supabase_jwt_secret, ["HS256"]
    else:
        _jwks = _jwks or jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", cache_keys=True)
        key, algorithms = _jwks.get_signing_key_from_jwt(token).key, ["ES256", "RS256"]
    return jwt.decode(
        token, key, algorithms, audience="authenticated", issuer=issuer, options=options
    )


async def current_user(authorization: str = Header(default="")) -> User:
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "Please log in.")
    try:
        claims = await asyncio.to_thread(_decode, token)
        user_id = uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "Your login has expired. Please log in again.") from None

    email = (claims.get("email") or "").lower()
    # Emails are only compared, never stored.
    role = (
        "admin" if email in settings.admin_emails
        else "judge" if email in settings.judge_emails
        else "user"
    )
    row = await db.pool.fetchrow(
        """insert into users (id, role) values ($1, $2)
           on conflict (id) do update set role = excluded.role
           returning human_until > now() as human""",
        user_id, role,
    )
    human = bool(row["human"]) or not settings.turnstile_secret or role != "user"
    return User(user_id, role, human)


async def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "This page is for the Alumnx team.")
    return user


async def verify_human(user: User, token: str) -> bool:
    """Ask Cloudflare whether the browser passed the human check; remember it for 12 hours."""
    async with httpx.AsyncClient(timeout=10) as client:
        reply = await client.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": settings.turnstile_secret, "response": token},
        )
    if not reply.json().get("success"):
        return False
    await db.pool.execute(
        "update users set human_until = now() + interval '12 hours' where id = $1", user.id
    )
    return True


def local_token(email: str) -> str:
    """Login for local development and tests. Refused outside APP_ENV=local."""
    if not settings.is_local:
        raise HTTPException(404)
    subject = str(uuid.uuid5(uuid.NAMESPACE_DNS, email))
    claims = {"sub": subject, "email": email, "aud": "authenticated", "exp": time.time() + 86400}
    return jwt.encode(claims, LOCAL_SECRET, "HS256")
