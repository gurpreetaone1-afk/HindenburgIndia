from datetime import UTC, datetime, timedelta

from app.services.report_pdf_service import _fmt_money, _num, build_full_tradebook_pdf, fmt_hold


def test_num_reads_preformatted_values():
    # Route payloads send open-deal amounts as f"{qty:,.2f}"; float() on
    # "1,750.00" crashed the whole full-tradebook PDF (500 / "network error").
    assert _num("1,750.00") == 1750.0
    assert _num("₹2,50,000.50") == 250000.5
    assert _num(12.5) == 12.5
    assert _num(None) == 0.0
    assert _num("") == 0.0
    assert _num("n/a") == 0.0
    assert _fmt_money("1,750").endswith("1,750.00")


def test_tradebook_shows_holding_time():
    t0 = datetime(2026, 12, 28, 3, 46, 51)
    assert fmt_hold(t0, t0 + timedelta(seconds=59)) == "59s"
    assert fmt_hold(t0, t0 + timedelta(minutes=3, seconds=5)) == "3m 05s"
    assert fmt_hold(t0, t0 + timedelta(hours=2, minutes=4)) == "2h 04m"
    assert fmt_hold(t0, t0 + timedelta(days=1, hours=3)) == "1d 3h"
    assert fmt_hold(t0.replace(tzinfo=UTC), t0 + timedelta(seconds=7)) == "7s"  # aware vs naive
    assert fmt_hold(None, t0) == ""
    assert fmt_hold(t0, t0 - timedelta(seconds=1)) == ""

    pdf = build_full_tradebook_pdf(None, {"closed_transactions": [{
        "open_time": "2026-12-28 09:16:51", "close_time": "2026-12-28 09:17:50",
        "holding": "59s", "type": "Close", "ticket_id": "T1", "script": "BIOCON26DECFUT",
        "amount": "2,500.00", "type_detail": "SELL", "open_price": "420.75",
        "close_price": "419.15", "brokerage": 261.97, "total_pnl": -4261.97,
    }]})
    assert pdf.startswith(b"%PDF")
