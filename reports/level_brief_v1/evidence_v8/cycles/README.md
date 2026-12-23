# V8 recall when part of the board changes

[Implementation and commands](../../../../research/level_brief_v1/evidence_v8/README.md) · [Movement test](../../../../research/level_brief_v1/evidence_v8/cycles.py) · [Original V8](../README.md)

**The revision recovered reminders for short repeated routes with a changing counter.** It preserved all 511 original in-level reviews on four saved histories of the 25 public games. It added three questions, all during apparent deliberate timing or waiting. The data cannot establish a better score or show that the questions helped.

## What changed

The variant asks a question when the same inputs twice produce the same spatial movement but some cells keep changing. The original exact lookup and all previous reminders remain active. It never treats a partial match as evidence of a loss or as a reason to forbid an input. The question asks whether the remaining change represents progress, cost or something unrelated. A legitimate plan can include repetition.

The original V8 criteria were informed by both November runs. That selection cannot be undone by replay. To limit further tuning, this revision uses the existing history length, input equality, colour counts and observations within the current attempt. It reads no scores, game labels, solution paths or preselected meter locations. The first draft and final build both saw development probes. The path tests below used a frozen build. No test here measures the effect of a new model choice on an unseen ARC game.

## Equal time to observe a repeat

[Four-run comparison](comparison.csv) · [Input digests and totals](comparison.json) · [Audit](audit.py)

The audit compared both memories at each of 41,989 decisions. Its 42,110 actions include 121 controller resets. Every original review had to occur with the same evidence on the same turn. Opening summaries are excluded from counts of in-level reviews. The December runs use different player histories, so only the memory logic was compared there.

| Recorded run | Decisions | Original in-level reviews | Additional questions |
|---|---:|---:|---:|
| November 1 | 10,650 | 197 | 0 |
| November 2 | 10,603 | 126 | 2 |
| December 16-rule | 10,921 | 83 | 1 |
| December V5 snapshot | 9,815 | 105 | 0 |
| Total | 41,989 | 511 | 3 |

Among levels lasting at least 100 decisions, the first 100 decisions contained a review on 27 of 72 cleared level attempts for both versions. For unfinished levels the count went from 5 of 13 to 6 of 13. The difference comes from one KA59 history. Excluding KA59 removes the difference. This is too little evidence to infer that reviews predict failure. Unfinished levels include interruptions. The same games recur across archives.

| Recorded run and level | First original review | New question | What the player reported in its saved replies |
|---|---:|---:|---|
| November 2, WA30 L4 | 82 | 59 | Waited for a helper, then approached the box |
| November 2, KA59 L7 | 201 | 97 | Timed an input to coincide with a reset |
| December 16-rule, WA30 L4 | None | 62 | Watched a helper, then approached the box |

These are decision numbers on the level, excluding resets. The reports describe intended actions in the old logs. The original player never saw the extra questions. The two WA30 levels cleared. A question could distract a player who already has the right timing.

## Controller compatibility

[Two-run replay](results.json) · [Level detail](levels.csv) · [Verifier](../verify.py)

The November controller replay reproduced 21,314 actions, including resets, on the archived replies and verified the board hashes, rule text, review timing and action order. It retained the original 323 in-level reviews and 297 opening summaries. All 887 earlier capacity refusals parsed in isolation, including 179 proposals with a different input. The verifier never executed those alternative proposals. A new player could diverge at the first decision.

The revised build passed 19 V8 behavior tests, 125 controller regression tests and nine additional tests. In the 64-decision back-and-forth example both builds gave eight reminders with a fixed background. Adding a steadily changing bar reduced original V8 to zero. The revision gave eight again.

## Synthetic probes and limits

[Development probes](stress.py) · [Results](stress.json) · [Earlier draft](draft.json)

The first draft allowed a blinking indicator to stand in for motion. It asked questions in 241 of 480 progress sequences with a blink. The revised check requires the repeating cells to preserve colour counts while redistributing those colours across positions. Other cells may change value repeatedly without revisiting a value they have left. The same 480 sequences then produced zero questions. This is a regression check on cases that informed development.

Each entry counts sequences with at least one review by the end of two laps. The detector compares two copies of a sequence up to eight actions long. Original exact returns can still appear at other lengths.

| Background or control | Original, 2–8 moves per lap | Revised, 2–8 | Original, 9–16 | Revised, 9–16 |
|---|---:|---:|---:|---:|
| Fixed background | 224/224 | 224/224 | 256/256 | 256/256 |
| Scattered cells changing once | 0/224 | 224/224 | 0/256 | 0/256 |
| One cell cycling through colours | 32/224 | 224/224 | 32/256 | 32/256 |
| Second moving marker | 128/224 | 128/224 | 256/256 | 256/256 |
| One-way movement | 0/224 | 0/224 | 0/256 | 0/256 |
| Progress plus a flashing indicator | 0/224 | 0/224 | 0/256 | 0/256 |

[Additional path probes](transfer.py) · [Frozen-build results](transfer.json)

After freezing the policy, a separate generator moved patterned blocks along out-and-back paths of two to eight inputs. It varied the block, route, orientation, colour assignment and positions of accumulating cells. V8 found zero of 256 repeated routes. The revision found all 256. Neither raised a review on 256 one-way paths or 256 paths whose second lap changed direction. These are generated observation traces with known structure. A task that rewards accumulating the same cells could produce identical observations. The detector cannot identify the objective from a recurring pattern alone.

Longer routes, moving cameras, objects that change colour and overlapping motions can still evade the extra check. The method deliberately keeps that uncertainty visible. The next test of gameplay requires fresh games beyond this public inventory. Compare the two V8 builds using the same backend, action limits, timeout guard and retry settings, alternate order, repeat each game and include interruptions. Measure score, clears and actions by game before interpreting reminder counts.

## Reproduce

Run from the root after the [behavior and regression checks](../../../../research/level_brief_v1/evidence_v8/README.md). The synthetic probes require the saved build metadata. The replay and audit additionally require the local private logs.

```sh
PY="$PWD/.venv/bin/python"
R=reports/level_brief_v1/evidence_v8
"$PY" -B "$R/cycles/stress.py"
"$PY" -B "$R/cycles/transfer.py"
"$PY" -B "$R/verify.py" --cycles
"$PY" -B "$R/cycles/audit.py"
```

The frozen variant build manifest has SHA-256 `14ef248c20857d62386c056c44b3864663dcc285abd21c2f008a1d46e061e59f`. The original V8 manifest has SHA-256 `d90459aba7f73015adecacaba6381637cb6618e38d8a7654c5e75b6219fc2beb`. The original V8 build and its evaluation remain available separately. No fresh inference, submission or live scorecard was used.
