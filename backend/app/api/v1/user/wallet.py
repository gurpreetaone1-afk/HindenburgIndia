"""User wallet endpoints — balance, transactions, deposit/withdrawal requests."""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

from beanie import PydanticObjectId
from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.core.dependencies import CurrentUser
from app.models.bank_account import CompanyBankAccount, UserBankAccount
from app.models.transaction import (
    DepositRequest,
    DepositStatus,
    PaymentMode,
    TransactionType,
    WithdrawalRequest,
    WithdrawalStatus,
    BankSnapshot,
)
from app.schemas.common import APIResponse
from app.schemas.trading import DepositCreate, WalletSummary, WithdrawalCreate
from app.services import wallet_service
from app.utils.decimal_utils import to_decimal, to_decimal128
from app.utils.time_utils import now_utc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/wallet", tags=["user-wallet"])

# Screenshot uploads — saved to ./uploads/screenshots/<user_id>/<uuid>.<ext>
# and served back via the static mount at /uploads (configured in main.py).
UPLOAD_ROOT = Path("uploads") / "screenshots"
ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
# Server-side ceiling. The user-side compresses to ~300-500 KB before sending,
# so this is just a safety cap for clients that bypass compression.
MAX_BYTES = 10 * 1024 * 1024


@router.post("/upload-screenshot", response_model=APIResponse[dict])
async def upload_screenshot(user: CurrentUser, file: UploadFile = File(...)):
    """Accepts a single image file. Returns `{ url }` to embed in the deposit request."""
    ext = (Path(file.filename or "").suffix or "").lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported file type. Allowed: {sorted(ALLOWED_EXTS)}")

    contents = await file.read()
    if len(contents) > MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large (max {MAX_BYTES // (1024*1024)} MB)")
    if len(contents) == 0:
        raise HTTPException(status_code=400, detail="Empty file")

    user_dir = UPLOAD_ROOT / str(user.id)
    user_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{uuid.uuid4().hex}{ext}"
    out_path = user_dir / fname
    # write_bytes blocks the event loop; offload so concurrent uploads from
    # other users aren't serialized behind a single big disk write.
    await asyncio.to_thread(out_path.write_bytes, contents)

    # Public URL (served by StaticFiles mount in main.py)
    url = f"/uploads/screenshots/{user.id}/{fname}"
    return APIResponse(data={"url": url, "size": len(contents)})


@router.get("/summary", response_model=APIResponse[WalletSummary])
async def summary(user: CurrentUser):
    return APIResponse(data=WalletSummary(**(await wallet_service.summary(user.id))))


@router.get("/transactions", response_model=APIResponse[list])
async def transactions(user: CurrentUser, limit: int = 100, skip: int = 0):
    txns = await wallet_service.list_transactions(user.id, limit=limit, skip=skip)
    return APIResponse(
        data=[
            {
                "id": str(t.id),
                "transaction_type": t.transaction_type.value,
                "amount": str(t.amount),
                "balance_before": str(t.balance_before),
                "balance_after": str(t.balance_after),
                "narration": t.narration,
                "status": t.status.value,
                "reference_type": t.reference_type,
                "reference_id": t.reference_id,
                "created_at": t.created_at,
            }
            for t in txns
        ]
    )


_COMPANY_BANKS_CACHE_PREFIX = "wallet:company-banks:"
_COMPANY_BANKS_CACHE_TTL = 3600  # 1 h — admin edits invalidate; otherwise rare


@router.get("/company-banks", response_model=APIResponse[list])
async def company_banks(user: CurrentUser):
    # Cascade owner resolution: deepest broker → walk up broker_ancestry
    # → admin → platform default. Earlier the cascade only checked the
    # IMMEDIATE broker before falling all the way back to admin, which
    # skipped any parent broker in a multi-level chain (sub-broker
    # without own banks went straight to admin, ignoring its parent
    # broker's banks). User-flagged: "admin ne jo details laga rakhi
    # hai broker / sub-broker ke user ko bhi wahi show kare, jab tak
    # broker / sub-broker change na kare". Walking the full ancestry
    # makes the cascade match that intent — each level shows the
    # closest ancestor's banks until someone in the chain authors
    # their own.
    from app.core.redis_client import cache_get, cache_set

    cascade: list[tuple[str, dict]] = []
    # Immediate broker first.
    if user.assigned_broker_id is not None:
        cascade.append(
            (f"broker:{user.assigned_broker_id}", {"owner_broker_id": user.assigned_broker_id})
        )
    # Walk broker_ancestry root-to-tip in REVERSE — closest-to-user
    # parent first, root last. Skip the immediate broker (already
    # added above). Skip empty ancestry safely.
    ancestry = list(user.broker_ancestry or [])
    if ancestry:
        # broker_ancestry stores root-first (root, ..., parent-of-immediate).
        # The immediate broker is `assigned_broker_id`, NOT in the array.
        for parent_broker_id in reversed(ancestry):
            if parent_broker_id == user.assigned_broker_id:
                continue
            cascade.append(
                (
                    f"broker:{parent_broker_id}",
                    {"owner_broker_id": parent_broker_id},
                )
            )
    if user.assigned_admin_id is not None:
        cascade.append(
            (
                f"admin:{user.assigned_admin_id}",
                {"owner_admin_id": user.assigned_admin_id, "owner_broker_id": None},
            )
        )
    # Platform-default (super-admin) pool. This is ONLY the fallback for users
    # who belong DIRECTLY to the super-admin — i.e. have no sub-admin. A user
    # under a sub-admin must NEVER fall through to the super-admin's bank
    # details: if that sub-admin (and any broker in the user's chain) hasn't
    # authored a payment method, the deposit form shows NOTHING instead of
    # leaking the super-admin's bank. Operator: "admin ne bank set nahi kiya
    # to uske user ko super-admin ka bank na dikhe — koi bhi bank na dikhe".
    # The broker → parent-broker → admin cascade above is unchanged, so a
    # broker's user still inherits its own admin's pool as before.
    if user.assigned_admin_id is None:
        cascade.append(("default", {"owner_admin_id": None, "owner_broker_id": None}))

    for pool_key, owner_filter in cascade:
        cache_key = f"{_COMPANY_BANKS_CACHE_PREFIX}{pool_key}"
        cached = await cache_get(cache_key)
        if cached is not None:
            if cached:
                return APIResponse(data=cached)
            continue

        rows = await CompanyBankAccount.find(
            {"is_active": True, **owner_filter}
        ).sort("-is_default").to_list()
        data = [
            {
                "id": str(r.id),
                "bank_name": r.bank_name,
                "account_holder": r.account_holder,
                "account_number": r.account_number,
                "ifsc_code": r.ifsc_code,
                "upi_id": r.upi_id,
                "qr_code_url": r.qr_code_url,
                "is_default": r.is_default,
            }
            for r in rows
        ]
        await cache_set(cache_key, data, ttl_sec=_COMPANY_BANKS_CACHE_TTL)
        if data:
            return APIResponse(data=data)

    return APIResponse(data=[])


@router.post("/deposits", response_model=APIResponse[dict])
async def create_deposit(payload: DepositCreate, user: CurrentUser):
    if getattr(user, "is_demo", False):
        raise HTTPException(status_code=403, detail="Demo accounts cannot deposit funds. Open a real account to trade with real money.")
    await _require_user_deposits(user)
    # Enforce the effective deposit rule for this user — min/max/daily
    # limit/day/time window/mandatory-remark. Tier cascade is resolved
    # inside the service (broker → admin → super-admin → global). Raises
    # OrderRejectedError with a stable code on violation; AppError handler
    # converts that to 400 + machine-readable error envelope.
    from app.services import wd_rules_service

    await wd_rules_service.validate_request(
        user_id=user.id,
        rule_type="DEPOSIT",
        amount=float(payload.amount),
        user_remark=payload.user_remark,
    )

    # Duplicate-pending gate (admin-configurable, per-pool, default OFF). When
    # the user's effective DEPOSIT rule has `block_duplicate_pending` turned on
    # by their owning admin / super-admin, they cannot raise a new deposit
    # request while a PENDING one is still awaiting processing.
    _dep_rule = await wd_rules_service.get_effective_rule(user.id, "DEPOSIT")
    if _dep_rule.get("block_duplicate_pending"):
        _pending_dep = await DepositRequest.find(
            DepositRequest.user_id == user.id,
            DepositRequest.status == DepositStatus.PENDING,
        ).count()
        if _pending_dep > 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    "You already have a pending deposit request. "
                    "Please wait for it to be processed."
                ),
            )

    # Per-day request cap (admin-configurable, per-pool, default 0 = no cap).
    # Counts EVERY deposit request this user created today (IST day, any
    # status). Mirrors the withdrawal cap.
    _dep_max_req = int(_dep_rule.get("max_requests_per_day") or 0)
    if _dep_max_req > 0:
        from app.utils.time_utils import start_of_day_ist, to_utc

        _dep_today = await DepositRequest.find(
            DepositRequest.user_id == user.id,
            DepositRequest.created_at >= to_utc(start_of_day_ist()),
        ).count()
        if _dep_today >= _dep_max_req:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Daily deposit request limit reached "
                    f"({_dep_max_req} per day). Try again tomorrow."
                ),
            )

    # Payment screenshot is mandatory — the admin approves a deposit on the
    # uploaded proof, so a request without one can't be verified.
    if not (payload.screenshot_url or "").strip():
        raise HTTPException(status_code=400, detail="Payment screenshot is required.")

    # Idempotency: a client-supplied key dedups double / triple clicks and
    # retried-after-timeout requests — if a deposit with this key already
    # exists for the user, return it instead of inserting a duplicate. The
    # `deposit_requests` collection has a unique index on idempotency_key, so
    # we fall back to a fresh UUID when the client sends none.
    client_idem = (payload.idempotency_key or "").strip() or None
    if client_idem:
        dup = await DepositRequest.find_one(
            DepositRequest.user_id == user.id,
            DepositRequest.idempotency_key == client_idem,
        )
        if dup is not None:
            return APIResponse(data={"id": str(dup.id), "status": dup.status.value})
    idem = client_idem or uuid.uuid4().hex
    req = DepositRequest(
        user_id=user.id,
        amount=to_decimal128(payload.amount),
        payment_mode=PaymentMode(payload.payment_mode),
        utr_number=payload.utr_number,
        screenshot_url=payload.screenshot_url,
        user_remark=payload.user_remark,
        bank_account_id=PydanticObjectId(payload.bank_account_id) if payload.bank_account_id else None,
        status=DepositStatus.PENDING,
        idempotency_key=idem,
    )
    await req.insert()
    # Scope-aware push fan-out — survives PWA force-stop / locked phone
    # AND only pings the admins/brokers who actually own this user, NOT
    # the whole platform. Compute the recipient set first so we can
    # include it in the WS publish below; the frontend bridge mirrors
    # the same filter so the in-page toast is scoped identically.
    recipient_ids: list[str] = []
    try:
        import asyncio as _asyncio

        from app.services.push_service import (
            _compute_recipient_admin_ids as _compute_owners,
            send_to_user_owners as _push_owners,
        )

        owners = await _compute_owners(user.id)
        recipient_ids = [str(x) for x in owners]
        _asyncio.create_task(
            _push_owners(
                user.id,
                title="💰 New deposit request",
                body=f"₹{payload.amount} · {user.full_name or user.user_code} · {payload.payment_mode.upper()}",
                url="/payments?tab=deposits",
                tag=f"deposit-{req.id}",
            )
        )
    except Exception:  # pragma: no cover
        pass
    # Fan out to admin dashboards so the Deposits inbox shows the new
    # request immediately — no F5. Includes `recipient_admin_ids` so the
    # frontend AdminWsBridge can suppress the toast/native-notification
    # for admins who don't own this user (background invalidation still
    # runs — data stays fresh, just no noise for out-of-scope admins).
    try:
        from app.services.admin_events import publish_admin_event

        await publish_admin_event(
            "deposit_update",
            {
                "event": "submitted",
                "user_id": str(user.id),
                "deposit_id": str(req.id),
                "user_name": user.full_name,
                "user_code": user.user_code,
                "amount": str(payload.amount),
                "mode": payload.payment_mode,
                "recipient_admin_ids": recipient_ids,
            },
        )
    except Exception:  # pragma: no cover
        pass
    # Admin notification bell — fan out a per-recipient AdminNotification
    # row up the tier chain (super-admin + assigned admin + every broker
    # in the ancestry). Best-effort: a notification failure must NOT
    # roll back the deposit insert above.
    try:
        from app.models.notification import (
            AdminNotificationEventType,
            NotificationLevel,
        )
        from app.services import notification_service

        await notification_service.create_for_admins(
            source_user_id=user.id,
            event_type=AdminNotificationEventType.DEPOSIT_SUBMITTED,
            level=NotificationLevel.INFO,
            title=f"New deposit from {user.full_name}",
            message=(
                f"₹{payload.amount} via {payload.payment_mode.upper()}"
                + (f" · UTR {payload.utr_number}" if payload.utr_number else "")
            ),
            link="/payments?tab=deposits",
            reference_type="DepositRequest",
            reference_id=str(req.id),
            data={"amount": str(payload.amount), "payment_mode": payload.payment_mode},
        )
    except Exception:  # pragma: no cover
        pass
    return APIResponse(data={"id": str(req.id), "status": req.status.value})


