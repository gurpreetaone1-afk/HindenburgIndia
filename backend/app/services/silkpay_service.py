"""SilkPay — per-admin hosted UPI deposits.

Wired for admins carrying ``silkpay_mid`` + ``silkpay_secret`` on their User
doc (first: ADM94904072, sharemarket — replaces its PaisaPay). Per the
merchant docs (silkpay.stoplight.io, "Integration Guide"):

1. POST JSON ``{mId, mOrderId, amount, timestamp, notifyUrl, returnUrl, sign}``
   to ``{base}/transaction/payin/v2``; sign = md5(mId+mOrderId+amount+timestamp+secret).
   -> ``{status: "200", data: {payOrderId, paymentUrl}}``. The user pays there.
2. SilkPay POSTs JSON ``{mId, mOrderId, payOrderId, amount, status, timestamp,
   utr, sign}`` to ``notifyUrl`` (sent per order) and wants HTTP 200 ``OK``;
   sign = md5(amount+mId+mOrderId+timestamp+secret).
3. ``{base}/transaction/payin/query`` ``{mId, mOrderId, timestamp, sign}``
   (sign = md5(mId+mOrderId+timestamp+secret)) answers ``data.status``:
   0 pending, 1 paid, 2 failed, 3 paid with an amount differing by > ₹10.

The callback only names the order; the money moves on the signed query
answer (step 3), same as the 60 s reconcile loop and the app's "Check" button.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

PROD_URL = "https://api.silkpay.ai"
# Sandbox (public merchant "TEST") - for scripts only: live deposits always go
# to PROD_URL, so a sandbox "paid" can never credit a real wallet.
SANDBOX_URL = "https://api.dev.silkpay.ai"
KEY_PREFIX = "silkpay"  # DepositRequest.idempotency_key = "silkpay:<mOrderId>"
# ponytail: limits are per merchant at SilkPay (not in the docs); the admin's
# own deposit rules apply on top. Adjust if SilkPay rejects (412).
MIN_AMOUNT = Decimal("100")
MAX_AMOUNT = Decimal("100000")


class SilkPayError(Exception):
    pass


def creds_of(admin) -> tuple[str, str] | None:
    """(mId, secret) when this ADMIN has SilkPay wired, else None."""
    mid = str(getattr(admin, "silkpay_mid", None) or "").strip()
    secret = str(getattr(admin, "silkpay_secret", None) or "").strip()
    return (mid, secret) if mid and secret else None


def sign(*values: Any, secret: str) -> str:
    raw = ("".join(str(v) for v in values) + secret).encode()
    return hashlib.md5(raw).hexdigest()  # noqa: S324 - SilkPay's signature scheme is MD5


def notify_url() -> str:
    return f"{settings.OKPAY_PUBLIC_API_BASE.rstrip('/')}/api/v1/finance/deposit/silkpay/notify"


def check_amount(amount: Decimal) -> None:
    if amount < MIN_AMOUNT:
        raise SilkPayError(f"Online payment needs at least ₹{MIN_AMOUNT:,.0f}.")
    if amount > MAX_AMOUNT:
        raise SilkPayError(f"Online payment allows up to ₹{MAX_AMOUNT:,.0f} per transaction.")


async def _post(base: str, path: str, body: dict[str, Any], ref: str) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=30.0) as c:
            res = await c.post(f"{base}{path}", json=body)
        data = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("silkpay_post_failed path=%s ref=%s: %s", path, ref, exc)
        raise SilkPayError("Payment gateway is not responding. Please try again.") from exc
    if not isinstance(data, dict):
        raise SilkPayError("Payment gateway: bad response")
    return data


async def create_payin(
    amount: Decimal, *, mid: str, secret: str, return_url: str, base: str = PROD_URL
) -> dict[str, str]:
    check_amount(amount)
    order = f"HB{int(time.time())}{secrets.randbelow(10**6):06d}"
    amt = f"{amount:.2f}"
    ts = time.time_ns() // 1_000_000
    data = await _post(base, "/transaction/payin/v2", {
        "mId": mid, "mOrderId": order, "amount": amt, "timestamp": ts,
        "notifyUrl": notify_url(), "returnUrl": return_url,
        "sign": sign(mid, order, amt, ts, secret=secret),
    }, order)
    d = data.get("data") or {}
    if str(data.get("status")) != "200" or not isinstance(d, dict) or not d.get("paymentUrl"):
        logger.warning(
            "silkpay_create_rejected ref=%s status=%s msg=%s", order, data.get("status"), data.get("message")
        )
        raise SilkPayError(f"Payment gateway: {data.get('message') or 'request failed'}")
    return {
        "order_id": order,
        "payment_url": str(d["paymentUrl"]),
        "gateway_order_id": str(d.get("payOrderId") or ""),
    }


async def check_status(order: str, *, mid: str, secret: str, base: str = PROD_URL) -> dict[str, Any]:
    """The signed ``data`` of SilkPay's order query (raises when unavailable
    or when the answer's signature doesn't match)."""
    ts = time.time_ns() // 1_000_000
    data = await _post(base, "/transaction/payin/query", {
        "mId": mid, "mOrderId": order, "timestamp": ts, "sign": sign(mid, order, ts, secret=secret),
    }, order)
    d = data.get("data")
    if str(data.get("status")) != "200" or not isinstance(d, dict):
        logger.warning(
            "silkpay_status_rejected ref=%s status=%s msg=%s", order, data.get("status"), data.get("message")
        )
        raise SilkPayError(f"Payment gateway: {data.get('message') or 'status unavailable'}")
    want = sign(d.get("amount"), d.get("mId"), d.get("mOrderId"), d.get("timestamp"), secret=secret)
    if not hmac.compare_digest(want, str(d.get("sign") or "")):
        logger.warning("silkpay_status_bad_sign ref=%s", order)
        raise SilkPayError("Payment gateway: unverified status")
    return d


def paid_problem(d: dict[str, Any], *, want: Decimal) -> str | None:
    """Why a SilkPay query answer must NOT credit a ``want``-rupee deposit, or
    None when it is a payment of at least that amount."""
    status = d.get("status")
    if status not in (1, 3, "1", "3"):  # 3 = paid, amount differs: credit only if not short
        return f"status {status}"
    try:
        paid = Decimal(str(d.get("amount")))
    except (InvalidOperation, TypeError):
        return "bad amount"
    if paid + Decimal("0.01") < want:
        return "paid less than the deposit"
    return None


async def _deposit_and_creds(order: str):
    from app.models.transaction import DepositRequest
    from app.models.user import User

    req = await DepositRequest.find_one(DepositRequest.idempotency_key == f"{KEY_PREFIX}:{order}")
    if req is None:
        return None, None
    user = await User.get(req.user_id)
    admin_id = getattr(user, "assigned_admin_id", None) if user else None
    return req, (creds_of(await User.get(admin_id)) if admin_id else None)


async def confirm(order: str) -> str:
    """Ask SilkPay for this order's status and settle the deposit exactly
    once. Returns a short outcome ("credited", "marked failed", "status 0"...)."""
    from app.services import univepay_service

    req, creds = await _deposit_and_creds(order)
    if req is None or creds is None:
        return "unknown order"
    d = await check_status(order, mid=creds[0], secret=creds[1])
    if str(d.get("mOrderId") or "") != order or str(d.get("mId") or "") != creds[0]:
        return "wrong order"
    problem = paid_problem(d, want=Decimal(str(req.amount)))
    if problem == "status 2":
        return await univepay_service.reject_failed(req, "Payment failed at SilkPay")
    if problem:
        return problem
    ref = str(d.get("utr") or "").strip() or str(d.get("payOrderId") or order)
    return await univepay_service.credit_paid(
        req, f"SILKPAY-{ref}", narration=f"Deposit via SilkPay (order {order})", tag="silkpay"
    )


async def handle_notify(body: dict[str, Any]) -> str:
    """A signed callback tells us WHICH order moved; :func:`confirm` checks it
    with SilkPay before any money moves. Never raises on a bad callback."""
    order = str(body.get("mOrderId") or "").strip()
    if not order:
        return "no mOrderId"
    creds = (await _deposit_and_creds(order))[1]
    if creds is None:
        return "unknown order"
    want = sign(body.get("amount"), body.get("mId"), order, body.get("timestamp"), secret=creds[1])
    if str(body.get("mId") or "") != creds[0] or not hmac.compare_digest(want, str(body.get("sign") or "")):
        logger.warning("silkpay_notify_bad_sign order=%s", order)
        return "bad sign"
    return await confirm(order)


async def reconcile_deposits(*, max_age_hours: int = 24) -> int:
    """Ask SilkPay about every PENDING SilkPay deposit of the last day, so a
    paid deposit lands even when its callback never arrives."""
    from datetime import timedelta

    from app.models.transaction import DepositRequest, DepositStatus
    from app.utils.time_utils import now_utc

    pending = await DepositRequest.find({
        "status": DepositStatus.PENDING.value,
        "idempotency_key": {"$regex": f"^{KEY_PREFIX}:"},
        "created_at": {"$gte": now_utc() - timedelta(hours=max_age_hours)},
    }).to_list()
    credited = 0
    for req in pending:
        try:
            if await confirm((req.idempotency_key or "").split(":", 1)[-1]) == "credited":
                credited += 1
        except SilkPayError:
            continue  # gateway hiccup / not found yet: next tick
    return credited


async def deposit_reconcile_loop(interval_sec: float = 60.0) -> None:
    import asyncio

    while True:
        try:
            n = await reconcile_deposits()
            if n:
                logger.info("silkpay_reconcile credited=%d", n)
        except Exception:
            logger.exception("silkpay_reconcile_loop tick failed")
        await asyncio.sleep(interval_sec)
