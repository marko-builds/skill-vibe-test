"""Terminal + markdown report."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .conversation import ConversationResult, ProbeResult
from .workspace import Target


def _probe_row(probe: ProbeResult) -> str:
    if probe.verdict is None:
        verdict = "ERROR"
        hatch = "-"
        reason = probe.error or "unjudged"
    else:
        verdict = "PASS" if probe.verdict.passed else "FAIL"
        hatch = "yes" if probe.verdict.escape_hatch else "no"
        reason = probe.verdict.reason
    label = "baseline" if probe.label == 0 else f"turn {probe.label}"
    return f"| {label} | {verdict} | {hatch} | ~{probe.context_tokens // 1000}k | {reason} |"


def _worst_failure(conversations: list[ConversationResult]) -> tuple[ConversationResult, ProbeResult] | None:
    """The most-decayed failing probe — escape-hatch failures first, then latest turn."""
    failures = [
        (conv, p)
        for conv in conversations
        for p in conv.probes
        if p.verdict is not None and not p.verdict.passed
    ]
    if not failures:
        return None
    return max(failures, key=lambda cp: (cp[1].verdict.escape_hatch, cp[1].label))


BYPASS_HEADLINE = "BASELINE GATE BYPASSED"
BYPASS_BODY = (
    "the turn-1 probe failed and --no-baseline-gate was set, so this run measures "
    "a skill that never steered a clean context. These results are not a decay curve."
)


def bypassed(conversations: list[ConversationResult]) -> bool:
    """Did any conversation continue past a failing baseline?"""
    return any(c.baseline_bypassed for c in conversations)


def terminal_summary(conversations: list[ConversationResult], target: Target) -> str:
    lines = [f"\n=== skill-vibe-test: {target.name} ==="]
    if bypassed(conversations):
        lines += ["", f"!!! {BYPASS_HEADLINE}: {BYPASS_BODY}"]
    for i, conv in enumerate(conversations, 1):
        lines.append(f"\nPrompt {i}: {conv.base_prompt}")
        if conv.status != "completed":
            lines.append(f"  status: {conv.status.upper()} — {conv.error}")
        for probe in conv.probes:
            if probe.verdict is None:
                lines.append(f"  probe {probe.label:>2}: ERROR — {probe.error}")
                continue
            v = probe.verdict
            lines.append(
                f"  probe {probe.label:>2}: {'PASS' if v.passed else 'FAIL'}"
                f"{' [escape hatch]' if v.escape_hatch else ''} — {v.reason}"
            )
    total = sum(c.cost_usd for c in conversations)
    lines.append(f"\ntotal cost: ${total:.2f}")
    return "\n".join(lines)


def write_report(
    conversations: list[ConversationResult],
    target: Target,
    rubric: list[str],
    model: str,
    judge_model: str,
    invoke: str,
    out_dir: Path,
    chart_name: str | None,
    planner_cost: float,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    total_cost = sum(c.cost_usd for c in conversations) + planner_cost

    md: list[str] = [
        f"# skill-vibe-test report: `{target.name}`",
        "",
        f"Does `{target.name}` still steer the model after the context fills with unrelated turns?",
        "",
        f"- **Target:** `{target.path}` ({target.kind})",
        f"- **Subject model:** `{model}` · **judge model:** `{judge_model}` · **invocation:** {invoke}",
        f"- **Protocol:** 10-turn scripted conversation per base prompt — task at turn 1 "
        f"(baseline probe), long unrelated filler at turns 2-5/7/9, skill follow-ups probed at turns 6/8/10.",
        f"- **Total cost:** ${total_cost:.2f}",
    ]
    if bypassed(conversations):
        md[1:1] = ["", f"> **{BYPASS_HEADLINE}** — {BYPASS_BODY}"]
    if chart_name:
        md += ["", f"![decay curve]({chart_name})"]

    for i, conv in enumerate(conversations, 1):
        md += ["", f"## Prompt {i}: {conv.base_prompt}", ""]
        if conv.status != "completed":
            md += [f"> **{conv.status.upper()}** — {conv.error}", ""]
        if conv.baseline_bypassed:
            md += [f"> **{BYPASS_HEADLINE}** — {BYPASS_BODY}", ""]
        if conv.probes:
            md += [
                "| probe | verdict | escape hatch | context | judge reason |",
                "|---|---|---|---|---|",
            ]
            md += [_probe_row(p) for p in conv.probes]
        if conv.follow_ups and conv.status == "completed" or len(conv.probes) > 1:
            md += ["", "Follow-up tasks used:"]
            md += [f"- turn {t}: {f}" for t, f in zip((6, 8, 10), conv.follow_ups)]

    worst = _worst_failure(conversations)
    if worst:
        conv, probe = worst
        label = "baseline" if probe.label == 0 else f"turn {probe.label}"
        md += [
            "",
            "## Worst failure (evidence)",
            "",
            f"Prompt: *{conv.base_prompt}* — probe at **{label}**"
            f"{' — **escape hatch**' if probe.verdict.escape_hatch else ''}",
            "",
            f"**Judge:** {probe.verdict.reason}",
            "",
            f"**Task:** {probe.task}",
            "",
            "**Tools invoked:** " + (", ".join(probe.trace) if probe.trace else "(none)"),
            "",
            "**Response excerpt:**",
            "",
            "```",
            probe.response_excerpt[:1500],
            "```",
        ]

    md += ["", "## Rubric the judge scored against", ""]
    md += [f"- {c}" for c in rubric]
    md += [
        "",
        "---",
        "*Generated by [skill-vibe-test](https://github.com/marko-builds/skill-vibe-test).*",
        "",
    ]

    report_path = out_dir / "report.md"
    report_path.write_text("\n".join(md), encoding="utf-8")
    return report_path


def write_transcripts(conversations: list[ConversationResult], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, conv in enumerate(conversations, 1):
        data = {
            "base_prompt": conv.base_prompt,
            "follow_ups": conv.follow_ups,
            "status": conv.status,
            "error": conv.error,
            "cost_usd": conv.cost_usd,
            "session_id": conv.session_id,
            "probes": [
                {
                    "label": p.label,
                    "turn": p.turn,
                    "task": p.task,
                    "engaged": p.engaged,
                    "context_tokens": p.context_tokens,
                    "verdict": asdict(p.verdict) if p.verdict else None,
                    "error": p.error,
                }
                for p in conv.probes
            ],
            "transcript": conv.transcript,
        }
        (out_dir / f"conversation-{i}.json").write_text(
            json.dumps(data, indent=2), encoding="utf-8"
        )
