# V8 research note · When should Claude take the next turn?

**Implementation update.** The [opt-in player and usage guide](../../../../research/level_brief_v1/evidence_v8/DELEGATION.md) include shadow verification and bounded local execution. The [shadow build replay](shadow-cycles/results.json) reproduced both November histories with the original single-action replies. The earlier forecast analysis below uses different rules and a longer cap.

**Let Claude decide in advance which next actions it authorizes. Give the controller a veto after every observation.** A reliable prediction says what an input will do. It leaves open whether that input is still useful.

I challenged the ten proposed changes against four archived 25-game runs and the existing V8 design. The largest risk is making a stalled strategy cheaper to repeat. Of 1,485 follow-up actions predicted correctly by two simple rules, 869 occurred on levels the player never cleared in that run. Some runs ended at a budget or provider interruption. Individual moves on those levels may still have been valuable.

[Per-game results](by_game.csv) · [Full counts](results.json) · [Audit](audit.py) · [Synthetic tests](test_audit.py) · [Current V8](../README.md)

## Ten proposals under test

| # | Proposal | What could break it? | Decision |
|---|---|---|---|
| 1 | Adapt plan length to evidence | An action can work repeatedly along a corridor and fail at the first obstacle. Even after two or more identical observed outcomes from the same visible state and input, 3 of 873 subsequent observations differed. | **Keep evidence, drop the confidence ladder.** Track successes, conflicts, recency and applicability separately. Count distinct contexts as well as repetitions. A changed prerequisite or unresolved contradiction ends authorization. Test short caps before raising them. |
| 2 | Conditional plans | A switch can change colour and open a gate in the same step. Two true guards could authorize incompatible actions. A missing observation could also trigger an unsafe default branch. | **Keep bounded sequences with early stops. Defer branching.** Later require observable, disjoint branches, one total budget, and a stop for zero, multiple or unknown matches. Expand repeats under the same cap. Never evaluate model code. |
| 3 | Mechanical, tactical and strategic verification | A necessary detour can increase distance. Reaching a target without winning can indicate a missing release or another prerequisite. | **Keep all three questions.** Verify the predicted transition. Check a declared milestone when due. Record a missing strategic consequence only when it was predicted for this checkpoint. A failed consequence weakens the specific sufficiency claim. Leave untested claims open. |
| 4 | Graded interruption | A familiar timer tick can consume the last safe turn. A legal, available input can leave the board unchanged. In 132 cases an intermediate frame changed before the board returned to its starting appearance. | **Keep reasons and explicit precedence.** Terminal states and level boundaries cancel first. Missing evidence, unexpected motion, conflicting observations or lost prerequisites yield control. An allowed side effect needs a specific location, transition and expiry. No blanket masks. |
| 5 | Proactively offer delegation | After at least five consecutive identical inputs the next input still differed 29.3% of the time. Requiring a justification for each single move adds cost on every call. | **Make the option standard and the field optional.** A single action stays valid unchanged. Suggest a concrete continuation on the next scheduled call when warranted. Require explicit approval of every delegated input or bounded repeat. |
| 6 | Reusable skills | Even an exact visible match can conceal another state. Similar-looking pieces may respond differently. A previously completed route can be the wrong route now. | **Keep cited procedures as suggestions. Defer automatic reuse.** Store setup, effect, failure and scope within the current game. Require fresh evidence on a new level, recheck prerequisites and obtain new authorization. An unresolved conflict retires the suggestion from execution. |
| 7 | Return less context | The model receives a fresh request. Two boards can have the same local delta and a different obstacle just outside the changed region. A final-frame summary can erase an important animation. | **Keep a current board and compact successful history first.** Retain raw transitions locally. Show discrepancies, intermediate motion and disputed evidence on interruptions. Test omitting the current board separately. Never disclose the private evaluation cap as an observed game resource. |
| 8 | Estimate and target savings | Plan output, retries, memory replacement and recovery can outweigh saved calls. A longer route can improve actions per call while hurting score. | **Keep the arithmetic as sensitivity analysis.** Measure reported input plus output, including planning and retries. Track timeouts separately. Treat 2.5–3 actions per call and 30–70% savings as aspirations. |
| 9 | Four reasoning modes and controller loop | A planned experiment can produce a correct movement, a failed objective prediction and a level change on the same step. A single mode cannot resolve those conflicts. | **Keep the modes as intent labels** for exploration, investigation, execution and reconsideration. Use one controller with the precedence below. Log the observation before cancelling a plan. |
| 10 | Staged experiments | Adding one feature per version still confounds the feature with the other changes if every comparison uses the original baseline. A 94% player can also look acceptable after substantial regression against an 83% floor. | **Keep stages and add paired controls.** Compare each addition with its immediate parent, and retain an unchanged anchor. Judge each player against its own matched control. Reserve independent games for generalization. |

