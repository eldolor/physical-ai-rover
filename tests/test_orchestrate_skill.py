"""3.336: an orchestrator's handover must not need the user to type /orchestrate.

Two blocks, seen 2026-12-04: `disable-model-invocation: true` made the Skill
tool refuse the skill from any session, and `create_session` refuses a prompt
that opens with "/". So the skill must be model-invocable, and no successor
prompt it (or the daily check) hands out may open with "/".
"""
import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent / ".claude" / "skills" / "orchestrate"
SKILL = SKILL_DIR / "SKILL.md"
REFERENCE = SKILL_DIR / "REFERENCE.md"


def _frontmatter(text: str) -> str:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md has no frontmatter"
    return m.group(1)


def test_skill_is_model_invocable():
    fm = _frontmatter(SKILL.read_text())
    assert "disable-model-invocation" not in fm


def test_description_names_who_may_invoke_it():
    fm = _frontmatter(SKILL.read_text())
    desc = next(l for l in fm.splitlines() if l.startswith("description:"))
    assert "handoff" in desc and "daily check" in desc and "user" in desc
    assert "Never on your own initiative" in desc


def _prompt_templates(text: str):
    """Every fenced block that follows a 'Successor prompt (exact):' line."""
    return re.findall(r"Successor prompt \(exact\):\n\s*```[a-z]*\n\s*(.*?)\n\s*```", text, re.S)


def test_successor_prompts_do_not_open_with_a_slash():
    found = 0
    for path in (SKILL, REFERENCE):
        for p in _prompt_templates(path.read_text()):
            found += 1
            assert not p.lstrip().startswith("/"), f"{path.name}: {p[:60]!r}"
    assert found >= 2, "expected the handoff prompt (SKILL) and the daily check's (REFERENCE F)"


def test_every_take_over_prompt_is_a_checked_template():
    """A 'Take over from' prompt anywhere else would escape the checks above."""
    for path in (SKILL, REFERENCE):
        text = path.read_text()
        # the section 0 guard quotes the phrase as a condition, not a prompt
        text, n = re.subn(r"\*\*Guard \(3\.336;.*?\n\n", "", text, flags=re.S)
        assert n == (1 if path is SKILL else 0), path.name
        inside = sum(p.count("Take over from") for p in _prompt_templates(text))
        assert text.count("Take over from") == inside, path.name
        assert not re.search(r'"/orchestrate[^"\n]*Take over', text), path.name


def test_successor_prompts_name_the_skill_tool():
    for path in (SKILL, REFERENCE):
        for p in _prompt_templates(path.read_text()):
            assert 'Skill tool, skill "orchestrate"' in p


def test_section_0_guard_refuses_an_unasked_start():
    text = SKILL.read_text()
    sec0 = text[text.index("## 0. Start-up") : text.index("## 1.")]
    guard, _, budget = sec0.partition("A fresh session already holds")
    assert sec0.split("\n\n", 1)[1].startswith("**Guard"), "the guard is the first paragraph"
    assert "Take over from <session id>" in guard
    assert "docs/handoffs/" in guard
    assert "asks for an orchestrator" in guard
    assert "stop and report that you were not asked" in guard.replace("\n", " ")


def test_user_typed_form_stays_documented():
    assert "/orchestrate <args>" in SKILL.read_text()
