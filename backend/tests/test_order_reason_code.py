"""Orders monitor "Reason": every squareoff names its real cause - no "AUTO".

    cd backend && .venv/bin/python -m pytest -q tests/test_order_reason_code.py
"""
from types import SimpleNamespace
from typing import Any

from app.models.order import order_reason_code


def _o(pf, squareoff=True, stamped=None) -> Any:
    return SimpleNamespace(placed_from=pf, is_squareoff=squareoff, close_reason=stamped)


def test_squareoff_reasons():
    assert order_reason_code(_o("WEB")) == "USER"
    assert order_reason_code(_o("MOBILE")) == "USER"
    assert order_reason_code(_o("ADMIN")) == "ADMIN_CLOSE"
    assert order_reason_code(_o("ADMIN_KILL_SWITCH")) == "ADMIN_CLOSE"
    assert order_reason_code(_o("RISK_ENFORCER")) == "STOP_OUT"
    assert order_reason_code(_o("INTRADAY_ROLLOVER")) == "CARRY_FORWARD_FAIL"
    assert order_reason_code(_o("OVERNIGHT_DISABLED_CLOSE")) == "EOD_OVERNIGHT_DISABLED"
    assert order_reason_code(_o("RISK_ENFORCER", stamped="sl_hit")) == "SL_HIT"


def test_plain_orders():
    assert order_reason_code(_o("WEB", squareoff=False)) == "USER"
    assert order_reason_code(_o("ADMIN", squareoff=False)) == "ADMIN"
