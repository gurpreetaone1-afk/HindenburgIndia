"""All-users FIFO view: a closed position expands into its own FIFO rows.

    cd backend && .venv/bin/python -m pytest -q tests/test_admin_fifo_all_users.py
"""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from app.api.v1.admin import trading

INST = SimpleNamespace(symbol="GAIL26DECFUT", segment="NSE_FUT", exchange="NFO", lot_size=3550, token="T1")
MIS = SimpleNamespace(value="MIS")


def _pos(uid, opened, closed) -> Any:
    return SimpleNamespace(user_id=uid, instrument=INST, opened_at=opened, closed_at=closed)


def _ev(rid, opened, closed, tok="T1"):
    return {
        "_row_id": rid, "instrument": INST, "instrument_token": tok, "product_type": MIS,
        "opened_side": "BUY", "qty": 100.0, "entry_price": 186.46, "close_price": 186.34,
        "gross_pnl": -12.0, "brokerage": 1.0, "opened_at": opened, "closed_at": closed,
    }


def test_expand(monkeypatch):
    d = lambda h, m: datetime(2026, 12, 18, h, m)  # noqa: E731
    walk = [
        _ev("fifo_a_1", d(10, 9), d(12, 20)),   # this cycle, final close
        _ev("fifo_a_0", d(10, 9), d(11, 0)),    # this cycle, partial close
        _ev("fifo_old", d(9, 0), d(9, 30)),     # earlier cycle
        _ev("fifo_x", d(10, 9), d(11, 0), tok="T2"),  # other symbol
    ]

    async def fake_walk(uid, *, skip=0, limit=25):
        return (walk if uid == "U1" else []), 0

    monkeypatch.setattr(trading.position_service, "list_closed_trade_events_fifo", fake_walk)
    rows = [_pos("U1", d(10, 9), d(12, 20)), _pos("U2", d(10, 0), d(11, 0))]
    out = [{"id": "p1", "user_code": "AHD1", "order_type": "MARKET"}, {"id": "p2", "user_code": "B"}]

    got = asyncio.run(trading._expand_closed_rows_fifo(rows, out))  # type: ignore[arg-type]

    assert [r["id"] for r in got] == ["fifo_a_1", "fifo_a_0", "p2"]
    assert all(r["user_code"] == "AHD1" and r["order_type"] == "MARKET" for r in got[:2])
    assert got[0]["opening_quantity"] == 100.0 and got[0]["ltp"] == "186.34"
