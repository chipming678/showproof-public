"""Screenshot capture for the `screenshot` check type.

Two sources, one verdict path (see checks._check_screenshot):

- file: an existing screenshot on disk (agent took it with whatever
  browser tooling it has). Always supported, no browser needed here.
- url: capture it now with headless Chromium/Chrome, when one is
  available. Discovery order: explicit `chromium_path` in the check,
  $SHOWPROOF_CHROMIUM / $CHROME_PATH, PATH (chromium, chromium-browser,
  google-chrome, google-chrome-stable, chrome), common install paths,
  then a Playwright browser cache. When none is found the check FAILS
  with a clear error naming what was searched — it never silently
  passes, and file screenshots keep working without a browser.

No OCR: `contains_text` is deliberately unsupported. A screenshot check
proves the page rendered something real (exists, sized, not blank);
reading the words in it is the agent's job when it views the evidence.
Pair with a `url`/`text` check when exact wording must be proven.
"""
from __future__ import annotations

import glob
import math
import os
import re
import subprocess

# shutil/tempfile/urllib.* are imported inside capture_url /
# _shown_url: doctor imports this module only to find a browser,
# and urllib.request pulls http.client + ssl into every doctor
# run for a capture that never happens there.
from .toolpath import safe_env, safe_which

_PATH_NAMES = ("chromium", "chromium-browser", "google-chrome",
               "google-chrome-stable", "chrome")
