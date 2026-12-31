"""User auth endpoints — register, login, refresh, logout, 2FA, password reset."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, status

from app.core.dependencies import CurrentUser
from app.core.exceptions import (
    ConflictError,
    InvalidCredentialsError,
    NotFoundError,
    ValidationFailedError,
)
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.models.audit_log import AuditAction
from app.models.user import User, UserRole, UserStatus
from app.schemas.auth import (
    AuthUserOut,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    OtpRequest,
    OtpVerifyRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenPair,
    TwoFADisableRequest,
    TwoFAEnableRequest,
    TwoFASetupResponse,
)
from app.schemas.common import APIResponse, OkResponse
from app.services import auth_service, branding_service, user_service
from app.services.audit_service import log_event
from app.services.email_service import is_configured as email_configured, send_otp_email
from app.utils.otp import issue_otp, verify_otp

router = APIRouter(prefix="/auth", tags=["user-auth"])
logger = logging.getLogger(__name__)


async def _register_otp_enabled_for(request_host: str, referral_code: str | None) -> bool:
    """The owning ADMIN's ``register_otp_enabled`` flag, with the admin
    resolved exactly like /register attributes the signup (broker ref >
    custom domain > admin ref), so client and server agree on otp_required.

    Defaults to True (OTP required) when nothing resolves — the platform /
    super-admin pool always verifies. Super-admin toggles this per admin
    from the sub-admins page.
    """
    try:
        admin_id, *_ = await branding_service.resolve_signup_attribution(
            request_host=request_host, referral_code=referral_code
        )
        admin = await User.get(admin_id) if admin_id else None
        if admin is not None:
            return bool(getattr(admin, "register_otp_enabled", True))
    except Exception:  # pragma: no cover - never block signup on a lookup hiccup
        logger.exception("register_otp_flag_resolve_failed ref=%s", referral_code)
    return True


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "0.0.0.0"


def _signup_host(request: Request) -> str:
    """Resolve the host the user is ACTUALLY on, for white-label signup
    attribution.

    The browser sits on the tenant's custom domain (e.g. ``stockcafe.live``)
    but the API lives on a shared host (``api.hindenburgindia.live``), so the
    request's ``Host`` header is the API host — NOT the tenant. The
    cross-origin fetch DOES carry ``Origin`` (and ``Referer``) = the tenant
    domain (the same signal the branding CORS middleware keys off), so we
    prefer those and fall back to ``Host`` only for same-origin / platform
    signups. Without this, EVERY custom-domain signup resolved to the API
    host, matched no admin, and silently landed in the super-admin pool
    instead of the domain owner's (the STOCKCAFE / stockcafe.live bug).
    """
    from urllib.parse import urlparse

    for header in ("origin", "referer"):
        raw = request.headers.get(header)
        if raw:
            try:
                host = urlparse(raw).hostname
            except Exception:
                host = None
            if host:
                return host.lower()
    return (request.headers.get("host") or "").split(":", 1)[0].lower()


async def _site_admin_id(request: Request):
    """Login site of this request: the admin's id on their READY custom domain,
    None on the platform site (hindenburgindia.live / APK)."""
    admin = await branding_service.request_site_admin(_signup_host(request))
    return admin.id if admin else None


@router.post(
    "/register",
    response_model=APIResponse[AuthUserOut],
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit("auth")],
)
async def register(payload: RegisterRequest, request: Request):
    email = str(payload.email).lower().strip()

    # White-label attribution. Resolves the requesting host (custom
    # domain) and/or `referral_code` (admin's user_code) to an admin
    # owner. When BRANDING_ENABLED is False or neither matches, this
    # returns ``(None, "PLATFORM")`` — exactly the pre-rollout default,
    # so existing self-register flows are byte-identical.
    # Prefer Origin/Referer (the tenant's custom domain) over Host (the
    # shared API host) so custom-domain signups attribute to the domain
    # owner instead of falling through to the super-admin pool.
    request_host = _signup_host(request)
    assigned_admin_id, assigned_broker_id, broker_ancestry, signup_origin = (
        await branding_service.resolve_signup_attribution(
            request_host=request_host,
            referral_code=payload.referral_code,
        )
    )

    # Verify-first signup: the email OTP (issued via /auth/otp/request with
    # purpose="register") must be valid before we create anything — UNLESS
    # the owning admin has turned OTP verification OFF for their signups
    # (super-admin controlled). verify_otp is single-use and consumes the
    # code on success, so no unverified/duplicate account can be created
    # without a fresh mailbox round-trip when OTP is required.
    otp_required = True
    if assigned_admin_id:
        owner_admin = await User.get(assigned_admin_id)
        if owner_admin is not None:
            if not getattr(owner_admin, "signup_enabled", True):
                # Login-only admin: accounts are created from the admin panel.
                raise ValidationFailedError(
                    "New registrations are closed. Please contact your admin for an account."
                )
            otp_required = bool(getattr(owner_admin, "register_otp_enabled", True))
    # Never enforce an email OTP we can't deliver: with no SMTP provider wired
    # up, signup proceeds without verification (the /otp/request response
    # reports otp_required=false in the same case, so client and server agree).
    if not email_configured():
        otp_required = False
    if otp_required:
        if not payload.otp or not await verify_otp("register", email, payload.otp):
            # Use a validation error (NOT InvalidCredentialsError) — the latter's
            # code INVALID_CREDENTIALS is rendered by clients as "Invalid email or
            # password", which on the SIGNUP screen wrongly reads as wrong login
            # details. VALIDATION_FAILED surfaces this message verbatim.
            raise ValidationFailedError("Invalid or expired verification code. Please request a new code.")

    user = await user_service.create_user(
        email=payload.email,
        mobile=payload.mobile,
        password=payload.password,
        full_name=payload.full_name,
        status=UserStatus.ACTIVE,  # for self-register; admin flow can set PENDING
        assigned_admin_id=assigned_admin_id,
        assigned_broker_id=assigned_broker_id or None,
        broker_ancestry=broker_ancestry or None,
        signup_origin=signup_origin,
    )
    await log_event(
        action=AuditAction.CREATE,
        entity_type="User",
        entity_id=user.id,
        actor_id=user.id,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return APIResponse(
        data=AuthUserOut(
            id=str(user.id),
            user_code=user.user_code,
            email=user.email,
            mobile=user.mobile,
            full_name=user.full_name,
            role=user.role.value,
            status=user.status.value,
            is_demo=user.is_demo,
            two_fa_enabled=user.two_fa_enabled,
            must_change_password=user.must_change_password,
        ),
        message="Registered successfully. Please log in.",
    )


@router.post(
    "/login",
    response_model=APIResponse[TokenPair],
    dependencies=[rate_limit("auth")],
)
async def login(payload: LoginRequest, request: Request):
    pair = await auth_service.authenticate(
        identifier=payload.identifier,
        password=payload.password,
        two_fa_code=payload.two_fa_code,
        audience="user",
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        site_admin_id=await _site_admin_id(request),
    )
    await log_event(
        action=AuditAction.LOGIN,
        entity_type="User",
        entity_id=pair.user.id,
        actor_id=pair.user.id,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return APIResponse(data=pair)


@router.post("/refresh", response_model=APIResponse[TokenPair])
async def refresh(payload: RefreshRequest, request: Request):
    pair = await auth_service.refresh_tokens(
        payload.refresh_token, site_admin_id=await _site_admin_id(request), check_site=True
    )
    return APIResponse(data=pair)


@router.post("/logout", response_model=APIResponse[OkResponse])
async def logout(payload: LogoutRequest, user: CurrentUser, request: Request):
    # NEVER allow the all-sessions purge fallback on the SHARED demo account:
    # every demo visitor shares one user id, so a single demo logout without a
    # valid refresh_token would otherwise wipe EVERY concurrent demo user's
    # session. Demo logout only ever drops the one session it presents a token
    # for; the client clears its own local tokens regardless.
    await auth_service.logout(
        refresh_token=payload.refresh_token,
        user_id=str(user.id),
        allow_global_purge=not user.is_demo,
    )
    await log_event(
        action=AuditAction.LOGOUT,
        entity_type="User",
        entity_id=user.id,
        actor_id=user.id,
        ip_address=_client_ip(request),
    )
    return APIResponse(data=OkResponse(message="Logged out"))


# ── OTP (used by register, forgot-password) ──────────────────────────
@router.post(
    "/otp/request",
    response_model=APIResponse[dict],
    dependencies=[rate_limit("auth")],
)
async def request_otp(payload: OtpRequest, request: Request):
    if payload.purpose not in {"register", "login", "reset_password", "withdrawal"}:
        raise ValidationFailedError("Invalid OTP purpose")
    ident = payload.identifier.lower().strip()

    # Registration OTPs go to a brand-new email — the client sends the email as
    # the identifier. Reject up front if that email/mobile is already taken so
    # the user isn't sent a code for an account they can never create.
    if payload.purpose == "register":
        if "@" not in ident:
            raise ValidationFailedError("A valid email is required to register")
        # Taken only on the site this signup lands on (same admin, or the
        # platform site) — another admin's account with this email is fine.
        owner_admin_id, *_ = await branding_service.resolve_signup_attribution(
            request_host=_signup_host(request), referral_code=payload.referral_code
        )
        if await user_service.find_taken(ident, "", admin_id=owner_admin_id):
            raise ConflictError("An account with this email already exists. Please log in.")

        # Skip OTP (register directly) when EITHER the owning admin disabled
        # register-OTP, OR no SMTP provider is configured — we must never ask
        # for a code we can't deliver. The register endpoint mirrors this exact
        # condition, so client and server always agree on otp_required.
        if not email_configured() or not await _register_otp_enabled_for(
            _signup_host(request), payload.referral_code
        ):
            return APIResponse(
                data={
                    "otp_required": False,
                    "message": "No verification needed — you can create your account directly.",
                }
            )

    code = await issue_otp(payload.purpose, ident)  # type: ignore[arg-type]

    # Deliver by email when the identifier is an email address. (SMS delivery
    # for mobile identifiers is still a TODO — SMS_PROVIDER in .env.)
    if "@" in ident:
        await send_otp_email(to=ident, code=code, purpose=payload.purpose)  # type: ignore[arg-type]

    # NEVER expose the code in the response outside local development.
    if settings.APP_ENV == "development":
        msg = f"OTP sent (dev only: {code})"
    else:
        msg = "A verification code has been sent to your email"
    return APIResponse(data={"otp_required": True, "message": msg})


@router.post(
    "/otp/verify",
    response_model=APIResponse[OkResponse],
    dependencies=[rate_limit("auth")],
)
async def verify_otp_endpoint(payload: OtpVerifyRequest):
    ok = await verify_otp(payload.purpose, payload.identifier.lower().strip(), payload.code)  # type: ignore[arg-type]
    if not ok:
        raise InvalidCredentialsError("Invalid or expired OTP")
    return APIResponse(data=OkResponse(message="OTP verified"))


# ── Forgot / reset ────────────────────────────────────────────────────
@router.post(
    "/forgot-password",
    response_model=APIResponse[OkResponse],
    dependencies=[rate_limit("auth")],
)
async def forgot_password(payload: ForgotPasswordRequest, request: Request):
    user = await user_service.find_by_identifier(payload.identifier, await _site_admin_id(request))
    # Don't reveal whether the account exists
    if user:
        code = await issue_otp("reset_password", user.email)
        await send_otp_email(to=user.email, code=code, purpose="reset_password")
    return APIResponse(data=OkResponse(message="If an account exists, a reset code has been sent"))


@router.post(
    "/reset-password",
    response_model=APIResponse[OkResponse],
    dependencies=[rate_limit("auth")],
)
async def reset_password(payload: ResetPasswordRequest, request: Request):
    user = await user_service.find_by_identifier(payload.identifier, await _site_admin_id(request))
    if user is None:
        raise NotFoundError("Account not found")
    # Admin-tier accounts must use the admin panel password-reset flow.
    # Never allow the public user API to touch admin/broker passwords.
    if user.role in {UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.BROKER}:
        raise NotFoundError("Account not found")
    ok = await verify_otp("reset_password", user.email, payload.otp)
    if not ok:
        # Validation error, not InvalidCredentialsError — see register() note.
        raise ValidationFailedError("Invalid or expired reset code. Please request a new code.")
    await auth_service.reset_password(user, new_password=payload.new_password)
    await log_event(
        action=AuditAction.PASSWORD_RESET,
        entity_type="User",
        entity_id=user.id,
        actor_id=user.id,
        ip_address=_client_ip(request),
    )
    return APIResponse(data=OkResponse(message="Password updated"))


def _no_demo(user) -> None:
    """A demo account is shared by every visitor: one of them setting a
    password or 2FA would lock out the rest and the owning admin."""
    if getattr(user, "is_demo", False):
        raise ValidationFailedError("This can't be changed on the demo account.")


@router.post("/change-password", response_model=APIResponse[OkResponse])
async def change_password(payload: ChangePasswordRequest, user: CurrentUser, request: Request):
    _no_demo(user)
    await auth_service.change_password(user, current=payload.current_password, new=payload.new_password)
    await log_event(
        action=AuditAction.PASSWORD_CHANGE,
        entity_type="User",
        entity_id=user.id,
        actor_id=user.id,
        ip_address=_client_ip(request),
    )
    return APIResponse(data=OkResponse(message="Password updated"))


# ── 2FA ───────────────────────────────────────────────────────────────
@router.post("/2fa/setup", response_model=APIResponse[TwoFASetupResponse])
async def two_fa_setup(user: CurrentUser):
    _no_demo(user)
    secret, uri = await auth_service.begin_2fa_setup(user)
    return APIResponse(data=TwoFASetupResponse(secret=secret, provisioning_uri=uri))


@router.post("/2fa/enable", response_model=APIResponse[OkResponse])
async def two_fa_enable(payload: TwoFAEnableRequest, user: CurrentUser):
    _no_demo(user)
    backup = await auth_service.confirm_2fa(user, payload.code)
    return APIResponse(
        data=OkResponse(message=f"2FA enabled. Backup codes: {', '.join(backup)}"),
    )


@router.post("/2fa/disable", response_model=APIResponse[OkResponse])
async def two_fa_disable(payload: TwoFADisableRequest, user: CurrentUser):
    await auth_service.disable_2fa(user, password=payload.password, code=payload.code)
    return APIResponse(data=OkResponse(message="2FA disabled"))


# ── Demo login ────────────────────────────────────────────────────────
@router.post(
    "/demo",
    response_model=APIResponse[TokenPair],
    dependencies=[rate_limit("auth")],
)
async def demo_login(request: Request):
    """Log into the shared demo account pre-funded with ₹50 Lakh virtual money.

    No signup required — returns a full JWT pair immediately. The shared demo
    account is flattened + re-funded to ₹50,00,000 every 24h (demo_reset_loop).
    """
    site_admin = await branding_service.find_admin_by_domain(_signup_host(request))
    if site_admin is not None and not getattr(site_admin, "signup_enabled", True):
        raise ValidationFailedError("Demo is not available on this site.")
    # A domain admin's own demo ID (a client they created with "demo" on) is
    # that site's Try Demo: every visitor shares it. Newest wins if several.
    own = None
    if site_admin is not None:
        own = await User.find_one(
            {
                "assigned_admin_id": site_admin.id,
                "role": UserRole.CLIENT.value,
                "is_demo": True,
                "status": UserStatus.ACTIVE.value,
            },
            sort=[("created_at", -1)],
        )
    pair = await auth_service.create_demo_session(
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        user=own,
    )
    return APIResponse(data=pair, message="Demo account ready.")
