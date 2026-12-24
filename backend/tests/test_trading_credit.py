"""Admin credit trades and stops out like cash but only money above it is
withdrawable; Deduct Credit drops lost credit without a debit."""
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app.services.wallet_service import credit_deduction, withdrawable


def _w(avail, used=0, credit=0) -> Any:
    return SimpleNamespace(
        available_balance=Decimal(avail), used_margin=Decimal(used), trading_credit=Decimal(credit)
    )


def test_withdrawable():
    assert withdrawable(_w(10000, credit=10000)) == 0            # credit only
    assert withdrawable(_w(12000, credit=10000)) == 2000         # 10K credit + 2K profit
    assert withdrawable(_w(7000, 5000, credit=10000)) == 2000    # profit while credit is margined
    assert withdrawable(_w(4000, credit=10000)) == 0             # credit partly lost
    assert withdrawable(_w(1500, 9000, credit=0)) == 1500        # no credit: free cash as before
    assert withdrawable(_w(-50, credit=0)) == 0


def test_credit_deduction():
    assert credit_deduction(_w(12000, credit=10000), Decimal(10000)) == (10000, 10000)
    assert credit_deduction(_w(4000, credit=10000), Decimal(10000)) == (10000, 4000)   # 6K lost, 4K left
    assert credit_deduction(_w(4000, credit=10000), Decimal(5000)) == (5000, 0)        # only lost part
    assert credit_deduction(_w(2000, 8000, credit=10000), Decimal(10000)) == (2000, 2000)  # 8K in margin
    assert credit_deduction(_w(12000, credit=10000), Decimal(50000)) == (10000, 10000)  # capped at credit
    assert credit_deduction(_w(-100, credit=1000), Decimal(1000)) == (1000, 0)


def test_open_loss_comes_off_own_money_first():
    assert withdrawable(_w(7000, 5000, credit=10000), Decimal(-1500)) == 500
    assert withdrawable(_w(7000, 5000, credit=10000), Decimal(900)) == 2000     # open profit not paid early
    assert withdrawable(_w(7000, 5000, credit=0), Decimal(-6000)) == 7000       # no credit: unchanged rule