_COMMON_PATHS = (
    "/usr/bin/chromium", "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
    "/opt/google/chrome/chrome", "/opt/chromium/chrome",
    "/snap/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
_PLAYWRIGHT_GLOBS = (
    "~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
    "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-linux*/headless_shell",
    "~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
)


def _candidate(candidate: str) -> str | None:
    """Resolve one configured browser name/path, or None.

    A bare name ("chromium") is a PATH lookup and goes through
    safe_which: checking isfile("chromium") instead would resolve
    it against the verifier's cwd, executing a stray ./chromium
    from an untrusted checkout. A value with a directory separator
    (or ~) is an explicit path and is checked as written.
    """
    path = os.path.expanduser(candidate)
    if "/" not in path and "\\" not in path:
        return safe_which(path)
    return path if os.path.isfile(path) and os.access(path, os.X_OK) \
        else None


def find_chromium(explicit: str | None = None) -> str | None:
    """Locate a Chromium/Chrome binary, or None. Explicit path wins;
    a bad explicit path returns None rather than falling back silently
    (the caller reports it)."""
    if explicit:
        return _candidate(explicit)
    for env in ("SHOWPROOF_CHROMIUM", "CHROME_PATH"):
        candidate = os.environ.get(env)
        if candidate:
            found = _candidate(candidate)
            if found:
                return found
    # safe_which skips empty PATH entries: shutil.which treats them
    # as the current directory, which would execute a stray
    # ./chromium from an untrusted checkout.
    for name in _PATH_NAMES:
        found = safe_which(name)
        if found:
            return found
    for candidate in _COMMON_PATHS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    for pattern in _PLAYWRIGHT_GLOBS:
        for candidate in sorted(glob.glob(os.path.expanduser(pattern)),
                                reverse=True):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def chromium_search_hint() -> str:
    return ("searched $SHOWPROOF_CHROMIUM/$CHROME_PATH, PATH for "
            + "/".join(_PATH_NAMES)
            + ", common install paths, and the Playwright cache")


# Mirrors checks._SENSITIVE_PARAM_*: screenshot.py cannot import
# checks (doctor imports this module light), and a capture error
# quoting the URL must redact the same values the receipt does.
# (This copy had drifted: pwd/passphrase/passcode/otp/bearer/
# cookie/pin/pass rode verbatim through capture errors while
# checks._redact_url redacted them.)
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
    import unicodedata
    import urllib.parse
    # Fold respellings first (mirrors checks): fullwidth/
    # invisible-split names read as api_key to a reviewer.
    folded = unicodedata.normalize(
        "NFKD", urllib.parse.unquote_plus(name))
    normalized = re.sub(r"[^a-z0-9]", "", folded.lower())
    return normalized in _SENSITIVE_PARAM_EXACT or any(
        token in normalized for token in _SENSITIVE_PARAM_SUBSTRINGS)


def _redact_params(text: str) -> str:
    out = []
    for part in re.split(r"([&;])", text):
        if part in ("&", ";") or "=" not in part:
            out.append(part)
            continue
        name, _, _value = part.partition("=")
        out.append(f"{name}=***" if _is_sensitive_param(name) else part)
    return "".join(out)


# Mirrors checks._PATH_PARAM_RE/_redact_path_params: the session-in-
# URL form (/x;jsessionid=<secret>) was redacted from evidence by
# checks._redact_url but rode verbatim through capture errors here.
_PATH_PARAM_RE = re.compile(r"([;/])([^/;=&]+)=([^/;]*)")


def _redact_path_params(path: str) -> str:
    def _sub(match):
        if _is_sensitive_param(match.group(2)):
            return f"{match.group(1)}{match.group(2)}=***"
        return match.group(0)
    return _PATH_PARAM_RE.sub(_sub, path)


def _shown_url(url: str) -> str:
    """URL with credentials redacted, for error messages: a password
    or ?api_key= in the claim URL must not land in the receipt.
    Userinfo alone was redacted before, so a capture failure quoted
    the full query/fragment secrets back into the failure text."""
    import urllib.parse
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        try:
            from .strength import redact_secrets
            return redact_secrets(url)
        except Exception:
            return url
    netloc = parts.netloc
    if netloc and "@" in netloc:
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parts.port
        except ValueError:
            port = None
        # Port 0 is real text in the URL; dropping it (falsy)
        # misquoted the claimed address in the error.
        netloc = "***@" + host \
            + (f":{port}" if port is not None else "")
    fragment = parts.fragment
    if "=" in fragment:
        fragment = _redact_params(fragment)
    shown = urllib.parse.urlunparse(parts._replace(
        netloc=netloc, path=_redact_path_params(parts.path),
        params=_redact_params(parts.params),
        query=_redact_params(parts.query), fragment=fragment))
    # Same bidi/control rule as checks._redact_url: raw U+202E
    # in a capture error reorders how the quoted URL reads.
    if any(ord(ch) < 32 or 127 <= ord(ch) <= 159
           or ch in _BIDI_CONTROLS for ch in shown):
        shown = "".join(
            "".join(f"%{byte:02X}" for byte in ch.encode())
            if ord(ch) < 32 or 127 <= ord(ch) <= 159
            or ch in _BIDI_CONTROLS else ch
            for ch in shown)
    if not shown.isascii() or " " in shown or "@" in shown:
        # Respelled/split userinfo or PII the structural
        # redaction cannot see (mirrors checks._redact_url);
        # strength is imported only on this error path.
        try:
            from .strength import redact_secrets
            shown = redact_secrets(shown)
        except Exception:
            pass
    return shown


_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069")


def _capture_tail(text: str, url: str, extra=()) -> str:
    """Last Chromium stderr lines worth showing a newcomer.

    Headless Chromium on a box with no session bus prefixes every
    failure with dbus noise (``ERROR:dbus/bus.cc:405] Failed to
    connect to the bus...``) that buries the one useful line
    (``Page load failed: net::ERR_CONNECTION_REFUSED``) and reads
    like showproof itself is broken. Drop known bus/GPU-init noise
    lines, keep the last three real ones."""
    scrubbed = _scrub_capture_output(text.strip(), url, extra)
    lines = [line for line in scrubbed.splitlines()
             if line.strip()
             and "dbus" not in line.lower()
             and "Failed to connect to the bus" not in line
             # Chromium-internal ERROR chatter (component updater,
             # GPU init) is not the capture failure; the page-load
             # line carrying net::ERR_* is.
             and not ("ERROR:" in line
                      and "ERR_" not in line
                      and "Page load failed" not in line)]
    return " | ".join(lines[-3:])[-500:]


def _scrub_capture_output(text: str, url: str, extra=()) -> str:
    """Chromium stderr with the claim URL's secrets removed: the
    browser echoes the full URL it was handed (userinfo password,
    sensitive query/fragment values, raw and percent-decoded), and
    the error tail goes into the shared receipt verbatim."""
    import urllib.parse
    # Internal paths (profile dir, capture temp file) are not
    # the claim's to share: Chromium stderr echoing its argv
    # wrote them into the receipt.
    secrets = [value for value in extra if value]
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        parts = None
    if parts is not None:
        if parts.username:
            # Token-in-username userinfo (http://<token>@host/):
            # Chromium echoes the URL it was handed, and scrubbing
            # only the password left the token in the error tail.
            secrets.append(parts.username)
        if parts.password:
            secrets.append(parts.password)
            # Chromium authenticates with Basic user:password; a
            # stderr line echoing that header carries the password
            # base64'd, which scrubbing the raw password missed.
            import base64
            for user in {parts.username or "",
                         urllib.parse.unquote(parts.username or "")}:
                for password in {parts.password,
                                 urllib.parse.unquote(parts.password)}:
                    raw = f"{user}:{password}".encode()
                    for encoded in (base64.b64encode(raw),
                                    base64.urlsafe_b64encode(raw)):
                        secrets.append(encoded.decode())
                        secrets.append(
                            encoded.decode().rstrip("="))
        for match in _PATH_PARAM_RE.finditer(parts.path):
            if match.group(3) and _is_sensitive_param(match.group(2)):
                secrets.append(match.group(3))
        for param_string in (parts.params, parts.query,
                             parts.fragment):
            for part in re.split(r"[&;]", param_string):
                name, sep, value = part.partition("=")
                if sep and value and _is_sensitive_param(name):
                    secrets.append(value)
    for secret in secrets:
        for form in {secret, urllib.parse.unquote(secret),
                     urllib.parse.unquote_plus(secret),
                     urllib.parse.quote(
                         urllib.parse.unquote(secret), safe="")}:
            if form:
                text = text.replace(form, "***")
    return text


def _kill_process_group(proc) -> None:
    """Kill the capture's whole process tree, best effort.

    subprocess.run(timeout=) kills only the direct child: Chromium's
    renderer/zygote children survived a capture timeout as orphans,
    still holding the profile dir (cookies included) after it was
    deleted under them, and able to write the screenshot after the
    check had already FAILed. The capture runs in its own session,
    so the group is exactly its tree. Also called after a normal
    exit for children the browser left behind."""
    import signal
    if os.name == "posix" and hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


# A capture PNG over this is not proof, it is a disk/bundle denial
# of service: a valid 1280x800 PNG carrying an 80MB ancillary chunk
# passed, was hashed, and was copied into the bundle. 64MiB is far
# past any honest viewport capture (a noisy 1280x800 PNG is ~3MB);
# shrink the viewport for a larger page. Mirrors the 64MiB proof
# caps in document.py.
MAX_CAPTURE_BYTES = 64 * 1024 * 1024
# Only the tail of browser output is ever quoted (last 3 lines,
# 500 chars); keeping more is pure memory risk. A fake/real browser
# flooding stderr held every byte in RAM via communicate() — 200MB
# of stderr cost ~600MB RSS before the bounded error tail applied.
_OUTPUT_TAIL_BYTES = 64 * 1024
_MAX_TIMEOUT_SECONDS = 86_400  # mirrors claim._MAX_TIMEOUT_SECONDS

# Launch flags that keep a capture deterministic and keep the
# browser's own housekeeping out of the shot's way. Without them
# a fresh-profile Chrome on a CI runner does first-run component
# updates, variations/safe-browsing fetches, sync and keyring
# access at startup: virtual time does not advance while network
# fetches are pending, so a background fetch that stalls parks
# even a trivial file:// capture until the capture timeout
# (observed in CI: a light/DPR-1 probe page timed out at 30s on
# one shard while the same test passed elsewhere). None of these
# change what the page renders, except the two pins the docs
# already promise: light colour scheme (preferredColorScheme=1;
# 0 is dark — without the pin, headless Chrome follows the OS
# theme, so "pinned light" was only true on light machines) and
# sRGB output. --password-store=basic/--use-mock-keychain stop
# a keyring prompt from hanging startup on a headless Linux box.
_CHROMIUM_CAPTURE_FLAGS = (
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--disable-extensions",
    "--disable-default-apps",
    "--disable-client-side-phishing-detection",
    "--disable-features=Translate,MediaRouter,OptimizationHints",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--no-default-browser-check",
    "--mute-audio",
    "--password-store=basic",
    "--use-mock-keychain",
    "--force-color-profile=srgb",
    "--blink-settings=preferredColorScheme=1",
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# The IEND chunk is always the last 12 bytes of a complete PNG.
_PNG_IEND = b"\x00\x00\x00\x00IEND\xaeB`\x82"
# How long a complete PNG may sit unchanged while the browser
# still has not exited before the capture is taken as done and
# the hung browser is killed (see _run_capture). Normal exit
# after writing the shot is near-instant; 2s is generous grace,
# and it only ever shortens a hang, never a healthy capture.
_CAPTURE_EXIT_GRACE_SECONDS = 2.0


def _capture_png_complete(path: str, size: int) -> bool:
    """True when `path` is a regular, unlinked file holding a
    whole PNG (signature + trailing IEND). Chromium writes the
    screenshot in one pass at the end of the capture, so a
    complete IEND means the pixels are all on disk; anything
    short of that (partial write, torn bytes) is not complete
    and a hang over it stays an honest timeout."""
    import stat as _stat
    if size < len(_PNG_SIGNATURE) + len(_PNG_IEND) \
            or size > MAX_CAPTURE_BYTES:
        return False
    try:
        info = os.lstat(path)
        if not _stat.S_ISREG(info.st_mode) or info.st_nlink != 1 \
                or info.st_size != size:
            return False
        with open(path, "rb") as fh:
            if fh.read(len(_PNG_SIGNATURE)) != _PNG_SIGNATURE:
                return False
            fh.seek(size - len(_PNG_IEND))
            return fh.read(len(_PNG_IEND)) == _PNG_IEND
    except OSError:
        return False


def _run_capture(proc, out_path: str, timeout: float):
    """Wait for the browser, draining output with a bounded tail.

    Returns (stdout_tail, stderr_tail, timed_out, oversize,
    completed). communicate() had three holes: it buffered
    unbounded stdout/stderr in memory, it waited for pipe EOF —
    a grandchild that inherited the pipes held a finished capture
    (parent exited 0, PNG written) until the timeout FAILed it —
    and nothing stopped the browser writing an unbounded PNG to
    disk. Here reader threads keep only the tail, the wait is on
    the process itself, leftover children are killed before the
    readers are joined, and the capture file is size-polled
    while it grows.

    `completed` covers the sibling hang: the browser writes the
    whole PNG, then never exits (shutdown stall, seen on CI
    Chrome). The shot is already finished — IEND on disk,
    unchanged across the grace window — so the hung process tree
    is killed and the capture stands, instead of the timeout
    discarding a complete screenshot and FAILing a page that
    rendered fine. A partial PNG never completes: a page whose
    network never settles writes nothing and still FAILs at the
    timeout, exactly as before. No retry is layered on top: a
    blind re-run would either break the timeout the claim set
    (long-poll pages would burn it twice) or split it and kill
    slow-but-honest captures that needed the full budget.
    """
    import threading
    import time
    tails = {}
    locks = {}

    def _drain(stream, key):
        # Shared bytearray: if a pipe-holder escaped the process
        # group, the join below times out and the snapshot must
        # still see what was drained so far.
        tail = tails[key]
        lock = locks[key]
        try:
            while True:
                chunk = stream.read1(65536) \
                    if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    break
                with lock:
                    tail += chunk
                    if len(tail) > _OUTPUT_TAIL_BYTES:
                        del tail[:len(tail) - _OUTPUT_TAIL_BYTES]
        except (OSError, ValueError):
            pass

    readers = []
    for key, stream in (("stdout", proc.stdout),
                        ("stderr", proc.stderr)):
        locks[key] = threading.Lock()
        tails[key] = bytearray()
        if stream is not None:
            reader = threading.Thread(
                target=_drain, args=(stream, key), daemon=True,
                name=f"showproof-capture-{key}")
            reader.start()
            readers.append(reader)
    deadline = time.monotonic() + timeout
    timed_out = oversize = completed = False
    complete_size = None
    complete_since = None
    while True:
        remaining = deadline - time.monotonic()
        try:
            proc.wait(timeout=max(0.0, min(0.05, remaining)))
            break
        except subprocess.TimeoutExpired:
            now = time.monotonic()
            try:
                size = os.path.getsize(out_path)
            except OSError:
                size = 0
            if size > MAX_CAPTURE_BYTES:
                oversize = True
                break
            if size and _capture_png_complete(out_path, size):
                if complete_size != size:
                    complete_size = size
                    complete_since = now
                elif now - complete_since \
                        >= _CAPTURE_EXIT_GRACE_SECONDS:
                    # Whole PNG on disk, unchanged for the grace
                    # window, browser still alive: the capture is
                    # done and only the exit is hung.
                    completed = True
                    break
            else:
                complete_size = None
                complete_since = None
            if remaining <= 0:
                # At the deadline a PNG already seen complete and
                # unchanged across polls was captured inside the
                # budget; only the exit overran it.
                if complete_since is not None \
                        and now - complete_since >= 0.1:
                    completed = True
                else:
                    timed_out = True
                break
    if timed_out or oversize or completed:
        _kill_process_group(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    # Kill children the browser left behind before joining readers:
    # they may hold the pipes (and the profile) open indefinitely.
    _kill_process_group(proc)
    for reader in readers:
        reader.join(timeout=2)
    out = {}
    for key in ("stdout", "stderr"):
        with locks[key]:
            out[key] = bytes(tails[key]).decode("utf-8", "replace")
    return (out["stdout"], out["stderr"], timed_out, oversize,
            completed)


def _discard_capture_tmp(capture_tmp: str) -> None:
    """Remove a failed capture's temp file (or whatever the
    browser left at that name) without following a link."""
    import shutil
    try:
        if os.path.isdir(capture_tmp) \
                and not os.path.islink(capture_tmp):
            shutil.rmtree(capture_tmp, ignore_errors=True)
        elif os.path.lexists(capture_tmp):
            os.unlink(capture_tmp)
    except OSError:
        pass


def capture_url(url: str, out_path: str, width: int = 1280,
                height: int = 800, timeout: float = 60,
                wait_ms: int = 2000,
                chromium_path: str | None = None) -> dict:
    """Capture `url` to `out_path` (PNG) with headless Chromium.

    Returns evidence dict; on failure {"ok": False, "error": ...}.
    Only http/https/file URLs are captured.
    """
    if not isinstance(url, str) or not re.match(
            r"(?:https?://|file:)", url, re.IGNORECASE):
        # "http:evil" has a scheme but no authority and Chromium
        # resolves it against something other than the claimed page.
        return {"ok": False,
                "error": "screenshot url must start with http://, "
                         "https://, or file:"}
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        # Chromium's URL parser strips tabs/newlines anywhere
        # in the URL, so "http://good\t@evil/" captures a
        # different origin than the text claims (and than the
        # HTTP probe judged). Refuse, do not guess.
        return {"ok": False,
                "error": "screenshot url must not contain control "
                         "characters (tab/newline); percent-encode "
                         "them"}
    if re.match(r"https?://", url, re.IGNORECASE) and "\\" in url:
        # Same divergence the probe refuses: Chromium reads a
        # backslash as a path separator, urllib as a character.
        return {"ok": False,
                "error": "screenshot url must not contain "
                         "backslashes; use forward slashes"}
    if re.match(r"https?://", url, re.IGNORECASE):
        # Invalid authority (host:99999, port 0, no host,
        # whitespace host): Chromium shots its error page
        # while a probe dropping the bad port vouched for the
        # default port's page. Refuse before launch, mirroring
        # checks._web_target_error.
        import urllib.parse
        try:
            parts = urllib.parse.urlparse(url)
            port = parts.port
        except ValueError:
            return {"ok": False,
                    "error": "screenshot url has an invalid port"}
        host = parts.hostname or ""
        if not host or port == 0 or any(
                ord(ch) <= 32 or ord(ch) == 127
                for ch in urllib.parse.unquote(host)):
            return {"ok": False,
                    "error": "screenshot url must name a host "
                             "and a usable port"}
    if re.match(r"file:(?!//)", url, re.IGNORECASE):
        # file:page.html / file:/abs: pin to an absolute file:// URL
        # here instead of letting Chromium guess against its cwd.
        rest = url[5:]
        suffix = ""
        for sep in ("?", "#"):
            at = rest.find(sep)
            if at != -1:
                suffix, rest = rest[at:], rest[:at]
                break
        import urllib.parse
        import urllib.request
        absolute = os.path.abspath(urllib.parse.unquote(rest))
        url = "file://" + urllib.request.pathname2url(absolute) \
            + suffix
    for field_name, value in (("viewport_width", width),
                              ("viewport_height", height),
                              ("wait_ms", wait_ms)):
        if isinstance(value, bool) or not isinstance(value, int) \
                or value <= 0:
            # wait_ms: 0 included: claim validation requires a
            # positive wait, and a direct/MCP dict bypassing it
            # captured with no virtual-time budget at all while
            # the error text here already said "positive".
            return {"ok": False,
                    "error": f"screenshot {field_name} must be a "
                             f"positive integer, got {value!r}"}
        cap = 600_000 if field_name == "wait_ms" else 16_384
        if value > cap:
            # A 1e9px window hangs Chromium until the capture
            # timeout; 16384 is Chromium's own window ceiling.
            return {"ok": False,
                    "error": f"screenshot {field_name} {value} is "
                             f"over the {cap} limit"}
    if width * height > 100_000_000:
        # Each side may be 16384, but 16384x16384 is 268 megapixels:
        # Chromium allocates ~1GB for a capture the image verdict
        # then refuses to decode (visual.MAX_IMAGE_PIXELS). A shot
        # that can never pass must fail before the browser launches,
        # not after the memory is spent.
        return {"ok": False,
                "error": f"screenshot viewport {width}x{height} is "
                         f"over the 100 megapixel capture limit; "
                         f"shrink the viewport"}
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) or timeout <= 0 \
            or timeout > _MAX_TIMEOUT_SECONDS:
        # subprocess.run(timeout=nan) never times out; timeout=0/-1
        # raises instead of reporting; an unbounded timeout parks
        # the check forever (claim validation caps it at 24h, a
        # direct/MCP dict bypassed that). Fail as a check.
        return {"ok": False,
                "error": f"screenshot timeout must be a positive "
                         f"number of seconds (at most "
                         f"{_MAX_TIMEOUT_SECONDS}), got {timeout!r}"}
    browser = find_chromium(chromium_path)
    if browser is None:
        if chromium_path:
            return {"ok": False,
                    "error": f"chromium_path {chromium_path!r} is not an "
                             f"executable file"}
        return {"ok": False,
                "error": "no headless Chromium/Chrome found for url "
                         "screenshot (" + chromium_search_hint() + "). "
                         "Install Chromium, set SHOWPROOF_CHROMIUM, or "
                         "take the screenshot yourself and use "
                         "{type: screenshot, path: ...} instead"}
    out_path = os.path.abspath(out_path)
    # Do not create the destination's parent chain yet: checking
    # the untouched web template (path REPLACE_ME/screenshot.png,
    # server down) left an empty REPLACE_ME/ directory behind --
    # a FAIL that litters the work tree. Capture into the nearest
    # existing ancestor and create the chain only when publishing
    # bytes that actually landed. An ancestor that exists as a
    # non-directory can never publish, so name it before launching.
    out_dir = os.path.dirname(out_path) or "."
    capture_dir = out_dir
    while not os.path.lexists(capture_dir):
        parent = os.path.dirname(capture_dir)
        if parent == capture_dir:
            break
        capture_dir = parent
    if not os.path.isdir(capture_dir):
        return {"ok": False, "browser": browser,
                "error": f"could not prepare screenshot capture "
                         f"path {out_path}: {capture_dir} is not "
                         f"a directory; capture to a .png path "
                         f"under a real directory"}
    if os.path.isdir(out_path) and not os.path.islink(out_path):
        # A directory dest can never publish; name it before
        # launching instead of crashing the check. Anything
        # else at the destination (previous capture, symlink)
        # is left exactly as it is until a successful capture
        # replaces it atomically below: unlinking it up front
        # destroyed the previous evidence on every failed
        # capture, and publishing a crashed browser's partial
        # PNG left torn bytes where a later path-only check
        # could judge them as a screenshot.
        return {"ok": False, "browser": browser,
                "error": f"could not prepare screenshot capture "
                         f"path {out_path}: it is a directory; "
                         f"capture to a .png file path"}
    previous_exists = os.path.lexists(out_path)
    # Capture to a private, unpredictable sibling name, publish to
    # out_path by atomic replace, and pin the captured bytes by
    # sha256. The destination is claim-chosen and known to every
    # sibling check: under --jobs a command check overwriting the
    # destination in a loop during/after capture composed a PASS
    # from pixels Chromium never produced (image hash from one
    # version, baseline diff from another; the end-of-run identity
    # re-verify only caught it when the final bytes happened to
    # differ from the judged hash). A name the sibling cannot
    # guess plus a capture-time hash the judged file must match
    # closes both windows.
    import uuid
    capture_tmp = os.path.join(
        capture_dir,
        f".showproof-capture-{uuid.uuid4().hex}.png")
    # A private profile dir per capture: without --user-data-dir,
    # parallel captures share the default Chromium profile and its
    # singleton lock, so concurrent screenshot checks fail or
    # serialize on each other (and leak state between pages).
    import shutil
    import tempfile
    profile_dir = tempfile.mkdtemp(prefix="showproof-chromium-")
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--no-sandbox",
        "--hide-scrollbars",
        "--no-first-run",
        *_CHROMIUM_CAPTURE_FLAGS,
        f"--user-data-dir={profile_dir}",
        "--force-device-scale-factor=1",
        f"--window-size={int(width)},{int(height)}",
        f"--virtual-time-budget={int(wait_ms)}",
        f"--screenshot={capture_tmp}",
        url,
    ]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=safe_env(),
            start_new_session=(os.name == "posix"))
    except OSError as exc:
        shutil.rmtree(profile_dir, ignore_errors=True)
        return {"ok": False, "browser": browser,
                "error": f"could not run headless Chromium: {exc}"}
    try:
        stdout, stderr, timed_out, oversize, completed = \
            _run_capture(proc, capture_tmp, timeout)
    finally:
        # Reap any children the browser left behind before deleting
        # the profile they may still hold (cookies included).
        _kill_process_group(proc)
        shutil.rmtree(profile_dir, ignore_errors=True)
    # Publish only a successful capture, atomically, hashing
    # it first: the caller FAILs if the file it then judges is
    # not byte-identical to what Chromium wrote here. A failed,
    # timed-out, oversize or empty capture publishes nothing —
    # the previous file at the destination stays untouched and
    # no partial PNG is left where a later path-only check
    # could judge torn bytes as a screenshot.
    import stat as _stat
    capture_size = 0
    capture_regular = False
    capture_linked = False
    try:
        info = os.lstat(capture_tmp)
    except OSError:
        info = None
    if info is not None:
        capture_regular = _stat.S_ISREG(info.st_mode)
        capture_size = info.st_size if capture_regular else 0
        # A symlink/hardlink at the capture name points at
        # bytes Chromium did not write in this run; publishing
        # it would move the link, not a capture.
        capture_linked = not capture_regular \
            or info.st_nlink != 1
    if capture_size > MAX_CAPTURE_BYTES:
        oversize = True
    captured_sha256 = None
    # Exit 0, or a complete PNG whose browser then hung on exit
    # and was killed (`completed`): both mean the shot on disk is
    # the finished capture. A nonzero exit on its own still
    # FAILs below, partial PNG or not.
    success = (not timed_out and not oversize
               and (proc.returncode == 0 or completed)
               and capture_regular
               and not capture_linked
               and 0 < capture_size <= MAX_CAPTURE_BYTES)
    if success:
        try:
            import hashlib
            digest = hashlib.sha256()
            with open(capture_tmp, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            captured_sha256 = digest.hexdigest()
            # Only now create the parent chain (see above): a
            # capture that produced nothing leaves no empty dirs.
            os.makedirs(out_dir, exist_ok=True)
            os.replace(capture_tmp, out_path)
        except OSError as exc:
            success = False
            _discard_capture_tmp(capture_tmp)
            return {"ok": False, "browser": browser,
                    "error": f"could not publish screenshot capture "
                             f"to {out_path}: "
                             f"{str(exc).replace(capture_tmp, 'capture temp file')}"}
    else:
        _discard_capture_tmp(capture_tmp)
    untouched = ("; the previous file at the destination was "
                 "left untouched" if previous_exists else "")
    if timed_out:
        return {"ok": False, "browser": browser,
                "error": f"headless Chromium timed out after "
                         f"{timeout}s capturing {_shown_url(url)}"
                         f"{untouched}"}
    if oversize:
        # Polled while growing, re-checked after exit (a fast
        # writer can finish between polls): either way the file
        # is not hashed/copied into the bundle as evidence, and
        # it is not published over the previous capture.
        return {"ok": False, "browser": browser,
                "error": f"headless Chromium capture of "
                         f"{_shown_url(url)} wrote {capture_size} "
                         f"bytes, over the "
                         f"{MAX_CAPTURE_BYTES // (1024 * 1024)}MiB "
                         f"screenshot capture limit; shrink the "
                         f"viewport{untouched}"}
    if proc.returncode != 0 and not completed:
        # A crashed browser that wrote a partial PNG first used to
        # count as a successful capture on file size alone; the
        # torn shot then judged as the page. Ambiguous capture
        # FAILs: nonzero exit is not proof, whatever bytes landed.
        tail = _capture_tail(stderr or stdout or "", url,
                             extra=(profile_dir, capture_tmp))
        wrote = (" (a partial screenshot was written and "
                 "disregarded)"
                 if capture_regular and capture_size > 0 else "")
        return {"ok": False, "browser": browser,
                "error": f"headless Chromium failed capturing "
                         f"{_shown_url(url)} (exit {proc.returncode})"
                         f"{wrote}{untouched}"
                         + (f": {tail}" if tail else "")}
    if not success:
        tail = _capture_tail(stderr or stdout or "", url,
                             extra=(profile_dir, capture_tmp))
        what = ("produced a link or non-regular file instead of "
                "a screenshot; it was disregarded"
                if info is not None and capture_linked
                else "produced no screenshot")
        return {"ok": False, "browser": browser,
                "error": f"headless Chromium {what} for "
                         f"{_shown_url(url)} (exit {proc.returncode})"
                         f"{untouched}"
                         + (f": {tail}" if tail else "")}
    result = {"ok": True, "browser": browser,
              "captured_path": out_path,
              "captured_sha256": captured_sha256,
              "viewport": {"width": int(width),
                           "height": int(height)}}
    if completed and proc.returncode != 0:
        # Honest receipt: the pixels are the finished capture,
        # but the browser had to be killed after writing them.
        result["browser_hung_after_capture"] = True
    return result


# ------------------------------------------------------------ UI probe --
# Deterministic rendered-page assertions (console errors, visible
# text, horizontal overflow, clipped text, overlapping interactive
# elements) over the DevTools protocol. No LLM, no OCR: the probe
# reads the live DOM geometry/text Chromium itself laid out.

_UI_PROBE_JS = r"""
(() => {
  const els = [];
  const all = document.querySelectorAll('body, body *');
  const pathOf = (el) => {
    const parts = [];
    let node = el;
    while (node && node !== document.body) {
      const parent = node.parentElement;
      if (!parent) break;
      parts.unshift(Array.prototype.indexOf.call(parent.children, node));
      node = parent;
    }
    return parts.join('/');
  };
  for (const el of all) {
    if (els.length >= 5000) break;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden'
        || parseFloat(style.opacity || '1') === 0) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const tag = el.tagName.toLowerCase();
    const interactive = ['a','button','input','select','textarea',
      'summary'].includes(tag)
      || el.getAttribute('role') === 'button'
      || el.hasAttribute('onclick');
    let clip = null;
    for (let node = el.parentElement; node;
         node = node.parentElement) {
      const ns = getComputedStyle(node);
      if (!['hidden','clip'].includes(ns.overflowX)
          && !['hidden','clip'].includes(ns.overflowY)) continue;
      const nr = node.getBoundingClientRect();
      const box = {
        x: ['hidden','clip'].includes(ns.overflowX) ? nr.x : -1e9,
        y: ['hidden','clip'].includes(ns.overflowY) ? nr.y : -1e9,
        right: ['hidden','clip'].includes(ns.overflowX)
          ? nr.x + nr.width : 1e9,
        bottom: ['hidden','clip'].includes(ns.overflowY)
          ? nr.y + nr.height : 1e9};
      clip = clip ? {
        x: Math.max(clip.x, box.x), y: Math.max(clip.y, box.y),
        right: Math.min(clip.right, box.right),
        bottom: Math.min(clip.bottom, box.bottom)} : box;
    }
    const ownText = Array.from(el.childNodes)
      .filter(n => n.nodeType === 3)
      .map(n => n.textContent).join(' ').replace(/\s+/g, ' ').trim();
    if (!interactive && !ownText) continue;
    els.push({
      tag, path: pathOf(el), interactive,
      label: (el.id ? '#' + el.id : '')
        + (typeof el.className === 'string' && el.className
           ? '.' + el.className.trim().split(/\s+/).join('.') : ''),
      text: (ownText || el.getAttribute('aria-label') || '').slice(0, 80),
      x: rect.x, y: rect.y, width: rect.width, height: rect.height,
      scroll_width: el.scrollWidth, client_width: el.clientWidth,
      scroll_height: el.scrollHeight, client_height: el.clientHeight,
      overflow_x: style.overflowX, overflow_y: style.overflowY,
      position: style.position, clip_rect: clip,
    });
  }
  const doc = document.documentElement;
  return {
    title: document.title || '',
    text: (document.body ? document.body.innerText : '').slice(0, 200000),
    inner_width: window.innerWidth, inner_height: window.innerHeight,
    scroll_width: Math.max(doc.scrollWidth,
                           document.body ? document.body.scrollWidth : 0),
    elements: els,
  };
})()
"""


def _norm_text(value) -> str:
    return " ".join(str(value).split())


def analyze_ui_probe(probe, viewport_name: str, options: dict):
    """(summary, failures) for one viewport's DOM probe.

    Pure and deterministic so the geometry rules are unit-testable
    without a browser. options: require_text list, and booleans
    no_console_errors / no_horizontal_overflow /
    no_clipped_elements / no_overlap. Console errors ride on the
    probe dict (collected from CDP events by the caller)."""
    failures = []
    if not isinstance(probe, dict):
        return {}, [f"screenshot UI probe at viewport "
                    f"{viewport_name!r} returned no DOM data; the "
                    f"page did not render for inspection"]
    inner_w = probe.get("inner_width") or 0
    inner_h = probe.get("inner_height") or 0
    scroll_w = probe.get("scroll_width") or 0
    overflow_px = max(0, int(scroll_w - inner_w)) \
        if isinstance(scroll_w, (int, float)) \
        and isinstance(inner_w, (int, float)) else 0
    text = _norm_text(probe.get("text") or "")
    console_errors = [str(e)[:300]
                      for e in probe.get("console_errors") or []][:20]
    elements = [e for e in probe.get("elements") or []
                if isinstance(e, dict)]

    def _in_viewport(el):
        if not inner_w or not inner_h:
            return True
        x, y = el.get("x") or 0, el.get("y") or 0
        return x < inner_w and y < inner_h \
            and x + (el.get("width") or 0) > 0 \
            and y + (el.get("height") or 0) > 0

    # innerText includes below-the-fold content: a quiz button
    # under the fold "renders" in the DOM while the screenshot
    # shows none of it. When element geometry is available,
    # required text must appear on an element intersecting the
    # viewport; the whole-page text is only a fallback for
    # probes without geometry.
    if elements and inner_h:
        visible_text = _norm_text(" ".join(
            str(e.get("text") or "") for e in elements
            if _in_viewport(e)))
        missing = [t for t in options.get("require_text") or []
                   if _norm_text(t) not in text
                   or _norm_text(t) not in visible_text]
    else:
        missing = [t for t in options.get("require_text") or []
                   if _norm_text(t) not in text]
    clipped = []
    partially_below_fold = []
    below_fold_interactive = 0
    for el in elements:
        reasons = []
        x = el.get("x") or 0
        y = el.get("y") or 0
        right = x + (el.get("width") or 0)
        bottom = y + (el.get("height") or 0)
        if el.get("interactive") and inner_h \
                and y >= inner_h:
            below_fold_interactive += 1
        if el.get("interactive"):
            # A control sliced by the fold is the clipped-button
            # defect even with no text (icon/input) and even
            # though a fully below-fold control is ordinary
            # scroll content. Partial intersection is the line:
            # fit the viewport to the page, or move the fold to
            # a section boundary, instead of cutting a control.
            if inner_h and y < inner_h - 1 and bottom > inner_h + 1:
                reasons.append(
                    f"interactive element partially below the "
                    f"{inner_h}px fold ({y:.0f}..{bottom:.0f}px; "
                    f"{bottom - inner_h:.0f}px cut off)")
                partially_below_fold.append({
                    "element": f"{el.get('tag')}"
                               f"{el.get('label') or ''}",
                    "text": str(el.get("text") or "")[:60],
                    "y": round(y), "bottom": round(bottom),
                    "fold_px": inner_h,
                    "cut_off_px": round(bottom - inner_h)})
            if inner_h and y < -1 and bottom > 1:
                reasons.append(
                    f"interactive element partially above the "
                    f"viewport ({y:.0f}..{bottom:.0f}px)")
            if inner_w and ((x < -1 and right > 1)
                            or (x < inner_w - 1
                                and right > inner_w + 1)):
                reasons.append(
                    f"interactive element partially outside the "
                    f"{inner_w}px viewport horizontally "
                    f"({x:.0f}..{right:.0f}px)")
        clip = el.get("clip_rect")
        if isinstance(clip, dict) and (el.get("interactive")
                                       or el.get("text")):
            cx = clip.get("x")
            cy = clip.get("y")
            cright = clip.get("right")
            cbottom = clip.get("bottom")
            intersects = (
                (cx is None or right > cx + 1)
                and (cright is None or x < cright - 1)
                and (cy is None or bottom > cy + 1)
                and (cbottom is None or y < cbottom - 1))
            cut = (
                (cx is not None and cx > -1e8 and x < cx - 1)
                or (cy is not None and cy > -1e8 and y < cy - 1)
                or (cright is not None and cright < 1e8
                    and right > cright + 1)
                or (cbottom is not None and cbottom < 1e8
                    and bottom > cbottom + 1))
            if intersects and cut:
                reasons.append(
                    "element is cut by an overflow-hidden/clip "
                    "ancestor")
        if el.get("text") or el.get("interactive"):
            if (el.get("scroll_width") or 0) > \
                    (el.get("client_width") or 0) + 1 \
                    and el.get("overflow_x") in ("hidden", "clip"):
                reasons.append("text wider than its box "
                               "(overflow-x hidden)")
            if (el.get("scroll_height") or 0) > \
                    (el.get("client_height") or 0) + 1 \
                    and el.get("overflow_y") in ("hidden", "clip"):
                reasons.append("text taller than its box "
                               "(overflow-y hidden)")
            if inner_w and (x < -1 or right > inner_w + 1):
                reasons.append(
                    f"extends past the {inner_w}px viewport "
                    f"({x:.0f}..{right:.0f}px)")
            y = el.get("y") or 0
            bottom = y + (el.get("height") or 0)
            # Partially below/above the fold is clipped in the
            # shot (the quiz button cut by the bottom edge);
            # wholly below the fold is ordinary scrollable
            # layout, counted in evidence but not clipped.
            if inner_h and y < inner_h and bottom > inner_h + 1:
                reasons.append(
                    f"extends below the {inner_h}px viewport "
                    f"fold ({y:.0f}..{bottom:.0f}px; cut off "
                    f"in the screenshot)")
            if inner_h and y < -1 and bottom > 0:
                reasons.append(
                    f"extends above the viewport "
                    f"({y:.0f}..{bottom:.0f}px)")
        if reasons:
            clipped.append({
                "element": f"{el.get('tag')}{el.get('label') or ''}",
                "text": str(el.get("text") or "")[:60],
                "reasons": reasons})
    overlaps = []
    interactive = [e for e in elements if e.get("interactive")]
    for i, a in enumerate(interactive):
        for b in interactive[i + 1:]:
            pa, pb = str(a.get("path") or ""), str(b.get("path") or "")
            if pa and pb and (pb.startswith(pa + "/")
                              or pa.startswith(pb + "/")):
                continue  # ancestor/descendant nesting is layout
            ox = min((a.get("x") or 0) + (a.get("width") or 0),
                     (b.get("x") or 0) + (b.get("width") or 0)) \
                - max(a.get("x") or 0, b.get("x") or 0)
            oy = min((a.get("y") or 0) + (a.get("height") or 0),
                     (b.get("y") or 0) + (b.get("height") or 0)) \
                - max(a.get("y") or 0, b.get("y") or 0)
            if ox <= 2 or oy <= 2:
                continue
            area = ox * oy
            smaller = min((a.get("width") or 0) * (a.get("height") or 0),
                          (b.get("width") or 0) * (b.get("height") or 0))
            if smaller and area > 100 and area > 0.25 * smaller:
                overlaps.append({
                    "a": f"{a.get('tag')}{a.get('label') or ''} "
                         f"{str(a.get('text') or '')[:40]!r}",
                    "b": f"{b.get('tag')}{b.get('label') or ''} "
                         f"{str(b.get('text') or '')[:40]!r}",
                    "overlap_px": [round(ox), round(oy)]})
    summary = {
        "title": str(probe.get("title") or "")[:200],
        "console_errors": console_errors,
        "horizontal_overflow_px": overflow_px,
        "missing_text": missing,
        "clipped_elements": clipped[:10],
        "partially_below_fold": partially_below_fold[:10],
        "below_fold_interactive": below_fold_interactive,
        "overlapping_interactive": overlaps[:10],
        "elements_probed": len(elements),
    }
    where = f"viewport {viewport_name!r}"
    if options.get("no_console_errors") and console_errors:
        failures.append(
            f"screenshot page has {len(console_errors)} console "
            f"error(s) at {where}: {console_errors[0]}")
    for item in missing:
        failures.append(
            f"screenshot page at {where} does not visibly render "
            f"required text {_norm_text(item)!r} (DOM innerText; "
            f"not OCR)")
    if options.get("no_horizontal_overflow") and overflow_px > 1:
        failures.append(
            f"screenshot page overflows horizontally at {where}: "
            f"content is {overflow_px}px wider than the "
            f"{inner_w}px viewport")
    if options.get("no_clipped_elements") and clipped:
        shown = "; ".join(
            f"{item['element']} {item['text']!r} "
            f"({'; '.join(item['reasons'])})"
            for item in clipped[:3])
        failures.append(
            f"screenshot page has {len(clipped)} clipped "
            f"element(s) at {where}: {shown}")
    if options.get("no_overlap") and overlaps:
        first = overlaps[0]
        failures.append(
            f"screenshot page has {len(overlaps)} overlapping "
            f"interactive element pair(s) at {where}: "
            f"{first['a']} overlaps {first['b']} by "
            f"{first['overlap_px'][0]}x{first['overlap_px'][1]}px")
    return summary, failures


class _CdpError(Exception):
    pass


class _WebSocket:
    """Minimal RFC6455 client for the local DevTools socket.

    Stdlib only (no websocket dependency): handshake, masked text
    frames out, fragmented/ping frames in, bounded message size."""

    def __init__(self, url: str, timeout: float):
        import base64
        import socket
        import urllib.parse
        parts = urllib.parse.urlparse(url)
        if parts.scheme != "ws" or parts.hostname not in (
                "127.0.0.1", "localhost", "::1"):
            raise _CdpError("DevTools socket is not local")
        self.sock = socket.create_connection(
            (parts.hostname, parts.port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        self.sock.sendall((
            f"GET {path} HTTP/1.1\r\nHost: {parts.netloc}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise _CdpError("DevTools socket closed in handshake")
            self._buf += chunk
            if len(self._buf) > 65536:
                raise _CdpError("DevTools handshake oversize")
        head, self._buf = self._buf.split(b"\r\n\r\n", 1)
        if b" 101" not in head.split(b"\r\n", 1)[0]:
            raise _CdpError("DevTools socket refused upgrade")

    def _read_exact(self, count: int) -> bytes:
        while len(self._buf) < count:
            chunk = self.sock.recv(262144)
            if not chunk:
                raise _CdpError("DevTools socket closed")
            self._buf += chunk
        out, self._buf = self._buf[:count], self._buf[count:]
        return out

    def send_text(self, text: str) -> None:
        import struct
        payload = text.encode()
        mask = os.urandom(4)
        header = bytearray([0x81])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", len(payload))
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", len(payload))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytes([0x80 | opcode, 0x80 | len(payload)])
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def recv_text(self) -> str:
        fragments = []
        total = 0
        while True:
            first, second = self._read_exact(2)
            fin, opcode = first & 0x80, first & 0x0F
            length = second & 0x7F
            if length == 126:
                import struct
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                import struct
                length = struct.unpack(">Q", self._read_exact(8))[0]
            if second & 0x80:
                mask = self._read_exact(4)
            else:
                mask = None
            if length > 128 * 1024 * 1024:
                raise _CdpError("DevTools message oversize")
            payload = self._read_exact(length) if length else b""
            if mask:
                payload = bytes(b ^ mask[i % 4]
                                for i, b in enumerate(payload))
            if opcode == 9:  # ping -> pong
                self._send_frame(0xA, payload[:125])
                continue
            if opcode == 8:
                raise _CdpError("DevTools socket closed by browser")
            total += len(payload)
            if total > 128 * 1024 * 1024:
                raise _CdpError("DevTools message oversize")
            fragments.append(payload)
            if fin:
                return b"".join(fragments).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class _Cdp:
    def __init__(self, ws_url: str, timeout: float):
        import json as _json
        self._json = _json
        self.ws = _WebSocket(ws_url, timeout)
        self._next_id = 0
        self.events = []

    def call(self, method: str, params=None, timeout: float = 30):
        import socket
        import time
        self._next_id += 1
        call_id = self._next_id
        self.ws.sock.settimeout(timeout)
        self.ws.send_text(self._json.dumps(
            {"id": call_id, "method": method, "params": params or {}}))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _CdpError(f"DevTools {method} timed out")
            self.ws.sock.settimeout(remaining)
            try:
                message = self._json.loads(self.ws.recv_text())
            except socket.timeout:
                raise _CdpError(f"DevTools {method} timed out")
            if message.get("id") == call_id:
                if "error" in message:
                    raise _CdpError(
                        f"DevTools {method} failed: "
                        f"{str(message['error'])[:300]}")
                return message.get("result") or {}
            if "method" in message:
                self.events.append(message)

    def wait_event(self, method: str, timeout: float) -> bool:
        import socket
        import time
        deadline = time.monotonic() + timeout
        while True:
            for index, event in enumerate(self.events):
                if event.get("method") == method:
                    del self.events[index]
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self.ws.sock.settimeout(remaining)
            try:
                message = self._json.loads(self.ws.recv_text())
            except socket.timeout:
                return False
            if "method" in message:
                self.events.append(message)

    def drain(self, seconds: float) -> None:
        import socket
        import time
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.ws.sock.settimeout(
                max(0.01, deadline - time.monotonic()))
            try:
                message = self._json.loads(self.ws.recv_text())
            except (socket.timeout, TimeoutError):
                return
            if "method" in message:
                self.events.append(message)

    def console_errors(self):
        errors = []
        for event in self.events:
            method = event.get("method")
            params = event.get("params") or {}
            if method == "Runtime.consoleAPICalled" and \
                    params.get("type") in ("error", "assert"):
                parts = []
                for arg in params.get("args") or []:
                    parts.append(str(arg.get("value")
                                     or arg.get("description") or ""))
                errors.append("console." + str(params.get("type"))
                              + ": " + " ".join(parts).strip())
            elif method == "Runtime.exceptionThrown":
                detail = params.get("exceptionDetails") or {}
                exc = detail.get("exception") or {}
                errors.append("uncaught exception: " + str(
                    exc.get("description") or detail.get("text")
                    or "unknown"))
            elif method == "Log.entryAdded":
                entry = params.get("entry") or {}
                if entry.get("level") == "error":
                    errors.append("browser log: "
                                  + str(entry.get("text") or ""))
        return errors


def _publish_capture_bytes(data: bytes, out_path: str):
    """Atomically publish captured PNG bytes; returns sha256."""
    import hashlib
    import uuid
    out_path = os.path.abspath(out_path)
    out_dir = os.path.dirname(out_path) or "."
    capture_dir = out_dir
    while not os.path.lexists(capture_dir):
        parent = os.path.dirname(capture_dir)
        if parent == capture_dir:
            break
        capture_dir = parent
    if not os.path.isdir(capture_dir):
        raise OSError(f"{capture_dir} is not a directory")
    if os.path.isdir(out_path) and not os.path.islink(out_path):
        raise OSError(f"{out_path} is a directory")
    tmp = os.path.join(capture_dir,
                       f".showproof-capture-{uuid.uuid4().hex}.png")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.makedirs(out_dir, exist_ok=True)
        os.replace(tmp, out_path)
    except OSError:
        _discard_capture_tmp(tmp)
        raise
    return hashlib.sha256(data).hexdigest()


def capture_ui_url(url: str, captures: list, timeout: float = 60,
                   wait_ms: int = 2000,
                   chromium_path: str | None = None) -> dict:
    """Capture `url` at several viewports + DOM probe, via CDP.

    captures: [{name, path, width, height}]. Returns {ok, browser,
    captures: [{name, path, captured_sha256, viewport, probe}],
    error?}. Fail-closed: no browser / CDP failure / oversize /
    timeout is ok=False and publishes nothing for that viewport."""
    import base64
    import json as _json
    import shutil
    import tempfile
    import time
    import urllib.request
    # Reuse capture_url's URL validation by shape: only http(s)/file,
    # no controls/backslashes, file: pinned absolute.
    if not isinstance(url, str) or not re.match(
            r"(?:https?://|file:)", url, re.IGNORECASE):
        return {"ok": False,
                "error": "screenshot url must start with http://, "
                         "https://, or file:"}
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return {"ok": False,
                "error": "screenshot url must not contain control "
                         "characters (tab/newline); percent-encode them"}
    if re.match(r"https?://", url, re.IGNORECASE) and "\\" in url:
        return {"ok": False,
                "error": "screenshot url must not contain "
                         "backslashes; use forward slashes"}
    if re.match(r"file:(?!//)", url, re.IGNORECASE):
        rest = url[5:]
        suffix = ""
        for sep in ("?", "#"):
            at = rest.find(sep)
            if at != -1:
                suffix, rest = rest[at:], rest[:at]
                break
        import urllib.parse
        absolute = os.path.abspath(urllib.parse.unquote(rest))
        url = "file://" + urllib.request.pathname2url(absolute) + suffix
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) or timeout <= 0 \
            or timeout > _MAX_TIMEOUT_SECONDS:
        return {"ok": False,
                "error": f"screenshot timeout must be a positive "
                         f"number of seconds (at most "
                         f"{_MAX_TIMEOUT_SECONDS}), got {timeout!r}"}
    browser = find_chromium(chromium_path)
    if browser is None:
        if chromium_path:
            return {"ok": False,
                    "error": f"chromium_path {chromium_path!r} is not "
                             f"an executable file"}
        return {"ok": False,
                "error": "no headless Chromium/Chrome found for url "
                         "screenshot (" + chromium_search_hint() + "). "
                         "Install Chromium, set SHOWPROOF_CHROMIUM, or "
                         "take the screenshot yourself and use "
                         "{type: screenshot, path: ...} instead"}
    deadline = time.monotonic() + timeout
    profile_dir = tempfile.mkdtemp(prefix="showproof-chromium-")
    cmd = [browser, "--headless=new", "--disable-gpu",
           "--disable-dev-shm-usage", "--no-sandbox",
           "--hide-scrollbars", "--no-first-run",
           *_CHROMIUM_CAPTURE_FLAGS,
           f"--user-data-dir={profile_dir}",
           "--force-device-scale-factor=1",
           "--remote-debugging-address=127.0.0.1",
           "--remote-debugging-port=0", "about:blank"]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=safe_env(), start_new_session=(os.name == "posix"))
    except OSError as exc:
        shutil.rmtree(profile_dir, ignore_errors=True)
        return {"ok": False, "browser": browser,
                "error": f"could not run headless Chromium: {exc}"}
    results = []
    cdp = None
    try:
        # DevToolsActivePort: "<port>\n<browser ws path>"
        port_file = os.path.join(profile_dir, "DevToolsActivePort")
        port = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with open(port_file, encoding="utf-8") as fh:
                    port = int(fh.read().splitlines()[0])
                break
            except (OSError, ValueError, IndexError):
                time.sleep(0.05)
        if not port:
            raise _CdpError("headless Chromium did not open a "
                            "DevTools port")
        remaining = max(1.0, deadline - time.monotonic())
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json/list",
                timeout=min(10.0, remaining)) as resp:
            targets = _json.loads(resp.read(1 << 20))
        page = next((t for t in targets
                     if t.get("type") == "page"
                     and t.get("webSocketDebuggerUrl")), None)
        if page is None:
            raise _CdpError("headless Chromium exposed no page target")
        cdp = _Cdp(page["webSocketDebuggerUrl"],
                   timeout=min(30.0, remaining))
        for method in ("Page.enable", "Runtime.enable", "Log.enable"):
            cdp.call(method, timeout=max(1.0, deadline - time.monotonic()))
        for spec in captures:
            width, height = int(spec["width"]), int(spec["height"])
            cdp.events.clear()
            cdp.call("Emulation.setDeviceMetricsOverride", {
                "width": width, "height": height,
                "deviceScaleFactor": 1,
                "mobile": width <= 600,
            }, timeout=max(1.0, deadline - time.monotonic()))
            nav = cdp.call("Page.navigate", {"url": url},
                           timeout=max(1.0, deadline - time.monotonic()))
            if nav.get("errorText"):
                raise _CdpError(
                    f"page load failed: {nav['errorText']}")
            cdp.wait_event("Page.loadEventFired",
                           timeout=max(0.1, deadline - time.monotonic()))
            settle = min(wait_ms / 1000.0,
                         max(0.0, deadline - time.monotonic()))
            if settle > 0:
                cdp.drain(settle)
            evaluated = cdp.call("Runtime.evaluate", {
                "expression": _UI_PROBE_JS,
                "returnByValue": True, "awaitPromise": False,
            }, timeout=max(1.0, deadline - time.monotonic()))
            if evaluated.get("exceptionDetails"):
                raise _CdpError("UI probe evaluation failed in page")
            probe = (evaluated.get("result") or {}).get("value")
            shot = cdp.call("Page.captureScreenshot", {
                "format": "png", "captureBeyondViewport": False,
            }, timeout=max(1.0, deadline - time.monotonic()))
            data_b64 = shot.get("data") or ""
            if len(data_b64) > (MAX_CAPTURE_BYTES * 4 // 3 + 1024):
                raise _CdpError(
                    "capture exceeds the 64MiB screenshot limit; "
                    "shrink the viewport")
            data = base64.b64decode(data_b64, validate=True)
            if not data or len(data) > MAX_CAPTURE_BYTES:
                raise _CdpError("capture produced no usable PNG")
            if isinstance(probe, dict):
                probe["console_errors"] = cdp.console_errors()
            sha = _publish_capture_bytes(data, spec["path"])
            results.append({
                "name": spec["name"], "path": os.path.abspath(spec["path"]),
                "captured_sha256": sha,
                "viewport": {"width": width, "height": height},
                "probe": probe})
        return {"ok": True, "browser": browser, "captures": results}
    except Exception as exc:  # CDP/IO/timeout: fail closed, named
        return {"ok": False, "browser": browser, "captures": results,
                "error": "headless Chromium UI capture failed for "
                         f"{_shown_url(url)}: "
                         f"{_scrub_capture_output(str(exc), url, extra=(profile_dir,))[:400]}"}
    finally:
        if cdp is not None:
            cdp.ws.close()
        _kill_process_group(proc)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        shutil.rmtree(profile_dir, ignore_errors=True)
