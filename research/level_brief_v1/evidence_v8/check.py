"""V8 behavior and controller tests. No real model backend."""
from argparse import Namespace
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from prepare import ROOT, build

CYCLES = '--cycles' in sys.argv
if CYCLES:
    sys.argv.remove('--cycles')
TREE = build(with_history=True, cycles=CYCLES)
sys.path[:0] = [str(TREE), str(ROOT)]
from research.claude_arc_v1 import policy, run
from research.level_brief_v1 import alternative_runs as runner, whole_games as W, v8
from tests.test_claude_arc_v1 import FakeArc
from tests.test_claude_arc_v1_attempt_plan import Game, board, fill, obs
from scripted_actor import Script

assert W.ROOT == TREE and Path(v8.__file__).is_relative_to(TREE)


def game(**changes):
    cfg = replace(W.settings('toy', 500), time_guard=True, **changes)
    g = Game(cfg)
    g.policy = v8.Player(cfg)
    return g


def memory(g):
    return g.body()['evidence']['memory']


def notes(n):
    return [dict(rule=f'claim {i}', replaces=0) for i in range(n)]


class Claims(unittest.TestCase):
    def test_empty_game_and_independent_control(self):
        g = game()
        self.assertEqual(memory(g), {'free_rule_slots': 12})
        self.assertNotIn('game_id', g.body()['evidence']['current'])
        a = g.body()
        g.now = replace(g.now, game_id='renamed')
        self.assertEqual(a, g.body())
        self.assertIs(run.Policy, policy.Policy)
        self.assertNotIn('memory', Game(W.settings('toy', 100)).body()['evidence'])

    def test_defer_after_acknowledgement_only_and_allow_replacement(self):
        g = game()
        g.turn(rule_notes=notes(11))
        additions = [dict(rule='fits', replaces=0), dict(rule='extra', replaces=0),
                     dict(rule='revision', replaces=3)]
        reply = fill(g.body(), rule_notes=additions)
        for _ in range(2):
            g.policy.parse(json.dumps(reply), g.now)
            self.assertEqual(memory(g), {'free_rule_slots': 1})
        with self.assertRaises(ValueError):
            g.send(dict(reply, action={'action_id': 7, 'action_data': {}}))
        self.assertEqual(memory(g), {'free_rule_slots': 1})
        g.send(reply)
        self.assertEqual(memory(g)['unverified_draft']['text'], 'extra')
        self.assertEqual(g.policy.rules[2]['rule'], 'revision')
        self.assertEqual(g.policy.rules[-1]['rule'], 'fits')
        g.turn(rule_notes=[dict(rule='extra', replaces=2)])
        self.assertNotIn('unverified_draft', memory(g))
        self.assertEqual(len(g.policy.rules), 12)

    def test_control_and_restored_prefix_still_reject_overflow(self):
        for g in [Game(W.settings('toy', 100)), game(late_switches_from=2)]:
            g.turn(rule_notes=notes(12))
            with self.assertRaisesRegex(ValueError, 'at most 12 rules'):
                g.turn(rule_notes=notes(1))
            self.assertNotIn('memory', g.body()['evidence'])

    def test_overflow_does_not_hide_malformed_updates(self):
        g = game()
        g.turn(rule_notes=notes(12))
        for bad in [[dict(rule='', replaces=0)], [dict(rule='bad', replaces=13)],
                    [dict(rule='same', replaces=1)]*2, notes(13)]:
            with self.assertRaises(ValueError):
                g.turn(rule_notes=bad)
        self.assertFalse(g.policy.pending)
        self.assertEqual(len(g.policy.history), 1)

    def test_unsaved_draft_expires_without_changing_the_rules(self):
        g = game()
        g.turn(rule_notes=notes(12))
        g.turn(rule_notes=[dict(rule='draft', replaces=0)])
        stored = list(g.policy.rules)
        for _ in range(g.policy.config.history_limit):
            self.assertEqual(memory(g)['unverified_draft']['text'], 'draft')
            g.turn()
        self.assertNotIn('unverified_draft', memory(g))
        self.assertEqual(stored, g.policy.rules)

    def test_new_feature_is_a_hypothesis(self):
        g = game()
        g.turn(level_up=True)
        p = ' '.join(g.body()['procedure'])
        self.assertIn('incidental', p)
        self.assertNotIn('completing it depends on it', p)
        self.assertNotIn('same kind of object', p)
        self.assertIn('level_brief', g.body()['output_contract'])

    def test_reset_keeps_one_observed_example_and_clears_attempt(self):
        g = game()
        g.turn(2)
        h = dict(id='H', statement='Maybe useful', status='supported_locally', evidence_ids=['t1'])
        g.die(action=1, hypotheses=[h])
        r = memory(g)['review']
        self.assertEqual((r['kind'],r['previously_cited_example']['at'],r['last']['at']),('reset','t1','t2'))
        self.assertIsNone(g.policy.recall.cited)
        self.assertEqual(g.policy.recall.count, 0)
        g.turn(level_up=True)
        self.assertFalse(g.policy.recall.index)
        self.assertEqual(memory(g)['review']['kind'], 'level completed')
        self.assertNotIn('raw_change', memory(g)['review']['last'])
        self.assertNotIn('previously_cited_example', memory(g)['review'])
        self.assertFalse(game().policy.recall.moves)


