"""The url check runner and its HTTP transport.

Extracted mechanically from checks.py: _check_url, the redirect /
cookie / proxy-aware opener stack, response framing and header
judging, charset/body decoding, header/JSON assertions, and
_friendly_request_error (shared with the screenshot probe).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_url`, `checks._web_opener`, ...)
keep working and keep naming the same objects. This module
imports only the standard library plus .checks_core,
.checks_network and .checks_text at top level, so there is no
import cycle. New code should import from here directly.
Monkeypatch where a name is looked up: _check_url resolves
_resolve_public_addresses in this module (imported from
checks_network), so patches aimed at that caller belong here,
not on checks; patching checks.socket.getaddrinfo still works,
as socket is the shared standard-library module object.
"""

from __future__ import annotations

import base64
import codecs
import html as _html
import http.client
import http.cookiejar
import json
import math
import os
import re
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib

from .checks_core import (
    _MISSING,
    _TRUNC,
    _evidence_value,
    _json_equal,
    _json_lookup,
    _loads_strict,
    _mask_secret_shaped,
    _mask_secret_shaped_text,
    _split_json_key,
)
from .checks_network import (
    _SafeNetworkBlocked,
    _collect_header_secrets,
    _collect_set_cookie_secrets,
    _collect_url_secrets,
    _credential_values_in,
    _env_proxy_config,
    _evidence_text,
    _is_credential_name,
    _is_sensitive_header,
    _literal_ip,
    _normalize_web_url,
    _normalized_host,
    _proxy_secrets,
    _proxy_would_be_used,
    _redact_url,
    _resolve_public_addresses,
    _scrub_obj_secret_values,
    _scrub_secret_values,
    _split_url_userinfo,
    _web_target_error,
    safe_mode_url_block_reason,
)
from .checks_text import (
    _as_list,
    _contains_failures,
    _search_norms,
    _short_repr,
)


def _friendly_request_error(message: str) -> str:
    """urllib's raw wrapping, translated into the fix.

    A first web claim against a server nobody started read
    ``request failed: <urlopen error [Errno 111] Connection
    refused>`` — true, and useless to a newcomer who does not know
    the server must already be running (showproof fetches, it does
    not start your app). Name the likely cause and next step for
    the common network failures; anything unrecognised passes
    through unchanged."""
    low = message.lower()
    if "connection refused" in low or "errno 111" in low \
            or "errno 61" in low or "winerror 10061" in low:
        return ("connection refused — nothing is listening there; "
                "start the server first (showproof fetches the "
                "page, it does not start your app), then re-run")
    if "name or service not known" in low \
            or "nodename nor servname" in low \
            or "temporary failure in name resolution" in low \
            or "getaddrinfo failed" in low:
        return ("host name does not resolve — check the url's "
                "host spelling and that DNS/network is up")
    if "timed out" in low or "timeout" in low:
        return ("request timed out — the server is too slow or "
                "not answering; check it is up, or raise the "
                "check's timeout")
    if "certificate" in low or "ssl" in low or "tls" in low:
        return (f"TLS/certificate error ({message}) — check the "
                f"certificate, or use http:// for a local dev "
                f"server")
    if "connection reset" in low or "errno 104" in low:
        return ("connection reset by the server — it closed the "
                "connection mid-request; check its logs")
    return message


