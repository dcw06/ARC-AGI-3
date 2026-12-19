"""Counterexamples, synthetic mechanics and model-free policy integration."""
import json
import unittest

import numpy as np

from research.level_brief_v1.interactions import InteractionMemory, InteractionPolicy
from research.level_brief_v1 import whole_games as W
from tests.test_layered_alternatives import action
from tests.test_claude_arc_v1_attempt_plan import Game, fill, obs


def cite(n, status='supported_locally'):
    return dict(hypotheses=[dict(id='note', statement='The object changed.', status=status,
                                 evidence_ids=[f't{n}'])])


class Trace:
    def __init__(self, first):
        self.memory = InteractionMemory(5)
        self.board, self.n = first, 0

    def step(self, key, after, answer=None, *, advanced=False, state='NOT_FINISHED', animation=()):
        self.n += 1
        self.memory.observe(self.n, self.board, action(key), (*animation, after),
                            state, advanced, answer or {})
        self.board = after
        return self.memory.cue


def blank():
    return np.full((28, 36), 10, np.uint8)


def object_at(x=8, y=4, active=False):
    a = blank()
    a[y:y+3, x:x+5] = 1
    if active:
        a[y, x:x+5] = 12
        a[y+1:y+3, x] = 12
        a[y+3:y+5, x:x+3] = [[4, 4, 4], [3, 3, 3]]
    return a


def teach(transform=lambda x: x, *, status='supported_locally', flash=False):
    tr = Trace(transform(object_at(4)))
    tr.step(1, transform(object_at()))
    tr.step(2, transform(object_at(active=True)))
    after = object_at(active=True)
    after[4:7, 8:13] = 10
    tr.step(7, transform(after))
    tr.step(3, transform(object_at() if flash else blank()), cite(3, status))
    return tr


