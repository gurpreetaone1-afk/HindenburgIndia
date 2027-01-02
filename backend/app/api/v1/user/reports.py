"""User reports — P&L, tradebook, brokerage, tax, margin (JSON + PDF)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.core.dependencies import CurrentUser
from app.models.trade import Trade
from app.schemas.common import APIResponse
from app.services import branding_service, position_service, report_pdf_service
from app.utils.time_utils import now_utc, to_ist

router = APIRouter(prefix="/reports", tags=["user-reports"])


# Shared payload builders so JSON + PDF endpoints stay byte-identical.
# (Avoids drift where the PDF says one number and the JSON another.)


async def _pnl_payload(user, from_date: datetime | None, to_date: datetime | None) -> dict:
    from app.services import wallet_service

    f = from_date or (now_utc() - timedelta(days=30))
    t = to_date or now_utc()
    trades = await Trade.find(
        Trade.user_id == user.id,
        Trade.executed_at >= f,
        Trade.executed_at <= t,
    ).sort("+executed_at").to_list()

    # Realised P&L + charges come from the wallet ledger (the rows that moved
    # the money — same source as the Wallet card), NOT Σ Trade.pnl_inr: that
    # missed every close without a fill (expiry / weekly settlement), and its
    # "gross" (= net + every fill's charges) was off by the opening legs.
    # CL97860789 read +7.3 L above the wallet. Fills only supply the buy/sell
    # volume columns of the PDF.
    ledger = await wallet_service.realized_by_symbol(user.id, f, t)

    def blank(sym: str) -> dict[str, Any]:
        return {
            "symbol": sym, "buy_qty": 0, "sell_qty": 0, "buy_value": 0.0, "sell_value": 0.0,
            "charges": 0.0, "realized_net": 0.0, "pnl": 0.0, "gross": 0.0, "closes": 0,
        }

    by_symbol: dict[str, dict[str, Any]] = {}
    for sym, v in ledger.items():
        agg = by_symbol.setdefault(sym, blank(sym))
        agg["gross"] = round(float(v["gross"]), 2)
        agg["charges"] = round(float(v["charges"]), 2)
        agg["realized_net"] = agg["pnl"] = round(float(v["gross"] - v["charges"]), 2)
        agg["closes"] = v["closes"]

    total_buy = 0.0
    total_sell = 0.0
    for tr in trades:
        # Closes an admin REOPEN later undid — their ledger rows are reversed too.
        if getattr(tr, "superseded_by_reopen", False):
            continue
        agg = by_symbol.setdefault(tr.instrument.symbol, blank(tr.instrument.symbol))
        v = float(str(tr.value))
        if tr.action.value == "BUY":
            agg["buy_qty"] += tr.quantity
            agg["buy_value"] += v
            total_buy += v
        else:
            agg["sell_qty"] += tr.quantity
            agg["sell_value"] += v
            total_sell += v

    realized = round(sum(float(v["gross"]) for v in ledger.values()), 2)   # GROSS (before charges)
    charges = round(sum(float(v["charges"]) for v in ledger.values()), 2)
    net = round(realized - charges, 2)                                        # NET (after charges)
    by_symbol_rows = list(by_symbol.values())
    return {
        "from": f,
        "to": t,
        "total_trades": len(trades),
        # Legacy + PDF-builder field names (do NOT remove — report_pdf_service
        # reads these directly).
        "total_buy_value": round(total_buy, 2),
        "total_sell_value": round(total_sell, 2),
        "total_charges": charges,
        "net_pnl": net,
        "by_symbol": by_symbol_rows,
        # APK-facing field names (PnlReport schema of the app's reports.api.ts).
        "rows": [
            {
                "symbol": r["symbol"],
                "net_pnl": r["realized_net"],
                "realized_pnl": r["gross"],
                "brokerage": r["charges"],
                "trades": r["closes"],
            }
            for r in by_symbol_rows
            if r["closes"] or r["gross"] or r["charges"]
        ],
        "total_realized": realized,
        "total_unrealized": 0.0,
        "total_brokerage": charges,
        "total_taxes": 0.0,
        "total_net": net,
    }


async def _tradebook_payload(
    user, from_date: datetime | None, to_date: datetime | None, limit: int,
) -> list[dict]:
    q: dict[str, Any] = {"user_id": user.id}
    if from_date or to_date:
        q["executed_at"] = {}
        if from_date:
            q["executed_at"]["$gte"] = from_date
        if to_date:
            q["executed_at"]["$lte"] = to_date
    rows = await Trade.find(q).sort("-executed_at").limit(limit).to_list()
    return [
        {
            "id": str(t.id),
            "trade_number": t.trade_number,
            "order_id": str(t.order_id),
            "symbol": t.instrument.symbol,
            "exchange": str(t.instrument.exchange),
            "action": t.action.value,
            "quantity": t.quantity,
            "price": str(t.price),
            "value": str(t.value),
            "brokerage": str(t.brokerage),
            "total_charges": str(t.total_charges),
            "executed_at": t.executed_at,
        }
        for t in rows
    ]


async def _brokerage_payload(
    user, from_date: datetime | None, to_date: datetime | None,
) -> dict:
    f = from_date or (now_utc() - timedelta(days=30))
    t = to_date or now_utc()
    trades = await Trade.find(
        Trade.user_id == user.id, Trade.executed_at >= f, Trade.executed_at <= t,
    ).to_list()
    totals = {"brokerage": 0.0, "total": 0.0}
    for tr in trades:
        # Skip reopen/delete-superseded fills — a deleted position's brokerage
        # must not linger in the Brokerage report either.
        if getattr(tr, "superseded_by_reopen", False):
            continue
        totals["brokerage"] += float(str(tr.brokerage))
        totals["total"] += float(str(tr.total_charges))
    return {
        "from": f,
        "to": t,
        "totals": {k: round(v, 2) for k, v in totals.items()},
        "trade_count": len(trades),
    }


async def _tax_payload(user) -> dict:
    """Simplified Indian tax-pnl bucketization. Real CG calc would consider
    FIFO holding period etc."""
    trades = await Trade.find(Trade.user_id == user.id).to_list()
    buckets = {"intraday_speculative": 0.0, "stcg": 0.0, "ltcg": 0.0, "fno": 0.0}
    for tr in trades:
        seg = (tr.instrument.segment or "").upper()
        v = float(str(tr.value))
        if "FUTURE" in seg or "OPTION" in seg:
            buckets["fno"] += v if tr.action.value == "SELL" else -v
        else:
            buckets["stcg"] += v if tr.action.value == "SELL" else -v
    return {"buckets": {k: round(v, 2) for k, v in buckets.items()}}


# ── JSON endpoints (existing contract) ───────────────────────────────


@router.get("/pnl", response_model=APIResponse[dict])
async def pnl_report(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
):
    return APIResponse(data=await _pnl_payload(user, from_date, to_date))


@router.get("/tradebook", response_model=APIResponse[list])
async def tradebook(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int = Query(default=500, le=2000),
):
    return APIResponse(data=await _tradebook_payload(user, from_date, to_date, limit))


@router.get("/brokerage", response_model=APIResponse[dict])
async def brokerage_summary(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
):
    return APIResponse(data=await _brokerage_payload(user, from_date, to_date))


@router.get("/tax", response_model=APIResponse[dict])
async def tax_pnl(user: CurrentUser):
    return APIResponse(data=await _tax_payload(user))


@router.get("/margin", response_model=APIResponse[dict])
async def margin_report(user: CurrentUser):
    from app.services import wallet_service
    s = await wallet_service.summary(user.id)
    return APIResponse(data=s)


# ── PDF endpoints ────────────────────────────────────────────────────
# Each PDF endpoint reuses the same payload-building helper as its JSON
# sibling, then hands the payload to report_pdf_service to render an
# in-memory PDF. Streamed back as application/pdf with a Content-Disposition
# that defaults the filename in both browsers and Expo's
# FileSystem.downloadAsync. No filesystem writes — payload lives in memory.


def _pdf_name(brand: str | None, kind: str) -> str:
    """``<brand>_<kind>_<yyyymmdd>.pdf`` in the client's own brand."""
    slug = re.sub(r"[^a-z0-9]+", "_", (brand or report_pdf_service.DEFAULT_BRAND).lower()).strip("_")
    return f"{slug or 'statement'}_{kind}_{datetime.now().strftime('%Y%m%d')}.pdf"


