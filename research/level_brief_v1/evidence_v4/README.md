# Evidence V4 for the 16-rule player

V4 gives the player a way to check a remembered explanation against the actions and frames that produced it. It is an opt-in extension of [V3](../evidence_v3/README.md). The original player, earlier runs and action allowances stay intact.

[Build](prepare.py) · [Case memory](rule_cases.py) · [Integration](variant.patch) · [Invented-board tests](check.py)

## What the player receives

The policy updates a bounded memory after the controller acknowledges a transition. It reads observations and inputs already available to the player. When relevant, the next request adds up to two entries under `evidence.rule_cases`.

* **A change at a distance**. A moving animation begins away from a distinctive region, finishes next to it, and the region changes. The entry includes the input sequence, first and last transient bounds, number of intervening cells and whether the starting pixels returned to their original values. It can be recalled when the original region appears uniquely on a later board. Subsequent matching edits are linked even if the animation was too short to measure a path.
* **Different destinations**. An isolated patch disappears and reappears intact elsewhere in one transition. When the same sequence ending has led to separate destinations with different starting sizes, the entry compares the examples with the current appearance. It includes earlier size changes and recent trials where the same pixels remained at the end. A level change clears this comparison. A reset on the same level retains it.

The policy derives `check_cases` on every request from the citations of the currently stored rule. Overwriting a slot with an unrelated claim drops the link. The observations can still appear when no slots are free. The existing `thing_check` asks which setup matches and what changed if the player predicts a different result. Reply validation, move selection, rule capacity and experiment budgets are unchanged.

The evidence is deliberately descriptive. Matching colors and shapes can indicate different entities. A sequence ending can be shared by different gestures. Repeated examples can disagree. The player must consider the starting positions, local context and other possible conditions.

## Build and check

From the repository root with commit 04fad64 and local assets available, run the following commands.

    PY="$PWD/.venv/bin/python"
    V=research/level_brief_v1/evidence_v4
    "$PY" -B "$V/check.py" -v
    TREE=$("$PY" -B "$V/prepare.py")
    (cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs play --help)

[prepare.py](prepare.py) builds the preserved V3 tree, applies the V4 patch, installs the case memory, and writes source hashes to `build.json` in the new tree under `.cache/alternatives`. The commands above make no model calls. Restoring historical prefixes requires `prepare.py --with-history`. The play command retains the explicit `--send` gate for a live run. Its `--control` option selects the original base policy. Use a separate V3 tree for a direct comparison against V3.