# ----------------------------------------------------------------- url ---

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so expect_status can assert the 3xx itself."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _origin(url: str):
    try:
        parts = urllib.parse.urlparse(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if port is None:
        port = 443 if scheme == "https" else 80
    host = (parts.hostname or "").lower()
    if host and not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            pass
    return scheme, host, port


_HOP_BY_HOP_HEADERS = frozenset({
    "host", "connection", "proxy-connection", "keep-alive", "te",
    "trailer", "upgrade", "proxy-authorization"})


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http/https: a 302 to file:///etc/...
    must not turn a url check into a local-file read.

    urllib copies every request header onto the redirected request,
    so Authorization/Cookie/API-key headers would leak to whatever
    origin a redirect points at. Strip sensitive headers when the
    origin changes (scheme/host/port — an https->http downgrade
    included); same-origin redirects keep them, so an auth-wall
    flow still works. Hop-by-hop headers (Host above all: a copied
    Host names the previous origin to the next one) are stripped on
    every redirect and regenerated for the new URL. Userinfo in the
    redirect target becomes its own Basic auth instead of breaking
    the Host header. Each followed hop is appended to `chain` (when
    given) so evidence can show the path taken, downgrades included.
    """
    def __init__(self, chain=None, secret_sink=None):
        super().__init__()
        self._chain = chain
        self._secret_sink = secret_sink

    def http_error_302(self, req, fp, code, msg, headers):
        # Inspect the raw Location before urllib quotes/joins it: a
        # backslash or tab is a path character to urllib but a
        # separator (or stripped) to a browser, so "/\\evil.example/"
        # is same-origin here and cross-origin in Chromium — the
        # probe and the screenshot would judge different pages.
        if _response_malformed_headers(fp):
            # A malformed line truncated the header block: the
            # Location/Set-Cookie judged may not be the ones
            # served (or a later one was dropped entirely).
            raise urllib.error.URLError(
                "redirect response carries a malformed header "
                "line; its headers cannot be verified")
        if headers is not None:
            locations = []
            for name in ("Location", "URI"):
                for value in headers.get_all(name) or []:
                    locations.append(value)
                    if "\\" in value or any(
                            ch in value for ch in "\t\r\n"):
                        raise urllib.error.URLError(
                            "redirect Location with backslash/control "
                            f"characters refused: "
                            f"{_short_repr(_redact_url(value))}")
                    stripped = value.strip()
                    if re.match(r"https?:(?!//)", stripped,
                                re.IGNORECASE) \
                            or re.match(r"https?:///", stripped,
                                        re.IGNORECASE) \
                            or stripped.startswith("///"):
                        # "http:host/path", "http:///path" and
                        # "///host/path": a browser's URL parser
                        # reads host/path as the authority (a
                        # different origin, credentials stripped),
                        # urllib joins it as a same-origin path
                        # (credentials kept) — the two fetch
                        # different pages, so refuse the form.
                        raise urllib.error.URLError(
                            "redirect Location with ambiguous "
                            "scheme/slash form refused: "
                            f"{_short_repr(_redact_url(value))}")
            if len({v.strip() for v in locations}) > 1:
                # Duplicate differing Location headers: urllib takes
                # the first, other clients combine or take another —
                # which target was "the" redirect is ambiguous, so
                # following one silently proves the wrong page.
                raise urllib.error.URLError(
                    "redirect response carries conflicting Location "
                    "headers; target cannot be verified: "
                    + _short_repr([_redact_url(v)
                                   for v in locations]))
            if self._secret_sink is not None:
                for value in headers.get_all("Set-Cookie") or []:
                    self._secret_sink.extend(
                        _collect_set_cookie_secrets([value]))
            for name in ("Location", "URI"):
                values = headers.get_all(name) or []
                # Browsers strip leading/trailing spaces from the
                # Location value; urllib quotes a trailing space
                # into the path ("/target  " -> /target%20%20, a
                # different page that usually 404s).
                if values and len({v.strip() for v in values}) == 1 \
                        and any(v != v.strip() for v in values):
                    del headers[name]
                    headers[name] = values[0].strip()
        # Follow it ourselves instead of super(): urllib drains
        # the redirect body with an unbounded fp.read() before
        # following, so a 302 carrying an 8MB (or endless, or
        # trickling) body held the check to the total deadline
        # -- or filled memory inside it -- for a body nobody
        # judges. Each hop is a fresh Connection: close request
        # and a browser cancels the redirect body, so close it
        # unread and fetch the target. The join/quote/loop
        # bookkeeping below mirrors urllib's exactly.
        if headers is not None and "location" in headers:
            newurl = headers["location"]
        elif headers is not None and "uri" in headers:
            newurl = headers["uri"]
        else:
            return None
        urlparts = urllib.parse.urlparse(newurl)
        if urlparts.scheme not in ("http", "https", "ftp", ""):
            raise urllib.error.HTTPError(
                newurl, code,
                f"{msg} - Redirection to url '{newurl}' is not "
                f"allowed", headers, fp)
        if not urlparts.path and urlparts.netloc:
            urlparts = urlparts._replace(path="/")
            newurl = urllib.parse.urlunparse(urlparts)
        newurl = urllib.parse.quote(
            newurl, encoding="iso-8859-1",
            safe="!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        try:
            new = self.redirect_request(req, fp, code, msg,
                                        headers, newurl)
        except urllib.error.HTTPError:
            raise  # its body is read (capped) by the caller
        except Exception:
            try:
                fp.close()
            except Exception:
                pass
            raise
        if new is None:
            return None
        if hasattr(req, "redirect_dict"):
            visited = new.redirect_dict = req.redirect_dict
            if visited.get(newurl, 0) >= self.max_repeats \
                    or len(visited) >= self.max_redirections:
                raise urllib.error.HTTPError(
                    req.full_url, code, self.inf_msg + msg,
                    headers, fp)
        else:
            visited = new.redirect_dict = req.redirect_dict = {}
        visited[newurl] = visited.get(newurl, 0) + 1
        try:
            fp.close()
        except Exception:
            pass
        return self.parent.open(new, timeout=req.timeout)

    # 301/303/307/308 all funnel through http_error_302 in urllib.
    http_error_301 = http_error_303 = http_error_307 = \
        http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Fragment inheritance (fetch spec): a Location with no
        # fragment of its own inherits the request URL's, so an
        # SPA hash route survives the redirect in a browser.
        # urllib drops it, so final_url/chain recorded a URL the
        # visitor never lands on.
        raw_location = None
        if headers is not None:
            raw_location = headers.get("Location") \
                or headers.get("URI")
        if raw_location is not None and "#" not in raw_location \
                and "#" not in newurl:
            fragment = urllib.parse.urlparse(req.full_url).fragment
            if fragment:
                newurl = newurl + "#" + fragment
        if not re.match(r"https?://", newurl, re.IGNORECASE):
            raise urllib.error.URLError(
                "redirect to non-http(s) URL refused: "
                f"{_short_repr(_redact_url(newurl))}")
        target_error = _web_target_error(newurl)
        if target_error:
            raise urllib.error.URLError(
                f"redirect target refused ({target_error}): "
                f"{_short_repr(_redact_url(newurl))}")
        # Loop/hop-overflow pre-check, mirroring urllib's counts:
        # urllib checks AFTER redirect_request returns, so the
        # refused hop had already been appended to the evidence
        # chain — the receipt claimed a hop that was never taken.
        visited = getattr(req, "redirect_dict", {})
        if visited.get(newurl, 0) >= self.max_repeats \
                or len(visited) >= self.max_redirections:
            raise urllib.error.HTTPError(
                req.full_url, code, self.inf_msg + msg, headers, fp)
        clean, auth = _split_url_userinfo(newurl)
        clean = _normalize_web_url(clean)
        # Method rewriting (fetch-spec HTTP-redirect): 303 turns
        # anything but GET/HEAD into GET; 301/302 turn POST into
        # GET; every other combination preserves the method —
        # 307/308 by definition. urllib's redirect_request raises
        # HTTPError for any non-GET/HEAD/POST method, so a PUT
        # check answered 307/308 (or 301/302/303) was never
        # followed and failed as a phantom "loop or too many
        # redirects". Build the request ourselves instead. This
        # check sends no body, so there is nothing to replay.
        old_method = req.get_method()
        if code == 303 and old_method not in ("GET", "HEAD"):
            new_method = "GET"
        elif code in (301, 302) and old_method == "POST":
            new_method = "GET"
        else:
            new_method = old_method
        new_headers = {
            k: v for k, v in req.headers.items()
            if new_method == old_method
            or k.lower() not in ("content-length", "content-type")}
        new_req = urllib.request.Request(
            clean.replace(" ", "%20"), headers=new_headers,
            method=new_method, origin_req_host=req.origin_req_host,
            unverifiable=True)
        new_req.unredirected_hdrs = dict(req.unredirected_hdrs)
        cross_origin = _origin(req.full_url) != _origin(clean)
        for store in (new_req.headers, new_req.unredirected_hdrs):
            for name in [k for k in store
                         if k.lower() in _HOP_BY_HOP_HEADERS
                         or (cross_origin
                             and _is_sensitive_header(k))]:
                del store[name]
        if auth:
            new_req.headers["Authorization"] = auth
        if self._secret_sink is not None:
            # Credentials minted by the redirect itself (userinfo,
            # ?api_key= in the target) must be scrubbed if the final
            # page echoes them back into the receipt.
            self._secret_sink.extend(_collect_url_secrets(newurl))
            if auth:
                self._secret_sink.extend(
                    _collect_header_secrets({"Authorization": auth}))
        if self._chain is not None:
            shown_to = clean
            if auth:
                # The hop was fetched with redirect-minted Basic
                # auth; the chain showed the bare clean URL, so
                # the receipt hid that the landing page was
                # authenticated (the claimed URL's userinfo is
                # disclosed as ***@ in evidence url the same way).
                _shown = urllib.parse.urlparse(clean)
                shown_to = urllib.parse.urlunparse(_shown._replace(
                    netloc="***@" + _shown.netloc))
            self._chain.append({
                "status": code,
                "from": _redact_url(req.full_url),
                "to": _redact_url(shown_to)})
        return new_req


class _WebResponse(http.client.HTTPResponse):
    """Skip informational 1xx responses: http.client only skips
    100, so a site sending Early Hints (103) — or any other 1xx a
    proxy emits — judged as that status with the real response as
    its body. 101 stays final (protocol switch). The cap keeps a
    server streaming informational responses forever bounded by
    the check's total deadline, not by an arbitrary six.

    Also records the raw header lines: http.client's parser
    silently drops a malformed header line (space before the
    colon, no colon at all) AND every header after it, so
    "Content-Encoding : gzip" handed back the raw gzip body and
    not_contains passed over the compressed text, and a
    not_expect_headers claim passed over a header sent after the
    garbage line. `malformed_headers` flags that so callers fail
    closed instead of judging a truncated header block.

    Chunked trailers are recorded in `trailers` instead of
    discarded: http.client throws them away, so an
    X-Powered-By sent as a trailer passed not_expect_headers
    and an expect_headers for it read "absent" — the judged
    headers were not the served headers. A malformed trailer
    line flags malformed_headers the same way."""
    malformed_headers = False
    trailers = ()

    def _read_and_discard_trailer(self):
        trailers = []
        for _ in range(101):
            line = self.fp.readline(65537)
            if len(line) > 65536:
                raise http.client.LineTooLong("trailer line")
            if not line or line in (b"\r\n", b"\n"):
                self.trailers = trailers
                return
            stripped = line.rstrip(b"\r\n")
            if any((byte < 32 and byte != 9) or byte == 127
                   for byte in stripped):
                self.malformed_headers = True
                continue
            if stripped[:1] in (b" ", b"\t"):
                if not trailers:
                    self.malformed_headers = True
                else:
                    name, value = trailers[-1]
                    trailers[-1] = (
                        name, value + " "
                        + stripped.decode("latin-1").strip())
                continue
            match = _HEADER_LINE_RE.match(stripped)
            if not match:
                self.malformed_headers = True
                continue
            name = stripped[:match.end() - 1].decode("latin-1")
            value = stripped[match.end():].decode(
                "latin-1").strip()
            trailers.append((name, value))
        # More trailer lines than any honest response carries:
        # the rest is unread, so the headers cannot be verified.
        self.malformed_headers = True
        self.trailers = trailers

    def begin(self):
        self.trailers = []
        if not isinstance(self.fp, _HeaderRecordingReader):
            self.fp = _HeaderRecordingReader(self.fp)
        reader = self.fp
        for _ in range(32):
            self.headers = None
            reader.lines = []
            reader.recording = True
            try:
                super().begin()
            finally:
                # Local, not self.fp: _read_status nulls self.fp
                # when it raises BadStatusLine.
                reader.recording = False
            if _header_lines_malformed(reader.lines):
                self.malformed_headers = True
            if not 100 <= self.status < 200 or self.status == 101:
                return
        # 32 informational responses and still no final one:
        # falling through judged the 32nd 103 as the response,
        # so expect_status: 103 PASSed a page that never
        # arrived (the remaining 1xx/final bytes were its
        # "body"). A 1xx is never final (101 aside); fail
        # closed instead of vouching for an interim status.
        raise http.client.HTTPException(
            "too many informational (1xx) responses; no final "
            "response was received")


class _HeaderRecordingReader:
    """Buffered-reader delegate recording lines read while
    `recording` (the status/header block in begin()); body reads
    pass through unrecorded."""

    def __init__(self, fp):
        self._fp = fp
        self.lines = []
        self.recording = False

    def readline(self, size=-1):
        line = self._fp.readline(size)
        if self.recording:
            self.lines.append(line)
        return line

    def __getattr__(self, name):
        return getattr(self._fp, name)


_HEADER_LINE_RE = re.compile(
    rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+:")


def _header_lines_malformed(lines) -> bool:
    seen_header = False
    for raw in lines:
        line = raw.rstrip(b"\r\n")
        if any((byte < 32 and byte != 9) or byte == 127
               for byte in line):
            # Control bytes in a status/header line (NUL, VT,
            # a bare CR splitting one header into two): the
            # email parser tolerates or re-splits them, browsers
            # reject the response — judged != served. Obs-text
            # (>= 0x80) and HTAB stay legal.
            return True
        if not line:
            seen_header = False
            continue
        if line.startswith(b"HTTP/"):
            seen_header = False
            continue
        if line[:1] in (b" ", b"\t"):
            # Obs-fold continuation: only meaningful after a
            # header line; a leading fold is garbage the parser
            # drops along with the rest of the block.
            if not seen_header:
                return True
            continue
        if not _HEADER_LINE_RE.match(line):
            return True
        seen_header = True
    return False


def _response_malformed_headers(resp) -> bool:
    seen = set()
    obj = resp
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        if getattr(obj, "malformed_headers", False):
            return True
        obj = getattr(obj, "fp", None)
    return False


def _response_trailers(resp) -> list:
    """Chunked trailer (name, value) pairs recorded by
    _WebResponse, walking the HTTPError fp chain like
    _response_malformed_headers."""
    seen = set()
    obj = resp
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        trailers = getattr(obj, "trailers", None)
        if trailers:
            return list(trailers)
        obj = getattr(obj, "fp", None)
    return []


def _tracking_connection(base, registry, safe_network=False,
                         tls_hostname=None,
                         proxy_tls_hostname=None,
                         via_proxy=False):
    """HTTP(S)Connection subclass registering its socket in
    `registry`, so a total-deadline expiry can shut the socket down
    even while headers are still dripping in (before any response
    object exists to close).

    safe_network (--no-commands) additionally pins the connection
    to a validated public address: resolve, refuse if ANY answer
    is non-public, then connect to that exact address -- never
    re-resolving, so DNS rebinding cannot swap the target between
    validation and connect. Host/SNI/certificate hostname still
    use the claimed name. When an environment proxy carries the
    fetch, _EnvProxyHandler has already validated and pinned the
    target the same way (the proxy is asked for that address);
    via_proxy then means self.host is the operator's proxy, not
    the claim target, so it is connected to as configured.

    TLS server_hostname is always the claimed target hostname
    (tls_hostname, else the CONNECT tunnel host), never the
    proxy's: wrapping with the proxy name sent the wrong SNI and
    verified the certificate against the proxy, which broke every
    https fetch through a proxy (TLS EOF / name mismatch) on
    networks where direct egress is blocked. An https-scheme
    proxy gets its own TLS layer first, named for the proxy."""
    class _Conn(base):
        response_class = _WebResponse

        def _connect_pinned(self):
            if self._tunnel_host and not via_proxy:
                raise _SafeNetworkBlocked(
                    "blocked by --no-commands: safe mode does not "
                    "fetch through a proxy that chooses the target "
                    "itself")
            last_error = None
            for family, sockaddr in _resolve_public_addresses(
                    self.host, self.port):
                sock = socket.socket(family, socket.SOCK_STREAM)
                registry.add(sock)
                try:
                    if self.timeout is not \
                            socket._GLOBAL_DEFAULT_TIMEOUT:
                        sock.settimeout(self.timeout)
                    if self.source_address:
                        sock.bind(self.source_address)
                    sock.connect(sockaddr)
                except OSError as exc:
                    last_error = exc
                    registry.discard(sock)
                    sock.close()
                    continue
                self.sock = sock
                return
            raise last_error or urllib.error.URLError(
                f"could not connect to {self.host!r}")

        def connect(self):
            if safe_network and not via_proxy:
                self._connect_pinned()
                if base is http.client.HTTPSConnection:
                    self.sock = self._context.wrap_socket(
                        self.sock,
                        server_hostname=tls_hostname or self.host)
                    registry.add(self.sock)
                return
            # Register the raw socket before any TLS handshake:
            # a handshake drip otherwise has no socket to shut
            # down and the fetch thread leaks past the deadline.
            self.sock = self._create_connection(
                (self.host, self.port), self.timeout,
                self.source_address)
            registry.add(self.sock)
            if proxy_tls_hostname:
                context = getattr(self, "_context", None)
                if context is None:
                    import ssl
                    context = ssl.create_default_context()
                self.sock = context.wrap_socket(
                    self.sock,
                    server_hostname=proxy_tls_hostname)
                registry.add(self.sock)
            if self._tunnel_host:
                self._tunnel()
            if base is http.client.HTTPSConnection:
                self.sock = self._context.wrap_socket(
                    self.sock,
                    server_hostname=tls_hostname
                    or self._tunnel_host or self.host)
                registry.add(self.sock)

    return _Conn


def _request_proxy_attrs(req):
    return {
        "tls_hostname": getattr(req, "_showproof_tls_hostname",
                                None),
        "proxy_tls_hostname": getattr(
            req, "_showproof_proxy_tls_hostname", None),
        "via_proxy": bool(getattr(req, "_showproof_via_proxy",
                                  False)),
    }


class _TrackingHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, registry, safe_network=False):
        super().__init__()
        self._registry = registry
        self._safe_network = safe_network

    def http_open(self, req):
        return self.do_open(
            _tracking_connection(http.client.HTTPConnection,
                                 self._registry,
                                 self._safe_network,
                                 **_request_proxy_attrs(req)),
            req)


class _TrackingHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, registry, safe_network=False):
        super().__init__()
        self._registry = registry
        self._safe_network = safe_network

    def https_open(self, req):
        return self.do_open(
            _tracking_connection(http.client.HTTPSConnection,
                                 self._registry,
                                 self._safe_network,
                                 **_request_proxy_attrs(req)),
            req, context=self._context)


class _EnvProxyHandler(urllib.request.ProxyHandler):
    """Environment-proxy routing for url/citation fetches.

    Runs before the tracking handlers, rewrites the request to
    the operator's proxy (CONNECT tunnel for https, absolute-form
    for http), and returns None so the tracking handler performs
    the fetch with deadline socket registration. Direct fetches
    (no env proxy, NO_PROXY/loopback bypass) also return None
    untouched. A claim-supplied Proxy-Authorization is always
    dropped: proxy credentials come from the environment only,
    go only to the proxy, and never ride to the origin or across
    a redirect (it is hop-by-hop above).

    Safe mode: the target is resolved and validated locally and
    the proxy is asked for the pinned validated address, so the
    proxy cannot be used to reach a private target and DNS
    rebinding at the proxy cannot swap the target. Host, TLS SNI
    and certificate hostname remain the claimed name. A name with
    no locally-validated public address is refused before the
    proxy is contacted."""
    handler_order = 100

    def __init__(self, safe_network=False, secret_sink=None):
        # Not ProxyHandler.__init__: that binds http_open to a
        # fixed proxy dict read once from the environment. The
        # proxy decision here is per request (scheme, NO_PROXY,
        # redirect hops each re-decide).
        urllib.request.BaseHandler.__init__(self)
        self._safe_network = safe_network
        self._secret_sink = secret_sink

    def http_open(self, req):
        return self._route(req)

    def https_open(self, req):
        return self._route(req)

    def _route(self, req):
        for store in (req.headers, req.unredirected_hdrs):
            for name in [k for k in store
                         if k.lower() == "proxy-authorization"]:
                del store[name]
        parts = urllib.parse.urlparse(req.full_url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        host = parts.hostname
        try:
            port = parts.port or (443 if scheme == "https"
                                  else 80)
        except ValueError:
            return None
        try:
            config = _env_proxy_config(scheme, host, port)
        except ValueError as exc:
            raise urllib.error.URLError(str(exc))
        if config is None:
            return None
        if self._secret_sink is not None:
            self._secret_sink.extend(_proxy_secrets(config))
        if config["username"] is not None:
            user = urllib.parse.unquote(config["username"])
            password = urllib.parse.unquote(
                config["password"] or "")
            token = base64.b64encode(
                f"{user}:{password}".encode()).decode("ascii")
            req.add_header("Proxy-authorization",
                           f"Basic {token}")
        target_hostport = f"[{host}]:{port}" if ":" in host \
            else f"{host}:{port}"
        pinned_ip = None
        if self._safe_network:
            # Raises _SafeNetworkBlocked before any proxy
            # contact when every answer is not public.
            addresses = _resolve_public_addresses(host, port)
            pinned_ip = addresses[0][1][0]
        req._showproof_via_proxy = True
        req._showproof_tls_hostname = host
        if config["scheme"] == "https":
            req._showproof_proxy_tls_hostname = config["host"]
        if scheme == "https":
            req.set_proxy(config["hostport"], "https")
            if pinned_ip is not None:
                # CONNECT the validated address, not the name:
                # the proxy must not resolve (and possibly
                # rebind) the target itself. SNI/cert hostname
                # stay the claimed name via tls_hostname.
                req._tunnel_host = f"[{pinned_ip}]:{port}" \
                    if ":" in pinned_ip \
                    else f"{pinned_ip}:{port}"
        else:
            req.set_proxy(config["hostport"], "http")
            authority = target_hostport
            if pinned_ip is not None:
                authority = f"[{pinned_ip}]:{port}" \
                    if ":" in pinned_ip \
                    else f"{pinned_ip}:{port}"
            # Absolute-form without the fragment: stdlib copies
            # full_url into the selector, fragment included, and
            # a fragment credential must never be sent.
            path = parts.path or "/"
            req.selector = f"http://{authority}{path}"
            if parts.query:
                req.selector += "?" + parts.query
            if not any(k.lower() == "host" for k in req.headers) \
                    and not any(k.lower() == "host"
                                for k in req.unredirected_hdrs):
                req.add_header("Host", target_hostport)
        return None


class _BrowserCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    """Domain=localhost cookies must come back to localhost:
    stdlib's effective-host rule rewrites a dotless host to
    localhost.local, so a Domain=localhost cookie stored fine
    and was then never returned — an honest local login flow
    (302 + Domain=localhost + dashboard) failed here and works
    in every browser. A Domain naming the request host or a
    parent of it returns; anything else keeps stdlib's rules."""

    def set_ok_domain(self, cookie, request):
        # The set side of the same rule: on Python 3.10 stdlib
        # rejects Domain=.localhost (and Domain=localhost) from
        # localhost outright, so the cookie never reaches the
        # jar; 3.12 accepts it. A Domain naming the exact request
        # host is what browsers accept, on every version.
        if cookie.domain_specified:
            domain = (cookie.domain or "").strip(".").lower()
            host = (urllib.parse.urlparse(
                request.full_url).hostname or "").lower()
            if domain and domain == host:
                return True
        return super().set_ok_domain(cookie, request)

    def return_ok_domain(self, cookie, request):
        if cookie.domain_specified:
            domain = (cookie.domain or "").lstrip(".").lower()
            host = (urllib.parse.urlparse(
                request.full_url).hostname or "").lower()
            if domain and host and (
                    host == domain
                    or host.endswith("." + domain)):
                return True
        return super().return_ok_domain(cookie, request)

    def return_ok_secure(self, cookie, request):
        if cookie.secure \
                and request.type not in self.secure_protocols:
            # Loopback is a trustworthy origin: browsers accept
            # Secure cookies from http://localhost / 127.0.0.1
            # and send them back, so a local login flow setting
            # `sess=...; Secure` (or __Host- with Secure) worked
            # in every browser and failed here when stdlib's
            # https-only rule dropped the cookie on the redirect
            # to the dashboard. Any other http host keeps the
            # https-only rule.
            host = _normalized_host(urllib.parse.urlparse(
                request.full_url).hostname)
            if host == "localhost" or host.endswith(".localhost"):
                return True
            ip = _literal_ip(host)
            if ip is not None and ip.is_loopback:
                return True
        return super().return_ok_secure(cookie, request)


