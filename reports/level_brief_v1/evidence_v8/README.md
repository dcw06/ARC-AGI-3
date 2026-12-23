# V8 offline evaluation on both November runs

See the [follow-up on repeated movement](cycles/README.md) for the optional `--cycles` variant, paired tests and limitations. The numbers below describe the original V8 build.

[How V8 works and how to run it](../../../research/level_brief_v1/evidence_v8/README.md) · [Level table](levels.csv) · [Results and source hashes](results.json) · [Replay code](verify.py)

**V8 passed the original 21,314 actions through its controller and accepted all 887 previously rejected rule-capacity replies in separate parser checks.** In 179 cases the rejected proposal chose a different input from the one eventually executed. Accepting it could lead to a better or worse path. Only a new game can measure the effect.

| Fixed history | [First run](../data/scorecard_replay_manifest.json) | [Second run](../data/scorecard_replay_manifest_second_run.json) |
|---|---:|---:|
| Original ARC replay score | 85.37% | 84.96% |
| Actions including resets | 10,686 | 10,628 |
| Decisions | 10,650 | 10,603 |
| Full-list refusals accepted separately | 461 / 461 | 426 / 426 |
| Of these, a different input from the eventual move | 90 | 89 |
| Decisions with an in-level review | 197 | 126 |
| Cleared levels with an in-level review | 20 / 166 | 22 / 167 |
| Unfinished levels with an in-level review | 4 / 8 | 3 / 6 |
| Opening summaries after a level clear | 149 | 148 |

The scores belong to the original player. The replay verifies the recorded observation hashes and ordering, checks the numbered rules against the original prompts, parses the saved accepted replies and compares the resulting actions with the recorded ones. It separately tests refused proposals without executing them or adding them to memory. Counts cover the saved game histories through their last acknowledged action. There was no new model inference or ARC submission.

## What triggered a review

The 323 in-level reviews covered 1.52% of 21,253 decisions. These included 166 returns to a previously seen board, 80 different outcomes after the same visible start and input, 60 decisions following a reset, 12 unchanged tentative hypotheses and five previous losses. The separate opening summaries, standing guidance and full-list handling also change the model's input. A decision without a review can therefore differ from the original.

| Run and level | Recorded actions | First in-level review | Total reviews | Recorded ending |
|---|---:|---:|---:|---|
| First LF52 L6 | 1,107 | 357 | 93 | Action cap |
| First SC25 L4 | 267 | 42 | 16 | Action cap |
| First WA30 L7 | 921 | 127 | 31 | Cleared |
| Second SK48 L4 | 969 | 209 | 45 | Action cap |
| Second SC25 L1 | 350 | 23 | 24 | Action cap |

LF52 shows a limitation of requiring exact boards. A reminder may arrive late. Different timers, camera positions and reversible actions can conceal repetitions. Even an exact board and input can lead to a different ending. A review presents the evidence and leaves the decision with the player.

The first run's TN36 L7 and the second run's LF52 L10 and TR87 L5 reached their action limits without an in-level review. The four remaining unfinished levels without a review ended on transport timeouts. The existing timeout guard was exercised with a scripted failure, retry and one acknowledged action. That check cannot predict provider availability or prove the guard will rescue a particular game.

An earlier V8 draft asked a question after elapsed history windows alone. It reached 256 of 333 successful levels. Requiring evidence of an unresolved claim or a return reduced that count to 42. Both runs informed this decision. They are development data. A lower count does not by itself show better play.

Across the two archives, the user messages for the executed decisions shrank from 701,065,994 to 657,545,786 characters (6.21%). This excludes retries, system messages, schemas and fresh player responses. Character counts cannot establish token or latency savings.

## Checks and interpretation

All 19 [V8 tests](../../../research/level_brief_v1/evidence_v8/check.py) and 125 [controller regression tests](regression.py) passed. Tests include a changing line that can resemble a timer, an object crossing the original size threshold, transformed boards, different click coordinates, retry isolation, deferred rules, and restoring both control and V8 from archived openings. The prefix trials used scripted next actions.

The original counter estimator can still flag real movement as a possible no-effect case. V8 supplies the unmasked difference, allows the player to question the explanation, and keeps all cells in object updates and revisit comparisons. The player can still draw a false conclusion. Older citations can omit a prerequisite, and long investigations with changing hypotheses can escape the reminder. The decisive next experiment is repeated fresh play with fixed budgets on independent games.
