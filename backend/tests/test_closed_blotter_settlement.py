"""Closed blotter across a weekly settlement when the opening fill is MIS but
the carried position is NRML (15:30 carry rollover). Real case: CL30021620
NIFTY26DECFUT showed a phantom BUY 24,994.10 -> 25,955.30 (+31,239) and a
fresh SELL as a BUY at -659.75, because the settlement only reset the NRML
FIFO queue and the MIS opening fill stayed queued forever."""
from datetime import datetime, timedelta, timezone

import pytest
from beanie import PydanticObjectId, init_beanie
from bson import Decimal128
from mongomock_motor import AsyncMongoMockClient

from app.models._base import Exchange
from app.models.order import InstrumentRef, OrderAction, ProductType
from app.models.position import Position, PositionStatus
from app.models.trade import Trade
from app.services.position_service import list_closed_trade_events_fifo

T0 = datetime(2026, 11, 6, 8, 18, tzinfo=timezone.utc)
INST = InstrumentRef(token="NFUT", symbol="NIFTY26DECFUT", exchange=Exchange.NFO, segment="NFO_FUT", lot_size=65)
D = lambda v: Decimal128(str(v))  # noqa: E731


def _trade(uid, n, at, action, product, qty, price, pnl=None, basis=None):
    return Trade(
        trade_number=f"T{n}", order_id=PydanticObjectId(), user_id=uid, instrument=INST,
        action=action, product_type=product, quantity=qty, price=D(price),
        pnl_inr=D(pnl) if pnl is not None else None, close_basis=D(basis) if basis is not None else None,
        executed_at=at,
    )


def _pos(uid, product, side, qty, avg, ltp, opened, closed, reason, rpnl):
    return Position(
        user_id=uid, instrument=INST, segment_type="NFO_FUT", product_type=product, opened_side=side,
        quantity=qty, opening_quantity=abs(qty) or 65, avg_price=D(avg), ltp=D(ltp), realized_pnl=D(rpnl),
        status=PositionStatus.CLOSED, opened_at=opened, closed_at=closed, close_reason=reason,
    )


@pytest.mark.asyncio
async def test_settlement_drains_mis_opening_fill():
    db = AsyncMongoMockClient()["blotter_test"]
    await init_beanie(database=db, document_models=[Trade, Position])
    uid = PydanticObjectId()
    settle, close1 = T0 + timedelta(days=1, hours=9), T0 + timedelta(days=2, hours=19)
    s_open, s_close = T0 + timedelta(days=18, hours=23), T0 + timedelta(days=19, hours=2)
    MIS, NRML, BUY, SELL = ProductType.MIS, ProductType.NRML, OrderAction.BUY, OrderAction.SELL
    for t in (
        _trade(uid, 1, T0, BUY, MIS, 65, 24994.1),                                   # opened as MIS
        _trade(uid, 2, close1, SELL, NRML, 65, 25105, pnl=-2275, basis=25140),       # closes carried NRML
        _trade(uid, 3, s_open, SELL, MIS, 32.5, 25955.3),                            # fresh short
        _trade(uid, 4, s_close, BUY, MIS, 32.5, 25935, pnl=659.75, basis=25955.3),
    ):
        await t.insert()
    for p in (
        _pos(uid, NRML, BUY, 65, 24994.1, 25140, T0, settle, "WEEKLY_SETTLEMENT", 9483.5),
        _pos(uid, NRML, BUY, 0, 25140, 25105, settle, close1, "USER", -2275),
        _pos(uid, MIS, SELL, 0, 25955.3, 25935, s_open, s_close, "USER", 659.75),
    ):
        await p.insert()

    rows, _ = await list_closed_trade_events_fifo(uid, limit=50)
    got = sorted((r["opened_side"], r["qty"], round(r["entry_price"], 2), r["close_price"], round(r["gross_pnl"], 2)) for r in rows)
    assert got == sorted([
        ("BUY", 65, 24994.1, 25140.0, 9483.5),       # settlement row
        ("BUY", 65, 25140.0, 25105.0, -2275.0),      # carried cycle closed
        ("SELL", 32.5, 25955.3, 25935.0, 659.75),    # the fresh short, a profit
    ]), got
