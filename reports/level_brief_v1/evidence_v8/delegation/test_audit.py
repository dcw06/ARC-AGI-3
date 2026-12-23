"""Run with the project Python. Only synthetic observations are used."""
from collections import Counter
import unittest

from audit import Forecast, History, Step, action, board, translate


def view(x, menu=(1, 2), extra=0):
    return board([[int(i == x) for i in range(14)], [extra]*14]), menu


def click(x):
    return action(dict(action_id=6, action_data=dict(x=x, y=1)))


KEY = (1, '{}')
OTHER = (2, '{}')


def move(x, key=KEY):
    return Step(view(x), key, view(x+1), ())


class TestForecast(unittest.TestCase):
    def setUp(self):
        self.h = History()
        self.counts = Counter()

    def log(self, *steps):
        for step in steps:
            self.h.remember(step, self.counts)

    def test_bounded_projection(self):
        first = translate([move(0), move(1)], view(2), KEY)
        self.assertEqual(first, tuple(move(i) for i in range(2, 12)))
        self.assertEqual(translate([move(9), move(10)], view(11), KEY), (move(11), move(12)))
        self.assertFalse(translate([move(10), move(11)], view(12), KEY))

    def test_no_projecting_across_unseen_edits_or_obstacles(self):
        self.assertFalse(translate([move(0), Step(view(1), KEY, view(2), (view(0),))], view(2), KEY))
        self.assertFalse(translate([move(0), move(1)], view(2, extra=1), KEY))
        self.assertFalse(translate([move(0), move(1)], view(2), OTHER))
        def wall(x):
            return board([[int(i == x) + 2*int(i == 4) for i in range(8)]]), (1,)
        steps = [Step(wall(i), KEY, wall(i+1), ()) for i in (0, 1)]
        self.assertFalse(translate(steps, wall(2), KEY))  # no two-step plan

    def test_history_is_past_only_and_rejects_conflicts(self):
        self.log(move(0))
        self.assertFalse(self.h.replay(view(0), KEY))
        self.log(move(1))
        old = self.h.replay(view(0), KEY)
        self.log(move(2))
        self.assertEqual(old, (move(0), move(1)))
        self.assertFalse(self.h.replay(view(0, menu=(1,)), KEY))
        self.log(Step(view(3), OTHER, view(0), ()), Step(view(0), KEY, view(4), ()), move(4))
        self.assertFalse(self.h.replay(view(0), KEY))
        self.assertEqual(self.counts['different_ending'], 1)

    def test_coordinate_identity(self):
        a, b, c = [view(i, menu=(6,)) for i in range(3)]
        self.log(Step(a, click(2), b, ()), Step(b, click(3), c, ()))
        self.assertTrue(self.h.replay(a, click(2)))
        self.assertFalse(self.h.replay(a, click(3)))

    def test_boundary_and_cycle(self):
        self.log(move(0), Step(view(1), KEY, view(0), ()))
        self.assertFalse(self.h.replay(view(0), KEY))
        self.log(Step(view(0), OTHER, view(2), (), 'GAME_OVER'))
        self.assertFalse(self.h.attempt)
        self.assertFalse(self.h.replay(view(1), KEY))

    def test_no_credit_for_seed_or_disagreement(self):
        trial = Forecast(2)
        kind = trial.choose(view(0), KEY, (move(0), move(1)))
        trial.observe(kind, move(0), 50, True)
        self.assertIsNone(trial.choose(view(1), OTHER, ()))
        self.assertEqual(trial.c, Counter(offers=1, disagree=1))

    def test_guard_before_and_after_matched_action(self):
        for altered in (Step(view(1), KEY, view(2, extra=1), ()),
                        Step(view(1), KEY, view(2), (view(3),)),
                        Step(view(1), KEY, view(2, (1,)), ()),
                        Step(view(1), KEY, view(2), (), 'clear'),
                        Step(view(1), KEY, view(2), (), 'GAME_OVER')):
            with self.subTest(altered=altered):
                trial = Forecast(3)
                seed = trial.choose(view(0), KEY, (move(0), move(1), move(2)))
                trial.observe(seed, move(0), 50, True)
                follow = trial.choose(view(1), KEY, ())
                trial.observe(follow, altered, 30, True)
                self.assertEqual(trial.c, Counter(offers=1, same=1, reply_tokens=30,
                                                  memory_edits=1, follow_surprise=1))
                self.assertFalse(trial.pending)

    def test_first_outcome_invalidates_tail_and_credit(self):
        f = Forecast(3)
        kind = f.choose(view(0), KEY, (move(0), move(1)))
        f.observe(kind, Step(view(0), KEY, view(0), ()), 15, True)
        self.assertEqual(f.c, Counter(offers=1, first_surprise=1))
        self.assertFalse(f.pending)

    def test_exact_ending_does_not_erase_animation_conflict(self):
        self.log(move(0), Step(view(1), OTHER, view(0), ()),
                 Step(view(0), KEY, view(1), (view(3),)))
        self.assertEqual(self.counts['different_ending'], 0)
        self.assertEqual(self.counts['different_observation'], 1)
        self.assertEqual(self.counts['broken_1'], 1)


if __name__ == '__main__':
    unittest.main()
