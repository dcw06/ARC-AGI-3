# Evidence V5 for the 16-rule player

V5 is an opt-in extension of [V4](../evidence_v4/README.md). It helps the player check the conditions for a proposed move, retrieve earlier objections to a claim and compare earlier choices from similar views.

[16-rule baseline](../../../reports/level_brief_v1/local_16rules_20261217/README.md) · [Decision checks](decision_checks.py) · [Integration patch](variant.patch) · [Synthetic tests](check.py)

## What changes

* When rules and the existing `thing_check` field are available, the contract asks the player to name the rule it relies on, check the starting condition and predict the effect. A deliberate probe can state what it tests. This is guidance. The harness cannot judge the truth of arbitrary prose.
* When observations match, `evidence.decision_check.compare_rules` shows up to three numbered rules with their matched transition IDs. Signals include a return to a similar start on this level, two distinct clicks in the same order before an earlier click, and an observation cited by a tentative hypothesis or recalled interaction. A citation by itself refreshes once per history window for a continuing hypothesis. Locations need checking again on a new level.
* `reported_difference` recalls the actual earlier claim and the player's challenge. The harness captures the challenged version before the reply can retire it. Other rules with explicit citations in common can point to it through `related_report`. This does not change their status. Direct rule exceptions retain V3's version checks. Disputing the original observation itself does not create a new trial.
* `unsaved_observation` can retrieve one cited addition deferred for capacity, including on a level change or reset. The player sees the draft's original level and source. The harness skips proposals already shown as pending, drops drafts when their wording or full basis has been saved, and excludes replacements that failed validation. Separate queues retain one history window of indirect reports and of drafts. The 16 numbered slots are unchanged.
* `visits` compares earlier controls, preceding inputs, changes and outcomes from a similar view. The policy stores raw frames within the current level. It can compare across resets, which are identified separately. It clears that history at level changes. When the same input leads to a different result, it preserves both examples. When a repeat has just happened, `last_input_again` describes the observed result on the following decision.

The online bar detector looks for long lines near the perimeter that change in order. It can follow another sweep of a saturated line and rebuild its view index when the mask changes. The player still receives the full board and can see whether a match was exact or involved suspected meter cells. A playable line can look like a meter. Timing, recordings, undo history, a different camera view or unobserved state can also change the result. No repeat is vetoed.

State updates happen only after acknowledged transitions. Prompt assembly and retries consume no reminders. The new policy has no access to archived answers, level labels from the audit, offline meter masks, solution paths or scores. Its game history and queues start empty for each game.

## Build and test

Use a Git checkout that includes commit `04fad64b77874fb8b4be7400ce74eda937c7a2c0`. The builder uses `git archive` to reconstruct that baseline before applying the V3, V4 and V5 patches in order. A single-commit shallow clone or ZIP archive lacks the required history.

From the repository root, use the project's Python environment to run the synthetic tests and inspect the isolated V5 runner.

    PY="$PWD/.venv/bin/python"
    V=research/level_brief_v1/evidence_v5
    "$PY" -B "$V/check.py" -v
    TREE=$("$PY" -B "$V/prepare.py")
    (cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs play --help)

[prepare.py](prepare.py) applies the small integration patch to a fresh isolated V4 build, installs the checks beside the policy and writes source hashes to `build.json`. The printed path is under `.cache/alternatives`. The commands above make no model calls. The live runner retains its explicit `--send` gate. The default build excludes the local agent histories. Use `--with-history` for restored prefixes. Use a separate V4 tree when comparing V5 with V4, since the runner's control flag selects the original base player.

## Run a game

With local game assets and a configured Claude Code subscription, run the following command in the same shell. Replace `GAME_ID` with the desired game ID. The command uses the selected subscription and the published action allowance for that game.

    (cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs play GAME_ID --send)

The run starts at level 1. Check the first record in the run's `events.jsonl` for `arm` set to `evidence-v5` and `restored` set to zero. The original checkout continues to run the baseline. Its 94.01% score predates V5.
