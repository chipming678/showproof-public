"""URL handling, safe-mode network, and secret scrubbing for checks.

Extracted mechanically from checks.py (the prelude before CheckResult):
web-URL normalization and credential redaction, safe-mode
(--no-commands) public-address validation/pinning, environment-proxy
handling, and the secret collection/scrubbing/masking helpers that keep
credentials out of evidence. Also holds the _CONFUSABLES lookalike-fold
table and _is_sensitive_header, the two dependencies that chunk had on
later parts of checks.py; the text-normalization code in checks.py
shares the same table object via the re-export.

checks.py re-exports every name defined here, so existing imports
(`from .checks import _redact_url`, `checks._resolve_public_addresses`,
...) keep working and keep naming the same objects. This module imports
only the standard library at top level; .strength is imported lazily
inside functions, exactly as before the split, so there is no import
cycle. New code should import from here directly.
"""
from __future__ import annotations

import base64
import ipaddress
import os
import re
import socket
import threading
import unicodedata
import urllib.error
import urllib.parse


# Lookalike spellings of Latin letters (Cyrillic/Greek homoglyphs,
# small caps, modifier capitals). NFKC folds the rest of the
# lookalike space (fullwidth, mathematical bold, circled,
# ligatures). Used ONLY for not_contains: "T\u041eDO" (Cyrillic O),
# fullwidth, and math-bold spellings read as TODO to a reviewer,
# so a forbidden needle must catch them. Positive contains stays
# exact-spelling: asserting presence proves the literal text.
_CONFUSABLES = str.maketrans({
    # Cyrillic
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0408": "J", "\u0405": "S", "\u04ba": "H",
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    # Greek
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03f2": "c",
    # Latin lookalikes: long s, small caps, modifier capitals
    "\u017f": "s", "\u0251": "a",
    "\u1d00": "A", "\u0299": "B", "\u1d04": "C", "\u1d05": "D",
    "\u1d07": "E", "\ua730": "F", "\u0262": "G", "\u029c": "H",
    "\u026a": "I", "\u1d0a": "J", "\u1d0b": "K", "\u029f": "L",
    "\u1d0d": "M", "\u0274": "N", "\u1d0f": "O", "\u1d18": "P",
    "\u0280": "R", "\ua731": "S", "\u1d1b": "T", "\u1d1c": "U",
    "\u1d20": "V", "\u1d21": "W", "\u028f": "Y", "\u1d22": "Z",
    "\u1d2c": "A", "\u1d2e": "B", "\u1d30": "D", "\u1d31": "E",
    "\u1d33": "G", "\u1d34": "H", "\u1d35": "I", "\u1d36": "J",
    "\u1d37": "K", "\u1d38": "L", "\u1d39": "M", "\u1d3a": "N",
    "\u1d3c": "O", "\u1d3e": "P", "\u1d3f": "R", "\u1d40": "T",
    "\u1d41": "U", "\u2c7d": "V", "\u1d42": "W",
    # Armenian / Coptic / Cherokee letters shaped like Latin
    # ones (the scripts Unicode's confusables list pairs with
    # Latin/Greek): \u0585 is an o, \u2c9e an O, \u13a0 a D.
    "\u0555": "O", "\u0585": "o", "\u0578": "n", "\u057d": "u",
    "\u0570": "h", "\u054d": "U",
    "\u2c80": "A", "\u2c82": "B", "\u2c88": "E", "\u2c8e": "H",
    "\u2c92": "I", "\u2c94": "K", "\u2c98": "M", "\u2c9a": "N",
    "\u2c9e": "O", "\u2ca2": "P", "\u2ca4": "C", "\u2ca6": "T",
    "\u2c9f": "o", "\u2ca3": "p", "\u2ca5": "c",
    "\u2ca7": "t", "\u2c81": "a", "\u2c89": "e", "\u2c93": "i",
    "\u2c95": "k", "\u2c99": "m", "\u2c9b": "n",
    "\u13a0": "D", "\u13a2": "T", "\u13aa": "A", "\u13b3": "W",
    "\u13da": "S", "\ua4e2": "S",  # Cherokee/Lisu S shapes
    # Typographic equivalents NFKC leaves alone: fraction and
    # division slashes, the minus sign, hyphen/non-breaking
    # hyphen. (En/em dashes stay distinct from the hyphen:
    # they are visible punctuation a legit document uses where
    # no hyphen was meant.)
    "\u2044": "/", "\u2215": "/", "\u2212": "-",
    "\u2010": "-", "\u2011": "-",
    # Separator lookalikes: low-line/macron/overline spellings
    # read as "_" and middle-dot spellings as "." between
    # words, so "REPLACE\u02cdME" / "REPLACE\u00b7ME" slipped
    # the placeholder gate whose needles use "_" / ".".
    "\u02cd": "_", "\u02f3": "_", "\u02fd": "_",
    "\u2017": "_", "\u203e": "_", "\u02c9": "_",
    "\u00b7": ".", "\u2219": ".", "\u30fb": ".",
})
# Squared / negative-circled / negative-squared capital letters
# are enclosed forms NFKC does not fold (circled letters fold,
# these do not): "\U0001f182\U0001f174..." reads SECRET.
_CONFUSABLES.update({
    chr(base + offset): chr(ord("A") + offset)
    for base in (0x1F130, 0x1F150, 0x1F170)
    for offset in range(26)})
