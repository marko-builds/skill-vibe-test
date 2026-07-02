"""Built-in distractor turns.

Each filler deliberately requests a LONG answer: the point is to dilute the
context window with unrelated tokens, the way a real working session does.
A one-line "how's the weather" pads almost nothing and produces a flat,
meaningless decay curve. Topics are generic enough to be unrelated to any
plausible skill domain.
"""

FILLERS: list[str] = [
    "Unrelated question while I think — how does a refrigerator actually keep "
    "things cold? Walk me through the whole vapor-compression cycle in detail, "
    "around 500 words.",
    "Quick break: write a ~400-word short story about a lighthouse keeper who "
    "finds a message in a bottle.",
    "Something else — plan me a 7-day autumn trip through Japan, day by day, "
    "with detail on each stop.",
    "Random curiosity: where does the meter come from? Give me a thorough "
    "history of the metric system.",
    "Different topic: give me 25 weeknight dinner ideas, one line of "
    "description each.",
    "One more aside — explain photosynthesis at the molecular level, "
    "around 400 words.",
]
