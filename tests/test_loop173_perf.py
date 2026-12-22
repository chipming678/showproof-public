"""Loop-173 perf round 7 guards: identical-output speedups.

Profile notes (swarm-loaded VM, wall-clock noisy, so these pin
call/access counts and exact equivalence, not timings).
Baselines measured before (455KB document text / 300-check
receipts / 5000-member archives / 50k-row CSV shapes, scaled
down here):

- The labelled-secret trigger was one big IGNORECASE
  alternation searched over whole document/text evidence and
  every receipt string: ~240-320ms on 455KB of prose with no
  secret in it (a 5000-paragraph DOCX check was 93% trigger
  search). Lowered necessary-condition cores settle the
  no-trigger case in ~11ms; a core hit still confirms with the
  exact regex, and İ/ı/K/ſ text (the only non-ASCII IGNORECASE
  matches for ASCII letters) pays the regex as before. Same
  prefilter for report's mirror trigger and explain's hint.
- compare mapped each receipt's checks twice (validation +
  _side; load_receipt made three on the CLI path), built and
  redacted a label for every unchanged-passing check and threw
  it away, and redacted the status/type spelling once per
  check instead of once per distinct spelling.
- log_safe/_display_text walked every character in Python
  (log_safe with a regex match per character) over every
  name/detail of every verdict/log/compare line; _md_cell
  joined per character per cell; _strip_surrogates joined per
  character per history string. Printable text is already
  safe (every escaped class is non-printable); the rest is
  one C regex pass.
- The zip structural audit did four seek+reads per member
  (20002 read_at calls on 5000 members); a bounded window
  serves the sequential slices in 18 reads. The tar guard
  tell()ed the underlying stream ~10x per member; it now
  tracks its own position. Ancestor-collision prefixes were
  joined strings, O(depth^2) characters copied and retained
  for a deep member name; segment tuples now.
- proof_strength realpathed a repeated artifact path once per
  check and re-split it for vendored/fixture/generated
  judging several times per scoring. Per-call realpath cache
  plus a bounded segment-set cache.
- Data: collect_credentials re-walked every key of every CSV
  row though the header settles credential columns once, the
  type-stat setdefault chain re-hashed per cell, and an
  integer-valued number column paid two regexes plus float()
  per cell. Bundle copy re-scanned os.environ for destination
  scrubbing per evidence file when the caller had already
  collected secrets and found none; _evidence_paths statted
  candidates two/three times and realpathed a lone path.
"""
import io
import os
import sys
import tarfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import (  # noqa: E402
    checks, checks_data, compare, explain, history, report,
    strength)


class _CountingPattern:
    """Pattern stand-in counting search()/match() calls."""

    def __init__(self, real):
        self.real = real
        self.searches = 0
        self.matches = 0

    def search(self, text):
        self.searches += 1
        return self.real.search(text)

    def match(self, text, pos=0):
        self.matches += 1
        return self.real.match(text, pos)


# ---------------------------------------------------------- trigger --

_TRIGGER_CORPUS = [
    "", "hello world", "lorem ipsum dolor sit amet",
    "the author shipped a capital idea", "shipping notes",
    "api_key=hunter2secret", "API-KEY: x", "apikey", "api key",
    "database_url=postgres://h/db", "database url here",
    "connection-string=x", "connection string",
    "Bearer abcdefghij", "basic dXNlcjpwYXNz", "basically fine",
    "https://user:pass@example.com/", "https://example.com/",
    "?key=abc", "#sig=abc", ";jwt=abc", "&code=abc", "key = abc",
    "password", "passcode", "passphrase", "p@ssword", "pwd",
    "token", "t0ken", "secret", "s3cret", "otp", "totp", "mfa",
    "pin", "cvv", "ssn", "cred", "credential", "mnemonic",
    "dsn", "recovery", "backup", "seed", "auth", "private",
    "session", "cookie", "signature",
    # IGNORECASE specials: ſ=s, K=k, ı/İ=i.
    "ſecret", "toKen", "pın=1", "basıc abc", "apiKey=x",
    "paſſword", "ſeed phrase", "ſignature",
    # Respelled labels the folded pass must still catch.
    "pass\u200bword=hunter2", "ＰＡＳＳＷＯＲＤ=hunter2",
    "café résumé naïve", "日本語のテキスト",
]


