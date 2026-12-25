"""A broker's referral code brands the page as the broker's admin."""
import asyncio
from types import SimpleNamespace

from app.api.v1 import branding
from app.models.user import UserRole, UserStatus


def _patch(monkeypatch, owner):
    async def no_admin(code):
        return None

    async def broker(code):
        return SimpleNamespace(assigned_admin_id="a1")

    async def get(_id):
        return owner

    monkeypatch.setattr(branding, "_gate", lambda: None)
    monkeypatch.setattr(branding.branding_service, "find_admin_by_user_code", no_admin)
    monkeypatch.setattr(branding.branding_service, "find_broker_by_user_code", broker)
    monkeypatch.setattr(branding.User, "get", get)
    monkeypatch.setattr(branding.branding_service, "to_branding_payload", lambda a: {"admin": a is owner})


def test_broker_code_uses_admin_brand(monkeypatch):
    owner = SimpleNamespace(role=UserRole.ADMIN, status=UserStatus.ACTIVE)
    _patch(monkeypatch, owner)
    assert asyncio.run(branding.by_code("BRK92391537")).data == {"admin": True}


def test_broker_of_blocked_admin_404(monkeypatch):
    _patch(monkeypatch, SimpleNamespace(role=UserRole.ADMIN, status=UserStatus.BLOCKED))
    try:
        asyncio.run(branding.by_code("BRK1"))
        raise AssertionError("expected 404")
    except branding.HTTPException as e:
        assert e.status_code == 404
