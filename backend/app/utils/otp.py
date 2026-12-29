"""Numeric OTP generation and Redis-backed verification.

OTPs are stored as `otp:{purpose}:{identifier} → {code}` with TTL.
Each verify increments an attempt counter; > MAX_ATTEMPTS invalidates the OTP.
"""

from __future__ import annotations

import secrets
from typing import Literal

from app.core.redis_client import get_redis

OtpPurpose = Literal["register", "login", "reset_password", "withdrawal"]
# 15 min, not 5: Gmail sometimes delivers our OTP mail 10-40 min late.
OTP_TTL_SEC = 900
OTP_LENGTH = 6
MAX_ATTEMPTS = 5


def generate_otp(length: int = OTP_LENGTH) -> str:
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def _key(purpose: OtpPurpose, identifier: str) -> str:
    return f"otp:{purpose}:{identifier}"


def _attempts_key(purpose: OtpPurpose, identifier: str) -> str:
    return f"otp:attempts:{purpose}:{identifier}"


async def issue_otp(purpose: OtpPurpose, identifier: str, *, ttl_sec: int = OTP_TTL_SEC) -> str:
    """Code for this purpose/identifier. "Resend" while the last code is
    alive sends the SAME code (TTL refreshed): with a fresh code each time,
    every late-arriving mail held a dead code and users looped on "Invalid
    OTP". The attempt counter is kept, so resends buy no extra guesses."""
    r = get_redis()
    live = await r.get(_key(purpose, identifier))
    if live:
        pipe = r.pipeline()
        pipe.expire(_key(purpose, identifier), ttl_sec)
        pipe.expire(_attempts_key(purpose, identifier), ttl_sec)
        await pipe.execute()
        return live if isinstance(live, str) else live.decode()
    code = generate_otp()
    pipe = r.pipeline()
    pipe.setex(_key(purpose, identifier), ttl_sec, code)
    pipe.delete(_attempts_key(purpose, identifier))
    await pipe.execute()
    return code


async def verify_otp(purpose: OtpPurpose, identifier: str, code: str) -> bool:
    r = get_redis()
    stored = await r.get(_key(purpose, identifier))
    if stored is None:
        return False

    attempts = int(await r.incr(_attempts_key(purpose, identifier)))
    await r.expire(_attempts_key(purpose, identifier), OTP_TTL_SEC)

    if attempts > MAX_ATTEMPTS:
        await r.delete(_key(purpose, identifier))
        return False

    if not secrets.compare_digest(stored, code):
        return False

    # Single-use — invalidate on success
    await r.delete(_key(purpose, identifier), _attempts_key(purpose, identifier))
    return True


async def invalidate_otp(purpose: OtpPurpose, identifier: str) -> None:
    r = get_redis()
    await r.delete(_key(purpose, identifier), _attempts_key(purpose, identifier))
