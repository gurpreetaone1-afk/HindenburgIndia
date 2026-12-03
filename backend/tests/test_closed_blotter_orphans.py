"""Closed blotter vs fills its position no longer explains. Real case
CL90531147 SILVER26DECFUT: a 4 Nov position SELL 15 / BUY 10 that the engine
closed (5 stray), then an admin BUY 30 @ 18,779 whose OPEN position was
force-deleted (the fill stayed). The blotter paired them into a phantom
SELL 5 186,480 -> 18,779 = +8,38,505 (later +1,74,690) that never touched
the wallet."""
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

T0 = datetime(2026, 11, 4, 15, 8, 53, tzinfo=timezone.utc)
INST = InstrumentRef(token="SILV", symbol="SILVER26DECFUT", exchange=Exchange.MCX, segment="MCX_FUT", lot_size=30)
D = lambda v: Decimal128(str(v))  # noqa: E731
MIS, BUY, SELL = ProductType.MIS, OrderAction.BUY, OrderAction.SELL


def _trade(uid, n, at, action, qty, price, pnl=None, basis=None):
    return Trade(
        trade_number=f"T{n}", order_id=PydanticObjectId(), user_id=uid, instrument=INST,
        action=action, product_type=MIS, quantity=qty, price=D(price),
        pnl_inr=D(pnl) if pnl is not None else None, close_basis=D(basis) if basis is not None else None,
        executed_at=at,
    )


def _pos(uid, side, oq, avg, ltp, opened, closed, rpnl):
    return Position(
        user_id=uid, instrument=INST, segment_type="MCX_FUT", product_type=MIS, opened_side=side,
        quantity=0, opening_quantity=oq, avg_price=D(avg), ltp=D(ltp), realized_pnl=D(rpnl),
        status=PositionStatus.CLOSED, opened_at=opened, closed_at=closed, close_reason="AUTO",
    )


@pytest.mark.asyncio
async def test_no_phantom_rows_from_strays_and_orphans():
    db = AsyncMongoMockClient()["blotter_orphans"]
    await init_beanie(database=db, document_models=[Trade, Position])
    uid = PydanticObjectId()
    p1_close = T0 + timedelta(minutes=1, seconds=25)
    orphan_at = T0 + timedelta(days=8)                     # its open position was deleted
    p2_open = T0 + timedelta(days=23)
    p2_close = p2_open + timedelta(seconds=20)
    for t in (
        _trade(uid, 1, T0, SELL, 15, 186480),
        _trade(uid, 2, p1_close - timedelta(milliseconds=8), BUY, 10, 186483, pnl=-30, basis=186480),
        _trade(uid, 3, orphan_at, BUY, 30, 18779),           # orphan: no position behind it
        _trade(uid, 4, p2_open, BUY, 30, 151542),
        _trade(uid, 5, p2_close, SELL, 30, 151501, pnl=-1230, basis=151542),
    ):
        await t.insert()
    for p in (
        _pos(uid, SELL, 15, 186480, 186483, T0, p1_close, -30),
        _pos(uid, BUY, 30, 151542, 151501, p2_open, p2_close + timedelta(milliseconds=6), -1230),
    ):
        await p.insert()

    rows, _ = await list_closed_trade_events_fifo(uid, limit=50)
    got = sorted((r["opened_side"], r["qty"], round(r["entry_price"]), r["close_price"], round(r["gross_pnl"])) for r in rows)
    assert got == sorted([
        ("SELL", 10, 186480, 186483.0, -30),
        ("BUY", 30, 151542, 151501.0, -1230),
    ]), got
    assert round(sum(r["gross_pnl"] for r in rows)) == -1260  # = the positions' realised P&L
