"""Authentication: JWT issuance and role-based dependencies.

Password gate backed by the ``app_users`` table (bcrypt), plus Entra sign-in
(see :mod:`api.oidc`). Tokens are signed HS256 JWTs carrying the username
(``sub``), the role, and — for Entra sign-ins — the Entra object ID, UPN and
display name so the personal view can filter to the signed-in person and the
UI can greet them by name.

Three dependencies gate routes: :func:`get_current_user` (any authenticated
user), :func:`require_admin` (administrators only) and :func:`require_org_view`
(may see organisation-wide data). Administering the app grants no reporting
data: an administrator sees *Your coaching* and the organisation pages only
when the organisation-view group also includes them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.config import settings
from shared.db import get_session
from shared.models import AppConfig, AppUser
from shared.security import verify_password

_ALGORITHM = "HS256"
_bearer = HTTPBearer(auto_error=False)


class CurrentUser(BaseModel):
    username: str
    role: str
    # Present only for Entra sign-ins. The password admin has no directory
    # identity, so there is no "me" to filter their data down to.
    oid: str | None = None
    upn: str | None = None
    # The Entra ``name`` claim. Absent for the password admin, and absent from
    # tokens issued before display names were carried — callers must cope with
    # None rather than assume it is set.
    display_name: str | None = None
    # Local password accounts only (see AppUser): the reporting view the account
    # was given, and who it stands in for on the personal pages. Read from the
    # database on every request, never from the token.
    view_scope: str | None = None
    persona_user_id: str | None = None
    @property
    def has_personal_view(self) -> bool:
        return bool(self.oid or self.upn)


def create_access_token(
    username: str,
    role: str,
    *,
    oid: str | None = None,
    upn: str | None = None,
    display_name: str | None = None,
) -> str:
    """Issue a signed JWT for the given user."""
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )
    payload: dict[str, object] = {"sub": username, "role": role, "exp": expire}
    if oid:
        payload["oid"] = oid
    if upn:
        payload["upn"] = upn
    if display_name:
        payload["name"] = display_name
    return jwt.encode(payload, settings.secret_key, algorithm=_ALGORITHM)


async def authenticate_user(
    session: AsyncSession, username: str, password: str
) -> AppUser | None:
    """Return the user when credentials are valid, else ``None``."""
    user = await session.scalar(
        select(AppUser).where(AppUser.username == username)
    )
    if user is None or not verify_password(password, user.password_hash):
        return None
    return user


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> CurrentUser:
    """Resolve and validate the bearer token into a :class:`CurrentUser`.

    A signed token can't be revoked, so what it claims is re-checked against
    the current state on every request:

    * a local password account must still exist, and its role comes from the
      database, not the token, so deleting or demoting it bites at once;
    * an Entra sign-in must still be in the report-access group, when one is
      set (membership is cached for a few minutes).
    """
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = jwt.decode(
            creds.credentials, settings.secret_key, algorithms=[_ALGORITHM]
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    username = payload.get("sub")
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token"
        )
    oid = payload.get("oid")
    role = payload.get("role", "viewer")
    view_scope = persona_user_id = None
    if oid:
        cfg = await session.get(AppConfig, 1)
        group_id = (cfg.report_access_group_id if cfg else None) or ""
        if group_id:
            from api.oidc import Principal, is_group_member

            principal = Principal(object_id=oid, name=username, groups=[])
            if not await is_group_member(principal, group_id, session):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="You are no longer in the group allowed to use this report.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
    else:
        account = await session.scalar(select(AppUser).where(AppUser.username == username))
        if account is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This account no longer exists.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        role = account.role
        view_scope = account.view_scope
        persona_user_id = account.persona_user_id
    return CurrentUser(
        username=username,
        role=role,
        oid=oid,
        upn=payload.get("upn"),
        display_name=payload.get("name"),
        view_scope=view_scope,
        persona_user_id=persona_user_id,
    )


async def is_admin(user: CurrentUser, session: AsyncSession) -> bool:
    """Whether this user administers the app.

    True for the local password account whose ``app_users`` row carries the
    admin role, and for members of the configured Entra admin group.

    Membership is evaluated per request rather than baked into the token, for
    the same reason :func:`can_view_org` does it: the group check is already
    cached for a few minutes, whereas a token lives for hours. Removing
    someone from the group should bite in minutes, not at next sign-in.

    Note the asymmetry with :func:`can_view_org`: an unset admin group grants
    admin to *nobody*. Administration has always been an explicit grant, so an
    empty field must fail closed rather than hand the keys to everyone who can
    sign in.
    """
    if user.role == "admin":
        return True

    cfg = await session.get(AppConfig, 1)
    return await _in_group(user, cfg.admin_group_id if cfg else None, session)


async def _demo_admin(user: CurrentUser, session: AsyncSession) -> bool:
    """The local admin account while demo data is loaded.

    Administration grants no reporting data, but someone evaluating the product
    signs in with the local account and has nothing else to look through. While
    the data is fictional, that account sees every page. The binding is written
    only by an explicit demo seed and cleared with the demo data.
    """
    if user.role != "admin" or user.oid:
        return False
    cfg = await session.get(AppConfig, 1)
    return bool(cfg and cfg.demo_persona_user_id)


async def _in_group(user: CurrentUser, group_id: str | None, session: AsyncSession) -> bool:
    """Membership of a configured group. A blank group admits nobody."""
    if not group_id or not user.oid:
        return False
    from api.oidc import Principal, is_group_member

    principal = Principal(object_id=user.oid, name=user.username, groups=[])
    return await is_group_member(principal, group_id, session)


def _local_view(user: CurrentUser) -> str | None:
    """The reporting view a local password account was given, if any.

    This is how an evaluation without Entra tries each experience: one password
    account per view (``user``, ``exec`` or ``org``), each standing in for a
    directory user. Entra sign-ins never carry it; their views come from groups.
    """
    if user.oid:
        return None
    return user.view_scope if user.view_scope in LOCAL_VIEWS else None


LOCAL_VIEWS = ("user", "exec", "org", "reader")


async def can_view_exec(user: CurrentUser, session: AsyncSession) -> bool:
    """Whether this user may see the executive pages.

    Those carry totals and trends only: no names, prompts or answers, and no
    department smaller than the configured minimum group size
    (:func:`api.metrics.min_group_size`, five by default). The
    executive-view group grants them, and so does the organisation view, which
    already sees more than they show. A blank executive group admits nobody
    beyond that.
    """
    if await can_view_org(user, session):
        return True
    if _local_view(user) == "exec":
        return True
    cfg = await session.get(AppConfig, 1)
    return await _in_group(user, cfg.exec_view_group_id if cfg else None, session)


async def personal_view_user_id(
    user: CurrentUser, session: AsyncSession
) -> str | None:
    """The directory user whose personal view this account may see, if any.

    Normally that is the signed-in person themselves, taken from the token's
    Entra object ID. Administrators are the exception: administering the app
    grants no reporting data, so an administrator sees *Your coaching* only when
    a reporting group (organisation or executive view) also includes them.

    The other exception is the local password account while demo data is
    loaded: it has no directory identity of its own, so it stands in for the
    seeded demo persona. Without that, the personal pages cannot be opened at
    all without Entra, and anyone evaluating the product never sees them.
    """
    if user.oid:
        if await is_admin(user, session) and not await can_view_exec(user, session):
            return None
        return user.oid
    # A local account given a view stands in for its own persona.
    if _local_view(user):
        return user.persona_user_id or None
    # Only the local administrator stands in for the persona. Any other local
    # account is left exactly as it was, because the binding exists so whoever
    # loaded the demo data can look at the pages it unlocks — not so that every
    # password account in the deployment inherits a fictional person.
    if user.role != "admin":
        return None
    cfg = await session.get(AppConfig, 1)
    return (cfg.demo_persona_user_id if cfg else None) or None


async def effective_role(user: CurrentUser, session: AsyncSession) -> str:
    """The role the UI should act on, after the admin group is considered.

    The token's own role claim is not enough: an Entra sign-in is always issued
    as a viewer, and admin is decided per request from group membership.
    """
    return "admin" if await is_admin(user, session) else user.role


async def require_admin(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CurrentUser:
    """Dependency that requires administrator rights."""
    if not await is_admin(user, session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required"
        )
    return user


async def can_view_org(user: CurrentUser, session: AsyncSession) -> bool:
    """Whether this user may see organisation-wide data.

    Membership of the configured organisation-view group decides it, for
    administrators too: running the app and reading people's Cowork tasks are
    separate permissions. (Whoever controls Entra can still add themselves to
    the group; the documentation says so.)

    Membership is evaluated per request rather than baked into the token on
    purpose: the group check is already cached for a few minutes, whereas a
    token lives for hours. Revoking someone's access should bite in minutes,
    not at next sign-in.

    A blank group admits nobody. Organisation pages show individuals' prompts,
    so an unset field must fail closed rather than open them to everyone who
    can sign in.
    """
    if await _demo_admin(user, session):
        return True
    if _local_view(user) in ("org", "reader"):
        return True
    cfg = await session.get(AppConfig, 1)
    return await _in_group(user, cfg.org_view_group_id if cfg else None, session)


async def can_read_prompts(user: CurrentUser, session: AsyncSession) -> bool:
    """Whether this user may read other people's prompt and response text.

    A separate permission from the organisation view (issue #4): the
    organisation view shows scores, labels, use cases and the de-identified
    summary and tip, but not what people typed or what Copilot answered. The
    prompt-reader group adds that, and text search. It needs the organisation
    view as well, so it can only widen what an organisation viewer sees.

    A blank group admits nobody. The local administrator standing in for the
    demo persona reads demo text, and a local evaluation account given the
    ``reader`` view does too.
    """
    if not await can_view_org(user, session):
        return False
    if await _demo_admin(user, session):
        return True
    if _local_view(user) == "reader":
        return True
    cfg = await session.get(AppConfig, 1)
    return await _in_group(user, cfg.prompt_reader_group_id if cfg else None, session)


async def require_exec_view(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CurrentUser:
    """Dependency for the executive pages (totals and trends, no individuals)."""
    if not await can_view_exec(user, session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Executive reporting is limited to an approved group. "
                "Ask your administrator if you need access."
            ),
        )
    return user


async def require_org_view(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CurrentUser:
    """Dependency for organisation-wide endpoints."""
    if not await can_view_org(user, session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Organisation-wide reporting is limited to an approved group. "
                "Ask your administrator if you need access."
            ),
        )
    return user


__all__ = [
    "CurrentUser",
    "authenticate_user",
    "can_read_prompts",
    "can_view_exec",
    "can_view_org",
    "create_access_token",
    "effective_role",
    "get_current_user",
    "get_session",
    "is_admin",
    "personal_view_user_id",
    "require_admin",
    "require_exec_view",
    "require_org_view",
]
