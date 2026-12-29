"""A short form of the text deepagents puts around the list of skills."""

from __future__ import annotations

from typing import Any

SKILLS_PROMPT = """

## Skills

{skills_locations}{skills_load_warnings}

{skills_list}

When a request matches a skill above, read its file with `read_file` and
`limit=1000` before you start, then follow it. Use absolute paths for any
file it names."""


def use_short_skills_prompt() -> None:
    """Replace the library's default text, once. A caller's own text stays."""
    from deepagents.middleware import skills

    if getattr(skills.SkillsMiddleware, "_short_prompt_applied", False):
        return
    original_init = skills.SkillsMiddleware.__init__
    library_default = skills.SKILLS_SYSTEM_PROMPT

    def __init__(self: Any, **kwargs: Any) -> None:  # noqa: N807
        if kwargs.get("system_prompt", library_default) is library_default:
            kwargs["system_prompt"] = SKILLS_PROMPT
        original_init(self, **kwargs)

    skills.SkillsMiddleware.__init__ = __init__  # type: ignore[method-assign]
    skills.SkillsMiddleware._short_prompt_applied = True  # type: ignore[attr-defined]
