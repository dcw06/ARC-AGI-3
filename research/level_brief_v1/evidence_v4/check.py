"""Invented board tests for measured comparisons. No recorded games or provider calls."""
import json
import sys
import unittest
import numpy as np

from prepare import ROOT, build
TREE = build()
sys.path[:0] = [str(TREE), str(ROOT)]
from research.level_brief_v1 import rule_cases as cases, whole_games as W
from research.level_brief_v1.interactions import InteractionMemory, Trial
from tests.test_layered_alternatives import action
from tests.test_layered_learning import start
from tests.test_claude_arc_v1_attempt_plan import fill, obs

assert W.ROOT == TREE and cases.__file__.startswith(str(TREE))
print('Testing',TREE.name,flush=True)


def scene(patch, x, y):
    a = np.zeros((36, 48), np.uint8)
    h,w = patch.shape
    a[y:y+h,x:x+w] = patch
    return a


def distant(start=6, end=32):
    a = scene(np.array([[7,7,8],[8,7,7]],np.uint8),end,17)
    a[17:19,start-1:start+1] = [3,4]
    frames = []
    for x in (start,start+3,end-1):
        frame = a.copy()
        frame[17:19,x] = 6
        frames.append(frame)
    b = a.copy()
    b[17:19,end:end+3] = 0
    return a, (*frames,b)


def views():
    rng = np.random.default_rng(7741)
    for _ in range(8):
        palette = rng.permutation(16).astype(np.uint8)
        for turn in range(4):
            for flip in (False,True):
                def transform(a):
                    z = np.rot90(a,turn)
                    return np.fliplr(z) if flip else z
                def point(p):
                    m = np.zeros((36,48),bool)
                    m[p[1],p[0]] = True
                    y,x = np.argwhere(transform(m))[0]
                    return int(x),int(y)
                yield lambda a: palette[transform(a)],point


def record(mem, n, before, after, keys=((3,2),), **kw):
    trial = Trial(n,before,after,keys,None,())
    mem.observe(n,[trial],kw.get('advance',False),kw.get('state','NOT_FINISHED'),kw.get('frames',2),kw.get('reset',False))


def move_example(mem,n,p,source,dest,keys=((3,2),)):
    a,b = scene(p,*source),scene(p,*dest)
    record(mem,n,a,b,keys)
    return b


def output(mem, board):
    body = dict(evidence={},procedure=[],output_contract={})
    mem.prompt(body, board)
    return body['evidence'].get('rule_cases',{})


class Distance(unittest.TestCase):
    def test_separation_is_measured_under_recoloring_and_symmetry(self):
        for i,(render,point) in enumerate(views()):
            left,right = 4+i%7, 24+i%11
            a,frames = distant(left,right)
            m = InteractionMemory(6)
            book = cases.Cases(6)
            m.observe(1,render(a),action(point((3,3))),tuple(map(render,frames)),'NOT_FINISHED',False,{})
            book.observe(1,m.recent,False,'NOT_FINISHED',len(frames),False)
            event = output(book,render(frames[-1]))['separated_change']
            self.assertEqual(event['observed'],'t1')
            self.assertEqual(event['gap_before'],right-left-1)
            self.assertTrue(event['start_pixels_restored'])
            self.assertIn(point((right,17))[0],event['changed_region'][::2])
            book.observe(2,(),True,'NOT_FINISHED',1,False)
            other = scene(a[17:19,right:right+3],13,11)
            self.assertIn('matching_region_now',output(book,render(other))['separated_change'])
            other[24:26,27:30] = a[17:19,right:right+3]
            self.assertFalse(output(book,render(other)))

    def test_no_path_contact_changed_origin_or_unrelated_flash(self):
        a,frames = distant()
        start = (6,17,6,18)
        end = (31,17,31,18)
        for path in ((),(start,(12,17,12,18)),(end,end)):
            self.assertIsNone(cases.effect(Trial(1,a,frames[-1],((1,2),),None,path)))
        changed = frames[-1].copy()
        changed[17,6] = 1
        self.assertIsNone(cases.effect(Trial(1,a,changed,((1,2),),None,(start,end))))
        self.assertIsNone(cases.effect(Trial(1,a,a.copy(),((1,2),),None,(start,end))))

    def test_full_memory_citation_rewrite_and_slot_reuse(self):
        a,frames = distant()
        game = start()
        game.now = obs(frames=(a,))
        game.turn(action=6,frames=frames,rule_notes=[dict(rule=f'Other {i}',replaces=0) for i in range(16)])
        game.turn(frames=(frames[-1],),rule_notes=[dict(rule='Origin restored',replaces=0,basis=['t1'])])
        self.assertIn('unsaved_rule_proposals',game.body()['evidence'])
        next_board=scene(a[17:19,32:35],24,8)
        game.turn(level_up=True,frames=(next_board,))
        before=game.body()
        self.assertEqual(before['evidence']['rule_cases']['separated_change']['gap_before'],25)
        rewrite = fill(before,rule_notes=[dict(rule='A different interpretation',replaces=6,basis=['t1'])])
        game.policy.parse(json.dumps(rewrite),game.now)
        self.assertEqual(game.body(),before)
        game.send(rewrite,frames=(next_board,))
        ev=game.body()['evidence']
        self.assertEqual(ev['rules'][5]['check_cases'],['separated_change'])
        game.turn(frames=(next_board,),rule_notes=[dict(rule='Unrelated',replaces=6,basis=['t4'])])
        self.assertNotIn('check_cases',game.body()['evidence']['rules'][5])
        self.assertEqual(len(game.policy.rules),16)


