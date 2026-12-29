"""The short text around the skills list."""

from agent.src.agent.skills_prompt import SKILLS_PROMPT, use_short_skills_prompt
from deepagents.middleware.skills import SkillsMiddleware


def test_it_replaces_the_librarys_text_and_nobody_elses():
    use_short_skills_prompt()
    ours = SkillsMiddleware(backend=None, sources=["/skills/"])
    custom = "{skills_locations}{skills_load_warnings}{skills_list} mine"
    theirs = SkillsMiddleware(backend=None, sources=["/skills/"], system_prompt=custom)
    assert ours.system_prompt_template == SKILLS_PROMPT
    assert theirs.system_prompt_template == custom


def test_it_has_every_part_the_library_fills_in():
    filled = SKILLS_PROMPT.format(
        skills_locations="L", skills_load_warnings="W", skills_list="S"
    )
    assert "LW" in filled