async def _owning_admin(user):
    """The ADMIN doc that owns this user (via assigned_admin_id), or None."""
    from app.models.user import User

    admin_id = getattr(user, "assigned_admin_id", None)
    return await User.get(admin_id) if admin_id else None


async def _user_deposits_on(user) -> bool:
    """False when the owning admin has switched user-side deposits OFF
    (funds are then only added by the admin)."""
    admin = await _owning_admin(user)
    return bool(getattr(admin, "user_deposits_enabled", True)) if admin else True


_DEPOSITS_OFF_MSG = "Funds are added by your admin. Please contact them to add funds."


async def _require_user_deposits(user) -> None:
    if not await _user_deposits_on(user):
        raise HTTPException(status_code=403, detail=_DEPOSITS_OFF_MSG)


async def _gateway_provider_for(user) -> tuple[str, str | None]:
    """Pick the online-deposit provider for THIS user.

    PayFromUPI when the owning admin carries a `payfromupi_token` (per-admin
    gateway, e.g. ADM55676892); otherwise the global Divinepay gateway.
    Returns (provider, token) — token is the PayFromUPI bearer (None for
    Divinepay).
    """
    from app.services import (
        cashfree_service,
        finogo_service,
        paisapay_service,
        silkpay_service,
        solpay_service,
        univepay_service,
    )

    admin = await _owning_admin(user)
    tok = getattr(admin, "payfromupi_token", None) if admin else None
    if tok:
        return ("payfromupi", tok)
    # SilkPay replaces the admin's PaisaPay (sharemarket, 2026-12-11).
    if admin is not None and silkpay_service.creds_of(admin):
        return ("silkpay", None)
    if admin is not None and solpay_service.creds_of(admin):
        return ("solpay", None)
    if admin is not None and finogo_service.creds_of(admin):
        return ("finogo", None)
    # Univepay is back ahead of PaisaPay on sharemarket (2026-12-15); the
    # PaisaPay keys stay only so its pending orders still settle.
    if admin is not None and univepay_service.creds_of(admin):
        return ("univepay", None)
    if admin is not None and paisapay_service.creds_of(admin):
        return ("paisapay", None)
    if admin is not None and cashfree_service.creds_of(admin):
        return ("cashfree", None)
    return ("divinepay", None)


