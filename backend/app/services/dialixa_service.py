"""Dialixa CRM — an admin's new clients land as Leads in their Dialixa workspace.

Wired for admins carrying ``dialixa_api_key`` on their User doc (first:
ADM41121393, 1trade). Per Dialixa's Developer Center (app.dialixa.com →
Settings → Developer Center → Lead API):

    POST https://app.dialixa.com/api/v1/lead-api/leads
    X-API-Key: <key>        Idempotency-Key: <unique per lead>
    {name, phone, email?, source?, customFields?, skipIfExists?}

``skipIfExists`` returns the existing lead for a number that already has one,
and the Idempotency-Key makes a retried push safe.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from app.models.user import User

logger = logging.getLogger(__name__)

BASE_URL = "https://app.dialixa.com/api/v1"


def key_of(admin) -> str | None:
    """This ADMIN's Dialixa API key, or None when the CRM isn't wired."""
    key = str(getattr(admin, "dialixa_api_key", None) or "").strip()
    return key or None


def lead_payload(user) -> dict[str, Any]:
    return {
        "name": (user.full_name or "").strip() or user.user_code,
        "phone": user.mobile,
        "email": user.email,
        # Self sign-ups have no creator; admin-panel accounts carry the admin.
        "source": "Admin panel" if getattr(user, "created_by", None) else "Website",
        "customFields": {"Client code": user.user_code},
        "skipIfExists": True,
    }


async def push_lead(user, key: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as c:
        res = await c.post(
            f"{BASE_URL}/lead-api/leads",
            json=lead_payload(user),
            headers={"X-API-Key": key, "Idempotency-Key": f"hb-client-{user.id}"},
        )
    if res.status_code >= 400:
        logger.warning(
            "dialixa_lead_rejected user=%s status=%s body=%s", user.user_code, res.status_code, res.text[:200]
        )
        return {}
    data = res.json()
    logger.info("dialixa_lead_added user=%s lead=%s", user.user_code, data.get("id"))
    return data


async def push_new_client(user) -> None:
    """Add a freshly created client to its admin's Dialixa, if wired.
    ponytail: no retry queue — a push lost to a Dialixa outage is re-sent by
    re-running push_lead for that user (skipIfExists keeps it single)."""
    if getattr(user, "is_demo", False) or not getattr(user, "assigned_admin_id", None):
        return
    admin = await User.get(user.assigned_admin_id)
    key = key_of(admin) if admin else None
    if key:
        await push_lead(user, key)
