"""LIMIT orders are price-TOUCH orders for BUY and SELL alike: a limit above
or below the market stays pending until the price actually reaches it
(operator: "BUY LIMIT 100.10 at LTP 81.65 must wait for 100.10, never fill
just because 100.10 > 81"). Also covers a modify that moves the limit to the
other side of the market."""
from decimal import Decimal as D

from app.models.order import OrderAction, OrderType
from app.services.matching_engine import _should_fill
from app.services.order_service import limit_wait_up_for

BUY, SELL, LIMIT = OrderAction.BUY, OrderAction.SELL, OrderType.LIMIT


def fills(action, ltp, limit, placed_ltp):
    up = limit_wait_up_for(limit, placed_ltp)
    return _should_fill(LIMIT, action, D(str(ltp)), D(str(limit)), D("0"), up)


def test_buy_limit_above_market_waits_for_the_touch():
    assert not fills(BUY, 81.65, 100.10, placed_ltp=81.65)   # placed: stays pending
    assert not fills(BUY, 99.95, 100.10, placed_ltp=81.65)
    assert fills(BUY, 100.10, 100.10, placed_ltp=81.65)       # reached
    assert fills(BUY, 100.40, 100.10, placed_ltp=81.65)


def test_sell_limit_below_market_waits_for_the_touch():
    assert not fills(SELL, 81.65, 70, placed_ltp=81.65)
    assert fills(SELL, 70, 70, placed_ltp=81.65)
    assert fills(SELL, 69.5, 70, placed_ltp=81.65)


def test_ordinary_limits_still_work():
    assert not fills(BUY, 81.65, 75, placed_ltp=81.65)       # buy the dip
    assert fills(BUY, 74.9, 75, placed_ltp=81.65)
    assert not fills(SELL, 81.65, 90, placed_ltp=81.65)      # sell the rise
    assert fills(SELL, 90.2, 90, placed_ltp=81.65)


def test_modify_to_the_other_side_rereads_the_side():
    old_up = limit_wait_up_for(75, 81.65)                     # placed below market
    assert old_up is False
    # Kept as-is, a move to 100.10 would fire at once (81.65 <= 100.10):
    assert _should_fill(LIMIT, BUY, D("81.65"), D("100.10"), D("0"), old_up)
    # The modify endpoint re-reads the side, so it waits for the touch:
    new_up = limit_wait_up_for(100.10, 81.65)
    assert not _should_fill(LIMIT, BUY, D("81.65"), D("100.10"), D("0"), new_up)
    assert _should_fill(LIMIT, BUY, D("100.10"), D("100.10"), D("0"), new_up)
