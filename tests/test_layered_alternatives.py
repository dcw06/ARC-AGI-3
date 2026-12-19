"""Small invented boards exercise the policy independently of any game files or scorecards."""
from dataclasses import replace
import json
import unittest

import numpy as np

from research.claude_arc_v1 import run
from research.claude_arc_v1.backends import Budget
from research.claude_arc_v1.policy import Policy
from research.level_brief_v1 import alternative_runs, alternatives as alt, whole_games as W
from tests.test_claude_arc_v1_attempt_plan import Game, fill, obs


def action(key):
    if isinstance(key, tuple):
        return dict(action_id=6, action_data=dict(x=key[0], y=key[1]))
    return dict(action_id=key, action_data={})


class Trace:
    def __init__(self, board, window=4):
        self.board, self.n = board, 0
        self.memory = alt.Alternatives(window)

    def step(self, key, board, *mid, state='NOT_FINISHED', advanced=False):
        self.n += 1
        self.memory.observe(self.n, self.board, action(key), (*mid, board), state, advanced)
        self.board = board
        return self.memory.cue


class EvidenceTests(unittest.TestCase):
    def test_layout_is_not_specific_to_color_size_orientation_or_crosses(self):
        # Asymmetric triangle and a larger copy. Changes on a separate edge meter are irrelevant.
        for turn in range(4):
            a = np.full((40, 40), 11, dtype=np.uint8)
            def point(x, y):
                for _ in range(turn):
                    x, y = y, 39-x
                return x, y
            def square(x, y, size, color):
                a[y:y+size, x:x+size] = color
            for x, y in [(0, 0), (0, 2), (1, 2)]:
                square(3+4*x, 5+4*y, 2, 7)
                square(20+6*x, 13+6*y, 3, 3)
            square(20, 19, 3, 2)
            square(26, 19, 3, 2)
            scene = lambda: np.rot90(a, turn).copy()
            trace = Trace(scene())
            # Flash without clicking any candidate.
            trace.step(4, scene(), np.zeros_like(a))
            for t, (x, new) in enumerate([(20, 9), (26, 9), (20, 2)]):
                square(x, 19, 3, new)
                a[:t+1, -2:] = 5
                cue = trace.step(point(x+1, 20), scene())
                if t < 2:
                    self.assertIsNone(cue)
            self.assertEqual(cue.kind, 'layout')
            targets = {point(21, 14), point(21, 26), point(27, 26)}
            self.assertEqual(set(cue.facts['remaining']), targets)
            self.assertEqual(cue.facts['still_changed'], [point(27, 20)])
            for x, y in targets:
                trace.step((x+1, y), scene())
            self.assertIsNone(trace.memory.cue)

    def test_no_pattern_from_reversals_alone(self):
        a = np.zeros((32, 32), dtype=np.uint8)
        trace = Trace(a.copy())
        for x in [3, 10, 17]*3:
            a[5:8, x:x+3] ^= 4
            self.assertIsNone(trace.step((x, 6), a.copy()))

    def test_motion_needs_a_matching_input_and_unique_target(self):
        # Downward motion ends just above the patterned patch. Later the patch moves and
        # the same control sends the transient to the right of its new position.
        for duplicate, mismatch in ((False, False), (True, False), (False, True)):
            base = np.zeros((40, 40), dtype=np.uint8)
            a = base.copy()
            a[20:23, 10:13] = 1
            a[21, 11] = 8
            trace = Trace(a)
            trace.step((33, 30), a)
            def flight(board):
                for y in (9, 14, 18):
                    frame = board.copy()
                    frame[y:y+2, 10:12] = 4
                    yield frame
            trace.step((33, 33), base, *flight(a))
            b = base.copy()
            b[13:16, 3:6] = a[20:23, 10:13]
            if duplicate:
                b[18:21, 3:6] = a[20:23, 10:13]
            trace.step(1, b, advanced=True)
            trace.step((32 if mismatch else 33, 30), b)
            cue = trace.step((33, 33), b, *flight(b))
            if duplicate or mismatch:
                self.assertIsNone(cue)
            else:
                self.assertEqual(cue.facts['now_at'], (3, 13, 5, 15))
                self.assertEqual(cue.facts['earlier'], 't2')
                trace.step(2, base)
                self.assertIsNone(trace.memory.cue)

    def test_persistence_not_a_flash_or_level_transition(self):
        for returned, advanced in [(False, False), (True, False), (False, True)]:
            def board(x):
                a = np.zeros((24, 24), dtype=np.uint8)
                if x:
                    a[5:8, x:x+3] = 9
                return a
            trace = Trace(board(1))
            for i in range(2, 7):
                trace.step(1, board(i))
            trace.step(2, board(None))
            for i in range(6):
                trace.step(4, board(7 if returned and i == 3 else None))
            trace.step(3, board(None), state='GAME_OVER', advanced=advanced)
            cue = trace.step(0, board(4))
            if returned or advanced:
                self.assertIsNone(cue)
            else:
                self.assertEqual(cue.facts['action'], 2)
                self.assertEqual(cue.facts['color'], '9')
                self.assertEqual(cue.facts['absent_for'], 6)

    def test_return_requires_matching_view_and_loss_of_visibility(self):
        for changed, gone in [(False, True), (True, True), (False, False)]:
            a = np.full((24, 24), 6, dtype=np.uint8)
            b = np.zeros_like(a)
            b[8:10, 8:10] = 3
            trace = Trace(a)
            trace.step(2, b)
            for _ in range(4):
                trace.step(1, b*0 if gone else b)
            trace.step(2, a)
            back = b.copy()
            back[0, :10] = 7
            if changed:
                back[10, 13] = 3
            cue = trace.step(2, back)
            if changed or not gone:
                self.assertIsNone(cue)
            else:
                self.assertEqual(cue.facts['left_view'], (8, 8, 9, 9))
                self.assertIsNone(trace.step(1, b, advanced=True))


