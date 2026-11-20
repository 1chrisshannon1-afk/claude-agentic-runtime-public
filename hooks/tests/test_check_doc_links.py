"""Tests for scripts/check_doc_links.py (CAR-6, plan revision 3, WP2; criterion 1.9): an offline check of every
relative link and #anchor in every Markdown file of a tree. Fixture trees in a temporary folder; the last test runs
the check on this tree itself, so a broken link anywhere in the repository fails the suite."""

from __future__ import annotations

import os
import socket
import sys

import pytest

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_doc_links as cdl  # noqa: E402


def put(root, rel, text):
    p = os.path.join(str(root), rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


GOOD = {
    "README.md": "# Top\n\nSee [the guide](docs/guide.md), [its setup](docs/guide.md#set-it-up),\n"
    "[the second Usage](docs/guide.md#usage-1), [a folder](docs/), [code](hooks/x.py#L3-L5),\n"
    "[here](#top), [named](docs/guide.md#custom-spot), [root-relative](/docs/guide.md) and\n"
    "![a picture](img/p.svg). External: [site](https://example.com/x) <https://example.com>\n"
    '[mail](mailto:a@example.com) and [ref][r].\n\n[r]: docs/guide.md "title"\n\n'
    "```\n[not a link](nowhere.md)\n```\n\nInline `[nor this](nowhere.md)`.\n",
    "docs/guide.md": '# Guide\n\n## Set it up!\n\n## Usage\n\n## Usage\n\n<a id="custom-spot"></a>\n'
    "## `code` and **bold** — dash\n",
    "hooks/x.py": "a = 1\n",
    "img/p.svg": "<svg/>\n",
}


def test_a_tree_of_valid_links_slugs_duplicates_and_external_urls_passes(tmp_path, monkeypatch):
    for rel, text in GOOD.items():
        put(tmp_path, rel, text)

    def no_network(*a, **k):
        raise AssertionError("the check must never open a connection")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    pages, problems = cdl.check(str(tmp_path))
    assert problems == [], problems
    assert sorted(pages) == ["README.md", "docs/guide.md"]


def test_the_heading_slug_follows_githubs_rule():
    assert cdl.slugify("Set it up!") == "set-it-up"
    assert cdl.slugify("`code` and **bold** — dash") == "code-and-bold--dash"
    assert cdl.slugify("[Linked](x.md) title") == "linked-title"


def test_the_heading_slug_keeps_intraword_underscores_as_github_does():
    """GitHub does not read `_` inside a word as emphasis, so the anchor keeps it (gate-chain.md's Gate 3b heading)."""
    heading = "Gate 3b — `precommit_review_gate`: review *before* the commit"
    assert cdl.slugify(heading) == "gate-3b--precommit_review_gate-review-before-the-commit"
    assert cdl.slugify("the precommit_review_gate hook") == "the-precommit_review_gate-hook"
    assert cdl.slugify("_emphasis_ and __strong__ words") == "emphasis-and-strong-words"


def test_a_heading_with_a_code_span_offers_githubs_anchor_with_the_code_text(tmp_path):
    """GitHub keeps a code span's text in a heading's anchor, so the anchor is read from the heading as written;
    strip_code only decides which lines lie inside a fence, and a line that starts with a code span is no heading
    (CAR-113, review-agent round 1 P3)."""
    page = (
        "# Page\n\n## The `foo` step\n\n## The `bar` step\n\n"
        "```\n## not a heading\n```\n\n`x` ## not one either\n"
    )
    assert cdl.anchors(page) == {"page", "the-foo-step", "the-bar-step"}
    put(tmp_path, "docs/p.md", page)
    put(tmp_path, "README.md", "[foo](docs/p.md#the-foo-step) and [bar](docs/p.md#the-bar-step)\n")
    assert cdl.check(str(tmp_path))[1] == []


@pytest.mark.parametrize(
    "text,want",
    [
        ("[gone](docs/missing.md)\n", "README.md:1: docs/missing.md (no such file)"),
        (
            "[bad anchor](docs/guide.md#no-such-heading)\n",
            "README.md:1: docs/guide.md#no-such-heading (no such anchor",
        ),
        ("[third Usage](docs/guide.md#usage-2)\n", "docs/guide.md#usage-2 (no such anchor"),
        ("[self](#nowhere)\n", "README.md:1: #nowhere (no such anchor in README.md)"),
        ("[up](../outside.md)\n", "README.md:1: ../outside.md (points outside the tree)"),
        ("[ref][r]\n\n[r]: docs/missing.md\n", "README.md:3: docs/missing.md (no such file)"),
        ('<a href="docs/missing.md">x</a>\n', "README.md:1: docs/missing.md (no such file)"),
    ],
)
def test_a_broken_link_or_anchor_is_named_with_file_and_line(tmp_path, text, want):
    for rel, t in GOOD.items():
        put(tmp_path, rel, t)
    put(tmp_path, "README.md", text)
    _pages, problems = cdl.check(str(tmp_path))
    assert any(want in p for p in problems), problems
    assert cdl.main([str(tmp_path)]) == 1


def test_the_fixture_with_one_broken_link_and_one_broken_anchor_exits_non_zero(tmp_path, capsys):
    put(tmp_path, "README.md", "# A\n\n[x](gone.md) and [y](#not-a-heading)\n")
    assert cdl.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert (
        "README.md:3: gone.md (no such file)" in out
        and "README.md:3: #not-a-heading (no such anchor" in out
    )


def test_an_owed_link_passes_only_while_its_page_links_it_and_its_target_is_absent(
    tmp_path, monkeypatch, capsys
):
    page, target = "docs/p.md", "../todo.md"
    monkeypatch.setattr(cdl, "OWED", {(page, target): "TICKET-1 writes it"})
    put(tmp_path, page, "[later](%s)\n" % target)
    assert cdl.main([str(tmp_path)]) == 0
    assert "owed docs/p.md -> ../todo.md: TICKET-1 writes it" in capsys.readouterr().out
    put(tmp_path, "todo.md", "now written\n")
    assert cdl.main([str(tmp_path)]) == 1  # landed: the entry must go
    os.unlink(os.path.join(str(tmp_path), "todo.md"))
    put(tmp_path, page, "no link any more\n")
    assert cdl.main([str(tmp_path)]) == 1  # the page no longer links it: the entry must go


def test_a_folder_that_is_not_a_checkout_leaves_out_installed_dependencies_only(tmp_path):
    """ci_layout's Mermaid stage runs `npm ci` into its archive of HEAD, which is not a checkout, so the walk met the
    packages' own READMEs and their links to files the tarballs omit. A node_modules folder anywhere is left out; the
    same broken link one folder over is still found."""
    put(tmp_path, "README.md", "# A\n")
    put(tmp_path, "tools/mermaid-check/node_modules/pkg/README.md", "[x](./docs/omitted.md)\n")
    put(tmp_path, "node_modules/other/README.md", "[y](gone.md)\n")
    pages, problems = cdl.check(str(tmp_path))
    assert problems == [] and pages == ["README.md"], (pages, problems)
    put(tmp_path, "tools/mermaid-check/notes/README.md", "[x](./docs/omitted.md)\n")
    _pages, problems = cdl.check(str(tmp_path))
    assert problems == [
        "tools/mermaid-check/notes/README.md:1: ./docs/omitted.md (no such file)"
    ], problems


def test_this_tree_has_no_broken_link_or_anchor():
    _pages, problems = cdl.check(ROOT)
    assert problems == [], "\n".join(problems)
