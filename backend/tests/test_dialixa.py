"""Dialixa CRM: a new client is pushed as a Lead with the admin's key."""
from types import SimpleNamespace

import httpx

from app.services import dialixa_service as dx

U = SimpleNamespace(
    id="u1", full_name="Rahul", user_code="CL1", mobile="9876543210", email="r@x.in",
    created_by=None, is_demo=False, assigned_admin_id=None,
)


def test_payload_and_key():
    p = dx.lead_payload(U)
    assert (p["name"], p["phone"], p["email"], p["source"]) == ("Rahul", "9876543210", "r@x.in", "Website")
    assert p["customFields"] == {"Client code": "CL1"} and p["skipIfExists"] is True
    assert dx.lead_payload(SimpleNamespace(**{**vars(U), "created_by": "adm"}))["source"] == "Admin panel"
    assert dx.key_of(SimpleNamespace(dialixa_api_key=" k ")) == "k"
    assert dx.key_of(SimpleNamespace()) is None


async def test_push_lead_sends_key_and_idempotency(monkeypatch):
    seen = {}

    def handler(req):
        seen.update(key=req.headers["X-API-Key"], idem=req.headers["Idempotency-Key"], url=str(req.url))
        return httpx.Response(201, json={"id": "L1"})

    real = httpx.AsyncClient

    def fake_client(**kw):
        return real(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(dx.httpx, "AsyncClient", fake_client)
    assert (await dx.push_lead(U, "KEY"))["id"] == "L1"
    assert seen == {"key": "KEY", "idem": "hb-client-u1", "url": f"{dx.BASE_URL}/lead-api/leads"}


async def test_demo_and_unowned_skipped():
    # Both return before any DB read or HTTP call.
    await dx.push_new_client(SimpleNamespace(is_demo=True, assigned_admin_id="a"))
    await dx.push_new_client(SimpleNamespace(is_demo=False, assigned_admin_id=None))
