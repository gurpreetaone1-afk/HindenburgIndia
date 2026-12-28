"""User-domain operations — lookups, code generation, hierarchy walks."""

from __future__ import annotations

import secrets
from typing import Iterable

from beanie import PydanticObjectId
from beanie.operators import Or

from app.core.config import settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.core.security import hash_password
from app.models._base import ALL_SEGMENTS
from app.models.user import (
    KycInfo,
    User,
    UserPermissions,
    UserRole,
    UserSegment,
    UserStatus,
)
from app.models.wallet import Wallet
from app.services import dialixa_service
from app.utils.background import fire_and_forget
from app.utils.validators import is_valid_mobile_in, normalize_mobile_in


def _role_prefix(role: UserRole) -> str:
    return {
        UserRole.SUPER_ADMIN: "SADM",
        UserRole.ADMIN: "ADM",
        UserRole.BROKER: "BRK",
        UserRole.MASTER: "MAS",
        UserRole.DEALER: "DLR",
        UserRole.CLIENT: "CL",
    }.get(role, "USR")


async def generate_user_code(role: UserRole) -> str:
    """Returns a unique user_code like 'CL12345678'. Retries on conflict."""
    prefix = _role_prefix(role)
    for _ in range(10):
        code = f"{prefix}{secrets.randbelow(10**8):08d}"
        existing = await User.find_one(User.user_code == code)
        if existing is None:
            return code
    raise ConflictError("Could not generate a unique user code; please retry")


# ── Login sites ──────────────────────────────────────────────────────
# A client account belongs to ONE login site: its admin's READY custom domain,
# or — super-admin pool + admins without a domain — the platform site
# (hindenburgindia.live and the APK). Email / mobile are unique per site, so
# one person can hold separate accounts with different admins, and an account
# never signs in on another admin's site. Staff (admin / broker / super admin)
# accounts stay globally unique and are not site-bound.

CLIENT = UserRole.CLIENT.value
READY = "READY"  # branding_service.STATUS_READY (not imported: import cycle)


async def domain_admin_ids() -> list[PydanticObjectId]:
    """Admins whose clients sign in only on the admin's own READY domain."""
    if not settings.BRANDING_ENABLED:  # no custom domains → one platform site
        return []
    return await User.get_motor_collection().distinct(
        "_id",
        {
            "role": UserRole.ADMIN.value,
            "status": UserStatus.ACTIVE.value,
            "custom_domain_status": READY,
            "custom_domain": {"$type": "string"},
        },
    )


async def client_site_filter(admin_id: PydanticObjectId | None) -> dict:
    """Mongo filter for the clients sharing a login site with `admin_id`'s clients."""
    domain_ids = await domain_admin_ids()
    if admin_id is not None and admin_id in domain_ids:
        return {"role": CLIENT, "assigned_admin_id": admin_id}
    return {"role": CLIENT, "assigned_admin_id": {"$nin": domain_ids}}


def identifier_filter(identifier: str) -> dict:
    """email / 10-digit Indian mobile / user_code → Mongo filter."""
    ident = identifier.strip().lower()
    if "@" in ident:
        return {"email": ident}
    mobile = normalize_mobile_in(ident)
    if is_valid_mobile_in(mobile):
        return {"mobile": mobile}
    return {"user_code": ident.upper()}


async def find_for_login(identifier: str, site_admin_id: PydanticObjectId | None) -> list[User]:
    """Accounts `identifier` can sign in to on this site (`site_admin_id` = the
    domain's admin, None = platform site): staff anywhere, clients only here."""
    site = await client_site_filter(site_admin_id)
    return await User.find(
        {"$and": [identifier_filter(identifier), {"$or": [{"role": {"$ne": CLIENT}}, site]}]}
    ).to_list()


async def find_by_identifier(identifier: str, site_admin_id: PydanticObjectId | None) -> User | None:
    """The one account for `identifier` on this site (see find_for_login)."""
    found = await find_for_login(identifier, site_admin_id)
    return found[0] if len(found) == 1 else None


async def _conflict(email: str, mobile: str, *, role: UserRole, admin_id: PydanticObjectId | None,
                    exclude_ids: list[PydanticObjectId] | None = None) -> User | None:
    """Live account a new / moved account with this email or mobile would clash
    with: any staff account, plus (for a client) clients on the same site; a
    new staff account clashes with every account."""
    same = [{"email": email.lower().strip()}]
    if mobile:
        same.append({"mobile": normalize_mobile_in(mobile)})
    q: list[dict] = [{"$or": same}, {"status": {"$ne": UserStatus.CLOSED.value}}]
    if role == UserRole.CLIENT:
        q.append({"$or": [{"role": {"$ne": CLIENT}}, await client_site_filter(admin_id)]})
    if exclude_ids:
        q.append({"_id": {"$nin": exclude_ids}})
    return await User.find_one({"$and": q})


async def find_taken(email: str, mobile: str, *, role: UserRole = UserRole.CLIENT,
                     admin_id: PydanticObjectId | None = None) -> User | None:
    """The live account already holding this email or mobile where a new
    `role` account under `admin_id` would be created."""
    return await _conflict(email, mobile, role=role, admin_id=admin_id)


