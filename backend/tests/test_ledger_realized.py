"""Realised P&L from the wallet ledger: the P&L report and the Wallet card's
"Realised P&L" must agree, including closes with no fill (expiry / weekly
settlement) and admin reopen reversals (CL97860789: report +7.3 L, card -6,480)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from beanie import PydanticObjectId, init_beanie
from bson import Decimal128, ObjectId
from mongomock_motor import AsyncMongoMockClient

from app.api.v1.user import reports
from app.models.order import Order
from app.models.position import Position
from app.models.trade import Trade
from app.models.transaction import WalletTransaction
from app.models.wallet import Wallet
from app.services import wallet_service
from app.utils.time_utils import now_utc


@pytest.mark.asyncio
async def test_ledger_realized_matches_card_and_report():
    db = AsyncMongoMockClient()["ledger_realized_test"]
    await init_beanie(database=db, document_models=[Wallet, WalletTransaction, Order, Position, Trade])
    uid = PydanticObjectId()
    now = now_utc()
    o_close, p_exp, p_reopen = ObjectId(), ObjectId(), ObjectId()
    await Order.get_motor_collection().insert_one({"_id": o_close, "instrument": {"symbol": "NIFTYCE"}})
    await Position.get_motor_collection().insert_many([
        {"_id": p_exp, "instrument": {"symbol": "SENSEXCE"}},
        {"_id": p_reopen, "instrument": {"symbol": "GODREJCP"}},
    ])
    await Wallet.get_motor_collection().insert_one(
        {"user_id": uid, "realized_pnl": Decimal128("0"), "version": 0}
    )

    def row(t, amt, narr, ref_type=None, ref=None, status="COMPLETED", ago=1):
        return {"user_id": uid, "transaction_type": t, "amount": Decimal128(amt), "narration": narr,
                "reference_type": ref_type, "reference_id": str(ref) if ref else None, "status": status,
                "created_at": now - timedelta(hours=ago)}

    await WalletTransaction.get_motor_collection().insert_many([
        row("PNL", "1000", "Realized profit on NIFTYCE close", "ORDER", o_close),
        row("CHARGES", "-40", "Charges for SELL NIFTYCE x 75", "ORDER", o_close),
        # expiry settlement: no fill, only the ledger row
        row("PNL", "-700", "Expiry settlement: loss on SENSEXCE", "EXPIRY_SETTLEMENT", p_exp),
        # weekly settlement profit, then a close admin later reopened
        row("PNL", "185", "Weekly settlement 2026-W47: profit on GODREJCP", "POSITION_SETTLEMENT", p_reopen),
        row("PNL", "-64.80", "Realized loss on GODREJCP close", "ORDER", ObjectId()),
        row("CHARGES", "-0.25", "Charges for SELL GODREJCP x 900", "ORDER", ObjectId()),
        row("REVERSAL", "65.05", "Reopen GODREJCP — reverse close P&L + brokerage (closed by AUTO; "
            "reopened by ADM1) [PnL cash ₹64.80, brokerage ₹0.25]", "Position", p_reopen),
        # hidden admin delete: skipped
        row("PNL", "5000", "Realized profit on HIDDEN close", "ORDER", ObjectId(), status="REVERSED"),
        # loss the balance couldn't cover: counts; a deposit recovery doesn't
        row("SETTLEMENT_OUTSTANDING_BOOKED", "-30", "Expiry settlement: loss on SENSEXCE "
            "(shortfall booked to outstanding)", "EXPIRY_SETTLEMENT", p_exp),
        row("SETTLEMENT_OUTSTANDING_RECOVERY", "30", "Recovered from deposit"),
        # outside the report window (40 days ago)
        row("PNL", "300", "Realized profit on NIFTYCE close", "ORDER", o_close, ago=24 * 40),
    ])

    by = await wallet_service.realized_by_symbol(uid)
    assert by["NIFTYCE"] == {"gross": Decimal("1300"), "charges": Decimal("40"), "closes": 2}
    assert by["SENSEXCE"]["gross"] == Decimal("-730")
    assert by["GODREJCP"]["gross"] == Decimal("185.00")      # reopened close fully undone
    assert by["GODREJCP"]["charges"] == Decimal("0.00")
    assert "HIDDEN" not in by and "Other" not in by

    assert await wallet_service.sync_realized_pnl(uid) == Decimal("755.00")
    w = await Wallet.get_motor_collection().find_one({"user_id": uid})
    assert w is not None
    assert w["realized_pnl"].to_decimal() == Decimal("755.00")

    class U:
        id = uid

    rep = await reports._pnl_payload(U, None, None)  # default window: last 30 days
    assert rep["total_realized"] == 455.0            # 755 minus the 40-day-old +300
    assert rep["total_brokerage"] == 40.0
    assert rep["total_net"] == rep["net_pnl"] == 415.0
    rows = {r["symbol"]: r["net_pnl"] for r in rep["rows"]}
    assert rows == {"NIFTYCE": 960.0, "SENSEXCE": -730.0, "GODREJCP": 185.0}
