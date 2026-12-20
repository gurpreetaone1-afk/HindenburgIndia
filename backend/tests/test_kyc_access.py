"""KYC is visible only under a sub-admin the super-admin enabled it for.

    cd backend && .venv/bin/python -m pytest -q tests/test_kyc_access.py
"""
import asyncio
from types import SimpleNamespace
from typing import Any

from app.api.v1.user.kyc import id_type_of
from app.models.kyc import KycIdProofType
from app.models.user import UserRole
from app.services import user_service


def _u(role, kyc=None, admin_id=None) -> Any:
    perms = None if kyc is None else SimpleNamespace(kyc=kyc)
    return SimpleNamespace(role=role, admin_permissions=perms, assigned_admin_id=admin_id)


def test_kyc_enabled_for(monkeypatch):
    db = {"on": _u(UserRole.ADMIN, True), "off": _u(UserRole.ADMIN, False)}

    async def get(i):
        return db.get(i)

    monkeypatch.setattr(user_service.User, "get", get)

    def on(u):
        return asyncio.run(user_service.kyc_enabled_for(u))

    assert on(_u(UserRole.SUPER_ADMIN))
    assert on(db["on"]) and not on(db["off"])
    assert on(_u(UserRole.CLIENT, admin_id="on"))
    assert on(_u(UserRole.BROKER, admin_id="on"))
    assert not on(_u(UserRole.CLIENT, admin_id="off"))
    assert not on(_u(UserRole.BROKER, admin_id="off"))
    assert not on(_u(UserRole.CLIENT))  # super-admin pool


def test_id_type_of():
    assert id_type_of("ABCDE1234F") == KycIdProofType.PAN
    assert id_type_of("234567890124") == KycIdProofType.AADHAAR
    assert id_type_of("234567890123") is None  # Verhoeff fails
    assert id_type_of("ABCDE1234") is None
    assert id_type_of("") is None
