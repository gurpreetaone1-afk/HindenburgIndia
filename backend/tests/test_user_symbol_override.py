"""A user's per-symbol override (typed as a bare underlying like SILVERM in the
admin User Overrides screen) must apply to the real contract the brokerage
and margin resolver is asked about (SILVERM27FEBFUT)."""
from types import SimpleNamespace

from app.services.netting_service import pick_user_symbol_row


def _row(sym, commission):
    return SimpleNamespace(symbol=sym, commission=commission)


ROWS = [_row(None, 500), _row("SILVERM", 200), _row("GOLDM", 200), _row("CRUDEM", 200)]


def _commission(symbol, rows=ROWS):
    r = pick_user_symbol_row(rows, symbol)
    return r and r.commission


def test_bare_underlying_matches_its_contracts_only():
    assert _commission("SILVERM27FEBFUT") == 200
    assert _commission("GOLDM27FEBFUT") == 200
    # Silver micro and full gold are other contracts: no bleed-over.
    assert _commission("SILVERMIC27FEBFUT") is None
    assert _commission("GOLD27FEBFUT") is None
    # The segment-wide row (symbol None) is never a symbol match.
    assert _commission(None) is None


def test_exact_and_pattern_rows():
    rows = [_row("SILVERMFUT", 150), _row("SILVERM", 200), _row("SILVERM27FEBFUT", 100)]
    assert _commission("SILVERM27FEBFUT", rows) == 100  # exact wins
    assert _commission("SILVERM27APRFUT", rows) == 150  # longer key beats bare name
    assert _commission("NIFTY26JAN22500CE", [_row("NIFTY", 50)]) == 50
    assert _commission("NIFTYNXT5026JANFUT", [_row("NIFTY", 50)]) is None
