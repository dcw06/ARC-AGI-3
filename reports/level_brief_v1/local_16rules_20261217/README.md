# Layered harness local results

The 16-rule harness scored **94.01%** across 25 public ARC-AGI-3 games on December 17–18, 2026. It completed 181 of 183 levels, solved 23 games and scored 100% on 15 games. It used 10,951 actions out of a combined allowance of 17,675.

These scores come from local play with Claude Opus 5.5 at high effort. Each game started at level 1. The table lists the action budget for each game. The counts include each action once, including resets and moves from saved histories. Only BP35 level 9 and LS20 level 7 remained unsolved.

The [results file](results.json) includes per-level action counts, human baselines, level scores, reset counts, the last continuation point for each resumed game and the source hashes recorded by the runner. Replaying the saved model replies with this checkout reproduced all 10,951 actions and the recorded outcomes. Some of these public games informed harness development, so the score measures performance on a development set.

| Game | Levels cleared | Actions used | Action cap | Local score |
|:---|---:|---:|---:|---:|
| AR25 | 8/8 | 263 | 750 | 100.00% |
| BP35 | 8/9 | 700 | 700 | 63.82% |
| CD82 | 6/6 | 147 | 200 | 96.78% |
| CN04 | 6/6 | 697 | 800 | 83.49% |
| DC22 | 6/6 | 553 | 1,250 | 100.00% |
| FT09 | 6/6 | 75 | 100 | 100.00% |
| G50T | 7/7 | 415 | 900 | 88.62% |
| KA59 | 7/7 | 556 | 750 | 91.80% |
| LF52 | 10/10 | 1,097 | 1,350 | 98.83% |
| LP85 | 8/8 | 112 | 400 | 100.00% |
| LS20 | 6/7 | 800 | 800 | 75.00% |
| M0R0 | 6/6 | 228 | 1,150 | 100.00% |
| R11L | 6/6 | 81 | 250 | 100.00% |
| RE86 | 8/8 | 609 | 1,300 | 100.00% |
| S5I5 | 8/8 | 276 | 650 | 100.00% |
| SB26 | 8/8 | 124 | 150 | 100.00% |
| SC25 | 6/6 | 263 | 350 | 78.00% |
| SK48 | 8/8 | 506 | 1,100 | 100.00% |
| SP80 | 6/6 | 210 | 550 | 100.00% |
| SU15 | 9/9 | 182 | 400 | 100.00% |
| TN36 | 7/7 | 349 | 350 | 88.19% |
| TR87 | 6/6 | 271 | 450 | 100.00% |
| TU93 | 9/9 | 211 | 500 | 100.00% |
| VC33 | 7/7 | 209 | 450 | 100.00% |
| WA30 | 9/9 | 2,017 | 2,025 | 85.68% |

## Scoring

For each cleared level the [scorer](../../../research/baseline_continue_v1/replay_scorecard.py) divides the human baseline by the actions used, squares the ratio and multiplies by 100. It caps each level at 115. Uncleared levels score zero. Each game score is a weighted mean, with level 1 given weight 1, level 2 weight 2 and so on. The percentage of total weight cleared sets the maximum game score. The overall score is the mean of all 25 unrounded game scores.

## Harness

The [runner](../../../research/level_brief_v1/alternative_runs.py) uses up to 16 rule slots. It checks proposed revisions against saved observations and tracks experiment steps across moves. To start a fresh game with the same settings, run the following from the repository root with the local game files, project dependencies and an authenticated Claude CLI. The command consumes subscription quota.

```sh
python -m research.level_brief_v1.alternative_runs play sc25 --send
```
