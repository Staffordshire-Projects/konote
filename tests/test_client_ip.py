"""Client IP detection behind reverse proxies.

A visitor can put anything in X-Forwarded-For. Only the entries added by
our own proxies (on the right) can be trusted, so get_client_ip must not
return a value the visitor chose.
"""
from django.test import RequestFactory, SimpleTestCase, override_settings

from konote.utils import get_client_ip


class GetClientIpTest(SimpleTestCase):
    def _ip(self, xff=None, remote="10.0.0.2"):
        meta = {"REMOTE_ADDR": remote}
        if xff is not None:
            meta["HTTP_X_FORWARDED_FOR"] = xff
        return get_client_ip(RequestFactory().get("/", **meta))

    def test_no_header_uses_remote_addr(self):
        self.assertEqual(self._ip(remote="198.51.100.9"), "198.51.100.9")

    def test_single_proxy(self):
        self.assertEqual(self._ip("203.0.113.10"), "203.0.113.10")

    def test_internal_proxy_hops_are_skipped(self):
        self.assertEqual(self._ip("203.0.113.10, 10.0.0.5"), "203.0.113.10")

    def test_spoofed_left_entry_is_ignored(self):
        # Visitor sent "X-Forwarded-For: 1.2.3.4"; the proxy appended the real address.
        self.assertEqual(self._ip("1.2.3.4, 203.0.113.10"), "203.0.113.10")

    def test_garbage_entries_are_ignored(self):
        self.assertEqual(self._ip("not-an-ip, 203.0.113.10"), "203.0.113.10")
        self.assertEqual(self._ip("not-an-ip", remote="10.0.0.2"), "10.0.0.2")

    def test_all_internal_returns_nearest_entry(self):
        self.assertEqual(self._ip("192.168.1.50, 10.0.0.5"), "10.0.0.5")

    @override_settings(TRUSTED_PROXY_CIDRS=["198.51.100.0/24"])
    def test_extra_trusted_proxy_ranges(self):
        self.assertEqual(self._ip("203.0.113.10, 198.51.100.7"), "203.0.113.10")
