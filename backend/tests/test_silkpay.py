"""SilkPay: signatures match the merchant docs; a callback credits only with
a valid sign AND a paid query answer, never short payments."""
from decimal import Decimal

import pytest
from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient

from app.models.transaction import DepositRequest
from app.models.user import User, UserRole
from app.services import silkpay_service as s
from app.services import univepay_service
from app.utils.decimal_utils import to_decimal128


def test_signatures_match_docs():
    S = "example-secret"  # the docs' worked examples
    assert s.sign("DEMO-MID", "IN-1001", "100.00", 1700000000000, secret=S) == "b5854357178fd7454b2c7800aee2c3a7"
    assert s.sign("DEMO-MID", "IN-1001", 1700000000000, secret=S) == "5472abcea883ecce807255cb4e9938a5"
    assert s.sign("100.00", "DEMO-MID", "IN-1001", 1700000000000, secret=S) == "14573d377aeca430c3d470611d220e63"


def test_paid_problem():
    want = Decimal("1000")
    assert s.paid_problem({"status": 1, "amount": "1000.00"}, want=want) is None
    assert s.paid_problem({"status": 3, "amount": "1200.00"}, want=want) is None
    assert s.paid_problem({"status": 3, "amount": "900.00"}, want=want) == "paid less than the deposit"
    assert s.paid_problem({"status": 0, "amount": "0.00"}, want=want) == "status 0"
    assert s.paid_problem({"status": 2, "amount": "0.00"}, want=want) == "status 2"


@pytest.mark.asyncio
async def test_notify_needs_sign_then_credits(monkeypatch):
    db = AsyncMongoMockClient()["silkpay_test"]
    await init_beanie(database=db, document_models=[User, DepositRequest])
    admin = User(user_code="ADM00000009", email="a@x.test", mobile="8000000009", full_name="A",
                 password_hash="x", role=UserRole.ADMIN, custom_domain="a.test",
                 silkpay_mid="M1", silkpay_secret="sec")
    await admin.insert()
    user = User(user_code="CL00000009", email="u@x.test", mobile="7000000009", full_name="U",
                password_hash="x", role=UserRole.CLIENT, custom_domain="u.test", assigned_admin_id=admin.id)
    await user.insert()
    await DepositRequest(user_id=user.id, amount=to_decimal128(Decimal("1000")), idempotency_key="silkpay:HB1").insert()

    async def fake_status(order, *, mid, secret):
        assert (mid, secret) == ("M1", "sec")
        return {"mId": "M1", "mOrderId": order, "amount": "1000.00", "status": 1, "utr": "U1", "payOrderId": "P1"}

    credits = []

    async def fake_credit(req, utr, *, narration, tag):
        credits.append(utr)
        return "credited"

    monkeypatch.setattr(s, "check_status", fake_status)
    monkeypatch.setattr(univepay_service, "credit_paid", fake_credit)

    body = {"mId": "M1", "mOrderId": "HB1", "amount": "1000.00", "timestamp": 1, "status": 1}
    assert await s.handle_notify({**body, "sign": "0" * 32}) == "bad sign"
    assert await s.handle_notify({**body, "mOrderId": "HB-unknown", "sign": "0" * 32}) == "unknown order"
    assert credits == []
    assert await s.handle_notify({**body, "sign": s.sign("1000.00", "M1", "HB1", 1, secret="sec")}) == "credited"
    assert credits == ["SILKPAY-U1"]
