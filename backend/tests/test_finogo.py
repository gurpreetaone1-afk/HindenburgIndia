"""FinoGo: AES-256-ECB payload (16-digit key null-padded, PKCS7) and the
status verdict that decides a credit."""
import base64
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.services import finogo_service as fg
from app.utils.time_utils import now_utc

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


async def test_create_retries_only_when_finogo_is_busy(monkeypatch):
    busy = {"status": "error",
            "message": "no payment system found with such params or payment system is disabled"}
    ok = {"status": "success", "order_id": "FNG_1", "payment_url": "https://pay/x"}
    answers, refs = [], []

    async def fake_post(path, data, ref, **kw):
        refs.append(ref)
        return answers.pop(0)

    monkeypatch.setattr(fg, "_post", fake_post)
    monkeypatch.setattr(fg, "RETRY_GAP_S", 0)

    async def create():
        return await fg.create_payin(Decimal("1000"), public_key="FNG_PK_1", private_key=KEY, mobile="")

    answers[:] = [busy, busy, ok]
    got = await create()
    assert got["payment_url"] == "https://pay/x" and got["order_id"] == refs[-1]
    assert len(set(refs)) == 3  # a fresh client_txn_id per try
    answers[:] = [busy, busy, busy]
    with pytest.raises(fg.FinoGoError, match="busy"):
        await create()
    # Any other refusal is final: no retry.
    answers[:] = [{"status": "error", "message": "Invalid public key"}]
    with pytest.raises(fg.FinoGoError, match="Invalid public key"):
        await create()
    assert answers == []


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


BANK = SimpleNamespace(
    account_number="50100482917364", ifsc="hdfc0004120", holder="A Mehta", name="HDFC", upi_id=None
)


def test_payout_problem():
    assert fg.payout_problem(Decimal("1000"), BANK) is None
    assert "1,000" in fg.payout_problem(Decimal("999"), BANK)
    # Junk details from a test withdrawal: caught before any money moves.
    junk_acct = SimpleNamespace(account_number="94-9438464", ifsc="HDFC0004120", holder="x")
    assert "Account number" in fg.payout_problem(Decimal("1000"), junk_acct)
    junk_ifsc = SimpleNamespace(account_number="668464820", ifsc="CHACHC", holder="x")
    assert "IFSC" in fg.payout_problem(Decimal("1000"), junk_ifsc)
    upi_only = SimpleNamespace(account_number=None, ifsc=None, holder=None, name=None, upi_id="a@upi")
    assert fg.payout_problem(Decimal("5000"), upi_only)


async def test_create_payout_refunds_only_when_finogo_has_no_payout(monkeypatch):
    answers = []

    async def fake_post(path, data, ref, **kw):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(fg, "_post", fake_post)

    async def send():
        return await fg.create_payout(Decimal("2500"), BANK, public_key="FNG_PK_1", private_key=KEY)

    answers[:] = [{"status": "success"}]
    assert (await send()).startswith("finogo:HBWD")
    # FinoGo's real "accepted" answer: no status lookup (answers has one item).
    answers[:] = [{"status": "PENDING", "message": "Payout request queued successfully"}]
    assert (await send()).startswith("finogo:HBWD")
    # Refused and FinoGo has no such payout: safe to refund (raise).
    answers[:] = [{"status": "error", "message": "Insufficient wallet balance"},
                  {"status": "ERROR", "message": "Payout transaction not found."}]
    with pytest.raises(fg.FinoGoError, match="Insufficient wallet balance"):
        await send()
    # Odd answer but FinoGo does have it: keep it for the poll, no refund.
    answers[:] = [{"msg": "queued"}, {"status": "PENDING", "order_id": None}]
    assert (await send()).startswith("finogo:")
    # No answer at all: it may exist, never refund on that.
    answers[:] = [fg.FinoGoError("timeout")]
    assert (await send()).startswith("finogo:")


async def test_payout_status(monkeypatch):
    replies = {
        "A": {"status": "SUCCESS", "order_id": "A", "utr": "634819204751"},
        "B": {"status": "FAILED", "order_id": "B"},
        "C": {"status": "ERROR", "message": "Payout transaction not found."},
        "D": {"status": "PROCESSING", "order_id": "D"},
        "E": {"status": "SUCCESS", "order_id": "other"},
    }

    async def fake_post(path, data, ref, **kw):
        assert path == "/check_payout_status.php"
        return replies[data["order_id"]]

    monkeypatch.setattr(fg, "_post", fake_post)
    got = {k: await fg.payout_status(k, private_key=KEY) for k in replies}
    assert got == {
        "A": ("success", "634819204751"),
        "B": ("failed", None),
        "C": ("missing", None),
        "D": ("pending", None),
        "E": ("pending", None),
    }


async def test_missing_payout_fails_only_after_grace(monkeypatch):
    async def creds(_uid):
        return ("FNG_PK_1", KEY)

    async def status(order, *, private_key):
        assert order == "HBWD1"
        return "missing", None

    monkeypatch.setattr(fg, "creds_for_user", creds)
    monkeypatch.setattr(fg, "payout_status", status)

    def row(age_min):
        return SimpleNamespace(user_id=1, gateway_ref="finogo:HBWD1", updated_at=None,
                               processed_at=now_utc() - timedelta(minutes=age_min))

    assert await fg.payout_verdict(row(1)) == ("pending", None)
    assert await fg.payout_verdict(row(20)) == ("failed", None)


def test_admin_sees_how_each_withdrawal_is_paid():
    from app.api.v1.admin.payin_out import _payout_process

    def row(status, ref=None, utr=None, amount="1500"):
        return SimpleNamespace(status=status, gateway_ref=ref, utr_number=utr, amount=amount, bank=BANK)

    def label(r, finogo=True):
        p = _payout_process(r, finogo=finogo)
        return p and p["label"]

    assert "FinoGo sends it" in label(row("PENDING"))
    assert "1,000" in label(row("PENDING", amount="500"))
    assert label(row("PENDING"), finogo=False) is None
    assert "manually" in label(row("COMPLETED", utr="ghy"))
    assert label(row("PROCESSING", ref="finogo:HBWD1")).startswith("Sent to FinoGo")
    assert label(row("COMPLETED", ref="finogo:HBWD1")) == "Paid via FinoGo"
    assert "failed" in label(row("REJECTED", ref="finogo:HBWD1"))