## What the archived histories can establish

The [December planner trial](../../../predict_replan_v1/summary-20261204T024026Z.json) recorded 23 route actions across 1,020 actions on six positions, one stopped early. Five routes began on calls already made. The remaining 18 were follow-ups. This is evidence of low use. It cannot distinguish poor prompting from a lack of applicable routes.

I tested two alternative ways to offer a continuation. At each available plan start the original player has already chosen one action. Neither forecaster sees the result of that choice or any later choice.

* **Replay** takes the most recent earlier occurrence of the same board, available actions and chosen input within the level. It copies the already observed sequence up to a conflict, repeated state, boundary or cap. Earlier attempts may supply evidence. A route cannot cross a reset.
* **Translation** uses two prior identical non-click inputs whose single-frame edits match under translation. Given the same selected input, it projects the edit forward while the old cells match and stay in bounds. It predicts every other cell stays fixed. This deliberately strict rule misses many movements with animations or counters.

The combined test prefers replay, then translation. Each proposal freezes its action and observation sequence at the start. A mismatch in the board, intermediate frames, action menu or game status stops the sequence. A disagreement with the logged next input ends the comparison before that input and lets the original player start a new proposal. **Only the auditor knows when the player would have disagreed.** A deployed controller needs explicit authorization in advance. No future action can extend a frozen plan, and each matched decision counts once per test.

| Archived player | Decisions | Matching follow-ups at cap 10 | Also matched observed effect | Different next input | Tokens in matching replies |
|---|---:|---:|---:|---:|---:|
| November 85.37% | 10,650 | 799 | 777 | 79 | 7.92% |
| November 84.96% | 10,603 | 179 | 149 | 26 | 1.65% |
| December 16 rules 94.01% | 10,921 | 195 | 167 | 42 | 1.77% |
| December V5 94.26% | 9,815 | 312 | 286 | 54 | 3.35% |
| **All four histories** | **41,989** | **1,485** | **1,379** | **201** | **3.60%** |

Of 581 offered sequences, 132 stopped at the first effect, 106 at a later effect, 201 at a different recorded choice and 142 finished as forecast. An effect mismatch can be useful, including a level clear. The logs cannot tell us which alternative choice would have been better. We can establish neither a lower nor an upper bound on a fresh model's savings.

**Concentration matters.** Two games supplied 1,029 of 1,485 matching actions. Excluding those two after inspection leaves 456 matches in 30,347 decisions (1.50%). Twelve games supplied none. These are the same public games across runs. This sensitivity check is descriptive, with no claim to a held-out evaluation.

**Evidence matters too.** On 1,604 repeated inputs from the same visible board and action menu within a level, 91 had a different final board, menu or status from the latest earlier occurrence. An additional two had different intermediate frames only. Among cases with at least three previously consistent outcomes, zero of 645 differed, but 546 cases came from the first run. That supports testing evidence-based continuation. It does not establish a universal three-success cutoff.

### How far to delegate

| Total cap including the chosen input | Matching follow-ups | Fraction of decisions | Different next inputs | Fraction of archived tokens in matching replies |
|---|---:|---:|---:|---:|
| 2 | 883 | 2.10% | 129 | 2.12% |
| 3 | 1,150 | 2.74% | 154 | 2.78% |
| 5 | 1,359 | 3.24% | 191 | 3.29% |
| 7 | 1,441 | 3.43% | 198 | 3.49% |
| 10 | 1,485 | 3.54% | 201 | 3.60% |