class _BrowserCookieJar(http.cookiejar.CookieJar):
    """CookieJar with the browser rules stdlib does not enforce:
    __Host- cookies require Secure + Path=/ + no Domain, __Secure-
    cookies require Secure, and a Domain attribute on an IP host
    must name that exact address (Domain=0.0.1 on 127.0.0.1 widened
    the scope). Without these a login flow that every browser
    rejects (session cookie dropped) passed here because the jar
    happily carried the cookie to the dashboard."""

    def __init__(self):
        super().__init__(policy=_BrowserCookiePolicy())

    def set_cookie(self, cookie):
        name = cookie.name or ""
        if name.startswith("__Secure-") and not cookie.secure:
            return
        if name.startswith("__Host-") and (
                not cookie.secure or cookie.path != "/"
                or cookie.domain_specified):
            return
        if cookie.domain_specified:
            domain = (cookie.domain or "").lstrip(".").lower()
            host = (getattr(self, "_request_host", "") or "").lower()
            if _literal_ip(host) is not None and domain != host:
                return
        super().set_cookie(cookie)

    def extract_cookies(self, response, request):
        self._request_host = urllib.parse.urlparse(
            request.full_url).hostname or ""
        try:
            # Invalid attributes are ignored by browsers, not
            # honoured: Path=admin (no leading slash) fell back
            # to the default path, Max-Age=abc left a session
            # cookie, Domain= left a host-only cookie — stdlib
            # stored all three in forms that were then never
            # returned, failing honest login flows. Rewrite the
            # Set-Cookie values the jar sees (the response
            # headers themselves stay untouched for evidence).
            headers = response.info() \
                if hasattr(response, "info") else None
            values = headers.get_all("Set-Cookie") \
                if headers is not None else None
            if values:
                rewritten = [_browser_cookie_header(value)
                             for value in values]
                if rewritten != list(values):
                    import email.message
                    message = email.message.Message()
                    for value in rewritten:
                        if value is not None:
                            message["Set-Cookie"] = value
                    for value in headers.get_all(
                            "Set-Cookie2") or []:
                        message["Set-Cookie2"] = value

                    class _Response:
                        def info(self):
                            return message
                    super().extract_cookies(_Response(), request)
                    return
            super().extract_cookies(response, request)
        finally:
            self._request_host = ""


def _browser_cookie_header(value: str):
    """One Set-Cookie value with browser-ignored attributes
    dropped, or None for a cookie a browser drops whole
    (empty name). A name-only pair is name with empty value."""
    parts = str(value).split(";")
    first = parts[0].strip()
    name, sep, _val = first.partition("=")
    if not name.strip():
        return None
    if not sep:
        first = name.strip() + "="
    # SameSite=None and Partitioned are Secure-only in every
    # browser (Partitioned also requires SameSite=None): a
    # session cookie set with either but no Secure is dropped
    # whole, so carrying it to the dashboard passed a login
    # flow no visitor completes. stdlib ignores both
    # attributes, so judge them here.
    attr_map = {}
    for attr in parts[1:]:
        attr_name, _eq, attr_value = attr.partition("=")
        attr_map.setdefault(attr_name.strip().lower(),
                            attr_value.strip())
    if attr_map.get("samesite", "").lower() == "none" \
            and "secure" not in attr_map:
        return None
    if "partitioned" in attr_map and (
            "secure" not in attr_map
            or attr_map.get("samesite", "").lower() != "none"):
        return None
    out = [first]
    for attr in parts[1:]:
        attr_name, _eq, attr_value = attr.partition("=")
        key = attr_name.strip().lower()
        attr_value = attr_value.strip()
        if key == "path" and not attr_value.startswith("/"):
            continue
        if key == "max-age" and not re.fullmatch(
                r"-?\d+", attr_value):
            continue
        if key == "domain":
            # Empty Domain is ignored (host-only cookie); a
            # trailing dot is canonicalized away, as in the
            # host itself.
            attr_value = attr_value.rstrip(".")
            if not attr_value:
                continue
            out.append(f" Domain={attr_value}")
            continue
        out.append(" " + attr.strip())
    return ";".join(out)


class _MergingCookieProcessor(urllib.request.HTTPCookieProcessor):
    """Cookie jar for redirect flows (login POST/GET -> 302 ->
    dashboard needs the session cookie the 302 set; without a jar
    that honest flow failed). A claim-supplied Cookie header is
    merged with jar cookies instead of blocking them (stdlib
    add_cookie_header skips the jar when a Cookie header exists);
    on a name clash the jar's fresher value wins. The jar itself
    enforces domain/path/secure scoping, so cookies never cross to
    an unrelated origin.

    Pairs the jar itself added on an earlier hop are remembered:
    the redirect handler copies the whole Cookie header onto the
    next request, so a cookie the server then deleted
    (Max-Age=0) or scoped to the previous path rode along as if
    claim-supplied. Stale jar pairs are dropped and the jar
    re-adds whatever is still valid for this request."""
    def __init__(self, cookiejar=None):
        super().__init__(cookiejar)
        self._jar_pairs = set()

    def http_request(self, request):
        manual = request.get_header("Cookie")
        if manual is None:
            super().http_request(request)
            jar = request.get_header("Cookie")
            if jar:
                self._jar_pairs.update(
                    pair.strip() for pair in jar.split(";")
                    if pair.strip())
            return request
        for store in (request.headers, request.unredirected_hdrs):
            for name in [k for k in store if k.lower() == "cookie"]:
                del store[name]
        super().http_request(request)
        jar = request.get_header("Cookie")
        for store in (request.headers, request.unredirected_hdrs):
            for name in [k for k in store if k.lower() == "cookie"]:
                del store[name]
        jar_names = {pair.split("=", 1)[0].strip()
                     for pair in jar.split(";")} if jar else set()
        kept = [pair.strip() for pair in manual.split(";")
                if pair.strip()
                and pair.strip() not in self._jar_pairs
                and pair.split("=", 1)[0].strip()
                not in jar_names]
        if jar:
            self._jar_pairs.update(
                pair.strip() for pair in jar.split(";")
                if pair.strip())
            manual = "; ".join(kept + [jar])
        else:
            manual = "; ".join(kept)
        if manual:
            request.add_header("Cookie", manual)
        return request

    https_request = http_request

    def http_error_302(self, req, fp, code, msg, headers):
        # The session cookie usually rides the redirect response
        # itself; extract it, then let the redirect handler (later
        # in the error chain) follow. Returning None continues it.
        self.cookiejar.extract_cookies(fp, req)
        return None

    http_error_301 = http_error_303 = http_error_307 = \
        http_error_308 = http_error_302


def _web_opener(follow, registry, chain=None, cookies=False,
                secret_sink=None, safe_network=False):
    # Environment proxy routing is ours, not build_opener's
    # default ProxyHandler: per-request NO_PROXY decisions,
    # ALL_PROXY fallback, safe-mode pinned targets, and proxy
    # credentials scrubbed via secret_sink. Being a ProxyHandler
    # subclass keeps build_opener from adding its own.
    handlers = [_EnvProxyHandler(safe_network, secret_sink)]
    if cookies:
        # First: same handler_order as the redirect handler, and
        # the error chain is stable-sorted, so the cookie processor
        # sees (and extracts from) redirect responses first.
        handlers.append(_MergingCookieProcessor(
            _BrowserCookieJar()))
    handlers += [_SafeRedirect(chain, secret_sink) if follow
                 else _NoRedirect(),
                 _TrackingHTTPHandler(registry, safe_network),
                 _TrackingHTTPSHandler(registry, safe_network)]
    return urllib.request.build_opener(*handlers)


def _shutdown_sockets(registry):
    for sock in list(registry):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


