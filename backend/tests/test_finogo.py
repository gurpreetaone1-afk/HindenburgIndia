"""FinoGo: AES-256-ECB payload (16-digit key null-padded, PKCS7) and the
status verdict that decides a credit."""
import base64
import json
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.services import finogo_service as fg

KEY = "1234567890123456"


def test_payload_decrypts_with_null_padded_key():
    body = {"amount": "300.00", "mobile": "9999999999", "client_txn_id": "HB1"}
    raw = base64.b64decode(fg.encrypt(body, KEY))
    d = Cipher(algorithms.AES(KEY.encode() + b"\0" * 16), modes.ECB()).decryptor()  # noqa: S305
    u = padding.PKCS7(128).unpadder()
    assert json.loads(u.update(d.update(raw) + d.finalize()) + u.finalize()) == body


def test_paid_problem():
    def verdict(status, amount):
        return fg.paid_problem({"status": status, "amount": amount}, want=Decimal("300"))

    assert verdict("SUCCESS", 300) is None
    assert verdict("PENDING", 300) == "status pending"
    assert verdict("FAILED", 300) == "status failed"
    assert verdict("SUCCESS", 299) == "paid less than the deposit"


def test_amount_limits_and_creds():
    with pytest.raises(fg.FinoGoError):
        fg.check_amount(Decimal("299"))
    fg.check_amount(Decimal("300"))
    def admin(sk):
        return type("A", (), {"finogo_public_key": "FNG_PK_1", "finogo_private_key": sk})()

    assert fg.creds_of(admin(KEY)) == ("FNG_PK_1", KEY)
    assert fg.creds_of(admin("")) is None


async def test_reconcile_also_rechecks_rejected(monkeypatch):
    # FinoGo can confirm hours late, after the admin rejected the deposit:
    # the poll must still look at REJECTED rows so credit_paid can revive them.
    from app.models.transaction import DepositRequest

    seen = {}

    class _Q:
        async def to_list(self):
            return []

    def fake_find(flt):
        seen.update(flt)
        return _Q()

    monkeypatch.setattr(DepositRequest, "find", fake_find)
    assert await fg.reconcile_deposits() == 0
    assert set(seen["status"]["$in"]) == {"PENDING", "REJECTED"}
    assert seen["idempotency_key"] == {"$regex": "^finogo:"}
