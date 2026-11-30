"""PaisaPay — per-admin hosted UPI deposits.

Wired for admins carrying ``paisapay_token`` + ``paisapay_secret`` on their
User doc (first: ADM94904072, sharemarket — replaced its Monepay + Univepay
on 2026-11-30). Per the merchant docs (paisapay.site/DOCUMENTATION.md v2.4):

1. POST form ``token`` + ``payload`` to ``{base}/create_order.php?response_type=json``;
   payload = base64(AES-256-ECB(secret, json{amount, mobile, client_txn_id})).
   -> ``{status: "success", order_id, payment_url}``. The user pays there.
2. PaisaPay POSTs ``token`` + encrypted ``payload`` {order_id, client_txn_id,
   amount, status, utr} to the callback URL set in the merchant panel and
   wants HTTP 200 ``success``.
3. ``{base}/check_order_status.php?token=&order_id=`` (gateway order id OR
   our client_txn_id) answers in plain JSON.

AES-ECB has no MAC, so a callback alone never credits: it only names the
order, and the money moves on PaisaPay's own status-API answer (step 3),
same as the 60 s reconcile loop and the app's "I've paid — Check" button.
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

from app.core.config import settings

logger = logging.getLogger(__name__)

PROD_URL = "https://pay.paisapay.site"
KEY_PREFIX = "paisapay"  # DepositRequest.idempotency_key = "paisapay:<client_txn_id>"
MIN_AMOUNT = Decimal("300")  # PaisaPay's own minimum order
MAX_AMOUNT = Decimal("100000")


class PaisaPayError(Exception):
    pass


def creds_of(admin) -> tuple[str, str] | None:
    """(token, secret) when this ADMIN has PaisaPay wired, else None."""
    tok = str(getattr(admin, "paisapay_token", None) or "").strip()
    secret = str(getattr(admin, "paisapay_secret", None) or "").strip()
    return (tok, secret) if tok and secret else None


def encrypt(data: dict[str, Any], secret: str) -> str:
    """PHP ``openssl_encrypt(json, 'aes-256-ecb', secret, OPENSSL_RAW_DATA)``
    then base64 (PKCS7 padding, the openssl default)."""
    padder = padding.PKCS7(128).padder()
    raw = padder.update(json.dumps(data).encode()) + padder.finalize()
    enc = Cipher(algorithms.AES(secret.encode()), modes.ECB()).encryptor()
    return base64.b64encode(enc.update(raw) + enc.finalize()).decode()


def decrypt(payload: str, secret: str) -> dict[str, Any]:
    """Inverse of :func:`encrypt`. Form posts turn ``+`` into spaces — put
    them back, as their PHP sample does. Raises ValueError on garbage."""
    blob = base64.b64decode(str(payload).replace(" ", "+"))
    dec = Cipher(algorithms.AES(secret.encode()), modes.ECB()).decryptor()
    raw = dec.update(blob) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    data = json.loads(unpadder.update(raw) + unpadder.finalize())
    if not isinstance(data, dict):
        raise ValueError("payload is not an object")
    return data


def notify_url() -> str:
    """Set ONCE in the PaisaPay merchant panel (it is not sent per order)."""
    return f"{settings.OKPAY_PUBLIC_API_BASE.rstrip('/')}/api/v1/finance/deposit/paisapay/notify"


def check_amount(amount: Decimal) -> None:
    if amount < MIN_AMOUNT:
        raise PaisaPayError(f"Online payment needs at least ₹{MIN_AMOUNT:,.0f}.")
    if amount > MAX_AMOUNT:
        raise PaisaPayError(f"Online payment allows up to ₹{MAX_AMOUNT:,.0f} per transaction.")


async def create_payin(amount: Decimal, *, token: str, secret: str, mobile: str, base: str = PROD_URL) -> dict[str, str]:
    check_amount(amount)
    client_txn_id = f"HB{int(time.time())}{secrets.randbelow(10**6):06d}"
    payload = encrypt(
        {
            "amount": f"{amount:.2f}",
            "mobile": (re.sub(r"\D", "", mobile or "")[-10:]) or "9999999999",
            "client_txn_id": client_txn_id,
        },
        secret,
    )
    try:
        async with httpx.AsyncClient(timeout=30.0) as c:
            res = await c.post(
                f"{base}/create_order.php",
                params={"response_type": "json"},
                data={"token": token, "payload": payload, "response_type": "json"},
                headers={"Accept": "application/json"},
            )
        data = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("paisapay_create_failed ref=%s: %s", client_txn_id, exc)
        raise PaisaPayError("Payment gateway is not responding. Please try again.") from exc
    if not isinstance(data, dict) or str(data.get("status") or "").lower() != "success" or not data.get("payment_url"):
        logger.warning("paisapay_create_rejected ref=%s resp=%s", client_txn_id, data)
        msg = data.get("message") if isinstance(data, dict) else None
        raise PaisaPayError(f"Payment gateway: {msg or 'request failed'}")
    return {"order_id": client_txn_id, "payment_url": str(data["payment_url"]), "gateway_order_id": str(data.get("order_id") or "")}


async def check_status(ref: str, *, token: str, base: str = PROD_URL) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=30.0) as c:
            res = await c.get(f"{base}/check_order_status.php", params={"token": token, "order_id": ref})
        data = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("paisapay_status_failed ref=%s: %s", ref, exc)
        raise PaisaPayError("Payment gateway is not responding. Please try again.") from exc
    if not isinstance(data, dict) or not data.get("status"):
        logger.warning("paisapay_status_rejected ref=%s resp=%s", ref, data)
        raise PaisaPayError("Payment gateway: status unavailable")
    return data


def paid_problem(data: dict[str, Any], *, want: Decimal) -> str | None:
    """Why a PaisaPay status answer must NOT credit a ``want``-rupee deposit,
    or None when it is a full, successful payment."""
    status = str(data.get("status") or "").strip().upper()
    if status != "SUCCESS":
        return f"status {status or '?'}"
    try:
        paid = Decimal(str(data.get("amount")))
    except (InvalidOperation, TypeError):
        return "bad amount"
    if paid + Decimal("0.01") < want:
        return "paid less than the deposit"
    return None


async def _deposit_and_creds(client_txn_id: str):
    from app.models.transaction import DepositRequest
    from app.models.user import User

    req = await DepositRequest.find_one(DepositRequest.idempotency_key == f"{KEY_PREFIX}:{client_txn_id}")
    if req is None:
        return None, None
    user = await User.get(req.user_id)
    admin_id = getattr(user, "assigned_admin_id", None) if user else None
    return req, (creds_of(await User.get(admin_id)) if admin_id else None)


async def confirm(client_txn_id: str) -> str:
    """Ask PaisaPay for this order's status and settle the deposit exactly
    once. Returns a short outcome ("credited", "marked failed", "status
    PENDING", ...)."""
    from app.services import univepay_service

    req, creds = await _deposit_and_creds(client_txn_id)
    if req is None or creds is None:
        return "unknown order"
    data = await check_status(client_txn_id, token=creds[0])
    if str(data.get("client_txn_id") or "") != client_txn_id:
        return "wrong order"
    problem = paid_problem(data, want=Decimal(str(req.amount)))
    if problem in ("status FAILED", "status FAIL"):
        return await univepay_service.reject_failed(req, "Payment failed at PaisaPay")
    if problem:
        return problem
    utr = str(data.get("utr") or "").strip()
    ref = utr if utr and utr.upper() != "NA" else str(data.get("order_id") or client_txn_id)
    return await univepay_service.credit_paid(
        req, f"PAISAPAY-{ref}", narration=f"Deposit via PaisaPay (order {client_txn_id})", tag="paisapay"
    )


async def handle_notify(form: dict[str, Any]) -> str:
    """A callback only tells us WHICH order moved; :func:`confirm` checks it
    with PaisaPay before any money moves. Never raises on a bad callback."""
    from app.models.user import User

    token = str(form.get("token") or "").strip()
    if not token:
        return "no token"
    admin = await User.find_one({"paisapay_token": token, "role": "ADMIN"})
    creds = creds_of(admin) if admin else None
    if creds is None:
        logger.warning("paisapay_notify_unknown_token fields=%s", sorted(form))
        return "unknown merchant"
    try:
        data = decrypt(str(form.get("payload") or ""), creds[1])
    except Exception:
        logger.warning("paisapay_notify_undecryptable fields=%s", sorted(form))
        return "bad payload"
    client_txn_id = str(data.get("client_txn_id") or "").strip()
    if not client_txn_id:
        return "no client_txn_id"
    return await confirm(client_txn_id)


async def reconcile_deposits(*, max_age_hours: int = 24) -> int:
    """Ask PaisaPay about every PENDING PaisaPay deposit of the last day, so a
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
        except PaisaPayError:
            continue  # gateway hiccup: next tick
    return credited


async def deposit_reconcile_loop(interval_sec: float = 60.0) -> None:
    import asyncio

    while True:
        try:
            n = await reconcile_deposits()
            if n:
                logger.info("paisapay_reconcile credited=%d", n)
        except Exception:
            logger.exception("paisapay_reconcile_loop tick failed")
        await asyncio.sleep(interval_sec)
