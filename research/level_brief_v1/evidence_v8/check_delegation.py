"""Offline policy, controller, and evidence tests. No model calls."""
from argparse import Namespace
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from prepare import ROOT, build
from delegation_summary import summarize

MODE = 'shadow' if '--shadow' in sys.argv else 'execute'
CYCLES = '--cycles' in sys.argv
for flag in ('--shadow', '--cycles'):
    if flag in sys.argv:
        sys.argv.remove(flag)
TREE = build(delegation=MODE, cycles=CYCLES, with_history=True)
sys.path[:0] = [str(TREE), str(ROOT)]
from research.level_brief_v1 import delegation as D, alternative_runs as runner, whole_games as W
from research.claude_arc_v1 import run, policy
from tests.test_claude_arc_v1_attempt_plan import Game, board, fill, obs
from scripted_actor import Script
from tests.test_claude_arc_v1 import FakeArc
from agent.e1_policy import CompletionResult

assert W.ROOT == TREE and Path(D.__file__).is_relative_to(TREE)


def game(mode='execute', cap=3, compact=False, **kwargs):
    g = Game(replace(W.settings('toy', 100), time_guard=True, **kwargs))
    g.policy = D.Player(g.policy.config, mode=mode, cap=cap, compact=compact)
    return g


def proposal(length=3, **kwargs):
    data = dict(intent='reach marker', mode='execute',
                steps=[dict(t=2, dx=i, dy=0) for i in range(1, length+1)],
                checkpoint=dict(x=3+length, y=12, value=7))
    return {**data, **kwargs}


def ready(**kwargs):
    g = game(**kwargs)
    g.turn()
    g.turn()
    return g


def advance(g, **kwargs):
    choice = g.policy.followup(g.now)
    assert choice
    return g.step(*choice, **kwargs)


