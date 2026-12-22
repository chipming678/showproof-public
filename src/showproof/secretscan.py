"""Silent secret/PII scan of the claim and its evidence files.

Runs inside every ``run_checks`` -- no new command, flag, or check
type for the author to remember. Receipts already mask secrets
when they *render*; this scan judges the files themselves, because
the claim file and the evidence it points at are what actually get
shared, committed, and bundled. A credential sitting in either one
FAILs the run; personal data (a real email, a validated card/SSN/
IBAN, a phone number) WARNs without failing, since honest evidence
often carries contact details on purpose.

Calibration is the whole design. Masking can over-mask safely; a
FAIL cannot, so labelled values are judged plausible-or-not before
they count: env lookups (``api_key = os.environ["API_KEY"]``),
``${API_KEY}`` references, placeholders, ``password: required``
prose, example-domain emails, hashes, and reserved 555 numbers
are honest fixtures and stay silent. Known token shapes, private
key blocks, credential URLs, and plausible labelled assignments
fail. As a backstop, the same folded/respelled detection that
masks receipts (strength.secret_shaped_in) runs per line after
honest references and PII are scrubbed out, so a split or
respelled token cannot walk past the literal patterns -- per
line, because the folded view joins across lines and an honest
claim's sha256 pin plus a later "key" field composed into a
shape no single line contains.

Findings name only the file, category, count, and line numbers --
never the value, a prefix of it, or a hash of it. Scanning is
deterministic: files are deduplicated and sorted, findings are
sorted, and size caps are fixed (head+tail of an oversized text
file; binary evidence is skipped by content sniff, not by name).
"""
from __future__ import annotations

import json
import os
import re
import stat

# Per-file scan cap: head+tail halves of an oversized text file.
_MAX_SCAN_BYTES = 2 * 1024 * 1024
# Whole-run cap across claim + evidence, in deterministic order.
_MAX_TOTAL_BYTES = 32 * 1024 * 1024
_MAX_MATCHES = 20          # counted per category per file
_MAX_LINES = 5             # line numbers kept per finding

_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_AUTH_RE = re.compile(
    r"(?i)\bauthorization\s*[:=]\s*[\"']?(bearer|basic|token)\s+"
    r"([A-Za-z0-9._~+/=-]{8,})")
_BEARER_RE = re.compile(
    r"\bBearer\s+([A-Za-z0-9._~+/=-]{16,})")
# Bare scheme word + value ("Basic <v>", "Token <v>"), for
# scrubbing prose out of the backstop text below.
_SCHEME_RE = re.compile(
    r"(?i)\b(basic|token|apikey|api-key)(\s+)"
    r"([A-Za-z0-9._~+/=-]{4,})")
_DSN_RE = re.compile(
    r"\b[a-z][a-z0-9+.-]*://([^\s/:@\"']+):([^\s/@\"']+)@"
    r"([^\s/:@\"']+)")
_LABEL_RE = re.compile(
    r"(?i)[\"']?(?P<label>(?:[A-Za-z][A-Za-z0-9_.\-]{0,63}?)?"
    r"(?:api[_-]?key|access[_-]?key|account[_-]?key|"
    r"private[_-]?key|signing[_-]?key|encryption[_-]?key|"
    r"client[_-]?secret|secret|password|passwd|passphrase|"
    r"passcode|token|credential|session[_-]?id|cookie))"
    r"[\"']?\s*[:=]\s*"
    r"(?P<value>\"[^\"\n]{4,}\"|'[^'\n]{4,}'|[^\s,;}\]]{4,})")
# Same label shape with any value length, for scrubbing honest
# assignments ("api_key=x", "password: required") out of the
# backstop text; the {4,} floor above is for recording findings.
_LABEL_ANY_RE = re.compile(
    _LABEL_RE.pattern.replace("{4,}", "{1,}"), re.IGNORECASE)
# A credential label alone at end of line, value on the next:
# the one cross-line shape the per-line backstop cannot see.
_LABEL_LINE_RE = re.compile(
    r"(?i)^\s*[\"']?(?:[A-Za-z][A-Za-z0-9_.\-]*?)?"
    r"(?:api[_-]?key|access[_-]?key|secret|password|passwd|"
    r"passphrase|token|credential|client[_-]?secret)"
    r"[\"']?\s*[:=]?\s*$")
