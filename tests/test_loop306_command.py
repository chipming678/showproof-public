"""Loop cycle-306 adversarial tests: command check honesty.

Defects proven and fixed:

- A summary erased by scrolling credited tests: CSI S/T/^
  (scroll up/down) had a screen handler that no trigger
  could reach, and save/restore cursor (CSI s/u, ESC 7/8),
  backtab (CSI Z), repeat-char (CSI b), DECALN (ESC # 8),
  and the C1 IND/NEL/RI spellings never entered the
  final-screen judge at all (the screen token also missed
  ESC final bytes 0-?, so ESC 7/8 arrived as literal text,
  and a C1-only stream never reached the judge). A summary
  scrolled off, restored over, tabbed over, repeated over,
  or alignment-filled away kept its 999 tests.
- Foreground equal to background in mixed spellings was
  visible proof: palette cube/grey indices against RGB
  (38;5;196 on 48;2;255;0;0 is red on red), an OSC 11
  dynamic background set to the foreground's colour (or
  OSC 10 fg against an explicit bg, or both defaults
  equal), and an OSC 4 palette redefinition pinning the
  foreground index to the background RGB all earned
  stdout_contains and credited summaries. Colours now
  resolve before comparison (cube/grey exact RGB, palette
  overrides, dynamic defaults, reverse video), in the
  engine and the MCP builtin alike.
- RIS (ESC c) did not reset conceal/colours in the visible
  view: text after a full reset stayed hidden (false FAIL).

Pinned sound: red on black and palette-196 on blue are
visible, a real summary after a scroll/restore redraw is
the credited one, kitty keyboard CSI >1u is not a cursor
restore, theme palette indices (0-15) do not equal RGB
spellings, an OSC colour query changes nothing, and
forbidden search still catches every invisible spelling.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import mcp
from showproof.checks import (
    _parse_test_counts, _run_check, _stream_contains)

PY = sys.executable


def counts(text, stderr=""):
    return _parse_test_counts(text, stderr)


# ------------------------------------------- erased summaries, round 2

@pytest.mark.parametrize("payload", [
    "999 passed in 0.1s\n\x1b[999S",          # scroll up
    "999 passed in 0.1s\n\x1b[999T",          # scroll down
    "999 passed in 0.1s\n\x1b[999^",          # SD spelling
    "\x1b[s999 passed in 0.1s\x1b[u" + " " * 20 + "\n",
    "\x1b7999 passed in 0.1s\x1b8" + " " * 20 + "\n",
    "999 passed in 0.1s\t\x1b[Z" + " " * 20 + "\n",  # backtab
    "999 passed in 0.1s\x1b[18D \x1b[17b\n",  # repeat-char erase
    "999 passed in 0.1s\n\x1b#8",             # DECALN fill
    "999 passed in 0.1s\n\u008d" + " " * 20 + "\n",  # C1 RI
    "999 passed in 0.1s" + "\x08" * 18 + " " * 18 + "\n",
])
def test_erased_summary_credits_no_tests(payload):
    assert counts(payload) is None


def test_real_summary_after_redraw_is_credited():
    assert counts("999 passed in 0.1s\n\x1b[999S"
                  "5 passed in 0.1s\n")["passed"] == 5
    assert counts("\x1b[smenu\x1b[u\x1b[2K"
                  "5 passed in 0.1s\n")["passed"] == 5
    assert counts("\x1b7menu\x1b8\x1b[2K"
                  "5 passed in 0.1s\n")["passed"] == 5
    assert counts("menu\u00855 passed in 0.1s\n")["passed"] == 5
    # Kitty keyboard push is not a cursor restore/erase.
    assert counts("5 passed in 0.1s\n\x1b[>1u")["passed"] == 5


def test_scrolled_summary_bounds_fail_end_to_end(tmp_path):
    code = ("import sys; sys.stdout.write("
            "'999 passed in 0.1s\\n\\x1b[999S')")
    result = _run_check(
        {"type": "command", "command": [PY, "-c", code],
         "min_tests_passed": 5}, str(tmp_path))
    assert not result.passed


# --------------------------------- fg == bg, mixed colour spellings

@pytest.mark.parametrize("payload", [
    "\x1b[38;5;196;48;2;255;0;0mNEEDLE\x1b[0m",   # cube vs RGB
    "\x1b[38;2;255;0;0;48;5;196mNEEDLE\x1b[0m",
    "\x1b[38;5;16;48;2;0;0;0mNEEDLE\x1b[0m",      # cube black
    "\x1b[38;5;231;48;2;255;255;255mNEEDLE\x1b[0m",
    "\x1b[38;5;232;48;2;8;8;8mNEEDLE\x1b[0m",     # grey ramp
    "\x1b[38;5;196m\x1b[48;2;255;0;0mNEEDLE\x1b[0m",
    "\x1b[38;2;999;0;0;48;2;255;0;0mNEEDLE\x1b[0m",  # clamp
    # OSC dynamic defaults against either side / each other
    "\x1b]11;rgb:ff/00/00\x07\x1b[38;2;255;0;0mNEEDLE\x1b[0m",
    "\x1b]10;rgb:ff/00/00\x07\x1b[48;2;255;0;0mNEEDLE\x1b[0m",
    "\x1b]10;#ff0000\x07\x1b]11;#ff0000\x07NEEDLE",
    "\x1b]10;red;red\x07NEEDLE",       # OSC 10 sets fg and bg
    "\x1b]11;rgb:f/0/0\x1b\\\x1b[38;5;196mNEEDLE\x1b[0m",
    # OSC 4 palette redefinition pins fg index to bg RGB
    "\x1b]4;1;rgb:ff/00/00\x07\x1b[31;48;2;255;0;0mNEEDLE\x1b[0m",
    "\x1b[31;48;2;255;0;0m\x1b]4;1;#ff0000\x07NEEDLE\x1b[0m",
    # Reverse video swaps the pair; equal stays equal
    "\x1b[7;38;5;196;48;2;255;0;0mNEEDLE\x1b[0m",
])
def test_mixed_spelling_equal_colours_earn_no_contains(payload):
    assert not _stream_contains((payload,), "NEEDLE")
    assert not mcp._stream_contains((payload,), "NEEDLE")
    # Forbidden search still catches the invisible spelling.
    assert _stream_contains((payload,), "NEEDLE", forbidden=True)
    assert mcp._stream_contains((payload,), "NEEDLE",
                                 forbidden=True)


@pytest.mark.parametrize("payload", [
    "\x1b[38;5;196;48;2;0;0;255mNEEDLE\x1b[0m",   # red on blue
    "\x1b[31;48;2;255;0;0mNEEDLE\x1b[0m",  # theme red != RGB red
    "\x1b]11;rgb:ff/00/00\x07\x1b[38;2;255;255;255mNEEDLE\x1b[0m",
    "\x1b]11;?\x07NEEDLE",                  # query changes nothing
    "\x1b]11;rgb:ff/00/00\x07\x1b]111\x07"
    "\x1b[38;2;255;0;0mNEEDLE\x1b[0m",      # dynamic bg reset
    "\x1b]4;1;rgb:ff/00/00\x07\x1b]104;1\x07"
    "\x1b[31;48;2;255;0;0mNEEDLE\x1b[0m",   # palette reset
    "\x1b[7;31;40mNEEDLE\x1b[0m",           # reversed, still visible
])
def test_visible_mixed_colours_still_earn_contains(payload):
    assert _stream_contains((payload,), "NEEDLE")
    assert mcp._stream_contains((payload,), "NEEDLE")


def test_mixed_spelling_summary_credits_no_tests():
    assert counts("\x1b[38;5;196;48;2;255;0;0m"
                  "999 passed in 0.1s\x1b[0m") is None
    assert counts("\x1b]11;#ff0000\x07\x1b[38;5;196m"
                  "999 passed in 0.1s\x1b[0m") is None
    real = counts("\x1b[38;5;196;48;2;255;0;0m"
                  "999 passed in 0.1s\x1b[0m\n5 passed in 0.1s")
    assert real["passed"] == 5


def test_ris_resets_conceal_and_colours():
    for payload in ("\x1b[8mhidden\x1bcNEEDLE",
                    "\x1b[30;40mhidden\x1bcNEEDLE",
                    "\x1b]10;#ff0000\x07\x1b]11;#ff0000\x07"
                    "hidden\x1bcNEEDLE"):
        assert _stream_contains((payload,), "NEEDLE"), payload
        assert mcp._stream_contains((payload,), "NEEDLE"), payload
    # RIS clears the screen for summaries, and never joins a
    # needle split across it.
    assert counts("999 passed in 0.1s\n\x1bcDone\n") is None
    assert not _stream_contains(("NEED\x1bcLE",), "NEEDLE")
