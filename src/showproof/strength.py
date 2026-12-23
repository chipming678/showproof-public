"""Proof strength: how hard is this claim to fake? (0-100, static)

`check` answers "did the evidence pass?". Strength answers the prior
question: "would this claim pass even if the work were fake?" It reads
the claim only — runs nothing, opens nothing — so it is safe in `lint`
and cheap enough to show on every verdict.

Rubric (100 points, five components):

  coverage     25  check count + independent check-type diversity
  specificity  30  assertions a stub cannot satisfy: specific needles,
                   hashes, exact values, real size/duration/dimensions
  visual       15  image/screenshot/video/diff evidence, with dimension
                   and not-blank assertions
  freshness    10  max_age_seconds so old evidence cannot be recycled
  command      20  a meaningful command (tests/build/run), not echo

Grades: <50 weak (warned everywhere), 50-74 moderate, 75-89 strong,
90+ excellent. A PASS with weak proof is still a PASS — but it is
labelled, because "file exists" passing proves almost nothing.

Calibration notes (adversarial): assertions that pass trivially earn
little or nothing — absence needles (`not_contains` of an invented
string), substring/duplicate needles, match-anything regexes, 1x1
dimensions, a decade-wide freshness window, `--version` output, an
inline `print(...)`, and a real command whose failure is masked by
`|| true` / `; echo done` / `| cat`. Conversely, exact visual/audio/
data assertions (dimensions, codecs, loudness bounds, diff
thresholds, column types) earn specificity, so a strong render or
dataset claim does not need a token command check to score strong.
Round 3: inline print snippets stay trivial however they exit
(`sys.exit(0)`, `assert True`, `process.exit(0)`), listing/dry-run
modes (`pytest --collect-only`, `make -n`, `jest --listTests`,
`npm run` with no script) and self-comparisons (`diff a a`, a
baseline that is the screenshot itself, before == after) earn
nothing, alternation regexes score their weakest branch,
empty-matching regexes cap at 1, a duration window must actually
bound (0..99999 earns no window credit), data: URL needles are
self-fulfilling, needles in one check decay after the first two,
and content specificity on one artifact caps at 20 however many
content-type hats it wears. When a ceiling caps the score below
the component sum, the result carries `cap` so the breakdown
explains the headline number.
Padding is discounted the same way: coverage is weighted by each
check's substance (existence-only checks count a quarter), content
facets cap at two for diversity, specificity contributions decay
after the first three groups and again from the third artifact of
one evidence class (content types together), re-running the same
test runner under different flags is one check, and visual credit
scales with the dimensions actually asserted (a 1x1 or
dimension-free image is not 13 points of visual proof). Vendored/
dependency paths earn quarter credit, a command echoing its own
expected output earns no needle credit, archive member names cap
at 4 specificity points, stock response headers count a quarter,
and the score is invariant under check/needle permutation. A claim
still carrying REPLACE_ME placeholders is capped weak however
strong its shape looks.
Round 6: trivial-check piles cannot buy coverage (substance-
weight <= 0.5 groups contribute at most one effective check
in aggregate, however many absence-only/exists-only checks are
piled up), fixture/snapshot paths earn quarter credit like
vendored paths, a needle handed to the command verbatim as an
argument/env value (or printed via stdout.write / concatenated
literals) earns nothing, a sha256 pin of trivial content
(empty, "hello\\n", "{}", ...) earns nothing, generic archive
member names count a quarter, data column shape caps when
min_rows is absent/tiny, git clean/branch/changed caps without
a pinned commit, and a video/video-score with no duration
assertion cannot earn full visual/specificity credit for a
1-second clip.
Round 7: self-carrying inline text/json (the claim supplies
both the haystack and the needle) earns nothing, like a data:
URL; a check on the claim/receipt/evidence files themselves
earns quarter credit; freshness follows the effective
per-check window the engine applies (a tight top-level window
every check overrides wide is not fresh, and a wide top-level
window every check tightens is); loose diff/screenshot bounds
earn no visual bonus; a 10000x1 strip is a thumbnail; nested
empty/trivial equals values are a stub pin; generic archive
entrypoints/readmes count a quarter in any directory; data
column shape caps at 4 however the same columns are restated;
wide audio bounds earn graded (not full) credit; a skipped
bound wider than the passed bound earns nothing; test-count
credit needs a recognisable test runner (new summary parsers'
runners included), retry flags deduct, listing/skip modes
are trivial, and screenshot data: URLs carry their own page.
Round 8: explicit opt-outs bind (not_blank: false / a
sub-validation min_stdev caps visual quality at thumbnail
level, not_static: false caps a video like a short clip,
not_silent: false with no loudness floor caps audio
specificity), size/shape-only content checks (min_bytes /
min_length / pages / rows / member counts with no content
assertion) cap at 2 specificity however large the padding,
archive glob members earn by literal anchor (dist/* and
**/*.js a quarter, dist/checkout* a half, exact names full),
generic data column names (id/name/value/c1...) count a
quarter like generic members/headers, exclusion filter
flags (--ignore-glob, --deselect-glob,
--testPathIgnorePatterns, --exclude, -k 'not ...') are
named and deduct like retry modes (weak-mode deduction
capped at 3 total), stock page furniture needles (Example
Domain, nav/privacy-policy strings) and generic equals
values ("successfully completed the operation", leaves of
success/done) earn boilerplate credit, and git clean:
false caps like an unpinned repo.
Round 9: exclusion filters deduct however they are spelled
(pytest -m 'not ...', addopts overrides and PYTEST_ADDOPTS
in env/inline assignments, --grep-invert/--invert,
--exclude-group, rspec --tag ~x, dotnet --filter !~,
mvn -Dtest=!X, go -skip); a constant-derived inline print
(print('needle'[::-1][::-1]), .upper().lower(), join/format
of literals, base64-decode of a literal, awk/sed printing
the needle) is still a literal print; a url check on a
non-http(s) scheme (file:/ftp:) or a reserved example
domain (example.com/org/net, *.example) earns boilerplate
credit however specific the needle, and a screenshot of
one caps visual quality; stock/short needles no longer unlock
the size-only cap (padding plus "Introduction" is still
padding); the same needle respelled in case/edge
punctuation is the same needle across artifacts; an image
and a screenshot of the same file are one visual group,
not corroboration; a video spec stack (codecs/aspect/fps)
without not_static caps specificity at 9 (a frozen stock
clip matches every platform spec); loose audio bounds
(half/quarter credit) cap at 1.5 points in aggregate
however many stack; a diff min_changed_fraction under
5% earns the loose-bound visual tier, not full quality;
stock css/ts entrypoint members count a quarter.
Round 10 (command tails): backgrounding masks like `|| true`
(`pytest &`, `pytest & wait`/`disown`/`jobs` — a bare `wait`
exits 0 whatever the job did; `wait $!` keeps full credit),
a pipe into a pass-through filter (`| wc -l`, `| sort`,
`| tr`, `| sed`/`awk` with no exit) masks like `| cat`
(pipefail and asserting tails like `| grep passed` keep
credit), a constant `test 1 = 1` / `[[ abc == abc ]]` /
`(( 1 ))` is trivial however it is spelled, and a negated
command (`! pytest`) is named in lint/explain and earns no
test-count bonus (it passes when the suite fails), while
`! ! pytest` scores like the honest command.
Round 11 (claim-term coverage): strong checks about other
work cap at moderate (74) when under a quarter of the salient
task/claim terms appear in the assertion corpus (paths,
positive needles, values, a real command line); check names,
absence needles, echo/trivial/masked commands, inline
self-carrying text and vendored/fixture/self-referential
artifacts do not cover a term. The agent cannot mark its own
homework strong with an unrelated generic suite. Audit of
that guard: label text beside a real run (echo segment,
shell/SQL comment, env assignment, --deselect, report-file
name, cwd), absence fields (exists:false, not_expect_headers),
claimant labels (viewport name, consistent_values label,
test_guard reason, headers_from_env names), reserved
example.* slugs and regex alternation branches covered terms
without asserting them; all closed, and the stemmer now joins
plural/singular spellings (messages/message, cookies/cookie)
that read uncovered before.
Round 12 (own checks): expected values copied from the
deliverable (needles, equals, entry-point stdout) pass by
construction however specific they are, so a claim with no
independent anchor -- runner provenance with a count bound,
derived recount/fetch, external/source cross-check, baseline/
pinned commit, external tool judgement, or a measured-spec
bundle -- caps at 79, below the final gate. Tests the task
asked to write, anchored only by their own runner with no
acceptance-spec check, cap at 89. Template shape alone is not
an anchor; the templates anchor through the recount/runner/
measured checks inside them.
Round 13 (false-pass holes): a runner is an anchor only when
the test files it runs are pinned (claim input_lock inputs, or
a sha256 check per test file) -- green over tests the claimant
can quietly rewrite to match a wrong deliverable is own-checks,
cap 79. Declared requirements must map the deliverables: a
requirement naming a deliverable mapped to a check that never
checks it, and a content-checked deliverable no requirement
maps to, are unchecked-deliverable gaps (cap 79), so the full
route cannot PASS complete over an unmapped deliverable.
Padding checks lint warns about (size-only / stock-needle /
exists-only) earn nothing: no specificity, no coverage weight.
Round 14 (campaign false-passes): the sha256 half of that pin
was itself the hole -- replaying the 7 receipt false-passes
with the prescribed pin applied after the rewrite PASSed
again (89-92), because a hash in the claim the worker writes
after the work proves stability, not provenance. Only a
pre-work input_lock, or a sha256 pin matching the HEAD blob
of a committed-unchanged test file, anchors a runner now. A
test file earns its ordinary specificity but no anchor. A
sample_in run claiming manifest/copied numbers is a
deliverable bundle even when no manifest check exists yet:
sample, manifest and the README on disk each need a content
check, so proving a substitute output dir (sample_out_fresh)
while the deliverable is absent/wrong caps at 79.
"""
from __future__ import annotations

import ast
import bisect
import fnmatch
import functools
import hashlib
import heapq
import json
import math
import os
import re
import shlex
import unicodedata

VISUAL_TYPES = {"image", "screenshot", "video", "video-score", "diff"}
# Words in task/claim text that imply a visual deliverable.
# Shared with lint (explain imports this): the two lists had
# drifted, so "poster"/"movie" warned in lint but still earned
# strength's non-visual half credit.
VISUAL_WORDS = (
    "video", "animation", "animated", "animate", "render",
    "screenshot", "image", "picture", "photo", "thumbnail",
    "poster", "design", "layout", "ui", "page", "homepage",
    "website", "site", "dashboard", "chart", "graph", "slide",
    "deck", "logo", "icon", "banner", "caption", "subtitle",
    "frame", "visual", "looks", "screen", "frontend",
    "front-end", "css", "html", "shorts", "reel", "clip",
    "movie", "film", "drawing", "illustration", "artwork")
_VISUAL_TASK_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in VISUAL_WORDS)
    + r")\b", re.IGNORECASE)
FRESH_TYPES = {"file", "image", "screenshot", "video", "video-score",
               "diff", "audio", "document", "data", "text", "json",
               "archive"}
_ECHO_ONLY = {"echo", "printf", "true", ":", "pwd", "ls", "cat"}
# Programs that only print / touch the filesystem: exit 0 proves the
# shell works, not that the claimed work exists.
_TRIVIAL = _ECHO_ONLY | {
    "head", "tail", "sleep", "touch", "mkdir", "cp", "mv", "rm",
    "basename", "dirname", "date", "whoami", "hostname", "env",
    "printenv", "which", "type", "yes", "seq",
    "id", "uname", "clear", "export", "set", "shift",
    "false", "exit", "return",
    # Listing/inspection whose exit 0 asserts nothing about the
    # claimed work (`find` exits 0 even when nothing matches).
    "find", "ps", "du", "df", "tree", "free", "uptime", "mount",
}
# Programs whose success is meaningful evidence the work runs.
_MEANINGFUL = {
    "pytest", "unittest", "npm", "yarn", "pnpm", "make", "cargo", "go",
    "python3", "python", "node", "ffprobe", "ffmpeg", "curl", "git",
    "mvn", "gradle", "dotnet", "ruby", "php", "deno", "bun", "just",
    "tox", "nox", "jest", "vitest", "playwright", "docker", "grep",
    "rg", "diff", "cmp", "tsc", "eslint",
    "ruff", "mypy", "black", "prettier", "vite", "webpack", "ninja",
    "cmake", "bazel", "mix", "swift", "kotlinc", "javac", "gcc",
    "g++", "clang", "rustc", "terraform", "kubectl", "psql", "sqlite3",
    # Runners whose summaries the count parser reads: mocha,
    # rspec, phpunit, playwright, bun, pest, busted, robot,
    # meson, ginkgo, trial, ctest, ava. Unknown before, so a
    # real suite with min_tests_passed scored like a mystery
    # program while `curl -f` + min_tests_passed scored full.
    "mocha", "rspec", "phpunit", "ava", "ctest",
    "busted", "robot", "meson", "ginkgo", "trial", "pest",
}
_POSITIVE_NEEDLE_FIELDS = ("contains", "stdout_contains",
                           "stderr_contains")
_NEEDLE_FIELDS = _POSITIVE_NEEDLE_FIELDS + ("not_contains",)
# Content facets: file+text+json on one path is one kind of evidence,
# however many type names it wears. Video+audio on one mp4 is not.
_CONTENT_TYPES = {"file", "text", "json", "document", "data",
                  "archive"}
# Template placeholder, however respelled: REPLACE_ME,
# replace-me, "Replace Me", REPLACE_ME_FUNCTION, and the
# separator-stretched evasions (REPLACE__ME, "REPLACE  ME",
# tab/NBSP/zero-width/non-breaking-hyphen/dot separators,
# REPLACEME in caps). A case/separator variant is still an
# unfilled scaffold, not a specific needle. CamelCase
# replaceMe is a plausible real identifier, so the no-separator
# form only counts in caps.
_PLACEHOLDER_RE = re.compile(
    r"(?i:replace[-_ \t\u00a0\u200b\u2010-\u2015.]+me)"
    r"(?:\b|[-_])|REPLACEME(?:\b|[-_])")
# Lookalike spellings read as the placeholder to a reviewer, so
# they cap/warn like it: "R\u0415PLACE_ME" (Cyrillic \u0415),
# fullwidth, math-bold and circled forms evaded the cap and lint
# while the checks' not_contains folding already failed them as
# filler (and scaffold pinned the homoglyph line as its needle,
# stranding the claim after the artifact was fixed). NFKC folds
# fullwidth/math/circled; the map covers the Cyrillic/Greek/
# small-cap/coptic homoglyphs of the placeholder letters (the
# same confusables checks._CONFUSABLES folds for not_contains).
_PLACEHOLDER_CONFUSABLES = str.maketrans({
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0405": "S", "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0443": "y", "\u0445": "x",
    "\u0456": "i", "\u0455": "s", "\u04bb": "h",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03f2": "c",
    "\u1d00": "A", "\u0299": "B", "\u1d04": "C", "\u1d05": "D",
    "\u1d07": "E", "\u026a": "I", "\u1d0b": "K", "\u029f": "L",
    "\u1d0d": "M", "\u1d0f": "O", "\u1d18": "P", "\u0280": "R",
    "\ua731": "S", "\u1d1b": "T", "\u1d1c": "U",
    "\u1d2c": "A", "\u1d2e": "B", "\u1d30": "D", "\u1d31": "E",
    "\u1d33": "G", "\u1d34": "H", "\u1d35": "I", "\u1d36": "J",
    "\u1d37": "K", "\u1d38": "L", "\u1d39": "M", "\u1d3a": "N",
    "\u1d3c": "O", "\u1d3e": "P", "\u1d3f": "R", "\u1d40": "T",
    "\u1d41": "U", "\u2c7d": "V", "\u1d42": "W",
    "\u0555": "O", "\u0585": "o", "\u0578": "n", "\u057d": "u",
    "\u0570": "h", "\u054d": "U",
    "\u2c80": "A", "\u2c82": "B", "\u2c88": "E", "\u2c8e": "H",
    "\u2c92": "I", "\u2c94": "K", "\u2c98": "M", "\u2c9a": "N",
    "\u2c9e": "O", "\u2ca2": "P", "\u2ca4": "C", "\u2ca6": "T",
    "\u2c9f": "o", "\u2ca3": "p", "\u2ca5": "c", "\u2ca7": "t",
    "\u2c81": "a", "\u2c89": "e", "\u2c93": "i", "\u2c95": "k",
    "\u2c99": "m", "\u2c9b": "n",
    "\u13a0": "D", "\u13a2": "T", "\u13aa": "A", "\u13b3": "W",
    # Separator lookalikes: low-line/macron/overline spellings
    # read as "_" and middle-dot spellings as "." between
    # words, so "REPLACE\u02cdME" / "REPLACE\u00b7ME" slipped
    # the placeholder gate whose needles use "_" / ".".
    "\u02cd": "_", "\u02f3": "_", "\u02fd": "_",
    "\u2017": "_", "\u203e": "_", "\u02c9": "_",
    "\u00b7": ".", "\u2219": ".", "\u30fb": ".",
})
# Squared / negative-circled capitals NFKC does not fold.
_PLACEHOLDER_CONFUSABLES.update({
    ord(chr(base + offset)): chr(ord("A") + offset)
    for base in (0x1F130, 0x1F150, 0x1F170) for offset in range(26)})


def _fold_lookalikes(text: str) -> str:
    """NFKC + homoglyph folding for placeholder detection.
    ASCII (the overwhelmingly common case) is returned as-is;
    combining marks and invisible splitters are dropped so
    "R\\u200bEPLACE_ME" and accented twins fold too. Every format
    character (category Cf) drops, not just zero-width space:
    the Arabic number signs (U+0600-U+0605, U+0890/U+0891,
    U+08E2) stay legal in claim metadata, so
    "REPLACE\\u0600ME" rode in a task past the cap and lint
    while the ZWSP spelling capped. Variation selectors and
    the other default-ignorable fillers checks._INVISIBLE_RE
    strips drop too, so cap/lint/gate agree on the spelling.
    U+0890/U+0891 are named explicitly, not left to the Cf
    test: they entered Unicode 14 as Cf, so Python 3.10's
    UCD 13 still classifies them Cn (unassigned) and
    "REPLACE\\u0890ME" slipped the cap there while capping on
    newer Pythons. checks._INVISIBLE_RE already lists them."""
    if text.isascii():
        return text
    folded = unicodedata.normalize(
        "NFKC", text.translate(_PLACEHOLDER_CONFUSABLES)).translate(
        _PLACEHOLDER_CONFUSABLES)
    return "".join(
        ch for ch in folded
        if unicodedata.category(ch) != "Cf"
        and ch not in "\u034f\u0890\u0891\u115f\u1160\u17b4\u17b5\u3164\uffa0"
        and not "\u180b" <= ch <= "\u180f"
        and not "\ufe00" <= ch <= "\ufe0f"
        and not "\ufff0" <= ch <= "\ufffb"
        and not "\U000e0000" <= ch <= "\U000e0fff"
        and not unicodedata.combining(ch))


def _placeholder_search(text: str):
    return _PLACEHOLDER_RE.search(_fold_lookalikes(text))
# Work budgets for needle credit. Claim validation caps a claim at
# 20,000 needles total (claim._MAX_TOTAL_NEEDLES), but
# proof_strength also accepts raw dicts that never went through
# validation: 2000 checks x 1000 needles parked lint for >90s in
# pairwise/gram work. Past the budget, needles earn no credit
# (conservative: the score can only drop, never be gamed up by
# stuffing) and proof_strength says so in its suggestions.
_MAX_CREDITED_NEEDLES = 20000
_MAX_GRAM_ENTRIES = 1_000_000
_MAX_CANDIDATE_CHARS = 20_000_000


def _checks_of(claim) -> list:
    if isinstance(claim, dict):
        checks = claim.get("checks") or []
    else:
        checks = getattr(claim, "checks", None) or []
    # Exact duplicate assertions (same check under another name,
    # e.g. one suite copied to several files and all included)
    # score once: coverage/specificity reward independent proof,
    # and a copy is not independent. Name is a label, not proof.
    base = getattr(claim, "base_dir", None)
    if not base and isinstance(claim, dict) and claim.get("source_path"):
        base = os.path.dirname(os.path.abspath(claim["source_path"]))
    seen = {}
    out = []
    # One artifact checked several ways repeats its path in every
    # check; realpath walks (and lstats) every component per
    # occurrence. Cache per distinct joined path for this call.
    real_cache = {}

    def realpath(value):
        hit = real_cache.get(value)
        if hit is None:
            hit = real_cache[value] = os.path.realpath(value)
        return hit

    for check in checks:
        if not isinstance(check, dict):
            continue
        # max_age excluded from identity too: copies pinned with
        # different suite limits are still one assertion (the
        # freshness-bearing copy is kept below).
        canon = {k: v for k, v in check.items()
                 if k not in ("name", "max_age_seconds")}
        if base:
            # A root-relative path and the same path rebased
            # absolute from an included suite are one assertion.
            for field_name in ("path", "cwd", "before", "after",
                               "baseline"):
                value = canon.get(field_name)
                if isinstance(value, str) and value:
                    if os.sep == "/" and "\\" in value:
                        value = value.replace("\\", "/")
                    if not os.path.isabs(value):
                        value = os.path.join(base, value)
                    canon[field_name] = realpath(value)
            if canon.get("type") == "command" and not canon.get("cwd"):
                canon["cwd"] = realpath(base)
        try:
            key = json.dumps(canon, sort_keys=True,
                             separators=(",", ":"),
                             ensure_ascii=False, default=repr)
        except (TypeError, ValueError):
            key = repr(sorted(canon.items(), key=lambda kv: str(kv[0])))
        if key in seen:
            at = seen[key]
            if out[at].get("max_age_seconds") is None and \
                    check.get("max_age_seconds") is not None:
                out[at] = check
            continue
        seen[key] = len(out)
        out.append(check)
    return out


def _max_age_of(claim):
    if isinstance(claim, dict):
        return claim.get("max_age_seconds")
    return getattr(claim, "max_age_seconds", None)


# --------------------------------------------------------- secret redaction --
# Explain/lint/strength output gets pasted into issues and chat, so a
# claim that embeds a credential (URL userinfo or ?api_key=, an
# Authorization header in a command, API_KEY=... env assignment) must
# not echo it back. Only labelled secrets can be recognised; an
# unlabelled random string is indistinguishable from a needle.

_SENSITIVE_KEY_WORDS = frozenset({
    "token", "secret", "password", "passwd", "passw", "pwd", "pass",
    "passcode", "passphrase", "auth", "authorization", "credential",
    "credentials", "cred", "creds", "session", "cookie", "signature",
    "private", "otp", "totp", "mfa", "pin", "cvv", "ssn", "mnemonic",
    "dsn", "key", "jwt", "bearer", "apikey", "privatekey",
    "accesskey"})
_SENSITIVE_KEY_JOINED = ("apikey", "privatekey", "accesskey",
                         "chainkey", "authtoken", "accesstoken",
                         "refreshtoken", "clientsecret", "secretkey",
                         "authkey", "sessionid", "databaseurl",
                         "connectionstring", "connstring",
                         "seedphrase", "recoverycode", "backupcode")
# A credential word glued to one of these suffixes in a single
# lowercase part ("passwordhash", "secretkey", "sessionid",
# "tokenvalue") is the same label with the separator dropped;
# other suffixes are ordinary words ("secretary", "tokenizer",
# "passwordless", "keyboard" stay non-credentials).
_SENSITIVE_SUFFIXES = ("hash", "key", "id", "value", "code", "salt",
                       "digest", "text", "string", "data", "field",
                       "file", "column")
# ...and a strong credential word glued after a prefix
# ("dbpassword", "admintoken") is still that label. Short words
# (pass/pin/key/auth) are excluded: compass/hairpin/monkey/oauth
# end with them innocently.
_SENSITIVE_STRONG_END = ("password", "passwd", "passcode",
                         "passphrase", "secret", "token",
                         "credential", "credentials", "session",
                         "cookie", "bearer", "signature",
                         "authorization")
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t"})
# Cyrillic/Greek letters shaped like Latin ones: a column named
# "p\u0430ssword" reads as password to a reviewer, so its values
# mask like password's. NFKC below folds fullwidth/math forms.
_SENSITIVE_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    # Small caps / modifier capitals NFKC leaves alone:
    # "\u1d18\u1d00ssword" reads PASSWORD to a reviewer.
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
    "\u1d41": "U", "\u2c7d": "V", "\u1d42": "W"}
# Squared / negative-circled / negative-squared capitals are
# enclosed forms NFKC does not fold (circled letters fold):
# a squared-letter PASSWORD column printed its values verbatim.
_SENSITIVE_CONFUSABLES.update({
    chr(base + offset): chr(ord("A") + offset)
    for base in (0x1F130, 0x1F150, 0x1F170)
    for offset in range(26)})
# Armenian / Coptic / Cherokee lookalikes and typographic
# equivalents (mirrors checks._CONFUSABLES, the not_contains
# fold): a token or label respelled with them reads as the
# ASCII original to a reviewer, so the secret fold must too.
_SENSITIVE_CONFUSABLES.update({
    "\u0408": "J", "\u0455": "s", "\u04ba": "H", "\u0501": "d",
    "\u0396": "Z", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03f2": "c", "\u017f": "s", "\u0251": "a",
    "\u0555": "O", "\u0585": "o", "\u0578": "n", "\u057d": "u",
    "\u0570": "h", "\u054d": "U",
    "\u2c80": "A", "\u2c82": "B", "\u2c88": "E", "\u2c8e": "H",
    "\u2c92": "I", "\u2c94": "K", "\u2c98": "M", "\u2c9a": "N",
    "\u2c9e": "O", "\u2ca2": "P", "\u2ca4": "C", "\u2ca6": "T",
    "\u2c9f": "o", "\u2ca3": "p", "\u2ca5": "c",
    "\u2ca7": "t", "\u2c81": "a", "\u2c89": "e", "\u2c93": "i",
    "\u2c95": "k", "\u2c99": "m", "\u2c9b": "n",
    "\u13a0": "D", "\u13a2": "T", "\u13aa": "A", "\u13b3": "W",
    "\u2044": "/", "\u2215": "/", "\u2212": "-",
    "\u2010": "-", "\u2011": "-",
    # Ideographic full stops read as "." to a resolver
    # (checks._normalized_host) but NFKD leaves them alone:
    # "jane@realmail\u3002io" is the address respelled.
    "\u3002": ".", "\uff61": ".",
    # Separator lookalikes: low-line/macron/overline spellings
    # read as "_" and middle-dot spellings as "." between
    # words, so "REPLACE\u02cdME" / "REPLACE\u00b7ME" slipped
    # the placeholder gate whose needles use "_" / ".".
    "\u02cd": "_", "\u02f3": "_", "\u02fd": "_",
    "\u2017": "_", "\u203e": "_", "\u02c9": "_",
    "\u00b7": ".", "\u2219": ".", "\u30fb": ".",
})
_SENSITIVE_CONFUSABLES = str.maketrans(_SENSITIVE_CONFUSABLES)


# Credential-label verdicts repeat per key occurrence (every
# row/object a mask, scrub or type check walks, every assignment
# redact_secrets judges); the folding walk (NFKC + confusables +
# word-part regex) per occurrence cost more than the masking it
# guarded. Bounded, short names only: a huge key string is not
# retained for the process lifetime.
_SENSITIVE_KEY_CACHE: dict = {}


def _is_sensitive_key(name) -> bool:
    if isinstance(name, str) and len(name) <= 256:
        verdict = _SENSITIVE_KEY_CACHE.get(name)
        if verdict is None:
            if len(_SENSITIVE_KEY_CACHE) > 4096:
                _SENSITIVE_KEY_CACHE.clear()
            verdict = _SENSITIVE_KEY_CACHE[name] = \
                _is_sensitive_key_uncached(name)
        return verdict
    return _is_sensitive_key_uncached(name)


def _is_sensitive_key_uncached(name) -> bool:
    # Word-part matching, not substring: "author", "monkey",
    # "keyboard", "secretary", "tokenizer" and "passwordless" are
    # not credentials, "API_KEY" / "apiKey" / "x-api-key" are.
    # Plurals ("tokens", "passwords") and split compounds
    # ("pass_word", "passWord", "pass phrase") are the same label
    # respelled; invisible padding and lookalike letters do not
    # unlabel it either ("pass\u200bword", "p\u0430ssword",
    # fullwidth). Masking is the safe direction: a false hit
    # hides one example value, a miss prints a secret.
    # Exact PWD/OLDPWD are the shell's working-directory variables,
    # not passwords: every interactive shell exports PWD, so treating
    # it as a credential scrubbed the cwd prefix out of every receipt
    # path ("file does not exist: ***index.html"). DB_PWD, a bare
    # lowercase "pwd", and every other pwd compound stay sensitive.
    if str(name) in ("PWD", "OLDPWD"):
        return False
    text = str(name)
    if not text.isascii():
        text = unicodedata.normalize("NFKC", text).translate(
            _SENSITIVE_CONFUSABLES)
        text = "".join(ch for ch in text
                       if unicodedata.category(ch) not in ("Cf", "Cc"))
    # Leet respellings are the same label ("p@ssword", "s3cret",
    # "t0ken"): @/$ join the part instead of splitting it, digits
    # fold in the per-part forms below.
    text = text.replace("@", "a").replace("$", "s")
    parts = [p.lower() for p in re.findall(
        r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", text)]

    def form_sensitive(form):
        if form in _SENSITIVE_KEY_WORDS:
            return True
        if form.endswith("s") \
                and form[:-1] in _SENSITIVE_KEY_WORDS:
            return True
        # Separator dropped: "passwordhash" / "secretkey" /
        # "sessionid" / "dbpassword" printed their values
        # verbatim while "password_hash" masked.
        for word in _SENSITIVE_KEY_WORDS:
            if form.startswith(word) and form[len(word):] \
                    .rstrip("0123456789").rstrip("s") \
                    in _SENSITIVE_SUFFIXES:
                return True
        if form in ("possession", "obsession"):
            return False  # ends in "session" innocently
        return any(form.endswith(word) and len(form) > len(word)
                   for word in _SENSITIVE_STRONG_END)

    # The joined form too: camel splitting cuts "PAssword" (a
    # small-caps prefix folded to capitals) into PA + ssword,
    # neither of which is the label the joined name spells.
    for part in parts + ["".join(parts)]:
        # Digit suffixes ("password1", "token2", "pin1") and leet
        # digits do not unlabel the word either.
        forms = {part, part.rstrip("0123456789"),
                 part.translate(_LEET),
                 part.rstrip("0123456789").translate(_LEET)}
        if any(form_sensitive(form) for form in forms):
            return True
    for first, second in zip(parts, parts[1:]):
        if first == "pass" and second in ("word", "code", "phrase"):
            return True
        if first in ("recovery", "backup") and second.rstrip(
                "0123456789") in ("code", "codes", "key", "seed",
                                   "phrase"):
            return True
        if first == "seed" and second == "phrase":
            return True
    joined = "".join(parts)
    return any(part in joined for part in _SENSITIVE_KEY_JOINED)


_SECRET_TRIGGER_RE = re.compile(
    r"token|secret|s3cret|t0ken|passw|p@ssword|passcode|passphrase|"
    r"pwd|otp|totp|mfa|pin|cvv|ssn|cred|mnemonic|dsn|recovery|"
    r"backup|seed|api[-_ ]?key|database[-_ ]?url|"
    r"connection[-_ ]?string|"
    r"auth|credential|private|session|cookie|signature|bearer|"
    # Compound key labels the assignment judge already calls
    # sensitive (AccountKey=, access-key-id=, signing_key=,
    # db_pass=) carried no trigger substring, so redact_secrets
    # returned before ever judging the label.
    r"account[-_ ]?key|access[-_ ]?key|signing[-_ ]?key|"
    r"encryption[-_ ]?key|master[-_ ]?key|ssh[-_ ]?key|"
    r"license[-_ ]?key|db[-_]?pass|"
    r"basic\s|://[^/\s]*@|[?&;#](?:key|code|sig|jwt)="
    # Known-token shapes are secrets even unlabelled (a bare
    # sk-.../ghp_.../JWT in a task, needle or command output):
    # the prefix alone triggers, redact_secrets judges the shape.
    r"|sk[-_]|rk_|whsec_|AIza|glpat-|npm_|pypi-|hf_|shpat_|SG\.|"
    r"gh[pousr]_|github_pat_|AKIA|(?-i:ASIA)|xox[baprs]-|eyJ|"
    r"ya29\.|(?-i:AGE-SECRET-KEY)|gsk_|xai-|pplx-|dop_v1_|"
    r"sq0(?:atp|csp)-|r8_|xapp-|mfa\.",
    re.IGNORECASE)
# Necessary-condition cores for the trigger above: every match
# contains one of these substrings once lowered ("pass" covers
# passw/passcode/passphrase, "cred" covers credential, "otp"
# covers totp, the api/database/connection spellings are spelled
# out). The bare alternation search cost ~0.3us/char -- it runs
# over whole document/text evidence and every receipt string, so
# a 450KB document paid ~130ms to learn it mentions no secret.
# C-speed substring scans over one lowered copy settle the
# no-trigger case ~15x faster; a core hit still confirms with
# the exact regex, so verdicts are unchanged. The only
# non-ASCII characters re.IGNORECASE matches against ASCII
# letters are İ/ı (i), K (k) and ſ (s): text carrying one skips
# the prefilter and pays the regex, exactly as before.
_SECRET_TRIGGER_CORES = (
    "token", "secret", "s3cret", "t0ken", "pass", "p@ssword",
    "pwd", "otp", "mfa", "pin", "cvv", "ssn", "cred",
    "mnemonic", "dsn", "recovery", "backup", "seed",
    "apikey", "api-key", "api_key", "api key",
    "databaseurl", "database-url", "database_url", "database url",
    "connectionstring", "connection-string", "connection_string",
    "connection string", "auth", "private", "session", "cookie",
    "accountkey", "account-key", "account_key", "account key",
    "accesskey", "access-key", "access_key", "access key",
    "signingkey", "signing-key", "signing_key", "signing key",
    "encryptionkey", "encryption-key", "encryption_key",
    "encryption key", "masterkey", "master-key", "master_key",
    "master key", "sshkey", "ssh-key", "ssh_key", "ssh key",
    "licensekey", "license-key", "license_key", "license key",
    "dbpass", "db-pass", "db_pass",
    "signature", "bearer", "basic", "://",
    "key=", "code=", "sig=", "jwt=",
    "sk-", "sk_", "rk_", "whsec_", "aiza", "glpat-", "npm_",
    "pypi-", "hf_", "shpat_", "sg.", "ghp_", "gho_", "ghu_",
    "ghs_", "ghr_", "github_pat_", "akia", "asia", "xox", "eyj",
    "ya29.", "age-secret-key", "gsk_", "xai-", "pplx-",
    "dop_v1_", "sq0", "r8_", "xapp-", "mfa.")
_IGNORECASE_SPECIALS = ("İ", "ı", "K", "ſ")


@functools.lru_cache(maxsize=16)
def _core_occurrence_re(cores):
    """(lookahead regex, {core: delta}) enumerating every core
    occurrence in lowered text, or None when two cores could
    start at the same position with different deltas (one a
    prefix of the other, or one core carrying two deltas) and
    enumeration could miss the second attempt. A same-delta
    prefix pair ("mfa"/"mfa.") attempts the identical position
    either way, so the longest capture settles it; refusing
    that pair disabled this path for the whole trigger set and
    every short string paid one substring search per core.
    Short strings (receipt fields, needles, member names)
    otherwise pay ~100 finds to learn a 30-char needle
    mentions no secret."""
    delta_by_core = {}
    for core in cores:
        name, delta = core if isinstance(core, tuple) else (core, 0)
        if delta_by_core.setdefault(name, delta) != delta:
            return None
    names = sorted(delta_by_core, key=len, reverse=True)
    for i, name in enumerate(names):
        if any(name.startswith(other)
               and delta_by_core[other] != delta_by_core[name]
               for other in names[i + 1:]):
            return None
    return (re.compile("(?=(" + "|".join(map(re.escape, names))
                       + "))"), delta_by_core)


def _prefiltered_search(pattern, cores, text: str,
                        anchored: bool = False,
                        lowered: str = None) -> bool:
    """bool(pattern.search(text)) for a big IGNORECASE alternation
    whose every match contains one of `cores` lowered. Exact:
    no core (and no IGNORECASE special) means no match; a core
    hit is confirmed by the pattern itself. With anchored=True
    every match additionally starts at a core occurrence (cores
    may carry a (core, delta) pair when the match starts delta
    chars before the core, e.g. "?key="), so confirmation tries
    the pattern only at core occurrences instead of rescanning
    the whole text -- a trigger word at the end of a 450KB
    document otherwise paid the full alternation scan to reach
    it."""
    if not text.isascii() and any(
            ch in text for ch in _IGNORECASE_SPECIALS):
        return bool(pattern.search(text))
    if lowered is None:
        lowered = text.lower()
    if anchored:
        if len(text) <= 96:
            occurrence = _core_occurrence_re(tuple(cores))
            if occurrence is not None:
                regex, delta_by_core = occurrence
                # Bool only, so attempt order is irrelevant;
                # every core occurrence is enumerated, overlaps
                # included (lookahead advances one char).
                return any(
                    match.start() >= delta_by_core[match.group(1)]
                    and pattern.match(
                        text,
                        match.start() - delta_by_core[match.group(1)])
                    for match in regex.finditer(lowered))
        return next(_core_anchored_finditer(
            pattern, text, lowered, cores), None) is not None
    if not any(core in lowered for core in cores):
        return False
    return bool(pattern.search(text))


# Anchored cores for the trigger: every alternative starts with
# one of these (query alternatives start one char before their
# core; "totp" needs its own core, "otp" alone anchors inside
# it). "pass" anchors passw/passcode/passphrase attempts.
_SECRET_TRIGGER_ANCHORS = tuple(
    (core, 1) if core in ("key=", "code=", "sig=", "jwt=")
    else core for core in _SECRET_TRIGGER_CORES) + ("totp",)


_USERINFO_RE = re.compile(r"(://)[^/@\s'\"]*@")
_USERINFO_CAPTURE_RE = re.compile(r"://([^/@\s'\"]*)@")
_BEARER_RE = re.compile(
    r"\b(Bearer|Basic)(\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
# Authorization with any scheme ("Authorization: Token <secret>",
# "Authorization: ApiKey <secret>"): masking only the scheme word
# as the assignment value left the credential itself in place.
_AUTHORIZATION_RE = re.compile(
    r"\b(Authorization\s*[:=]\s*)([A-Za-z][\w-]*\s+)?"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;'\"]+)", re.IGNORECASE)
_SCHEME_TOKEN_RE = re.compile(
    r"\b(Token|ApiKey|API-Key)(\s+)[A-Za-z0-9._~+/=-]{6,}",
    re.IGNORECASE)
_PRIVATE_KEY_RE = re.compile(
    r"(-----BEGIN [A-Z ]*PRIVATE KEY-----)"
    r"[A-Za-z0-9+/=\s]*?"
    r"(-----END [A-Z ]*PRIVATE KEY-----|$)",
    re.IGNORECASE)
# "the password is <secret>" prose: no = or : for the assignment
# patterns to match. Common non-secret completions stay readable.
_SECRET_IS_RE = re.compile(
    r"\b(password|passphrase|secret|api[-_ ]?key|access[-_ ]?token)"
    r"(\s*:\s*is\s+|\s+is\s+)(\"[^\"]*\"|'[^']*'|[^\s,;'\"]+)",
    re.IGNORECASE)
_SECRET_IS_STOPWORDS = frozenset({
    "required", "incorrect", "missing", "optional", "enabled",
    "disabled", "protected", "encrypted", "changed", "expired",
    "invalid", "accepted", "rejected", "provided", "specified",
    "configured", "empty", "blank", "wrong", "correct", "valid",
    "present", "absent", "hidden", "visible", "unknown", "stored",
    "hashed", "salted", "rotated", "revoked", "needed", "set",
    "unset", "none", "null", "true", "false"})
# name=value / name: value / "name": "value" / --name value, where the
# callback decides whether the name is a credential label. Values stop
# at whitespace/quote/&/; so surrounding prose survives. Two patterns:
# a colon value must not swallow a URL query ("https://h/?api_key=..."
# is not a "https:" assignment), so it stops at "?" too. The name
# charset admits the respellings _is_sensitive_key already folds --
# zero-width padding ("pass\u200bword="), small-caps/confusable
# letters, percent/entity-encoded characters ("api%5fkey=",
# "api&#95;key=") -- which the ASCII-only name pattern never matched,
# so the labelled value rode out verbatim.
_LABEL_CHAR = (r"(?:[\w.@%-]|&#x?[0-9a-fA-F]+;"
               r"|\\u[0-9a-fA-F]{4}|[\u200b-\u200f\ufeff])")
_LABEL_NAME = (r"(?:--[^\W\d_]" + _LABEL_CHAR + r"*"
               r"|[^\W\d_]" + _LABEL_CHAR + r"*)")
_ASSIGN_RES = (
    re.compile(
        r"(?<![\w-])(?P<quote>[\"']?)"
        r"(?P<name>" + _LABEL_NAME + r")(?P=quote)"
        r"(?P<sep>\s*=\s*)"
        r"(?P<value>\"[^\"]*\"|'[^']*'"
        r"|(?:&#x?[0-9a-fA-F]+;)+|[^\s&;,'\"`]+)"),
    re.compile(
        r"(?<![\w-])(?P<quote>[\"']?)"
        r"(?P<name>--[^\W\d_]" + _LABEL_CHAR + r"*)(?P=quote)"
        r"(?P<sep>\s+)"
        r"(?P<value>\"[^\"]*\"|'[^']*'"
        r"|(?:&#x?[0-9a-fA-F]+;)+|[^\s&;,'\"`]+)"),
    re.compile(
        r"(?<![\w-])(?P<quote>[\"']?)"
        r"(?P<name>" + _LABEL_NAME + r")(?P=quote)"
        r"(?P<sep>\s*:\s*)"
        r"(?P<value>\"[^\"]*\"|'[^']*'"
        r"|(?:&#x?[0-9a-fA-F]+;)+|[^\s&;,'\"`?]+)"),
    # Encoded separator: "api_key&#61;<secret>", "api_key%3D<secret>".
    re.compile(
        r"(?<![\w-])(?P<quote>[\"']?)"
        r"(?P<name>" + _LABEL_NAME + r")(?P=quote)"
        r"(?P<sep>&#61;|&#x3d;|%3d|&equals;|&#58;|&#x3a;"
        r"|%3a|&colon;)"
        r"(?P<value>\"[^\"]*\"|'[^']*'"
        r"|(?:&#x?[0-9a-fA-F]+;)+|[^\s&;,'\"`]+)",
        re.IGNORECASE),
)
# Necessary separators per _ASSIGN_RES pattern, in order: a text
# with no "=" cannot match the =-assignment pattern however many
# trigger words it carries. Each pattern scan over a 450KB
# document cost ~30-120ms, and labelled/redact ran all of them
# plus every shape pattern below whenever one trigger word
# ("token count is 5") appeared anywhere in the evidence.
_ASSIGN_SEPS = (("=",), ("--",), (":",),
                ("&#61;", "&#x3d;", "%3d", "&equals;", "&#58;",
                 "&#x3a;", "%3a", "&colon;"))
_QUERY_SECRET_RE = re.compile(
    r"[?&;#](?:key|code|sig|jwt)=([^&\s'\"]+)", re.IGNORECASE)
_QUERY_SECRET_SUB_RE = re.compile(
    r"([?&;#](?:key|code|sig|jwt)=)[^&\s'\"]+", re.IGNORECASE)
# Necessary lowered cores per shape pattern (see
# _prefiltered_search): no core, no possible match.
_BEARER_CORES = ("bearer", "basic")
_SCHEME_TOKEN_CORES = ("token", "apikey", "api-key")
_SECRET_IS_CORES = (
    "password", "passphrase", "secret", "apikey", "api-key",
    "api_key", "api key", "accesstoken", "access-token",
    "access_token", "access token")
_QUERY_SECRET_CORES = ("key=", "code=", "sig=", "jwt=")

# Known-token shapes: credentials by form, no label needed. This
# is the canonical copy -- explain/scaffold/checks mirror it for
# detection/masking in their own contexts (keep in step), but
# redact_secrets below is the choke point every receipt surface
# renders through, so a bare token in a task/check name/needle/
# path/command output/evidence excerpt masks there even when no
# check-specific scrubber ever saw it. Assignment-shaped only
# labels are NOT here: redact_secrets' assignment handling (with
# its stopwords) owns those, so "password: required" stays prose.
# The JWT alternative takes the signature segment too: stopping
# at the second dot left the signature -- the part that proves
# possession -- in the receipt. Distinctive prefixes carry no
# word boundary: a token glued to a letter prefix
# ("xxxxghp_...") is still the token, and requiring \b leaked
# its first 20 chars into a truncated data-cell excerpt.
# sk- keeps its boundary ("task-force" is prose).
_SECRET_TOKEN_RE = re.compile(
    r"\bsk-[A-Za-z0-9_-]{8,}"
    # Underscore respelling and a distinctive glued prefix:
    # "sk_live274..." and "xxsk-live274..." reconstruct as the
    # token; generic glued sk- stays prose ("disk-drive...").
    r"|\bsk_[A-Za-z0-9][A-Za-z0-9_-]{7,}"
    r"|sk-(?:live|test|proj|ant)(?=[-_]?[A-Za-z0-9_-]*\d)"
    r"[A-Za-z0-9_-]{8,}"
    # Punctuation-split known token ("sk-" + "liv.e274CA.NARY..."):
    # removing the dots reconstructs it; a digit and length
    # floor keep dotted slugs readable.
    r"|\b(?:sk|gh[pousr]|glpat|npm|hf)[-_]"
    r"(?=[A-Za-z0-9._-]{16,}(?![A-Za-z0-9._-]))"
    r"(?=[A-Za-z0-9._-]*\d)"
    r"[A-Za-z0-9]+(?:[._][A-Za-z0-9]+){2,}"
    r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}"
    r"|whsec_[A-Za-z0-9]{16,}"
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
    r"|(?-i:ASIA[0-9A-Z]{16})"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|xapp-[0-9]-[A-Za-z0-9-]{10,}"
    # Telegram bot token, Discord MFA / bot token shapes.
    r"|\b\d{6,}:[A-Za-z0-9_-]{30,}\b"
    r"|mfa\.[\w-]{20,}"
    r"|\b[\w-]{24,}\.[\w-]{6}\.[\w-]{27,}\b"
    r"|ya29\.[0-9A-Za-z_-]{16,}"
    r"|(?-i:AGE-SECRET-KEY-1[0-9A-Z]{20,})"
    r"|gsk_[A-Za-z0-9]{20,}"
    r"|xai-[A-Za-z0-9]{20,}"
    r"|pplx-[A-Za-z0-9]{20,}"
    r"|dop_v1_[a-f0-9]{32,}"
    r"|sq0(?:atp|csp)-[0-9A-Za-z_-]{16,}"
    r"|r8_[A-Za-z0-9]{20,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\s*\.\s*[A-Za-z0-9_-]{10,}\s*\."
    r"\s*[A-Za-z0-9_-]*",
    re.IGNORECASE)
_SECRET_TOKEN_CORES = (
    "sk-", "sk_", "rk_", "whsec_", "aiza", "glpat-", "npm_",
    "pypi-", "hf_", "shpat_", "sg.", "ghp_", "gho_", "ghu_",
    "ghs_", "ghr_", "github_pat_", "akia", "asia", "xox", "eyj",
    "ya29.", "age-secret-key", "gsk_", "xai-", "pplx-",
    "dop_v1_", "sq0", "r8_", "xapp-", "mfa.")
# Full shape mask for contexts that mask a value outright (data
# cells, explain): assignment labels and DSN userinfo keep their
# label/scheme so the receipt still says what was there.
_SECRET_SHAPED_RE = re.compile(
    # Compound labels count (client_secret=, dbpassword=,
    # my_api_token_value=, session_id=, AccountKey=): the label
    # must END in a credential component (plus an optional
    # value/id/hash suffix), so "author=", "tokenizer=",
    # "secretary=", "passwordless=", "monkey=" and "hairpin="
    # stay prose. Short words (auth/pin/pwd/pass) need a
    # separator or a word boundary of their own, never a glued
    # prefix ("oauth=", "hairpin=").
    r"\b(?P<label>authorization\s*:\s*"
    r"(?:(?:token|bearer|basic)\s+)?)\S{4,}"
    r"|\b(?P<label2>(?:[A-Za-z][A-Za-z0-9_-]{0,63}?)?"
    r"(?:secret|password|passwd|passphrase|passcode|token|"
    r"credential|session|cookie|signature|bearer|"
    r"api[_-]?key|access[_-]?key|account[_-]?key|"
    r"private[_-]?key|signing[_-]?key|encryption[_-]?key|"
    r"master[_-]?key)"
    r"(?:[_-]?(?:key|token|secret|password|id|value|hash|code|phrase))?"
    r"\s*[:=]\s*)\S{4,}"
    r"|\b(?P<label3>(?:[A-Za-z][A-Za-z0-9_-]{0,63}?[_-])?"
    r"(?:auth|pwd|otp|totp|mfa|pin|cvv|mnemonic|dsn|"
    r"seed[_-]?phrase|recovery[_-]?code|"
    r"backup[_-]?code|connection[_-]?string|database[_-]?url)"
    r"(?:[_-](?:key|token|secret|password|id|value|hash|code|phrase))?"
    r"\s*[:=]\s*)\S{4,}"
    r"|\b(?P<label4>[A-Za-z][A-Za-z0-9_-]{0,63}?[_-]pass"
    r"(?:[_-](?:key|token|secret|password|id|value|hash|code|phrase))?"
    r"\s*[:=]\s*)\S{4,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
    r"|\bBearer\s+[A-Za-z0-9._-]{16,}"
    r"|\bBasic\s+(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/=]{16,}"
    r"|(?P<dsn>://[^\s/:@]+:)[^\s/@]+@"
    # Token-in-username userinfo (https://<token>@host): a long
    # username alone is a credential, not a name.
    r"|(?P<dsn2>://)[^\s/:@]{12,}@"
    r"|" + _SECRET_TOKEN_RE.pattern,
    re.IGNORECASE)
_SECRET_SHAPED_CORES = (
    "secret", "password", "pass", "token", "api", "access",
    "account", "auth", "credential", "private", "begin", "bearer",
    "basic", "session", "cookie", "signature", "pwd", "otp",
    "totp", "mfa", "pin", "cvv", "mnemonic", "dsn", "seed",
    "recovery", "backup", "connection", "database", "signing",
    "encryption", "master", "authorization", "://", "ap1",
    "p@ssw0rd", "t0ken", "s3cret") \
    + _QUERY_SECRET_CORES + _SECRET_TOKEN_CORES
# _QUERY_SECRET_CORES belongs here (settle round 227): a bare
# "?key=..." fragment carries no other core, so the gate
# returned False while labelled extraction and redaction
# both treated the value as a credential -- a perf gate
# must never weaken detection.
# Whitespace-dropped folded view variant: word boundaries are
# re-validated against the original spacing (see _folded_spans),
# so the pattern itself must not demand them in the glued view.
# Dropped-view variant: no word boundaries (re-validated
# against original spacing in _folded_spans), no label prefix
# (the glued preceding word is validated there instead -- a
# lazy prefix over one glued 450KB prose word was quadratic),
# and bounded values (a greedy \S+ over the glued view
# rescanned to end-of-text at every label).
_SECRET_SHAPED_NOB_RE = re.compile(
    _SECRET_SHAPED_RE.pattern.replace(r"\b", "")
    .replace(r"(?:[A-Za-z][A-Za-z0-9_-]{0,63}?)?", "")
    .replace(r"(?:[A-Za-z][A-Za-z0-9_-]{0,63}?[_-])?", r"(?:[_-])?")
    .replace(r"[A-Za-z][A-Za-z0-9_-]{0,63}?[_-]pass", r"[_-]pass")
    .replace(r"\S{4,}", r"\S{4,256}"),
    re.IGNORECASE)



# Adjacent/glued labelled values (secrets round 7): the assignment
# patterns only knew name=value / name: value / --name value, so
# "api_key -> <v>", "[api_key] <v>", '"api_key" "<v>"',
# "ENV API_KEY <v>", a label on the line above its value,
# filename/path labels ("password-<v>.txt", "secret_<v>.log",
# "/token/<v>/x"), dotted/slashed labels ("api.key=", "api/key=")
# and camel-glued labels ("ApiKey<v>", "token<v>") rode verbatim
# through every surface, and mask_secret_shaped additionally
# missed quoted JSON ("{"api_key": "<v>"}") and "--api-key <v>"
# that redact_secrets caught. One pass here serves redact, mask,
# extraction and detection. Weak separators (bare space/newline,
# filename dash, camel glue) require a credential-plausible
# value (length plus digit/mixed-case/symbol) so honest prose
# ("token count", "secret recipe", "password-reset.txt",
# "tokenizer", "secretary") stays readable; strong separators
# (arrow, pipe, bracket/quoted label, flag, spaced label) mask
# any non-stopword value.
_ADJ_STRONG_CORE = (
    r"secret|password|passwd|passphrase|passcode|token|credential|"
    r"session|cookie|signature|bearer|"
    r"api(?:[-_./ ]|%5f|&#95;|&#x5f;|\\u005f)?key|"
    r"access[-_./ ]?key|account[-_./ ]?key|private[-_./ ]?key|"
    r"signing[-_./ ]?key|encryption[-_./ ]?key|master[-_./ ]?key|"
    r"seed[-_ ]?phrase|recovery[-_ ]?code|backup[-_ ]?code|"
    r"connection[-_ ]?string|database[-_ ]?url|"
    r"p@ssw0rd|t0ken|s3cret|ap1[-_./ ]?key")
_ADJ_SHORT_CORE = r"auth|pwd|otp|totp|mfa|pin|cvv|ssn|mnemonic|dsn"
_ADJ_SUFFIX = (r"(?:[-_./ ]?(?:key|token|secret|password|id|"
               r"value|hash|code|phrase))?")
_ADJ_LABEL = (
    r"(?:(?<![A-Za-z0-9])(?:[A-Za-z][A-Za-z0-9]{0,31}[-_./])?"
    r"(?:" + _ADJ_STRONG_CORE + r"|" + _ADJ_SHORT_CORE + r")"
    + _ADJ_SUFFIX +
    r"|(?<![A-Za-z0-9])[A-Za-z]{1,16}(?:" + _ADJ_STRONG_CORE + r")"
    + _ADJ_SUFFIX + r")")
_ADJ_VALUE = r"\"[^\"]*\"|'[^']*'|[^\s&;,'\"`]+"
# Anchored label: the scan attempts the pattern only at a core
# occurrence (see _core_anchored_finditer), so the head starts
# at the core itself -- a glued/sep prefix ("dbpassword",
# "my_api_key") is simply not part of the head, the value
# still masks. Strong cores relax the left boundary for that;
# short cores keep it ("oauth", "hairpin" stay prose). A full
# alternation scan per pattern over a large document cost
# seconds; anchored attempts are proportional to label words.
_ADJ_LABEL_ANCHORED = (
    r"(?:(?:" + _ADJ_STRONG_CORE + r")" + _ADJ_SUFFIX +
    r"|(?<![A-Za-z0-9])(?:[A-Za-z][A-Za-z0-9]{0,31}[-_./])?"
    r"(?:" + _ADJ_SHORT_CORE + r")" + _ADJ_SUFFIX + r")")
_ADJ_ANCHOR_CORES = (
    "secret", "password", "passwd", "passphrase", "passcode",
    "token", "credential", "session", "cookie", "signature",
    "bearer", "api", "access", "account", "private", "signing",
    "encryption", "master", "seed", "recovery", "backup",
    "connection", "database", "p@ssw0rd", "t0ken", "s3cret",
    "ap1", "auth", "pwd", "otp", "totp", "mfa", "pin", "cvv",
    "ssn", "mnemonic", "dsn")
# (pattern, strong, gate markers or None for anchored scan)
_ADJ_PATTERNS = (
    (re.compile(r"(?P<head>[\"']" + _ADJ_LABEL + r"[\"']\s*:\s*[\"'])"
                r"(?P<value>[^\"']+)(?P<tail>[\"'])",
                re.IGNORECASE), True, ('"', "'")),
    # Plain assignment with a label the shaped pattern's core
    # list misses (leet/dotted/slashed/short: "p@ssw0rd=",
    # "api.key=", "ssn="): redact's assignment judge caught
    # these, mask did not.
    (re.compile(r"(?P<head>" + _ADJ_LABEL_ANCHORED + r"\s*[:=]\s*)"
                r"(?P<value>" + _ADJ_VALUE + r")",
                re.IGNORECASE), True, None),
    (re.compile(r"(?P<head>(?:\[" + _ADJ_LABEL + r"\]|\("
                + _ADJ_LABEL + r"\)|[\"']" + _ADJ_LABEL
                + r"[\"'])\s*(?:[:=]\s*)?)"
                r"(?P<value>" + _ADJ_VALUE + r")",
                re.IGNORECASE), False, ("[", "(", '"', "'")),
    (re.compile(r"(?P<head>" + _ADJ_LABEL_ANCHORED
                + r"\s*(?:->|=>|:=|\||\s[-\u2014\u2013]\s|"
                r"[\u2014\u2013]|&#58;|&#x3a;|%3a|&colon;|"
                r"&#61;|&#x3d;|%3d|&equals;)\s*)"
                r"(?P<value>" + _ADJ_VALUE + r")",
                re.IGNORECASE), True,
     ("->", "=>", ":=", "|", "\u2014", "\u2013", " - ",
      "&#", "%3", "&colon", "&equals")),
    (re.compile(r"(?P<head>--" + _ADJ_LABEL + r"\s+)"
                r"(?P<value>" + _ADJ_VALUE + r")",
                re.IGNORECASE), True, ("--",)),
    (re.compile(r"(?P<head>(?:a\s*p\s*i\s*[-_ ]?\s*k\s*e\s*y|"
                r"p\s*a\s*s\s*s\s*w\s*o\s*r\s*d|"
                r"t\s*o\s*k\s*e\s*n|s\s*e\s*c\s*r\s*e\s*t)"
                r"\s*[:=]\s*)"
                r"(?P<value>" + _ADJ_VALUE + r")",
                re.IGNORECASE), True,
     ("a p i", "t o k e n", "s e c r e t", "p a s s")),
    (re.compile(r"(?P<head>" + _ADJ_LABEL_ANCHORED
                + r"(?:[ \t]+|\s*\n\s*))"
                r"(?P<value>" + _ADJ_VALUE + r")",
                re.IGNORECASE), False, None),
    (re.compile(r"(?P<head>" + _ADJ_LABEL_ANCHORED + r"[-_/])"
                r"(?P<value>[A-Za-z0-9][A-Za-z0-9_-]{9,})",
                re.IGNORECASE), False, None),
    (re.compile(r"(?P<head>" + _ADJ_LABEL_ANCHORED + r")"
                r"(?P<value>(?-i:[A-Z0-9])[A-Za-z0-9_-]{11,})",
                re.IGNORECASE), False, None),
)
_ADJ_CORES = (
    "token", "secret", "password", "pass", "api", "ap1", "auth",
    "bearer", "session", "cookie", "credential", "signature",
    "pwd", "otp", "pin", "cvv", "ssn", "mnemonic", "dsn", "seed",
    "recovery", "backup", "connection", "database", "private",
    "access", "account", "signing", "encryption", "master",
    "t0ken", "s3cret", "p@ssw0rd",
    "a p i", "t o k e n", "s e c r e t", "p a s s")
_ADJ_COMMON_VALUES = frozenset({
    "count", "total", "rotation", "recipe", "refresh", "reset",
    "policy", "field", "column", "name", "type", "status",
    "check", "example", "value", "values", "length", "format",
    "header", "prefix", "suffix", "manager", "service", "client",
    "server", "handler", "provider", "store", "file", "path"})


def _adjacent_value_ok(value: str, strong: bool) -> bool:
    cleaned = _clean_secret_value(value).strip("<>[](){}")
    lowered = cleaned.lower()
    if len(cleaned) < 4 or lowered in _NON_SECRET_VALUES \
            or lowered in _ADJ_COMMON_VALUES:
        return False
    if strong or value[:1] in "\"'":
        return True
    if len(cleaned) < 8:
        return False
    has_digit = any(ch.isdigit() for ch in cleaned)
    has_alpha = any(ch.isalpha() for ch in cleaned)
    mixed = any(ch.isupper() for ch in cleaned) \
        and any(ch.islower() for ch in cleaned)
    symbol = any(ch in "-_./+=" for ch in cleaned)
    return (has_digit and has_alpha) or mixed \
        or (symbol and len(cleaned) >= 10)


def _adjacent_head_is_pwd(head: str) -> bool:
    # Exact PWD/OLDPWD are the shell's working-directory
    # variables, not passwords (same rule as _is_sensitive_key);
    # DB_PWD and lowercase pwd stay sensitive.
    stripped = head.strip().lstrip('-([("\'')
    return bool(re.match(r"(?:PWD|OLDPWD)(?![A-Za-z0-9])",
                         stripped))


def _adjacent_suspicious(lowered: str) -> bool:
    return any(core in lowered for core in _ADJ_CORES)


def _adjacent_matches(text: str, pattern, gate):
    lowered = text.lower()
    if gate is None:
        yield from _core_anchored_finditer(
            pattern, text, lowered, _ADJ_ANCHOR_CORES)
    elif any(marker in lowered for marker in gate):
        yield from pattern.finditer(text)


def _adjacent_ok(match, strong, pattern) -> bool:
    # The spaced-label pattern also matches the plain spelling;
    # only a head carrying whitespace is its case.
    if pattern is _ADJ_PATTERNS[5][0] and not any(
            ch.isspace() for ch in match.group("head")):
        return False
    return not _adjacent_head_is_pwd(match.group("head")) \
        and _adjacent_value_ok(match.group("value"), strong)


def _mask_adjacent_labelled(text: str) -> str:
    if not _adjacent_suspicious(text.lower()):
        return text
    for pattern, strong, gate in _ADJ_PATTERNS:
        parts, pos = [], 0
        for match in _adjacent_matches(text, pattern, gate):
            if match.start() < pos \
                    or not _adjacent_ok(match, strong, pattern):
                continue
            tail = match.groupdict().get("tail") or ""
            parts.append(text[pos:match.start()])
            parts.append(match.group("head") + "***" + tail)
            pos = match.end()
        if parts:
            parts.append(text[pos:])
            text = "".join(parts)
    # Suffix-glued value ("<v>token"): manual core scan, a
    # regex over every word backtracked on large prose.
    lowered = text.lower()
    spans = []
    for label in ("token", "secret", "password"):
        start = lowered.find(label)
        while start >= 0:
            end = start + len(label)
            lo = start
            while lo > 0 and text[lo - 1].isalnum():
                lo -= 1
            value = text[lo:start]
            if len(value) >= 10 \
                    and (end >= len(text)
                         or not text[end].isalnum()) \
                    and any(ch.isdigit() for ch in value) \
                    and any(ch.isupper() for ch in value) \
                    and any(ch.islower() for ch in value):
                spans.append((lo, start))
            start = lowered.find(label, start + 1)
    if spans:
        spans.sort()
        parts, pos = [], 0
        for lo, hi in spans:
            if hi <= pos:
                continue
            parts.append(text[pos:lo])
            parts.append("***")
            pos = hi
        parts.append(text[pos:])
        text = "".join(parts)
    return text


def _adjacent_labelled_values(text: str) -> list:
    if not _adjacent_suspicious(text.lower()):
        return []
    values = []
    for pattern, strong, gate in _ADJ_PATTERNS:
        for match in _adjacent_matches(text, pattern, gate):
            if _adjacent_ok(match, strong, pattern):
                cleaned = _clean_secret_value(
                    match.group("value")).strip("<>[](){}")
                if cleaned not in values:
                    values.append(cleaned)
    return values

def _cores_present(text: str, lowered: str, cores) -> bool:
    """Any core in lowered text; IGNORECASE-special text always
    counts as present (the pattern itself then decides)."""
    if not text.isascii() and any(
            ch in text for ch in _IGNORECASE_SPECIALS):
        return True
    # One C substring search per core over the shared lowered
    # copy. The lookahead-alternation scan this replaced for
    # short strings tried every core at every position and
    # measured slower than the finds at needle and joined-
    # needle lengths alike (loop240); the boolean is the same
    # either way -- a core occurrence in lowered text.
    return any(core in lowered for core in cores)

# PII shapes (canonical copy; checks' data mask delegates here):
# validated where a checksum/range exists so an ordinary long id
# or date-shaped number stays readable. A customer's SSN/card/
# email/IBAN in a task, needle, name, path or evidence excerpt is
# receipt text republished to whoever reads the bundle, exactly
# like a credential, so every surface masks it the same way.
# Separator/case respellings are the same identifier: a dotted
# SSN/card, a lowercase or dashed IBAN (mod-97 still validates),
# and the "[at] ... dot ..." email spelling all reconstruct
# verbatim, so they mask like the canonical forms. The
# obfuscated-email local part must carry a dot/digit/underscore
# so "look at example dot com" prose stays readable.
_PII_RE = re.compile(
    r"(?P<ssn>\b\d{3}[- .]\d{2}[- .]\d{4}\b)"
    r"|(?P<card>\b(?:\d[ .-]?){12,18}\d\b)"
    r"|(?P<iban>\b[A-Za-z]{2}\d{2}(?:[- ]?[A-Za-z0-9]{4}){2,7}"
    r"(?:[- ]?[A-Za-z0-9]{1,3})?\b)"
    r"|(?P<email>[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\."
    r"[A-Za-z]{2,})"
    r"|(?P<obfemail>[A-Za-z][A-Za-z0-9._%+-]*"
    r"(?:[._%+-][A-Za-z0-9._%+-]*|\d[A-Za-z0-9._%+-]*)"
    r"\s*(?:\[at\]|\(at\)|\bat\b)\s*"
    r"[A-Za-z0-9-]+(?:\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"[A-Za-z0-9-]+)+)",
    re.IGNORECASE)
# _PII_RE above is the specification; _PiiScanner below is the
# scan that runs. As one alternation it is quadratic on a huge
# hex/digit token (a scaffold column name, a data cell): the
# obfuscated-email alternative tries every letter position and
# backtracks its nested charset runs to end-of-token at each
# (~0.5s at 400 chars, ~11s at 1k contended), and the email
# alternative rescans the token seeking "@" from every
# position. The scanner replicates the alternation's
# leftmost-first semantics family by family -- digit shapes
# (ssn/card/iban, bounded alternatives, regex search as-is),
# email anchored at each "@" (local part is the charset run
# ending there), obfuscated email anchored at each at-marker
# (local part is the charset run before it, longest local end
# first, exactly the regex's backtrack order) -- and picks the
# smallest start, ties by alternative order. Candidates are
# cached across the advancing searches of one masking pass, so
# a candidate that loses to an earlier match is not rescanned.
_PII_DIGIT_RE = re.compile(
    r"(?P<ssn>\b\d{3}[- .]\d{2}[- .]\d{4}\b)"
    r"|(?P<card>\b(?:\d[ .-]?){12,18}\d\b)"
    r"|(?P<iban>\b[A-Za-z]{2}\d{2}(?:[- ]?[A-Za-z0-9]{4}){2,7}"
    r"(?:[- ]?[A-Za-z0-9]{1,3})?\b)",
    re.IGNORECASE)
_EMAIL_DOMAIN_RE = re.compile(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_EMAIL_LOCAL_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    "0123456789._%+-")
_OBF_MARKER_RE = re.compile(r"\[at\]|\(at\)|\bat\b", re.IGNORECASE)
_OBF_DOMAIN_RE = re.compile(
    r"[A-Za-z0-9-]+(?:\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"[A-Za-z0-9-]+)+", re.IGNORECASE)
_DOT_MARKER_RE = re.compile(r"\[dot\]|\(dot\)|\bdot\b|\.",
                            re.IGNORECASE)
_DOMAIN_PREFIX_RE = re.compile(r"[A-Za-z0-9-]+\s*")
_DOMAIN_SEGMENT_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    "0123456789-")
_WS_CHAR_RE = re.compile(r"\s")


class _PiiMatch:
    """Match-shaped result for the email/obfuscated families
    (the digit family returns real regex matches)."""

    __slots__ = ("_text", "_start", "_end", "_group")

    def __init__(self, text, start, end, group):
        self._text = text
        self._start = start
        self._end = end
        self._group = group

    def start(self):
        return self._start

    def end(self):
        return self._end

    def span(self):
        return (self._start, self._end)

    def group(self, name=0):
        if name in (0, self._group):
            return self._text[self._start:self._end]
        return None

    def groupdict(self):
        return {name: self.group(name) for name in
                ("ssn", "card", "iban", "email", "obfemail")}


class _PiiScanner:
    """_PII_RE.search(text, pos) for advancing pos, in time
    linear in the text (see the family notes above)."""

    def __init__(self, text):
        self.text = text
        # Per family: (searched_from, candidate, info) where
        # candidate is a match or None (no match at/after
        # searched_from) and info carries the anchor a
        # pos-inside-the-candidate adjustment needs.
        self._digit = None
        self._email = None
        self._obf = None
        self._dot_gate = None
        self._domain_ends = {}
        self._runs = {}

    def search(self, pos):
        best = None
        for order, match in enumerate((
                self._digit_candidate(pos),
                self._email_candidate(pos),
                self._obf_candidate(pos))):
            if match is not None and (best is None or (
                    match.start(), order) < best[0]):
                best = ((match.start(), order), match)
        return best[1] if best else None

    # -- digit shapes: bounded alternatives, regex as-is --
    def _digit_candidate(self, pos):
        cached = self._digit
        if cached is not None:
            searched_from, match = cached
            if match is None:
                if pos >= searched_from:
                    return None
            elif pos <= match.start():
                return match
        found = _PII_DIGIT_RE.search(self.text, pos)
        match = _PiiMatch(self.text, found.start(), found.end(),
                          found.lastgroup) if found else None
        self._digit = (pos, match)
        return match

    # -- email: anchored at "@" --
    def _email_candidate(self, pos):
        cached = self._email
        if cached is not None:
            searched_from, match, at = cached
            if match is None:
                if pos >= searched_from:
                    return None
            elif pos <= match.start():
                return match
            elif pos < at:
                # Pos inside the local run: the same "@" and
                # domain, the local part starting at pos --
                # what the regex search from pos finds.
                match = _PiiMatch(self.text, pos, match.end(),
                                  "email")
                self._email = (pos, match, at)
                return match
        text = self.text
        at = text.find("@", pos + 1)
        while at >= 0:
            start = at
            while start > pos \
                    and text[start - 1] in _EMAIL_LOCAL_CHARS:
                start -= 1
            if start < at:
                domain = _EMAIL_DOMAIN_RE.match(text, at + 1)
                if domain is not None:
                    match = _PiiMatch(text, start, domain.end(),
                                      "email")
                    self._email = (pos, match, at)
                    return match
            at = text.find("@", at + 1)
        self._email = (pos, None, -1)
        return None

    # -- obfuscated email: anchored at the at-marker --
    def _obf_candidate(self, pos):
        cached = self._obf
        if cached is not None:
            searched_from, match, info = cached
            if match is None:
                if pos >= searched_from:
                    return None
            elif pos <= match.start():
                return match
            elif pos < info[1]:
                # Pos inside the local run: earliest letter
                # at/after pos still carrying a separator/digit
                # before the same local end, same marker/domain.
                run_start, local_end = info
                letters, seps = self._run_parts(run_start)
                index = bisect.bisect_left(letters, pos)
                sep_index = bisect.bisect_left(seps, local_end)
                if index < len(letters) and sep_index > 0 \
                        and letters[index] < seps[sep_index - 1]:
                    match = _PiiMatch(self.text, letters[index],
                                      match.end(), "obfemail")
                    self._obf = (pos, match, info)
                    return match
        match, info = self._obf_search(pos)
        self._obf = (pos, match, info)
        return match

    def _run_parts(self, run_start):
        """(letter positions, separator/digit positions) of
        the charset run starting at run_start, cached: a run
        with many at-markers is walked once."""
        parts = self._runs.get(run_start)
        if parts is None:
            text = self.text
            end = run_start
            while end < len(text) \
                    and text[end] in _EMAIL_LOCAL_CHARS:
                end += 1
            letters, seps = [], []
            for index in range(run_start, end):
                ch = text[index]
                if ch.isalpha():
                    letters.append(index)
                elif ch.isdigit() or ch in "._%+-":
                    seps.append(index)
            parts = (end, letters, seps)
            self._runs[run_start] = parts
        return parts[1], parts[2]

    def _obf_domain_end(self, marker_end):
        """End of the domain after an at-marker, or None.
        The domain regex only runs once a necessary shape is
        confirmed -- a dot marker whose prefix is one segment
        plus whitespace and which a segment follows -- so a
        marker with no feasible domain costs two C scans to
        the first dot marker, not a backtracking attempt over
        a huge segment. A feasible first dot marker is also
        sufficient (segment, marker, segment), and an
        infeasible one dooms later markers too (their first
        segment would contain the same impurity)."""
        if marker_end in self._domain_ends:
            return self._domain_ends[marker_end]
        text = self.text
        start = marker_end
        while start < len(text) \
                and _WS_CHAR_RE.match(text[start]):
            start += 1
        end = None
        if start < len(text) \
                and text[start] in _DOMAIN_SEGMENT_CHARS:
            dot = _DOT_MARKER_RE.search(text, start)
            if dot is not None and _DOMAIN_PREFIX_RE.fullmatch(
                    text, start, dot.start()):
                after = dot.end()
                while after < len(text) \
                        and _WS_CHAR_RE.match(text[after]):
                    after += 1
                if after < len(text) and text[after] \
                        in _DOMAIN_SEGMENT_CHARS:
                    domain = _OBF_DOMAIN_RE.match(text, start)
                    end = domain.end() if domain else None
        self._domain_ends[marker_end] = end
        return end

    def _obf_search(self, pos):
        text = self.text
        if self._dot_gate is None:
            self._dot_gate = _DOT_MARKER_RE.search(text) \
                is not None
        if not self._dot_gate:
            return None, None
        # Markers grouped by their local charset run, runs in
        # order; the first run with a feasible marker gives
        # the leftmost match (its start is the run's earliest
        # letter at/after pos, and a later run starts after
        # this run ends).
        group = None  # [run_start, run_end, [(local_end, mend)]]
        for marker in _OBF_MARKER_RE.finditer(text, pos):
            mstart, mend = marker.span()
            local_end = mstart
            while local_end > 0 and _WS_CHAR_RE.match(
                    text[local_end - 1]):
                local_end -= 1
            if group is not None and group[0] <= local_end \
                    <= group[1]:
                group[2].append((local_end, mend))
                continue
            if group is not None:
                found = self._obf_group(pos, group)
                if found[0] is not None:
                    return found
            run_start = local_end
            while run_start > 0 and text[run_start - 1] \
                    in _EMAIL_LOCAL_CHARS:
                run_start -= 1
            run_end = local_end
            while run_end < len(text) \
                    and text[run_end] in _EMAIL_LOCAL_CHARS:
                run_end += 1
            group = [run_start, run_end, [(local_end, mend)]]
        if group is not None:
            return self._obf_group(pos, group)
        return None, None

    def _obf_group(self, pos, group):
        run_start, _run_end, markers = group
        letters, seps = self._run_parts(run_start)
        index = bisect.bisect_left(letters, max(pos, run_start))
        if index >= len(letters):
            return None, None
        start = letters[index]
        # Longest local end first: the regex's backtrack order
        # at this start. The separator/digit the local part
        # must carry is judged against that end; the largest
        # end gives it the most room, so failing there fails
        # every shorter end and every later start in the run.
        for local_end, mend in reversed(markers):
            if local_end <= start:
                continue
            sep_index = bisect.bisect_left(seps, local_end)
            if sep_index == 0 or seps[sep_index - 1] <= start:
                return None, None
            end = self._obf_domain_end(mend)
            if end is not None:
                return (_PiiMatch(self.text, start, end,
                                  "obfemail"),
                        (run_start, local_end))
        return None, None


# The JWT alternative is anchored to a token start: unanchored,
# \w{24,} tried at every character of a long token and
# backtracked to the dot each time (O(n^2); a 50k-char token
# took ~15s, a 1MB text file effectively hung the text check's
# labelled-secret scan). No match is lost: a mid-token match's
# first segment only grows when extended to the token start,
# and {24,} is unbounded.
_DIGIT_GATE_RE = re.compile(
    r"\d{3}[- .]\d{2}[- .]\d{4}|\d{4}[- .]\d{4}|\d{13,}"
    r"|\d{6,}:[A-Za-z0-9_-]{20,}|[A-Za-z]{2}\d{2}[A-Za-z0-9]{11,}"
    r"|(?<!\w)\w{24,}\.\w{6}\.\w{27,}")
_DIGIT_PREFILTER_RE = re.compile(
    r"\d{4}[- .]\d|\d{3}[- .]\d{2}[- .]|\d{6,}")


def _digit_gate(text: str) -> bool:
    """bool(_DIGIT_GATE_RE.search(text)), settled cheaply on
    honest prose. The gate pattern's word-run / IBAN
    alternatives try at every word character (~0.14us/char),
    and it runs on every needle/receipt string. Every
    alternative but the last two carries a 4-digit group
    before a separator, an SSN-shaped 3-2 group pair, or a
    6+-digit run (a bare 3-digit needle number is none of
    those); the IBAN alternative is one whitespace-free
    token of >=15 chars and the Discord-token alternative
    one of >=59, so no prefilter shape and no 15-char token
    means no alternative can match. A prefilter hit still
    confirms with the exact pattern."""
    if _DIGIT_PREFILTER_RE.search(text) or any(
            len(token) >= 15 for token in text.split()):
        return bool(_DIGIT_GATE_RE.search(text))
    return False


def _pii_replacement(match):
    """Masked form of a PII candidate, or None to keep it (a
    card-shaped number that fails Luhn/issuer, an SSN with an
    unissued area/group/serial, an IBAN failing mod-97)."""
    groups = match.groupdict()
    if groups.get("email"):
        local, _, domain = groups["email"].partition("@")
        return local[:1] + "***@" + domain
    if groups.get("obfemail"):
        local = re.split(r"\s*(?:\[at\]|\(at\)|\bat\b)\s*",
                         groups["obfemail"],
                         flags=re.IGNORECASE)[0]
        return local[:1] + "***@***"
    if groups.get("ssn"):
        area, group, serial = re.split(r"[- .]", groups["ssn"])
        if area in ("000", "666") or area >= "900" \
                or group == "00" or serial == "0000":
            return None
        return "***-**-" + serial
    if groups.get("card"):
        digits = re.sub(r"[ .-]", "", groups["card"])
        if not 13 <= len(digits) <= 19 or not re.match(
                r"(?:4|5[1-5]|2[2-7]|3[47]|6(?:011|5))", digits):
            return None
        total, double = 0, False
        for ch in reversed(digits):
            digit = int(ch)
            if double:
                digit = digit * 2 - 9 if digit > 4 else digit * 2
            total += digit
            double = not double
        if total % 10:
            return None
        return "***" + digits[-4:]
    compact = re.sub(r"[- ]", "", groups["iban"]).upper()
    if not 15 <= len(compact) <= 34:
        return None
    rearranged = compact[4:] + compact[:4]
    numeric = "".join(
        str(int(ch, 36)) if ch.isalpha() else ch
        for ch in rearranged)
    if int(numeric) % 97 != 1:
        return None
    return compact[:2] + "**" + compact[-4:]


def _mask_pii_text(text: str) -> str:
    if not _pii_suspicious(text):
        return text
    scanner = _PiiScanner(text)
    out, pos = [], 0
    while True:
        match = scanner.search(pos)
        if match is None:
            break
        out.append(text[pos:match.start()])
        out.append(_pii_replacement(match) or match.group(0))
        pos = match.end()
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)


def _pii_suspicious(text: str) -> bool:
    if "@" in text or "[at]" in text or "(at)" in text:
        return True
    lowered = text.lower()
    if " at " in lowered and " dot " in lowered:
        return True
    return _digit_gate(text)


# ------------------------------------------------- folded secret view --
# A secret split by an invisible/format character, an ANSI
# escape, or whitespace, or respelled fullwidth/confusable/
# combining/small-caps, reads (and copies) as the credential to
# a reviewer but broke every literal shape above: the split
# token in a hand-written needle rode verbatim through lint,
# explain, report, history, badge and MCP while scaffold
# refused to pin the same text. Fold per character with an
# index map (ANSI sequences, format/combining characters
# dropped, NFKD + confusables applied), scan the folded view,
# and mask the original spans the matches came from. Two views:
# whitespace kept (boundaries intact, label/userinfo/PII
# shapes) and whitespace dropped (whitespace-split tokens,
# boundary re-validated against the original spacing so
# "task-live-streaming" stays prose while "output was sk-
# live..." masks).
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|[@-Z\\-_])")
# U+0890/U+0891 explicit: Cf only since Unicode 14, Cn in
# Python 3.10's UCD 13 (see _fold_lookalikes).
_FOLD_DROP_EXTRA = frozenset(
    "\u034f\u0890\u0891\u115f\u1160\u17b4\u17b5\u3164\uffa0")
# Characters that can hide a respelling/splitter: format and
# combining ranges, whitespace variants, and the lookalike
# blocks NFKD/confusables fold to ASCII. Ordinary non-ASCII
# prose (accents, CJK) pays no fold walk. (The small-cap V
# below is U+2C7D; spelled U+02C7 + "d" it put a literal "d"
# in the class and every ordinary text paid the fold walk.)
_FOLD_SUSPICIOUS_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    "\u00ad\u034f\u0600-\u0605\u061c\u0890\u0891\u08e2"
    "\u115f\u1160\u17b4\u17b5"
    "\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3000"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000e0000-\U000e0fff"
    "\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f"
    "\u0300-\u036f\u0483-\u0489\u0591-\u05bd\u0610-\u061a"
    "\u064b-\u065f\u0670\u06d6-\u06dc\u0e31\u0e34-\u0e3a"
    "\u0e47-\u0e4e\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff"
    "\ufe20-\ufe2f"
    "\u017f\u0251\u0299\u0262\u0274\u0280\u028f\u2c7d"
    "\u0370-\u03ff\u0400-\u04ff\u0500-\u052f\u0530-\u058f"
    "\u13a0-\u13ff\u1d00-\u1d2f\u2044\u2212\u2215\u2010\u2011"
    "\u2460-\u24ff\u2c80-\u2cff\ua730\ua731\uff00-\uff65"
    "\U0001d400-\U0001d7ff\U0001f130-\U0001f189"
    "\U0001f1e6-\U0001f1ff]")
# Email separator lookalikes: every character NFKD folds to
# "@" (small/fullwidth commercial at) or "." (one dot leader,
# small/fullwidth full stop), plus the ideographic full stops
# resolvers read as "." (folded via _SENSITIVE_CONFUSABLES).
# A split address respelled with them ("jane \uff20 realmail.io",
# "jane@realmail \ufe52 io") is the documented split/respelled
# spelling, so the split gate and the span trimmer must know
# them, not just ASCII @ and dot (settle248).
_DOT_LOOKALIKES = ".\u2024\ufe52\uff0e\u3002\uff61"
# Whitespace-split token/label prefixes: a shaped prefix, a
# fragment, then whitespace and a continuation fragment.
_WS_SPLIT_RE = re.compile(
    r"(?i)(?:\b(?:sk|rk|gh[pousr]|github|glpat|npm|pypi|hf|"
    r"shpat|whsec|gsk|xai|pplx|dop_v1|sq0|r8|akia|asia|aiza|"
    r"eyj)[\w.-]*\s+[\w]"
    # Scheme/prose-labelled split values, value fragment long
    # enough to be a credential fragment -- bare "token count"
    # prose must not trigger a folded scan of a whole document.
    r"|\b(?:bearer|basic|token|apikey)\s+\S{4,}\s+\S"
    r"|\b(?:password|passphrase|secret|api[-_ ]?key|"
    r"access[-_ ]?key)\s+is\s+\S+\s+\S"
    r"|\b(?:api\s+key|pass\s+word|secret\s+key|"
    r"access\s+key|account\s+key)\s*[:=]"
    r"|\bs\s+k\s*[-_]|\bg\s+h\s*[pousr]\s*_"
    r"|\ba\s+k\s+i\s+a\b|\be\s+y\s+j\b"
    # Split email, ASCII or lookalike separators: whitespace
    # touching the @, a space-before-dot local split
    # ("jane . doe@x"; ". " after a word is a sentence, not a
    # split, so the glued-dot form only counts for respelled
    # dots), and a domain dot split ("jane@realmail . io",
    # "jane@realmail. io" -- the following fragment lowercase
    # so a sentence after a complete address stays prose).
    r"|[\w.+\u2024\ufe52\uff0e\u3002\uff61-]\s+[@\ufe6b\uff20]"
    r"|[@\ufe6b\uff20]\s+[\w-]"
    r"|[\w-]\s+[.\u2024\ufe52\uff0e\u3002\uff61]\s*[\w-]+\s*"
    r"[@\ufe6b\uff20]"
    r"|[\w-][\u2024\ufe52\uff0e]\s+[\w-]+\s*[@\ufe6b\uff20]"
    r"|[@\ufe6b\uff20][\w-]+(?:[.\u2024\ufe52\uff0e\u3002\uff61]"
    r"[\w-]+)*\s+[.\u2024\ufe52\uff0e\u3002\uff61]\s*[\w-]"
    r"|[@\ufe6b\uff20][\w-]+(?:[.\u2024\ufe52\uff0e\u3002\uff61]"
    r"[\w-]+)*[.\u2024\ufe52\uff0e\u3002\uff61]\s+[a-z0-9]"
    r"|(?:\d{2,}\s+){2,}\d|://\S*\s+\S*@"
    r"|\b[\w-]*(?:key|token|secret|password|auth|credential|"
    r"session|cookie|passphrase)[\w-]*=[^\s]+\s+[\w]"
    r"|\*\*\*\s+[A-Za-z0-9]{4,})")
# Scheme/prose-labelled values split by whitespace
# ("Bearer CANARY value", "password is CANARY value"): only
# meaningful on the whitespace-dropped view.
_FOLDED_SCHEME_RE = re.compile(
    r"(?P<label5>(?:bearer|basic|token|apikey|"
    r"passwordis|passphraseis|secretis|api[-_]?keyis|"
    r"access[-_]?keyis)\s*)\S{12,256}", re.IGNORECASE)
# Truncation markers the emitters append; a labelled/userinfo/
# PII secret straddling the cut keeps only a prefix before the
# marker, and the literal patterns (which need the @, the full
# SSN, the closing digits) never match the prefix.
_TRUNC_MARKER = (r"(?=\s*…\s*\[truncated|\s*…\[name truncated\])")
_USERINFO_STRADDLE_RE = re.compile(
    r"(://[^/@\s'\"]+):(?![0-9]+(?:[/?#\s'\"]|$))"
    r"[^/@\s'\"]*" + _TRUNC_MARKER)
_USERINFO_TOKEN_STRADDLE_RE = re.compile(
    r"(://)[^/@\s'\"]{12,}" + _TRUNC_MARKER)
_PII_STRADDLE_RE = re.compile(
    r"\b\d{3}[- ]\d{2}[- ]\d{0,3}" + _TRUNC_MARKER
    + r"|\b(?:\d[ -]?){12,18}\d" + _TRUNC_MARKER)
_COMMON_CONTINUATION = frozenset({
    "and", "the", "for", "with", "from", "then", "this", "that",
    "was", "were", "are", "is", "it", "in", "on", "of", "to",
    "a", "an", "at", "by", "or", "but", "not", "now", "today",
    "yesterday", "tomorrow", "shipped", "done", "ok", "okay",
    "required", "missing", "invalid", "expired", "changed"})


# Necessary substrings for _WS_SPLIT_RE: every alternative
# except the spaced-letter spellings (s k -, g h p _, a k i a,
# e y j) and the digit-group spelling contains one of these
# once lowered ("pass" covers password/passphrase, "api"
# covers apikey, "sk" covers gsk, "gh" covers github). The
# bare alternation search cost ~0.5us/char -- it ran on every
# needle and receipt string, so linting 500 checks x 20
# honest needles paid it 500 times over the joined needles
# plus once per needle in the known-secret scan. C substring
# scans over the shared lowered copy settle the no-split
# case; a core hit still confirms with the exact pattern, so
# verdicts are unchanged. IGNORECASE-special text (a long s
# spelling "sk") skips the prefilter, as elsewhere.
_WS_SPLIT_CORES = (
    "sk", "rk", "gh", "glpat", "npm", "pypi", "hf", "shpat",
    "whsec", "xai", "pplx", "dop", "sq0", "r8", "akia",
    "asia", "aiza", "eyj", "bearer", "basic", "token",
    "secret", "api", "access", "pass", "account", "auth",
    "credential", "session", "cookie", "key", "@", "://",
    "***")
_WS_SPACED_RE = re.compile(
    r"(?i)\bs\s+k\s*[-_]|\bg\s+h\s*[pousr]\s*_"
    r"|\ba\s+k\s+i\s+a\b|\be\s+y\s+j\b")
_WHITESPACE_RE = re.compile(r"\s")
# The digit-group alternative ((?:\d{2,}\s+){2,}\d) is the
# quadratic one on a huge digit token: the search tries it at
# every digit position and \d{2,} rescans to the token end at
# each, whitespace or not. It is judged by run lengths below
# instead; every other alternative runs as written.
_WS_SPLIT_NODIGIT_RE = re.compile(
    _WS_SPLIT_RE.pattern.replace(r"|(?:\d{2,}\s+){2,}\d", ""),
    re.IGNORECASE)
_DIGIT_RUN_RE = re.compile(r"\d+")
_DIGIT_WS_RE = re.compile(r"\d\s")
_WS_RUN_RE = re.compile(r"\s+")


def _digit_split_suspicious(text: str) -> bool:
    """bool for the digit-group alternative alone: two
    2+-digit groups each followed by whitespace, then a
    digit. The match may start mid-run, so run lengths are
    what matter; more than two groups adds nothing (the
    third group's first digit closes a two-group match)."""
    if not _DIGIT_WS_RE.search(text):
        return False
    # (run length, separator before it is all whitespace)
    previous = None
    streak = 0
    for match in _DIGIT_RUN_RE.finditer(text):
        if previous is not None:
            length, end = previous
            separated = _WS_RUN_RE.fullmatch(
                text[end:match.start()]) is not None
            if separated and length >= 2:
                streak += 1
                if streak >= 2:
                    return True
            else:
                streak = 0
        previous = (match.end() - match.start(), match.end())
    return False


def _ws_split_search(text: str) -> bool:
    return bool(_WS_SPLIT_NODIGIT_RE.search(text)) \
        or _digit_split_suspicious(text)


def _ws_split_suspicious(text: str, lowered: str = None) -> bool:
    """bool(_WS_SPLIT_RE.search(text)) via the cores above.
    The spaced-letter alternatives are checked verbatim (a
    hit is a _WS_SPLIT_RE hit by construction); the
    digit-group alternative is judged by run lengths (see
    _digit_split_suspicious). Every alternative requires
    whitespace, so a single huge token settles on that scan
    alone instead of paying the alternation per character."""
    if not _WHITESPACE_RE.search(text):
        return False
    if not text.isascii() and any(
            ch in text for ch in _IGNORECASE_SPECIALS):
        return _ws_split_search(text)
    if "\ufe6b" in text or "\uff20" in text:
        # Split-email alternatives respelled with a lookalike
        # @ carry no ASCII "@" core for the prefilter below.
        return _ws_split_search(text)
    if lowered is None:
        lowered = text.lower()
    if any(core in lowered for core in _WS_SPLIT_CORES):
        return _ws_split_search(text)
    if _WS_SPACED_RE.search(text):
        return True
    return _digit_split_suspicious(text)


def _email_lookalike_suspicious(text: str) -> bool:
    """A glued respelled address ("jane\ufe6brealmail.io",
    "jane@realmail\ufe52io") carries no ASCII trigger and the
    small-form/ideographic separators are outside
    _FOLD_SUSPICIOUS_RE, so the fold never ran on it. A dot
    lookalike alone is ordinary CJK punctuation; it only
    counts beside an @ (ASCII or lookalike)."""
    if "\ufe6b" in text:
        return True
    if "@" in text or "\uff20" in text:
        return any(ch in text for ch in _DOT_LOOKALIKES[1:])
    return False


def _fold_suspicious(text: str, lowered: str = None) -> bool:
    return bool(_FOLD_SUSPICIOUS_RE.search(text)) \
        or _email_lookalike_suspicious(text) \
        or _ws_split_suspicious(text, lowered)


# ASCII kept runs for the _fold_view fast path: printable minus
# the separators, or all printable. ASCII whitespace/controls
# are exactly the bytes <= 0x20 plus 0x7f. Separators are every
# ASCII punctuation mark, not just ._-: a known secret echoed
# split by "/" "," ";" ":" "|" "\\" or a newline (or with its
# own separators dropped) folded to a different string than the
# secret and rode into the receipt reconstructable.
_FOLD_SEPARATORS = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
_FOLD_ASCII_KEPT_RE = re.compile(r"[!-~]+")
_FOLD_ASCII_KEPT_NOSEP_RE = re.compile(r"[0-9A-Za-z]+")
_FOLD_ASCII_WS_RE = re.compile(r"[ \t\n\r\x0b\x0c\x1c-\x1f]")


def _fold_view(text: str, drop_whitespace: bool = False,
               drop_separators: bool = False):
    """(folded, index_map): folded[i] came from text[index_map[i]]."""
    if text.isascii() and "\x1b" not in text:
        # Pure ASCII folds to itself: NFKD/confusables are the
        # identity, no Cf/Mn/Me, Cc drops, whitespace collapses
        # to one space (or drops). The per-character walk below
        # (normalize + category per char) ran on every prose
        # string the known-secret scrubber folded. Kept runs
        # come from one regex scan; a gap holding whitespace
        # contributes one space indexed at its first whitespace
        # character, exactly as the walk appended it.
        kept_re = _FOLD_ASCII_KEPT_NOSEP_RE if drop_separators \
            else _FOLD_ASCII_KEPT_RE
        folded, index_map, pos = [], [], 0
        for match in kept_re.finditer(text):
            if folded and not drop_whitespace:
                gap = _FOLD_ASCII_WS_RE.search(text, pos,
                                               match.start())
                if gap:
                    folded.append(" ")
                    index_map.append(gap.start())
            folded.append(match.group())
            index_map.extend(range(match.start(), match.end()))
            pos = match.end()
        if folded and not drop_whitespace:
            gap = _FOLD_ASCII_WS_RE.search(text, pos)
            if gap:
                folded.append(" ")
                index_map.append(gap.start())
        return "".join(folded), index_map
    ansi_spans = [m.span() for m in _ANSI_ESCAPE_RE.finditer(text)] \
        if "\x1b" in text else []
    folded, index_map, pos = [], [], 0
    for i, ch in enumerate(text):
        while pos < len(ansi_spans) and i >= ansi_spans[pos][1]:
            pos += 1
        if pos < len(ansi_spans) \
                and ansi_spans[pos][0] <= i < ansi_spans[pos][1]:
            continue
        if ch in _FOLD_DROP_EXTRA \
                or "\u180b" <= ch <= "\u180f" \
                or "\ufe00" <= ch <= "\ufe0f" \
                or "\ufff0" <= ch <= "\ufffb" \
                or "\U000e0000" <= ch <= "\U000e0fff":
            continue
        if drop_separators and (ch in _FOLD_SEPARATORS
                                or unicodedata.category(ch)[0]
                                in "PS"):
            # Non-ASCII punctuation/symbols separate just as
            # visibly: a secret echoed split by "•", "—", a
            # braille blank, or the U+FFFD an invalid-UTF-8 byte
            # decodes to stayed reconstructable in the receipt
            # while the ASCII-separator spelling scrubbed.
            continue
        if ch.isspace():
            if drop_whitespace:
                continue
            if folded and folded[-1] != " ":
                folded.append(" ")
                index_map.append(i)
            continue
        if unicodedata.category(ch) in ("Cf", "Mn", "Me", "Cc"):
            continue
        piece = unicodedata.normalize("NFKD", ch).translate(
            _SENSITIVE_CONFUSABLES)
        for folded_ch in piece:
            if folded_ch.isspace():
                if not drop_whitespace and folded \
                        and folded[-1] != " ":
                    folded.append(" ")
                    index_map.append(i)
                continue
            if unicodedata.category(folded_ch) in (
                    "Cf", "Mn", "Me", "Cc"):
                continue
            if drop_separators and (
                    folded_ch in _FOLD_SEPARATORS
                    or unicodedata.category(folded_ch)[0] in "PS"):
                continue
            folded.append(folded_ch)
            index_map.append(i)
    return "".join(folded), index_map


def _span_has_binary(text: str, start: int, end: int) -> bool:
    # A NUL/control-separated fragment pair is not a splitter a
    # reader sees.
    segment = _ANSI_ESCAPE_RE.sub("", text[start:end]) \
        if "\x1b" in text[start:end] else text[start:end]
    return any(ord(ch) < 32 and ch not in "\t\n\r"
               for ch in segment)


def _continuation_end(text: str, start: int, end: int) -> int:
    """End of the whitespace-split value starting at `start`:
    the first fragment plus token-like continuation fragments
    (a labelled value split by spaces), stopping at ordinary
    prose words so "api_key=abc123 and shipped" keeps its tail.
    Returns `start` when the first fragment is prose furniture
    (a stopword / common word), i.e. nothing to mask."""
    fragments = [(m.start(), m.end())
                 for m in re.finditer(r"\S+", text[start:end])]
    if not fragments:
        return start
    first = text[start + fragments[0][0]:start + fragments[0][1]]
    if _clean_secret_value(first).lower() in _NON_SECRET_VALUES \
            or first.lower().strip(".,;:") in _COMMON_CONTINUATION:
        return start
    # A query/assignment separator inside the first fragment
    # ends the value there ("api_key=<v>&ok=visible" keeps the
    # honest parameter); the dropped view glued past it.
    cut = len(first) if "\x1b" in first else min(
        [i for i in (first.find("&"), first.find(";"))
         if i > 0] or [len(first)])
    if cut < len(first):
        return start + fragments[0][0] + cut
    keep = 1
    for frag_start, frag_end in fragments[1:5]:
        fragment = text[start + frag_start:start + frag_end]
        bare = fragment.strip(".,;:!?\"')]}>")
        plain_fragment = _ANSI_ESCAPE_RE.sub("", fragment) \
            if "\x1b" in fragment else fragment
        if "=" in plain_fragment or "://" in plain_fragment:
            break  # a new assignment/URL, not a value fragment
        if bare.lower() in _COMMON_CONTINUATION \
                or _clean_secret_value(bare).lower() \
                in _NON_SECRET_VALUES:
            break
        if len(bare) >= 3 and (any(ch.isdigit() for ch in bare)
                               or len(bare) >= 6
                               or any(ch.isupper() for ch in bare)
                               and any(ch.islower() for ch in bare)):
            keep += 1
        else:
            break
    return start + fragments[keep - 1][1]


def _scheme_value_plausible(text: str, start: int, end: int) -> bool:
    """Scheme/prose-labelled value span is a credential, not
    prose ("token count is ..."): first fragment long or
    token-like, or a short first fragment with a token-like
    continuation ("password is CANAR Y222...")."""
    fragments = text[start:end].split()
    if not fragments:
        return False
    first = fragments[0]
    if len(first) >= 8 or any(ch.isdigit() for ch in first) or (
            any(ch.isupper() for ch in first)
            and any(ch.islower() for ch in first)):
        return True
    return len(fragments) > 1 and end - start >= 12 and any(
        any(ch.isdigit() for ch in frag)
        or (any(ch.isupper() for ch in frag)
            and any(ch.islower() for ch in frag))
        for frag in fragments[1:])


# Separators inside token shapes (JWT/SG/mfa dots, slack/AGE
# hyphens, ghp_/sk_ underscores, telegram colon, %-encoding
# ("%20eyJ..." -- the encoded space leaves the JWT with no
# word boundary): a greedy match that stops at one of these
# mid-fragment has eaten the prefix of the NEXT token
# ("sk-... eyJ<header>.payload.sig" in the
# whitespace-dropped view, "ghp_... sk-...", a literal
# "sk-..._eyJ<header>.payload.sig"), destroying its shape so
# no later pass can mask the remainder.
_PARTIAL_TOKEN_SEPS = "._-:%"
_TOKEN_PREFIX_RE = re.compile(
    r"(?i)(?:eyJ[A-Za-z0-9_-]{3,}|SG|mfa|ya29|xox[baprs]|"
    r"AGE-SECRET-KEY-1[0-9A-Z]*|sk|gh[pousr]|github_pat|whsec|"
    r"glpat|npm|pypi|hf|shpat|gsk|xai|pplx|r8|sq0(?:atp|csp)|"
    r"dop_v1|AKIA[0-9A-Z]*|ASIA[0-9A-Z]*|AIza[0-9A-Za-z_-]*)"
    r"[._:\-]?")


def _fragment_token_like(fragment: str) -> bool:
    bare = fragment.strip(".,;:!?\"')]}>") \
        .lstrip(_PARTIAL_TOKEN_SEPS)
    if not bare or bare.lower() in _COMMON_CONTINUATION:
        return False
    return len(bare) >= 6 \
        or (len(bare) >= 3 and any(ch.isdigit() for ch in bare)) \
        or (len(bare) >= 4
            and any(ch.isupper() for ch in bare)
            and any(ch.islower() for ch in bare))


def _extend_partial_end(text: str, end: int) -> int:
    """Extend a mask end that stopped mid-token.

    Two partial-eat shapes: the match ends inside a fragment
    at a token separator with a token-like remainder
    (".payload.sig", "-live...", "-45-6789" -- but not the
    ".txt" after a token in a filename), or it ends at a
    fragment that is a token prefix / ends in a separator
    and the next fragment is its split continuation
    ("eyJ<header>. payload. sig", "sk- live...",
    "SG. seg.seg"). A prose word ending a sentence
    ("... shipped. Tomorrow") is not a token fragment, so
    its next word stays readable."""
    while 0 < end < len(text):
        if not text[end].isspace():
            frag_end = end
            while frag_end < len(text) \
                    and not text[frag_end].isspace():
                frag_end += 1
            remainder = text[end:frag_end]
            if remainder[0] not in _PARTIAL_TOKEN_SEPS:
                break
            if remainder.strip(_PARTIAL_TOKEN_SEPS) \
                    and not _fragment_token_like(remainder):
                break
            end = frag_end
            continue
        nxt_start = end
        while nxt_start < len(text) \
                and text[nxt_start].isspace():
            nxt_start += 1
        if nxt_start >= len(text):
            break
        nxt_end = nxt_start
        while nxt_end < len(text) \
                and not text[nxt_end].isspace():
            nxt_end += 1
        cur_start = end
        while cur_start > 0 \
                and not text[cur_start - 1].isspace():
            cur_start -= 1
        cur = text[cur_start:end]
        nxt = text[nxt_start:nxt_end]
        if not cur:
            break
        joined = cur[-1] in _PARTIAL_TOKEN_SEPS \
            or nxt[0] in _PARTIAL_TOKEN_SEPS \
            or _TOKEN_PREFIX_RE.fullmatch(cur)
        if not joined:
            break
        cur_like = _TOKEN_PREFIX_RE.fullmatch(cur) \
            or not cur.strip(_PARTIAL_TOKEN_SEPS) \
            or any(ch.isdigit() for ch in cur) \
            or (any(ch.isupper() for ch in cur)
                and any(ch.islower() for ch in cur)) \
            or len(cur.strip(_PARTIAL_TOKEN_SEPS)) >= 12
        if not cur_like and nxt[0] not in _PARTIAL_TOKEN_SEPS:
            break
        if nxt.strip(_PARTIAL_TOKEN_SEPS) \
                and not _fragment_token_like(nxt):
            break
        end = nxt_end
    return end


def _dropped_email_span(text: str, ostart: int, oend: int,
                        at: int):
    """Trim a whitespace-dropped email match to the address.

    Dropping whitespace glues prose onto the address: the
    local part greedily eats preceding words ("contact
    jane.doe@realmail.io or @maintainer" matched from
    "contact" through "or"), deleting ordinary receipt
    prose, and a mention plus a later dotted word formed an
    address out of nothing ("ping @maintainer see
    www.evil.example done"). Re-anchor on the @ in the
    original: expand over address characters, crossing
    whitespace only where it touches the @ or a dot (the
    split spellings "jane . doe @ realmail . io"), never
    past a complete domain, and refuse a domain with no
    dot -- that is a mention, not an address. Separators
    may be lookalikes (fullwidth/small-form/ideographic @
    and dots, settle248); a sentence terminator glued to
    the preceding word ("Done. Jane @ realmail.io") is
    prose, not a split local part, and is not crossed.
    Returns (start, end, replacement), or None to leave
    the text readable (a literal address inside the span
    is still masked by the literal PII pass).
    """
    dots = _DOT_LOOKALIKES

    def local_char(ch):
        return ch.isalnum() or ch in dots \
            or ch in "_%+-＿％＋－" \
            or unicodedata.category(ch) in ("Cf", "Mn", "Me")

    def domain_char(ch):
        return ch.isalnum() or ch in dots or ch in "-－" \
            or unicodedata.category(ch) in ("Cf", "Mn", "Me")

    start = at
    while start > ostart:
        ch = text[start - 1]
        if local_char(ch):
            start -= 1
            continue
        if not ch.isspace():
            break
        j = start - 1
        while j >= ostart and text[j].isspace():
            j -= 1
        if j < ostart:
            break
        if text[j] in ".。｡" and j > 0 \
                and not text[j - 1].isspace():
            break  # sentence terminator, not a split dot
        if start == at or text[j] in dots \
                or text[start] in dots:
            start = j + 1
            continue
        break
    end = at + 1
    while end < oend:
        ch = text[end]
        if domain_char(ch):
            end += 1
            continue
        if not ch.isspace():
            break
        j = end
        while j < oend and text[j].isspace():
            j += 1
        if j >= oend:
            break
        domain_so_far = "".join(text[at + 1:end].split())
        folded_domain = unicodedata.normalize(
            "NFKC", domain_so_far).translate(
                str.maketrans({ch: "." for ch in dots}))
        if re.search(r"\.[A-Za-z]{2,}$",
                     folded_domain.rstrip(".")):
            break  # complete domain: the next word is prose
        if end == at + 1 or text[end - 1] in dots \
                or text[j] in dots:
            end = j
            continue
        break
    local = "".join(text[start:at].split())
    domain = "".join(text[at + 1:end].split())
    if not any(ch.isalnum() for ch in local) \
            or not any(ch.isalnum() for ch in domain) \
            or not any(ch in dots for ch in domain):
        return None
    clean = lambda part: "".join(  # noqa: E731
        ch for ch in unicodedata.normalize("NFKC", part).translate(
            str.maketrans({ch: "." for ch in dots}))
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return start, end, clean(local)[:1] + "***@" + clean(domain)


def _folded_spans(text: str, folded: str, index_map: list,
                  *, dropped: bool) -> list:
    """Mask spans (start, end, replacement) in the original
    text for secret/PII shapes found in one folded view."""
    if not folded:
        return []
    lowered = folded.lower()
    if not any(core in lowered for core in _SECRET_SHAPED_CORES) \
            and "@" not in folded \
            and not _digit_gate(folded):
        return []
    spans = []

    def boundary_ok(start, end, plain=True):
        if not dropped:
            return True
        # Whitespace-dropped view: a match glued to a preceding
        # word character in the ORIGINAL (no separator between)
        # is part of that word ("task-live-streaming"), not a
        # split token; a separator in between means the split
        # is real ("output was sk- live...").
        if start > 0 and (folded[start].isalnum()
                          or folded[start] == "_") \
                and (folded[start - 1].isalnum()
                     or folded[start - 1] == "_") \
                and index_map[start - 1] == index_map[start] - 1:
            return False
        if plain and end < len(folded) \
                and (folded[end].isalnum()
                     or folded[end] == "_") \
                and index_map[end] == index_map[end - 1] + 1:
            # Bounded shape (AKIA...) glued to more word text:
            # the literal scan would not mask it either. Greedy
            # shapes already consumed every glued character, so
            # this only fires for the bounded alternatives.
            return False
        return True

    pattern = _SECRET_SHAPED_NOB_RE if dropped else _SECRET_SHAPED_RE
    for match in pattern.finditer(folded):
        start, end = match.span()
        label = None
        for group in ("label", "label2", "label3", "label4"):
            if match.group(group):
                label = match.group(group)
                break
        dsn = match.group("dsn") or match.group("dsn2")
        # Label/DSN matches end at a separator the following
        # text legitimately glues to (the @host after userinfo);
        # only plain token shapes need the end-boundary check.
        if label and dropped and start > 0 \
                and (folded[start].isalnum()
                     or folded[start] == "_") \
                and (folded[start - 1].isalnum()
                     or folded[start - 1] == "_") \
                and index_map[start - 1] == index_map[start] - 1:
            # Glued prefix word: compound labels (dbpassword=,
            # my_api_token_value=) accept, short labels glued
            # into ordinary words (hairpin=, oauth=) do not.
            word = re.split(r"[^A-Za-z0-9]+", label.lower())[0]
            if word in ("auth", "pin", "pwd", "otp", "totp",
                        "mfa", "cvv", "dsn", "pass"):
                continue
        elif not boundary_ok(start, end, plain=not (label or dsn)):
            continue
        ostart = index_map[start]
        oend = index_map[end - 1] + 1
        if _span_has_binary(text, ostart, oend):
            continue
        if label:
            value = folded[start + len(label):end]
            if _clean_secret_value(value).lower() \
                    in _NON_SECRET_VALUES:
                continue
            vstart = index_map[start + len(label) - 1] + 1
            if dropped:
                vend = _continuation_end(text, vstart, oend)
                if vend <= vstart:
                    continue
                # The bounded value may stop mid-token (the
                # 256 cap inside an adjacent JWT): extend over
                # the remainder it partially ate.
                vend = _extend_partial_end(text, vend)
                spans.append((vstart, vend, "***"))
            else:
                spans.append((vstart, oend, "***"))
        elif dsn:
            vstart = index_map[start + len(dsn) - 1] + 1
            spans.append((vstart, oend, "***@"))
        else:
            if dropped and any(
                    ch.isspace() for ch in text[ostart:oend]):
                # Whitespace inside the span: a short prefix
                # plus an ordinary word ("sk-123 short") is
                # prose that merely joins into a shape. A real
                # split token is long, or its continuation
                # fragment is token-like (digit/mixed-case).
                fragments = text[ostart:oend].split()
                continuation = fragments[1:] if fragments else []
                if end - start < 18 and not any(
                        any(ch.isdigit() for ch in frag)
                        or (any(ch.isupper() for ch in frag)
                            and any(ch.islower() for ch in frag))
                        for frag in continuation):
                    continue
            # A greedy shape glued across whitespace (or a
            # charset separator) into the next token stops
            # mid-token at its separator; masking only to
            # there leaves the remainder shapeless and
            # unmaskable by any later pass.
            oend = _extend_partial_end(text, oend)
            spans.append((ostart, oend, "***"))
    if dropped:
        for match in _FOLDED_SCHEME_RE.finditer(folded):
            start, end = match.span()
            # plain=False: the value is greedy \S bounded only
            # by our 256 cap, not a bounded shape -- a long
            # scheme value stopping mid-token at the cap is
            # still a credential (the end-boundary guard
            # rejected it whole and the value rode verbatim).
            if not boundary_ok(start, end, plain=False):
                continue
            ostart = index_map[start]
            oend = index_map[end - 1] + 1
            if _span_has_binary(text, ostart, oend):
                continue
            label = match.group("label5")
            vstart = index_map[start + len(label) - 1] + 1
            if vstart < oend and not text[vstart].isspace():
                # Glued scheme word ("tokenizer=...", "bearer
                # of...") is prose; a scheme credential is
                # separated from its value by the whitespace
                # this view dropped.
                continue
            # The scheme word and value were separated by the
            # whitespace this view dropped; the value starts at
            # the first non-space original character after it.
            while vstart < oend and text[vstart].isspace():
                vstart += 1
            vend = _continuation_end(text, vstart, oend)
            if vend > vstart and _scheme_value_plausible(
                    text, vstart, vend):
                vend = _extend_partial_end(text, vend)
                spans.append((vstart, vend, "***"))
    # PII scan gated: the email/card alternatives backtrack
    # quadratically over one glued prose word with no @/digit.
    if "@" not in folded and not _digit_gate(folded):
        return spans
    scanner = _PiiScanner(folded)
    pos = 0
    while True:
        match = scanner.search(pos)
        if match is None:
            break
        # Default resume is past this match; a trimmed/refused
        # dropped email resumes earlier (below), because the
        # greedy dropped match glues following prose -- and a
        # second split address -- into its domain, and
        # finditer past it never scanned that address
        # ("jane @ realmail.io and bob @ example.org" masked
        # only the first; a refused mention hid both).
        pos = match.end()
        replacement = _pii_replacement(match)
        if replacement is None:
            continue
        start, end = match.span()
        if dropped and not boundary_ok(start, end):
            continue
        ostart = index_map[start]
        oend = index_map[end - 1] + 1
        if _span_has_binary(text, ostart, oend):
            continue
        if dropped and match.groupdict().get("email") and any(
                ch.isspace() for ch in text[ostart:oend]):
            # The dropped view glued prose onto the address;
            # mask the address, keep the prose (see
            # _dropped_email_span).
            local = match.groupdict()["email"].partition("@")[0]
            trimmed = _dropped_email_span(
                text, ostart, oend,
                index_map[start + len(local)])
            if trimmed is None:
                pos = start + len(local) + 1
                continue
            ostart, oend, replacement = trimmed
            resume = end
            while resume > start \
                    and index_map[resume - 1] >= oend:
                resume -= 1
            pos = max(start + len(local) + 1, resume)
        spans.append((ostart, oend, replacement))
    return spans


def _apply_spans(text: str, spans: list) -> str:
    if not spans:
        return text
    # Merge overlapping spans (the whitespace-kept view masks a
    # split value's first fragment, the dropped view the whole
    # joined value): keeping only the earlier span leaked the
    # continuation fragment past its end.
    merged = []
    for start, end, replacement in sorted(
            spans, key=lambda span: (span[0], -span[1])):
        if merged and start < merged[-1][1]:
            prev_start, prev_end, prev_repl = merged[-1]
            if end > prev_end:
                merged[-1] = (prev_start, end,
                              replacement
                              if end - start > prev_end - prev_start
                              else prev_repl)
            continue
        merged.append((start, end, replacement))
    out, cursor = [], 0
    for start, end, replacement in merged:
        out.append(text[cursor:start])
        out.append(replacement)
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def _truncation_straddle_mask(text: str) -> str:
    if "truncated" not in text:
        return text
    text = _USERINFO_STRADDLE_RE.sub(r"\1:***", text)
    text = _USERINFO_TOKEN_STRADDLE_RE.sub(r"\1***", text)
    return _PII_STRADDLE_RE.sub("***", text)


def _folded_mask(text: str, lowered: str = None) -> str:
    """Mask split/respelled secret and PII shapes (see above)."""
    # Every _WS_SPLIT_RE alternative requires whitespace, and
    # the verdict is needed twice below (suspicion gate and
    # dropped view): settle it once.
    ws_split = _ws_split_suspicious(text, lowered) \
        if _WHITESPACE_RE.search(text) else False
    if not ws_split \
            and not _FOLD_SUSPICIOUS_RE.search(text) \
            and not _email_lookalike_suspicious(text):
        return _truncation_straddle_mask(text)
    folded, index_map = _fold_view(text)
    spans = _folded_spans(text, folded, index_map, dropped=False) \
        if folded != text else []
    if ws_split:
        folded2, index_map2 = _fold_view(text, drop_whitespace=True)
        spans += _folded_spans(text, folded2, index_map2,
                               dropped=True)
    return _truncation_straddle_mask(_apply_spans(text, spans))


def secret_shaped_in(text) -> bool:
    """True when a text carries a credential/PII shape in any
    recognisable spelling -- the detection parity point for
    lint warnings and scaffold refusal, so a hand-written
    needle is judged by the same scan that masks receipts."""
    if not isinstance(text, str) or not text:
        return False
    # Reserved example-domain emails are documentation/test
    # data: a needle asserting ada@example.com is an honest
    # anchor, not a PII leak to warn/refuse on. (Masking still
    # masks them in data cells/receipts, where the value is
    # republished data rather than an asserted marker.)
    lowered = text.lower()
    if not any(core in lowered for core in _SECRET_SHAPED_CORES) \
            and not any(core in lowered for core in
                        ("s3cret", "t0ken", "p@ssword")) \
            and not _adjacent_suspicious(lowered) \
            and not _fold_suspicious(text, lowered) \
            and not _pii_suspicious(text):
        return False
    # The lookbehind keeps the exemption from eating a
    # userinfo password ("https://user:<v>@host.example/"):
    # there the "local part" is the credential, not an address.
    text = re.sub(
        r"(?<![A-Za-z0-9._%+:/-])[A-Za-z0-9._%+-]+@"
        r"(?:example\.(?:com|org|net|edu)"
        r"|[A-Za-z0-9.-]+\.(?:example|test|invalid|localhost))",
        "user at example", text, flags=re.IGNORECASE)
    return mask_secret_shaped(text) != text \
        or bool(labelled_secret_values(text))


def secret_shaped_values(text, lowered=None) -> list:
    """Known-token-shaped values in a text, for bare-repeat and
    encoded-form scrubbing: a claim/evidence field carrying the
    token itself in one place and its base64/reversed/sliced form
    in another leaked the second copy while only the shaped
    occurrence masked."""
    if not isinstance(text, str) or not text:
        return []
    if lowered is None:
        lowered = text.lower()
    values = []
    if _cores_present(text, lowered, _SECRET_TOKEN_CORES) \
            or _digit_gate(text):
        for match in _SECRET_TOKEN_RE.finditer(text):
            value = match.group(0)
            if value not in values and len(values) < 256:
                values.append(value)
    if _fold_suspicious(text, lowered):
        # Split/respelled token: the folded spelling is the
        # value a bare repeat would quote, so it joins the
        # known-secret set in its normalised form.
        for dropped in (False, True):
            if dropped and not _ws_split_suspicious(
                    text, lowered):
                continue
            folded, index_map = _fold_view(
                text, drop_whitespace=dropped)
            if not _cores_present(
                    folded, folded.lower(), _SECRET_TOKEN_CORES) \
                    and not _digit_gate(folded):
                continue
            for match in _SECRET_TOKEN_RE.finditer(folded):
                if dropped:
                    ostart = index_map[match.start()]
                    oend = index_map[match.end() - 1] + 1
                    segment = text[ostart:oend]
                    if any(ch.isspace() for ch in segment):
                        # Same prose guard as _folded_spans:
                        # "sk-123 short" joins into a shape but
                        # is not a split token.
                        continuation = segment.split()[1:]
                        if match.end() - match.start() < 18 \
                                and not any(
                                    any(ch.isdigit() for ch in frag)
                                    or (any(ch.isupper()
                                            for ch in frag)
                                        and any(ch.islower()
                                                for ch in frag))
                                    for frag in continuation):
                            continue
                value = match.group(0)
                if value not in values and len(values) < 256:
                    values.append(value)
    return values


def mask_secret_shaped(text: str) -> str:
    """Text with secret/PII-shaped substrings masked (label/DSN
    prefix kept), in literal, split and respelled spellings.
    Cores/suspicion gates settle ordinary text cheaply."""
    if not isinstance(text, str) or not text:
        return text
    lowered = text.lower()
    if not _cores_present(text, lowered, _SECRET_SHAPED_CORES) \
            and not _adjacent_suspicious(lowered) \
            and not _fold_suspicious(text, lowered) \
            and not _pii_suspicious(text) \
            and "truncated" not in text:
        return text
    # Bare repeats of a value this text labels ("api_key -> <v>
    # and again <v>") are the same secret; redact scrubbed
    # them, mask left the second copy. Extract before masking.
    bare = labelled_secret_values(text) if any(
        marker in text for marker in
        ("=", ":", "->", "|", "--", "[", '"', "'", "://",
         "?", "#", ";")) or _adjacent_labelled_values(text) \
        else []
    text = _folded_mask(text, lowered)

    # Manual scan, not .sub: a literal greedy shape glued by
    # a charset separator into the next token
    # ("sk-..._eyJ<header>.payload.sig", no whitespace for
    # the folded view to drop) stops mid-token, and the
    # extension over the remainder must consume it too.
    parts, pos = [], 0
    for match in _SECRET_SHAPED_RE.finditer(text):
        if match.start() < pos:
            continue
        label = None
        for group in ("label", "label2", "label3", "label4"):
            if match.group(group):
                label = match.group(group)
                break
        dsn = match.group("dsn") or match.group("dsn2")
        end = match.end()
        if label:
            value = match.group(0)[len(label):]
            if re.fullmatch(r"(?:PWD|OLDPWD)\s*[:=]\s*", label):
                # Shell working directory, not a password.
                replacement = match.group(0)
            elif _clean_secret_value(value).lower() \
                    in _NON_SECRET_VALUES:
                replacement = match.group(0)
            else:
                replacement = label + "***"
                # A following query parameter is not part of
                # the value ("?api_key=<v>&ok=visible" keeps ok).
                amp = re.search(r"&[A-Za-z_][\w-]*=",
                                text[match.start() + len(label):end])
                if amp:
                    end = match.start() + len(label) + amp.start()
                else:
                    end = _extend_partial_end(text, end)
        elif dsn:
            replacement = dsn + "***@"
        else:
            replacement = "***"
            end = _extend_partial_end(text, end)
        parts.append(text[pos:match.start()])
        parts.append(replacement)
        pos = end
    if parts:
        parts.append(text[pos:])
        text = "".join(parts)
    text = _mask_pii_text(_mask_adjacent_labelled(text))
    if bare:
        text = scrub_known_secret_text(text, bare)
    return text


@functools.lru_cache(maxsize=64)
def _normalized_anchors(cores, delta: int) -> tuple:
    return tuple(
        core if isinstance(core, tuple) else (core, delta)
        for core in cores)


def _core_anchored_finditer(pattern, text: str, lowered: str,
                            cores, delta: int = 0):
    """pattern.finditer(text) for a pattern whose every match
    starts `delta` chars before an occurrence of one of `cores`
    (lowered). The shape patterns (Bearer/Token/Authorization/
    password-is/query/userinfo) otherwise try their alternation
    at every character position of a large document -- ~100ms
    per pattern on 450KB of prose carrying one trigger word.
    Core occurrences are found with C substring search and the
    pattern is only attempted there; match order, overlap and
    \\b context are exactly finditer's. IGNORECASE-special text
    falls back to the plain scan.

    Each core's next occurrence is cached in a heap and only
    re-searched once `pos` passes it: re-finding every core at
    every anchor made a document dense in one trigger word
    ("token count" per sentence) quadratic -- each absent core
    rescanned to end-of-text per occurrence (~1.6s of find() on
    180KB of such prose, 4x the text costing ~9x the time). A
    cached occurrence at/after pos+delta is still the first one
    there, and an exhausted core stays exhausted, so the starts
    attempted are exactly the uncached scan's."""
    if not text.isascii() and any(
            ch in text for ch in _IGNORECASE_SPECIALS):
        yield from pattern.finditer(text)
        return
    anchors = _normalized_anchors(tuple(cores), delta)
    # Heap of (match start, anchor index); one entry per core
    # with a known next occurrence.
    heap = []
    for index, (core, core_delta) in enumerate(anchors):
        at = lowered.find(core, core_delta)
        if at >= 0:
            heap.append((at - core_delta, index))
    heapq.heapify(heap)
    pos = 0
    while heap and pos <= len(text):
        # Refresh entries `pos` has passed (they sort before any
        # live entry, whose start is >= pos).
        while heap and heap[0][0] < pos:
            _, index = heapq.heappop(heap)
            core, core_delta = anchors[index]
            at = lowered.find(core, pos + core_delta)
            if at >= 0:
                heapq.heappush(heap, (at - core_delta, index))
        if not heap:
            return
        start = heap[0][0]
        match = pattern.match(text, start)
        if match is None:
            pos = start + 1
            continue
        yield match
        pos = match.end() if match.end() > match.start() \
            else match.end() + 1


def _core_anchored_sub(pattern, repl, text: str, lowered: str,
                       cores, delta: int = 0) -> str:
    """pattern.sub(repl, text) via _core_anchored_finditer."""
    parts, pos = [], 0
    for match in _core_anchored_finditer(
            pattern, text, lowered, cores, delta):
        parts.append(text[pos:match.start()])
        parts.append(match.expand(repl)
                     if isinstance(repl, str) else repl(match))
        pos = match.end()
    if not parts:
        return text
    parts.append(text[pos:])
    return "".join(parts)


def _decode_label(name: str) -> str:
    """Label with entity/percent-encoded characters decoded, so
    _is_sensitive_key judges the label a reader sees."""
    if "&#" in name:
        def _entity(match):
            body = match.group(1)
            try:
                code = int(body[1:], 16) if body[:1] in "xX" \
                    else int(body)
                return chr(code) if code < 0x110000 else match.group(0)
            except (ValueError, OverflowError):
                return match.group(0)
        name = re.sub(r"&#(x?[0-9a-fA-F]+);", _entity, name,
                      flags=re.IGNORECASE)
    if "%" in name:
        name = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), name)
    if "\\u" in name:
        name = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), name)
    return name


# Reduced trigger cores: every _SECRET_TRIGGER_ANCHORS entry
# contains one of these ("key" covers every *key spelling,
# "pass" covers dbpass, "sk" covers sk-/sk_/gsk_, "gh" the
# gh[pousr]_ family). The anchored confirmation scan pays a
# substring search per anchor (105) plus heap work; the
# reduced set settles the no-trigger case -- every honest
# needle in the known-secret scan -- in about half the finds
# and no heap. A reduced hit still confirms with the exact
# anchored scan, so verdicts are unchanged.
_SECRET_TRIGGER_REDUCED_CORES = (
    "token", "secret", "s3cret", "t0ken", "pass", "p@ssword",
    "pwd", "otp", "mfa", "pin", "cvv", "ssn", "cred",
    "mnemonic", "dsn", "recovery", "backup", "seed", "key",
    "database", "connection", "auth", "private", "session",
    "cookie", "bearer", "basic", "://", "code",
    "sig", "jwt", "sk", "rk", "whsec", "aiza", "glpat",
    "npm", "pypi", "hf", "shpat", "sg.", "gh", "github",
    "akia", "asia", "xox", "eyj", "ya29", "xai", "pplx",
    "dop", "sq0", "r8", "xapp", "totp")


# Leet/encoded label spellings ("ap1_key=", "p@ssw0rd=",
# "api%5Fkey%3D", "api\\u005fkey":) contain no plain trigger
# substring, so the gate returned before the assignment judge
# that already calls them sensitive ever saw the value.
_ENCODED_LABEL_MARKERS = (
    "ap1", "p@ssw0rd", "%5fkey", "&#95;key", "&#x5f;key",
    "\\u005fkey", "key%3", "key&#", "key&equals", "key&colon",
    "token%3", "secret%3", "password%3", "token&#", "secret&#",
    "password&#", "a p i", "t o k e n", "s e c r e t", "p a s s",
    ".key", "/key", ".token", "/token", ".secret", "/secret",
    ".password", "/password")


def _secret_triggered(text: str, lowered: str = None) -> bool:
    if lowered is None:
        lowered = text.lower()
    if any(marker in lowered for marker in _ENCODED_LABEL_MARKERS):
        return True
    specials = not text.isascii() and any(
        ch in text for ch in _IGNORECASE_SPECIALS)
    if specials or any(core in lowered for core in
                       _SECRET_TRIGGER_REDUCED_CORES):
        if _prefiltered_search(
                _SECRET_TRIGGER_RE, _SECRET_TRIGGER_ANCHORS,
                text, anchored=True, lowered=lowered):
            return True
    if text.isascii():
        return False
    # A respelled label ("pass\u200bword=", small-caps PASSWORD)
    # contains no ASCII trigger substring; fold it the way
    # _is_sensitive_key does and ask again. Only non-ASCII text
    # pays the folding walk.
    folded = unicodedata.normalize("NFKC", text).translate(
        _SENSITIVE_CONFUSABLES)
    folded = "".join(ch for ch in folded
                     if unicodedata.category(ch) not in ("Cf", "Cc"))
    return _prefiltered_search(
        _SECRET_TRIGGER_RE, _SECRET_TRIGGER_ANCHORS, folded,
        anchored=True)


def _clean_secret_value(value: str) -> str:
    value = value.strip().strip("\"'")
    return value.rstrip(").,>]}")


# Values that are the label's furniture, not a credential: extracting
# "Bearer" from "Authorization: Bearer x" and scrubbing every bare
# repeat would mangle ordinary prose.
_NON_SECRET_VALUES = frozenset({
    "bearer", "basic", "token", "apikey", "api-key", "digest",
    "oauth", "redacted", "none", "null", "true", "false",
    "required", "missing", "example", "placeholder"}) \
    | _SECRET_IS_STOPWORDS


def labelled_secret_values(text, min_length: int = 6,
                           _triggered: bool = False,
                           _folded: bool = False) -> list:
    """Credential values a text itself labels, for bare-repeat
    scrubbing: a document excerpt / git subject / task that writes
    "api_key=<secret>" in one place and the bare value in another
    leaked the second copy, because only the labelled occurrence
    matched a redaction pattern. Also the collection step for
    claim-wide known secrets (URL userinfo/query, command flags,
    needles): wherever the claim labels a value, a bare quote of
    it anywhere in the receipt is the same secret."""
    # _triggered: the caller already ran _secret_triggered on
    # this exact text (redact_secrets gates on it, then extracts);
    # re-running the 72-core anchored scan was pure repetition.
    if not isinstance(text, str) or not text:
        return []
    lowered = text.lower()
    if not (_triggered or _secret_triggered(text, lowered)) \
            and not _fold_suspicious(text, lowered) \
            and not _digit_gate(text):
        return []
    values = []

    def add(value):
        if not isinstance(value, str):
            return
        value = _clean_secret_value(value)
        if len(value) >= min_length \
                and value.lower() not in _NON_SECRET_VALUES \
                and value not in values and len(values) < 256:
            values.append(value)
        # "Bearer <token>" as a whole value: the token alone is
        # the part a bare repeat would quote.
        parts = value.split(None, 1)
        if len(parts) == 2 and parts[0].lower() in (
                "bearer", "basic", "token", "apikey", "digest"):
            add(parts[1])

    # Gate every shape scan on its necessary cores/separators:
    # one trigger word in a large document used to pay all of
    # them over the whole text (~0.9s on 450KB of prose).
    for match in _core_anchored_finditer(
            _USERINFO_CAPTURE_RE, text, lowered, ("://",)):
        for part in match.group(1).split(":"):
            add(part)
    for pattern, cores in ((_BEARER_RE, _BEARER_CORES),
                           (_SCHEME_TOKEN_RE, _SCHEME_TOKEN_CORES)):
        for match in _core_anchored_finditer(
                pattern, text, lowered, cores):
            add(match.group(0).split(None, 1)[1])
    for match in _core_anchored_finditer(
            _AUTHORIZATION_RE, text, lowered, ("authorization",)):
        add(match.group(3))
    for match in _core_anchored_finditer(
            _SECRET_IS_RE, text, lowered, _SECRET_IS_CORES):
        if _clean_secret_value(match.group(3)).lower() \
                not in _SECRET_IS_STOPWORDS:
            add(match.group(3))
    for match in _core_anchored_finditer(
            _QUERY_SECRET_RE, text, lowered, _QUERY_SECRET_CORES,
            delta=1):
        add(match.group(1))
    block = _PRIVATE_KEY_RE.search(text) if _cores_present(
        text, lowered, ("private key",)) else None
    if block:
        lines = block.group(0).splitlines()[1:]
        if lines and lines[-1].startswith("-----END"):
            lines = lines[:-1]
        for line in lines:
            add(line.strip())
    for value in secret_shaped_values(text, lowered):
        add(value)
    for pattern, seps in zip(_ASSIGN_RES, _ASSIGN_SEPS):
        if not any(sep in lowered for sep in seps):
            continue
        for match in pattern.finditer(text):
            sep = match.group("sep")
            if ":" not in sep and "=" not in sep \
                    and "&#" not in sep and "%" not in sep \
                    and "&equals;" not in sep.lower() \
                    and not match.group("name").startswith("-"):
                continue
            if _is_sensitive_key(_decode_label(
                    match.group("name").lstrip("-"))):
                add(match.group("value"))
    for value in _adjacent_labelled_values(text):
        add(value)
    if not _folded and _fold_suspicious(text, lowered):
        # Respelled/split label or value: extract from the
        # folded view too, so the normalised value joins the
        # known-secret set (bare repeats scrub) and lint/
        # scaffold detection sees the same secret masking does.
        folded, _index = _fold_view(text)
        if folded != text:
            for value in labelled_secret_values(
                    folded, min_length, _triggered=True,
                    _folded=True):
                add(value)
        if _ws_split_suspicious(text, lowered):
            folded2, _index2 = _fold_view(
                text, drop_whitespace=True)
            for match in _FOLDED_SCHEME_RE.finditer(folded2):
                label = match.group("label5")
                start = match.start()
                vstart = _index2[start + len(label) - 1] + 1
                oend = _index2[match.end() - 1] + 1
                if vstart < oend \
                        and not text[vstart].isspace():
                    # Glued scheme word ("tokenizer=...",
                    # "apikeys=...", "xtoken=..."): the label
                    # is a longer word containing it, not the
                    # credential label itself, and the masking
                    # scan keeps it readable -- extraction
                    # taking "izer=..." as a known secret made
                    # the scrub mask honest prose the masker
                    # itself had left alone (loop214 failure
                    # context). A scheme credential is
                    # separated from its value by the whitespace
                    # this view dropped; camel-glued labels
                    # ("token<value>") are the adjacent pass's
                    # case, judged there.
                    continue
                while vstart < len(text) and text[vstart].isspace():
                    vstart += 1
                vend = _continuation_end(text, vstart, oend)
                if vend > vstart and _scheme_value_plausible(
                        text, vstart, vend):
                    add("".join(text[vstart:vend].split()))
            for match in _SECRET_SHAPED_NOB_RE.finditer(folded2):
                label = None
                for group in ("label", "label2", "label3",
                              "label4"):
                    if match.group(group):
                        label = match.group(group)
                        break
                if label and match.start() > 0 \
                        and (folded2[match.start()].isalnum()
                             or folded2[match.start()] == "_") \
                        and (folded2[match.start() - 1].isalnum()
                             or folded2[match.start() - 1] == "_") \
                        and _index2[match.start() - 1] \
                        == _index2[match.start()] - 1:
                    # Short label glued inside a longer word
                    # ("hairpin=", "oauth="): masking refuses
                    # it (the same guard in _folded_spans), so
                    # extraction must not take its value as a
                    # known secret. Strong compound labels
                    # ("dbpassword=") stay labels.
                    word = re.split(r"[^A-Za-z0-9]+",
                                    label.lower())[0]
                    if word in ("auth", "pin", "pwd", "otp",
                                "totp", "mfa", "cvv", "dsn",
                                "pass"):
                        continue
                if label:
                    value = match.group(0)[len(label):]
                    # The dropped view glues past query/assignment
                    # separators and following prose; only a
                    # single joined token is a split value.
                    if len(value) <= 128 and re.fullmatch(
                            r"[\w.+/ -]+={0,2}", value):
                        add(value)
    return values


# ------------------------------------------------- known-secret scrub --
# A known credential value (claim env/header, verifier env, a value
# the claim labels somewhere) must not echo back in ANY recognisable
# form: command output printing base64/hex of its env secret, a
# prefix/suffix/middle slice, the repr-escaped spelling, or the
# value with separators between its characters all carried the
# secret past the exact-value replace. Forms are generated once per
# scrubber; partial matches need a long enough slice (12 chars, or
# nearly the whole value for short secrets) so ordinary words that
# happen to sit inside a secret ("password" in a passphrase) stay.

def _secret_forms(secret: str):
    """(whole forms, partial forms) for one known secret."""
    whole = {secret}
    partial = {secret}
    if len(secret) > 1024:
        # Encoding a huge value to hunt its echo costs more than
        # the receipt; the whole value still scrubs.
        return whole, set()
    import base64
    import urllib.parse
    raw = secret.encode("utf-8", "replace")
    for form in (urllib.parse.unquote(secret),
                 urllib.parse.quote(secret, safe=""),
                 urllib.parse.quote_plus(secret, safe=""),
                 "".join(f"%{byte:02X}" for byte in raw),
                 "".join(f"&#{byte};" for byte in raw),
                 "".join(f"&#x{byte:x};" for byte in raw),
                 repr(secret)[1:-1],
                 json.dumps(secret)[1:-1],
                 secret.encode("unicode_escape").decode("ascii"),
                 secret[::-1],
                 secret.translate(str.maketrans(
                     "abcdefghijklmnopqrstuvwxyz"
                     "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                     "nopqrstuvwxyzabcdefghijklm"
                     "NOPQRSTUVWXYZABCDEFGHIJKLM"))):
        if form:
            whole.add(form)
    for encoded in (base64.b64encode(raw),
                    base64.urlsafe_b64encode(raw),
                    base64.b32encode(raw),
                    base64.b85encode(raw),
                    base64.a85encode(raw),
                    base64.b64encode(
                        secret.encode("utf-16-le", "replace"))):
        text = encoded.decode("ascii")
        whole.add(text)
        whole.add(text.rstrip("="))
    b64 = base64.b64encode(raw).decode("ascii")
    partial.add(b64)
    partial.add(raw.hex())
    partial.add(secret[::-1])
    whole.add(raw.hex())
    whole.add(raw.hex().upper())
    whole.add(" ".join(raw.hex()[i:i + 2]
                       for i in range(0, len(raw.hex()), 2)))
    whole.add(":".join(raw.hex()[i:i + 2]
                       for i in range(0, len(raw.hex()), 2)))
    return {f for f in whole if len(f) >= 4}, partial


def make_secret_scrubber(values):
    """Callable scrubbing every known secret form from a string.

    Built once per receipt/check (forms + partial-match grams),
    then applied per string; no global cache, so claim secrets
    are not retained past the call in a long-lived MCP server."""
    whole_forms = set()
    gram_map = {}
    folded_gram_map = {}
    separator_secrets = []
    min_threshold = 12
    for secret in values or []:
        if not isinstance(secret, str) or len(secret) < 4:
            continue
        whole, partial = _secret_forms(secret)
        whole_forms.update(whole)
        if 8 <= len(secret) <= 512:
            threshold = min(12, max(8, len(secret) - 2))
            for form in partial:
                lowered = form.lower()
                if len(lowered) != len(form) or len(form) < 8:
                    continue
                for offset in range(len(form) - 7):
                    gram = lowered[offset:offset + 8]
                    entries = gram_map.setdefault(gram, [])
                    if len(entries) < 8:
                        entries.append((lowered, offset, threshold))
            if len(gram_map) > 65536:
                gram_map = {}
            min_threshold = min(min_threshold, threshold)
            separator_secrets.append(secret)
            # Folded form (split/respelled echo): a known value
            # broken by an invisible character, ANSI escape or
            # whitespace, or respelled fullwidth/confusable,
            # copies as the credential but matched no form
            # above. Grams over the folded spelling, spans
            # mapped back through the fold index map.
            folded_secret = _fold_view(
                secret, drop_whitespace=True,
                drop_separators=True)[0].lower()
            if len(folded_secret) >= 8:
                for offset in range(len(folded_secret) - 7):
                    gram = folded_secret[offset:offset + 8]
                    entries = folded_gram_map.setdefault(gram, [])
                    if len(entries) < 8:
                        entries.append(
                            (folded_secret, offset, threshold))
                if len(folded_gram_map) > 65536:
                    folded_gram_map = {}
    whole_lower = sorted({form.lower() for form in whole_forms
                          if len(form.lower()) == len(form)},
                         key=len, reverse=True)
    # Forms whose lower() changes length (rare unicode) can only
    # be matched exactly, without span arithmetic on a lowered copy.
    exact_forms = [form for form in whole_forms
                   if len(form.lower()) != len(form)]

    # Probe grams for the folded gate: a match of at least
    # `threshold` folded chars contains an 8-gram starting at a
    # form offset that is a multiple of threshold-7, so probing
    # only those offsets (C-speed `in`) cannot miss a match the
    # gram walk below would accept. The old gate skipped plain
    # ASCII with no " \t._-" at all, which let a newline- or
    # slash-split echo -- and a separator-bearing secret echoed
    # joined -- past the scrubber entirely.
    folded_probe_grams = {
        gram for gram, entries in folded_gram_map.items()
        if any(offset % max(1, threshold - 7) == 0
               for _form, offset, threshold in entries)}

    def folded_spans(text):
        if not folded_gram_map or len(text) < min_threshold:
            return []
        folded, index_map = _fold_view(
            text, drop_whitespace=True, drop_separators=True)
        lowered = folded.lower()
        if len(lowered) != len(folded):
            return []
        if len(text) > 20000 and text.isascii() \
                and "\x1b" not in text:
            # Large plain text: sampled-gram C-speed gate
            # before building the gram set (whole and >=16-char
            # partial echoes still catch; a short partial in a
            # huge document is the accepted residual).
            sampled = {gram for gram in folded_gram_map
                       if any(offset % 8 == 0
                              for _f, offset, _t
                              in folded_gram_map[gram])}
            if not any(gram in lowered for gram in sampled):
                return []
        elif not any(gram in lowered
                     for gram in folded_probe_grams):
            return []
        spans = []
        grams = {lowered[i:i + 8]
                 for i in range(len(lowered) - 7)}
        for gram in grams & folded_gram_map.keys():
            for form, offset, threshold in folded_gram_map[gram]:
                start = lowered.find(gram)
                while start >= 0:
                    lo, hi = start, start + 8
                    form_lo, form_hi = offset, offset + 8
                    while lo > 0 and form_lo > 0 \
                            and lowered[lo - 1] == form[form_lo - 1]:
                        lo -= 1
                        form_lo -= 1
                    while hi < len(lowered) \
                            and form_hi < len(form) \
                            and lowered[hi] == form[form_hi]:
                        hi += 1
                        form_hi += 1
                    if hi - lo >= threshold:
                        spans.append((index_map[lo],
                                      index_map[hi - 1] + 1))
                    start = lowered.find(gram, start + 1)
        return spans

    def scrub(text):
        if not isinstance(text, str) or len(text) < 4 \
                or not (whole_lower or exact_forms):
            return text
        for form in exact_forms:
            if form in text:
                text = text.replace(form, "***")
        lowered = text.lower()
        if len(lowered) != len(text):
            for form in whole_lower:
                # Case-insensitive span mapping is unsound here;
                # exact forms above already ran.
                if form in lowered:
                    text = re.sub(re.escape(form), "***", text,
                                  flags=re.IGNORECASE)
                    lowered = text.lower()
            return _apply_spans(text, folded_spans(text))
        spans = []
        for form in whole_lower:
            start = lowered.find(form)
            while start >= 0:
                spans.append((start, start + len(form)))
                start = lowered.find(form, start + 1)
        if gram_map and len(text) >= min_threshold:
            grams = {lowered[i:i + 8]
                     for i in range(len(lowered) - 7)}
            for gram in grams & gram_map.keys():
                for form, offset, threshold in gram_map[gram]:
                    start = lowered.find(gram)
                    while start >= 0:
                        lo, hi = start, start + 8
                        form_lo, form_hi = offset, offset + 8
                        while lo > 0 and form_lo > 0 \
                                and lowered[lo - 1] == form[form_lo - 1]:
                            lo -= 1
                            form_lo -= 1
                        while hi < len(lowered) \
                                and form_hi < len(form) \
                                and lowered[hi] == form[form_hi]:
                            hi += 1
                            form_hi += 1
                        if hi - lo >= threshold:
                            spans.append((lo, hi))
                        start = lowered.find(gram, start + 1)
        if separator_secrets and any(
                ch in text for ch in " \t._-"):
            # Gate on the separator-stripped text (C-speed
            # translate + find) before compiling a per-secret
            # pattern most strings will never match.
            stripped = lowered.translate(
                {ord(ch): None for ch in " \t._-"})
            for secret in separator_secrets:
                probe = secret.lower().translate(
                    {ord(ch): None for ch in " \t._-"})
                if probe and probe in stripped:
                    pattern = re.compile(
                        r"[ \t._-]".join(
                            re.escape(ch) for ch in secret),
                        re.IGNORECASE)
                    for match in pattern.finditer(text):
                        spans.append(match.span())
        spans += folded_spans(text)
        if not spans:
            return text
        spans.sort()
        out, cursor = [], 0
        for lo, hi in spans:
            if hi <= cursor:
                continue
            out.append(text[cursor:max(lo, cursor)])
            out.append("***")
            cursor = hi
        out.append(text[cursor:])
        return "".join(out)

    return scrub


def scrub_known_secret_text(text, values) -> str:
    """One string with every known secret form replaced by ***."""
    if not isinstance(text, str) or not text or not values:
        return text
    return make_secret_scrubber(values)(text)


def redact_secrets(text):
    """Text with labelled credential values replaced by ***.

    Bare repeats of a value the same text labels are scrubbed too
    (see labelled_secret_values), in every recognisable form."""
    if not isinstance(text, str) or not text:
        return text
    lowered_text = text.lower()
    triggered = _secret_triggered(text, lowered_text)
    if not triggered \
            and not _fold_suspicious(text, lowered_text) \
            and not _pii_suspicious(text) \
            and "truncated" not in text:
        return text
    # Extract before masking: once the labelled occurrence is
    # ***, the value is no longer there to learn from.
    bare = labelled_secret_values(text, _triggered=triggered)
    # Gate every shape sub on its necessary cores/separators,
    # judged on the current text (a sub only ever replaces a
    # value with ***, so it cannot create a core that the gate
    # would need to see -- and the gate re-reads `out` anyway).
    # One trigger word in a large document used to pay every
    # scan over the whole text (~2.6s on 450KB of prose).
    out = text
    lowered = [None, None]  # [text the lowering belongs to, lowered]

    def lowered_of():
        if lowered[0] is not out:
            lowered[0] = out
            lowered[1] = out.lower()
        return lowered[1]

    def cores_present(cores):
        return _cores_present(out, lowered_of(), cores)

    if cores_present(("private key",)):
        out = _PRIVATE_KEY_RE.sub(
            lambda m: m.group(1) + "\n***\n" + (
                m.group(2) if m.group(2).startswith("-----")
                else ""),
            out)
    out = _core_anchored_sub(
        _AUTHORIZATION_RE,
        lambda m: m.group(1) + (m.group(2) or "") + "***",
        out, lowered_of(), ("authorization",))
    out = _core_anchored_sub(
        _USERINFO_RE, r"\1***@", out, lowered_of(), ("://",))
    out = _core_anchored_sub(
        _BEARER_RE, r"\1\2***", out, lowered_of(), _BEARER_CORES)
    out = _core_anchored_sub(
        _SCHEME_TOKEN_RE, r"\1\2***", out, lowered_of(),
        _SCHEME_TOKEN_CORES)

    def _is_sub(match):
        if _clean_secret_value(match.group(3)).lower() \
                in _SECRET_IS_STOPWORDS:
            return match.group(0)
        return match.group(1) + match.group(2) + "***"

    out = _core_anchored_sub(
        _SECRET_IS_RE, _is_sub, out, lowered_of(),
        _SECRET_IS_CORES)
    # Short URL parameter names that are credentials only in a
    # query/fragment (?code=..., #sig=...), not in prose.
    out = _core_anchored_sub(
        _QUERY_SECRET_SUB_RE, r"\1***", out, lowered_of(),
        _QUERY_SECRET_CORES, delta=1)

    def _sub(match):
        name = match.group("name").lstrip("-")
        sep = match.group("sep")
        # A bare "--flag value" / "word value" is only an assignment
        # when the flag itself is the credential label; "token count"
        # in prose (sep is plain space, no dashes) stays readable.
        if ":" not in sep and "=" not in sep \
                and "&#" not in sep and "%" not in sep \
                and "&equals;" not in sep.lower() \
                and not match.group("name").startswith("-"):
            return match.group(0)
        if re.split(r"[^A-Za-z0-9]+", name)[-1].lower() in (
                "count", "total", "length", "size", "limit",
                "quota", "usage", "bytes", "chars") \
                and _clean_secret_value(
                    match.group("value")).isdigit():
            # token_count=5 / password_length=12 is a measurement
            # of a credential, not the credential.
            return match.group(0)
        if _clean_secret_value(match.group("value")).lower() \
                in _NON_SECRET_VALUES:
            # "password: required" / "token=none" is prose about
            # a credential, not the credential (extraction
            # already treats these values as non-secrets).
            return match.group(0)
        if not _is_sensitive_key(_decode_label(name)):
            # The value may itself carry a labelled secret the
            # outer match swallowed ("ok=1#access_token=..."):
            # redact inside it rather than returning it whole.
            head = match.group(0)[:match.start("value")
                                     - match.start()]
            return head + redact_secrets(match.group("value"))
        return (f"{match.group('quote')}{match.group('name')}"
                f"{match.group('quote')}{sep}***")

    for pattern, seps in zip(_ASSIGN_RES, _ASSIGN_SEPS):
        if cores_present(seps):
            out = pattern.sub(_sub, out)
    out = _mask_adjacent_labelled(out)
    if cores_present(_SECRET_TOKEN_CORES) \
            or _digit_gate(out):
        # Bare known-token shapes (sk-.../ghp_.../JWT/AKIA...):
        # no label for the assignment patterns to match, so they
        # rode verbatim into every receipt surface. Manual
        # scan: a greedy shape glued into the next token
        # ("sk-..._eyJ<header>.payload.sig") or stopping at a
        # split JWT's second dot ("eyJ<h>.eyJ<p>. sig") must
        # consume the remainder it partially ate, or the
        # shapeless tail leaks past the folded pass below.
        parts, pos = [], 0
        for match in _SECRET_TOKEN_RE.finditer(out):
            if match.start() < pos:
                continue
            parts.append(out[pos:match.start()])
            parts.append("***")
            pos = _extend_partial_end(out, match.end())
        if parts:
            parts.append(out[pos:])
            out = "".join(parts)
    if bare:
        out = scrub_known_secret_text(out, bare)
    # Split/respelled shapes, PII, and truncation-straddling
    # prefixes the literal passes cannot see.
    out = _folded_mask(out)
    out = _mask_pii_text(out)
    return out

def _num(value):
    """Finite int/float, or None. Bools are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _needles(check, fields=_NEEDLE_FIELDS) -> list:
    out = []
    for field_name in fields:
        value = check.get(field_name)
        if value is None:
            continue
        out.extend(value if isinstance(value, list) else [value])
    return [n for n in out if isinstance(n, str)]


# Boilerplate present on almost any page/file: long, not specific.
_GENERIC_NEEDLES = (
    "<!doctype html", "<html", "lorem ipsum", "hello world",
    "abcdefghijklmnopqrstuvwxyz", "the quick brown fox",
    "import os", "import sys", "copyright (c)", "all rights reserved",
    # Stock document headings / page furniture: present in
    # almost any report or site, however the work went.
    "introduction", "conclusion", "abstract", "references",
    "table of contents", "executive summary",
    "welcome to our website", "welcome to the website",
    # Stock page furniture: the example.com placeholder and
    # nav/footer strings every site carries.
    "example domain", "privacy policy", "terms of service",
    "illustrative examples in documents",
    "this domain is for use in", "more information...",
    "welcome to wikipedia",
    "home | about", "about | contact", "cookie policy",
    "permission is hereby granted", "def __init__(self")
_GENERIC_NEEDLE_RE = re.compile(
    "|".join(re.escape(g) for g in _GENERIC_NEEDLES), re.IGNORECASE)


def _visible_text(text: str) -> str:
    """Search-normalised needle text: NFC, invisible format
    characters removed (the engine strips them before searching, so
    padding a needle with zero-width characters adds no length the
    search can see), whitespace runs collapsed."""
    if text.isascii():
        # Fast path (the huge-claim hot loop): no invisible format
        # characters exist in ASCII, NFC is identity.
        stripped = text.strip()
        if "  " not in stripped and "\t" not in stripped \
                and "\n" not in stripped and "\r" not in stripped:
            return stripped
        return re.sub(r"\s+", " ", stripped)
    text = unicodedata.normalize("NFC", text)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) != "Cf")
    return re.sub(r"\s+", " ", text).strip()


def _needle_points(needle: str, text: str = None) -> float:
    """Specificity of one needle: 'ok' matches anything, a sentence
    from the real output matches only the real thing. Padding does
    not count: 'aaaa…' and 'the the the…' are long, not specific."""
    if text is None:
        text = _visible_text(needle)
    if not text or _placeholder_search(text):
        return 0.0
    if len(text) <= 4:
        return 0.5
    if len(text) <= 10:
        points = 2.5
    elif len(text) <= 24:
        points = 5.0
    else:
        points = 6.5
    if len(text) <= 40 and _GENERIC_NEEDLE_RE.search(text):
        # "<!doctype html>" / "hello world" alone: any page or stub
        # carries it. A longer needle quoting it in context keeps
        # its points.
        return min(points, 1.0)
    if len(text) <= 200 and "permission is hereby granted" \
            in text.lower():
        # A licence header quoted at length is still boilerplate
        # any scaffold carries, not the claimed work.
        return min(points, 1.0)
    lines = [line.strip() for line in needle.splitlines()
             if line.strip()]
    if len(lines) >= 2 and all(
            re.match(r"(?:import|from|#include|using|require)\b",
                     line) for line in lines):
        # An import block is the top of almost any source file.
        return min(points, 1.0)
    if len(set(text)) <= 4:
        # Only a near-single-character needle can have <=2
        # distinct non-space characters; the regex strip of
        # every needle was pure overhead on the hot loop.
        compact = re.sub(r"\s+", "", text)
        if len(compact) >= 8 and len(set(compact)) <= 2:
            return 0.5
    # A short unit repeated to reach length ('the the the…',
    # truncated repetition counts). The Python KMP loop this
    # replaced cost ~1us per needle character, which at
    # 20,000 needles was most of proof_strength. Instead:
    # a period-p text re-occurs its own head probe at p, so
    # probe occurrences (C-speed find) are the only period
    # candidates; verify each by one C-speed compare. A
    # crafted needle can plant false probe occurrences, so
    # verification is budgeted -- past it the needle keeps
    # its points (bounded over-credit on one needle) rather
    # than scanning quadratically.
    if len(text) >= 6:
        probe = text[:min(64, len(text) // 3)]
        start = 1
        for _ in range(8):
            period = text.find(probe, start)
            if period < 0 or period > len(text) // 3:
                break
            if text[period:] == text[:-period] \
                    and text[:period].strip():
                return min(points, 1.0)
            start = period + 1
    return points


def _path_key(value, base=None) -> str:
    """Path identity for duplicate suppression. With a base (the
    claim file's directory), a relative path and the absolute
    spelling of the same file are one artifact: root-relative
    vs included-suite-rebased-absolute was a laundering route
    to a second independent group + facet for one file.
    Lexical only (normpath/abspath): strength opens nothing,
    so a symlink alias stays a distinct key."""
    text = str(value or "").replace("\\", "/")
    if not text:
        return ""
    if base and not os.path.isabs(text):
        text = os.path.join(base, text)
    return os.path.normpath(text)


def _artifact_key(check, base=None) -> tuple:
    """What artifact a check asserts on (for duplicate suppression)."""
    ctype = check.get("type")
    if ctype == "command":
        command = check.get("command", "")
        shown = command if isinstance(command, str) else " ".join(
            map(str, command))
        return ("command", " ".join(shown.split()),
                _path_key(check.get("cwd"), base)
                if check.get("cwd") else "")
    if ctype == "diff":
        return ("diff", _path_key(check.get("before"), base),
                _path_key(check.get("after"), base))
    if check.get("url"):
        return ("url", str(check["url"]),
                _path_key(check.get("path"), base)
                if check.get("path") else "")
    path = check.get("path")
    if isinstance(path, str) and path:
        return ("path", _path_key(path, base))
    return (str(ctype), str(check.get("name") or ""))


_TEST_RUNNERS = {"pytest", "unittest", "jest", "vitest", "tox", "nox",
                 "rspec", "phpunit", "mocha", "ava", "playwright",
                 "ctest", "busted", "robot", "meson", "ginkgo",
                 "trial", "pest", "bun", "deno", "mix", "swift",
                 "dotnet", "mvn", "gradle"}


def _command_family(check, base=None):
    """Runner identity for near-duplicate grouping, or None.

    `pytest -q`, `python3 -m pytest tests/ -x` and `pytest tests`
    re-run the same suite: one piece of evidence however the flags
    are shuffled. Likewise grep needles split across four commands
    on one file. Different runners (pytest + jest) and different
    programs stay independent."""
    segments = _segments(check.get("command", ""))
    if not segments:
        return None
    words = _unwrap(segments[0][1])
    if not words:
        return None
    program, args = _program_args(words)
    shell_inner = _shell_inner(program, args)
    if shell_inner:
        return _command_family(
            {"command": shell_inner, "cwd": check.get("cwd")}, base)
    cwd = _path_key(check.get("cwd"), base) \
        if check.get("cwd") else ""
    if program in ("python", "python3") and args[:1] == ["-m"] \
            and len(args) > 1 and args[1] in _TEST_RUNNERS:
        return ("runner", args[1], cwd)
    if program in _TEST_RUNNERS:
        return ("runner", program, cwd)
    if program in ("go", "cargo", "npm", "yarn", "pnpm", "make") \
            and args[:1] in (["test"], ["check"]):
        return ("runner", f"{program} {args[0]}", cwd)
    if program in ("grep", "rg"):
        plain = [a for a in args if not a.startswith("-")]
        # plain[0] is the pattern; the rest are the files searched.
        return ("grep", tuple(sorted(plain[1:])), cwd)
    return None


def _group_key(check, base=None) -> tuple:
    """Near-duplicates: same type asserting on the same artifact.
    Splitting one assertion across four checks (min_bytes 100, 101,
    102, 103 on one file) is one piece of evidence, not four."""
    if check.get("type") == "command":
        family = _command_family(check, base)
        if family is not None:
            return ("command", family)
    if check.get("type") in ("image", "screenshot") \
            and check.get("path") and not check.get("url") \
            and not check.get("baseline"):
        # An image check and a screenshot check on the same
        # file assert the same picture twice: they bought
        # two coverage groups, two facets and the visual
        # corroboration bonus for one artifact. A capture
        # (url) or a baseline regression is distinct
        # evidence and keeps its own group.
        return ("visual-file", _artifact_key(check, base))
    return (check.get("type"), _artifact_key(check, base))


class _NeedleRegistry:
    """Claim-wide needle credit. A needle that is a substring of one
    already credited on the same artifact adds nothing (it passes
    whenever the longer one does); the same needle on a different
    artifact is weaker corroboration, credited at a quarter."""

    def __init__(self, base=None):
        self.base = base
        self.truncated = False  # a work budget ran out (below)
        self._exhausted = False
        self._credited = 0
        self._gram_entries = 0
        self._candidate_chars = 0
        self.seen = []  # (artifact_key, stripped needle)
        # Indexes so a 10k-check claim is not a quadratic scan:
        # every needle used to be substring-tested against every
        # earlier needle (50M tests at the 10k-check cap, seconds
        # in lint/strength). A seen needle containing the query
        # contains every gram of the query, so verifying only the
        # rarest gram's candidates preserves the exact semantics.
        self._exact = {}   # needle -> {artifact_key}
        self._grams = {}   # 4-gram -> [index into seen]
        self._gram_max_len = {}  # 4-gram -> longest needle with it
        self._last_check = None
        self._last_key = None

    @staticmethod
    def _norm(text):
        # The same needle respelled in case or edge
        # punctuation ("Checkout total computed correctly"
        # vs "...correctly!") is the same assertion on
        # another artifact, not a second specific needle:
        # four respellings scored near double the exact
        # repeats. Internal punctuation stays (codec_name=
        # h264 is not codec name h264).
        # Sentence punctuation/quotes only: a label needle
        # ("rows =", "total:") is a different assertion from
        # the bare word, and stripping '=' quartered the
        # api template's stdout label needle.
        norm = text.casefold().strip()
        return norm.strip("\"'([{<.!?,;)]}>*#~`")

    def _register(self, key, text):
        index = len(self.seen)
        self.seen.append((key, text))
        exact = self._exact.setdefault(self._norm(text), set())
        already = key in exact
        exact.add(key)
        if already:
            # Same needle, same artifact: its grams already
            # point at the first registration, and an exact
            # repeat is settled by _exact before any scan.
            return
        # One gram size only: indexing 1/2/4/12-grams cost ~4x the
        # entries (a 2000-check claim spent seconds registering
        # grams lint never queried). Queries of >=4 chars use the
        # rarest 4-gram; shorter needles (0.5 points) are suppressed
        # only on an exact repeat, below.
        if len(text) >= 5:
            # A containing needle is longer than a >=4-char
            # query, so a 4-char needle can never contain one
            # and needs no gram entries.
            grams = {text[i:i + 4] for i in range(len(text) - 3)}
            self._gram_entries += len(grams)
            if self._gram_entries > _MAX_GRAM_ENTRIES:
                # Long-needle stuffing: gram entries are the
                # memory/time sink. This needle was already
                # credited against the prior registry; later
                # needles earn nothing rather than risk
                # over-crediting against a partial index.
                self.truncated = self._exhausted = True
                return
            grams_index = self._grams
            gram_max = self._gram_max_len
            text_len = len(text)
            for gram in grams:
                entries = grams_index.get(gram)
                if entries is None:
                    grams_index[gram] = [index]
                else:
                    entries.append(index)
                if text_len > gram_max.get(gram, 0):
                    gram_max[gram] = text_len

    def points(self, check, needle) -> float:
        if self._exhausted or self._credited >= _MAX_CREDITED_NEEDLES:
            self.truncated = self._exhausted = True
            return 0.0
        self._credited += 1
        text = _visible_text(needle)
        base = _needle_points(needle, text)
        if not base:
            return 0.0
        if check is self._last_check:
            key = self._last_key
        else:
            key = _artifact_key(check, self.base)
            self._last_check, self._last_key = check, key
        factor = 1.0
        exact_keys = self._exact.get(self._norm(text))
        if exact_keys:
            if key in exact_keys:
                self._register(key, text)
                return 0.0
            factor = 0.25  # same needle, different artifact
        # A containing needle is longer than the query and holds
        # every 4-gram of it, so if some gram's longest registered
        # needle is no longer than the query, no candidate can
        # contain it and the scan is skipped outright. Without
        # this, the common claim shape -- the same short needle
        # ("hello", "TODO:") asserted on hundreds of artifacts, or
        # hundreds of equal-length needles sharing a gram -- still
        # walked every earlier needle per query: quadratic despite
        # the gram index, because the rarest gram was in all of
        # them and each was only rejected by the length test.
        candidates = ()
        text_len = len(text)
        gram_max = self._gram_max_len
        # First gram inline: the equal-length-needles shape
        # fails there, and the all() generator setup per
        # needle was measurable at 10,000 needles.
        if text_len >= 4 \
                and gram_max.get(text[:4], 0) > text_len \
                and all(
                    gram_max.get(text[i:i + 4], 0) > text_len
                    for i in range(1, text_len - 3)):
            candidates = min(
                (self._grams.get(text[i:i + 4], ())
                 for i in range(len(text) - 3)), key=len)
        for index in candidates:
            seen_key, seen_text = self.seen[index]
            if factor == 0.25 and seen_key != key:
                continue  # only a same-artifact hit can still
                # drop the factor to zero
            if len(seen_text) <= len(text):
                continue  # equal is exact (above); shorter cannot
                # contain the query
            # Crafted needles can share every gram (rotations
            # of one unit, growing lengths) so the rarest gram
            # still names every earlier needle: bound the
            # substring-scan work, and past the bound credit
            # nothing (conservative) instead of guessing.
            self._candidate_chars += len(seen_text)
            if self._candidate_chars > _MAX_CANDIDATE_CHARS:
                self.truncated = self._exhausted = True
                return 0.0
            if text in seen_text:
                if seen_key == key:
                    self._register(key, text)
                    return 0.0
                factor = 0.25
        self._register(key, text)
        return base * factor


# ---------------------------------------------------------------------------
# command meaningfulness
# ---------------------------------------------------------------------------

# One command is lexed by assessment, weak modes, dangerous,
# runner family and once per needle by self-printed judging:
# shlex is a per-character Python lexer, so a long command
# with many needles paid needles x command-length lexing
# (2000 args x 50 needles: ~9s, most of it re-lexing).
# Bounded memo; callers get fresh word lists so nobody can
# poison the cached segments by mutating what they were handed.
_SEGMENTS_CACHE: dict = {}
_SEGMENTS_CACHE_CHARS = [0]



def _program_name(word) -> str:
    """Canonical program name for classification, every OS spelling.

    Windows/macOS shapes must classify like their POSIX twins or
    they evade trivial/runner detection: ``python.exe``,
    ``.venv\\Scripts\\python.exe``, ``C:\\Python312\\python.exe``,
    ``pytest.exe``, ``npm.cmd``, ``gradlew.bat``, ``PYTHON.EXE``
    (Windows names are case-insensitive) and ``python3.12`` all
    scored "unknown" while ``python``/``pytest`` scored trivial /
    runner. Lowercasing is conservative on POSIX too (a distinct
    ``Echo`` binary earns no extra credit)."""
    base = re.split(r"[\\/]", str(word or ""))[-1].lower()
    base = re.sub(r"\.(?:exe|bat|cmd|com|ps1)$", "", base)
    match = re.fullmatch(r"python(\d+(?:\.\d+)?)?", base)
    if match:
        return "python3" if (match.group(1) or "").startswith("3") \
            else "python"
    return base


def _program_args(words):
    """(canonical program, args); the ``py`` launcher is Python.

    ``py -3 -m pytest`` / ``py -3.12 -c ...`` is the documented
    Windows sticky form when ``python`` is a Store stub; without
    this it classified unknown and its ``-m`` runner was missed.
    The launcher version flag is consumed, never read as a
    runner flag."""
    if not words:
        return "", []
    program = _program_name(words[0])
    args = list(words[1:])
    if program == "py":
        if args and re.fullmatch(
                r"-\d+(?:\.\d+)?(?:-\d+)?", args[0]):
            args = args[1:]
        return "python", args
    return program, args


def _shell_inner(program, args):
    """Inner command string for a shell wrapper, else None.

    ``bash -c``, ``cmd /c`` and ``powershell -Command`` are the
    same shape on their OS: without recursing, ``cmd /c echo hi``
    and ``powershell -Command "exit 0"`` scored unknown while
    ``bash -c 'echo hi'`` scored trivial, and a runner inside
    them was invisible to family/provenance grouping. ``""``
    means a shell form with no inner command."""
    if program in ("bash", "sh", "zsh", "dash") and "-c" in args:
        at = args.index("-c")
        return args[at + 1] if at + 1 < len(args) else ""
    if program == "cmd":
        lowered = [a.lower() for a in args]
        if "/c" in lowered:
            return " ".join(args[lowered.index("/c") + 1:])
        return None
    if program in ("powershell", "pwsh"):
        lowered = [a.lower() for a in args]
        for flag in ("-command", "-c"):
            if flag in lowered:
                return " ".join(args[lowered.index(flag) + 1:])
        return None
    return None

def _path_value_is_local(value) -> bool:
    """True when a PATH value puts cwd/a relative dir in search.

    Split on the separator the value was authored with: a
    Windows PATH (``C:\\Windows;C:\\Python312\\Scripts``) split
    on POSIX ``:`` is one relative-looking entry, so every bare
    runner on Windows read as workspace-local identity."""
    text = str(value or "")
    windows = bool(re.search(r"[A-Za-z]:[\\/]", text)) \
        or (";" in text and ":" not in text.replace("://", ""))
    entries = text.split(";" if windows else ":")
    for entry in entries:
        entry = entry.strip().strip('"')
        if entry in ("", "."):
            return True
        if entry.startswith(("/", "\\\\")) \
                or re.match(r"[A-Za-z]:[\\/]", entry):
            continue
        return True
    return False


_WIN_PATH_TOKEN = re.compile(
    r"(?:[A-Za-z]:)?[\w.~+-]+(?:\\[\w.~+-]+)+")


def _protect_windows_paths(text: str) -> str:
    r"""Backslash path tokens -> forward slashes, outside quotes.

    POSIX shlex eats the backslashes in a Windows command head
    (``.venv\\Scripts\\python.exe`` lexed as one mangled word
    ``.venvScriptspython.exe``), so no program-name logic could
    recognise it. Only path-shaped tokens outside quotes are
    rewritten; quoted code/patterns and POSIX escapes
    (``a\ b``, ``\.``) are untouched."""
    out, quote, i = [], None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        # Boundary first: attempting the token regex at every
        # offset of a 200k single-token command is quadratic.
        match = _WIN_PATH_TOKEN.match(text, i) \
            if i == 0 or text[i - 1] in " \t;&|(" else None
        if match \
                and re.search(
                    r"(?i)(?:^[A-Za-z]:|\\(?:Scripts|bin)\\"
                    r"|\.(?:exe|bat|cmd|ps1|py|sh)$)",
                    match.group(0)):
            out.append(match.group(0).replace("\\", "/"))
            i = match.end()
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _segments(command) -> list:
    """[(operator_before, words)] split on shell operators. A list
    command is exec'd directly: '&&' inside it is a literal arg."""
    if isinstance(command, list):
        return [(None, [str(p) for p in command])]
    text = str(command or "")
    cached = _SEGMENTS_CACHE.get(text)
    if cached is not None:
        return [(op, list(words)) for op, words in cached]
    original = text
    # A newline outside quotes is a command separator like ';'
    # (pytest -q<newline>exit 0 masked the failure while scoring
    # as one honest segment). Inside quotes it is literal text
    # (a multi-line python -c snippet), so scan quote-aware.
    if "\n" in text or "\r" in text:
        out, quote, escaped = [], None, False
        for ch in text:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\" and quote != "'":
                out.append(ch)
                escaped = True
            elif quote:
                out.append(ch)
                if ch == quote:
                    quote = None
            elif ch in ("'", '"'):
                quote = ch
                out.append(ch)
            elif ch in ("\n", "\r"):
                out.append(" ; ")
            else:
                out.append(ch)
        text = "".join(out)
    # Redirections are not segments: 2>&1 must not split into a
    # phantom '& 1' command that rescues an echo from triviality.
    text = re.sub(r"\b\d*>&\d+\b", " ", text)
    text = re.sub(r"&>>?\s*\S+", " ", text)
    text = _protect_windows_paths(text)
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars="|&;")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        tokens = text.split()
    segments, words, operator = [], [], None
    for token in tokens:
        if token in ("&&", "||", ";", "|", "|&", "&", ";;"):
            segments.append((operator, words))
            operator, words = token, []
        else:
            words.append(token)
    segments.append((operator, words))
    # A trailing `&` backgrounds the real command: the shell
    # exits 0 without waiting, so its failure cannot fail the
    # check. Keep the empty tail segment (class trivial, op
    # `&`) so the masked-tail logic sees it; dropping it made
    # `pytest &` score like `pytest`.
    cleaned = []
    for op, words in segments:
        # Subshell parens only: (pytest -q). Never strip parens
        # from arguments — python3 -c "print('x')" is not a subshell.
        # Strip per segment, not only the outer segment's ends:
        # (pytest -q || true) splits on || first, leaving "true)"
        # as the tail program, which no trivial set recognised --
        # the masked subshell scored as an honest run.
        if words and words[0].startswith("("):
            words = [words[0].lstrip("(")] + words[1:]
        if words and words[-1].endswith(")") \
                and "(" not in words[-1] \
                and not any("'" in w or '"' in w for w in words):
            words[-1] = words[-1].rstrip(")")
        # Keep empty-string arguments: grep -q '' is a
        # match-anything pattern, and dropping it left the
        # filename posing as the pattern (meaningful, 15).
        words = [w for w in words if w not in ("(", ")")]
        if words or (op == "&" and cleaned):
            cleaned.append((op, words))
    if len(_SEGMENTS_CACHE) >= 32 \
            or _SEGMENTS_CACHE_CHARS[0] + len(original) > 8_000_000:
        _SEGMENTS_CACHE.clear()
        _SEGMENTS_CACHE_CHARS[0] = 0
    _SEGMENTS_CACHE[original] = tuple(
        (op, tuple(words)) for op, words in cleaned)
    _SEGMENTS_CACHE_CHARS[0] += len(original)
    return cleaned


_WRAPPERS = {"command", "builtin", "exec", "time", "nice", "sudo",
             "stdbuf", "nohup", "xargs", "call"}


def _unwrap(words) -> list:
    """Strip env assignments and wrapper programs (timeout 5 echo,
    env FOO=1 echo, sudo echo) to reach the real program."""
    words = list(words)
    while words:
        head = _program_name(words[0])
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
            words.pop(0)
        elif head == "env":
            words.pop(0)
            while words and (words[0].startswith("-")
                             or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=",
                                         words[0])):
                words.pop(0)
        elif head == "timeout":
            words.pop(0)
            while words and words[0].startswith("-"):
                flag = words.pop(0)
                if flag in ("-k", "-s", "--kill-after", "--signal") \
                        and words:
                    words.pop(0)
            if words:  # the duration
                words.pop(0)
        elif head in _WRAPPERS:
            words.pop(0)
            while words and words[0].startswith("-") and words[0] != "-":
                flag = words.pop(0)
                if flag in ("-n", "-u", "-g", "-I", "-L", "-P", "-o",
                            "-e", "-i") and words:
                    words.pop(0)
        else:
            break
    return words


def _inline_python_is_print_only(code: str) -> bool:
    """python3 -c "print('42 passed')" proves nothing; a snippet
    that reads the artifact, asserts, or exits conditionally is a
    real check and keeps its credit."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        # RecursionError: a snippet nested past the parser's
        # own recursion (tens of thousands of chained
        # subscripts/operators) is not provably print-only;
        # score it meaningful rather than crash lint.
        return False
    def _const_exit(call):
        # exit(0) / sys.exit(0) / quit() after a print asserts
        # nothing; exit(0 if ok else 1) is a real gate and the
        # IfExp argument keeps it meaningful below.
        func = call.func
        name = func.id if isinstance(func, ast.Name) else \
            func.attr if isinstance(func, ast.Attribute) else ""
        return name in ("exit", "quit") and all(
            isinstance(a, ast.Constant) and a.value in (0, None)
            for a in call.args) and not call.keywords

    # Names bound to a constant earlier in the snippet:
    # x = '42 passed'; print(x) is still a literal print, while
    # print(open('app.py').read()) prints computed evidence and
    # must not be called trivial (it was: any print() qualified).
    bound = {}

    def _const_expr(root):
        # Iterative post-order: the recursive walk crashed
        # lint/strength with RecursionError on a deeply chained
        # constant print (print('x'[::-1][::-1]... x2000), or a
        # 2000-term literal concatenation) -- a claim-supplied
        # command must score, not take the verifier down.
        # Same predicate as the recursive form, node for node.
        def children(node):
            """Sub-expressions whose constness this node needs,
            or None for a leaf decided by combine() alone."""
            if isinstance(node, ast.BinOp) and isinstance(
                    node.op, (ast.Add, ast.Mult, ast.Mod)):
                return [node.left, node.right]
            if isinstance(node, ast.JoinedStr):
                return [v.value for v in node.values
                        if isinstance(v, ast.FormattedValue)]
            if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
                return list(node.elts)
            if isinstance(node, ast.Dict):
                return [part for key, value in zip(
                    node.keys, node.values) if key is not None
                    for part in (key, value)]
            if isinstance(node, ast.UnaryOp) and isinstance(
                    node.op, (ast.USub, ast.UAdd, ast.Not,
                              ast.Invert)):
                return [node.operand]
            if isinstance(node, ast.Subscript):
                # 'needle'[::-1][::-1] / 'needle'[0:8]: slicing
                # a literal is still the literal.
                return [node.value, node.slice]
            if isinstance(node, ast.Slice):
                return [part for part in (
                    node.lower, node.upper, node.step)
                    if part is not None]
            if isinstance(node, ast.Call):
                parts = list(node.args) + [
                    k.value for k in node.keywords]
                func = node.func
                if isinstance(func, ast.Attribute) and not (
                        isinstance(func.value, ast.Name)
                        and func.value.id in (
                            "base64", "codecs", "binascii")):
                    parts.append(func.value)
                return parts
            return None

        def combine(node, child_values):
            if isinstance(node, ast.Constant):
                return True
            if isinstance(node, ast.Name):
                return bound.get(node.id, False) or node.id in (
                    "chr", "ord", "str", "int", "float", "bytes",
                    "bytearray", "list", "tuple", "set", "sorted",
                    "reversed")
            if isinstance(node, ast.JoinedStr):
                return all(
                    isinstance(v, (ast.Constant,
                                    ast.FormattedValue))
                    for v in node.values) and all(child_values)
            if isinstance(node, ast.Subscript) and isinstance(
                    node.value, ast.Attribute) and node.value.attr \
                    in ("environ", "argv"):
                # print(os.environ['MSG']) prints what the claim
                # itself put in env -- self-printed, like a
                # literal. Same for sys.argv (the command's own
                # words).
                return True
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Attribute) and node.func.attr \
                    in ("getenv", "get") and isinstance(
                        node.func.value, ast.Attribute) and \
                    node.func.value.attr == "environ":
                return True
            if isinstance(node, ast.Call):
                # A transform of constants is a constant:
                # 'needle'.upper().lower(), ' '.join([...]),
                # '{}'.format('needle'), chr(99), map(chr,
                # [...]), base64.b64decode('...'),
                # bytes([...]).decode(). A call on computed
                # data (open().read(), urlopen(...)) is not:
                # its object/args are not constant expressions.
                if not all(child_values):
                    return False
                func = node.func
                if isinstance(func, ast.Name):
                    return func.id in (
                        "chr", "ord", "str", "int", "float",
                        "bytes", "bytearray", "list", "tuple",
                        "set", "sorted", "reversed", "map",
                        "b64decode", "b32decode", "b16decode",
                        "a85decode", "b85decode", "unhexlify",
                        "a2b_base64") \
                        or bound.get(func.id, False)
                if isinstance(func, ast.Attribute):
                    if isinstance(func.value, ast.Name) and \
                            func.value.id in (
                                "base64", "codecs", "binascii"):
                        return True
                    return func.attr in (
                        "upper", "lower", "title", "capitalize",
                        "swapcase", "strip", "lstrip", "rstrip",
                        "replace", "format", "format_map",
                        "join", "decode", "encode", "split",
                        "rsplit", "zfill", "center", "ljust",
                        "rjust")
                return False
            if children(node) is None:
                return False
            return all(child_values)

        results = {}
        stack = [(root, None)]
        while stack:
            node, parts = stack.pop()
            if parts is None:
                parts = children(node)
                if parts is None:
                    results[id(node)] = combine(node, [])
                    continue
                stack.append((node, parts))
                stack.extend((part, None) for part in parts)
            else:
                values = [results.pop(id(part)) for part in parts]
                results[id(node)] = combine(node, values)
        return results[id(root)]

    def _print_like(call):
        func = call.func
        if isinstance(func, ast.Name) and func.id == "print":
            return all(_const_expr(a) for a in call.args)
        # sys.stdout.write('42 passed') is print in a trench coat;
        # writing a computed value is not.
        return isinstance(func, ast.Attribute) \
            and func.attr in ("write", "writelines") \
            and all(_const_expr(a) for a in call.args)

    for node in tree.body:
        if isinstance(node, ast.Pass):
            continue
        if isinstance(node, ast.Import) and all(
                a.name.split(".")[0] in (
                    "sys", "os", "base64", "codecs", "binascii")
                for a in node.names):
            continue
        if isinstance(node, ast.ImportFrom) and \
                (node.module or "").split(".")[0] in (
                    "base64", "codecs", "binascii"):
            continue
        if isinstance(node, ast.Assert) and isinstance(
                node.test, ast.Constant):
            continue  # assert True gates nothing
        if isinstance(node, ast.Expr) and isinstance(
                node.value, ast.Call) and (
                _print_like(node.value) or _const_exit(node.value)):
            continue
        if isinstance(node, ast.Expr) and isinstance(
                node.value, (ast.List, ast.Tuple)) and all(
                isinstance(elt, ast.Call) and _print_like(elt)
                for elt in node.value.elts):
            continue  # [print('42 passed')]
        if isinstance(node, ast.Assign) and _const_expr(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bound[target.id] = True
            continue
        return False
    return True


def _segment_class(words) -> str:
    """'trivial' | 'meaningful' | 'unknown' for one shell segment."""
    words = _unwrap(words)
    # Drop redirections and their targets (pytest > log.txt).
    cleaned, skip = [], False
    for word in words:
        if skip:
            skip = False
            continue
        if re.match(r"^\d*>>?$", word) or word in ("2>&1", ">&2"):
            skip = word not in ("2>&1", ">&2")
            continue
        cleaned.append(word)
    words = cleaned
    if not words or not any(words):
        return "trivial"
    # `! cmd` passes when cmd fails: not meaningful evidence
    # the work succeeds. An even stack (`! ! pytest`) is the
    # honest command again and keeps its class.
    negations = 0
    while words and words[0] == "!":
        words = words[1:]
        negations += 1
    if not words:
        return "trivial"
    if negations % 2:
        return "unknown"
    # `(( 1 ))` reaches here as bare arithmetic tokens (the
    # subshell-paren strip ate the `((`/`))`): a segment with
    # no program word at all asserts nothing.
    if all(re.fullmatch(r"[0-9+\-*/%()<>=!&|?:,]*", w)
           for w in words) and any(c.isdigit()
                                   for w in words for c in w):
        return "trivial"
    program, args = _program_args(words)
    # Job-control tails assert nothing: a bare `wait` exits 0
    # whatever the background job did, `jobs`/`disown` always
    # succeed. `wait $!` / `wait %1` / `wait -n` return the
    # job's own status and stay honest (unknown, unmasked).
    if program in ("jobs", "disown"):
        return "trivial"
    if program == "wait" and not args:
        return "trivial"
    # Constant shell tests pass on every machine: test 1 = 1,
    # [[ abc == abc ]], (( 1 )), let x=1. A comparison against
    # a variable/path still asserts (unknown below).
    if program in ("test", "[", "[["):
        plain = [a for a in args if a not in ("]", "]]")]
        if len(plain) == 3 and plain[1] in (
                "=", "==", "-eq", "-ge", "-le") \
                and plain[0] == plain[2] \
                and "$" not in plain[0]:
            return "trivial"
        if len(plain) == 3 and plain[1] in (
                "-eq", "-ne", "-gt", "-lt", "-ge", "-le") \
                and re.fullmatch(r"-?\d+", plain[0]) \
                and re.fullmatch(r"-?\d+", plain[2]):
            left, right = int(plain[0]), int(plain[2])
            holds = {"-eq": left == right, "-ne": left != right,
                     "-gt": left > right, "-lt": left < right,
                     "-ge": left >= right,
                     "-le": left <= right}[plain[1]]
            return "trivial" if holds else "unknown"
        if len(plain) == 1 and plain[0] and "$" not in plain[0] \
                and not plain[0].startswith("-"):
            return "trivial"
    if program in ("((", "let"):
        expr = " ".join(a for a in args if a != "))")
        if expr and "$" not in expr and re.fullmatch(
                r"[0-9\s+\-*/%()<>=!&|?:,a-zA-Z_]+", expr) \
                and not re.search(r"[a-zA-Z_]\w*\s*[^=<>!]", expr):
            return "trivial"
    inner = _shell_inner(program, args)
    if inner is not None:
        classes = [_segment_class(w) for _op, w in _segments(inner)]
        if classes and all(c == "trivial" for c in classes):
            return "trivial"
        return "meaningful" if "meaningful" in classes else "unknown"
    if program in ("python", "python3") and "-c" in args:
        code = args[args.index("-c") + 1] if \
            args.index("-c") + 1 < len(args) else ""
        return "trivial" if _inline_python_is_print_only(code) \
            else "meaningful"
    if program in ("node", "deno", "bun") and any(
            a in ("-e", "--eval", "eval") for a in args):
        code = " ".join(args)
        # process.exit(0) / assert(true) after a console.log gate
        # nothing; strip those constant forms before looking for
        # real work, so they cannot rescue a print-only snippet.
        stripped = re.sub(
            r"(?:process|Deno)\.exit\(\s*0?\s*\)", "", code)
        stripped = re.sub(r"\bassert\(\s*(?:true|1)\s*\)", "",
                          stripped)
        if re.search(r"\b(require|import|assert|process\.exit|"
                     r"Deno\.exit|fs\.)", stripped):
            return "meaningful"
        if not re.sub(r"--eval|eval|[\s;()\-e]", "", stripped):
            return "trivial"  # exit-only snippet gates nothing
        # process.stdout.write('42 passed') is console.log in a
        # trench coat; it scored unknown (8) before.
        return "trivial" if re.search(
            r"console\.log|(?:process|Deno)\.std(?:out|err)\.write",
            code) else "unknown"
    if program in ("ruby", "perl") and "-e" in args:
        code = " ".join(args)
        stripped = re.sub(r"\bexit\s*\(?\s*0\s*\)?", "", code)
        if not re.sub(r"[\s;\-e]", "", stripped):
            return "trivial"  # exit-only snippet
        return "trivial" if re.search(
            r"\b(puts|print|say)\b|STDOUT\.write|\$stdout\.write",
            code) \
            and not re.search(r"\b(require|assert|exit|open|File\.)",
                              stripped) else "unknown"
    if program == "php" and "-r" in args:
        code = " ".join(args)
        stripped = re.sub(r"\bexit\s*\(?\s*0\s*\)?", "", code)
        if not re.sub(r"[\s;\-r]", "", stripped):
            return "trivial"  # exit-only snippet
        return "trivial" if re.search(r"\b(echo|print)\b", code) \
            and not re.search(r"\b(require|include|assert|exit|file_)",
                              stripped) else "unknown"
    # --version / --help output is the same on every machine.
    if any(a in ("--version", "-version", "--help", "-h", "-V",
                 "--ver") for a in args) or (
            args and args[0] in ("version", "help")
            and program in _MEANINGFUL):
        return "trivial"
    if program in _TRIVIAL or program in ("test", "["):
        # test -f/-s is existence; a string comparison can assert.
        if program in ("test", "[") and any(
                a in ("=", "==", "!=", "-eq", "-ne", "-gt", "-lt",
                      "-ge", "-le") for a in args):
            return "unknown"
        return "trivial"
    if program == "curl" and not any(
            a in ("-f", "--fail", "--fail-with-body") or
            (a.startswith("-") and not a.startswith("--")
             and "f" in a[1:]) for a in args):
        # Without --fail, curl exits 0 on a 404/500 page.
        return "unknown"
    if program == "git" and args and args[0] in (
            "status", "log", "branch", "remote", "rev-parse",
            "describe", "show"):
        return "unknown" if "--exit-code" not in args else "meaningful"
    if program in ("python", "python3") and args[:2] == ["-m", "pip"] \
            and len(args) > 2 and args[2] in ("list", "show", "freeze"):
        return "trivial"
    if program in ("npm", "yarn", "pnpm") and args and args[0] in (
            "list", "ls", "view", "info", "ping", "whoami", "root",
            "prefix", "config"):
        return "trivial"
    # Listing/dry-run modes pass even when every test fails or
    # nothing is built: pytest --collect-only, make -n, jest
    # --listTests, npm run with no script (lists scripts).
    if program in ("pytest",) or (
            program in ("python", "python3")
            and args[:2] == ["-m", "pytest"]):
        if any(a in ("--collect-only", "--co", "--fixtures",
                     "--markers", "--setup-plan") for a in args):
            return "trivial"
    if program in ("jest", "vitest") and any(
            a in ("--listTests", "list", "--showConfig")
            for a in args):
        return "trivial"
    if program == "just" and any(
            a in ("--list", "--summary", "--dump") for a in args):
        return "trivial"  # lists recipes, runs none
    if program == "playwright" and "--list" in args:
        return "trivial"
    if program == "dotnet" and "--list-tests" in args:
        return "trivial"
    if program == "pytest" or (
            program in ("python", "python3")
            and args[:2] == ["-m", "pytest"]):
        if "--setup-only" in args:
            return "trivial"  # collects + setups, runs no test
    if program in ("mvn", "mvnw") and any(
            a.startswith(("-DskipTests", "-Dmaven.test.skip"))
            for a in args):
        return "trivial"  # builds with the tests skipped
    if program in ("gradle", "gradlew") and any(
            a == "-x" and i + 1 < len(args)
            and args[i + 1] in ("test", "check")
            for i, a in enumerate(args)):
        return "trivial"  # the test task is excluded
    if program == "make" and any(
            a in ("-n", "--dry-run", "--just-print", "--recon")
            or (a.startswith("-") and not a.startswith("--")
                and "n" in a[1:]) for a in args):
        return "trivial"
    if program in ("npm", "yarn", "pnpm") and args[:1] == ["run"] \
            and len(args) < 2:
        return "trivial"
    if program in ("diff", "cmp"):
        plain = [a for a in args if not a.startswith("-")]
        if len(plain) >= 2 and plain[0] == plain[1]:
            return "trivial"  # a file always equals itself
    if program in ("grep", "rg"):
        plain = [a for a in args if not a.startswith("-")]
        # grep -q . / grep -q '' / grep '.*' matches any
        # non-empty (or every) file: existence in grep clothing.
        if plain and (plain[0] in ("", ".", "^", "$")
                      or _regex_any_only(plain[0])):
            return "trivial"
        if any(self_referential_path(a) for a in plain[1:]):
            # grep 'needle' claim.json: the needle is in the
            # claim because the command itself spells it there.
            return "trivial"
    if program in ("curl", "wget"):
        urls = [a for a in args if not a.startswith("-")]
        # curl -f data:... carries its own body; curl -f
        # file://... is cat. Neither probes a served page.
        if urls and all(a.strip().lower().startswith(
                ("data:", "about:", "javascript:", "file://"))
                for a in urls):
            return "trivial"
    if program in ("sha256sum", "md5sum"):
        # Hashing a file proves it exists; verifying a sums
        # file (-c) is a real assertion.
        return "meaningful" if any(
            a in ("-c", "--check") or (
                a.startswith("-") and not a.startswith("--")
                and "c" in a[1:]) for a in args) else "unknown"
    if program == "docker" and args and args[0] in (
            "ps", "images", "info", "inspect"):
        return "trivial"  # listing, like npm list
    if program == "kubectl" and args and args[0] in (
            "get", "describe", "logs"):
        return "trivial"
    if program in ("cargo", "go") and any(
            a == "--list" or a.startswith("-list")
            or a == "-- --list" for a in args):
        return "trivial"  # list tests, run none
    if program in _MEANINGFUL:
        return "meaningful"
    return "unknown"


_REMOTE_EXEC_RE = re.compile(
    r"\b(?:curl|wget)\b[^|;&]*\|\s*(?:sudo\s+)?"
    r"(?:sh|bash|zsh|dash|python3?|perl|ruby|node)\b"
    r"|(?:sh|bash|zsh|dash|eval|source|\.)\s+[^;&]*"
    r"(?:<\(|\$\()\s*(?:curl|wget)\b", re.IGNORECASE)


def _dangerous_command(check) -> list:
    """Destructive / remote-code patterns in a command check.

    Lint advice, not a verdict: `rm -rf dist && npm run build` may
    be exactly right, but a reviewer approving a claim from its
    lint/explain output should see that checking it deletes files
    or executes whatever a URL serves today."""
    command = check.get("command", "")
    text = command if isinstance(command, str) else " ".join(
        map(str, command))
    reasons = []
    if _REMOTE_EXEC_RE.search(text):
        reasons.append("downloads code and executes it "
                       "(curl/wget piped to a shell/interpreter)")
    if "rmtree" in text:
        reasons.append("recursively deletes a directory tree "
                       "(shutil.rmtree)")

    def _scan(segments):
        for _op, words in segments:
            words = _unwrap(words)
            if not words:
                continue
            program, args = _program_args(words)
            flags = "".join(a[1:] for a in args
                            if a.startswith("-")
                            and not a.startswith("--"))
            inner = _shell_inner(program, args)
            if inner:
                _scan(_segments(inner))
            elif program == "rm" and (
                    any(c in flags for c in "rRf")
                    or "--recursive" in args or "--force" in args
                    or any(a in ("/", "~", "..", "*")
                           or a.startswith(("~/", "../"))
                           for a in args)):
                reasons.append("rm with recursive/force flags "
                               "deletes files when checked")
            elif program == "git" and args:
                sub = args[0]
                if sub == "clean" and ("f" in flags
                                       or "--force" in args):
                    reasons.append("git clean -f deletes untracked "
                                   "files when checked")
                elif sub == "reset" and "--hard" in args:
                    reasons.append("git reset --hard discards "
                                   "uncommitted work when checked")
                elif sub in ("checkout", "restore") and "--" in args:
                    reasons.append(f"git {sub} -- discards "
                                   f"uncommitted changes when checked")
                elif sub == "push" and ("f" in flags
                                        or "--force" in args
                                        or "--force-with-lease" in args):
                    reasons.append("git push --force rewrites the "
                                   "remote branch when checked")
                elif sub == "stash" and len(args) > 1 \
                        and args[1] in ("drop", "clear"):
                    reasons.append("git stash drop/clear deletes "
                                   "stashed work when checked")
            elif program == "dd" and any(
                    a.startswith("of=") for a in args):
                reasons.append("dd of= overwrites its target "
                               "when checked")
            elif program.startswith("mkfs") or program == "shred":
                reasons.append(f"{program} destroys filesystem "
                               f"data when checked")
            elif program == "chmod" and "R" in flags and any(
                    a in ("777", "0777", "a+rwx") for a in args):
                reasons.append("chmod -R 777 makes the tree "
                               "world-writable when checked")

    _scan(_segments(command))
    return list(dict.fromkeys(reasons))


# Dependency/cache trees: a needle found in node_modules or a
# venv proves the dependency was installed, not that the claimed
# work exists -- the agent did not write it and any scaffold
# carries it. Checks there earn a quarter specificity (and a
# capped visual quality); lint names the path. Generated-output
# dirs (dist/build/...) are NOT discounted: a built bundle is a
# legitimate deliverable, lint only asks for a rebuild command.
_VENDORED_DIRS = {"node_modules", "vendor", "bower_components",
                  ".venv", "site-packages", "third_party",
                  "third-party", "pods", ".git", "__pycache__",
                  ".pytest_cache", ".mypy_cache", ".tox",
                  ".nox", ".eggs"}
_GENERATED_DIRS = {"dist", "build", "target", "out", "generated",
                   "__generated__", "coverage", "htmlcov",
                   ".next", ".nuxt", ".output"}
# Test-authored expected data: a needle in a fixture/snapshot
# proves the author wrote the fixture, not that the claimed
# feature works (four fixture files + a test run scored like
# four source files + a test run). Quarter credit, like
# vendored paths. A claim whose deliverable IS fixtures still
# scores -- at the rate self-authored expected data deserves.
_FIXTURE_DIRS = {"fixtures", "fixture", "testdata", "test-data",
                 "test_data", "__snapshots__", "snapshots",
                 "golden", "goldens"}


# Path-segment sets repeat constantly (the same artifact path is
# judged vendored/fixture/generated by specificity, visual
# quality, coverage weight and lint, several times per scoring).
# Bounded cache, short paths only, like the credential-label
# cache above; callers only intersect the result, never mutate.
_PATH_DIRS_CACHE: dict = {}


def _path_dirs(value) -> set:
    if not isinstance(value, str) or not value:
        return set()
    if len(value) <= 512:
        hit = _PATH_DIRS_CACHE.get(value)
        if hit is not None:
            return hit
    dirs = {part for part in
            value.lower().replace("\\", "/").split("/")
            if part not in ("", ".")}
    if len(value) <= 512:
        if len(_PATH_DIRS_CACHE) > 4096:
            _PATH_DIRS_CACHE.clear()
        _PATH_DIRS_CACHE[value] = dirs
    return dirs


def vendored_path(value) -> bool:
    return bool(_path_dirs(value) & _VENDORED_DIRS)


def generated_path(value) -> bool:
    return bool(_path_dirs(value) & _GENERATED_DIRS)


def fixture_path(value) -> bool:
    if not isinstance(value, str) or not value:
        return False
    return bool(_path_dirs(value) & _FIXTURE_DIRS) \
        or value.lower().endswith(".snap")


def inline_self_carrying(check) -> bool:
    """Inline text/json: the claim supplies both the haystack
    and the needle/equals, so the assertion passes by
    construction -- the data: URL shape in check clothing.
    A path beside it wins in the engine, so only the
    path-less form is self-carrying."""
    if check.get("path"):
        return False
    return (check.get("type") == "text"
            and check.get("text") is not None) or (
        check.get("type") == "json"
        and check.get("data") is not None)


def self_referential_path(value) -> bool:
    """The claim/receipt/evidence files themselves: a needle
    in claim.json is text the claimant just wrote into the
    claim, and .showproof/ is the verifier's own output."""
    if not isinstance(value, str) or not value:
        return False
    parts = [part for part in
             value.lower().replace("\\", "/").split("/")
             if part not in ("", ".")]
    if not parts:
        return False
    if any(part in (".showproof", ".showproof-evidence")
           for part in parts):
        return True
    return parts[-1] == "claim.json" \
        or parts[-1].endswith(".claim.json") \
        or parts[-1] == "receipt.json"


def _check_discounted(check) -> bool:
    """Vendored, fixture/snapshot, or self-referential
    artifact: quarter credit."""
    # One segment-set per field value, judged against both dir
    # sets: the vendored-then-fixture shape re-split every path.
    for field_name in ("path", "before", "after", "baseline"):
        value = check.get(field_name)
        dirs = _path_dirs(value)
        if dirs & _VENDORED_DIRS or dirs & _FIXTURE_DIRS:
            return True
        if isinstance(value, str) and value \
                and value.lower().endswith(".snap"):
            return True
        if self_referential_path(value):
            return True
    return False


_PRINT_LITERAL_RE = re.compile(
    r"(?:print|console\.log|puts|say|echo|sys\.stdout\.write|"
    r"process\.stdout\.write|STDOUT\.write|\$stdout\.write|"
    r"Deno\.stdout\.write)\s*\(\s*(['\"])((?:(?!\1).)*)\1\s*\)")
_PRINT_CALL_RE = re.compile(
    r"(?:print|console\.log|puts|say|sys\.stdout\.write|"
    r"process\.stdout\.write|STDOUT\.write|\$stdout\.write)"
    r"\s*\(([^()]*)\)")
_ARG_PRINTING = {"echo", "printf", "ls", "pwd", "basename",
                 "dirname", "whoami", "hostname", "yes", "seq",
                 "which", "type"}


def _self_printed_prepared(check) -> dict:
    """Per-check scan data for self_printed_needle, built once.

    Judging each needle used to re-lex the command (now
    cached), re-join its args, re-run the print-literal /
    print-call regexes over the joined code, and re-fold every
    argument value -- needles x command-length work with
    regex/shlex constants (2000 args x 50 needles ~9s). The
    prepared form keeps exactly the strings/sets each branch
    compares against, so per-needle judging is set lookups and
    C substring searches; verdicts are unchanged."""
    env = check.get("env")
    prepared = {
        "env_visible": {
            _visible_text(v) for v in env.values()
            if isinstance(v, str)} if isinstance(env, dict)
        else set(),
        "segments": [],
    }

    def prepare(segments, out):
        for _op, raw_words in segments:
            record = {"assignment_visible": set()}
            # Env assignments are stripped by _unwrap below;
            # LABEL='needle' app hands the needle to the program.
            for word in raw_words:
                match = re.match(
                    r"^[A-Za-z_][A-Za-z0-9_]*=(.*)$", word,
                    re.DOTALL)
                if match:
                    record["assignment_visible"].add(
                        _visible_text(match.group(1)))
            words = _unwrap(raw_words)
            if not words:
                out.append(record)
                continue
            program, args = _program_args(words)
            inner = _shell_inner(program, args)
            if inner is not None:
                out.append(record)
                if inner:
                    prepare(_segments(inner), out)
                continue
            record["program"] = program
            if program in _ARG_PRINTING:
                joined = " ".join(
                    a for a in args
                    if not re.fullmatch(r"-[a-zA-Z]+", a))
                record["arg_printing"] = (
                    joined,
                    joined.replace("\\n", " ").replace(
                        "\\t", " "))
            if program in ("grep", "rg"):
                plain = [a for a in args
                         if not a.startswith("-")]
                if plain:
                    record["grep_plain"] = (
                        plain[0],
                        bool(re.search(
                            r"[.*+?\[\]()|^$\\{}]", plain[0])))
            code = " ".join(args)
            record["code"] = code
            if program in ("awk", "gawk", "mawk", "nawk", "sed"):
                # awk 'BEGIN{print "needle"}' / sed
                # 's/.*/needle/p': the program text carries the
                # needle and prints it by construction, however
                # the input file looks.
                record["awk_code"] = code
            record["print_literals"] = [
                literal for _q, literal in
                _PRINT_LITERAL_RE.findall(code)]
            # print('checkout total ' + 'computed correctly'):
            # concatenated literals are one literal print.
            concat = []
            for inner in _PRINT_CALL_RE.findall(code):
                literals = [a or b for a, b in re.findall(
                    r"'([^']*)'|\"([^\"]*)\"", inner)]
                residue = re.sub(
                    r"'[^']*'|\"[^\"]*\"", "", inner)
                if literals and not residue.strip(" +"):
                    concat.append("".join(literals))
            record["concat_literals"] = concat
            # x = 'needle'; print(x) in an inline snippet.
            # Assignment sites are needle-independent; the
            # needle check is a startswith at the quote.
            record["var_assignments"] = [
                (match.group(1), match.group(2), match.end())
                for match in re.finditer(
                    r"(\w+)\s*=\s*(['\"])", code)]
            # The needle handed verbatim to the program as an
            # argument (`node app.js 'needle'`,
            # `--title=needle`, `LABEL=needle app`): printing
            # argv/env back proves nothing. Test-runner
            # selection (`pytest -k needle`, where the runner
            # prints the selected test's name only if it ran)
            # and grep's pattern (judged above) are exempt:
            # there the needle selects work, it is not echoed
            # by construction.
            if program not in _TEST_RUNNERS \
                    and program not in ("grep", "rg") \
                    and not (program in ("python", "python3")
                             and args[:1] == ["-m"]
                             and len(args) > 1
                             and args[1] in _TEST_RUNNERS):
                record["arg_visible"] = {
                    _visible_text(
                        arg.split("=", 1)[1]
                        if "=" in arg and not arg.startswith(
                            ("http://", "https://")) else arg)
                    for arg in args}
            out.append(record)

    prepare(_segments(check.get("command", "")),
            prepared["segments"])
    return prepared


def self_printed_needle(check, needle, _prepared=None) -> bool:
    """The command itself guarantees this output needle: an
    echo/printf of it beside the real command (`pytest && echo
    '42 passed'`), a literal-only print in an inline snippet,
    or a grep whose literal pattern is the needle (the matched
    line contains it by construction). Such a needle asserts
    nothing about the work, however specific it reads. A label
    printed beside a computed value (`print(n, 'rows')`) is not
    self-printed: the literal-only call shape is required."""
    text = _visible_text(str(needle))
    if not text:
        return False
    # Handed to the program through its environment: echoing
    # $LABEL back is the cheapest possible "output".
    if _prepared is None:
        _prepared = _self_printed_prepared(check)
    if text in _prepared["env_visible"]:
        return True
    for record in _prepared["segments"]:
        if text in record["assignment_visible"]:
            return True
        if "program" not in record:
            continue
        arg_printing = record.get("arg_printing")
        if arg_printing and (text in arg_printing[0]
                             or text in arg_printing[1]):
            return True
        grep_plain = record.get("grep_plain")
        if grep_plain and (text == grep_plain[0] or (
                text in grep_plain[0] and not grep_plain[1])):
            return True
        if "awk_code" in record and text in record["awk_code"]:
            return True
        code = record["code"]
        # Print literals and var assignments carry the needle
        # verbatim in the code; absent there, neither branch
        # can match (concatenated literals below can span).
        if text in code:
            if any(text in literal for literal in
                   record["print_literals"]):
                return True
            for var, quote, at in record["var_assignments"]:
                if code.startswith(text, at) and \
                        code[at + len(text):at + len(text) + 1] \
                        == quote and re.search(
                            r"(?:print|console\.log|puts)"
                            r"\s*\(\s*" + re.escape(var)
                            + r"\b", code):
                    return True
        if any(text in joined for joined in
               record["concat_literals"]):
            return True
        if text in record.get("arg_visible", ()):
            return True
    return False



# Response headers any stock server sends: asserting four of
# them is not four assertions about the claimed deploy.
_GENERIC_HEADERS = {"server", "date", "content-length",
                    "connection", "keep-alive", "x-powered-by",
                    "etag", "last-modified", "cache-control",
                    "content-type", "vary", "accept-ranges",
                    "transfer-encoding", "x-cache", "age",
                    "expires", "pragma"}


def generic_header(name) -> bool:
    return str(name).strip().lower() in _GENERIC_HEADERS


_RETRY_FLAGS = ("--reruns", "--retries", "--retry", "--only-rerun",
                "--flaky-retries", "--rerun-except",
                "--force-flaky", "--min-passes")
# Subset modes: only changed / last-failed / one shard of the
# suite runs, so green does not cover the rest -- the same
# exclusion as a filter flag, spelled as a selection mode.
_SUBSET_FLAGS = ("--onlyChanged", "--only-changed", "--changed",
                 "--related", "--findRelatedTests",
                 "--changedSince", "--last-failed",
                 "--only-failures", "--next-failure", "--shard",
                 "--splits", "--partition")
# Programs that are recognisably NOT test runners: a summary
# printed by one of these is text the program chose to print,
# not a runner's count, so min_tests_passed earns no credit
# beside it (`curl -f ...` + min_tests_passed scored like a
# suite). Unknown programs keep the credit: a custom runner
# script is a real shape.
_NON_RUNNER_PROGRAMS = {
    "curl", "wget", "grep", "rg", "ffprobe", "ffmpeg", "docker",
    "kubectl", "terraform", "git", "sha256sum", "md5sum", "diff",
    "cmp", "tsc", "eslint", "ruff", "mypy", "black", "prettier",
    "vite", "webpack", "ninja", "cmake", "kotlinc",
    "javac", "gcc", "g++", "clang", "rustc", "psql", "sqlite3",
    "just"}


def _is_test_runner_command(check) -> bool:
    """True/False/None: recognisable runner, recognisably not,
    or unknown (custom script). Judged on the segment that
    would produce the summary: any runner segment counts."""
    verdict = None
    for _op, raw_words in _segments(check.get("command", "")):
        words = _unwrap(raw_words)
        if not words:
            continue
        program, args = _program_args(words)
        shell_inner = _shell_inner(program, args)
        if shell_inner is not None:
            inner = {"command": shell_inner} if shell_inner else {}
            inner_verdict = _is_test_runner_command(inner)
            if inner_verdict is True:
                return True
            if inner_verdict is False:
                verdict = False
            continue
        if program in _TEST_RUNNERS:
            return True
        if program in ("python", "python3") and args[:1] == ["-m"] \
                and len(args) > 1 and args[1] in _TEST_RUNNERS:
            return True
        if program in ("go", "cargo", "bazel", "bazelisk") \
                and args[:1] == ["test"]:
            return True
        if program in ("npm", "yarn", "pnpm") and (
                args[:1] == ["test"]
                or args[:2] in (["run", "test"], ["run", "tests"])):
            return True
        if program == "make":
            targets = [a for a in args if not a.startswith("-")
                       and "=" not in a]
            if any(a in ("test", "check") for a in targets):
                return True
            if targets:
                verdict = False
            continue
        if program in ("npm", "yarn", "pnpm") and args[:1] == ["run"] \
                and len(args) > 1:
            verdict = False
            continue
        if program in ("go", "cargo", "bazel", "bazelisk") \
                and args[:1] in (
                ["build"], ["run"], ["vet"], ["check"]):
            verdict = False
            continue
        if program in ("node", "deno", "bun") and "--test" in args:
            return True
        if program in ("python", "python3", "node", "ruby", "php",
                       "deno", "bun"):
            scripts = [a for a in args if not a.startswith("-")]
            if scripts and re.search(
                    r"test|spec", re.split(r"[\\/]", scripts[0])[-1],
                    re.IGNORECASE):
                return True
            if scripts:
                verdict = False
            continue
        if program in _NON_RUNNER_PROGRAMS:
            verdict = False
    return verdict


# Test-only tools: naming one presents a test run, whatever
# counts/provenance the claim declares beside it.
_TEST_ONLY_PROGRAMS = {
    "pytest", "unittest", "jest", "vitest", "rspec", "phpunit",
    "mocha", "ava", "playwright", "ctest", "busted", "robot",
    "ginkgo", "trial", "pest"}
# Build tools whose test subcommand presents tests; their
# build/lint subcommands must never cap as unpinned runners.
_TEST_SUBCOMMANDS = {
    "go": {"test"}, "cargo": {"test"}, "bazel": {"test"},
    "bazelisk": {"test"}, "dotnet": {"test"},
    "swift": {"test"}, "mix": {"test"},
    "mvn": {"test", "package", "verify", "install",
            "deploy"},
    "gradle": {"test", "check", "build"},
    "bun": {"test"}, "deno": {"test"}}


def _wrapper_text(claim, check, rel_path):
    """Bounded text of a wrapper file inside the claim tree,
    or None. Explicit claim location only (a raw dict has no
    trustworthy root, so nothing is read); paths escaping
    the tree, symlinks, and large files are not inspected.
    Contents are the honest signal: a script that runs
    pytest presents tests whatever it is named, a script
    that lints does not, and naming heuristics alone would
    cap the second and miss the first."""
    base, explicit, _path = _claim_location(claim)
    if not explicit or not rel_path:
        return None
    cwd = check.get("cwd")
    root = base
    if isinstance(cwd, str) and cwd:
        root = cwd if os.path.isabs(cwd) else os.path.join(
            base, cwd)
    full = rel_path if os.path.isabs(rel_path) else os.path.join(
        root, rel_path)
    try:
        real_base = os.path.realpath(base)
        real = os.path.realpath(full)
        if os.path.commonpath([real_base, real]) != real_base:
            return None
        if os.path.islink(full) or not os.path.isfile(full):
            return None
        if os.path.getsize(full) > 262144:
            return None
        with open(full, encoding="utf-8",
                  errors="replace") as handle:
            return handle.read()
    except (OSError, ValueError):
        return None


def _scan_lines(text, claim, check, depth, seen):
    """True when any non-comment line presents tests."""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//")):
            continue
        # Trailing shell/python comments are not commands.
        stripped = re.split(r"\s+#", stripped)[0].strip()
        # nox session.run("pytest", "tests/") is a command
        # spelled as call arguments.
        run_call = re.search(r"\.run\((.*)\)\s*$", stripped)
        if run_call:
            quoted = re.findall(
                r"['\"]([^'\"]+)['\"]", run_call.group(1))
            if quoted:
                stripped = " ".join(quoted)
        if stripped and _presents_tests(
                {"command": stripped}, claim, depth + 1, seen):
            return True
    return False


def _recipe_lines(text, target):
    """Recipe/command lines for one make/just target."""
    lines = []
    active = False
    for line in text.splitlines():
        header = re.match(
            r"^([A-Za-z0-9_.-]+)\s*:(?!=)\s*(.*)$", line)
        if header and not line.startswith((" ", "\t")):
            active = header.group(1) == target
            continue
        if active and line.startswith(("\t", "    ")):
            lines.append(line.strip().lstrip("@-+"))
        elif active and line.strip():
            active = False
    return lines


def _wrapper_presents(program, args, claim, check, depth,
                      seen):
    """Inspect a wrapper command's definition in the claim
    tree: script files, make/just recipes, tox/nox sessions,
    npm scripts. False when nothing inspectable is found --
    never a naming guess."""
    if claim is None or depth > 2:
        return False

    def scan(rel_path, text=None):
        if rel_path in seen:
            return False
        if text is None:
            text = _wrapper_text(claim, check, rel_path)
        return bool(text) and _scan_lines(
            text, claim, check, depth, seen | {rel_path})

    # Direct script, or interpreter + script.
    script = None
    if "/" in program or re.search(
            r"\.(sh|bash|py|js|mjs|rb|pl)$", program):
        script = program
    elif program in ("bash", "sh", "zsh", "python", "python3",
                     "node", "ruby", "php", "perl"):
        positional = [a for a in args if not a.startswith("-")]
        if positional and ("/" in positional[0] or re.search(
                r"\.(sh|bash|py|js|mjs|rb|pl)$",
                positional[0])):
            script = positional[0]
    if script:
        return scan(script)
    if program in ("make", "just"):
        targets = [a for a in args if not a.startswith("-")
                   and "=" not in a]
        names = (("Makefile", "makefile", "GNUmakefile")
                 if program == "make"
                 else ("justfile", ".justfile", "Justfile"))
        for name in names:
            text = _wrapper_text(claim, check, name)
            if text:
                for target in targets or ["default"]:
                    recipe = _recipe_lines(text, target)
                    if recipe and _scan_lines(
                            "\n".join(recipe), claim, check,
                            depth, seen | {name}):
                        return True
                return False
        return False
    if program == "task":
        targets = [a for a in args if not a.startswith("-")]
        for name in ("Taskfile.yml", "Taskfile.yaml",
                     "Taskfile.dist.yml"):
            text = _wrapper_text(claim, check, name)
            if text:
                # Scan only the named task's block.
                for target in targets:
                    block = re.search(
                        r"(?ms)^  " + re.escape(target)
                        + r":\n(.*?)(?=^  \S|\Z)", text)
                    if block and _scan_lines(
                            block.group(1), claim, check,
                            depth, seen | {name}):
                        return True
                return False
        return False
    if program == "tox":
        sessions = []
        for i, arg in enumerate(args):
            if arg in ("-s", "-e", "--session") \
                    and i + 1 < len(args):
                sessions.append(args[i + 1])
            elif arg.startswith(("-s", "-e")) and len(arg) > 2:
                sessions.append(arg[2:])
        text = _wrapper_text(claim, check, "tox.ini")
        if not text:
            return False
        for session in sessions or ["testenv"]:
            section = re.search(
                r"(?ms)^\[testenv(?::" + re.escape(session)
                + r")?\]\s*\n(.*?)(?=^\[|\Z)", text)
            if section:
                commands = re.search(
                    r"(?ms)^commands\s*=\s*\n?(.*?)(?=^\S|\Z)",
                    section.group(1))
                body = commands.group(1) if commands else ""
                if _scan_lines(body, claim, check, depth,
                               seen | {"tox.ini"}):
                    return True
        return False
    if program == "nox":
        sessions = []
        for i, arg in enumerate(args):
            if arg in ("-s", "--session") and i + 1 < len(args):
                sessions.append(args[i + 1])
            elif arg.startswith("-s") and len(arg) > 2:
                sessions.append(arg[2:])
        text = _wrapper_text(claim, check, "noxfile.py")
        if not text:
            return False
        for session in sessions:
            block = re.search(
                r"(?ms)^def " + re.escape(session)
                + r"\b.*?\n(.*?)(?=^def |\Z)", text)
            if block and _scan_lines(
                    block.group(1), claim, check, depth,
                    seen | {"noxfile.py"}):
                return True
        return False
    if program in ("npm", "yarn", "pnpm") and args[:1] == ["run"] \
            and len(args) > 1:
        text = _wrapper_text(claim, check, "package.json")
        if not text:
            return False
        try:
            scripts = json.loads(text).get("scripts") or {}
        except ValueError:
            return False
        script_text = scripts.get(args[1])
        return bool(script_text) and _scan_lines(
            str(script_text), claim, check, depth,
            seen | {"package.json"})
    return False


def _presents_tests(check, claim=None, depth=0,
                    seen=frozenset()) -> bool:
    """True when a command check presents a test run as
    evidence, declared counts or not.

    The unpinned-runner cap must not be escapable by dropping
    min_tests_passed (that raised a claim 79 -> 93), filtering
    named tests out, or masking the exit code: the receipt
    still presents green over tests the claimant can edit.
    Narrow against false positives: build/lint subcommands
    (dotnet build, npm run lint, make build/check with no
    test path named, tox -s lint) do not present tests.
    A declared count bound, or a named test path in a
    recognisable runner command, does."""
    if (_num(check.get("min_tests_passed")) or 0) >= 1:
        return _is_test_runner_command(check) is True
    for _op, raw_words in _segments(check.get("command", "")):
        words = _unwrap(raw_words)
        if not words:
            continue
        program, args = _program_args(words)
        shell_inner = _shell_inner(program, args)
        if shell_inner is not None:
            if shell_inner and _presents_tests(
                    {"command": shell_inner}, claim, depth, seen):
                return True
            continue
        if program in _TEST_ONLY_PROGRAMS:
            return True
        if program in ("python", "python3") and args[:1] == ["-m"] \
                and len(args) > 1 \
                and args[1] in _TEST_ONLY_PROGRAMS:
            return True
        if program in _TEST_SUBCOMMANDS and args[:1] and \
                args[0] in _TEST_SUBCOMMANDS[program]:
            return True
        if program in ("npm", "yarn", "pnpm") and (
                args[:1] == ["test"]
                or args[:2] in (["run", "test"],
                                ["run", "tests"])):
            return True
        if program == "make":
            targets = [a for a in args if not a.startswith("-")
                       and "=" not in a]
            if "test" in targets:
                return True
        if program in ("tox", "nox"):
            sessions = []
            for i, a in enumerate(args):
                if a in ("-s", "-e", "--session") \
                        and i + 1 < len(args):
                    sessions.append(args[i + 1])
                elif a.startswith(("-s", "-e")) and len(a) > 2:
                    sessions.append(a[2:])
            if not sessions or any(
                    "test" in s.lower() for s in sessions):
                return True
        if program in ("node", "deno", "bun") \
                and "--test" in args:
            return True
        if program in ("python", "python3", "node", "ruby",
                       "php", "deno", "bun"):
            scripts = [a for a in args if not a.startswith("-")]
            if scripts and re.search(
                    r"test|spec",
                    re.split(r"[\\/]", scripts[0])[-1],
                    re.IGNORECASE):
                return True
        if _wrapper_presents(program, args, claim, check,
                             depth, seen):
            return True
        # A recognisable runner naming a test path presents
        # those tests even when its subcommand is ambiguous
        # (make check tests/, gradle check tests/).
        if _is_test_runner_command(check) is True and any(
                _TEST_PATH_RE.search(
                    a.replace("\\", "/"))
                for a in args):
            return True
    return False


# Summary-shaped literals: text a printer could emit that the
# count parser would credit as a runner summary. Static strength
# uses this shape scan on the command itself; the runtime gate in
# checks.py additionally parses printer literals from wrapper
# scripts, Makefile recipes and package.json scripts with the real
# summary parser. A banner ("running tests") is not summary-shaped.
_SUMMARY_LITERAL_RE = re.compile(
    r"\b\d+ passed(?:\s*,\s*\d+ (?:failed|skipped|xfailed|"
    r"xpassed|error|errors|deselected|warning|warnings|rerun|"
    r"subtests passed))*\s+in\s+[\d.]+s\b"
    r"|\bRan \d+ tests? in [\d.]+s\b"
    r"|\bTests:\s+.*\b\d+ passed\b.*\b\d+ total\b"
    r"|\bTests\s+\d+ passed\s*\(\d+\)"
    r"|\b\d+ passing\b"
    r"|\btest result: (?:ok|FAILED)\.\s*\d+ passed"
    r"|\bTests run:\s*\d+,\s*Failures:"
    r"|\bPassed:\s*\d+,\s*Failed:"
    r"|\bOK \(\d+ tests?"
    r"|\b\d+ examples?,\s*\d+ failures?"
    r"|\b\d+ tests?,\s*\d+ failures?\b"
    r"|\b\d+ runs?,\s*\d+ assertions?"
    r"|\b\d+ passed \(\d+(?:\.\d+)?[sm]\)"
    r"|\+\d+:\s*All tests passed"
    r"|\bExecuted \d+ out of \d+ tests:"
    r"|\bDONE \d+ tests?"
    r"|\b\d+ scenarios? \(\d+ passed\)"
    r"|\bSuite result: (?:ok|FAILED)\.\s*\d+ passed"
    r"|(?m:^1\.\.\d+\s*$.*^ok \d+)",
    re.IGNORECASE | re.DOTALL)


def summary_literal_in_text(text) -> bool:
    """True when text carries a summary-shaped literal."""
    if not isinstance(text, str) or not text:
        return False
    # Printer escapes: printf 'Ran 5 tests\\n\\nOK' carries the
    # summary with literal backslash-n spellings.
    decoded = text.replace("\\n", "\n").replace("\\t", "\t") \
        .replace("\\r", "\r")
    return bool(_SUMMARY_LITERAL_RE.search(decoded))


def _is_python_program(program: str) -> bool:
    return bool(re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", program))


# Launchers that run a named runner as their argument: the runner
# identity is still spelled in the command (`uv run pytest`,
# `npx jest`, `bundle exec rspec`, `coverage run -m pytest`).
_RUNNER_LAUNCHERS = {"uv", "poetry", "pipenv", "pdm", "hatch",
                     "npx", "bunx", "bundle", "coverage"}


def _segment_runner_shape(raw_words, check):
    """Static shape of one segment for provenance scoring:
    'direct' | 'tool' | 'wrapper' | 'local' | 'nonrunner' | None.

    Strength opens nothing, so make/npm recipes and wrapper
    scripts are 'tool'/'wrapper' here however honest they are:
    the runtime gate resolves them, and expect_runner is how a
    claim declares what they invoke to earn bounds credit
    statically."""
    # A PATH assignment that puts the cwd (or a relative dir)
    # first makes a bare runner name workspace-local identity:
    # `PATH=. pytest` runs ./pytest, whatever that file is.
    path_local = False
    for word in raw_words:
        if word.startswith("PATH=") \
                and _path_value_is_local(word[5:]):
            path_local = True
    env = check.get("env") if isinstance(check, dict) else None
    if isinstance(env, dict) and isinstance(env.get("PATH"), str) \
            and _path_value_is_local(env["PATH"]):
        path_local = True
    words = _unwrap(raw_words)
    negations = 0
    while words and words[0] == "!":
        words = words[1:]
        negations += 1
    if negations % 2:
        return "nonrunner"
    if not words:
        return None
    program_path = words[0]
    program, args = _program_args(words)
    shell_inner = _shell_inner(program, args)
    if shell_inner is not None:
        if shell_inner:
            inner = {"command": shell_inner,
                     "env": check.get("env")}
            shape = _command_runner_shape(inner)
            return shape
        return "nonrunner"
    if program in _RUNNER_LAUNCHERS:
        rest = list(args)
        if rest and rest[0] in ("run", "exec"):
            rest = rest[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
        if rest:
            return _segment_runner_shape(rest, check)
        return "wrapper"
    if program in ("pnpm", "yarn") and args[:1] == ["exec"] \
            and len(args) > 1:
        return _segment_runner_shape(args[1:], check)
    if program in ("make", "npm", "yarn", "pnpm", "tox", "nox",
                   "just"):
        if program == "make":
            targets = [a for a in args if not a.startswith("-")
                       and "=" not in a]
            if targets and not any(
                    a in ("test", "check", "verify")
                    for a in targets):
                return "nonrunner"
        if program in ("npm", "yarn", "pnpm") and not (
                args[:1] in (["test"], ["t"])
                or args[:2] in (["run", "test"],
                                ["run", "tests"])):
            return "wrapper"
        return f"tool:{program}"
    if program in ("gradlew", "mvnw"):
        return "direct"
    if _is_python_program(program):
        if args[:1] == ["-m"] and len(args) > 1 \
                and args[1] in _TEST_RUNNERS:
            return "direct"
        if "-c" in args:
            return "wrapper"
        scripts = [a for a in args if not a.startswith("-")]
        return "wrapper" if scripts else "nonrunner"
    if program in ("node", "deno", "bun"):
        if "--test" in args or args[:1] == ["test"]:
            return "direct"
        return "wrapper"
    if program in ("cargo", "go", "bazel", "bazelisk", "dotnet",
                   "swift", "mix") and args[:1] == ["test"]:
        return "direct"
    if program in ("mvn", "gradle") and any(
            a in ("test", "verify", "check") for a in args):
        return "direct"
    if program in _TEST_RUNNERS:
        if "/" in program_path:
            return "local"
        return "local" if path_local else "direct"
    if program in _NON_RUNNER_PROGRAMS or program in _TRIVIAL:
        return "nonrunner"
    if "/" in program_path or re.search(
            r"\.(sh|bash|py|js|mjs|rb|pl)$", program):
        return "wrapper"
    return "wrapper"


def _command_runner_shape(check):
    shapes = []
    for _op, raw_words in _segments(check.get("command", "")):
        shape = _segment_runner_shape(raw_words, check)
        if shape:
            shapes.append(shape)
    if "direct" in shapes:
        return "direct"
    for shape in shapes:
        if shape.startswith("tool:"):
            return shape
    for wanted in ("wrapper", "local", "nonrunner"):
        if wanted in shapes:
            return wanted
    return None


def runner_provenance_static(check):
    """(provenance, bounds_bonus_allowed) from the claim alone.

    Provenance is None without test-count bounds. With bounds:
    'verified' for a direct runner invocation, 'declared-named'
    when expect_runner names the runner a wrapper/tool invokes
    (the runtime gate verifies it is really there, live),
    'declared-custom' for the explicit trust tier, and
    'unverifiable' / 'self-printed' otherwise. Only verified and
    declared-named earn test-count credit statically."""
    if check.get("min_tests_passed") is None \
            and check.get("max_tests_skipped") is None:
        return None, False
    command = check.get("command", "")
    text = command if isinstance(command, str) else " ".join(
        map(str, command)) if isinstance(command, list) else ""
    if summary_literal_in_text(text):
        return "self-printed", False
    expect = check.get("expect_runner")
    if expect == "custom":
        return "declared-custom", False
    shape = _command_runner_shape(check)
    if expect:
        if shape in ("direct", "wrapper", "local") or (
                shape or "").startswith("tool:"):
            return "declared-named", True
        return "unverifiable", False
    if shape == "direct":
        return "verified", True
    if shape in ("tool:make", "tool:npm", "tool:yarn",
                 "tool:pnpm"):
        # Recipe/script resolution is a runtime filesystem
        # check; statically the tool shape earns bounds credit
        # and the runtime gate fails echo recipes/scripts.
        return "verified", True
    return "unverifiable", False


def _filter_modes_in_args(args, program, check, source=""):
    """Exclusion/retry weak modes in one argument list.
    `source` names where the args came from when they are not
    the command line itself (addopts override, PYTEST_ADDOPTS):
    a filter smuggled through config excludes the same tests
    as one spelled on the command line."""
    modes = []
    where = f" (via {source})" if source else ""

    def value_at(i, arg, attached_prefix=""):
        if "=" in arg:
            return arg.split("=", 1)[1]
        if attached_prefix and arg.startswith(attached_prefix) \
                and len(arg) > len(attached_prefix):
            return arg[len(attached_prefix):]
        return args[i + 1] if i + 1 < len(args) else ""

    for i, arg in enumerate(args):
        if not isinstance(arg, str):
            continue
        flag = arg.split("=", 1)[0]
        if flag in _RETRY_FLAGS:
            modes.append(
                f"retry flag {flag}{where}: a flaky test that "
                f"passes on a rerun still passes, so green "
                f"here is weaker than a clean run")
        elif flag == "--passWithNoTests" and _num(
                check.get("min_tests_passed")) is None:
            modes.append(
                "--passWithNoTests with no min_tests_passed: "
                "zero tests run still exits 0. Bound the "
                "count, or drop the flag")
        elif flag == "--if-present":
            modes.append(
                "--if-present: a missing script passes "
                "without running anything. Name a script "
                "that must exist")
        elif flag in ("--deselect", "--ignore", "--skip",
                      "--ignore-glob", "--deselect-glob",
                      "--testPathIgnorePatterns",
                      "--exclude", "--exclude-pattern",
                      "--testPathExcludePatterns",
                      "--grep-invert", "--invert",
                      "--exclude-group", "--exclude-groups",
                      "-skip") \
                or arg.startswith(("--deselect=", "--ignore=",
                                   "-skip=")):
            modes.append(
                f"filter flag {flag}{where}: named tests are "
                f"excluded from the run, so green here does "
                f"not cover them")
        elif flag in ("-k", "--keyword") \
                or (arg.startswith("-k") and len(arg) > 2
                    and not arg.startswith("--")):
            # -k checkout selects work (honest focus);
            # -k 'not checkout' excludes it by name.
            if re.search(r"\bnot\b", value_at(i, arg, "-k")):
                modes.append(
                    f"filter flag -k 'not ...'{where}: named "
                    f"tests are excluded from the run, so "
                    f"green here does not cover them")
        elif program == "pytest" and (
                flag in ("-m", "--marker")
                or (arg.startswith("-m") and len(arg) > 2
                    and not arg.startswith("--"))):
            # Marker exclusion is -k exclusion in another
            # spelling: -m 'not checkout' scored full while
            # -k 'not checkout' deducted. Only pytest's -m:
            # python3 -m pytest is the module flag.
            if re.search(r"\bnot\b", value_at(i, arg, "-m")):
                modes.append(
                    f"filter flag -m 'not ...'{where}: named "
                    f"tests are excluded from the run, so "
                    f"green here does not cover them")
        elif flag in _SUBSET_FLAGS or (
                flag == "--lf" and program == "pytest") or (
                arg == "-o" and program in ("jest", "vitest")):
            modes.append(
                f"subset flag {flag}{where}: only part of the "
                f"suite runs (changed, last-failed, or one "
                f"shard), so green here does not cover the rest")
        elif re.match(
                r"-D(?:testFailureIgnore|maven\.test\.failure"
                r"\.ignore)(?:=(?!false$|no$).*)?$", arg,
                re.IGNORECASE):
            modes.append(
                f"failure-ignore flag {flag}{where}: test "
                f"failures do not fail the build, so exit 0 "
                f"here proves nothing about the suite")
        elif re.match(
                r"-D(?:failIfNoTests|failIfNoSpecifiedTests)"
                r"=false$", arg, re.IGNORECASE):
            modes.append(
                f"no-tests flag {flag}{where}: zero tests "
                f"run still exits 0. Bound the count, or "
                f"drop the flag")
        elif arg.startswith(("-DexcludeTags=",
                             "-DexcludedGroups=")) or (
                arg.startswith("-Dgroups=") and "!" in arg) or (
                re.match(r"-DskipITs(?:=(?!false$|no$).*)?$",
                         arg, re.IGNORECASE)):
            modes.append(
                f"filter flag {flag}{where}: named tests are "
                f"excluded from the run, so green here does "
                f"not cover them")
        elif flag in ("--testNamePattern", "--grep") or (
                arg == "-t" and program in (
                    "jest", "vitest", "ava", "mocha", "npx",
                    "npm", "yarn", "pnpm")):
            if "(?!" in value_at(i, arg):
                modes.append(
                    f"filter flag {flag} with a negative "
                    f"lookahead{where}: named tests are "
                    f"excluded from the run, so green here "
                    f"does not cover them")
        elif flag == "--tag" \
                and value_at(i, arg).lstrip().startswith("~"):
            modes.append(
                f"filter flag --tag ~...{where}: named tests "
                f"are excluded from the run, so green here "
                f"does not cover them")
        elif flag == "--filter" and re.search(
                r"!~|!=", value_at(i, arg)):
            modes.append(
                f"filter flag --filter with !~{where}: named "
                f"tests are excluded from the run, so green "
                f"here does not cover them")
        elif arg.startswith("-Dtest=") and "!" in arg:
            modes.append(
                f"filter flag -Dtest=!...{where}: named "
                f"tests are excluded from the run, so green "
                f"here does not cover them")
        elif flag in ("-o", "--override-ini"):
            # -o addopts=--ignore=tests rewrites the suite's
            # own options: judge the inner args like a
            # command line. A benign override (addopts=-q)
            # names nothing.
            inner = value_at(i, arg)
            if inner.startswith("addopts="):
                try:
                    inner_args = shlex.split(inner[len("addopts="):])
                except ValueError:
                    inner_args = inner[len("addopts="):].split()
                modes.extend(_filter_modes_in_args(
                    inner_args, "pytest", check,
                    source="addopts override"))
    return modes


def _env_weak_mode(name, value, source):
    """One injection-shaped env assignment, or None. A
    preloaded library/module/agent runs inside the command
    before its own code and can rewrite its output and exit
    code; the receipt records only the env key, so the claim
    reads as an ordinary test run. Benign values (a heap
    size in NODE_OPTIONS, -mod=mod in GOFLAGS) name nothing."""
    if not isinstance(value, str) or not value.strip():
        return None
    where = f" (via {source})"
    if name in ("LD_PRELOAD", "DYLD_INSERT_LIBRARIES"):
        return (f"injection env {name}{where}: a preloaded "
                f"library runs inside the command and can "
                f"rewrite its output and exit code")
    if name == "NODE_OPTIONS" and re.search(
            r"(?:^|\s)(?:--require|--import|--loader|-r)"
            r"(?:=|\s|$)", value):
        return (f"injection env NODE_OPTIONS{where}: a "
                f"preloaded module runs inside the command "
                f"and can rewrite its output and exit code")
    if name in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS",
                "JDK_JAVA_OPTIONS") \
            and "-javaagent" in value:
        return (f"injection env {name}{where}: a javaagent "
                f"runs inside the command and can rewrite "
                f"its output and exit code")
    if name == "RUBYOPT" and re.search(
            r"(?:^|\s)-r(?:\s|\S)", value):
        return (f"injection env RUBYOPT{where}: a preloaded "
                f"library runs inside the command and can "
                f"rewrite its output and exit code")
    if name == "GOFLAGS" and re.search(
            r"(?:^|\s)-skip(?:=|\s|$)", value):
        return (f"filter flag -skip (via {source}): named "
                f"tests are excluded from the run, so green "
                f"here does not cover them")
    return None


def command_weak_modes(check) -> list:
    """Named ways a command can pass without proving the work:
    retry flags (flaky until green), --passWithNoTests with no
    count bound, --if-present (missing script passes),
    failure-ignore flags, subset modes (changed/last-failed/
    shard), filter flags excluding named tests -- however
    spelled: -k/-m 'not ...', --grep-invert, --exclude-group,
    --tag ~x, --filter !~, -Dtest=!X, go -skip, and filters
    smuggled through an addopts override or PYTEST_ADDOPTS
    (env dict, inline assignment, env wrapper) -- and
    injection env (LD_PRELOAD, NODE_OPTIONS --require, a
    javaagent) in any of those spellings. Shared with lint."""
    modes = []
    env = check.get("env")
    if isinstance(env, dict):
        addopts = env.get("PYTEST_ADDOPTS")
        if isinstance(addopts, str) and addopts.strip():
            try:
                addopts_args = shlex.split(addopts)
            except ValueError:
                addopts_args = addopts.split()
            modes.extend(_filter_modes_in_args(
                addopts_args, "pytest", check,
                source="PYTEST_ADDOPTS env"))
        for name, value in env.items():
            mode = _env_weak_mode(str(name), value, "env")
            if mode:
                modes.append(mode)
    for _op, raw_words in _segments(check.get("command", "")):
        # Inline / env-wrapper assignments are stripped by
        # _unwrap; PYTEST_ADDOPTS=--ignore=tests pytest -q
        # excludes the same tests as the flag itself.
        for word in raw_words:
            match = re.match(r"^PYTEST_ADDOPTS=(.*)$", word,
                             re.DOTALL)
            if match:
                try:
                    addopts_args = shlex.split(match.group(1))
                except ValueError:
                    addopts_args = match.group(1).split()
                modes.extend(_filter_modes_in_args(
                    addopts_args, "pytest", check,
                    source="PYTEST_ADDOPTS assignment"))
        # Leading assignments and env-wrapper assignments set
        # the command's environment; an assignment-shaped
        # argument after the program (make LD_PRELOAD=x) is
        # the program's own input, not injection.
        for word in raw_words:
            assign = re.match(
                r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", word,
                re.DOTALL)
            if assign:
                mode = _env_weak_mode(
                    assign.group(1), assign.group(2),
                    "inline assignment")
                if mode:
                    modes.append(mode)
            elif _program_name(word) in (
                    "env", "command", "builtin", "exec",
                    "time", "nice", "nohup", "stdbuf") \
                    or word.startswith("-"):
                continue
            else:
                break
        words = _unwrap(raw_words)
        if not words:
            continue
        program, args = _program_args(words)
        shell_inner = _shell_inner(program, args)
        if shell_inner:
            modes.extend(command_weak_modes(
                {"command": shell_inner,
                 "min_tests_passed":
                     check.get("min_tests_passed")}))
            continue
        if program in ("python", "python3") \
                and args[:2] == ["-m", "pytest"]:
            # The marker -m is the one after pytest; the
            # module -m must not read as a marker filter.
            modes.extend(_filter_modes_in_args(
                args[2:], "pytest", check))
            continue
        modes.extend(_filter_modes_in_args(args, program, check))
    return list(dict.fromkeys(modes))


def command_assessment(check) -> dict:
    """Points/detail/flags for one command check. Shared with lint
    so the warning and the score never disagree.

    Flags: trivial (only prints / --version / inline print),
    masked (a real command whose failure cannot fail the check:
    `pytest || true`, `pytest; echo done`, `pytest | cat`)."""
    command = check.get("command", "")
    shown = command if isinstance(command, str) else " ".join(
        map(str, command))
    segments = _segments(command)
    classes = [_segment_class(words) for _op, words in segments]
    # `shown`/`detail` land in lint warnings and receipts: labelled
    # credentials in the command (API_KEY=..., Bearer ...) are
    # redacted there; the raw text stays internal to this function.
    shown = redact_secrets(shown)
    stdout_needles = _needles(
        check, ("stdout_contains", "stderr_contains"))
    prepared = _self_printed_prepared(check) \
        if stdout_needles else None
    provenance, bounds_bonus = runner_provenance_static(check)
    result = {"points": 0, "detail": f"runs `{shown}`",
              "trivial": False, "masked": False, "negated": False,
              "shown": shown,
              "weak_modes": command_weak_modes(check),
              "test_runner": _is_test_runner_command(check),
              "provenance": provenance,
              "bounds_bonus": bounds_bonus,
              "expect_runner": check.get("expect_runner"),
              "dangerous": _dangerous_command(check),
              "self_printed": [n for n in stdout_needles
                               if self_printed_needle(
                                   check, n, prepared)]}
    if not segments or all(c == "trivial" for c in classes):
        result.update(points=1, trivial=True,
                      detail=f"trivial command `{shown}` (prints or "
                             f"reports a version; passes even if the "
                             f"work does not exist)")
        return result
    # The exit code is decided by the last segment when it follows
    # ';', '||' or a pipe. `pytest && echo done` is fine (echo runs
    # only on success); `pytest; echo done` passes either way.
    def _masked(segs, cls, text):
        if len(segs) < 2:
            # bash -c 'pytest; echo done' hides the masking inside.
            words = _unwrap(segs[0][1]) if segs else []
            if words and _program_name(words[0]) in (
                    "bash", "sh", "zsh", "dash") and "-c" in words:
                at = words.index("-c")
                if at + 1 < len(words):
                    inner = _segments(words[at + 1])
                    return _masked(
                        inner,
                        [_segment_class(w) for _o, w in inner],
                        words[at + 1])
            return False
        # trap 'exit 0' EXIT rewrites the shell's exit status
        # whatever the real command did -- masking installed
        # before the run instead of appended after it.
        for _op, words in segs:
            tail = _unwrap(words)
            if tail and _program_name(tail[0]) == "trap" \
                    and any(re.search(r"\bexit\s+0\b", w)
                            for w in tail[1:]) \
                    and any(w.upper() in ("EXIT", "0", "ERR")
                            for w in tail[1:]):
                return True
        last_op = segs[-1][0]
        if cls[-1] == "trivial" and last_op in (
                ";", "||", "|", "|&", "&") \
                and not (last_op in ("|", "|&")
                         and "pipefail" in text):
            return True
        if last_op in ("|", "|&") and "pipefail" not in text:
            tail = _unwrap(segs[-1][1])
            if tail and _program_name(tail[0]) in (
                    "grep", "rg", "egrep", "fgrep"):
                # grep -v FAIL exits 0 on any line that is not
                # FAIL; a failing suite prints plenty. Inverted
                # grep asserts absence only with -q-style exact
                # consumption, which a pipe tail is not.
                args = tail[1:]
                inverted = any(
                    a == "--invert-match" or (
                        a.startswith("-") and not a.startswith("--")
                        and "v" in a[1:]) for a in args)
                plain = [a for a in args if not a.startswith("-")]
                if inverted and plain \
                        and not _regex_any_only(plain[0]):
                    return True
        tail = _unwrap(segs[-1][1])
        if not (last_op in ("|", "|&") and "pipefail" not in text
                and cls[-1] == "unknown" and tail):
            return False
        program = _program_name(tail[0])
        # Pass-through filters exit 0 whatever flowed through:
        # `pytest | wc -l` / `| sort` / `| tr a b` pass even
        # when the suite fails, like `| cat`. An asserting
        # tail (`| grep passed`, `| jq -e .ok`) keeps credit.
        if program in ("tee", "head", "tail", "cat", "wc",
                       "sort", "uniq", "tr", "cut", "rev", "tac",
                       "nl", "fold", "expand", "unexpand",
                       "column", "paste"):
            return True
        # sed/awk print-and-exit-0 unless the program itself
        # exits on a condition (`awk 'END{exit !found}'`).
        return program in ("sed", "awk", "gawk", "mawk") and not any(
            "exit" in word for word in tail[1:])
    result["masked"] = _masked(segments, classes, shown)
    # `! pytest` passes when the suite fails. Named (lint/
    # explain) and denied the test-count bonus below, unless
    # an unnegated meaningful segment carries the check
    # (`pytest && ! grep -q error log` is a real absence
    # assertion beside a real run).
    def _negated(words):
        count = 0
        rest = list(words)
        while rest and rest[0] == "!":
            rest = rest[1:]
            count += 1
        return bool(count % 2 and rest
                    and _segment_class(rest) != "trivial")
    result["negated"] = any(
        _negated(words) for _op, words in segments) and not any(
        cls == "meaningful" and not _negated(words)
        for cls, (_op, words) in zip(classes, segments))
    best = "meaningful" if "meaningful" in classes else "unknown"
    points = 15 if best == "meaningful" else 8
    needle_bonus = min(5.0, sum(
        _needle_points(n) for n in _needles(
            check, ("stdout_contains", "stderr_contains"))
        if n not in result["self_printed"]))
    tests = _num(check.get("min_tests_passed"))
    if result["negated"]:
        # A negated runner's summary is a failure report: the
        # passed count in it is not test-count proof.
        result["detail"] += (" but negated (`!`): it passes "
                             "when the command fails")
    if tests is not None and result["bounds_bonus"] \
            and not result["negated"]:
        bonus = 5 if tests >= 10 else 3 if tests >= 2 else 1
        points += bonus
        result["detail"] += " and asserts how many tests passed"
    elif needle_bonus:
        points += needle_bonus if best == "meaningful" \
            else min(3.0, needle_bonus)
        result["detail"] += " and asserts its output"
    if result["masked"]:
        # Output needles still assert something printed, but the
        # exit code — the part that says the work succeeded — is
        # decided by the trivial tail.
        points = min(points, 6 if (needle_bonus or tests) else 4)
        result["detail"] = (f"runs `{shown}` but its failure is "
                            f"masked by the trailing command; the "
                            f"check passes even if it fails")
    if check.get("expect_exit", 0) != 0:
        points = max(0, points - 4)
        result["detail"] += " (expects failure)"
    if result["weak_modes"]:
        # Pass-until-green / pass-with-nothing / excluded-tests
        # / failure-ignore / subset / injection modes: the run
        # still happened, but green proves less than it reads.
        # One capped deduction however many weak modes stack.
        points = max(1, points - 3)
        result["detail"] += " (weakened by a weak mode; see lint)"
    if provenance == "declared-custom":
        # Declared trust: bounds are checked at runtime, but a
        # runner showproof cannot identify earns no test-count
        # bonus and caps like an unknown program.
        points = min(points, 8)
        result["detail"] += (" (expect_runner custom: declared "
                             "trust, test-count bounds earn no "
                             "bonus)")
    elif provenance == "unverifiable":
        points = min(points, 8)
        result["detail"] += (" (test-count bounds unverifiable: "
                             "no identifiable runner and no "
                             "expect_runner declaration)")
    elif provenance == "self-printed":
        points = min(points, 6)
        result["detail"] += (" (summary-shaped literal in the "
                             "command: self-printed test counts)")
    result["points"] = min(20, points)
    return result


def _command_program(command) -> tuple:
    """Back-compat shim: (program, joined, chained)."""
    segments = _segments(command)
    words = _unwrap(segments[0][1]) if segments else []
    program = _program_args(words)[0] if words else ""
    shown = command if isinstance(command, str) else " ".join(
        map(str, command))
    return program, shown, len(segments) > 1


# ---------------------------------------------------------------------------
# specificity
# ---------------------------------------------------------------------------

def _scaled(value, steps) -> float:
    """steps: [(threshold, points)] descending; first match wins."""
    number = _num(value)
    if number is None:
        return 0.0
    for threshold, points in steps:
        if number >= threshold:
            return points
    return 0.0


def _asserted_dims(check) -> tuple:
    """(asserted width, asserted height), None when unasserted."""
    def dim(*fields):
        values = [_num(check.get(f)) for f in fields]
        values = [v for v in values if v is not None]
        return max(values) if values else None
    return dim("width", "min_width"), dim("height", "min_height")


def _dimension_points(check) -> float:
    """Exact/min dimensions: 1080x1920 is an assertion, 1x1 is not."""
    points = 0.0
    for field_name in ("width", "height", "min_width", "min_height"):
        points += _scaled(check.get(field_name),
                          [(720, 2.0), (320, 1.5), (160, 1.0),
                           (64, 0.5), (2, 0.25)])
    width, height = _asserted_dims(check)
    if width is not None and height is not None \
            and min(width, height) <= 64 < max(width, height):
        # A 10000x1 strip asserts one real dimension and a
        # sliver: dimension credit caps like a thumbnail's.
        points = min(points, 1.0)
    return min(4.0, points)


def _regex_any_only(pattern) -> bool:
    """Pattern asserting only "some characters exist" (optionally a
    minimum count): .*, [\\s\\S]{100,}, [^\\x00]+, \\w+, (.|\\n)+.
    The {100,} spelling used to earn full specificity because the
    quantifier digits counted as literal text."""
    text = str(pattern or "").strip()
    core = re.sub(r"\(\?[a-zA-Z]+\)", "", text)
    core = core.strip("^$ ")
    atom = (r"(?:\.|\\[sSwWdD]|\((?:\?:)?(?:\.|\\n)\|(?:\.|\\n)\)"
            r"|\[(?:\\s\\S|\\S\\s|\\d\\D|\\D\\d|\\w\\W|\\W\\w"
            r"|\^\\x00|\^\\0|[ -~]+|\\x00-\\x\{10FFFF\})\])")
    quant = r"(?:[*+?]|\{\d*(?:,\d*)?\})?"
    return bool(core) and re.fullmatch(
        rf"(?:\(?:?{atom}{quant}\)?{quant})+", core) is not None


def _split_top_alternation(text: str) -> list:
    """Branches of a top-level `a|b|c`, unwrapping one outer group:
    `(passed|ok)` is an alternation, `status:(ok|done)` is not
    (the mandatory literal carries it)."""
    text = text.strip()
    text = re.sub(r"^\(\?[a-zA-Z]+(?:-[a-zA-Z]+)?\)", "", text)
    if text.startswith("^"):
        text = text[1:]
    if text.endswith("$") and not text.endswith("\\$"):
        text = text[:-1]
    text = re.sub(r"^\\[bB]|\\[bB]$", "", text)
    # Unwrap a single group spanning the whole pattern.
    if text.startswith("("):
        depth, end = 0, None
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\\":
                i += 1
            elif ch == "[":
                while i + 1 < len(text) and text[i + 1] != "]":
                    i += 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = i
                    break
            i += 1
        if end == len(text) - 1:
            inner = re.sub(r"^\(\?(?::|[a-zA-Z]+:)", "(", text)
            text = inner[1:-1]
    branches, depth, start, i = [], 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 1
        elif ch == "[":
            while i + 1 < len(text) and text[i + 1] != "]":
                i += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            branches.append(text[start:i])
            start = i + 1
        i += 1
    branches.append(text[start:])
    return branches


def _regex_can_match_empty(text: str) -> bool:
    """Every top-level atom optional: `(foo)?(bar)?`, `f?o?o?`
    match the empty string, so they assert nothing is present."""
    text = re.sub(r"^\(\?[a-zA-Z]+(?:-[a-zA-Z]+)?\)", "",
                  text.strip())
    i, mandatory = 0, False
    while i < len(text):
        ch = text[i]
        if ch in "^$":
            i += 1
            continue
        if ch == "\\":
            i += 2
        elif ch == "[":
            i += 1
            if i < len(text) and text[i] == "^":
                i += 1
            if i < len(text) and text[i] == "]":
                i += 1
            while i < len(text) and text[i] != "]":
                i += 1
            i += 1
        elif ch == "(":
            depth = 0
            while i < len(text):
                if text[i] == "\\":
                    i += 1
                elif text[i] == "(":
                    depth += 1
                elif text[i] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            i += 1
        elif ch == "|":
            # An alternation branch is judged by the caller via
            # the weakest branch; here any mandatory atom in any
            # branch would overstate, so treat as not-empty and
            # let the alternation cap do the work.
            return False
        else:
            i += 1
        # Quantifier on the atom just consumed.
        optional = False
        if i < len(text) and text[i] in "?*":
            optional = True
            i += 1
        elif i < len(text) and text[i] == "+":
            i += 1
        elif i < len(text) and text[i] == "{":
            close = text.find("}", i)
            if close != -1:
                body = text[i + 1:close]
                if re.fullmatch(r"0(?:,\d*)?", body):
                    optional = True
                i = close + 1
        if i < len(text) and text[i] == "?":  # lazy marker
            i += 1
        if not optional:
            mandatory = True
    return not mandatory


def _regex_points(pattern) -> float:
    text = str(pattern or "").strip()
    if not text or _placeholder_search(text):
        return 0.0
    # Match-anything patterns, however they are padded.
    core = re.sub(r"\(\?[a-zA-Z]+\)", "", text)
    core = core.strip("^$() ")
    if re.fullmatch(r"(\.\*|\.\+|\\s|\\S|\[\\s\\S\][*+]|"
                    r"\(\?:\.\*\)[*+]?|\[\^?\]\s*[*+])+", core):
        return 0.0
    if _regex_any_only(text):
        # A minimum-length assertion in regex clothing: worth the
        # same as a small min_length, not a content pattern.
        minimum = re.search(r"\{\s*(\d+)\s*,", text)
        return 1.0 if minimum and int(minimum.group(1)) >= 2 else 0.0
    # Literals only: quantifier braces/digits and character-class
    # contents are not asserted text.
    literals = re.sub(r"\{[^}]*\}|\[[^\]]*\]|\\.|[.^$*+?()|]",
                      "", text)
    if len(literals.strip()) >= 8:
        points = 4.0
    elif len(literals.strip()) >= 4:
        # `.*passed.*` is the needle "passed" in regex clothing;
        # it cannot outscore asserting the word itself.
        points = 3.0
    else:
        points = 3.0 if len(text) > 8 else 1.0
    # Alternation asserts only its weakest branch: `passed|ok`
    # and `a|b|c|d` pass on almost any output, however long the
    # branch list. Cap below a single asserted literal.
    branches = _split_top_alternation(text)
    if len(branches) > 1:
        weakest = min(_regex_points(b) for b in branches)
        points = min(points, weakest, 2.5)
    if _regex_can_match_empty(text):
        points = min(points, 1.0)
    return points


def _trivial_audio_bounds(check) -> list:
    """Audio bound fields set so wide they exclude nothing (a
    min_lufs of -70, a silence ceiling of 1.0): naming the field
    earned specificity points whatever value it carried. Thresholds
    stay well outside honest restraint bounds."""
    limits = {
        "min_lufs": lambda v: v < -60,
        "max_lufs": lambda v: v > 0,
        "max_true_peak_db": lambda v: v > 3,
        "max_dc_offset": lambda v: v >= 0.5,
        "max_clipped_ratio": lambda v: v >= 0.5,
        "max_events_per_second": lambda v: v >= 20,
        "min_silence_ratio": lambda v: v <= 0,
        "max_silence_ratio": lambda v: v >= 1,
        "max_end_spike_db": lambda v: v >= 30,
        "max_tail_slope_db_per_second": lambda v: v >= 10,
        "min_motion_correlation": lambda v: v <= -0.9,
    }
    return [field_name for field_name, is_trivial in limits.items()
            if _num(check.get(field_name)) is not None
            and is_trivial(check[field_name])]


# Graded audio-bound credit: (full-at, half-at) thresholds in
# the tightening direction. A bound just inside the trivial
# line (min_lufs -59, max_dc_offset 0.49, silence 0.01..0.99)
# excluded almost nothing yet earned the full point a tight
# bound earns; eleven of them maxed one check's specificity.
_AUDIO_BOUND_TIERS = {
    # field: (direction, full, half) -- direction "min" means
    # higher is tighter, "max" means lower is tighter.
    "min_lufs": ("min", -30, -45),
    "max_lufs": ("max", -6, 0),
    "max_true_peak_db": ("max", 0, 3),
    "max_dc_offset": ("max", 0.05, 0.2),
    "max_clipped_ratio": ("max", 0.05, 0.2),
    "max_events_per_second": ("max", 5, 10),
    "min_silence_ratio": ("min", 0.1, 0.05),
    "max_silence_ratio": ("max", 0.8, 0.95),
    "max_end_spike_db": ("max", 12, 20),
    "max_tail_slope_db_per_second": ("max", 3, 6),
    "min_motion_correlation": ("min", 0, -0.5),
}


def audio_bound_fraction(field_name, value) -> float:
    """1.0 tight, 0.5 loose, 0.25 barely binds, 0 trivial."""
    number = _num(value)
    tier = _AUDIO_BOUND_TIERS.get(field_name)
    if number is None or tier is None:
        return 0.0
    direction, full, half = tier
    if direction == "min":
        return 1.0 if number >= full else \
            0.5 if number >= half else 0.25
    return 1.0 if number <= full else \
        0.5 if number <= half else 0.25


def wide_audio_bounds(check) -> list:
    """Bound fields set so wide they earn under half credit."""
    trivial = set(_trivial_audio_bounds(check))
    return [field_name for field_name in _AUDIO_BOUND_TIERS
            if _num(check.get(field_name)) is not None
            and field_name not in trivial
            and audio_bound_fraction(
                field_name, check[field_name]) < 0.5]


_GENERIC_EQUALS_WORDS = frozenset({
    "success", "successful", "successfully", "completed",
    "complete", "done", "ok", "okay", "passed", "pass",
    "finished", "the", "a", "an", "operation", "task",
    "request", "process", "result", "status", "message",
    "true", "yes", "ready", "available", "active", "enabled",
    "created", "updated", "deleted", "saved", "sent",
    "received", "valid", "correct", "good", "great"})


def generic_equals(value) -> bool:
    """An equals pin made only of generic success words:
    "successfully completed the operation" is a long string
    any stub returns, however exact the pin reads. A value
    carrying a specific token (an id, a name, a number)
    is not generic."""
    if isinstance(value, str):
        words = re.findall(r"[a-z]+", value.lower())
        # A short exact pin (status == "ok") excludes every
        # other status and keeps its credit; only a long
        # generic phrase inflates length into specificity.
        return len(words) >= 2 and len(value) >= 12 and all(
            w in _GENERIC_EQUALS_WORDS for w in words) \
            and not re.search(r"\d", value)
    if isinstance(value, (list, dict)):
        leaves = []

        def collect(item, depth=0):
            if depth > 20:
                leaves.append(item)
            elif isinstance(item, dict):
                for sub in item.values():
                    collect(sub, depth + 1)
            elif isinstance(item, list):
                for sub in item:
                    collect(sub, depth + 1)
            else:
                leaves.append(item)

        collect(value)
        substantive = [leaf for leaf in leaves
                       if isinstance(leaf, str) and leaf]
        return bool(substantive) and all(
            generic_equals(leaf) or (
                re.findall(r"[a-z]+", leaf.lower())
                and all(w in _GENERIC_EQUALS_WORDS for w in
                        re.findall(r"[a-z]+", leaf.lower()))
                and not re.search(r"\d", leaf))
            for leaf in substantive)
    return False


def _equals_points(value) -> float:
    if value is None or isinstance(value, bool):
        return 1.5
    if isinstance(value, (int, float)):
        return 2.0 if value in (0, 1) else 3.5
    if isinstance(value, str):
        if generic_equals(value):
            return 1.5  # a stub's success banner, pinned exactly
        # An exact pin is exact however short: status == "ok" still
        # excludes every other status.
        return _scaled(len(value), [(25, 5.0), (9, 4.5), (3, 4.0),
                                    (1, 3.5)])
    if isinstance(value, (list, dict)):
        # equals {} / [] is the stub default, like equals null:
        # {"a": {"b": {"c": {}}}} is three lines of nothing, and
        # {"x": {}, "y": []} / [0, 0] / {"x": null, "y": null}
        # stacked two stub leaves into a full pin. Count
        # substantive leaves, however nested.
        leaves = []

        def collect(item, depth=0):
            if depth > 20:
                leaves.append(item)
            elif isinstance(item, dict):
                for sub in item.values():
                    collect(sub, depth + 1)
            elif isinstance(item, list):
                for sub in item:
                    collect(sub, depth + 1)
            else:
                leaves.append(item)

        collect(value)
        substantive = [leaf for leaf in leaves
                       if leaf is not None
                       and not isinstance(leaf, bool)
                       and leaf not in (0, 1, "")]
        if not substantive or generic_equals(value):
            return 1.5
        return 5.0 if len(substantive) >= 2 else 3.0
    return 3.0


# sha256 pins of trivial content: pinning the empty file (or
# "hello\n", "{}", "null", ...) proves the stub is exactly the
# stub. Computed, not transcribed, so the list cannot drift.
_TRIVIAL_SHA256 = frozenset(
    hashlib.sha256(text.encode()).hexdigest()
    for text in ("", "\n", "\r\n", "hello", "hello\n",
                 "hello world", "hello world\n", "{}", "{}\n",
                 "[]", "[]\n", "null", "null\n", "ok", "ok\n",
                 "test", "test\n", "0", "0\n", "true", "false",
                 "TODO", "TODO\n", "placeholder", "lorem ipsum",
                 "x", "pass", "pass\n", "passed", "passed\n",
                 "done", "done\n", "success", "success\n",
                 "complete", "complete\n", "completed",
                 "completed\n", "failed", "failed\n", "error",
                 "error\n", "yes", "yes\n", "no", "no\n",
                 "OK", "OK\n",
                 '{"status":"ok"}', '{"status": "ok"}',
                 # Padding: whitespace runs and one repeated
                 # character at round lengths.
                 *(" " * n for n in (1, 10, 100, 1000)),
                 *("\n" * n for n in (2, 10, 100)),
                 *(ch * n for ch in "a0x"
                   for n in (10, 100, 1000))))


def trivial_sha256(value) -> bool:
    return isinstance(value, str) \
        and value.strip().lower() in _TRIVIAL_SHA256


# Archive members any package carries: naming README/LICENSE/
# index.html is not naming the deliverable (stock-header rule,
# applied to member names).
_GENERIC_MEMBERS = {
    "readme", "readme.md", "readme.txt", "readme.rst",
    "license", "license.md", "license.txt", "licence",
    "copying", "notice", "index.html", "index.htm",
    "index.js", "main.py", "main.js", "app.py", "app.js",
    "__init__.py", "setup.py", "package.json", "manifest.json",
    "style.css", "styles.css", "main.css", "app.css",
    "index.css", "index.ts", "main.ts", "app.ts",
    "index.tsx", "main.tsx", "app.tsx",
    ".gitignore", "makefile", "dockerfile", "changelog.md",
    "changelog", "authors", "contributors"}


# Stock entrypoint/readme names are generic in ANY directory:
# dist/index.js, src/main.py and docs/README.md are what every
# package carries, and naming four of them scored like naming
# the deliverable. The same held for a/setup.py,
# b/package.json, c/dockerfile and d/makefile, which scored
# full credit from a subdirectory. app.py/app.js stay
# root-only generic: the scaffold's own archive check names
# dist/app.py as its deliverable, and lint must not flag its
# own scaffold.
_GENERIC_ANYWHERE = _GENERIC_MEMBERS - {"app.py", "app.js"}


def generic_member(name) -> bool:
    parts = [p for p in str(name).replace("\\", "/").split("/")
             if p not in ("", ".")]
    if not parts:
        return False
    # Fold like the archive forbidden gate: a fullwidth
    # README.md, a trailing-space spelling, or a glob/class
    # respelling ("README*.md", "[R]EADME.md") reads as the
    # stock name to a reviewer and scored full credit.
    basename = unicodedata.normalize(
        "NFKC", parts[-1]).casefold().strip()
    basename = re.sub(r"[*?\[\]]", "", basename).rstrip(". ")
    if basename in _GENERIC_ANYWHERE:
        return True
    if len(parts) > 1 and not all(
            set(p) <= {"*", "?"} for p in parts[:-1]):
        return False
    return basename in _GENERIC_MEMBERS


# Column names any table carries: asserting id/name/value/
# date (or c1..c4) is asserting a header exists, not the
# claimed dataset's shape -- the generic-member rule for data.
_GENERIC_COLUMNS = frozenset({
    "id", "name", "value", "date", "time", "type", "status",
    "title", "description", "count", "code", "key", "label",
    "category", "created_at", "updated_at", "timestamp",
    "text", "data", "field", "column", "item", "row",
    "index", "number", "result", "message", "notes",
    "comment", "url", "path", "file", "size"})


def generic_column(name) -> bool:
    text = str(name).strip().lower()
    return text in _GENERIC_COLUMNS or bool(
        re.fullmatch(r"(?:c|col|column|field|f|x|y|v)\d+", text))


def glob_member_factor(pattern) -> float:
    """Archive member credit by literal anchor: an exact name
    is full, an anchored prefix glob (dist/checkout*) half,
    a suffix/dir glob (**/*.js, dist/*) a quarter -- any
    package with a matching suffix anywhere passes those,
    however long the pattern list reads."""
    text = str(pattern)
    # Character classes are globs too: "[a-z][a-z][a-z][a-z].py"
    # carried no '*'/'?' and scored as an exact member name.
    # Both regexes this replaces were quadratic on a bracket
    # run ("[" * 64000 took ~13s): \[[^\]]+\] rescanned to
    # end-of-pattern from every '[', and the literal strip did
    # the same. One pass each, identical verdicts: a class
    # exists iff some ']' closes a '[' at least two positions
    # earlier within its bracket segment, and the literal
    # count only needs to reach the 8-char threshold.
    if "*" not in text and "?" not in text:
        first_bracket = None
        has_class = False
        for index, char in enumerate(text):
            if char == "[" and first_bracket is None:
                first_bracket = index
            elif char == "]":
                if first_bracket is not None \
                        and index - first_bracket >= 2:
                    has_class = True
                    break
                first_bracket = None
        if not has_class:
            return 1.0
    literal = 0
    index, last_close = 0, text.rfind("]")
    while index < len(text) and literal < 8:
        char = text[index]
        if char in "*?":
            index += 1
        elif char == "[" and index < last_close:
            index = text.index("]", index + 1) + 1
        else:
            literal += 1
            index += 1
    return 0.5 if literal >= 8 else 0.25


def _same_path(a, b, base=None) -> bool:
    return isinstance(a, str) and isinstance(b, str) and bool(a) \
        and _path_key(a, base) == _path_key(b, base)


def _self_baseline(check, base=None) -> bool:
    """Baseline is the screenshot itself: diff is 0 by construction."""
    return _same_path(check.get("baseline"), check.get("path"), base)


def _self_diff(check, base=None) -> bool:
    return check.get("type") == "diff" and _same_path(
        check.get("before"), check.get("after"), base)


def _data_url(check) -> bool:
    """A data: URL carries its own body; a needle in it is
    self-fulfilling, like an echo's output needle. A
    screenshot of one carries its own page the same way."""
    url = check.get("url")
    return isinstance(url, str) and url.strip().lower().startswith(
        ("data:", "javascript:", "about:"))


def _url_host(url):
    if not isinstance(url, str):
        return ""
    match = re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://([^/?#]*)",
                     url.strip())
    if not match:
        return ""
    host = match.group(1).rsplit("@", 1)[-1]
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    else:
        host = host.split(":", 1)[0]
    return host.strip().lower().rstrip(".")


def non_web_url(check) -> bool:
    """A url check on a non-http(s) scheme (file:/ftp:/data:):
    validation rejects it, but the raw-dict/MCP surface scored
    it like a served page -- file:///tmp/x.html with a needle
    earned the full url specificity of a deploy. A screenshot
    file: capture is a real local-page shape and is exempt."""
    if check.get("type") != "url":
        return False
    url = check.get("url")
    return not (isinstance(url, str) and re.match(
        r"https?://", url.strip(), re.IGNORECASE))


def reserved_example_url(check) -> bool:
    """example.com/org/net (subdomains included) and *.example
    are reserved stock pages: any needle found there is the
    placeholder page's own text, however specific it reads
    ("illustrative examples in documents" earned full needle
    credit, and journal.example.org slipped past as a
    subdomain)."""
    host = _url_host(check.get("url"))
    return host in ("example.com", "example.org",
                    "example.net") or host.endswith(
                        (".example", ".example.com",
                         ".example.org", ".example.net"))


def size_only_check(check) -> bool:
    """A content check asserting only size/shape counts
    (min_bytes/min_length/pages/rows/member counts) with no
    content assertion a stub cannot satisfy: padding a stub
    to the claimed size passes it. A stock/short needle
    ("Introduction", "ok") beside the padding does not
    unlock it -- it is present in the padded stub too, and
    file+100000 bytes+"Introduction" scored 5 specificity
    where size alone caps at 2."""
    ctype = check.get("type")
    if ctype not in ("file", "text", "document",
                     "data", "archive"):
        return False
    sha = check.get("sha256")
    if isinstance(sha, str) \
            and re.fullmatch(r"[0-9a-fA-F]{64}", sha or "") \
            and not trivial_sha256(sha):
        return False
    if check.get("regex") \
            and _regex_points(check["regex"]) > 1.0:
        return False
    for needle in _needles(check, _POSITIVE_NEEDLE_FIELDS):
        if ctype == "archive":
            # Member names already earn discounted credit by
            # anchor/genericness (round 8 calibration); any
            # member assertion is content here.
            return False
        if _needle_points(needle) > 1.0:
            return False
    if ctype in ("text", "document") and check.get("citations"):
        # Cited URLs must resolve (and quotes must appear on the
        # cited page): a padded stub with dead/fabricated
        # citations fails, so this is content, not size.
        return False
    if ctype == "document" and check.get("consistent_values"):
        # Cross-file value agreement is a content assertion a
        # padded stub cannot satisfy by size alone.
        return False
    if ctype == "document" and check.get("table_data"):
        # Every numeric table cell bound to its data row/column
        # is a content assertion a padded stub cannot satisfy.
        return False
    if ctype == "data" and "equals" in check:
        # A scalar asserted against a live query result is a
        # content assertion, not a size/shape count.
        return False
    if ctype in ("text", "document") and (
            check.get("sections") or check.get("title")
            or check.get("min_tables")
            or check.get("tables_non_empty") is True):
        # Ordered section headings / an exact title / a real
        # table are content assertions a padded stub does not
        # satisfy by size alone.
        return False
    if ctype == "data" and (check.get("columns")
                            or check.get("column_types")
                            or check.get("no_nulls_in")):
        # Generic columns already count a quarter (round 8);
        # shape beside rows is not size-only.
        return False
    return True


def _specificity(check, registry=None, base=None,
                 assessed=None) -> float:
    """Points one check earns for assertions a stub cannot satisfy.
    Capped per check: one check, however stuffed, is one artifact."""
    ctype = check.get("type")
    if registry is None:
        registry = _NeedleRegistry()
    trivial_command = ctype == "command" and (
        assessed if assessed is not None
        else command_assessment(check))["trivial"]
    # A HEAD response has no body: contains needles on it can
    # never pass, so they assert nothing (lint warns too).
    head_url = ctype == "url" and str(
        check.get("method", "GET")).upper() == "HEAD"
    if inline_self_carrying(check):
        # The claim carries its own haystack: contains/equals/
        # regex/min_length over inline text/data pass by
        # construction and prove no artifact exists. A pile of
        # six inline checks scored 60 before this.
        return 0.0
    if size_only_check(check) \
            and check.get("exists") is not False:
        # Padding (round 13): size/shape counts beside only
        # stock/short needles -- the shape lint warns about --
        # earn nothing. A padded stub passes them, so capped
        # credit was still buying strength with bytes. A size
        # floor beside a content check on the same artifact is
        # a truncation guard; the content check earns, this
        # one adds nothing.
        return 0.0
    points = 0.0
    if not trivial_command and not _data_url(check) \
            and not non_web_url(check) and not head_url \
            and not registry._exhausted:
        # An echo's output needle is self-fulfilling. Needles in
        # one check decay after the first two: ten weak words in
        # one self-written file are not ten assertions. Once the
        # registry budget is exhausted every further needle
        # earns 0, so enumerating/sorting thousands more per
        # check is pure denial-of-service surface.
        # Longest first: registry credit is sequential (a needle
        # contained in an already-credited one earns 0), so the
        # author's needle order must not change the score --
        # ["checkout", "checkout total computed"] scored less
        # than the same list reversed.
        needles = sorted(
            _needles(check, _POSITIVE_NEEDLE_FIELDS),
            key=lambda n: len(_visible_text(n)), reverse=True)
        if ctype == "command" and needles:
            prepared = _self_printed_prepared(check)
            needles = [n for n in needles
                       if not self_printed_needle(
                           check, n, prepared)]
        needle_points = sorted(
            (registry.points(check, needle)
             * ((0.25 if generic_member(needle) else 1.0)
                * glob_member_factor(needle)
                if ctype == "archive" else 1.0)
             for needle in needles),
            reverse=True)
        needle_total = sum(value if i < 2 else value / 2
                           for i, value in enumerate(needle_points))
        if ctype == "archive":
            # Member names are labels the packager chose: three
            # long paths in a zip the agent just made are not
            # 12 points of content proof (they maxed the
            # per-check cap alone). Shape/hash bounds below
            # still earn on top. The cap itself scales with
            # the best literal anchor: halving each glob
            # needle still maxed the cap when three were
            # listed, so an all-glob list scored like exact
            # names.
            best_factor = max(
                (glob_member_factor(n) for n in needles),
                default=1.0)
            needle_total = min(4.0 * best_factor, needle_total)
        points += needle_total
    # Absence is weak: an invented forbidden string is absent from
    # every file ever written. A real error banner earns a little.
    # Absence credit caps at two needles; counting all 1000
    # (x 10,000 checks) through _needle_points was unbounded
    # work for a 1-point cap.
    absence = 0
    for needle in _needles(check, ("not_contains",)):
        if _needle_points(needle) > 0:
            absence += 1
            if absence >= 2:
                break
    points += min(1.0, 0.5 * absence)
    sha = check.get("sha256")
    if isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha) \
            and not trivial_sha256(sha):
        points += 5
    if "equals" in check:
        points += _equals_points(check["equals"])
        if isinstance(check.get("key"), str) and "." in check["key"]:
            points += 1
    if check.get("regex"):
        points += _regex_points(check["regex"])
    points += _scaled(check.get("min_bytes"),
                      [(100000, 4.0), (10000, 3.5), (1000, 3.0),
                       (500, 2.5), (100, 1.5), (2, 0.5)])
    points += _scaled(check.get("min_duration"),
                      [(30, 3.0), (10, 2.5), (3, 2.0), (1, 1.0),
                       (0.1, 0.5)])
    min_dur, max_dur = (_num(check.get("min_duration")),
                        _num(check.get("max_duration")))
    if min_dur is not None and max_dur is not None \
            and min_dur > 0 and max_dur <= 4 * min_dur + 30:
        # A bounded window, not just a floor: 0..99999 excludes
        # nothing and earns no window credit.
        points += 1.5
    if ctype == "data" and isinstance(check.get("query"), str):
        # SQLite proof: a query that actually reads tables earns
        # credit; WHERE/JOIN/GROUP BY pin specific state a stub
        # database cannot satisfy by existing.
        query = check["query"].lower()
        if " from " in f" {query} ":
            points += 2.0
            if any(word in query for word in
                   (" where ", " join ", " group by ", " having ")):
                points += 1.5
            if check.get("params"):
                points += 0.5
    points += _scaled(check.get("min_rows"),
                      [(1000, 3.0), (100, 2.5), (10, 2.0), (2, 1.0),
                       (1, 0.5)])
    points += _scaled(check.get("min_pages"),
                      [(10, 3.0), (3, 2.0), (2, 1.0), (1, 0.5)])
    points += _scaled(check.get("min_length"),
                      [(5000, 3.5), (1000, 3.0), (200, 2.0),
                       (50, 1.0), (1, 0.5)])
    if ctype in ("text", "document"):
        # Document completeness: ordered sections earn like
        # needles with decay (stock headings earn little via
        # _needle_points), exact title like a needle, word
        # floor like min_length, placeholder absence like a
        # not_contains gate, tables like data shape.
        sections = check.get("sections")
        if isinstance(sections, list):
            sec_points = sorted(
                (_needle_points(s) for s in sections
                 if isinstance(s, str)), reverse=True)
            points += sum(v if i < 2 else v / 2
                          for i, v in enumerate(sec_points))
            if len(sec_points) >= 2:
                points += 0.5  # order itself is asserted
        if isinstance(check.get("title"), str):
            points += _needle_points(check["title"])
        elif check.get("require_title") is True:
            points += 0.5
        points += _scaled(check.get("min_words"),
                          [(2000, 3.0), (500, 2.5), (200, 2.0),
                           (50, 1.0), (1, 0.5)])
        if check.get("no_placeholders") is True:
            points += 0.5 if check.get(
                "allow_placeholders_in_code") is True else 1.0
        points += _scaled(check.get("min_tables"),
                          [(3, 2.0), (2, 1.5), (1, 1.0)])
        if check.get("tables_non_empty") is True:
            points += 1.0
    # Swarm3: below 65 ("close") a capped fake -- sine under a
    # test pattern caps at 64 -- passes the gate, so the bar
    # earns little until it excludes capped work; >=70 tiers
    # unchanged so anchored claims keep their strength.
    points += _scaled(check.get("min_score"),
                      [(85, 5.0), (70, 4.0), (65, 3.0),
                       (50, 1.0), (1, 0.0)])
    column_points = 0.0
    for field_name in ("columns", "column_types", "no_nulls_in"):
        value = check.get(field_name)
        names = set(value) if isinstance(value, (list, dict)) \
            else set()
        # Generic column names count a quarter: four of them
        # (id/name/value/date, c1..c4) scored like four
        # claimed columns before.
        count = sum(0.25 if generic_column(n) else 1.0
                    for n in names)
        column_points += _scaled(count, [(4, 2.0), (2, 1.5),
                                         (1, 0.5)])
    if ctype == "data" and (_num(check.get("min_rows")) or 0) < 10:
        # Shape without rows: a header plus one fabricated row
        # satisfies 20 typed non-null columns. Column labels
        # are author-chosen like archive member names; they
        # earn in full only once real row volume backs them.
        column_points = min(column_points, 2.0)
    elif ctype == "data":
        # The same columns restated as columns + column_types +
        # no_nulls_in are overlapping assertions about one
        # header, not three independent ones: cap the shape
        # total however it is split across the three fields.
        column_points = min(column_points, 4.0)
    points += column_points
    if ctype in ("image", "screenshot", "video"):
        points += _dimension_points(check)
    if ctype == "image" and isinstance(check.get("chart"), dict):
        # Measured bars against claimed values: more bars and
        # a tighter tolerance assert more; a spec with title
        # verifies the words, a truncated axis asserts less.
        chart = check["chart"]
        series = chart.get("series")
        bars = len(series) if isinstance(series, list) else 3
        points += _scaled(bars, [(8, 3.0), (5, 2.5),
                                 (3, 2.0), (2, 1.5)])
        tolerance = _num(chart.get("tolerance"))
        if tolerance is None:
            tolerance = 0.08
        points += _scaled(-tolerance,
                          [(-0.03, 1.5), (-0.08, 1.0),
                           (-0.15, 0.5)])
        if chart.get("data"):
            points += 0.5  # values read from the data file
        if chart.get("spec"):
            points += 1.0
            if chart.get("title"):
                points += 0.5
        if chart.get("scale"):
            points += 0.5  # scale choice declared, not implied
            if chart.get("scale") == "log" \
                    and chart.get("scale_label"):
                points += 0.5  # disclosed log axis
        if chart.get("value_labels") is True:
            points += 1.0  # tiny bars carry readable numbers
        points += _scaled(chart.get("min_bar_px"),
                          [(24, 1.0), (12, 0.5), (4, 0.25)])
        points += _scaled(chart.get("min_label_px"),
                          [(12, 1.0), (10, 0.5), (8, 0.25)])
        if chart.get("order") in ("descending", "ascending"):
            points += 0.5
        if chart.get("baseline") \
                and chart.get("scale") != "log":
            points = max(0.0, points - 1.0)
    points += _scaled(check.get("min_stdev"),
                      [(15, 2.0), (5, 1.0), (1, 0.5)])
    if ctype in ("image", "screenshot"):
        # Visual QA bounds assert layout quality, not just that
        # pixels exist: clipped labels, unreadable contrast and
        # mostly-blank canvases each excluded earn credit, capped
        # so stacking all five cannot outscore a baseline diff.
        qa_points = 0.0
        if check.get("no_edge_clipping") is True:
            qa_points += 1.5
        if check.get("no_label_collisions") is True:
            qa_points += 1.5
        if check.get("no_subtitle_intrusion") is True:
            qa_points += 1.0
        qa_points += _scaled(check.get("safe_margin_px"),
                             [(24, 1.5), (12, 1.0), (4, 0.5)])
        qa_points += _scaled(check.get("min_contrast_ratio"),
                             [(4.5, 2.0), (3.0, 1.0), (1.5, 0.5)])
        qa_points += _scaled(check.get("min_color_diversity"),
                             [(32, 1.5), (8, 1.0), (2, 0.5)])
        blank_cap = _num(check.get("max_blank_region_ratio"))
        if blank_cap is not None:
            qa_points += _scaled(1 - blank_cap,
                                 [(0.5, 1.5), (0.2, 1.0),
                                  (0.05, 0.5)])
        # Composition fit: tight empty-band caps exclude the
        # dead-bottom / off-to-one-side screenshot. The general
        # cap earns most; side-specific caps earn less each and
        # the QA cap still bounds stacking.
        band_cap = _num(check.get("max_empty_band_ratio"))
        if band_cap is not None:
            qa_points += _scaled(1 - band_cap,
                                 [(0.85, 1.5), (0.75, 1.0),
                                  (0.6, 0.5)])
        for _field in ("max_empty_top_ratio",
                       "max_empty_bottom_ratio",
                       "max_empty_left_ratio",
                       "max_empty_right_ratio"):
            side_cap = _num(check.get(_field))
            if side_cap is not None:
                qa_points += 0.5 * _scaled(
                    1 - side_cap,
                    [(0.85, 1.0), (0.75, 0.75), (0.6, 0.5)])
        # Aesthetic richness floors: plain/garish/tiny/flat
        # pictures excluded, capped with the rest of visual QA.
        qa_points += _scaled(check.get("min_palette_hues"),
                             [(3, 1.0), (2, 0.5)])
        qa_points += _scaled(check.get("min_palette_harmony"),
                             [(0.5, 1.0), (0.3, 0.5)])
        qa_points += _scaled(check.get("min_subject_coverage"),
                             [(0.08, 0.75), (0.02, 0.5)])
        qa_points += _scaled(check.get("min_composition_balance"),
                             [(0.7, 0.75), (0.5, 0.5)])
        qa_points += _scaled(check.get("min_hierarchy_layers"),
                             [(5, 0.75), (3, 0.5)])
        qa_points += _scaled(check.get("min_gradient_texture"),
                             [(0.1, 0.75), (0.02, 0.5)])
        interior_cap = _num(
            check.get("max_interior_empty_region_ratio"))
        if interior_cap is not None:
            qa_points += _scaled(1 - interior_cap,
                                 [(0.9, 1.0), (0.8, 0.75),
                                  (0.65, 0.5)])
        points += min(5.5, qa_points)
    if ctype in ("video", "video-score"):
        aesthetic_points = 0.0
        aesthetic_points += _scaled(
            check.get("min_palette_hues"), [(3, 0.75), (2, 0.5)])
        aesthetic_points += _scaled(
            check.get("min_palette_harmony"),
            [(0.5, 0.75), (0.3, 0.5)])
        aesthetic_points += _scaled(
            check.get("min_subject_coverage"),
            [(0.08, 0.5), (0.02, 0.25)])
        aesthetic_points += _scaled(
            check.get("min_composition_balance"),
            [(0.7, 0.5), (0.5, 0.25)])
        aesthetic_points += _scaled(
            check.get("min_hierarchy_layers"), [(5, 0.5), (3, 0.25)])
        aesthetic_points += _scaled(
            check.get("min_gradient_texture"),
            [(0.1, 0.5), (0.02, 0.25)])
        points += min(2.5, aesthetic_points)
    if ctype == "video":
        if check.get("not_static") is True:
            points += 1  # frozen-frame loop excluded
        if check.get("has_audio"):
            points += 1
        if check.get("aspect_ratio"):
            points += 1.5
        points += _scaled(check.get("min_fps"),
                          [(24, 1.0), (12, 0.5)])
        for field_name in ("video_codec", "audio_codec"):
            if check.get(field_name):
                points += 1
    if ctype == "screenshot":
        url = check.get("url")
        if check.get("expect_status") is not None and isinstance(
                url, str) and url.strip().lower().startswith(
                ("http://", "https://")):
            # No url / file: url: nothing probes a status
            # (validation rejects it; a raw dict must not earn
            # specificity for an unprobed assertion).
            points += 0.5
        if check.get("baseline") and not _self_baseline(check, base) and \
                _num(check.get("max_mean_diff")) is not None:
            points += _scaled(255 - check["max_mean_diff"],
                              [(240, 3.0), (200, 2.0), (100, 1.0)])
        # UI probe: responsive viewports + rendered-DOM assertions
        # are specificity a blank/wrong page cannot fake cheaply.
        _viewports = check.get("viewports")
        if isinstance(_viewports, list) and url:
            points += min(2.0, max(0, len(_viewports) - 1) * 1.0)
            if any(isinstance(v, dict)
                   and isinstance(v.get("width"), int)
                   and v["width"] <= 600 for v in _viewports):
                points += 0.5  # a real mobile width, not two desktops
        _require = check.get("require_text")
        if isinstance(_require, list) and url:
            points += _scaled(len(_require),
                              [(4, 2.0), (2, 1.5), (1, 1.0)])
        if url:
            points += 0.75 * sum(
                1 for f in ("no_console_errors",
                            "no_horizontal_overflow",
                            "no_clipped_elements", "no_overlap")
                if check.get(f) is True)
        if check.get("baseline") and not _self_baseline(check, base) and \
                _num(check.get("max_changed_fraction")) is not None:
            points += _scaled(
                1 - check["max_changed_fraction"],
                [(0.99, 2.0), (0.95, 1.5), (0.5, 0.5)])
        if _data_url(check):
            # Dimensions of a self-carried page assert the
            # viewport the claimant chose, not a served page.
            points = min(points, 0.5)
        if reserved_example_url(check):
            points = min(points, 2.0)
    if ctype == "url":
        # Exact final-response header values are assertions a stub
        # 200 cannot satisfy by accident; absence is weaker.
        expect_headers = check.get("expect_headers")
        if isinstance(expect_headers, dict):
            # Stock server headers (server/date/content-type...)
            # count a quarter: four of them outscored one
            # deploy-specific header before.
            effective = sum(
                0.25 if generic_header(k) else 1.0
                for k in {str(k).lower() for k in expect_headers})
            points += _scaled(
                effective, [(4, 2.0), (2, 1.5), (1, 1.0),
                            (0.25, 0.5)])
        absent_headers = check.get("not_expect_headers")
        if isinstance(absent_headers, list) and absent_headers:
            points += 0.5
        # JSON body assertions: exact equals pins earn like json
        # equals, contains/type/exists less; decay after the
        # first two so enumerating fields cannot stack to cap.
        assertions = check.get("json_assertions")
        if isinstance(assertions, list) and not head_url:
            scored = []
            for entry in assertions:
                if not isinstance(entry, dict):
                    continue
                value_points = 0.0
                if "equals" in entry:
                    value_points = max(
                        value_points,
                        min(4.0, _equals_points(entry["equals"])))
                if "contains" in entry:
                    value_points = max(value_points, 1.5)
                if entry.get("type") in (
                        "string", "number", "integer", "boolean",
                        "object", "array", "null"):
                    value_points = max(value_points, 1.0)
                if entry.get("exists") is True:
                    value_points = max(value_points, 0.5)
                if entry.get("exists") is False:
                    value_points = max(value_points, 0.5)
                if isinstance(entry.get("path"), str) \
                        and "." in entry["path"]:
                    value_points += 0.5
                scored.append(value_points)
            scored.sort(reverse=True)
            points += sum(v if i < 2 else v / 2
                          for i, v in enumerate(scored))
    if ctype in ("text", "document") and check.get("citations"):
        # Citation proof: reachable links alone are weak (a live
        # homepage proves nothing about the claim), a higher min
        # is a little stronger, and a quote pinned to its cited
        # page earns needle credit like a contains needle --
        # decaying after the first two so enumerating quotes
        # cannot stack to cap. Reserved example hosts earn
        # nothing: their placeholder text is stock.
        raw = check["citations"]
        config = raw if isinstance(raw, dict) else {}
        minimum = config.get("min", 1)
        if isinstance(minimum, int) \
                and not isinstance(minimum, bool) and minimum >= 1:
            points += _scaled(minimum, [(5, 2.5), (3, 2.0),
                                        (1, 1.5)])
        quotes = config.get("quotes")
        if isinstance(quotes, list):
            quote_points = []
            for entry in quotes:
                if not isinstance(entry, dict) \
                        or not isinstance(entry.get("quote"), str):
                    continue
                if reserved_example_url(
                        {"url": entry.get("url")}):
                    continue
                quote_points.append(min(
                    3.0, _needle_points(entry["quote"])))
            quote_points.sort(reverse=True)
            points += sum(v if i < 2 else v / 2
                          for i, v in enumerate(quote_points))
    if ctype == "document":
        # Cross-file consistency: each entry pins one named
        # value across the document plus its files; more
        # sources and an expected-value pin earn more, decay
        # after the first two entries.
        entries = check.get("consistent_values")
        if isinstance(entries, list):
            scored = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                files = entry.get("files")
                sources = 1 + (len(files)
                               if isinstance(files, list) else 0)
                value_points = 2.0 + min(
                    1.5, 0.5 * max(0, sources - 2))
                if "value" in entry:
                    value_points += 1.0
                if entry.get("pattern"):
                    value_points += 0.5
                scored.append(value_points)
            scored.sort(reverse=True)
            points += sum(v if i < 2 else v / 2
                          for i, v in enumerate(scored))
        # Table-data consistency: each entry binds every numeric
        # cell of a table to its dataset; explicit column mapping
        # and exact/tight rounding earn more, a partial table or
        # loose relative tolerance less. Decay after two entries.
        entries = check.get("table_data")
        if isinstance(entries, list):
            scored = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                value_points = 3.5
                if isinstance(entry.get("columns"), dict):
                    value_points += min(
                        1.5, 0.5 * len(entry["columns"]))
                relative = entry.get("relative_tolerance")
                if isinstance(relative, (int, float)) \
                        and not isinstance(relative, bool) \
                        and relative > 0.05:
                    value_points -= 1.0
                if entry.get("allow_subset") is True:
                    value_points -= 0.5
                scored.append(max(1.0, value_points))
            scored.sort(reverse=True)
            points += sum(v if i < 2 else v / 2
                          for i, v in enumerate(scored))
    if ctype == "diff" and not _self_diff(check, base):
        max_diff = _num(check.get("max_mean_diff"))
        if max_diff is None and check.get("min_mean_diff") is None \
                and check.get("min_changed_fraction") is None:
            # The runner's default match bound applies whenever
            # no min bound is present, max_changed_fraction
            # included.
            max_diff = 2.0
        if max_diff is not None:
            points += _scaled(255 - max_diff,
                              [(250, 4.0), (240, 3.0), (200, 2.0),
                               (100, 1.0)])
        points += _scaled(check.get("min_mean_diff"),
                          [(20, 3.0), (5, 2.0), (1, 1.0)])
        if _num(check.get("max_changed_fraction")) is not None:
            points += _scaled(
                1 - check["max_changed_fraction"],
                [(0.99, 2.0), (0.95, 1.5), (0.5, 0.5)])
        points += _scaled(check.get("min_changed_fraction"),
                          [(0.2, 2.0), (0.05, 1.5), (0.01, 0.5)])
        if check.get("same_dimensions") is not None:
            points += 1
    if ctype == "audio":
        if check.get("not_silent"):
            points += 1
        trivial_bounds = set(_trivial_audio_bounds(check))
        loose_bound_points = 0.0
        for field_name in ("min_lufs", "max_lufs", "max_true_peak_db",
                           "max_dc_offset", "max_clipped_ratio",
                           "max_events_per_second", "min_silence_ratio",
                           "max_silence_ratio", "max_end_spike_db",
                           "max_tail_slope_db_per_second",
                           "min_motion_correlation"):
            if _num(check.get(field_name)) is not None \
                    and field_name not in trivial_bounds:
                # Graded by tightness: a bound just inside the
                # trivial line earns a quarter of a tight one.
                fraction = audio_bound_fraction(
                    field_name, check[field_name])
                bound_points = (1.5 if field_name in (
                    "min_lufs", "max_lufs") else 1.0) * fraction
                if fraction < 1.0:
                    # Eleven half/quarter-credit bounds stacked
                    # to the per-check cap beside duration and
                    # format pins: loose bounds cap in
                    # aggregate, tight ones still earn in full.
                    loose_bound_points += bound_points
                else:
                    points += bound_points
        points += min(1.5, loose_bound_points)
        for field_name in ("audio_codec", "channels", "sample_rate"):
            if check.get(field_name):
                points += 0.5
    if ctype == "archive":
        # Member globs already earn needle credit above; the shape
        # bounds earn a little more. A bare archive (any non-empty
        # safe package) earns ~nothing, like bare existence.
        points += _scaled(check.get("min_members"),
                          [(10, 2.0), (3, 1.0), (2, 0.5)])
        max_members = _num(check.get("max_members"))
        if max_members is not None:
            points += 1.0 if max_members <= 1000 else \
                0.5 if max_members <= 10000 else 0.0
        max_total = _num(check.get("max_total_bytes"))
        if max_total is not None and max_total <= 1024 ** 3:
            # Past the 1GiB verification cap the bound can never
            # bind (the cap FAILs first): no specificity credit.
            points += 0.5
        if check.get("format"):
            points += 0.5
    if ctype == "git":
        git_points = 0.0
        if check.get("clean"):
            git_points += 2
        if check.get("branch"):
            git_points += 1.5
        commit = check.get("contains_commit")
        pinned = isinstance(commit, str) \
            and len(commit.strip()) >= 7 \
            and not _placeholder_search(commit)
        if pinned:
            git_points += 3
        changed = _num(check.get("changed_files_max"))
        if changed is not None:
            git_points += 1.5 if changed <= 10 else \
                0.5 if changed <= 1000 else 0.0
        guard = check.get("test_guard")
        if guard is True or isinstance(guard, dict):
            # Opting into the test-weakening guard is real
            # specificity: zero allowances earn most, declared
            # allowances (with the required reason) earn less --
            # the escape hatch is visible, not free. A malformed
            # guard earns nothing (validation rejects it anyway).
            allowances = guard if isinstance(guard, dict) else {}
            known = {"base", "allow_test_deletions",
                      "allow_assertion_drop_pct",
                      "allow_skips_added", "allow_test_count_drop",
                      "reason"}
            loosened = bool(
                allowances.get("allow_test_deletions")
                or (_num(allowances.get(
                    "allow_assertion_drop_pct")) or 0) > 0
                or (_num(allowances.get("allow_skips_added"))
                    or 0) > 0
                or (_num(allowances.get("allow_test_count_drop"))
                    or 0) > 0)
            if set(allowances) <= known and (
                    not loosened or allowances.get("reason")):
                git_points += 1.0 if loosened else 2.5
                base = allowances.get("base")
                if isinstance(base, str) \
                        and len(base.strip()) >= 7 \
                        and not _placeholder_search(base):
                    # An explicit guard base anchors the diff
                    # like a pinned commit.
                    pinned = True
        if check.get("clean") is False:
            # A dirty tree is the opposite of committed proof:
            # branch + pin + changed bound beside it cap like
            # an unpinned repo, however exact the pin reads.
            git_points = min(git_points, 4.0)
        if not pinned:
            # Clean + branch + no changes is one trivial state
            # (an empty repo on main satisfies all three), not
            # three assertions stacking to 5. A pinned commit
            # is the part an empty repo cannot fake.
            git_points = min(git_points, 3.5)
        points += git_points
    if ctype == "url":
        if check.get("contains") and not _data_url(check) \
                and not non_web_url(check):
            points += 1  # status + right page, not just any 200
        if check.get("expect_status") not in (None, 200) \
                and not _data_url(check) \
                and not non_web_url(check):
            points += 0.5
        if non_web_url(check):
            # file:/ftp: is cat with a scheme: boilerplate
            # credit at most, like a data: URL.
            points = min(points, 0.5)
        elif reserved_example_url(check):
            # The reserved placeholder page's own text is
            # stock furniture however specific the needle.
            points = min(points, 2.0)
    if ctype == "command":
        tests = _num(check.get("min_tests_passed"))
        bounds_bonus = (assessed if assessed is not None
                        else command_assessment(check))[
                            "bounds_bonus"]
        if tests is not None and not trivial_command \
                and bounds_bonus:
            points += 3 if tests >= 10 else 2 if tests >= 2 else 0.5
        skipped = _num(check.get("max_tests_skipped"))
        if skipped is not None and tests is not None \
                and bounds_bonus \
                and not (skipped > 10 and skipped > tests):
            # A skipped bound wider than the passed bound
            # (99999 against 20) excludes nothing and earns
            # nothing; lint names the same shape.
            points += 1
    if check.get("exists") is False:
        points += 1
    if ctype == "audio" and check.get("not_silent") is False:
        # Silence allowed and no loudness floor to exclude it:
        # duration/codec/channels on a silent track are spec
        # assertions about nothing audible. A binding
        # min_lufs excludes silence on its own and keeps
        # full credit.
        floor = _num(check.get("min_lufs"))
        if floor is None or floor < -45:
            points = min(points, 2.5)
    if ctype == "video" and check.get("not_static") is not True:
        # A frozen stock clip matches every platform spec
        # (dims/duration/codecs/aspect/fps/has_audio stacked
        # to the 12 cap) without moving. Without not_static
        # the stack caps at 9; a plain dims+duration claim
        # (the demo/junk shape, ~8.5) is untouched.
        points = min(points, 9.0)
    if _check_discounted(check):
        # Installed dependencies / caches (present in any
        # scaffold, written by someone else) and fixture/
        # snapshot expected data (written by the claimant as
        # test input, not the deliverable). Quarter credit.
        points *= 0.25
    return min(12.0, points)


def _freshness_points(age) -> float:
    """A freshness window is only as good as it is narrow: an hour
    excludes recycling, a decade excludes nothing."""
    number = _num(age)
    if number is None or number < 0:
        return 0.0
    return _scaled(-number, [(-86400, 10.0), (-7 * 86400, 8.0),
                             (-30 * 86400, 5.0), (-90 * 86400, 2.0)])


def _visual_quality(check, base=None) -> float:
    quality = _visual_quality_raw(check, base)
    if quality and _check_discounted(check):
        # A stock image shipped inside a dependency (or a
        # snapshot fixture) proves the package installed / the
        # fixture was written, not that the claimed picture
        # was produced.
        return min(quality, 3.0)
    return quality


def _visual_quality_raw(check, base=None) -> float:
    """How much one visual check actually proves about the picture."""
    ctype = check.get("type")
    if ctype in ("image", "screenshot"):
        # Existence + not-blank is a start, not proof of the right
        # picture: most of the credit rides on asserted dimensions
        # (below) or a baseline diff. A dimension-free image any
        # stock photo satisfies earns about half of a real export.
        quality = 5.0
        if check.get("not_blank") is not False:
            quality += 1.5
        if check.get("no_edge_clipping") is True or \
                (_num(check.get("safe_margin_px")) or 0) >= 8:
            quality += 1.0  # clipped labels/content excluded
        if check.get("no_label_collisions") is True:
            quality += 0.5  # labels over labels/subject excluded
        if (_num(check.get("min_contrast_ratio")) or 0) >= 3.0:
            quality += 0.5  # unreadable pale labels excluded
        if check.get("url") and (
                isinstance(check.get("viewports"), list)
                and len(check["viewports"]) > 1
                or check.get("require_text")
                or any(check.get(f) is True for f in (
                    "no_console_errors", "no_horizontal_overflow",
                    "no_clipped_elements", "no_overlap"))):
            quality += 2.0  # rendered-DOM proof, not just pixels
        if check.get("baseline") and not _self_baseline(check, base):
            # The bonus rides on a bound that actually binds:
            # max_mean_diff defaults to 2.0 in the runner, but
            # an explicit 255 / changed-fraction 1.0 pair
            # matches almost any page and earned the same
            # bonus as a real regression bound.
            mean_bound = _num(check.get("max_mean_diff"))
            if mean_bound is None:
                mean_bound = 2.0
            changed_bound = _num(check.get("max_changed_fraction"))
            if mean_bound < 50 or (changed_bound is not None
                                   and changed_bound < 0.5):
                quality += 2.5  # compared against the approved picture
    elif ctype == "video":
        quality = 6.5  # includes the extracted-frame not-black test
        if check.get("not_static") is True:
            quality += 1.0  # sampled frames must actually change
        elif check.get("not_static") is False:
            # Explicitly frozen-frame-allowed: cap like a
            # short clip below, whatever the dimensions say.
            # (Absent stays neutral: motion was not claimed.)
            quality = min(quality, 7.5)
    elif ctype == "diff":
        if _self_diff(check, base):
            return 3.0  # a picture always matches itself
        max_diff = _num(check.get("max_mean_diff"))
        min_diff = _num(check.get("min_mean_diff"))
        max_changed = _num(check.get("max_changed_fraction"))
        min_changed = _num(check.get("min_changed_fraction"))
        if max_diff is None and min_diff is None \
                and min_changed is None:
            max_diff = 2.0  # the runner's default match bound
        # Full quality only for a bound that binds: a
        # min_changed_fraction of 0.001 (one pixel in a
        # thousand) or max_mean_diff 50 with changed 0.9
        # earned the same 8 as a real match/change bound.
        if (max_diff is not None and max_diff <= 15) or \
                (min_diff is not None and min_diff >= 5) or \
                (max_changed is not None and max_changed < 0.5) or \
                (min_changed is not None and min_changed >= 0.05):
            # min_changed_fraction 0.01 (one pixel in a
            # hundred, a cursor blink) earned full quality;
            # a visible-change claim moves percent, and the
            # 1-5% band earns the loose-bound tier below.
            quality = 8.0
        elif max_diff is not None or min_diff is not None \
                or max_changed is not None \
                or min_changed is not None:
            quality = 5.0
        else:
            quality = 3.0
        if check.get("same_dimensions") is not None:
            quality += 1
        return quality
    elif ctype == "video-score":
        # Swarm3: min_score <65 lets capped fakes (64) pass;
        # quality drops there, >=70 unchanged.
        return _scaled(check.get("min_score"),
                       [(70, 8.0), (65, 6.0), (50, 3.0),
                        (1, 1.0)])
    else:
        return 0.0
    dims = max([_num(check.get(f)) or 0 for f in
                ("width", "height", "min_width", "min_height")])
    quality += _scaled(dims, [(640, 7.0), (320, 5.5), (160, 4.0),
                              (64, 2.0), (2, 0.5)])
    if 0 < dims <= 64:
        # Asserting 1x1 is worse than asserting nothing: it proves
        # the author pinned a thumbnail, not the export.
        quality = min(quality, 5.0)
    width, height = _asserted_dims(check)
    if width is not None and height is not None \
            and min(width, height) <= 64 < max(width, height):
        # A 10000x1 strip at "full resolution": one real
        # dimension and a sliver is a thumbnail, not an export.
        quality = min(quality, 5.0)
    if ctype == "screenshot" and _data_url(check):
        # A screenshot of a data: URL renders the page the
        # claim itself carries, at the size it chose.
        quality = min(quality, 3.0)
    if ctype == "screenshot" and reserved_example_url(check):
        # The reserved placeholder page at full dimensions
        # is a stock picture, not the claimed page.
        quality = min(quality, 6.0)
    if ctype == "screenshot" and check.get("path") \
            and not check.get("url") \
            and not check.get("baseline"):
        # Path-only screenshot: nothing binds the file to the
        # claimed page -- a screenshot of a different page, or
        # any pretty stock image at the claimed dimensions,
        # earned the same visual quality as a live capture.
        # A url capture binds by construction and a baseline
        # binds against the approved picture; an unbound file
        # caps below both.
        quality = min(quality, 9.0)
    if ctype == "video" and check.get("not_static") is False:
        quality = min(quality, 7.5)
    if ctype in ("image", "screenshot") and (
            check.get("not_blank") is False
            or (_num(check.get("min_stdev")) is not None
                and _num(check.get("min_stdev")) < 2.0)):
        # Blank allowed (or a min_stdev under the validation
        # floor, raw-dict surface): a solid-colour export at
        # full dimensions passes, so visual quality caps at
        # thumbnail level however large it is. A tight
        # baseline still compares against the approved
        # picture, so it keeps a little more.
        mean_bound = _num(check.get("max_mean_diff"))
        tight_baseline = bool(
            check.get("baseline")
            and not _self_baseline(check, base)
            and (mean_bound is None or mean_bound < 50))
        quality = min(quality, 9.0 if tight_baseline else 6.0)
    if ctype == "video" and (_num(check.get("min_duration"))
                             or 0) < 2:
        # Full-resolution dimensions on a clip with no (or a
        # 1s) duration floor: a one-second render earns the
        # visual credit of the claimed film.
        quality = min(quality, 7.5)
    return min(13.5, quality)


# ------------------------------------------- claim-term coverage --
# The agent marking its own homework: every component above
# scores how hard the CHECKS are to fake, none asks whether the
# checks are about the CLAIMED work. A strong generic suite
# (pytest count + a specific needle in an unrelated file +
# freshness) scored 81/strong for "password reset email with
# expiry token and rate limiting" while no assertion mentioned
# any of it. Deterministic guard: salient terms from task+claim
# must appear in the assertion corpus -- paths, positive
# needles, equals values, urls, sections, columns, members, a
# non-trivial command line. Check NAMES do not count (a label
# the claimant writes), absence needles do not count (asserting
# "password" is absent is not proof it works), echo/trivial/
# masked/negated commands, inline self-carrying text, data:
# URLs and vendored/fixture/self-referential artifacts do not
# count. Near-zero coverage caps the score at moderate (74):
# the PASS still stands, it just cannot read as strong proof
# of work nothing checked. Paraphrase is the false-positive
# risk, so the bar is deliberately low (>=4 salient terms and
# under a quarter covered) and stemming plus a small synonym
# map absorb the common respellings (login/auth/session,
# email/mail, limiting/limit).
_CLAIM_STOPWORDS = frozenset("""
the and for with that this from into when then than have has had
will would should must can cannot could shall may might not all
any each every per via using use used uses make made making add
added adding implement implemented implementation fix fixed
fixing build built building create created creating update
updated updating change changed changing work works working done
complete completed feature task claim check checks test tests
testing pass passes passed passing proof prove proves proved
file files code real really new now also support supports
supported ensure ensures verify verified verifying run runs
running output result results value values content data system
app application service page pages user users account accounts
thing things way ways one two first second get gets set sets
put show shows shown include includes including based need needs
needed want wants like just only over under after before during
without within across about above below between through against
their there these those they them then what which while where
been being were was are is be to of in on at by as it its an a
or if so no yes do does did done how why who whom your yours our
ours his her hers he she we you i me my mine
realistic filled entry stream spec duration range score serves
served claimed fields field error errors status saved length
title titles sections section extracted columns column types
type rows row summary recount agree agrees matching match
matches exact exactly least most more less much many few
properly correctly successfully success successful final
version versions release ready ship shipped deliver delivered
handle handles handling handled allow allows allowed prevent
prevents prevented improve improves improved improvement
refactor cleanup clean polish tweak adjust adjusted
here blank placeholder placeholders source sources fail fails
failed failure recheck free empty stale fresh freshness visual
render renders rendered live deployed deployment correct
incorrect valid invalid broken missing present absent exists
existence actual actually itself own independent independently
evidence receipt verdict strength strong weak moderate
excellent gate lint interrogate showproof behaviour behavior
input inputs whole entire full fully named naming names name
hour hours day days week weeks second seconds minute minutes
percent percentage non only just also still already yet ever
never always often sometimes now then once twice again
distinct inside within without across around behind front
contains expect expected require required requires min max
minimum maximum threshold bound bounds ratio fraction count
counts total amount number numbers coverage static
helper helpers define defines defined defining definition
unit units call calls calling called return returns returning
returned compute computes computed calculate calculates
function functions method methods class classes module modules
variable variables parameter parameters argument arguments
pinned near far plus says said intact shared suite
""".split())
# Short terms that are still the claimed work ("add JWT auth"
# is not generic because jwt is three letters).
_CLAIM_SHORT_TERMS = frozenset({
    "api", "css", "sql", "jwt", "otp", "pdf", "csv", "url",
    "dns", "tls", "ssh", "xml", "svg", "png", "mp4", "gif",
    "ios", "sdk", "cli", "gpu", "cpu", "ram", "sso", "oauth",
    "sms", "qr", "ai", "ml", "ui", "ux"})
_CLAIM_SYNONYMS = {}
for _group in (
        ("login", "signin", "auth", "authentication", "session",
         "logout", "signout", "authenticated", "authenticating"),
        ("password", "passwd", "passphrase"),
        ("email", "mail", "smtp", "inbox"),
        ("delete", "remove", "destroy", "erase"),
        ("image", "picture", "photo", "screenshot", "thumbnail"),
        ("video", "movie", "clip", "film", "animation",
         "animated"),
        ("package", "release", "bundle", "archive", "zip",
         "tarball"),
        ("audible", "silent", "silence", "sound", "audio",
         "narration", "voice", "music"),
        ("vertical", "portrait", "landscape", "horizontal",
         "aspect"),
        ("loudness", "lufs", "volume"),
        ("payment", "checkout", "billing", "invoice"),
        ("search", "query", "filtering"),
        ("expiry", "expire", "expired", "expiration"),
        ("limit", "limiting", "throttle", "throttling",
         "ratelimit"),
        ("upload", "uploaded", "uploading"),
        ("download", "downloaded", "downloading"),
        ("notification", "notify", "alert", "alerts", "notified"),
        ("database", "db", "postgres", "postgresql", "mysql",
         "sqlite"),
        ("cache", "caching", "cached"),
        ("encrypt", "encryption", "encrypted", "decrypt"),
        ("permission", "permissions", "authorization",
         "authorisation", "role", "roles", "authorized",
         "authorised"),
        ("cart", "basket"),
        ("order", "orders", "ordering"),
        ("report", "reports", "reporting"),
        ("chart", "graph", "plot"),
        ("document", "doc", "docs", "documentation"),
        ("website", "site", "homepage", "webpage"),
        ("mobile", "phone", "android"),
        ("desktop", "windows", "macos", "linux"),
        ("child", "children"),
        ("person", "people"),
        ("index", "indices"),
        ("matrix", "matrices"),
        ("analysis", "analyses"),
        ("lens", "lenses"),
):
    for _word in _group:
        _CLAIM_SYNONYMS[_word] = _group[0]
del _group, _word


def _claim_stem_raw(word: str) -> str:
    """Suffix stem without the synonym map. Plural first, then
    -ing/-ed, then a trailing -e/-y fold, so the spellings a
    claim and a check naturally use land together: messages/
    message, images/image, archives/archive, cookies/cookie,
    policies/policy, settings/setting, deleting/delete,
    expiring/expire. The old one-suffix stem split every one
    of those pairs (messages->messag vs message), so a plural
    claim term read uncovered beside its singular check, and
    plural stopwords (services, features, files) inflated the
    salient denominator instead of dropping out."""
    stem = word
    if len(stem) > 4 and stem.endswith("ies"):
        stem = stem[:-3] + "i"
    elif len(stem) > 4 and stem.endswith("es") and (
            stem[-3] in "sxz" or stem.endswith(("ches", "shes"))):
        stem = stem[:-2]
    elif len(stem) > 3 and stem.endswith("s") \
            and not stem.endswith(("ss", "us", "is", "as")):
        stem = stem[:-1]
    if len(stem) > 6 and stem.endswith("ing"):
        stem = stem[:-3]
        if len(stem) > 3 and stem[-1] == stem[-2]:
            stem = stem[:-1]
    elif len(stem) > 5 and stem.endswith("ed"):
        stem = stem[:-2]
        if len(stem) > 3 and stem[-1] == stem[-2]:
            stem = stem[:-1]
    if len(stem) > 3 and stem.endswith("e"):
        stem = stem[:-1]
    elif len(stem) > 3 and stem.endswith("y") \
            and stem[-2] not in "aeiou":
        stem = stem[:-1] + "i"
    return stem


# Synonym words by their stem too: expiring stems to "expir",
# which is expire's stem, so it joins the expiry group without
# listing every inflection; archives -> archive -> package.
_CLAIM_SYNONYM_STEMS = {}
for _word, _head in _CLAIM_SYNONYMS.items():
    _CLAIM_SYNONYM_STEMS.setdefault(
        _claim_stem_raw(_word), _head)
del _word, _head
# Stems that are different common words, not inflections:
# windows->window and site->sit must not let a needle saying
# "window"/"sit" cover a desktop/website claim (the synonym
# spellings themselves still match directly).
_CLAIM_SYNONYM_STEMS.pop("window", None)
_CLAIM_SYNONYM_STEMS.pop("sit", None)


def _claim_stem(word: str) -> str:
    if word in _CLAIM_SYNONYMS:
        return _CLAIM_SYNONYMS[word]
    stem = _claim_stem_raw(word)
    if stem in _CLAIM_SYNONYMS:
        return _CLAIM_SYNONYMS[stem]
    return _CLAIM_SYNONYM_STEMS.get(stem, stem)


# Stopwords by stem too: "services"/"features"/"pages" stem to
# the stopword's stem and must drop out like the singular.
_CLAIM_STOPWORD_STEMS = frozenset(
    _claim_stem_raw(w) for w in _CLAIM_STOPWORDS)


def _claim_tokens(text: str) -> list:
    """Lowercase word tokens, camelCase/snake_case split."""
    if not isinstance(text, str) or not text:
        return []
    folded = _fold_lookalikes(text[:20000])
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", folded)
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", spaced)
    return [w.lower() for w in re.findall(r"[A-Za-z]+", spaced)]


def _salient_claim_terms(task_text: str) -> list:
    """[(display, canonical)] salient terms, order preserved."""
    seen = {}
    for word in _claim_tokens(task_text):
        if word in _CLAIM_STOPWORDS:
            continue
        if len(word) < 4 and word not in _CLAIM_SHORT_TERMS:
            continue
        canon = _claim_stem(word)
        if canon in _CLAIM_STOPWORDS \
                or canon in _CLAIM_STOPWORD_STEMS:
            continue
        seen.setdefault(canon, word)
    return [(display, canon) for canon, display in seen.items()]


def _display_safe_term_canons(texts) -> set:
    """Canonical salient terms that may be NAMED in output.

    Salient terms are tokenized from the raw claim text, so a
    local path in the task ("path=/home/alice/secret-proj/x.txt",
    "</home/alice/secret-proj/x.txt>") yields the terms alice /
    secret / proj. Naming them in a receipt non-claim, a lint
    warning or a strength suggestion would re-leak exactly what
    redact_text removed from the task itself -- as bare words no
    later redaction pass can recognise as a path. A term may be
    named only when its stem still appears in the redacted
    claim text: ordinary prose, an in-tree relative path, or a
    basename redaction keeps. Each field redacts separately,
    as every emitter renders it: concatenating task+claim
    first would invent label/value pairs across the seam
    ("...expiry token" + "Password reset..." masking the
    prose term password). The coverage ratio and cap still
    judge every salient term; only the display lists filter.
    """
    try:
        from .report import redact_text
    except Exception:
        return set()
    safe = set()
    for text in texts:
        window = text[:20000]  # _claim_tokens' window
        if len(text) > len(window):
            # A token straddling the window edge would redact
            # as its truncated basename ("/home/alice" ->
            # "alice"); judge only whole tokens.
            cut = max(window.rfind(ch) for ch in " \t\r\n")
            window = window[:cut] if cut >= 0 else ""
        try:
            safe_text = redact_text(window)
        except Exception:
            continue
        safe.update(_claim_stem(word)
                    for word in _claim_tokens(safe_text))
    return safe


# Corpus keys that never prove the claimed work: labels the
# claimant writes, absence assertions, secrets carriers, hash
# pins (hex gibberish), and declared-identity fields.
_COVERAGE_EXCLUDED_KEYS = frozenset({
    "name", "not_contains", "stdout_not_contains",
    "stderr_not_contains", "env", "headers", "sha256",
    "contains_commit", "chromium_path", "expect_runner",
    "profile", "type",
    # Absence assertions and claimant-written labels/carriers
    # in other clothing: headers that must NOT be present, the
    # env-var names a secret header is read from (the claimant
    # names the variable), the directory a command merely runs
    # in (a cheap mkdir named for the claim), and a test_guard
    # reason (free prose explaining an allowance).
    "not_expect_headers", "headers_from_env", "cwd", "reason"})
_COVERAGE_TYPE_TERMS = {
    "video": ("video", "animation", "movie", "clip", "film"),
    "video-score": ("video", "animation", "score"),
    "audio": ("audio", "sound", "narration", "voice", "music"),
    "image": ("image", "picture", "photo"),
    "screenshot": ("screenshot", "image", "page", "website"),
    "archive": ("archive", "package", "release", "bundle"),
    "url": ("url", "endpoint", "website", "site", "page"),
    "document": ("document", "doc"),
    "data": ("data", "dataset"),
    "git": ("git", "repo", "repository", "commit", "branch"),
    "diff": ("diff", "baseline"),
    "json": ("json",),
    "text": ("text",),
}


def claim_term_coverage(claim, checks=None):
    """Salient claim terms vs the assertion corpus.

    Returns None when the claim text carries fewer than four
    salient terms (too generic to judge), else {terms, covered,
    uncovered, ratio} with display terms in claim order. The
    term lists carry only display-safe terms (see
    _display_safe_term_canons: path/secret components of the
    claim text are judged but never named); ratio is over all
    salient terms. Deterministic, static: reads the claim
    only."""
    if isinstance(claim, dict):
        claim_texts = [f"{claim.get('task', '')}",
                       f"{claim.get('claim', '')}"]
    else:
        claim_texts = [f"{getattr(claim, 'task', '')}",
                       f"{getattr(claim, 'claim', '')}"]
    task_text = " ".join(claim_texts)
    salient = _salient_claim_terms(task_text)
    if len(salient) < 4:
        return None
    wanted = {canon for _display, canon in salient}
    if checks is None:
        checks = _checks_of(claim)
    covered = set()
    budget = [4_000_000]  # corpus chars scanned; see below

    def scan(text):
        if budget[0] <= 0 or covered >= wanted:
            return
        # _claim_tokens reads at most 20k chars; charging the
        # full length let one multi-MB needle exhaust the
        # budget and starve every later, genuinely covering
        # check into a false shallow cap.
        budget[0] -= min(len(text), 20000)
        for word in _claim_tokens(text):
            canon = _claim_stem(word)
            if canon in wanted:
                covered.add(canon)

    def scan_regex(text):
        """A regex asserts only what every alternative asserts:
        "password|reset|email" proves one of them is present,
        not all three, and a negative lookahead is an absence
        needle. Cover the terms common to all top-level
        branches, with negative groups removed."""
        if budget[0] <= 0 or covered >= wanted:
            return
        budget[0] -= min(len(text), 20000)
        text = re.sub(r"\(\?<![^)]*\)|\(\?![^)]*\)", " ", text)
        branches, depth, in_class, current = [], 0, False, []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\\" and i + 1 < len(text):
                current.append(text[i:i + 2])
                i += 2
                continue
            if ch == "[":
                in_class = True
            elif ch == "]":
                in_class = False
            elif not in_class and ch == "(":
                depth += 1
            elif not in_class and ch == ")":
                depth = max(0, depth - 1)
            elif ch == "|" and not in_class and depth == 0:
                branches.append("".join(current))
                current = []
                i += 1
                continue
            current.append(ch)
            i += 1
        branches.append("".join(current))
        common = None
        for branch in branches:
            canons = {_claim_stem(w)
                      for w in _claim_tokens(branch)}
            common = canons if common is None \
                else common & canons
        covered.update((common or set()) & wanted)

    def walk(value, top=False, parent_key=None):
        if covered >= wanted or budget[0] <= 0:
            return
        if isinstance(value, str):
            if parent_key == "regex":
                scan_regex(value)
            elif parent_key == "query":
                # SQL comments are labels, like shell comments:
                # SELECT 1 -- password reset asserts nothing.
                scan(re.sub(r"--[^\n]*|/\*.*?\*/", " ",
                            value, flags=re.S))
            else:
                scan(value)
        elif isinstance(value, dict):
            if parent_key == "json_assertions" \
                    and value.get("exists") is False:
                return  # absence assertion, not coverage
            for key, item in value.items():
                if key in _COVERAGE_EXCLUDED_KEYS and (
                        top or key != "name"):
                    # The check's own name is a claimant label.
                    # A nested name counts only where the engine
                    # asserts it (an equals value); a viewport
                    # name is a pure label for a size the width/
                    # height already assert, and a
                    # consistent_values label names a number
                    # without asserting the words anywhere.
                    continue
                if key == "name" and parent_key == "viewports":
                    continue
                if key == "label" \
                        and parent_key == "consistent_values":
                    continue
                if isinstance(key, str) and item is not False \
                        and item is not None:
                    # Assertion field names are coverage too:
                    # captions_burned / min_subject_coverage /
                    # expect_headers assert exactly those claimed
                    # properties (validation rejects invented
                    # fields, so a field name cannot be stuffed).
                    # An explicit opt-out (not_blank: false)
                    # asserts the opposite and does not count.
                    scan(key)
                walk(item, parent_key=key)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item, parent_key=parent_key)

    # Command-line corpus, segment by segment. Scanning the
    # raw string let label text cover the claim beside a real
    # run: `pytest tests/test_app.py && echo password reset`,
    # a trailing `# password reset` comment, `: password`,
    # `PASSWORD_RESET=1 pytest ...`, `--deselect` naming the
    # very tests not run, `--junitxml=password-reset.xml`
    # naming the report file. Only non-trivial, non-negated
    # segments count, unwrapped of env assignments, with
    # comments, redirections and label-valued flags removed.
    _LABEL_FLAGS = frozenset({
        "--deselect", "--ignore", "--ignore-glob",
        "--junitxml", "--junit-xml", "--html",
        "--json-report-file", "--cov-report", "-o"})
    _LABEL_SEGMENTS = frozenset({
        "cd", "pushd", "declare", "local", "readonly",
        "typeset"})

    def scan_command(command, depth=0):
        if depth > 4 or covered >= wanted or budget[0] <= 0:
            return
        for _op, words in _segments(command):
            if covered >= wanted or budget[0] <= 0:
                return
            # A shell comment runs to the end of the segment.
            for at, word in enumerate(words):
                if word.startswith("#"):
                    words = words[:at]
                    break
            negations = 0
            while words and words[0] == "!":
                words = words[1:]
                negations += 1
            if not words or negations % 2:
                continue  # negated: passes when the work fails
            if _segment_class(words) == "trivial":
                continue  # echo/printf/ls/cat/true/export/...
            words = _unwrap(words)
            if not words:
                continue
            program, args = _program_args(words)
            if program in _LABEL_SEGMENTS:
                continue
            inner = _shell_inner(program, args)
            if inner is not None:
                if inner:
                    scan_command(inner, depth + 1)
                continue
            scan(words[0])
            # grep/rg: the pattern is the assertion (alternation
            # covers only the common terms); an inverted grep
            # asserts absence, so its pattern covers nothing.
            pattern_at = None
            if program in ("grep", "rg", "egrep", "fgrep"):
                inverted = any(
                    a == "--invert-match" or (
                        a.startswith("-")
                        and not a.startswith("--")
                        and "v" in a[1:]) for a in args)
                plain = [i for i, a in enumerate(args)
                         if not a.startswith("-")]
                if plain:
                    pattern_at = plain[0]
                    if not inverted:
                        scan_regex(args[pattern_at])
            skip_next = False
            for i, arg in enumerate(args):
                if skip_next:
                    skip_next = False
                    continue
                if i == pattern_at:
                    continue
                if re.match(r"^\d*>>?$", arg):
                    skip_next = True  # redirection target
                    continue
                if re.match(r"^\d*(?:>>?|>&)\S+$", arg):
                    continue
                if arg.strip().lower().startswith(
                        ("data:", "javascript:", "about:",
                         "file://")) or reserved_example_url(
                             {"url": arg}):
                    continue  # self-carrying / stock-page slug
                flag, eq, _val = arg.partition("=")
                if flag in _LABEL_FLAGS:
                    skip_next = not eq
                    continue
                if (program == "pytest" or "pytest" in args) \
                        and (arg == "-k" or arg.startswith("-k")
                             and len(arg) > 2):
                    # Test selection asserts the selected tests
                    # exist and pass -- unless the expression
                    # can select anything ("password or not
                    # password") or selects by absence.
                    expr = args[i + 1] if arg == "-k" \
                        and i + 1 < len(args) else arg[2:]
                    if not re.search(r"\b(?:or|not)\b", expr):
                        scan(expr)
                    skip_next = arg == "-k"
                    continue
                scan(arg)

    for check in checks:
        if covered >= wanted or budget[0] <= 0:
            break
        if not isinstance(check, dict):
            continue
        # Self-carrying / discounted evidence is the claimant
        # quoting itself; it cannot cover the claim terms.
        # An exists:false check asserts absence (a path named
        # for the claimed work proves it is NOT there), a
        # reserved example.* page is stock text under a
        # claimant-chosen slug, and a non-web url is not a
        # served page at all.
        if inline_self_carrying(check) or _data_url(check) \
                or _check_discounted(check) \
                or check.get("exists") is False \
                or reserved_example_url(check) \
                or non_web_url(check):
            continue
        # The check type is evidence about that medium: a video
        # check covers "animation", an archive covers
        # "package", a url check covers "endpoint".
        for term in _COVERAGE_TYPE_TERMS.get(
                check.get("type"), ()):
            canon = _claim_stem(term)
            if canon in wanted:
                covered.add(canon)
        if check.get("type") == "command":
            assessed = command_assessment(check)
            if assessed.get("trivial"):
                continue  # echo/print: the whole check is a label
            # Output needles the command prints itself are the
            # echo shape in needle clothing; they do not cover.
            printed = set(assessed.get("self_printed") or [])
            rest = {}
            for key, value in check.items():
                if key == "command":
                    continue
                if key in ("stdout_contains",
                           "stderr_contains") and printed:
                    if isinstance(value, list):
                        value = [v for v in value
                                 if v not in printed]
                    elif value in printed:
                        continue
                rest[key] = value
            walk(rest, top=True)
            if not (assessed.get("masked")
                    or assessed.get("negated")):
                # Failure cannot fail a masked/negated command;
                # its line is decoration. Otherwise only its
                # real segments cover (see scan_command).
                scan_command(check.get("command", ""))
            continue
        walk(check, top=True)
    safe = _display_safe_term_canons(claim_texts)
    terms = [display for display, canon in salient
             if canon in safe]
    covered_terms = [display for display, canon in salient
                     if canon in covered and canon in safe]
    uncovered = [display for display, canon in salient
                 if canon not in covered and canon in safe]
    return {"terms": terms, "covered": covered_terms,
            "uncovered": uncovered,
            "ratio": sum(1 for _display, canon in salient
                         if canon in covered) / len(salient)}


def _claim_coverage_gap(claim, checks=None):
    """The coverage dict when it is a shallow-proof gap
    (>=4 salient terms, under a quarter covered), else None.
    Shared by strength (cap), lint (warning) and report
    (non-claim) so the three surfaces never disagree."""
    coverage = claim_term_coverage(claim, checks)
    if coverage is not None and coverage["ratio"] < 0.25:
        return coverage
    return None


# --- independent anchor: the agent writes its own checks --------
#
# The biggest hole (docs/faq.md): the same agent writes the
# deliverable, the expected values, and the checks, so a needle
# copied from its own output, an equals copied from its own
# summary, and a stdout needle read off its own program all pass
# by construction -- they prove the artifact says what the agent
# wrote, not that the value is right. An independent anchor is
# an assertion whose expected side comes from somewhere other
# than the deliverable's own text: a test runner with verified
# provenance and a count bound, a derived recount/fetch that
# re-reads the evidence by a second route, an external/source
# cross-check (consistent_values across files, citations, a
# non-local URL), a baseline/history comparison, an external
# tool's judgement (compiler/linter/build), or a measured-spec
# bundle the engine measures against bounds (video/audio/image/
# screenshot/data shape) rather than copied exact values.
# Template shape alone is NOT an anchor: copying a template's
# slots with copied needles is still own-checks (the templates
# anchor through the recount/runner/measured checks inside
# them). A runner alone is not an anchor either (round 13):
# the claimant can write trivial tests, or rewrite real ones
# to match a wrong deliverable, and green proves only that
# the current test files pass. The runner anchors only when
# the test files it runs are listed in the claim's input_lock
# (locked before the work). A sha256 pin in the claim itself
# is written after the work, so pinning rewritten tests only
# freezes the rewrite (campaign replay: PASS 89-92); it is
# stability, not provenance, and anchors nothing. Static,
# like the rest of strength: this opens nothing, so it cannot
# prove authorship or that a baseline/spec pre-existed -- it
# names the missing second route, and the receipt's
# non-claim stays honest.
_ANCHOR_FIX = ("add an independent anchor: a template route "
               "filled with its recount/runner check, a derived "
               "recount or fetch that re-reads the evidence, "
               "consistent_values/citations against a source, "
               "a baseline or pinned commit, or a runner with "
               "min_tests_passed, verified provenance, and its "
               "test files locked before the work (input_lock "
               "inputs; a sha256 pin in this claim is written "
               "after the work and anchors nothing)")
_RUNNER_PIN_FIX = (
    "lock the test files the runner runs before the work "
    "(showproof lock-inputs + claim input_lock listing each "
    "test file; or sha256-pin test files already committed "
    "unchanged in HEAD), or add another independent anchor "
    "(recount, source, baseline); a sha256 pin in this claim "
    "is written "
    "after the work -- pinning rewritten tests only freezes "
    "the rewrite -- so an unlocked runner is own-checks (the "
    "tests can be rewritten to match the deliverable) and "
    "caps at 79")
# Exact sufficient fix for a copied expected value, named in
# lint/interrogate/strength alike: a weak agent told only
# "derive it by a second route" loops (R2 final gate, runs
# 1/3). Either route clears copied_expected (derived-recount /
# external-source anchor); dropping the duplicate expected
# side is the honest exit when no second route exists.
_COPIED_FIX = (
    "add a recount check that re-reads the evidence, e.g. "
    "{\"type\": \"command\", \"name\": \"recount\", \"command\": "
    "\"python3 -c \\\"import json; "
    "print(json.load(open('<evidence>'))['<key>'], 'recount')\\\"\", "
    "\"stdout_contains\": \"<value> recount\"}, or a document "
    "check with \"consistent_values\": [{\"label\": \"<label>\", "
    "\"value\": <value>, \"files\": [\"<source>\"]}] tying the "
    "README/report number to its source; or drop the repeated "
    "expected side from one check and name the value an honest "
    "non-claim in your report")
# A numeric summary needle ("Copied: 3, Skipped: 0",
# "total 128400", "Gross due: $41.23"): label/number pairs
# only, no prose. Repeated between a README/report check and
# the entry command's stdout it is the cross-artifact
# corroboration deliverable coverage demands (README example
# numbers must match the run), not a self-echo -- R2 final
# gate: interrogate punished exactly that repetition and the
# proof loop never terminated. Prose needles, summary
# equals + stdout, and code-literal needles stay copied.
_SUMMARY_SEGMENT = (
    r"(?:[A-Za-z][\w]*(?:[ _][A-Za-z][\w]*){0,2}\s*[:=]?\s*)?"
    r"[$\u20ac\u00a3\u00a5]?\s*[+-]?\d[\d,]*(?:\.\d+)?%?"
    r"(?:\s+[A-Za-z][\w]*)?")
_SUMMARY_NEEDLE_RE = re.compile(
    r"^\s*" + _SUMMARY_SEGMENT
    + r"(?:\s*[,;]\s*" + _SUMMARY_SEGMENT + r")*\s*$")
_DOC_PATH_RE = re.compile(
    r"(?:^|/)(?:readme|changelog)(?:[._-]|$)"
    r"|\.(?:md|markdown|rst|txt)$", re.IGNORECASE)


def _summary_needle(value) -> bool:
    return isinstance(value, str) \
        and bool(_SUMMARY_NEEDLE_RE.match(value.strip()))


def _doc_check(check) -> bool:
    """README/report-style documentation check (not code/data)."""
    path = check.get("path")
    return check.get("type") in ("file", "text", "document") \
        and isinstance(path, str) \
        and bool(_DOC_PATH_RE.search(path.replace("\\", "/")))
_DERIVE_PROGRAMS = {"ffprobe", "ffmpeg", "wc", "jq", "curl",
                    "wget"}
_TOOL_PROGRAMS = {"tsc", "eslint", "ruff", "mypy", "pyright",
                  "clippy", "terraform", "kubeval", "hadolint",
                  "shellcheck", "actionlint", "golangci-lint"}
# Tests as the deliverable object ("write tests for X", "add
# unit tests", "expand coverage"), not a feature shipped "with a
# passing test" -- there the test is the acceptance check.
_OWN_TESTS_RE = re.compile(
    r"\b(?:write|writing|add|adding|create|creating|expand|"
    r"expanding|improve|improving|increase|increasing|"
    r"backfill|backfilling)\s+(?:\w+\s+){0,2}?(?:tests?|"
    r"test suite|test coverage|coverage)\b"
    r"|\b(?:tests?|test suite)\b[^.;]{0,32}\b(?:written|added|"
    r"created|expanded)\b", re.IGNORECASE)
_SPEC_PATH_RE = re.compile(
    r"(?:^|[/_.-])(?:acceptance|spec|specification|"
    r"requirements?|contract)(?:[/_.-]|$)", re.IGNORECASE)
_TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec)(?:/|$)"
    r"|(?:^|[/_.-])test[_.-]"
    r"|[_.-](?:test|spec)\.[a-z]+$", re.IGNORECASE)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _command_text(check):
    command = check.get("command", "")
    if isinstance(command, str):
        return command
    if isinstance(command, list):
        return " ".join(map(str, command))
    return ""


def _first_program(check):
    segments = _segments(check.get("command", ""))
    if not segments:
        return "", []
    words = _unwrap(segments[0][1])
    if not words:
        return "", []
    program, args = _program_args(words)
    inner = _shell_inner(program, args)
    if inner:
        return _first_program({"command": inner})
    return program, args


def _measured_spec_anchor(check):
    """Engine-measured bounds, not copied exact values."""
    ctype = check.get("type")
    if ctype == "video":
        dims = (_num(check.get("width")) or _num(
            check.get("min_width")) or 0) >= 160 and (
            _num(check.get("height")) or _num(
                check.get("min_height")) or 0) >= 160
        return bool(dims
                    and (_num(check.get("min_duration")) or 0) >= 2
                    and (check.get("not_static")
                         or check.get("video_codec")
                         or check.get("has_audio")))
    if ctype == "audio":
        return bool(check.get("not_silent")
                    and (_num(check.get("min_duration")) or 0) >= 2
                    and (check.get("min_lufs") is not None
                         or check.get("max_true_peak_db")
                         is not None))
    if ctype == "video-score":
        return (_num(check.get("min_score")) or 0) >= 65
    if ctype == "image":
        return bool(check.get("not_blank")
                    and (_num(check.get("min_width")) or 0) >= 160
                    and (_num(check.get("min_height")) or 0) >= 160)
    if ctype == "screenshot":
        return bool(check.get("not_blank")
                    and (_num(check.get("min_width")) or 0) >= 160
                    and (_num(check.get("min_height")) or 0) >= 160
                    and (check.get("require_text")
                         or check.get("no_console_errors")
                         or check.get("no_horizontal_overflow")
                         or check.get("no_clipped_elements")))
    if ctype == "data":
        columns = check.get("columns") or []
        types = check.get("column_types") or {}
        return bool(isinstance(columns, list)
                    and len(columns) >= 2
                    and isinstance(types, dict)
                    and len(types) >= 2
                    and (_num(check.get("min_rows")) or 0) >= 2)
    return False


def _git_head_blob_sha256(base, rel_path):
    """sha256 of HEAD's version of a claim-relative file.

    Read-only ``git show`` with a sanitized environment (the
    light.py pattern); None when there is no repo, no HEAD
    version, or anything is off. A test file whose pinned hash
    equals HEAD's blob was committed before this claim and is
    unchanged -- provenance a claim-side pin alone cannot give.
    A rewrite committed first also matches: that history is
    reviewable, the same limit light documents for HEAD^.
    """
    import subprocess

    from .toolpath import safe_env, safe_which
    _head, root = _git_head(base)
    if not root:
        return None
    full = os.path.normpath(os.path.join(base, rel_path))
    rel = os.path.relpath(full, root).replace(os.sep, "/")
    if rel.startswith("../") or rel == ".." or rel.startswith("-"):
        return None
    git = safe_which("git")
    if not git:
        return None
    env = safe_env({k: v for k, v in os.environ.items()
                    if not k.startswith("GIT_")})
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_PAGER"] = "cat"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_GRAFT_FILE"] = os.devnull
    try:
        proc = subprocess.run(
            [git, "-C", root, "show", f"HEAD:{rel}"],
            capture_output=True, timeout=15, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or len(proc.stdout) > 64 * 1024 * 1024:
        return None
    return hashlib.sha256(proc.stdout).hexdigest()


def _pinned_test_paths(claim, checks):
    """Test paths with provenance.

    Two routes: input_lock inputs (locked before the work),
    or a sha256-pinned test file whose pin equals the HEAD
    blob at an explicit claim location (committed before the
    claim, unchanged). A bare sha256 pin in the claim pins
    the bytes the worker chose to freeze after the work --
    replaying the campaign false-passes with that pin applied
    to the rewritten tests PASSed at 89-92. Stability is not
    provenance, so it anchors nothing on its own.
    """
    from .inputlock import claim_lock_of
    pinned = set()
    lock = claim_lock_of(claim)
    for entry in (lock or {}).get("inputs") or []:
        if isinstance(entry, str) and entry:
            pinned.add(_norm_claim_path(entry))
    base, explicit, _claim_path = _claim_location(claim)
    if explicit:
        for check in checks:
            path = check.get("path")
            sha = check.get("sha256")
            if isinstance(path, str) and path \
                    and isinstance(sha, str) \
                    and re.fullmatch(r"[0-9a-fA-F]{64}", sha) \
                    and not trivial_sha256(sha) \
                    and _git_head_blob_sha256(
                        base, path) == sha.lower():
                pinned.add(_norm_claim_path(path))
    return pinned


def _path_covers(pin, ref):
    """Pin covers ref: same path, one is the other's suffix
    (claim-relative vs cwd-relative spellings), or the ref is
    the extensionless module spelling of the pinned file
    (unittest test_tool == test_tool.py)."""
    if pin == ref or pin.endswith("/" + ref) \
            or ref.endswith("/" + pin):
        return True
    stem = pin.rsplit(".", 1)[0] if "." in pin.rsplit(
        "/", 1)[-1] else pin
    return stem == ref or stem.endswith("/" + ref)



_SUPPORT_STEMS = {"conftest", "helper", "helpers", "fixture",
                  "fixtures", "factory", "factories",
                  "support", "shared", "common", "utils",
                  "util", "mocks", "mock", "fakes", "fake",
                  "stubs", "stub"}


def _is_support_file(filename):
    lower = filename.lower()
    stem = lower.rsplit(".", 1)[0]
    return (lower == "conftest.py" or stem in _SUPPORT_STEMS
            or stem.startswith(("test_", "conftest"))
            or stem.endswith(("_test", "_spec", "_helper",
                              "_helpers", "_fixture",
                              "_fixtures", "_factory"))
            or ".test." in lower or ".spec." in lower)


def _disk_test_files(claim, runner, ref_dir=None):
    """Test and test-support files on disk under a runner
    directory, or [].

    Explicit claim location only (a raw dict has no trustworthy
    root): pinning one file under tests/ must not anchor a
    suite whose other test files, conftest, helpers or
    fixtures the claimant can still rewrite -- a tampered
    helper manufactures the pass pinned tests then report.
    Support is recognised by name (conftest/helper/fixture/
    factory/...) and by import: a local module a test file
    imports from the test tree is support whatever its name.
    A root conftest.py loads for the whole suite and counts
    too. Bounded walk, no symlink following."""
    base, explicit, _claim_path = _claim_location(claim)
    if not explicit:
        return []
    cwd = runner.get("cwd")
    root_base = base
    if isinstance(cwd, str) and cwd:
        root_base = cwd if os.path.isabs(cwd) else os.path.join(
            base, cwd)
    roots = [ref_dir] if ref_dir else [
        "tests", "test", "__tests__", "spec"]
    found = []
    modules = {}  # stem -> rel path, every .py in the tree
    test_sources = []
    for root in roots:
        start = root if os.path.isabs(root) else os.path.join(
            root_base, root)
        if not os.path.isdir(start):
            continue
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = [
                d for d in dirnames
                if d not in _VENDORED_DIRS
                and not os.path.islink(
                    os.path.join(dirpath, d))]
            for filename in filenames:
                if not filename.lower().endswith(".py"):
                    continue
                full = os.path.join(dirpath, filename)
                rel = _norm_claim_path(
                    os.path.relpath(full, base))
                stem = filename.lower().rsplit(".", 1)[0]
                modules.setdefault(stem, rel)
                if _is_support_file(filename):
                    found.append(rel)
                    if stem.startswith("test_") or stem.endswith(
                            ("_test", "_spec")):
                        test_sources.append(full)
                if len(found) >= 10000:
                    return found
    # Import scan: local modules the tests import are support.
    import ast as _ast
    for full in test_sources[:200]:
        try:
            if os.path.getsize(full) > 262144:
                continue
            with open(full, encoding="utf-8",
                      errors="replace") as handle:
                tree = _ast.parse(handle.read())
        except (OSError, SyntaxError, ValueError):
            continue
        for node in _ast.walk(tree):
            names = []
            if isinstance(node, _ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, _ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                for part in name.split("."):
                    rel = modules.get(part.lower())
                    # Imported impl beside the tests (app.py in
                    # a mixed runner dir) is the deliverable,
                    # not support; support-by-import means a
                    # module in the test tree or support-named.
                    if rel and rel not in found and (
                            _is_support_file(
                                rel.rsplit("/", 1)[-1])
                            or any(seg in ("tests", "test",
                                           "__tests__", "spec")
                                   for seg in rel.split("/")[:-1])):
                        found.append(rel)
    # Root conftest loads for every test under the root.
    for candidate in ("conftest.py",
                      os.path.join("tests", "conftest.py")):
        full = os.path.join(root_base, candidate)
        if os.path.isfile(full) and not os.path.islink(full):
            rel = _norm_claim_path(os.path.relpath(full, base))
            if rel not in found:
                found.append(rel)
    return found


def _config_tamper_files(claim, runner):
    """Test-config files whose contents steer collection
    (addopts ignore/deselect/filter, collect_ignore), or [].
    A config that silently drops failing tests manufactures
    green; pinned, it is reviewable like any test file."""
    base, explicit, _path = _claim_location(claim)
    if not explicit:
        return []
    cwd = runner.get("cwd")
    root = base
    if isinstance(cwd, str) and cwd:
        root = cwd if os.path.isabs(cwd) else os.path.join(
            base, cwd)
    found = []
    pattern = re.compile(
        r"addopts[^\n]*(--ignore|--deselect|--collect-only"
        r"|-k\s| -k=|--override-ini)|collect_ignore")
    for name in ("pytest.ini", "setup.cfg", "pyproject.toml",
                 "tox.ini"):
        full = os.path.join(root, name)
        try:
            if os.path.islink(full) or not os.path.isfile(full) \
                    or os.path.getsize(full) > 262144:
                continue
            with open(full, encoding="utf-8",
                      errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        if pattern.search(text):
            found.append(_norm_claim_path(
                os.path.relpath(full, base)))
    return found


def _runner_unpinned_tests_inner(claim, checks, runner):
    """Test files/refs this runner runs that nobody pinned.

    Empty list = pinned, the runner may anchor. Refs come
    from the runner command's path-like args (tests/,
    tests/test_x.py, -s tests, nodeids) and from test-file
    checks under a referenced directory (the template's
    tests check). A directory ref needs a pinned file under
    it and every test-file check under it pinned; a runner
    naming no test path (npm test, cargo test, bare pytest)
    needs at least one pinned test file somewhere in the
    claim. With an explicit claim location the suite on disk
    is enumerated (bounded): every test file/conftest under
    the run directory must be pinned, not just the checked
    one. A raw dict has no trustworthy root, so there the
    claim must name what it pinned."""
    pinned = _pinned_test_paths(claim, checks)
    refs = []
    _tokens = re.split(r"[\s'\"(),;]+",
                       _command_text(runner).replace(
                           "\\", "/"))
    for _index, token in enumerate(_tokens):
        token = token.split("::", 1)[0].strip()
        if "=" in token:
            token = token.rsplit("=", 1)[1]
        if not token or token.startswith("-") \
                or "://" in token or token in (".", "./", "..."):
            continue
        norm = _norm_claim_path(token.rstrip("/"))
        if not norm or norm in ("test", "tests") and "/" not in token \
                and token not in ("test", "tests"):
            continue
        # Bare "test" is a subcommand (npm/go/cargo test),
        # not a path; bare "tests"/"spec" is a suite dir. A
        # -s/--start-directory value and a positional
        # directory arg are suite refs whatever they are
        # named (unittest discover -s code-task, pytest src/).
        _prev = _tokens[_index - 1] if _index else ""
        if _index == 0 and "/" in token:
            continue  # interpreter/runner executable path
        if _prev == "-m":
            continue  # module name (pytest/unittest), not a suite
        if _prev.startswith("-") and _prev not in (
                "-s", "--start-directory"):
            continue  # option value (e.g. --state-dir), not a suite
        _dir_arg = _prev in ("-s", "--start-directory") or (
            "/" in norm
            and "." not in norm.rsplit("/", 1)[-1])
        if norm != "test" and (
                _TEST_PATH_RE.search(norm) or _dir_arg
                or norm in ("tests", "__tests__", "spec")):
            if "*" in norm:
                norm = norm.rsplit("/", 1)[0] \
                    if "/" in norm else norm
            refs.append(norm)
    refs = list(dict.fromkeys(refs))
    test_checks = [
        _norm_claim_path(c["path"]) for c in checks
        if isinstance(c.get("path"), str) and c["path"]
        and _TEST_PATH_RE.search(
            c["path"].replace("\\", "/"))]
    unpinned = []
    if not refs:
        # No test path named: the pinned test files in the
        # claim are the suite's identity; unpinned test-file
        # checks beside it are still rewriteable.
        named = list(dict.fromkeys(
            test_checks + _disk_test_files(claim, runner))) \
            or ["<test files>"]
        for ref in named:
            if ref == "<test files>":
                if not any(_TEST_PATH_RE.search(p)
                           for p in pinned):
                    unpinned.append(ref)
            elif not any(_path_covers(p, ref) for p in pinned):
                unpinned.append(ref)
        return unpinned
    for ref in refs:
        base = ref.rsplit("/", 1)[-1]
        is_file = bool(re.search(r"\.[a-z0-9]{1,8}$", ref)) \
            or base.startswith("test_") \
            or base.endswith(("_test", "_spec", ".test", ".spec"))
        if is_file:
            if not any(_path_covers(p, ref) for p in pinned):
                unpinned.append(ref)
            parent = ref.rsplit("/", 1)[0] if "/" in ref else ""
            # Support beside the named test file (conftest,
            # helpers, fixtures) loads with it: unpinned
            # support caps like an unpinned test file. Other
            # test files in the directory are not run by a
            # single-file runner and do not count here.
            for disk in _disk_test_files(
                    claim, runner, parent or None):
                stem = disk.rsplit("/", 1)[-1].lower() \
                    .rsplit(".", 1)[0]
                if not (stem.startswith("test_")
                        or stem.endswith(("_test", "_spec"))) \
                        and not any(_path_covers(p, disk)
                                    for p in pinned):
                    unpinned.append(disk)
            continue
        under_checks = list(dict.fromkeys(
            [p for p in test_checks
             if p == ref or p.startswith(ref + "/")
             or ("/" + ref + "/") in ("/" + p)
             or (" " + ref + "/") in p]
            + _disk_test_files(claim, runner, ref)))
        under_pins = [p for p in pinned
                      if p == ref or p.startswith(ref + "/")
                      or ("/" + ref + "/") in ("/" + p)
                      or (" " + ref + "/") in p]
        if not under_pins:
            unpinned.extend(under_checks or [ref + "/"])
            continue
        for path in under_checks:
            if not any(_path_covers(p, path) for p in pinned):
                unpinned.append(path)
    return list(dict.fromkeys(unpinned))


def _runner_unpinned_tests(claim, checks, runner):
    """Unpinned test/support files this runner runs, plus
    collection-steering config files nobody pinned.

    A clean git check pinned to a commit identifies the
    whole tree, test files included: rewriting them breaks
    clean/pin visibly, so the runner is pinned by the repo
    identity (the self-proof shape, where pinning every
    test file individually is not the honest route)."""
    for check in checks:
        if check.get("type") == "git" and check.get("clean") \
                and isinstance(check.get("contains_commit"), str) \
                and re.fullmatch(
                    r"[0-9a-fA-F]{7,64}",
                    check["contains_commit"].strip()):
            return []
    unpinned = _runner_unpinned_tests_inner(claim, checks, runner)
    pinned = _pinned_test_paths(claim, checks)
    for rel in _config_tamper_files(claim, runner):
        if not any(_path_covers(pin, rel) for pin in pinned) \
                and rel not in unpinned:
            unpinned.append(rel)
    return unpinned



_CODE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs",
              ".cjs", ".rb", ".go", ".rs", ".java", ".kt",
              ".c", ".h", ".cc", ".cpp", ".cs", ".php",
              ".swift", ".sh", ".bash", ".pl", ".lua", ".r",
              ".jl", ".ex", ".exs", ".erl", ".clj", ".hs",
              ".ml", ".fs", ".vb", ".dart", ".groovy"}
_TEXT_NEEDLE_RE = re.compile(
    r"__version__|version\s*=|copyright|licen[cs]e|spdx"
    r"|generated|do not edit|auto-generated", re.IGNORECASE)


def source_text_gap(claim, checks=None):
    """Names of source-text checks proving code by its text
    with no behaviour check beside them, or [].

    File-contains/grep assertions on code pass over a comment
    carrying the needle while behaviour stays broken; beside
    an anchor proving a different facet (a data recount) they
    cleared the 80 gate at 93. Behaviour means a test run,
    an entry-point command, a URL or a screenshot -- a
    recount of output data does not prove the code facet.
    Honest text keeps its path: needles that are themselves
    text (version string, licence header, generated marker)
    and checks on docs/config files never count here."""
    if checks is None:
        checks = _checks_of(claim)
    checks = [c for c in checks if isinstance(c, dict)]
    source_checks = []
    behaviour = False
    for index, check in enumerate(checks):
        name = str(check.get("name")
                   or f"{check.get('type', 'check')}#{index}")
        ctype = check.get("type")
        if ctype in ("url", "screenshot"):
            behaviour = True
        if ctype == "command":
            if _presents_tests(check, claim):
                behaviour = True
            program, args = _first_program(check)
            text = _command_text(check)
            if program in ("grep", "rg", "egrep", "fgrep"):
                paths = [a for a in args
                         if os.path.splitext(a)[1].lower()
                         in _CODE_EXTS]
                if paths:
                    source_checks.append(name)
            elif program in ("python", "python3", "node",
                             "ruby", "php", "deno", "bun",
                             "go", "cargo", "java", "dotnet") \
                    and any(os.path.splitext(a)[1].lower()
                            in _CODE_EXTS for a in args) \
                    and "-c" not in args and "-e" not in args:
                behaviour = True  # entry-point run of the code
            elif "/" in program and os.path.splitext(
                    program)[1].lower() in _CODE_EXTS:
                behaviour = True
        if ctype in ("file", "text", "document"):
            path = str(check.get("path") or "")
            if os.path.splitext(path)[1].lower() not in _CODE_EXTS:
                continue
            needles = []
            for field_name in ("contains", "require_text"):
                value = check.get(field_name)
                if isinstance(value, str):
                    needles.append(value)
                elif isinstance(value, list):
                    needles.extend(
                        n for n in value if isinstance(n, str))
            if needles and not all(
                    _TEXT_NEEDLE_RE.search(n) for n in needles):
                source_checks.append(name)
    return [] if behaviour else source_checks

def independent_anchor(claim, checks=None, assessed=None):
    """Independent-anchor audit of a claim (static, claim-only).

    Returns {anchors, kinds, has_anchor, own_tests,
    copied_expected, unpinned_runner, unpinned_test_files}.
    ``anchors`` is ["kind: check-name", ...]; a runner whose
    test files are not locked (input_lock) is named in
    ``unpinned_runner`` and is not an anchor;
    ``own_tests`` is True when the task is writing tests and a
    runner is the only anchor with no acceptance-spec check
    beside it; ``copied_expected`` names checks repeating one
    exact expected value with no recount/source route deriving
    it. Shared by strength (caps), lint (warnings) and
    interrogate (own-checks risk) so the three never disagree.
    ``assessed`` optionally supplies command_assessment results
    (proof_strength's cache) keyed by check identity."""
    if checks is None:
        checks = _checks_of(claim)
    checks = [c for c in checks if isinstance(c, dict)]
    if isinstance(claim, dict):
        task_text = f"{claim.get('task', '')} {claim.get('claim', '')}"
    else:
        task_text = (f"{getattr(claim, 'task', '')} "
                     f"{getattr(claim, 'claim', '')}")

    def assess(check):
        if assessed is not None:
            return assessed(check)
        return command_assessment(check)

    # Evidence a recount can re-read: checked paths and URLs.
    evidence_refs = []
    for check in checks:
        for field_name in ("path", "before", "after", "baseline"):
            value = check.get(field_name)
            if isinstance(value, str) and len(value) >= 3 \
                    and value not in (".", "./"):
                evidence_refs.append(value.replace("\\", "/"))
                stripped = value.replace("\\", "/").lstrip("./")
                if stripped and stripped != value:
                    evidence_refs.append(stripped)
        url = check.get("url")
        if isinstance(url, str) and "://" in url:
            evidence_refs.append(url)
        for entry in check.get("consistent_values") or []:
            if isinstance(entry, dict):
                for value in entry.get("files") or []:
                    if isinstance(value, str) and len(value) >= 3:
                        evidence_refs.append(
                            value.replace("\\", "/"))
    evidence_refs = list(dict.fromkeys(evidence_refs))[:200]
    evidence_dirs = list(dict.fromkeys(
        ref.rsplit("/", 1)[0] for ref in evidence_refs
        if "/" in ref and len(ref.rsplit("/", 1)[0]) >= 3))[:200]

    anchors = []
    unpinned_runner = []
    unpinned_test_files = []
    # A shared suite reused via include is the FAQ's stronger
    # setup: the claim file kept in the repo, reviewed, and only
    # run by the agent. Static analysis cannot prove it was
    # reviewed or pre-existed -- the include is a named,
    # reviewable artifact, and its checks are merged into this
    # claim and mutated by interrogate like any other.
    included = []
    if isinstance(claim, dict):
        raw_include = claim.get("include")
        if isinstance(raw_include, str) and raw_include:
            included = [raw_include]
        elif isinstance(raw_include, list):
            included = [i for i in raw_include
                        if isinstance(i, str) and i]
    else:
        included = [i for i in (getattr(claim, "includes", None)
                                or []) if isinstance(i, str) and i]
    if included:
        anchors.append(f"included-suite: {included[0]}")
    spec_check = False
    for index, check in enumerate(checks):
        name = str(check.get("name")
                   or f"{check.get('type', 'check')}#{index}")
        ctype = check.get("type")
        path = check.get("path")
        if ctype in ("file", "text", "document") \
                and isinstance(path, str) \
                and _SPEC_PATH_RE.search(path.replace("\\", "/")) \
                and not _TEST_PATH_RE.search(
                    path.replace("\\", "/")) \
                and check.get("contains"):
            # An acceptance-spec artifact named in the claim is
            # reviewable against the task; it exempts own-tests
            # below but is not a general anchor on its own (a
            # spec needle alone proves only the spec exists).
            spec_check = True
        if check.get("citations"):
            anchors.append(f"external-source: {name}")
        for entry in check.get("consistent_values") or []:
            if not isinstance(entry, dict):
                continue
            # The document path is the first source (validation
            # forbids repeating it in files), so one listed
            # file beside it is already cross-file agreement.
            files = {str(f).replace("\\", "/").lstrip("./")
                     for f in entry.get("files") or []
                     if isinstance(f, str) and f}
            if isinstance(path, str) and path:
                files.add(path.replace("\\", "/").lstrip("./"))
            if len(files) >= 2 and "value" in entry:
                anchors.append(f"external-source: {name}")
                break
        if ctype == "url" and not non_web_url(check) \
                and not reserved_example_url(check):
            host = _url_host(check.get("url"))
            if host and host not in _LOCAL_HOSTS \
                    and not host.endswith(".local") \
                    and (check.get("contains")
                         or check.get("json_assertions")):
                anchors.append(f"external-source: {name}")
        if ctype == "git":
            commit = check.get("contains_commit")
            if isinstance(commit, str) and re.fullmatch(
                    r"[0-9a-fA-F]{7,64}", commit.strip()):
                anchors.append(f"baseline: {name}")
        if ctype == "diff" and not _self_diff(check) \
                and check.get("before") and check.get("after") \
                and ((_num(check.get("min_changed_fraction"))
                      or 0) > 0
                     or (_num(check.get("min_mean_diff")) or 0) > 0
                     or (_num(check.get("max_mean_diff"))
                         if check.get("max_mean_diff") is not None
                         else 2.0) < 50):
            anchors.append(f"baseline: {name}")
        if ctype == "screenshot" and check.get("baseline") \
                and not _self_baseline(check) \
                and ((_num(check.get("max_mean_diff"))
                      if check.get("max_mean_diff") is not None
                      else 2.0) < 50
                     or (_num(check.get("max_changed_fraction"))
                         or 1) < 0.5):
            anchors.append(f"baseline: {name}")
        if _measured_spec_anchor(check):
            anchors.append(f"measured-spec: {name}")
        if ctype != "command":
            continue
        result = assess(check)
        # Anchor-eligible is strict (verified provenance,
        # declared counts, no weak modes, unmasked). The
        # unpinned cap is wider: any command presenting a
        # test run over unpinned test files caps at 79, so
        # dropping min_tests_passed, filtering named tests,
        # or masking the exit cannot raise the score.
        anchor_eligible = bool(
            result.get("test_runner")
            and result.get("provenance") in (
                "verified", "declared-named")
            and (_num(check.get("min_tests_passed")) or 0) >= 1
            and not result.get("weak_modes")
            and not result["trivial"]
            and not result["masked"]
            and not result.get("negated"))
        if anchor_eligible or _presents_tests(check, claim):
            unpinned = _runner_unpinned_tests(
                claim, checks, check)
            if unpinned:
                # Green over rewriteable tests is own-checks:
                # no anchor, and cap 79 even beside a real
                # anchor (it cannot prove tests unedited).
                unpinned_runner.append(name)
                for ref in unpinned:
                    if ref not in unpinned_test_files:
                        unpinned_test_files.append(ref)
            elif anchor_eligible:
                anchors.append(f"runner-provenance: {name}")
            if anchor_eligible:
                continue
            # Not anchor-eligible: fall through, so a pinned
            # make-check can still earn tool judgement and a
            # recount-shaped command its recount. The cap
            # above binds regardless of what follows.
        elif result["trivial"] or result["masked"] \
                or result.get("negated"):
            continue
        program, args = _first_program(check)
        text = _command_text(check).replace("\\", "/")
        references = any(ref in text for ref in evidence_refs)
        references_dir = references or any(
            ref in text for ref in evidence_dirs)
        inline = ("-c" in args or "-e" in args
                  or "--eval" in args) and re.search(
                      r"\b(?:open|read|readFile|read_text|"
                      r"read_bytes|urlopen|fetch|load|reader|"
                      r"len|sum|count|assert|getsize|stat|"
                      r"Path)\b", text)
        inline_fetch = ("-c" in args or "-e" in args
                        or "--eval" in args) and re.search(
                            r"\b(?:urlopen|fetch|requests\.|"
                            r"http\.client)\b", text)
        counting_grep = program in ("grep", "rg") and any(
            a in ("-c", "--count")
            or (a.startswith("-") and not a.startswith("--")
                and "c" in a[1:]) for a in args)
        if (references and (program in _DERIVE_PROGRAMS
                            or inline or counting_grep)) or (
                references_dir and inline_fetch):
            # A second route re-reads the evidence and derives
            # the value; the needle is then checked against a
            # derivation, not copied from the deliverable. A
            # plain grep for the needle, an entry-point run
            # printing its own result, and an own recount
            # script are not this.
            anchors.append(f"derived-recount: {name}")
            continue
        tool = program in _TOOL_PROGRAMS or (
            program in ("cargo", "go") and args[:1] in (
                ["build"], ["vet"], ["check"], ["clippy"])) or (
            program in ("npm", "yarn", "pnpm")
            and args[:2] in (["run", "build"], ["run", "lint"],
                             ["run", "typecheck"],
                             ["run", "check"])) or (
            program == "make" and args[:1] in (
                ["build"], ["lint"], ["check"], ["all"]))
        if tool and not result.get("weak_modes"):
            anchors.append(f"tool-judgement: {name}")

    kinds = sorted({a.split(":", 1)[0] for a in anchors})
    own_tests = bool(
        kinds == ["runner-provenance"]
        and _OWN_TESTS_RE.search(task_text)
        and not spec_check)

    # Copied expected values: one exact value asserted as the
    # expected side in two checks (summary equals + stdout total,
    # report needle + summary equals) with no recount/source
    # route deriving it -- both copies can come from the same
    # wrong deliverable. Values are never echoed (secret-shaped
    # expected values stay out of warnings); check names only.
    # One repetition is corroboration, not a self-echo: a
    # numeric summary needle in a README/report check repeated
    # as the entry command's stdout ("Copied: 3, Skipped: 0"
    # in README + run output) is exactly the cross-artifact
    # agreement deliverable coverage demands, and mutation
    # attacks bind both sides. It stays copied when a summary
    # equals or a code/data needle pins the same value too,
    # when the needle is prose, or when the command prints
    # its own needle (fake-runner territory).
    copied = []
    if not ({"derived-recount", "external-source"} & set(kinds)):
        seen_values = {}
        budget = [20000]

        def command_ok(check):
            result = assess(check)
            return not (result["trivial"]
                        or result.get("self_printed")
                        or result.get("provenance")
                        == "self-printed")

        def note(value, name, stdout=False, kind="other"):
            if budget[0] <= 0:
                return
            budget[0] -= 1
            key = None
            if isinstance(value, bool):
                return
            if isinstance(value, (int, float)):
                key = ("num", float(value))
            elif isinstance(value, str):
                numbers = re.findall(
                    r"(?<![\d.])\d[\d,]*(?:\.\d+)?(?![\d.])",
                    value)
                # A lone number in a needle/equals is an exact
                # expected value; dates/versions (several
                # numbers) and small counts are shape, not a pin.
                if len(numbers) == 1:
                    number = float(numbers[0].replace(",", ""))
                    if number >= 10 or "." in numbers[0]:
                        key = ("num", number)
            if key is None:
                return
            # Cross-artifact agreement (report needle + data
            # equals) is corroboration, however same-authored;
            # the copied shape is the entry point printing the
            # exact value another check pins as expected --
            # unless that pin is the README/report summary
            # needle coverage demanded (kind doc/stdout-ok).
            for prior_name, prior_stdout, prior_kind in \
                    seen_values.get(key, []):
                if prior_name != name \
                        and prior_stdout != stdout \
                        and {prior_kind, kind} != {"doc",
                                                   "stdout-ok"} \
                        and name not in copied:
                    copied.append(name)
            seen_values.setdefault(key, []).append(
                (name, stdout, kind))

        for index, check in enumerate(checks):
            name = str(check.get("name")
                       or f"{check.get('type', 'check')}#{index}")
            if "equals" in check:
                note(check.get("equals"), name)
            for entry in check.get("consistent_values") or []:
                if isinstance(entry, dict) and "value" in entry:
                    note(entry.get("value"), name)
            doc = _doc_check(check)
            ok = command_ok(check) \
                if check.get("type") == "command" else False
            for field_name in ("contains", "stdout_contains"):
                for needle in _needles(check, (field_name,)):
                    if not isinstance(needle, str):
                        continue
                    if field_name == "stdout_contains":
                        note(needle, name, stdout=True,
                             kind="stdout-ok" if ok
                             and _summary_needle(needle)
                             else "other")
                    else:
                        note(needle, name,
                             kind="doc" if doc
                             and _summary_needle(needle)
                             else "other")
        # A long content needle echoed as the entry point's
        # stdout needle is copied from the deliverable, not
        # derived. The same needle in source + served page +
        # screenshot is cross-route corroboration, not this;
        # nor is a numeric summary needle carried only by a
        # README/report check (see above) -- but the same
        # exact needle in a code/data check beside the doc
        # is the hard-coded literal shape and stays copied.
        content_needles = {}
        for check in checks:
            if len(content_needles) >= 20000:
                break
            if check.get("type") == "command":
                continue
            doc = _doc_check(check)
            for needle in _needles(check, ("contains",)):
                if isinstance(needle, str) \
                        and len(needle.strip()) >= 20:
                    content_needles.setdefault(
                        needle.strip().casefold(), set()).add(
                        "doc" if doc
                        and _summary_needle(needle) else "other")
        for index, check in enumerate(checks):
            if check.get("type") != "command":
                continue
            name = str(check.get("name")
                       or f"command#{index}")
            ok = command_ok(check)
            for needle in _needles(check, ("stdout_contains",)):
                if not isinstance(needle, str):
                    continue
                kinds_seen = content_needles.get(
                    needle.strip().casefold())
                if not kinds_seen:
                    continue
                if kinds_seen == {"doc"} and ok \
                        and _summary_needle(needle):
                    continue
                if name not in copied:
                    copied.append(name)
    return {"anchors": anchors, "kinds": kinds,
            "has_anchor": bool(anchors),
            "own_tests": own_tests,
            "copied_expected": copied,
            "unpinned_runner": unpinned_runner,
            "unpinned_test_files": unpinned_test_files}


# --- deliverable coverage: named work nobody checked ----------
#
# Baseline defect: a strength-93 PASS shipped an unfinished
# 251-byte README because the claim carried no README, sample,
# or manifest check at all -- every check was strong, none was
# about part of the deliverable. Claim-term coverage caps only
# near-zero coverage; a mostly-covered claim with one named
# deliverable unchecked still read excellent. Deterministic
# guard: deliverables named in task/claim -- explicit artifact
# filenames (README.md, summary.json, report.csv; source files
# are excluded, a runner covers them) and deliverable nouns in
# deliverable context ("with README, sample and manifest",
# "update the changelog") -- must be referenced by a check
# path/command/consistent file (check names are labels and do
# not count), with a content assertion, not only a size floor
# a stub pads past. A README/documentation check whose size
# floor sits under 500 bytes is the weakened-bound shape: the
# unfinished 251-byte README passes it.
#
# Rerun gap (2026-12-22 backup task, strength 93, cap null):
# the manifest was checked but README/sample were not, because
# the agent paraphrased both out of its task/claim text -- the
# named-only guard never fired. The claim shape is the signal,
# task words or not: a sample_in-style command arg plus a
# content-checked manifest is a deliverable bundle, so the
# sample needs a content check of its own (running the tool on
# it proves the tool ran, not what the sample contains), and a
# README sitting unchecked at the claim root of such a bundle
# is a gap. Narrow on purpose: a README on disk alone, sample
# prose, and fixture sample input under tests/ never trigger,
# and the README leg needs an explicit claim location (a raw
# dict scored from an arbitrary cwd must not read that cwd).
_DELIVERABLE_FILE_RE = re.compile(
    r"(?<![\w./-])((?:[\w.-]+/)*[\w.-]+\."
    r"(?:md|markdown|json|toml|yaml|yml|csv|txt|html|zip|"
    r"mp4|png|pdf|docx|xlsx))\b", re.IGNORECASE)
_DELIVERABLE_BASENAMES = {
    "readme": "README", "changelog": "CHANGELOG",
    "license": "LICENSE", "licence": "LICENSE",
    "manifest": "manifest", "makefile": "Makefile",
    "dockerfile": "Dockerfile"}
_DELIVERABLE_NOUN_RE = re.compile(
    r"\b(?:with|including|plus|and|ship|shipping|build|"
    r"building|create|creating|write|writing|add|adding|"
    r"update|updating|produce|deliver|include|document|"
    r"documenting)\s+(?:\w+\s+){0,3}?"
    r"(readme|manifest|sample|example|demo|changelog|"
    r"licen[cs]e|documentation|docs)\b", re.IGNORECASE)


def _noun_path_match(prefix, path):
    # Segment match, not substring: sample_out/manifest.json
    # is the output of running on the sample, not a check of
    # the sample itself, and must not clear the sample gap.
    for segment in path.strip("/").split("/"):
        stem = segment.rsplit(".", 1)[0] \
            if "." in segment else segment
        if re.fullmatch(
                prefix + r"s?(?:[_-](?!out(?:put)?s?\b|"
                r"results?\b)\w+)?", stem):
            return True
    return False


_NOUN_MATCHERS = {
    "readme": lambda base, path: base.startswith("readme"),
    "manifest": lambda base, path: "manifest" in base or base in (
        "package.json", "pyproject.toml", "cargo.toml",
        "go.mod", "composer.json"),
    "sample": lambda base, path: _noun_path_match("sample", path),
    "example": lambda base, path: _noun_path_match(
        "example", path),
    "demo": lambda base, path: _noun_path_match("demo", path),
    "changelog": lambda base, path: base.startswith(
        ("changelog", "history", "news")),
    "license": lambda base, path: base.startswith(
        ("license", "licence", "copying")),
    "documentation": lambda base, path: (
        "/docs/" in f"/{path}" or path.startswith("docs/")
        or base.startswith("readme")),
    "docs": lambda base, path: (
        "/docs/" in f"/{path}" or path.startswith("docs/")
        or base.startswith("readme")),
}
_CONTENT_ASSERTION_FIELDS = (
    "contains", "equals", "regex", "columns", "column_types",
    "require_text", "consistent_values", "citations",
    "json_assertions", "table_data", "min_score", "not_blank",
    "not_static", "not_silent", "min_members", "min_rows")
# Structural bundle leg only: examples/demo paths are ordinary
# repo layout (a composed claim over examples/ plus a manifest
# check is not a shipped sample), so they never trigger it;
# a named example/demo deliverable still gaps via task text.
_SAMPLE_DIR_RE = re.compile(
    r"(?:^|/)(sample(?:[_-](?:in|input|data|files?|dir|"
    r"folder))?|samples)(?:/|$)")


def _claim_location(claim):
    """(base_dir, explicit, claim_path) for filesystem legs.

    Explicit means the claim came from a file (source_path) or
    carries a real base_dir; a raw dict scored from whatever
    cwd the caller happens to be in is not explicit, and
    filesystem inference must not read that cwd."""
    if isinstance(claim, dict):
        source = claim.get("source_path") or ""
        base_dir = claim.get("base_dir") or ""
    else:
        source = getattr(claim, "source_path", "") or ""
        base_dir = getattr(claim, "base_dir", "") or ""
    explicit = bool(source) or base_dir not in ("", ".", "./")
    if source:
        claim_path = os.path.abspath(source)
        base = os.path.dirname(claim_path)
    else:
        base = os.path.abspath(base_dir or ".")
        claim_path = os.path.join(base, "claim.json") \
            if explicit else None
    return base, explicit, claim_path


def _exact_number_needles(checks):
    """Distinct contains/require_text needles carrying a number.

    A finished README's example-run lines (``Copied: 3, Skipped:
    0``) are assertions a truncated README fails; headings and
    generic prose (``Example Run``) are not. Letter+digit and a
    minimum length keep ``v1``/``2026``-style tokens out."""
    needles = set()
    for check in checks:
        for field_name in ("contains", "require_text"):
            value = check.get(field_name)
            values = [value] if isinstance(value, str) else \
                value if isinstance(value, list) else []
            for needle in values:
                if isinstance(needle, str) and len(needle) >= 6 \
                        and any(ch.isalpha() for ch in needle) \
                        and any(ch.isdigit() for ch in needle):
                    needles.add(needle)
    return needles


def _has_consistent_values(checks):
    return any(
        isinstance(entry, dict) and entry.get("label")
        and entry.get("files")
        for check in checks
        for entry in (check.get("consistent_values")
                      if isinstance(
                          check.get("consistent_values"), list)
                      else []))


# An example-run count in a finished README: a labelled count
# ("Copied: 3") or a counted noun ("3 files"). Version/hash
# shapes ("SHA-256", "v1.2") are not example numbers.
_EXAMPLE_NUMBER_RE = re.compile(
    r"\b[A-Za-z][A-Za-z_-]*\s*:\s*\d+\b"
    r"|\b\d+\s+(?:files?|rows?|items?|records?|copied|"
    r"skipped)\b", re.IGNORECASE)


def _readme_disk_text(claim, content):
    """README text on disk beside an explicit claim, or None.

    Final3 run 3: the README check needled both example-number
    lines, the README file itself ended at ``## Usage`` with
    no numbers, and lint still read 93 -- coverage was static
    claim-only, so the unfinished README surfaced only as a
    late interrogate/check failure. Bounded read, explicit
    claim location only (a raw dict has no trustworthy root).
    """
    base, explicit, _claim_path = _claim_location(claim)
    if not explicit:
        return None
    for check in content:
        path = check.get("path")
        if not isinstance(path, str) or not path:
            continue
        if not os.path.basename(
                path.replace("\\", "/")).lower().startswith(
                    "readme"):
            continue
        full = path if os.path.isabs(path) else os.path.join(
            base, path)
        try:
            if not os.path.isfile(full) \
                    or os.path.getsize(full) > 1024 * 1024:
                continue
            with open(full, encoding="utf-8",
                      errors="replace") as handle:
                return handle.read(262144)
        except OSError:
            continue
    return None


def _coverage_fix(label, kind, key):
    """The sufficient bound for one gap, as an exact example.

    R2 re-gate 2: the warning said only "weak bound only / add a
    content check" while a README check already existed, so the
    weak model added other checks and re-linted 10x without ever
    learning what would clear it. Name the bound that clears
    this gap, with the exact shape to copy in place."""
    if key in ("readme", "documentation", "docs") or (
            kind == "file" and key.startswith("readme")):
        return (
            "sufficient bound (any one): "
            "contains: [\"Copied: 3, Skipped: 0\", "
            "\"Copied: 0, Skipped: 3\"] -- your finished "
            "README's real first-run + re-run example-number "
            "lines (headings/generic needles do not clear it); "
            "or min_bytes: 500 (file) / min_length: 500 "
            "(text/document) beside needles, only if the "
            "README really is that long (expand it, never just "
            "raise the number); or a document check on "
            "README.md with consistent_values: [{\"label\": "
            "\"Copied\", \"files\": [\"<source file showing "
            "the same Copied number>\"], \"value\": 3}]")
    if key in ("sample", "example", "demo"):
        path = f"{label}/<one real {key} file>"
        needles = "[\"<exact line from that file>\"]"
    elif "manifest" in key:
        path = label if kind == "file" else "manifest.json"
        needles = "[\"<one copied file name>\", \"sha256\"]"
    elif kind == "file":
        path = label
        needles = ("[\"<exact line only the finished "
                   f"{label} shows>\", \"<second exact "
                   "line/number>\"]")
    else:
        path = f"<exact {label} path>"
        needles = ("[\"<exact line only the finished "
                   f"{label} shows>\", \"<second exact "
                   "line/number>\"]")
    return (
        "sufficient bound: add/fix in place {\"type\": "
        f"\"file\", \"path\": \"{path}\", \"contains\": "
        f"{needles}}} (size/name/command-arg alone does "
        "not clear it)")


def deliverable_coverage_message(gaps):
    """One warning naming every gap and its sufficient bound.

    Shared by lint, interrogate and the strength suggestion so
    the three surfaces cannot drift into different advice."""
    named_gaps = ", ".join(
        g["deliverable"]
        + (" (weak bound only)" if g["weak"] else "")
        for g in gaps[:6])
    fixes = "; ".join(
        f"{g['deliverable']}: {g['fix']}"
        for g in gaps[:6] if g.get("fix"))
    return (
        f"deliverable coverage gap: {named_gaps} named in "
        "task/claim or requirements (or present in the checked "
        "sample+manifest bundle, or checked but unmapped in "
        "requirement_map) but no sufficient mapped content "
        "check covers it "
        "(check names and needles elsewhere do not count; "
        "checking the manifest does not cover README/sample), "
        "so it can ship unfinished behind a PASS and strength "
        f"caps at 79. Fix in place -- {fixes} -- or narrow "
        "task/claim to what is checked.")


def deliverable_coverage_gap(claim, checks=None):
    """Named deliverables no check covers, or only weakly.

    Returns a list of {"deliverable", "weak", "fix"} dicts
    (empty when every named deliverable is content-checked);
    "fix" names the sufficient bound for that gap. Shared by
    strength (cap), lint (warning) and interrogate
    (deliverable-gap risk)."""
    if checks is None:
        checks = _checks_of(claim)
    checks = [c for c in checks if isinstance(c, dict)]
    if isinstance(claim, dict):
        task_text = f"{claim.get('task', '')} {claim.get('claim', '')}"
    else:
        task_text = (f"{getattr(claim, 'task', '')} "
                     f"{getattr(claim, 'claim', '')}")
    if _placeholder_search(task_text):
        return []  # unfilled template: placeholders already cap
    named = {}  # normalized key -> (label, kind, key)
    for match in _DELIVERABLE_FILE_RE.finditer(task_text):
        filename = match.group(1).replace("\\", "/")
        base = filename.rsplit("/", 1)[-1].lower()
        stem = base.rsplit(".", 1)[0]
        # "one non-.txt file" / "every .txt file" is prose
        # about a file type, not a named artifact.
        if base in ("claim.json", "receipt.json") \
                or not stem or stem.endswith("-") \
                or stem.startswith("non-"):
            continue
        named.setdefault(base, (filename, "file", base))
    file_bases = [key for _label, kind, key in named.values()
                  if kind == "file"]

    def _add_noun(noun, label=None):
        # README.md named as a file already covers the README
        # noun (likewise manifest.json/manifest): one gap, not
        # the same deliverable counted twice.
        if any(base.startswith(noun) or noun in base
               for base in file_bases):
            return
        named.setdefault(noun, (label or noun, "noun", noun))

    for match in re.finditer(
            r"\b(README|CHANGELOG|LICENSE|LICENCE|MANIFEST|"
            r"Makefile|Dockerfile)\b", task_text):
        noun = match.group(1).lower().replace("licence",
                                              "license")
        label = _DELIVERABLE_BASENAMES[match.group(1).lower()]
        _add_noun(noun, label)
    # A sample_in/sample-input identifier is a named sample
    # deliverable wherever it appears; it is not prose the way
    # "sample basket" is.
    for match in re.finditer(
            r"\b(sample[_-](?:in|input|data|files?|dir|folder))"
            r"\b", task_text, re.IGNORECASE):
        named.setdefault(
            "sample", (match.group(1).lower(), "noun", "sample"))
    for match in _DELIVERABLE_NOUN_RE.finditer(task_text):
        noun = match.group(1).lower().replace("licence",
                                              "license")
        # "for example" / "sample basket" are prose, not a
        # deliverable: sample/example/demo must end the phrase
        # or carry a deliverable suffix (sample data, example
        # code), not modify the next noun.
        if noun in ("sample", "example", "demo") and not re.match(
                r"\s*(?:,|\band\b|\bplus\b|&|$|\.|;|:|file\b|"
                r"app\b|project\b|code\b|data\b|output\b|"
                r"folder\b|directory\b)",
                task_text[match.end():], re.IGNORECASE):
            continue
        _add_noun(noun)
    # List context: "with README, sample and manifest" -- the
    # middle nouns carry no verb of their own. A noun between
    # list separators (or ending the list) is a deliverable;
    # "report and sample basket" is not (basket follows).
    for match in re.finditer(
            r"(?:,|\band\b|\bplus\b|&)\s*(?:a\s+|an\s+|the\s+)?"
            r"(readme|manifest|sample|example|demo|changelog|"
            r"licen[cs]e|documentation|docs)"
            r"(?=\s*(?:,|\band\b|\bplus\b|&|$|\.|;|:))",
            task_text, re.IGNORECASE):
        noun = match.group(1).lower().replace("licence",
                                              "license")
        _add_noun(noun)

    # References: paths, consistent files, command text, cwd.
    # Check names and needles do not count -- naming a check
    # "README done" or mentioning README in a report needle is
    # not checking the README.
    references = []  # (check, path_text)
    for check in checks:
        texts = []
        for field_name in ("path", "before", "after", "baseline",
                           "cwd"):
            value = check.get(field_name)
            if isinstance(value, str) and value:
                texts.append(value.replace("\\", "/").lower())
        for entry in check.get("consistent_values") or []:
            if isinstance(entry, dict):
                for value in entry.get("files") or []:
                    if isinstance(value, str) and value:
                        texts.append(
                            value.replace("\\", "/").lower())
        if check.get("type") == "command":
            # Path-like tokens only: a --sample flag or a needle
            # word in the command is not a sample deliverable
            # check, but recounting summary.json is. A bare
            # sample_in/sample-input directory arg is a sample
            # reference (weak: running the tool on it does not
            # assert what the sample contains).
            for token in re.split(
                    r"[\s'\"(),;]+",
                    _command_text(check).replace("\\", "/")):
                token = token.strip().lower()
                if "/" in token or re.search(
                        r"\.(?:md|json|toml|yaml|yml|csv|txt|"
                        r"html|zip|mp4|png|pdf)$", token) \
                        or re.fullmatch(
                            r"sample(?:[_-](?:in|input|data|"
                            r"files?|dir|folder))?|samples|"
                            r"examples?|demo", token):
                    texts.append(token)
        if check.get("url"):
            texts.append(str(check["url"]).lower())
        references.append((check, texts))

    # Structural bundle (backup-task rerun): sample arg +
    # content-checked manifest, README/sample paraphrased out
    # of task/claim. Fixture sample input under tests/ is a
    # test input, not a shipped sample deliverable.
    def _sample_ref(text):
        segments = text.strip("/").split("/")
        if any(seg in ("tests", "test", "fixtures", "fixture",
                       "__tests__") for seg in segments):
            return None
        match = _SAMPLE_DIR_RE.search(text)
        return match.group(1) if match else None

    sample_label = None
    manifest_checked = False
    # Campaign backup false-passes: the bundle was claimed
    # (manifest in task/needles, copied=/skipped= numbers) but
    # no manifest was ever content-checked -- the run proved a
    # substitute output dir while the deliverable sample_out/
    # manifest was absent and README numbers were wrong.
    # Claiming the bundle triggers it, not only checking it.
    manifest_claimed = bool(
        re.search(r"\bmanifest\b", task_text, re.IGNORECASE))
    for check, texts in references:
        for text in texts:
            if sample_label is None:
                sample_label = _sample_ref(text)
            base = text.rstrip("/").rsplit("/", 1)[-1]
            if "manifest" in base and any(
                    check.get(f) for f in
                    _CONTENT_ASSERTION_FIELDS + ("min_bytes",)):
                manifest_checked = True
        for needle in _needles(
                check, _NEEDLE_FIELDS + ("stdout_contains",)):
            if isinstance(needle, str) and (
                    "manifest" in needle.lower()
                    or re.search(r"\b(?:copied|skipped)\s*=\s*\d",
                                 needle)):
                manifest_claimed = True
    if sample_label and (manifest_checked or manifest_claimed):
        named.setdefault(
            "sample", (sample_label, "noun", "sample"))
        named.setdefault(
            "manifest", ("manifest", "noun", "manifest"))
        # README leg: only a README actually sitting unchecked
        # at the explicit claim root of such a bundle. A raw
        # dict has no trustworthy root, and a README alone
        # (no sample+manifest bundle) is not this gap.
        base, explicit, _claim_path = _claim_location(claim)
        if explicit and "readme" not in named and not any(
                key.startswith("readme") for key in named):
            try:
                entries = os.listdir(base)
            except OSError:
                entries = []
            if any(entry.lower().startswith("readme")
                   and os.path.isfile(os.path.join(base, entry))
                   for entry in entries):
                named.setdefault(
                    "readme", ("README", "noun", "readme"))
    gaps = []
    for label, kind, key in named.values():
        matched = []
        for check, texts in references:
            for text in texts:
                base = text.rstrip("/").rsplit("/", 1)[-1]
                if kind == "file":
                    hit = base == key or text.endswith(
                        "/" + label.lower())
                else:
                    hit = _NOUN_MATCHERS[key](base, text)
                if hit:
                    matched.append(check)
                    break
        fix = _coverage_fix(label, kind, key)
        if not matched:
            gaps.append({"deliverable": label, "weak": False,
                         "fix": fix})
            continue
        content = [c for c in matched if any(
            c.get(f) for f in _CONTENT_ASSERTION_FIELDS)]
        if not content:
            gaps.append({"deliverable": label, "weak": True,
                         "fix": fix})
            continue
        if key in ("readme", "documentation", "docs") or (
                kind == "file" and key.startswith("readme")):
            floors = [max(_num(c.get("min_bytes")) or 0,
                          _num(c.get("min_length")) or 0)
                      for c in content]
            number_needles = _exact_number_needles(content)
            weak_static = bool(
                floors and max(floors) < 500
                and len(number_needles) < 2
                and not _has_consistent_values(content))
            # Disk leg (final3 run 3, lint 93): the check
            # needled the example numbers but the README on
            # disk had none, or generic needles + a 500 floor /
            # consistent_values cleared coverage while the
            # actual README shows no example numbers for an
            # example/sample/manifest task. Either way the
            # README itself is unfinished: gap + cap now, at
            # lint, not a late baseline FAIL. Fix the README,
            # never weaken the needles to match the stub.
            disk_text = _readme_disk_text(claim, content)
            disk_gap = False
            if disk_text is not None:
                present = [n for n in number_needles
                           if n in disk_text]
                example_expected = bool(re.search(
                    r"\b(?:example|sample|manifest|backup|"
                    r"first[ -]run|re-?run)\b",
                    task_text, re.IGNORECASE)) \
                    or bool(sample_label and manifest_checked)
                shown = {
                    re.sub(r"\s+", " ", m.group(0).lower())
                    for m in _EXAMPLE_NUMBER_RE.finditer(
                        disk_text)}
                disk_gap = bool(
                    (len(present) < min(2, len(number_needles)))
                    or (example_expected
                        and len(number_needles) < 2
                        and len(shown) < 2))
            if disk_gap:
                gaps.append({
                    "deliverable": label, "weak": True,
                    "fix": (
                        "write the real first-run + re-run "
                        "example-number lines into the README "
                        "itself (e.g. \"Copied: 3, Skipped: 0\" "
                        "/ \"Copied: 0, Skipped: 3\" from the "
                        "sample) and keep those exact needles: "
                        "the README on disk has no/fewer "
                        "example numbers than the check "
                        "asserts, so coverage gaps and strength "
                        "caps at 79 even at lint 93 -- do not "
                        "weaken/delete the needles or just "
                        "raise min_bytes to match the stub; "
                        + fix)})
            elif weak_static:
                # Weakened bound: an unfinished stub README
                # passes a sub-500 floor beside heading/generic
                # needles. Two exact example-number lines or a
                # consistent_values tie clear it instead -- a
                # short complete README (105-277 B in the R2
                # gates) must not need padding to 500 to pass,
                # and a truncated one fails the number needles
                # at check time.
                gaps.append({"deliverable": label, "weak": True,
                             "fix": fix})
    # Requirements leg (round 13): declared requirements must
    # map the deliverables, template-generated ones included.
    # Two false-PASS shapes: a requirement naming a deliverable
    # (README.md, manifest, sample) mapped to a check that
    # never checks it -- mapping was label-only, the named
    # check existing was enough; and a content-checked
    # deliverable (the filled template's README/summary/report
    # slot) no requirement maps to -- complete coverage over
    # a bar that never mentioned part of the work. Either is
    # an unchecked deliverable: gap + cap 79, so the full
    # route (prove, gate 80) cannot PASS over it. NOT PROVEN
    # requirements already cap partial; they are not re-gapped.
    from .requirements import coverage as _req_coverage
    _cov = _req_coverage(claim)
    if _cov.get("declared") and _cov.get("status") in (
            "mapped", "partial"):
        _assert_fields = _CONTENT_ASSERTION_FIELDS + (
            "sha256", "stdout_contains", "key")
        _by_name = {}
        for _check, _texts in references:
            _name = _check.get("name")
            if isinstance(_name, str) and _name:
                _by_name.setdefault(_name, []).append(
                    (_check, _texts))
        _mapped_names = set()
        for _row in _cov.get("items") or []:
            _mapped_names.update(_row.get("checks") or [])

        def _gap_seen(label):
            stem = label.lower().rsplit("/", 1)[-1] \
                .rsplit(".", 1)[0]
            return any(
                g["deliverable"].lower() == label.lower()
                or g["deliverable"].lower()
                .rsplit("/", 1)[-1].rsplit(".", 1)[0] == stem
                for g in gaps)

        def _covers(check_texts, kind, key, label):
            for _check, _texts in check_texts:
                if not any(_check.get(f)
                           for f in _assert_fields):
                    continue
                for _text in _texts:
                    _base = _text.rstrip("/").rsplit(
                        "/", 1)[-1]
                    if kind == "file":
                        hit = _base == key or _text.endswith(
                            "/" + label.lower())
                    else:
                        hit = _NOUN_MATCHERS[key](_base, _text)
                    if hit:
                        return True
            return False

        for _row in _cov.get("items") or []:
            if _row.get("status") == "not_proven":
                continue
            _text_req = _row.get("text") or ""
            _req_named = {}
            for _m in _DELIVERABLE_FILE_RE.finditer(_text_req):
                _fn = _m.group(1).replace("\\", "/")
                _base = _fn.rsplit("/", 1)[-1].lower()
                if _base not in ("claim.json", "receipt.json"):
                    _req_named.setdefault(
                        _base, (_fn, "file", _base))
            for _m in re.finditer(
                    r"\b(readme|changelog|licen[cs]e|manifest|"
                    r"documentation|docs)\b", _text_req,
                    re.IGNORECASE):
                _noun = _m.group(1).lower().replace(
                    "licence", "license")
                if not any(b.startswith(_noun)
                           for b in _req_named):
                    _req_named.setdefault(
                        _noun, (_noun, "noun", _noun))
            for _m in _DELIVERABLE_NOUN_RE.finditer(_text_req):
                _noun = _m.group(1).lower().replace(
                    "licence", "license")
                if not any(b.startswith(_noun)
                           for b in _req_named):
                    _req_named.setdefault(
                        _noun, (_noun, "noun", _noun))
            _mapped_texts = [
                pair for _name in (_row.get("checks") or [])
                for pair in _by_name.get(_name, [])]
            for _label, _kind, _key in _req_named.values():
                if _covers(_mapped_texts, _kind, _key, _label):
                    continue
                if _gap_seen(_label):
                    continue
                gaps.append({
                    "deliverable": _label, "weak": False,
                    "fix": (
                        f"requirement {_row.get('id')} names "
                        f"{_label} but its mapped check(s) "
                        f"({', '.join(_row.get('checks') or [])})"
                        f" never check it: map it to a content "
                        f"check on {_label} itself ("
                        + _coverage_fix(_label, _kind, _key)
                        + "), or declare it not_proven")})
        _deliverable_exts = (
            ".md", ".markdown", ".json", ".toml", ".yaml",
            ".yml", ".csv", ".txt", ".html", ".zip", ".mp4",
            ".png", ".jpg", ".jpeg", ".pdf", ".docx",
            ".xlsx", ".srt", ".wav", ".mp3")
        for _check, _texts in references:
            _path = _check.get("path")
            if not isinstance(_path, str) or not _path:
                continue
            _norm = _path.replace("\\", "/").lower()
            _base = _norm.rstrip("/").rsplit("/", 1)[-1]
            _segments = _norm.split("/")[:-1]
            if _TEST_PATH_RE.search(_norm) \
                    or _check_discounted(_check) \
                    or any(seg in ("data", "input", "inputs",
                                   "seed", "seeds", "provided",
                                   "original")
                           for seg in _segments):
                continue
            _is_deliverable = (
                _base.endswith(_deliverable_exts)
                or any(_NOUN_MATCHERS[k](_base, _norm)
                       for k in _NOUN_MATCHERS)
                or _base.rsplit(".", 1)[0].startswith(
                    _GENERATED_STEMS))
            if not _is_deliverable:
                continue
            if not any(_check.get(f) for f in _assert_fields):
                continue
            _name = _check.get("name")
            if isinstance(_name, str) and _name \
                    and _name in _mapped_names:
                continue
            if _gap_seen(_path):
                continue
            gaps.append({
                "deliverable": _path, "weak": False,
                "fix": (
                    "checked deliverable is not mapped to any "
                    "requirement: add its check name"
                    + (f" ({_name!r})" if _name else
                       " (name the check first)")
                    + " to the requirement_map entry for the "
                      "requirement it proves, or add that "
                      "requirement -- complete requirements "
                      "coverage cannot skip a deliverable")})
    return gaps


# --- git contains_commit self-pin loop -------------------------
#
# Rerun defect (2026-12-22 backup task run 2): the agent pinned
# contains_commit to the current HEAD, committed claim.json to
# satisfy clean:true (changing HEAD), then amended repeatedly
# chasing the new HEAD -- the pin moves every time it is
# updated, so the loop cannot converge. contains_commit is an
# ancestry assertion, not HEAD equality: a pre-claim/parent pin
# stays true after the claim commit lands on top of it.
# Guard: symbolic HEAD/branch pins (moving targets that prove
# nothing) and a HEAD SHA pin beside clean:true with the claim
# file inside that repo (committing the claim changes HEAD)
# cap at 79 with the fix. Not self-pins: a parent/ancestor
# pin, a HEAD pin with no clean requirement (the claim commit
# only makes it an ancestor), a claim outside the repo, and a
# gitignored claim (clean passes without committing it).
_GIT_SELF_PIN_FIX = (
    "delete the contains_commit line from the git check "
    "(one line; keep branch+clean only -- a same-repo "
    "contains_commit pin is forbidden, never replace it with "
    "HEAD, the branch, or the current sha: committing "
    "claim.json changes HEAD, so updating the pin loops "
    "forever, do not amend chasing it; a parent/pre-claim "
    "ancestor pin (ancestry, not HEAD equality) is only "
    "for a repo the claim sits outside)")
_SYMBOLIC_HEAD_PINS = {
    "HEAD", "@", "HEAD~0", "HEAD^0", "HEAD^{commit}",
    "HEAD@{0}", "refs/heads/HEAD"}


def _git_head(start):
    """(head_sha, repo_root) by reading .git files directly.

    No subprocess: strength/lint stay static and a hostile repo
    config cannot execute anything. (None, None) when start is
    not inside a readable repo."""
    current = os.path.abspath(start)
    while True:
        dotgit = os.path.join(current, ".git")
        gitdir = None
        if os.path.isdir(dotgit):
            gitdir = dotgit
        elif os.path.isfile(dotgit):
            try:
                with open(dotgit, encoding="utf-8",
                          errors="replace") as handle:
                    text = handle.read(4096).strip()
            except OSError:
                return None, None
            if text.startswith("gitdir:"):
                target = text[len("gitdir:"):].strip()
                gitdir = target if os.path.isabs(target) \
                    else os.path.join(current, target)
        if gitdir:
            try:
                with open(os.path.join(gitdir, "HEAD"),
                          encoding="utf-8",
                          errors="replace") as handle:
                    head = handle.read(4096).strip()
            except OSError:
                return None, None
            if re.fullmatch(r"[0-9a-fA-F]{40,64}", head):
                return head.lower(), current
            if not head.startswith("ref:"):
                return None, None
            ref = head[len("ref:"):].strip()
            # A ref escaping the gitdir is not a ref we trust.
            if ".." in ref.split("/"):
                return None, None
            # Linked worktrees keep shared refs in commondir.
            ref_dirs = [gitdir]
            try:
                with open(os.path.join(gitdir, "commondir"),
                          encoding="utf-8",
                          errors="replace") as handle:
                    common = handle.read(4096).strip()
                if common:
                    ref_dirs.append(
                        common if os.path.isabs(common)
                        else os.path.join(gitdir, common))
            except OSError:
                pass
            for ref_dir in ref_dirs:
                try:
                    with open(os.path.join(ref_dir, ref),
                              encoding="utf-8",
                              errors="replace") as handle:
                        sha = handle.read(4096).strip()
                    if re.fullmatch(r"[0-9a-fA-F]{40,64}", sha):
                        return sha.lower(), current
                except OSError:
                    pass
                packed = os.path.join(ref_dir, "packed-refs")
                try:
                    if os.path.getsize(packed) > 8 * 1024 * 1024:
                        continue
                    with open(packed, encoding="utf-8",
                              errors="replace") as handle:
                        for line in handle:
                            parts = line.strip().split(" ", 1)
                            if len(parts) == 2 \
                                    and parts[1] == ref \
                                    and re.fullmatch(
                                        r"[0-9a-fA-F]{40,64}",
                                        parts[0]):
                                return parts[0].lower(), current
                except OSError:
                    pass
            return None, None
        parent = os.path.dirname(current)
        if parent == current:
            return None, None
        current = parent


def _gitignored(repo_root, claim_path):
    """Basic root-.gitignore match for the claim file.

    Last matching pattern wins; negation un-ignores. Only the
    common shapes (exact path, basename, directory, glob) --
    anything fancier simply does not exempt, which warns
    rather than silently passing a real self-pin."""
    rel = os.path.relpath(claim_path, repo_root) \
        .replace(os.sep, "/")
    ignored = False
    try:
        with open(os.path.join(repo_root, ".gitignore"),
                  encoding="utf-8", errors="replace") as handle:
            lines = handle.read(65536).splitlines()
    except OSError:
        return False
    for line in lines:
        pattern = line.strip()
        if not pattern or pattern.startswith("#"):
            continue
        negate = pattern.startswith("!")
        if negate:
            pattern = pattern[1:].strip()
        pattern = pattern.lstrip("/")
        if not pattern:
            continue
        if pattern.endswith("/"):
            hit = rel.startswith(pattern) or \
                f"/{pattern}" in f"/{rel}"
        elif "/" in pattern:
            hit = fnmatch.fnmatch(rel, pattern) or \
                rel.startswith(pattern.rstrip("*") + "/")
        else:
            hit = any(fnmatch.fnmatch(segment, pattern)
                      for segment in rel.split("/"))
        if hit:
            ignored = not negate
    return ignored


def git_self_pin_gap(claim, checks=None):
    """Git checks pinning HEAD / the claim commit itself.

    Returns [{check, pin, kind, fix}] (empty when every pin is
    a stable ancestor or branch+clean only). Shared by
    strength (cap 79), lint (warning) and interrogate
    (git-self-pin risk)."""
    if checks is None:
        checks = _checks_of(claim)
    checks = [c for c in checks if isinstance(c, dict)]
    gaps = []
    for index, check in enumerate(checks):
        if check.get("type") != "git":
            continue
        pin = check.get("contains_commit")
        if not isinstance(pin, str) or not pin.strip() \
                or _placeholder_search(pin):
            continue
        pin = pin.strip()
        name = str(check.get("name") or f"git#{index}")
        branch = check.get("branch")
        # pin == branch is a moving self-pin only when both
        # spell a plausible ref name; equal placeholder prose
        # in both fields (template fill) is not a branch pin.
        branch_pin = isinstance(branch, str) and bool(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
            and ".." not in branch) and pin in (
                branch, f"refs/heads/{branch}")
        if pin in _SYMBOLIC_HEAD_PINS or branch_pin:
            gaps.append({"check": name, "pin": pin,
                         "kind": "symbolic",
                         "fix": _GIT_SELF_PIN_FIX})
            continue
        if not re.fullmatch(r"[0-9a-fA-F]{7,64}", pin):
            continue
        if check.get("clean") is not True and \
                _num(check.get("changed_files_max")) != 0:
            continue
        base, explicit, claim_path = _claim_location(claim)
        if not explicit or not claim_path:
            continue
        repo_start = check.get("path") or "."
        if not isinstance(repo_start, str):
            continue
        if not os.path.isabs(repo_start):
            repo_start = os.path.join(base, repo_start)
        head, root = _git_head(repo_start)
        if not head or not root:
            continue
        if not (head.startswith(pin.lower())
                or pin.lower().startswith(head)):
            continue  # parent/ancestor pin: stable, intended
        claim_real = os.path.realpath(claim_path)
        root_real = os.path.realpath(root)
        try:
            inside = os.path.commonpath(
                [claim_real, root_real]) == root_real
        except ValueError:
            inside = False  # different drive: outside
        if not inside:
            continue  # claim outside repo: pin cannot move it
        if _gitignored(root, claim_path):
            continue  # clean passes without committing claim
        gaps.append({"check": name, "pin": pin,
                     "kind": "head-sha",
                     "fix": _GIT_SELF_PIN_FIX})
    return gaps


# --- provided-input coverage: seed overwritten, sample invented --
#
# A/B defect: the agent overwrote the provided seed data, then a
# 3-check claim pinned its own invented sample value
# (active_orders=2) at strength 88 -- no seed hash, no sample
# totals tied to the seed, no README numbers consistent with a
# source. Checking only self-created sample data proves the
# sample says what the agent wrote. Deterministic guard: when
# task/claim names provided/seed/input/source data, some check
# must reference that input and pin it (sha256, consistent_values
# across source + report/sample, or a derived recount reading
# it); exact values pinned only on a self-created sample, and
# README/report numbers with no consistent_values against
# source/sample totals, are gaps. Static and claim-only: a hash
# written after overwriting still passes, but the overwrite
# becomes a visible claim change a reviewer can diff, and the
# numbers must at least agree across seed, sample, and README.
#
# Rerun gap (2026-12-22 messy reconcile, strength 93/81, cap
# null): the agent-written task/claim omitted every provided-
# input word, so the named-input guard never fired while the
# command check fed data/orders.csv + data/payments.json to the
# tool and pinned invented totals in stdout/report/summary.
# The claim's own shape is the signal, task words or not: a
# non-runner command reading data-file args (under a data/
# input/seed-style directory, or two or more data inputs) with
# totals pinned in stdout or in generated report/summary/
# README checks must pin each input by sha256 AND tie the
# numbers together (consistent_values across the generated
# artifacts, a derived recount, or sample totals asserted on
# the input itself). Either leg missing caps at 79. Authored
# fixtures are not provided inputs: test-runner commands and
# paths under tests/fixtures/sample/example dirs never trigger,
# and a generic conversion (one root input, a weak "42 rows
# converted" stdout count, structural output check) pins no
# totals derived from an existing data file, so it stays clear.
_INPUT_NAMED_RE = re.compile(
    r"\bseed(?:\s+(?:data|file|dataset|records?))?\b"
    r"|\bprovided\s+(?:data|input|file|sample|dataset|records?)\b"
    r"|\bgiven\s+(?:data|input|file|dataset)\b"
    # Generic "input file" / "source data" conversion work is
    # not this: the defect is externally supplied data that
    # must not be overwritten (seed/provided/given/original).
    r"|\boriginal\s+(?:data|file|seed|dataset)\b",
    re.IGNORECASE)
_INPUT_PATH_RE = re.compile(
    r"(?:^|[/_.-])(?:seed|input|inputs|source|original|"
    r"provided|fixture|fixtures)(?:[/_.-]|$)", re.IGNORECASE)
_SAMPLE_PATH_RE = re.compile(
    r"(?:^|[/_.-])(?:sample|samples|example|examples|demo|"
    r"demos)(?:[/_.-]|$)", re.IGNORECASE)
_METRIC_RE = re.compile(
    r"\b(?:totals?|counts?|numbers?|rows?|metrics?|sums?|"
    r"active_\w+|figures?)\b", re.IGNORECASE)
_DATA_EXTS = (".csv", ".tsv", ".json", ".jsonl", ".ndjson",
              ".xml", ".yaml", ".yml", ".xlsx", ".parquet")
_INPUT_DIR_SEGMENTS = {
    "data", "input", "inputs", "seed", "seeds", "source",
    "provided", "original", "dataset", "datasets"}
_FIXTURE_SEGMENTS = {
    "tests", "test", "__tests__", "fixtures", "fixture",
    "spec", "specs", "sample", "samples", "example",
    "examples", "demo", "demos", "testdata", "test_data"}
_GENERATED_STEMS = ("report", "summary", "readme", "results",
                    "result", "output")
_OUTPUT_FLAGS = {
    "--out", "--output", "--summary", "--report", "-o",
    "--dest", "--destination", "--outfile", "--output-file",
    "--result", "--results"}
_INPUT_FLAGS = {
    "--input", "--in", "--data", "--file", "--source",
    "--orders", "--payments", "--seed", "--dataset"}
_VALUE_FLAGS = {
    "--config", "--format", "--mode", "--limit", "--offset",
    "--encoding", "--delimiter", "--currency", "--locale",
    "--lang", "--type", "--kind", "--level", "--timeout",
    "--port", "--host", "--name", "--title", "--template",
    "--profile", "--env", "--style", "--theme", "--width",
    "--height", "--quality", "--min-strength", "--bundle"}
# A pinned total, not a conversion progress count: money, a
# key=value / key: value figure, or a number beside a totals
# word. "42 rows converted" alone is none of these.
_TOTAL_NEEDLE_RE = re.compile(
    r"\d+\.\d{2}\b"
    r"|\w+\s*[:=]\s*\$?\d"
    r"|\b(?:totals?|due|collected|outstanding|revenue|amount|"
    r"balance|orders?|customers?|gross|net|sum)\b[^0-9]{0,16}"
    r"\$?\d", re.IGNORECASE)


def _norm_claim_path(value):
    return str(value).strip().strip("'\"").replace(
        "\\", "/").lstrip("./").lower()


def _command_data_args(check):
    """(input paths, output paths) a command check references.

    Positional and --input-style flag data-file args are inputs;
    --out/--summary-style flag values and redirect targets are
    outputs. The script/module being run, flag values that are
    not paths, URLs, and globs are neither."""
    inputs, outputs = [], []
    for _op, words in _segments(check.get("command", "")):
        words = _unwrap(words)
        if not words:
            continue
        program, args = _program_args(words)
        inner = _shell_inner(program, args)
        if inner:
            sub_in, sub_out = _command_data_args(
                {"command": inner})
            inputs += sub_in
            outputs += sub_out
            continue
        if program in _DERIVE_PROGRAMS or program in (
                "grep", "rg", "sha256sum", "shasum", "md5sum"):
            continue  # a recount/hash route, not the entry run
        skip_next = False
        script_seen = False
        for index, token in enumerate(args):
            token = str(token).strip().strip("'\"")
            if skip_next:
                skip_next = False
                continue
            if token in (">", ">>"):
                if index + 1 < len(args):
                    outputs.append(_norm_claim_path(
                        args[index + 1]))
                    skip_next = True
                continue
            if token.startswith((">", ">>")) and len(token) > 1:
                outputs.append(_norm_claim_path(
                    token.lstrip(">")))
                continue
            if token.startswith("-") and token != "-":
                flag, eq, value = token.partition("=")
                flag = flag.lower()
                if flag in ("-c", "-e", "--eval", "-m"):
                    # Inline code / module name: the next token
                    # is code or a module, never a data path.
                    skip_next = not eq
                    script_seen = True
                    continue
                if flag in _OUTPUT_FLAGS or flag in _INPUT_FLAGS:
                    target = value if eq else (
                        args[index + 1]
                        if index + 1 < len(args) else "")
                    if target:
                        (outputs if flag in _OUTPUT_FLAGS
                         else inputs).append(
                             _norm_claim_path(target))
                    skip_next = not eq
                    continue
                if not eq and flag in _VALUE_FLAGS:
                    # Known configuration flag (--config x.json,
                    # --format csv): its value is not a data
                    # input. Unknown flags are assumed boolean,
                    # so --verbose data/orders.csv keeps the
                    # input instead of swallowing it as a value.
                    skip_next = True
                continue
            if "=" in token or "://" in token or "*" in token:
                continue
            path = _norm_claim_path(token)
            if not script_seen and path.endswith(
                    (".py", ".js", ".mjs", ".rb", ".sh", ".ts")):
                script_seen = True
                continue
            if path.endswith(_DATA_EXTS):
                inputs.append(path)
    return inputs, outputs


def _is_fixture_path(path):
    segments = path.split("/")
    if any(seg in _FIXTURE_SEGMENTS for seg in segments[:-1]):
        return True
    stem = segments[-1].rsplit(".", 1)[0]
    return stem.startswith(("sample", "example", "demo",
                            "fixture", "test_"))


def _is_generated_path(path):
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem.startswith(_GENERATED_STEMS)


def provided_input_gap(claim, checks=None, anchor_kinds=None):
    """Provided/seed input nobody pinned, self-created sample
    values, README/report numbers without consistent_values.

    Returns a list of gap labels (empty when the input is
    referenced and pinned, or no input is named). Shared by
    strength (cap), lint (warning) and interrogate
    (input-coverage-gap risk)."""
    if checks is None:
        checks = _checks_of(claim)
    checks = [c for c in checks if isinstance(c, dict)]
    if isinstance(claim, dict):
        task_text = f"{claim.get('task', '')} {claim.get('claim', '')}"
    else:
        task_text = (f"{getattr(claim, 'task', '')} "
                     f"{getattr(claim, 'claim', '')}")
    if _placeholder_search(task_text):
        return []
    input_named = bool(_INPUT_NAMED_RE.search(task_text))
    if anchor_kinds is None:
        anchor_kinds = independent_anchor(claim, checks)["kinds"]
    has_recount = "derived-recount" in anchor_kinds
    # Sources per consistent_values entry: the document path
    # itself is the first source (claim validation forbids
    # repeating it in files), so files=[report.json] on a
    # summary.md document is two-source agreement.
    consistent_sources = []
    for check in checks:
        for entry in check.get("consistent_values") or []:
            if not isinstance(entry, dict):
                continue
            sources = {_norm_claim_path(f)
                       for f in entry.get("files") or []
                       if isinstance(f, str) and f}
            if isinstance(check.get("path"), str) \
                    and check["path"]:
                sources.add(_norm_claim_path(check["path"]))
            if len(sources) >= 2:
                consistent_sources.append(sources)
    has_consistent = bool(consistent_sources)

    def check_paths(check):
        paths = []
        for field_name in ("path", "before", "after", "baseline"):
            value = check.get(field_name)
            if isinstance(value, str) and value:
                paths.append(value.replace("\\", "/").lower())
        for entry in check.get("consistent_values") or []:
            if isinstance(entry, dict):
                for value in entry.get("files") or []:
                    if isinstance(value, str) and value:
                        paths.append(
                            value.replace("\\", "/").lower())
        return paths

    input_checks = []
    input_pinned = False
    sample_exact = False
    readme_numeric = False
    for check in checks:
        paths = check_paths(check)
        command_text = _command_text(check).replace(
            "\\", "/").lower() if check.get(
                "type") == "command" else ""
        if any(_INPUT_PATH_RE.search(p) for p in paths) or (
                command_text and _INPUT_PATH_RE.search(
                    command_text)):
            input_checks.append(check)
            if check.get("sha256"):
                input_pinned = True
        if any(_SAMPLE_PATH_RE.search(p) for p in paths):
            exact = "equals" in check or any(
                isinstance(n, str) and re.search(r"\d", n)
                for n in _needles(
                    check, ("contains", "stdout_contains")))
            if exact:
                sample_exact = True
        base_names = [p.rstrip("/").rsplit("/", 1)[-1]
                      for p in paths]
        if any(b.startswith(("readme", "report"))
               for b in base_names) and any(
                isinstance(n, str) and re.search(r"\d", n)
                for n in _needles(check, ("contains",))):
            readme_numeric = True
    if consistent_sources and any(
            _INPUT_PATH_RE.search(f)
            for sources in consistent_sources for f in sources):
        input_pinned = True
    if has_recount and input_checks:
        # A recount reading the checked input derives totals
        # from it instead of trusting the sample/README copies.
        input_pinned = True

    # Structural trigger (rerun gap): the claim's own shape --
    # a command reading existing data files, totals pinned in
    # its stdout or in generated report/summary/README checks
    # -- counts as provided input even when the agent-written
    # task/claim never says seed/provided/input.
    sha_pinned = set()
    # Locked provided inputs (inputlock.py): the claim lists the
    # locked paths, the pre-work manifest holds the hashes, and
    # check FAILs on any edit -- that is the sha256 pin, taken
    # before the work instead of written after it. Credit only
    # the listed paths; a lock naming no inputs credits nothing
    # statically (runtime still enforces the manifest).
    from .inputlock import claim_lock_of
    _lock = claim_lock_of(claim)
    lock_inputs = {_norm_claim_path(p)
                   for p in (_lock or {}).get("inputs") or []
                   if isinstance(p, str) and p}
    sha_pinned |= lock_inputs
    if lock_inputs:
        input_pinned = True
    generated_numeric = {}  # path -> numeric values pinned
    for check in checks:
        path = check.get("path")
        if isinstance(path, str) and path:
            norm = _norm_claim_path(path)
            if check.get("sha256"):
                sha_pinned.add(norm)
            if _is_generated_path(norm):
                values = set()
                if isinstance(check.get("equals"),
                              (int, float)) and not isinstance(
                        check.get("equals"), bool):
                    values.add(float(check["equals"]))
                for needle in _needles(check, ("contains",)):
                    if isinstance(needle, str) and \
                            _TOTAL_NEEDLE_RE.search(needle):
                        values.update(
                            float(n.replace(",", ""))
                            for n in re.findall(
                                r"(?<![\d.])\d[\d,]*(?:\.\d+)?"
                                r"(?![\d.])", needle))
                if values:
                    generated_numeric.setdefault(
                        norm, set()).update(values)
        if check.get("type") == "command" and any(
                isinstance(n, str) and re.fullmatch(
                    r"[0-9a-fA-F]{64}", n.strip())
                for n in _needles(check, ("stdout_contains",))):
            # sha256sum-style pin: a full hash needle on a
            # command naming the input pins it like sha256.
            for ref in re.findall(
                    r"[\w./-]+\.(?:csv|tsv|json|jsonl|ndjson|"
                    r"xml|yaml|yml|xlsx|parquet)\b",
                    _command_text(check).replace("\\", "/")):
                sha_pinned.add(_norm_claim_path(ref))
    command_inputs = []
    stdout_totals = False
    fixture_inputs = False
    for check in checks:
        if check.get("type") != "command" \
                or _is_test_runner_command(check):
            continue
        inputs, _outputs = _command_data_args(check)
        if inputs and all(_is_fixture_path(p) for p in inputs):
            # Totals derived from an authored fixture/sample
            # are a test, not provided data.
            fixture_inputs = True
        inputs = [p for p in inputs if not _is_fixture_path(p)]
        if not inputs:
            continue
        strong = [p for p in inputs if any(
            seg in _INPUT_DIR_SEGMENTS
            for seg in p.split("/")[:-1])]
        # One root-level data file is generic conversion until
        # totals say otherwise; two or more data inputs, or
        # any under a data/input-style directory, is the
        # existing-input shape.
        command_inputs += strong if strong else (
            inputs if len(set(inputs)) >= 2 else [])
        if any(isinstance(n, str)
               and _TOTAL_NEEDLE_RE.search(n)
               for n in _needles(check, ("stdout_contains",))):
            stdout_totals = True
    command_inputs = list(dict.fromkeys(command_inputs))
    totals_pinned = stdout_totals or bool(generated_numeric)
    structural = bool(command_inputs and totals_pinned)
    # Generated numbers with no identifiable input: the same
    # exact value pinned across two report/summary/README
    # artifacts, with a totals/report task, still needs the
    # consistent_values leg (there is no input to hash).
    generated_only = False
    if not structural and not fixture_inputs \
            and len(generated_numeric) >= 2 \
            and _METRIC_RE.search(task_text):
        seen = set()
        for values in generated_numeric.values():
            if seen & values:
                generated_only = True
            seen |= values
    structural_gaps = []
    if structural or generated_only:
        consistent_tied = any(
            sources
            & (set(generated_numeric) | set(command_inputs)
               | {p for p in (
                   _norm_claim_path(c["path"]) for c in checks
                   if isinstance(c.get("path"), str))
                  if _is_generated_path(p)})
            for sources in consistent_sources)
        # Sample totals asserted on the input itself (row
        # count / exact value counted from it) tie the numbers
        # to the input without a second generated artifact.
        sample_totals = any(
            isinstance(c.get("path"), str)
            and _norm_claim_path(c["path"]) in command_inputs
            and ((_num(c.get("min_rows")) or 0) >= 1
                 or "equals" in c)
            for c in checks)
        if structural:
            unpinned = [p for p in command_inputs
                        if p not in sha_pinned]
            if unpinned:
                names = ", ".join(
                    p.rsplit("/", 1)[-1] for p in unpinned[:4])
                structural_gaps.append(
                    "command reads existing input data file(s) "
                    f"{names} and pins totals from them, but "
                    "no sha256 pin on each input (lock them "
                    "before the work with showproof lock-inputs "
                    "+ claim input_lock, or sha256-pin each; "
                    "task/claim not saying provided/seed does "
                    "not make them authored data)")
        if not consistent_tied and not has_recount \
                and not sample_totals:
            structural_gaps.append(
                "report/summary/README numbers pinned without "
                "consistent_values tying them to sample/output "
                "totals, a recount, or sample totals counted "
                "from the input")

    # Final2 trap: the claim called its own sample_in an
    # "un-claimed seed fixture", so input_named fired while
    # sample_in matched no input-path pattern -- pinning every
    # sample file by sha256 (the prescribed fix) never cleared
    # the cap. When every sample file a command reads is
    # sha256-pinned, the input is pinned whatever the claim
    # text calls it; only a distinct referenced input left
    # unpinned, or the structural data-input shape above,
    # still gaps. Static: "every" = every sample file the
    # claim references under the command-read sample path.
    referenced = {_norm_claim_path(p) for c in checks
                  for p in check_paths(c)}
    sample_inputs = []
    for check in checks:
        if check.get("type") != "command" \
                or _is_test_runner_command(check):
            continue
        data_inputs, _outs = _command_data_args(check)
        sample_inputs += [
            p for p in data_inputs
            if _SAMPLE_PATH_RE.search(p) or _is_fixture_path(p)]
        pending = [check.get("command", "")]
        while pending:
            for _op, words in _segments(pending.pop()):
                words = _unwrap(words)
                if not words:
                    continue
                program, args = _program_args(words)
                inner = _shell_inner(program, args)
                if inner:
                    pending.append(inner)
                    continue
                skip_next = False
                script_seen = False
                for index, token in enumerate(args):
                    if skip_next:
                        skip_next = False
                        continue
                    if token.startswith("-") and token != "-":
                        flag, eq, value = token.partition("=")
                        flag = flag.lower()
                        if flag in _INPUT_FLAGS:
                            target = value if eq else (
                                args[index + 1]
                                if index + 1 < len(args) else "")
                            if target:
                                path = _norm_claim_path(target)
                                if _SAMPLE_PATH_RE.search(path) \
                                        or _is_fixture_path(path):
                                    sample_inputs.append(path)
                            skip_next = not eq
                        elif not eq and flag in (
                                _OUTPUT_FLAGS | _VALUE_FLAGS
                                | {"-c", "-e", "--eval", "-m"}):
                            skip_next = True
                        continue
                    if "=" in token or "://" in token \
                            or "*" in token:
                        continue
                    path = _norm_claim_path(token)
                    if not script_seen and path.endswith(
                            (".py", ".js", ".mjs", ".rb",
                             ".sh", ".ts")):
                        script_seen = True
                        continue
                    # First positional is the input candidate;
                    # later positionals are outputs (sample_out
                    # must not demand pins on its manifest).
                    if _SAMPLE_PATH_RE.search(path) \
                            or _is_fixture_path(path):
                        sample_inputs.append(path)
                    break
    sample_inputs = list(dict.fromkeys(sample_inputs))

    def _sample_pinned(ref):
        if ref in sha_pinned:
            return True
        under = [p for p in referenced
                 if p.startswith(ref.rstrip("/") + "/")]
        return bool(under) and all(
            p in sha_pinned for p in under)

    distinct_input_unpinned = bool(
        input_checks and not input_pinned
        and not has_consistent and not has_recount)
    if sample_inputs and not structural \
            and not distinct_input_unpinned \
            and all(_sample_pinned(r) for r in sample_inputs):
        return []

    gaps = []
    if input_named and not input_checks and not lock_inputs:
        gaps.append(
            "provided seed/input data unchecked (no seed hash "
            "or source check); exact exit: lock the inputs "
            "before the work (showproof lock-inputs, claim "
            "input_lock) or sha256-pin every sample file the "
            "command reads, tie totals with "
            "consistent_values/recount, or drop the seed/"
            "provided wording if the sample is self-created")
    elif input_named and not input_pinned \
            and not has_consistent and not has_recount:
        gaps.append(
            "provided seed/input referenced without a hash, "
            "consistent_values, or recount pin; exact exit: "
            "sha256-pin every sample file the command reads, "
            "or drop the seed/provided wording if the sample "
            "is self-created")
    if structural:
        # The shape-based labels name the exact inputs and
        # missing legs; the word-based labels above would only
        # restate the same defect less precisely.
        return structural_gaps
    if sample_exact and input_named and not has_consistent \
            and not has_recount and not structural_gaps:
        gaps.append("exact values pinned only on a self-created "
                    "sample, with no seed/sample totals "
                    "consistency (sha256-pinning every "
                    "command-read sample file clears this)")
    if readme_numeric and _METRIC_RE.search(task_text) \
            and not has_consistent and not has_recount \
            and (input_named or sample_exact) \
            and not structural_gaps:
        gaps.append("README/report numbers without "
                    "consistent_values against source/sample "
                    "totals")
    return gaps + structural_gaps


def proof_strength(claim) -> dict:
    """Score a claim dict or Claim object. Pure static analysis.

    Returns {score, grade, weak, components, suggestions, cap}
    where each component is {points, max, detail}. Weak is
    score < 50. When the silent coach speaks (see
    next_best_check) the result also carries "next_best".
    """
    checks = _checks_of(claim)
    if not checks:
        # Neutral visual/freshness half-credit (7.5 + 5) scored a
        # claim with no checks at all 13/100 -- above a real
        # exists-only check (9). No checks is no proof: floor 0.
        # (parse_claim/load_claim reject empty checks; this is
        # the raw-dict surface.)
        empty = {
            "score": 0,
            "grade": "weak",
            "weak": True,
            "components": {
                "coverage": {"points": 0, "max": 25,
                             "detail": "0 effective check(s), "
                                       "0 facet(s)"},
                "specificity": {"points": 0, "max": 30,
                                "detail": "no assertions"},
                "visual": {"points": 0, "max": 15,
                           "detail": "no visual evidence"},
                "freshness": {"points": 0, "max": 10,
                              "detail": "no evidence to keep fresh"},
                "command": {"points": 0, "max": 20,
                            "detail": "no command check"},
            },
            "suggestions": ["add at least one check; a claim "
                            "with no checks proves nothing"],
            "cap": None,
        }
        coach = next_best_check(empty)
        if coach:
            empty["next_best"] = coach
        return empty
    suggestions = []
    # Artifact identity resolves against the claim file's
    # directory (a raw dict resolves against the cwd, as the
    # engine would), so relative and absolute spellings of one
    # file group together instead of scoring as independent.
    base = getattr(claim, "base_dir", None)
    if not base and isinstance(claim, dict) \
            and claim.get("source_path"):
        base = os.path.dirname(
            os.path.abspath(claim["source_path"]))
    base = os.path.abspath(base or ".")
    # command_assessment re-lexes the command line; specificity,
    # coverage weight and the command component each asked.
    assessed_cache = {}

    def assessed(check):
        key = id(check)
        if key not in assessed_cache:
            assessed_cache[key] = command_assessment(check)
        return assessed_cache[key]

    # --- specificity (30), computed first: coverage weights by it -----
    # Within a near-duplicate group the best check counts in full,
    # the rest at a quarter (capped): split assertions still add a
    # little, copies do not multiply. Across groups contributions
    # decay after the first two, so ten trivial pins (equals "ok"
    # on ten files, min_bytes 101 ten times) cannot pad specificity
    # to what two real assertions earn; a thorough claim's raw
    # total is far past the cap either way.
    groups = {}
    group_keys = []  # per check, reused by the facet loop below:
    # _group_key/_artifact_key re-normalize paths (and re-lex
    # command lines) on every call, and a huge claim paid that
    # three times per check.
    for check in checks:
        key = _group_key(check, base)
        group_keys.append(key)
        groups.setdefault(key, []).append(check)
    registry = _NeedleRegistry(base)
    group_specificity = {}
    # Registry credit is sequential (substring needles earn 0
    # after their container), so process groups longest-needle
    # first with a deterministic tie-break: permuting the claim's
    # checks must not change the score. The same claim scored
    # 30 or 36 depending on check order before this.
    def _longest_needle(group):
        return max((len(_visible_text(n)) for c in group
                    for n in _needles(c, _POSITIVE_NEEDLE_FIELDS)),
                   default=0)

    # Canonical type rank first (artifact evidence before the
    # command that re-asserts it -- a command needle quoting the
    # artifact needle must not steal its credit), then longest
    # needle, then a deterministic tie-break.
    _rank = {"video": 0, "audio": 1, "video-score": 2,
             "image": 3, "screenshot": 3, "diff": 4, "url": 5,
             "file": 6, "text": 6, "json": 6, "document": 6,
             "data": 6, "archive": 6, "git": 7, "command": 8}
    _subrank = {"file": 0, "text": 1, "json": 2, "document": 3,
                "data": 4, "archive": 5}
    ordered_groups = sorted(
        groups.items(),
        key=lambda item: (
            _rank.get(item[1][0].get("type"), 6) if item[1] else 6,
            -_longest_needle(item[1]),
            _subrank.get(item[1][0].get("type"), 0) if item[1]
            else 0,
            repr(item[0])))
    for key, group in ordered_groups:
        group = sorted(
            group,
            key=lambda c: (-_longest_needle([c]),
                           repr(sorted(c.items(),
                                       key=lambda kv: str(kv[0])))))
        scored = sorted(
            (_specificity(c, registry, base,
                          assessed(c) if c.get("type") == "command"
                          else None) for c in group),
            reverse=True)
        group_specificity[key] = scored[0] + min(
            2.0, 0.25 * sum(scored[1:]))
    # A video-score has no duration field of its own: without a
    # sibling video/audio check asserting min_duration on the
    # same path, a polished 1-second clip earns the score
    # credit of the claimed film. Cap its specificity/visual
    # quality until duration is asserted somewhere.
    _duration_paths = {
        _path_key(c.get("path"), base) for c in checks
        if c.get("type") in ("video", "audio")
        and (_num(c.get("min_duration")) or 0) >= 2
        and c.get("path")}

    def _quality(check):
        quality = _visual_quality(check, base)
        if check.get("type") == "video-score" and _path_key(
                check.get("path"), base) not in _duration_paths:
            quality = min(quality, 5.0)
        return quality

    for key, group in groups.items():
        if group and group[0].get("type") == "video-score" \
                and _path_key(group[0].get("path"), base) \
                not in _duration_paths:
            group_specificity[key] = min(
                group_specificity[key], 2.5)
    # One artifact wearing five content-type hats (file+text+json+
    # data+document on one path) is one piece of evidence: its
    # content specificity caps at 20 however the assertions are
    # split across type names. Honest document/data templates
    # stack three content checks on one path and stay under it.
    by_artifact = {}
    for key, group in groups.items():
        if group and group[0].get("type") in _CONTENT_TYPES:
            by_artifact.setdefault(key[1], []).append(key)
    for keys in by_artifact.values():
        total = sum(group_specificity[k] for k in keys)
        if total > 20:
            for k in keys:
                group_specificity[k] *= 20 / total
    # Same-class repetition decay: the third, fourth, ... group
    # of one evidence class (content types together, however
    # the type names alternate) on a NEW artifact halves each
    # time. Eight files with a needle+101 bytes each maxed
    # specificity at 30 and outscored an honest file+tests
    # claim; thorough claims assert on at most two artifacts
    # per class (or stack facets on one artifact, counted once
    # here) and are untouched.
    classed = []
    for key, group in groups.items():
        ctype = group[0].get("type") if group else None
        klass = "content" if ctype in _CONTENT_TYPES else ctype
        classed.append((group_specificity[key], klass, key[1]))
    classed.sort(key=lambda item: (-item[0], repr(item[1]),
                                   repr(item[2])))
    contributions = [points for points, _k, _a in classed]
    seen_artifacts = {}
    raw_specificity = 0.0
    for i, (points, klass, artifact) in enumerate(classed):
        per_class = seen_artifacts.setdefault(klass, {})
        if artifact not in per_class:
            per_class[artifact] = len(per_class) + 1
        ordinal = per_class[artifact]
        raw_specificity += points \
            * (1.0 if i < 3 else 0.65 if i == 3 else 0.45) \
            * 0.5 ** max(0, ordinal - 2)
    specificity = min(30, raw_specificity)
    if any(len(artifacts) > 2
           for artifacts in seen_artifacts.values()):
        suggestions.append(
            "many checks of one kind on many artifacts decay: "
            "a pile of similar content checks is not "
            "independent proof — add a command, visual, or "
            "other-kind check instead of more of the same")
    if registry.truncated:
        suggestions.append(
            "needle credit truncated: this claim carries more "
            "needles than strength will score (20,000 credited "
            "needles / bounded substring work); needles past "
            "the budget earned no specificity. Split the claim "
            "or drop redundant needles — validation caps a "
            "claim at 20,000 needles total")
    if specificity < 12:
        suggestions.append("assert specific content: a long `contains` "
                           "needle from the real output, `equals`, "
                           "`sha256`, or real min_bytes/min_duration — "
                           "existence alone proves nothing")

    # --- coverage: independent checks + facet diversity (25) ----------
    # Near-duplicates (same type, same artifact, same test runner)
    # count once, and each group counts by its substance: a check
    # asserting nothing (file exists, echo, not_contains of an
    # invented string) is a quarter of a check, so padding the list
    # with trivial checks cannot buy coverage. Content facets cap
    # at two for diversity — ten files are not ten kinds of proof.
    def _group_weight(key, group):
        spec = group_specificity[key]
        # Zero-specificity padding (exists-only, key-only,
        # size-only, trivial command) earns no coverage
        # (round 13): a pile of nothing-asserting checks
        # aggregated to a full effective check before.
        weight = (1.0 if spec >= 3 else 0.75 if spec >= 1.5
                  else 0.5 if spec > 0 else 0.0)
        for check in group:
            if check.get("type") == "command":
                points = assessed(check)["points"]
                weight = max(weight, 1.0 if points >= 15 else
                             0.75 if points >= 8 else
                             0.5 if points > 1 else 0.0)
            elif check.get("type") in VISUAL_TYPES:
                quality = _quality(check)
                weight = max(weight, 1.0 if quality >= 8 else
                             0.5 if quality > 5 else 0.25)
        if group and all(_check_discounted(c) for c in group):
            weight = min(weight, 0.25)
        if group and all(size_only_check(c)
                         and c.get("exists") is not False
                         for c in group):
            # Padding earns no coverage either (round 13):
            # five padded artifacts bought near-max coverage
            # beside one command at half weight each.
            weight = 0.0
        return weight

    weights = {key: _group_weight(key, group)
               for key, group in groups.items()}
    # Trivial groups (weight <= 0.5: absence-only, exists-only,
    # vendored/fixture, dimension-free visual) contribute at
    # most one effective check in aggregate. Eight
    # not_contains-only files summed to 4.0 effective and
    # bought 23/25 coverage -- near the maximum -- on checks
    # asserting nothing is there. Substantive groups are
    # untouched, and one or two trivial checks beside real
    # proof still count their fraction.
    effective = sum(w for w in weights.values() if w > 0.5) \
        + min(1.0, sum(w for w in weights.values() if w <= 0.5))
    facets = set()
    for check, key in zip(checks, group_keys):
        if weights[key] < 0.5:
            continue  # a trivial check adds no kind of evidence
        # Content types are never command-family groups, so the
        # group key's second element is the artifact key.
        # An image+screenshot pair on one file is one facet
        # (visual-file group), not two kinds of evidence.
        facets.add(("content", key[1])
                   if check.get("type") in _CONTENT_TYPES
                   else ("visual-file", key[1])
                   if key[0] == "visual-file"
                   else check.get("type"))
    content_facets = sum(
        1 for f in facets
        if isinstance(f, tuple) and f[0] == "content")
    distinct = len(facets) - content_facets + min(2, content_facets)
    # Piecewise-linear through the old integer anchors
    # (1->6, 2->12, 3->17, 4+->20) so fractional effective counts
    # from substance weighting interpolate instead of cliffing.
    anchors = [(0, 0.0), (1, 6.0), (2, 12.0), (3, 17.0), (4, 20.0)]
    count_points = 20.0
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:]):
        if effective <= x1:
            count_points = y0 + (y1 - y0) * (effective - x0) / (x1 - x0)
            break
    diversity_points = {0: 0, 1: 0, 2: 3, 3: 5}.get(distinct, 5)
    coverage = round(count_points + diversity_points, 2)
    if effective < 3:
        suggestions.append("add independent checks (content + command, "
                           "or artifact + visual); one check is easy "
                           "to pass by accident")
    if distinct < 2 and checks:
        suggestions.append("use more than one check type; independent "
                           "evidence is harder to fake")
    if len(groups) < len(checks):
        suggestions.append("near-duplicate checks on the same artifact "
                           "score once; assert on something independent "
                           "instead of splitting one assertion")
    if checks and effective < len(groups):
        suggestions.append("existence-only and trivial checks count "
                           "a fraction toward coverage; give each "
                           "check a real assertion instead of padding "
                           "the list")
    # --- visual evidence (15) -------------------------------------------
    visual_checks = [c for c in checks if c.get("type") in VISUAL_TYPES]
    if isinstance(claim, dict):
        task_text = f"{claim.get('task','')} {claim.get('claim','')}"
    else:
        task_text = f"{getattr(claim,'task','')} {getattr(claim,'claim','')}"
    visual_task = bool(_VISUAL_TASK_RE.search(task_text))
    if not visual_checks and not visual_task:
        # A code/data claim should not need a screenshot to be strong;
        # half credit, and no nagging suggestion.
        visual = 7.5
    elif not visual_checks:
        visual = 0
        suggestions.append("add visual evidence (screenshot/image/video "
                           "check) — especially for visual work, a file "
                           "existing does not prove it looks right")
    else:
        visual = max(_quality(c) for c in visual_checks)
        # Corroboration bonus only from a second substantive visual
        # group; four 1x1 images corroborate nothing.
        strong_visual_groups = {
            _group_key(c, base) for c in visual_checks
            if _quality(c) >= 8}
        if len(strong_visual_groups) >= 2:
            visual += 1.5
        visual = min(15, visual)
        best_dims = max(
            [max([_num(c.get(f)) or 0 for f in
                  ("width", "height", "min_width", "min_height")])
             for c in visual_checks] or [0])
        if best_dims < 160 and not any(
                c.get("type") in ("diff", "video-score")
                and _quality(c) >= 8 for c in visual_checks):
            suggestions.append("assert real visual dimensions "
                               "(min_width/min_height at export size) "
                               "so a thumbnail or wrong export cannot "
                               "pass; 1x1 asserts nothing")

    # --- freshness (10) ---------------------------------------------------
    # Effective window per check, as the engine applies it: a
    # per-check max_age_seconds overrides the claim-level one.
    # Scoring the top level alone let a tight claim window
    # every check overrode wide earn full freshness (and
    # punished the honest mirror: wide top, tight per-check).
    # Inline self-carrying checks, exists:false, and url-only
    # screenshots have no file mtime to recycle.
    fresh_checks = [
        c for c in checks if c.get("type") in FRESH_TYPES
        and c.get("exists") is not False
        and not inline_self_carrying(c)
        and not (c.get("type") == "screenshot"
                 and not c.get("path"))]
    top_age = _max_age_of(claim)
    effective_ages = []
    for c in fresh_checks:
        age = c.get("max_age_seconds")
        effective_ages.append(
            _num(age) if age is not None else top_age)
    aged = [age for age in effective_ages if age is not None]
    overrides = any(c.get("max_age_seconds") is not None
                    for c in fresh_checks)
    if not fresh_checks:
        freshness = 5  # nothing recyclable; neutral, not rewarded fully
        fresh_detail = "no file-like evidence to recycle"
    elif len(aged) == len(fresh_checks) and not overrides:
        freshness = _freshness_points(top_age)
        fresh_detail = f"max_age_seconds={top_age:g} on the whole claim"
        if freshness < 10:
            suggestions.append("narrow max_age_seconds (a day or less): "
                               "a window of weeks lets evidence from "
                               "an old run pass as new proof")
    elif len(aged) == len(fresh_checks):
        freshness = min(9.0, min(_freshness_points(age)
                                 for age in aged))
        fresh_detail = ("effective max_age_seconds on every "
                        "file-like check (per-check overrides "
                        "the claim window)")
        if freshness < 9:
            suggestions.append("narrow the effective "
                               "max_age_seconds (a day or less; a "
                               "per-check window overrides the "
                               "claim-level one) so stale evidence "
                               "cannot pass as new")
    elif aged:
        quality = sum(_freshness_points(age) for age in aged) \
            / len(aged)
        freshness = round(5 * (len(aged) / len(fresh_checks))
                          * (quality / 10), 2)
        fresh_detail = (f"max_age_seconds on {len(aged)}/"
                        f"{len(fresh_checks)} file-like checks")
        suggestions.append("set max_age_seconds on every file-like "
                           "check (or once at the top level) so stale "
                           "evidence cannot pass as new")
    else:
        freshness = 0
        fresh_detail = "no freshness limit; old evidence would pass"
        suggestions.append("set max_age_seconds so evidence from a "
                           "previous run cannot be recycled")

    # --- command meaningfulness (20) --------------------------------------
    command_checks = [c for c in checks if c.get("type") == "command"]
    if not command_checks:
        command = 0
        command_detail = "no command check; nothing proves it runs"
        # A render/dataset claim with exact artifact assertions can
        # be strong without a token command; only nag when the rest
        # of the proof is not already carrying it.
        if coverage + specificity + visual + freshness < 75:
            suggestions.append("add a command check that runs the real "
                               "thing (tests, build, or the program "
                               "itself)")
    else:
        best = max((assessed(c) for c in command_checks),
                   key=lambda a: a["points"])
        command, command_detail = best["points"], best["detail"]
        if best["trivial"]:
            suggestions.append("replace the trivial command with one "
                               "that runs the real work; echo, "
                               "--version, and inline print pass even "
                               "when nothing exists")
        elif best["masked"]:
            suggestions.append("unmask the command: a trailing "
                               "`|| true`, `; echo`, or `| cat` makes "
                               "the check pass even when the real "
                               "command fails")
        elif command < 15:
            suggestions.append("run a recognisable test/build/program "
                               "command and assert its output or test "
                               "count, not just exit 0")

    components = {
        "coverage": {"points": coverage, "max": 25,
                     "detail": f"{effective:g} effective check(s), "
                               f"{distinct} facet(s)"
                               + (f" ({len(checks)} checks before "
                                  f"near-duplicate collapse)"
                                  if len(groups) < len(checks)
                                  else "")},
        "specificity": {"points": specificity, "max": 30,
                        "detail": "specific needles/hashes/values/"
                                  "sizes asserted"},
        "visual": {"points": visual, "max": 15,
                   "detail": (f"{len(visual_checks)} visual check(s)"
                              if visual_checks else
                              "no visual evidence"
                              + ("" if visual_task else
                                 " (task not visual; half credit)"))},
        "freshness": {"points": freshness, "max": 10,
                      "detail": fresh_detail},
        "command": {"points": command, "max": 20,
                    "detail": command_detail},
    }
    # Conventional rounding (round() is bankers: 74.5 -> 74).
    score = int(math.floor(
        sum(c["points"] for c in components.values()) + 0.5))
    score = max(0, min(100, score))
    cap = None  # set when a ceiling below the component sum bites
    # Trivial-pin ceiling: freshness plus a pile of small exact
    # pins (equals "ok" x5, min_bytes 101 x10) is still fakeable
    # by writing those files; without one substantial assertion,
    # a real command, or real visual evidence it stays weak.
    if contributions and max(contributions) <= 3.5 \
            and command < 8 and not any(
                _quality(c) >= 8 for c in visual_checks):
        if score > 49:
            score = 49
            cap = {"points": 49, "reason": "trivial-pin ceiling"}
        suggestions.insert(0, "every assertion here is a trivial "
                              "pin; add one substantial check (a "
                              "real command, visual evidence, or a "
                              "specific content/hash assertion)")
    # An unfilled scaffold is shaped like strong proof and proves
    # nothing: placeholders cap the score weak until replaced.
    # not_contains needles are exempt: "not_contains: REPLACE_ME"
    # is a gate asserting the placeholder is ABSENT (scaffold sets
    # it on text/data/json/document checks), not an unfilled
    # placeholder — counting it capped every honest scaffold weak
    # forever, even after the artifact was fixed. The command
    # stdout/stderr_not_contains gates are the same shape.
    try:
        clean_checks = [
            {k: v for k, v in c.items()
             if k not in ("not_contains", "stdout_not_contains",
                          "stderr_not_contains")}
            if isinstance(c, dict) else c for c in checks]
        if isinstance(claim, dict):
            blob_source = {"task": claim.get("task", ""),
                           "claim": claim.get("claim", ""),
                           "checks": clean_checks}
        else:
            blob_source = {"task": getattr(claim, "task", ""),
                           "claim": getattr(claim, "claim", ""),
                           "checks": clean_checks}
        # Flatten raw strings, not JSON: dumps escapes tab (and
        # with ensure_ascii, NBSP/zero-width) separators, so a
        # placeholder respelled with one lint-flagged but
        # escaped the cap in the blob.
        parts = []

        def _flatten(obj):
            if isinstance(obj, str):
                parts.append(obj)
            elif isinstance(obj, dict):
                for key, value in obj.items():
                    _flatten(key)
                    _flatten(value)
            elif isinstance(obj, (list, tuple)):
                for value in obj:
                    _flatten(value)

        _flatten(blob_source)
        blob = "\n".join(parts)
    except (TypeError, ValueError, RecursionError):
        blob = ""
    if _placeholder_search(blob):
        if score > 49:
            score = 49
            cap = {"points": 49,
                   "reason": "REPLACE_ME placeholders"}
        suggestions.insert(0, "replace every REPLACE_ME placeholder "
                              "with the real artifact/assertion; an "
                              "unfilled scaffold is capped weak")
    # Claim-term coverage ceiling: strong checks about other
    # work are still shallow proof of THIS claim (the agent
    # marking its own homework with an easy generic suite).
    # Near-zero coverage of the salient task/claim terms caps
    # at moderate; the PASS stands, labelled. See
    # claim_term_coverage for what counts as covering.
    # Pass the claim itself, not the joined task_text: display
    # safety redacts task/claim as separate fields (see
    # _display_safe_term_canons), and the joined string would
    # invent label/value pairs across the seam.
    coverage_gap = _claim_coverage_gap(claim, checks)
    if coverage_gap is not None:
        shown_terms = ", ".join(coverage_gap["uncovered"][:6])
        # Every uncovered term may be display-unsafe (a path in
        # the task); then name none rather than "terms ()".
        named = f" ({shown_terms})" if shown_terms else ""
        advice = ("checks do not mention the claimed work's key "
                  f"terms{named}: assert on the claimed "
                  "work itself (a check naming its artifact, "
                  "output, or behaviour), or narrow task/claim "
                  "to what is actually checked; check names, "
                  "absence needles, and echo commands do not "
                  "count as coverage")
        if score > 74:
            score = 74
            cap = {"points": 74,
                   "reason": "claim terms not covered by checks"}
            suggestions.insert(0, advice)
        elif score >= 50:
            suggestions.append(advice)
    # Own-checks ceiling: needles/equals/stdout expected values
    # the claimant copied from its own deliverable pass by
    # construction, however specific they are. Without one
    # independent anchor (see independent_anchor) the claim
    # cannot clear the --min-strength 80 final gate; with only
    # a runner anchoring tests the task itself asked to write,
    # it cannot read excellent -- the tests prove they pass,
    # not that they test the right thing, until an acceptance
    # spec or second route is named. The PASS stands, labelled.
    # Deliverable coverage ceiling: named deliverables nobody
    # checked (or only a weakened size bound) shipped unfinished
    # behind a strength-93 PASS. Cap below the final gate until
    # each named deliverable carries a content check -- fill the
    # template route's slots for it, do not overwrite them with
    # weaker bounds.
    # Git self-pin ceiling: pinning HEAD (or the HEAD SHA
    # beside clean:true with claim.json inside the repo) moves
    # every time the claim is committed/amended to satisfy it;
    # the amend loop cannot converge. Cap below the gate until
    # the pin is a parent/pre-claim commit or branch+clean.
    self_pins = git_self_pin_gap(claim, checks)
    if self_pins:
        if score > 79:
            score = 79
            cap = {"points": 79,
                   "reason": "git contains_commit self-pin "
                             "(HEAD/claim commit)"}
        if score >= 75:
            suggestions.insert(
                0, "git contains_commit self-pin: "
                   + ", ".join(
                       f"{g['check']} pins {g['pin']!r}"
                       for g in self_pins[:3])
                   + ", so strength caps at 79 -- "
                   + self_pins[0]["fix"])
    deliverable_gaps = deliverable_coverage_gap(claim, checks)
    if deliverable_gaps:
        if score > 79:
            score = 79
            cap = {"points": 79,
                   "reason": "named deliverable unchecked "
                             "or weakly checked"}
        if score >= 75:
            suggestions.insert(
                0, deliverable_coverage_message(
                    deliverable_gaps))
    anchor = independent_anchor(claim, checks, assessed=assessed)
    input_gaps = provided_input_gap(
        claim, checks, anchor_kinds=anchor["kinds"])
    if input_gaps:
        if score > 79:
            score = 79
            cap = {"points": 79,
                   "reason": "provided/existing input unpinned "
                             "or totals untied"}
        if score >= 75:
            suggestions.insert(
                0, "provided-input coverage gap: "
                   + "; ".join(input_gaps[:3])
                   + ", so strength caps at 79 -- pin the seed/"
                     "input data files a command reads (sha256 "
                     "each), tie sample and README/"
                     "report totals to it with consistent_values, "
                     "or recount from the seed instead of "
                     "pinning invented sample values")
    # An unpinned runner caps even beside a real anchor: the
    # other route proves its own facet, never that the visible
    # tests this claim presents were not deleted/weakened.
    if anchor.get("unpinned_runner"):
        if score > 79:
            score = 79
            cap = {"points": 79,
                   "reason": "test-runner anchor unpinned "
                             "(test files not locked in "
                             "input_lock before the work; a "
                             "sha256 pin in the claim anchors "
                             "nothing)"}
        if score >= 75:
            suggestions.insert(
                0, "test-runner anchor unpinned: "
                   + ", ".join(
                       anchor["unpinned_test_files"][:4])
                   + " not pinned, so deleting/weakening "
                     "them is invisible to this receipt and "
                     "strength caps at 79 -- " + _RUNNER_PIN_FIX)
    elif not anchor["has_anchor"]:
        if score > 79:
            score = 79
            cap = {"points": 79,
                   "reason": "no independent anchor "
                             "(own checks only)"}
        if score >= 75:
            suggestions.insert(
                0, "no independent anchor: every expected "
                   "value here can be copied from the "
                   "deliverable itself, so strength caps "
                   "at 79 -- " + _ANCHOR_FIX)
    elif anchor["own_tests"]:
        if score > 89:
            score = 89
            cap = {"points": 89,
                   "reason": "own tests without acceptance spec"}
        if score >= 75:
            suggestions.insert(
                0, "tests written and claimed in the same task, "
                   "anchored only by their own runner: strength "
                   "caps at 89 until an acceptance-spec check "
                   "or a second independent route (recount, "
                   "source, baseline) is named")
    elif anchor["copied_expected"] and score >= 75:
        suggestions.append(
            "one exact expected value is repeated across checks "
            "with no recount/source route deriving it: both "
            "copies can come from the same wrong deliverable -- "
            + _COPIED_FIX)
    # Source-text ceiling: code proved by its text (file
    # contains / grep) with no behaviour check beside it
    # caps below the gate, however strong the anchor proving
    # a different facet is. Add a test/entry check, or drop
    # the source-text check it cannot support.
    source_gap = source_text_gap(claim, checks)
    if source_gap:
        if score > 79:
            score = 79
            cap = {"points": 79,
                   "reason": "source-text assertions without "
                             "a behaviour check"}
        if score >= 75:
            suggestions.insert(
                0, "source-text assertions ("
                + ", ".join(source_gap[:4])
                + ") prove the code by its text, not its "
                  "behaviour -- a comment carrying the needle "
                  "passes while behaviour stays broken, so "
                  "strength caps at 79. Add a test-run or "
                  "entry-point check, or drop the source-text "
                  "check")
    # Requirements coverage ceiling (requirements.py): partial
    # coverage caps in proportion to the mapped share of 79 --
    # always below the 80 final gate however strong the mapped
    # checks are. A strength-93 claim that never proved the
    # payment requirement is not 93 proof of the work; the
    # verdict is PARTIAL and the number must say so too.
    # Complete-but-self-declared (inline) requirements cap at
    # 89; a pinned manifest fully mapped caps nothing. Applied
    # last so it is the binding ceiling whenever it bites.
    from .requirements import strength_cap as _req_cap
    _cap = _req_cap(claim)
    if _cap is not None:
        _points, _reason = _cap
        if score > _points:
            score = _points
            cap = {"points": _points, "reason": _reason}
        if _points < 79 or score >= 75:
            suggestions.insert(
                0, f"{_reason}, so "
                   f"strength caps at {_points} -- map every "
                   f"requirement to a check that proves it "
                   f"(not_proven is honest, but it is not done), "
                   f"and pin the manifest by sha256 when a "
                   f"person/separate process defines it")
    grade = ("weak" if score < 50 else
             "moderate" if score < 75 else
             "strong" if score < 90 else "excellent")
    # Self-comparisons and self-carrying URLs earn nothing above;
    # say so, so the author fixes the check instead of wondering
    # why the score did not move.
    if any(_self_diff(c, base) or _self_baseline(c, base)
           for c in checks):
        suggestions.append("a diff/baseline against the same file "
                           "always matches; compare against an "
                           "independent before/baseline artifact")
    if any(_data_url(c) for c in checks):
        suggestions.append("a data:/javascript:/about: URL carries "
                           "its own body and proves nothing; check "
                           "the served page or the file instead")
    if any(inline_self_carrying(c) for c in checks):
        suggestions.append("inline text/data is carried by the "
                           "claim itself, so asserting on it "
                           "passes by construction and earns no "
                           "proof; point the check at the "
                           "artifact file instead")
    result = {
        "score": score,
        "grade": grade,
        "weak": score < 50,
        "components": components,
        "suggestions": suggestions,
        # None, or {points, reason} when a ceiling capped the
        # score below the component sum, so the breakdown always
        # explains the headline number.
        "cap": cap,
    }
    coach = next_best_check(result)
    if coach:
        result["next_best"] = coach
    return result


# ------------------------------------------------- silent strength coach --
# Suggestions are a paragraph; an agent mid-loop needs the ONE next
# check worth adding, in a few tokens, and silence when the proof
# is already strong. next_best_check picks that check from the
# component breakdown alone (deterministic: same breakdown, same
# pick, fixed tie-break order) and estimates its gain
# conservatively -- calibrated against actually adding the check
# to sample claims, where one real check also lifts coverage/
# diversity/specificity, so the estimate discounts the raw
# component deficit and never promises the cross-component bonus:
#   command      0.75 x deficit (a real test command: +20
#                component, +29..34 total in calibration claims)
#   visual       0.8 x gap to a dimensioned visual (13.5)
#   freshness    0.9 x deficit (setting max_age <= 1d is exact)
#   specificity  0.6 x min(deficit, 10, 24-points) (one strong
#                assertion saturates and decays as specificity
#                fills; +7..14 total in calibration)
#   coverage     0.5 x min(deficit, 8) (fallback only)
#   cap          gain 0 promised: while a ceiling binds, adding
#                checks gains nothing until the cap cause itself
#                is fixed, and a second cap may still bind after
#                it -- so the coach names the specific cap action
#                (pin-inputs / add-independent-anchor /
#                check-named-deliverable / ...) at ~+0 instead of
#                promising points for a check the cap will eat.
#                (The old "substantial-check~+N" under a 79 cap
#                looped agents adding checks that gained 0.)
# Ranking by raw deficit instead would pick specificity almost
# always (30-point component, rarely full) even with no command
# check at all, where the command is worth far more.

_COACH_AREAS = ("coverage", "specificity", "visual",
                "freshness", "command")


def cap_fix(reason) -> tuple:
    """(coach token, exact fix) for a strength-cap reason.

    One mapping shared by the coach token and the compact FAIL
    cap line, so the two surfaces cannot drift: the token is the
    specific action that removes THIS cap, never a generic
    "add a substantial check" (which gains 0 under the cap).
    Unknown reasons get the honest generic: fix the named cause.
    """
    text = reason if isinstance(reason, str) else ""
    low = text.lower()
    if "replace_me" in low:
        return ("replace-placeholders",
                "replace every REPLACE_ME placeholder with the "
                "real artifact/assertion")
    if "claim terms" in low:
        return ("cover-claim-terms",
                "assert on the claimed work itself (a check "
                "naming its artifact, output, or behaviour), or "
                "narrow task/claim to what is actually checked")
    if "trivial-pin" in low or "trivial pin" in low:
        return ("substantial-check",
                "add one substantial check (a real command, "
                "visual evidence, or a specific content/hash "
                "assertion)")
    if "self-pin" in low:
        return ("fix-git-self-pin",
                "pin a parent/pre-claim commit, or use "
                "branch+clean; never contains_commit HEAD/the "
                "claim commit")
    if "named deliverable" in low:
        return ("check-named-deliverable",
                "add a sufficient content check (contains "
                "needles) for each named deliverable, or narrow "
                "task/claim to what is checked")
    if "provided/existing input" in low \
            or "provided-input" in low:
        return ("pin-inputs",
                "pin the seed/input data files a command reads "
                "(sha256 each), tie sample and README/report "
                "totals to it with consistent_values, or recount "
                "from the seed instead of pinning invented "
                "sample values")
    if "no independent anchor" in low:
        return ("add-independent-anchor", _ANCHOR_FIX)
    if "own tests without acceptance" in low:
        return ("add-acceptance-spec",
                "add an acceptance-spec check or a second "
                "independent route (recount, source, baseline)")
    if "requirements" in low and "partial" in low:
        return ("map-requirements",
                "map every requirement to a check that proves "
                "it (not_proven is honest, but it is not done)")
    if "requirements" in low and ("invalid" in low
                                  or "unresolved" in low):
        return ("fix-requirements",
                "fix the requirements block so every "
                "requirement resolves and maps to a named check")
    if "requirements" in low:
        return ("pin-requirements-manifest",
                "pin the requirements manifest by sha256 (a "
                "person/separate process defines it) and map "
                "every requirement to a check that proves it")
    return ("fix-strength-cap",
            "fix the cap cause named in the cap reason; adding "
            "checks under the cap gains 0")


def _coach_number(value):
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def next_best_check(strength) -> dict | None:
    """The one next check that would raise strength most, or None.

    Silent when score >= 80 and no component is weak (<40% of
    its max, neutral half-credit excluded): strong proof needs
    no coaching. Otherwise returns {"check": token, "area":
    component, "est_gain": int} -- a compact, deterministic
    token for receipts ("next:add-command-test~+15"); under a
    binding strength cap the token is the specific cap action
    at ~+0 ("next:pin-inputs~+0"), because non-cap additions
    gain 0 there. The full prose stays in suggestions /
    `showproof lint`. Pure function
    of the breakdown, so renderers recompute it instead of
    trusting an embedded copy in a forged/old receipt.
    Malformed breakdowns stay silent rather than guess.
    """
    if not isinstance(strength, dict):
        return None
    score = _coach_number(strength.get("score"))
    components = strength.get("components")
    if score is None or not 0 <= score <= 100 \
            or not isinstance(components, dict):
        return None
    parsed = {}
    for area in _COACH_AREAS:
        comp = components.get(area)
        if not isinstance(comp, dict):
            return None
        points = _coach_number(comp.get("points"))
        maximum = _coach_number(comp.get("max"))
        if points is None or maximum is None or maximum <= 0:
            return None
        detail = comp.get("detail")
        parsed[area] = (min(max(points, 0.0), maximum), maximum,
                        detail if isinstance(detail, str) else "")

    def neutral(area):
        # Half-credit placeholders, not weak areas: a non-visual
        # task owes no screenshot, and nothing recyclable owes
        # no freshness window. Suggesting either would gain 0.
        detail = parsed[area][2]
        return (area == "visual" and "half credit" in detail) or \
            (area == "freshness" and detail.startswith(
                ("no file-like", "no evidence")))

    weak_area = any(
        points / maximum < 0.4 and not neutral(area)
        for area, (points, maximum, _d) in parsed.items())
    if score >= 80 and not weak_area:
        return None
    # A binding cap is the whole story: every non-cap addition
    # gains 0 until the cap cause is fixed, so coaching one
    # (with a promised gain) is the prove loop. Name the
    # specific cap action at an honest ~+0 -- removing this cap
    # may still leave a second cap binding, so no points are
    # promised. A cap above the score does not bind yet; it
    # only ceilings the estimates below.
    cap = strength.get("cap")
    ceiling = 100.0
    if isinstance(cap, dict) \
            and isinstance(cap.get("reason"), str) \
            and cap["reason"]:
        points_cap = _coach_number(cap.get("points"))
        if points_cap is not None and 0 <= points_cap <= 100:
            ceiling = points_cap
        if points_cap is None or score >= points_cap:
            token, _fix = cap_fix(cap["reason"])
            return {"check": token, "area": "cap",
                    "est_gain": 0}
    # (est_gain, tie-break priority, token, area); priority is
    # the fixed order command > visual > freshness >
    # specificity > coverage.
    candidates = []
    points, maximum, detail = parsed["command"]
    if points < 15:
        candidates.append((
            int((maximum - points) * 0.75), 4,
            "add-command-test" if detail.startswith("no command")
            else "fix-command", "command"))
    points, maximum, detail = parsed["visual"]
    if points < 11 and not neutral("visual"):
        candidates.append((
            int((13.5 - points) * 0.8), 3,
            "add-visual-dims" if detail.startswith("no visual")
            else "visual-dims", "visual"))
    points, maximum, detail = parsed["freshness"]
    if points < 9 and not neutral("freshness"):
        candidates.append((int((maximum - points) * 0.9), 2,
                           "max-age-1d", "freshness"))
    points, maximum, detail = parsed["specificity"]
    if points < 20:
        candidates.append((
            int(min(maximum - points, 10,
                    max(2.0, 24 - points)) * 0.6), 1,
                           "specific-content", "specificity"))
    points, maximum, detail = parsed["coverage"]
    if points < 17:
        candidates.append((int(min(maximum - points, 8) * 0.5), 0,
                           "independent-check", "coverage"))
    candidates = [c for c in candidates if c[0] >= 1]
    if not candidates:
        return None
    est, _priority, token, area = max(candidates)
    # Never promise past the ceiling (100, or a not-yet-binding
    # cap): a 78 with a weak area cannot gain 15, and a 78
    # under a 79 cap cannot gain more than 1.
    est = min(est, int(ceiling - score))
    if est < 1:
        return None
    return {"check": token, "area": area, "est_gain": est}


def next_best_token(strength) -> str | None:
    """Compact receipt token, e.g. "add-command-test~+15"."""
    coach = next_best_check(strength)
    if coach is None:
        return None
    return f"{coach['check']}~+{coach['est_gain']}"


def strength_line(strength: dict) -> str:
    """One-line rendering for verdicts and lint output."""
    cap = strength.get("cap")
    line = (f"Proof strength: {strength['score']}/100 "
            f"({strength['grade']}"
            + (f", capped: {cap['reason']}" if cap else "") + ")")
    token = next_best_token(strength)
    if token:
        line += f" next:{token}"
    if strength["weak"]:
        line += (" — WEAK proof: this claim could pass even if the "
                 "work were fake. Strengthen the checks (see "
                 "`showproof lint`).")
    return line


def validate_min_strength(value) -> int:
    """A --min-strength / min_strength gate value: int 0-100.

    Strict on purpose: a mistyped gate ("75", True, 75.5, -1, 101)
    is an error, never a silently weaker (or absent) gate. An
    integral float (75.0, as JSON numbers sometimes arrive) is the
    one leniency. 0 is a real gate that always passes, distinct
    from no gate at all (None)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or (isinstance(value, float)
                and not value.is_integer()):
        raise ValueError(
            f"min_strength must be an integer 0-100, got {value!r}")
    gate = int(value)
    if not 0 <= gate <= 100:
        raise ValueError(
            f"min_strength must be an integer 0-100, got {value!r}")
    return gate


def strength_gate(strength: dict, min_strength) -> dict:
    """Judge a proof_strength result against an operator gate.

    The gate is set by whoever runs the verifier (CLI flag, MCP
    argument, CI input), never by the claim itself: a claim that
    could lower its own bar would make the gate theatre, the same
    reason --max-age-seconds only tightens. Returns
    {min_strength, score, grade, passed}; score == min passes."""
    gate = validate_min_strength(min_strength)
    score = strength.get("score") if isinstance(strength, dict) \
        else None
    if isinstance(score, bool) \
            or not isinstance(score, (int, float)):
        score = 0
    if isinstance(score, float) and score.is_integer():
        score = int(score)
    return {"min_strength": gate, "score": score,
            "grade": strength.get("grade") if isinstance(
                strength, dict) else None,
            "passed": score >= gate}


def strength_gate_line(gate: dict) -> str:
    """One-line rendering of a strength_gate result."""
    verdict = "PASS" if gate["passed"] else "FAIL"
    relation = ">=" if gate["passed"] else "<"
    return (f"Strength gate: {verdict} (proof strength "
            f"{gate['score']}/100 {relation} --min-strength "
            f"{gate['min_strength']})")
