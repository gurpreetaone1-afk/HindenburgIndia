"""Client accounts are per login site: one email can hold an account with each
admin, an account never signs in on another admin's site, and moves refuse to
put two accounts for one login on a site (user_service "Login sites")."""

import pytest
from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient

from app.core.config import settings
from app.core.exceptions import ConflictError, TokenInvalidError, WrongSiteError
from app.models.user import User, UserRole, UserSegment, UserStatus
from app.models.wallet import Wallet
from app.services import auth_service, user_service


async def _admin(code: str, domain: str | None) -> User:
    a = User(
        user_code=code, email=f"{code.lower()}@staff.in", mobile=f"9{code[-9:]}", password_hash="x",
        full_name=code, role=UserRole.ADMIN, status=UserStatus.ACTIVE,
        custom_domain=domain, custom_domain_status="READY" if domain else None,
    )
    await a.insert()
    return a


async def _client(admin: User | None, email: str = "ravi@gmail.com", mobile: str = "9876543210") -> User:
    return await user_service.create_user(
        email=email, mobile=mobile, password="Secret@123", full_name="Ravi",
        assigned_admin_id=admin.id if admin else None,
    )


@pytest.mark.asyncio
async def test_login_sites(monkeypatch):
    monkeypatch.setattr(settings, "BRANDING_ENABLED", True)
    db = AsyncMongoMockClient()["t"]
    await init_beanie(database=db, document_models=[User, Wallet, UserSegment], skip_indexes=True)

    a = await _admin("ADM00000001", "angelfx.live")
    b = await _admin("ADM00000002", "sharebzaar.site")
    c = await _admin("ADM00000003", None)  # no domain → platform site

    ua = await _client(a)
    ub = await _client(b)  # same email + mobile, other admin: allowed
    uc = await _client(c)  # platform site
    for owner in (a, None):  # again on A's site / again on the platform site
        with pytest.raises(ConflictError):
            await _client(owner)
    with pytest.raises(ConflictError):  # staff stay globally unique
        await user_service.create_user(email="ravi@gmail.com", mobile="9000000009", password="x" * 8,
                                       full_name="S", role=UserRole.ADMIN)

    # Each site sees only its own account (by email, mobile or code).
    assert [u.id for u in await user_service.find_for_login("RAVI@gmail.com", a.id)] == [ua.id]
    assert [u.id for u in await user_service.find_for_login("9876543210", b.id)] == [ub.id]
    assert [u.id for u in await user_service.find_for_login("ravi@gmail.com", None)] == [uc.id]
    assert await user_service.find_for_login(ua.user_code, b.id) == []
    assert [u.id for u in await user_service.find_for_login("adm00000001@staff.in", b.id)] == [a.id]

    # Platform / APK login of a domain-only account points to its domain —
    # only with the right password.
    solo = await _client(a, email="only@a.in", mobile="9111111111")
    await auth_service._point_to_own_site("only@a.in", "wrong-pass")
    with pytest.raises(WrongSiteError, match="angelfx.live"):
        await auth_service._point_to_own_site("only@a.in", "Secret@123")

    # Sessions only refresh on their own site.
    await auth_service.assert_client_site(solo, a.id)
    for site in (b.id, None):
        with pytest.raises(TokenInvalidError):
            await auth_service.assert_client_site(solo, site)
    await auth_service.assert_client_site(uc, None)

    # Moves: refused when the destination site already has the login.
    with pytest.raises(ConflictError, match=ub.user_code):
        await user_service.ensure_site_free([solo, ua], b.id)
    await user_service.ensure_site_free([solo], b.id)  # only@a.in is free on B
    with pytest.raises(ConflictError):  # disconnecting A's domain → platform site has ravi
        await user_service.ensure_site_free([ua, solo], None)