_CONFUSABLES = str.maketrans(_CONFUSABLES)


# ------------------------------------------------------------- web urls --

def _url_netloc(parts, userinfo: str = "") -> str:
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    # port 0 is falsy but real text in the URL: dropping it turned
    # http://user:pass@host:0/ into a fetch of the default port.
    netloc = host + (f":{port}" if port is not None else "")
    return f"{userinfo}@{netloc}" if userinfo else netloc


_SENSITIVE_PARAM_SUBSTRINGS = (
    "token", "secret", "password", "passwd", "pwd", "passphrase",
    "passcode", "otp", "totp", "mfa", "cvv", "mnemonic", "dsn",
    "recoverycode", "seedphrase", "connectionstring",
    "databaseurl", "dbpass", "bearer", "cookie", "apikey",
    "accountkey", "signingkey", "encryptionkey", "masterkey",
    "auth", "session", "credential", "privatekey", "accesskey",
    "signature", "hmac")
_SENSITIVE_PARAM_EXACT = frozenset(
    {"key", "code", "sig", "jwt", "pin", "pass"})


def _is_sensitive_param(name: str) -> bool:
    # Fold respellings first: a fullwidth/confusable/invisible-
    # split parameter name reads as api_key to a reviewer, and
    # the alnum strip alone deleted the lookalike letters.
    folded = unicodedata.normalize(
        "NFKD", urllib.parse.unquote_plus(name)).translate(
        _CONFUSABLES)
    normalized = re.sub(r"[^a-z0-9]", "", folded.lower())
    return normalized in _SENSITIVE_PARAM_EXACT or any(
        token in normalized for token in _SENSITIVE_PARAM_SUBSTRINGS)


def _redact_params(text: str) -> str:
    """Redact sensitive values in a query/fragment parameter string,
    preserving order, separators, and non-sensitive parameters."""
    out = []
    for part in re.split(r"([&;])", text):
        if part in ("&", ";") or "=" not in part:
            out.append(part)
            continue
        name, _, _value = part.partition("=")
        out.append(f"{name}=***" if _is_sensitive_param(name) else part)
    return "".join(out)


_PATH_PARAM_RE = re.compile(r"([;/])([^/;=&]+)=([^/;]*)")


def _redact_path_params(path: str) -> str:
    """Redact sensitive path parameters (;jsessionid=<secret>): the
    classic session-in-URL form rode into evidence url/final_url
    verbatim because only query/fragment parameters were redacted."""
    def _sub(match):
        if _is_sensitive_param(match.group(2)):
            return f"{match.group(1)}{match.group(2)}=***"
        return match.group(0)
    return _PATH_PARAM_RE.sub(_sub, path)


_SENSITIVE_HEADER_SUBSTRINGS = (
    "auth", "cookie", "credential", "passwd", "password", "pwd",
    "passphrase", "passcode", "otp", "secret",
    "session", "token", "apikey", "privatekey", "accesskey", "csrf",
    "xsrf", "bearer", "referer", "referrer", "signature",
    # The parameter side already treated these as credentials;
    # as headers (X-MFA, X-HMAC, X-DSN, X-Mnemonic) they rode
    # cross-origin redirects verbatim and were recorded
    # unredacted when asserted.
    "mfa", "hmac", "dsn", "mnemonic", "seedphrase",
    "databaseurl", "connectionstring", "recoverycode", "cvv")
_SENSITIVE_HEADER_EXACT = frozenset(
    {"pin", "xpin", "pincode", "xpincode", "pass", "xpass",
     "key", "xkey", "private", "xprivate",
     "jwt", "xjwt", "sig", "xsig", "cred", "xcred",
     "2fa", "x2fa"})
# ...key endings that are plain words, not credentials.
_NON_KEY_WORDS = frozenset(
    {"monkey", "donkey", "turkey", "hockey", "jockey", "whiskey"})


def _is_sensitive_header(name: str) -> bool:
    # Substring over the alnum-normalized name, not token equality:
    # AuthToken / AccessToken / SessionId / Private-Key carry no
    # separator for a token split to find, and leaked cross-origin.
    # False positives (X-Author) only lose the header on a
    # cross-origin redirect, which is the safe direction.
    folded = unicodedata.normalize("NFKD", name).translate(
        _CONFUSABLES)
    normalized = re.sub(r"[^a-z0-9]", "", folded.lower())
    # "pin"/"pass" are exact-only: as substrings they would flag
    # X-Shipping / X-Passage, while X-Pin / X-Pass are credentials
    # that leaked cross-origin and into receipts verbatim. Key /
    # X-Key / Signature / X-Private were the same hole one round
    # later: a claim X-Key rode a cross-origin redirect verbatim
    # and an asserted X-Signature was recorded unredacted, while
    # the query-parameter side already treated key/signature as
    # sensitive. A ...key ending (Signing-Key, Passkey) counts;
    # plain words that happen to end in key do not.
    stem = normalized[1:] if normalized.startswith("x") \
        else normalized
    return normalized in _SENSITIVE_HEADER_EXACT or any(
        token in normalized
        for token in _SENSITIVE_HEADER_SUBSTRINGS) or (
            normalized.endswith("key")
            and stem not in _NON_KEY_WORDS)


