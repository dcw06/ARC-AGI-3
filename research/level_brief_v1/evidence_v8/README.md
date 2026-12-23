# V8 · Learning from repeated decisions

[Two-run evaluation](../../../reports/level_brief_v1/evidence_v8/README.md) · [Player](v8.py) · [Decision memory](recall.py) · [Controller changes](variant.patch) · [Tests](check.py)

V8 starts from the original four-layer player. Each game starts with empty memory. The controller keeps the 12 numbered rules, lessons, object ledger, level brief, eight recent actions and the original reply schema. V8 adds evidence to a normal decision. The model chooses every move and can deliberately repeat an input. The controller still performs resets after losses.

## Optional delegation builds

The [delegation guide](DELEGATION.md) describes two new variants. `--delegation shadow` measures forecasts while Claude still chooses each input. `--delegation execute` permits verified follow-ups. Both default to three moves including the first. Either can be combined with `--cycles`. Omitting `--delegation` preserves the original behavior.

## Optional check for repeated movement

Use `prepare.py --cycles` for the [revised policy](cycles.py) and [integration patch](cycles.patch). The original build stays available for [paired comparisons](../../../reports/level_brief_v1/evidence_v8/cycles/README.md). Both V8 builds use the same timeout guard and budgets.

An exact return can disappear when a timer changes. On a previously unseen board, the revision looks for two consecutive copies of an input sequence. For each candidate length from two moves through one history window, it compares corresponding frames including the end of each lap. The positions that repeat must redistribute the same colours across cells. A single flashing indicator cannot qualify. Every other cell may stay fixed or visit new values, but cannot revert. The test rejects a click on a cell with a net change.

The resulting question includes both starting transitions, the shared inputs, a count of cells in motion and the net change on each lap. The player decides whether those changes represent progress or cost. Exact boards, clicks, raw observations and loss checks retain their original meaning. No cell is masked. A partial match cannot create a rule, a loss or a prohibition on repeating the move.

Only acknowledged actions advance the detector. It keeps two history windows of starting frames and clears them at a reset, loss or level change. Original reviews always have priority. New questions wait one window after any review. They have their own timer so they cannot delay an existing V8 reminder. A higher-priority reminder can therefore follow a new question on the very next turn.

From the repository root, run the following offline checks and build the revision.

```sh
PY="$PWD/.venv/bin/python"
V=research/level_brief_v1/evidence_v8
R=reports/level_brief_v1/evidence_v8
"$PY" -B "$V/check_cycles.py" -v
"$PY" -B "$V/check.py" --cycles -v
"$PY" -B "$R/regression.py" --portable --cycles
TREE=$("$PY" -B "$V/prepare.py" --cycles)
(cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs check)
```

For a comparison with V8, build the second tree without `--cycles` and run the same command in each tree. Use the default player in each. The runner's `--control` selects the older four-layer player. The [evaluation](../../../reports/level_brief_v1/evidence_v8/cycles/README.md) explains how to reproduce the audits.

## What the player sees

| Situation | V8 response |
|---|---|
| A valid reply adds more rules than fit | Validate the entire reply. Commit explicit replacements and additions in order up to capacity. Keep overflow in a separate queue for one history window and show the newest remaining draft as unverified. A matching saved rule retires the draft. |
| Same visible board, same input, different outcome | Show both transitions, including the preceding inputs, reported aims, raw change counts and bounds. A click includes both coordinates. |
| The player revisits a board | Recall up to two prior choices when the board has multiple visits, the last visit has left recent history or a reset separates the visits. On a previous loss, show a surviving example with the same input if available. |
| A tentative explanation persists | When its unchanged ID, statement and citations first outlive the history window, ask for a distinguishing test if no recent rule, object note, brief or newer supported example refreshed the evidence. |
| A reset or new level | Carry one short summary into the opening decision, including the last move and the latest earlier move from the attempt cited by a locally supported hypothesis, when available. A reset retains the level's visits and click locations. A level change clears both. |
| A visual change could be a counter | Show the raw pixel difference for the original no-effect case. The counter estimate still nominates cases for explanation. All pixels count in visit comparisons and object updates. |
| A model reply times out | Use the existing time guard. The next allowed retry discloses the timeout and lowers effort for that turn. The controller never substitutes an action or raises the retry limit. |

One review appears at most per decision. Opening summaries take priority, followed by different outcomes and prior losses. Ordinary return and hypothesis reminders wait at least one history window after a review. Requests, rejected proposals and transport errors cannot consume a review. An acknowledged move advances memory.

On a click-enabled board, an in-level review separates direct clicks in listed boxes from animated changes. It also shows up to one history window of the largest connected single-colour regions outside listed boxes. Those can be background. Prior clicks are facts about locations, even when the object there has moved. The level brief treats a new feature as a hypothesis to check. It may be incidental.

The policy removes game IDs and observation hashes from model-facing board records. Audit logs retain them. Neither the policy nor the review triggers read a game name, score, solution, human baseline, review label or another game's history. The runner uses game IDs to select environments and budgets.

## Reproduce offline

Run in the project root. The builder uses the preserved commit `04fad64` and its original layered policy. It restores the November action limits from the cap file, including 1,850 for WA30. It bypasses the V3–V7 policy patches. The generated tree under `.cache/alternatives` contains the changes and a build manifest. Earlier builds and the workspace controller remain untouched.

```sh
PY="$PWD/.venv/bin/python"
V=research/level_brief_v1/evidence_v8
R=reports/level_brief_v1/evidence_v8
"$PY" -B "$V/check.py" -v
"$PY" -B "$R/regression.py" --portable
TREE=$("$PY" -B "$V/prepare.py")
(cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs check)
```

The integration tests use local game files and scripted responses. Restoring earlier games and running `"$PY" -B "$R/verify.py"` also require the private November logs. The latter regenerates the evaluation JSON and CSV. The runner's `check` command verifies the build hashes only.

## Fresh play and paired comparisons

Live play requires an authenticated Claude backend, consumes quota and requires explicit `--send`. This example uses the generated tree and starts a fresh game.

```sh
(cd "$TREE" && "$PY" -B -m research.level_brief_v1.alternative_runs play GAME --send)
```

Replace `GAME` with a code from the public inventory. Add `--control` for the original four-layer policy. The default V8 settings use Opus 5.5 at high effort with the existing timeout guard. Whole games use the November caps. Use a separate build from `prepare.py --with-history` for a saved opening. Include `--card 1` or `--card 2`, `--level N --from-opening --actions K` and optionally `--through-level M`. The explicit allowance for a level trial covers fresh actions including resets. The runner restores the earlier levels with their original prompts and parser and checks the saved actions and boards before a fresh response. Save the original build for each run.

An independent game evaluation requires an inventory beyond these public games. Freeze the build before selecting new games. Compare matched model, action, time and retry budgets, alternate the order, repeat both arms and include interrupted runs. Report timeout retries separately so their effect can be distinguished from the memory changes.
