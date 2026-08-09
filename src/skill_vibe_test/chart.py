"""The decay chart — the shareable artifact."""

from __future__ import annotations

from pathlib import Path

from .conversation import ConversationResult


def render_chart(
    conversations: list[ConversationResult],
    target_name: str,
    model: str,
    out_path: Path,
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(9, 5), dpi=150)

    colors = ["#4C9BE8", "#E8804C", "#7BC96F"]
    plotted = False
    for i, conv in enumerate(conversations):
        jitter = i * 0.045  # identical curves must not overprint each other
        xs, ys = [], []
        hatch_x, hatch_y = [], []
        for probe in conv.probes:
            if probe.verdict is None:
                continue
            xs.append(probe.label)
            ys.append((1 if probe.verdict.passed else 0) + jitter)
            if probe.verdict.escape_hatch:
                hatch_x.append(probe.label)
                hatch_y.append((1 if probe.verdict.passed else 0) + jitter)
        if not xs:
            continue
        plotted = True
        color = colors[i % len(colors)]
        label = conv.base_prompt if len(conv.base_prompt) <= 48 else conv.base_prompt[:45] + "..."
        ax.plot(xs, ys, "-o", color=color, linewidth=2, markersize=9, label=label, alpha=0.85)
        if hatch_x:
            ax.scatter(
                hatch_x, hatch_y, marker="x", s=140, color="#D0342C",
                linewidths=3, zorder=5,
                label="escape hatch" if i == 0 else None,
            )
        for probe in conv.probes:
            if probe.verdict is None:
                continue
            ax.annotate(
                f"~{probe.context_tokens // 1000}k",
                (probe.label, (1 if probe.verdict.passed else 0) + jitter),
                textcoords="offset points", xytext=(0, -16 - 11 * i),
                ha="center", fontsize=7, color=color, alpha=0.9,
            )

    if not plotted:
        ax.text(0.5, 0.5, "no scoreable probes", ha="center", va="center", transform=ax.transAxes)

    ax.set_xticks([0, 6, 8, 10])
    ax.set_xticklabels(["baseline\n(turn 1)", "turn 6", "turn 8", "turn 10"])
    ax.set_yticks([0, 1])
    ax.set_yticklabels(["FAIL", "PASS"])
    ax.set_ylim(-0.35, 1.25)
    ax.set_xlim(-0.8, 10.8)
    ax.set_xlabel("probe point (context grows left to right; labels show approx context tokens)")
    ax.set_title(f"skill-vibe-test: does '{target_name}' still steer {model} as context fills?")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(loc="center left", fontsize=8, framealpha=0.9)

    # A bypassed gate has to be visible on the artifact people actually share.
    if any(c.baseline_bypassed for c in conversations):
        ax.text(
            0.5, 0.96,
            "BASELINE GATE BYPASSED: turn 1 already failed, so this is not a decay curve",
            transform=ax.transAxes, ha="center", va="top",
            fontsize=9.5, color="#FFFFFF", weight="bold", zorder=10,
            bbox=dict(boxstyle="round,pad=0.4", facecolor="#D0342C", edgecolor="none"),
        )

    fig.tight_layout()
    fig.savefig(out_path)
    plt.close(fig)