# A label naming where the secret lives, not the secret:
# password_file / api_key_env / token_url assignments are honest
# references, scrubbed before the backstop scan. The same holds
# for descriptive metadata about a credential -- password_hint,
# password_policy, token_count, session_id_format, cookie_name,
# token_radius (a design token): the credential word is not the
# final segment, and the suffix names a property, not the value.
# Deliberately absent: _value / _key (password_value, secret_key
# ARE the credential) and _hash / _digest (a stored hash is
# still sensitive material).
_SUFFIX_LABEL_RE = re.compile(
    r"(?i)\b(?:[A-Za-z][A-Za-z0-9_.\-]*?)?"
    r"(?:secret|password|passwd|token|credential|cookie|session"
    r"|api[_-]?key)"
    r"(?:[_.\-](?:file|path|env|name|var|url|id|ref|source|hint"
    r"|policy|format|count|length|type|radius|color|colour|size"
    r"|expiry|ttl|required|enabled|status|changed|updated"
    r"|created|at|on))+"
    r"[\"']?\s*[:=]\s*"
    r"(?P<value>\"[^\"\n]*\"|'[^'\n]*'|[^\s,;}\]]+)")
_PHONE_LABEL_RE = re.compile(
    r"(?i)\b(?:phone|tel|telephone|mobile|cell|whatsapp)\b"
    r"\s*[:=]?\s*(\+?\d[\d .()\-]{6,}\d)")
_PHONE_INTL_RE = re.compile(
    r"\+\d{1,3}[ .-]\(?\d{2,4}\)?(?:[ .-]\d{2,4}){2,}")

# Values that are references, placeholders, or prose -- the honest
# fixtures a masking scan may over-mask but a FAIL must not touch.
_PLACEHOLDER_MARKERS = (
    "replace_me", "replace-me", "example", "placeholder",
    "changeme", "change-me", "redacted", "masked", "your_",
    "your-", "xxxx", "****", "todo", "insert_", "insert-",
    "<", "${", "{{", "%(", "env:", "vault:", "secret://",
    "…", "...",
)
_REFERENCE_MARKERS = (
    "environ", "getenv", "process.env", "os.", "sys.",
    "config", "settings", "keyring", "secretmanager",
    "secret_manager", "get_secret", "read_secret",
    "load_secret", "from_env", "import", ".env",
)
_NON_VALUES = frozenset({
    "none", "null", "undefined", "true", "false", "required",
    "optional", "enabled", "disabled", "missing", "present",
    "absent", "hidden", "visible", "unknown", "stored",
    "password", "secret", "token",
})
_EXAMPLE_DOMAINS = ("example.com", "example.org", "example.net",
                    "example.edu")
_EXAMPLE_SUFFIXES = (".example", ".test", ".invalid",
                     ".localhost")
# Published documentation credentials (the Stripe docs test key
# and the jwt.io example token), by sha256 so the literals do
# not sit in this repo tripping other scanners. Exact values
# only: any other sk_test_/JWT still fails.
_EXAMPLE_CREDENTIAL_HASHES = frozenset({
    "2cafc0970149a84f3b9e62eaf169f36f59907a3b3e31f7b82e68c69cd27f7326",
    "7f75367e7881255134e1375e723d1dea8ad5f6a4fdb79d938df1f1754a830606",
})
# Canonical published example PII, same calibration as the
# example domains and reserved 555 numbers above: the universal
# test PANs, the SSA/Wikipedia example SSN and IBANs are not
# anybody's personal data. Any other validated value warns.
_EXAMPLE_CARDS = frozenset({
    "4242424242424242", "4111111111111111", "378282246310005",
    "371449635398431", "6011111111111117", "3530111333300000",
    "5555555555554444", "2223003122003222", "4000056655665556",
    "5200828282828210",
})
_EXAMPLE_SSNS = frozenset({"123456789", "078051120", "219099999"})
_EXAMPLE_IBANS = frozenset({
    "DE89370400440532013000", "GB29NWBK60161331926819"})
# Cookie names that carry a preference, not a session.
_BENIGN_COOKIES = frozenset({
    "theme", "lang", "locale", "tz", "timezone", "consent",
    "region", "currency", "dark_mode", "color_scheme",
    "font_size", "sidebar", "layout"})


def _example_credential(value: str) -> bool:
    import hashlib
    return hashlib.sha256(value.encode()).hexdigest() \
        in _EXAMPLE_CREDENTIAL_HASHES