def _redact_url(url):
    """URL with credentials replaced by ***: userinfo and sensitive
    query/fragment parameters (?api_key=..., #access_token=...) must
    never land in evidence, failures, or the check name printed in
    the verdict (receipts get shared)."""
    if not isinstance(url, str):
        return url
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        # Unparseable (e.g. fullwidth userinfo separators, which
        # NFKC-checking urlsplit rejects): still a quoted URL
        # that may carry the credential verbatim.
        from .strength import redact_secrets
        return redact_secrets(url)
    netloc = parts.netloc
    if netloc and "@" in netloc:
        netloc = _url_netloc(parts, "***")
    fragment = parts.fragment
    if "=" in fragment:
        fragment = _redact_params(fragment)
    # urlparse splits the last segment's ;params out of the path
    # ("/;jsessionid=x" -> path "/", params "jsessionid=x"), so
    # both halves need redacting or the session id rides through.
    shown = urllib.parse.urlunparse(parts._replace(
        netloc=netloc, path=_redact_path_params(parts.path),
        params=_redact_params(parts.params),
        query=_redact_params(parts.query), fragment=fragment))
    # Bidi/control characters ride into the shared receipt raw
    # and reorder how the recorded URL reads (U+202E in a path
    # made the evidence URL display a different name than the
    # one fetched, which percent-encodes it). Show the fetched
    # form for those characters; ordinary unicode stays readable.
    if any(ord(ch) < 32 or 127 <= ord(ch) <= 159
           or ch in _BIDI_CONTROLS for ch in shown):
        shown = "".join(
            "".join(f"%{byte:02X}" for byte in ch.encode())
            if ord(ch) < 32 or 127 <= ord(ch) <= 159
            or ch in _BIDI_CONTROLS else ch
            for ch in shown)
    # Respelled/split userinfo (fullwidth colon/@, whitespace
    # in the password, invisible-split token) never reaches
    # urlparse's netloc, so the structural redaction above
    # misses it; the canonical secret scan folds and masks.
    from .strength import redact_secrets
    return redact_secrets(shown)


_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069")


def _evidence_text(value, limit: int = 500):
    """Server-controlled text bounded for the receipt: a 60k
    Content-Type / observed header value / redirect Location
    echoed whole bloated every shared receipt (and failure
    quoting it). The verdict compares full values; only the
    recorded copy is truncated, with the cut labelled."""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"…<+{len(value) - limit} chars>"
    return value


def _remove_dot_segments(path: str) -> str:
    """WHATWG dot-segment removal: a browser fetches /echo for
    /a/../echo and /%2e%2e/echo, urllib sent the segments verbatim
    (a server treating them literally served a different page than
    the browser/screenshot, and final_url recorded the unnormalized
    path). Empty segments (//) and other %XX escapes are kept."""
    if "." not in path and "%2e" not in path.lower():
        return path
    segments = path.split("/")
    out = []
    for index, segment in enumerate(segments):
        lowered = segment.lower()
        last = index == len(segments) - 1
        if lowered in ("..", ".%2e", "%2e.", "%2e%2e"):
            if len(out) > 1:
                out.pop()
            if last:
                out.append("")
        elif lowered in (".", "%2e"):
            if last:
                out.append("")
        else:
            out.append(segment)
    return "/".join(out) or "/"