# WHATWG encoding labels, as an allowlist: a browser accepts
# exactly these labels (plus x-user-defined) and no others, and
# does not decode the label's nominal codec. iso-8859-1 /
# us-ascii / latin1 all mean windows-1252 (byte 0x80 is €,
# 0x93/0x94 curly quotes — Python's latin-1/ascii gave C1
# controls/replacement, so not_contains passed over text every
# visitor reads), shift_jis means the windows-31j superset
# (cp932), euc-kr means windows-949 (cp949), gb2312 means GBK,
# big5 means Big5-HKSCS. Anything off the list is unrecognized
# and sniffing continues: resolving labels through Python's
# codec registry instead honoured charset=utf-32 / cp037
# (EBCDIC) bodies no browser decodes that way, and crashed the
# check outright on charset=rot13/base64/hex ("not a text
# encoding" LookupError). "replacement" is the WHATWG
# replacement encoding (iso-2022-kr and friends): the decoder
# errors on the first byte, so the body reads as U+FFFD.
_CHARSET_LABEL_CODECS = {}
for _labels, _codec in (
        (("unicode-1-1-utf-8", "unicode11utf8", "unicode20utf8",
          "utf-8", "utf8", "x-unicode20utf8"), "utf-8"),
        (("866", "cp866", "csibm866", "ibm866"), "cp866"),
        (("iso-8859-1", "iso8859-1", "iso88591", "iso_8859-1",
          "iso_8859-1:1987", "iso8859", "latin1", "l1", "us-ascii",
          "ascii", "ansi_x3.4-1968", "csisolatin1", "iso-ir-100",
          "cp819", "ibm819", "windows-1252", "cp1252", "x-cp1252"),
         "windows-1252"),
        (("csisolatin2", "iso-8859-2", "iso8859-2", "iso88592",
          "iso_8859-2", "iso_8859-2:1987", "l2", "latin2"),
         "iso8859-2"),
        (("csisolatin3", "iso-8859-3", "iso8859-3", "iso88593",
          "iso_8859-3", "iso_8859-3:1988", "l3", "latin3"),
         "iso8859-3"),
        (("csisolatin4", "iso-8859-4", "iso8859-4", "iso88594",
          "iso_8859-4", "iso_8859-4:1988", "l4", "latin4"),
         "iso8859-4"),
        (("csisolatincyrillic", "cyrillic", "iso-8859-5",
          "iso8859-5", "iso88595", "iso_8859-5",
          "iso_8859-5:1988"), "iso8859-5"),
        (("arabic", "asmo-708", "csiso88596e", "csiso88596i",
          "csisolatinarabic", "ecma-114", "iso-8859-6",
          "iso-8859-6-e", "iso-8859-6-i", "iso8859-6", "iso88596",
          "iso_8859-6", "iso_8859-6:1987"), "iso8859-6"),
        (("csisolatingreek", "ecma-118", "elot_928", "greek",
          "greek8", "iso-8859-7", "iso8859-7", "iso88597",
          "iso_8859-7", "iso_8859-7:1987", "sun_eu_greek"),
         "iso8859-7"),
        (("csiso88598e", "hebrew", "iso-8859-8", "iso-8859-8-e",
          "iso-8859-8-i", "iso8859-8", "iso88598", "iso_8859-8",
          "iso_8859-8:1988", "visual"), "iso8859-8"),
        (("csisolatin6", "iso-8859-10", "iso8859-10", "iso885910",
          "iso_8859-10", "iso_8859-10:1992", "l6", "latin6"),
         "iso8859-10"),
        (("iso-8859-13", "iso8859-13", "iso885913"), "iso8859-13"),
        (("iso-8859-14", "iso8859-14", "iso885914", "iso_8859-14",
          "iso_8859-14:1998", "l8", "latin8"), "iso8859-14"),
        (("csisolatin9", "iso-8859-15", "iso8859-15", "iso885915",
          "iso_8859-15", "iso_8859-15:1998", "l9", "latin9"),
         "iso8859-15"),
        (("iso-8859-16", "iso8859-16", "iso885916", "l10",
          "latin10"), "iso8859-16"),
        (("cskoi8r", "koi", "koi8", "koi8-r", "koi8_r"), "koi8-r"),
        (("koi8-ru", "koi8-u"), "koi8-u"),
        (("csmacintosh", "mac", "macintosh"), "mac_roman"),
        (("x-mac-cyrillic", "x-mac-ukrainian"), "mac_cyrillic"),
        (("dos-874", "iso-8859-11", "iso8859-11", "iso885911",
          "tis-620", "windows-874"), "cp874"),
        (("cp1250", "windows-1250", "x-cp1250"), "cp1250"),
        (("cp1251", "windows-1251", "x-cp1251"), "cp1251"),
        (("cp1253", "windows-1253", "x-cp1253"), "cp1253"),
        (("cp1254", "csisolatin5", "iso-8859-9", "iso8859-9",
          "iso88599", "iso_8859-9", "iso_8859-9:1989", "l5",
          "latin5", "windows-1254", "x-cp1254"), "cp1254"),
        (("cp1255", "windows-1255", "x-cp1255"), "cp1255"),
        (("cp1256", "windows-1256", "x-cp1256"), "cp1256"),
        (("cp1257", "windows-1257", "x-cp1257"), "cp1257"),
        (("cp1258", "windows-1258", "x-cp1258"), "cp1258"),
        (("gb2312", "gb_2312", "gb_2312-80", "gbk", "x-gbk",
          "chinese", "csiso58gb231280", "iso-ir-58"), "gbk"),
        (("gb18030",), "gb18030"),
        (("big5", "big5-hkscs", "cn-big5", "csbig5", "x-x-big5"),
         "big5hkscs"),
        (("cseucpkdfmtjapanese", "euc-jp", "x-euc-jp"), "euc_jp"),
        (("iso-2022-jp", "csiso2022jp"), "iso2022_jp"),
        (("shift_jis", "shift-jis", "sjis", "ms932", "windows-31j",
          "csshiftjis", "ms_kanji", "x-sjis"), "cp932"),
        (("euc-kr", "windows-949", "ks_c_5601-1987",
          "ks_c_5601-1989", "ks_c_5601", "ksc5601", "ksc_5601",
          "csksc56011987", "iso-ir-149", "korean"), "cp949"),
        (("csiso2022kr", "hz-gb-2312", "iso-2022-cn",
          "iso-2022-cn-ext", "iso-2022-kr", "replacement"),
         "replacement"),
        (("csunicode", "iso-10646-ucs-2", "ucs-2", "unicode",
          "unicodefffe", "utf-16", "utf-16le"), "utf-16-le"),
        (("unicodefeff", "utf-16be"), "utf-16-be")):
    for _label in _labels:
        _CHARSET_LABEL_CODECS[_label] = _codec
del _labels, _codec, _label

# windows-1252 C1 range: Python's cp1252 leaves five bytes
# undefined (decode error -> replacement); WHATWG maps those to
# the C1 code points themselves.
_CP1252_C1 = {b: bytes([b]).decode("cp1252", "replace")
              if bytes([b]).decode("cp1252", "replace") != "\ufffd"
              else chr(b) for b in range(0x80, 0xA0)}


_X_USER_DEFINED = str.maketrans({
    chr(b): chr(0xF700 + b) for b in range(0x80, 0x100)})


def _decode_with_charset(data: bytes, charset) -> str:
    """Decode `data` under a charset label the way a browser
    does, falling back to utf-8 replacement for unknown or
    browser-refused labels."""
    # Double quotes only: charset='iso-8859-1' (single quotes)
    # is not a quoted-string to a browser — the label includes
    # the quotes and matches nothing, so the page decodes as
    # the default, not as latin-1.
    label = str(charset or "").strip().strip('"').strip().lower()
    if label == "x-user-defined":
        # WHATWG: ASCII stays, high bytes map to U+F780..U+F7FF.
        # latin-1 decode + translate is the same mapping in C;
        # the per-byte join cost ~2.5s per megabyte.
        return data.decode("latin-1").translate(_X_USER_DEFINED)
    # Allowlist only (see _CHARSET_LABEL_CODECS): a label off
    # the WHATWG list — 'iso-8859-1' in single quotes (the quotes
    # are part of the label to a browser), latin-1, utf_8,
    # utf-32, cp037, rot13 — is not an encoding a browser
    # applies, however Python's codec registry spells it.
    codec = _CHARSET_LABEL_CODECS.get(label)
    if codec is None:
        return data.decode("utf-8", errors="replace")
    if codec == "windows-1252":
        return data.decode("latin-1").translate(_CP1252_C1)
    if codec == "replacement":
        # WHATWG replacement encoding: the decoder errors on the
        # first byte and consumes the rest — one U+FFFD, whatever
        # ASCII needle the bytes spell.
        return "\ufffd" if data else ""
    if codec in ("gbk", "gb18030") and b"\x80" in data:
        # WHATWG: a standalone 0x80 is € under the GBK labels
        # and U+0080 under gb18030; Python's codecs call it an
        # incomplete multibyte sequence, so not_contains "€"
        # passed over the price every visitor reads.
        # surrogateescape marks only the bytes Python could not
        # decode (a 0x80 trail byte in a valid pair decodes
        # normally); a lead byte left undecodable before a
        # standalone 0x80 was one browser error, not FFFD + €.
        text = data.decode(codec, errors="surrogateescape")
        text = re.sub(r"[\udc81-\udcfe]\udc80", "\ufffd", text)
        text = text.replace(
            chr(0xDC80), "€" if codec == "gbk" else "\u0080")
        return re.sub(r"[\udc80-\udcff]", "\ufffd", text)
    try:
        return data.decode(codec, errors="replace")
    except (LookupError, ValueError):
        return data.decode("utf-8", errors="replace")


def _charset_label_recognized(label) -> bool:
    """Whether a browser's encoding sniffing accepts this
    charset label at all. An unrecognized label (bogus-xyz,
    utf-7, a Python-only codec name) does not end the sniff:
    the meta prescan still runs. Treating any header/meta
    charset string as final decoded a page declaring
    charset=bogus in the header and iso-8859-1 in a meta as
    utf-8 mojibake, so not_contains passed over the Café
    every visitor reads."""
    label = str(label or "").strip().strip('"').strip().lower()
    # Exact WHATWG label list: Python's codec lookup folds
    # punctuation away and knows hundreds of codecs no browser
    # applies (utf_8, latin-1, utf-32, cp037, rot13 all resolved
    # and ended the sniff with a decode no visitor gets).
    return label == "x-user-defined" \
        or label in _CHARSET_LABEL_CODECS


# WHATWG MIME-sniffing HTML patterns: a navigation response
# with no (or an invalid) Content-Type is sniffed, and a body
# opening with one of these renders as HTML — entities decoded,
# meta charset prescanned. Judging it as text/plain let
# not_contains pass over &#83;ECRET a visitor reads as SECRET.
_SNIFF_HTML_PATTERNS = (
    b"<!doctype html", b"<html", b"<head", b"<script",
    b"<iframe", b"<h1", b"<div", b"<font", b"<table", b"<a",
    b"<style", b"<title", b"<b", b"<body", b"<br", b"<p")


def _sniff_main_type(data: bytes):
    if data.startswith(codecs.BOM_UTF8):
        data = data[len(codecs.BOM_UTF8):]
    head = data[:512].lstrip(b" \t\n\f\r").lower()
    if head.startswith(b"<!--"):
        return "text/html"
    if head.startswith(b"<?xml") and (
            len(head) == 5 or head[5:6] in b" \t\n\f\r?"):
        return "application/xml"
    for pattern in _SNIFF_HTML_PATTERNS:
        if head.startswith(pattern) and (
                len(head) == len(pattern)
                or head[len(pattern):len(pattern) + 1]
                in b" \t\n\f\r/>"):
            return "text/html"
    return None


