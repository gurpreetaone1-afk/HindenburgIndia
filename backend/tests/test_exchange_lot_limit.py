"""Max Exchange Lots = total open lots across one admin segment row."""
from types import SimpleNamespace

from app.services.order_validator import row_open_lots


def _pos(pid, segment, symbol, qty, lot_size):
    return SimpleNamespace(
        id=pid, quantity=qty, instrument=SimpleNamespace(segment=segment, symbol=symbol, lot_size=lot_size)
    )


def test_row_open_lots_sums_every_script_of_the_row():
    # 2 lots short in each of 4 MCX futures = 8.
    book = [
        _pos(1, "MCX_FUTURE", "GOLDM27JANFUT", -20, 10),
        _pos(2, "MCX_FUTURE", "SILVERM27FEBFUT", -10, 5),
        _pos(3, "MCX_FUTURE", "ZINCMINI27JANFUT", -2000, 1000),
        _pos(4, "MCX_FUTURE", "NATGASLITE27JANFUT", -2500, 1250),
        _pos(5, "NSE_EQ", "RELIANCE", 50, 1),  # other row, ignored
    ]
    assert row_open_lots(book, "MCX_FUT") == 8
    assert row_open_lots(book, "MCX_FUT", skip_id=1) == 6  # own script counted separately
