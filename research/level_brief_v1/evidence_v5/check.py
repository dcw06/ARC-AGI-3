"""Synthetic, model-free tests for the conditional reminders."""
from copy import deepcopy
import json
import sys
import unittest
import numpy as np
from prepare import build, ROOT

TREE = build()
sys.path[:0] = [str(TREE), str(ROOT)]
from research.level_brief_v1 import decision_checks as dc, whole_games as W
from tests.test_layered_learning import start
from tests.test_claude_arc_v1_attempt_plan import obs, fill

assert W.ROOT == TREE and dc.__file__.startswith(str(TREE))
print('Testing', TREE.name, flush=True)


def screen(seed):
    board = np.zeros((24,32),np.uint8)
    board[9:12,11:13] = seed % 13 + 1
    board[13,17] = seed // 13 + 1
    return board


def evidence(game):
    return game.body()['evidence']


def check(game):
    return evidence(game).get('decision_check', {})


def guess(tag, *refs):
    return dict(id=tag, statement='Predict a change in the cluster.', status='tentative', evidence_ids=list(refs))


def play(game, n, **kwargs):
    game.turn(frames=(screen(n),), **kwargs)


def cited_game():
    game = start()
    game.now = obs(frames=(screen(0),))
    play(game,1)
    play(game,2, rule_notes=[dict(rule='Growth under some conditions', replaces=0, basis=['t1'])],
         hypotheses=[guess('A','t1')])
    return game


class Reports(unittest.TestCase):
    def test_independent_observation_can_break_citation_spacing(self):
        g = cited_game()
        window = g.policy.checks.visits.window
        self.assertEqual(check(g)['compare_rules'][0]['observed'],['t1'])
        for n in range(1,window):
            play(g,n+2,hypotheses=[guess('A','t1')])
            self.assertNotIn('compare_rules',check(g))
        play(g,window+2,hypotheses=[guess('A','t1')])
        self.assertIn('compare_rules',check(g))
        play(g,0,hypotheses=[guess('A','t1')])
        self.assertEqual(check(g)['compare_rules'][0]['reason'],['similar start'])
        play(g,21,hypotheses=[guess('B','t1')])
        self.assertEqual(check(g)['compare_rules'][0]['reason'],['shared citation'])

    def test_capture_old_version_on_commit_and_recall_by_citation(self):
        g = cited_game()
        contract = g.body()['output_contract']
        self.assertIn('required starting condition',contract['thing_check'])
        c = dict(target='hypothesis:A',after='t2',difference='No change despite earlier trial.')
        before = g.body()
        answer = fill(before,challenge=c)
        g.policy.parse(json.dumps(answer),g.now)
        self.assertFalse(g.policy.checks.reports)
        self.assertEqual(g.body(),before)
        g.send(answer,frames=(screen(3),))
        self.assertEqual(len(g.policy.checks.reports),1)
        for n in range(4,16):
            play(g,n)
            g.policy.record.flag('t'+str(n), [], 'Other', [], 'Unrelated')
        self.assertNotIn('reported_difference',check(g))
        play(g,16,hypotheses=[guess('B','t1')])
        shown = check(g)['reported_difference']
        self.assertEqual(shown['difference'],c['difference'])
        self.assertEqual(shown['earlier_claim'],guess('A')['statement'])
        self.assertEqual(evidence(g)['rules'][0]['related_report'],'t3')
        self.assertNotIn('reported_exceptions',evidence(g)['rules'][0])
        play(g,17,rule_notes=[dict(rule='New use',replaces=1,basis=['t16'])],
             hypotheses=[guess('B','t1')])
        self.assertNotIn('related_report',evidence(g)['rules'][0])
        self.assertNotIn('reported_difference',check(start()))

    def test_same_source_and_direct_rule_are_not_indirect_exceptions(self):
        for target,ref in [('hypothesis:A','t1'),('rule:1','t2')]:
            g = cited_game()
            play(g,3,challenge=dict(target=target,after=ref,difference='Conflicting outcome'))
            self.assertFalse(g.policy.checks.reports)
            if target=='rule:1':
                self.assertIn('reported_exceptions',evidence(g)['rules'][0])

    def test_full_draft_recalled_on_return_then_removed_after_revision(self):
        g = start()
        g.now = obs(frames=(screen(0),))
        play(g,1,rule_notes=[dict(rule=f'Entry {i}',replaces=0) for i in range(16)])
        play(g,2,rule_notes=[dict(rule='Possible condition',replaces=0,basis=['t1'])])
        self.assertNotIn('unsaved_observation',check(g))
        for n in range(3,8):
            play(g,n)
        self.assertNotIn('unsaved_observation',check(g))
        play(g,0)
        draft = check(g)['unsaved_observation']
        self.assertEqual(draft['proposed_at'],'t2')
        self.assertEqual(draft['reason'],['similar start'])
        self.assertEqual(len(g.policy.rules),16)
        self.assertNotIn(draft['rule'],[r['rule'] for r in g.policy.rules])
        play(g,9, rule_notes=[dict(rule='Revised interpretation',replaces=4,basis=['t1'])])
        self.assertFalse(g.policy.checks.drafts)

    def test_ineligible_replacement_and_unverified_challenge(self):
        g = start()
        play(g,1)
        play(g,2)
        play(g,3,rule_notes=[dict(rule='Saved',replaces=0,basis=['t1','t2'])])
        play(g,4,rule_notes=[dict(rule='Invalid replacement',replaces=1,basis=['t3'])])
        self.assertIn('unsaved_rule_proposals',evidence(g))
        self.assertFalse(g.policy.checks.drafts)
        h = dc.Checks(2)
        c = dict(target='hypothesis:Z',after='t3',difference='Unverified')
        note = g.policy.record.notes['rule:1']
        h.observe(5,1,obs(1),obs(2),False,dict(challenge=c),note,{'reason':'withheld'},[])
        self.assertFalse(h.reports)

    def test_gesture_prefix_order_and_reset(self):
        for keys, expected in [([(2,9),(7,8)],True), ([(7,8),(2,9)],False),
                                ([(2,9),0,(7,8)],False), ([(2,9),(2,9)],False)]:
            h = dc.Checks(4)
            for n,k in enumerate([(2,9),(7,8),(9,10),0,*keys],1):
                h.observe(n,k,obs(n),obs(n+1),False,{},None,None,[])
            body = dict(evidence={'rules':[dict(number=1,basis=['t3'])]},procedure=[],output_contract={})
            h.prompt(body,screen(19))
            self.assertEqual('compare_rules' in body['evidence'].get('decision_check',{}),expected)

    def test_level_clears_board_context_preserves_cited_draft(self):
        g = start()
        play(g,1,rule_notes=[dict(rule=f'Entry {i}',replaces=0) for i in range(16)])
        play(g,2,rule_notes=[dict(rule='No citation',replaces=0),
                             dict(rule='May transfer',replaces=0,basis=['t1'])])
        for i in range(3,7):
            play(g,i)
        play(g,7,level_up=True)
        self.assertEqual(check(g)['unsaved_observation']['reason'],['level change'])
        self.assertFalse(g.policy.checks.visits.steps)
        self.assertEqual(len(g.policy.checks.drafts),1)