async def _gateway_on_for(user) -> bool:
    """Is an online deposit flow available to THIS user?

    PayFromUPI admins: gated only on the admin's own on/off switch
    (`payment_gateway_enabled`) — the token presence already scopes it to that
    admin. Divinepay: global key configured AND the owning admin (or the
    super-admin pool) has it switched on.
    """
    provider, _tok = await _gateway_provider_for(user)
    if provider in ("payfromupi", "univepay", "cashfree", "paisapay", "silkpay", "solpay", "finogo"):
        admin = await _owning_admin(user)
        return bool(getattr(admin, "payment_gateway_enabled", False)) if admin else False

    from app.services import divinepay_service

    if not divinepay_service.is_configured():
        return False
    admin_id = getattr(user, "assigned_admin_id", None)
    if not admin_id:
        # Super-admin pool — switched from Settings -> Platform settings.
        # Absent row means ON (the behaviour before that toggle existed).
        from app.api.v1.admin.settings import PAYMENT_GATEWAY_POOL_KEY
        from app.models.platform_setting import PlatformSetting

        row = await PlatformSetting.find_one(
            PlatformSetting.setting_key == PAYMENT_GATEWAY_POOL_KEY
        )
        return True if row is None else bool(row.setting_value)
    from app.models.user import User

    admin = await User.get(admin_id)
    return bool(getattr(admin, "payment_gateway_enabled", False)) if admin else False