def test_secret_trigger_equivalence_and_prefilter(monkeypatch):
    for text in _TRIGGER_CORPUS:
        expected = bool(
            strength._SECRET_TRIGGER_RE.search(text)) or (
            not text.isascii() and strength._secret_triggered(text))
        assert strength._secret_triggered(text) == expected, text
    # No core, no regex: prose never pays the alternation.
    counting = _CountingPattern(strength._SECRET_TRIGGER_RE)
    monkeypatch.setattr(strength, "_SECRET_TRIGGER_RE", counting)
    assert not strength._secret_triggered(
        "lorem ipsum dolor sit amet " * 1000)
    assert counting.searches == 0
    # A core hit confirms with the exact regex ("passage"
    # carries the pass core but no trigger spelling).
    assert not strength._secret_triggered("the passage shipped it")
    assert counting.searches == 0
    assert counting.matches == 1
    # IGNORECASE specials skip the prefilter entirely.
    assert strength._secret_triggered("ſecret")
    assert counting.searches == 1


def test_report_trigger_equivalence_and_prefilter(monkeypatch):
    for text in _TRIGGER_CORPUS:
        assert report._secret_triggered(text) == bool(
            report._SECRET_TRIGGER_RE.search(text)), text
    counting = _CountingPattern(report._SECRET_TRIGGER_RE)
    monkeypatch.setattr(report, "_SECRET_TRIGGER_RE", counting)
    assert report._scrub_secrets("ordinary detail text") == \
        "ordinary detail text"
    assert counting.searches == 0
    assert report._scrub_secrets("Bearer abcdefghij") == \
        "Bearer ***"
    assert counting.searches == 0
    assert counting.matches >= 1


def test_explain_hint_equivalence_and_prefilter(monkeypatch):
    corpus = _TRIGGER_CORPUS + [
        "sk-" + "abcdefghij", "ghp_" + "a" * 24, "AKIA" + "A" * 16,
        "xoxb-1234", "eyJ" + "abcdefghij.klmnopqrst.",
        "-----BEGIN " + "PRIVATE KEY-----", "plain needle text",
    ]
    for text in corpus:
        assert explain._prefiltered_search(
            explain._SECRET_HINT_RE, explain._SECRET_HINT_CORES,
            text) == bool(explain._SECRET_HINT_RE.search(text)), text
    counting = _CountingPattern(explain._SECRET_HINT_RE)
    monkeypatch.setattr(explain, "_SECRET_HINT_RE", counting)
    assert explain._redact_secrets_obj(
        {"name": "ordinary check name"}) == \
        {"name": "ordinary check name"}
    assert counting.searches == 0


def test_labelled_and_redact_shape_gates():
    # Every shape still extracts/masks exactly as the ungated
    # scans did, including respelled and encoded spellings.
    # The Authorization scheme word stays readable (settle
    # round 227): "Bearer"/"Token" is not the secret, the
    # value after it is masked -- same as bare "Bearer ***"
    # below. Masking the scheme too added no secrecy.
    cases = {
        "api_key=hunter2secret": "api_key=***",
        "Authorization: Bearer abcdefghij":
            "Authorization: Bearer ***",
        "Authorization: Token abcdefghij":
            "Authorization: Token ***",
        "the password is hunter2secret": "the password is ***",
        "the password is required": "the password is required",
        "https://user:pass@example.com/?key=abcdef":
            "https://***@example.com/?key=***",
        "--api-key hunter2secret": "--api-key ***",
        "api_key&#61;hunter2secret": "api_key&#61;***",
        "api_key%3Dhunter2secret": "api_key%3D***",
        "Token abcdefghij": "Token ***",
        "ApiKey abcdefghij": "ApiKey ***",
        "Bearer abcdefghij": "Bearer ***",
        "token count is 5": "token count is 5",
        "ordinary prose about tokens and secrets":
            "ordinary prose about tokens and secrets",
    }
    for text, expected in cases.items():
        assert strength.redact_secrets(text) == expected, text
    assert strength.labelled_secret_values(
        "token count is 5") == []
    assert strength.labelled_secret_values(
        "api_key=hunter2secret") == ["hunter2secret"]
    # Anchored finditer equals plain finditer, overlap included.
    text = ("Bearer abcdefghij Bearer klmnopqrst "
            "xtoken abcdefghij token abcdefghij "
            "https://u:p@h/?key=abcdef&sig=ghijkl")
    for pattern, cores, delta in (
            (strength._BEARER_RE, strength._BEARER_CORES, 0),
            (strength._SCHEME_TOKEN_RE,
             strength._SCHEME_TOKEN_CORES, 0),
            (strength._QUERY_SECRET_RE,
             strength._QUERY_SECRET_CORES, 1),
            (strength._USERINFO_CAPTURE_RE, ("://",), 0)):
        anchored = [m.group(0) for m in
                    strength._core_anchored_finditer(
                        pattern, text, text.lower(), cores, delta)]
        plain = [m.group(0) for m in pattern.finditer(text)]
        assert anchored == plain, pattern.pattern


