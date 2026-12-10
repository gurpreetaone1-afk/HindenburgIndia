"""SOLPay — per-admin hosted UPI deposits.

Wired for admins carrying ``solpay_key`` + ``solpay_secret`` on their User doc
(first: ADM20589900, anurag / ShareBzaar). Per the merchant docs
(showdoc.com.cn/SOLPay, password-protected):

1. POST JSON ``{key, merchantOrderNo, amount (int INR), userName, userPhone,
   userEmail, payerIp, callbackUrl, sign}`` to ``{base}/payin/submit``
   -> ``{code: 200, data: {orderNo, payUrl}}``. Our server IP must be on the
   merchant's SOLPay whitelist.
2. SOLPay POSTs JSON ``{merchantOrderNo, orderNo, amount, orderStatus, payTime,
   utr, sign}`` to ``callbackUrl`` (from 13.204.126.2) and wants ``success``.
3. ``{base}/payin/status`` ``{key, merchantOrderNo, sign}`` answers
   ``orderStatus`` Pending / Success / Fail and the amount actually paid.

sign = md5("k1=v1&k2=v2&...&secret=<secret>"): non-empty fields except
``sign``, keys in ASCII order, lowercase hex. The callback only names the
order; the money moves on SOLPay's status answer (step 3), same as the 60 s
reconcile loop and the app's "Check" button.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

PROD_URL = "https://api.solpay.in"
KEY_PREFIX = "solpay"  # DepositRequest.idempotency_key = "solpay:<merchantOrderNo>"
# ponytail: limits are per merchant at SOLPay (not in the docs); the admin's
# own deposit rules apply on top. Adjust if SOLPay rejects the amount.
MIN_AMOUNT = Decimal("100")
MAX_AMOUNT = Decimal("100000")


class SolPayError(Exception):
    pass


def creds_of(admin) -> tuple[str, str] | None:
    """(key, secret) when this ADMIN has SOLPay wired, else None."""
    key = str(getattr(admin, "solpay_key", None) or "").strip()
    secret = str(getattr(admin, "solpay_secret", None) or "").strip()
    return (key, secret) if key and secret else None


def sign(fields: dict[str, Any], secret: str) -> str:
    parts = [f"{k}={v}" for k, v in sorted(fields.items()) if k != "sign" and v is not None and v != ""]
    raw = "&".join([*parts, f"secret={secret}"]).encode()
    return hashlib.md5(raw).hexdigest()  # noqa: S324 - SOLPay's signature scheme is MD5


def notify_url() -> str:
    return f"{settings.OKPAY_PUBLIC_API_BASE.rstrip('/')}/api/v1/finance/deposit/solpay/notify"


def check_amount(amount: Decimal) -> None:
    if amount != amount.to_integral_value():
        raise SolPayError("Online payment takes whole rupees only.")
    if amount < MIN_AMOUNT:
        raise SolPayError(f"Online payment needs at least ₹{MIN_AMOUNT:,.0f}.")
    if amount > MAX_AMOUNT:
        raise SolPayError(f"Online payment allows up to ₹{MAX_AMOUNT:,.0f} per transaction.")


async def _post(path: str, body: dict[str, Any], ref: str, base: str) -> dict[str, Any]:
    try:
        # IPv4 only: SOLPay allows whitelisted IPs, and the VPS would otherwise
        # call out from its IPv6 address (only 187.127.140.46 is whitelisted).
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
        async with httpx.AsyncClient(timeout=30.0, transport=transport) as c:
            res = await c.post(f"{base}{path}", json=body)
        data = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("solpay_post_failed path=%s ref=%s: %s", path, ref, exc)
        raise SolPayError("Payment gateway is not responding. Please try again.") from exc
    if not isinstance(data, dict):
        raise SolPayError("Payment gateway: bad response")
    return data


async def create_payin(
    amount: Decimal,
    *,
    key: str,
    secret: str,
    name: str,
    phone: str,
    email: str,
    payer_ip: str,
    base: str = PROD_URL,
) -> dict[str, str]:
    check_amount(amount)
    order = f"HB{int(time.time())}{secrets.randbelow(10**6):06d}"
    body: dict[str, Any] = {
        "key": key,
        "merchantOrderNo": order,
        "amount": int(amount),
        "userName": (name or "User")[:64],
        "userPhone": (re.sub(r"\D", "", phone or "")[-10:]) or "9999999999",
        "userEmail": email or "user@example.com",
        "payerIp": payer_ip,
        "callbackUrl": notify_url(),
    }
    body["sign"] = sign(body, secret)
    data = await _post("/payin/submit", body, order, base)
    d = data.get("data") or {}
    if str(data.get("code")) != "200" or not isinstance(d, dict) or not d.get("payUrl"):
        logger.warning(
            "solpay_create_rejected ref=%s code=%s msg=%s", order, data.get("code"), data.get("msg")
        )
        raise SolPayError(f"Payment gateway: {data.get('msg') or 'request failed'}")
    return {
        "order_id": order,
        "payment_url": str(d["payUrl"]),
        "gateway_order_id": str(d.get("orderNo") or ""),
    }


async def check_status(order: str, *, key: str, secret: str, base: str = PROD_URL) -> dict[str, Any]:
    body: dict[str, Any] = {"key": key, "merchantOrderNo": order}
    body["sign"] = sign(body, secret)
    data = await _post("/payin/status", body, order, base)
    d = data.get("data")
    if str(data.get("code")) != "200" or not isinstance(d, dict):
        logger.warning(
            "solpay_status_rejected ref=%s code=%s msg=%s", order, data.get("code"), data.get("msg")
        )
        raise SolPayError(f"Payment gateway: {data.get('msg') or 'status unavailable'}")
    return d


def paid_problem(d: dict[str, Any], *, want: Decimal) -> str | None:
    """Why a SOLPay status answer must NOT credit a ``want``-rupee deposit, or
    None when it is a successful payment of at least that amount."""
    status = str(d.get("orderStatus") or "").strip().lower()
    if status != "success":
        return f"status {status or '?'}"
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
    """Ask SOLPay for this order's status and settle the deposit exactly once.
    Returns a short outcome ("credited", "marked failed", "status pending"...)."""
    from app.services import univepay_service

    req, creds = await _deposit_and_creds(order)
    if req is None or creds is None:
        return "unknown order"
    d = await check_status(order, key=creds[0], secret=creds[1])
    if str(d.get("merchantOrderNo") or "") != order:
        return "wrong order"
    problem = paid_problem(d, want=Decimal(str(req.amount)))
    if problem == "status fail":
        return await univepay_service.reject_failed(req, "Payment failed at SOLPay")
    if problem:
        return problem
    ref = str(d.get("utr") or "").strip() or str(d.get("orderNo") or order)
    return await univepay_service.credit_paid(
        req, f"SOLPAY-{ref}", narration=f"Deposit via SOLPay (order {order})", tag="solpay"
    )


async def handle_notify(body: dict[str, Any]) -> str:
    """A signed callback tells us WHICH order moved; :func:`confirm` checks it
    with SOLPay before any money moves. Never raises on a bad callback."""
    order = str(body.get("merchantOrderNo") or "").strip()
    if not order:
        return "no merchantOrderNo"
    creds = (await _deposit_and_creds(order))[1]
    if creds is None:
        return "unknown order"
    if not hmac.compare_digest(sign(body, creds[1]), str(body.get("sign") or "")):
        logger.warning("solpay_notify_bad_sign order=%s", order)
        return "bad sign"
    return await confirm(order)


async def reconcile_deposits(*, max_age_hours: int = 24) -> int:
    """Ask SOLPay about every PENDING SOLPay deposit of the last day, so a paid
    deposit lands even when its callback never arrives."""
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
        except SolPayError:
            continue  # gateway hiccup: next tick
    return credited


async def deposit_reconcile_loop(interval_sec: float = 60.0) -> None:
    import asyncio

    while True:
        try:
            n = await reconcile_deposits()
            if n:
                logger.info("solpay_reconcile credited=%d", n)
        except Exception:
            logger.exception("solpay_reconcile_loop tick failed")
        await asyncio.sleep(interval_sec)