async def _gateways_for(user) -> list[dict[str, Any]]:
    """Online gateways THIS user can pay through, in display order.

    An admin's users get that admin's one gateway (PayFromUPI or Divinepay).
    The super admin's OWN users can have two, each switched separately in
    Platform settings: Gateway 1 = Divinepay (UPI + UTR), Gateway 2 = OkPay
    (hosted page, confirmed by its IPN).
    """
    from app.services import (
        cashfree_service,
        divinepay_service,
        finogo_service,
        okpay_service,
        paisapay_service,
        payfromupi_service,
        silkpay_service,
        solpay_service,
        univepay_service,
    )

    def entry(gid: str, label: str, svc: Any, hosted: bool) -> dict[str, Any]:
        return {
            "id": gid,
            "label": label,
            "min_amount": str(svc.MIN_AMOUNT),
            "max_amount": str(svc.MAX_AMOUNT),
            # hosted = the payer finishes on the gateway's own page; no UTR.
            "hosted": hosted,
        }

    if getattr(user, "assigned_admin_id", None):
        if not await _gateway_on_for(user):
            return []
        provider, _tok = await _gateway_provider_for(user)
        if provider == "payfromupi":
            return [entry("payfromupi", "Online payment", payfromupi_service, True)]
        if provider == "silkpay":
            return [entry("silkpay", "Online payment", silkpay_service, True)]
        if provider == "solpay":
            return [entry("solpay", "Online payment", solpay_service, True)]
        if provider == "finogo":
            return [entry("finogo", "Online payment", finogo_service, True)]
        if provider == "paisapay":
            return [entry("paisapay", "Online payment", paisapay_service, True)]
        if provider == "univepay":
            return [entry("univepay", "Online payment", univepay_service, True)]
        if provider == "cashfree":
            return [entry("cashfree", "Online payment", cashfree_service, True)]
        return [entry("divinepay", "Online payment", divinepay_service, False)]

    from app.api.v1.admin.settings import okpay_pool_on

    out: list[dict[str, Any]] = []
    if await _gateway_on_for(user):
        out.append(entry("divinepay", "Gateway 1", divinepay_service, False))
    if okpay_service.is_configured() and await okpay_pool_on():
        out.append(entry("okpay", "Gateway 2", okpay_service, True))
    return out


async def _credit_gateway_deposit(req, utr: str | None) -> bool:
    """Thin alias — the real logic (and its atomic claim) lives in the
    service so the background reconciler shares exactly one code path."""
    from app.services import divinepay_service

    return await divinepay_service.credit_deposit(req, utr)


async def _sync_gateway_deposits(user_id) -> None:
    """Instant path: credit this customer's paid-but-unconfirmed orders when
    they refresh their wallet. The background loop covers everyone else."""
    from app.services import divinepay_service, payfromupi_service

    try:
        await divinepay_service.reconcile_deposits(user_id=user_id)
    except Exception:
        logger.exception("gateway_deposit_sync_failed user=%s", user_id)
    try:
        await payfromupi_service.reconcile_deposits(user_id=user_id)
    except Exception:
        logger.exception("payfromupi_deposit_sync_failed user=%s", user_id)


@router.get("/deposit-mode", response_model=APIResponse[dict])
async def deposit_mode(user: CurrentUser):
    """Which deposit UI to render: GATEWAY (online UPI) or MANUAL (bank transfer)."""
    from app.services import divinepay_service, payfromupi_service

    gateways = await _gateways_for(user)
    provider, _tok = await _gateway_provider_for(user)
    svc = payfromupi_service if provider == "payfromupi" else divinepay_service
    first = gateways[0] if gateways else None
    return APIResponse(
        data={
            "mode": "GATEWAY" if gateways else "MANUAL",
            # provider / min / max describe the FIRST option, for app builds
            # that predate the `gateways` list.
            "provider": first["id"] if first else provider,
            "min_amount": first["min_amount"] if first else str(svc.MIN_AMOUNT),
            "max_amount": first["max_amount"] if first else str(svc.MAX_AMOUNT),
            "gateways": gateways,
            # False = the admin adds funds; the app shows a notice, no form.
            "deposits_enabled": await _user_deposits_on(user),
            "deposits_off_message": _DEPOSITS_OFF_MSG,
        }
    )