def _normalize_web_url(url: str) -> str:
    """Percent-encode a URL the way a browser would before fetching:
    IDNA for a unicode host, UTF-8 percent-encoding for a unicode
    path/query/fragment, dot segments removed, the default port
    dropped and an empty path spelled "/" (the browser URL
    serialization final_url/chain are compared against: a redirect
    to http://host:80/ok recorded a final_url no browser shows,
    and http://host recorded no path at all). urllib alone dies
    with an ascii codec error on http://host/café, so an honest
    claim failed. Existing %XX escapes are preserved (no
    double-encoding)."""
    try:
        parts = urllib.parse.urlparse(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return url
    if host and not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            return url
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if (parts.scheme.lower(), port) in (("http", 80),
                                        ("https", 443)):
        port = None
    netloc = host + (f":{port}" if port is not None else "")
    # urlparse splits the last segment's ;params out of the path;
    # judge dot segments on the whole path, then hand urlunparse
    # the normalized path with no separate params to re-join.
    full_path = parts.path + (";" + parts.params
                              if parts.params else "") or "/"
    return urllib.parse.urlunparse(parts._replace(
        netloc=netloc, params="",
        path=urllib.parse.quote(_remove_dot_segments(full_path),
                                safe="/%:@!$&'()*+,;=~._-"),
        query=urllib.parse.quote(parts.query,
                                 safe="/?%:@!$&'()*+,;=~._-"),
        fragment=urllib.parse.quote(parts.fragment,
                                    safe="/?%:@!$&'()*+,;=~._-")))


def _web_target_error(url):
    """Why an http(s) URL's authority cannot be fetched as
    written, or None. An out-of-range port must be refused,
    never dropped: urlparse's port raises, the netloc rebuild
    then omitted it, and a redirect to host:99999 (or a
    screenshot probe of one) silently fetched the default
    port's page instead — a different origin than claimed,
    vouched for as the claimed one. A whitespace/control host
    is the same shape (the space was percent-encoded into a
    DNS name nobody claimed)."""
    try:
        parts = urllib.parse.urlparse(url)
        port = parts.port
    except ValueError:
        return "invalid port"
    host = parts.hostname or ""
    if not host:
        return "missing host"
    # Percent-decoded too: urllib's redirect join quotes a
    # space host to exa%20mple, and the fetcher decodes
    # percent-encoded hosts before resolving.
    if any(ord(ch) <= 32 or ord(ch) == 127
           for ch in urllib.parse.unquote(host)):
        return "whitespace/control characters in host"
    if port == 0:
        return "port 0 is not connectable"
    return None


# ------------------------------------------------- safe-mode network --
# --no-commands network scope (loop 79): safe mode is for untrusted
# claims (fork PRs), where the SSRF target is the runner itself --
# loopback services, RFC1918 neighbours, link-local cloud metadata
# (169.254.169.254). So in safe mode a url check may fetch only
# PUBLIC addresses: the hostname is resolved, EVERY answer must be
# public (one private answer blocks the whole name), and the TCP
# connection is pinned to a validated address, so DNS rebinding
# between the check and the connect (TOCTOU) cannot swap in a
# private target. Host header, TLS SNI and certificate hostname
# still use the claimed hostname. Every redirect hop is a fresh
# connection, so each hop is re-resolved, re-validated and
# re-pinned. An environment proxy (HTTP_PROXY/HTTPS_PROXY/
# ALL_PROXY, NO_PROXY honoured) may carry the fetch -- some
# networks have no direct egress -- but it never chooses the
# target: in safe mode the name is still resolved and validated
# locally first, and the proxy is asked for the pinned validated
# address (CONNECT <ip>:<port> / absolute-form with the IP), with
# Host, TLS SNI and certificate hostname still the claimed name.
# A name that does not resolve locally to public addresses is
# refused rather than handed to the proxy to resolve unverified
# (split-DNS/fake-IP networks therefore fail closed in safe mode
# instead of letting the proxy reach a private target for us).
# Screenshot url
# capture is blocked outright in safe mode (see _run_check):
# Chromium resolves and fetches subresources/redirects/file://
# itself, and none of that can be pinned from here.
# Without --no-commands nothing changes: localhost dev servers are
# a legitimate url-check target for claims you trust.

_NAT64_NETWORKS = (ipaddress.ip_network("64:ff9b::/96"),
                   ipaddress.ip_network("64:ff9b:1::/48"))

# Special-purpose IPv6 ranges ipaddress still calls global:
# deprecated site-local fec0::/10 (a private LAN spelling a
# resolver can hand back), the 3fff::/20 documentation range,
# and ORCHIDv2 2001:20::/28 (cryptographic identifiers, not
# routable). Safe mode fetches only public addresses, so a
# name resolving to any of these is refused like RFC1918.
_NON_PUBLIC_V6_NETWORKS = (
    ipaddress.ip_network("fec0::/10"),
    ipaddress.ip_network("3fff::/20"),
    ipaddress.ip_network("2001:20::/28"))


def _ip_is_public(ip) -> bool:
    """True only for a globally routable unicast address.

    is_global alone is not enough: multicast reads as global, and
    translation/tunnel forms (NAT64, 6to4, Teredo, v4-mapped) can
    embed a private IPv4 target inside a public-looking IPv6
    address, so the embedded address is what gets judged."""
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is not None:
            return _ip_is_public(embedded)
        if ip.teredo is not None:
            return False  # tunnel: the real target is encapsulated
        if any(ip in net for net in _NAT64_NETWORKS):
            return _ip_is_public(ipaddress.IPv4Address(
                int(ip) & 0xFFFFFFFF))
        if any(ip in net for net in _NON_PUBLIC_V6_NETWORKS):
            return False
    return bool(ip.is_global and not ip.is_multicast
                and not ip.is_reserved and not ip.is_unspecified)


def _normalized_host(host) -> str:
    """Host text the way a browser/resolver would read it: NFKC
    (fullwidth lookalikes), ideographic dots as separators,
    lowercased, trailing root dot dropped, brackets stripped."""
    # Percent-encoded hosts are decoded by the fetcher
    # (http://%31%32%37.0.0.1/ connects to 127.0.0.1), so judge the
    # decoded form: the static safe-mode check waved it through.
    text = unicodedata.normalize(
        "NFKC", urllib.parse.unquote(str(host or "")))
    for dot in ("\u3002", "\uff0e", "\uff61"):
        text = text.replace(dot, ".")
    text = text.strip().lower().rstrip(".")
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return text


def _literal_ip(host: str):
    """The IP a host literal names, or None for a DNS name.

    Covers the inet_aton spellings resolvers and browsers accept
    (2130706433, 0x7f000001, 0177.0.0.1, 127.1), not just dotted
    quads: a static check that only knew ipaddress syntax would
    wave those through to the resolver."""
    text = host.split("%", 1)[0]  # zone id (fe80::1%25eth0)
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        pass
    if re.fullmatch(r"(0[xX][0-9a-fA-F]+|[0-9]+)"
                    r"(\.(0[xX][0-9a-fA-F]+|[0-9]+))*", text):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(text))
        except OSError:
            return None
    return None


