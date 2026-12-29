"""FinoGo — per-admin hosted UPI deposits.

Wired for admins carrying ``finogo_public_key`` + ``finogo_private_key`` on
their User doc (first: ADM41121393, 1trade). Per the merchant console's REST
guide (app.finogo.site/api_docs.php):

1. POST form ``public_key=<pk>&payload=<b64 AES-256-ECB(JSON)>`` to
   ``{base}/create_order.php?response_type=json``; JSON is ``{amount "750.00",
   mobile, client_txn_id}`` -> ``{status: success, order_id, payment_url}``.
   AES key = the 16-digit private key null-padded to 32 bytes, PKCS7 (PHP
   openssl_encrypt semantics). Minimum deposit ₹300.
2. ``{base}/check_order_status.php`` with ``private_key`` + ``order_id`` (our
   client_txn_id works) answers ``status`` PENDING / SUCCESS / FAILED with
   ``amount`` and ``utr``. Sent as a POST body so the key never sits in a URL.
3. FinoGo POSTs an encrypted S2S webhook to the callback URL set in its
   console and wants body ``success``. We don't trust or even decode it: it
   only triggers :func:`reconcile_deposits`, which asks the status API (2)
   before any money moves — same as the 60 s loop and the app's "Check".
"""
from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

logger = logging.getLogger(__name__)

PROD_URL = "https://api.finogo.site"
KEY_PREFIX = "finogo"  # DepositRequest.idempotency_key = "finogo:<client_txn_id>"
MIN_AMOUNT = Decimal("300")
# ponytail: FinoGo documents no per-order cap; the admin's deposit rules apply
# on top. Lower this if FinoGo starts refusing big orders.
MAX_AMOUNT = Decimal("100000")


class FinoGoError(Exception):
    pass


def creds_of(admin) -> tuple[str, str] | None:
    """(public_key, private_key) when this ADMIN has FinoGo wired, else None."""
    pk = str(getattr(admin, "finogo_public_key", None) or "").strip()
    sk = str(getattr(admin, "finogo_private_key", None) or "").strip()
    return (pk, sk) if pk and sk else None


def _cipher(private_key: str) -> Cipher:
    return Cipher(algorithms.AES(private_key.encode().ljust(32, b"\0")[:32]), modes.ECB())  # noqa: S305 - FinoGo's scheme


def encrypt(obj: dict[str, Any], private_key: str) -> str:
    p = padding.PKCS7(128).padder()
    data = p.update(json.dumps(obj, separators=(",", ":")).encode()) + p.finalize()
    e = _cipher(private_key).encryptor()
    return base64.b64encode(e.update(data) + e.finalize()).decode()


def check_amount(amount: Decimal) -> None:
    if amount < MIN_AMOUNT:
        raise FinoGoError(f"Online payment needs at least ₹{MIN_AMOUNT:,.0f}.")
    if amount > MAX_AMOUNT:
        raise FinoGoError(f"Online payment allows up to ₹{MAX_AMOUNT:,.0f} per transaction.")


async def _post(
    path: str, data: dict[str, str], ref: str, *, params: dict[str, str] | None = None
) -> dict[str, Any]:
    try:
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")  # noqa: S104 - IPv4 outbound source
        async with httpx.AsyncClient(timeout=30.0, transport=transport) as c:
            res = await c.post(f"{PROD_URL}{path}", data=data, params=params)
        body = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("finogo_post_failed path=%s ref=%s: %s", path, ref, type(exc).__name__)
        raise FinoGoError("Payment gateway is not responding. Please try again.") from exc
    if not isinstance(body, dict):
        raise FinoGoError("Payment gateway: bad response")
    return body


