"""Old broker links keep their network: a signup via ?ref=<closed broker>
goes to the admin it was converted into (else the broker's admin), never the
super-admin pool (BRK60639542 'Ansh Trade', converted to ADM11973635)."""
import pytest
from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient

from app.models.user import User, UserRole, UserStatus
from app.services.branding_service import resolve_signup_attribution


def _u(code, role, status=UserStatus.ACTIVE, **kw):
    # mongomock ignores the partial unique index on custom_domain, so every
    # test user gets its own (unused) domain; mobile unique per code.
    return User(user_code=code, email=f"{code.lower()}@x.test", mobile=("8" if code.startswith("ADM") else "7") + code[-9:],
                full_name=code, password_hash="x", role=role, status=status,
                custom_domain=f"{code.lower()}.test", **kw)


@pytest.mark.asyncio
async def test_closed_broker_links_route_to_their_admin():
    db = AsyncMongoMockClient()["attribution_test"]
    await init_beanie(database=db, document_models=[User])
    old_admin = _u("ADM00000001", UserRole.ADMIN); await old_admin.insert()
    new_admin = _u("ADM00000002", UserRole.ADMIN); await new_admin.insert()
    converted = _u("BRK00000001", UserRole.BROKER, UserStatus.CLOSED,
                   assigned_admin_id=old_admin.id, converted_to_admin_id=new_admin.id)
    await converted.insert()
    closed = _u("BRK00000002", UserRole.BROKER, UserStatus.CLOSED, assigned_admin_id=old_admin.id)
    await closed.insert()
    live = _u("BRK00000003", UserRole.BROKER, assigned_admin_id=old_admin.id)
    await live.insert()

    a, b, _, origin = await resolve_signup_attribution(request_host="hindenburgindia.live", referral_code="BRK00000001")
    assert (a, b, origin) == (new_admin.id, None, "BRANDED_REFERRAL")
    a, b, _, _ = await resolve_signup_attribution(request_host="hindenburgindia.live", referral_code="brk00000002")
    assert (a, b) == (old_admin.id, None)
    a, b, _, _ = await resolve_signup_attribution(request_host="hindenburgindia.live", referral_code="BRK00000003")
    assert (a, b) == (old_admin.id, live.id)                       # active broker unchanged
    a, b, _, origin = await resolve_signup_attribution(request_host="hindenburgindia.live", referral_code="BRK99999999")
    assert (a, b, origin) == (None, None, "PLATFORM")              # unknown code -> pool