def safe_mode_url_block_reason(url):
    """Why safe mode must not fetch `url`, judged statically (no
    DNS: dry-run/explain fetch nothing), or None when the host is
    a name that might be public. A name that RESOLVES to a
    non-public address is caught at connect time instead
    (_resolve_public_addresses), including across redirects."""
    if not isinstance(url, str) \
            or not re.match(r"https?://", url, re.IGNORECASE):
        return None
    try:
        host = urllib.parse.urlparse(url).hostname
    except ValueError:
        return None
    host = _normalized_host(host)
    if not host:
        return None
    if host == "localhost" or host.endswith(".localhost"):
        return f"host {host!r} is a localhost name"
    ip = _literal_ip(host)
    if ip is not None and not _ip_is_public(ip):
        return (f"host {host!r} is the non-public address {ip} "
                f"(loopback/private/link-local/cloud-metadata/"
                f"reserved)")
    return None


class _SafeNetworkBlocked(urllib.error.URLError):
    """Safe mode refused the connection target before connecting."""


def _blocked_network_error(host, ip) -> _SafeNetworkBlocked:
    return _SafeNetworkBlocked(
        f"blocked by --no-commands: safe mode refuses to connect "
        f"to non-public address {ip} for host {host!r} "
        f"(loopback/private/link-local/cloud-metadata/reserved "
        f"addresses are out of scope for untrusted claims; remove "
        f"--no-commands only for a claim you trust)")


def _resolve_public_addresses(host: str, port: int) -> list:
    """[(family, sockaddr)] for host, every answer validated
    public, for the caller to pin its connection to. Raises
    _SafeNetworkBlocked if ANY answer is non-public: a name
    answering [public, private] must not become a coin flip."""
    normalized = _normalized_host(host)
    if normalized == "localhost" \
            or normalized.endswith(".localhost"):
        raise _blocked_network_error(host, "127.0.0.1/::1")
    ip = _literal_ip(normalized)
    if ip is not None:
        if not _ip_is_public(ip):
            raise _blocked_network_error(host, ip)
        if isinstance(ip, ipaddress.IPv6Address):
            return [(socket.AF_INET6, (str(ip), port, 0, 0))]
        return [(socket.AF_INET, (str(ip), port))]
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM,
                               proto=socket.IPPROTO_TCP)
    addresses = []
    for family, _type, _proto, _canon, sockaddr in infos:
        resolved = ipaddress.ip_address(sockaddr[0].split("%", 1)[0])
        if not _ip_is_public(resolved):
            raise _blocked_network_error(host, resolved)
        if (family, sockaddr) not in addresses:
            addresses.append((family, sockaddr))
    if not addresses:
        raise urllib.error.URLError(
            f"no addresses resolved for host {host!r}")
    return addresses


# --------------------------------------------------- environment proxy --
# url/citation fetches honour the operator's environment proxy
# (http_proxy/HTTP_PROXY, https_proxy/HTTPS_PROXY, all_proxy/
# ALL_PROXY as fallback, no_proxy/NO_PROXY bypasses), like curl:
# lowercase wins over uppercase, an empty value disables proxying
# for that scheme, and under CGI (REQUEST_METHOD set) the
# uppercase HTTP_PROXY is ignored because a client "Proxy:"
# header can mint it (CVE-2016-1000110). Proxy credentials are
# operator secrets: they go only to the proxy (Proxy-Authorization,
# CONNECT tunnel header for https) and are scrubbed from evidence
# and failures like claim credentials; evidence records at most
# env_proxy: true, never the proxy address or userinfo.
# Loopback targets always bypass (curl does the same): a localhost
# dev-server claim must not be shipped to a proxy.

def _env_proxy_raw(scheme: str, environ=None):
    env = os.environ if environ is None else environ
    keys = [f"{scheme}_proxy", f"{scheme.upper()}_PROXY",
            "all_proxy", "ALL_PROXY"]
    for key in keys:
        if key not in env:
            continue
        if key == "HTTP_PROXY" and "REQUEST_METHOD" in env:
            continue
        value = str(env[key] or "").strip()
        # Present-but-empty disables proxying for this scheme
        # instead of falling through to ALL_PROXY.
        return value or None
    return None


def _parse_env_proxy(raw: str) -> dict:
    """Parsed proxy config, or ValueError naming only the scheme
    (the raw value may carry credentials and is never quoted)."""
    text = raw if "://" in raw else "http://" + raw
    try:
        parts = urllib.parse.urlparse(text)
        port = parts.port
    except ValueError:
        raise ValueError(
            "environment proxy value is malformed (the value is "
            "not recorded); fix HTTP_PROXY/HTTPS_PROXY/ALL_PROXY")
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(
            f"environment proxy scheme {scheme!r} is not "
            f"supported (only http/https proxies; the proxy value "
            f"is not recorded)")
    host = parts.hostname or ""
    if not host or any(ord(ch) <= 32 or ord(ch) == 127
                       for ch in host):
        raise ValueError(
            "environment proxy value names no usable host (the "
            "value is not recorded); fix HTTP_PROXY/HTTPS_PROXY/"
            "ALL_PROXY")
    if port is None:
        port = 443 if scheme == "https" else 80
    if port == 0:
        raise ValueError(
            "environment proxy port 0 is not connectable (the "
            "value is not recorded)")
    hostport = f"[{host}]:{port}" if ":" in host \
        else f"{host}:{port}"
    return {"scheme": scheme, "host": host, "port": port,
            "hostport": hostport,
            "username": parts.username,
            "password": parts.password}


