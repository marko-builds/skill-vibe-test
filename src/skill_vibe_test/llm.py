"""Claude Code CLI drivers.

Two call shapes, both subprocess wrappers around ``claude -p``:

- :func:`run_turn` — one turn of the subject conversation. Uses
  ``--output-format stream-json`` so the tool-use trace is captured (the
  judge needs to see *what the model did*, not just its final prose), and
  ``--resume`` to keep every turn in one growing context.
- :func:`call_oneshot` — a single cold call (judge, planner). Plain
  ``--output-format json``.

Both run with ``--setting-sources project`` so the subject is steered only
by the workspace under test, never by the operator's user-level config.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class LLMError(Exception):
    """Raised when a Claude Code CLI call fails."""


@dataclass
class ToolCall:
    name: str
    input_summary: str


@dataclass
class TurnResult:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    session_id: str | None = None
    cost_usd: float = 0.0
    context_tokens: int = 0
    num_turns: int = 0

    def trace_lines(self) -> list[str]:
        return [f"{c.name}({c.input_summary})" for c in self.tool_calls]


def _base_cmd(model: str) -> list[str]:
    return ["claude", "-p", "--model", model, "--setting-sources", "project"]


def _run(cmd: list[str], prompt: str, cwd: Path, timeout: int) -> str:
    try:
        result = subprocess.run(
            cmd,
            input=prompt,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise LLMError(
            "claude CLI not found. Install Claude Code: "
            "https://docs.anthropic.com/en/docs/claude-code"
        ) from None
    except subprocess.TimeoutExpired:
        raise LLMError(f"claude -p timed out after {timeout}s") from None

    if result.returncode != 0:
        raise LLMError(
            f"claude -p failed (exit {result.returncode}): {result.stderr.strip()[:500]}"
        )
    return result.stdout


def run_turn(
    prompt: str,
    *,
    cwd: Path,
    model: str,
    session_id: str | None = None,
    timeout: int = 600,
) -> TurnResult:
    """Run one subject turn; resume the session when ``session_id`` is given."""
    cmd = _base_cmd(model) + [
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        "bypassPermissions",
    ]
    if session_id:
        cmd += ["--resume", session_id]

    stdout = _run(cmd, prompt, cwd, timeout)

    turn = TurnResult(text="")
    texts: list[str] = []
    got_result = False
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = event.get("type")
        if etype == "assistant":
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    turn.tool_calls.append(
                        ToolCall(
                            name=str(block.get("name", "?")),
                            input_summary=json.dumps(block.get("input", {}))[:300],
                        )
                    )
                elif block.get("type") == "text":
                    texts.append(block.get("text", ""))
        elif etype == "result":
            got_result = True
            turn.session_id = event.get("session_id")
            turn.cost_usd = float(event.get("total_cost_usd") or 0.0)
            turn.num_turns = int(event.get("num_turns") or 0)
            usage = event.get("usage") or {}
            # Context size = the LAST API call's input picture. Summing the
            # aggregate usage double-counts every agentic iteration in the turn.
            iterations = usage.get("iterations")
            last = iterations[-1] if isinstance(iterations, list) and iterations else usage
            turn.context_tokens = (
                int(last.get("input_tokens") or 0)
                + int(last.get("cache_read_input_tokens") or 0)
                + int(last.get("cache_creation_input_tokens") or 0)
            )
            if event.get("is_error"):
                raise LLMError(f"claude turn errored: {str(event.get('result'))[:500]}")
            final = event.get("result")
            if isinstance(final, str) and final.strip():
                turn.text = final.strip()

    if not got_result:
        raise LLMError("no result event in claude stream-json output")
    if not turn.text:
        turn.text = "\n".join(t for t in texts if t).strip()
    return turn


def call_oneshot(
    prompt: str,
    *,
    cwd: Path,
    model: str,
    timeout: int = 300,
) -> tuple[str, float]:
    """One cold ``claude -p`` call; returns (response_text, cost_usd)."""
    cmd = _base_cmd(model) + ["--output-format", "json"]
    stdout = _run(cmd, prompt, cwd, timeout)
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        raise LLMError(f"unparseable claude -p json output: {stdout[:300]}") from None
    if data.get("is_error"):
        raise LLMError(f"claude call errored: {str(data.get('result'))[:500]}")
    return str(data.get("result", "")).strip(), float(data.get("total_cost_usd") or 0.0)


def extract_json_object(text: str) -> dict:
    """Pull the first JSON object out of a model response (fences tolerated)."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    start = cleaned.find("{")
    if start == -1:
        raise LLMError(f"no JSON object in response: {text[:200]}")
    depth = 0
    for i in range(start, len(cleaned)):
        if cleaned[i] == "{":
            depth += 1
        elif cleaned[i] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(cleaned[start : i + 1])
    raise LLMError(f"unbalanced JSON object in response: {text[:200]}")
