"""No Target while the Risk Management profit hold is still running: a TP fires
as a system close that skips the hold timer.

    cd backend && .venv/bin/python -m pytest -q tests/test_tp_hold.py
"""
from datetime import timedelta

from app.services.order_validator import tp_hold_error
from app.utils.time_utils import now_utc

RISK = {"profitTradeHoldMinSeconds": 300}


def test_new_position_is_blocked_with_time_left():
    msg = tp_hold_error(RISK, None)
    assert msg and "5 min hold" in msg and "5 min left" in msg


def test_young_position_is_blocked():
    msg = tp_hold_error(RISK, now_utc() - timedelta(seconds=200))
    assert msg and "left" in msg


def test_hold_over_allows_target():
    assert tp_hold_error(RISK, now_utc() - timedelta(seconds=301)) is None


def test_no_hold_configured_allows_target():
    assert tp_hold_error({}, None) is None
    assert tp_hold_error({"profitTradeHoldMinSeconds": 0}, None) is None


def test_naive_opened_at_is_treated_as_utc():
    naive = (now_utc() - timedelta(seconds=400)).replace(tzinfo=None)
    assert tp_hold_error(RISK, naive) is None
