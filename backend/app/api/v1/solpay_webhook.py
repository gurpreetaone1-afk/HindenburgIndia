"""SOLPay pay-in callback (public, no auth) — see services/solpay_service.py.

  POST /finance/deposit/solpay/notify   signed JSON → confirm → credit

Sent per order as ``callbackUrl`` (nothing to set in the SOLPay panel).
The callback only names the order; the credit happens on SOLPay's own
status answer (solpay_service.confirm), never on the callback body.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/deposit/solpay", tags=["solpay"])


@router.post("/notify", response_class=PlainTextResponse)
async def solpay_notify(request: Request) -> PlainTextResponse:
    from app.services import solpay_service

    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return PlainTextResponse("ERROR", status_code=400)
    try:
        outcome = await solpay_service.handle_notify(body)
    except solpay_service.SolPayError:
        # Status API unreachable right now: no "success" so SOLPay retries (and
        # the 60 s reconcile loop catches it anyway).
        logger.warning("solpay_notify_status_unavailable")
        return PlainTextResponse("ERROR", status_code=500)
    except Exception:
        logger.exception("solpay_notify_failed")
        return PlainTextResponse("ERROR", status_code=500)
    logger.info("solpay_notify -> %s", outcome)
    return PlainTextResponse("success")
