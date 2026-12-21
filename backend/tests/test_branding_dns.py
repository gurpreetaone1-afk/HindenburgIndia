"""The domain DNS check passes when ANY public resolver has the record, so
one resolver still caching an old NXDOMAIN can't fail Verify.

    cd backend && .venv/bin/python -m pytest -q tests/test_branding_dns.py
"""
import asyncio
from types import SimpleNamespace

import dns.asyncresolver
import dns.resolver

from app.services import branding_service


class FakeResolver:
    def __init__(self, configure=False):
        self.nameservers = []

    async def resolve(self, host, rtype):
        if self.nameservers[0] == "8.8.4.4" and host == "new.live":  # stale negative cache
            raise dns.resolver.NXDOMAIN
        if host.endswith("new.live"):
            return [SimpleNamespace(address="1.2.3.4")]
        raise dns.resolver.NXDOMAIN


def test_one_stale_resolver_does_not_fail_verify(monkeypatch):
    monkeypatch.setattr(dns.asyncresolver, "Resolver", FakeResolver)
    monkeypatch.setattr(branding_service.settings, "PLATFORM_PUBLIC_IP", "1.2.3.4")
    assert asyncio.run(branding_service.check_dns_a_record("new.live")) == (True, None)
    ok, err = asyncio.run(branding_service.check_dns_a_record("missing.live"))
    assert not ok
    assert "missing.live=ERR(NXDOMAIN)" in err
