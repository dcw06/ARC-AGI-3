"""Regression tests for the learning audit. No provider or game access."""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

import numpy as np

from research.claude_arc_v1 import policy, run
from research.level_brief_v1 import alternative_runs as runs, learning, whole_games as W
from research.level_brief_v1.review import recall
from tests.test_claude_arc_v1_attempt_plan import fill, obs
from tests.test_interaction_memory import blank, object_at
from tests.test_layered_alternatives import action
from tests.test_layered_learning import comparison, start


class Progress(unittest.TestCase):
    def test_losing_move_can_be_reported_once_without_reopening_pre_reset_history(self):
        g = start()
        g.turn(test=comparison())
        g.die()
        e = g.body()['evidence']
        self.assertEqual(e['open_test']['pending_loss'], 't2')
        for ref in ('t1', 't3', 't4'):
            with self.assertRaises(ValueError):
                g.turn(test=dict(case=1, after=ref, result='Blocked'))
        self.assertEqual(g.body()['evidence'], e)
        g.turn(test=dict(case=1, after='t2', result='Attempt ended'))
        self.assertNotIn('pending_loss', g.body()['evidence']['open_test'])
        for ref in ('t2', 't3'):
            with self.assertRaises(ValueError):
                g.turn(test=dict(case=2, after=ref, result='Blocked'))
        g.turn(test=dict(case=2, after='t4', result='Moved'))
        self.assertFalse(g.body()['evidence']['last_test']['remaining'])

    def test_closure_survives_controller_reset_until_acknowledged(self):
        g = start()
        g.turn(test=comparison())
        g.die(test=dict(stop='Insufficient moves'))
        for _ in range(2):
            self.assertEqual(g.body()['evidence']['last_test']['stop'], 'Insufficient moves')
        g.turn()
        self.assertNotIn('last_test', g.body()['evidence'])

    def test_losing_reply_still_nominates_previously_observed_change(self):
        g = start()
        g.now = obs(frames=(object_at(),))
        g.send(dict(fill(g.body()), action=action((9, 5))), frames=(blank(),))
        g.turn(result='GAME_OVER', frames=(blank(),),
               rule_notes=[dict(rule='It disappeared', replaces=0, basis=['t1'])])
        g.reset()
        self.assertEqual([i.source.n for i in g.policy.interactions.saved], [1])

    def test_no_revival_after_direct_or_delayed_refutation(self):
        for delay in (0, 1):
            g = start()
            a = np.full((32, 32), 4, np.uint8)
            g.now = obs(frames=(a,))
            for i, colour in enumerate([1, 2, 1, 2, 1], 1):
                b = a.copy()
                b[8:11, 5:8] = colour
                h = []
                if i < 3:
                    h.append(dict(id='X', statement='This option wins', status='tentative', evidence_ids=[]))
                elif i == 3 + delay:
                    h.append(dict(id='Y' if delay else 'X', statement='THIS option wins!',
                                  status='contradicted', evidence_ids=['t2']))
                g.turn(frames=(b,), hypotheses=h)
            e = g.body()['evidence']
            self.assertIn('variations', e)
            self.assertNotIn('earlier_tentative', e)

    def test_different_subclaim_keeps_its_verdict(self):
        g = start()
        a = np.full((32, 32), 4, np.uint8)
        g.now = obs(frames=(a,))
        for i, colour in enumerate([1, 2, 1], 1):
            b = a.copy()
            b[8:11, 5:8] = colour
            h = dict(id='X', statement='Try both orientations', status='tentative', evidence_ids=[])
            if i == 3:
                h.update(statement='Upright fits', status='contradicted', evidence_ids=['t2'])
            g.turn(frames=(b,), hypotheses=[h])
        earlier = g.body()['evidence']['earlier_tentative']
        self.assertEqual(earlier['statement'], 'Try both orientations')
        self.assertEqual(earlier['later_version'], dict(statement='Upright fits', status='contradicted',
                                                        evidence_ids=['t2']))

    def test_reset_does_not_revive_a_repeated_refutation(self):
        g = start()
        g.turn()
        g.die(hypotheses=[dict(id='A', statement='Red wins.', status='contradicted', evidence_ids=['t1'])])
        for _ in range(2):
            g.turn(hypotheses=[dict(id='B', statement='Red wins!', status='tentative', evidence_ids=[])])
        g.turn()
        self.assertFalse(g.policy.experiment.retired)
        g.turn(level_up=True)
        self.assertFalse(g.policy.experiment.refuted)


def setup_rule():
    g = start()
    g.turn()
    g.turn(rule_notes=[dict(rule='Always', replaces=0, basis=['t1'])])
    return g


def challenge(after='t2', target='rule:1'):
    return dict(target=target, after=after, difference='Failed in a different setup')


