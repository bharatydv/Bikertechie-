"""Live website auditor.

Fetches a public website and reports only what it actually observes: the real
certificate, measured timings, the response headers that came back, and the
server-rendered HTML. Nothing here is estimated or invented — if a value could
not be measured, the report says so instead of guessing.

Because the endpoint fetches URLs supplied by anonymous visitors, every outbound
connection is pinned to an address that was checked to be publicly routable
(no loopback, private ranges, link-local / cloud metadata, etc.), and redirects
are followed manually so each hop is re-validated.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import certifi
import urllib3
from cryptography import x509
from cryptography.x509.oid import NameOID

try:  # package import (uvicorn backend.server:app) or flat (run from backend/)
    from . import aeo
except ImportError:
    import aeo

USER_AGENT = (
    "Mozilla/5.0 (compatible; BikerTechieAuditor/1.0; +https://bikertechie.com/audit)"
)
CONNECT_TIMEOUT = 6.0
READ_TIMEOUT = 12.0
MAX_HTML_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 5
ALLOWED_PORTS = {None, 80, 443}


class AuditError(Exception):
    """A problem worth showing to the visitor verbatim (bad input, unreachable site)."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# Statuses that mean "the site is up but won't serve an automated visitor".
BLOCK_STATUSES = {401, 403, 429, 503}


class SiteBlocked(AuditError):
    """The site answered, but refused to serve the page to our crawler."""

    def __init__(self, host: str, status: int, final_url: str):
        reason = "rate-limited" if status == 429 else "blocked"
        super().__init__(f"{host} {reason} our automated check (HTTP {status}), so its page couldn't be read.", 422)
        self.host = host
        self.status = status
        self.final_url = final_url


def _retry_after(value: Optional[str]) -> Optional[int]:
    """Seconds from a Retry-After header; HTTP-date form is ignored."""
    try:
        return int((value or "").strip())
    except ValueError:
        return None


def blocked_report(exc: SiteBlocked) -> Dict[str, object]:
    """A report shell for a site that refused us: only outside data sources fill it."""
    return {
        "blocked": True,
        "domain": _registrable(exc.host),
        "url": exc.final_url,
        "final_url": exc.final_url,
        "status_code": exc.status,
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "favicon": None,
        "cached": False,
        "checks": [],
        "categories": {},
        "overall_score": 0,
        "overall_grade": "F",
        "keywords": [],
        "technologies": [],
        "seo": {},
        "aeo": None,
        "summary": None,
    }


# --------------------------------------------------------------------------- #
# URL validation & SSRF protection
# --------------------------------------------------------------------------- #

_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$")


