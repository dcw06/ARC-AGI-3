"""Offline tests for the updated policy. The scripted replies do not call a provider."""
import json
import unittest

import numpy as np

from research.claude_arc_v1.policy import response_schema
from research.level_brief_v1 import learning, whole_games as W
from research.level_brief_v1.experiments import Variations
from research.level_brief_v1.review import entries
from tests.test_claude_arc_v1_attempt_plan import Game, fill, obs
from tests.test_interaction_memory import blank, cite, object_at, teach
from tests.test_layered_alternatives import action


def start():
    game = Game()
    game.policy = learning.LearningPolicy(W.settings('toy', 100))
    return game


def comparison():
    return dict(fixed='Hold the shape fixed', cases=['upright', 'inverted'], expect='Only one fits')


class Experiments(unittest.TestCase):
    def test_drop_reuse_and_completion(self):
        g = start()
        g.turn(test=comparison(), hypotheses=[dict(id='X', statement='Test the shape.',
                                                  status='tentative', evidence_ids=[])])
        g.turn(hypotheses=[dict(id='X', statement='Different claim.', status='supported_locally',
                                evidence_ids=['t1'])])
        g.turn(test={'case': 2, 'after': 't2', 'result': 'Blocked'})
        for _ in range(10):
            g.turn()
        e = g.body()['evidence']
        self.assertFalse(e['hypotheses'])
        self.assertEqual(e['open_test']['fixed'], comparison()['fixed'])
        self.assertEqual(e['open_test']['remaining'], [1])
        self.assertEqual(e['open_test']['results'][0]['after'], 't2')
        for edit in (comparison(), dict(case=1, after='t2', result='old'),
                     dict(case=1, after='t14', result='future'), dict(case=2, after='t13', result='duplicate')):
            with self.assertRaises(ValueError):
                g.turn(test=edit)
        self.assertEqual(e, g.body()['evidence'])
        g.turn(test=dict(case=1, after='t13', result='Fits'))
        e = g.body()['evidence']
        self.assertNotIn('open_test', e)
        self.assertEqual(e['last_test']['remaining'], [])
        self.assertEqual(len(e['last_test']['results']), 2)

    def test_reset_stop_and_advance(self):
        g = start()
        g.turn(test=comparison())
        g.die(test=dict(case=1, after='t1', result='Blocked'))
        self.assertEqual(g.body()['evidence']['open_test']['reset_at'], 't3')
        self.assertEqual(g.body()['evidence']['open_test']['remaining'], [2])
        with self.assertRaises(ValueError):
            g.turn(test=dict(case=2, after='t3', result='Reset'))
        g.turn(test=dict(stop='Cannot re-establish the original setup'))
        self.assertIn('stop', g.body()['evidence']['last_test'])
        g.turn(test=comparison())
        g.turn(level_up=True)
        self.assertNotIn('open_test', g.body()['evidence'])
        self.assertNotIn('test', g.policy.record.notes)

    def test_parse_retries_never_advance(self):
        g = start()
        reply = fill(g.body(), test=comparison())
        for _ in range(2):
            g.policy.parse(json.dumps(reply), g.now)
        self.assertNotIn('open_test', g.body()['evidence'])
        with self.assertRaises(ValueError):
            g.send(dict(reply, unexpected=True))
        g.send(reply)
        self.assertEqual(g.body()['evidence']['open_test']['remaining'], [1, 2])

    def test_exact_options_held_against_other_boxes(self):
        v = Variations()
        a = np.full((32, 32), 4, np.uint8)
        a[-1, 0] = 11
        for n, (x, colour) in enumerate([(5, 1), (5, 8), (5, 4), (18, 12), (18, 3), (18, 12)], 1):
            b = a.copy()
            b[8:11, x:x+3] = colour
            b[-1, :n+1] = 11
            v.observe(n, a, 2, b)
            a = b
        first, second = v.cue['repeated_combination']
        self.assertEqual(first['unseen_in_combination'], 2)
        self.assertEqual(first['examples']['o1'], '111/111/111')
        self.assertEqual(second['unseen_in_combination'], 0)
        v.observe(n+1, a, 3, a)
        self.assertIsNone(v.cue)


