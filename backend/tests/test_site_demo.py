"""Try Demo on an admin's domain opens that admin's own demo ID; elsewhere the
shared platform demo. Demo IDs can't get a password change or 2FA."""

import pytest
from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient
from starlette.requests import Request

from app.api.v1.user import auth as auth_api
from app.core.exceptions import ValidationFailedError
from app.models.user import User, UserRole, UserStatus
from app.services import auth_service


def _req(origin: str | None) -> Request:
    headers = [(b"origin", origin.encode())] if origin else []
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers, "client": ("1.2.3.4", 1)}
    return Request(scope)


async def _user(code: str, email: str, **kw) -> User:
    u = User(user_code=code, email=email, mobile=f"9{code[-9:]}", password_hash="x", full_name=code,
             status=UserStatus.ACTIVE, **kw)
    await u.insert()
    return u


@pytest.mark.asyncio
async def test_site_demo(monkeypatch):
    async def _no_cache(*a, **k):
        return None

    monkeypatch.setattr(auth_service, "cache_set", _no_cache)
    await init_beanie(database=AsyncMongoMockClient()["t"], document_models=[User], skip_indexes=True)

    shared = await _user("CL00000001", "demo@demo.com", role=UserRole.CLIENT, is_demo=True)
    a = await _user("ADM00000001", "a@staff.in", role=UserRole.ADMIN, custom_domain="bullstreet.in")
    b = await _user("ADM00000002", "b@staff.in", role=UserRole.ADMIN, custom_domain="tradeglobal.in")
    own = await _user("CL00000002", "bs@gmail.com", role=UserRole.CLIENT, is_demo=True,
                      assigned_admin_id=a.id)
    await _user("CL00000003", "real@gmail.com", role=UserRole.CLIENT, assigned_admin_id=b.id)  # not a demo

    async def who(origin):
        return (await auth_api.demo_login(_req(origin))).data.user.id

    assert await who("https://bullstreet.in") == str(own.id)  # the admin's own demo ID
    assert await who("https://tradeglobal.in") == str(shared.id)  # admin without one
    assert await who(None) == str(shared.id)  # platform / APK

    own.status = UserStatus.BLOCKED
    await own.save()
    assert await who("https://bullstreet.in") == str(shared.id)  # blocked demo ID is skipped

    with pytest.raises(ValidationFailedError):
        auth_api._no_demo(own)
    auth_api._no_demo(a)  # a normal account may change password / 2FA