def _plausible_secret(value: str, label: str = "") -> bool:
    """A labelled value that looks like the credential itself,
    not a reference to where it lives or a placeholder for it."""
    v = value.strip().strip("\"'").rstrip(".,;)")
    low = v.lower()
    if _example_credential(v):
        return False  # published docs fixture, exact value only
    label_low = label.lower()
    # A design token, not an auth token: design_token =
    # "glow-gradient-500", token: "color/glow/primary". Short
    # word segments only -- a long digit/hex segment is a value.
    if re.fullmatch(r"(?:color|colour|spacing|font|radius|glow"
                    r"|shadow|size|theme)/[a-z0-9][a-z0-9/\-]*", low) \
            or (re.search(r"(?:design|ui|color|colour|theme)"
                          r"[_.\-]token\Z", label_low)
                and re.fullmatch(
                    r"[a-z][a-z0-9]*(?:[-/][a-z0-9]{1,12})+", low)
                and not any(seg.isdigit() and len(seg) > 4
                            for seg in re.split(r"[-/]", low))):
        return False
    # A preference cookie, not a session cookie:
    # Set-Cookie: theme=dark. Session/auth names stay judged.
    if label_low.endswith("cookie"):
        pair = re.fullmatch(r"([A-Za-z][\w\-]*)=([\w\-]{1,32})", v)
        if pair and pair.group(1).lower() in _BENIGN_COOKIES:
            return False
    min_len = 6 if "pass" in label_low else 8
    if len(v) < min_len or low in _NON_VALUES:
        return False
    if v.isdigit() and len(v) < 10:
        return False  # example cell / PIN-shaped, not a credential
    if any(marker in low for marker in _PLACEHOLDER_MARKERS):
        return False
    if any(marker in low for marker in _REFERENCE_MARKERS):
        return False
    if "(" in v or "[" in v or v[0] in "$%*{<":
        return False  # call / index / template reference
    if re.fullmatch(r"[A-Z][A-Z0-9_]+", v):
        return False  # env-var name, not its value
    if v.startswith(("/", "./", "../", "~/")):
        return False  # a path to the secret, not the secret
    if len(set(v)) <= 2:
        return False  # xxxxxxxx, 00000000, abababab
    # Entropy floor: a short all-lowercase word is prose
    # ("password: required" and friends); a real passphrase
    # that long is indistinguishable from prose either way, so
    # length alone only counts well past word length.
    if not (any(c.isdigit() for c in v)
            or (any(c.isupper() for c in v)
                and any(c.islower() for c in v))
            or any(not c.isalnum() for c in v)
            or len(v) >= 24):
        return False
    return True


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


class _Findings:
    """Aggregates (severity, category) -> count + first lines."""

    def __init__(self, source: str):
        self.source = source
        self.by_key: dict = {}

    def add(self, severity: str, category: str, text: str,
            pos: int | None = None, count: int = 1):
        entry = self.by_key.setdefault(
            (severity, category),
            {"source": self.source, "severity": severity,
             "category": category, "count": 0, "lines": []})
        entry["count"] = min(entry["count"] + count, _MAX_MATCHES)
        if pos is not None and len(entry["lines"]) < _MAX_LINES:
            line = _line_of(text, pos)
            if line not in entry["lines"]:
                entry["lines"].append(line)

    def list(self) -> list:
        out = [self.by_key[key] for key in sorted(self.by_key)]
        for entry in out:
            entry["lines"].sort()
        return out

    def has_secret(self) -> bool:
        return any(sev == "fail" for sev, _ in self.by_key)


def _example_domain(domain: str) -> bool:
    domain = domain.lower().strip(".")
    return domain in _EXAMPLE_DOMAINS or domain == "localhost" \
        or domain.endswith(_EXAMPLE_SUFFIXES)