class Protocol(unittest.TestCase):
    def test_schema_and_untouched_control(self):
        g = ready()
        cfg = g.policy.config
        base = policy.response_schema(cfg.stage, cfg)
        delegated = json.loads(D.schema(cfg, 5))
        self.assertEqual(delegated['properties'].pop('delegate')['properties']['steps']['maxItems'], 5)
        self.assertEqual(delegated, base)
        self.assertNotIn('delegate', Game(cfg).body()['output_contract'])
        self.assertIs(run.Policy, policy.Policy)

    def test_no_dispatch_from_offer_parse_or_retries(self):
        g = ready()
        old = g.body()
        self.assertEqual(old['evidence']['possible_sequence']['steps'], proposal()['steps'])
        self.assertEqual(old['evidence']['possible_sequence']['example_final_cell'], proposal()['checkpoint'])
        self.assertEqual(old, g.body())
        for _ in range(2):
            g.policy.parse(json.dumps(fill(old, delegate=proposal())), g.now)
            self.assertIsNone(g.policy.followup(g.now))
        with self.assertRaises(ValueError):
            g.send(fill(old, action=7, delegate=proposal()))
        self.assertEqual(len(g.policy.history), 2)
        self.assertEqual(g.body(), old)
        g.turn()
        self.assertIsNone(g.policy.followup(g.now))

    def test_single_action_fallback_for_bad_or_speculative_plans(self):
        for p in (None, 3, [], {}, proposal(1), proposal(4), proposal(script='anything'),
                  proposal(mode='guess'), proposal(checkpoint=dict(x=True,y=2,value=3)),
                  proposal(checkpoint=dict(x=3,y=12,value=7)), proposal(expect_clear=1),
                  proposal(steps=[dict(t=t, dx=1, dy=0) for t in (2, 3)]),
                  proposal(steps=[dict(t=2,dx=1,dy=0)]*2)):
            with self.subTest(p=p):
                g = ready()
                g.send(dict(fill(g.body()), delegate=p))
                self.assertIn('declined', g.policy.history[-1]['delegation'])
                self.assertIsNone(g.policy.followup(g.now))
        g = ready()
        g.turn(action=2, delegate=proposal())
        self.assertEqual(g.policy.history[-1]['action']['action_id'], 2)
        self.assertIsNone(g.policy.plan)

    def test_mismatch_and_transient_motion_end_authority(self):
        for frames in ((board(2),), (board(8),board(3)), (np.rot90(board(3)),)):
            g = ready()
            g.turn(frames=frames, delegate=proposal())
            self.assertIsNone(g.policy.followup(g.now))
            self.assertEqual(g.policy.report['mechanical'], 'mismatch')
            self.assertEqual(g.policy.report['tactical'], 'pending')
        g = ready()
        g.turn(delegate=proposal())
        b = board(4)
        b[0,0] = 1
        advance(g, frames=(b,))
        self.assertEqual(g.policy.report['difference']['cells'], 1)
        self.assertIsNone(g.policy.plan)

    def test_local_moves_commit_once_and_keep_memory(self):
        g = ready(compact=True)
        hypothesis = dict(id='H', statement='Tentative', status='tentative', evidence_ids=['t1'])
        g.turn(delegate=proposal(), hypotheses=[hypothesis])
        self.assertEqual(g.policy.followup(g.now), g.policy.followup(g.now))
        self.assertEqual(g.policy.plan.done, 1)
        advance(g)
        advance(g)
        self.assertEqual((len(g.policy.history),g.policy.recall.count), (5,5))
        self.assertEqual(g.policy.hypotheses, [hypothesis])
        self.assertIsNone(g.policy.followup(g.now))
        ev = g.body()['evidence']
        self.assertEqual(ev['last_delegation']['stop'], 'checkpoint')
        self.assertIsInstance(ev['current']['final_frame'], list)
        self.assertTrue(any('verified step' in str(e['after']['final_frame']) for e in ev['history']))
        self.assertIn('frames', g.policy.history[-1]['after'])
        self.assertEqual([r['delegation']['local'] for r in g.policy.history], [False]*3+[True]*2)

    def test_strategy_and_motion_are_independent(self):
        g = ready(compact=True)
        g.turn(delegate=proposal(2, expect_clear=True))
        advance(g)
        r = g.policy.report
        self.assertEqual((r['mechanical'],r['tactical'],r['strategic']),
                         ('matched','reached','expected clear absent'))
        self.assertTrue(g.policy.examples.failed)
        self.assertNotIn('verified step', str(g.body()['evidence']['history']))

    def test_shadow_does_not_reveal_pending_steps_or_act(self):
        for other in (1,2):
            g = ready(mode='shadow')
            g.turn(delegate=proposal(2))
            self.assertIsNone(g.policy.followup(g.now))
            self.assertNotIn('possible_sequence', g.body()['evidence'])
            self.assertNotIn('last_delegation', g.body()['evidence'])
            g.turn(action=other)
            self.assertEqual(g.policy.report['stop'], 'checkpoint' if other == 1 else 'different decision')
            self.assertFalse(any(r['delegation']['local'] for r in g.policy.history))

    def test_game_over_level_and_reset_clear_authority(self):
        for end in ('loss', 'clear'):
            g = ready()
            g.turn(delegate=proposal())
            if end == 'loss':
                advance(g, result='GAME_OVER')
                g.reset()
            else:
                advance(g, level_up=True)
                self.assertEqual(g.policy.report['strategic'], 'cleared')
            self.assertFalse(g.policy.examples.steps)
            self.assertIsNone(g.policy.followup(g.now))
            self.assertIn('review', g.body()['evidence']['memory'])

    def test_review_budget_and_changed_prerequisites_interrupt(self):
        g = ready(max_actions_per_game=3)
        g.turn(delegate=proposal())
        self.assertEqual(g.policy.report['stop'], 'budget')
        for change in (dict(available_actions=(2,)), dict(full_reset=True), dict(frames=(board(4),))):
            g = ready()
            g.turn(delegate=proposal())
            self.assertIsNone(g.policy.followup(replace(g.now, **change)))
            self.assertIsNone(g.policy.plan)
        g = ready()
        g.turn(delegate=proposal())
        g.policy.recall.conflict = dict(kind='different outcomes')
        self.assertIsNone(g.policy.followup(g.now))
        self.assertEqual(g.body()['evidence']['memory']['review']['kind'], 'different outcomes')

    def test_prefix_and_independent_games(self):
        g = game(late_switches_from=2)
        self.assertNotIn('delegate',g.body()['output_contract'])
        g.turn()
        g.turn()
        self.assertFalse(g.policy.examples.steps)
        self.assertIn('delegate', g.body()['output_contract'])
        self.assertNotIn('possible_sequence', g.body()['evidence'])
        g = ready()
        first = g.body()
        g.now = replace(g.now, game_id='unseen-id')
        self.assertEqual(g.body(), first)
        self.assertFalse(game().policy.examples.steps)

    def test_transformed_boards(self):
        for rotation in range(4):
            for palette in (np.arange(16, dtype=np.uint8), np.arange(15,-1,-1,dtype=np.uint8)):
                def frame(i):
                    return palette[np.rot90(board(i),rotation)].copy()
                g = game()
                g.now = obs(frames=(frame(0),))
                for i in (1,2):
                    g.turn(frames=(frame(i),))
                steps = g.body()['evidence']['possible_sequence']['steps']
                y,x = map(int, np.argwhere(frame(5) == palette[7])[0])
                g.turn(frames=(frame(3),), delegate=proposal(steps=steps,checkpoint=dict(
                    x=x,y=y,value=int(palette[7]))))
                for i in (4,5):
                    advance(g, frames=(frame(i),))
                self.assertEqual(g.policy.report['stop'],'checkpoint')

    def test_clicks_and_animation_replay(self):
        g = game()
        g.turn(6,frames=(board(8),board(1)))
        g.turn(2)
        g.turn(1,frames=(board(0),))
        steps = g.body()['evidence']['possible_sequence']['steps']
        p = proposal(steps=steps,checkpoint=dict(x=3,y=12,value=7))
        with self.assertRaisesRegex(ValueError, 'first action'):
            D.compile_plan(g.policy.examples, D.state(g.now), (6,3,2), p, 3, 4)
        g.turn(6, frames=(board(8),board(1)),delegate=p)
        self.assertEqual(g.policy.followup(g.now)[0].action_id, 2)
        advance(g,frames=(board(2),))
        self.assertEqual(g.policy.report['stop'],'checkpoint')

    def test_conflicting_examples_and_loss_of_support(self):
        g = ready()
        memory = g.policy.examples
        first = memory.steps[1]
        self.assertTrue(memory.suggest(D.state(g.now), 2, 3))
        memory.record(replace(first, example=3, end=first.start))
        with self.assertRaisesRegex(ValueError, 'distinct locations'):
            memory.predict(D.state(g.now), dict(t=2,dx=1,dy=0))
        with self.assertRaisesRegex(ValueError, 'disputed'):
            memory.predict(first.start, dict(t=1,dx=0,dy=0))

    def test_translated_click_requires_observed_relative_coordinates(self):
        g = game()
        for i in (1,2):
            reply = fill(g.body(), action=6)
            reply['action']['action_data'] = dict(x=i+1,y=12)
            g.send(reply)
        reply = fill(g.body(), action=6, delegate=proposal(2))
        reply['action']['action_data'] = dict(x=4,y=12)
        g.send(reply)
        step, _ = g.policy.followup(g.now)
        self.assertEqual((step.action_id,dict(step.action_data)), (6,dict(x=5,y=12)))
        advance(g)
        self.assertEqual(g.policy.recall.clicked, {(i,12) for i in range(2,6)})

    def test_repeated_missing_consequence_cannot_be_approved_by_rewording(self):
        g = ready()
        memory = g.policy.examples
        start = D.state(g.now)
        g.turn(delegate=proposal(2,expect_clear=True))
        advance(g)
        with self.assertRaisesRegex(ValueError, 'repeated failed'):
            D.compile_plan(memory, start, (1,), proposal(2,intent='new phrasing'), 3, 6)