def _pdf_response(data: bytes, filename: str) -> StreamingResponse:
    return StreamingResponse(
        iter([data]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(data)),
            # Expose Content-Disposition so the web JS download flow can
            # respect the server-suggested filename across CORS (browsers
            # hide non-simple headers from fetch by default).
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.get("/pnl/pdf")
async def pnl_report_pdf(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
):
    payload = await _pnl_payload(user, from_date, to_date)
    brand = await branding_service.brand_name_for_user(user)
    pdf = report_pdf_service.build_pnl_pdf(user, payload, brand=brand)
    return _pdf_response(pdf, _pdf_name(brand, "pnl"))


@router.get("/tradebook/pdf")
async def tradebook_pdf(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int = Query(default=500, le=2000),
):
    rows = await _tradebook_payload(user, from_date, to_date, limit)
    brand = await branding_service.brand_name_for_user(user)
    pdf = report_pdf_service.build_tradebook_pdf(user, rows, brand=brand)
    return _pdf_response(pdf, _pdf_name(brand, "tradebook"))


@router.get("/brokerage/pdf")
async def brokerage_pdf(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
):
    payload = await _brokerage_payload(user, from_date, to_date)
    brand = await branding_service.brand_name_for_user(user)
    pdf = report_pdf_service.build_brokerage_pdf(user, payload, brand=brand)
    return _pdf_response(pdf, _pdf_name(brand, "brokerage"))


@router.get("/tax/pdf")
async def tax_pdf(user: CurrentUser):
    payload = await _tax_payload(user)
    brand = await branding_service.brand_name_for_user(user)
    pdf = report_pdf_service.build_tax_pdf(user, payload, brand=brand)
    return _pdf_response(pdf, _pdf_name(brand, "tax"))


@router.get("/margin/pdf")
async def margin_pdf(user: CurrentUser):
    from app.services import wallet_service
    s = await wallet_service.summary(user.id)
    if hasattr(s, "model_dump"):
        s = s.model_dump(mode="json")
    brand = await branding_service.brand_name_for_user(user)
    pdf = report_pdf_service.build_margin_pdf(user, s, brand=brand)
    return _pdf_response(pdf, _pdf_name(brand, "margin"))


# ── Full tradebook PDF (ARK Trader style, same as admin version) ───


def _d128(v: Any) -> float:
    if v is None:
        return 0.0
    return float(str(v))


def _fmt_dt(dt: datetime | None) -> str:
    """Stored times are UTC; statements show IST."""
    if dt is None:
        return ""
    return to_ist(dt).strftime("%Y-%m-%d %H:%M:%S")


@router.get("/tradebook/full-pdf")
async def tradebook_full_pdf(
    user: CurrentUser,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
):
    from app.models.order import Order, OrderStatus
    from app.models.position import Position, PositionStatus
    from app.models.transaction import TransactionType, WalletTransaction
    from app.models.wallet import Wallet

    now = now_utc()
    max_range = timedelta(days=31)
    if from_date and to_date and (to_date - from_date) > max_range:
        raise HTTPException(status_code=400, detail="Maximum date range is 1 month")
    if not from_date and not to_date:
        from_date = now - timedelta(days=30)
        to_date = now

    q_time: dict[str, Any] = {}
    if from_date:
        q_time["$gte"] = from_date
    if to_date:
        q_time["$lte"] = to_date

    uid = user.id

    # 1. Trades
    trade_q: dict[str, Any] = {"user_id": uid}
    if q_time:
        trade_q["executed_at"] = q_time
    trades = await Trade.find(trade_q).sort("+executed_at").to_list()

    # 2. Money transactions
    tx_q: dict[str, Any] = {
        "user_id": uid,
        "status": {"$ne": "REVERSED"},  # an admin-deleted position's rows
        "transaction_type": {"$in": [
            TransactionType.DEPOSIT.value,
            TransactionType.WITHDRAWAL.value,
            TransactionType.ADJUSTMENT.value,
            TransactionType.BONUS.value,
        ]},
    }
    if q_time:
        tx_q["created_at"] = q_time
    money_txs = await WalletTransaction.find(tx_q).sort("+created_at").to_list()

    closed_rows: list[dict[str, Any]] = []
    sum_brokerage = 0.0
    openings = await position_service.close_fill_openings(uid) if trades else {}

    for t in trades:
        pnl = _d128(t.pnl_inr) if t.pnl_inr else 0.0
        brokerage = _d128(t.brokerage)
        trade_price = _d128(t.price)
        sum_brokerage += brokerage
        opening = openings.get(str(t.id))
        is_close = opening is not None or t.pnl_inr is not None
        opened_at = opening[0] if opening else None
        closed_rows.append({
            "time": _fmt_dt(t.executed_at),
            # "Reversed": an admin reopen undid this close, so it has no open lot.
            "type": ("Reversed" if t.superseded_by_reopen else "Close") if is_close else "Open",
            "ticket_id": t.trade_number,
            "script": t.instrument.symbol,
            "amount": f"{t.quantity:,.2f}",
            "type_detail": t.action.value,
            "open_time": _fmt_dt(opened_at) if is_close else _fmt_dt(t.executed_at),
            "close_time": _fmt_dt(t.executed_at) if is_close else "",
            "holding": report_pdf_service.fmt_hold(opened_at, t.executed_at) if is_close else "",
            "open_price": f"{opening[1]:,.2f}" if opening else ("" if is_close else f"{trade_price:,.2f}"),
            "close_price": f"{trade_price:,.2f}" if is_close else "",
            "dp_wd_aj": "",
            "brokerage": brokerage,
            "commission": _d128(t.total_charges),
            "total_pnl": pnl,
            "comment": "",
        })

    for tx in money_txs:
        amt = _d128(tx.amount)
        closed_rows.append({
            "time": _fmt_dt(tx.created_at),
            "type": "Money",
            "ticket_id": str(tx.id)[-8:] if tx.id else "",
            "script": "",
            "amount": "",
            "type_detail": tx.transaction_type.value.title(),
            "close_time": _fmt_dt(tx.created_at),
            "open_price": "",
            "close_price": "",
            "dp_wd_aj": f"{amt:,.2f}",
            "brokerage": 0,
            "commission": 0,
            "total_pnl": 0,
            "comment": tx.narration[:20] if tx.narration else "",
        })
    closed_rows.sort(key=lambda r: r.get("time", ""))

    # 3. Money totals
    all_tx_q: dict[str, Any] = {"user_id": uid, "status": {"$ne": "REVERSED"}}
    if q_time:
        all_tx_q["created_at"] = q_time
    all_txs = await WalletTransaction.find(all_tx_q).to_list()
    money_totals = {
        "credit_in": 0.0,
        "credit_out": 0.0,
        "deposit": sum(_d128(t.amount) for t in all_txs if t.transaction_type == TransactionType.DEPOSIT),
        "withdraw": sum(_d128(t.amount) for t in all_txs if t.transaction_type == TransactionType.WITHDRAWAL),
        "adjustment": sum(_d128(t.amount) for t in all_txs if t.transaction_type == TransactionType.ADJUSTMENT),
        "bonus": sum(_d128(t.amount) for t in all_txs if t.transaction_type == TransactionType.BONUS),
    }

    # 4. Open positions
    open_positions = await Position.find({"user_id": uid, "status": PositionStatus.OPEN.value}).to_list()
    opened_deals: list[dict[str, Any]] = []
    for p in open_positions:
        qty = abs(p.quantity)
        avg = _d128(p.avg_price)
        ltp = _d128(p.ltp)
        unrealized = _d128(p.unrealized_pnl)
        sl = _d128(p.stop_loss) if p.stop_loss else 0
        tp = _d128(p.target) if p.target else 0
        side = (p.opened_side.value if p.opened_side else ("Buy" if p.quantity > 0 else "Sell"))
        value = qty * ltp * (p.instrument.lot_size or 1)
        opened_deals.append({
            "ticket_id": str(p.id)[-8:] if p.id else "",
            "time": _fmt_dt(p.opened_at if hasattr(p, "opened_at") and p.opened_at else p.created_at),
            "type_detail": side,
            "amount": f"{qty:,.2f}",
            "script": p.instrument.symbol,
            "price": f"{avg:,.2f}",
            "sl": f"{sl:,.2f}" if sl else "",
            "tp": f"{tp:,.2f}" if tp else "",
            "current_price": f"{ltp:,.2f}",
            "commission": 0,
            "total_pnl": unrealized,
            "value": value,
        })

    # 5. Pending orders
    pending_db = await Order.find({
        "user_id": uid,
        "status": {"$in": [OrderStatus.PENDING.value, OrderStatus.OPEN.value]},
    }).to_list()
    pending_orders = [{
        "order_id": o.order_number,
        "type": "SLTP" if o.order_type.value in ("SL", "SL_M") else o.order_type.value,
        "type_detail": "SL/TP" if o.order_type.value in ("SL", "SL_M") else o.action.value,
        "amount": f"{o.quantity:,.2f}",
        "script": o.instrument.symbol,
        "price": f"{_d128(o.price):,.2f}" if o.price else "",
        "sl": f"{_d128(o.bracket_stop_loss):,.2f}" if o.bracket_stop_loss else "",
        "tp": f"{_d128(o.bracket_target):,.2f}" if o.bracket_target else "",
        "time": _fmt_dt(o.created_at),
    } for o in pending_db]

    # 6. Financial standings
    wallet = await Wallet.find_one({"user_id": uid})
    balance = _d128(wallet.available_balance) if wallet else 0
    used_margin = _d128(wallet.used_margin) if wallet else 0
    credit = _d128(wallet.credit_limit) if wallet else 0
    open_pnl = sum(d.get("total_pnl", 0) for d in opened_deals)
    equity = balance + used_margin + open_pnl
    free_margin = equity - used_margin
    margin_level = (equity / used_margin * 100) if used_margin > 0 else 0

    payload = {
        "from_label": from_date.strftime("%Y-%m-%d") if from_date else "Beginning",
        "to_label": to_date.strftime("%Y-%m-%d") if to_date else "Now",
        "generated_at": _fmt_dt(now),
        "closed_transactions": closed_rows,
        "money_totals": money_totals,
        "opened_deals": opened_deals,
        "pending_orders": pending_orders,
        "financial": {
            "balance": balance, "credit": credit,
            "equity": round(equity, 2), "total_pnl": round(open_pnl, 2),
            "used_margin": used_margin, "holding_margin": used_margin,
            "free_margin": round(free_margin, 2),
            "margin_level": f"{margin_level:.2f}%",
        },
        "total_brokerage": sum_brokerage,
        "admin_brand_name": await branding_service.brand_name_for_user(user) or "",
    }

    pdf_bytes = report_pdf_service.build_full_tradebook_pdf(user, payload)
    stamp = now.strftime("%Y%m%d")
    name = (getattr(user, "full_name", "") or "").strip().replace(" ", "_")
    code = getattr(user, "user_code", "") or "user"
    return _pdf_response(pdf_bytes, f"tradebook_{name}_{code}_{stamp}.pdf")