class Decisions(unittest.TestCase):
    def test_same_input_with_hidden_effect_is_a_question(self):
        g = game()
        g.turn(1, frames=(board(1),))
        g.turn(2, frames=(board(0),))
        g.turn(1, frames=(board(2),))
        r = memory(g)['review']
        self.assertEqual((r['kind'], r['earlier']['at'], r['latest']['at']), ('different outcomes','t1','t3'))
        self.assertEqual(memory(g),g.body(rejection='invalid')['evidence']['memory'])
        g.turn(1)  # deliberate repeats remain legal

    def test_clicks_do_not_alias_and_animation_is_not_a_click(self):
        g = game()
        g.turn(6, frames=(board(1),board(0)))
        self.assertEqual(g.policy.recall.clicked, {(2,2)})
        self.assertIn('first_intermediate_change',g.policy.recall.recent[-1].facts)
        things = {'looks': [{'instances': [{'at': [2, 2, 3, 3]}, {'at': [8, 8, 9, 9]}]}]}
        check = g.policy.recall.coverage(things, g.now.latest_frame)
        self.assertEqual(check['examples'], [[8,8,9,9]])
        other = fill(g.body(),6)
        other['action']['action_data'] = dict(x=8,y=8)
        g.send(other,frames=(board(2),))
        self.assertIsNone(g.policy.recall.conflict)
        g.turn(level_up=True)
        self.assertFalse(g.policy.recall.clicked)

    def test_previous_loss_with_survival_is_never_a_veto(self):
        g = game()
        g.turn(1, frames=(board(1),))
        g.turn(2, frames=(board(0),))
        g.die(action=1)
        self.assertEqual(memory(g)['review']['kind'], 'reset')
        g.turn(2, frames=(board(0),))
        review = memory(g)['review']
        self.assertEqual((review['loss']['at'],review['survived']['at']),('t3','t1'))
        g.turn(1)

    def test_moving_line_keeps_every_cell_in_visit_key(self):
        for height in (1,3):
            for rotation in range(4):
                g=game()
                def picture(n):
                    b=np.zeros((64,64),np.uint8)
                    b[22:22+height,18:34]=2
                    b[22:22+height,18:18+n]=9
                    return np.rot90(b,rotation).copy()
                g.now=obs(frames=(picture(0),))
                for i,n in enumerate([1,3,4,6,7,9,8]):
                    g.turn(1+i%2, frames=(picture(n),))
                    self.assertNotIn('review', memory(g))
                    self.assertGreater(g.policy.recall.recent[-1].facts['raw_change']['cells'],0)
                    case = g.body()['evidence'].get('no_effect_case')
                    if case:
                        self.assertIsInstance(case['board'],list)
                        self.assertTrue(all(v['cells'] for v in case['raw_changes'].values()))
                self.assertEqual(len(g.policy.recall.index),7)

    def test_only_the_recurring_board_needs_a_check(self):
        for loop in [True,False]:
            g=game()
            times=[]
            for i in range(1,35):
                b = board(i%2) if loop else board(i)
                if not loop:
                    b[1,1:i//10+1]=2
                g.turn(frames=(b,))
                if 'review' in memory(g):
                    times.append(i)
            if loop:
                self.assertTrue(times)
                self.assertTrue(all(b-a>=g.policy.config.history_limit for a,b in zip(times,times[1:])))
            else:
                self.assertFalse(times)

    def test_tentative_claim_needs_a_test_only_when_unchanged(self):
        for refresh in (False, True):
            g = game()
            for i in range(1, g.policy.config.history_limit + 2):
                hypothesis = dict(id='H', statement='May open the way', status='tentative',
                                  evidence_ids=[f'o{i-1}' if refresh else 'o0'])
                g.turn(hypotheses=[hypothesis])
            if refresh:
                self.assertNotIn('review', memory(g))
            else:
                review = memory(g)['review']
                self.assertEqual(review['kind'], 'reconsider')
                self.assertEqual(review['unchanged_hypothesis'], 'H')

    def test_large_omitted_regions_are_visible_without_assuming_their_roles(self):
        for size in (127, 128):
            g = game()
            b = np.zeros((64, 64), np.uint8)
            b[18:26, 18:34] = 4
            if size == 127:
                b[18, 18] = 0
            g.now = obs(frames=(b,))
            g.turn(frames=(b,))
            g.turn(frames=(b,))
            ev = g.body()['evidence']
            candidates = ev['memory']['clicks_this_level']['unlisted_regions_may_be_background']
            listed = ev.get('things', {}).get('looks', [])
            self.assertIn(size, [r['cells'] for r in listed + candidates])

    def test_same_evidence_under_palette_and_orientation_changes(self):
        palette=np.random.default_rng(19).permutation(16).astype(np.uint8)
        for rotate in range(4):
            g=game()
            def frame(i):
                return palette[np.rot90(board(i),rotate)]
            g.now=obs(frames=(frame(0),))
            for i in (1,0,1,0):
                g.turn(frames=(frame(i),))
            r=memory(g)['review']
            self.assertEqual(r['kind'],'return')
            self.assertEqual(r['visits'],2)
            self.assertEqual(r['earlier_choices'][0]['at'],'t3')


class Controller(unittest.TestCase):
    def test_build_and_caps(self):
        self.assertEqual(runner.check()['arm'], 'evidence-v8-cycles' if CYCLES else 'evidence-v8')
        self.assertEqual(sum(W.CAPS.values()),17500)
        self.assertEqual(v8.base.RULE_LIMIT,12)

    def test_scoped_controller_restored_after_failure(self):
        cfg=replace(W.settings('toy',100),time_guard=True)
        with self.assertRaisesRegex(ValueError, 'stop'):
            with runner.variant(W.Budget(cfg)):
                self.assertIs(run.Policy, v8.Player)
                raise ValueError('stop')
        self.assertIs(run.Policy,policy.Policy)

    def test_timeout_retry_preserves_memory_and_allowance(self):
        class Slow(Script):
            def complete(self, request, effort=None):
                if not hasattr(self,'before'):
                    self.before=json.loads(request['messages'][1]['content'])
                    raise run.TransportFailure(run.DEADLINE+' test')
                self.retry_effort=effort
                return super().complete(request)

        args=Namespace(game='sc25',card=2,level=None,through_level=None,from_opening=False,actions=1,control=False)
        actors=[]
        def offline(cfg,budget):
            actors.append(Slow(cfg,[1]))
            return actors[-1]
        real_evaluate=run.evaluate
        with tempfile.TemporaryDirectory() as temp, patch.object(W.L,'RUNS',Path(temp)), \
                patch.object(W.L,'LocalGame',side_effect=lambda game: FakeArc((game,))), \
                patch.object(W,'ClaudeCodeBackend',side_effect=offline), redirect_stdout(StringIO()), \
                patch.object(run,'evaluate',side_effect=lambda *a:real_evaluate(*a,sleep=lambda _:None)):
            runner.play(args)
            log=list(runner.events(next(Path(temp).iterdir())))
        self.assertEqual(sum(e['kind']=='transition' for e in log),1)
        actor,=actors
        self.assertEqual(actor.retry_effort,policy.lower_effort('high',1))
        self.assertIn('previous_reply_lost',actor.turns[0])
        self.assertEqual(actor.before['evidence'],actor.turns[0]['evidence'])

    def test_both_cards_restore_only_prior_levels(self):
        if not (W.REPORT / 'data/scorecard_replay_manifest_second_run.json').exists():
            self.skipTest('Requires the November manifests')
        for card,code,level in [(1,'sc25',4),(2,'sk48',4)]:
            row=next(r for r in runner.card(card) if r['game'].startswith(code+'-'))
            start=sum(row['level_actions'][:level-1])
            if not (ROOT/row['source']/'events.jsonl').exists():
                self.skipTest('Requires the private November logs')
            first=next(e['action'] for e in runner.events(row['source']) if e['kind']=='transition'
                       and e['before']['levels_completed']==level-1)
            key=first['action_id']
            if key==6:
                key=tuple(first['action_data'][k] for k in ('x','y'))
            for control in (False,True):
                with self.subTest(card=card,control=control), tempfile.TemporaryDirectory() as temp:
                    args=Namespace(game=code,card=card,level=level,through_level=None,from_opening=True,
                                   actions=1,control=control)
                    actor=Script(W.settings(row['game'],start+1),[key])
                    with patch.object(W.L,'RUNS',Path(temp)), patch.object(W,'ClaudeCodeBackend',return_value=actor), \
                            redirect_stdout(StringIO()):
                        runner.play(args)
                    self.assertEqual(len(actor.turns),1)
                    self.assertEqual('memory' in actor.turns[0]['evidence'],not control)
                    log=list(runner.events(next(Path(temp).iterdir())))
                    self.assertEqual(sum(e['kind']=='transition' for e in log),start+1)


if __name__=='__main__':
    unittest.main()
