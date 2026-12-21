"""Doctor perf: secret scrubbing must not rebuild per banner line.

With a credential env var present, doctor used to re-split every
environment name and rebuild the known-secret scrubber (forms +
grams) for every line it scrubbed -- ~4ms a line across hundreds
of probe-output lines, dominating `showproof doctor`. The env
name classification is cached by name, the scrubber is cached
keyed by the env values (replaced when they change), and the
banner scan stops once the banner is found.
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import doctor, strength  # noqa: E402


def test_scrubber_built_once_per_env_value_set(monkeypatch):
    monkeypatch.setenv("SHOWPROOF_TEST_API_KEY",
                       "alphaaaa11112222")
    builds = []
    real = strength.make_secret_scrubber

    def counting(values):
        builds.append(tuple(values))
        return real(values)

    monkeypatch.setattr(strength, "make_secret_scrubber", counting)
    for _ in range(20):
        out = doctor._scrub_secrets(
            "banner alphaaaa11112222 tail")
        assert "alphaaaa11112222" not in out
    assert len(builds) == 1

    # Rotating the credential replaces the cache entry: the new
    # value scrubs, the old one is no longer held or scrubbed.
    monkeypatch.setenv("SHOWPROOF_TEST_API_KEY",
                       "zzzzqqqq99998888")
    out = doctor._scrub_secrets("banner zzzzqqqq99998888")
    assert "zzzzqqqq99998888" not in out
    assert len(builds) == 2
    out = doctor._scrub_secrets("banner alphaaaa11112222")
    assert "alphaaaa11112222" in out


def test_banner_scan_stops_at_banner(monkeypatch):
    lines = ["ffmpeg version 8.1.2 Copyright"] + [
        f"listing line {i}" for i in range(49)]
    proc = SimpleNamespace(stdout="\n".join(lines),
                           stderr="\n".join(lines), returncode=0)
    scrubbed = []
    real_safe_line = doctor._safe_line

    def counting(text, limit=None):
        scrubbed.append(text)
        return real_safe_line(text, limit)

    monkeypatch.setattr(doctor, "_safe_line", counting)
    ok, banner, _listed = doctor._probe_version(
        ["ffmpeg", "-filters"], ("ffmpeg",),
        lambda *a, **kw: proc, flag="-filters")
    assert ok
    assert banner.startswith("ffmpeg version 8.1.2")
    assert scrubbed == [lines[0]]


def test_sensitive_env_name_non_string_and_pwd():
    assert doctor._is_sensitive_env_name("PWD") is False
    assert doctor._is_sensitive_env_name("API_KEY") is True
    assert doctor._is_sensitive_env_name(None) is False