async def create_payin(amount: Decimal, *, public_key: str, private_key: str, mobile: str) -> dict[str, str]:
    check_amount(amount)
    order = f"HB{int(time.time())}{secrets.randbelow(10**6):06d}"
    payload = {
        "amount": f"{amount:.2f}",
        "mobile": (re.sub(r"\D", "", mobile or "")[-10:]) or "9999999999",
        "client_txn_id": order,
    }
    data = await _post(
        "/create_order.php",
        {"public_key": public_key, "payload": encrypt(payload, private_key)},
        order,
        params={"response_type": "json"},
    )
    if str(data.get("status") or "").lower() != "success" or not data.get("payment_url"):
        logger.warning("finogo_create_rejected ref=%s resp=%s", order, str(data)[:200])
        raise FinoGoError(f"Payment gateway: {data.get('message') or 'request failed'}")
    return {
        "order_id": order,
        "payment_url": str(data["payment_url"]),
        "gateway_order_id": str(data.get("order_id") or ""),
    }


async def check_status(order: str, *, private_key: str) -> dict[str, Any]:
    data = await _post("/check_order_status.php", {"private_key": private_key, "order_id": order}, order)
    if str(data.get("status") or "").upper() == "ERROR":
        raise FinoGoError(f"Payment gateway: {data.get('message') or 'status unavailable'}")
    return data


def paid_problem(d: dict[str, Any], *, want: Decimal) -> str | None:
    """Why a FinoGo status answer must NOT credit a ``want``-rupee deposit, or
    None when it is a successful payment of at least that amount."""
    status = str(d.get("status") or "").strip().upper()
    if status != "SUCCESS":
        return f"status {status.lower() or '?'}"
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
    """Ask FinoGo for this order's status and settle the deposit exactly once.
    Returns a short outcome ("credited", "marked failed", "status pending"...)."""
    from app.services import univepay_service

    req, creds = await _deposit_and_creds(order)
    if req is None or creds is None:
        return "unknown order"
    d = await check_status(order, private_key=creds[1])
    if str(d.get("client_txn_id") or "") != order:
        return "wrong order"
    problem = paid_problem(d, want=Decimal(str(req.amount)))
    if problem == "status failed":
        return await univepay_service.reject_failed(req, "Payment failed at FinoGo")
    if problem:
        return problem
    utr = str(d.get("utr") or "").strip()
    ref = utr if utr and utr.upper() != "NA" else str(d.get("order_id") or order)
    return await univepay_service.credit_paid(
        req, f"FINOGO-{ref}", narration=f"Deposit via FinoGo (order {order})", tag="finogo"
    )


async def reconcile_deposits(*, max_age_hours: int = 24) -> int:
    """Ask FinoGo about every PENDING or REJECTED FinoGo deposit of the last
    day, so a paid deposit lands even when its webhook never arrives.

    REJECTED too: FinoGo can confirm a payment hours late (seen 1 h 53 m), by
    which time the admin may have rejected the "unpaid" deposit. Other gateways
    revive such a deposit from their webhook (credit_paid flips REJECTED ->
    PENDING -> credited); FinoGo's webhook is never decoded, so this poll is the
    only path. A rejected deposit FinoGo still calls PENDING/FAILED is left as is.
    """
    from datetime import timedelta

    from app.models.transaction import DepositRequest, DepositStatus
    from app.utils.time_utils import now_utc

    pending = await DepositRequest.find({
        "status": {"$in": [DepositStatus.PENDING.value, DepositStatus.REJECTED.value]},
        "idempotency_key": {"$regex": f"^{KEY_PREFIX}:"},
        "created_at": {"$gte": now_utc() - timedelta(hours=max_age_hours)},
    }).to_list()
    credited = 0
    for req in pending:
        try:
            if await confirm((req.idempotency_key or "").split(":", 1)[-1]) == "credited":
                credited += 1
        except FinoGoError:
            continue  # gateway hiccup: next tick
    return credited


async def deposit_reconcile_loop(interval_sec: float = 60.0) -> None:
    import asyncio

    while True:
        try:
            n = await reconcile_deposits()
            if n:
                logger.info("finogo_reconcile credited=%d", n)
        except Exception:
            logger.exception("finogo_reconcile_loop tick failed")
        await asyncio.sleep(interval_sec)
