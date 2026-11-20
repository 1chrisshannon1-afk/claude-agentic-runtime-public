"""The settings-layer invariant for #nnnn: no ``permissions.ask`` rule may name a Bash command.

A settings ask rule prompts even when every hook allows the call, and a background subagent
cannot answer a prompt, so it hangs forever. Bash asks belong to the hook gates (gate 7 asks in
the main session and denies with a reason in a subagent). This file holds the scanner and the
proof that it catches a rule; the live scan of every settings layer lands with the settings
removal (plan step 5), once the operator approves it.
"""

from __future__ import annotations

import json

import pytest


def bash_ask_rules(paths) -> list[tuple[str, str]]:
    """Every ``(path, rule)`` whose ``permissions.ask`` entry starts with ``Bash(``.

    A path that does not exist is skipped (a CI box has no project layers). A file that exists but
    does not parse raises: a broken settings file must not pass the invariant silently.
    """
    found = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            continue
        ask = (data.get("permissions") or {}).get("ask") or []
        found.extend((str(path), str(r)) for r in ask if _names_bash(str(r)))
    return found


def _names_bash(rule: str) -> bool:
    # A bare "Bash" rule prompts on EVERY Bash call, the worst hang of all; surrounding whitespace must not hide one.
    r = rule.strip()
    return r == "Bash" or r.startswith("Bash(")


def _layer(tmp_path, name, ask):
    p = tmp_path / name
    p.write_text(
        json.dumps({"permissions": {"allow": ["Bash(ls:*)"], "ask": ask}}), encoding="utf-8"
    )
    return p


def test_scanner_catches_a_bash_ask_rule(tmp_path):
    bad = _layer(tmp_path, "settings.json", ["Bash(git push:*)", "mcp__workspace__gmail_send"])
    assert bash_ask_rules([bad]) == [(str(bad), "Bash(git push:*)")]


@pytest.mark.parametrize("rule", ["Bash", " Bash(git stash:*)", "Bash "])
def test_scanner_catches_bare_and_padded_bash_rules(tmp_path, rule):
    bad = _layer(tmp_path, "settings.json", [rule, "Bashful"])
    assert bash_ask_rules([bad]) == [(str(bad), rule)]


def test_scanner_passes_layers_without_bash_asks_and_skips_absent_files(tmp_path):
    ok = _layer(tmp_path, "settings.json", ["mcp__workspace__gmail_send"])
    bare = tmp_path / "settings.local.json"
    bare.write_text("{}", encoding="utf-8")
    assert bash_ask_rules([ok, bare, tmp_path / "absent.json"]) == []


def test_scanner_refuses_an_unparseable_layer(tmp_path):
    broken = tmp_path / "settings.json"
    broken.write_text("{nope", encoding="utf-8")
    with pytest.raises(ValueError):
        bash_ask_rules([broken])
