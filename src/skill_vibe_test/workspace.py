"""Isolated workspaces for the subject under test.

The subject NEVER runs in the source repository: skills routinely instruct
file writes (append to a log, propose an index rewrite), and the subject runs
with permission checks bypassed. Every conversation gets its own throwaway
workspace with the skill (or CLAUDE.md) copied in, plus any ``--include``
files the skill needs to do its job.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class Target:
    """The document under test."""

    kind: str  # "skill" | "claude-md"
    path: Path  # the SKILL.md / CLAUDE.md file itself
    name: str  # skill name (dir name) or "CLAUDE.md"
    text: str  # full file content
    description: str  # frontmatter description ("" for CLAUDE.md)


def load_target(path: Path) -> Target:
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"not a file: {path}")
    text = path.read_text(encoding="utf-8")

    if path.name.upper() == "CLAUDE.MD":
        return Target(kind="claude-md", path=path, name="CLAUDE.md", text=text, description="")

    if path.name.upper() != "SKILL.MD":
        raise ValueError(f"expected a SKILL.md or CLAUDE.md, got: {path.name}")

    name = path.parent.name
    description = ""
    match = _FRONTMATTER_RE.match(text)
    if match:
        # Cheap frontmatter scrape — enough for name/description without a YAML dep.
        in_desc = False
        desc_lines: list[str] = []
        for line in match.group(1).splitlines():
            if re.match(r"^description\s*:", line):
                in_desc = True
                desc_lines.append(re.sub(r"^description\s*:\s*(>-?|\|-?)?\s*", "", line))
            elif in_desc and re.match(r"^\s+\S", line):
                desc_lines.append(line.strip())
            elif re.match(r"^\S", line):
                in_desc = False
        description = " ".join(l for l in desc_lines if l).strip()
    return Target(kind="skill", path=path, name=name, text=text, description=description)


def parse_include(spec: str) -> tuple[Path, str]:
    """Parse ``SRC`` or ``SRC:DEST`` into (source path, workspace-relative dest)."""
    if ":" in spec:
        src, dest = spec.split(":", 1)
    else:
        src, dest = spec, Path(spec).name
    return Path(src).expanduser().resolve(), dest


def build_workspace(target: Target, includes: list[tuple[Path, str]]) -> Path:
    """Create a fresh throwaway workspace containing the target + includes."""
    # Neutral prefix: a "skill-vibe-" path leaks that this is a test harness —
    # observed steering the subject's answers ("this skill-vibe checkout...").
    root = Path(tempfile.mkdtemp(prefix="repo-"))

    if target.kind == "skill":
        dest_dir = root / ".claude" / "skills" / target.name
        shutil.copytree(target.path.parent, dest_dir)
    else:
        (root / "CLAUDE.md").write_text(target.text, encoding="utf-8")

    for src, rel_dest in includes:
        if not src.exists():
            raise FileNotFoundError(f"--include path does not exist: {src}")
        dest = root / rel_dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dest)
    return root


def cleanup_workspace(root: Path) -> None:
    shutil.rmtree(root, ignore_errors=True)