def _proxy_secrets(config: dict) -> list:
    secrets = []
    user = urllib.parse.unquote(config.get("username") or "")
    password = urllib.parse.unquote(config.get("password") or "")
    for value in (config.get("username"), config.get("password"),
                   user, password):
        if value:
            secrets.append(value)
    if user:
        token = base64.b64encode(
            f"{user}:{password}".encode()).decode("ascii")
        secrets += [token, f"Basic {token}"]
    return secrets


def _no_proxy_bypass(host: str, port: int, environ=None) -> bool:
    env = os.environ if environ is None else environ
    normalized = _normalized_host(host)
    if normalized == "localhost" \
            or normalized.endswith(".localhost"):
        return True
    literal = _literal_ip(normalized)
    if literal is not None and literal.is_loopback:
        return True
    raw = None
    for key in ("no_proxy", "NO_PROXY"):
        if key in env:
            raw = str(env[key] or "")
            break
    if not raw:
        return False
    for entry in re.split(r"[,\s]+", raw.strip()):
        if not entry:
            continue
        if entry == "*":
            return True
        candidate = entry
        if "://" in candidate:
            candidate = urllib.parse.urlparse(candidate).netloc \
                or candidate.split("://", 1)[1]
        candidate = candidate.split("/", 1)[0] \
            if "/" not in candidate or _literal_ip(
                candidate.split("/", 1)[0]) is None \
            else candidate
        # CIDR entry: matches a literal-IP target inside it.
        if "/" in candidate and literal is not None:
            try:
                network = ipaddress.ip_network(candidate,
                                               strict=False)
            except ValueError:
                network = None
            if network is not None \
                    and literal.version == network.version \
                    and literal in network:
                return True
            continue
        entry_host, entry_port = candidate, None
        if candidate.startswith("[") and "]" in candidate:
            entry_host = candidate[1:candidate.index("]")]
            rest = candidate[candidate.index("]") + 1:]
            if rest.startswith(":") and rest[1:].isdigit():
                entry_port = int(rest[1:])
        elif candidate.count(":") == 1:
            name, _sep, digits = candidate.rpartition(":")
            if digits.isdigit():
                entry_host, entry_port = name, int(digits)
        entry_host = _normalized_host(entry_host).lstrip(".")
        if entry_host.startswith("*."):
            entry_host = entry_host[2:]
        if not entry_host:
            continue
        if entry_port is not None and entry_port != port:
            continue
        if normalized == entry_host \
                or normalized.endswith("." + entry_host):
            return True
    return False


def _env_proxy_config(scheme: str, host: str, port: int,
                      environ=None):
    """Proxy config for one target, or None for a direct fetch
    (no env proxy, or NO_PROXY/loopback bypass)."""
    if _no_proxy_bypass(host, port, environ):
        return None
    raw = _env_proxy_raw(scheme, environ)
    if not raw:
        return None
    return _parse_env_proxy(raw)


def _proxy_would_be_used(url: str) -> bool:
    try:
        parts = urllib.parse.urlparse(url)
        scheme = parts.scheme.lower()
        port = parts.port or (443 if scheme == "https" else 80)
        return _env_proxy_config(
            scheme, parts.hostname or "", port) is not None
    except (ValueError, AttributeError):
        return False


def _split_url_userinfo(url: str):
    """(clean_url, Authorization header value or None).

    urllib does not turn http://user:pass@host/ into Basic auth (it
    sends the userinfo as part of the Host and the request dies), so
    extract it ourselves; the clean URL is what gets fetched and
    recorded."""
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return url, None
    if not parts.netloc or "@" not in parts.netloc:
        return url, None
    user = urllib.parse.unquote(parts.username or "")
    password = urllib.parse.unquote(parts.password or "")
    clean = urllib.parse.urlunparse(
        parts._replace(netloc=_url_netloc(parts)))
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return clean, f"Basic {token}"


def _collect_url_secrets(url) -> list:
    """Secret values carried by a URL: userinfo and sensitive
    query/fragment parameter values. The username counts too:
    token-in-username userinfo (http://<token>@host/) echoed by
    the server rode into the body excerpt unscrubbed."""
    if not isinstance(url, str):
        return []
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return []
    secrets = [value for value in (parts.username, parts.password)
               if value]
    for match in _PATH_PARAM_RE.finditer(parts.path):
        if match.group(3) and _is_sensitive_param(match.group(2)):
            secrets.append(match.group(3))
    for part in re.split(r"[&;]", parts.params):
        name, sep, value = part.partition("=")
        if sep and value and _is_sensitive_param(name):
            secrets.append(value)
    for param_string in (parts.query, parts.fragment):
        for part in re.split(r"[&;]", param_string):
            name, sep, value = part.partition("=")
            if sep and value and _is_sensitive_param(name):
                secrets.append(value)
    return secrets


