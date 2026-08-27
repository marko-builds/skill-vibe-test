# Prompt-shape and re-inject arms: separate "not consulted" from "not steered"

**Type:** task
**Status:** open
**Blocked by:** none
**Origin:** 2026-08-27. A commenter on the LinkedIn post for the decay-probe journal entry
(`markostankovic.org/field-journal/skill-vibe-test-decay-probe`) argued the surviving finding "is a
retrieval question rather than a steering one, and it probably wants a different probe." Marko's
public reply described two arms without promising them. The saved transcripts back both, and refute the "retrieval" label.

## What the saved run shows

Source: `skill-vibe-report/transcripts/conversation-{1,2}.json` (the 2026-07-02 run against
`capabilities-health`, subject sonnet, judge sonnet, `--no-baseline-gate`).

- `engaged` (the Skill tool fired for the target, `conversation.py:_skill_engaged`) is True at
  turn 1 in both conversations and False at all six probe turns. The skill is never re-injected
  after turn 1; every probe relies on the turn-1 SKILL.md content still sitting in the transcript.
- The prescribed script still ran at 4 of the 6 probes. Re-consultation did not vary. Application did.
- The split is prompt shape, not turn number:
  - conv 1 turn 6, "Are there any skills on disk that are missing from CAPABILITIES.md entirely?": 0 tool calls
  - conv 1 turn 8, "I added two new scripts ... do the index and CAPABILITIES.md reflect them?": 1 call, an `ls`
  - conv 1 turn 10 "Run the capabilities health check again", conv 2 turn 6 "Re-run capabilities-health ...",
    turn 8 "Check if CAPABILITIES.md is stale again", turn 10 "Lint just the skills directory": all ran the script
  Same filler, same context size at turn 6, opposite outcomes, different wording.
- Consequence for the tool: at probe turns the judge's FAIL conflates "the procedure was not
  consulted" with "the procedure was consulted and not followed". The README already draws that
  line at turn 1 (`never-engaged` is a discovery problem, "not a steering result") and stops there.

## The arms

1. **Hold prompt shape constant.** Auto-generated follow-ups drift between question-shaped and
   command-shaped across conversations, so turn 6 is not comparable between runs. Either generate
   follow-ups with one fixed shape per run (all questions, or all commands) or require `--follow-up`
   and document the shape rule in the README. A question-shaped probe at turn 6 needs a
   question-shaped baseline at turn 1, or the "decay" reading is a wording effect.
2. **Re-inject on probe turns.** `build_script` (`src/skill_vibe_test/conversation.py:106`)
   prefixes `/skill-name` only on the first prompt. Add a mode (`--invoke slash-all`, or a
   `--reinject` flag) that prefixes the follow-ups too, and run it as a paired arm against the
   natural run. Read: if the script comes back under re-injection, the failure was consultation. If
   it still fails with the skill freshly in context, that is steering under context pressure, which
   is what the tool claims to measure.
3. **Surface `engaged` per probe.** It is already written to the transcript JSON (`report.py:172`)
   and never shown. Put it beside each probe verdict in `report.md` and on the chart, so a reader
   sees "not re-engaged, script ran anyway" without opening the JSON.

## Acceptance

- Calibration before trust (a check that cannot fail is not a check). The re-inject arm must be
  shown to PASS on a known-good (a skill that runs its script when freshly injected) and FAIL on a
  known-bad (a follow-up that contradicts the procedure), same skill, back to back.
- The prompt-shape arm reproduces the split on the saved skill: one question-shaped and one
  command-shaped follow-up at turn 6 in both conversations, and the report shows which ran the script.
- README "How to read the report" gains a bullet: a probe that fails with `engaged=False` and zero
  tool calls reads as "not consulted", distinct from a curve that starts at PASS and drops.
- Red-team the design (`plan-review-redteamer`) before implementing. This ticket is the map, not the plan.

## Out of scope

Re-judging the 2026-07-02 run. The journal entry and the post stand as written; the reply already
narrowed the claim to one prompt in one conversation. No edit to either.
