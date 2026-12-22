"""NSE pending orders + SL/TP go at 15:40 IST, MCX at 23:55; none can be set
while that market is closed."""
import asyncio
from datetime import date, datetime

from app.api.v1.user import positions
from app.models.holiday import TradingHoliday
from app.services import eod_order_cleanup as eod
from app.utils import time_utils
from app.utils.time_utils import IST


def _at(h, m, d=24):
    return datetime(2026, 12, d, h, m, tzinfo=IST)  # Thu 24-Dec-2026


def test_sweep_due_times():
    nse, mcx = eod.SESSION_SWEEPS["NSE"], eod.SESSION_SWEEPS["MCX"]
    due = lambda g, h, m: eod.session_sweep_due(g[1], g[2], _at(h, m))  # noqa: E731
    assert due(nse, 15, 39) is None
    assert due(nse, 15, 40) == date(2026, 12, 24)
    assert due(nse, 8, 0) == date(2026, 12, 23)
    assert due(nse, 10, 0) is None
    assert due(mcx, 23, 54) is None
    assert due(mcx, 23, 55) == date(2026, 12, 24)
    assert due(mcx, 0, 30) == date(2026, 12, 23)


def test_sweep_runs_once_per_close(monkeypatch):
    calls = []

    async def fake(prefixes, sweep_t):
        calls.append(prefixes[0])
        return {}

    monkeypatch.setattr(eod, "sweep_closed_session", fake)
    monkeypatch.setattr(eod, "_last_session_sweep", {})
    for h, m in ((15, 41), (16, 0), (23, 55), (23, 58)):
        asyncio.run(eod.run_session_sweeps(_at(h, m)))
    asyncio.run(eod.run_session_sweeps(_at(0, 10, 25)))  # after midnight: same closes
    assert calls == ["NSE", "MCX"]


def test_closed_market_error(monkeypatch):
    async def no_holiday(*a, **k):
        return None

    monkeypatch.setattr(TradingHoliday, "find_one", no_holiday)

    def err(seg, h, m, d=24):
        monkeypatch.setattr(time_utils, "now_ist", lambda: _at(h, m, d))
        return asyncio.run(positions.closed_market_error(seg, "MCX")) or ""

    assert err("MCX_FUT", 23, 40) == ""
    assert "MCX market is closed" in err("MCX_FUT", 23, 56)
    assert "NSE market is closed" in err("NFO_FUTURE", 15, 45)
    assert err("NFO_FUTURE", 11, 0) == ""
    assert "closed" in err("NFO_FUTURE", 11, 0, d=26)  # Saturday
    assert err("CRYPTO_SPOT", 3, 0) == ""
    assert err("CDS_FUTURE", 23, 59) == ""


def test_closed_market_error_holiday(monkeypatch):
    async def holiday(*a, **k):
        return object()

    monkeypatch.setattr(TradingHoliday, "find_one", holiday)
    monkeypatch.setattr(time_utils, "now_ist", lambda: _at(11, 0))
    assert "closed" in (asyncio.run(positions.closed_market_error("NSE_EQ", "NSE")) or "")


def test_leg_changed():
    assert not positions._leg_changed(None, "100")
    assert not positions._leg_changed(0, "100")
    assert not positions._leg_changed("100", "100.00")
    assert positions._leg_changed("101", "100")
    assert positions._leg_changed(100, None)
