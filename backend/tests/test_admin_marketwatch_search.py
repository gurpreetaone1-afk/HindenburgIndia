"""Admin Market Watch search reads the Kite catalog, not only mirrored rows.

    cd backend && .venv/bin/python -m pytest -q tests/test_admin_marketwatch_search.py
"""
from app.api.v1.admin.marketwatch import _kite_matches


def _r(sym, it, exp, name):
    return {"symbol": sym, "instrumentType": it, "expiry": exp, "name": name}


ROWS = [
    _r("BIOCON27JANFUT", "FUT", "2099-01-25", "BIOCON"),
    _r("BIOCON26DEC350CE", "CE", "2098-12-29", "BIOCON"),
    _r("BIOCON26DECFUT", "FUT", "2098-12-29", "BIOCON"),
    _r("BIOCON25NOVFUT", "FUT", "2020-11-27", "BIOCON"),  # expired
    _r("INDHOTEL26DECFUT", "FUT", "2098-12-29", "INDHOTEL"),
]


def _syms(q, types=("FUT",)):
    return [r["symbol"] for r in _kite_matches(ROWS, types, q, 30)]


def test_futures_nearest_first_expired_dropped():
    assert _syms("biocon") == ["BIOCON26DECFUT", "BIOCON27JANFUT"]


def test_month_without_year_digits():
    assert _syms("BIOCONDEC") == ["BIOCON26DECFUT"]
    assert _syms("INDHOTEL DEC") == ["INDHOTEL26DECFUT"]


def test_options_bucket():
    assert _syms("BIOCON", ("CE", "PE")) == ["BIOCON26DEC350CE"]
