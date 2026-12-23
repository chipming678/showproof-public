#!/usr/bin/env python3
"""Static HTML accessibility/structure auditor."""
import json
import sys
from html.parser import HTMLParser
from pathlib import Path

EXEMPT_INPUT_TYPES = {"hidden", "submit", "button", "reset", "image"}


class Audit(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.issues = []
        self.ids = {}
        self.label_fors = set()
        self.inputs = []          # (line, id, type, wrapped, aria)
        self.fragments = []       # (line, name)
        self.html_line = None
        self.html_lang = None
        self.head_line = None
        self.title_text = None
        self._in_title = False
        self._title_parts = []
        self.label_stack = []     # [line, for, wraps_control]
        self.prev_heading = None

    def add(self, rule, line, detail):
        self.issues.append({"rule": rule, "line": line,
                            "detail": detail})

    def handle_starttag(self, tag, attrs):
        self._tag(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag, attrs):
        self._tag(tag, attrs, self_closing=True)

    def _tag(self, tag, attrs, self_closing):
        line = self.getpos()[0]
        attr = {k.lower(): (v if v is not None else "")
                for k, v in attrs}
        if tag == "html" and self.html_line is None:
            self.html_line = line
            self.html_lang = attr.get("lang", "")
        if tag == "head" and self.head_line is None:
            self.head_line = line
        if tag == "title":
            self._in_title = True
            self._title_parts = []
        if "id" in attr and attr["id"]:
            if attr["id"] in self.ids:
                self.add("duplicate-id", line,
                         f"duplicate id {attr['id']!r}")
            else:
                self.ids[attr["id"]] = line
        if tag == "img" and "alt" not in attr:
            self.add("img-missing-alt", line,
                     f"img src={attr.get('src', '')!r} has no alt")
        if tag == "label":
            if attr.get("for"):
                self.label_fors.add(attr["for"])
            if not self_closing:
                self.label_stack.append(
                    [line, attr.get("for", ""), False])
        if tag in ("input", "select", "textarea") and self.label_stack:
            self.label_stack[-1][2] = True
        if tag == "input":
            self.inputs.append(
                (line, attr.get("id", ""),
                 (attr.get("type") or "text").lower(),
                 bool(self.label_stack),
                 bool(attr.get("aria-label", "").strip())))
        if tag == "a":
            href = attr.get("href", "")
            if href.startswith("#") and len(href) > 1:
                self.fragments.append((line, href[1:]))
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
            level = int(tag[1])
            if (self.prev_heading is not None
                    and level > self.prev_heading + 1):
                self.add("heading-skip", line,
                         f"h{self.prev_heading} then h{level}")
            self.prev_heading = level

    def handle_endtag(self, tag):
        if tag == "title" and self._in_title:
            self._in_title = False
            self.title_text = "".join(self._title_parts)
        if tag == "label" and self.label_stack:
            line, for_value, wraps = self.label_stack.pop()
            if not for_value and not wraps:
                self.add("label-missing-for", line,
                         "label has no for and wraps no control")

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)

    def finish(self):
        while self.label_stack:
            line, for_value, wraps = self.label_stack.pop()
            if not for_value and not wraps:
                self.add("label-missing-for", line,
                         "label has no for and wraps no control")
        if not (self.html_lang or "").strip():
            self.add("missing-lang", self.html_line or 1,
                     "html element has no lang")
        if not (self.title_text or "").strip():
            self.add("missing-title", self.head_line or 1,
                     "missing or empty title")
        for line, input_id, input_type, wrapped, aria in self.inputs:
            if input_type in EXEMPT_INPUT_TYPES:
                continue
            if wrapped or aria or input_id in self.label_fors:
                continue
            self.add("input-missing-label", line,
                     f"input {input_id or input_type} has no label")
        for line, name in self.fragments:
            if name not in self.ids:
                self.add("broken-fragment", line,
                         f"no element with id for #{name}")
        self.issues.sort(key=lambda i: (i["line"], i["rule"]))
        return self.issues


def main(argv):
    if len(argv) != 2:
        print("error: usage: audit.py FILE.html", file=sys.stderr)
        return 2
    path = Path(argv[1])
    try:
        text = path.read_text(errors="replace")
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    parser = Audit()
    parser.feed(text)
    parser.close()
    issues = parser.finish()
    counts = {}
    for issue in issues:
        counts[issue["rule"]] = counts.get(issue["rule"], 0) + 1
    print(json.dumps({"file": path.name, "total": len(issues),
                      "counts": counts, "issues": issues},
                     indent=2))
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
