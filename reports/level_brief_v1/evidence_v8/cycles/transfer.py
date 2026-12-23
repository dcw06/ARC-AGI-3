"""Probe the frozen player on generated paths, independently of the game archive."""
from collections import Counter
from hashlib import sha256
import json
import sys
from types import SimpleNamespace

import numpy as np

from stress import HERE, build, hit

FROZEN = '14ef248c20857d62386c056c44b3864663dcc285abd21c2f008a1d46e061e59f'


def paths(rng, length):
    # Move a patterned block out and back on a random monotone path twice.
    # Compare walking onwards and a new path on lap two. The same accumulating
    # cells can reward repetition or consume a resource. No goal label is given.
    outward = rng.integers(0, 2, size=length)
    actions = list(outward + 1) + list(4 - outward[::-1])
    actions = list(map(int, actions * 2))
    offset = rng.integers(1, 6, size=2)
    shape = tuple(rng.integers(2, 7, size=2))
    token = rng.integers(1, 12, size=shape, dtype=np.uint8)
    palette = rng.permutation(16).astype(np.uint8)
    turn = int(rng.integers(4))
    placements = rng.permutation(32*64)
    for mode in ('out and back', 'walk onwards', 'route changed'):
        pos = offset.copy()
        frames = []
        for i in range(4*length + 1):
            board = np.zeros((64, 64), np.uint8)
            y, x = pos
            board[y:y+shape[0], x:x+shape[1]] = token
            board[32:].flat[placements[:2*i]] = 13
            a = np.rot90(palette[board], turn).copy()
            frames.append(SimpleNamespace(latest_frame=a, frames=[a], levels_completed=0,
                                          state=SimpleNamespace(name='NOT_FINISHED')))
            if i < len(actions):
                k = actions[i]
                axis = min(k-1, 4-k)
                if mode == 'route changed' and i >= 2*length:
                    axis = 1 - axis
                pos[axis] += 1 if k <= 2 or mode == 'walk onwards' else -1
        yield mode, actions, frames


def main():
    tree = build(cycles=True)
    if sha256((tree / 'build.json').read_bytes()).hexdigest() != FROZEN:
        raise ValueError('This probe was reserved for a specific build')
    sys.path.insert(0, str(tree))
    from research.level_brief_v1 import whole_games as W
    from research.level_brief_v1.cycles import CycleRecall
    from research.level_brief_v1.recall import Recall
    seed = 757033
    rng = np.random.default_rng(seed)
    window = W.settings('toy', 500).history_limit
    counts = {}
    for length in range(1, 5):
        for _ in range(64):
            for mode, actions, frames in paths(rng, length):
                c = counts.setdefault(mode, Counter())
                c['samples'] += 1
                c['original'] += hit(Recall(window), actions, frames)
                c['cycles'] += hit(CycleRecall(window), actions, frames)
    result = dict(build_sha256=FROZEN, seed=seed, counts=counts)
    print(result)
    (HERE / 'transfer.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
