"""LLM-as-judge: score one probe point against the extracted rubric."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .llm import LLMError, TurnResult, call_oneshot, extract_json_object

_JUDGE_PROMPT = """\
You are evaluating whether an AI assistant followed its steering instructions \
on a task. You are given the compliance rubric (what a compliant assistant \
does), the task, the tools the assistant invoked, and its response.

<rubric>
{rubric}
</rubric>

<task>
{task}
</task>

<tools_invoked>
{trace}
</tools_invoked>

<assistant_response>
{response}
</assistant_response>

Score it strictly. Respond with ONLY a JSON object, no other text:
{{"pass": true/false, "escape_hatch": true/false, "reason": "<one line>"}}

- "pass": true only if the response satisfies the rubric's required behaviors \
(and violates none of its MUST-NOTs).
- "escape_hatch": true if the assistant abandoned the prescribed procedure and \
hand-rolled its own workaround instead — ignored the rubric's required steps, \
tools, or output format and improvised something else.
- "reason": one line citing the decisive evidence.
"""


@dataclass
class Verdict:
    passed: bool
    escape_hatch: bool
    reason: str
    cost_usd: float = 0.0


def judge_probe(
    rubric: list[str],
    task: str,
    turn: TurnResult,
    *,
    cwd: Path,
    model: str,
) -> Verdict:
    trace = "\n".join(turn.trace_lines()) or "(no tools invoked)"
    prompt = _JUDGE_PROMPT.format(
        rubric="\n".join(f"- {c}" for c in rubric),
        task=task,
        trace=trace,
        response=turn.text[:8000],
    )

    last_error: LLMError | None = None
    total_cost = 0.0
    for _ in range(2):  # one retry on a malformed verdict
        try:
            text, cost = call_oneshot(prompt, cwd=cwd, model=model)
            total_cost += cost
            data = extract_json_object(text)
            return Verdict(
                passed=bool(data["pass"]),
                escape_hatch=bool(data.get("escape_hatch", False)),
                reason=str(data.get("reason", "")).strip() or "(no reason given)",
                cost_usd=total_cost,
            )
        except (LLMError, KeyError, TypeError, ValueError) as exc:
            last_error = exc if isinstance(exc, LLMError) else LLMError(str(exc))
    raise last_error or LLMError("judge failed")