@router.post("/deposits/gateway", response_model=APIResponse[dict])
async def create_gateway_deposit(payload: dict, user: CurrentUser, request: Request):
    """Open an online pay-in: books a PENDING deposit and returns the UPI link.

    Nothing is credited here — the wallet only moves after the gateway itself
    verifies the UTR (see /deposits/gateway/submit-utr).
    """
    from app.services import divinepay_service, wd_rules_service

    if getattr(user, "is_demo", False):
        raise HTTPException(status_code=403, detail="Demo accounts cannot deposit funds.")
    await _require_user_deposits(user)
    gateways = await _gateways_for(user)
    if not gateways:
        raise HTTPException(status_code=400, detail="Online payment is not enabled for your account.")
    wanted = str(payload.get("gateway") or "").strip()
    pick = next((g for g in gateways if g["id"] == wanted), None) if wanted else gateways[0]
    if pick is None:
        raise HTTPException(status_code=400, detail="That payment option is not available.")

    amount = to_decimal(payload.get("amount"))
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Enter a valid amount.")
    # Admin's own deposit rules (min/max/daily cap/window) still apply on top
    # of the gateway's 200-25,000 band.
    await wd_rules_service.validate_request(
        user_id=user.id, rule_type="DEPOSIT", amount=float(amount), user_remark=None
    )

    from app.services import (
        cashfree_service,
        finogo_service,
        okpay_service,
        paisapay_service,
        payfromupi_service,
        silkpay_service,
        solpay_service,
        thpay_service,
        univepay_service,
    )
    _admin_provider, token = await _gateway_provider_for(user)
    provider = pick["id"]
    admin = (
        await _owning_admin(user)
        if provider in ("univepay", "cashfree", "paisapay", "silkpay", "solpay", "finogo")
        else None
    )
    # Back to the admin's own site when it has a live custom domain.
    site = (
        admin.custom_domain
        if admin is not None and admin.custom_domain and admin.custom_domain_status == "READY"
        else "hindenburgindia.live"
    )
    # Same "Online payment" option in the app: from the admin's THPay band
    # start (sharemarket ₹4,000, ShareBzaar ₹10,000) up to THPay's own
    # per-order cap goes to the admin's THPay merchant when one is wired;
    # smaller and bigger deposits stay on its Univepay / SOLPay. If THPay
    # refuses the order, the same deposit goes to that gateway instead.
    th_creds = (
        thpay_service.creds_of(admin) if admin is not None and provider in ("univepay", "solpay") else None
    )
    th_created: dict[str, str] | None = None
    if th_creds and thpay_service.routes(amount, getattr(admin, "thpay_route_from", None)):
        try:
            th_created = await thpay_service.create_payin(
                amount, mch_id=th_creds[0], key=th_creds[1], return_url=f"https://{site}/wallet?deposit=done"
            )
            provider = "thpay"
        except thpay_service.ThPayError as exc:
            logger.warning("thpay_fallback_to_%s amount=%s: %s", provider, amount, exc)
    try:
        if provider == "silkpay":
            sp_mid, sp_secret = silkpay_service.creds_of(admin) or ("", "")
            created = await silkpay_service.create_payin(
                amount, mid=sp_mid, secret=sp_secret, return_url=f"https://{site}/wallet?deposit=done"
            )
            _key = f"silkpay:{created['order_id']}"
        elif provider == "solpay":
            from app.core.dependencies import _client_ip

            sol_key, sol_secret = solpay_service.creds_of(admin) or ("", "")
            created = await solpay_service.create_payin(
                amount,
                key=sol_key,
                secret=sol_secret,
                name=user.full_name or user.user_code or "User",
                phone=getattr(user, "mobile", None) or "",
                email=user.email or "",
                # SOLPay wants the payer's real IP (Cloudflare passes it on).
                payer_ip=request.headers.get("cf-connecting-ip") or _client_ip(request),
            )
            _key = f"solpay:{created['order_id']}"
        elif provider == "finogo":
            fg_pk, fg_sk = finogo_service.creds_of(admin) or ("", "")
            created = await finogo_service.create_payin(
                amount, public_key=fg_pk, private_key=fg_sk, mobile=getattr(user, "mobile", None) or ""
            )
            _key = f"finogo:{created['order_id']}"
        elif provider == "paisapay":
            pp_tok, pp_secret = paisapay_service.creds_of(admin) or ("", "")
            created = await paisapay_service.create_payin(
                amount,
                token=pp_tok,
                secret=pp_secret,
                mobile=getattr(user, "mobile", None) or "",
            )
            _key = f"paisapay:{created['order_id']}"
        elif provider == "thpay" and th_created is not None:
            created = th_created
            _key = f"thpay:{created['order_id']}"
        elif provider == "cashfree":
            created = await cashfree_service.create_payin(
                amount,
                creds=cashfree_service.creds_of(admin) or ("", ""),
                customer_id=user.user_code or str(user.id),
                name=user.full_name or user.user_code or "User",
                email=user.email or "",
                mobile=getattr(user, "mobile", None) or "",
                return_url=f"https://{site}/wallet?deposit=done",
            )
            _key = f"cashfree:{created['order_id']}"
        elif provider == "univepay":
            merchno, ukey = univepay_service.creds_of(admin) or ("", "")
            created = await univepay_service.create_payin(
                amount,
                merchno=merchno,
                key=ukey,
                user_code=user.user_code or "USER",
                email=user.email or "",
                mobile=getattr(user, "mobile", None) or "",
                return_url=f"https://{site}/wallet?deposit=done",
            )
            _key = f"univepay:{created['order_id']}"
        elif provider == "okpay":
            okpay_service.check_amount(amount)
            _ref = okpay_service.new_ref()
            created = {"order_id": _ref, "payment_url": okpay_service.pay_url(_ref)}
            _key = f"okpay:{_ref}"
        elif provider == "payfromupi":
            created = await payfromupi_service.create_payin(
                amount,
                token=token or "",
                user_name=user.full_name or user.user_code or "User",
                user_email=user.email or "user@example.com",
                user_mobile=getattr(user, "mobile", None) or "9999999999",
                redirect_url="https://hindenburgindia.live/wallet?deposit=done",
            )
            _key = f"payfromupi:{created['order_id']}"
        else:
            created = await divinepay_service.create_payin(amount)
            _key = f"divinepay:{created['order_id']}"
    except (
        divinepay_service.DivinepayError,
        payfromupi_service.PayFromUpiError,
        okpay_service.OkPayError,
        univepay_service.UnivepayError,
        cashfree_service.CashfreeError,
        paisapay_service.PaisaPayError,
        silkpay_service.SilkPayError,
        solpay_service.SolPayError,
        thpay_service.ThPayError,
        finogo_service.FinoGoError,
    ) as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    req = DepositRequest(
        user_id=user.id,
        amount=to_decimal128(amount),
        payment_mode=PaymentMode.UPI,
        user_remark="Online payment (OkPay)" if provider == "okpay" else "Online payment (UPI gateway)",
        status=DepositStatus.PENDING,
        # The gateway order id doubles as our idempotency key: the unique
        # sparse index makes a duplicate order physically impossible and gives
        # us the lookup for the verify/UTR step.
        idempotency_key=_key,
        # Univepay: our HB order no. as UTR so the admin can look it up in the
        # Univepay panel (the paid callback overwrites it with Univepay's ref).
        utr_number=(
            created["order_id"]
            if provider in ("univepay", "monepay", "cashfree", "paisapay", "silkpay", "solpay", "thpay", "finogo")
            else None
        ),
    )
    await req.insert()
    return APIResponse(
        data={
            "deposit_id": str(req.id),
            "order_id": created["order_id"],
            "payment_url": created["payment_url"],
            "amount": str(amount),
        }
    )


