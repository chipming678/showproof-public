"""Claim scaffolding from a real artifact: `init --from video.mp4`.

Templates start from the task type and FAIL until placeholders are
replaced. Scaffolding starts from the artifact that already exists:
it measures the file (ffprobe for media, header parse for images,
the document/data/archive parsers the checks themselves use) and
writes a
claim whose bounds describe that artifact *with slack* — duration
ranges, 80% size floors, fps windows — so a legitimate re-export
still passes while a stub, a wrong-size export, a truncated file,
or a different codec FAILS.

Two deliberate non-fits, so scaffolding cannot launder junk into a
PASS:

- Quality gates are absolute, not measured: images/screenshots get
  ``not_blank``, audio gets ``not_silent`` (plus a mostly-silent
  ceiling on longer tracks, so a click padded with silence fails),
  video gets ``not_static`` on top of the video check's blank-frame
  guard (a frozen textured frame is not a render), and text/data/
  json/document checks carry a placeholder ``not_contains`` gate
  (REPLACE_ME, TODO, TBD, Lorem ipsum — the same filler the
  templates forbid) so placeholder content cannot pass however
  well it parses; placeholder lines/values are never pinned as
  needles either, so fixing the artifact does not strand the
  claim. Scaffold
  a black or frozen video, a silent WAV, or a template dataset and
  the generated claim FAILS until the artifact is fixed. The
  recounts floor structure, not just size (JSON key/item count,
  archive member bytes, distinct data rows), so gutting the
  unpinned content and padding the file back to size FAILs; and
  a known format renamed to a generic extension is refused by
  magic bytes, so renaming cannot route around the gates. A dataset
  whose every value is null, and a JSON object whose values are all
  empty, are refused outright: there is nothing to pin. The gates
  are visible in the claim, so a human who reviews the scaffold
  can remove one that does not fit (a legitimately static title
  card, a document *about* REPLACE_ME) — that review is the point.
- Intent is not measured. Without ``--task`` the task text (and the
  first check's name) carries a REPLACE_ME placeholder, so `lint`
  warns until a human/agent states what the artifact was supposed
  to be and reviews the bounds. A scaffold proves "this file matches
  this spec", never "this spec was the assignment".

No sha256 pin: templates never pin hashes because any fix/re-export
breaks them, and the same applies here. Bounds are the receipt.

Paths in the generated claim are relative to the claim file's
directory (where claim paths resolve), so
``showproof init claims/final.claim.json --from out/final.mp4``
points at ``../out/final.mp4`` and keeps working from any cwd.

Generated command checks name tools bare (``ffprobe``; Python as
the platform's sticky name -- ``python3`` on POSIX, ``python`` on
Windows, where ``python3`` is often a Microsoft Store stub -- via
toolpath.apply_sticky_python at the return choke point) so the
claim stays portable across machines; that is safe because
the command runner strips empty PATH entries (the cwd trap — see
toolpath) before executing, so a planted ``./ffprobe`` beside the
claim cannot shadow the real tool and fake the recount.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import unicodedata
from fractions import Fraction

from .claim import nfc_existing_path
from .toolpath import apply_sticky_python, safe_env, safe_which

VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi", ".mpg",
              ".mpeg", ".ts", ".wmv", ".flv", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus",
              ".flac", ".aif", ".aiff", ".wma"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
              ".tif", ".tiff", ".avif", ".heic", ".heif"}
DATA_EXTS = {".csv", ".jsonl", ".ndjson"}
DOCUMENT_EXTS = {".pdf", ".docx", ".xlsx", ".md", ".markdown", ".txt",
                 ".text"}
# Archive artifacts scaffold into an `archive` check (member pins
# + bounds), never the generic size-only file claim: a size floor
# passes a corrupt, unsafe, or secret-carrying package of the
# right length. Compound suffixes are matched before the single
# extension. 7z/rar are refused outright -- only zip/tar verify,
# and a generic claim would launder them.
ARCHIVE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst",
                    ".tgz", ".tbz2", ".tbz", ".txz", ".tzst", ".tar",
                    ".zip", ".jar", ".whl", ".epub", ".apk",
                    ".nupkg", ".vsix")
UNSUPPORTED_ARCHIVE_SUFFIXES = (
    ".7z", ".rar", ".cab", ".deb", ".rpm", ".iso", ".cpio",
    ".msi", ".dmg", ".tar.lz4", ".tar.br", ".tar.z",
    ".tar.lzma", ".tar.lzo")

# JSON keys whose values must never be copied into a claim as an
# `equals` needle: claims and bundles get shared, secrets do not.
_SECRET_KEY_RE = re.compile(
    r"secret|password|passwd|token|api[_-]?key|auth|credential|"
    r"private[_-]?key|session|cookie", re.IGNORECASE)

# Secret-looking *content*, wherever it would be copied into the
# claim verbatim (document/generic needles, JSON string pins, CSV
# header pin): a line like `api_key = sk-live-...` was pinned as a
# document needle and `{"note": "password=hunter2"}` as an equals
# pin, leaking the credential into every shared claim/bundle.
# Assignment-shaped or known-token-shaped only, so prose *about*
# passwords still scaffolds. Keep in step with explain's
# _SECRET_SHAPED_RE (lint's copy): scaffold used to lag it, so
# AIza/npm_/hf_/pypi- keys and URL passwords
# (https://admin:<pw>@host) were pinned as needles/equals values
# and accepted in --task even though lint flags them as secrets
# once the shareable claim exists.
_SECRET_VALUE_RE = re.compile(
    # \b + separator-bound suffix: "author="/"tokenizer="/
    # "secretary="/"passwordless=" are not credential labels
    # (the old \w* suffix matched all four). Glued compounds
    # ("secretkey=", "dbpassword=") are caught by the labelled
    # extraction in _looks_secret below.
    r"\b(?:secret|password|passwd|token|api[_-]?key|access[_-]?key|"
    r"auth|credential|private[_-]?key)"
    r"(?:[_-](?:key|token|secret|password))?\s*[:=]"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bsk-[A-Za-z0-9_-]{8,}"
    r"|(?i:(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,})"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|glpat-[0-9A-Za-z_-]{16,}"
    r"|npm_[0-9A-Za-z]{20,}"
    r"|pypi-[0-9A-Za-z_-]{16,}"
    r"|hf_[0-9A-Za-z]{20,}"
    r"|shpat_[0-9a-fA-F]{16,}"
    r"|SG\.[0-9A-Za-z_-]{16,}\.[0-9A-Za-z_-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bBearer\s+[A-Za-z0-9._-]{16,}"
    r"|\bBasic\s+(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/=]{16,}"
    # URL/DSN userinfo password: scheme://user:password@host.
    # The @ is what separates it from a host:port URL.
    r"|://[^\s/:@]+:[^\s/@]+@"
    r"|whsec_[A-Za-z0-9]{16,}"
    r"|(?-i:ASIA[0-9A-Z]{16})"
    r"|ya29\.[0-9A-Za-z_-]{16,}"
    r"|(?-i:AGE-SECRET-KEY-1[0-9A-Z]{20,})"
    r"|gsk_[A-Za-z0-9]{20,}"
    r"|xai-[A-Za-z0-9]{20,}"
    r"|pplx-[A-Za-z0-9]{20,}"
    r"|dop_v1_[a-f0-9]{32,}"
    r"|sq0(?:atp|csp)-[0-9A-Za-z_-]{16,}"
    r"|r8_[A-Za-z0-9]{20,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
    r"[A-Za-z0-9_-]*",
    re.IGNORECASE)


# Necessary-condition cores for _SECRET_VALUE_RE (every match
# contains one, lowered): the shape alternation searched per
# archive member / data value / JSON key cost more than the
# rest of those checks combined. A core hit still confirms
# with the exact regex; İ/ı/K/ſ text (the only non-ASCII
# IGNORECASE matches for ASCII letters) skips the gate.
_SECRET_VALUE_CORES = (
    "secret", "password", "passwd", "token", "apikey", "api-key",
    "api_key", "accesskey", "access-key", "access_key", "auth",
    "credential", "private", "sk-", "sk_", "rk_", "aiza",
    "glpat-", "npm_", "pypi-", "hf_", "shpat_", "sg.", "ghp_",
    "gho_", "ghu_", "ghs_", "ghr_", "github_pat_", "akia", "xox",
    "bearer", "basic", "://", "whsec_", "asia", "ya29.", "gsk_",
    "xai-", "pplx-", "dop_v1_", "sq0", "r8_", "eyj")
_IGNORECASE_SPECIALS = ("İ", "ı", "K", "ſ")
# One lookahead scan for the core gate on short strings
# (member names, needles): any(core in lowered) paid 42
# substring searches per name. Bool only, so a prefix pair
# capturing the longest core settles presence either way.
_SECRET_VALUE_CORE_RE = re.compile(
    "(?=(" + "|".join(map(re.escape, sorted(
        _SECRET_VALUE_CORES, key=len, reverse=True))) + "))")
_labelled_secret_values = None


def _looks_secret(text: str) -> bool:
    if not text.isascii():
        # An invisible splitter ("sk-\u200clive-...", the Arabic
        # number sign U+0600, a variation selector) reads as the
        # credential to a reviewer and copies as one, but broke
        # every shape below: the split secret was pinned as a
        # document needle and accepted in --task. Retest with
        # format/invisible characters removed (the set
        # checks._INVISIBLE_RE strips for search).
        # U+0890/U+0891 explicit: Cf only since Unicode 14,
        # Cn in Python 3.10's UCD 13.
        stripped = "".join(
            ch for ch in text
            if unicodedata.category(ch) != "Cf"
            and ch not in (
                "\u034f\u0890\u0891\u115f\u1160"
                "\u17b4\u17b5\u3164\uffa0")
            and not "\u180b" <= ch <= "\u180f"
            and not "\ufe00" <= ch <= "\ufe0f"
            and not "\ufff0" <= ch <= "\ufffb"
            and not "\U000e0000" <= ch <= "\U000e0fff")
        if stripped != text and _looks_secret(stripped):
            return True
    if text.isascii() or not any(
            ch in text for ch in _IGNORECASE_SPECIALS):
        lowered = text.lower()
        shape_hit = bool(_SECRET_VALUE_CORE_RE.search(lowered)) \
            if len(text) <= 96 else any(
                core in lowered for core in _SECRET_VALUE_CORES)
    else:
        shape_hit = True
    if shape_hit:
        for match in _SECRET_VALUE_RE.finditer(text):
            # A label whose value is prose furniture
            # ("password: required", "token=none") is not a
            # credential; masking/extraction already treat
            # those values as non-secrets.
            rest = text[match.end():].lstrip()
            value = rest.split(None, 1)[0].strip("\"'.,;:") \
                if rest else ""
            if match.group(0).rstrip().endswith((":", "=")) \
                    and value.lower() in (
                        "required", "missing", "invalid", "expired",
                        "changed", "none", "null", "true", "false",
                        "optional", "enabled", "disabled", "empty",
                        "blank", "wrong", "correct", "valid",
                        "present", "absent", "hidden", "visible",
                        "unknown", "stored", "hashed", "salted",
                        "rotated", "revoked", "needed", "set",
                        "unset", "example", "placeholder",
                        "redacted"):
                continue
            return True
    # Labelled forms the shape regex does not spell: Authorization
    # schemes, "password is ...", encoded separators, respelled
    # labels, ANSI/whitespace-split and fullwidth/confusable
    # tokens, compound labels, PII shapes. Detection is the
    # same scan that masks receipts and warns in lint, so
    # scaffold, lint and masking cannot drift apart again.
    global _labelled_secret_values
    try:
        if _labelled_secret_values is None:
            from .strength import secret_shaped_in
            _labelled_secret_values = secret_shaped_in
        return bool(_labelled_secret_values(text))
    except Exception:
        return False


def _looks_secret_or_pii(text: str) -> bool:
    """_looks_secret plus the data check's mask shapes (compound
    labels, telegram/Discord tokens, SSN/card/email/IBAN): a
    value copied verbatim into a shared claim must not carry
    any of them, and the two lists must not drift."""
    if _looks_secret(text):
        return True
    try:
        from .checks import _mask_secret_shaped_text
        return _mask_secret_shaped_text(text) != text
    except Exception:
        return False


def _secret_key(key) -> bool:
    """A JSON key that must not be copied into a claim: either
    credential-named (api_key, token, ...) or itself credential-
    shaped (a token used as a key name, {"AIza...": ...} -- the
    name filter alone pinned it verbatim)."""
    return bool(_SECRET_KEY_RE.search(str(key))
                or _looks_secret(str(key)))


# Placeholder/filler content: the gate needles written into
# text/data/json/document checks (not_contains matching is
# case-sensitive, hence the casing variants), and the detector
# for content that must never be pinned as a needle/value.
# A TODO/Lorem document used to scaffold a lint-clean PASS with
# the filler line itself pinned as the distinctive needle.
# The gate must list the respellings strength caps and the
# detector below refuses to pin, or the artifact launders:
# "replace_me", "REPLACEME", "REPLACE__ME", "REPLACE.ME",
# "replace--me", "REPLACE  ME", "todo"/"ToDo", "tbd" and
# "LOREM IPSUM" all scaffolded a PASS on the filler (the
# invisible-splitter spellings join onto "REPLACEME" once
# search normalization strips the splitter, so that needle
# gates them too). CamelCase replaceMe stays legal (a real
# identifier; strength does not cap it either). The gate is
# visible in the claim: a document honestly about TODO
# removes it at review.
_PLACEHOLDER_GATE = ["REPLACE_ME", "replace_me", "Replace_Me",
                     "REPLACE-ME", "replace-me", "Replace-Me",
                     "REPLACE\u2013ME", "replace\u2013me",
                     "Replace\u2013Me", "REPLACE\u2014ME",
                     "replace\u2014me", "Replace\u2014Me",
                     "REPLACE ME", "Replace Me", "replace me",
                     "REPLACE  ME", "REPLACE__ME", "REPLACE.ME",
                     "REPLACE--ME", "replace--me", "REPLACEME",
                     "TODO", "Todo", "ToDo", "todo",
                     "TBD", "Tbd", "tbd",
                     "Lorem ipsum", "lorem ipsum", "Lorem Ipsum",
                     "LOREM IPSUM", "Lorem  ipsum"]
_PLACEHOLDER_CONTENT_RE = re.compile(
    r"replace[-_ \t\u00a0\u200b\u2010-\u2015.]+me|REPLACEME"
    r"|\bTODO\b|\bTBD\b|lorem\s+ipsum", re.IGNORECASE)


_fold_lookalikes = None


def _placeholderish(text: str) -> bool:
    if text.isascii():
        # Every alternative contains one of these cores lowered;
        # the regex itself ran per archive member / data value.
        lowered = text.lower()
        if not any(core in lowered for core in
                   ("replace", "todo", "tbd", "lorem")):
            return False
        return bool(_PLACEHOLDER_CONTENT_RE.search(text))
    if _PLACEHOLDER_CONTENT_RE.search(text):
        return True
    # Lookalike spellings ("R\u0415PLACE_ME", fullwidth, math-bold)
    # are filler a reviewer reads as REPLACE_ME: the checks'
    # not_contains gate already folds them and FAILs, but pinning
    # the homoglyph line as a needle stranded the claim after the
    # artifact was fixed. Fold like strength's cap does.
    global _fold_lookalikes
    if _fold_lookalikes is None:
        from .strength import _fold_lookalikes as fold
        _fold_lookalikes = fold
    return bool(_PLACEHOLDER_CONTENT_RE.search(
        _fold_lookalikes(text)))


# Bidi/format/line-separator characters: visually reorder or split
# claim text in receipts/logs (the badge/history escape set). Claim
# metadata already rejects the line separators; --task and artifact
# filenames must not smuggle the rest in either.
_FORMAT_CHARS = ("\u00ad\u061c\u180e\u200b\u200e\u200f\u2028\u2029"
                 "\u202a\u202b\u202c\u202d\u202e"
                 "\u2060\u2061\u2062\u2063\u2064"
                 "\u2066\u2067\u2068\u2069"
                 "\u206a\u206b\u206c\u206d\u206e\u206f"
                 "\ufeff\ufff9\ufffa\ufffb"
                 "\U000e0001"
                 + "".join(chr(c) for c in range(0xE0020, 0xE0080)))
# Control (tab excepted) / C1 / format character, as one C scan:
# the per-character genexpr this replaces ran over every line of
# every scaffolded document.
_CONTROL_OR_FORMAT_RE = re.compile(
    "[\x00-\x08\x0a-\x1f\x7f-\x9f"
    + re.escape(_FORMAT_CHARS) + "]")
# Whole-text gate for the per-line scan in _document_needles:
# the pattern above matches "\n", so gating on it fired for
# every multiline document and each of its lines paid the
# search the gate exists to skip. Line boundaries splitlines()
# removes (\n, \r, \x0b, \x0c, \x1c-\x1e, \x85, U+2028/29)
# can never appear in a raw line, so they are not gate hits;
# every other control/format character still is.
_LINE_CONTROL_GATE_RE = re.compile(
    "[\x00-\x08\x0e-\x1b\x1f\x7f-\x84\x86-\x9f"
    + re.escape(_FORMAT_CHARS.replace("\u2028", "")
                .replace("\u2029", "")) + "]")


class ScaffoldError(ValueError):
    """The artifact cannot be measured into a claim (missing, empty,
    corrupt for its extension, or a needed tool is absent)."""


def scaffold_from_artifact(artifact: str, claim_path: str | None = None,
                           task: str | None = None) -> dict:
    """Measure `artifact` and return a claim dict proving it.

    `claim_path` is where the claim will be written; check paths are
    made relative to its directory. `task` states the intent; without
    it the claim carries a REPLACE_ME placeholder (see module docs).
    Raises ScaffoldError instead of guessing when the artifact does
    not parse as what its extension claims.
    """
    if task is not None and (not task.strip()
                             or any(ord(c) < 32 or 127 <= ord(c) <= 159
                                    or c in _FORMAT_CHARS
                                    for c in task)):
        raise ScaffoldError(
            "task must be a single non-empty line without control "
            "characters")
    if task is not None and len(task) > 4096:
        # Claim metadata cap (claim._MAX_METADATA_CHARS): name it
        # here instead of the self-check's "would not load".
        raise ScaffoldError(
            f"task is {len(task)} characters, over the 4096 cap; "
            f"metadata is a title printed in the verdict, not a "
            f"document")
    if task is not None and _looks_secret(task):
        # The task is copied verbatim into a shareable claim;
        # refuse rather than write the credential into it
        # (lint would only warn after the file exists). The
        # value is never echoed.
        raise ScaffoldError(
            "task looks like it contains a secret (credential-"
            "shaped value); claims get shared — state the task "
            "without the secret, and rotate it if it was real")
    artifact = nfc_existing_path(artifact)
    if os.path.isdir(artifact):
        raise ScaffoldError(
            f"{artifact} is a directory; scaffold from one artifact "
            f"file (video, image, audio, document, data, json, ...)")
    if not os.path.isfile(artifact):
        # Name the actual problem: a FIFO/device exists but cannot
        # be measured (and opening one could block), and a URL is
        # not a local artifact at all. "Not found" sent users
        # hunting for a file that was right there.
        if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://", artifact):
            raise ScaffoldError(
                "artifact is a URL; scaffold measures a local file "
                "-- download it first, or prove the live page with "
                "the web template's url/screenshot checks")
        if os.path.lexists(artifact):
            raise ScaffoldError(
                f"{artifact} is not a regular file (FIFO/device/"
                f"socket/dangling symlink); scaffold from the real "
                f"artifact file")
        raise ScaffoldError(
            f"artifact not found: {artifact} (check the path; "
            f"--from measures one existing artifact file -- "
            f"produce it first, or start from a template with "
            f"`showproof init claim.json --template "
            f"code|video|web|api|document|data`)")
    size = os.path.getsize(artifact)
    if size == 0:
        raise ScaffoldError(
            f"{artifact} is empty; there is nothing to scaffold — "
            f"an empty artifact is the stub this tool exists to catch")

    claim_dir = (os.path.dirname(os.path.abspath(claim_path))
                 if claim_path else os.getcwd())
    try:
        rel = os.path.relpath(os.path.abspath(artifact), claim_dir)
    except ValueError:  # different Windows drive
        rel = os.path.abspath(artifact)
    if _looks_secret(rel):
        # The claim must name the artifact path in every check (and
        # the claim text repeats the basename), so a credential-
        # shaped filename/directory ("sk-live-....txt",
        # "password=....md") would be copied into every shared
        # claim/bundle -- the same leak the --task refusal stops.
        # There is no redacted spelling that still points at the
        # file; rename it. The value is never echoed.
        raise ScaffoldError(
            "artifact path looks like it contains a secret "
            "(credential-shaped filename or directory); claims get "
            "shared and must name the path -- rename the artifact "
            "without the secret, then scaffold, and rotate it if "
            "it was real")

    ext = os.path.splitext(artifact)[1].lower()
    lower_name = os.path.basename(artifact).lower()
    if lower_name.endswith(UNSUPPORTED_ARCHIVE_SUFFIXES):
        raise ScaffoldError(
            f"{artifact} is a non-zip/tar archive; only zip/tar "
            f"packages can be verified or scaffolded -- repackage "
            f"as .zip or .tar.gz, then scaffold")
    if lower_name.endswith(ARCHIVE_SUFFIXES):
        kind, checks = "archive", _archive_checks(artifact, rel, size)
    elif ext in VIDEO_EXTS:
        kind, checks = "video", _video_checks(artifact, rel, size)
    elif ext in AUDIO_EXTS:
        kind, checks = "audio", _audio_checks(artifact, rel, size)
    elif ext in IMAGE_EXTS:
        kind, checks = "image", _image_checks(artifact, rel, size)
    elif ext in DATA_EXTS:
        kind, checks = "data", _data_checks(artifact, rel, size, ext)
    elif ext == ".json":
        kind, checks = _json_checks(artifact, rel, size)
    elif ext in DOCUMENT_EXTS:
        kind, checks = "document", _document_checks(artifact, rel, size)
    else:
        kind, checks = "file", _generic_checks(artifact, rel, size)

    name = _clean(os.path.basename(artifact))
    if task is None:
        # Lint scans check blobs for REPLACE_ME, so the placeholder
        # rides in the first check's name too: the measured checks
        # pass as-is, but lint stays red until intent is stated and
        # the bounds are reviewed.
        checks[0] = dict(checks[0])
        checks[0]["name"] = ("REPLACE_ME: state task, review bounds — "
                             + checks[0].get("name", checks[0]["type"]))
    claim = {
        "task": task or (f"REPLACE_ME: what {name} was for "
                         f"(state intent, review bounds)"),
        # Narrow to what the checks assert. The old boilerplate
        # ("matches measured <kind> spec (slack for re-export;
        # quality gates absolute)") put five salient terms no
        # check mentions into every scaffolded claim, so the
        # claim-term coverage guard capped an honest moving-video
        # scaffold at 74/moderate for the tool's own wording.
        # Slack and the absolute quality gates stay visible in
        # the check names/bounds themselves (and docs/scaffold.md);
        # the claim text only names the artifact, its kind, and
        # the bounds the checks enforce.
        "claim": f"{name} matches its {kind} bounds",
        "max_age_seconds": 3600,
        "checks": checks,
    }
    # Recount commands are spelled with the POSIX python3 head;
    # rewrite to this platform's sticky Python (Windows: python)
    # before the claim leaves, whatever artifact kind built it.
    apply_sticky_python(claim)
    # Self-check: never write a claim our own loader would reject.
    from .claim import ClaimError, parse_claim
    try:
        parse_claim(claim, source="<scaffold>")
    except ClaimError as exc:
        raise ScaffoldError(
            f"scaffolded claim would not load: {exc}") from exc
    return claim


def _clean(text: str) -> str:
    """Filenames may legally contain newlines; claim text may not
    forge verdict lines (or visually reorder them via bidi)."""
    return "".join(c if ord(c) >= 32 and not 127 <= ord(c) <= 159
                   and c not in _FORMAT_CHARS else " "
                   for c in text)


def _min_bytes(size: int) -> int:
    """80% size floor: catches stubs/truncation, survives recompression."""
    return max(1, int(size * 0.8))


def _file_check(rel: str, size: int, what: str) -> dict:
    return {"type": "file",
            "name": f"{what} real, not stub/truncated (>=80% size)",
            "path": rel, "min_bytes": _min_bytes(size)}


def _size_command(rel: str, size: int, what: str) -> dict:
    """Independent recount of the size floor via a second reader."""
    floor = _min_bytes(size)
    script = ("import os,sys; n=os.path.getsize(sys.argv[1]); "
              f"print(n, 'bytes, at least {floor} bytes required'); "
              f"sys.exit(0 if n >= {floor} else 1)")
    return {"type": "command",
            "name": f"size recount: {what}",
            "command": ["python3", "-c", script, rel],
            "stdout_contains": f"at least {floor} bytes required",
            "timeout": 60}


def _duration_bounds(duration: float) -> tuple:
    """±10% (at least ±0.5s): dead-air cuts and re-exports move the
    exact seconds; a half-length or double-length file must fail."""
    slack = max(0.5, duration * 0.1)
    return (round(max(0.1, duration - slack), 3),
            round(duration + slack, 3))


def _probe(artifact: str) -> dict:
    ffprobe = safe_which("ffprobe")
    if not ffprobe:
        raise ScaffoldError(
            "ffprobe not found; media scaffolding needs ffmpeg "
            "(see `showproof doctor`)")
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", artifact],
            capture_output=True, text=True, timeout=120,
            env=safe_env())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScaffoldError(f"ffprobe failed on {artifact}: {exc}") \
            from exc
    if proc.returncode != 0:
        raise ScaffoldError(
            f"ffprobe cannot read {artifact} as media: "
            f"{proc.stderr.strip()[:200] or 'not a readable media file'}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ScaffoldError(f"ffprobe returned junk for {artifact}") \
            from exc


def _streams(probe: dict, kind: str) -> list:
    out = []
    for stream in probe.get("streams", []):
        if stream.get("codec_type") != kind:
            continue
        # Cover art is a "video" stream with attached_pic; it is not
        # the video (same rule as the probe in _videofix).
        if kind == "video" and (stream.get("disposition") or {}).get(
                "attached_pic"):
            continue
        out.append(stream)
    return out


def _probe_duration(probe: dict, stream: dict) -> float:
    for raw in ((probe.get("format") or {}).get("duration"),
                stream.get("duration")):
        try:
            value = float(raw or 0)
        except (TypeError, ValueError):
            continue
        if value > 0 and math.isfinite(value):
            return value
    return 0.0


def _ffprobe_command(rel: str, needles: list, what: str) -> dict:
    # A dash-prefixed artifact name ("-evil.wav" beside the claim)
    # was parsed by ffprobe as an option: the scaffolded claim
    # failed its own recount, and a crafted name is an option-
    # injection channel. "./" makes it unambiguously a path.
    if rel.startswith("-"):
        rel = "./" + rel
    return {"type": "command",
            "name": f"ffprobe confirms {what} stream spec",
            "command": ["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_name,width,height,sample_rate,"
                        "channels",
                        "-of", "default=noprint_wrappers=1", rel],
            "stdout_contains": needles,
            "timeout": 60}


def _audio_check(rel: str, stream: dict, duration: float) -> dict:
    lo, hi = _duration_bounds(duration)
    check = {"type": "audio",
             "name": "audio audible, not silent/mostly silent, "
                     "scaffolded duration/codec",
             "path": rel, "min_duration": lo, "max_duration": hi,
             "not_silent": True}
    if duration >= 2.0:
        # not_silent is a peak test: a 50ms click padded with 10s
        # of silence passed it. The ceiling is absolute, not
        # fitted — sparse-but-real tracks (events over >5% of the
        # runtime) pass; a click in a void does not. Short tracks
        # skip it: the taste analysis needs >=1s of windows and a
        # 1s sting is legitimately mostly decay.
        check["max_silence_ratio"] = 0.95
    codec = stream.get("codec_name") or ""
    if codec:
        check["audio_codec"] = codec
    for field_name in ("channels", "sample_rate"):
        try:
            value = int(stream.get(field_name) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            check[field_name] = value
    return check


def _video_checks(artifact: str, rel: str, size: int) -> list:
    from .checks import _display_dimensions, _frame_rate
    probe = _probe(artifact)
    videos = _streams(probe, "video")
    if not videos:
        raise ScaffoldError(
            f"{artifact} has no video stream; refusing to scaffold a "
            f"video claim for it (rename it if it is really audio)")
    video = videos[0]
    audios = _streams(probe, "audio")
    duration = _probe_duration(probe, video)
    width, height = int(video.get("width") or 0), \
        int(video.get("height") or 0)
    if not duration or not width or not height:
        raise ScaffoldError(
            f"ffprobe reports no usable duration/dimensions for "
            f"{artifact} (duration={duration}, {width}x{height})")
    lo, hi = _duration_bounds(duration)
    disp_w, disp_h = _display_dimensions(video, width, height)
    aspect = Fraction(disp_w, disp_h)
    check = {"type": "video",
             "name": "video scaffolded size/aspect/codecs/duration; "
                     "not blank/frozen",
             # Displayed dims: width/height bounds judge display
             # (SAR + rotation), not coded pixels (loop-156); the
             # ffprobe needles below stay coded, as ffprobe
             # reports them.
             "path": rel, "width": disp_w, "height": disp_h,
             "aspect_ratio": f"{aspect.numerator}:{aspect.denominator}",
             "min_duration": lo, "max_duration": hi,
             "has_audio": bool(audios),
             # Absolute, not fitted: scaffolding a static frame
             # loop must not launder it into a PASS (it scored
             # 99/100 before this gate). A legitimately static
             # title card removes the field at review.
             "not_static": True}
    fps = _frame_rate(video)
    if fps > 0:
        check["min_fps"] = round(fps * 0.9, 3)
        check["max_fps"] = round(fps * 1.1, 3)
    if video.get("video_codec") or video.get("codec_name"):
        check["video_codec"] = video["codec_name"]
    needles = [f"codec_name={video['codec_name']}",
               f"width={width}", f"height={height}"]
    checks = [check]
    if audios:
        if audios[0].get("codec_name"):
            check["audio_codec"] = audios[0]["codec_name"]
            needles.append(f"codec_name={audios[0]['codec_name']}")
        if audios[0].get("channels"):
            needles.append(f"channels={audios[0]['channels']}")
        checks.append(_audio_check(rel, audios[0], duration))
    checks.append(_file_check(rel, size, "render"))
    checks.append(_ffprobe_command(rel, needles, "video"))
    subtitles = _streams(probe, "subtitle")
    transfer = video.get("color_transfer") or ""
    primaries = video.get("color_primaries") or ""
    is_hdr = transfer in ("smpte2084", "arib-std-b67") \
        or primaries == "bt2020"
    if subtitles or is_hdr or len(audios) > 1 or len(videos) > 1:
        # The video/audio checks prove one video + first audio
        # track: stripping the subtitle track, dropping a second
        # language track, or re-exporting HDR as SDR all PASSed
        # the scaffolded claim, though the claim text says the
        # file matches the measured spec. An inventory recount
        # (ffprobe JSON parsed by a generated script, like the
        # data recount) pins track counts, subtitle codecs, and
        # the HDR colour tags. SDR tags are not pinned: an
        # untagged SDR re-export is the same picture.
        expected = {
            "counts": {"video": len(videos), "audio": len(audios),
                       "subtitle": len(subtitles)},
            "subtitle_codecs": sorted({
                s["codec_name"] for s in subtitles
                if s.get("codec_name")}),
            "color_transfer": transfer if is_hdr and transfer
            and transfer != "unknown" else None,
            "color_primaries": primaries if is_hdr and primaries
            and primaries != "unknown" else None,
        }
        script = (
            "import json,subprocess,sys; "
            "p=subprocess.run(['ffprobe','-v','error',"
            "'-show_entries','stream=codec_type,codec_name,"
            "color_transfer,color_primaries','-of','json',"
            "sys.argv[1]],capture_output=True,text=True); "
            "s=json.loads(p.stdout or '{}').get('streams',[]); "
            f"exp={expected!r}; "
            "ok=all(sum(1 for x in s if x.get('codec_type')==k)>=v "
            "for k,v in exp['counts'].items()) and "
            "all(any(x.get('codec_type')=='subtitle' and "
            "x.get('codec_name')==c for x in s) "
            "for c in exp['subtitle_codecs']) and "
            "all(not exp[f] or any(x.get('codec_type')=='video' "
            "and x.get(f)==exp[f] for x in s) "
            "for f in ('color_transfer','color_primaries')); "
            f"print(len(s), 'streams, at least {len(subtitles)} "
            f"subtitle stream(s) required'); "
            "sys.exit(0 if ok else 1)")
        checks.append(
            {"type": "command",
             "name": "stream recount: tracks + HDR tags survive",
             "command": ["python3", "-c", script,
                         "./" + rel if rel.startswith("-") else rel],
              "stdout_contains": f"at least {len(subtitles)} "
                                f"subtitle stream(s) required",
             "timeout": 60})
    return checks


def _audio_checks(artifact: str, rel: str, size: int) -> list:
    probe = _probe(artifact)
    audios = _streams(probe, "audio")
    if not audios:
        raise ScaffoldError(
            f"{artifact} has no audio stream; refusing to scaffold "
            f"an audio claim for it")
    stream = audios[0]
    duration = _probe_duration(probe, stream)
    if not duration:
        raise ScaffoldError(
            f"ffprobe reports no usable duration for {artifact}")
    needles = []
    if stream.get("codec_name"):
        needles.append(f"codec_name={stream['codec_name']}")
    if stream.get("sample_rate"):
        needles.append(f"sample_rate={stream['sample_rate']}")
    if stream.get("channels"):
        needles.append(f"channels={stream['channels']}")
    checks = [_audio_check(rel, stream, duration),
              _file_check(rel, size, "audio file")]
    if needles:
        checks.append(_ffprobe_command(rel, needles, "audio"))
    else:
        checks.append(_size_command(rel, size, "audio file"))
    return checks


def _image_checks(artifact: str, rel: str, size: int) -> list:
    from .visual import image_dimensions
    dims = image_dimensions(artifact)
    if not dims or not dims.get("width") or not dims.get("height"):
        raise ScaffoldError(
            f"cannot read image dimensions from {artifact}; "
            f"refusing to scaffold an image claim for a file that "
            f"does not parse as its extension claims")
    width, height = int(round(dims["width"])), int(round(dims["height"]))
    checks = [
        {"type": "image",
         "name": "image scaffolded dimensions, not blank",
         "path": rel, "width": width, "height": height,
         "not_blank": True}]
    if dims.get("animated"):
        # The screenshot check is a still-image check and FAILs
        # animated gif/webp outright ("a screenshot must be a
        # still image"), so scaffolding an animation used to
        # write a claim that failed on its own artifact. Prove
        # the animation instead: a container frame recount
        # (ffprobe cannot count webp frames) with an 80% floor,
        # so a static first-frame export fails.
        checks[0]["name"] = ("animated image scaffolded "
                             "dimensions, not blank")
        recount = _animated_recount(
            rel, dims.get("format") or "", dims.get("frames"))
        if recount:
            checks.append(recount)
    else:
        checks.append(
            {"type": "screenshot",
             "name": "image decoded full size, not blank",
             "path": rel, "min_width": width, "min_height": height,
             "not_blank": True})
    checks.append(_file_check(rel, size, "image"))
    checks.append(_size_command(rel, size, "image"))
    return checks


def _animated_recount(rel: str, fmt: str, frames) -> dict | None:
    """Frame-count recount for animated gif/webp/apng, parsed
    from the container by a generated script (no showproof
    import: the claim must recount anywhere). Other animated
    formats (svg SMIL, avif sequence) have no cheap frame count;
    they scaffold without the still-screenshot check instead."""
    counters = {
        "gif": (
            "pos=13; "
            "pos+=3*2**((d[10]&7)+1) if d[10]&128 else 0\n"
            "while pos<len(d):\n"
            " m=d[pos]; pos+=1\n"
            " if m==59: break\n"
            " if m==33:\n"
            "  pos+=1\n"
            "  while pos<len(d):\n"
            "   sz=d[pos]; pos+=1+sz\n"
            "   if not sz: break\n"
            " elif m==44:\n"
            "  n+=1; pk=d[pos+8]; pos+=9\n"
            "  pos+=3*2**((pk&7)+1) if pk&128 else 0\n"
            "  pos+=1\n"
            "  while pos<len(d):\n"
            "   sz=d[pos]; pos+=1+sz\n"
            "   if not sz: break\n"
            " else: break\n"),
        "webp": (
            "pos=12\n"
            "while pos+8<=len(d):\n"
            " ln=int.from_bytes(d[pos+4:pos+8],'little')\n"
            " if d[pos:pos+4]==b'ANMF': n+=1\n"
            " pos+=8+ln+(ln&1)\n"),
        "png": (
            "pos=8\n"
            "while pos+8<=len(d):\n"
            " ln=int.from_bytes(d[pos:pos+4],'big')\n"
            " if d[pos+4:pos+8]==b'acTL' and ln>=4:\n"
            "  n=int.from_bytes(d[pos+8:pos+12],'big')\n"
            " pos+=12+ln\n"),
    }
    if fmt not in counters:
        return None
    floor = max(2, int(frames * 0.8)) if frames else 2
    script = ("import sys; d=open(sys.argv[1],'rb').read(); n=0\n"
              "try:\n"
              + "".join(" " + line + "\n"
                        for line in counters[fmt].splitlines())
              + "except Exception:\n n=0\n"
              + f"print(n, 'frames, at least {floor} frames "
                f"required'); sys.exit(0 if n >= {floor} else 1)")
    return {"type": "command",
            "name": "frame recount: still animated",
            "command": ["python3", "-c", script, rel],
            "stdout_contains": f"at least {floor} frames required",
            "timeout": 60}


# Most specific first: the first type every non-null value
# satisfies is the column's scaffolded type.
_TYPE_ORDER = ("bool", "int", "number", "date", "string")


def _column_stats(rows: list, columns: list, fmt: str):
    """(no_nulls, column_types) in ONE pass over present values.

    The per-column rescan this replaces was O(rows x columns):
    heterogeneous JSONL (a fresh key per row, so columns ~= rows)
    took ~6s at 4000 rows and would take minutes at the 16MB cap,
    while the data check itself already counts in one pass. Each
    column keeps a non-null count plus a bitmask of candidate types
    not yet eliminated by a value; a column with no non-null values
    proves no type."""
    from .checks import _is_null, _value_matches_type
    # column -> [non_null_count, candidate_type_bitmask]
    stats = {column: [0, (1 << len(_TYPE_ORDER)) - 1]
             for column in columns}
    for row in rows:
        for column, value in row.items():
            stat = stats.get(column)
            if stat is None or _is_null(value):
                continue
            stat[0] += 1
            mask = stat[1]
            if mask:
                matched = 0
                for bit, typename in enumerate(_TYPE_ORDER):
                    if not mask & (1 << bit):
                        continue
                    # Implications _value_matches_type guarantees:
                    # an int value is a number, and a str value
                    # is a string (every format) -- re-judging
                    # those per cell tripled the calls on an
                    # integer CSV column.
                    if typename == "number" and matched & 0b00010:
                        matched |= 1 << bit
                        continue
                    if typename == "string" \
                            and isinstance(value, str):
                        matched |= 1 << bit
                        continue
                    if _value_matches_type(value, typename, fmt):
                        matched |= 1 << bit
                    else:
                        mask &= ~(1 << bit)
                stat[1] = mask
    no_nulls, column_types = [], {}
    for column in columns:
        count, mask = stats[column]
        if count == len(rows):
            no_nulls.append(column)
        if count:
            for bit, typename in enumerate(_TYPE_ORDER):
                if mask & (1 << bit):
                    column_types[column] = typename
                    break
    return no_nulls, column_types


def _read_artifact_text(artifact: str) -> str:
    """Decode like the checks do (checks._read_text): BOM-honouring
    UTF-8/16/32, strict. Scaffolding used utf-8-sig only, so a
    UTF-16 Excel CSV that the data check accepts could not be
    scaffolded at all. Callers enforce the 16MB cap first."""
    from .checks import _read_text
    return _read_text(artifact, strict=True)


def _csv_header_line(text: str, columns: list):
    """The verbatim header line to pin, or None. The parser skips
    blank (empty or whitespace-only) lines before the header, so
    the header is the first non-blank line, not necessarily line 1
    (leading blanks used to
    silently drop the pin). A header whose quoted field embeds a
    newline has no single verbatim line: pinning its first physical
    line would pin a fragment, so skip the pin instead."""
    import csv as _csv
    import io as _io
    for raw in _io.StringIO(text, newline=""):
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        header = line.strip()
        if len(header) < 8 or any(
                (ord(c) < 32 and c != "\t") or 127 <= ord(c) <= 159
                for c in header):
            return None
        try:
            record = next(_csv.reader([line], strict=True))
        except _csv.Error:
            return None
        if [field.strip() for field in record] != list(columns):
            return None
        return header
    return None


# Standalone decode for generated recount scripts: same BOM rules
# as checks._read_text (UTF-32 BOMs share a prefix with UTF-16LE,
# test longest first), without importing showproof — the claim must
# recount on a machine that may not have it installed.
_RECOUNT_DECODE = (
    "import codecs,sys; raw=open(sys.argv[1],'rb').read(); "
    "enc=next((e for b,e in ((codecs.BOM_UTF32_LE,'utf-32'),"
    "(codecs.BOM_UTF32_BE,'utf-32'),(codecs.BOM_UTF16_LE,'utf-16'),"
    "(codecs.BOM_UTF16_BE,'utf-16'),(codecs.BOM_UTF8,'utf-8-sig')) "
    "if raw.startswith(b)),'utf-8'); text=raw.decode(enc)")

# Canonical row form for the distinct-row floor, shared verbatim
# between scaffold (exec'd below) and the generated recount
# script, so the two counters cannot drift apart. Distinct must
# be semantic, not syntactic: 50 copies of one record respelled
# ("1,person1" / "01,person1 " / "001,PERSON1", JSON 1 vs 1.0
# vs "1", null vs "" vs "NA", a date vs its midnight datetime)
# counted as 50 distinct rows and PASSed every scaffolded check
# while the dataset was gutted to a single record. Case,
# whitespace runs, leading zeros, numeric/bool/date spellings
# (basic/week/ordinal dates, one instant in any offset),
# null spellings, invisible padding, NFC/NFKC twins and
# homoglyph respellings therefore
# canonicalize together; the floor is computed from the same
# canonical count, so a legit dataset whose rows differ only
# that way still passes its own claim (with a lower floor).
_ROW_CANON_SRC = r'''
import datetime as _dt, decimal as _dec, math as _math, re as _re
import unicodedata as _ud
_canon_int_re = _re.compile(r"[+-]?[0-9]+")
_canon_float_re = _re.compile(
    r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
# Grouped numerals are the same number respelled ("1,000" /
# "1 000" in an export, "1_000" in a code-shaped dataset):
# strict 3-digit groups for comma/space, underscore between
# digits. A decimal comma ("1,5") is not a group and stays a
# string, as do hex/currency/percent spellings.
_canon_grouped_re = _re.compile(
    r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]*)?"
    r"(?:[eE][+-]?[0-9]+)?"
    r"|[+-]?[0-9]{1,3}(?: [0-9]{3})+(?:\.[0-9]*)?"
    r"(?:[eE][+-]?[0-9]+)?"
    r"|[+-]?[0-9](?:_?[0-9])*(?:\.[0-9](?:_?[0-9])*)?"
    r"(?:[eE][+-]?[0-9](?:_?[0-9])*)?")
_canon_date_re = _re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}(?=[Tt ]|$)"
    r"|[0-9]{4}-[Ww][0-9]{2}-[0-9](?=[Tt ]|$)"
    r"|[0-9]{4}-[0-9]{3}(?=[Tt ]|$)")
_canon_ansi_re = _re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|[@-Z\\-_])")
# Lookalike fold mirrors checks._CONFUSABLES (parallel strings:
# keys, then the ASCII letter each reads as; keep in step -- a
# test folds every entry). NFKC alone left Cyrillic/Greek
# homoglyphs, small caps and squared letters distinct, so one
# record respelled with a Cyrillic o counted as a new row.
_canon_conf = str.maketrans(dict(zip(
    "ſɑɢɪɴʀʏʙʜʟΑΒΕΖΗΙΚΜΝΟΡΤΧαεικνορτυχϲЅІЈАВЕКМНОРСТХаеорсухѕіјҺһԁՍՕհոսօᎠᎢᎪᎳᏚᴀᴄᴅᴇᴊᴋᴍᴏᴘᴛᴜᴠᴡᴢᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁᵂ‐‑⁄−∕ⱽⲀⲁⲂⲈⲉⲎⲒⲓⲔⲕⲘⲙⲚⲛⲞⲟⲢⲣⲤⲥⲦⲧꓢꜰꜱ🄰🄱🄲🄳🄴🄵🄶🄷🄸🄹🄺🄻🄼🄽🄾🄿🅀🅁🅂🅃🅄🅅🅆🅇🅈🅉🅐🅑🅒🅓🅔🅕🅖🅗🅘🅙🅚🅛🅜🅝🅞🅟🅠🅡🅢🅣🅤🅥🅦🅧🅨🅩🅰🅱🅲🅳🅴🅵🅶🅷🅸🅹🅺🅻🅼🅽🅾🅿🆀🆁🆂🆃🆄🆅🆆🆇🆈🆉ˍ˳˽‗‾ˉ·∙・", "saGINRYBHLABEZHIKMNOPTXaeikvoptuxcSIJABEKMHOPCTXaeopcyxsijHhdUOhnuoDTAWSACDEJKMOPTUVWZABDEGHIJKLMNOPRTUW--/-/VAaBEeHIiKkMmNnOoPpCcTtSFSABCDEFGHIJKLMNOPQRSTUVWXYZABCDEFGHIJKLMNOPQRSTUVWXYZABCDEFGHIJKLMNOPQRSTUVWXYZ______...")))
# Default-ignorable / enclosing decoration (mirrors the
# invisible set the text search strips, plus enclosing marks):
# a variation selector or keycap on a cell renders as the same
# record, so it must not mint a distinct row either.
_canon_invisible_re = _re.compile(
    "[\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164"
    "\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\u0488\u0489\u20d0-\u20f1"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]")
def _canon_fold(s):
    if "\x1b" in s:
        s = _canon_ansi_re.sub("", s)
    if s.isascii():
        return s
    # Confusables on both sides of NFKC: it folds some keys
    # away first (lunate sigma to sigma) and produces others
    # (fullwidth to ASCII, squared letters stay).
    s = _ud.normalize(
        "NFKC", s.translate(_canon_conf)).translate(_canon_conf)
    s = _canon_invisible_re.sub("", s)
    out = []
    for c in s:
        cat = _ud.category(c)
        # Private-use/unassigned/surrogate codepoints and emoji
        # skin-tone modifiers render as tofu/nothing outside a
        # private agreement (checks._char_weight and
        # _canon_visible already call them invisible): padding
        # copies of one record with them minted distinct rows.
        if cat in ("Cf", "Cc", "Co", "Cn", "Cs") \
                or "\U0001f3fb" <= c <= "\U0001f3ff":
            continue
        if c == "\u2800":
            out.append(" ")
        elif cat == "Nd":
            out.append(str(_ud.digit(c)))
        else:
            out.append(c)
    return "".join(out)
def _canon_visible(s):
    # Mirrors checks._has_visible_chars: ANSI escapes, whitespace,
    # control/format/combining-only and blank-rendering padding
    # are not content, so an invisible-only line is blank in the
    # recount exactly as in the parser (counting it made the
    # recount disagree with the data check on row floors, and a
    # JSONL invisible blank crashed the recount outright -- the
    # scaffolded claim FAILed its own artifact).
    if "\x1b" in s:
        s = _canon_ansi_re.sub("", s)
    for c in s:
        if c.isspace() or c == "\u2800" \
                or "\U0001f3fb" <= c <= "\U0001f3ff":
            continue
        if _canon_invisible_re.match(c):
            continue
        if _ud.category(c) in ("Mn", "Me", "Mc", "Cf", "Cc",
                                "Co", "Cn", "Cs"):
            continue
        return True
    return False
_canon_key_cache = {}
_canon_order_cache = {}
def _canon_key(k):
    # Column names repeat per row; the strip/fold/split/casefold
    # walk per occurrence dominated distinct counting on a
    # 20k-row dataset. Bounded: a key-per-row JSON still pays
    # the walk, it just does not retain every key.
    if isinstance(k, str):
        hit = _canon_key_cache.get(k)
        if hit is not None:
            return hit
    parts = _canon_fold(str(k).strip()).split()
    result = (parts[0] if len(parts) == 1
              else " ".join(parts)).casefold() if parts else ""
    if isinstance(k, str) and len(k) <= 256:
        if len(_canon_key_cache) > 4096:
            _canon_key_cache.clear()
        _canon_key_cache[k] = result
    return result
def _canon_num_text(s):
    # Exact canonical form, never Decimal.normalize(): that
    # applies the 28-digit context precision, so two distinct
    # high-precision decimals differing past digit 28 collapsed
    # to one canonical row -- a dataset of 50 such rows floored
    # at 1 distinct and could be gutted to a single record.
    try:
        d = _dec.Decimal(s)
    except Exception:
        return None
    if not d:
        return "0"
    sign, digits, exp = d.as_tuple()
    digits = list(digits)
    while digits and digits[-1] == 0:
        digits.pop()
        exp += 1
    text = "".join(str(x) for x in digits)
    adjusted = exp + len(text) - 1
    prefix = "-" if sign else ""
    if -400 < adjusted < 400:
        if exp >= 0:
            return prefix + text + "0" * exp
        point = len(text) + exp
        if point > 0:
            return prefix + text[:point] + "." + text[point:]
        return prefix + "0." + "0" * (-point) + text
    mantissa = text[0] + ("." + text[1:] if len(text) > 1 else "")
    return f"{prefix}{mantissa}E{adjusted:+d}"
def _canon_date(s):
    # Every ISO spelling of one day/instant canonicalizes
    # together: extended/basic/week/ordinal dates, a midnight
    # datetime in any offset spelling (Z, +00:00, or shifted
    # +01:00) is the date, and aware datetimes normalize to
    # UTC so one instant respelled per offset counts once.
    # Naive datetimes keep their wall time (no zone to convert).
    # Python 3.11 widened fromisoformat (basic YYYYMMDD, week
    # dates, basic times/offsets, any fractional digits); the
    # 3.10 floor rejects those spellings, so "20260102" counted
    # as a number there and a date on 3.12 (mirrors the same
    # normalization in checks._value_matches_type). Rewrite the
    # 3.11+ spellings to extended form first; invalid values
    # still fail the parses below and return None.
    week = _re.match(r"([0-9]{4})-W([0-9]{2})(?:-([0-9]))?"
                     r"(?=$|[Tt ])", s)
    if week:
        try:
            s = _dt.date.fromisocalendar(
                int(week.group(1)), int(week.group(2)),
                int(week.group(3) or 1)).isoformat() \
                + s[week.end():]
        except ValueError:
            return None
    basic = _re.match(r"([0-9]{4})([0-9]{2})([0-9]{2})"
                      r"(?=$|[Tt ])", s)
    if basic:
        s = (basic.group(1) + "-" + basic.group(2) + "-"
             + basic.group(3) + s[basic.end():])
    s = _re.sub(r"([Tt ])([0-9]{2})([0-9]{2})([0-9]{2})?"
                r"(?=$|[.,]|[+-]|[Zz])",
                lambda m: (m.group(1) + m.group(2) + ":"
                           + m.group(3)
                           + (":" + m.group(4)
                              if m.group(4) else "")),
                s, count=1)
    s = _re.sub(r"[.,]([0-9]+)",
                lambda m: "." + (m.group(1) + "000000")[:6],
                s, count=1)
    if _re.search(r"[Tt ][0-9]", s):
        s = _re.sub(r"([+-][0-9]{2})$", r"\1:00", s)
        s = _re.sub(r"([+-][0-9]{2})([0-9]{2})$", r"\1:\2", s)
    try:
        return _dt.date.fromisoformat(s).isoformat()
    except ValueError:
        pass
    m = _re.match(r"([0-9]{4})-([0-9]{3})(.*)$", s, _re.S)
    if m and (not m.group(3) or m.group(3)[0] in "Tt "):
        try:
            base = _dt.date(int(m.group(1)), 1, 1) \
                + _dt.timedelta(days=int(m.group(2)) - 1)
        except (ValueError, OverflowError):
            return None
        if base.year != int(m.group(1)):
            return None
        if not m.group(3):
            return base.isoformat()
        s = base.isoformat() + m.group(3)
    try:
        t = _dt.datetime.fromisoformat(
            s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s)
    except ValueError:
        return None
    if t.tzinfo is not None:
        t = t.astimezone(_dt.timezone.utc).replace(tzinfo=None)
        if not (t.hour or t.minute or t.second or t.microsecond):
            return t.date().isoformat()
        return t.isoformat() + "+00:00"
    if not (t.hour or t.minute or t.second or t.microsecond):
        return t.date().isoformat()
    return t.isoformat()
def _canon(v):
    if v is None:
        return ("null",)
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, int):
        return ("num", str(v))
    if isinstance(v, float):
        if _math.isnan(v):
            return ("null",)
        if _math.isinf(v):
            return ("num", "inf" if v > 0 else "-inf")
        # Decimal(repr) like the string path: 1e16 the float and
        # "10000000000000000" the string are one number (the old
        # abs() < 1e16 guard left repr "1e+16" distinct).
        return ("num", _canon_num_text(repr(v)))
    if isinstance(v, dict):
        # Wide rows share one key tuple: sorting every row's
        # items is rows x cols log cols (a 60k-column JSON
        # dataset re-sorted the same schema per row). Cache
        # the canon-key order per key tuple; duplicate canon
        # keys ({"A": 1, "a": 2}) keep the tuple sort, whose
        # value tiebreak is part of the canonical form.
        if len(v) >= 32:
            keys = tuple(v.keys())
            cached = _canon_order_cache.get(keys)
            if cached is None:
                canon_keys = tuple(_canon_key(k) for k in keys)
                if len(set(canon_keys)) == len(canon_keys):
                    cached = (tuple(sorted(
                        range(len(keys)),
                        key=canon_keys.__getitem__)), canon_keys)
                else:
                    cached = False
                if len(_canon_order_cache) > 8:
                    _canon_order_cache.clear()
                _canon_order_cache[keys] = cached
            if cached:
                order, canon_keys = cached
                return ("dict", tuple(
                    (canon_keys[i], value) for i in order
                    for value in (_canon(v[keys[i]]),)
                    if value != ("null",)))
        items = [(_canon_key(k), _canon(x)) for k, x in v.items()]
        return ("dict", tuple(sorted(
            item for item in items if item[1] != ("null",))))
    if isinstance(v, (list, tuple)):
        items = [_canon(x) for x in v]
        while items and items[-1] == ("null",):
            items.pop()
        return ("list", tuple(items))
    parts = _canon_fold(str(v).strip()).split()
    s = parts[0] if len(parts) == 1 else " ".join(parts)
    low = s.casefold()
    if low in ("", "null", "none", "na", "n/a", "nan", "nil"):
        return ("null",)
    if low in ("true", "false"):
        return ("bool", low == "true")
    if low in ("inf", "+inf", "infinity", "+infinity"):
        return ("num", "inf")
    if low in ("-inf", "-infinity"):
        return ("num", "-inf")
    # Numeric/date shapes start with a digit, sign or dot; an
    # ordinary word cell paid both fullmatch regexes (and the
    # date match) to learn it is a string.
    if not s or not ("0" <= s[0] <= "9" or s[0] in "+-."):
        return ("str", low)
    if _canon_date_re.match(s):
        day = _canon_date(s)
        if day is not None:
            return ("date", day)
    if _canon_int_re.fullmatch(s):
        digits = s.lstrip("+-").lstrip("0")
        if not digits:
            return ("num", "0")
        return ("num", ("-" if s.startswith("-") else "") + digits)
    if _canon_float_re.fullmatch(s):
        num = _canon_num_text(s)
        if num is not None:
            return ("num", num)
    if ("," in s or "_" in s or " " in s) \
            and _canon_grouped_re.fullmatch(s):
        num = _canon_num_text(
            s.replace(",", "").replace("_", "").replace(" ", ""))
        if num is not None:
            return ("num", num)
    return ("str", low)
'''
_canon_namespace: dict = {}
exec(_ROW_CANON_SRC, _canon_namespace)  # own constant, parity by construction
_canon_value = _canon_namespace["_canon"]
_canon_key = _canon_namespace["_canon_key"]


def _recount_script(fmt: str, min_rows: int,
                    min_distinct: int = 1,
                    columns: list | None = None) -> str:
    """Independent row recount, mirroring the data parser's row
    definition exactly — a recount that counts what the parser
    skips is a second reader that can be padded into a PASS:

    - CSV: blank lines (empty, or a single field with no visible
      characters) are not rows (counting them let dropped rows be
      replaced by blank lines); an all-empty ",," record IS a row.
      strict=True and a raised field-size limit match the parser,
      so a long text field recounts instead of crashing.
    - JSONL: blank lines (invisible-only ones included, as the
      parser treats them) are not rows, and lines end at
      \\n/\\r\\n/\\r only (splitlines would also break on U+2028
      inside a string and inflate the count).
    - JSON: the first rows/data/records key holding a list, even
      an empty one — `or` fallthrough counted a different list
      than the parser (which rejects ambiguous wrappers).
    All formats decode BOM-marked UTF-16/32 like the check does;
    plain open() crashed/miscounted on a UTF-16 export.

    The recount also floors DISTINCT rows (80% of the scaffolded
    distinct count): row count/types/no-nulls all PASS when 50
    distinct records are replaced by 50 copies of the first one,
    which is the dataset gutted while keeping its shape. Distinct
    is canonical (_ROW_CANON_SRC), so respelled copies of one
    record count once. Rows are hashed, so the distinct set
    stays bounded on a 16MB file.

    And it pins the SCHEMA (a digest of the canonical column
    names: ordered for CSV, where position is meaning; a set for
    JSON/JSONL, where key order is not): the data check's
    `columns` is a subset claim, so adding a junk column -- or
    reordering a short CSV header the verbatim pin skips --
    PASSed every scaffolded check while the schema a positional
    or strict consumer reads had changed. The digest keeps a
    60k-column schema out of the claim text."""
    recount = {
        "csv": ("import csv,hashlib,io; "
                "csv.field_size_limit(max(131072,len(text))); "
                "records=[r for r in csv.reader("
                "io.StringIO(text,newline=''),strict=True) "
                "if r and not (len(r)==1 and r[0] "
                "and not _canon_visible(r[0]))]; "
                "cols=[_canon_key(c) for c in records[0]] "
                "if records else []; rows=records[1:]; "
                "n=len(rows); "
                "d=len({hashlib.sha256(repr(_canon(r)).encode())"
                ".digest() for r in rows})"),
        "jsonl": ("import hashlib,io,json; "
                  "rows=[json.loads(line) for line in "
                  "io.StringIO(text,newline='') "
                  "if _canon_visible(line)]; "
                  "cols=sorted({_canon_key(k) for r in rows "
                  "if isinstance(r,dict) for k in r}); "
                  "n=len(rows); "
                  "d=len({hashlib.sha256(repr(_canon(r)).encode())"
                  ".digest() for r in rows})"),
        "json": ("import hashlib,json; d=json.loads(text); "
                 "rows=d if isinstance(d,list) else "
                 "next((d[k] for k in ('rows','data','records') "
                 "if isinstance(d.get(k),list)),[]) "
                 "if isinstance(d,dict) else []; "
                 "cols=sorted({_canon_key(k) for r in rows "
                 "if isinstance(r,dict) for k in r}); "
                 "n=len(rows); "
                 "d=len({hashlib.sha256(repr(_canon(r)).encode())"
                 ".digest() for r in rows})"),
    }[fmt]
    if columns is None:
        schema = "True"
    else:
        keys = [_canon_key(column) for column in columns]
        if fmt != "csv":
            keys = sorted(set(keys))
        digest = hashlib.sha256(repr(keys).encode()).hexdigest()
        schema = (f"hashlib.sha256(repr(cols).encode())"
                  f".hexdigest()=='{digest}'")
    return (_RECOUNT_DECODE + "\n" + _ROW_CANON_SRC + recount
            + f"; schema={schema}; "
              f"print(n, 'rows, at least {min_rows} rows required;', "
              f"d, 'distinct rows, at least {min_distinct} distinct "
              f"required;', 'schema matches scaffolded columns' "
              f"if schema else 'schema DIFFERS from scaffolded "
              f"columns'); "
              f"sys.exit(0 if n >= {min_rows} "
              f"and d >= {min_distinct} and schema else 1)")


def _data_checks(artifact: str, rel: str, size: int, ext: str,
                 fmt: str | None = None) -> list:
    from .checks import _mask_secret_shaped_text, _parse_data_rows
    fmt = fmt or {".csv": "csv", ".jsonl": "jsonl",
                  ".ndjson": "jsonl", ".json": "json"}[ext]
    if size > 16 * 1024 * 1024:
        raise ScaffoldError(
            f"{artifact} is over the 16MB data verification cap; "
            f"scaffold from a sample or split the dataset")
    try:
        text = _read_artifact_text(artifact)
    except (OSError, UnicodeDecodeError) as exc:
        raise ScaffoldError(f"cannot read {artifact} as {fmt}: {exc}") \
            from exc
    if fmt == "csv":
        # JSONL renamed .csv parses as a two-column CSV whose
        # "columns" are JSON fragments, and scaffolded a PASS.
        # Extension lies are refused for media/documents; same here.
        for line in text.splitlines():
            if not line.strip():
                continue
            if line.lstrip().startswith("{"):
                try:
                    if isinstance(json.loads(line), dict):
                        raise ScaffoldError(
                            f"{artifact} is JSON objects, not CSV; "
                            f"rename it .jsonl (or .json) so the "
                            f"claim proves the real format")
                except json.JSONDecodeError:
                    pass
            break
    rows, columns, failures = _parse_data_rows(fmt, text)
    if failures:
        raise ScaffoldError(
            f"{artifact} does not parse as {fmt}: {failures[0]}")
    if not rows or not columns:
        raise ScaffoldError(
            f"{artifact} has {len(rows)} row(s) and "
            f"{len(columns)} column(s); an empty dataset is not "
            f"proof of anything")
    if fmt == "csv" and len(columns) == 1:
        # A semicolon/tab/pipe-delimited file renamed .csv parses
        # as ONE literal column ("id;name") and scaffolded a PASS
        # proving that column, not the dataset a reader sees.
        # The data check honestly proves only the literal column
        # a hand-written claim names, but scaffolding must not
        # launder a delimiter lie into a schema. Consistent
        # delimiter count in header and every row is the tell; a
        # genuine one-column text file (sentences with varying
        # semicolons) still scaffolds.
        for delim, label in (("\t", "tab"), (";", "semicolon"),
                             ("|", "pipe")):
            parts = columns[0].split(delim)
            if len(parts) < 2 or not all(
                    part.strip() for part in parts):
                continue
            if all(str(row[columns[0]]).count(delim)
                   == len(parts) - 1 for row in rows):
                raise ScaffoldError(
                    f"{artifact} looks {label}-delimited, not "
                    f"comma CSV (its one parsed column is the "
                    f"whole {label}-joined header); convert it "
                    f"to comma CSV, then scaffold, so the claim "
                    f"proves the real columns")
    if any(_looks_secret(str(column))
           or _mask_secret_shaped_text(str(column)) != str(column)
           for column in columns):
        # Column names are copied verbatim into the data check
        # (columns/no_nulls_in/column_types); a credential (or an
        # SSN/card/email) used as a column name would leak into
        # every shared claim, and there is no redacted spelling
        # that still proves the schema. The value is never echoed.
        raise ScaffoldError(
            f"{artifact} has a credential- or PII-shaped column "
            f"name; claims get shared and must name the columns "
            f"-- rename the column without the secret, then "
            f"scaffold, and rotate it if it was real")
    no_nulls, column_types = _column_stats(rows, columns, fmt)
    if not column_types:
        # Rows and columns exist but every value is null: the
        # shape of a dataset with none of the content. It used to
        # scaffold a lint-clean 78/100 PASS (500 padded ",,," rows
        # clear the size floor too). Refuse like the empty case.
        raise ScaffoldError(
            f"{artifact} has {len(rows)} row(s) but every value is "
            f"null; an all-null dataset is not proof of anything")
    check = {"type": "data",
             "name": "dataset scaffolded columns/types/rows; "
                     "no placeholder cells",
             "path": rel, "min_rows": len(rows), "columns": columns,
             # Absolute gate, not fitted: placeholder cells parse
             # and type-check as strings, so without this a
             # template dataset scaffolded a clean PASS with no
             # REPLACE_ME anywhere in the claim to warn on.
             "not_contains": list(_PLACEHOLDER_GATE)}
    if fmt == "json":
        check["format"] = "json"
    if no_nulls:
        check["no_nulls_in"] = no_nulls
    if column_types:
        check["column_types"] = column_types
    checks = [check, _file_check(rel, size, "data file")]
    if fmt == "csv":
        header = _csv_header_line(text, columns)
        if header and _looks_secret(header):
            header = None
        if header and _placeholderish(header):
            # Pinning a placeholder header would keep the claim
            # lint-red after the header is fixed; the data check's
            # not_contains gate already fails it until then.
            header = None
        if header:
            checks.append(
                {"type": "text",
                 "name": "header row verbatim schema",
                 "path": rel, "contains": header})
    distinct = len({repr(_canon_value(row)) for row in rows})
    # Exact for tiny distinct counts, 80% slack beyond that (the
    # size/length floor rule): a re-export that normalizes a few
    # rows together passes, one row duplicated to pad the count
    # does not.
    distinct_floor = distinct if distinct <= 4 \
        else max(1, int(distinct * 0.8))
    script = _recount_script(fmt, len(rows), distinct_floor,
                             columns)
    checks.append(
        {"type": "command",
         "name": "recount: row/distinct floors + schema",
         "command": ["python3", "-c", script, rel],
         "stdout_contains": [
             f"at least {len(rows)} rows required",
             f"at least {distinct_floor} distinct required",
             "schema matches scaffolded columns"]})
    return checks


def _escape_json_key(key) -> str:
    """A literal JSON key as a json-check dot-path segment.

    The check splits keys on unescaped dots, so pinning a literal
    "a.b" key (or "a\\.b", or a trailing backslash) verbatim
    addressed a nested path that does not exist: the scaffolded
    claim FAILed on its own artifact. Escape backslashes first,
    then dots — the spelling _split_json_key decodes."""
    return str(key).replace("\\", "\\\\").replace(".", "\\.")


def _json_node_count(data) -> int:
    """Total dict keys + list items, recursively (iterative: the
    artifact may nest as deep as json.loads survived)."""
    count, stack = 0, [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            count += len(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            count += len(node)
            stack.extend(node)
    return count


def _json_checks(artifact: str, rel: str, size: int) -> tuple:
    if size > 16 * 1024 * 1024:
        raise ScaffoldError(
            f"{artifact} is over the 16MB json verification cap")
    def _reject_constant(name):
        # NaN/Infinity are not JSON; the json check rejects them
        # in evidence, so scaffolding around them wrote a claim
        # that could never pass on this artifact.
        raise ValueError(f"non-JSON constant {name}")
    def _finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError(f"number {text} overflows to infinity")
        return value
    try:
        data = json.loads(_read_artifact_text(artifact),
                          parse_constant=_reject_constant,
                          parse_float=_finite_float)
    except (OSError, UnicodeDecodeError, ValueError,
            RecursionError) as exc:
        # ValueError covers JSONDecodeError and the int-digit cap
        # (a 5000-digit number); deep nesting is RecursionError.
        # Both used to escape as bare crashes, not ScaffoldError.
        raise ScaffoldError(f"{artifact} is not valid JSON: {exc}") \
            from exc
    # A list of objects is a dataset: the data check proves more.
    if isinstance(data, list) and data and all(
            isinstance(item, dict) for item in data):
        return "data", _data_checks(artifact, rel, size, ".json",
                                     fmt="json")
    checks = []
    if isinstance(data, dict):
        # Pin up to three scalar values exactly; secret-looking keys
        # and long strings are never copied into a shareable claim.
        pinned = 0
        for key, value in data.items():
            if pinned >= 3:
                break
            if _secret_key(key):
                continue
            if isinstance(value, bool) or isinstance(value, int) or (
                    isinstance(value, float)
                    and math.isfinite(value)) or (
                    isinstance(value, str) and 0 < len(value) <= 120
                    and not _placeholderish(value)
                    and not _looks_secret_or_pii(value)):
                # Non-finite floats (NaN/Infinity, which json.loads
                # accepts) are never pinned: the claim loader
                # rejects them, so the scaffold crashed instead of
                # falling back to an exists pin. Secret-looking
                # strings are not copied into the claim either.
                # A placeholder value is never pinned as the
                # expected content; the not_contains gate below
                # fails the claim until it is replaced.
                checks.append(
                    {"type": "json",
                     "name": f"{key!r} equals scaffolded value",
                     "path": rel, "key": _escape_json_key(key),
                     "equals": value})
                pinned += 1
        if not checks:
            # No top-level scalar: pin scalars one level down via
            # dot-path keys ({"config": {"x": 1}} -> config.x == 1)
            # before settling for exists pins, which lint rightly
            # flags as asserting no value. Literal dots/backslashes
            # in either segment are escaped, not skipped.
            for key, value in data.items():
                if len(checks) >= 3 or not isinstance(value, dict) \
                        or _secret_key(key):
                    continue
                for sub_key, sub in value.items():
                    if len(checks) >= 3 or _secret_key(sub_key):
                        continue
                    if isinstance(sub, bool) \
                            or isinstance(sub, int) or (
                            isinstance(sub, float)
                            and math.isfinite(sub)) or (
                            isinstance(sub, str)
                            and 0 < len(sub) <= 120
                            and not _placeholderish(sub)
                            and not _looks_secret_or_pii(sub)):
                        checks.append(
                            {"type": "json",
                             "name": f"{key!r}.{sub_key!r} equals scaffolded value",
                             "path": rel,
                             "key": f"{_escape_json_key(key)}."
                                    f"{_escape_json_key(sub_key)}",
                             "equals": sub})
        if not checks:
            # No pinnable scalar: prove the claimed keys exist —
            # but only keys carrying something. {"a": null,
            # "b": ""} used to scaffold exists-pins and PASS;
            # an all-empty object is the JSON stub.
            keys = [k for k, v in data.items()
                    if not _secret_key(k)
                    and v is not None and v != "" and v != []
                    and v != {}]
            for key in keys[:3]:
                checks.append(
                    {"type": "json",
                     "name": f"{key!r} present",
                     "path": rel, "key": _escape_json_key(key),
                     "exists": True})
    elif isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, bool) or isinstance(first, int) or (
                isinstance(first, float)
                and math.isfinite(first)) or (
                isinstance(first, str) and first
                and not _placeholderish(first)
                and not _looks_secret_or_pii(first)):
            checks.append(
                {"type": "json",
                 "name": "list contains scaffolded first element",
                 "path": rel, "contains": first})
    if not checks:
        raise ScaffoldError(
            f"{artifact} is valid JSON but carries no pinnable "
            f"content (empty, all-empty values, placeholder values, "
            f"or all secret-looking keys); write the claim by hand "
            f"so a human chooses what to assert")
    # Absolute placeholder gate on the first json check (raw-text
    # substring, see checks._check_json): a REPLACE_ME anywhere in
    # the payload fails until replaced, even in a key too deep or
    # too secret-looking to pin.
    checks[0]["not_contains"] = list(_PLACEHOLDER_GATE)
    checks.append(_file_check(rel, size, "json file"))
    # Structure recount, not a second size recount: the pins cover
    # at most three values, so deleting every other key/item and
    # padding the file back to size with whitespace PASSed. Floor
    # the total key/item count (growth passes, gutting fails —
    # the min_rows/min_members rule), counted recursively so a
    # nested object cannot be emptied either.
    nodes = _json_node_count(data)
    script = (_RECOUNT_DECODE
              + "; import json; stack=[json.loads(text)]; n=0\n"
                "while stack:\n"
                " node=stack.pop()\n"
                " if isinstance(node,dict):\n"
                "  n+=len(node); stack.extend(node.values())\n"
                " elif isinstance(node,list):\n"
                "  n+=len(node); stack.extend(node)\n"
              + f"print(n, 'structure nodes, at least {nodes} "
                f"required'); sys.exit(0 if n >= {nodes} else 1)")
    checks.append(
        {"type": "command",
         "name": "structure recount: keys/items not gutted",
         "command": ["python3", "-c", script, rel],
         "stdout_contains": f"at least {nodes} required",
         "timeout": 60})
    return "json", checks


_HIDDEN_MARKUP_RE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|"
    r"<[^>]+\bhidden\b|type\s*=\s*[\"']hidden[\"']", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]{1,200}>")


def _unique_visible_length(text: str) -> int:
    """Unique-content length as the document check counts it
    (repeated long sentences/lines once), for fitting the
    scaffolded min_length floor to what the check will measure."""
    from .checks import _unique_content_length
    return _unique_content_length(text)[0]


def _visible_text(text: str) -> str:
    """Text a reader would actually see, for needle/length fitting.

    Markdown/text extraction is raw, so an HTML comment or a
    display:none div extracted as "content" and scaffolded a
    lint-clean PASS pinning the hidden line as its needle.
    Comments are stripped and hidden-markup lines dropped before
    anything is measured; a comment-only document then has no
    needles and is refused like a blank one."""
    # Linear comment strip: a regex over unclosed "<!--" repeats
    # rescans to end-of-text per opener (quadratic on a 16MB file
    # of them). An unclosed comment hides the rest, as in HTML.
    parts, pos = [], 0
    while True:
        start = text.find("<!--", pos)
        if start == -1:
            parts.append(text[pos:])
            break
        end = text.find("-->", start + 4)
        parts.append(text[pos:start])
        if end == -1:
            break
        pos = end + 3
    text = "".join(parts)
    # Whole-text gate: no hidden-markup core anywhere means no
    # line can match, so the per-line regex (30k searches on a
    # long report) is skipped. İ/ı/K/ſ text pays it as before.
    if text.isascii() or not any(
            ch in text for ch in _IGNORECASE_SPECIALS):
        lowered = text.lower()
        if not any(core in lowered for core in
                   ("display", "visibility", "<", "type")):
            return "\n".join(text.splitlines())
    return "\n".join(
        line for line in text.splitlines()
        if not _HIDDEN_MARKUP_RE.search(line))


def _trivial_needle(candidate: str) -> bool:
    """A line any stub could contain: rules/dashes/dots, one or
    two repeated characters ("aaaaaaaaaaaa bbbbbbbbbbbb"), or a
    short unit tiled ("the the the ...", "123456789012 1234...").
    Length alone called these distinctive, so a document of
    repeated filler scaffolded a PASS pinning the filler."""
    alnum = {c for c in candidate if c.isalnum()}
    if len(alnum) <= 3:
        return True
    lowered = candidate.lower()
    for period in range(1, 21):
        if len(lowered) > period * 2:
            # Case-insensitive, with a couple of mismatches
            # allowed for a capital first letter / final period
            # ("The the the ... the.").
            mismatches = sum(
                lowered[i] != lowered[i % period]
                for i in range(len(lowered)))
            if mismatches <= max(1, len(lowered) // 16):
                return True
    return False


_needle_points = None


def _document_needles(text: str, _visible: str | None = None) -> list:
    """Distinctive lines to pin: headings first, then long lines.
    Needles are copied into the claim, so keep them short and
    single-line; a needle a stub could contain proves nothing.
    Placeholder (REPLACE_ME) and hidden-markup lines are never
    pinned: pinning them would keep the claim red after the
    artifact is fixed, and the not_contains gate already fails
    it until then. Stock headings/boilerplate (Introduction,
    Executive Summary, Table of Contents -- strength's
    _needle_points <= 1.0, the same calibration lint warns on)
    never fill the slots ahead of distinctive body lines: three
    of them used to crowd the body out, so the generated claim
    lint-warned stock-needle + size-only beside its size floor
    and size recount while still scoring moderate. They may
    fill a spare slot beside a distinctive needle (section
    structure is real, if weak, evidence); with no distinctive
    line at all there are no needles, and the caller refuses
    like a trivial-only document instead of emitting that
    warned, moderate-scored shape."""
    # Only three needles are ever picked, so the expensive
    # per-line verdicts (placeholder / secret shape, ~100us a
    # line) are deferred to candidate examination: judging all
    # 30k lines of a report to pin three of them dominated
    # scaffolding (~3-8s). Collection keeps the cheap filters
    # (control/format, markup) and buckets distinct
    # (stored line, full line) occurrences by stored length, in
    # occurrence order. A stored line becomes a candidate at
    # its first occurrence whose full line is placeholder- and
    # secret-clean -- exactly the order the old collect-then-
    # sort produced (length descending, then first passing
    # occurrence) -- and examination stops at three needles, so
    # a clean document pays those verdicts for a handful of
    # lines. A document whose every line is secret/placeholder
    # still pays for all of them, as before.
    headings = []
    buckets: dict = {}   # stored length -> [(stored, full|None)]
    variants: dict = {}  # stored -> {full|None} already bucketed
    visible = _visible_text(text) if _visible is None else _visible
    # Whole-text gates for the per-line regexes: one C scan
    # settles whether any line can match at all.
    has_control = bool(_LINE_CONTROL_GATE_RE.search(visible))
    has_markup = "<" in visible
    for raw in visible.splitlines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            headings.append(stripped.lstrip("#").strip())
        # Needles must match the extracted text verbatim: _clean
        # rewrote tabs to spaces, so a tabbed line scaffolded a
        # claim that failed its own artifact. Keep the line as-is
        # (tabs included); skip lines carrying other controls or
        # bidi/format chars instead of mutating or copying them
        # into the claim.
        if has_control and _CONTROL_OR_FORMAT_RE.search(raw):
            continue
        line = stripped.strip("#").strip()
        if has_markup and _HTML_TAG_RE.search(line):
            # Markup lines are not pinned verbatim (the needle
            # would prove the tags, not the text) and stripping
            # tags could invent a needle the extracted text does
            # not contain as a substring.
            continue
        full = None
        if len(line) > 120:
            # One huge paragraph/minified line: pin a verbatim
            # window of it instead of nothing (a generic text
            # artifact with only long lines scaffolded size-only,
            # and a document of one paragraph was refused). The
            # full line is kept: placeholder/secret are judged
            # on it, so a secret past the window still excludes
            # the line.
            full, line = line, line[:100].rstrip()
        if 12 <= len(line) <= 120:
            seen = variants.setdefault(line, set())
            if full not in seen:
                seen.add(full)
                buckets.setdefault(len(line), []).append((line, full))
    global _needle_points
    if _needle_points is None:
        from .strength import _needle_points as points
        _needle_points = points
    needles, picked = [], set()
    weak, weak_seen = [], set()  # stock/short filler candidates

    def consider(candidate: str) -> None:
        candidate = candidate.strip()
        if len(candidate) > 120:
            candidate = candidate[:100].rstrip()
        if not 12 <= len(candidate) <= 120 \
                or candidate in picked or candidate in weak_seen:
            return
        if _trivial_needle(candidate) \
                or _CONTROL_OR_FORMAT_RE.search(candidate):
            return
        if _needle_points(candidate) <= 1.0:
            # Stock heading/boilerplate (or a placeholder, which
            # scores 0): defer it behind every distinctive line.
            # The placeholder/secret verdicts are deferred to
            # fill time below, so a document of stock lines does
            # not pay them per line; only the handful that could
            # actually fill a slot are kept.
            if len(weak) < 10:
                weak_seen.add(candidate)
                weak.append(candidate)
            return
        if _placeholderish(candidate) or _looks_secret(candidate):
            return
        picked.add(candidate)
        needles.append(candidate)

    for heading in headings:
        consider(heading)
        if len(needles) >= 3:
            return needles
    done = set()
    for length in sorted(buckets, reverse=True):
        for stored, full in buckets[length]:
            if stored in done:
                continue
            if full is not None and (_placeholderish(full)
                                     or _looks_secret(full)):
                continue  # a later occurrence may still pass
            done.add(stored)
            consider(stored)
            if len(needles) >= 3:
                return needles
    if needles:
        # Fill spare slots with stock headings (structure beside
        # distinctive content is lint-clean); a placeholder or
        # secret-shaped filler is judged here and never pinned.
        for candidate in weak:
            if len(needles) >= 3:
                break
            if _placeholderish(candidate) \
                    or _looks_secret(candidate):
                continue
            needles.append(candidate)
    return needles


def _document_checks(artifact: str, rel: str, size: int) -> list:
    from .document import DocumentError, extract_document
    try:
        doc = extract_document(artifact)
    except DocumentError as exc:
        raise ScaffoldError(str(exc)) from exc
    text = doc.get("text") or ""
    visible = _visible_text(text)
    needles = _document_needles(text, _visible=visible)
    if len(visible.strip()) < 12 or not needles:
        raise ScaffoldError(
            f"{artifact} extracts to almost no distinctive "
            f"visible text (blank, hidden-markup/comment only, "
            f"placeholder lines only, or only stock headings/"
            f"boilerplate such as Introduction/Executive "
            f"Summary); a document claim scaffolded from it "
            f"would prove nothing -- add a sentence only this "
            f"document shows, or write the claim by hand")
    check = {"type": "document",
             "name": "extracted distinctive lines, scaffolded length, "
                     "no placeholders",
             "path": rel, "contains": needles,
             "not_contains": list(_PLACEHOLDER_GATE),
             # Length fitted to unique visible text: comment/
             # hidden bulk and copied repeats must not inflate
             # the floor a fixed document meets (the document
             # check counts repeated long units once).
             "min_length": max(1, int(
                 _unique_visible_length(visible) * 0.8))}
    if doc.get("pages"):
        check["min_pages"] = int(doc["pages"])
    return [check, _file_check(rel, size, "document"),
            _size_command(rel, size, "document")]


# Member names that must never be pinned into a shareable claim,
# and whose presence the scaffolded claim must FAIL on (the
# archive analogue of the placeholder gate): a package carrying
# a .env/private key is not laundered into a PASS by measuring
# it. The gate patterns are generic shapes -- the secret member
# itself is never named in the claim.
_SECRET_MEMBER_RE = re.compile(
    r"(^|/)\.env(\.|$)"
    # Credential rc files beside .env: direnv/npm/pip/netrc
    # files carry tokens/passwords by design and scaffolded
    # as pinnable members with a clean gate.
    r"|(^|/)\.(envrc|npmrc|pypirc|netrc|git-credentials)(\.|$)"
    # A key renamed past its suffix ("cert.pem.txt") is still
    # key material; the $-anchor let it scaffold clean.
    r"|\.(pem|key|p12|pfx|keystore|jks|ppk)(\.|$)"
    r"|(^|/)(id_rsa|id_ed25519|id_ecdsa|id_dsa)(\.|$)"
    r"|(^|/)\.git(/|$)"
    r"|(^|/)\.aws(/|$)"
    # Credential words anywhere in the basename with a boundary
    # after them: "mysecret.txt" and "api_key=<value>.txt"
    # evaded the component-anchored spelling, while
    # "secretary.txt"/"tokenizer.txt" stay ordinary.
    r"|(^|/)[^/]*?(credentials?|secrets?|tokens?|passwords?"
    r"|passwd|api[-_]?keys?|access[-_]?keys?|private[-_]?keys?)"
    r"([._\-= ]|$)"
    # A label glued straight onto a long digit-bearing value
    # ("api_key<value>.txt", "Bearer<value>.txt") has no
    # boundary after the label, so it was pinned verbatim into
    # the claim; the length+digit floor keeps "tokenizer" and
    # "secretary" ordinary.
    r"|(^|/)(api[-_]?key|access[-_]?key|private[-_]?key"
    r"|auth[-_]?token|bearer|secret|token|password|passwd"
    r"|credentials?)(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{14,}"
    r"([._\-= ]|$)",
    re.IGNORECASE)
_ARCHIVE_SECRET_GATE = ["*.env", "*.env.*", "*.pem", "*.pem.*",
                        "*.key", "*.key.*", "*.p12", "*.p12.*",
                        "*.pfx", "*.pfx.*", "*.keystore",
                        "*.keystore.*", "*.jks", "*.jks.*",
                        "*.ppk", "*.ppk.*", "*id_rsa*",
                        "*id_ed25519*", "*id_ecdsa*", "*id_dsa*",
                        "*.envrc", "*.envrc.*", "*.npmrc",
                        "*.npmrc.*", "*.pypirc", "*.pypirc.*",
                        "*.netrc", "*.netrc.*",
                        "*.git-credentials",
                        "*.git-credentials.*",
                        ".git/*", "*/.git/*",
                        ".aws/*", "*/.aws/*"]
_MANIFEST_BASENAMES = {
    "readme", "readme.md", "readme.txt", "readme.rst", "license",
    "license.md", "licence", "copying", "pyproject.toml",
    "package.json", "cargo.toml", "setup.py", "setup.cfg",
    "manifest.in", "index.html", "main.py", "__init__.py",
    "metadata", "wheel", "record"}


def _escape_glob(name: str) -> str:
    """Member name as a literal fnmatch pattern (a member really
    named "data[1].txt" must pin itself, not a character class)."""
    return re.sub(r"([*?\[\]])", r"[\1]", name)


def _archive_checks(artifact: str, rel: str, size: int) -> list:
    """Measure a zip/tar package into an archive check.

    The archive check itself is the measurer: anything it FAILs
    bare -- corrupt, format lie, unsafe/duplicate/link members,
    empty, past the verification caps -- is refused, never
    scaffolded around. Member pins are representative (manifest
    files first, then shallow paths, at most five), never
    secret-looking or placeholder members; bounds carry slack
    (member count floor exact, ceiling +50%, total bytes +50%)
    and there is no sha256 pin, so a legitimate rebuild passes.
    Secret-shaped members trip a generic not_contains gate, so
    the scaffolded claim FAILS until they are removed.
    """
    from .checks import _archive_member_name, _check_archive
    # Every member name the check judged, nested members under
    # their outer path included: secret detection over the
    # top-level listing alone let a nested credentials.txt /
    # api_key=<redacted> / sk- member scaffold a clean PASS,
    # because the generic gate only grows word/prefix patterns
    # for secret members it has seen.
    judged_names = []
    evidence, failures = _check_archive(
        {"type": "archive", "path": artifact}, ".", None,
        member_names_sink=judged_names)
    if failures:
        raise ScaffoldError(
            f"{artifact} cannot be scaffolded as an archive: "
            + "; ".join(failures[:3])
            + ("; ..." if len(failures) > 3 else "")
            + " -- fix the package, then scaffold")
    fmt = evidence["format"]
    # Raw member names for pinning (evidence names are escaped/
    # truncated for the receipt). The check above already proved
    # every member safe, so this listing cannot disagree on
    # safety; it only recovers exact spellings.
    members = []  # (normalized name, size)
    try:
        if fmt == "zip":
            import stat
            import zipfile
            with zipfile.ZipFile(artifact) as archive:
                for info in archive.infolist():
                    name, reason = _archive_member_name(info.filename)
                    mode = (info.external_attr >> 16) & 0xFFFF
                    if name and not info.filename.endswith("/") \
                            and not (mode and stat.S_ISDIR(mode)) \
                            and not info.external_attr & 0x10:
                        members.append((name, info.file_size))
        else:
            import tarfile
            with tarfile.open(artifact, "r:*") as archive:
                for member in archive:
                    name, reason = _archive_member_name(member.name)
                    if name and member.isfile():
                        members.append((name, member.size))
    except Exception as exc:
        raise ScaffoldError(
            f"{artifact} cannot be scaffolded as an archive: "
            f"{type(exc).__name__}: {exc}") from exc
    count = evidence["member_count"]
    total = evidence["total_bytes"]
    if not members or count < 1:
        raise ScaffoldError(
            f"{artifact} has no file members to pin; an empty "
            f"package is the stub this tool exists to catch")
    # Credential-shaped member names (a token as a filename) are
    # secret members too: never pinned (below), and the gate must
    # FAIL until removed -- measuring a package carrying
    # "sk-live-....txt" used to scaffold a clean PASS.
    # One pass: the secret-member regex judged every member
    # twice (once per list) on a many-member package.
    secret_members, pinnable = [], []
    # _looks_secret is a multi-scan verdict; a member at the
    # root was judged twice (basename == full name) and a
    # repeated basename once per directory. Cache per pass.
    secret_verdicts: dict = {}

    def looks_secret(name: str) -> bool:
        verdict = secret_verdicts.get(name)
        if verdict is None:
            verdict = secret_verdicts[name] = _looks_secret(name)
        return verdict

    for n, sz in members:
        secret_named = _SECRET_MEMBER_RE.search(n)
        # Full path too, not only the basename: a label as a
        # directory segment ("token/<value>.txt",
        # "secret/<value>/x.txt") is the adjacent-label shape
        # masking learned in secrets round 7, and basename-only
        # detection scaffolded it into a clean PASS.
        if secret_named or looks_secret(os.path.basename(n)) \
                or looks_secret(n):
            secret_members.append(n)
        if not secret_named and not _placeholderish(n) \
                and not looks_secret(n) \
                and any(ch.isalnum() for ch in n) \
                and len(n) <= 200:
            pinnable.append((n, sz))
    # Nested members are never pinned, but a secret-shaped one
    # must trip the same generic gate a top-level one does.
    top_names = {n for n, _sz in members}
    for n in judged_names:
        if n in top_names:
            continue
        if _SECRET_MEMBER_RE.search(n) \
                or looks_secret(os.path.basename(n)) \
                or looks_secret(n):
            secret_members.append(n)
    if not pinnable:
        raise ScaffoldError(
            f"{artifact} has no member that can be pinned "
            f"honestly (every member is secret-looking or "
            f"placeholder); remove the secret/placeholder "
            f"members, then scaffold")
    pinnable.sort(key=lambda item: (
        os.path.basename(item[0]).lower()
        not in _MANIFEST_BASENAMES,
        item[0].count("/"), item[0]))
    pins = [_escape_glob(n) for n, _ in pinnable[:5]]
    gate = list(_ARCHIVE_SECRET_GATE)
    for name in secret_members:
        base = os.path.basename(name).lower()
        # Labelled members ("api_key=<value>.txt", "Bearer
        # <value>.txt") are secret members too; the word list
        # missed their labels, so the gate never tripped and
        # the package scaffolded a clean PASS carrying them.
        # Secrets round 7 widened detection to dotted/leet/
        # encoded labels, label directories, PII shapes and
        # more token prefixes, but the gate vocabulary did not
        # follow: "api.key=<v>", "p@ssw0rd=<v>", "token/<v>",
        # an SSN/JWT/ya29. member all scaffolded PASS. The
        # lists below cover the known shapes, and the
        # verification after this loop refuses to scaffold
        # rather than launder any shape they still miss.
        for word in ("credential", "secret", "token", "password",
                     "passwd", "api_key", "apikey", "api-key",
                     "api.key", "access_key", "access-key",
                     "access.key", "private_key", "private-key",
                     "private.key", "bearer", "private", "auth",
                     "session", "cookie"):
            pattern = f"*{word}*"
            if word in base and pattern not in gate:
                gate.append(pattern)
        # A label as a directory segment gates by that segment.
        for segment in name.lower().split("/")[:-1]:
            if segment in ("token", "secret", "password",
                           "passwd", "credential", "credentials",
                           "api_key", "apikey", "api-key",
                           "access_key", "auth", "bearer",
                           "private", "session", "cookie"):
                for pattern in (f"{segment}/*",
                                f"*/{segment}/*"):
                    if pattern not in gate:
                        gate.append(pattern)
        # Generic shape patterns for credential-shaped names --
        # anchored at a path component so "task-list.txt" does
        # not trip the sk- gate; the member itself is never named.
        for prefix in ("sk-", "sk_", "rk_", "sk_live_", "sk_test_",
                       "rk_live_", "rk_test_", "AIza", "glpat-",
                       "npm_", "pypi-", "hf_", "shpat_", "ghp_",
                       "gho_", "ghu_", "ghs_", "ghr_",
                       "github_pat_", "AKIA", "ASIA", "xoxb-",
                       "xoxa-", "xoxp-", "xoxr-", "xoxs-", "SG.",
                       "eyJ", "ya29.", "whsec_", "gsk_", "xai-",
                       "pplx-", "dop_v1_", "sq0atp-", "sq0csp-",
                       "r8_", "AGE-SECRET-KEY-"):
            if os.path.basename(name).startswith(prefix) \
                    or f"/{prefix}" in name:
                for pattern in (f"{prefix}*", f"*/{prefix}*"):
                    if pattern not in gate:
                        gate.append(pattern)
        # PII shapes detection learned (SSN, card, email, IBAN):
        # generic digit/address patterns, never the value.
        for pattern, shape in (
                ("*[0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
                 "[0-9][0-9]*",
                 r"\d{3}-\d{2}-\d{4}"),
                ("*[0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9]-"
                 "[0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9]*",
                 r"\d{4}-\d{4}-\d{4}-\d{4}"),
                ("*@*.*", r"[^/@\s]+@[^/@\s]+\.[^/@\s]+"),
                ("*[[]at[]]*", r"\[at\]"),
                ("*" + "[0-9]" * 15 + "*", r"\d{15,19}"),
                # Lowercase class: forbidden matching folds
                # pattern and member, so [A-Z] would never hit.
                ("*[a-z][a-z][0-9][0-9]*",
                 r"[A-Z]{2}\d{2}(?:[A-Z0-9]{10,}"
                 r"|(?: [A-Z0-9]{4})+)")):
            if re.search(shape, os.path.basename(name)) \
                    and pattern not in gate:
                gate.append(pattern)
    # Verify the gate actually trips on every secret member
    # under the runner's forbidden semantics (fold + glob +
    # under-directory). A detected shape no generic pattern
    # covers must not scaffold into a PASS: derive a pattern
    # from the label spelling alone ("api.key=*",
    # "p@ssw0rd=*", the spaced/encoded label before its
    # separator -- never the value), and refuse when even
    # that cannot be done without naming the secret.
    from .checks import _archive_fold, _archive_glob_matcher

    def gate_trips(member):
        folded = _archive_fold(member)
        for pattern in gate:
            pat = "/".join(
                segment for segment in pattern.split("/")
                if segment not in ("", "."))
            variants = {pat}
            stripped = "/".join(
                segment.strip().rstrip(".")
                for segment in pat.split("/"))
            if stripped:
                variants.add(stripped)
            for variant in variants:
                plain, under, run = _archive_glob_matcher(
                    _archive_fold(variant))
                if (not run or run in folded) and (
                        plain(folded) or under(folded)):
                    return True
        return False

    for name in secret_members:
        if gate_trips(name):
            continue
        base = os.path.basename(name)
        derived = None
        for separator in ("=", "%3d", "%3D"):
            at = base.find(separator)
            if at > 0:
                label = base[:at]
                if len(label) <= 40 and any(
                        ch.isalpha() for ch in label) \
                        and not looks_secret(label) \
                        and "\\" not in label \
                        and ".." not in label.split("/"):
                    derived = "*" + _escape_glob(label) \
                        + separator + "*"
                break
        if derived and derived not in gate:
            gate.append(derived)
        if not gate_trips(name):
            raise ScaffoldError(
                f"{artifact} carries a secret-shaped member "
                f"the scaffold gate cannot name generically "
                f"without copying the secret into the claim; "
                f"remove the secret member, then scaffold")
    check = {
        "type": "archive",
        "name": "package scaffolded members/bounds, no secret members",
        "path": rel, "format": fmt, "contains": pins,
        "not_contains": gate,
        "min_members": count,
        "max_members": count + max(5, (count + 1) // 2),
        # The bound is also the verification budget, which
        # counts nested contents: sizing it from the top-level
        # total alone scaffolded a nested package into a claim
        # that failed itself on the budget.
        "max_total_bytes": max(1, int(
            (total + evidence.get("nested_total_bytes", 0))
            * 1.5) + 1),
    }
    # Member-count alone PASSed a gutted package: member contents
    # replaced with "x", file size padded back with a zip comment
    # (or a stored junk member under the byte ceiling). The
    # recount also floors total uncompressed bytes and each
    # pinned member's own size at 80% — comment/padding bytes are
    # not member content. Pinned names only: secret members are
    # never named in the claim, here either.
    total_floor = max(1, int(total * 0.8)) if total else 0
    pin_floors = {name: int(member_size * 0.8)
                  for name, member_size in pinnable[:5]}
    if fmt == "zip":
        recount = (
            "import stat,sys,zipfile; "
            "ms=[(i.filename,i.file_size) for i in "
            "zipfile.ZipFile(sys.argv[1]).infolist() "
            "if not i.filename.endswith('/') "
            "and not stat.S_ISDIR(i.external_attr >> 16) "
            "and not i.external_attr & 0x10]; ")
    else:
        recount = (
            "import sys,tarfile; "
            "ms=[(m.name,m.size) for m in "
            "tarfile.open(sys.argv[1],'r:*') if m.isfile()]; ")
    recount += (
        "norm=lambda s:'/'.join(p for p in s.split('/') "
        "if p not in ('','.')); sizes={}; "
        "[sizes.__setitem__(norm(k),max(sizes.get(norm(k),0),v)) "
        "for k,v in ms]; n=len(ms); tot=sum(v for _,v in ms); "
        f"floors={pin_floors!r}; "
        f"ok=n>={count} and tot>={total_floor} and "
        "all(sizes.get(k,0)>=v for k,v in floors.items()); "
        f"print(n, 'file members, at least {count} required;', "
        f"tot, 'uncompressed bytes, at least {total_floor} "
        f"required'); sys.exit(0 if ok else 1)")
    command = {"type": "command",
               "name": "member recount: count/byte floors",
               "command": ["python3", "-c", recount, rel],
                  "stdout_contains": [
                   f"at least {count} required",
                   f"at least {total_floor} required"],
               "timeout": 60}
    return [check, _file_check(rel, size, "package"), command]


def _sniff_known_format(head: bytes, size: int):
    """(label, rename hint) when magic bytes name a format the
    extension dispatch would have measured properly, else None.

    Dispatch is by extension, so a blank PNG, a silent WAV, a
    secret-carrying zip, or garbage with a %PDF header renamed
    .bin/.dat scaffolded a size-only PASS — the quality gates
    (not_blank/not_silent/archive secret gate/document parse)
    never ran. Extension lies are refused in the other direction
    (text renamed .mp4); refuse this one too and name the rename.
    Formats with no check type (SQLite, ELF, wasm) stay generic:
    size is honestly all a scaffold can prove about them."""
    def riff(form):
        return head[:4] == b"RIFF" and head[8:12] == form
    table = [
        (head.startswith(b"\x89PNG\r\n\x1a\n"), "PNG image", ".png"),
        (head.startswith(b"\xff\xd8\xff"), "JPEG image", ".jpg"),
        (head[:6] in (b"GIF87a", b"GIF89a"), "GIF image", ".gif"),
        (riff(b"WEBP"), "WebP image", ".webp"),
        (riff(b"WAVE"), "WAV audio", ".wav"),
        (riff(b"AVI "), "AVI video", ".avi"),
        (head[:4] in (b"II*\x00", b"MM\x00*"), "TIFF image", ".tif"),
        (head.startswith(b"%PDF-"), "PDF document", ".pdf"),
        (head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
         "zip package", ".zip (or the real .docx/.xlsx/.jar name)"),
        (head[257:262] == b"ustar", "tar package", ".tar"),
        (head.startswith(b"\x1a\x45\xdf\xa3"),
         "WebM/Matroska video", ".webm (or .mkv)"),
        (head.startswith(b"fLaC"), "FLAC audio", ".flac"),
        (head.startswith(b"OggS"), "Ogg audio/video", ".ogg"),
        (head.startswith(b"ID3")
         or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
         "MP3 audio", ".mp3"),
        (head[:2] in (b"\xff\xf1", b"\xff\xf9"), "AAC audio", ".aac"),
        # Single-file compression / non-zip-tar archives: no
        # check verifies them, so no honest scaffold exists
        # (the .7z/.rar rule, by content instead of extension).
        (head.startswith(b"\x1f\x8b"), "gzip data", None),
        (head[:3] == b"BZh" and head[3:4].isdigit(),
         "bzip2 data", None),
        (head.startswith(b"\xfd7zXZ\x00"), "xz data", None),
        (head.startswith(b"\x28\xb5\x2f\xfd"), "zstd data", None),
        (head.startswith(b"7z\xbc\xaf\x27\x1c"), "7z archive", None),
        (head.startswith(b"Rar!"), "rar archive", None),
    ]
    for matched, label, hint in table:
        if matched:
            return label, hint
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"avif", b"avis", b"heic", b"heix", b"hevc",
                     b"mif1", b"mif2", b"msf1"):
            return "AVIF/HEIF image", ".avif (or .heic)"
        if brand == b"qt  ":
            return "QuickTime video", ".mov"
        return "MP4 video", ".mp4"
    if head[:2] == b"BM" and len(head) >= 14 \
            and head[6:10] == b"\x00\x00\x00\x00" \
            and int.from_bytes(head[2:6], "little") == size:
        return "BMP image", ".bmp"
    return None


def _generic_checks(artifact: str, rel: str, size: int) -> list:
    try:
        with open(artifact, "rb") as fh:
            head = fh.read(512)
    except OSError as exc:
        raise ScaffoldError(f"cannot read {artifact}: {exc}") from exc
    sniffed = _sniff_known_format(head, size)
    if sniffed:
        label, hint = sniffed
        if hint is None:
            raise ScaffoldError(
                f"{artifact} is {label}; only zip/tar packages "
                f"can be verified or scaffolded -- repackage as "
                f".zip or .tar.gz, then scaffold")
        raise ScaffoldError(
            f"{artifact} is a {label} by its magic bytes, "
            f"whatever its extension says; rename it {hint} so "
            f"scaffolding measures it with that format's quality "
            f"gates instead of writing a size-only claim")
    checks = [_file_check(rel, size, "artifact")]
    # Text-like unknown extensions still get a content needle: the
    # longest line, pinned verbatim, plus a length floor.
    if size <= 16 * 1024 * 1024:
        try:
            # BOM-honouring like the text check, so a UTF-16 text
            # artifact gets its content needle instead of being
            # mistaken for binary.
            text = _read_artifact_text(artifact)
        except (OSError, UnicodeDecodeError):
            text = ""
        if text and "\x00" not in text:
            visible = _visible_text(text)
            needles = _document_needles(text, _visible=visible)
            if not needles and "<" in text:
                # Markup artifact (.html and friends): every raw
                # line carries tags, so no verbatim line pins.
                # Text nodes between tags are substrings of the
                # raw file, so needles from the tag-stripped text
                # still match the text check verbatim.
                stripped = _HTML_TAG_RE.sub("\n", visible)
                needles = [n for n in _document_needles(stripped)
                           if n in text]
                if needles and not any(
                        _needle_points(n) > 1.0 for n in needles):
                    # The verbatim filter dropped every
                    # distinctive needle and left only stock
                    # filler: that is the warned size-only shape,
                    # not a content assertion.
                    needles = []
            if needles:
                checks.append(
                    {"type": "text",
                     "name": "content distinctive line, scaffolded length, "
                             "no placeholders",
                     "path": rel, "contains": needles[:2],
                     "not_contains": list(_PLACEHOLDER_GATE),
                     "min_length": max(
                         1, int(len(visible) * 0.8))})
            elif _placeholderish(text):
                # Placeholder-only text: no clean line to pin, and
                # a size-only claim would PASS on the template.
                raise ScaffoldError(
                    f"{artifact} is placeholder text (REPLACE_ME/"
                    f"TODO/Lorem ipsum with no clean distinctive "
                    f"line to pin); fill it in, then scaffold")
            else:
                # Decodable text with no distinctive line (all
                # short/trivial/stock-heading lines, whitespace
                # only): a size-only claim PASSes any same-size
                # junk swap. Documents are refused on the same
                # ground; generic text is not a laundering route
                # around it.
                raise ScaffoldError(
                    f"{artifact} is text with no distinctive line "
                    f"to pin (blank, or only short/repeated/stock-"
                    f"heading lines); a size-only claim would prove "
                    f"nothing -- write the claim by hand so a human "
                    f"chooses what to assert")
    checks.append(_size_command(rel, size, "artifact"))
    return checks
