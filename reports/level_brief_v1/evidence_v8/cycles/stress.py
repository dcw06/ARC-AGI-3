"""Paired synthetic recall probes on the recorded build. No game logs required."""
from collections import Counter
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'research/level_brief_v1/evidence_v8'))
from prepare import build


def sequence(rng, period, style):
    # A marker follows a path twice, or visits new locations on every step.
    # The same inputs drive both cases. Only observations reach the memories.
    colors = rng.permutation(16)
    path = rng.permutation(64*64)
    positions = path[:2*period+1]
    charge = path[2*period+1:4*period+1]
    controls = list(map(int, rng.integers(1, 6, size=period))) * 2
    frames = []
    for i in range(len(controls)+1):
        a = np.full((64, 64), colors[0], np.uint8)
        if style in ('scattered ticks', 'advancing only', 'accumulating progress'):
            a.flat[charge[:i]] = colors[2]
        elif style == 'moving marker':
            a.flat[charge[i % len(charge)]] = colors[2]
        elif style == 'digit':
            a.flat[charge[0]] = colors[i % 16]
        if style == 'accumulating progress':
            # A productive sequence fills new cells while a single indicator
            # flashes. A reminder here is ambiguous even if some pixels repeat.
            a.flat[positions[0]] = colors[1 if i % 2 else 3]
        else:
            a.flat[positions[i if style == 'advancing only' else i % period]] = colors[1]
        frames.append(SimpleNamespace(latest_frame=a, frames=[a], levels_completed=0,
                                      state=SimpleNamespace(name='NOT_FINISHED')))
    return controls, frames


def hit(memory, actions, frames):
    # Probe the next available review before taking each action, including
    # the decision following the second lap. No assumptions about compliance.
    for n, action in enumerate(actions, 1):
        if memory.review(frames[n-1].latest_frame):
            return True
        memory.observe(n, frames[n-1], SimpleNamespace(action_id=action), frames[n], {})
    return bool(memory.review(frames[-1].latest_frame))


def main():
    tree = build(cycles=True)
    if json.loads((tree / 'build.json').read_bytes()) != json.loads((HERE / 'results.json').read_bytes())['build']:
        raise ValueError('Run probes against the build verified in this report')
    sys.path.insert(0, str(tree))
    from research.level_brief_v1 import whole_games as W
    from research.level_brief_v1.cycles import CycleRecall
    from research.level_brief_v1.recall import Recall
    seed = 348102
    rng = np.random.default_rng(seed)
    extra = np.random.default_rng(seed + 1)
    window = W.settings('toy', 500).history_limit
    result = dict(seed=seed, extra_seed=seed+1, window=window, cases=[])
    for band in (range(2, window+1), range(window+1, 2*window+1)):
        for style in ('unchanged background', 'scattered ticks', 'digit', 'advancing only',
                      'moving marker', 'accumulating progress'):
            hits = Counter(original=0, cycles=0)
            generator = extra if style in ('moving marker', 'accumulating progress') else rng
            for period in band:
                for _ in range(32):
                    actions, frames = sequence(generator, period, style)
                    hits['samples'] += 1
                    hits['original'] += hit(Recall(window), actions, frames)
                    hits['cycles'] += hit(CycleRecall(window), actions, frames)
            result['cases'].append(dict(period=[band.start, band.stop-1], style=style, **hits))
    print(json.dumps(result, indent=2))
    (HERE / 'stress.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
