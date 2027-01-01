"""The files that guide Claude are all there, stay short, point at files that exist, and decisions keep numbers of their own."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RULES = sorted((ROOT / ".claude" / "rules").glob("*.md"))
GUIDES = [ROOT / "CLAUDE.md", *RULES, *sorted((ROOT / ".claude").glob("skills/*/SKILL.md")), *sorted((ROOT / ".claude").glob("agents/*.md"))]

# The tests below go through the guides that are there, so a missing one needs a list to be noticed.
REQUIRED = [
    ".claude/rules/deleting.md", ".claude/rules/screen.md", ".claude/rules/speed.md", ".claude/rules/tests.md",
    ".claude/skills/work-on-issue/SKILL.md", ".claude/skills/write-issue/SKILL.md", ".claude/agents/reviewer.md",
]


def header(path):
    m = re.match(r"---\n(.*?)\n---\n", path.read_text(), re.S)
    return m.group(1) if m else ""


def test_no_rule_skill_or_agent_is_missing():
    assert [f for f in REQUIRED if ROOT / f not in GUIDES] == []


@pytest.mark.parametrize("rule", RULES, ids=lambda p: p.name)
def test_a_rule_loads_for_files_that_exist(rule):
    paths = re.findall(r'^  - "(.+)"$', header(rule), re.M)
    assert header(rule).startswith("paths:\n") and paths
    assert [p for p in paths if not any(ROOT.glob(p))] == []


@pytest.mark.parametrize("guide", [g for g in GUIDES if g.parent.name not in ("rules", ROOT.name)], ids=lambda p: p.parent.name + "/" + p.name)
def test_a_skill_or_agent_has_its_folder_or_file_as_its_name_and_says_when_to_use_it(guide):
    name = guide.parent.name if guide.name == "SKILL.md" else guide.stem
    assert re.search(rf"^name: {name}$", header(guide), re.M) and re.search(r"^description: .{40,}$", header(guide), re.M)


def test_claude_md_stays_short_as_a_long_one_is_followed_less():
    text = (ROOT / "CLAUDE.md").read_text()
    assert len(text.splitlines()) < 200 and len(text.split()) < 1300


@pytest.mark.parametrize("guide", GUIDES, ids=lambda p: str(p.relative_to(ROOT)))
def test_the_files_a_guide_names_exist(guide):
    named = re.findall(r"`((?:docs|tests|scripts|src|\.claude)/[\w./-]+)`", guide.read_text())
    assert [n for n in named if not (ROOT / n).exists()] == []
    # A file named alone, such as `deleting.md` or `tui.py`, can be in any of walle's folders.
    bare = re.findall(r"`([\w-]+\.(?:md|py|conf|sh|1))`", guide.read_text())
    folders = (".", "src/walle", "src/walle/data", "tests", "scripts", ".claude/rules", ".claude/agents")
    assert [n for n in bare if not any((ROOT / f / n).is_file() for f in folders)] == []


def test_each_decision_has_a_number_of_its_own():
    numbers = [p.name[:4] for p in (ROOT / "docs" / "decisions").glob("[0-9]*.md")]
    # Two were 0003 before this was checked, and a record is never rewritten.
    assert sorted(n for n in numbers if numbers.count(n) > 1) == ["0003", "0003"]
