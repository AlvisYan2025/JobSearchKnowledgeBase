"""Sign-in for the dashboard.

The cookie is the API key itself. It is HttpOnly, limited to ``/app``, and checked
on every page through the same authentication the API uses. It is never written
into a page or a log line.
"""

from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from jobkb.config import Settings
from jobkb.core.errors import NotFoundError, UnauthorizedError
from jobkb.core.security import Principal, Scope
from jobkb.modules.identity.models import User
from jobkb.modules.identity.service import IdentityService

COOKIE_NAME = "jobkb_app"
COOKIE_PATH = "/app"
# Longer than any key this service issues. Anything past it is rejected unlogged.
_MAX_KEY_LENGTH = 500


class LoginRequired(Exception):
    """A page was opened without a usable key. The handler redirects to the form."""

    def __init__(self, *, clear_cookie: bool = False) -> None:
        super().__init__("login required")
        self.clear_cookie = clear_cookie


@dataclass(frozen=True)
class Viewer:
    """Who is looking, resolved from the cookie. Holds no copy of the key."""

    principal: Principal
    user: User


def read_cookie(request: Request) -> str | None:
    raw = request.cookies.get(COOKIE_NAME, "")
    if not raw or len(raw) > _MAX_KEY_LENGTH:
        return None
    return raw


def set_session_cookie(response: Response, raw_key: str, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        raw_key,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
    )


async def viewer_from_cookie(request: Request, session: AsyncSession) -> Viewer:
    """Authenticate the cookie. Raises ``LoginRequired`` when it is missing or dead."""
    raw_key = read_cookie(request)
    if raw_key is None:
        raise LoginRequired()

    identity = IdentityService(session)
    try:
        principal = await identity.authenticate(raw_key)
    except UnauthorizedError:
        raise LoginRequired(clear_cookie=True) from None
    if not principal.has(Scope.READ):
        raise LoginRequired(clear_cookie=True)

    try:
        user = await identity.get_user(principal.user_id)
    except NotFoundError:
        raise LoginRequired(clear_cookie=True) from None
    return Viewer(principal=principal, user=user)