@router.post("/deposits/gateway/submit-utr", response_model=APIResponse[dict])
async def submit_gateway_utr(payload: dict, user: CurrentUser):
    """Verify the bank UTR with the gateway and credit the wallet on success.

    The credit is authorised by the GATEWAY's verdict, never by the client.
    """
    from app.services import divinepay_service, payfromupi_service

    order_id = str(payload.get("order_id") or "").strip()
    utr = str(payload.get("utr") or "").strip()
    if not order_id:
        raise HTTPException(status_code=400, detail="Missing order id.")

    # Look up by either provider prefix.
    req = await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"payfromupi:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"divinepay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"okpay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"univepay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"monepay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"cashfree:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"paisapay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"silkpay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"solpay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"thpay:{order_id}"
    ) or await DepositRequest.find_one(
        DepositRequest.idempotency_key == f"finogo:{order_id}"
    )
    if req is None or req.user_id != user.id:
        raise HTTPException(status_code=404, detail="Payment not found.")
    if req.status == DepositStatus.APPROVED:
        return APIResponse(data={"status": "success", "already_credited": True})
    if req.status != DepositStatus.PENDING:
        raise HTTPException(status_code=400, detail="This payment is no longer pending.")

    if (req.idempotency_key or "").startswith(
        ("monepay:", "cashfree:", "paisapay:", "silkpay:", "solpay:", "univepay:", "thpay:", "finogo:")
    ):
        # Monepay / Cashfree / PaisaPay / SilkPay / SOLPay / Univepay / THPay
        # have a status API: ask it now instead of waiting for the callback.
        from app.services import (
            cashfree_service,
            finogo_service,
            monepay_service,
            paisapay_service,
            silkpay_service,
            solpay_service,
            thpay_service,
            univepay_service,
        )

        _k = req.idempotency_key or ""
        svc = (
            monepay_service if _k.startswith("monepay:")
            else paisapay_service if _k.startswith("paisapay:")
            else silkpay_service if _k.startswith("silkpay:")
            else solpay_service if _k.startswith("solpay:")
            else univepay_service if _k.startswith("univepay:")
            else thpay_service if _k.startswith("thpay:")
            else finogo_service if _k.startswith("finogo:")
            else cashfree_service
        )
        try:
            outcome = await svc.confirm(order_id)
        except (
            monepay_service.MonepayError,
            cashfree_service.CashfreeError,
            paisapay_service.PaisaPayError,
            silkpay_service.SilkPayError,
            solpay_service.SolPayError,
            univepay_service.UnivepayError,
            thpay_service.ThPayError,
            finogo_service.FinoGoError,
        ) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if outcome in ("credited", "already credited"):
            return APIResponse(data={"status": "success", "credited": True})
        return APIResponse(data={"status": "failed" if outcome == "marked failed" else "pending", "credited": False})
    # OkPay confirms only through its IPN (no status API): it has either
    # credited this already (APPROVED, above) or not yet.
    if (req.idempotency_key or "").startswith("okpay:"):
        return APIResponse(data={"status": "pending", "credited": False})

    is_pfu = (req.idempotency_key or "").startswith("payfromupi:")
    if is_pfu:
        # PayFromUPI has no UTR step — the user pays on the hosted page; we
        # just ask the gateway whether the txn completed, and credit if so.
        _, token = await _gateway_provider_for(user)
        try:
            result = await payfromupi_service.check_status(order_id, token=token or "")
        except payfromupi_service.PayFromUpiError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not payfromupi_service.is_success(result):
            return APIResponse(
                data={"status": str(result.get("status") or "pending"), "credited": False}
            )
        credited = await _credit_gateway_deposit(req, None)
    else:
        try:
            result = await divinepay_service.submit_utr(order_id, utr)
            if not divinepay_service.is_success(result):
                # UTR accepted but not settled yet — ask the gateway directly.
                result = await divinepay_service.check_status(order_id)
        except divinepay_service.DivinepayError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not divinepay_service.is_success(result):
            return APIResponse(
                data={"status": str(result.get("status") or "pending"), "credited": False}
            )
        credited = await _credit_gateway_deposit(req, utr)

    if not credited:
        return APIResponse(data={"status": "success", "already_credited": True})
    return APIResponse(
        data={"status": "success", "credited": True, "amount": str(to_decimal(req.amount))}
    )


@router.get("/deposits", response_model=APIResponse[list])
async def my_deposits(user: CurrentUser):
    # Credit anything the gateway has already settled but the user never
    # confirmed with a UTR (paid, then closed the tab / hit "order expired").
    await _sync_gateway_deposits(user.id)
    rows = await DepositRequest.find(DepositRequest.user_id == user.id).sort("-created_at").limit(100).to_list()
    return APIResponse(
        data=[
            {
                "id": str(r.id),
                "amount": str(r.amount),
                "payment_mode": r.payment_mode.value,
                "utr_number": r.utr_number,
                "screenshot_url": r.screenshot_url,
                "status": r.status.value,
                "user_remark": r.user_remark,
                "admin_remark": r.admin_remark,
                "created_at": r.created_at,
                "processed_at": r.processed_at,
            }
            for r in rows
        ]
    )