def _effective_main_type(headers, data: bytes):
    """(main type, sniffed?) the way a browser reads it: the
    declared type when it is a valid token/token, else MIME
    sniffing of the body (absent/empty/invalid Content-Type),
    unless X-Content-Type-Options: nosniff forbids it."""
    values = []
    if headers is not None and hasattr(headers, "get_all"):
        values = [value for value in
                  headers.get_all("Content-Type") or []
                  if value.strip()]
    if values:
        main = _content_type_params(values[0])[0]
        if re.fullmatch(
                r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+/"
                r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", main):
            return main, False
    else:
        main = None
    if headers is not None and hasattr(headers, "get_all"):
        for value in headers.get_all(
                "X-Content-Type-Options") or []:
            if "nosniff" in [token.strip().lower()
                             for token in value.split(",")]:
                return main, False
    sniffed = _sniff_main_type(data or b"")
    return (sniffed, True) if sniffed else (main, False)


def _content_type_params(value: str):
    """(main type, [(name, value)]) for a Content-Type, splitting
    parameters on semicolons OUTSIDE double quotes: a naive
    split read boundary="charset=iso-8859-1" as a second charset
    parameter (false conflict on an honest page) and boundary=
    "a;b" as two parameters. Only a double-quoted value is a
    quoted-string (unescaped); single quotes stay part of the
    value, as a browser reads them. Parameter names are exact
    (charset* is a different parameter a browser ignores, where
    the email parser honoured it as charset)."""
    parts = []
    current = []
    in_quotes = False
    escaped = False
    for char in value:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\" and in_quotes:
            current.append(char)
            escaped = True
        elif char == '"':
            current.append(char)
            in_quotes = not in_quotes
        elif char == ";" and not in_quotes:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    main = parts[0].strip().lower()
    params = []
    for part in parts[1:]:
        name, sep, param_value = part.partition("=")
        param_value = param_value.strip() if sep else ""
        if len(param_value) >= 2 and param_value[0] == '"' \
                and param_value[-1] == '"':
            param_value = re.sub(r"\\(.)", r"\1",
                                 param_value[1:-1])
        params.append((name.strip().lower(), param_value))
    return main, params


def _normalized_content_type(value: str) -> str:
    """Content-Type with formatting-only differences erased
    (spacing, quoting, main-type/charset case, parameter order),
    so duplicate headers that mean the same thing are not a
    conflict. Other parameter values keep their case: a boundary
    is case-sensitive bytes."""
    main, params = _content_type_params(value)
    params = [(name, param_value.strip().lower()
               if name == "charset" else param_value)
              for name, param_value in params]
    return main + "".join(f";{name}={param_value}"
                          for name, param_value in sorted(params))


def _decode_http_body(raw: bytes, headers, cap: int,
                      empty_ok: bool = False):
    """(text, truncated, error) for a capped HTTP body.

    Honours Content-Encoding (gzip/deflate, decompressed output also
    capped so a zip bomb cannot expand past the read cap) and the
    Content-Type charset (a latin-1 page's "Café" must match "Café",
    not mojibake). Unknown charset/encoding falls back to utf-8
    replacement rather than crashing the check.

    Stream integrity is verified when the whole compressed body fit
    under the cap: a gzip/deflate stream that ends early (truncated
    download the server framed as complete) or carries trailing
    garbage is a decode error, not a partial body that contains /
    not_contains then judges as if it were whole. Concatenated gzip
    members are all decoded (a needle in the second member counts).
    empty_ok covers HEAD/204/304, where an empty body with a
    Content-Encoding header is legitimate.
    """
    truncated = len(raw) > cap
    data = raw[:cap + 1]
    encoding = ""
    if headers is not None:
        # Repeated Content-Encoding headers are one list (RFC 9110):
        # reading only the first decoded one layer of a double-gzip
        # body and let not_contains pass over still-compressed text.
        values = headers.get_all("Content-Encoding") \
            if hasattr(headers, "get_all") else None
        encoding = ", ".join(values) if values else \
            (headers.get("Content-Encoding") or "")
        encoding = encoding.strip().lower()
    tokens = [t.strip() for t in encoding.split(",") if t.strip()]
    if len(tokens) > 4:
        # Each layer re-decompresses up to the cap: thousands of
        # nested gzip layers in one header are a CPU bomb, and no
        # real server stacks more than two encodings.
        return "", truncated, (
            f"Content-Encoding stacks {len(tokens)} encodings; "
            f"body cannot be verified")
    error = None
    for token in reversed(tokens):
        if token in ("identity", ""):
            continue
        wbits = {"gzip": 31, "x-gzip": 31, "deflate": 15}.get(token)
        if wbits is None:
            # _short_repr: the token is server-controlled and a
            # 60k header value echoed whole into the receipt.
            error = (f"unsupported Content-Encoding "
                     f"{_short_repr(token)}; "
                     f"body cannot be verified")
            break
        input_complete = not truncated
        if not data:
            if not empty_ok:
                error = (f"could not decode {token} body: empty body "
                         f"is not a complete {token} stream")
            break
        out = b""
        rest = data
        while rest:
            obj = zlib.decompressobj(wbits)
            try:
                chunk = obj.decompress(rest, cap + 1 - len(out))
            except zlib.error:
                if token == "deflate" and not out:
                    # Some servers send raw deflate (no zlib wrapper).
                    try:
                        obj = zlib.decompressobj(-15)
                        chunk = obj.decompress(
                            rest, cap + 1 - len(out))
                    except zlib.error as exc:
                        error = f"could not decode {token} body: {exc}"
                        break
                else:
                    error = f"could not decode {token} body"
                    break
            out += chunk
            if len(out) > cap or obj.unconsumed_tail:
                truncated = True
                break
            if not obj.eof:
                if input_complete:
                    error = (f"could not decode {token} body: "
                             f"stream ends early (truncated or "
                             f"corrupt); body cannot be verified")
                break
            rest = obj.unused_data
            if rest and token == "deflate":
                if input_complete:
                    error = (f"could not decode {token} body: "
                             f"trailing data after end of stream")
                break
        if error:
            break
        data = out[:cap + 1]
    if error:
        return "", truncated, error
    if len(data) > cap:
        truncated = True
        data = data[:cap]
    if headers is not None and hasattr(headers, "get_all"):
        # Formatting-only duplicates (spacing/quoting/case/
        # parameter order) mean the same type; only a real
        # disagreement is ambiguous.
        ctypes = {_normalized_content_type(v)
                  for v in headers.get_all("Content-Type") or []}
        if len(ctypes) > 1:
            # Conflicting Content-Type headers (e.g. charset=utf-8
            # first, charset=iso-8859-1 second): reading only the
            # first judged mojibake while a client honouring the
            # other saw the needle — ambiguous, so unverifiable.
            return "", truncated, (
                "conflicting Content-Type headers "
                f"{_short_repr(sorted(ctypes))}; body cannot "
                f"be verified")
        # Duplicate charset parameters in ONE Content-Type
        # (charset=utf-8; charset=iso-8859-1): the email parser
        # takes the first, other MIME parsers the last — same
        # ambiguity as conflicting headers, so unverifiable.
        for value in headers.get_all("Content-Type") or []:
            charsets = {param_value.strip().lower()
                        for name, param_value
                        in _content_type_params(value)[1]
                        if name == "charset"}
            if len(charsets) > 1:
                return "", truncated, (
                    "conflicting charset parameters "
                    f"{_short_repr(sorted(charsets))} in "
                    f"Content-Type; body "
                    f"cannot be verified")
    # A byte-order mark outranks the header charset in every
    # browser: a UTF-16 page (BOM + NUL-interleaved ASCII) decoded
    # as utf-8 replacement text, so not_contains passed over words
    # every visitor reads plainly.
    for bom, codec in ((codecs.BOM_UTF32_LE, "utf-32"),
                       (codecs.BOM_UTF32_BE, "utf-32"),
                       (codecs.BOM_UTF8, "utf-8-sig"),
                       (codecs.BOM_UTF16_LE, "utf-16"),
                       (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            return data.decode(codec, errors="replace"), \
                truncated, None
    main_type, _sniffed = _effective_main_type(headers, data) \
        if headers is not None else (None, False)
    is_json = main_type == "application/json" \
        or (main_type or "").endswith("+json")
    charset = None
    if headers is not None and not is_json:
        # Exact charset parameter only, parsed quote-aware (see
        # _content_type_params): the email parser also honoured
        # charset*=... (RFC 2231) as charset, which a browser
        # ignores — contains then passed on text no visitor
        # reads decoded that way. JSON is exempt from charset
        # entirely: RFC 8259 bodies are UTF-8 and fetch's json
        # decoder ignores the parameter, so a latin-1 JSON body
        # claiming charset=iso-8859-1 satisfied contains "Café"
        # over bytes every JSON consumer reads as replacement.
        try:
            ctypes = headers.get_all("Content-Type") \
                if hasattr(headers, "get_all") else None
            if not ctypes:
                single = headers.get("Content-Type")
                ctypes = [single] if single else []
            for value in ctypes:
                for name, param_value in \
                        _content_type_params(value)[1]:
                    if name == "charset" and param_value.strip():
                        charset = param_value.strip()
                        break
                if charset:
                    break
        except Exception:
            charset = None
        if charset and not _charset_label_recognized(charset):
            # An unrecognized label does not end encoding
            # sniffing: the XML declaration / meta prescan below
            # still runs, as in a browser.
            charset = None
    if not charset and headers is not None and not is_json:
        # No recognized header charset: browsers prescan HTML
        # for a meta charset. Without this a latin-1 page
        # declaring itself in <meta charset> decoded as utf-8
        # mojibake and not_contains passed over rendered text.
        if main_type in ("application/xhtml+xml", "application/xml",
                         "text/xml") \
                or (main_type or "").endswith("+xml"):
            # An XML declaration's encoding is what every XML
            # parser uses when the header names no charset;
            # ignoring it decoded a declared windows-1252 feed
            # as utf-8 mojibake.
            decl = re.match(
                rb"<\?xml\s[^>]*?encoding\s*=\s*[\"']"
                rb"([A-Za-z0-9._-]+)[\"']", data[:1024],
                re.IGNORECASE)
            if decl:
                declared = decl.group(1).decode(
                    "ascii", "replace")
                if _charset_label_recognized(declared):
                    charset = declared
        if not charset and main_type in ("text/html",
                                         "application/xhtml+xml"):
            # The HTML prescan skips comments: a meta charset
            # inside <!-- ... --> is not a declaration, and taking
            # it decoded the page in the wrong charset while the
            # real meta later in the head said otherwise.
            prescan = re.sub(rb"<!--.*?-->", b"", data[:1024],
                             flags=re.DOTALL)
            # An unterminated comment swallows the rest of the
            # prescan window, meta tags included.
            prescan = prescan.split(b"<!--", 1)[0]
            for tag in re.finditer(rb"<meta\b[^>]*>",
                                   prescan, re.IGNORECASE):
                # Only a charset attribute, or the charset of an
                # http-equiv Content-Type declaration, counts:
                # <meta name="description"
                # content="charset=iso-8859-1"> is prose about a
                # charset, and taking it decoded the page in a
                # charset no browser would use.
                attrs = {}
                for attr in re.finditer(
                        rb"([A-Za-z][A-Za-z0-9-]*)\s*=\s*"
                        rb"(?:\"([^\"]*)\"|'([^']*)'"
                        rb"|([^\s\"'>]+))",
                        tag.group(0)):
                    attr_name = attr.group(1).decode(
                        "ascii", "replace").lower()
                    if attr_name not in attrs:
                        attrs[attr_name] = next(
                            group for group in attr.groups()[1:]
                            if group is not None).decode(
                                "ascii", "replace").strip()
                candidate = attrs.get("charset") or None
                if candidate is None and attrs.get(
                        "http-equiv", "").lower() \
                        == "content-type":
                    found = re.search(
                        r"charset\s*=\s*[\"']?\s*"
                        r"([A-Za-z0-9._-]+)",
                        attrs.get("content", ""), re.IGNORECASE)
                    if found:
                        candidate = found.group(1)
                if not candidate \
                        or not _charset_label_recognized(candidate):
                    # Unrecognized labels do not end the prescan:
                    # a later meta may still declare the encoding.
                    continue
                charset = candidate
                # HTML spec: a meta declaring utf-16/32 is
                # really utf-8; x-user-defined means windows-1252.
                lowered = charset.lower()
                if lowered in ("utf-16", "utf-16le", "utf-16be",
                               "utf-32", "utf-32le", "utf-32be"):
                    charset = "utf-8"
                elif lowered == "x-user-defined":
                    charset = "windows-1252"
                break
    return _decode_with_charset(data, charset or "utf-8"), \
        truncated, None


def _http_framing_error(headers, raw_len: int, cap: int, method: str,
                        status: int):
    """Body-framing lies http.client tolerates silently.

    A Content-Length larger than the bytes that arrived (connection
    closed early) reads as a short complete body: contains judged
    the prefix and not_contains passed over the missing tail.
    Conflicting duplicate Content-Lengths: http.client uses the
    first, so "Content-Length: 5" + the real length hid everything
    past byte 5 from not_contains. A non-chunked Transfer-Encoding
    (gzip) transforms the body http.client hands back raw. All are
    "body cannot be verified", never a judged partial body. HEAD /
    204 / 304 legitimately carry a Content-Length with no body.
    """
    if headers is None:
        return None
    te_values = headers.get_all("Transfer-Encoding") or []
    te_tokens = [t.strip().lower() for value in te_values
                 for t in value.split(",") if t.strip()]
    if te_tokens and all(token == "identity"
                         for token in te_tokens):
        # Identity is the absence of a transform: Content-Length
        # framing below still guards the body. Refusing it
        # failed honest servers that spell the default out.
        te_tokens = []
    if te_tokens and te_tokens != ["chunked"]:
        return (f"unsupported Transfer-Encoding "
                f"{_short_repr(', '.join(te_tokens))}; body "
                f"cannot be verified")
    if te_tokens == ["chunked"]:
        # http.client honours chunked only when the header value
        # is exactly "chunked" (case aside): "chunked " with a
        # trailing space handed back the raw chunk framing as the
        # body, so a needle split across chunks hid from
        # not_contains and chunk-size text could satisfy contains.
        # Browsers trim the space and decode — the two judged
        # different bodies. Fail closed on the inexact spelling.
        if len(te_values) != 1 or te_values[0].lower() != "chunked":
            return (f"inexact Transfer-Encoding "
                    f"{_short_repr(te_values)}; body cannot be "
                    f"verified")
        if headers.get_all("Content-Length"):
            # Chunked + Content-Length is the classic smuggling
            # ambiguity: clients disagree on which framing wins,
            # so the judged body may not be the served body.
            return ("Transfer-Encoding: chunked with a "
                    "Content-Length header; body framing is "
                    "ambiguous and cannot be verified")
        return None  # chunked framing: IncompleteRead guards it
    lengths = []
    for value in headers.get_all("Content-Length") or []:
        for part in value.split(","):
            part = part.strip()
            # ASCII digits only, parsed without int() on the
            # raw text: isdigit() accepts latin-1 superscripts
            # int() rejects, and a 5000-digit length crashed
            # the check on Python's int-conversion cap instead
            # of failing it. A length past 18 digits is simply
            # larger than any capped read.
            if not re.fullmatch(r"[0-9]+", part):
                return (f"invalid Content-Length "
                        f"{_short_repr(value)}; body cannot be "
                        f"verified")
            lengths.append(part.lstrip("0") or "0")
    if len(set(lengths)) > 1:
        return (f"conflicting Content-Length headers "
                f"{_short_repr(lengths)}; body cannot be "
                f"verified")
    if lengths and method != "HEAD" \
            and status not in (204, 205, 304) \
            and not 100 <= status < 200 \
            and raw_len <= cap:
        declared = int(lengths[0]) if len(lengths[0]) <= 18 \
            else cap + 1
        if raw_len < declared:
            shown = lengths[0] if len(lengths[0]) <= 18 else \
                f"<{len(lengths[0])}-digit number>"
            return (f"response body incomplete: Content-Length "
                    f"{shown} but only {raw_len} bytes arrived; "
                    f"body cannot be verified")
    return None


def _valid_expect_status(expect) -> bool:
    """expect_status forms: an exact int (200), a status class
    ("2xx" — any success, for endpoints whose exact code is not
    the claim), or a non-empty list of exact ints ([200, 204])."""
    if isinstance(expect, bool):
        return False
    if isinstance(expect, int):
        return 100 <= expect <= 599
    if isinstance(expect, str):
        return re.fullmatch(r"[1-5][xX][xX]", expect) is not None
    if isinstance(expect, list):
        # Distinct, like the claim layer: [200, 200] is a
        # claim-shape error there and must not pass the runner.
        return bool(expect) and all(
            isinstance(item, int)
            and not isinstance(item, bool)
            and 100 <= item <= 599 for item in expect) \
            and len(set(expect)) == len(expect)
    return False


def _status_matches(expect, status: int) -> bool:
    if isinstance(expect, str):
        return status // 100 == int(expect[0])
    if isinstance(expect, list):
        return status in expect
    return status == expect


_HEADER_TOKEN_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")

_HOST_HEADER_RE = re.compile(
    r"(?:\[[0-9A-Fa-f:.%]+\]|[A-Za-z0-9._~-]+)"
    r"(?::[0-9]{1,5})?")


def _request_header_error(name, value):
    """Validation message for one claim request header, or None.
    Shared by the claim layer and the runner so both judge the
    same shapes: a malformed name/value was sent verbatim (a
    request line servers parse differently — the smuggling
    shape), a value past latin-1 passed validation and died as
    an opaque codec error mid-fetch, a claim Connection header
    was silently overwritten with "close" by the fetcher while
    the receipt listed it as sent, and a malformed Host
    ("exa mple", "evil/path") rode out verbatim. Obs-text
    values (café, \\x80) are legal header bytes and stay."""
    if not _HEADER_TOKEN_RE.fullmatch(name):
        return (f"url header name {name!r} is not a valid "
                f"HTTP token")
    if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 127
           for ch in value):
        return (f"url header {name!r} value contains control "
                f"characters (header injection)")
    if any(ord(ch) > 255 for ch in value):
        return (f"url header {name!r} value contains characters "
                f"outside latin-1; header values are bytes and "
                f"cannot carry them")
    lowered = name.lower()
    if lowered in ("content-length", "transfer-encoding"):
        return (f"url header {name!r} is transport framing, "
                f"not a claim header; the check sends no body")
    if lowered == "connection":
        return (f"url header {name!r} is transport framing, "
                f"not a claim header; the fetcher always sends "
                f"Connection: close")
    if lowered == "host":
        host_value = value.strip()
        port = host_value.rpartition(":")[2] \
            if ":" in host_value else ""
        if not _HOST_HEADER_RE.fullmatch(host_value) \
                or (port.isdigit()
                    and not 1 <= int(port) <= 65535):
            return (f"url header {name!r} value {value!r} is "
                    f"not a valid host[:port] (use punycode for "
                    f"a unicode host)")
    return None


def _header_assertion_error(check):
    """Validation message for expect_headers / not_expect_headers,
    or None. An empty map/list asserts nothing and must not pass
    as an assertion; duplicate names differing only by case and a
    name claimed both present and absent are contradictions."""
    expect = check.get("expect_headers")
    if expect is not None:
        if not isinstance(expect, dict) or not expect:
            return ("url expect_headers must be a non-empty map of "
                    "header names to exact values, e.g. "
                    "{\"X-Frame-Options\": \"DENY\"}")
        for name, value in expect.items():
            if not isinstance(name, str) or not isinstance(value, str):
                # {"Content-Length": 16} is the natural first guess;
                # the generic map message sent authors hunting for a
                # shape error that was really an unquoted value.
                return (f"url expect_headers {name!r} value must be "
                        f"a string (header values are text; quote "
                        f"it: \"{value}\")" if isinstance(name, str)
                        else "url expect_headers names and values "
                             "must be strings")
        seen = set()
        for name, value in expect.items():
            if not _HEADER_TOKEN_RE.fullmatch(name):
                return (f"url expect_headers name {name!r} is not "
                        f"a valid HTTP token")
            if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 127
                   for ch in value):
                return (f"url expect_headers {name!r} value "
                        f"contains control characters")
            if any(ord(ch) > 255 for ch in value):
                # Response header values are latin-1 bytes
                # (obs-text café matches); a character past
                # latin-1 can never be served in one.
                return (f"url expect_headers {name!r} value "
                        f"contains characters outside latin-1; "
                        f"no response header can carry them")
            if name.lower() in seen:
                return (f"url expect_headers repeats {name!r} "
                        f"(case-insensitive); keep one value")
            seen.add(name.lower())
    absent = check.get("not_expect_headers")
    if absent is not None:
        if not isinstance(absent, list) or not absent or any(
                not isinstance(name, str) for name in absent):
            return ("url not_expect_headers must be a non-empty "
                    "list of header names")
        seen_absent = set()
        for name in absent:
            if not _HEADER_TOKEN_RE.fullmatch(name):
                return (f"url not_expect_headers name {name!r} is "
                        f"not a valid HTTP token")
            if name.lower() in seen_absent:
                return (f"url not_expect_headers repeats {name!r} "
                        f"(case-insensitive)")
            seen_absent.add(name.lower())
        if expect and seen_absent & {k.lower() for k in expect}:
            return ("url expect_headers and not_expect_headers "
                    "claim the same header both present and absent")
    return None


_JSON_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"', re.DOTALL)


def _decoded_body_texts(body: str, headers) -> list:
    """Texts a consumer of this body actually reads, beyond the
    raw bytes: HTML entities decoded (&#83;ECRET renders SECRET)
    and JSON string values unescaped ("SECR\\u0045T" parses to
    SECRET). Searching only the raw body let not_contains pass
    over text every visitor/API client sees plainly, and made
    contains fail honestly served pages. JSON strings are taken
    from a whole-body parse when it parses (keys included, every
    duplicate-key pair), else from string-literal tokens so a
    truncated/invalid payload's complete strings still count."""
    if headers is None or not body:
        return []
    # Effective type, not just declared: a body sniffed as HTML
    # (absent/invalid Content-Type) renders entities decoded.
    main_type = _effective_main_type(
        headers, body.encode("utf-8", "ignore"))[0]
    texts = []
    if main_type in ("text/html", "application/xhtml+xml",
                     "application/xml", "text/xml") \
            or (main_type or "").endswith("+xml"):
        unescaped = _html.unescape(body)
        if unescaped != body:
            texts.append(unescaped)
    if main_type == "application/json" \
            or (main_type or "").endswith("+json"):
        strings = []
        pairs_seen = []

        def collect_pairs(pairs):
            pairs_seen.extend(pairs)
            return dict(pairs)

        try:
            data = json.loads(body, object_pairs_hook=collect_pairs)
        except (ValueError, RecursionError):
            data = None
            for match in _JSON_STRING_RE.finditer(body):
                try:
                    strings.append(json.loads(match.group(0)))
                except ValueError:
                    continue
                if len(strings) >= 20000:
                    break
        else:
            # Every duplicate-key pair's value too, not just the
            # last-wins dict: {"a":"SECR\u0045T","a":"ok"} hid the
            # forbidden text in the overwritten first value (some
            # parsers keep the first, and the bytes were served).
            stack = [data] + [value for _key, value in pairs_seen]
            for key, _value in pairs_seen:
                strings.append(key)
            while stack:
                value = stack.pop()
                if isinstance(value, str):
                    strings.append(value)
                elif isinstance(value, dict):
                    stack.extend(value.values())
                elif isinstance(value, list):
                    stack.extend(value)
        texts.extend(s for s in strings if s)
    return texts


_JSON_ASSERTION_TYPES = ("string", "number", "integer", "boolean",
                         "object", "array", "null")
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _json_assertion_error(check):
    """Validation message for url json_assertions, or None.

    Each entry: {path, equals?/contains?/type?/exists?} with the
    json check's dot-path spelling. An entry asserting nothing,
    exists:false beside a value assertion, or an unknown key is a
    claim error, never a silently ignored assertion."""
    assertions = check.get("json_assertions")
    if assertions is None:
        return None
    if not isinstance(assertions, list) or not assertions \
            or len(assertions) > 100:
        return ("url json_assertions must be a non-empty list of "
                "at most 100 assertions, e.g. [{\"path\": "
                "\"user.name\", \"equals\": \"Ada\"}]")
    for entry in assertions:
        if not isinstance(entry, dict):
            return ("url json_assertions entries must be objects "
                    "like {\"path\": \"user.name\", \"equals\": "
                    "\"Ada\"}")
        unknown = set(entry) - {"path", "equals", "contains",
                                "type", "exists"}
        if unknown:
            return (f"url json_assertions entry has unknown "
                    f"field(s) {sorted(map(str, unknown))}; valid: "
                    f"path, equals, contains, type, exists")
        if not isinstance(entry.get("path"), str) \
                or len(entry["path"]) > 1024 \
                or any(ord(ch) < 32 or ord(ch) == 127
                       for ch in entry["path"]):
            return ("url json_assertions path must be a string "
                    "dot path (\"user.name\", \"items.0.id\"; \"\" "
                    "addresses the whole document)")
        if not any(k in entry for k in
                   ("equals", "contains", "type", "exists")):
            return (f"url json_assertions entry for "
                    f"{entry['path']!r} asserts nothing; add "
                    f"equals, contains, type, or exists")
        if "exists" in entry \
                and not isinstance(entry["exists"], bool):
            return ("url json_assertions exists must be "
                    "true/false")
        if entry.get("exists") is False and any(
                k in entry for k in ("equals", "contains", "type")):
            return ("url json_assertions exists: false cannot "
                    "combine with equals/contains/type (an absent "
                    "value equals nothing)")
        if "type" in entry \
                and entry["type"] not in _JSON_ASSERTION_TYPES:
            return (f"url json_assertions type must be one of "
                    f"{', '.join(_JSON_ASSERTION_TYPES)}, got "
                    f"{entry['type']!r}")
    return None


def _headers_from_env_error(check):
    """Validation message for url headers_from_env, or None.

    {header name: ENV_VAR_NAME}: the secret lives in the
    environment, never as a literal in the claim file. The value
    is resolved at fetch time and masked in the receipt."""
    mapping = check.get("headers_from_env")
    if mapping is None:
        return None
    if not isinstance(mapping, dict) or not mapping:
        return ("url headers_from_env must be a non-empty map of "
                "header names to environment variable names, e.g. "
                "{\"Authorization\": \"API_TOKEN\"}")
    seen = set()
    for name, var in mapping.items():
        if not isinstance(name, str) \
                or not _HEADER_TOKEN_RE.fullmatch(name):
            return (f"url headers_from_env name {name!r} is not "
                    f"a valid HTTP token")
        if not isinstance(var, str) \
                or not _ENV_NAME_RE.fullmatch(var):
            return (f"url headers_from_env {name!r} must name an "
                    f"environment variable (letters, digits, "
                    f"underscore), got {var!r}; put the secret in "
                    f"the environment, not the claim")
        if name.lower() in seen:
            return (f"url headers_from_env repeats {name!r} "
                    f"(case-insensitive); keep one value")
        seen.add(name.lower())
    literal = check.get("headers") or {}
    if isinstance(literal, dict):
        clash = seen & {str(k).lower() for k in literal}
        if clash:
            return (f"url headers and headers_from_env both set "
                    f"{sorted(clash)}; keep one source per header")
    return None


def _json_type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _json_assertion_failures(body, check, secrets):
    """(evidence list, failures) for json_assertions over body.

    Strict parse (duplicate keys / non-finite numbers fail like
    the json check); observed values are evidence-capped and
    credential-named paths masked, secrets scrubbed."""
    assertions = check.get("json_assertions") or []
    if not assertions:
        return None, []
    try:
        data = _loads_strict(body)
    except (ValueError, RecursionError) as exc:
        return [], [f"response body is not valid JSON for "
                    f"json_assertions: {exc}"]
    doc_secrets = list(secrets) + _credential_values_in(data)
    observed, failures = [], []
    for entry in assertions:
        path = entry["path"]
        value = data if path == "" else _json_lookup(data, path)
        sensitive = bool(path) and _is_credential_name(
            _split_json_key(path)[-1])

        def shown(v):
            if sensitive:
                return "***"
            return _mask_secret_shaped(
                _scrub_obj_secret_values(
                    _evidence_value(v), doc_secrets))

        record = {"path": path, "exists": value is not _MISSING}
        if value is not _MISSING:
            record["type"] = _json_type_name(value)
            record["value"] = shown(value)
        observed.append(record)
        if "exists" in entry and entry["exists"] \
                is not (value is not _MISSING):
            failures.append(
                f"json path {path!r} is "
                f"{'present' if value is not _MISSING else 'absent'}"
                f", claim says it must be "
                f"{'present' if entry['exists'] else 'absent'}")
            continue
        if value is _MISSING:
            if entry.get("exists") is not False:
                failures.append(
                    f"json path {path!r} is absent from the "
                    f"response body")
            continue
        if "type" in entry:
            want = entry["type"]
            got = _json_type_name(value)
            # integer is a number; number claim accepts both.
            if got != want and not (want == "number"
                                    and got == "integer"):
                failures.append(
                    f"json path {path!r} is type {got}, want "
                    f"{want}")
        if "equals" in entry and not _json_equal(
                value, entry["equals"]):
            failures.append(
                f"json path {path!r} is "
                f"{_short_repr(shown(value))}, want "
                f"{_short_repr(shown(entry['equals']))}")
        if "contains" in entry:
            needle = entry["contains"]
            if isinstance(value, str) and isinstance(needle, str):
                ok = needle in value
            elif isinstance(value, list):
                ok = any(_json_equal(item, needle)
                         for item in value)
            elif isinstance(value, dict) \
                    and isinstance(needle, dict):
                ok = all(k in value and _json_equal(value[k], v)
                         for k, v in needle.items())
            else:
                ok = False
            if not ok:
                failures.append(
                    f"json path {path!r} "
                    f"{_short_repr(shown(value))} does not contain "
                    f"{_short_repr(shown(needle))}")
    return observed, failures


def _check_url(check, base_dir, bundle_dir,
               no_commands: bool = False):
    url = check["url"]
    timeout = check.get("timeout", 15)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) or timeout <= 0 \
            or timeout > 86400:
        # The claim layer caps timeout at a day; the runner must
        # too (direct API/MCP callers bypass the claim layer, and
        # an unbounded deadline is a hang, not a proof budget).
        return {"url": _redact_url(url)}, [
            f"invalid timeout {timeout!r}: must be a positive number "
            f"of seconds (at most 86400)"]
    follow = check.get("follow_redirects", True)
    evidence = {"url": _redact_url(url),
                "follow_redirects": bool(follow)}
    if not isinstance(url, str) or not re.match(r"https?://", url,
                                                re.IGNORECASE):
        # data: embeds the needle in the "response"; file:/ftp:
        # read local files into the evidence. Neither is web proof.
        return evidence, [f"url must start with http:// or "
                          f"https://, got {_redact_url(url)!r}"]
    if "\\" in url:
        # Browsers treat backslash as a separator in http(s) URLs,
        # urllib as a path character: the two fetch different
        # origins for the same claimed URL.
        return evidence, [f"url must not contain backslashes, got "
                          f"{_redact_url(url)!r}"]
    try:
        _parts = urllib.parse.urlparse(url)
        _port = _parts.port
    except ValueError:
        return evidence, [f"url has an invalid port, got "
                          f"{_redact_url(url)!r}"]
    if not _parts.hostname or _port == 0:
        return evidence, [f"url must name a host and a usable port, "
                          f"got {_redact_url(url)!r}"]
    if any(ord(ch) <= 32 or ord(ch) == 127
           for ch in urllib.parse.unquote(_parts.hostname)):
        # Claim layer rejects whitespace hosts; the runner
        # percent-encoded the space into a DNS name and fetched
        # a host nobody claimed (or died opaquely).
        return evidence, [f"url host must not contain whitespace "
                          f"or control characters, got "
                          f"{_redact_url(url)!r}"]
    if no_commands:
        # Defense in depth for direct callers (_run_check blocks
        # this first); names resolving private are refused at
        # connect time by the pinned connection below.
        reason = safe_mode_url_block_reason(url)
        if reason:
            evidence.update(executed=False, blocked=True,
                            blocked_by="--no-commands",
                            network_blocked=True)
            return evidence, [
                f"blocked by --no-commands: url check {reason}; "
                f"it was not fetched (safe mode blocks "
                f"loopback/private/link-local/cloud-metadata "
                f"addresses for untrusted claims); remove "
                f"--no-commands only for a claim you trust"]
    method = check.get("method", "GET")
    if not isinstance(method, str) \
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", method):
        # Hyphenated verbs are real (M-SEARCH); anything beyond a
        # letter-led token is a malformed request line.
        return evidence, [f"url method must be a plain HTTP verb, "
                          f"got {method!r}"]
    # Methods are case-sensitive on the wire: "head" is an unknown
    # verb servers may answer with a body, while the check judged
    # it as HEAD. Normalize to the verb the claim means.
    method = method.upper()
    if method == "CONNECT":
        # CONNECT asks for a tunnel, not a page: a 200 means the
        # tunnel opened and the "body" is tunneled bytes, which
        # proves nothing about the URL's content.
        return evidence, ["url method CONNECT opens a tunnel, not a "
                          "page fetch; use GET or HEAD"]
    evidence["method"] = method
    user_headers = check.get("headers") or {}
    # Mirror the claim layer's header validation for direct
    # callers: a list/str headers value crashed the check, a
    # space in a name was sent verbatim as a malformed request
    # header, and claim Content-Length/Transfer-Encoding framed
    # a body this check never sends.
    if not isinstance(user_headers, dict) or any(
            not isinstance(k, str) or not isinstance(v, str)
            for k, v in user_headers.items()):
        return evidence, ["url headers must map strings to strings"]
    _seen_headers = set()
    for _name, _value in user_headers.items():
        _header_error = _request_header_error(_name, _value)
        if _header_error:
            return evidence, [_header_error]
        if _name.lower() in _seen_headers:
            return evidence, [
                f"url headers repeat {_name!r} (case-insensitive); "
                f"keep one value"]
        _seen_headers.add(_name.lower())
    if user_headers:
        # Names only, never values: the receipt must show the
        # fetch was made with e.g. a Host override or preview
        # header, or the recorded status/body prove a page a
        # plain visitor may never see.
        evidence["request_headers"] = sorted(user_headers)
    # Validate assertions before fetching: an invalid expect_status
    # or header assertion must fail without side effects on the
    # target (and a silently ignored expect_headers used to PASS
    # any response at all through direct callers).
    if not _valid_expect_status(check.get("expect_status", 200)):
        return evidence, [
            f"invalid expect_status "
            f"{check.get('expect_status')!r}: must be an integer "
            f"100-599, a status class like '2xx', or a non-empty "
            f"list of integers 100-599"]
    header_error = _header_assertion_error(check)
    if header_error:
        return evidence, [header_error]
    json_error = _json_assertion_error(check)
    if json_error:
        return evidence, [json_error]
    env_error = _headers_from_env_error(check)
    if env_error:
        return evidence, [env_error]
    # Secret headers by env reference: resolve now, fail before
    # fetching when unset (a request without the credential
    # proves the unauthenticated response, not the claimed one).
    # Evidence records header + variable names, never values.
    env_headers = {}
    for name, var in (check.get("headers_from_env")
                      or {}).items():
        value = os.environ.get(var)
        if value is None or value == "":
            return evidence, [
                f"url headers_from_env {name!r} names "
                f"environment variable {var}, which is not set; "
                f"export it before running (the secret never "
                f"belongs in the claim file)"]
        request_header_error = _request_header_error(name, value)
        if request_header_error:
            return evidence, [
                f"url headers_from_env {name!r} value from "
                f"{var} is not a sendable header value"]
        env_headers[name] = value
    if env_headers:
        evidence["request_headers_from_env"] = {
            name: check["headers_from_env"][name]
            for name in sorted(env_headers)}
        evidence["request_headers"] = sorted(
            set(user_headers) | set(env_headers))
    headers = {"User-Agent": "showproof/0.1", **user_headers,
               **env_headers}
    if not any(k.lower() == "accept-encoding" for k in user_headers):
        headers["Accept-Encoding"] = "gzip, deflate"
    # URL userinfo becomes Basic auth (urllib alone sends it in the
    # Host header and the request dies); an explicit Authorization
    # header wins. Evidence keeps only the redacted URL.
    clean_url, url_auth = _split_url_userinfo(url)
    if url_auth and not any(k.lower() == "authorization"
                            for k in user_headers):
        headers["Authorization"] = url_auth
    clean_url = _normalize_web_url(clean_url)
    if _proxy_would_be_used(clean_url):
        # The fetch goes through the operator's environment
        # proxy; the receipt says so, without naming the proxy
        # or its credentials.
        evidence["env_proxy"] = True
    request = urllib.request.Request(
        clean_url, method=method, headers=headers)
    registry: set = set()
    chain: list = []
    # Secrets minted along the way (redirect userinfo/query keys,
    # Set-Cookie values) join the scrub list for the receipt.
    secret_sink: list = []
    opener = _web_opener(bool(follow), registry, chain, cookies=True,
                         secret_sink=secret_sink,
                         safe_network=no_commands)

    def _known_secrets(extra=()):
        return (_collect_header_secrets(headers)
                + _collect_url_secrets(url) + list(secret_sink)
                + list(extra))

    def _scrubbed_chain(secrets):
        return [{**hop,
                 "from": _evidence_text(_scrub_secret_values(
                     hop["from"], secrets), _TRUNC),
                 "to": _evidence_text(_scrub_secret_values(
                     hop["to"], secrets), _TRUNC)}
                for hop in chain]

    body_cap = 512 * 1024
    # `timeout` is a TOTAL deadline (connect + redirects + body), not
    # urllib's per-socket-read timeout: a drip-feed server sending a
    # byte every 0.3s otherwise holds the check open forever while
    # never tripping a single read timeout. Fetch on a daemon thread
    # and close the response if the deadline passes.
    holder: dict = {}

    def _fetch():
        try:
            with opener.open(request, timeout=timeout) as resp:
                holder["resp"] = resp
                holder.update(
                    status=resp.status,
                    raw=resp.read(body_cap + 1),
                    final_url=resp.geturl(),
                    headers=resp.headers,
                    trailers=_response_trailers(resp),
                    malformed_headers=
                    _response_malformed_headers(resp))
        except urllib.error.HTTPError as exc:
            # Includes 3xx when follow_redirects is false, redirect
            # loops (urllib gives up, surfaces the last 3xx), 4xx/5xx.
            holder["resp"] = exc
            try:
                raw = exc.read(body_cap + 1)
            except Exception:
                raw = b""
            holder.update(status=exc.code, raw=raw,
                          final_url=exc.geturl(), headers=exc.headers,
                          http_msg=str(exc.msg or ""),
                          trailers=_response_trailers(exc),
                          malformed_headers=
                          _response_malformed_headers(exc))
        except Exception as exc:  # URLError/OSError/timeout: reported
            holder["error"] = exc

    worker = threading.Thread(target=_fetch, daemon=True,
                              name="showproof-url")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        # Shut every registered socket down to unblock the fetch
        # thread — including one still dripping response headers,
        # where no response object exists yet. Do NOT resp.close():
        # the buffered reader's lock is held by the in-progress
        # read, so close() blocks until the body ends — exactly the
        # hang the deadline exists to prevent.
        _shutdown_sockets(registry)
        worker.join(0.5)
        secrets = _known_secrets()
        evidence["url"] = _scrub_secret_values(evidence["url"],
                                               secrets)
        if chain:
            evidence["redirect_chain"] = _scrubbed_chain(secrets)
        return evidence, [
            f"request timed out after {timeout:g}s (total deadline, "
            f"including body download)"]
    if "error" in holder:
        secrets = _known_secrets()
        evidence["url"] = _scrub_secret_values(evidence["url"],
                                               secrets)
        if chain:
            evidence["redirect_chain"] = _scrubbed_chain(secrets)
        message = _scrub_secret_values(str(holder["error"]), secrets)
        blocked_at = message.find("blocked by --no-commands")
        if blocked_at != -1:
            # A name resolving private, or a redirect hop to one:
            # the pinned connection refused before connecting.
            # Report the block itself, not urllib's wrapping.
            evidence.update(executed=False, blocked=True,
                            blocked_by="--no-commands",
                            network_blocked=True)
            return evidence, [message[blocked_at:].rstrip("> ").strip()]
        return evidence, ["request failed: "
                          + _friendly_request_error(message)]
    status, raw = holder["status"], holder["raw"]
    resp_headers = holder.get("headers")
    location = (resp_headers.get("Location")
                or resp_headers.get("URI")) if resp_headers else None
    # Every credential in play: claim headers/URL, redirect-minted
    # secrets, the final URL/Location, and cookies the server set
    # (final response + jar). Any of them echoed into evidence
    # strings is scrubbed before the receipt is shared.
    jar_values = []
    for handler in opener.handlers:
        jar = getattr(handler, "cookiejar", None)
        if jar is not None:
            jar_values += [cookie.value for cookie in jar
                           if cookie.value]
    trailers = holder.get("trailers") or []
    secrets = _known_secrets(
        _collect_url_secrets(holder["final_url"])
        + _collect_url_secrets(location)
        + _collect_set_cookie_secrets(
            resp_headers.get_all("Set-Cookie")
            if resp_headers is not None else [])
        + _collect_set_cookie_secrets(
            [value for name, value in trailers
             if name.lower() == "set-cookie"])
        + [secret for name, value in trailers
           for secret in _collect_header_secrets({name: value})]
        + jar_values)
    evidence["url"] = _scrub_secret_values(evidence["url"], secrets)
    evidence["final_url"] = _evidence_text(
        _scrub_secret_values(
            _redact_url(holder["final_url"]), secrets), _TRUNC)
    if resp_headers is not None:
        if resp_headers.get("Content-Type"):
            # Shaped masking too, like body_excerpt: a server
            # putting an email/SSN in Content-Type (or an
            # asserted header below) wrote it into the receipt
            # verbatim while the same text in the body masked.
            evidence["content_type"] = _evidence_text(
                _mask_secret_shaped_text(_scrub_secret_values(
                    resp_headers.get("Content-Type"), secrets)))
        encodings = resp_headers.get_all("Content-Encoding")
        if encodings:
            # Scrubbed like content_type: a server echoing the
            # claim's credential as its Content-Encoding wrote the
            # secret into the shared receipt verbatim.
            evidence["content_encoding"] = _evidence_text(
                _mask_secret_shaped_text(_scrub_secret_values(
                    ", ".join(encodings), secrets)))
    body, body_truncated, decode_error = _decode_http_body(
        raw, resp_headers, body_cap,
        empty_ok=method == "HEAD" or status in (204, 205, 304)
        or 100 <= status < 200)
    framing_error = _http_framing_error(
        resp_headers, len(raw), body_cap, method, status)
    if framing_error and not decode_error:
        decode_error = framing_error
    if status in (204, 205) and not decode_error:
        # Null-body statuses: a browser's fetch body is null
        # whatever bytes the server sent, but http.client reads
        # a chunked 204's chunks (and any 205 body) as content,
        # so contains PASSed over SECRET no visitor ever sees
        # -- while the Content-Length form of the same 204 read
        # empty. Content on a 204/205 is a framing lie like
        # the others: fail closed. A genuinely empty 204/205
        # (Content-Length: 0, empty chunked) stays honest, and
        # 204's declared length counts even though http.client
        # left those bytes unread. HEAD/304 keep their
        # would-be Content-Length; contains there is already
        # refused below.
        declared = 0
        if resp_headers is not None:
            for value in resp_headers.get_all(
                    "Content-Length") or []:
                for part in value.split(","):
                    part = part.strip()
                    if re.fullmatch(r"[0-9]+", part) \
                            and len(part) <= 18:
                        declared = max(declared, int(part))
                    elif re.fullmatch(r"[0-9]+", part):
                        declared = max(declared, body_cap + 1)
        if raw or declared:
            decode_error = (
                f"HTTP {status} response carries a body "
                f"({max(len(raw), declared)} bytes); "
                f"{status} has no content, so the response "
                f"cannot be verified")
    if status == 304 or 100 <= status < 200:
        # Chunked 304 / 101 protocol bytes were recorded as
        # body_excerpt (and sniffed as a content type) though
        # contains is refused for having no verifiable body:
        # the receipt quoted a "body" that is a cached-copy
        # claim or another protocol's bytes.
        body = ""
        body_truncated = False
    trailer_framing = sorted({
        name for name, _value in trailers
        if name.lower() in ("content-encoding", "content-type",
                            "content-length",
                            "transfer-encoding", "trailer",
                            "host")})
    if trailer_framing and not decode_error:
        # Representation/framing fields in trailers (RFC 9110
        # forbids generating them there): browsers ignore a
        # trailer Content-Encoding and render the raw gzip,
        # expect_headers counts it present, and the body judge
        # searched the still-compressed bytes — not_contains
        # PASSed over the needle inside. Which reading is
        # "the" response is ambiguous; fail closed like the
        # other framing lies. Ordinary trailers (X-*, gRPC
        # status) stay judged as response headers.
        decode_error = (
            f"chunked trailer carries "
            f"{', '.join(trailer_framing)}; framing/"
            f"representation fields in trailers cannot be "
            f"verified (send them as response headers)")
    if resp_headers is not None and body:
        _main, _was_sniffed = _effective_main_type(
            resp_headers, body.encode("utf-8", "ignore"))
        if _was_sniffed:
            # Judged as HTML/XML by MIME sniffing, not by a
            # declared type: the receipt must say so.
            evidence["sniffed_content_type"] = _main
    if body_truncated:
        evidence["body_truncated"] = True
    # Wire bytes actually read (capped at body_cap + 1, flagged by
    # body_truncated) — not the decoded length, which gzip/charset
    # transcoding would make incomparable.
    evidence["body_bytes_read"] = len(raw)
    evidence["status"] = status
    evidence["redirected"] = holder["final_url"] != clean_url
    if chain:
        evidence["redirect_chain"] = _scrubbed_chain(secrets)
    if location:
        evidence["location"] = _evidence_text(
            _scrub_secret_values(
                _redact_url(location), secrets), _TRUNC)
    # A server echoing credentials into its body must not write
    # them into the shared receipt. Scrub before truncating: a
    # secret straddling the excerpt boundary leaked its prefix.
    evidence["body_excerpt"] = _mask_secret_shaped_text(
        _scrub_secret_values(
            body[:_TRUNC + 4096], secrets))[:_TRUNC]
    failures = []
    if holder.get("malformed_headers"):
        # The parser dropped the malformed line and every header
        # after it (Content-Encoding, Set-Cookie, the very header
        # a not_expect_headers claim names): the judged response
        # is not the served response, whatever the status/body.
        failures.append(
            "malformed response header line; headers after it "
            "cannot be verified (the response cannot be verified)")
    expect = check.get("expect_status", 200)
    if not _status_matches(expect, status):
        detail = f"HTTP status {status}, want {expect}"
        if 300 <= status < 400 and follow:
            detail += (" (redirect not followed to a final page: loop "
                       "or too many redirects; set follow_redirects: "
                       "false to assert the redirect itself)")
        elif evidence["redirected"]:
            detail += f" (redirected to {evidence['final_url']})"
        failures.append(detail)
    if follow:
        # A redirect loop / hop overflow / refused non-http target
        # surfaces as the last 3xx: with expect_status: 302 that
        # used to PASS as if the redirect itself had been claimed,
        # though follow_redirects asked for a final page. Asserting
        # a redirect requires follow_redirects: false.
        http_msg = holder.get("http_msg", "")
        if "infinite loop" in http_msg:
            failures.append(
                "redirect loop or too many redirects: no final page "
                "was reached (set follow_redirects: false to assert "
                "the redirect itself)")
        final_scheme = urllib.parse.urlparse(
            holder["final_url"]).scheme.lower()
        if final_scheme not in ("http", "https"):
            failures.append(
                f"redirect to non-http(s) URL was not followed: "
                f"{evidence['final_url']}")
        downgraded = any(
            urllib.parse.urlparse(hop["from"]).scheme.lower()
            == "https"
            and urllib.parse.urlparse(hop["to"]).scheme.lower()
            == "http" for hop in chain)
        if downgraded:
            evidence["https_downgrade"] = True
            failures.append(
                "https URL redirected down to http: the final page "
                f"({evidence['final_url']}) is unauthenticated "
                "plaintext, not proof of the https site (claim the "
                "http URL directly if that is the intent)")
    if resp_headers is not None and 300 <= status < 400:
        locations = []
        for name in ("Location", "URI"):
            locations += resp_headers.get_all(name) or []
        if len({v.strip() for v in locations}) > 1:
            # Asserting a redirect whose response names two
            # different targets: evidence showing only the first
            # hides the ambiguity other clients resolve differently.
            failures.append(
                "redirect response carries conflicting Location "
                "headers; target cannot be verified: "
                + _short_repr([_redact_url(v)
                               for v in locations]))
    if check.get("expect_headers") \
            or check.get("not_expect_headers"):
        # Header assertions judge the final response (after
        # redirects): names case-insensitive, values exact after
        # trimming optional whitespace, any one of duplicate
        # response headers may match. Observed claimed headers
        # are recorded (scrubbed: a Set-Cookie value is a live
        # credential) so the receipt shows what was asserted.
        observed = {}

        def _shown_values(name, values):
            # A sensitive response header's value is a live
            # credential the server minted (X-Session-Token,
            # X-Pwd): scrubbing only known secrets wrote it into
            # the shared receipt and failure verbatim. Redact by
            # name, whatever the value.
            if _is_sensitive_header(name):
                return ["***" for _v in values[:8]] + (
                    [f"…<+{len(values) - 8} more values>"]
                    if len(values) > 8 else [])
            shown = [_evidence_text(
                _mask_secret_shaped_text(
                    _scrub_secret_values(v, secrets)))
                for v in values[:8]]
            if len(values) > 8:
                shown.append(
                    f"…<+{len(values) - 8} more values>")
            return shown

        def _header_values(name):
            values = resp_headers.get_all(name) \
                if resp_headers is not None else None
            # Obs-fold: the parser keeps "2\r\n 3"; RFC 9112
            # recipients that accept folding read "2 3", and a
            # claim cannot even spell the folded form (control
            # characters are rejected), so compare unfolded.
            # Chunked trailers are response headers too: a
            # trailer X-Powered-By was invisible here, so
            # not_expect_headers passed over a sent header.
            return [re.sub(r"\r\n[ \t]*|\n[ \t]*", " ", v).strip()
                    for v in values or []] + [
                        value for trailer_name, value in trailers
                        if trailer_name.lower() == name.lower()]

        if len(raw) > body_cap and resp_headers is not None \
                and [v.strip().lower() for v in
                     resp_headers.get_all("Transfer-Encoding")
                     or []] == ["chunked"]:
            # The read stopped at the cap before the final
            # chunk, so trailers were never read: a claimed
            # header could be sitting in them unread.
            failures.append(
                "chunked response body exceeds the read cap; "
                "trailer headers cannot be verified")

        for name, wanted in (check.get("expect_headers")
                             or {}).items():
            values = _header_values(name)
            if values:
                observed[name] = _shown_values(name, values)
            if wanted.strip() not in values:
                shown_wanted = ("***" if _is_sensitive_header(name)
                                else wanted.strip())
                failures.append(
                    f"response header {name!r} is "
                    f"{_shown_values(name, values) if values else 'absent'}, want "
                    f"{shown_wanted!r}")
        for name in check.get("not_expect_headers") or []:
            values = _header_values(name)
            if values:
                observed[name] = _shown_values(name, values)
                failures.append(
                    f"response header {name!r} is present "
                    f"({_shown_values(name, values)}), claim says "
                    f"it must be absent")
        if observed:
            evidence["response_headers"] = observed
    if decode_error:
        failures.append(decode_error)
    if (check.get("contains") or check.get("not_contains")) and (
            method == "HEAD" or status == 304
            or 100 <= status < 200):
        # HEAD/304/1xx responses carry no verifiable body by
        # definition (304 = "your cached copy is current", but this
        # check holds no cached copy; 101's bytes are the upgraded
        # protocol): contains would always fail and not_contains
        # would vacuously pass. 204/205 are genuinely empty, so
        # not_contains there stays honest.
        what = ("HEAD response" if method == "HEAD"
                else f"HTTP {status} response")
        failures.append(f"{what} has no body to verify; contains/"
                        "not_contains cannot be verified (use GET "
                        "on a 200 response)")
    elif not decode_error:
        contains_failures = _contains_failures(body, check,
                                               "response body")
        decoded = _decoded_body_texts(body, resp_headers)
        if decoded:
            # The consumer's text counts both ways: a needle only
            # present decoded (JSON \u escape, HTML entity)
            # satisfies contains, and a forbidden needle hiding
            # behind an escape fails not_contains.
            for needle in _as_list(check.get("contains")):
                if not isinstance(needle, str):
                    continue
                failure = (f"response body does not contain "
                           f"{_short_repr(needle)}")
                if failure in contains_failures and any(
                        variant in haystack_variant
                        for text in decoded
                        for variant in _search_norms(needle)
                        for haystack_variant
                        in _search_norms(text)):
                    contains_failures.remove(failure)
            for text in decoded if check.get("not_contains") \
                    else []:
                for failure in _contains_failures(
                        text,
                        {"not_contains":
                         check.get("not_contains")},
                        "response body"):
                    if failure not in contains_failures:
                        contains_failures.append(failure)
        if body_truncated:
            contains_failures = [
                f + f" (only the first {body_cap} bytes were searched)"
                if "does not contain" in f else f
                for f in contains_failures]
        failures += contains_failures
    if check.get("json_assertions"):
        if method == "HEAD" or status == 304 \
                or 100 <= status < 200:
            what = ("HEAD response" if method == "HEAD"
                    else f"HTTP {status} response")
            failures.append(
                f"{what} has no body to verify; json_assertions "
                f"cannot be verified (use GET on a 200 response)")
        elif decode_error:
            failures.append(
                "json_assertions cannot be verified: the "
                "response body could not be decoded")
        elif body_truncated:
            failures.append(
                f"response body exceeds {body_cap} bytes; "
                f"json_assertions cannot be verified over the "
                f"unread tail")
        elif status == 206:
            failures.append(
                "HTTP 206 partial content: json_assertions "
                "cannot be verified over a slice of the "
                "resource")
        else:
            observed_json, json_failures = \
                _json_assertion_failures(body, check, secrets)
            if observed_json is not None:
                evidence["json_assertions"] = observed_json
            failures += json_failures
    if status == 206 and check.get("not_contains"):
        # 206 is a slice of the resource (Range request or a
        # server answering partial unasked): forbidden text in
        # the unserved ranges is invisible, so not_contains over
        # the slice is a fake pass. contains stays honest — the
        # needle was in the bytes actually served.
        failures.append(
            "HTTP 206 partial content: not_contains cannot be "
            "verified over the unserved ranges of the resource")
    if body_truncated and check.get("not_contains"):
        # A forbidden needle past the read cap would be invisible:
        # inconclusive is a FAIL, never a pass.
        failures.append(
            f"response body exceeds {body_cap} bytes; not_contains "
            f"cannot be verified over the unread tail")
    # Shaped masking over failures too: an unsupported
    # Content-Encoding token or asserted header value carrying
    # an SSN/email quoted it verbatim, while the same text in
    # body_excerpt masked (json/text failures already mask).
    return evidence, [_mask_secret_shaped_text(
                          _scrub_secret_values(f, secrets))
                      for f in failures]
