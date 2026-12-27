"""FinoGo S2S webhook (public, no auth) — see services/finogo_service.py.

  POST /finance/deposit/finogo/notify   (set as the callback URL in the
  FinoGo console → API & Webhooks)

The body is never trusted: any call just makes us ask FinoGo's status API
about our pending FinoGo deposits, and only that answer moves money.
"""
from __future__ import annotations

import logging
import time

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/finance/deposit/finogo", tags=["finogo"])

# ponytail: per-worker throttle so spam on this public URL can't fan out into
# FinoGo status calls; a skipped hit is caught by the 60 s loop.
_MIN_GAP_SEC = 3.0
_last_run = 0.0


@router.post("/notify", response_class=PlainTextResponse)
async def finogo_notify() -> PlainTextResponse:
    from app.services import finogo_service

    global _last_run  # noqa: PLW0603
    if time.monotonic() - _last_run < _MIN_GAP_SEC:
        return PlainTextResponse("success")
    _last_run = time.monotonic()
    try:
        n = await finogo_service.reconcile_deposits()
    except Exception:
        # No "success" -> FinoGo retries; the 60 s loop catches it anyway.
        logger.exception("finogo_notify_failed")
        return PlainTextResponse("ERROR", status_code=500)
    logger.info("finogo_notify -> credited=%d", n)
    return PlainTextResponse("success")