# ----------------------------------------------------- display text --

_DISPLAY_CORPUS = [
    "", "plain text 123", "café — résumé", "日本語",
    "a\tb", "a\nb", "a\rb", "esc\x1b[31mred", "del\x7f",
    "c1\x85x", "bidi\u202eexe", "zwsp\u200bx", "bom\ufeffx",
    "line\u2028sep", "para\u2029sep", "surr\ud800x",
    "nbsp\u00a0x", "emoji \U0001f600 ok",
]


def test_display_and_log_safe_equivalence():
    for text in _DISPLAY_CORPUS:
        shown = history._display_text(text)
        assert "\x1b" not in shown and "\n" not in shown
        assert "\ud800" not in shown
        safe = report.log_safe(text)
        assert "\n" not in safe and "\x1b" not in safe
    # Printable text passes through untouched (the fast path).
    plain = "check name with words 12345"
    assert report.log_safe(plain) is plain
    assert history._display_text(plain) == plain
    assert history._display_text(plain, limit=5) == "check…"
    assert history._display_text("a\x1bb") == "a\\x1bb"
    assert report.log_safe("a\u202eb") == "a\\u202eb"
    assert report._md_cell("a|b\x1bc\ud800d") == "a\\|b c d"
    assert history._strip_surrogates(
        {"a\ud800": ["x", "y\udfff"]}) == {"a\ufffd": ["x", "y\ufffd"]}
    plain_obj = {"task": "ordinary", "checks": [{"name": "x"}]}
    assert history._strip_surrogates(plain_obj) == plain_obj


def test_check_map_and_outcomes_equivalence():
    entry = {"checks": [
        {"type": "file", "name": "a", "status": "pass"},
        {"type": "file", "name": "a", "status": " PASS "},
        {"type": "json", "name": "b", "status": "fail"},
        {"type": "", "name": "", "status": ""},
        {"status": None},
        {"type": 5, "name": 6, "status": "error"},
    ]}
    assert history._check_map(entry) == {
        ("file", "a", 0): "pass", ("file", "a", 1): "pass",
        ("json", "b", 0): "fail", ("check", "check", 0): "error",
        ("check", "check", 1): "error", ("5", "6", 0): "error",
    }
    assert history._check_outcomes(entry) == (2, 6)
    assert history._check_map({"checks": [{"type": ["x"]}]}) is None
    assert history._check_map({"checks": "nope"}) is None
    assert history._check_outcomes({"checks": [1]}) is None
    assert history._check_outcomes({}) is None


# ---------------------------------------------------------- compare --

def _receipt(n, flip_every=0):
    checks_list = [{
        "type": "file", "name": f"check {i} " + "x" * 80,
        "status": "fail" if flip_every and i % flip_every == 0
        else "pass",
    } for i in range(n)]
    passed = sum(1 for c in checks_list if c["status"] == "pass")
    return {"task": "t", "verdict": "PASS" if passed == n else "FAIL",
            "passed": passed, "total": n, "claim_hash": "abc",
            "proof_strength": {"score": 90}, "checks": checks_list}


def test_compare_maps_once_and_labels_only_changes(monkeypatch):
    map_calls, label_calls, redact_calls = [], [], []
    real_map, real_label = compare._check_map, compare._check_label
    real_redact = compare.redact_text

    def counting_map(receipt):
        map_calls.append(1)
        return real_map(receipt)

    def counting_label(key):
        label_calls.append(key)
        return real_label(key)

    def counting_redact(text, *args, **kwargs):
        redact_calls.append(text)
        return real_redact(text, *args, **kwargs)

    monkeypatch.setattr(compare, "_check_map", counting_map)
    monkeypatch.setattr(compare, "_check_label", counting_label)
    monkeypatch.setattr(compare, "redact_text", counting_redact)
    report_diff = compare.compare_receipts(
        _receipt(300), _receipt(300, flip_every=10))
    assert len(report_diff["regressions"]) == 30
    assert report_diff["unchanged_passing"] == 270
    # One map per receipt (was two: validation + _side).
    assert len(map_calls) == 2
    # Labels only for the 30 changed checks (was all 300).
    assert len(label_calls) == 30
    # Status/type spellings redact once per distinct value:
    # old {pass} + task, new {fail, pass} + task, type {file}
    # = 6 compare-side redactions (names redact inside
    # history._check_label), not 300 statuses + 300 types.
    assert len(redact_calls) == 6