def _scan_pii(text: str, findings: _Findings) -> str:
    """Record validated PII (warn) and return the text with those
    spans neutralised, so the secret backstop does not re-judge
    an SSN as a labelled credential ("ssn 123-45-6789")."""
    from .strength import _PiiScanner, _pii_replacement

    scanner = _PiiScanner(text)
    out, pos = [], 0
    while True:
        match = scanner.search(pos)
        if match is None:
            break
        group = match.groupdict()
        category = next((k for k, v in group.items() if v), None)
        validated = _pii_replacement(match) is not None
        if validated and category == "email" and re.search(
                r"://[^\s/@]+:$",
                text[max(0, match.start() - 128):match.start()]):
            # The "email" is a DSN password (scheme://user:pw@host):
            # the credential-URL scan judges it, not PII.
            validated = False
        if validated and category in ("card", "ssn", "iban"):
            digits = re.sub(r"[^0-9A-Za-z]", "", match.group(0))
            examples = {"card": _EXAMPLE_CARDS,
                        "ssn": _EXAMPLE_SSNS,
                        "iban": _EXAMPLE_IBANS}[category]
            if digits.upper() in examples:
                validated = False  # published example value
        if validated and category in ("email", "obfemail"):
            raw = match.group(0)
            if category == "email":
                local, _at, domain = raw.rpartition("@")
            else:
                local = re.split(
                    r"(?i)\s*(?:\[at\]|\(at\)|\bat\b)\s*", raw)[0]
                domain = re.split(
                    r"(?i)\s*(?:\[at\]|\(at\)|\bat\b)\s*", raw)[-1]
                domain = re.sub(
                    r"(?i)\s*(?:\[dot\]|\(dot\)|\bdot\b)\s*",
                    ".", domain).replace(" ", "")
            # A no-reply sender is not a person's address:
            # noreply@..., bot@users.noreply.github.com.
            local_norm = re.sub(r"[^a-z]", "", local.lower())
            validated = not _example_domain(domain) \
                and local_norm not in (
                    "noreply", "donotreply", "no-reply") \
                and "noreply" not in domain.lower().split(".")
        out.append(text[pos:match.start()])
        if validated:
            findings.add("warn", category, text, match.start())
            out.append(" x ")
        else:
            # Example-domain / unvalidated shapes stay in the
            # text for the backstop, which exempts them itself;
            # neutralising an example email inside a DSN would
            # hide the credential beside it.
            out.append(match.group(0))
        pos = match.end()
    out.append(text[pos:])
    return "".join(out)


def _scan_phone(text: str, findings: _Findings) -> None:
    seen_spans = []
    for pattern in (_PHONE_LABEL_RE, _PHONE_INTL_RE):
        for match in pattern.finditer(text):
            raw = match.group(1) if match.groups() else match.group(0)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
                continue  # an ISO date after a tel: label
            digits = re.sub(r"\D", "", raw)
            if not 7 <= len(digits) <= 15:
                continue
            if "55501" in digits:
                continue  # reserved fictional range 555-0100..0199
            span = match.span(1) if match.groups() else match.span()
            if any(span[0] < end and start < span[1]
                   for start, end in seen_spans):
                continue
            seen_spans.append(span)
            findings.add("warn", "phone", text, span[0])
            if len(seen_spans) >= _MAX_MATCHES:
                return