class Controller(unittest.TestCase):
    def test_runner_and_audit(self):
        class Actor(Script):
            def complete(self, request):
                value = super().complete(request)
                if len(self.turns) != 3:
                    return value
                return CompletionResult(json.dumps(dict(json.loads(value.content),delegate=proposal())),0,0,0)

        class Moving(FakeArc):
            def bootstrap(self, game):
                return SimpleNamespace(game_id=game, observation=replace(obs(0),game_id=game))
            def dispatch(self, client, decision):
                self.actions.append(decision)
                client.observation = replace(obs(len(self.actions)),game_id=client.game_id)
                return client.observation

        args = Namespace(game='sc25',card=1,level=None,through_level=None,from_opening=False,actions=6,control=False)
        actor = Actor(W.settings('toy', 6), [1]*6)
        with tempfile.TemporaryDirectory() as tmp, patch.object(W.L,'RUNS',Path(tmp)), \
                patch.object(W.L,'LocalGame',side_effect=lambda game: Moving((game,))), \
                patch.object(W,'ClaudeCodeBackend',return_value=actor), redirect_stdout(StringIO()):
            runner.play(args)
            log = list(runner.events(next(Path(tmp).iterdir())))
        self.assertEqual(len(actor.turns), 6 if MODE=='shadow' else 4)
        self.assertIn('delegate', json.loads(actor.schema)['properties'])
        trace = [e['delegation'] for e in log if e['kind']=='transition']
        self.assertEqual(len(trace),6)
        self.assertEqual(trace[4]['stop'],'checkpoint')
        self.assertEqual(sum(e['local'] for e in trace), 0 if MODE=='shadow' else 2)
        self.assertIs(run.Policy, policy.Policy)
        stats = summarize(log)
        self.assertEqual(stats['fresh']['moves'], 6)
        self.assertEqual(stats['fresh']['calls'], len(actor.turns))
        self.assertEqual(stats['fresh']['same_input_and_effect'], 2)
        self.assertEqual(stats['fresh']['truncated_plans'], 0)
        self.assertEqual(stats['stops'], {'checkpoint':1})

    def test_restored_opening_and_control(self):
        if not (W.REPORT / 'data/scorecard_replay_manifest.json').exists():
            self.skipTest('Needs the private archive')
        row = next(r for r in runner.card(1) if r['game'].startswith('sc25-'))
        if not (ROOT/row['source']/'events.jsonl').exists():
            self.skipTest('Needs the private archive')
        start = row['level_actions'][0]
        for control in (True, False):
            args = Namespace(game='sc25',card=1,level=2,through_level=None,from_opening=True,
                             actions=1,control=control)
            actor = Script(W.settings(row['game'], start+1), [1])
            with tempfile.TemporaryDirectory() as tmp, patch.object(W.L,'RUNS',Path(tmp)), \
                    patch.object(W,'ClaudeCodeBackend',return_value=actor), redirect_stdout(StringIO()):
                runner.play(args)
                log = list(runner.events(next(Path(tmp).iterdir())))
            self.assertEqual(len(actor.turns), 1)
            self.assertEqual('delegate' in actor.turns[0]['output_contract'], not control)
            self.assertNotIn('possible_sequence', actor.turns[0]['evidence'])
            self.assertEqual(summarize(log)['fresh']['calls'],1)
            self.assertEqual(summarize(log)['fresh']['moves'],1)


if __name__ == '__main__':
    unittest.main()