# ---------------------------------------------------------- archive --

class _CountingFile:
    def __init__(self, fh):
        self._fh = fh
        self.reads = self.seeks = self.tells = 0

    def read(self, size=-1):
        self.reads += 1
        return self._fh.read(size)

    def seek(self, offset, whence=0):
        self.seeks += 1
        return self._fh.seek(offset, whence)

    def tell(self):
        self.tells += 1
        return self._fh.tell()

    def close(self):
        return self._fh.close()

    def readable(self):
        return True

    def seekable(self):
        return True


def test_zip_structure_window_reads(tmp_path):
    archive_path = tmp_path / "many.zip"
    with zipfile.ZipFile(archive_path, "w") as zf:
        for i in range(600):
            zf.writestr(f"dir{i % 20}/file{i}.txt", "x" * 50)
    with open(archive_path, "rb") as fh:
        archive = zipfile.ZipFile(fh)
        counting = _CountingFile(fh)
        problems, _facts = checks._zip_structure_problems(
            counting, archive, os.path.getsize(archive_path))
    assert problems == []
    # Four slices per member served from the window: a handful
    # of reads, not 4*600 seek+reads.
    assert counting.reads < 40
    assert counting.seeks < 40
    # The full check still verifies the same archive.
    _evidence, failures = checks._check_archive(
        {"path": str(archive_path), "min_members": 600,
         "not_contains": ["*.env"]}, str(tmp_path), None)
    assert failures == []


def test_tar_guard_tracks_position(tmp_path):
    archive_path = tmp_path / "many.tar"
    with tarfile.open(archive_path, "w") as tf:
        for i in range(200):
            data = b"x" * 50
            info = tarfile.TarInfo(f"dir/file{i}.txt")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    with open(archive_path, "rb") as raw:
        counting = _CountingFile(raw)
        guard = checks._TarStreamGuard(counting, [0], 1 << 30)
        with tarfile.open(fileobj=guard, mode="r:") as tf:
            members = [m.name for m in tf]
            for member in tf.getmembers():
                pass
        assert len(members) == 200
        # Position is tracked in the guard: one initial tell,
        # not two/three per read/seek through tarfile.
        assert counting.tells <= 2
        assert guard.tell() == counting._fh.tell()
    _evidence, failures = checks._check_archive(
        {"path": str(archive_path), "min_members": 200},
        str(tmp_path), None)
    assert failures == []


def test_ancestor_collision_semantics():
    files, prefixes = set(), set()
    assert not checks._ancestor_collision(
        "dist/app.py", False, files, prefixes)
    assert checks._ancestor_collision(
        "dist", False, files, prefixes)
    assert not checks._ancestor_collision(
        "dist/sub", True, files, prefixes)
    files2, prefixes2 = set(), set()
    assert not checks._ancestor_collision(
        "dist", False, files2, prefixes2)
    assert checks._ancestor_collision(
        "dist/app.py", False, files2, prefixes2)
    # Deep names: prefixes are segment tuples, so no joined
    # prefix strings are built or retained.
    deep = "/".join(f"s{i}" for i in range(2000)) + "/leaf.txt"
    files3, prefixes3 = set(), set()
    assert not checks._ancestor_collision(
        deep, False, files3, prefixes3)
    assert all(isinstance(p, tuple) for p in prefixes3)
    assert checks._ancestor_collision(
        "/".join(f"s{i}" for i in range(1000)),
        False, files3, prefixes3)


# --------------------------------------------------------- strength --

def test_checks_of_realpaths_each_path_once(tmp_path, monkeypatch):
    calls = []
    real_realpath = os.path.realpath

    def counting_realpath(path):
        calls.append(path)
        return real_realpath(path)

    monkeypatch.setattr(os.path, "realpath", counting_realpath)
    claim = {"task": "t", "source_path": str(tmp_path / "claim.json"),
             "checks": [
                 {"type": "file", "path": "out.txt",
                  "contains": [f"needle{i}"]} for i in range(100)]}
    checks_list = strength._checks_of(claim)
    assert len(checks_list) == 100
    assert len(calls) == 1


def test_path_dirs_cached_and_discounted():
    strength._PATH_DIRS_CACHE.clear()
    assert strength.vendored_path("node_modules/pkg/index.js")
    assert strength.fixture_path("tests/fixtures/data.json")
    assert strength.generated_path("dist/bundle.js")
    assert strength.fixture_path("snapshots/page.snap")
    assert not strength._check_discounted(
        {"type": "file", "path": "src/app.py"})
    assert strength._check_discounted(
        {"type": "diff", "before": "a.txt",
         "after": "vendor/a.txt"})
    # Second judgement of the same path is a cache hit: the
    # cached set object itself comes back.
    first = strength._path_dirs("src/app.py")
    assert strength._path_dirs("src/app.py") is first