class RepeatContexts(unittest.TestCase):
    def test_outcome_disagreement_keeps_both_paths_and_allows_replay(self):
        g = start()
        g.now = obs(frames=(screen(0),))
        for i in (1,0,2,0):
            play(g,i,action=2)
        v = check(g)['visits']
        self.assertTrue(v['same_input_different_ends'])
        self.assertEqual({x['at'] for x in v['earlier_choices']},{'t1','t3'})
        self.assertTrue(all(x['identical_start'] for x in v['earlier_choices']))
        before = deepcopy(g.body())
        g.policy.parse(json.dumps(fill(before,action=2)),g.now)
        self.assertEqual(g.body(),before)
        play(g,1,action=2)
        self.assertFalse(check(g)['visits']['last_input_again']['same_visible_end'])

    def test_reset_is_context_and_loss_is_an_outcome(self):
        mem = dc.Visits(4)
        a,b = screen(1),screen(2)
        mem.observe(1,3,a,b,'GAME_OVER',())
        mem.observe(2,0,b,a,'NOT_FINISHED',(3,))
        facts = mem.describe(a,mem.matching(a),())
        self.assertTrue(facts['earlier_choices'][0]['across_reset'])
        self.assertEqual(facts['earlier_choices'][0]['end'],'GAME_OVER')
        self.assertEqual(len(mem.steps),1)
        mem.observe(3,3,a,b,'NOT_FINISHED',())
        facts = mem.describe(b,mem.matching(b),(3,))
        self.assertFalse(facts['last_input_again']['same_visible_end'])

    def test_clicked_locations_are_distinct_and_input_history_is_visible(self):
        mem = dc.Visits(4)
        a,b,c = screen(1),screen(2),screen(3)
        mem.observe(1,(0,1),a,b,'NOT_FINISHED',(1,))
        mem.observe(2,(1,0),a,c,'NOT_FINISHED',(2,))
        data = mem.describe(a,mem.matching(a),(3,))
        self.assertNotIn('same_input_different_ends',data)
        self.assertNotIn('last_input_again',data)
        self.assertEqual([v['prior_inputs'] for v in data['earlier_choices']],[(2,),(1,)])

    def test_meter_sweeps_reindex_across_symmetry_and_invalidate_on_extra_change(self):
        rng = np.random.default_rng(197)
        for rot in range(4):
            for flip in (False,True):
                palette = rng.permutation(16).astype(np.uint8)
                def render(frame):
                    x = palette[np.rot90(frame,rot)]
                    return np.fliplr(x) if flip else x
                mem = dc.Visits(6)
                a = screen(0)
                original = render(a)
                n = 0
                for color in (4,8,3):
                    for x in range(a.shape[1]):
                        n += 1
                        b = a.copy()
                        b[0,x] = color
                        mem.observe(n,2,render(a),render(b),'NOT_FINISHED',(2,))
                        a = b
                self.assertEqual(len(mem.matching(original)),n)
                self.assertFalse(mem.describe(render(a),mem.matching(render(a)),(2,))
                                 ['earlier_choices'][0]['identical_start'])
                b = a.copy()
                b[0,13] = 9
                mem.observe(n+1,2,render(a),render(b),'NOT_FINISHED',(2,))
                self.assertFalse(mem.mask.any())
                self.assertEqual(len(mem.matching(original)),1)

    def test_interior_motion_is_not_masked(self):
        mem = dc.Visits(6)
        a = screen(1)
        for i in range(9):
            b = a.copy()
            b[7,i] = 8
            mem.observe(i+1,1,a,b,'NOT_FINISHED',())
            a = b
        self.assertFalse(mem.mask.any())
        self.assertFalse(mem.matching(a))


if __name__=='__main__':
    unittest.main()
