"""Authentication (who are you?) and authorisation (what may you do?).

The browser logs in with Supabase Auth and sends the access token (a JWT) in
`Authorization: Bearer <token>`. We ask Supabase Auth to verify that token, then
read the user's role from the `profiles` table. The role in the database is the
only source of truth - nothing sent by the browser is trusted.
"""
import logging
from dataclasses import dataclass

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from supabase_auth.errors import AuthError, AuthRetryableError

from app.db import get_db

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    id: str
    email: str | None
    full_name: str
    phone: str | None
    ward: str | None
    role: str
    is_incident_officer: bool
    created_at: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_officer(self) -> bool:
        return self.role == "admin" and self.is_incident_officer


def _unauthorised(message: str) -> HTTPException:
    return HTTPException(401, message, headers={"WWW-Authenticate": "Bearer"})


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db=Depends(get_db),
) -> CurrentUser:
    if credentials is None:
        raise _unauthorised("Not logged in")

    try:
        response = db.auth.get_user(credentials.credentials)
    except (AuthRetryableError, httpx.HTTPError):
        logger.exception("Could not reach Supabase Auth")
        raise HTTPException(503, "Authentication service is unavailable, try again")
    except AuthError:
        raise _unauthorised("Your session is invalid or has expired")
    if response is None or response.user is None:
        raise _unauthorised("Your session is invalid or has expired")

    user = response.user
    rows = db.table("profiles").select("*").eq("id", str(user.id)).limit(1).execute().data
    if not rows:
        raise HTTPException(403, "No profile exists for this account. "
                                 "Check that the database migration has been run.")
    profile = rows[0]
    return CurrentUser(
        id=profile["id"],
        email=user.email,
        full_name=profile.get("full_name") or "",
        phone=profile.get("phone"),
        ward=profile.get("ward"),
        role=profile["role"],
        is_incident_officer=bool(profile.get("is_incident_officer")),
        created_at=profile["created_at"],
    )


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(403, "Only BBMP officials can do this")
    return user


def require_officer(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_officer:
        raise HTTPException(403, "Only authorised incident officers can do this")
    return user
