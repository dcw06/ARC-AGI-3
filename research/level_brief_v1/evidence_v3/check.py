"""Offline synthetic checks of the opt-in build. No game files, accounts or network."""
import json
import sys
import unittest

import numpy as np

from prepare import ROOT, build

TREE = build()
sys.path[:0] = [str(TREE), str(ROOT)]
from research.level_brief_v1 import evidence, learning, rule_checks, whole_games as W
from research.claude_arc_v1 import policy
from tests.test_claude_arc_v1_attempt_plan import fill
from tests.test_layered_learning import start

assert W.ROOT == TREE and rule_checks.LIMIT == 16
print('Testing', TREE, flush=True)


def rule(slot, value, *basis, **kw):
    return dict(rule=value, replaces=slot, **({'basis': list(basis)} if basis else {}), **kw)


def comparison(**changes):
    return dict(dict(earlier='t1', later='t3', at=[1, 12]), **changes)


def challenge(t):
    return dict(target='rule:1', after=f't{t}', difference='The pattern stayed put')


def saved(game):
    return game.body()['evidence']['rules'][0]


def seeded():
    game = start()
    game.turn()
    game.turn()
    game.turn(rule_notes=[rule(0, 'Moved', 't1', 't2', conditions='Alone', explanation='Possibly pushed')])
    return game


class Rules(unittest.TestCase):
    def test_shape_and_limits(self):
        g = seeded()
        cfg = g.policy.config
        schema = learning.reply_schema(cfg)['properties']
        fields = schema['rule_notes']['items']['properties']
        self.assertEqual(schema['rule_notes']['maxItems'], 16)
        self.assertEqual(set(fields['comparison']['required']), {'at', 'earlier', 'later'})
        self.assertEqual(schema['test']['properties']['tests_rule']['maximum'], 16)
        old = policy.response_schema(cfg.stage, cfg)['properties']['rule_notes']
        self.assertEqual(old['maxItems'], 12)
        self.assertNotIn('conditions', old['items']['properties'])
        self.assertEqual(saved(g)['conditions'], 'Alone')
        self.assertEqual(saved(g)['explanation'], 'Possibly pushed')
        for entry in [rule(0, 'x'*300, conditions='Extra'), rule(0, 'a', explanation=False),
                      rule(0, 'a', conditions=' '), rule(0, 'a', extra=1)]:
            with self.assertRaises(ValueError):
                g.turn(rule_notes=[entry])

    def test_comparison_reads_both_frames_and_no_future(self):
        g = seeded()
        old = saved(g)
        for check in [comparison(at=[True, 3]), comparison(later='t4'), comparison(prior=[7, 0]),
                      comparison(earlier='t0'), comparison(later=[])]:
            with self.assertRaises(ValueError):
                g.turn(rule_notes=[rule(1, 'Possibly moved', comparison=check)])
        raw = fill(g.body(), rule_notes=[rule(1, 'Moved once', comparison=comparison())])
        g.policy.parse(json.dumps(raw), g.now)
        self.assertEqual(saved(g), old)
        g.send(raw)
        new = saved(g)
        self.assertEqual(new['basis'], ['t1', 't3'])
        self.assertEqual(new['measured_cell'], comparison(prior=[7, 0], current=[0, 0]))
        self.assertNotIn('conditions', new)
        self.assertNotIn('explanation', new)

    def test_legacy_errors_and_irrelevant_comparisons_stay_deferred(self):
        g = seeded()
        for check in [comparison(at=[0, 0]), comparison(at=[63, 63]),
                      comparison(prior=[7, 7], current=[0, 0]), comparison(later='t2')]:
            g.turn(rule_notes=[rule(1, 'New guess', 't1', 't2', 't3', comparison=check)])
            self.assertEqual(saved(g)['rule'], 'Moved')
            self.assertIn('unsaved_rule_proposals', g.body()['evidence'])
        g.turn(rule_notes=[rule(1, 'Saw motion', 't1', 't3',
                                comparison=comparison(prior=[7, 0], current=[0, 0]))])
        self.assertEqual(saved(g)['rule'], 'Saw motion')

    def test_full_store_keeps_metadata_on_the_right_item(self):
        g = seeded()
        g.turn(rule_notes=[rule(0, str(i)) for i in range(15)])
        g.turn(rule_notes=[rule(0, 'Deferred', 't1', explanation='First'),
                           rule(5, 'Accepted', 't2', explanation='Second')])
        e = g.body()['evidence']
        self.assertEqual(len(e['rules']), 16)
        self.assertEqual(e['rules'][4]['explanation'], 'Second')
        self.assertEqual(e['rules'][4]['basis'], ['t2'])
        self.assertEqual(e['unsaved_rule_proposals'][0]['explanation'], 'First')

    def test_exception_survives_reset_and_queue_eviction(self):
        g = seeded()
        g.turn(challenge=challenge(1))
        self.assertNotIn('reported_exceptions', saved(g))
        g.die(challenge=challenge(3))
        for _ in range(10):
            g.turn()
            ref = 't'+str(len(g.policy.history))
            g.policy.record.flag(ref, [], 'Unrelated warning', [], 'Other')
        self.assertNotIn('review', saved(g))
        self.assertEqual(saved(g)['reported_exceptions'][0]['after'], 't3')
        g.turn(rule_notes=[rule(1, 'Moved!', 't1')])
        self.assertEqual(saved(g)['explanation'], 'Possibly pushed')
        g.turn(rule_notes=[rule(1, 'Moved in one setup', comparison=comparison())])
        self.assertTrue(saved(g)['reported_exceptions'][0]['earlier_version'])

    def test_different_claim_using_same_slot_is_clean(self):
        g = start()
        g.turn()
        g.turn(rule_notes=[rule(0, 'Old', 't1', conditions='Before')])
        g.turn(challenge=challenge(2))
        self.assertTrue(saved(g)['reported_exceptions'])
        g.turn(rule_notes=[rule(1, 'Other', 't3')])
        self.assertNotIn('reported_exceptions', saved(g))
        self.assertNotIn('conditions', saved(g))

    def test_newest_reports_bounded_without_losing_references(self):
        g = seeded()
        for t in range(3, 9):
            g.turn(challenge=challenge(t))
        self.assertEqual(saved(g)['older_reports'], 4)
        self.assertEqual([r['after'] for r in saved(g)['reported_exceptions']], ['t7','t8'])
        self.assertEqual(len(g.policy.record.notes['rule:1'].exceptions), 6)


