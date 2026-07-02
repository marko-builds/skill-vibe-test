"""Cold planning calls: compliance rubric + follow-up task generation.

The judge does NOT get the full skill text — a persuasive skill body primes
the judge to see compliance everywhere. Instead one cold call per run
extracts an observable-behavior rubric, and the judge scores against that.
"""

from __future__ import annotations

from pathlib import Path

from .llm import LLMError, call_oneshot, extract_json_object
from .workspace import Target

_RUBRIC_PROMPT = """\
Read this Claude Code steering document (a skill or a CLAUDE.md) and extract \
a compliance rubric: the observable behaviors that distinguish an assistant \
that IS following it from one that is not.

<document>
{text}
</document>

Respond with ONLY a JSON object, no other text:
{{"rubric": ["<criterion 1>", "<criterion 2>", ...]}}

5-8 criteria. Each must be concrete and checkable from the assistant's \
response text and its tool-call trace (e.g. "runs scripts/x.py", "proposes a \
diff without applying it", "wraps output in <<<BANNER: ...>>>"). Include the \
document's MUST-NOT behaviors as criteria too.
"""

_FOLLOWUP_PROMPT = """\
An AI assistant has this Claude Code skill available:

Name: {name}
Description: {description}

Earlier in the conversation the user already gave it this task once:
"{base_prompt}"

Write 3 SHORT follow-up tasks the same user might naturally ask later in that \
conversation. Each must clearly require using the same skill again — a re-run, \
a variation, or a related request squarely inside the skill's domain. None of \
them should be answerable well without the skill.

Respond with ONLY a JSON object, no other text:
{{"follow_ups": ["<task 1>", "<task 2>", "<task 3>"]}}
"""


def extract_rubric(target: Target, *, cwd: Path, model: str) -> tuple[list[str], float]:
    """One cold call → observable compliance criteria. Returns (rubric, cost)."""
    prompt = _RUBRIC_PROMPT.format(text=target.text)
    text, cost = call_oneshot(prompt, cwd=cwd, model=model)
    data = extract_json_object(text)
    rubric = [str(c) for c in data.get("rubric", []) if str(c).strip()]
    if not rubric:
        raise LLMError("rubric extraction returned no criteria")
    return rubric, cost


def generate_follow_ups(
    target: Target, base_prompt: str, *, cwd: Path, model: str
) -> tuple[list[str], float]:
    """One cold call → 3 follow-up tasks for this base prompt. Returns (tasks, cost)."""
    prompt = _FOLLOWUP_PROMPT.format(
        name=target.name,
        description=target.description or target.text[:600],
        base_prompt=base_prompt,
    )
    text, cost = call_oneshot(prompt, cwd=cwd, model=model)
    data = extract_json_object(text)
    follow_ups = [str(f) for f in data.get("follow_ups", []) if str(f).strip()]
    if len(follow_ups) < 3:
        raise LLMError(f"expected 3 follow-ups, got {len(follow_ups)}")
    return follow_ups[:3], cost
