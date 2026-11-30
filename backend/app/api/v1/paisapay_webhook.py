"""PaisaPay pay-in callback (public, no auth) — see services/paisapay_service.py.

  POST /finance/deposit/paisapay/notify   token + encrypted payload → confirm → credit

Register ONCE in the PaisaPay merchant panel (Security / Webhook URL):
    https://api.hindenburgindia.live/api/v1/finance/deposit/paisapay/notify

The callback only names the order; the credit happens on PaisaPay's own
status-API answer (paisapay_service.confirm), never on the callback body.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/deposit/paisapay", tags=["paisapay"])


@router.post("/notify", response_class=PlainTextResponse)
async def paisapay_notify(request: Request) -> PlainTextResponse:
    from app.services import paisapay_service

    try:
        form = {k: str(v) for k, v in (await request.form()).items()}
    except Exception:
        form = {}
    try:
        outcome = await paisapay_service.handle_notify(form)
    except paisapay_service.PaisaPayError:
        # Status API unreachable right now: 500 so PaisaPay retries (and the
        # 60 s reconcile loop catches it anyway).
        logger.warning("paisapay_notify_status_unavailable")
        return PlainTextResponse("ERROR", status_code=500)
    except Exception:
        logger.exception("paisapay_notify_failed")
        return PlainTextResponse("ERROR", status_code=500)
    logger.info("paisapay_notify -> %s", outcome)
    # PaisaPay wants HTTP 200 + "success" to stop retrying.
    return PlainTextResponse("success")
