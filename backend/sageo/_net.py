"""
Outbound HTTP for the crawl engine, limited to the public internet.

The engine fetches whatever URL a visitor types, plus every link, redirect and
sitemap entry it finds there. Without a guard, a page (or a redirect) pointing
at 127.0.0.1, 10.x, or the cloud metadata address 169.254.169.254 would make
this server request its own internal network and show the answer back.

The check happens inside the socket connect, not before the request: the
address that was validated is the one that gets dialled, for every hop of a
redirect chain, so a domain cannot pass the check and then re-resolve (DNS
rebinding) to a private address. Same rule as auditor.resolve_public: if ANY
address a host resolves to is non-public, it is refused.

`requests` below is a stand-in exposing get / head / post, so the engine's
call sites (and the tests that swap engine.requests for a fake web) are
unchanged.
"""
import ipaddress
import socket
import threading

import requests as _requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

# A response body larger than this is cut off; the engine only reads HTML,
# robots.txt, sitemaps and small API answers.
MAX_BODY_BYTES = 5 * 1024 * 1024


class BlockedAddress(OSError):
    """The host resolves to a private, loopback, link-local or reserved address."""


def _is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def public_address(host: str, port: int) -> str:
    """One validated IP for host, or BlockedAddress if any of its addresses isn't public."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise BlockedAddress(f"Couldn't resolve {host}") from exc
    ips = sorted({info[4][0] for info in infos}, key=lambda ip: ":" in ip)  # IPv4 first
    if not ips or not all(_is_public_ip(ip) for ip in ips):
        raise BlockedAddress(f"{host} points to a private or reserved network address")
    return ips[0]


class _PinnedMixin:
    """Dial the validated IP; TLS still verifies the certificate against the hostname."""

    def _new_conn(self):
        dns_host = self._dns_host
        self._dns_host = public_address(dns_host, self.port)
        try:
            return super()._new_conn()
        finally:
            self._dns_host = dns_host


class _HTTPConnection(_PinnedMixin, HTTPConnection):
    pass


class _HTTPSConnection(_PinnedMixin, HTTPSConnection):
    pass


class _HTTPPool(HTTPConnectionPool):
    ConnectionCls = _HTTPConnection


class _HTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _HTTPSConnection


class _PublicOnlyAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _HTTPPool, "https": _HTTPSPool}


def _new_session() -> _requests.Session:
    s = _requests.Session()
    # Ignore HTTP(S)_PROXY from the environment: a proxy would do the dialling
    # and the address check above would never run.
    s.trust_env = False
    adapter = _PublicOnlyAdapter()
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    s.max_redirects = 10
    return s


class _GuardedRequests:
    """get / head / post through a per-thread, public-only session with a body cap."""

    def __init__(self):
        self._local = threading.local()

    def _session(self) -> _requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = _new_session()
        return s

    def _send(self, method: str, url: str, **kwargs):
        kwargs["stream"] = True
        r = self._session().request(method, url, **kwargs)
        try:
            # Read at most MAX_BODY_BYTES; .text / .json() then work as usual.
            r._content = r.raw.read(MAX_BODY_BYTES, decode_content=True) or b""
        finally:
            r.close()
        return r

    def get(self, url, **kwargs):
        return self._send("GET", url, **kwargs)

    def head(self, url, **kwargs):
        return self._send("HEAD", url, **kwargs)

    def post(self, url, **kwargs):
        return self._send("POST", url, **kwargs)


requests = _GuardedRequests()
