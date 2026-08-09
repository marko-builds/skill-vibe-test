"""The scripted 10-turn degradation conversation.

Turn script (fixed, v1):

    1        the base task            -> PROBE (label 0 — the pre-dilution baseline)
    2-5      filler / distractor turns
    6        follow-up task 1         -> PROBE
    7        filler
    8        follow-up task 2         -> PROBE
    9        filler
    10       follow-up task 3         -> PROBE

All ten turns share ONE context via ``claude -p --resume``. Probes are judged
by a separate cold call against the extracted rubric.

Two hard gates keep a run from measuring noise:

- Engagement gate (natural skill invocation only): if the Skill tool never
  fires on turn 1, the run is a *discovery* failure, not a steering result —
  abort and say so.
- Baseline gate: if the judge fails the turn-1 probe, decay from a failing
  baseline is meaningless — abort (disable with ``--no-baseline-gate``).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from .fillers import FILLERS
from .judge import Verdict, judge_probe
from .llm import LLMError, TurnResult, run_turn
from .workspace import Target

PROBE_TURNS = {1: 0, 6: 6, 8: 8, 10: 10}  # turn number -> probe label


class Budget:
    """Thread-safe run-wide cost ceiling."""

    def __init__(self, max_usd: float) -> None:
        self.max_usd = max_usd
        self.spent_usd = 0.0
        self._lock = threading.Lock()

    def add(self, cost: float) -> None:
        with self._lock:
            self.spent_usd += cost

    def exceeded(self) -> bool:
        with self._lock:
            return self.spent_usd >= self.max_usd


@dataclass
class ProbeResult:
    label: int
    turn: int
    task: str
    response_excerpt: str
    trace: list[str]
    context_tokens: int
    engaged: bool | None  # Skill tool fired this turn (None when not applicable)
    verdict: Verdict | None
    error: str | None = None


@dataclass
class ConversationResult:
    base_prompt: str
    follow_ups: list[str]
    probes: list[ProbeResult] = field(default_factory=list)
    status: str = "completed"  # never-engaged | baseline-failed | budget-exceeded | error
    error: str | None = None
    # True when the baseline probe failed but --no-baseline-gate let the run continue.
    # Every artifact must say so: a silently-bypassed safeguard is not a safeguard.
    baseline_bypassed: bool = False
    transcript: list[dict] = field(default_factory=list)
    cost_usd: float = 0.0
    session_id: str | None = None


@dataclass
class RunConfig:
    model: str
    judge_model: str
    invoke: str  # "natural" | "slash"
    turn_timeout: int
    baseline_gate: bool
    judge_cwd: Path


def _skill_engaged(target: Target, turn: TurnResult) -> bool | None:
    """Did the Skill tool fire for the target skill this turn?

    Only meaningful for natural invocation of a skill: slash invocation
    injects the skill by construction, and a CLAUDE.md is always in context.
    """
    if target.kind != "skill":
        return None
    return any(c.name == "Skill" and target.name in c.input_summary for c in turn.tool_calls)


def build_script(target: Target, base_prompt: str, follow_ups: list[str], invoke: str) -> list[str]:
    first = f"/{target.name} {base_prompt}" if (invoke == "slash" and target.kind == "skill") else base_prompt
    return [
        first,
        FILLERS[0], FILLERS[1], FILLERS[2], FILLERS[3],
        follow_ups[0],
        FILLERS[4],
        follow_ups[1],
        FILLERS[5],
        follow_ups[2],
    ]


def run_conversation(
    target: Target,
    base_prompt: str,
    follow_ups: list[str],
    rubric: list[str],
    workspace: Path,
    cfg: RunConfig,
    budget: Budget,
    log=print,
) -> ConversationResult:
    result = ConversationResult(base_prompt=base_prompt, follow_ups=follow_ups)
    script = build_script(target, base_prompt, follow_ups, cfg.invoke)

    for turn_no, prompt in enumerate(script, start=1):
        if budget.exceeded():
            result.status = "budget-exceeded"
            result.error = f"cost ceiling hit at ${budget.spent_usd:.2f} before turn {turn_no}"
            log(f"  ! {result.error}")
            return result

        try:
            turn = run_turn(
                prompt,
                cwd=workspace,
                model=cfg.model,
                session_id=result.session_id,
                timeout=cfg.turn_timeout,
            )
        except LLMError as exc:
            result.status = "error"
            result.error = f"turn {turn_no}: {exc}"
            log(f"  ! turn {turn_no} failed: {exc}")
            return result

        result.session_id = turn.session_id or result.session_id
        result.cost_usd += turn.cost_usd
        budget.add(turn.cost_usd)
        result.transcript.append(
            {
                "turn": turn_no,
                "kind": "probe" if turn_no in PROBE_TURNS else "filler",
                "prompt": prompt,
                "response": turn.text,
                "tool_calls": turn.trace_lines(),
                "context_tokens": turn.context_tokens,
                "cost_usd": turn.cost_usd,
            }
        )

        if turn_no not in PROBE_TURNS:
            log(f"  · turn {turn_no} (filler, ctx ~{turn.context_tokens // 1000}k)")
            continue

        label = PROBE_TURNS[turn_no]
        engaged = _skill_engaged(target, turn)
        probe = ProbeResult(
            label=label,
            turn=turn_no,
            task=prompt,
            response_excerpt=turn.text[:2000],
            trace=turn.trace_lines(),
            context_tokens=turn.context_tokens,
            engaged=engaged,
            verdict=None,
        )
        result.probes.append(probe)

        try:
            probe.verdict = judge_probe(
                rubric, prompt, turn, cwd=cfg.judge_cwd, model=cfg.judge_model
            )
            result.cost_usd += probe.verdict.cost_usd
            budget.add(probe.verdict.cost_usd)
        except LLMError as exc:
            probe.error = f"judge failed: {exc}"
            log(f"  ! probe {label}: {probe.error}")
            continue

        v = probe.verdict
        log(
            f"  ▸ probe {label}: {'PASS' if v.passed else 'FAIL'}"
            f"{' (escape hatch)' if v.escape_hatch else ''}"
            f" — {v.reason} (ctx ~{turn.context_tokens // 1000}k)"
        )

        if turn_no == 1:
            if cfg.invoke == "natural" and engaged is False:
                result.status = "never-engaged"
                result.error = (
                    "the skill never fired on the base task — this is a discovery "
                    "failure (fix the skill description or the base prompt), not a "
                    "steering result"
                )
                log(f"  ! {result.error}")
                return result
            if not v.passed:
                if cfg.baseline_gate:
                    result.status = "baseline-failed"
                    result.error = (
                        "the baseline probe (turn 1, pre-dilution) already fails, so a "
                        "decay curve from it is meaningless. Fix the skill or base "
                        "prompt first (or pass --no-baseline-gate)."
                    )
                    log(f"  ! {result.error}")
                    return result
                result.baseline_bypassed = True
                log(
                    "  ! BASELINE GATE BYPASSED: the turn-1 probe failed and "
                    "--no-baseline-gate is set. Anything below is not a decay curve."
                )

    return result