class Review(unittest.TestCase):
    def test_uncited_opening_claim_requires_independent_evidence_to_resolve(self):
        g = start()
        g.turn(rule_notes=[dict(rule='Guess', replaces=0)])
        g.turn(challenge=challenge('t1'))
        g.turn(rule_notes=[dict(rule='Guess narrowed', replaces=1, basis=['t1'])])
        self.assertIn('review', g.body()['evidence']['rules'][0])
        g.turn(rule_notes=[dict(rule='New observation with a condition', replaces=1, basis=['t1', 't2'])])
        self.assertNotIn('review', g.body()['evidence']['rules'][0])

    def test_unrelated_slot_reuse_severs_links_in_both_orders(self):
        for first in (True, False):
            g = setup_rule()
            g.turn(**({'challenge': challenge()} if first else {}))
            g.turn(rule_notes=[dict(rule='The counter changes.', replaces=1, basis=['t3'])])
            if not first:
                g.turn(thing_note=dict(look='A', does='Cursor moves', basis=['t1']))
                g.turn(challenge=challenge(target='thing:A'))
            rule = g.body()['evidence']['rules'][0]
            self.assertNotIn('review', rule)
            self.assertNotIn('prior_version', rule)

    def test_cosmetic_change_and_self_comparison_cannot_close_dispute(self):
        for after in ('t1', 't2'):
            g = setup_rule()
            g.turn(challenge=challenge(after))
            e = g.body()['evidence']
            refs = ['t1', 't2']
            if after == 't1':
                self.assertTrue(e['review_index']['t1']['reinterpretation_only'])
                self.assertEqual(e['review'][0]['compare'], [])
                refs = ['t1']
            g.turn(rule_notes=[dict(rule='ALWAYS!', replaces=1, basis=refs)])
            self.assertEqual(g.body()['evidence']['rules'][0]['review'], ['t1'])
            g.turn(rule_notes=[dict(rule='Scoped claim', replaces=1, basis=refs)])
            self.assertEqual('review' in g.body()['evidence']['rules'][0], after == 't1')

    def test_new_failure_retains_previous_evidence_and_details_are_event_driven(self):
        g = setup_rule()
        g.turn(challenge=challenge())
        self.assertEqual(g.body()['evidence']['review'][0]['compare'], ['t2'])
        g.turn(challenge=challenge('t3'))
        details = g.body()['evidence']
        self.assertEqual(details['review'][0]['compare'], ['t2', 't3'])
        self.assertEqual(g.body(rejection='try again')['evidence'], details)
        g.turn()
        compact = g.body()['evidence']
        self.assertNotIn('review', compact)
        self.assertEqual(compact['review_index']['t1']['compare'], ['t2', 't3'])
        self.assertEqual(compact['rules'][0]['review'], ['t1'])

    def test_click_mask_is_identical_for_immediate_and_recalled_motion(self):
        g = start()
        board = blank()
        g.now = obs(frames=(board,))
        g.send(dict(fill(g.body()), action=action((4, 21))), frames=(board,))
        frames = []
        for x in range(18, 25):
            f = board.copy()
            f[21, 4] = 3
            f[4:6, x:x+2] = 8
            frames.append(f)
        g.send(dict(fill(g.body()), action=action((6, 23))), frames=(*frames, board))
        immediate = g.body()['evidence']['measured']
        for _ in range(10):
            g.turn()
        history = json.loads(json.dumps(g.policy.history))
        self.assertEqual(json.loads(json.dumps(recall(history, 't2'))), immediate)


class Schema(unittest.TestCase):
    @patch('research.claude_arc_v1.backends.subscription_token', return_value=(None, None))
    def test_fresh_and_lazy_backend_submit_the_same_variant_schema(self, token):
        cfg = W.settings('toy', 100)
        original = policy.response_schema
        calls = []

        def fake_cli(argv, content, env, workdir, limit):
            calls.append(json.loads(argv[argv.index('--json-schema') + 1]))
            reply = fill(json.loads(content), test=comparison())
            return 0, json.dumps(dict(subtype='success', modelUsage={cfg.model: {}}, structured_output=reply)), ''

        def backend(budget):
            return W.ClaudeCodeBackend(cfg, budget, runner=fake_cli, executable='offline', version=(99, 0, 0))

        # Mirrors the continuation helpers, including a backend constructed
        # only once all original requests and saved replies have been verified.
        for resume in (False, True):
            resumed = W.Continued(cfg, [], None)
            with runs.variant(resumed.budget):
                if not resume:
                    resumed.real = backend(resumed.budget)
                agent = run.Policy(cfg)
                req = agent.request(obs())
                if resume:
                    resumed.real = backend(resumed.budget)
                result = resumed.complete(req)
                self.assertEqual(agent.parse(result.content, obs())[1]['learning']['test'], comparison())
                self.assertEqual(policy.response_schema(cfg.stage, replace(cfg)), original(cfg.stage, cfg))
            self.assertIs(policy.response_schema, original)
        self.assertEqual(calls, [json.loads(learning.schema(cfg))] * 2)
        self.assertNotIn('test', json.loads(backend(W.Budget(cfg)).schema)['properties'])