@router.post("/withdrawals", response_model=APIResponse[dict])
async def create_withdrawal(payload: WithdrawalCreate, user: CurrentUser):
    if getattr(user, "is_demo", False):
        raise HTTPException(status_code=403, detail="Demo accounts cannot withdraw funds. Open a real account to trade with real money.")
    # Enforce the effective withdrawal rule (same cascade as deposits).
    # Mandatory_remark + day/time window matter more here in practice —
    # most brokers gate withdrawals to working days + a daytime window.
    from app.services import wd_rules_service

    await wd_rules_service.validate_request(
        user_id=user.id,
        rule_type="WITHDRAWAL",
        amount=float(payload.amount),
        user_remark=payload.remarks,
    )

    # Open-position gate (admin-configurable, per-pool, default OFF). When the
    # user's effective WITHDRAWAL rule has `block_withdrawal_with_open_positions`
    # turned on by their owning admin / super-admin, they must flatten every
    # open trade before they can raise a withdrawal request.
    _wd_rule = await wd_rules_service.get_effective_rule(user.id, "WITHDRAWAL")
    if _wd_rule.get("block_withdrawal_with_open_positions"):
        from app.models.position import Position, PositionStatus

        _open_count = await Position.find(
            Position.user_id == user.id,
            Position.status == PositionStatus.OPEN,
        ).count()
        if _open_count > 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    "You have open positions. Close all your open trades "
                    "before requesting a withdrawal."
                ),
            )

    # Duplicate-pending gate (admin-configurable, per-pool, default OFF). When the
    # user's effective WITHDRAWAL rule has `block_duplicate_pending` turned on,
    # they cannot raise a new withdrawal request while a PENDING one is still in
    # the admin queue. Reuses `_wd_rule` resolved just above.
    if _wd_rule.get("block_duplicate_pending"):
        _pending_wd = await WithdrawalRequest.find(
            WithdrawalRequest.user_id == user.id,
            WithdrawalRequest.status == WithdrawalStatus.PENDING,
        ).count()
        if _pending_wd > 0:
            raise HTTPException(
                status_code=400,
                detail=(
                    "You already have a pending withdrawal request. "
                    "Please wait for it to be processed."
                ),
            )

    # Per-day request cap (admin-configurable, per-pool, default 0 = no cap).
    # Counts EVERY withdrawal request this user created today (IST day,
    # regardless of status) so a user can't spam the admin queue. Reuses the
    # `_wd_rule` resolved above.
    _wd_max_req = int(_wd_rule.get("max_requests_per_day") or 0)
    if _wd_max_req > 0:
        from app.utils.time_utils import start_of_day_ist, to_utc

        _wd_today = await WithdrawalRequest.find(
            WithdrawalRequest.user_id == user.id,
            WithdrawalRequest.created_at >= to_utc(start_of_day_ist()),
        ).count()
        if _wd_today >= _wd_max_req:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Daily withdrawal request limit reached "
                    f"({_wd_max_req} per day). Try again tomorrow."
                ),
            )

    # Balance pre-check — reject immediately if user doesn't have
    # enough available_balance.  Without this, requests would sit in
    # the admin queue and only fail (or worse, book settlement
    # outstanding) at approval time.
    from app.models.wallet import Wallet
    from app.utils.decimal_utils import to_decimal

    wallet = await Wallet.find_one(Wallet.user_id == user.id)
    if wallet:
        avail = await wallet_service.withdrawable_now(wallet)
        req_amt = to_decimal(payload.amount)
        if avail < req_amt:
            credit = to_decimal(wallet.trading_credit)
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient balance: available ₹{avail:,.2f}, requested ₹{req_amt:,.2f}"
                + (f" (credit ₹{credit:,.2f} can't be withdrawn)" if credit > 0 else ""),
            )

    b = payload.bank or {}
    upi_id = (b.get("upi_id") or "").strip()
    account_number = (b.get("account_number") or "").strip()

    # Require ONE of: a valid bank set (account+ifsc) OR a UPI ID. We do
    # not require the user to save the destination — every withdrawal
    # carries its own snapshot so they can pay to a different account
    # any time without managing a saved-banks list.
    if not upi_id and not (account_number and (b.get("ifsc") or "").strip()):
        raise HTTPException(
            status_code=400,
            detail="Provide either a UPI ID or full bank details (account number + IFSC).",
        )

    snap = BankSnapshot(
        name=(b.get("name") or "").strip() or None,
        account_number=account_number or None,
        ifsc=(b.get("ifsc") or "").strip().upper() or None,
        holder=(b.get("holder") or "").strip() or (user.full_name if account_number else None),
        branch=(b.get("branch") or "").strip() or None,
        account_type=(b.get("account_type") or "").strip() or None,
        upi_id=upi_id or None,
        qr_url=(b.get("qr_url") or "").strip() or None,
    )
    # Idempotency: a client-supplied key dedups double / triple clicks and
    # retried-after-timeout requests — return the existing withdrawal instead
    # of creating a duplicate payout. Falls back to a fresh UUID when absent.
    client_idem = (payload.idempotency_key or "").strip() or None
    if client_idem:
        dup = await WithdrawalRequest.find_one(
            WithdrawalRequest.user_id == user.id,
            WithdrawalRequest.idempotency_key == client_idem,
        )
        if dup is not None:
            return APIResponse(data={"id": str(dup.id), "status": dup.status.value})
    idem = client_idem or uuid.uuid4().hex
    req = WithdrawalRequest(
        user_id=user.id,
        amount=to_decimal128(payload.amount),
        bank=snap,
        remarks=payload.remarks,
        status=WithdrawalStatus.PENDING,
        idempotency_key=idem,
    )
    await req.insert()
    # Scope-aware push + WS fan-out — see deposit hook for rationale.
    recipient_ids: list[str] = []
    try:
        import asyncio as _asyncio

        from app.services.push_service import (
            _compute_recipient_admin_ids as _compute_owners,
            send_to_user_owners as _push_owners,
        )

        owners = await _compute_owners(user.id)
        recipient_ids = [str(x) for x in owners]
        _asyncio.create_task(
            _push_owners(
                user.id,
                title="🏦 New withdrawal request",
                body=f"₹{payload.amount} · {user.full_name or user.user_code}",
                url="/payments?tab=withdrawals",
                tag=f"withdrawal-{req.id}",
            )
        )
    except Exception:  # pragma: no cover
        pass
    try:
        from app.services.admin_events import publish_admin_event

        await publish_admin_event(
            "withdrawal_update",
            {
                "event": "submitted",
                "user_id": str(user.id),
                "withdrawal_id": str(req.id),
                "user_name": user.full_name,
                "user_code": user.user_code,
                "amount": str(payload.amount),
                "recipient_admin_ids": recipient_ids,
            },
        )
    except Exception:  # pragma: no cover
        pass
    # Admin notification bell — see deposit-submit hook for rationale.
    try:
        from app.models.notification import (
            AdminNotificationEventType,
            NotificationLevel,
        )
        from app.services import notification_service

        dest_label = (
            f"UPI {snap.upi_id}"
            if snap.upi_id
            else f"A/C {snap.account_number} ({snap.ifsc or '—'})"
        )
        await notification_service.create_for_admins(
            source_user_id=user.id,
            event_type=AdminNotificationEventType.WITHDRAWAL_SUBMITTED,
            level=NotificationLevel.WARNING,
            title=f"Withdrawal request from {user.full_name}",
            message=f"₹{payload.amount} → {dest_label}",
            link="/payments?tab=withdrawals",
            reference_type="WithdrawalRequest",
            reference_id=str(req.id),
            data={
                "amount": str(payload.amount),
                "destination": dest_label,
            },
        )
    except Exception:  # pragma: no cover
        pass
    return APIResponse(data={"id": str(req.id), "status": req.status.value})