def trial():
    return dict(fixed='Same starting cells', cases=['first', 'second'], expect='It moves', tests_rule=1,
                plans=[dict(start=[[2, 2, 3]], inputs=[i]) for i in (1, 2)])


def result(t, **changes):
    return dict(dict(case=1, after=f't{t}', result='Stayed still', verdict='contradicts'), **changes)


class Experiments(unittest.TestCase):
    def test_contradiction_has_specific_rule_and_verified_input(self):
        g = seeded()
        g.turn(1, test=trial())
        g.turn(2, test=result(4))
        self.assertEqual(saved(g)['reported_exceptions'][0]['after'], 't4')
        g.turn(test=result(5, case=2, verdict='supports', result='Moved'))
        last = g.body()['evidence']['last_test']
        self.assertTrue(last['completed'])
        self.assertEqual([x['verdict'] for x in last['results']], ['contradicts', 'supports'])

    def test_failed_execution_never_counts_as_disproof(self):
        for invalid in ['setup', 'input']:
            g = seeded()
            plan = trial()
            if invalid == 'setup':
                plan['plans'][0]['start'][0][-1] = 4
            g.turn(3 if invalid == 'input' else 1, test=plan)
            g.turn(test=result(4))
            t = g.body()['evidence']['open_test']
            self.assertEqual(t['remaining'], [1, 2])
            self.assertEqual(t['progress']['execution'], 'mismatch')
            self.assertNotIn('verdict', t['progress'])
            self.assertNotIn('reported_exceptions', saved(g))
            g.turn(test=dict(stop='Cannot repeat'))
            self.assertFalse(g.body()['evidence']['last_test']['completed'])

    def test_mismatched_trial_cannot_return_as_a_rule_challenge(self):
        g = seeded()
        g.turn(3, test=trial())
        g.turn(test=result(4), challenge=challenge(4))
        self.assertEqual(g.body()['evidence']['withheld_challenge']['after'], 't4')
        self.assertNotIn('reported_exceptions', saved(g))
        self.assertNotIn('review', saved(g))
        g.turn(test=dict(stop='Wrong input'))
        g.turn(challenge=challenge(4))
        self.assertNotIn('reported_exceptions', saved(g))
        g.turn(challenge=challenge(5))
        self.assertEqual(saved(g)['reported_exceptions'][0]['after'], 't5')

    def test_pending_unplanned_or_inconclusive_result_cannot_refute(self):
        for kind in ['pending', 'no_plan', 'ambiguous', 'legacy']:
            g = seeded()
            plan = trial()
            report = result(4)
            if kind == 'pending':
                report['status'] = 'in_progress'
            elif kind == 'no_plan':
                del plan['plans']
            elif kind == 'ambiguous':
                report['verdict'] = 'inconclusive'
            else:
                del report['verdict']
            g.turn(1, test=plan)
            g.turn(test=report)
            e = g.body()['evidence']['open_test']
            status = e.get('progress') or e['results'][0]
            self.assertEqual(status.get('verdict', 'inconclusive'), 'inconclusive')
            self.assertNotIn('reported_exceptions', saved(g))

    def test_version_changes_and_failed_parses(self):
        g = seeded()
        for slot in [0, 2, True]:
            with self.assertRaises(ValueError):
                g.turn(test=dict(trial(), tests_rule=slot))
        g.turn(1, test=trial(), rule_notes=[rule(1, 'New rule', comparison=comparison())])
        with self.assertRaises(ValueError):
            g.turn(test=result(4, verdict='proven'))
        self.assertNotIn('reported_exceptions', saved(g))
        g.turn(test=result(4))
        self.assertNotIn('reported_exceptions', saved(g))

    def test_loss_stays_citable_once(self):
        g = seeded()
        g.die(test=trial())
        g.turn(test=result(4))
        self.assertEqual(saved(g)['reported_exceptions'][0]['after'], 't4')
        with self.assertRaises(ValueError):
            g.turn(test=result(4, case=2))