def scan_text(text: str, source: str) -> list:
    """Findings for one text. Values are never recorded."""
    if not text:
        return []
    from .strength import secret_shaped_in, secret_shaped_values

    findings = _Findings(source)
    scrubbed = _scan_pii(text, findings)
    _scan_phone(text, findings)

    for match in _PRIVATE_KEY_RE.finditer(text):
        findings.add("fail", "private-key", text, match.start())

    # Known token shapes (ghp_, sk-live, AKIA, JWT, ...). The
    # values come back only to be counted and line-located.
    example_values = []
    for value in secret_shaped_values(text)[:_MAX_MATCHES]:
        if _example_credential(value):
            example_values.append(value)
            continue  # published docs fixture, exact value only
        pos = text.find(value)
        findings.add("fail", "known-token", text,
                     pos if pos >= 0 else None)

    auth_spans = []
    for match in _AUTH_RE.finditer(text):
        auth_spans.append(match.span())
        if _plausible_secret(match.group(2), "token"):
            findings.add("fail", "authorization", text,
                         match.start())
    for match in _BEARER_RE.finditer(text):
        if any(match.start() < end and start < match.end()
               for start, end in auth_spans):
            continue  # already judged as an Authorization header
        if _plausible_secret(match.group(1), "token"):
            findings.add("fail", "authorization", text,
                         match.start())

    # Credential URLs. A local/example host is a dev fixture:
    # warn, do not fail the proof for postgres://u:p@localhost.
    def dsn_severity(match):
        _user, password, host = match.groups()
        if not _plausible_secret(password, "password"):
            return None
        if host.lower() in ("localhost", "127.0.0.1", "::1") \
                or _example_domain(host):
            return "warn"
        return "fail"

    for match in _DSN_RE.finditer(text):
        severity = dsn_severity(match)
        if severity:
            findings.add(
                severity,
                "credential-url-local" if severity == "warn"
                else "credential-url", text, match.start())

    # Labelled assignments with a plausible credential value.
    for match in _LABEL_RE.finditer(text):
        if _plausible_secret(match.group("value"),
                             match.group("label")):
            findings.add("fail", "labelled-credential",
                         text, match.start())

    # Backstop text: honest references scrubbed out so an env
    # lookup, a placeholder, a local dev DSN, or a password_file
    # path cannot fail the folded/respelled scan below.
    def scrub_value(match, group="value"):
        return match.group(0)[:match.start(group)
                               - match.start()] + "x"

    backstop = _DSN_RE.sub(
        lambda m: m.group(0) if dsn_severity(m) == "fail"
        else re.sub(r"://[^\s/@]+@", "://", m.group(0)),
        scrubbed)
    # Whole assignment out, not label=x: the folded view joins
    # "api_key=x are masked" into a plausible-looking value.
    backstop = _LABEL_ANY_RE.sub(
        lambda m: m.group(0) if _plausible_secret(
            m.group("value"), m.group("label"))
        else "x", backstop)
    backstop = _SUFFIX_LABEL_RE.sub("x", backstop)
    for value in example_values:
        backstop = backstop.replace(value, "x")
    # A subscript names a field, it does not hold its value:
    # key=lambda e: e["password_changed_at"] (recount/sort
    # code) composed into a credential shape. The assigned
    # value beside it stays scanned.
    backstop = re.sub(
        r"\[\s*[\"'][A-Za-z0-9_.\- ]+[\"']\s*\]", "[x]", backstop)
    # A CSS custom property holding a colour / dimension /
    # gradient is a design token, whatever it is named:
    # --secret-sauce:#b45309, --token-radius:12px. A credential
    # value in the same slot is not CSS-shaped and stays.
    backstop = re.sub(
        r"--[A-Za-z][\w\-]*\s*:\s*(?:#[0-9a-fA-F]{3,8}\b"
        r"|[\d.]+(?:px|rem|em|%|vh|vw|vmin|vmax|s|ms|deg)?\b"
        r"|(?:linear|radial|conic)-gradient\([^)\n]*\)"
        r"|var\([^)\n]*\))", "x", backstop)
    # Code, not a credential: a sort-key kwarg
    # (``max(items, key=lambda x: x[1])``,
    # ``sorted(xs, key=canon_keys.__getitem__)``) reads to the
    # folded scan as a ``key=`` assignment with a plausible
    # value. Scrub unquoted lambda / dotted-path / call values
    # in call position; a quoted body stays scanned, and a
    # bare ``?key=<value>`` fragment is untouched.
    backstop = re.sub(
        r"\bkey\s*=\s*(?:lambda\b[^,\n)\"']*"
        r"|[A-Za-z_]\w*(?:\.\w+)+(?=[),])"
        r"|[A-Za-z_]\w*\([^)\n]*\))",
        "x", backstop)
    backstop = _AUTH_RE.sub(
        lambda m: m.group(0) if _plausible_secret(
            m.group(2), "token") else scrub_value(m, 2),
        backstop)
    backstop = _BEARER_RE.sub(
        lambda m: m.group(0) if _plausible_secret(
            m.group(1), "token") else scrub_value(m, 1),
        backstop)
    # Scheme word + prose ("basic YYYYMMDD", "basic
    # times/offsets", "basic authentication", "token
    # authentication"): masking over-masks any word after a
    # scheme name, but a FAIL needs a plausible credential,
    # as with Bearer above. A Basic value is base64, so a
    # value carrying . _ ~ - or a lowercase word/word path
    # is prose, not a Basic credential; a plausible base64
    # or digit-bearing Token value stays and fails.
    def scheme_prose(match):
        scheme, value = match.group(1).lower(), match.group(3)
        # A short token-like fragment with a continuation is
        # a split credential ("Basic dXNl cjp wYXNz"), not
        # prose: leave it for the folded backstop scan.
        if len(value) < 8 and (
                any(ch.isdigit() for ch in value)
                or (any(ch.isupper() for ch in value)
                    and any(ch.islower() for ch in value))) \
                and re.match(r"\s+\S", match.string[match.end():]):
            return match.group(0)
        if scheme == "basic" and (
                any(ch in value for ch in "._~-")
                or re.fullmatch(r"[a-z]+(?:/[a-z]+)+", value)):
            return match.group(1) + match.group(2) + "x"
        if _plausible_secret(value, "token"):
            return match.group(0)
        return match.group(1) + match.group(2) + "x"

    backstop = _SCHEME_RE.sub(scheme_prose, backstop)
    # Angle/template/ellipsis placeholders ("Bearer <your-token>",
    # "${API_KEY}", "api_key=...", "token $GITHUB_TOKEN") name a
    # slot, not a credential.
    backstop = re.sub(r"<[^>\n]{1,64}>|\$\{[^}\n]{1,64}\}"
                      r"|\{\{[^}\n]{1,64}\}\}|\$[A-Z][A-Z0-9_]+"
                      r"|\.\.\.|…", "x", backstop)
    backstop = re.sub(r"(?i)\b(?:bearer|basic|token)\s+x\b",
                      "x", backstop)
    # A scheme list naming the shapes ("Bearer/Basic/Token
    # tokens") is documentation, not a header.
    backstop = re.sub(
        r"(?i)\b(?:bearer|basic|token|apikey)"
        r"(?:\s*/\s*(?:bearer|basic|token|apikey))+\b",
        "x", backstop)
    backstop = _LABEL_ANY_RE.sub(
        lambda m: m.group(0) if _plausible_secret(
            m.group("value"), m.group("label"))
        else "x", backstop)

    # Backstop: split/respelled/adjacent credential shapes the
    # literal patterns miss, judged by the receipt-masking scan.
    # Per line, not whole-file: the folded view joins across
    # lines, and an honest claim's sha256 pin followed pages
    # later by a "key" field composed into a credential shape
    # no single line contains. Only when nothing else failed in
    # this file, so one secret is not counted twice.
    if not findings.has_secret():
        from .strength import _SECRET_SHAPED_CORES
        # Logical lines: a JSON-escaped embedded script is one
        # physical line carrying hundreds of ``\n`` escapes;
        # folding across those composed credential shapes no
        # logical line contains (a scaffold recount script).
        # Split on both, tracking original offsets so finding
        # line numbers stay physical.
        segments = re.split(r"(\n|\\n)", backstop)
        lines = segments[0::2]
        offsets = []
        pos = 0
        for index, line in enumerate(lines):
            offsets.append(pos)
            pos += len(line)
            if index + 1 < len(segments[1::2]):
                pos += len(segments[1::2][index])
        for index, line in enumerate(lines):
            offset = offsets[index]
            # Trigger-core gate: the backstop's added value over
            # the literal scans is labelled/adjacent shapes, which
            # carry credential vocabulary; a bare respelled token
            # is already caught whole-text by secret_shaped_values.
            # The folded scan is the expensive part on large
            # honest evidence, so vocabulary-free lines skip it.
            lowered = line.lower()
            if any(core in lowered
                   for core in _SECRET_SHAPED_CORES) \
                    and secret_shaped_in(line):
                findings.add("fail", "credential-shaped",
                             backstop, offset)
                break
            if _LABEL_LINE_RE.match(line) \
                    and index + 1 < len(lines):
                value = lines[index + 1].strip().strip(",")
                if _plausible_secret(value, line):
                    findings.add("fail", "labelled-credential",
                                 backstop, offset)
                    break
    return findings.list()