async def email_or_mobile_taken(email: str, mobile: str, *, role: UserRole = UserRole.CLIENT,
                                admin_id: PydanticObjectId | None = None) -> str | None:
    """Returns the field name that conflicts, or None.

    CLOSED rows (soft-deleted by admin → /admin/users/{id} DELETE) are
    NOT counted as conflicts: re-registering with a previously deleted
    user's email should succeed.  The delete path renames their
    email/mobile to a sentinel so the unique index doesn't fight a new
    insert either — this is defence-in-depth on the API side.
    """
    existing = await _conflict(email, mobile, role=role, admin_id=admin_id)
    if existing is None:
        return None
    return "email" if existing.email == email.lower().strip() else "mobile"


async def ensure_site_free(users: list[User], new_admin_id: PydanticObjectId | None) -> None:
    """Before moving `users` (clients; others ignored) under `new_admin_id`:
    refuse if that admin's login site already has an account with one of
    their emails / mobiles — it would be two accounts for one login."""
    moving = [u for u in users if u.role == UserRole.CLIENT]
    ids = [u.id for u in moving if u.id is not None]
    for u in moving:
        clash = await _conflict(
            u.email, u.mobile, role=UserRole.CLIENT, admin_id=new_admin_id, exclude_ids=ids
        )
        if clash is not None:
            field = "email" if clash.email == u.email else "mobile number"
            raise ConflictError(
                f"{u.user_code}: the destination already has account {clash.user_code} "
                f"with the same {field}. Close or change one of them first.",
                details={"user_code": u.user_code, "clash": clash.user_code, "field": field},
            )


async def create_user(
    *,
    email: str,
    mobile: str,
    password: str,
    full_name: str,
    role: UserRole = UserRole.CLIENT,
    status: UserStatus = UserStatus.ACTIVE,
    parent_id: PydanticObjectId | None = None,
    kyc: KycInfo | None = None,
    permissions: UserPermissions | None = None,
    is_demo: bool = False,
    created_by: PydanticObjectId | None = None,
    assigned_admin_id: PydanticObjectId | None = None,
    assigned_broker_id: PydanticObjectId | None = None,
    broker_ancestry: list[PydanticObjectId] | None = None,
    signup_origin: str | None = None,
) -> User:
    email_l = email.lower().strip()
    mobile_n = normalize_mobile_in(mobile)
    conflict = await email_or_mobile_taken(email_l, mobile_n, role=role, admin_id=assigned_admin_id)
    if conflict:
        raise ConflictError(
            f"A user with this {conflict} already exists",
            details={"field": conflict},
        )

    user = User(
        user_code=await generate_user_code(role),
        email=email_l,
        mobile=mobile_n,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        role=role,
        status=status,
        parent_id=parent_id,
        kyc=kyc or KycInfo(),
        permissions=permissions or UserPermissions(),
        is_demo=is_demo,
        created_by=created_by,
        assigned_admin_id=assigned_admin_id,
        assigned_broker_id=assigned_broker_id,
        broker_ancestry=broker_ancestry or [],
        signup_origin=signup_origin,
    )
    await user.insert()

    # Create wallet (one per user) — sequential. An earlier asyncio.gather
    # version raced on Beanie's shared session on cold Mongo connections
    # and surfaced as a 500 from /auth/register, so the micro-optimisation
    # was reverted in favour of reliability.
    wallet = Wallet(user_id=user.id)  # type: ignore[arg-type]
    await wallet.insert()

    # Default segment access — all enabled (admin can prune later).
    await UserSegment.insert_many(
        [
            UserSegment(user_id=user.id, segment=s.value, enabled=True)  # type: ignore[arg-type]
            for s in ALL_SEGMENTS
        ]
    )

    # Admin's Dialixa CRM (if wired) gets the new client as a Lead — after the
    # response, so a slow CRM never delays sign-up.
    if role == UserRole.CLIENT and not is_demo and assigned_admin_id:
        fire_and_forget(dialixa_service.push_new_client(user), label="dialixa_lead")

    return user


async def get_user_or_404(user_id: str | PydanticObjectId) -> User:
    try:
        oid = PydanticObjectId(user_id)
    except Exception as e:
        raise ValidationFailedError("Invalid user id") from e
    user = await User.get(oid)
    if user is None:
        raise NotFoundError("User not found")
    return user


async def descendants_of(user_id: PydanticObjectId, *, max_depth: int = 6) -> list[User]:
    """BFS through hierarchy. max_depth caps cost; trees deeper than 6 are
    almost certainly a misconfiguration."""
    out: list[User] = []
    frontier: Iterable[PydanticObjectId] = [user_id]
    for _ in range(max_depth):
        next_frontier: list[PydanticObjectId] = []
        if not frontier:
            break
        children = await User.find(User.parent_id.in_(list(frontier))).to_list()  # type: ignore[attr-defined]
        if not children:
            break
        out.extend(children)
        next_frontier = [c.id for c in children]  # type: ignore[misc]
        frontier = next_frontier
    return out


async def kyc_enabled_for(user: User) -> bool:
    """KYC (Aadhaar / PAN upload + review) is OFF unless the super-admin
    ticked "KYC" (`admin_permissions.kyc`) on the owning sub-admin.
    SUPER_ADMIN: always. ADMIN: its own flag. BROKER / CLIENT: their
    assigned admin's flag (super-admin pool users: off)."""
    if user.role == UserRole.SUPER_ADMIN:
        return True
    owner = user
    if user.role != UserRole.ADMIN:
        owner = await User.get(user.assigned_admin_id) if user.assigned_admin_id else None
    return bool(
        owner is not None
        and owner.role == UserRole.ADMIN
        and owner.admin_permissions is not None
        and owner.admin_permissions.kyc
    )
