"""Live bid/ask on /ws/marketdata carries the user's POOL spread (admin /
broker / sub-admin tier via get_effective_settings), fixed and floating."""
import json
from typing import Any

from app.api.ws import market_ws
from app.core.ws_hub import MarketTickHub
from app.services import netting_service


async def _meta_for(monkeypatch, spread_type, pips) -> dict[str, Any]:
    async def seg(_tok):
        return ("CRYPTO_SPOT", "BTCUSD")

    async def eff(_uid, _row, **_kw):
        return {"settings": {"spread_type": spread_type, "spread_pips": pips}}

    monkeypatch.setattr(market_ws.market_data_service, "get_segment_for_token", seg)
    monkeypatch.setattr(netting_service, "get_effective_settings", eff)
    meta = await market_ws._load_spread_meta("u1")
    assert meta is not None
    await market_ws._register_token_segment("T", meta)
    return meta


def _frame(meta, bid, ask):
    hub = MarketTickHub()
    ws: Any = object()
    hub.attach_meta(ws, meta)
    out = hub._frame_for_ws(None, {"token": "T", "ltp": 100.0, "bid": bid, "ask": ask}, ws, "DEFAULT")
    if out == "DEFAULT" or out is None:
        return out
    q = json.loads(out)["payload"][0]
    return q["bid"], q["ask"]


async def test_fixed_pool_spread_reaches_ws(monkeypatch):
    meta = await _meta_for(monkeypatch, "fixed", 40)
    assert meta["spreads"] == {"CRYPTO": {"pips": 40.0, "type": "fixed"}}
    assert _frame(meta, 99.99, 100.01) == (80.0, 120.0)


async def test_floating_pool_spread(monkeypatch):
    meta = await _meta_for(monkeypatch, "floating", 0.5)
    assert _frame(meta, 99.99, 100.01) == (99.75, 100.25)  # tight book -> widened
    assert _frame(meta, 99.0, 101.0) == (99.0, 101.0)  # wide book -> kept


async def test_no_spread_and_anonymous(monkeypatch):
    meta = await _meta_for(monkeypatch, "fixed", 0)
    assert meta["spreads"] == {}
    assert _frame(meta, 99.99, 100.01) == "DEFAULT"
    assert await market_ws._load_spread_meta(None) is None
