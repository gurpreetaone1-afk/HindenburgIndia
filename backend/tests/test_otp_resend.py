"""Resend keeps the live OTP (late mails stay valid) without buying extra guesses."""
import fakeredis.aioredis
import pytest

from app.utils import otp


@pytest.fixture
def redis(monkeypatch):
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(otp, "get_redis", lambda: r)
    return r


async def test_resend_reuses_live_code_and_keeps_attempts(redis):
    first = await otp.issue_otp("register", "a@gmail.com")
    assert not await otp.verify_otp("register", "a@gmail.com", "x")  # 1 wrong guess
    # "Resend": the mail that arrives late (first code) must still work.
    assert await otp.issue_otp("register", "a@gmail.com") == first
    assert await redis.get("otp:attempts:register:a@gmail.com") == "1"  # not reset
    assert await otp.verify_otp("register", "a@gmail.com", first)
    # Used up: the next request mints a new code.
    assert await redis.get("otp:register:a@gmail.com") is None
    await otp.issue_otp("register", "a@gmail.com")
    assert await redis.get("otp:register:a@gmail.com") is not None


async def test_guess_cap_still_kills_the_code(redis):
    code = await otp.issue_otp("login", "b@gmail.com")
    for _ in range(otp.MAX_ATTEMPTS):
        await otp.verify_otp("login", "b@gmail.com", "000000" if code != "000000" else "111111")
    assert await otp.issue_otp("login", "b@gmail.com") == code  # still alive, cap not hit yet
    assert not await otp.verify_otp("login", "b@gmail.com", code)  # 6th try: over the cap
