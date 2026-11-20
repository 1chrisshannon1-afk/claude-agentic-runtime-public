#!/usr/bin/env python3
"""check_doc_links: an offline check of every relative link and #anchor in every Markdown file of a tree
(CAR-6, plan revision 3, WP2; criterion 1.9).

  check_doc_links.py [TREE]      TREE: a git checkout (its tracked .md files) or a folder (every .md under it);
                                 default: the checkout holding this script

What it checks, for each inline link `[text](target)`, image `![alt](target)`, reference definition `[id]: target`
and HTML `href="..."` / `src="..."` outside code:
  - a relative target (resolved from the file's folder; a leading / from the tree's root) exists in the tree;
  - an `#anchor` on a Markdown target, or a bare `#anchor`, matches one of that page's GitHub heading slugs
    (lower case, punctuation dropped, spaces to hyphens; a repeated heading takes -1, -2, ...) or an explicit
    `id="..."` / `name="..."` in it. On any other file only GitHub's line anchors (#L10, #L10-L20) are accepted.
Never fetched: any target with a scheme (http:, https:, mailto:, ...). Exit 0 clean, 1 with `file:line: target
(why)` findings, 2 usage.

OWED lists exact (page, target) pairs whose target a named follow-up ticket writes; each is reported as `owed`, not
as broken, and fails again the moment its page stops linking it or the target lands (so the entry is removed).

Why a new script and not hooks/doc_citation_check.py: that hook reads backticked `file:line` citations only, walks a
fixed folder list that omits README.md and live/, and returns 0 on any exception by design; making it a fail-closed
link checker would change a hook other repositories run.
"""

import os
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)

# (page, target as written): the ticket that writes the target. Kept exact: a pair that no longer occurs, or whose
# target now exists, is itself a finding, so an entry cannot outlive its reason.
# Empty: its one entry (proof-video.md's link to live/procedures/video-uploads.md, owed by CAR-19) was removed once
# CAR-19 merged and the page existed.
OWED = {}