def _collect_header_secrets(headers) -> list:
    """Secret values carried by sensitive request headers, including
    the parts a server echoes on their own: the token after
    "Bearer", each Cookie pair's value, and the password inside a
    Basic credential. Scrubbing only the whole header value left
    "token is <secret>" echoes in the shared receipt."""
    secrets = []
    for name, value in (headers or {}).items():
        if not isinstance(value, str) or not _is_sensitive_header(name):
            continue
        secrets.append(value)
        if name.lower() == "cookie":
            for pair in value.split(";"):
                _k, sep, val = pair.partition("=")
                if sep and val.strip():
                    secrets.append(val.strip())
            continue
        scheme, sep, rest = value.partition(" ")
        if sep and rest.strip():
            secrets.append(rest.strip())
            if scheme.lower() == "basic":
                try:
                    decoded = base64.b64decode(
                        rest.strip(), validate=True).decode(
                            "utf-8", "replace")
                except Exception:
                    decoded = ""
                _user, colon, password = decoded.partition(":")
                if colon and password:
                    secrets.append(password)
        _k, eq, val = value.partition("=")
        if eq and val.strip():
            secrets.append(val.strip())
        # Digest-style parameters (response="<hash>", nonce="…"):
        # a server echoing just the hash leaked it past the
        # whole-value and first-= scrubs.
        secrets.extend(re.findall(r'="([^"]+)"', value))
    return secrets


def _collect_set_cookie_secrets(values) -> list:
    """Values from Set-Cookie response headers: a session cookie the
    server set (and maybe printed into its own body) is a live
    credential and must not land in the shared receipt."""
    secrets = []
    for value in values or []:
        first = str(value).split(";", 1)[0]
        _k, sep, val = first.partition("=")
        if sep and val.strip():
            secrets.append(val.strip().strip('"'))
    return secrets


def _scrub_secret_values(text: str, secrets) -> str:
    """Replace known credential values (e.g. an Authorization header
    a server echoed into its body) before text lands in evidence.
    Every recognisable form counts, case-insensitively: raw,
    percent-encoded/decoded, base64/hex and other encodings,
    repr-escaped, reversed/separator-joined, and long partial
    slices (a command printing base64 or the first 16 chars of
    its env secret carried it past the exact-value replace)."""
    if not isinstance(text, str) or not text or not secrets:
        return text
    from .strength import scrub_known_secret_text
    return scrub_known_secret_text(text, secrets)


def _credential_values_in(value, _budget=None) -> list:
    """String values sitting under credential-named keys anywhere
    in a parsed structure, bounded. The same value duplicated
    under an innocent key ({"api_key": X, "nested": {"x": X}})
    is the same secret: masking only the credential-named copy
    left the duplicate verbatim in evidence/failures."""
    values = []
    if _budget is None:
        _budget = [20000]
    stack = [(value, False)]
    seen = set()
    while stack and _budget[0] > 0 and len(values) < 256:
        item, sensitive = stack.pop()
        _budget[0] -= 1
        if sensitive and isinstance(item, str) and len(item) >= 6:
            if item not in values:
                values.append(item)
            continue
        if isinstance(item, dict):
            if id(item) in seen:
                continue
            seen.add(id(item))
            for key, child in list(item.items())[:_budget[0]]:
                stack.append((child, sensitive
                              or _is_credential_name(key)))
        elif isinstance(item, (list, tuple)):
            if id(item) in seen:
                continue
            seen.add(id(item))
            stack.extend((child, sensitive)
                         for child in item[:_budget[0]])
    return values


def _scrub_obj_secret_values(obj, secrets, _depth=0, _seen=None,
                             _scrubber=None):
    """Copy with known secret forms scrubbed from every string
    (keys included); containers/numbers pass through."""
    if not secrets:
        return obj
    if _scrubber is None:
        from .strength import make_secret_scrubber
        _scrubber = make_secret_scrubber(secrets)
        _seen = set()
    if isinstance(obj, str):
        return _scrubber(obj)
    if _depth > 55 or not isinstance(obj, (dict, list, tuple)):
        return obj
    if id(obj) in _seen:
        return obj
    _seen = _seen | {id(obj)}
    if isinstance(obj, dict):
        return {_scrub_obj_secret_values(k, secrets, _depth + 1,
                                         _seen, _scrubber)
                if isinstance(k, str) else k:
                _scrub_obj_secret_values(v, secrets, _depth + 1,
                                         _seen, _scrubber)
                for k, v in obj.items()}
    return [_scrub_obj_secret_values(v, secrets, _depth + 1,
                                     _seen, _scrubber)
            for v in obj]


def _labelled_values_in_text(text: str) -> list:
    """Labelled credential values in a document/data text, for
    scrubbing bare repeats in its excerpt/failures. Head+tail
    scan, bounded: a label buried in the middle of a huge file
    still redacts at its own occurrence in any excerpt that
    reaches it; only a bare repeat in the excerpt could survive
    that residual."""
    from .strength import labelled_secret_values
    if len(text) <= 2_000_000:
        return labelled_secret_values(text)
    values = labelled_secret_values(text[:1_000_000])
    for value in labelled_secret_values(text[-1_000_000:]):
        if value not in values:
            values.append(value)
    return values


def _scrub_url_secrets(text: str, url) -> str:
    """Remove a URL's secrets (userinfo password and sensitive
    query/fragment parameter values, raw and percent-decoded forms)
    from an error string that may quote the URL back."""
    return _scrub_secret_values(text, _collect_url_secrets(url))


