"""THPay — per-admin online UPI deposits of ``ROUTE_FROM`` and up (deposit-only).

Wired for admins carrying ``thpay_mch_id`` + ``thpay_key`` on their User doc:
deposits from the admin's ``thpay_route_from`` (default ₹4,000) up to THPay's
cap go here, the rest stays on the admin's Univepay / SOLPay (user/wallet.py)
- the app sees one "Online payment" option. sharemarket ADM94904072 (₹4,000+,
2026-12-16), ShareBzaar ADM20589900 (₹10,000+, 2026-12-23). Doc: apifox
shared-3707cf68 (password from the merchant).

1. POST JSON ``/v1.0/api/order/create`` (mchId, productId, mchOrderNo,
   amount in PAISE, clientIp, notifyUrl, returnUrl, sign) ->
   ``{retCode: "SUCCESS", payUrl}``; the user pays on that page.
2. THPay GETs notifyUrl when the order completes and wants ``SUCCESS``. The
   callback only names the order: the credit is decided by
   ``/v1.0/api/order/query`` (status 1 = paid, 2 / 11 = failed, 3 = timed
   out - which can still turn paid), also polled every 60 s.
3. The pay page may ask for a slightly different ("floating") amount, so the
   wallet gets exactly what the user paid (``paidAmount``).

Sign: upper(md5("k1=v1&k2=v2...&secretKey=KEY")) over the non-empty fields
except sign, keys in ASCII order (their Java sample: TreeMap).
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

GATEWAY = "https://api.thpay.io"
PRODUCT_ID = "3021"  # "Comprehensive collection" channel (3020 = payouts)
KEY_PREFIX = "thpay"  # DepositRequest.idempotency_key = "thpay:<mchOrderNo>"
ROUTE_FROM = Decimal("4000")  # default band start; admin.thpay_route_from overrides
MIN_AMOUNT = Decimal("100")
# THPay's channel 3021 refuses more per order ("No sub-products available";
# 20,000 OK / 21,000 refused, probed 2026-12-22). Above it -> the admin's
# other gateway.
MAX_AMOUNT = Decimal("20000")


class ThPayError(Exception):
    pass


def routes(amount: Decimal, route_from: Any = None) -> bool:
    """Does a deposit of this size go to THPay (else the admin's other gateway)?"""
    start = Decimal(str(route_from)) if route_from else ROUTE_FROM
    return start <= amount <= MAX_AMOUNT


def creds_of(admin) -> tuple[str, str] | None:
    """(mchId, key) when this ADMIN has THPay wired, else None."""
    mch = str(getattr(admin, "thpay_mch_id", None) or "").strip()
    key = str(getattr(admin, "thpay_key", None) or "").strip()
    return (mch, key) if mch and key else None


def sign(fields: dict[str, Any], key: str) -> str:
    parts = [
        f"{k}={fields[k]}"
        for k in sorted(fields)
        if k != "sign" and fields[k] is not None and str(fields[k]) not in ("", "null")
    ]
    parts.append(f"secretKey={key.upper()}")
    return hashlib.md5("&".join(parts).encode()).hexdigest().upper()


def notify_url() -> str:
    return f"{settings.OKPAY_PUBLIC_API_BASE.rstrip('/')}/api/v1/finance/deposit/thpay/notify"


async def _post(path: str, body: dict[str, Any], ref: str) -> dict[str, Any]:
    try:
        # IPv4 only: THPay checks an IP whitelist on order create, and the VPS
        # would otherwise call out from its IPv6 address (api.thpay.io has
        # AAAA records). Whitelist 187.127.140.46 only. Same as solpay_service.
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")  # noqa: S104 - outbound source, not a listener
        async with httpx.AsyncClient(timeout=30.0, transport=transport) as c:
            res = await c.post(f"{GATEWAY}{path}", json=body)
        data = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("thpay_call_failed %s ref=%s: %s", path, ref, exc)
        raise ThPayError("Payment gateway is not responding. Please try again.") from exc
    if not isinstance(data, dict):
        raise ThPayError("Payment gateway: unexpected answer")
    return data


async def create_payin(amount: Decimal, *, mch_id: str, key: str, return_url: str) -> dict[str, str]:
    if amount < MIN_AMOUNT:
        raise ThPayError(f"Online payment needs at least ₹{MIN_AMOUNT:,.0f}.")
    if amount > MAX_AMOUNT:
        raise ThPayError(f"Online payment allows up to ₹{MAX_AMOUNT:,.0f} per transaction.")
    order = f"HB{int(time.time())}{secrets.randbelow(10**6):06d}"
    body: dict[str, Any] = {
        "mchId": mch_id,
        "productId": PRODUCT_ID,
        "mchOrderNo": order,
        "amount": int(amount * 100),
        "clientIp": "0.0.0.0",
        "notifyUrl": notify_url(),
        "returnUrl": return_url,
        "subject": "Wallet deposit",
    }
    body["sign"] = sign(body, key)
    data = await _post("/v1.0/api/order/create", body, order)
    if data.get("retCode") != "SUCCESS" or not data.get("payUrl"):
        logger.warning("thpay_create_rejected order=%s resp=%s", order, data)
        raise ThPayError(f"Payment gateway: {data.get('retMsg') or 'could not create the payment'}")
    return {"order_id": order, "payment_url": str(data["payUrl"])}


async def check_status(order: str, *, mch_id: str, key: str) -> dict[str, Any]:
    body: dict[str, Any] = {"mchId": mch_id, "mchOrderNo": order}
    body["sign"] = sign(body, key)
    return await _post("/v1.0/api/order/query", body, order)


def _paid_rupees(data: dict[str, Any]) -> Decimal | None:
    """What the user actually paid (paise -> rupees); falls back to the asked
    (floating) amount, then the order amount, if the field is missing."""
    for f in ("paidAmount", "realAmount", "amount"):
        try:
            v = Decimal(str(data.get(f)))
        except (InvalidOperation, TypeError):
            continue
        if v > 0:
            return v / 100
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


async def _settle(req, data: dict[str, Any], order: str) -> str:
    """Apply THPay's query answer for ``order`` to its deposit."""
    from app.models.transaction import DepositRequest, DepositStatus
    from app.services import univepay_service
    from app.utils.decimal_utils import to_decimal128

    status = str(data.get("status"))
    if status in ("2", "11"):
        return await univepay_service.reject_failed(req, "Payment failed at THPay")
    if status != "1":
        return f"status {status}"
    paid = _paid_rupees(data)
    if paid is None:
        return "bad amount"
    ordered = Decimal(str(req.amount))
    if paid != ordered:
        # Floating amount: the wallet gets what actually arrived.
        req.amount = to_decimal128(paid)
        await DepositRequest.get_motor_collection().update_one(
            {
                "_id": req.id,
                "status": {"$in": [DepositStatus.PENDING.value, DepositStatus.REJECTED.value]},
            },
            {"$set": {"amount": req.amount}},
        )
    ref = str(data.get("utr") or "").strip() or str(data.get("payOrderId") or "").strip() or order
    note = f", ordered ₹{ordered:,.2f}" if paid != ordered else ""
    return await univepay_service.credit_paid(
        req, f"THPAY-{ref}", narration=f"Deposit via THPay (order {order}{note})", tag="thpay"
    )


async def confirm(order: str) -> str:
    """Ask THPay for this order's status and settle the deposit exactly once."""
    req, creds = await _deposit_and_creds(order)
    if req is None or creds is None:
        return "unknown order"
    data = await check_status(order, mch_id=creds[0], key=creds[1])
    if data.get("retCode") != "SUCCESS" or str(data.get("mchOrderNo") or "") != order:
        return f"no answer for this order ({data.get('retMsg') or data.get('retCode')})"
    return await _settle(req, data, order)


async def handle_notify(params: dict[str, str]) -> str:
    """A callback only tells us WHICH order moved; :func:`confirm` asks THPay
    before any money moves. Never raises on a bad callback."""
    order = str(params.get("mchOrderNo") or "").strip()
    if not order:
        return "no mchOrderNo"
    return await confirm(order)


async def reconcile_deposits(*, max_age_hours: int = 24) -> int:
    """Ask THPay about every PENDING THPay deposit of the last day."""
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
        except ThPayError:
            continue  # gateway hiccup: next tick
    return credited


async def deposit_reconcile_loop(interval_sec: float = 60.0) -> None:
    import asyncio

    while True:
        try:
            n = await reconcile_deposits()
            if n:
                logger.info("thpay_reconcile credited=%d", n)
        except Exception:
            logger.exception("thpay_reconcile_loop tick failed")
        await asyncio.sleep(interval_sec)