class IntegrationTests(unittest.TestCase):
    def setup_game(self):
        cfg = W.settings('toy', 80)
        budget = Budget(cfg)
        game = Game(cfg)
        game.policy = alt.AlternativePolicy(cfg, budget)
        game.turn(action=2, frames=game.now.frames)
        game.policy.alternatives.cue = alt.Cue('return', dict(then=[2]), 10)
        return game, budget

    def test_explicit_repeat_retry_and_exhaustion(self):
        for mode in ('challenge', 'keep', 'last_call', 'timeout', 'other'):
            game, budget = self.setup_game()
            if mode == 'last_call':
                budget.calls = game.policy.config.max_model_calls - 1
            body = game.body()
            self.assertEqual(body, game.body())
            budget.calls += 2 if mode == 'timeout' else 1
            reply = fill(body, 1 if mode == 'other' else 2)
            if mode == 'keep':
                reply['thing_check'] = 'KEEP I need to hold this switch for two turns.'
            if mode == 'challenge':
                with self.assertRaisesRegex(ValueError, 'repeats t1'):
                    game.send(reply)
                self.assertEqual(len(game.policy.history), 1)
                game.body(rejection='check alternative')
                budget.calls += 1
            game.send(reply)
            self.assertEqual(len(game.policy.history), 2)

    def test_same_contract_private_cap_and_clean_exit(self):
        cfg = W.settings('toy', 200)
        old = Policy(cfg)
        new = alt.AlternativePolicy(replace(cfg, max_actions_per_game=300))
        self.assertEqual(old.request(obs()), new.request(obs()))
        with self.assertRaisesRegex(RuntimeError, 'stop'):
            with alternative_runs.variant(Budget(cfg)):
                self.assertIsInstance(run.Policy(cfg), alt.AlternativePolicy)
                raise RuntimeError('stop')
        self.assertIs(run.Policy, Policy)

    def test_restore_suppresses_earlier_cue_only_in_the_saved_prefix(self):
        cfg = W.settings('toy', 80)
        game = Game(cfg)
        with alternative_runs.variant(Budget(cfg), restore=1):
            game.policy = run.Policy(cfg)
            game.policy.alternatives.cue = alt.Cue('return', dict(then=[2]), 10)
            self.assertEqual(Policy(cfg).request(game.now), game.policy.request(game.now))
            game.turn(action=1)
            self.assertEqual(game.body()['evidence']['alternative']['kind'], 'return')


if __name__ == '__main__':
    unittest.main()
