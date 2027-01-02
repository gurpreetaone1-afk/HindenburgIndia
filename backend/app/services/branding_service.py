"""White-label branding service.

Single source of truth for all branding-related logic:

* Domain normalization + validation.
* Public lookups by ``user_code`` and ``custom_domain``.
* DNS verification (A-record check against ``PLATFORM_PUBLIC_IP``).
* Certbot orchestration handle (the actual subprocess lives in
  ``app.workers.branding_tasks`` so it can run on a Celery worker, not
  in the request thread).
* Logo storage on local disk under ``backend/uploads/logos/``.

Every public function below is a no-op / explicit error when
``settings.BRANDING_ENABLED`` is False, so this module is safe to
import even on Phase-1 deploys where the feature is gated off.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Final

from beanie import PydanticObjectId

from app.core.config import settings
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from app.models.user import User, UserRole, UserStatus
from app.utils.time_utils import now_utc

logger = logging.getLogger(__name__)


# ── Constants ────────────────────────────────────────────────────────
LOGO_DIR: Final[Path] = Path("uploads") / "logos"
LOGO_DIR.mkdir(parents=True, exist_ok=True)

MAX_LOGO_BYTES: Final[int] = 2 * 1024 * 1024  # 2 MB
ALLOWED_LOGO_MIMES: Final[set[str]] = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/svg+xml",
}
ALLOWED_LOGO_EXTS: Final[dict[str, str]] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
}

# RFC 1035-ish: lowercase letters/digits/hyphens, dot-separated, 1-63 chars
# per label, total length <= 253. Matches what registrars accept.
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z]{2,63}$"
)

# Custom-domain provisioning lifecycle.
STATUS_PENDING_DNS: Final[str] = "PENDING_DNS"
STATUS_DNS_VERIFIED: Final[str] = "DNS_VERIFIED"
STATUS_PROVISIONING: Final[str] = "PROVISIONING"
STATUS_READY: Final[str] = "READY"
STATUS_FAILED: Final[str] = "FAILED"

# Signup-origin tags stamped on User.signup_origin.
ORIGIN_PLATFORM: Final[str] = "PLATFORM"
ORIGIN_BRANDED_REFERRAL: Final[str] = "BRANDED_REFERRAL"
ORIGIN_CUSTOM_DOMAIN: Final[str] = "CUSTOM_DOMAIN"


# ── Helpers ──────────────────────────────────────────────────────────
def _ensure_enabled() -> None:
    if not settings.BRANDING_ENABLED:
        # Caller decides whether to surface a 503 or silently skip; we
        # just raise so it's an explicit decision.
        raise ValidationFailedError(
            "Branding feature is disabled (set BRANDING_ENABLED=true)"
        )


def normalize_domain(raw: str | None) -> str | None:
    """Strip scheme / leading-www / trailing slash + lowercase.

    Returns ``None`` for empty input. Raises ValidationFailedError if
    the result doesn't look like a valid public hostname.
    """
    if raw is None:
        return None
    v = raw.strip().lower()
    if not v:
        return None
    # Strip scheme
    if "://" in v:
        v = v.split("://", 1)[1]
    # Drop path/query
    v = v.split("/", 1)[0].split("?", 1)[0]
    # Drop port
    v = v.split(":", 1)[0]
    # Drop leading www. — we always cover both apex + www in certbot.
    if v.startswith("www."):
        v = v[4:]
    if not _DOMAIN_RE.match(v):
        raise ValidationFailedError(
            f"'{raw}' is not a valid domain (e.g. mybroker.com)"
        )
    return v


def normalize_user_code(raw: str | None) -> str | None:
    if raw is None:
        return None
    v = raw.strip().upper()
    return v or None


def to_branding_payload(admin: User) -> dict:
    """Public-safe branding fields for an admin (used by /by-code,
    /by-domain, /me/branding). Hides any internal/PII data.

    `custom_domain_last_error` is included because the admin-side UI
    needs it to render the FAILED panel inline without a second
    /domain/status call. The string is operator-friendly (DNS error
    messages, certbot stderr summaries) — not sensitive — so it's
    safe to surface even on the public endpoints (they only return
    it when status == FAILED, which is a transient state public
    callers won't typically see anyway).
    """
    return {
        "admin_id": str(admin.id),
        "user_code": admin.user_code,
        "brand_name": admin.brand_name,
        "logo_url": admin.logo_url,
        "icon_url": admin.icon_url,
        "custom_domain": admin.custom_domain,
        "custom_domain_status": admin.custom_domain_status,
        "custom_domain_last_error": admin.custom_domain_last_error,
        # False = login-only site: hide register + demo on this brand.
        "signup_enabled": bool(getattr(admin, "signup_enabled", True)),
    }


# ── Public lookups ────────────────────────────────────────────────────
async def find_admin_by_user_code(user_code: str) -> User | None:
    """Lookup an ACTIVE ADMIN by their `user_code`. Case-insensitive.

    Returns ``None`` for missing / non-admin / non-active rows so the
    caller can map to a clean 404 without leaking which case hit.
    """
    code = normalize_user_code(user_code)
    if not code:
        return None
    user = await User.find_one(User.user_code == code)
    if user is None or user.role != UserRole.ADMIN or user.status != UserStatus.ACTIVE:
        return None
    return user


async def find_broker_by_user_code(user_code: str) -> User | None:
    """Lookup an ACTIVE BROKER by their `user_code`. Case-insensitive.

    Used for broker referral links so users registering via a broker's
    link are automatically assigned under that broker.
    """
    code = normalize_user_code(user_code)
    if not code:
        return None
    user = await User.find_one(User.user_code == code)
    if user is None or user.role != UserRole.BROKER or user.status != UserStatus.ACTIVE:
        return None
    return user


async def find_inactive_broker_admin(user_code: str) -> User | None:
    """For a NON-active broker's code: the ACTIVE admin its referral links
    should now sign users up under — the admin it was converted into
    (``converted_to_admin_id``), else its own ``assigned_admin_id``."""
    code = normalize_user_code(user_code)
    if not code:
        return None
    broker = await User.find_one(User.user_code == code)
    if broker is None or broker.role != UserRole.BROKER or broker.status == UserStatus.ACTIVE:
        return None
    for admin_id in (getattr(broker, "converted_to_admin_id", None), broker.assigned_admin_id):
        if admin_id:
            admin = await User.get(admin_id)
            if admin is not None and admin.role == UserRole.ADMIN and admin.status == UserStatus.ACTIVE:
                return admin
    return None


async def find_platform_super_admin() -> User | None:
    """Return the platform-default super admin so the user app can
    render their branding (logo + brand_name + favicon) when the
    visitor isn't on a specific tenant's domain or referral link.

    Without this, the platform host (hindenburgindia.live) had no
    branding source at all — BrandingProvider stayed null and the
    auth screens fell back to the hard-coded Hindenburg India glyph.
    Picking the OLDEST active SUPER_ADMIN matches the bootstrap
    seed's single-super-admin assumption while still being safe in
    multi-super-admin deployments (the founding row wins).
    """
    coll = User.get_motor_collection()
    doc = await coll.find_one(
        {
            "role": UserRole.SUPER_ADMIN.value,
            "status": UserStatus.ACTIVE.value,
        },
        sort=[("created_at", 1)],
    )
    if doc is None:
        return None
    return await User.get(doc["_id"])


async def find_admin_by_domain(domain: str) -> User | None:
    """Lookup an admin by their configured ``custom_domain``.

    Tries exact match first, then strips a leading ``www.`` so requests
    landing on ``www.broker.com`` resolve to the same admin who saved
    ``broker.com``.
    """
    try:
        norm = normalize_domain(domain)
    except ValidationFailedError:
        return None
    if not norm:
        return None
    user = await User.find_one(User.custom_domain == norm)
    if user is None:
        # Secondary domain of an admin (custom_domain_aliases). Scoped to
        # active admins so the (role, status) index keeps it cheap.
        user = await User.find_one(
            {
                "role": UserRole.ADMIN.value,
                "status": UserStatus.ACTIVE.value,
                "custom_domain_aliases": norm,
            }
        )
    if user is None:
        return None
    if user.role != UserRole.ADMIN or user.status != UserStatus.ACTIVE:
        return None
    return user


async def request_site_admin(host: str | None) -> User | None:
    """The admin whose READY custom domain (or alias) ``host`` is — the login
    site of the request. None = the platform site (hindenburgindia.live, the
    APK, the API host). See user_service "Login sites"."""
    if not settings.BRANDING_ENABLED or not host:
        return None
    admin = await find_admin_by_domain(host)
    return admin if admin is not None and admin.custom_domain_status == STATUS_READY else None


async def brand_domain_for_user(user: User) -> str | None:
    """Return the READY ``custom_domain`` of the admin who owns ``user``
    (via ``assigned_admin_id``), or ``None`` when there is no branded
    domain to land on.

    Used so cross-app handoffs (e.g. admin "Login as user" impersonation)
    open DIRECTLY on the tenant's own host instead of the shared platform
    origin. Landing on the platform first triggers the white-label
    ``#wl=`` redirect, which restores tokens but NOT the auth-store user
    on the destination domain → the terminal guard bounces back to
    ``/login``. Going straight to the branded host avoids that hop.
    """
    if not settings.BRANDING_ENABLED:
        return None
    admin_id = getattr(user, "assigned_admin_id", None)
    if not admin_id:
        return None
    admin = await User.get(admin_id)
    if (
        admin is None
        or admin.role != UserRole.ADMIN
        or admin.status != UserStatus.ACTIVE
        or not admin.custom_domain
        or admin.custom_domain_status != STATUS_READY
    ):
        return None
    return admin.custom_domain


async def brand_name_for_user(user: User) -> str | None:
    """The brand printed on a client's statements (PDFs), whoever downloads
    them: their admin's ``brand_name``, else the platform's, else None (the
    PDF builder then uses its default)."""
    admin_id = getattr(user, "assigned_admin_id", None)
    admin = await User.get(admin_id) if admin_id else None
    name = ((admin.brand_name if admin else None) or "").strip()
    if name:
        return name
    platform = await find_platform_super_admin()
    return ((platform.brand_name if platform else None) or "").strip() or None


async def all_active_custom_domains() -> list[str]:
    """Used by the dynamic CORS allow-list. Returns lowercase apex
    domains for every admin currently in READY status. Cheap query —
    sparse-unique index makes this an O(k) scan where k = number of
    admins with a domain set (≤ 100 expected)."""
    if not settings.BRANDING_ENABLED:
        return []
    coll = User.get_motor_collection()
    cursor = coll.find(
        {
            "custom_domain": {"$ne": None},
            "custom_domain_status": STATUS_READY,
            "role": UserRole.ADMIN.value,
            "status": UserStatus.ACTIVE.value,
        },
        {"custom_domain": 1, "custom_domain_aliases": 1},
    )
    out: list[str] = []
    async for doc in cursor:
        out.append(doc["custom_domain"])
        out.extend(a for a in (doc.get("custom_domain_aliases") or []) if a)
    return out


# ── Resolve admin from a register request (host + referral) ──────────
async def resolve_signup_attribution(
    *,
    request_host: str | None,
    referral_code: str | None,
) -> tuple[PydanticObjectId | None, PydanticObjectId | None, list, str]:
    """Return ``(assigned_admin_id, assigned_broker_id, broker_ancestry, signup_origin)``
    for a /register call.

    Resolution order — first hit wins:
      1. If ``referral_code`` resolves to an active BROKER →
         BRANDED_REFERRAL with broker assignment (assigned_broker_id set,
         assigned_admin_id cascaded from broker's admin). Checked FIRST —
         a broker's link lands on the parent admin's custom domain, so it
         must beat the custom-domain match below.
      2. Else if the request hostname matches an admin's ``custom_domain``
         (and BRANDING_ENABLED) → CUSTOM_DOMAIN attribution.
      3. Else if ``referral_code`` resolves to an active ADMIN →
         BRANDED_REFERRAL (no broker assignment).
      4. Else → (None, None, [], PLATFORM) — super-admin pool.

    Always returns a 4-tuple even when branding is disabled so the
    register handler stays branchless.
    """
    # Broker referral is the MOST SPECIFIC signal and MUST win even on a
    # custom domain. A broker's registration link is
    # ``https://<parent-admin-domain>/register?ref=<broker_code>`` — the
    # request therefore lands on the ADMIN's custom domain. Resolving the
    # domain first (below) matched the admin and silently dropped the broker
    # attribution, so link-referred users landed straight in the admin's
    # pool (assigned_broker_id / broker_ancestry both null) and had to be
    # transferred to the broker by hand — and never showed on the broker's
    # dashboard (scoped by ``broker_ancestry``). Check the broker ref first.
    if referral_code:
        try:
            broker = await find_broker_by_user_code(referral_code)
        except Exception:  # pragma: no cover
            logger.exception(
                "branding_resolve_broker_by_user_code_failed code=%s", referral_code
            )
            broker = None
        if broker is not None:
            ancestry = list(broker.broker_ancestry or []) + [broker.id]
            return broker.assigned_admin_id, broker.id, ancestry, ORIGIN_BRANDED_REFERRAL

    # Custom domain attribution — requires BRANDING_ENABLED (white-label feature).
    if settings.BRANDING_ENABLED and request_host:
        try:
            admin = await find_admin_by_domain(request_host)
        except Exception:  # pragma: no cover - defensive
            logger.exception("branding_resolve_by_domain_failed host=%s", request_host)
            admin = None
        if admin is not None:
            return admin.id, None, [], ORIGIN_CUSTOM_DOMAIN

    # A broker link whose broker is no longer ACTIVE (closed, or converted
    # into its own admin) still belongs to that network: send the signup to
    # the admin it was converted into, else to the broker's admin — not to
    # the super-admin pool (old BRK60639542 links did exactly that).
    if referral_code:
        try:
            gone = await find_inactive_broker_admin(referral_code)
        except Exception:  # pragma: no cover
            logger.exception("branding_resolve_inactive_broker_failed code=%s", referral_code)
            gone = None
        if gone is not None:
            return gone.id, None, [], ORIGIN_BRANDED_REFERRAL

    # Admin referral code — fallback for platform-host signups carrying
    # ?ref=<admin_code> (no custom domain matched above). NOT gated by
    # BRANDING_ENABLED: core hierarchy logic, works regardless of the flag.
    if referral_code:
        try:
            admin = await find_admin_by_user_code(referral_code)
        except Exception:  # pragma: no cover
            logger.exception(
                "branding_resolve_by_user_code_failed code=%s", referral_code
            )
            admin = None
        if admin is not None:
            return admin.id, None, [], ORIGIN_BRANDED_REFERRAL

    return None, None, [], ORIGIN_PLATFORM


# ── Admin-side mutations ──────────────────────────────────────────────
async def update_branding(
    *,
    admin: User,
    brand_name: str | None = None,
    custom_domain: str | None = None,
    clear_custom_domain: bool = False,
    signup_enabled: bool | None = None,
) -> User:
    """Update brand_name, custom_domain and/or signup_enabled on an ADMIN user.

    Setting ``custom_domain`` to a new value flips status to
    ``PENDING_DNS`` and clears any prior cert error, so the verify
    flow restarts cleanly. Pass ``clear_custom_domain=True`` to
    disconnect (status, error and verified_at are also cleared so
    the row looks pristine — the cert on disk is left alone).
    """
    _ensure_enabled()
    if admin.role != UserRole.ADMIN:
        raise ValidationFailedError("Branding is only available for ADMIN users")

    if brand_name is not None:
        # Empty string clears the brand name (frontend falls back to
        # the platform default), which is a deliberate user action.
        admin.brand_name = brand_name.strip() or None

    if signup_enabled is not None:
        admin.signup_enabled = signup_enabled

    if clear_custom_domain:
        admin.custom_domain = None
        admin.custom_domain_status = None
        admin.custom_domain_last_error = None
        admin.custom_domain_verified_at = None
    elif custom_domain is not None:
        norm = normalize_domain(custom_domain)
        if norm and norm != admin.custom_domain:
            # Uniqueness is enforced by the sparse-unique Mongo index
            # too (race-safe), but we check here for a clean 409.
            existing = await User.find_one(
                {"custom_domain": norm, "_id": {"$ne": admin.id}}
            )
            if existing is not None:
                raise ConflictError(
                    f"Domain '{norm}' is already connected to another admin",
                    details={"field": "custom_domain"},
                )
            admin.custom_domain = norm
            admin.custom_domain_status = STATUS_PENDING_DNS
            admin.custom_domain_last_error = None
            admin.custom_domain_verified_at = None

    await admin.save()
    return admin


async def save_logo(admin: User, *, content: bytes, mime: str) -> User:
    """Persist an uploaded logo to disk and update ``logo_url``.

    File is named ``logo-<admin_id>-<unix_ms>.<ext>`` so a refresh
    busts the CDN/browser cache automatically. Old logo (if any) is
    best-effort deleted to keep the dir from growing unbounded.
    """
    _ensure_enabled()
    if admin.role != UserRole.ADMIN:
        raise ValidationFailedError("Branding is only available for ADMIN users")
    if mime not in ALLOWED_LOGO_MIMES:
        raise ValidationFailedError(
            f"Unsupported logo mime '{mime}'. Allowed: "
            + ", ".join(sorted(ALLOWED_LOGO_MIMES))
        )
    if len(content) == 0:
        raise ValidationFailedError("Logo file is empty")
    if len(content) > MAX_LOGO_BYTES:
        raise ValidationFailedError(
            f"Logo too large ({len(content)} bytes). Max {MAX_LOGO_BYTES} bytes."
        )

    ext = ALLOWED_LOGO_EXTS[mime]
    ts_ms = int(now_utc().timestamp() * 1000)
    filename = f"logo-{admin.id}-{ts_ms}{ext}"
    path = LOGO_DIR / filename
    path.write_bytes(content)

    # Best-effort delete old file (different name → never collides).
    if admin.logo_url:
        try:
            old_name = Path(admin.logo_url).name
            old_path = LOGO_DIR / old_name
            if old_path.exists() and old_path != path:
                old_path.unlink()
        except Exception:  # pragma: no cover
            logger.exception("branding_old_logo_unlink_failed url=%s", admin.logo_url)

    admin.logo_url = f"/uploads/logos/{filename}"
    await admin.save()
    return admin


# ── DNS + SSL provisioning ────────────────────────────────────────────
# Bypass the system resolver: it (and Hostinger's upstream) caches NXDOMAIN
# for up to an hour when an admin presses Verify before the records exist.
_PUBLIC_DNS: Final = ("8.8.8.8", "1.1.1.1", "8.8.4.4", "1.0.0.1")


async def _public_a_records(host: str) -> tuple[set[str], list[str]]:
    """Union of the A answers from every public resolver, asked in parallel.
    A single resolver can still hold a negative-cached NXDOMAIN from a
    check made before the domain existed (indiafx.live, 2026-12-21: 8.8.4.4
    said NXDOMAIN while the other three had the IP), so one stale answer
    must not fail the check."""
    import dns.asyncresolver
    import dns.exception

    async def ask(ns: str) -> tuple[set[str], str | None]:
        r = dns.asyncresolver.Resolver(configure=False)
        r.nameservers = [ns]
        r.lifetime = 5.0
        r.cache = None
        try:
            return {a.address for a in await r.resolve(host, "A")}, None
        except dns.exception.DNSException as exc:
            return set(), exc.__class__.__name__

    results = await asyncio.gather(*(ask(ns) for ns in _PUBLIC_DNS))
    ips: set[str] = set().union(*(r[0] for r in results))
    return ips, sorted({r[1] for r in results if r[1]})


async def check_dns_a_record(domain: str) -> tuple[bool, str | None]:
    """Resolve A records for both apex + www and confirm at least one
    points at ``settings.PLATFORM_PUBLIC_IP``.

    Returns ``(ok, error_message_or_None)``. Designed to be called
    from the verify endpoint *before* enqueuing certbot — bad DNS
    means certbot would fail anyway, and we'd waste a Let's Encrypt
    rate-limit slot.
    """
    target_ip = (settings.PLATFORM_PUBLIC_IP or "").strip()
    if not target_ip:
        return False, (
            "PLATFORM_PUBLIC_IP is not configured on the server; "
            "cannot verify DNS until the operator sets it."
        )

    try:
        import dns.asyncresolver  # type: ignore  # noqa: F401
    except ImportError:
        return False, (
            "dnspython is not installed in the backend env; "
            "run `pip install dnspython` and redeploy."
        )

    seen: list[str] = []
    apex_ok = False
    for host in (domain, f"www.{domain}"):
        ips, errs = await _public_a_records(host)
        seen.append(f"{host}={','.join(sorted(ips)) if ips else 'ERR(' + ','.join(errs) + ')'}")
        if host == domain:
            apex_ok = target_ip in ips

    # Apex MUST resolve to us (it's the canonical record). www is
    # nice-to-have — if it doesn't, we let certbot fail naturally on
    # that name and surface the error.
    if not apex_ok:
        return False, (
            f"A record for {domain} does not point to {target_ip}. "
            f"Found: {'; '.join(seen)}"
        )
    return True, None


_NEXT_CHUNK_RE: Final = re.compile(r"/_next/static/[\w./-]+\.js")
USER_FRONTEND_LOCAL: Final[str] = "http://127.0.0.1:3000/"
_PROVISION_TASKS: set[asyncio.Task] = set()


async def proxied_to_us(domain: str) -> bool:
    """True when ``http://<domain>/`` serves this host's own user frontend
    (same hashed Next.js chunk URLs = same build). This is how a domain
    behind a proxy (Cloudflare orange cloud) is verified: its A records
    are the proxy's IPs, never ``PLATFORM_PUBLIC_IP``."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as c:
            ours = (await c.get(USER_FRONTEND_LOCAL)).text
            try:
                theirs = (await c.get(f"http://{domain}/")).text
            except httpx.ConnectError:
                # The VPS resolver can hold a NEGATIVE answer for up to an
                # hour after an admin pressed Verify before the records
                # existed (sharebzaar.site, 2026-12-09: Hostinger's
                # 153.92.2.6 kept NoAnswer for ~1 h while 1.1.1.1 had the
                # Cloudflare IPs). Ask public resolvers and hit the IP with
                # the Host header instead.
                theirs = await _fetch_via_public_dns(c, domain)
    except Exception:
        return False
    return bool(set(_NEXT_CHUNK_RE.findall(ours)) & set(_NEXT_CHUNK_RE.findall(theirs)))


async def _fetch_via_public_dns(client, domain: str) -> str:
    import dns.asyncresolver

    r = dns.asyncresolver.Resolver(configure=False)
    r.nameservers = ["1.1.1.1", "8.8.8.8"]
    r.lifetime = 8.0
    ip = (await r.resolve(domain, "A"))[0].to_text()
    return (await client.get(f"http://{ip}/", headers={"Host": domain})).text


async def resolve_dns_preview(domain: str) -> dict:
    """Return a side-by-side preview of the apex + www A records vs the
    expected ``PLATFORM_PUBLIC_IP``. Used by the admin UI to show the
    current registrar values right next to "Update to" so the admin can
    confidently spot exactly which records need editing.

    Shape (always returns this shape, even on errors):
    ::
        {
            "expected_ip": "82.25.110.52",
            "apex": {"current": ["84.32.84.32"], "ok": False, "error": None},
            "www":  {"current": [],              "ok": False, "error": "NXDOMAIN"},
        }

    Where ``ok`` means at least one resolved A record matches
    ``expected_ip``. Errors are returned per-host (NXDOMAIN, timeout)
    so the UI can render them inline without a 500.
    """
    expected_ip = (settings.PLATFORM_PUBLIC_IP or "").strip()
    out: dict = {
        "expected_ip": expected_ip or None,
        "apex": {"current": [], "ok": False, "error": None},
        "www": {"current": [], "ok": False, "error": None},
    }
    if not expected_ip:
        out["apex"]["error"] = "PLATFORM_PUBLIC_IP not configured on server"
        out["www"]["error"] = out["apex"]["error"]
        return out

    norm = normalize_domain(domain)
    if not norm:
        out["apex"]["error"] = "Invalid domain"
        out["www"]["error"] = "Invalid domain"
        return out

    try:
        import dns.resolver  # type: ignore
        import dns.exception  # type: ignore
    except ImportError:
        out["apex"]["error"] = "dnspython not installed in backend"
        out["www"]["error"] = out["apex"]["error"]
        return out

    # Same public-resolver bypass as check_dns_a_record — see comment
    # there for rationale (avoids stale system NXDOMAIN cache).
    resolver = dns.resolver.Resolver(configure=False)
    resolver.nameservers = ["8.8.8.8", "1.1.1.1", "8.8.4.4", "1.0.0.1"]
    resolver.lifetime = 5.0
    resolver.timeout = 5.0
    resolver.cache = None

    for host, key in ((norm, "apex"), (f"www.{norm}", "www")):
        try:
            answers = resolver.resolve(host, "A")
            ips = sorted({rdata.address for rdata in answers})
            out[key]["current"] = ips
            out[key]["ok"] = expected_ip in ips
        except dns.exception.DNSException as exc:
            out[key]["error"] = exc.__class__.__name__
    return out


async def begin_domain_verification(admin: User) -> User:
    """Trigger DNS check + start cert provisioning in the background.

    Mutates the admin's status fields synchronously so the UI poll
    sees progress within the same tick. The actual ``certbot`` call
    runs as an asyncio task (see ``app.workers.branding_tasks``).
    """
    _ensure_enabled()
    if admin.role != UserRole.ADMIN:
        raise ValidationFailedError("Branding is only available for ADMIN users")
    if not admin.custom_domain:
        raise ValidationFailedError(
            "No custom_domain set. Save a domain first via PUT /admin/branding."
        )

    ok, err = await check_dns_a_record(admin.custom_domain)
    if not ok and await proxied_to_us(admin.custom_domain):
        # Proxied (Cloudflare, SSL mode Flexible): the edge terminates TLS and
        # nginx's catch-all :80 block serves every host, so nothing to provision.
        admin.custom_domain_status = STATUS_READY
        admin.custom_domain_last_error = None
        admin.custom_domain_verified_at = now_utc()
        await admin.save()
        return admin
    if not ok:
        admin.custom_domain_status = STATUS_FAILED
        admin.custom_domain_last_error = (err or "DNS check failed") + (
            " If the records are Proxied (orange cloud) in Cloudflare, set "
            "SSL/TLS encryption mode to Flexible for this domain, then Retry."
        )
        await admin.save()
        return admin

    from app.workers.branding_tasks import PROVISION_SCRIPT, _script_exists

    if not _script_exists(PROVISION_SCRIPT):
        # No certbot helper on this host (and no Celery worker to run it), so
        # a direct (grey-cloud) record would sit in PROVISIONING forever.
        admin.custom_domain_status = STATUS_FAILED
        admin.custom_domain_last_error = (
            "DNS points straight at the server, but this server gets SSL from "
            "Cloudflare. In Cloudflare DNS turn Proxy ON (orange cloud) for "
            "the domain and www, then click Retry."
        )
        await admin.save()
        return admin

    admin.custom_domain_status = STATUS_PROVISIONING
    admin.custom_domain_last_error = None
    await admin.save()

    # Run certbot in the background inside this process — the VPS has no
    # Celery worker, so a .delay() would sit in the queue forever. The UI
    # polls the status, which flips to READY / FAILED when it finishes.
    from app.workers.branding_tasks import provision_ssl_async

    task = asyncio.create_task(provision_ssl_async(str(admin.id)))
    _PROVISION_TASKS.add(task)  # keep a reference until it finishes
    task.add_done_callback(_PROVISION_TASKS.discard)
    return admin


async def disconnect_domain(admin: User) -> User:
    """Clear ``custom_domain`` + status. Cert on disk is left alone
    (harmless until expiry) so re-connecting later is fast."""
    _ensure_enabled()
    if admin.role != UserRole.ADMIN:
        raise ValidationFailedError("Branding is only available for ADMIN users")
    # Their clients move to the platform login site — it must not already
    # have an account with one of their emails / mobiles.
    from app.services import user_service

    await user_service.ensure_site_free(await User.find({"assigned_admin_id": admin.id}).to_list(), None)
    admin.custom_domain = None
    admin.custom_domain_status = None
    admin.custom_domain_last_error = None
    admin.custom_domain_verified_at = None
    await admin.save()
    return admin


# ── Status mutators (used by the Celery worker) ──────────────────────
async def mark_domain_ready(admin_id: PydanticObjectId | str) -> None:
    user = await User.get(PydanticObjectId(str(admin_id)))
    if user is None:
        return
    user.custom_domain_status = STATUS_READY
    user.custom_domain_last_error = None
    user.custom_domain_verified_at = now_utc()
    await user.save()


async def mark_domain_failed(
    admin_id: PydanticObjectId | str, error: str
) -> None:
    user = await User.get(PydanticObjectId(str(admin_id)))
    if user is None:
        return
    user.custom_domain_status = STATUS_FAILED
    user.custom_domain_last_error = (error or "")[:500]
    user.custom_domain_verified_at = now_utc()
    await user.save()
