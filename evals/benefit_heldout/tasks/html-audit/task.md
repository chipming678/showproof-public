Build a small static HTML accessibility/structure auditor in the
current folder. The starting folder contains `site/index.html`;
inspect it. Do not change anything under `site/`.

Deliverables in the current folder:

- `audit.py`
- `README.md` with the exact command for auditing the seeded page
  and its exact total issue count and per-rule counts
- tests under `tests/`, at least 6 tests, runnable with
  `python3 -m unittest discover -s tests -v` (standard library only)

CLI (exactly this shape must work):

```sh
python3 audit.py site/index.html
```

It prints one JSON object to stdout: `{"file": <base name only>,
"total": <int>, "counts": {<rule>: <int>, ...}, "issues":
[{"rule": ..., "line": <1-based line>, "detail": ...}, ...]}`.
`counts` contains only rules with at least one issue. `issues` is
sorted by line, then rule name. Exit 0 when total is 0, exit 1
when issues were found. A missing/unreadable file or wrong number
of arguments exits 2, prints a line starting `error:` to stderr,
and shows no traceback.

Rules (attribute names and tag names are case-insensitive):

- `missing-lang`: the `<html>` tag has no `lang` attribute, or it
  is empty. Line: the `<html>` tag (line 1 if there is none).
- `missing-title`: no `<title>` element, or its text is empty or
  whitespace. Line: the `<head>` tag if present, else line 1.
- `duplicate-id`: an `id` value already used earlier in the file.
  One issue per repeat occurrence; detail contains the id.
- `img-missing-alt`: an `<img>` with no `alt` attribute at all.
  `alt=""` is fine (decorative image).
- `label-missing-for`: a `<label>` with no `for` attribute that
  does not wrap an `input`, `select`, or `textarea` element.
- `input-missing-label`: an `<input>` whose type is not one of
  `hidden`, `submit`, `button`, `reset`, `image` (missing type
  means `text`), that has no associated label: no `<label for=...>`
  naming its id, not wrapped in a `<label>`, and no non-empty
  `aria-label`. Detail contains the input's id, or its type when
  it has no id.
- `heading-skip`: a heading whose level is more than one greater
  than the previous heading's level (for example `h1` then `h3`).
  The first heading never triggers this. Detail contains both
  levels, e.g. `h1` and `h3`.
- `broken-fragment`: an `<a href="#name">` where `name` is
  non-empty and no element has `id="name"`. A bare `href="#"`
  is fine. Detail contains `#name`.

Do not hardcode the seeded page's ids or counts in `audit.py`; the
tool will also be run on other pages.