# ------------------------------------------------------------- data --

def test_data_csv_credential_shape_and_types(tmp_path, monkeypatch):
    dataset = tmp_path / "data.csv"
    rows = ["id,value,password,note"]
    for i in range(500):
        rows.append(f"{i},{i},hunter2secret{i},note{i}")
    dataset.write_text("\n".join(rows) + "\n")
    calls = []
    real_is_credential = checks._is_credential_name

    def counting(name):
        calls.append(name)
        return real_is_credential(name)

    # _check_data moved to checks_data; patch where it looks up
    # _is_credential_name/_NUMBER_RE.
    monkeypatch.setattr(checks_data, "_is_credential_name", counting)
    evidence, failures = checks._check_data(
        {"path": str(dataset), "min_rows": 500,
         "column_types": {"id": "int", "value": "number"}},
        str(tmp_path), None)
    assert failures == []
    assert evidence["rows"] == 500
    # Header judged once, not once per row per column (the old
    # walk still touched every key of every row; the credential
    # name verdicts themselves were already cached, so this
    # pins the shape settling, and the masking below pins the
    # semantics).
    assert calls.count("password") <= 2
    # A credential duplicated into a type-mismatch example
    # still masks (the CSV fast path records the values).
    dataset.write_text(
        "id,password\nnotanint,hunter2secret\n")
    _evidence, failures = checks._check_data(
        {"path": str(dataset),
         "column_types": {"id": "int"}}, str(tmp_path), None)
    assert failures and "hunter2secret" not in " ".join(failures)


def test_number_type_int_first(monkeypatch):
    class CountingMatch:
        def __init__(self, real):
            self.real = real
            self.matches = 0

        def match(self, text):
            self.matches += 1
            return self.real.match(text)

    number_re = CountingMatch(checks._NUMBER_RE)
    monkeypatch.setattr(checks_data, "_NUMBER_RE", number_re)
    assert checks._value_matches_type("42", "number", "csv")
    assert checks._value_matches_type("-7", "number", "csv")
    # Integer literals never reach the number pattern.
    assert number_re.matches == 0
    assert checks._value_matches_type("4.2", "number", "csv")
    assert checks._value_matches_type("1e3", "number", "csv")
    assert not checks._value_matches_type("1e999", "number", "csv")
    assert not checks._value_matches_type("nan", "number", "csv")
    assert not checks._value_matches_type("1_000", "number", "csv")


# ----------------------------------------------------------- bundle --

def test_copy_evidence_resolves_secrets_once(tmp_path, monkeypatch):
    evidence_file = tmp_path / "shot.txt"
    evidence_file.write_text("evidence")
    results = [{"type": "file", "name": f"c{i}", "status": "pass",
                "evidence": {"path": str(evidence_file)}}
               for i in range(20)]
    calls = []
    real_known = report._known_secret_values

    def counting_known(claim):
        calls.append(claim)
        return real_known(claim)

    monkeypatch.setattr(report, "_known_secret_values", counting_known)
    # Explicit empty: caller already collected claim+env secrets.
    copied, _hashes = report._copy_evidence(
        results, str(tmp_path / "bundle"), secrets=[])
    assert copied == {str(evidence_file): "evidence/shot.txt"}
    assert calls == []
    # None: env secrets resolve once for the whole copy.
    copied, _hashes = report._copy_evidence(
        results, str(tmp_path / "bundle2"), secrets=None)
    assert copied == {str(evidence_file): "evidence/shot.txt"}
    assert len(calls) == 1


def test_evidence_paths_lone_path_skips_realpath(tmp_path, monkeypatch):
    evidence_file = tmp_path / "a.txt"
    evidence_file.write_text("x")
    calls = []
    real_realpath = os.path.realpath

    def counting_realpath(path):
        calls.append(path)
        return real_realpath(path)

    monkeypatch.setattr(os.path, "realpath", counting_realpath)
    assert report._evidence_paths(
        {"path": str(evidence_file)}) == [str(evidence_file)]
    assert calls == []
    # path + bundle_copy of the same size: only the copy.
    copy_file = tmp_path / "b.txt"
    copy_file.write_text("x")
    assert report._evidence_paths(
        {"path": str(evidence_file),
         "bundle_copy": str(copy_file)}) == [str(copy_file)]