class Destinations(unittest.TestCase):
    patch = np.array([[4,7,7],[7,4,4]],np.uint8)
    large = np.kron(patch,np.ones((2,2),np.uint8))

    def test_reversed_outcomes_arbitrary_controls_and_scales(self):
        for i,(render,point) in enumerate(views()):
            small = self.patch
            big = np.kron(small,np.ones((2+i%2,)*2,np.uint8))
            controls = tuple(point((i%11+4,j)) for j in (2,9))
            mem = cases.Cases(6)
            left,right = (1,2),(33,22)
            if i%3: left,right=right,left
            a,b = render(scene(big,15,8)),render(scene(big,*left))
            c,d = render(scene(small,*left)),render(scene(small,*right))
            record(mem,1,a,b,controls)
            self.assertFalse(output(mem,b))
            record(mem,2,b,c,(point((42,16)),))
            record(mem,3,c,d,(point((2,1)),*controls))
            facts=output(mem,d)['different_destinations']
            self.assertEqual(facts['shared_input_suffix'],controls)
            self.assertEqual(facts['current']['same_size'],['t3'])
            self.assertEqual(facts['observed_resizes'][0]['observed'],'t2')
            self.assertEqual([x['observed'] for x in facts['cases']],['t1','t3'])
            self.assertEqual(facts['cases'][0]['after'],cases.locate(b,mem.transfers[0].colors,mem.transfers[0].shape))
            self.assertEqual(output(mem,b)['different_destinations']['current']['same_size'],['t1'])

    def test_different_keys_same_displacement_or_unrelated_patch_do_not_qualify(self):
        for which in ('keys','displacement','overlap','colors','shape','rotation','one_shared_click'):
            mem = cases.Cases(6)
            keys = ((4,6),(7,2))
            move_example(mem,1,self.patch,(3,4),(22,8),keys)
            other = self.large.copy()
            if which=='colors': other[other==4]=13
            if which=='shape': other[0,0]=7
            if which=='rotation': other=np.rot90(self.patch)
            if which=='keys': keys=keys[::-1]
            if which=='one_shared_click': keys=((1,2),keys[-1])
            dest = (26,18) if which=='displacement' else (30,6)
            if which=='overlap': dest=(21,7)
            after=move_example(mem,2,other,(7,14),dest,keys)
            self.assertIsNone(mem.alternatives(after),which)

    def test_live_prompt_tracks_growth_even_with_unchanged_inner_pixels(self):
        # The destinations are vertically separated, and the larger example goes up.
        small = np.full((2, 3), 9, np.uint8)
        large = np.repeat(np.repeat(small, 3, axis=0), 3, axis=1)
        top = scene(large, 16, 2)
        shrunk = scene(small, 16, 2)
        bottom = scene(small, 16, 26)
        grown = scene(large, 16, 26)
        game = start()
        game.now = obs(frames=(scene(large, 16, 12),))
        game.turn(action=6, frames=(top,))
        game.turn(action=1, frames=(top, shrunk))
        self.assertNotIn('rule_cases', game.body()['evidence'])
        game.turn(action=6, frames=(bottom,), rule_notes=[
            dict(rule='Tentative direction', replaces=0, basis=['t1'])])
        body = game.body()
        pair = body['evidence']['rule_cases']['different_destinations']
        self.assertEqual(pair['current']['same_size'], ['t3'])
        self.assertEqual(body['evidence']['rules'][0]['check_cases'], ['different_destinations'])
        self.assertIn('setup matches', body['output_contract']['thing_check'])
        game.turn(action=1, frames=(bottom, grown))
        pair = game.body()['evidence']['rule_cases']['different_destinations']
        self.assertEqual(pair['current']['same_size'], ['t1'])
        self.assertEqual([r['observed'] for r in pair['observed_resizes']], ['t2', 't4'])
        self.assertNotIn('same_pixels_at_end', pair)

    def test_partial_gesture_is_not_an_example_or_a_repeat(self):
        mem = cases.Cases(6)
        full = ((8, 6), (3, 2))
        move_example(mem, 1, self.large, (1, 2), (12, 8))
        move_example(mem, 2, self.patch, (1, 2), (35, 10))
        view = move_example(mem, 3, self.patch, (35, 10), (20, 15), full)
        record(mem, 4, view, view.copy(), full)
        pair = mem.alternatives(view)
        self.assertEqual(pair['current']['same_size'], ['t2'])
        self.assertNotIn('same_pixels_at_end', pair)

    def test_duplicate_instances_subpatches_and_swaps_are_ambiguous(self):
        a,b = scene(self.patch,1,2), scene(self.patch,25,16)
        letter=np.array([[9,2,8],[1,2,8]],np.uint8)
        for u,v in [(a+scene(self.patch,5,12),b+scene(self.patch,5,12)),
                    (a+scene(letter,25,16),b+scene(letter,1,2))]:
            mem=cases.Cases(5)
            record(mem,1,u,v)
            self.assertFalse(mem.transfers)
        mem=cases.Cases(5)
        record(mem,1,a,b)
        c=move_example(mem,2,self.large,(4,2),(11,10))
        self.assertIsNone(mem.alternatives(a+c))
        self.assertIsNone(mem.alternatives(np.zeros_like(c)))

    def test_conflicting_outcomes_stay_visible_and_reset_is_not_a_move(self):
        mem=cases.Cases(5)
        move_example(mem,1,self.large,(1,2),(12,8))
        move_example(mem,2,self.patch,(1,2),(35,10))
        c=move_example(mem,3,self.patch,(1,2),(12,8))
        record(mem,4,c,c.copy())
        record(mem,5,c,c.copy(),state='GAME_OVER')
        record(mem,6,c,c.copy(),reset=True)
        ev=mem.alternatives(c)
        self.assertEqual(ev['current']['same_size'],['t2','t3'])
        self.assertEqual([x['observed'] for x in ev['same_pixels_at_end']],['t4'])
        record(mem,7,c,c,advance=True)
        self.assertIsNone(mem.alternatives(c))
        self.assertFalse(mem.repeats or mem.transfers or mem.resizes)

    def test_bounded_storage_and_no_cross_game_memory(self):
        mem=cases.Cases(4)
        for n in range(1,31):
            p=self.large if n%2 else self.patch
            c=move_example(mem,n,p,(1,2),(12,8) if n%2 else (32,12))
        self.assertEqual(len(mem.transfers),4)
        self.assertTrue(mem.alternatives(c))
        self.assertFalse(output(cases.Cases(4),c))


if __name__=='__main__':
    unittest.main()
