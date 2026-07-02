"""skill-vibe-test CLI entry point."""

from __future__ import annotations

import argparse
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .chart import render_chart
from .conversation import Budget, ConversationResult, RunConfig, run_conversation
from .llm import LLMError
from .planner import extract_rubric, generate_follow_ups
from .report import terminal_summary, write_report, write_transcripts
from .workspace import build_workspace, cleanup_workspace, load_target, parse_include


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="skill-vibe-test",
        description=(
            "Run a Claude Code skill (SKILL.md) or CLAUDE.md through a scripted "
            "10-turn conversation and measure whether its steering survives as the "
            "context fills with unrelated turns."
        ),
    )
    parser.add_argument("target", type=Path, help="path to a SKILL.md or CLAUDE.md")
    parser.add_argument(
        "-p", "--prompt", action="append", required=True, dest="prompts",
        help="a base task prompt that should trigger the target (repeat 1-3 times)",
    )
    parser.add_argument(
        "--follow-up", action="append", default=None, dest="follow_ups",
        help="override the 3 auto-generated follow-up tasks (give exactly 3; used for every base prompt)",
    )
    parser.add_argument(
        "--include", action="append", default=[], metavar="SRC[:DEST]",
        help="stage an extra file/dir the skill needs into the isolated workspace "
        "(DEST is workspace-relative; defaults to the source basename)",
    )
    parser.add_argument("--model", default="sonnet", help="subject model (default: sonnet)")
    parser.add_argument("--judge-model", default="sonnet", help="judge/planner model (default: sonnet)")
    parser.add_argument(
        "--invoke", choices=["natural", "slash"], default="natural",
        help="how turn 1 invokes a skill: natural language (tests discovery too) or "
        "an explicit /skill-name command (default: natural)",
    )
    parser.add_argument("--out", type=Path, default=Path("skill-vibe-report"), help="output directory")
    parser.add_argument("--max-cost", type=float, default=15.0, help="hard USD ceiling for the whole run (default: 15)")
    parser.add_argument("--turn-timeout", type=int, default=600, help="seconds per subject turn (default: 600)")
    parser.add_argument("--sequential", action="store_true", help="run base prompts one at a time instead of in parallel")
    parser.add_argument("--no-chart", action="store_true", help="skip the PNG decay chart")
    parser.add_argument("--no-baseline-gate", action="store_true", help="continue even if the baseline probe fails")
    parser.add_argument("--keep-workspace", action="store_true", help="keep the throwaway workspaces for debugging")
    args = parser.parse_args(argv)

    if not 1 <= len(args.prompts) <= 3:
        parser.error("give 1-3 --prompt values")
    if args.follow_ups is not None and len(args.follow_ups) != 3:
        parser.error("--follow-up must be given exactly 3 times")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    try:
        target = load_target(args.target)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    includes = [parse_include(spec) for spec in args.include]
    budget = Budget(args.max_cost)
    planner_cost = 0.0

    with tempfile.TemporaryDirectory(prefix="skill-vibe-judge-") as judge_dir:
        cfg = RunConfig(
            model=args.model,
            judge_model=args.judge_model,
            invoke=args.invoke,
            turn_timeout=args.turn_timeout,
            baseline_gate=not args.no_baseline_gate,
            judge_cwd=Path(judge_dir),
        )

        print(f"target: {target.name} ({target.kind}) · subject={args.model} · judge={args.judge_model}")

        # 1. One cold call: extract the observable-compliance rubric the judge scores against.
        print("extracting compliance rubric...")
        try:
            rubric, cost = extract_rubric(target, cwd=cfg.judge_cwd, model=cfg.judge_model)
            planner_cost += cost
            budget.add(cost)
        except LLMError as exc:
            print(f"error: rubric extraction failed: {exc}", file=sys.stderr)
            return 1
        for criterion in rubric:
            print(f"  - {criterion}")

        # 2. Follow-up tasks per base prompt (turns 6/8/10), unless supplied.
        follow_ups_per_prompt: list[list[str]] = []
        for prompt in args.prompts:
            if args.follow_ups:
                follow_ups_per_prompt.append(args.follow_ups)
                continue
            try:
                follow_ups, cost = generate_follow_ups(
                    target, prompt, cwd=cfg.judge_cwd, model=cfg.judge_model
                )
                planner_cost += cost
                budget.add(cost)
                follow_ups_per_prompt.append(follow_ups)
            except LLMError as exc:
                print(f"error: follow-up generation failed for '{prompt}': {exc}", file=sys.stderr)
                return 1

        # 3. One isolated workspace + one 10-turn conversation per base prompt.
        workspaces = [build_workspace(target, includes) for _ in args.prompts]

        def _run(i: int) -> ConversationResult:
            prompt = args.prompts[i]

            def log(msg: str) -> None:
                print(f"[prompt {i + 1}] {msg}")

            log(f"starting 10-turn conversation: {prompt}")
            return run_conversation(
                target, prompt, follow_ups_per_prompt[i], rubric,
                workspaces[i], cfg, budget, log=log,
            )

        try:
            if args.sequential or len(args.prompts) == 1:
                conversations = [_run(i) for i in range(len(args.prompts))]
            else:
                with ThreadPoolExecutor(max_workers=len(args.prompts)) as pool:
                    conversations = list(pool.map(_run, range(len(args.prompts))))
        finally:
            if args.keep_workspace:
                for ws in workspaces:
                    print(f"workspace kept: {ws}")
            else:
                for ws in workspaces:
                    cleanup_workspace(ws)

    # 4. Aggregate: transcripts, markdown report, decay chart.
    args.out.mkdir(parents=True, exist_ok=True)
    write_transcripts(conversations, args.out / "transcripts")

    chart_name = None
    if not args.no_chart:
        chart_name = "decay.png"
        try:
            render_chart(conversations, target.name, args.model, args.out / chart_name)
        except Exception as exc:  # matplotlib backend issues shouldn't kill the report
            print(f"warning: chart rendering failed: {exc}", file=sys.stderr)
            chart_name = None

    report_path = write_report(
        conversations, target, rubric, args.model, args.judge_model,
        args.invoke, args.out, chart_name, planner_cost,
    )

    print(terminal_summary(conversations, target))
    print(f"\nreport:  {report_path}")
    if chart_name:
        print(f"chart:   {args.out / chart_name}")
    print(f"transcripts: {args.out / 'transcripts'}/")

    # Exit code mirrors the finding: 0 = all probes passed, 1 = degradation/failure found.
    all_pass = conversations and all(
        c.status == "completed"
        and c.probes
        and all(p.verdict is not None and p.verdict.passed for p in c.probes)
        for c in conversations
    )
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