Five actions produced 91.5% as many matches as ten. Each cap starts fresh proposals at different points, so these counts are not nested. I would compare caps 3 and 5 first, with 10 as an experimental ceiling. These settings come from development data.

**Cost of lost reasoning.** The matching replies contain 34.57M of 961.20M reported tokens. Forty-two contained a nonempty rule, object, brief or lesson update. In 1,473 the hypotheses field differed from the preceding response, including wording and citation edits. A changed field need not contain a discovery. A fresh agent cannot inherit text it never wrote. The token numerator counts only the last returned reply for each match. The denominator includes all returned replies, including retries, through each archived game's last scored action. Thinking is already included in output.

If every match removed exactly one reply and the paths were unchanged, an average of roughly 834 extra tokens per remaining reply would erase that entire difference. At 228.35M tokens, 50% fewer calls with unchanged average length would imply 114.17M tokens. At 20% longer replies it would imply 137.01M. Neither calculation estimates actual performance.

## The smallest experiment I would accept

1. **Leave one-action replies unchanged.** Claude may add a bounded sequence with its intent, start conditions, expected observable effect per step, permitted side effects, checkpoint, and optional predicted consequence. Unknown interactions get one exploratory action. An invalid optional tail falls back to the independently valid selected action. An invalid first action follows normal rejection handling.
2. **Before each additional action**, require an unexpired authorization, an available action with the exact authorized arguments, all prerequisites still observable and true, and enough budget. A missing observation or an outstanding V8 review returns control. Stop early if the checkpoint is already reached. A suggestion has no authority.
3. **After each acknowledged action**, update the raw history and object observations once. Never manufacture Claude's hypotheses or consume a review it has not seen. Record any terminal or level change and cancel the old plan, including on a reset or restore. If dispatch is uncertain, reconcile observation before any retry. Then check effects including side effects and relevant intermediate frames.
4. **Check the purpose separately.** At the declared checkpoint, record what happened, what was expected and what remains unknown. Return on a failed checkpoint, contradiction, unaccounted change, exhausted authorization or completed subgoal. A plan that repeats with the same unmet checkpoint must identify what changed or what the repeat will test. Preserve deliberate waiting and backtracking.
5. **Give Claude the evidence for the next decision.** Keep the current board, plan outcome, checkpoint status and relevant memory. Expand local evidence on a discrepancy. At a level boundary rederive applicability. No game labels, benchmark solutions or human action counts enter the policy.

For example, an approach can succeed while an expected interaction fails. Report “reached the marked region, no activation observed on entry, release remains untested.” The movement rule remains usable. The claim that arrival alone activates the region needs review. If activation was never predicted, record the observation without marking an objective failure.

### Evaluation order

First collect proposed sequences in shadow mode while Claude still acts on each turn. Record offered, approved, matched and interrupted steps, including disagreements and missed memory updates. Then run fresh paired trials with and without verified sequences. Keep the prompt format, model, effort, budgets, seeds where available and starting conditions matched. Measure the overhead of offering delegation alone. Compare fixed lengths with evidence-based caps, then add observation compression, disjoint branches and procedural reuse separately. Basic cancellation and checkpoints belong in every executing arm.

Report paired differences in levels cleared, score, actions including resets, tokens, replies, timeouts and interruptions by cause. Show per-game variation and gains after excluding the largest contributors. Compare cost at matched progress as well as whole runs. A cheaper early failure cannot qualify as a win. Repeat trials before promoting a variant. The existing archives are development data for these choices.

### Reproduce

Run from the project root with the original log cache and [recorded prefix digests](../cycles/comparison.json). The audit validates all 100 scored log prefixes and action counts. The tests require only the project Python environment.

```sh
D=reports/level_brief_v1/evidence_v8/delegation
.venv/bin/python -B "$D/test_audit.py" -v
.venv/bin/python -B "$D/audit.py"
```

The CSV numbers the four runs in table order. In the JSON, `either_5_same` means matched follow-ups under the combined rule at cap five. `after_5` counts opportunities with at least five consecutive identical preceding inputs and `repeat_5` counts matching next choices. `consistent_3` counts opportunities after three or more identical outcomes with no preceding conflict for that state and input. Missing counters are zero. All results are offline. This study changes no live player or benchmark setting.
