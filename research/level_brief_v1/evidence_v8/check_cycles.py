"""Synthetic tests of the two V8 memory policies, without archives or a model."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np

from prepare import ROOT, build

TREE = build(cycles=True)
sys.path[:0] = [str(TREE), str(ROOT)]
from research.level_brief_v1 import v8, whole_games as W
from research.level_brief_v1.cycles import repeated_changes
from research.level_brief_v1.recall import Recall
from tests.test_claude_arc_v1_attempt_plan import Game, fill, obs

assert W.ROOT == TREE and Path(v8.__file__).is_relative_to(TREE)


def game(cycles=True):
    g = Game(W.settings('toy', 500))
    g.policy = v8.Player(g.policy.config)
    if not cycles:
        # Same prompts and observation code, with just the original Recall.
        g.policy.recall = Original(g.policy.config.history_limit)
    return g


class Original(Recall):
    def acknowledge(self, board):
        if self.review(board):
            self.last_review = self.count


def frame(i, counter=True):
    a = np.zeros((64, 64), np.uint8)
    a[20:23, 20 + i % 2:23 + i % 2] = 11
    if counter:
        a[-1, :i] = 4
    return a


def review(g, **kwargs):
    return g.body(**kwargs)['evidence']['memory'].get('review')


def advance(g, n, counter=True):
    g.now = obs(frames=(frame(0, counter),))
    for i in range(n):
        g.turn(1 + i % 2, frames=(frame(i+1, counter),))


def detect(frames, actions):
    return repeated_changes([(i+1, k, a) for i, (k, a) in enumerate(zip(actions, frames))], frames[-1])


class Synthetic(unittest.TestCase):
    def test_paired_64_decisions(self):
        for cycles in [False, True]:
            for counter in [False, True]:
                with self.subTest(cycles=cycles, counter=counter):
                    g = game(cycles)
                    g.now = obs(frames=(frame(0, counter),))
                    hits = []
                    for i in range(64):
                        cue = review(g)
                        if cue:
                            hits.append(i+1)
                            self.assertEqual(cue['kind'], 'partial cycle' if counter else 'return')
                        g.turn(1 + i % 2, frames=(frame(i+1, counter),))
                    expected = list(range(5, 65, g.policy.config.history_limit))
                    self.assertEqual(hits, expected if cycles or not counter else [])

    def test_general_periods_and_distributed_changes(self):
        # Random positions, non-square boards, different colour assignments,
        # irregularly spaced ticks and periods spanning the memory window.
        rng = np.random.default_rng(20261221)
        window = W.settings('toy', 500).history_limit
        for p in range(2, window+1):
            for _ in range(32):
                shape = tuple(rng.integers(11, 45, size=2))
                palette = rng.permutation(16)
                pos = rng.permutation(np.prod(shape))
                actions = list(map(int, rng.integers(1, 5, size=p)))
                actions[0] = 5  # makes the period unique
                frames = []
                for i in range(2*p+1):
                    a = np.full(shape, palette[0], dtype=np.uint8)
                    a.flat[pos[i % p]] = palette[1]
                    a.flat[pos[p:p+i//2]] = palette[2]
                    frames.append(a)
                r = detect(frames, actions * 2)
                self.assertEqual(r['inputs'], actions)
                self.assertEqual(r['repeating_cells'], p)
                self.assertEqual(r['first_net_change']['cells'] + r['second_net_change']['cells'], p)
                self.assertIsNone(detect(frames[:-1], (actions * 2)[:-1]))
                self.assertIsNone(detect(frames, actions + actions[:-1] + [7]))

    def test_no_reversible_motion_or_inconsistent_phase(self):
        stairs = [np.zeros((9, 10), np.uint8) for _ in range(5)]
        for i, a in enumerate(stairs):
            a[0, :i] = 2
        keys = [1, 2, 1, 2]
        self.assertIsNone(detect(stairs, keys))
        self.assertIsNone(detect([frame(i, False) for i in range(5)], keys))
        frames = [frame(i) for i in range(5)]
        frames[3][7, 7] = 9  # an extra transient in just the second lap
        self.assertIsNone(detect(frames, keys))
        frames[3] = frames[3][:-1]
        self.assertIsNone(detect(frames, keys))

    def test_click_coordinates_and_targeted_progress(self):
        frames = [frame(i) for i in range(5)]
        self.assertIsNotNone(detect(frames, [(0, 1), 2] * 2))
        self.assertIsNone(detect(frames, [(0, 1), 2, (1, 1), 2]))
        self.assertIsNone(detect(frames, [(1, 63), 2] * 2))

    def test_accumulating_progress_and_synchronous_blink_are_insufficient(self):
        for height in (1, 3, 11):
            frames = []
            for i in range(9):
                a = np.zeros((27, 30), np.uint8)
                a[2:2+height, 5:13] = 1 + i % 2
                a[-1, :i] = 5
                frames.append(a)
            self.assertIsNone(detect(frames, [1, 2]*4))

    def test_residual_can_advance_many_times_but_cannot_revert(self):
        frames = [frame(i, False) for i in range(5)]
        for a, value in zip(frames, (0, 2, 2, 8, 4)):
            a[0, 1] = value
        r = detect(frames, [1, 2]*2)
        self.assertEqual(r['kind'], 'partial cycle')
        self.assertEqual(r['first_net_change'], dict(cells=1, box=[1, 0, 1, 0]))
        frames[-1][0, 1] = 2
        self.assertIsNone(detect(frames, [1, 2]*2))

    def test_retry_evidence_and_deliberate_repeat(self):
        g = game()
        advance(g, 4)
        r = review(g)
        self.assertEqual(r['kind'], 'partial cycle')
        self.assertEqual((r['first_start'], r['second_start'], r['through']), ('t1', 't3', 't4'))
        self.assertEqual(r['second_net_change'], dict(cells=2, box=[2, 63, 3, 63]))
        self.assertEqual(len(g.policy.recall.index), 4)
        self.assertIsNone(g.policy.recall.conflict)
        self.assertEqual(review(g, rejection='repeat'), r)
        with self.assertRaises(ValueError):
            g.policy.parse(json.dumps(fill(g.body(), 7)), g.now)
        self.assertEqual(review(g), r)
        g.turn(1, frames=(frame(5),))
        self.assertIsNone(review(g))
        self.assertEqual(g.policy.recall.last_cycle, 4)
        self.assertLess(g.policy.recall.last_review, 0)

    def test_exact_conflict_has_priority_even_after_a_partial_cycle(self):
        g = game()
        advance(g, 4)
        self.assertEqual(review(g)['kind'], 'partial cycle')
        g.turn(1, frames=(frame(0),))
        g.turn(1, frames=(frame(6),))
        self.assertEqual(review(g)['kind'], 'different outcomes')

    def test_no_crossing_reset_or_level(self):
        for reset in [True, False]:
            g = game()
            advance(g, 4)
            if reset:
                g.die()
            else:
                g.turn(level_up=True)
            self.assertEqual(review(g)['kind'], 'reset' if reset else 'level completed')
            self.assertFalse(g.policy.recall.steps)
            self.assertEqual(g.policy.recall.last_cycle, -g.policy.config.history_limit)


if __name__ == '__main__':
    unittest.main()