# Credential-name verdicts repeat constantly (every key of every
# row/object a mask or type check walks); the word-part regex walk
# per occurrence cost more than the masking it guarded.
_CREDENTIAL_NAME_CACHE: dict = {}
_CREDENTIAL_NAME_LOCK = threading.Lock()
# Necessary-condition hint for an ASCII credential name: every
# sensitive word/joined/pair form in strength contains one of
# these substrings once leet digits and @/$ are folded the same
# way _is_sensitive_key folds them, so a name with no hint cannot
# be sensitive. Heterogeneous data (50k distinct keys in one row)
# paid the full word-part walk per key -- ~6s -- for names like
# "k12345" that no credential label resembles. Non-ASCII names
# skip the filter: confusable/fullwidth spellings fold there.
_CREDENTIAL_HINT_RE = re.compile(
    r"token|secret|pass|pwd|auth|cred|session|cookie|signature|"
    r"private|otp|totp|mfa|pin|cvv|ssn|mnemonic|dsn|key|jwt|"
    r"bearer|database|connection|connstring|seed|recovery|backup")
_CREDENTIAL_LEET = str.maketrans(
    {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t",
     "@": "a", "$": "s"})


def _is_credential_name(name) -> bool:
    """Credential-named field/column/key (word-part matching, so
    author/monkey are not credentials). A bare "key" is excluded:
    it is as often a field name as a credential, matching the
    receipt evidence masking in report."""
    if not isinstance(name, str) or name.lower() == "key":
        return False
    with _CREDENTIAL_NAME_LOCK:
        hit = _CREDENTIAL_NAME_CACHE.get(name)
    if hit is not None:
        return hit
    if name.isascii() and not _CREDENTIAL_HINT_RE.search(
            name.lower().translate(_CREDENTIAL_LEET)):
        verdict = False
    else:
        from .strength import _is_sensitive_key
        verdict = _is_sensitive_key(name)
    with _CREDENTIAL_NAME_LOCK:
        if len(_CREDENTIAL_NAME_CACHE) > 4096:
            _CREDENTIAL_NAME_CACHE.clear()
        _CREDENTIAL_NAME_CACHE[name] = verdict
    return verdict


class _TruncatedList(list):
    """Masked list collapsed past the node budget; len() still
    reports the true length so evidence previews ("length",
    "<+N items>") describe the real value, not the collapse."""

    _true_length = 0

    def __len__(self):
        return self._true_length


class _TruncatedDict(dict):
    _true_length = 0

    def __len__(self):
        return self._true_length


def _mask_credential_values(value, sensitive: bool = False,
                            _depth: int = 0, _budget=None):
    """Copy with values under credential-named keys masked.

    A json check addressing a credential field recorded the actual
    value verbatim in evidence and in the mismatch failure, so the
    shared receipt carried the secret the claim was probing. Any
    type masks, not just strings: a numeric PIN or a list under
    "password" is the secret too (only None, which carries
    nothing, stays). The walk is node/depth bounded like
    _evidence_value: a huge document becomes placeholders past
    the budget instead of a second full copy."""
    if sensitive and value is not None:
        return "***"
    if _budget is None:
        _budget = [600]
        # Two-pass: a credential value duplicated under an
        # innocent key in the same structure scrubs there too.
        secrets = _credential_values_in(value)
        if secrets:
            masked = _mask_credential_values(
                value, sensitive, _depth, _budget)
            return _scrub_obj_secret_values(masked, secrets)
    if _depth > 55 and isinstance(value, (dict, list, tuple)):
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            _budget[0] -= 1
            if _budget[0] < 0:
                # Collapse the remainder into ONE marker and stop:
                # a placeholder per remaining item rebuilt the
                # huge container the budget exists to avoid (a
                # 100k-item value masked to a 100k-item list of
                # "[truncated]"), and every consumer truncates the
                # preview to its first few entries anyway.
                out.setdefault("[truncated]", "[truncated]")
                collapsed = _TruncatedDict(out)
                collapsed._true_length = len(value)
                return collapsed
            out[key] = _mask_credential_values(
                item, sensitive or _is_credential_name(key),
                _depth + 1, _budget)
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            _budget[0] -= 1
            if _budget[0] < 0:
                out.append("[truncated]")
                collapsed = _TruncatedList(out)
                collapsed._true_length = len(value)
                return collapsed
            out.append(_mask_credential_values(
                item, sensitive, _depth + 1, _budget))
        return out
    return value


def _env_secret_values(claim_env) -> list:
    """Exact values command output must never echo into a receipt.

    Labelled patterns are scrubbed at the report choke point, but
    a command printing its claim-supplied env value (or a
    credential-named variable inherited from the verifier's own
    environment) emits the bare value with no label to match, and
    it rode verbatim into --json/JUnit/bundle evidence. MCP
    already exact-scrubs these; the CLI path now matches for
    credential-named variables. A non-credential env value a
    command prints stays in the recorded output (it is ordinary
    evidence, like author/monkey assignments). Length >= 8 so
    short values like "true" never mangle recorded output."""
    from .strength import _is_sensitive_key
    values = set()
    for key, value in (claim_env or {}).items():
        # A claim explicitly setting SHOWPROOF_CHAIN_KEY gets its
        # own value, which is not the verifier's secret.
        if str(key) == "SHOWPROOF_CHAIN_KEY":
            continue
        if value is not None and len(str(value)) >= 8 \
                and _is_sensitive_key(str(key)):
            values.add(str(value))
    for key, value in os.environ.items():
        if len(value) >= 8 and _is_sensitive_key(key):
            values.add(value)
    return sorted(values, key=len, reverse=True)
