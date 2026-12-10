"""SOLPay: sign follows the docs' sorted key=value&...&secret= rule; a callback
credits only with a valid sign AND a Success status answer, never short."""
import hashlib
from decimal import Decimal

import pytest
from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient

from app.models.transaction import DepositRequest
from app.models.user import User, UserRole
from app.services import solpay_service as s
from app.services import univepay_service
from app.utils.decimal_utils import to_decimal128


def test_sign_rule():
    fields = {"merchantOrderNo": "O1", "key": "K", "amount": 1000, "utr": "", "payTime": None, "sign": "x"}
    raw = "amount=1000&key=K&merchantOrderNo=O1&secret=S"  # sorted, empty/None/sign skipped
    assert s.sign(fields, "S") == hashlib.md5(raw.encode()).hexdigest()


def test_paid_problem():
    want = Decimal("1000")
    assert s.paid_problem({"orderStatus": "Success", "amount": 1000}, want=want) is None
    assert s.paid_problem({"orderStatus": "Success", "amount": 900}, want=want) == "paid less than the deposit"
    assert s.paid_problem({"orderStatus": "Pending", "amount": 1000}, want=want) == "status pending"
    assert s.paid_problem({"orderStatus": "Fail", "amount": 1000}, want=want) == "status fail"
    with pytest.raises(s.SolPayError):
        s.check_amount(Decimal("500.50"))


@pytest.mark.asyncio
async def test_notify_needs_sign_then_credits(monkeypatch):
    db = AsyncMongoMockClient()["solpay_test"]
    await init_beanie(database=db, document_models=[User, DepositRequest])
    admin = User(user_code="ADM00000008", email="a@x.test", mobile="8000000008", full_name="A",
                 password_hash="x", role=UserRole.ADMIN, custom_domain="a8.test",
                 solpay_key="K1", solpay_secret="sec")
    await admin.insert()
    user = User(user_code="CL00000008", email="u@x.test", mobile="7000000008", full_name="U",
                password_hash="x", role=UserRole.CLIENT, custom_domain="u8.test", assigned_admin_id=admin.id)
    await user.insert()
    await DepositRequest(user_id=user.id, amount=to_decimal128(Decimal("1000")), idempotency_key="solpay:HB1").insert()

    async def fake_status(order, *, key, secret):
        assert (key, secret) == ("K1", "sec")
        return {"merchantOrderNo": order, "orderNo": "P1", "amount": 1000, "orderStatus": "Success", "utr": "U1"}

    credits = []

    async def fake_credit(req, utr, *, narration, tag):
        credits.append(utr)
        return "credited"

    monkeypatch.setattr(s, "check_status", fake_status)
    monkeypatch.setattr(univepay_service, "credit_paid", fake_credit)

    body = {"merchantOrderNo": "HB1", "orderNo": "P1", "amount": 1000, "orderStatus": "Success", "utr": "U1"}
    assert await s.handle_notify({**body, "sign": "0" * 32}) == "bad sign"
    assert await s.handle_notify({**body, "merchantOrderNo": "HB-x", "sign": "0" * 32}) == "unknown order"
    assert credits == []
    assert await s.handle_notify({**body, "sign": s.sign(body, "sec")}) == "credited"
    assert credits == ["SOLPAY-U1"]