FENCE = re.compile(r"^\s{0,3}(```|~~~)")
INLINE = re.compile(
    r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
REFDEF = re.compile(
    r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*$"
)
# A relative link that climbs out of the tree into one of GitHub's own pages for the repository (CHANGELOG's
# `../../compare/a...b` from the file view): a page of the host, like an external URL, so it is not fetched.
GITHUB_ROUTE = re.compile(
    r"^(?:\.\./)+(?:compare|commit|commits|issues|pulls|pull|releases|tags|actions|wiki)(?:/|$)"
)
HTML = re.compile(r"""\b(?:href|src)\s*=\s*["']([^"']+)["']""", re.I)
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
EXPLICIT_ID = re.compile(r"""\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.I)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
LINE_ANCHOR = re.compile(r"^L[0-9]+(?:C[0-9]+)?(?:-L[0-9]+(?:C[0-9]+)?)?$")


def tree_files(tree):
    """Every file path in the tree, relative, with / separators: tracked files for a checkout, else a walk.

    The walk stands in for "tracked" on a folder that is not a checkout (a built public tree, ci_layout's archive of
    HEAD). It leaves out `.git` and every `node_modules` folder: a dependency install is never tracked
    (.gitignore's `tools/mermaid-check/node_modules/`), and ci_layout's Mermaid stage runs `npm ci` into the layout,
    whose packages' own READMEs link files their published tarballs omit."""
    if os.path.exists(os.path.join(tree, ".git")):
        p = subprocess.run(["git", "-C", tree, "ls-files", "-z"], capture_output=True, text=True)
        if p.returncode == 0:
            return [f for f in p.stdout.split("\0") if f]
    out = []
    for root, dirs, names in os.walk(tree):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules")]
        for n in names:
            out.append(os.path.relpath(os.path.join(root, n), tree).replace(os.sep, "/"))
    return out


def strip_code(lines):
    """The lines with fenced blocks blanked and inline code spans removed (links inside code are not links)."""
    out, fence = [], None
    for line in lines:
        m = FENCE.match(line)
        if fence:
            out.append("")
            if m and m.group(1) == fence:
                fence = None
            continue
        if m:
            fence = m.group(1)
            out.append("")
            continue
        out.append(re.sub(r"(`+)(?:(?!\1).)+\1", "", line))
    return out


def slugify(text):
    """GitHub's heading anchor: the rendered text, lower-cased, punctuation dropped, each space a hyphen."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links and images: their text
    text = re.sub(r"<[^>]+>", "", text)  # inline HTML tags
    text = text.replace("`", "")
    text = re.sub(r"(\*\*|\*|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    # `_` and `__` are emphasis only at word edges: GitHub keeps an intraword underscore (precommit_review_gate)
    text = re.sub(r"(?<![^\W_])(__|_)(?=\S)(.+?)(?<=\S)\1(?![^\W_])", r"\2", text)
    text = text.strip().lower()
    kept = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch in "-_ " or cat[0] in "LN" or cat == "Mn":
            kept.append(ch)
    return "".join(kept).replace(" ", "-")


def headings(lines):
    """[(index, heading text as written, anchor)] for each heading, a repeated slug numbered -1, -2, ...

    strip_code decides only which lines lie inside a fence (a `#` comment there is no heading); the text is read
    from the line as written, because GitHub keeps a code span's text in the anchor (`## The `x` step` is
    #the-x-step). A line is a heading only when it is one as written, too: one that starts with a code span is not,
    though its stripped copy may look like one."""
    seen, out = {}, []
    for i, (raw, line) in enumerate(zip(lines, strip_code(lines))):
        m = HEADING.match(raw)
        if not (m and HEADING.match(line)):
            continue
        base = slugify(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append((i, m.group(2), base if n == 0 else "%s-%d" % (base, n)))
    return out


def anchors(text):
    """Every anchor a page offers: heading slugs (duplicates numbered) and explicit id/name attributes."""
    out = {anchor for _i, _text, anchor in headings(text.split("\n"))}
    for line in text.split("\n"):
        out.update(EXPLICIT_ID.findall(line))
    return out


def links(text):
    """(line number, target) for every link outside code."""
    out = []
    for n, line in enumerate(strip_code(text.split("\n")), 1):
        for m in INLINE.finditer(line):
            out.append((n, m.group(1)))
        m = REFDEF.match(line)
        if m:
            out.append((n, m.group(1)))
        for m in HTML.finditer(line):
            out.append((n, m.group(1)))
    return [(n, t[1:-1] if t.startswith("<") and t.endswith(">") else t) for n, t in out]


def check(tree):
    files = tree_files(tree)
    have = set(files)
    dirs = {os.path.dirname(f) for f in files}
    for d in list(dirs):
        while d:
            d = os.path.dirname(d)
            dirs.add(d)
    pages = sorted(f for f in files if f.endswith(".md"))
    cache, problems, owed_seen = {}, [], set()

    def read(rel):
        if rel not in cache:
            try:
                with open(os.path.join(tree, rel), encoding="utf-8") as f:
                    cache[rel] = f.read()
            except (OSError, UnicodeDecodeError):
                cache[rel] = None
        return cache[rel]

    for page in pages:
        text = read(page)
        if text is None:
            problems.append("%s: not readable as UTF-8 text" % page)
            continue
        for n, target in links(text):
            if not target or SCHEME.match(target) or target.startswith("//"):
                continue
            path, _, frag = target.partition("#")
            if (page, target) in OWED:
                owed_seen.add((page, target))
                continue
            if path:
                base = "" if path.startswith("/") else os.path.dirname(page)
                rel = os.path.normpath(os.path.join(base, unquote(path).lstrip("/"))).replace(
                    os.sep, "/"
                )
                if (rel.startswith("../") or rel == "..") and GITHUB_ROUTE.match(rel):
                    continue
                if rel.startswith("../") or rel == "..":
                    problems.append("%s:%d: %s (points outside the tree)" % (page, n, target))
                    continue
                rel = "" if rel == "." else rel
                if rel not in have and rel not in dirs:
                    problems.append("%s:%d: %s (no such file)" % (page, n, target))
                    continue
            else:
                rel = page
            if not frag:
                continue
            frag = unquote(frag)
            if rel.endswith(".md"):
                if frag.lower() not in {a.lower() for a in anchors(read(rel) or "")}:
                    problems.append("%s:%d: %s (no such anchor in %s)" % (page, n, target, rel))
            elif rel in have and not LINE_ANCHOR.match(frag):
                problems.append(
                    "%s:%d: %s (only line anchors are checked on a non-Markdown file)"
                    % (page, n, target)
                )
    for (page, target), why in sorted(OWED.items()):
        path = target.partition("#")[0]
        rel = os.path.normpath(os.path.join(os.path.dirname(page), path)).replace(os.sep, "/")
        if page in have and (page, target) not in owed_seen:
            problems.append(
                "%s: owed link %s is no longer on the page; remove its OWED entry" % (page, target)
            )
        elif rel in have:
            problems.append("%s: owed link %s now exists; remove its OWED entry" % (page, target))
        elif page in have:
            print("owed %s -> %s: %s" % (page, target, why))
    return pages, problems


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(argv) > 1:
        print("usage: check_doc_links.py [TREE]", file=sys.stderr)
        return 2
    tree = os.path.abspath(argv[0]) if argv else REPO
    if not os.path.isdir(tree):
        print("check_doc_links: %s is not a folder" % tree, file=sys.stderr)
        return 2
    pages, problems = check(tree)
    for p in problems:
        print(p)
    if problems:
        print(
            "check_doc_links: %d problem(s) in %d page(s)"
            % (len(problems), len({p.split(":")[0] for p in problems}))
        )
        return 1
    print("check_doc_links: ok, %d pages" % len(pages))
    return 0


if __name__ == "__main__":
    sys.exit(main())
