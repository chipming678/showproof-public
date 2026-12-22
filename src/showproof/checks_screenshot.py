"""The screenshot check runner.

Extracted mechanically from checks.py: _check_screenshot
(headless-Chromium capture judging, UI-probe plan, baseline
comparison) and _probe_http_status (the pre-capture HTTP status
probe, so a styled 404/login page cannot screenshot its way to a
PASS).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_screenshot`, ...) keep working and
keep naming the same objects. This module imports only the
standard library plus .claim, .checks_core, .checks_image,
.checks_network, .checks_text and .checks_url at top
level, so there is no import cycle; screenshot.py / visual.py
stay function-local imports exactly as they were inside
checks.py. New code should import from here directly.
Monkeypatch where a name is looked up: _check_screenshot
resolves _check_image / _image_dimensions in checks_image and
_web_opener / _shutdown_sockets in checks_url, so patches aimed
at those callers belong in those modules, not on checks.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from .checks_core import (
    _claim_evidence_path,
    _copy_evidence,
    _evidence_suffix,
    _resolve,
    _same_file,
    _sha256,
)
from .checks_image import (
    _check_image,
    _format_extension_mismatch,
    _image_dimensions,
    _image_structure_failure,
    _svg_active_content,
)
from .checks_network import (
    _collect_header_secrets,
    _collect_url_secrets,
    _normalize_web_url,
    _redact_url,
    _scrub_secret_values,
    _scrub_url_secrets,
    _split_url_userinfo,
    _web_target_error,
)
from .checks_text import _short_repr
from .checks_url import (
    _friendly_request_error,
    _response_malformed_headers,
    _shutdown_sockets,
    _web_opener,
)
from .claim import AESTHETIC_FIELDS


# ---------------------------------------------------------- screenshot ---


def _probe_http_status(url: str, timeout: float,
                       safe_network: bool = False):
    """(status, final_url) following redirects, or (None, error).

    A styled 404/login page screenshots beautifully and is not blank,
    so pixel checks alone cannot tell it from the claimed page; the
    HTTP status can. Network errors return (None, error): Chromium
    screenshots its own error page just as happily, so the caller
    must FAIL on None rather than trust the capture. URL userinfo is
    sent as Basic auth (as Chromium would) and redacted from every
    returned string.
    """
    if "\\" in url:
        # Browser and urllib fetch different origins for backslash
        # URLs; the probe must not vouch for a different page than
        # Chromium screenshots.
        return None, "url must not contain backslashes"
    target_error = _web_target_error(url)
    if target_error:
        # host:99999 dropped its port and probed the default
        # port's 200 while Chromium shot its error page: the
        # pair composed a PASS for a page nobody claimed.
        return None, f"url target refused ({target_error})"
    clean, auth = _split_url_userinfo(url)
    headers = {"User-Agent": "showproof/0.1"}
    if auth:
        headers["Authorization"] = auth
    request = urllib.request.Request(_normalize_web_url(clean),
                                     headers=headers)
    registry: set = set()
    secret_sink: list = []
    # cookies=True: Chromium keeps cookies across the redirect
    # chain it captures, so the probe must too. Without a jar, a
    # site that sets a session cookie and redirects to /app probed
    # as final_url /login (200) while the capture landed on /app —
    # the receipt vouched for a page the shot never showed (and
    # the reverse login-wall case probed clean).
    opener = _web_opener(True, registry, cookies=True,
                         secret_sink=secret_sink,
                         safe_network=safe_network)
    # `timeout` is a total deadline here too: a redirect chain of
    # slow hops (or a header drip) reset urllib's per-read timeout
    # on every hop and held the probe for minutes.
    holder: dict = {}

    def _fetch():
        try:
            with opener.open(request, timeout=timeout) as resp:
                if _response_malformed_headers(resp):
                    holder["result"] = (
                        None, "malformed response header line; "
                        "the header block cannot be verified")
                else:
                    holder["result"] = (resp.status,
                                        _redact_url(resp.geturl()))
        except urllib.error.HTTPError as exc:
            if _response_malformed_headers(exc):
                holder["result"] = (
                    None, "malformed response header line; "
                    "the header block cannot be verified")
            else:
                holder["result"] = (exc.code,
                                    _redact_url(exc.geturl()))
        except Exception as exc:
            holder["result"] = (
                None, _friendly_request_error(
                    _scrub_url_secrets(str(exc) or repr(exc), url)))

    worker = threading.Thread(target=_fetch, daemon=True,
                              name="showproof-probe")
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        _shutdown_sockets(registry)
        worker.join(0.5)
        return None, f"HTTP probe timed out after {timeout:g}s"
    status, detail = holder["result"]
    # A redirect target echoing a credential into its path must not
    # carry it into screenshot evidence either.
    secrets = (_collect_header_secrets(headers)
               + _collect_url_secrets(url) + secret_sink)
    return status, _scrub_secret_values(detail, secrets)


_UI_SCREENSHOT_FIELDS = ("viewports", "require_text",
                         "no_console_errors",
                         "no_horizontal_overflow",
                         "no_clipped_elements", "no_overlap")


def _screenshot_ui_plan(check):
    """(viewport_specs, options, failures) for UI-probe fields.

    Runtime parity with claim validation for direct dicts: a
    malformed viewports/require_text shape FAILs by name instead
    of crashing or silently asserting nothing."""
    failures = []
    options = {"require_text": [],
               "no_console_errors": False,
               "no_horizontal_overflow": False,
               "no_clipped_elements": False,
               "no_overlap": False}
    require_text = check.get("require_text")
    if require_text is not None:
        if isinstance(require_text, list) and 1 <= len(require_text) <= 20 \
                and all(isinstance(t, str) and t.strip()
                        and len(t) <= 500 for t in require_text):
            options["require_text"] = list(require_text)
        else:
            failures.append(
                "screenshot require_text must be a list of 1-20 "
                "non-blank strings (max 500 chars each)")
    for field_name in options:
        if field_name == "require_text":
            continue
        if check.get(field_name) is True:
            options[field_name] = True
        elif check.get(field_name) is not None:
            failures.append(
                f"screenshot {field_name} must be true when "
                f"present (false asserts nothing; omit it)")
    specs = []
    viewports = check.get("viewports")
    if viewports is None:
        width = check.get("viewport_width", 1280)
        height = check.get("viewport_height", 800)
        if isinstance(width, int) and not isinstance(width, bool) \
                and isinstance(height, int) \
                and not isinstance(height, bool):
            specs = [{"name": "primary", "width": width,
                      "height": height}]
    elif isinstance(viewports, list) and 1 <= len(viewports) <= 4:
        names = set()
        for entry in viewports:
            if not isinstance(entry, dict) \
                    or set(entry) - {"name", "width", "height",
                                     "baseline"} \
                    or not {"name", "width", "height"} <= set(entry) \
                    or not isinstance(entry.get("name"), str) \
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",
                                        entry["name"]) \
                    or entry["name"] in names \
                    or any(isinstance(entry.get(axis), bool)
                           or not isinstance(entry.get(axis), int)
                           or not 1 <= entry[axis] <= 16_384
                           for axis in ("width", "height")) \
                    or entry["width"] * entry["height"] > 100_000_000 \
                    or (entry.get("baseline") is not None
                        and (not isinstance(entry["baseline"], str)
                             or not entry["baseline"].strip())):
                failures.append(
                    "screenshot viewports entries must be unique "
                    "{name, width, height, baseline?} with name "
                    "1-32 letters/digits/-/_ and dimensions "
                    "1-16384 (100 megapixels max)")
                specs = []
                break
            names.add(entry["name"])
            specs.append(dict(entry))
    else:
        failures.append(
            "screenshot viewports must be a list of 1-4 "
            "{name, width, height} objects")
    return specs, options, failures


def _check_screenshot(check, base_dir, bundle_dir,
                      no_commands: bool = False, claim_path=None):
    """Screenshot proof: existing file, or capture `url` headlessly.

    {type: screenshot, path, min_width, min_height, not_blank: true}
    {type: screenshot, url, path?, viewport_width, viewport_height}
    path+url captures to path; url alone captures into the bundle (or
    .showproof-evidence/ next to the claim). Blank fails by default.
    For http(s) urls the final HTTP status is probed and recorded; a
    non-2xx final status FAILS unless expect_status claims it (a
    screenshot of a styled 404 is not proof of the claimed page, and
    a final 3xx means the redirect was never followed to a page —
    loop or missing Location), and
    an unreachable url (probe network error) FAILS outright, with or
    without expect_status: Chromium's error page is not blank, so
    pixel checks alone would pass it. The shot is still captured and
    bundled as evidence either way. file:// urls are not probed, but
    the file must exist: Chromium's error page for a missing file is
    not blank, so pixel checks alone would pass it. expect_status
    with a file:// url is unverifiable and FAILS. URL userinfo is
    redacted from evidence/failures (the capture itself still gets
    the original URL so Chromium can authenticate).
    Optional baseline + max_mean_diff (default 2.0) /
    max_changed_fraction proves the shot still looks like a
    known-good image, same dimensions required; the baseline must
    be a different file from the shot/capture destination, and a
    capture whose pixel size is not the claimed viewport FAILS.
    Capture-only fields (viewport/wait_ms/timeout/chromium_path)
    without a url FAIL instead of being silently ignored (a
    390px-viewport claim passed on a desktop file), an animated
    file is not a screenshot, and wait_ms/timeout are recorded
    so a rushed capture is visible in the receipt.
    No OCR: contains_text is rejected at schema validation.
    UI-probe fields (viewports/require_text/no_console_errors/
    no_horizontal_overflow/no_clipped_elements/no_overlap) capture
    via CDP at each viewport and judge the rendered DOM: visible
    text is innerText, not OCR. Baseline diff applies to the
    primary viewport, plus any per-viewport baseline.
    """
    from .screenshot import (MAX_CAPTURE_BYTES, analyze_ui_probe,
                             capture_ui_url, capture_url)
    ui_mode = any(check.get(f) is not None
                  for f in _UI_SCREENSHOT_FIELDS)
    ui_specs, ui_options, ui_failures = _screenshot_ui_plan(check) \
        if ui_mode else ([], {}, [])
    ui_captures = []

    url = check.get("url")
    if no_commands and url:
        # Defense in depth for direct callers; _run_check blocks
        # this first with the same verdict.
        return {"source": "url", "url": _redact_url(url),
                "executed": False, "blocked": True,
                "blocked_by": "--no-commands"}, [
            "blocked by --no-commands: screenshot url capture was "
            "not run (safe mode): headless Chromium fetches "
            "subresources, follows its own redirects, and reads "
            "file:// urls in ways safe mode cannot confine to "
            "public addresses; use a screenshot of an existing "
            "file (path only), or remove --no-commands only for "
            "a claim you trust"]
    evidence = {"source": "url" if url else "file"}
    status_failures = []
    if not url:
        for field_name in ("viewport_width", "viewport_height",
                           "wait_ms", "timeout", "chromium_path",
                           *_UI_SCREENSHOT_FIELDS):
            if check.get(field_name) is not None:
                status_failures.append(
                    f"screenshot {field_name} needs a url to capture; "
                    f"on an existing file it asserts nothing and "
                    f"would be silently ignored (use width/height "
                    f"to pin a file screenshot's size)")
    for field_name in ("max_mean_diff", "max_changed_fraction"):
        if check.get(field_name) is not None \
                and not check.get("baseline") and not any(
                    isinstance(v, dict) and v.get("baseline")
                    for v in check.get("viewports") or []):
            status_failures.append(
                f"screenshot {field_name} needs a baseline image; "
                f"without one the bound is never checked")
    if url:
        evidence["url"] = _redact_url(url)
        if not isinstance(url, str) or not re.match(
                r"(?:https?://|file:)", url, re.IGNORECASE):
            # "http:evil" has a scheme but no authority: the probe
            # would skip it and Chromium would resolve it against
            # something else entirely.
            return evidence, [
                f"screenshot url must start with http://, https://, "
                f"or file:, got {_redact_url(url)!r}"]
        shown_url = _redact_url(url)
        capture_target = url
        if re.match(r"file:", url, re.IGNORECASE):
            if check.get("expect_status") is not None:
                status_failures.append(
                    "screenshot expect_status cannot be verified for "
                    "a file: url (no HTTP status to probe); drop "
                    "expect_status or use an http(s) url")
            parts = urllib.parse.urlparse(url)
            if parts.netloc.lower() not in ("", "localhost"):
                status_failures.append(
                    f"screenshot file url host {parts.netloc!r} is "
                    f"not local; use file:///path")
                evidence["file_exists"] = False
            else:
                local = urllib.parse.unquote(parts.path or "")
                if not os.path.isabs(local):
                    # file:page.html means the claim's page, not
                    # whatever the process cwd happens to hold.
                    local = os.path.normpath(
                        os.path.join(base_dir, local))
                evidence["file_exists"] = os.path.isfile(local)
                if not evidence["file_exists"]:
                    status_failures.append(
                        f"screenshot file url does not exist or is "
                        f"not a regular file: {local}; a browser "
                        f"error page screenshot is not proof of the "
                        f"claimed page")
                suffix = (("?" + parts.query) if parts.query else "") \
                    + (("#" + parts.fragment) if parts.fragment
                       else "")
                capture_target = ("file://"
                                  + urllib.request.pathname2url(local)
                                  + suffix)
        if re.match(r"https?://", url, re.IGNORECASE):
            # A runtime dict bypassing claim validation could carry
            # timeout: "abc"/nan/10**30: float() here errored the
            # whole check generically before capture_url could
            # reject it by name. Probe with the cap; the capture
            # below FAILs with the real timeout error.
            raw_timeout = check.get("timeout", 60)
            probe_timeout = min(float(raw_timeout), 15.0) \
                if isinstance(raw_timeout, (int, float)) \
                and not isinstance(raw_timeout, bool) \
                and math.isfinite(raw_timeout) \
                and 0 < raw_timeout <= 86_400 else 15.0
            http_status, final = _probe_http_status(
                url, probe_timeout, safe_network=no_commands)
            if http_status is None:
                # Unreachable: expect_status cannot be verified and
                # the capture will be Chromium's non-blank error
                # page, which pixel checks would pass. Fail closed;
                # the shot is still captured below as evidence.
                evidence["http_probe_error"] = final
                expect = check.get("expect_status")
                want = (f"; cannot verify expect_status {expect}"
                        if expect is not None else "")
                status_failures.append(
                    f"screenshot url {shown_url} unreachable: HTTP probe "
                    f"failed ({final}){want}; a browser error page "
                    f"screenshot is not proof of the claimed page")
            else:
                evidence["http_status"] = http_status
                evidence["final_url"] = final
                final_scheme = urllib.parse.urlparse(final) \
                    .scheme.lower()
                if final_scheme not in ("http", "https"):
                    # e.g. a redirect to file://: Chromium blocks it
                    # and screenshots an error page, whatever
                    # expect_status claims about the 302.
                    status_failures.append(
                        f"screenshot url redirected to non-http(s) "
                        f"URL {final}; a browser error page "
                        f"screenshot is not proof of the claimed page")
                elif url.lower().startswith("https://") \
                        and final_scheme == "http":
                    evidence["https_downgrade"] = True
                    status_failures.append(
                        f"screenshot https url redirected down to "
                        f"http ({final}); the capture is "
                        f"unauthenticated plaintext, not proof of "
                        f"the https site")
                expect = check.get("expect_status")
                if expect is not None and (
                        isinstance(expect, bool)
                        or not isinstance(expect, int)
                        or not 100 <= expect <= 599):
                    # Runner parity with the claim layer: 200.0
                    # compared equal to the probed 200 and PASSed
                    # a shape the claim layer rejects, while
                    # "2xx"/[200] read as a plain mismatch.
                    status_failures.append(
                        f"screenshot expect_status must be an "
                        f"integer 100-599, got "
                        f"{_short_repr(expect)}")
                elif expect is not None and http_status != expect:
                    status_failures.append(
                        f"screenshot url returned HTTP {http_status}, "
                        f"want expect_status {expect} "
                        f"(final url {final})")
                elif expect is None and not 200 <= http_status < 300:
                    why = ("a redirect that was never followed to a "
                           "page (loop or missing Location)"
                           if 300 <= http_status < 400 else
                           "an error page screenshot")
                    status_failures.append(
                        f"screenshot url returned HTTP {http_status} "
                        f"(final url {final}); {why} is not proof of "
                        f"the claimed page (set expect_status: "
                        f"{http_status} to claim it itself)")
        if check.get("path"):
            path = _resolve(check["path"], base_dir)
        elif bundle_dir:
            path = os.path.join(bundle_dir, "screenshot-capture.png")
        else:
            # Per-check name: parallel (or sequential) screenshot
            # checks without a bundle used to capture over the same
            # file, so one check's verdict/evidence was another
            # page's pixels.
            path = os.path.join(
                base_dir, ".showproof-evidence",
                f"screenshot-capture{_evidence_suffix()}.png")
        # Two live checks writing one capture path (same claim run
        # twice concurrently, or two url+path checks naming one
        # output) captured over each other; the second writer gets
        # a -r2 sibling so each verdict reads its own pixels.
        path = _claim_evidence_path(path)
        # A relative chromium_path with a directory part is
        # claim-relative like every other path field (included
        # suites already rebase it onto the suite dir). Passed raw
        # it resolved against the verifier's cwd instead: the
        # claim's own browser was "not an executable file" from
        # any other cwd, and a same-named binary in the cwd — an
        # untrusted checkout — was executed in its place. A bare
        # name stays a PATH lookup and ~/... stays expanduser.
        chromium_path = check.get("chromium_path")
        if isinstance(chromium_path, str) and chromium_path \
                and ("/" in chromium_path or "\\" in chromium_path) \
                and not chromium_path.startswith("~") \
                and not os.path.isabs(chromium_path):
            chromium_path = _resolve(chromium_path, base_dir)
        # Capturing over the baseline (or over the file:// page
        # being shot) destroys the known-good/source evidence and
        # then diffs the fresh capture against itself: mean diff 0,
        # a guaranteed PASS. Refuse before anything is overwritten.
        guard = None
        if check.get("baseline") and _same_file(
                path, _resolve(check["baseline"], base_dir)):
            guard = ("screenshot capture path is the baseline image "
                     f"itself ({path}); capturing would overwrite "
                     f"the known-good baseline and diff the shot "
                     f"against itself")
        if guard is None and claim_path and _same_file(
                path, claim_path):
            # path: claim.png (a claim file with a .png name) was
            # overwritten by its own capture and the check PASSed
            # over the destroyed claim.
            guard = ("screenshot capture path is the claim file "
                     f"itself ({path}); capturing would overwrite "
                     f"the claim being verified")
        if guard is None and isinstance(chromium_path, str) \
                and chromium_path \
                and _same_file(path, chromium_path):
            # capture_url unlinks the destination before launching
            # the browser: naming the browser itself deleted it,
            # then the capture FAILed over the wreckage.
            guard = ("screenshot capture path is the chromium_path "
                     f"executable itself ({path}); capturing would "
                     f"delete the browser before it runs")
        if guard is None and re.match(
                r"file:", capture_target, re.IGNORECASE):
            local = urllib.parse.unquote(
                urllib.parse.urlparse(capture_target).path or "")
            if local and _same_file(path, local):
                guard = ("screenshot capture path is the file:// "
                         f"page being captured ({path}); capturing "
                         f"would overwrite the source page")
        if guard is None and os.path.splitext(path)[1].lower() \
                != ".png":
            # Chromium writes PNG bytes whatever the destination is
            # named. The old guard only refused known *image*
            # extensions (shot.jpg), so capturing to claim.json,
            # receipt.json, index.html, or a script overwrote that
            # file with PNG bytes and PASSed. The destination must
            # be .png-named, full stop. Refuse before writing.
            guard = (f"screenshot capture path {path} is not a .png "
                     f"name; headless Chromium writes PNG, so the "
                     f"capture would be a misnamed file — capture "
                     f"to a .png path")
        # Additional viewport captures land beside the primary:
        # shot.png -> shot.mobile.png. Each gets the same guards.
        extra_specs = []
        if ui_mode and guard is None and not ui_failures:
            stem, _ext = os.path.splitext(path)
            for spec in ui_specs[1:]:
                extra_path = _claim_evidence_path(
                    f"{stem}.{spec['name']}.png")
                extra_specs.append({**spec, "path": extra_path})
                baselines = [check.get("baseline"),
                             spec.get("baseline")]
                if any(b and _same_file(
                        extra_path, _resolve(b, base_dir))
                       for b in baselines) \
                        or (claim_path and _same_file(
                            extra_path, claim_path)) \
                        or (isinstance(chromium_path, str)
                            and chromium_path and _same_file(
                                extra_path, chromium_path)):
                    guard = ("screenshot capture path for viewport "
                             f"{spec['name']!r} ({extra_path}) names "
                             f"the baseline, claim file, or browser "
                             f"itself; capturing would overwrite it")
                    break
        if guard:
            evidence["path"] = path
            evidence["exists"] = os.path.isfile(path)
            return evidence, status_failures + [guard]
        if ui_mode and ui_failures:
            evidence["path"] = path
            evidence["exists"] = os.path.isfile(path)
            return evidence, status_failures + ui_failures
        # Recorded even on failure: wait_ms: 1 (capture the loading
        # shell before content settles) must be visible in the
        # receipt, not just in the claim.
        evidence["wait_ms"] = check.get("wait_ms", 2000)
        evidence["timeout"] = check.get("timeout", 60)
        if ui_mode:
            primary = ui_specs[0]
            capture = capture_ui_url(
                capture_target,
                [{"name": primary["name"], "path": path,
                  "width": primary["width"],
                  "height": primary["height"]}] + [
                    {"name": s["name"], "path": s["path"],
                     "width": s["width"], "height": s["height"]}
                    for s in extra_specs],
                timeout=check.get("timeout", 60),
                wait_ms=check.get("wait_ms", 2000),
                chromium_path=chromium_path)
            ui_captures = capture.get("captures") or []
            if ui_captures:
                first = ui_captures[0]
                evidence["captured_path"] = first["path"]
                evidence["captured_sha256"] = \
                    first["captured_sha256"]
                evidence["viewport"] = first["viewport"]
            if capture.get("browser"):
                evidence["browser"] = capture["browser"]
        else:
            capture = capture_url(
                capture_target, path,
                width=check.get("viewport_width", 1280),
                height=check.get("viewport_height", 800),
                timeout=check.get("timeout", 60),
                wait_ms=check.get("wait_ms", 2000),
                chromium_path=chromium_path)
            evidence.update({k: v for k, v in capture.items()
                             if k != "ok"})
        if not capture["ok"]:
            evidence["path"] = path
            # Honest exists: a failed capture publishes nothing
            # (a previous file at the destination is untouched,
            # and the capture error says so); the receipt shows
            # what is actually at the path.
            evidence["exists"] = os.path.isfile(path)
            return evidence, status_failures + [capture["error"]]
        evidence["captured"] = True
    else:
        path = _resolve(check["path"], base_dir)

    # Reuse the image verdict (dimensions + blank detection), but copy
    # evidence once, under a screenshot- prefix.
    image_check = {k: check[k] for k in
                   ("width", "height", "min_width", "min_height",
                    "max_width", "max_height", "not_blank", "min_stdev",
                    "no_edge_clipping", "safe_margin_px",
                    "min_contrast_ratio", "min_color_diversity",
                    "max_blank_region_ratio",
                    "max_empty_band_ratio",
                    "max_empty_top_ratio",
                    "max_empty_bottom_ratio",
                    "max_empty_left_ratio",
                    "max_empty_right_ratio",
                    "max_interior_empty_region_ratio",
                    "no_label_collisions",
                    "no_subtitle_intrusion",
                    *AESTHETIC_FIELDS)
                   if k in check}
    # Screenshots always carry visual-QA evidence/warnings: a
    # clipped label is exactly the defect a not-blank screenshot
    # used to pass silently. Explicit bounds above turn it into
    # a failure; without them it stays a warning in evidence.
    image_check["_visual_qa"] = True
    image_check["path"] = path
    img_evidence, failures = _check_image(image_check, base_dir, None)
    evidence.update(img_evidence)
    failures = [f.replace("image", "screenshot", 1) for f in failures]
    if not url and not os.path.isfile(path):
        # A first web claim names evidence/landing.png nobody took
        # yet; say how the file comes to exist.
        failures = [
            f + ("; save a screenshot there first, or give this "
                 "check a url instead and showproof captures one "
                 "with headless Chromium"
                 if f.startswith("screenshot does not exist")
                 else "")
            for f in failures]
    if not url:
        # Path-only pixels have no capture provenance. Generator
        # metadata naming an image library/editor is positive
        # evidence this file was drawn/processed there, not
        # captured by a browser; say so in the receipt instead
        # of letting "screenshot" imply a browser render.
        evidence["capture_provenance"] = "unverified-file"
        generator = evidence.get("generator_metadata")
        if generator:
            evidence["provenance_warning"] = (
                "screenshot file metadata names generator "
                f"{generator['software']!r}; this is drawn or "
                "processed image output, not verified browser "
                "capture provenance (capture from url to bind "
                "it to the page)")
            qa = evidence.get("visual_qa")
            if isinstance(qa, dict):
                qa.setdefault("warnings", []).append(
                    evidence["provenance_warning"])
    else:
        evidence["capture_provenance"] = "browser-capture"
    captured_sha = evidence.get("captured_sha256")
    if captured_sha and evidence.get("sha256") != captured_sha:
        # The destination is claim-chosen and known to sibling
        # checks: bytes swapped in between capture publishing and
        # judging are not the page Chromium shot, however good
        # they look (baseline-matching pixels over a login-wall
        # capture composed a PASS). Capture pins its sha256; the
        # judged file must be those exact bytes.
        failures.append(
            f"screenshot changed between capture and judging "
            f"(captured sha256 {captured_sha} != judged "
            f"{evidence.get('sha256')}); the judged pixels are not "
            f"the capture — re-run without anything else writing "
            f"the capture path")
    # The 64MiB cap itself is enforced by _check_image above
    # (its failure reads "screenshot is ... over the 64MiB image
    # limit" after the rename); oversize here only suppresses
    # the bundle copy and the baseline diff, which would copy
    # and decode the ancillary payload the cap just refused.
    oversize = isinstance(evidence.get("bytes"), int) \
        and evidence["bytes"] > MAX_CAPTURE_BYTES
    if os.path.isfile(path) and not oversize:
        already_in_bundle = bool(bundle_dir) and os.path.abspath(
            os.path.dirname(path)) == os.path.abspath(bundle_dir)
        if already_in_bundle:
            evidence["bundle_copy"] = path
        else:
            copied = _copy_evidence(path, bundle_dir, "screenshot")
            if copied:
                evidence["bundle_copy"] = copied
        # report.py embeds evidence["screenshot"] in the HTML bundle.
        evidence["screenshot"] = evidence.get("bundle_copy", path)
    failures = status_failures + failures
    viewport = evidence.get("viewport")
    if url and isinstance(viewport, dict) \
            and evidence.get("width") and evidence.get("height") \
            and (evidence["width"], evidence["height"]) != (
                viewport.get("width"), viewport.get("height")):
        # The shot is not at the claimed viewport (browser ignored
        # the window size / scaled by devicePixelRatio): responsive
        # layout proof at another size is not the claimed proof.
        failures.append(
            f"screenshot is {evidence['width']}x"
            f"{evidence['height']}, not the claimed viewport "
            f"{viewport.get('width')}x{viewport.get('height')}")
    if evidence.get("animated"):
        # One content frame among blank/login frames passed on the
        # least-blank sampled frame; a screenshot is a still.
        failures.append(
            f"screenshot is an animated {evidence.get('format')} "
            f"({evidence.get('frames_sampled')} frames sampled); "
            f"a screenshot must be a still image — export the "
            f"frame you mean as PNG/JPEG")
    if check.get("baseline") and os.path.isfile(path) \
            and not oversize:
        failures += _screenshot_baseline_failures(
            check, base_dir, bundle_dir, path, evidence)
    if ui_mode and ui_captures:
        # Judge every viewport: pixels (not blank, exact size),
        # optional per-viewport baseline diff, and the DOM probe.
        viewport_evidence = []
        specs_by_name = {s["name"]: s for s in ui_specs}
        for index, shot in enumerate(ui_captures):
            spec = specs_by_name.get(shot["name"], {})
            entry = {"name": shot["name"],
                     "width": shot["viewport"]["width"],
                     "height": shot["viewport"]["height"],
                     "path": shot["path"],
                     "sha256": shot["captured_sha256"]}
            if index == 0:
                entry["luma_stdev"] = evidence.get("luma_stdev")
                entry["bundle_copy"] = evidence.get("bundle_copy")
            else:
                img_check = {"path": shot["path"],
                             "width": spec.get("width"),
                             "height": spec.get("height")}
                for field_name in ("not_blank", "min_stdev"):
                    if field_name in check:
                        img_check[field_name] = check[field_name]
                img_ev, img_fail = _check_image(
                    img_check, base_dir, None)
                entry["luma_stdev"] = img_ev.get("luma_stdev")
                entry["judged_width"] = img_ev.get("width")
                entry["judged_height"] = img_ev.get("height")
                for failure in img_fail:
                    failures.append(
                        f"viewport {shot['name']!r}: "
                        + failure.replace("image", "screenshot", 1))
                if img_ev.get("sha256") != shot["captured_sha256"]:
                    failures.append(
                        f"viewport {shot['name']!r} screenshot "
                        f"changed between capture and judging")
                if img_ev.get("animated"):
                    failures.append(
                        f"viewport {shot['name']!r} screenshot is "
                        f"animated; a screenshot must be a still")
                if os.path.isfile(shot["path"]):
                    copied = _copy_evidence(
                        shot["path"], bundle_dir, "screenshot")
                    if copied:
                        entry["bundle_copy"] = copied
                if spec.get("baseline") \
                        and os.path.isfile(shot["path"]):
                    baseline_check = dict(check)
                    baseline_check["baseline"] = spec["baseline"]
                    entry_evidence = {}
                    for failure in _screenshot_baseline_failures(
                            baseline_check, base_dir, bundle_dir,
                            shot["path"], entry_evidence):
                        failures.append(
                            f"viewport {shot['name']!r}: {failure}")
                    entry.update({
                        k: v for k, v in entry_evidence.items()
                        if k.startswith("baseline")})
            probe = shot.get("probe")
            if isinstance(probe, dict) \
                    and probe.get("console_errors"):
                probe = dict(probe)
                probe["console_errors"] = [
                    _scrub_url_secrets(str(e), url)
                    for e in probe["console_errors"]]
            summary, probe_failures = analyze_ui_probe(
                probe, shot["name"], ui_options)
            entry.update(summary)
            failures += probe_failures
            viewport_evidence.append(entry)
        evidence["viewports"] = viewport_evidence
    if captured_sha and os.path.isfile(path) \
            and (os.path.getsize(path) > MAX_CAPTURE_BYTES
                 or _sha256(path) != captured_sha):
        # The baseline diff re-reads the destination after the
        # image verdict: overwriting it with baseline-matching
        # pixels for the diff, then restoring the capture before
        # the end-of-run identity re-verify, composed a PASS no
        # single version earned. The file must still be the
        # capture when judging finishes.
        failures.append(
            "screenshot changed during judging (the baseline diff "
            "read different bytes than the capture pinned); "
            "re-run without anything else writing the capture path")
    return evidence, failures


def _screenshot_baseline_failures(check, base_dir, bundle_dir, path,
                                  evidence) -> list:
    """Baseline bounds: shot must still look like the known-good image.

    Catches the wrong-page class pixel checks cannot: login redirect,
    styled 404, empty shell. Same dimensions required (a resized
    match is not the same page); mean diff bounded by
    max_mean_diff (default 2.0, as in the diff check) and, when
    set, the visibly-changed pixel share by max_changed_fraction
    (a 60x60 login modal on an 800x600 shot is mean diff 1.9 —
    under the default — but changed_fraction 0.0075).
    """
    from .visual import diff_images

    baseline = _resolve(check["baseline"], base_dir)
    max_diff = check.get("max_mean_diff", 2.0)
    max_changed = check.get("max_changed_fraction")
    evidence["baseline"] = baseline
    evidence["baseline_max_mean_diff"] = max_diff
    if max_changed is not None:
        evidence["baseline_max_changed_fraction"] = max_changed
    if not os.path.isfile(baseline):
        return [f"baseline image does not exist: {baseline}"]
    if _same_file(baseline, path):
        return [f"screenshot baseline is the screenshot itself "
                f"({baseline}); a diff against itself proves "
                f"nothing"]
    # The receipt named the baseline path but never its bytes:
    # a reviewer could not tell which known-good image the diff
    # judged, and identity re-verify had to hash it after the
    # fact. Record sha256/bytes like the shot itself.
    evidence["baseline_bytes"] = os.path.getsize(baseline)
    from .screenshot import MAX_CAPTURE_BYTES
    if evidence["baseline_bytes"] > MAX_CAPTURE_BYTES:
        # Same 64MiB proof cap as the shot: a baseline padded
        # with a 65MiB tEXt chunk PASSed the diff while carrying
        # ancillary payload no verdict judged. Checked before
        # hashing: hashing gigabytes to refuse them is its own
        # denial of service.
        return [f"screenshot baseline is "
                f"{evidence['baseline_bytes']} bytes, over the "
                f"{MAX_CAPTURE_BYTES // (1024 * 1024)}MiB "
                f"screenshot limit; strip ancillary chunks "
                f"(tEXt/iTXt) or shrink the baseline"]
    evidence["baseline_sha256"] = _sha256(baseline)
    dims = _image_dimensions(baseline)
    if dims:
        mismatch = _format_extension_mismatch(baseline, dims[2])
        if mismatch:
            return [f"baseline {mismatch}"]
        from .visual import trailing_data_bytes
        trailing = trailing_data_bytes(baseline, dims[2])
        if trailing:
            return [f"baseline image has {trailing} bytes of "
                    f"trailing data after the {dims[2]} logical "
                    f"end (appended script/archive/second image); "
                    f"a baseline must be one clean still"]
        from .visual import leading_data_bytes
        leading = leading_data_bytes(baseline, dims[2])
        if leading:
            return [f"baseline image has {leading} bytes of "
                    f"leading data before the {dims[2]} signature "
                    f"(prepended script/archive); a baseline must "
                    f"be one clean still"]
        if dims[2] == "svg" and _svg_active_content(baseline):
            return ["baseline svg carries script, event handlers, "
                    "or external references; a baseline must be "
                    "self-contained evidence"]
        structure = _image_structure_failure(baseline, dims[2])
        if structure:
            return [f"baseline {structure}"]
    out_diff = None
    if bundle_dir:
        os.makedirs(bundle_dir, exist_ok=True)
        # Distinct baseline/shot pairs keep distinct evidence
        # (sequential checks used to overwrite one shared name).
        pair = hashlib.sha256(
            (os.path.abspath(baseline) + "\0"
             + os.path.abspath(path)).encode()).hexdigest()[:8]
        out_diff = os.path.join(
            bundle_dir, f"screenshot-baseline-diff-{pair}.png")
        while _same_file(out_diff, baseline) \
                or _same_file(out_diff, path):
            # The diff image must not overwrite the baseline or the
            # screenshot evidence it is derived from.
            stem, ext = os.path.splitext(out_diff)
            out_diff = stem + "-evidence" + ext
        out_diff = _claim_evidence_path(out_diff)
        if os.path.islink(out_diff):
            # A planted symlink at the (predictable) diff name was
            # followed by the diff writer onto its target; replace
            # the link itself, like _copy_evidence does.
            os.unlink(out_diff)
    # Diff private copies verified byte-identical to the judged
    # shot/baseline, not the mutable paths themselves: the capture
    # destination is claim-chosen and known to sibling checks, so
    # overwriting it with baseline-matching pixels for the diff
    # and restoring the capture afterwards composed a PASS no
    # single version earned (image hash from the capture, mean
    # diff from the swap, identity re-verify seeing the restored
    # bytes). A copy whose hash differs from the judged sha256
    # FAILs instead of diffing whatever it caught.
    import shutil
    import tempfile
    pinned = []
    try:
        for source, want_sha in (
                (baseline, evidence["baseline_sha256"]),
                (path, evidence.get("sha256"))):
            fd, pinned_path = tempfile.mkstemp(
                prefix=".showproof-baseline-",
                suffix=os.path.splitext(source)[1],
                dir=bundle_dir or os.path.dirname(
                    os.path.abspath(path)))
            pinned.append(pinned_path)
            with os.fdopen(fd, "wb") as out, \
                    open(source, "rb") as fh:
                shutil.copyfileobj(fh, out)
            if want_sha and _sha256(pinned_path) != want_sha:
                return ["screenshot or baseline changed during "
                        "judging (the bytes available for the "
                        "baseline diff are not the judged bytes); "
                        "re-run against stable evidence"]
        result = diff_images(pinned[0], pinned[1],
                             out_diff=out_diff,
                             max_mean_diff=max_diff)
    finally:
        for pinned_path in pinned:
            try:
                os.unlink(pinned_path)
            except OSError:
                pass
    if "mean_diff" not in result:
        return [result.get("error", "baseline diff failed")]
    evidence["baseline_mean_diff"] = result["mean_diff"]
    evidence["baseline_max_diff"] = result.get("max_diff")
    evidence["baseline_same_dimensions"] = result.get("same_dimensions")
    evidence["baseline_changed_fraction"] = result.get(
        "changed_fraction")
    # The comparison runs at a sampled size (max 320px), not full
    # pixels: record it, or changed_fraction reads as a full-frame
    # pixel share it never measured (the diff check records this).
    evidence["baseline_sampled_dimensions"] = result.get(
        "sampled_dimensions")
    evidence["baseline_color_profile_differs"] = bool(
        result.get("color_profile_differs"))
    evidence["baseline_pixel_aspect_differs"] = bool(
        result.get("pixel_aspect_differs"))
    # Recorded, not failed: a capture has no embedded preview,
    # so a camera-JPEG baseline would always differ here; the
    # baseline claim is about the main image. The diff check,
    # whose claim is that two files look the same, FAILs it.
    evidence["baseline_embedded_thumbnail_differs"] = bool(
        result.get("embedded_thumbnail_differs"))
    evidence["baseline_blank"] = bool(result.get("blank_a"))
    if result.get("diff_image"):
        evidence["baseline_diff_image"] = result["diff_image"]
        # The writer hashes the bytes it published atomically;
        # re-hashing the predictable path would pin whatever a
        # sibling swapped in after the write.
        if result.get("diff_image_sha256"):
            evidence["baseline_diff_image_sha256"] = result[
                "diff_image_sha256"]
    failures = []
    if result.get("animated_a"):
        failures.append(
            f"screenshot baseline is animated ({baseline}); a "
            f"baseline must be one known-good still")
    if result.get("blank_a"):
        # A blank baseline matching a blank shot (not_blank off)
        # proved nothing; the diff check already rejects a
        # blank/blank match outright.
        failures.append(
            f"screenshot baseline is blank/near-blank "
            f"({baseline}); a baseline must be one known-good "
            f"still with content")
    if result.get("color_profile_differs"):
        # Same decoded pixels, different gamma/ICC: colour-managed
        # viewers render baseline and shot differently, so mean
        # diff 0 is not proof they look the same. The diff check
        # already FAILs this pair; the baseline gate passed it.
        failures.append(
            "screenshot baseline colour profile/gamma metadata "
            "differs from the shot (PNG gAMA/cHRM/iCCP/sRGB/cICP, "
            "JPEG/WebP/TIFF/BMP ICC, or AVIF/HEIF colr); the "
            "decoder ignores it but colour-managed "
            "viewers do not, so the pixel diff does not prove the "
            "shot looks like the baseline")
    if result.get("pixel_aspect_differs"):
        # Same pixels, non-square pixel aspect on one side: the
        # shot displays stretched relative to the baseline.
        failures.append(
            "screenshot baseline pixel aspect differs from the "
            "shot (PNG pHYs, JFIF density, GIF aspect, TIFF "
            "resolution, BMP ppm, or AVIF pasp); the decoder "
            "ignores it but honouring viewers stretch one side, "
            "so the pixel diff does not prove the shot looks "
            "like the baseline")
    max_diff_valid = not isinstance(max_diff, bool) \
        and isinstance(max_diff, (int, float)) \
        and math.isfinite(max_diff) and 0 <= max_diff < 255
    if not max_diff_valid:
        # Claim validation rejects these, but a direct/MCP dict
        # bypassing it passed any page: mean_diff > nan is False,
        # and 255 bounds nothing (max_changed_fraction already
        # re-validates at runtime for the same reason).
        failures.append(
            f"screenshot baseline max_mean_diff {max_diff!r} must "
            f"be a number in [0, 255); 255 (or nan) passes any page")
    if not result.get("same_dimensions"):
        failures.append(
            f"screenshot dimensions {result.get('dimensions_b')} != "
            f"baseline {result.get('dimensions_a')}; baseline "
            f"comparison needs the same viewport")
    if max_diff_valid and result["mean_diff"] > max_diff:
        failures.append(
            f"screenshot differs from baseline: mean diff "
            f"{result['mean_diff']} > max_mean_diff {max_diff} "
            f"(wrong page, login wall, or a real visual change)")
    if max_changed is not None:
        if isinstance(max_changed, bool) \
                or not isinstance(max_changed, (int, float)) \
                or not 0 <= max_changed < 1:
            failures.append(
                f"screenshot baseline max_changed_fraction "
                f"{max_changed!r} must be a number in [0, 1); 1 "
                f"bounds nothing")
        elif result.get("changed_fraction", 0.0) > max_changed:
            failures.append(
                f"screenshot differs from baseline: changed "
                f"fraction {result['changed_fraction']} > "
                f"max_changed_fraction {max_changed} (a small "
                f"region — modal, banner, error toast — changed "
                f"completely, which the mean diff cannot see)")
    return failures
