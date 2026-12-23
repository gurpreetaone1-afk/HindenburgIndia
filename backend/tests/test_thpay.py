"""THPay: signing per the doc's Java sample, and a deposit settles only on the
query answer - paid credits exactly what arrived, failed rejects, timed out
stays pending.

    cd backend && .venv/bin/python -m pytest -q tests/test_thpay.py
"""
from __future__ import annotations

import hashlib
import types
from decimal import Decimal

from app.services import thpay_service as th
from app.services import univepay_service
from app.utils.decimal_utils import to_decimal128


def test_sign_matches_the_java_sample():
    f = {"mchId": "10000", "amount": 300000, "mchOrderNo": "HB1", "notifyUrl": "https://x/n",
         "returnUrl": "", "param1": None, "productId": "3021"}
    raw = "amount=300000&mchId=10000&mchOrderNo=HB1&notifyUrl=https://x/n&productId=3021&secretKey=ABC123"
    assert th.sign(f, "abc123") == hashlib.md5(raw.encode()).hexdigest().upper()
    assert th.sign({**f, "sign": "X"}, "ABC123") == th.sign(f, "ABC123")


def test_routes_only_inside_thpay_band():
    # ₹4,000 .. THPay's ₹20,000 per-order cap -> THPay; smaller and bigger -> Univepay.
    assert [th.routes(Decimal(a)) for a in (3999, 4000, 20000, 20001, 40000)] == [
        False, True, True, False, False,
    ]
    # Per-admin start (ShareBzaar: ₹10,000 and up, rest on SOLPay).
    assert [th.routes(Decimal(a), 10000) for a in (9999, 10000, 20000, 20001)] == [
        False, True, True, False,
    ]


def test_paid_rupees_prefers_paid_amount():
    assert th._paid_rupees({"paidAmount": 299950, "amount": 300000}) == Decimal("2999.50")
    assert th._paid_rupees({"paidAmount": 0, "realAmount": 300012, "amount": 300000}) == Decimal("3000.12")
    assert th._paid_rupees({}) is None


async def test_settle(monkeypatch):
    done: list = []

    async def fake_credit(req, utr, *, narration, tag):
        done.append((utr, Decimal(str(req.amount)), narration))
        return "credited"

    async def fake_reject(_req, reason):
        done.append(reason)
        return "marked failed"

    class _Coll:
        async def update_one(self, *_a, **_k):
            return None

    monkeypatch.setattr(univepay_service, "credit_paid", fake_credit)
    monkeypatch.setattr(univepay_service, "reject_failed", fake_reject)
    from app.models.transaction import DepositRequest

    monkeypatch.setattr(DepositRequest, "get_motor_collection", classmethod(lambda cls: _Coll()))

    def req():
        return types.SimpleNamespace(id="x", amount=to_decimal128(Decimal("3000")))

    assert await th._settle(req(), {"status": 3}, "HB1") == "status 3"
    assert await th._settle(req(), {"status": 0}, "HB1") == "status 0"
    assert done == []
    assert await th._settle(req(), {"status": 2}, "HB1") == "marked failed"
    assert await th._settle(req(), {"status": 1, "paidAmount": 300000, "utr": "U1"}, "HB1") == "credited"
    paid_less = {"status": 1, "paidAmount": 299950, "payOrderId": "P9"}
    assert await th._settle(req(), paid_less, "HB2") == "credited"
    assert done[0] == "Payment failed at THPay"
    assert done[1] == ("THPAY-U1", Decimal("3000"), "Deposit via THPay (order HB1)")
    assert done[2] == ("THPAY-P9", Decimal("2999.50"), "Deposit via THPay (order HB2, ordered ₹3,000.00)")