def _display_source(path: str, base_dir: str) -> str:
    """Claim-relative name for a finding; never an absolute path,
    and a secret-shaped filename is masked like any receipt text."""
    from .strength import mask_secret_shaped

    try:
        rel = os.path.relpath(os.path.abspath(path),
                              os.path.abspath(base_dir))
    except ValueError:
        rel = os.path.basename(path)
    if rel.startswith(".." + os.sep) or rel == "..":
        rel = os.path.basename(path)
    return mask_secret_shaped(rel.replace(os.sep, "/"))


def _read_text(path: str):
    """(text, truncated) for a regular text file, else None.

    Binary evidence (image/video/archive/document) is skipped by
    NUL sniff on the head, whatever its name; an oversized text
    file contributes its head and tail halves."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    try:
        with open(path, "rb") as handle:
            head = handle.read(min(st.st_size, _MAX_SCAN_BYTES // 2
                                   if st.st_size > _MAX_SCAN_BYTES
                                   else _MAX_SCAN_BYTES))
            if b"\x00" in head[:8192]:
                return None
            if st.st_size > _MAX_SCAN_BYTES:
                handle.seek(st.st_size - _MAX_SCAN_BYTES // 2)
                tail = handle.read(_MAX_SCAN_BYTES // 2)
                if b"\x00" in tail[:8192]:
                    return None
                return (head.decode("utf-8", "replace") + "\n"
                        + tail.decode("utf-8", "replace"), True)
            return head.decode("utf-8", "replace"), False
    except OSError:
        return None


def _evidence_paths(checks, base_dir: str) -> list:
    paths = []
    for check in checks:
        if not isinstance(check, dict):
            continue
        if check.get("type") in ("git", "command", "url"):
            continue  # repo/dir/remote: no judged file bytes
        values = [check.get(field) for field in
                  ("path", "before", "after", "baseline")]
        for spec in check.get("viewports") or []:
            if isinstance(spec, dict):
                values.append(spec.get("baseline"))
        for value in values:
            if isinstance(value, str) and value:
                if os.sep == "/" and "\\" in value:
                    value = value.replace("\\", "/")
                joined = value if os.path.isabs(value) \
                    else os.path.join(base_dir, value)
                paths.append(os.path.normpath(joined))
    return paths


def scan_claim(claim, checks, base_dir: str) -> dict:
    """Scan the claim file (or inline claim) plus referenced
    evidence files. Returns {findings, files_scanned, truncated}
    with findings sorted deterministically."""
    targets = []
    source_path = getattr(claim, "source_path", "") or ""
    if source_path:
        targets.append(source_path)
        for included in getattr(claim, "includes", None) or []:
            targets.append(str(included))
    targets.extend(sorted(set(_evidence_paths(checks, base_dir))))

    findings, scanned, truncated = [], 0, False
    seen, budget = set(), _MAX_TOTAL_BYTES
    for path in targets:
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        read = _read_text(path)
        if read is None:
            continue
        text, was_truncated = read
        if len(text) > budget:
            text, was_truncated = text[:budget], True
        budget -= len(text)
        truncated = truncated or was_truncated
        scanned += 1
        findings.extend(scan_text(
            text, _display_source(path, base_dir)))
        if budget <= 0:
            truncated = True
            break
    if not source_path:
        # Inline claim (MCP/API): the claim text itself is the
        # shared artifact, so scan its canonical spelling.
        payload = {
            "task": getattr(claim, "task", ""),
            "claim": getattr(claim, "claim", ""),
            "agent": getattr(claim, "agent", ""),
            "checks": checks,
        }
        try:
            text = json.dumps(payload, indent=2, sort_keys=True,
                              default=str)
        except (TypeError, ValueError, RecursionError):
            text = ""
        if len(text) > _MAX_SCAN_BYTES:
            text = text[:_MAX_SCAN_BYTES // 2] + "\n" \
                + text[-_MAX_SCAN_BYTES // 2:]
            truncated = True
        if text:
            scanned += 1
            findings.extend(scan_text(text, "<claim>"))
    findings.sort(key=lambda f: (f["source"], f["severity"],
                                 f["category"]))
    return {"findings": findings, "files_scanned": scanned,
            "truncated": truncated}


_CATEGORY_TEXT = {
    "private-key": "a private key block",
    "known-token": "a known credential token shape",
    "authorization": "an Authorization credential",
    "credential-url": "a credential in a URL",
    "credential-url-local": "a credential in a local URL",
    "labelled-credential": "a labelled credential value",
    "credential-shaped": "a credential-shaped value",
    "email": "an email address",
    "obfemail": "an email address",
    "ssn": "an SSN-shaped number",
    "card": "a payment-card-shaped number",
    "iban": "an IBAN",
    "phone": "a phone number",
}


def describe(finding: dict) -> str:
    """One finding in plain words; file/category/line only."""
    what = _CATEGORY_TEXT.get(finding["category"],
                              finding["category"])
    count = finding["count"]
    noun = what if count == 1 else f"{count} x {what}"
    lines = finding.get("lines") or []
    where = f" (line {', '.join(str(n) for n in lines)})" \
        if lines else ""
    return f"{finding['source']}{where}: {noun}"
