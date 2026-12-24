"""Wallet — single document per user holding all balance figures.

Money is stored as Decimal128. Updates must occur inside MongoDB transactions
(see services/wallet_service.py).
"""

from __future__ import annotations

from beanie import Indexed, PydanticObjectId
from bson import Decimal128
from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.models._base import TimestampMixin
from app.models._types import Money


def _zero() -> Decimal128:
    return Decimal128("0")


class Wallet(TimestampMixin):
    user_id: Indexed(PydanticObjectId, unique=True)  # type: ignore[valid-type]

    available_balance: Money = Field(default_factory=_zero)
    used_margin: Money = Field(default_factory=_zero)
    realized_pnl: Money = Field(default_factory=_zero)
    unrealized_pnl: Money = Field(default_factory=_zero)
    credit_limit: Money = Field(default_factory=_zero)
    # Admin "Add Credit": already INSIDE available_balance (so it margins and
    # stops out like cash) but not withdrawable — only money above it is
    # (wallet_service.withdrawable). Losses eat it; a deposit or Add Fund writes off
    # the part already lost so the user's own money never gets locked.
    trading_credit: Money = Field(default_factory=_zero)
    # Lost credit written off (by a deposit / Add Fund, or a Deduct Credit
    # with no cash to take). A later admin loss REVERSAL turns it back into
    # trading_credit so the reversed loss doesn't become withdrawable cash.
    credit_written_off: Money = Field(default_factory=_zero)

    # Unrecovered settlement loss — when a stop-out force-close booked a
    # realized loss that exceeded available_balance + credit_limit, the
    # uncoverable shortfall sits here. Recovered automatically against the
    # next DEPOSIT (deducted before crediting available_balance). Read-only
    # for the user; modified only by wallet_service.force_debit and the
    # DEPOSIT recovery branch in wallet_service.adjust.
    settlement_outstanding: Money = Field(default_factory=_zero)
    # Part of settlement_outstanding a WEEKLY SETTLEMENT booked only because
    # the user's cash sat in carried margin at that moment. It is netted from
    # the user's own money as that frees up (a later profit in the batch,
    # released margin) — see wallet_service.net_weekly_phantom.
    phantom_settlement: Money = Field(default_factory=_zero)

    total_deposits: Money = Field(default_factory=_zero)
    total_withdrawals: Money = Field(default_factory=_zero)
    total_brokerage: Money = Field(default_factory=_zero)
    total_charges: Money = Field(default_factory=_zero)

    # Optimistic-locking version. Increment on each financial mutation.
    version: int = 0

    class Settings:
        name = "wallets"
        indexes = [IndexModel([("user_id", ASCENDING)], unique=True)]
