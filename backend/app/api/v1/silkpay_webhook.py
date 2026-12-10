"""SilkPay pay-in callback (public, no auth) — see services/silkpay_service.py.

  POST /finance/deposit/silkpay/notify   signed JSON → confirm → credit

Sent per order as ``notifyUrl`` (nothing to set in the SilkPay console).
The callback only names the order; the credit happens on SilkPay's own
signed query answer (silkpay_service.confirm), never on the callback body.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/deposit/silkpay", tags=["silkpay"])


@router.post("/notify", response_class=PlainTextResponse)
async def silkpay_notify(request: Request) -> PlainTextResponse:
    from app.services import silkpay_service

    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return PlainTextResponse("ERROR", status_code=400)
    try:
        outcome = await silkpay_service.handle_notify(body)
    except silkpay_service.SilkPayError:
        # Query API unreachable right now: no "OK" so SilkPay retries (and the
        # 60 s reconcile loop catches it anyway).
        logger.warning("silkpay_notify_status_unavailable")
        return PlainTextResponse("ERROR", status_code=500)
    except Exception:
        logger.exception("silkpay_notify_failed")
        return PlainTextResponse("ERROR", status_code=500)
    logger.info("silkpay_notify -> %s", outcome)
    # SilkPay wants HTTP 200 + plain-text "OK" to stop retrying.
    return PlainTextResponse("OK")