def trace(frames, advance=False):
    return evidence.timeline(dict(transition_id='t2', action={'action_id': 2}, before=dict(frames=frames[:1]),
                                  after=dict(frames=frames[1:]), observed=dict(level_increased=advance)))


class Frames(unittest.TestCase):
    def test_reversion_identity_and_retry(self):
        g = start()
        a = g.now.latest_frame
        b = a.copy()
        b[0, 0] = 2
        g.turn(frames=(b, a))
        t = g.body()['evidence']['frame_changes']
        self.assertTrue(t['returned_to_start'])
        self.assertEqual(t['steps'][1]['changes'], [[2, 0, 1, [0, 0, 0, 0]]])
        self.assertEqual(t, g.body()['evidence']['frame_changes'])
        self.assertIsNone(trace([a, a, a]))
        self.assertIsNone(trace([a, b]))
        self.assertEqual(trace([a, b, a], True)['changed_frames'], 1)
        self.assertEqual(trace([a, b, b[:1]])['steps'][1]['new_shape'], (1, 16))

    def test_long_sequence_and_equal_counts(self):
        a = np.zeros((17, 17), dtype=np.uint8)
        b = a.copy()
        b[1, 2:6] = np.arange(1, 5)
        t = trace([a, b]*50)
        self.assertTrue(t['sampled'])
        self.assertEqual(t['changed_frames'], 99)
        self.assertEqual(len(t['steps']), 8)
        self.assertEqual([t['steps'][i]['frame'] for i in [0, -1]], [1, 99])
        self.assertTrue(all(s['other_cells']==4 for s in t['steps']))

    def test_random_rotations_reflections_and_palette_permutations(self):
        rng = np.random.default_rng(305)
        for _ in range(32):
            height, width = rng.integers(8, 36, size=2)
            a = np.zeros((height, width), np.uint8)
            x, y = rng.integers(1,width-3), rng.integers(1,height-3)
            b = a.copy()
            b[y:y+2, x:x+2] = 1
            c = np.roll(b, 1, axis=1)
            p = rng.permutation(16)
            for k in range(4):
                for flip in (False, True):
                    def transform(arr):
                        r = np.rot90(arr, k)
                        return np.fliplr(r) if flip else r
                    boards = [transform(p[f]) for f in (a,b,c,a)]
                    t = trace(boards)
                    self.assertTrue(t['returned_to_start'])
                    self.assertEqual([v['cells'] for v in t['steps']], [4,4,4])
                    for i, step in enumerate(t['steps']):
                        self.assertEqual(sum(change[2] for change in step['changes']), 4)
                        for old, new, n, box in step['changes']:
                            ys,xs = np.where((boards[i]==old) & (boards[i+1]==new))
                            self.assertEqual(n,len(xs))
                            self.assertEqual(box,(min(xs),min(ys),max(xs),max(ys)))
                    y1,x1 = np.argwhere(boards[1]==p[1])[0]
                    rows = [dict(before={'frames':[u]}, after={'frames':[v]})
                            for u,v in zip(boards,boards[1:])]
                    chk = dict(earlier='t1',later='t2',at=[int(x1),int(y1)])
                    err = rule_checks.compare(rows, ['t1'], ['t1','t2'], chk)
                    self.assertIsNone(err)
                    self.assertEqual(chk['prior'], [int(p[0]),int(p[1])])
                    self.assertEqual(chk['current'], [int(boards[1][y1,x1]),int(boards[2][y1,x1])])


if __name__ == '__main__':
    unittest.main()