class InteractionTests(unittest.TestCase):
    def test_confirmed_interaction_returns_after_intervening_level_and_at_contact(self):
        rng = np.random.default_rng(21)
        for turn in range(4):
            palette = rng.permutation(16).astype(np.uint8)
            def transform(a):
                return palette[np.rot90(a, turn)]
            tr = teach(transform)
            self.assertIsNone(tr.step(2, transform(blank()), advanced=True))
            for _ in range(12):
                self.assertIsNone(tr.step(1, transform(blank())))
            cue = tr.step(3, transform(object_at(22, 12)), advanced=True)
            self.assertEqual(cue['observed'], 't3')
            self.assertEqual(cue['inputs'], (7,))
            self.assertEqual(cue['setup']['preceding_input'], 2)
            self.assertNotEqual(cue['now']['at'], cue['setup']['at'])
            self.assertEqual(cue['earlier_hypothesis']['id'], 'note')
            self.assertEqual(cue['reason'], 'level')
            self.assertIsNone(tr.step(7, transform(object_at(22, 12))))
            self.assertIsNone(tr.step(7, transform(object_at(22, 12))))
            contact = tr.step(2, transform(object_at(22, 12, True)))
            self.assertEqual(contact['reason'], 'contact')
            self.assertNotIn('unchanged_after_same_inputs', contact)
            self.assertIsNone(tr.step(7, transform(blank())))

    def test_unconfirmed_reversed_duplicated_and_wrong_shape(self):
        for status in ('tentative', 'contradicted'):
            tr = teach(status=status)
            self.assertIsNone(tr.step(1, object_at(), advanced=True))
        tr = teach(flash=True)
        self.assertIsNone(tr.step(1, object_at(), advanced=True))
        for duplicate in (False, True):
            tr = teach()
            a = object_at()
            if duplicate:
                a[12:15, 20:25] = 1
            else:
                a[5, 10] = 10
            self.assertIsNone(tr.step(2, a, advanced=True))

    def test_moving_neighbor_can_return_rotated_and_on_another_side(self):
        tr = Trace(object_at(4))
        approach = object_at()
        neighbor = np.array([[4, 4, 4], [3, 3, 3]], dtype=np.uint8)
        approach[10:12, 8:11] = neighbor
        tr.step(1, approach)
        tr.step(2, object_at(active=True))
        empty = blank()
        empty[7:9, 8:11] = neighbor
        tr.step(7, empty)
        tr.step(2, blank(), cite(3))
        tr.step(1, object_at(0, 8), advanced=True)
        near = object_at(0, 8)
        near[8:11, 5:7] = np.rot90(neighbor)
        duplicate = near.copy()
        duplicate[12:14, 18:21] = neighbor
        self.assertIsNone(tr.step(3, duplicate))
        cue = tr.step(4, near)
        self.assertEqual(cue['reason'], 'adjacent')
        self.assertEqual(cue['neighbor_then']['at'], (8, 7, 10, 8))
        self.assertEqual(cue['neighbor_now']['at'], (5, 8, 6, 10))
        self.assertIsNone(tr.step(4, near))
        self.assertIsNone(tr.step(4, object_at(0, 8)))
        self.assertIsNone(tr.step(4, near))

    def test_no_future_evidence_or_action_on_level_boundary(self):
        tr = Trace(object_at())
        tr.step((9, 6), blank(), cite(1))
        tr.step(1, blank())
        self.assertFalse(tr.memory.saved)
        tr.step(1, object_at(), advanced=True)
        tr.step((9, 6), blank(), advanced=True)
        tr.step(1, blank(), cite(4))
        self.assertFalse(tr.memory.saved)

    def test_unrelated_clicks_and_disappearing_animations_are_not_evidence(self):
        tr = Trace(object_at())
        tr.step((10, 6), object_at(), animation=(blank(),))
        tr.step(1, object_at(), cite(1))
        self.assertFalse(tr.memory.saved)
        # A large scene change can make every foreground object disappear.
        tr.step((10, 6), np.full_like(blank(), 2))
        tr.step(2, np.full_like(blank(), 2), cite(3))
        self.assertFalse(tr.memory.saved)

    def test_two_failures_require_matching_subject_and_inputs(self):
        tr = teach()
        scene = object_at(14, 10, True)
        tr.step(1, scene, advanced=True)
        self.assertIsNone(tr.step(7, scene))
        self.assertIsNone(tr.step(4, scene))
        self.assertIsNone(tr.step(4, scene))
        cue = tr.step(7, scene)
        self.assertEqual(cue['reason'], 'conflict')
        self.assertEqual(cue['unchanged_after_same_inputs'], ['t6', 't9'])
        self.assertEqual(cue['differences']['preceding_inputs'], [2, 4])
        self.assertTrue(cue['differences']['subject_moved'])
        self.assertIsNone(tr.step(7, scene))
        self.assertIsNone(tr.step(7, scene, state='GAME_OVER'))
        self.assertEqual(tr.step(0, scene)['reason'], 'reset')

    def test_delayed_citation_and_no_leak_to_another_game(self):
        tr = Trace(object_at())
        tr.step((10, 6), blank())
        tr.step(1, blank())
        self.assertFalse(tr.memory.saved)
        tr.step(2, object_at(20), cite(1), advanced=True)
        self.assertEqual(tr.memory.cue['observed'], 't1')
        new_game = Trace(blank())
        self.assertIsNone(new_game.step(2, object_at(20), advanced=True))

    def test_click_tracks_moved_subject_and_success_breaks_the_streak(self):
        tr = Trace(object_at())
        tr.step((10, 6), blank())
        tr.step(1, blank(), cite(1))
        scene = object_at(20)
        tr.step(2, scene, advanced=True)
        self.assertIsNone(tr.step((10, 6), scene))
        self.assertIsNone(tr.step((22, 6), scene))
        self.assertIsNone(tr.step((22, 6), blank()))
        self.assertEqual(tr.step(3, scene)['reason'], 'returned')
        self.assertIsNone(tr.step((22, 6), scene))
        self.assertEqual(tr.step((22, 6), scene)['unchanged_after_same_inputs'], ['t8', 't9'])

    def test_conditioned_remote_change_on_invented_board(self):
        # A different asymmetric object, two other control positions, no
        # animation. Reversing the gesture or ending on the same control
        # alone must not count as having repeated the experiment.
        scene = object_at(active=True)
        tr = Trace(scene)
        tr.step(1, scene)
        tr.step((1, 21), scene)
        after = scene.copy()
        after[4:7, 8:13] = 8
        tr.step((20, 20), after)
        tr.step(2, after, cite(3))
        scene[7:9, 8:11] = scene[7:9, 8:11][::-1]
        tr.step(0, scene)
        for k in [(20, 20), (1, 21), 2, (1, 21), (20, 20), 3, (1, 21)]:
            self.assertIsNone(tr.step(k, scene))
        cue = tr.step((20, 20), scene)
        self.assertEqual(cue['reason'], 'conflict')
        self.assertEqual(cue['differences']['different_pixels_relative_to_subject'], (0, 3, 2, 4))
        self.assertEqual(cue['differences']['preceding_inputs'], [1, 3])
        tr.step(2, scene, cite(3, 'contradicted'))
        self.assertNotIn('later_disputed', cue['earlier_hypothesis'])
        reminder = tr.step((1, 21), scene)
        self.assertEqual(reminder['reason'], 'recheck')
        self.assertTrue(reminder['earlier_hypothesis']['later_disputed'])
        self.assertIsNone(tr.step((20, 20), scene))
        self.assertIsNone(tr.step((1, 21), scene))

    def test_policy_shows_differences_and_links_only_current_rule_versions(self):
        game = Game()
        cfg = W.settings('toy', 60)
        game.policy = InteractionPolicy(cfg)
        game.now = obs(frames=(object_at(),))
        def step(key, board, **extra):
            body = game.body()
            reply = fill(body, **extra)
            reply['action'] = action(key)
            game.send(reply, frames=(board,))
        step((9, 5), blank())
        step(1, blank(), **cite(1), rule_notes=[dict(replaces=0, rule='Touch the switch.')])
        returned = object_at()
        returned[5, 7] = 8
        step(2, returned)
        step((9, 5), returned)
        step((9, 5), returned)
        body = game.body()
        self.assertEqual(body, game.body(rejection=None))
        entry = body['evidence']['interaction']
        self.assertEqual(entry['rules_written_just_after'], [1])
        self.assertEqual(entry['differences']['different_pixels_relative_to_subject'], [-1, 1, -1, 1])
        self.assertIn('replaces', body['procedure'][-1])
        self.assertEqual(body['output_contract'], json.loads(
            super(InteractionPolicy, game.policy).request(game.now)['messages'][1]['content'])['output_contract'])
        self.assertEqual(len(game.policy.history), 5)
        game.policy.rules[0].update(recorded_at='o4', rule='Different observation.')
        self.assertNotIn('rules_written_just_after', game.body()['evidence']['interaction'])