def normalize_url(raw: str) -> str:
    """Turn 'example.com', 'www.example.com/path' or a full URL into an absolute URL."""
    value = (raw or "").strip()
    if not value:
        raise AuditError("Enter a domain or URL to analyze.")
    if len(value) > 2048:
        raise AuditError("That URL is too long.")
    if "://" not in value:
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https"):
        raise AuditError("Only http:// and https:// websites can be analyzed.")
    if parsed.username or parsed.password:
        raise AuditError("URLs containing credentials are not accepted.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise AuditError("That doesn't look like a valid domain.")
    try:
        host = host.encode("idna").decode("ascii")  # internationalised domains -> punycode
    except UnicodeError:
        raise AuditError("That doesn't look like a valid domain.")
    try:
        port = parsed.port
    except ValueError:
        raise AuditError("That URL has an invalid port.")
    if port not in ALLOWED_PORTS:
        raise AuditError("Only standard web ports (80 and 443) can be analyzed.")

    try:
        ipaddress.ip_address(host)
        raise AuditError("Enter a domain name rather than an IP address.")
    except ValueError:
        pass
    if not _HOST_RE.match(host):
        raise AuditError("That doesn't look like a valid public domain.")

    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    netloc = host if port is None else f"{host}:{port}"
    return f"{parsed.scheme}://{netloc}{path}{query}"


def _is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def resolve_public(host: str) -> str:
    """Resolve host and return one IP, refusing if ANY address is non-public."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise AuditError(f"Couldn't find {host} — check the spelling of the domain.", 422)
    ips = sorted({info[4][0] for info in infos}, key=lambda ip: ":" in ip)  # IPv4 first
    if not ips:
        raise AuditError(f"Couldn't find {host} — it has no DNS records.", 422)
    if not all(_is_public_ip(ip) for ip in ips):
        raise AuditError("That domain points to a private or reserved network address.")
    return ips[0]


# --------------------------------------------------------------------------- #
# Low-level HTTP with pinned, validated addresses
# --------------------------------------------------------------------------- #

class FetchResult:
    def __init__(self):
        self.url = ""
        self.status = 0
        self.headers: Dict[str, str] = {}
        self.body = b""
        self.truncated = False
        self.ttfb = 0.0
        self.total = 0.0
        self.redirects: List[Dict[str, object]] = []


def _request_once(url: str, method: str, timeout: Tuple[float, float], max_bytes: int):
    parsed = urlparse(url)
    host = parsed.hostname
    ip = resolve_public(host)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    t = urllib3.Timeout(connect=timeout[0], read=timeout[1])
    if parsed.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(
            ip, port=port, timeout=t, maxsize=1, retries=False,
            cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(),
            server_hostname=host, assert_hostname=host,
        )
    else:
        pool = urllib3.HTTPConnectionPool(ip, port=port, timeout=t, maxsize=1, retries=False)

    host_header = host if parsed.port in (None, 80, 443) else f"{host}:{parsed.port}"
    headers = {
        "Host": host_header,
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en-US,en;q=0.8",
    }
    start = time.perf_counter()
    try:
        resp = pool.urlopen(
            method, path, headers=headers, redirect=False, retries=False,
            preload_content=False, decode_content=True,
        )
    except urllib3.exceptions.SSLError as exc:
        pool.close()
        raise AuditError(f"Secure connection to {host} failed: {_short_ssl_reason(exc)}", 422)
    except (urllib3.exceptions.ConnectTimeoutError, urllib3.exceptions.ReadTimeoutError):
        pool.close()
        raise AuditError(f"{host} took too long to respond.", 422)
    except urllib3.exceptions.HTTPError:
        pool.close()
        raise AuditError(f"Couldn't connect to {host}.", 422)
    ttfb = time.perf_counter() - start

    chunks, size, truncated = [], 0, False
    deadline = start + timeout[0] + timeout[1] + 8
    try:
        for chunk in resp.stream(64 * 1024, decode_content=True):
            chunks.append(chunk)
            size += len(chunk)
            if size >= max_bytes or time.perf_counter() > deadline:
                truncated = True
                break
    except (urllib3.exceptions.HTTPError, OSError):
        truncated = True
    finally:
        resp.release_conn()
        pool.close()
    total = time.perf_counter() - start

    hdrs = {k.lower(): v for k, v in resp.headers.items()}
    return resp.status, hdrs, b"".join(chunks)[:max_bytes], truncated, ttfb, total


def fetch(url: str, method: str = "GET", max_bytes: int = MAX_HTML_BYTES,
          timeout: Tuple[float, float] = (CONNECT_TIMEOUT, READ_TIMEOUT)) -> FetchResult:
    result = FetchResult()
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        status, headers, body, truncated, ttfb, total = _request_once(current, method, timeout, max_bytes)
        result.ttfb += ttfb
        result.total += total
        location = headers.get("location")
        if status in (301, 302, 303, 307, 308) and location:
            nxt = urljoin(current, location)
            nxt_parsed = urlparse(nxt)
            if nxt_parsed.scheme not in ("http", "https"):
                raise AuditError("The site redirected to an unsupported address.", 422)
            try:
                nxt_port = nxt_parsed.port
            except ValueError:
                nxt_port = -1
            if nxt_port not in ALLOWED_PORTS:
                raise AuditError("The site redirected to a non-standard port.", 422)
            result.redirects.append({"from": current, "to": nxt, "status": status})
            current = nxt
            continue
        result.url = current
        result.status = status
        result.headers = headers
        result.body = body
        result.truncated = truncated
        return result
    raise AuditError("The site redirects too many times.", 422)


def _short_ssl_reason(exc: Exception) -> str:
    text = str(exc)
    for needle, msg in (
        ("CERTIFICATE_VERIFY_FAILED", "the certificate could not be verified"),
        ("certificate has expired", "the certificate has expired"),
        ("Hostname mismatch", "the certificate does not match this domain"),
        ("doesn't match", "the certificate does not match this domain"),
        ("self-signed", "the certificate is self-signed"),
        ("WRONG_VERSION_NUMBER", "the server does not speak HTTPS on this port"),
    ):
        if needle.lower() in text.lower():
            return msg
    return "TLS handshake error"


# --------------------------------------------------------------------------- #
# TLS certificate inspection
# --------------------------------------------------------------------------- #

def _name_attr(name: x509.Name, oid) -> Optional[str]:
    vals = name.get_attributes_for_oid(oid)
    return vals[0].value if vals else None


def inspect_tls(host: str) -> Dict[str, object]:
    """Read the real certificate. Verification and data collection are separate so an
    invalid certificate is still described (issuer, expiry) rather than just 'failed'."""
    info: Dict[str, object] = {"available": False}
    try:
        ip = resolve_public(host)
    except AuditError as exc:
        info["error"] = exc.message
        return info

    verified, verify_error = False, None
    try:
        ctx = ssl.create_default_context(cafile=certifi.where())
        with socket.create_connection((ip, 443), timeout=CONNECT_TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                verified = True
                info["protocol"] = tls.version()
                cipher = tls.cipher()
                info["cipher"] = cipher[0] if cipher else None
    except ssl.SSLCertVerificationError as exc:
        verify_error = exc.verify_message or _short_ssl_reason(exc)
    except (ssl.SSLError, OSError) as exc:
        verify_error = _short_ssl_reason(exc) if isinstance(exc, ssl.SSLError) else "port 443 unreachable"

    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((ip, 443), timeout=CONNECT_TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                der = tls.getpeercert(binary_form=True)
                info.setdefault("protocol", tls.version())
        cert = x509.load_der_x509_certificate(der)
        not_after = cert.not_valid_after_utc
        not_before = cert.not_valid_before_utc
        days_left = (not_after - datetime.now(timezone.utc)).days
        try:
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
            names = san.value.get_values_for_type(x509.DNSName)
        except x509.ExtensionNotFound:
            names = []
        info.update({
            "available": True,
            "issuer": _name_attr(cert.issuer, NameOID.ORGANIZATION_NAME)
            or _name_attr(cert.issuer, NameOID.COMMON_NAME),
            "subject": _name_attr(cert.subject, NameOID.COMMON_NAME),
            "valid_from": not_before.date().isoformat(),
            "valid_to": not_after.date().isoformat(),
            "days_left": days_left,
            "san_count": len(names),
        })
    except (ssl.SSLError, OSError, ValueError):
        if "error" not in info:
            info["error"] = verify_error or "Couldn't read the certificate."

    info["verified"] = verified
    if verify_error:
        info["verify_error"] = verify_error
    return info


# --------------------------------------------------------------------------- #
# HTML parsing
# --------------------------------------------------------------------------- #

_SKIP_TEXT_TAGS = {"script", "style", "noscript", "template", "svg", "iframe", "canvas", "select"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang: Optional[str] = None
        self.title_parts: List[str] = []
        self.meta: Dict[str, str] = {}
        self.links_rel: List[Dict[str, str]] = []
        self.headings: List[Dict[str, object]] = []
        self.images: List[Dict[str, object]] = []
        self.anchors: List[Dict[str, object]] = []
        self.scripts: List[Dict[str, object]] = []
        self.stylesheets_in_head = 0
        self.inline_scripts = 0
        self.jsonld: List[str] = []
        self.text_chunks: List[str] = []
        self.iframes = 0
        self._stack: List[str] = []
        self._in_head = False
        self._in_title = False
        self._heading: Optional[Dict[str, object]] = None
        self._script_buf: Optional[List[str]] = None
        self._anchor: Optional[Dict[str, object]] = None
        self._skip_depth = 0
        self._title_done = False
        # Block sequence (headings + paragraphs, in document order) for answer-engine checks.
        self.blocks: List[Tuple[str, int, str]] = []
        self._para: Optional[List[str]] = None
        self.lists = 0
        self.list_items = 0
        self.tables = 0
        self.time_tags = 0
        self.details_tags = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html" and a.get("lang"):
            self.lang = a["lang"]
        elif tag == "head":
            self._in_head = True
        elif tag == "body":
            self._in_head = False
        elif tag == "title" and not self._title_done and "svg" not in self._stack:
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or a.get("http-equiv") or "").lower()
            if key and key not in self.meta:
                self.meta[key] = a.get("content", "").strip()
            if a.get("charset"):
                self.meta.setdefault("charset", a["charset"])
        elif tag == "link":
            self.links_rel.append({"rel": a.get("rel", "").lower(), "href": a.get("href", "")})
            if "stylesheet" in a.get("rel", "").lower() and self._in_head:
                self.stylesheets_in_head += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = {"level": int(tag[1]), "parts": []}
        elif tag == "img":
            self.images.append({
                "src": a.get("src") or a.get("data-src") or "",
                "has_alt": "alt" in a,
                "alt": a.get("alt", ""),
                "lazy": a.get("loading", "").lower() == "lazy" or "data-src" in a,
            })
        elif tag == "a":
            self._anchor = {"href": a.get("href", ""), "rel": a.get("rel", "").lower(), "parts": []}
        elif tag == "script":
            src = a.get("src")
            stype = a.get("type", "").lower()
            if src:
                self.scripts.append({
                    "src": src,
                    "in_head": self._in_head,
                    "async": "async" in a,
                    "defer": "defer" in a,
                    "module": stype == "module",
                })
            elif stype == "application/ld+json":
                self._script_buf = []
            else:
                self.inline_scripts += 1
        elif tag == "iframe":
            self.iframes += 1
        elif tag == "p" and self._skip_depth == 0:
            self._para = []
        elif tag in ("ul", "ol"):
            self.lists += 1
        elif tag == "li":
            self.list_items += 1
        elif tag == "table":
            self.tables += 1
        elif tag == "time":
            self.time_tags += 1
        elif tag == "details":
            self.details_tags += 1

        if tag in _SKIP_TEXT_TAGS:
            self._skip_depth += 1
        if tag not in _VOID:
            self._stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "head":
            self._in_head = False
        elif tag == "title" and self._in_title:
            self._in_title = False
            self._title_done = True
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._heading:
            text = " ".join("".join(self._heading["parts"]).split())
            if text:
                self.headings.append({"level": self._heading["level"], "text": text[:160]})
                self.blocks.append(("h", self._heading["level"], text[:300]))
            self._heading = None
        elif tag == "p" and self._para is not None:
            text = " ".join("".join(self._para).split())
            if text:
                self.blocks.append(("p", 0, text[:2000]))
            self._para = None
        elif tag == "a" and self._anchor is not None:
            self._anchor["text"] = " ".join("".join(self._anchor.pop("parts")).split())[:120]
            self.anchors.append(self._anchor)
            self._anchor = None
        elif tag == "script" and self._script_buf is not None:
            self.jsonld.append("".join(self._script_buf))
            self._script_buf = None

        if tag in _SKIP_TEXT_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag in self._stack:
            while self._stack:
                if self._stack.pop() == tag:
                    break

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        if self._script_buf is not None:
            self._script_buf.append(data)
            return
        if self._heading is not None:
            self._heading["parts"].append(data)
        if self._anchor is not None:
            self._anchor["parts"].append(data)
        if self._para is not None and self._skip_depth == 0:
            self._para.append(data)
        if self._skip_depth == 0 and not self._in_head and not self._in_title and data.strip():
            self.text_chunks.append(data)

    @property
    def title(self) -> str:
        return " ".join("".join(self.title_parts).split())


def _decode(body: bytes, content_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    encodings = [m.group(1)] if m else []
    head = body[:4096].decode("ascii", errors="ignore")
    m2 = re.search(r'<meta[^>]+charset=["\']?([\w-]+)', head, re.I)
    if m2:
        encodings.append(m2.group(1))
    encodings += ["utf-8", "latin-1"]
    for enc in encodings:
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# Keywords
# --------------------------------------------------------------------------- #

STOPWORDS = set("""
a about above after again against all also am an and any are aren't as at be because been before being
below between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down
during each few for from further get got had hadn't has hasn't have haven't having he her here hers
herself him himself his how i if in into is isn't it it's its itself just let's me more most mustn't my
myself no nor not now of off on once only or other ought our ours ourselves out over own same shan't she
should shouldn't so some such than that that's the their theirs them themselves then there there's these
they they're this those through to too under until up us very was wasn't we we're were weren't what
what's when where which while who whom why will with won't would wouldn't you you're your yours yourself
yourselves via per etc one two new use used using get may might must shall within without across among
upon onto via yes many much every also back well way like just make made see read view click here
learn more home page menu skip content close open next previous copyright reserved rights privacy
policy terms cookies cookie accept login log sign signup sign-in contact us
""".split())

_WORD_RE = re.compile(r"[^\W\d_][\w'’-]*[^\W_]|[^\W\d_]", re.UNICODE)


def _tokens(text: str) -> List[str]:
    return [w.lower().replace("’", "'").strip("'-") for w in _WORD_RE.findall(text)]


def extract_keywords(chunks: List[str], title: str, description: str, h1s: List[str],
                     url_path: str, limit: int = 40) -> Tuple[int, List[Dict[str, object]]]:
    unigrams: Counter = Counter()
    bigrams: Counter = Counter()
    total_words = 0
    for chunk in chunks:
        toks = _tokens(chunk)
        total_words += len(toks)
        prev = None
        for tok in toks:
            if tok in STOPWORDS or len(tok) < 3 or tok.isdigit():
                prev = None
                continue
            unigrams[tok] += 1
            if prev:
                bigrams[f"{prev} {tok}"] += 1
            prev = tok

    title_l, desc_l = title.lower(), description.lower()
    h1_l = " ".join(h1s).lower()
    path_l = url_path.lower().replace("-", " ").replace("_", " ")

    candidates = [(k, c) for k, c in bigrams.items() if c >= 2] + list(unigrams.items())
    candidates.sort(key=lambda kc: (-kc[1] * (1.6 if " " in kc[0] else 1), kc[0]))

    out = []
    for kw, count in candidates[:limit]:
        out.append({
            "keyword": kw,
            "count": count,
            "density": round(count / total_words * 100, 2) if total_words else 0,
            "in_title": kw in title_l,
            "in_description": kw in desc_l,
            "in_h1": kw in h1_l,
            "in_url": kw in path_l,
        })
    out.sort(key=lambda r: -r["count"])
    return total_words, out


# --------------------------------------------------------------------------- #
# Technology fingerprints (headers + HTML)
# --------------------------------------------------------------------------- #

# (name, category, where, pattern)
_TECH_SIGNATURES = [
    ("Cloudflare", "CDN", "header", r"^cf-ray$|^server: cloudflare"),
    ("Amazon CloudFront", "CDN", "header", r"^x-amz-cf-id$"),
    ("Fastly", "CDN", "header", r"^x-served-by: cache-|^x-fastly"),
    ("Akamai", "CDN", "header", r"^x-akamai|akamai"),
    ("Vercel", "Hosting", "header", r"^x-vercel-id$|^server: vercel"),
    ("Netlify", "Hosting", "header", r"^x-nf-request-id$|^server: netlify"),
    ("Microsoft Azure", "Hosting", "header", r"^x-azure-ref$|^x-ms-request-id$"),
    ("Google Cloud", "Hosting", "header", r"^server: google frontend|^via: .*google|^x-cloud-trace-context$"),
    ("GitHub", "Hosting", "header", r"^server: github\.com"),
    ("nginx", "Web server", "header", r"^server: nginx"),
    ("Apache", "Web server", "header", r"^server: apache"),
    ("LiteSpeed", "Web server", "header", r"^server: litespeed"),
    ("Microsoft IIS", "Web server", "header", r"^server: microsoft-iis"),
    ("PHP", "Language", "header", r"^x-powered-by: php"),
    ("ASP.NET", "Framework", "header", r"^x-powered-by: asp\.net|^x-aspnet-version"),
    ("Express", "Framework", "header", r"^x-powered-by: express"),
    ("WordPress", "CMS", "html", r"/wp-content/|/wp-includes/"),
    ("Shopify", "E-commerce", "html", r"cdn\.shopify\.com|Shopify\.theme"),
    ("WooCommerce", "E-commerce", "html", r"/plugins/woocommerce/|woocommerce-(?:layout|general|smallscreen)"),
    ("Wix", "Site builder", "html", r"static\.wixstatic\.com|wix-bolt"),
    ("Squarespace", "Site builder", "html", r"static1\.squarespace\.com|squarespace-cdn"),
    ("Webflow", "Site builder", "html", r"assets\.website-files\.com|data-wf-site"),
    ("Framer", "Site builder", "html", r"framerusercontent\.com|framer\.com/m/"),
    ("Drupal", "CMS", "html", r"/sites/default/files/|Drupal\.settings"),
    ("Joomla", "CMS", "html", r"/media/jui/|/components/com_"),
    ("Ghost", "CMS", "html", r"ghost-(?:url|api)|/ghost/api/"),
    ("HubSpot CMS", "CMS", "html", r"hs-sites\.com|hubspot\.net/hub/"),
    ("Next.js", "Framework", "html", r"__NEXT_DATA__|/_next/static/"),
    ("Nuxt", "Framework", "html", r"__NUXT__|/_nuxt/"),
    ("Gatsby", "Framework", "html", r"___gatsby"),
    ("SvelteKit", "Framework", "html", r"__sveltekit|/_app/immutable/"),
    ("Angular", "Framework", "html", r"ng-version=|ng-app"),
    ("Vue.js", "Framework", "html", r"data-v-[0-9a-f]{6,}|vue(?:\.min)?\.js"),
    ("React", "Framework", "html", r"data-reactroot|react(?:-dom)?(?:\.production)?\.min\.js|/static/js/main\.[0-9a-f]+\.js"),
    ("Astro", "Framework", "html", r"astro-island|/_astro/"),
    ("jQuery", "JavaScript library", "html", r"jquery(?:\.min)?\.js|jquery-\d"),
    ("Bootstrap", "UI framework", "html", r"bootstrap(?:\.min)?\.(?:css|js)"),
    ("Tailwind CSS", "UI framework", "html", r"tailwind(?:\.min)?\.css|cdn\.tailwindcss\.com"),
    ("Google Analytics", "Analytics", "html", r"googletagmanager\.com/gtag/js|google-analytics\.com/(?:analytics|ga)\.js"),
    ("Google Tag Manager", "Tag manager", "html", r"googletagmanager\.com/gtm\.js|GTM-[A-Z0-9]{4,}"),
    ("Meta Pixel", "Advertising", "html", r"connect\.facebook\.net/[^\"']*/fbevents\.js"),
    ("LinkedIn Insight", "Advertising", "html", r"snap\.licdn\.com"),
    ("Google Ads", "Advertising", "html", r"googleadservices\.com|AW-\d{6,}"),
    ("Hotjar", "Analytics", "html", r"static\.hotjar\.com"),
    ("Microsoft Clarity", "Analytics", "html", r"clarity\.ms/tag"),
    ("Plausible", "Analytics", "html", r"plausible\.io/js"),
    ("Segment", "Analytics", "html", r"cdn\.segment\.com"),
    ("HubSpot", "Marketing automation", "html", r"js\.hs-scripts\.com|js\.hsforms\.net"),
    ("Mailchimp", "Marketing automation", "html", r"chimpstatic\.com|list-manage\.com"),
    ("Intercom", "Live chat", "html", r"widget\.intercom\.io|intercomcdn"),
    ("Drift", "Live chat", "html", r"js\.driftt\.com"),
    ("Zendesk", "Live chat", "html", r"static\.zdassets\.com"),
    ("Tawk.to", "Live chat", "html", r"embed\.tawk\.to"),
    ("Stripe", "Payments", "html", r"js\.stripe\.com"),
    ("PayPal", "Payments", "html", r"paypal\.com/sdk/js|paypalobjects\.com"),
    ("Google reCAPTCHA", "Security", "html", r"google\.com/recaptcha|recaptcha/api\.js"),
    ("Cloudflare Turnstile", "Security", "html", r"challenges\.cloudflare\.com/turnstile"),
    ("Google Fonts", "Fonts", "html", r"fonts\.googleapis\.com|fonts\.gstatic\.com"),
    ("Adobe Fonts", "Fonts", "html", r"use\.typekit\.net"),
    ("Font Awesome", "Fonts", "html", r"font-?awesome|kit\.fontawesome\.com"),
    ("Cookiebot", "Consent", "html", r"consent\.cookiebot\.com"),
    ("OneTrust", "Consent", "html", r"cdn\.cookielaw\.org|onetrust"),
    ("YouTube embed", "Media", "html", r"youtube\.com/embed/|youtube-nocookie\.com"),
    ("Vimeo embed", "Media", "html", r"player\.vimeo\.com"),
]


def detect_technologies(headers: Dict[str, str], html: str, generator: str) -> List[Dict[str, str]]:
    header_lines = [f"{k}: {v}".lower() for k, v in headers.items()] + list(headers.keys())
    found: Dict[str, Dict[str, str]] = {}
    for name, category, where, pattern in _TECH_SIGNATURES:
        rx = re.compile(pattern, re.I)
        hit = any(rx.search(line) for line in header_lines) if where == "header" else bool(rx.search(html))
        if hit and name not in found:
            found[name] = {"name": name, "category": category, "evidence": "Response headers" if where == "header" else "Page source"}
    if generator:
        gen_name = generator.split(" ")[0].strip()
        if gen_name and not any(gen_name.lower() in n.lower() for n in found):
            found[generator] = {"name": generator[:60], "category": "Generator", "evidence": "meta generator tag"}
    server = headers.get("server", "")
    if server and not any(t["category"] in ("Web server", "CDN", "Hosting") for t in found.values()):
        found[server] = {"name": server[:60], "category": "Web server", "evidence": "Server header"}
    return sorted(found.values(), key=lambda t: (t["category"], t["name"]))


# --------------------------------------------------------------------------- #
# Checks & scoring
# --------------------------------------------------------------------------- #

PASS, WARN, FAIL, INFO = "pass", "warning", "fail", "info"
_STATUS_VALUE = {PASS: 1.0, WARN: 0.5, FAIL: 0.0}


def _check(cid, category, name, status, message, weight=1.0, value=None):
    return {"id": cid, "category": category, "name": name, "status": status,
            "message": message, "weight": weight, "value": value}


def _grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 55:
        return "D"
    return "F"


CATEGORIES = ("seo", "aeo", "geo", "aio", "local", "security", "performance")


def score_checks(checks: List[Dict[str, object]]):
    """Weighted pass/warn/fail score per category, and the overall average."""
    categories = {}
    for cat in CATEGORIES:
        scored = [c for c in checks if c["category"] == cat and c["status"] in _STATUS_VALUE and c["weight"] > 0]
        weight = sum(c["weight"] for c in scored)
        if not weight:
            continue
        score = round(sum(_STATUS_VALUE[c["status"]] * c["weight"] for c in scored) / weight * 100)
        categories[cat] = {
            "score": score,
            "grade": _grade(score),
            "passed": sum(1 for c in scored if c["status"] == PASS),
            "warnings": sum(1 for c in scored if c["status"] == WARN),
            "failed": sum(1 for c in scored if c["status"] == FAIL),
        }
    overall = round(sum(c["score"] for c in categories.values()) / len(categories)) if categories else 0
    return categories, overall


def rescore(report: Dict[str, object], extra_checks: List[Dict[str, object]]) -> Dict[str, object]:
    """Return a copy of a report with extra (data-driven) checks folded into the scores."""
    checks = [c for c in report["checks"] if not c.get("data_driven")] + extra_checks
    categories, overall = score_checks(checks)
    return {**report, "checks": checks, "categories": categories,
            "overall_score": overall, "overall_grade": _grade(overall)}


def _registrable(host: str) -> str:
    host = host.lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _same_site(host: str, base: str) -> bool:
    host = _registrable(host)
    return host == base or host.endswith("." + base) or base.endswith("." + host)


def _probe(url: str) -> Optional[FetchResult]:
    try:
        return fetch(url, max_bytes=256 * 1024, timeout=(4.0, 6.0))
    except AuditError:
        return None


def audit_site(raw_url: str) -> Dict[str, object]:
    url = normalize_url(raw_url)
    parsed = urlparse(url)
    host = parsed.hostname
    started = datetime.now(timezone.utc)

    cold_start = False
    try:
        page = fetch(url)
    except AuditError as exc:
        # Scale-to-zero hosting (Cloud Run, Container Apps, free tiers) can take >12 s to
        # wake up. One retry with a longer wait tells a cold start apart from a dead site.
        if "took too long" not in exc.message:
            raise
        cold_start = True
        page = fetch(url, timeout=(CONNECT_TIMEOUT, 30.0))
    if page.status in (429, 503):
        # Honour a short Retry-After once; longer waits are reported as a block.
        wait = _retry_after(page.headers.get("retry-after"))
        if wait is not None and wait <= 5:
            time.sleep(max(wait, 1))
            page = fetch(url)
    final = urlparse(page.url)
    final_host = final.hostname or host
    base_domain = _registrable(final_host)
    origin = f"{final.scheme}://{final.netloc}"

    ctype = page.headers.get("content-type", "")
    if page.status in BLOCK_STATUSES:
        raise SiteBlocked(final_host, page.status, page.url)
    if page.status >= 400:
        raise AuditError(f"{final_host} responded with HTTP {page.status}, so there's no page to analyze.", 422)
    if "html" not in ctype.lower() and not page.body.lstrip()[:200].lower().startswith((b"<!doctype", b"<html")):
        raise AuditError(f"{page.url} didn't return a web page (content type: {ctype or 'unknown'}).", 422)

    html = _decode(page.body, ctype)
    parser = PageParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # malformed markup: keep whatever was parsed
        pass

    # Secondary probes in parallel: TLS, robots, sitemap, http->https.
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_tls = pool.submit(inspect_tls, final_host) if final.scheme == "https" else None
        f_robots = pool.submit(_probe, f"{origin}/robots.txt")
        f_http = pool.submit(_probe, f"http://{final_host}/")
        f_sitemap = pool.submit(_probe, f"{origin}/sitemap.xml")
        f_llms = pool.submit(_probe, f"{origin}/llms.txt")
        tls = f_tls.result() if f_tls else {"available": False, "verified": False}
        robots = f_robots.result()
        http_probe = f_http.result()
        sitemap = f_sitemap.result()
        llms = f_llms.result()

    robots_ok = bool(robots and robots.status == 200 and b"<html" not in robots.body[:500].lower())
    robots_text = _decode(robots.body, "") if robots_ok else ""
    sitemap_urls = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots_text)
    sitemap_ok = bool(sitemap and sitemap.status == 200 and b"<urlset" in sitemap.body[:4096].lower()
                      or sitemap and sitemap.status == 200 and b"<sitemapindex" in sitemap.body[:4096].lower())
    sitemap_found = sitemap_ok or bool(sitemap_urls)

    meta = parser.meta
    title = parser.title
    description = meta.get("description", "")
    h1s = [h["text"] for h in parser.headings if h["level"] == 1]
    canonical = next((l["href"] for l in parser.links_rel if "canonical" in l["rel"].split()), "")
    favicon = next((l["href"] for l in parser.links_rel if "icon" in l["rel"].split()), "/favicon.ico")
    robots_meta = (meta.get("robots", "") + " " + page.headers.get("x-robots-tag", "")).lower()
    og = {k: v for k, v in meta.items() if k.startswith("og:")}
    tw = {k: v for k, v in meta.items() if k.startswith("twitter:")}

    word_count, keywords = extract_keywords(parser.text_chunks, title, description, h1s, final.path)

    jsonld_nodes: List[dict] = []
    for blob in parser.jsonld:
        try:
            jsonld_nodes += aeo.walk_jsonld(json.loads(blob))
        except ValueError:
            continue
    jsonld_types = sorted({t for n in jsonld_nodes for t in aeo._types(n)})

    # Links
    internal, external, nofollow = set(), Counter(), 0
    external_urls = set()
    for a in parser.anchors:
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        absu = urljoin(page.url, href)
        p = urlparse(absu)
        if p.scheme not in ("http", "https") or not p.hostname:
            continue
        if "nofollow" in (a.get("rel") or ""):
            nofollow += 1
        if _same_site(p.hostname, base_domain):
            internal.add(absu.split("#")[0])
        else:
            external[_registrable(p.hostname)] += 1
            external_urls.add(absu)

    # Images
    imgs = parser.images
    missing_alt = [i for i in imgs if not i["has_alt"]]
    lazy_imgs = sum(1 for i in imgs if i["lazy"])
    modern_imgs = sum(1 for i in imgs if re.search(r"\.(webp|avif)(\?|$)", i["src"], re.I))
    legacy_imgs = sum(1 for i in imgs if re.search(r"\.(jpe?g|png|gif|bmp)(\?|$)", i["src"], re.I))

    # Mixed content
    mixed_active, mixed_passive = 0, 0
    if final.scheme == "https":
        mixed_active = sum(1 for s in parser.scripts if s["src"].startswith("http://"))
        mixed_active += sum(1 for l in parser.links_rel if "stylesheet" in l["rel"] and l["href"].startswith("http://"))
        mixed_passive = sum(1 for i in imgs if i["src"].startswith("http://"))

    blocking_scripts = [s for s in parser.scripts if s["in_head"] and not (s["async"] or s["defer"] or s["module"])]
    resource_count = len(parser.scripts) + len([l for l in parser.links_rel if "stylesheet" in l["rel"]]) + len(imgs)
    hdr = page.headers
    encoding = hdr.get("content-encoding", "").lower()
    html_kb = round(len(page.body) / 1024, 1)

    checks: List[Dict[str, object]] = []
    add = checks.append

    # ---- SEO ----
    tl = len(title)
    if not title:
        add(_check("title", "seo", "Title tag", FAIL, "No <title> tag found. Search engines show the title as the headline of your result.", 2))
    elif 10 <= tl <= 60:
        add(_check("title", "seo", "Title tag", PASS, f"{tl} characters — a good length for search results.", 2, title))
    else:
        add(_check("title", "seo", "Title tag", WARN, f"{tl} characters. Aim for 10–60 so it isn't truncated or too thin.", 2, title))

    dl = len(description)
    if not description:
        add(_check("meta_description", "seo", "Meta description", FAIL, "Missing. Without it, Google picks a snippet from the page for you.", 1.5))
    elif 50 <= dl <= 160:
        add(_check("meta_description", "seo", "Meta description", PASS, f"{dl} characters — within the recommended 50–160.", 1.5, description))
    else:
        add(_check("meta_description", "seo", "Meta description", WARN, f"{dl} characters. Aim for 50–160.", 1.5, description))

    if len(h1s) == 1:
        add(_check("h1", "seo", "H1 heading", PASS, "Exactly one H1 on the page.", 1.5, h1s[0]))
    elif not h1s:
        add(_check("h1", "seo", "H1 heading", FAIL, "No H1 found in the server-rendered HTML.", 1.5))
    else:
        add(_check("h1", "seo", "H1 heading", WARN, f"{len(h1s)} H1 headings. One clear H1 is the usual best practice.", 1.5, h1s[0]))

    if "noindex" in robots_meta:
        add(_check("indexable", "seo", "Indexable by search engines", FAIL, "This page has a noindex directive and will be excluded from search results.", 2))
    else:
        add(_check("indexable", "seo", "Indexable by search engines", PASS, "No noindex directive in meta robots or X-Robots-Tag.", 2))

    add(_check("canonical", "seo", "Canonical URL", PASS if canonical else WARN,
               f"Points to {canonical}" if canonical else "No canonical link. It helps avoid duplicate-content issues.", 1, canonical or None))
    add(_check("viewport", "seo", "Mobile viewport", PASS if meta.get("viewport") else FAIL,
               "Viewport meta tag is set for mobile devices." if meta.get("viewport") else "No viewport meta tag — the page may not render properly on phones.", 1.5))
    add(_check("lang", "seo", "Language attribute", PASS if parser.lang else WARN,
               f'<html lang="{parser.lang}"> is declared.' if parser.lang else "No lang attribute on <html>.", 0.5))

    if og.get("og:title") and og.get("og:image"):
        add(_check("opengraph", "seo", "Social preview (OpenGraph)", PASS, "og:title and og:image are set, so shared links get a rich preview.", 1))
    elif og:
        missing = [k for k in ("og:title", "og:description", "og:image") if k not in og]
        add(_check("opengraph", "seo", "Social preview (OpenGraph)", WARN, f"Partially set — missing {', '.join(missing)}.", 1))
    else:
        add(_check("opengraph", "seo", "Social preview (OpenGraph)", WARN, "No OpenGraph tags; shared links will have a plain preview.", 1))

    add(_check("structured_data", "seo", "Structured data", PASS if jsonld_types else WARN,
               f"JSON-LD found: {', '.join(jsonld_types[:6])}." if jsonld_types else "No JSON-LD structured data; rich results are less likely.", 1))
    add(_check("robots_txt", "seo", "robots.txt", PASS if robots_ok else WARN,
               "robots.txt is present." if robots_ok else "No robots.txt found at the site root.", 0.5))
    add(_check("sitemap", "seo", "XML sitemap", PASS if sitemap_found else WARN,
               (f"Declared in robots.txt ({sitemap_urls[0]})." if sitemap_urls else "Found at /sitemap.xml.") if sitemap_found
               else "No sitemap at /sitemap.xml or in robots.txt.", 1))

    if not imgs:
        add(_check("img_alt", "seo", "Image alt text", PASS, "No images in the server-rendered HTML.", 1))
    elif not missing_alt:
        add(_check("img_alt", "seo", "Image alt text", PASS, f"All {len(imgs)} images have an alt attribute.", 1))
    else:
        ratio = len(missing_alt) / len(imgs)
        add(_check("img_alt", "seo", "Image alt text", WARN if ratio <= 0.2 else FAIL,
                   f"{len(missing_alt)} of {len(imgs)} images have no alt attribute.", 1))

    if word_count >= 300:
        add(_check("content", "seo", "Content depth", PASS, f"{word_count:,} words of server-rendered text.", 1))
    elif word_count >= 100:
        add(_check("content", "seo", "Content depth", WARN, f"Only {word_count:,} words in the HTML. Thin pages rank poorly.", 1))
    else:
        add(_check("content", "seo", "Content depth", FAIL,
                   f"{word_count:,} words in the HTML. If the page renders with JavaScript, crawlers that don't execute it see almost nothing.", 1))

    # ---- Security ----
    is_https = final.scheme == "https"
    add(_check("https", "security", "HTTPS", PASS if is_https else FAIL,
               "The page is served over HTTPS." if is_https else "The page is served over plain HTTP.", 2))
    if is_https:
        if not tls.get("verified"):
            add(_check("cert", "security", "SSL certificate", FAIL, f"Certificate is not trusted: {tls.get('verify_error', 'verification failed')}.", 2))
        elif not tls.get("available"):
            add(_check("cert", "security", "SSL certificate", PASS, "Certificate is trusted (details unavailable).", 2))
        elif tls.get("days_left", 999) < 14:
            add(_check("cert", "security", "SSL certificate", WARN, f"Valid, but expires in {tls['days_left']} days ({tls['valid_to']}).", 2))
        else:
            add(_check("cert", "security", "SSL certificate", PASS,
                       f"Issued by {tls.get('issuer') or 'unknown'}; valid until {tls.get('valid_to')} ({tls.get('days_left')} days).", 2))
        proto = tls.get("protocol") or ""
        add(_check("tls", "security", "TLS version", PASS if proto in ("TLSv1.3", "TLSv1.2") else FAIL,
                   f"Negotiated {proto}." if proto else "Couldn't determine the TLS version.", 1, proto or None))

    if http_probe is None:
        add(_check("http_redirect", "security", "HTTP → HTTPS redirect", INFO, "Port 80 didn't answer, so plain-HTTP visitors can't reach the site at all.", 0))
    elif urlparse(http_probe.url).scheme == "https":
        add(_check("http_redirect", "security", "HTTP → HTTPS redirect", PASS, "Plain-HTTP visitors are redirected to HTTPS.", 1))
    else:
        add(_check("http_redirect", "security", "HTTP → HTTPS redirect", FAIL, "http:// serves the site without redirecting to HTTPS.", 1))

    sec_headers = [
        ("strict-transport-security", "HSTS", FAIL, 1.5, "Forces browsers to use HTTPS on every visit."),
        ("content-security-policy", "Content-Security-Policy", WARN, 1.5, "Limits which scripts may run — the main defence against XSS."),
        ("x-content-type-options", "X-Content-Type-Options", WARN, 0.5, "Stops MIME-type sniffing."),
        ("x-frame-options", "Clickjacking protection", WARN, 0.75, "Prevents the site being framed by others."),
        ("referrer-policy", "Referrer-Policy", WARN, 0.5, "Controls how much URL data leaks to other sites."),
        ("permissions-policy", "Permissions-Policy", WARN, 0.5, "Restricts access to camera, mic, geolocation, etc."),
    ]
    csp = hdr.get("content-security-policy", "")
    headers_present = 0
    for key, label, missing_status, weight, why in sec_headers:
        present = key in hdr or (key == "x-frame-options" and "frame-ancestors" in csp)
        headers_present += present
        val = hdr.get(key) or ("CSP frame-ancestors" if present else None)
        add(_check(f"hdr_{key}", "security", label, PASS if present else missing_status,
                   f"Present. {why}" if present else f"Missing. {why}", weight, (val or "")[:200] or None))

    leaks = [f"{k}: {hdr[k]}" for k in ("server", "x-powered-by", "x-aspnet-version") if k in hdr and re.search(r"\d", hdr[k])]
    add(_check("disclosure", "security", "Version disclosure", WARN if leaks else PASS,
               f"Software versions are exposed ({'; '.join(leaks)})." if leaks else "No software version numbers in response headers.", 0.5))
    if is_https:
        if mixed_active:
            add(_check("mixed", "security", "Mixed content", FAIL, f"{mixed_active} script/stylesheet(s) load over insecure http://.", 1.5))
        elif mixed_passive:
            add(_check("mixed", "security", "Mixed content", WARN, f"{mixed_passive} image(s) load over insecure http://.", 1.5))
        else:
            add(_check("mixed", "security", "Mixed content", PASS, "All referenced resources use HTTPS.", 1.5))

    # ---- Performance ----
    ttfb_ms = round(page.ttfb * 1000)
    total_ms = round(page.total * 1000)
    add(_check("ttfb", "performance", "Server response time", PASS if ttfb_ms < 600 else WARN if ttfb_ms < 1500 else FAIL,
               f"First byte after {ttfb_ms} ms (including {len(page.redirects)} redirect(s)).", 2, ttfb_ms))
    if cold_start:
        add(_check("cold_start", "performance", "Cold start", FAIL,
                   "The first request timed out after 12 s and only a retry succeeded. The server appears to sleep when idle, "
                   "so the first visitor (and search or AI crawlers) waits a long time or gives up.", 2))
    add(_check("download", "performance", "HTML download", PASS if total_ms < 1500 else WARN if total_ms < 3000 else FAIL,
               f"The full HTML document arrived in {total_ms} ms.", 1, total_ms))
    add(_check("html_size", "performance", "HTML size", PASS if html_kb < 100 else WARN if html_kb < 500 else FAIL,
               f"{html_kb} KB of HTML (uncompressed)." + (" Truncated at 3 MB." if page.truncated else ""), 1, html_kb))
    if html_kb < 1:
        add(_check("compression", "performance", "Compression", INFO, "Document is too small for compression to matter.", 0))
    else:
        add(_check("compression", "performance", "Compression", PASS if encoding in ("gzip", "br", "deflate", "zstd") else WARN,
                   f"Served with {encoding} compression." if encoding else "HTML is sent uncompressed; enable gzip or Brotli.", 1, encoding or None))
    nr = len(page.redirects)
    add(_check("redirects", "performance", "Redirect chain", PASS if nr <= 1 else WARN if nr == 2 else FAIL,
               "No redirects." if nr == 0 else f"{nr} redirect(s) before the page loads.", 1, nr))
    nb = len(blocking_scripts)
    add(_check("render_blocking", "performance", "Render-blocking scripts", PASS if nb == 0 else WARN if nb <= 2 else FAIL,
               "No blocking scripts in <head>." if nb == 0 else f"{nb} script(s) in <head> without async/defer delay first paint.", 1, nb))
    add(_check("requests", "performance", "Referenced resources", PASS if resource_count < 50 else WARN if resource_count < 100 else FAIL,
               f"{len(parser.scripts)} scripts, {len([l for l in parser.links_rel if 'stylesheet' in l['rel']])} stylesheets, {len(imgs)} images referenced in the HTML.", 0.75, resource_count))
    if len(imgs) > 4:
        add(_check("lazy", "performance", "Image lazy-loading", PASS if lazy_imgs else WARN,
                   f"{lazy_imgs} of {len(imgs)} images are lazy-loaded." if lazy_imgs else f"None of the {len(imgs)} images use loading=\"lazy\".", 0.75))
    if legacy_imgs + modern_imgs > 0:
        add(_check("img_format", "performance", "Modern image formats", PASS if modern_imgs >= legacy_imgs else WARN,
                   f"{modern_imgs} WebP/AVIF vs {legacy_imgs} JPEG/PNG/GIF images.", 0.75))

    # ---- AEO (answer engines / AI search) ----
    llms_ok = bool(llms and llms.status == 200 and b"<html" not in llms.body[:500].lower()
                   and b"<!doctype" not in llms.body[:500].lower() and llms.body.strip())
    aeo_checks, aeo_details = aeo.analyze(
        parser=parser, page_url=page.url, robots_text=robots_text,
        llms_txt=_decode(llms.body, "") if llms_ok else None,
        jsonld_nodes=jsonld_nodes, word_count=word_count, robots_meta=robots_meta, check=_check,
    )
    checks.extend(aeo_checks)

    # ---- Scores ----
    categories, overall = score_checks(checks)

    tech = detect_technologies(hdr, html, meta.get("generator", ""))

    return {
        "domain": base_domain,
        "requested_url": url,
        "final_url": page.url,
        "status_code": page.status,
        "audited_at": started.isoformat(),
        "favicon": urljoin(page.url, favicon) if favicon else None,
        "overall_score": overall,
        "overall_grade": _grade(overall),
        "categories": categories,
        "summary": {
            "ttfb_ms": ttfb_ms,
            "load_ms": total_ms,
            "html_kb": html_kb,
            "word_count": word_count,
            "internal_links": len(internal),
            "external_links": len(external_urls),
            "external_domains": len(external),
            "images": len(imgs),
            "scripts": len(parser.scripts),
            "security_headers": headers_present,
            "security_headers_total": len(sec_headers),
            "technologies": len(tech),
            "redirects": len(page.redirects),
        },
        "checks": checks,
        "seo": {
            "title": title,
            "description": description,
            "canonical": canonical,
            "lang": parser.lang,
            "robots": robots_meta.strip() or None,
            "h1": h1s,
            "headings": parser.headings[:60],
            "heading_counts": {f"h{i}": sum(1 for h in parser.headings if h["level"] == i) for i in range(1, 7)},
            "opengraph": og,
            "twitter": tw,
            "structured_data": jsonld_types,
            "robots_txt": robots_ok,
            "sitemap": sitemap_urls[0] if sitemap_urls else (f"{origin}/sitemap.xml" if sitemap_ok else None),
            "images_total": len(imgs),
            "images_missing_alt": len(missing_alt),
        },
        "keywords": keywords,
        "aeo": aeo_details,
        "links": {
            "internal": len(internal),
            "external": len(external_urls),
            "nofollow": nofollow,
            "top_external_domains": [{"domain": d, "links": n} for d, n in external.most_common(20)],
            "internal_sample": sorted(internal)[:25],
        },
        "security": {
            "tls": tls,
            "headers": {k: hdr.get(k) for k, *_ in sec_headers},
            "http_redirects_to_https": None if http_probe is None else urlparse(http_probe.url).scheme == "https",
        },
        "performance": {
            "ttfb_ms": ttfb_ms,
            "load_ms": total_ms,
            "html_kb": html_kb,
            "compression": encoding or None,
            "redirect_chain": page.redirects,
            "render_blocking_scripts": nb,
            "scripts": len(parser.scripts),
            "inline_scripts": parser.inline_scripts,
            "stylesheets": len([l for l in parser.links_rel if "stylesheet" in l["rel"]]),
            "images": len(imgs),
            "lazy_images": lazy_imgs,
            "cache_control": hdr.get("cache-control"),
        },
        "technologies": tech,
        "response_headers": {k: v[:300] for k, v in hdr.items() if k not in ("set-cookie",)},
    }


def compare_reports(a: Dict[str, object], b: Dict[str, object]) -> Dict[str, object]:
    """Keyword overlap and score deltas between two audited sites."""
    ka = {k["keyword"]: k["count"] for k in a["keywords"]}
    kb = {k["keyword"]: k["count"] for k in b["keywords"]}
    shared = sorted(set(ka) & set(kb), key=lambda k: -(ka[k] + kb[k]))
    only_a = sorted(set(ka) - set(kb), key=lambda k: -ka[k])
    only_b = sorted(set(kb) - set(ka), key=lambda k: -kb[k])
    tech_a = {t["name"] for t in a["technologies"]}
    tech_b = {t["name"] for t in b["technologies"]}
    return {
        "keywords": {
            "shared": [{"keyword": k, "a": ka[k], "b": kb[k]} for k in shared],
            "only_a": [{"keyword": k, "count": ka[k]} for k in only_a],
            "only_b": [{"keyword": k, "count": kb[k]} for k in only_b],
        },
        "technologies": {
            "shared": sorted(tech_a & tech_b),
            "only_a": sorted(tech_a - tech_b),
            "only_b": sorted(tech_b - tech_a),
        },
    }


# --------------------------------------------------------------------------- #
# Caching & rate limiting (in-process; enough for a single container)
# --------------------------------------------------------------------------- #

class TTLCache:
    def __init__(self, ttl: float, max_items: int = 200):
        self.ttl, self.max_items = ttl, max_items
        self._data: Dict[str, Tuple[float, object]] = {}
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            item = self._data.get(key)
            if item and time.monotonic() - item[0] < self.ttl:
                return item[1]
            self._data.pop(key, None)
            return None

    def set(self, key: str, value):
        with self._lock:
            if len(self._data) >= self.max_items:
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.monotonic(), value)


class RateLimiter:
    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 5000:
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < self.window}
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            if len(hits) >= self.limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True


report_cache = TTLCache(ttl=600)
rate_limiter = RateLimiter(limit=12, window=600)


def cached_audit(raw_url: str) -> Dict[str, object]:
    key = normalize_url(raw_url)
    hit = report_cache.get(key)
    if hit is not None:
        return {**hit, "cached": True}
    report = audit_site(raw_url)
    report_cache.set(key, report)
    return {**report, "cached": False}
