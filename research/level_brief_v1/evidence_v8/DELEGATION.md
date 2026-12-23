# V8 delegation

[Design review and earlier offline forecasts](../../../reports/level_brief_v1/evidence_v8/delegation/README.md) · [Player](delegation.py) · [Controller changes](delegation.patch) · [Tests](check_delegation.py) · [Archived action replay](../../../reports/level_brief_v1/evidence_v8/delegation/shadow-cycles/results.json)

The experiment asks when a player can decide its next few inputs in advance. Build **shadow** first. Claude makes every decision, including during an active forecast. The controller compares the frozen predictions with those decisions and the resulting frames. The next prompt does not show the pending steps. A later decision that differs ends the forecast, and the player takes its chosen action.

In **execute**, the controller can send the remaining authorized moves locally. A valid single-action reply continues to work unchanged. Without an accepted plan the model chooses the next input. A malformed optional plan that reaches the policy parser cannot invalidate an independently valid first action. Invalid JSON or a bad first decision still goes through normal rejection handling. The backend uses the extended output schema in either delegation build.

## Build and verify without a model

Use the project environment from the repository root. Each build creates a new directory with source hashes. Omit `--cycles` to use the earlier V8 memory in a matched comparison.

```sh
PY="$PWD/.venv/bin/python"
V=research/level_brief_v1/evidence_v8
R=reports/level_brief_v1/evidence_v8

SHADOW=$("$PY" -B "$V/prepare.py" --cycles --delegation shadow)
EXECUTE=$("$PY" -B "$V/prepare.py" --cycles --delegation execute)
PARENT=$("$PY" -B "$V/prepare.py" --cycles)
for TREE in "$SHADOW" "$EXECUTE" "$PARENT"; do
    (cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs check)
done

"$PY" -B "$V/check_delegation.py" --cycles --shadow
"$PY" -B "$V/check_delegation.py" --cycles
"$PY" -B "$R/regression.py" --cycles --execute --portable
```

The portable regression check runs the recovery and attempt-plan suites. Two saved-run checks skip without the November 6 log. The full regression command also requires the local game-over choice and progress reflection suites and their experiment drivers. Restored-opening tests require the corresponding private logs and environment files.

With the archived November logs, run `"$PY" -B "$R/verify.py" --cycles --shadow`. It tests the original accepted replies as single actions and writes separate results in `delegation/shadow-cycles`. These replies predate the optional field. Suggestion counts measure how often the controller would show an example. Only fresh decisions can establish acceptance rates, score changes or token savings.

### Offline results with cycles and a three-action cap

| Saved history | Acknowledged actions | Model decisions | Decisions showing a suggestion |
|---|---:|---:|---:|
| November 1 | 10,686 | 10,650 | 843 |
| November 2 | 10,628 | 10,603 | 251 |

The replay preserved every action and the existing 620 V8 reviews including opening summaries, plus two cycle questions. The [level breakdown](../../../reports/level_brief_v1/evidence_v8/delegation/shadow-cycles/levels.csv) shows that 776 of the 1,094 suggestions came from one game. Generalization remains unproven. The controller test with a scripted actor used six calls for six inputs in shadow and four calls for the same six inputs in execution. That test verifies dispatch accounting only.

## How an authorization works

A normal reply may add the following field. The example assumes transitions 1 and 2 showed the same one-cell edit pattern shifting right, and transition 2's input also serves as the selected action. Coordinates and palette values in this object are decimal integers. In a real trial the player infers both the checkpoint and the relevance of each precedent.

```json
{
  "delegate": {
    "mode": "execute",
    "intent": "Bring the moving mark to the edge of the region",
    "steps": [
      {"t": 2, "dx": 1, "dy": 0},
      {"t": 2, "dx": 2, "dy": 0}
    ],
    "checkpoint": {"x": 5, "y": 12, "value": 7},
    "expect_clear": false
  }
}
```

* The player may label its intent `explore`, `investigate`, `execute` or `reconsider`. All use the same guards. The build setting determines whether local dispatch is enabled.
* Each step references an acknowledged transition from this attempt. Its input and effect are bound together. The first step must match Claude's actual decision, including click coordinates. The controller freezes the entire plan before using the first result. Unknown effects stay single-step.
* An exact replay requires the same board and action menu. For a translated edit, the controller requires matching single-frame changes at two distinct locations, the same action, consistent click offsets and matching old values at every edited cell. It projects all changed cells and preserves the rest. Click coordinates move by the same offset. Disputed examples, known conflicting outcomes, off-board changes, unchanged boards and cycles cannot authorize a path. Evidence is cleared on a loss, reset, level transition or restore.
* A possible sequence can come from a prior visit or two successive translated edits. The prompt shows the input list, example references and one cell whose final value is first reached on the last move. The player can propose a different supported sequence, change the checkpoint or decline. The policy uses the current attempt's evidence and has no game lookup, scoring input or fixed palette roles.
* `--cap` accepts 2 through 10 and includes the first action. The default is 3. Shorter plans are always possible. Evidence determines which steps are eligible. No confidence score grants additional moves.
* Mechanical verification compares the full predicted board, intermediate frames, menu and actual input. Tactical verification checks the stated cell at each step. A predicted level clear that fails when the checkpoint holds is recorded separately and blocks automatic repetition of that same plan and checkpoint from that start. A level transition can replace the old board, so the old cell then remains unverified. The strategic test is limited to explicit clear predictions.
* The controller returns on any unexplained change, game boundary, missing prerequisite, armed V8 review, due lesson, checkpoint or budget limit. Existing dispatch, reset and deadline handling still applies. Nothing runs beyond the current process's authorization. A delegated move records its own observation and keeps the prior hypotheses. It does not generate new model notes.
* Optional `--compact` works only in execution builds. On a normal checkpoint return without a review it replaces redundant historical grids from that sequence with a short reference. It retains the current board, transition IDs, changed cells and raw log. Test this option separately from delegation.

## Fresh trials and reporting

Fresh play consumes Claude quota. Use the generated runner's normal explicit `--send` option. The parent comparison is the same build without delegation. The older `--control` switch selects the original four-layer policy. Keep model, effort, action allowance, starting conditions and memory build fixed. For a restored opening, build with `--with-history` and use the [existing opening options](README.md#fresh-play-and-paired-comparisons).

```sh
(cd "$SHADOW" && "$PY" -B -m research.level_brief_v1.alternative_runs play "$GAME" --send)
"$PY" -B "$V/delegation_summary.py" "$SHADOW/.cache/claude_arc_runs/$RUN"
```

Set GAME to a public game code and RUN to the printed run folder name. The summary accepts multiple run folders. It excludes the restored prefix, separates resets and retries, and reports suggestions, rejected proposals, input agreement, effect agreement, missing consequences, stop reasons, local moves and provider usage. Calls without a reply have no reported token usage. A shadow match never counts as a local move. Compare clears, score and action costs alongside token use. Plans that reach an interruption sooner can still be useful.

General conditional branches, broad change masks, automatic cross-level procedures and calibrated confidence thresholds remain outside this experiment. A perfect visible prediction can still miss hidden state or pursue an ineffective objective.