@router.get("/withdrawals", response_model=APIResponse[list])
async def my_withdrawals(user: CurrentUser):
    rows = await WithdrawalRequest.find(WithdrawalRequest.user_id == user.id).sort("-created_at").limit(100).to_list()
    return APIResponse(
        data=[
            {
                "id": str(r.id),
                "amount": str(r.amount),
                "bank": r.bank.model_dump(),
                "status": r.status.value,
                "remarks": r.remarks,
                "utr_number": r.utr_number,
                "rejection_reason": r.rejection_reason,
                "created_at": r.created_at,
                "processed_at": r.processed_at,
            }
            for r in rows
        ]
    )


@router.delete("/deposits/{deposit_id}", response_model=APIResponse[dict])
async def delete_deposit(deposit_id: str, user: CurrentUser):
    """Delete a still-PENDING deposit request the user raised. Approved /
    rejected rows are immutable history. No wallet impact (a pending deposit
    reserves nothing; credit only happens on admin approval)."""
    try:
        oid = PydanticObjectId(deposit_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Deposit request not found")
    r = await DepositRequest.get(oid)
    if r is None or r.user_id != user.id:
        raise HTTPException(status_code=404, detail="Deposit request not found")
    if r.status != DepositStatus.PENDING:
        raise HTTPException(status_code=400, detail="Only a pending request can be deleted; this one is already processed.")
    await r.delete()
    return APIResponse(data={"deleted": True, "id": deposit_id})


@router.delete("/withdrawals/{withdrawal_id}", response_model=APIResponse[dict])
async def delete_withdrawal(withdrawal_id: str, user: CurrentUser):
    """Delete a still-PENDING withdrawal request the user raised. No wallet
    impact (a pending withdrawal does NOT hold funds; debit only happens on
    admin approval)."""
    try:
        oid = PydanticObjectId(withdrawal_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Withdrawal request not found")
    r = await WithdrawalRequest.get(oid)
    if r is None or r.user_id != user.id:
        raise HTTPException(status_code=404, detail="Withdrawal request not found")
    if r.status != WithdrawalStatus.PENDING:
        raise HTTPException(status_code=400, detail="Only a pending request can be deleted; this one is already processed.")
    await r.delete()
    return APIResponse(data={"deleted": True, "id": withdrawal_id})


@router.get("/wd-rules", response_model=APIResponse[dict])
async def my_wd_rules(user: CurrentUser):
    """Effective deposit + withdrawal rules for the calling user — resolved
    through the tier cascade (broker pool → admin pool → super-admin pool →
    global). Used by the user-side wallet UI to render the inline rules
    banner ("min ₹100, ₹10k daily, Mon–Fri 10–18 IST") so the user knows
    exactly what's allowed before they submit a request.

    Returns both rules in one payload to save a round trip — the wallet
    page typically renders the deposit info card and withdrawal info card
    side by side. Fields that the cascade left unset are still populated
    via the platform-global default, so the UI never has to handle nulls.
    """
    from app.services import wd_rules_service

    def _ser(values: dict) -> dict:
        out: dict = {}
        for k, v in values.items():
            if v is None:
                out[k] = None
            elif k == "allowed_days":
                out[k] = list(v) if v else None
            elif k == "allowed_times":
                out[k] = [
                    w.model_dump() if hasattr(w, "model_dump") else dict(w)
                    for w in v
                ] if v else None
            elif k == "charges_percent":
                out[k] = float(v)
            elif k in (
                "mandatory_remark",
                "block_withdrawal_with_open_positions",
                "block_duplicate_pending",
            ):
                out[k] = bool(v)
            else:
                out[k] = str(v)
        return out

    dep = await wd_rules_service.get_effective_rule(user.id, "DEPOSIT")
    wd = await wd_rules_service.get_effective_rule(user.id, "WITHDRAWAL")
    return APIResponse(data={"deposit": _ser(dep), "withdrawal": _ser(wd)})


@router.get("/bank-accounts", response_model=APIResponse[list])
async def my_bank_accounts(user: CurrentUser):
    rows = await UserBankAccount.find(UserBankAccount.user_id == user.id).to_list()
    return APIResponse(
        data=[
            {
                "id": str(r.id),
                "bank_name": r.bank_name,
                "account_holder": r.account_holder,
                "account_number": r.account_number,
                "ifsc_code": r.ifsc_code,
                "is_default": r.is_default,
                "is_verified": r.is_verified,
                "nickname": r.nickname,
            }
            for r in rows
        ]
    )


@router.post("/bank-accounts", response_model=APIResponse[dict])
async def add_bank_account(payload: dict, user: CurrentUser):
    row = UserBankAccount(
        user_id=user.id,
        bank_name=payload.get("bank_name", ""),
        account_holder=payload.get("account_holder", user.full_name),
        account_number=payload.get("account_number", ""),
        ifsc_code=payload.get("ifsc_code", ""),
        nickname=payload.get("nickname"),
        is_default=bool(payload.get("is_default") or False),
    )
    await row.insert()
    return APIResponse(data={"id": str(row.id)})
