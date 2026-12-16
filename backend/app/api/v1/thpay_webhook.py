"""THPay pay-in callback (public, no auth) — see services/thpay_service.py.

  GET|POST /finance/deposit/thpay/notify   mchOrderNo → confirm → credit

Sent per order as notifyUrl (GET query by default). The callback only names
the order; the credit happens on THPay's own query-API answer.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/deposit/thpay", tags=["thpay"])


@router.api_route("/notify", methods=["GET", "POST"], response_class=PlainTextResponse)
async def thpay_notify(request: Request) -> PlainTextResponse:
    from app.services import thpay_service

    params = dict(request.query_params)
    if not params.get("mchOrderNo"):
        try:
            if "json" in (request.headers.get("content-type") or ""):
                body = await request.json()
                params = {k: str(v) for k, v in body.items()} if isinstance(body, dict) else {}
            else:
                params = {k: str(v) for k, v in (await request.form()).items()}
        except Exception:
            params = {}
    try:
        outcome = await thpay_service.handle_notify(params)
    except thpay_service.ThPayError:
        # Query API unreachable right now: not SUCCESS, so THPay retries (and
        # the 60 s reconcile loop catches it anyway).
        logger.warning("thpay_notify_status_unavailable")
        return PlainTextResponse("ERROR", status_code=500)
    except Exception:
        logger.exception("thpay_notify_failed")
        return PlainTextResponse("ERROR", status_code=500)
    logger.info("thpay_notify -> %s", outcome)
    return PlainTextResponse("SUCCESS")