class Interpretations(unittest.TestCase):
    def test_schema_is_variant_only(self):
        g = start()
        cfg = g.policy.config
        original = response_schema(cfg.stage, cfg)
        new = json.loads(learning.schema(cfg))
        self.assertEqual(new['required'], original['required'])
        self.assertNotIn('test', original['properties'])
        self.assertIn('challenge', new['properties'])
        self.assertIn('basis', new['properties']['rule_notes']['items']['properties'])
        self.assertEqual(original, response_schema(cfg.stage, cfg))

    def test_citations_cannot_see_current_action_or_invent_evidence(self):
        g = start()
        g.turn(rule_notes=[dict(rule='Guess', replaces=0)])
        self.assertEqual(g.body()['evidence']['rules'][0]['basis'], [])
        for bad in (['t2'], ['t0'], ['t1', 't1'], 't1', [[]], []):
            with self.assertRaises(ValueError):
                g.turn(rule_notes=[dict(rule='Claim', replaces=1, basis=bad)])
        for _ in range(10):
            g.turn()
        g.turn(rule_notes=[dict(rule='Only observed once', replaces=1, basis=['t1'])])
        e = g.body()['evidence']
        self.assertEqual(e['rules'][0]['basis'], ['t1'])
        self.assertEqual(e['recently_cited'][0]['after'], 't1')
        self.assertEqual(e['recently_cited'][0]['changed_pixels'], 2)
        self.assertNotIn('Claim', str(e['recently_cited']))

    def test_motion_visible_before_nomination(self):
        g = start()
        a = blank()
        g.now = obs(frames=(a,))
        frames = []
        for x in range(8, 15):
            f = a.copy()
            f[12:14, x:x+2] = 8
            frames.append(f)
        b = a.copy()
        b[12:14, 16:18] = 1
        g.turn(action=6, frames=(*frames, b))
        e = g.body()['evidence']
        self.assertEqual(e['measured']['transient_start_end'], [[8, 12, 9, 13], [14, 12, 15, 13]])
        self.assertEqual(e['measured']['origin_before']['pixels'], e['measured']['origin_after'])
        self.assertFalse(e['hypotheses'])
        self.assertNotIn('interaction', e)

    def test_uncited_rewrites_keep_cited_version_and_dont_promote_guesses(self):
        g = start()
        g.turn()
        g.turn(rule_notes=[dict(rule='Scoped', replaces=0, basis=['t1'])])
        for guess in ('Guess', 'Updated guess'):
            g.turn(rule_notes=[dict(rule=guess, replaces=1)])
            rule = g.body()['evidence']['rules'][0]
            self.assertTrue(rule['provisional'])
            self.assertEqual(rule['prior_version'], dict(claim='Scoped', basis=['t1']))

    def test_revising_a_shared_observation_warns_other_stores(self):
        g = start()
        g.turn()
        g.turn(rule_notes=[dict(rule='Always', replaces=0, basis=['t1'])],
               thing_note=dict(look='A', does='Always', basis=['t1']))
        g.turn(rule_notes=[dict(rule='Only on the first board', replaces=1, basis=['t1', 't2'])])
        e = dict(entries(g.body()['evidence']))
        self.assertNotIn('review', e['rule:1'])
        self.assertEqual(e['thing:A']['review'], ['t1'])

    def test_rule_citation_without_active_hypothesis_can_recall_change(self):
        g = start()
        g.now = obs(frames=(object_at(),))
        g.send(dict(fill(g.body()), action=action((9, 5))), frames=(blank(),))
        g.turn(frames=(blank(),), rule_notes=[dict(rule='It changed', replaces=0, basis=['t1'])])
        g.turn(frames=(object_at(16),))
        e = g.body()['evidence']
        self.assertFalse(e['hypotheses'])
        self.assertEqual(e['interaction']['observed'], 't1')

    def test_reused_id_cannot_dispute_an_unrelated_observation(self):
        tr = teach()
        unrelated = cite(4, 'contradicted')
        unrelated['hypotheses'][0]['statement'] = 'A different claim.'
        tr.step(1, blank(), unrelated)
        self.assertNotIn('later_disputed', tr.memory.saved[0].claim)

    def test_same_inputs_two_misses_dispute_current_and_later_notes(self):
        g = start()
        g.now = obs(frames=(object_at(),))

        def step(key, board, **extra):
            g.send(dict(fill(g.body(), **extra), action=action(key)), frames=(board,))

        look = g.body()['evidence']['things']['looks'][0]['look']
        step((9, 5), blank())
        step(1, blank(), **cite(1), rule_notes=[dict(replaces=0, rule='A click always works.')])
        returned = object_at()
        returned[5, 6] = 8
        step(2, returned, rule_notes=[dict(replaces=1, rule='Any click works.')])
        step((9, 5), returned)
        self.assertNotIn('review', g.body()['evidence'])
        step((9, 5), returned)
        e = g.body()['evidence']
        self.assertEqual(e['rules'][0]['review'], ['t1'])
        self.assertEqual(e['review'][0]['compare'], ['t4', 't5'])
        self.assertNotIn('rules_written_just_after', e['interaction'])
        step(1, returned, thing_note=dict(look=look, does='Always disappears'))
        things = dict(entries(g.body()['evidence']))
        self.assertEqual(things['thing:' + look]['review'], ['t1'])

    def test_review_copies_across_stores_and_correct_one_version_at_a_time(self):
        g = start()
        g.turn(level_up=True)
        # All seven entries actually repeat the challenged interpretation.
        brief = dict(won_by='The', different='marker', why='changed', first='here')
        claim = 'The marker changed here'
        lesson = dict(rule='The marker changed', applies_when='here', basis=['t1'])
        hypothesis = cite(1)
        hypothesis['hypotheses'][0]['statement'] = claim
        g.turn(frames=(g.now.latest_frame,), level_brief=dict(brief, basis=['t1']),
               thing_note=dict(look='A', does=claim, basis=['t1']),
               rule_notes=[dict(rule=claim, replaces=0, basis=['t1'])],
               test=dict(comparison(), fixed=claim, basis=['t1']))
        g.die()
        g.turn(game_over_lesson=lesson, no_effect_lesson=dict(lesson, replaces=0), **hypothesis)
        challenge = dict(target='rule:1', after='t3', difference='Failed in another orientation')
        g.turn(challenge=challenge, **hypothesis)
        e = g.body()['evidence']
        expected = {'rule:1', 'brief', 'thing:A', 'test', 'loss:t3', 'idle:t2', 'hypothesis:note'}
        self.assertEqual({k for k, x in entries(e) if 'review' in x}, expected)
        self.assertEqual([x['after'] for x in e['review'][0]['observations']], ['t1', 't3'])
        g.turn(rule_notes=[dict(rule='Still guessing', replaces=1, basis=['t1'])])
        self.assertIn('review', g.body()['evidence']['rules'][0])
        g.turn(rule_notes=[dict(rule='Scoped to original setup', replaces=1, basis=['t1', 't3'])])
        revised = dict(entries(g.body()['evidence']))
        self.assertNotIn('review', revised['rule:1'])
        self.assertIn('review', revised['thing:A'])
        self.assertIn('review', revised['brief'])
        self.assertFalse(start().policy.record.reviews)


if __name__ == '__main__':
    unittest.main()
