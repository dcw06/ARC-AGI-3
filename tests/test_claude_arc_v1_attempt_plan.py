"""The plan of an attempt (config.attempt_plan, config.attempt_untried): the rules as config.py states them, held
against a policy driven by hand-made boards. No model call and nothing written to disk.

The expectations here are written out by hand from the rule (20, 60 and 8 actions; two ended attempts; two attempts
resting on one rule), not computed with the policy's own functions.
"""
import json
import unittest
from dataclasses import replace

import numpy as np

from arcengine import GameState
from agent.action import ActionDecision
from agent.state import Observation
from research.claude_arc_v1 import policy as P
from research.level_brief_v1 import whole_games as W

GAME = 'sc25-635fd71a'
PLAN = {'attempts': True, 'attempts_restart': True, 'attempt_plan': True, 'attempt_untried': True}


def config(**kw):
    return replace(W.settings(GAME, 500), **{**PLAN, **kw})


def board(seed=0, n=16):
    b = np.zeros((n, n), dtype=np.uint8)
    b[2:4, 2:4] = 3                     # a thing that never moves
    b[8:10, 8:10] = 5                   # another
    b[12, (seed % 12) + 1] = 7          # something that moves with every action
    return b


def obs(seed=0, level=0, state='NOT_FINISHED', legal=(1, 2, 3, 6), frames=None):
    return Observation(GAME, frames or (board(seed),), getattr(GameState, state), level, 6, 'guid', legal)


def plan_note(contract=None, **kw):
    note = {'spent_on': 's', 'showed': 'n', 'idea': 'idea A', 'same_idea': False, 'steps': ['one', 'two', 'three'],
            'needs': 10, 'order': 'o'}
    asked = contract.get('attempt_note') if contract else None
    if isinstance(asked, dict):
        if 'rests_on' in asked:
            note['rests_on'] = 0
        if isinstance(asked.get('untried'), str) and not asked['untried'].startswith('only if'):
            note['untried'] = 'u'
    note.update(kw)
    return {k: v for k, v in note.items() if v is not None}


def fill(body, action=1, note=None, **extra):
    """A reply with every field the contract asks for as an object; what it names as text is optional."""
    contract = body['output_contract']
    reply = {'action': {'action_id': action, 'action_data': {'x': 2, 'y': 2} if action == 6 else {}}, 'hypotheses': []}
    for name in ('thing_check', 'lesson_check'):
        if name in contract:
            reply[name] = 't'
    if 'game_over_lesson' in contract and any(t.startswith('Your last attempt ended in GAME_OVER') and 'optional' not in t
                                              for t in body['procedure']):
        reply['game_over_lesson'] = {'rule': 'r', 'applies_when': 'a'}
    if 'no_effect_lesson' in contract and any('must be explained now' in t or t.startswith('Explain now') for t in body['procedure']):
        reply['no_effect_lesson'] = {'rule': 'r', 'applies_when': 'a', 'replaces': 0}
    if 'level_brief' in contract:
        reply['level_brief'] = {k: 't' for k in P.BRIEF_LIMITS}
        reply['rule_notes'] = []
    if isinstance(contract.get('attempt_note'), dict):
        reply['attempt_note'] = plan_note(contract)
    if note is not None:
        reply['attempt_note'] = note
    if action == 0:
        reply.setdefault('restart', {'case': 'new_way', 'reason': 'r'})
        reply.setdefault('attempt_note', plan_note(contract))
    if 'step' in contract:
        reply['step'] = 1
    reply.update(extra)
    return {k: v for k, v in reply.items() if v is not None}


class Game:
    """A policy and the board it is on."""

    def __init__(self, cfg=None):
        self.policy = P.Policy(cfg or config())
        self.now, self.seed, self.level = obs(0), 0, 0
        self.replies = []               # (raw reply or None for the controller's own action, result, level_up)

    def body(self, **kw):
        return json.loads(self.policy.request(self.now, **kw)['messages'][1]['content'])

    def send(self, reply, result='NOT_FINISHED', level_up=False, frames=None):
        decision, answer = self.policy.parse(json.dumps(reply), self.now)
        self.replies.append((reply, result, level_up))
        return self.step(decision, answer, result, level_up, frames)

    def step(self, decision, answer, result='NOT_FINISHED', level_up=False, frames=None):
        before = self.now
        self.seed = 0 if decision.action_id == 0 or level_up else self.seed + 1
        self.level += level_up
        after = obs(self.seed, self.level, result, frames=frames)
        self.policy.observe(before, decision, after, answer)
        self.now = after
        return decision, answer

    def turn(self, action=1, result='NOT_FINISHED', level_up=False, note=None, frames=None, **extra):
        body = self.body()
        self.send(fill(body, action, note, **extra), result, level_up, frames)
        return body

    def reset(self):
        """The controller's reset after a GAME_OVER."""
        self.replies.append((None, 'NOT_FINISHED', False))
        return self.step(ActionDecision(0, {}, source='controller_level_reset'),
                         {'action': {'action_id': 0, 'action_data': {}}, 'hypotheses': list(self.policy.hypotheses)})

    def die(self, **extra):
        body = self.turn(result='GAME_OVER', **extra)
        self.reset()
        return body

    def first_attempt_over(self, actions=3):
        for _ in range(actions - 1):
            self.turn()
        self.die()


def rejected(game, reply):
    try:
        game.policy.parse(json.dumps(reply), game.now)
    except ValueError as error:
        return str(error)
    return None


class AttemptPlan(unittest.TestCase):
    def test_nothing_before_a_first_ended_attempt_but_the_restart_note(self):
        game = Game()
        game.turn()
        body = game.body()
        self.assertNotIn('attempts', body['evidence'])
        self.assertNotIn('step', body['output_contract'])
        self.assertIsInstance(body['output_contract']['attempt_note'], str)         # only with a restart
        self.assertIn('idea (its way of completing the level', body['output_contract']['attempt_note'])
        self.assertNotIn('untried', body['output_contract']['attempt_note'])        # a restart would be the first ended attempt

    def test_the_note_after_an_ended_attempt_is_the_plan(self):
        game = Game()
        game.first_attempt_over()
        body = game.body()
        note = body['output_contract']['attempt_note']
        self.assertEqual(set(note), {'spent_on', 'showed', 'idea', 'same_idea', 'steps', 'needs', 'order'})
        self.assertIn('step', body['output_contract'])
        self.assertNotIn('step_done', body['output_contract'])
        ask = [t for t in body['procedure'] if t.startswith('Attempt 1 at this level has just ended (GAME_OVER) after 3 actions')]
        self.assertEqual(len(ask), 1)
        for word in ('idea:', 'same_idea:', 'steps:', 'needs:', 'order:'):
            self.assertIn(word, ask[0])
        self.assertNotIn('plan', body['evidence']['attempts'])
        # the old note is no longer a note
        self.assertIn('attempt_note needs', rejected(game, fill(body, note={'spent_on': 's', 'showed': 'n', 'next': 'x'})))
        self.assertIn('{spent_on, showed, idea, same_idea, steps, needs, order}',
                      rejected(game, {k: v for k, v in fill(body).items() if k != 'attempt_note'}))

    def test_the_count_beside_the_plan(self):
        game = Game()
        game.first_attempt_over()
        game.turn(step=1)                                   # writes the plan; this action is its first
        shown = game.body()['evidence']['attempts']['plan']
        self.assertEqual(shown['steps'], [{'step': 1, 'what': 'one', 'actions': 1}, {'step': 2, 'what': 'two', 'actions': 0},
                                          {'step': 3, 'what': 'three', 'actions': 0}])
        self.assertEqual((shown['needs'], shown['actions_since_written'], shown['actions_on_no_step']), (10, 1, 0))
        game.turn(step=1, step_done=1)                      # step 1 is done, and this action still names it: off the earliest open step
        game.turn(step=2)
        game.turn(step=0)
        game.turn(step=9)                                   # no such step: counted as none, never sent back
        body = game.body()
        reply = fill(body)
        del reply['step']                                   # left out: the same
        game.send(reply)
        shown = game.body()['evidence']['attempts']['plan']
        self.assertEqual([(s['actions'], s.get('done', False)) for s in shown['steps']], [(2, True), (1, False), (0, False)])
        self.assertEqual(shown['actions_on_no_step'], 3)
        self.assertEqual(shown['actions_in_a_row_not_on_the_earliest_step_not_done'], 3)
        self.assertEqual(shown['actions_since_written'], 6)

    def reviews_at(self, needs, most=70, **steps):
        """The count of actions since the plan was written at which a review is first asked for, and its reason."""
        game = Game()
        game.first_attempt_over()
        game.turn(note=plan_note(needs=needs), step=1)
        for _ in range(most):
            body = game.body()
            ask = [t for t in body['procedure'] if t.startswith('A review of your plan is due')]
            if ask:
                return body['evidence']['attempts']['plan']['actions_since_written'], ask[0]
            game.send(fill(body, **(steps or {'step': 1})))
        return None, None

    def test_a_review_when_the_plan_is_used_up_never_before_20_actions(self):
        at, why = self.reviews_at(7)
        self.assertEqual(at, 20)
        self.assertIn('it has run for 20 actions, you gave the whole plan 7', why)
        self.assertEqual(self.reviews_at(20)[0], 20)
        self.assertEqual(self.reviews_at(21)[0], 21)
        self.assertEqual(self.reviews_at(45)[0], 45)

    def test_a_review_after_60_actions_at_the_latest(self):
        at, why = self.reviews_at(200)
        self.assertEqual(at, 60)
        self.assertIn('the longest a plan stands before it is looked at again (you gave it 200)', why)
        self.assertEqual(self.reviews_at(61)[0], 60)

    def test_a_review_after_eight_actions_off_the_earliest_open_step(self):
        at, why = self.reviews_at(200, step=0)
        self.assertEqual(at, 9)                             # the plan's own first action served step 1, then eight served none
        self.assertIn('your last 8 actions did not serve step 1, the earliest step that is not done', why)
        at, why = self.reviews_at(200, step=2)              # a later step while step 1 is open counts the same
        self.assertEqual(at, 9)

    def test_a_review_when_every_step_is_done(self):
        game = Game()
        game.first_attempt_over()
        game.turn(step=1)
        for done in (1, 2):
            game.turn(step=done + 1, step_done=done)
            self.assertFalse([t for t in game.body()['procedure'] if t.startswith('A review')])
        game.turn(step=0, step_done=3)
        ask = [t for t in game.body()['procedure'] if t.startswith('A review of your plan is due')]
        self.assertIn('every step is marked done and the level is not completed', ask[0])

    def test_a_review_replaces_the_plan_and_keeps_what_became_of_the_old_one(self):
        game = Game()
        game.first_attempt_over()
        game.turn(note=plan_note(spent_on='first attempt', idea='idea A'), step=1)
        for _ in range(8):
            game.turn(step=0)
        body = game.body()
        self.assertEqual(set(body['output_contract']['attempt_note']) - {'untried'},
                         {'spent_on', 'showed', 'idea', 'same_idea', 'steps', 'needs', 'order'})
        self.assertNotIn('step_done', body['output_contract'])
        self.assertFalse([t for t in body['procedure'] if t.startswith('You wrote the plan looking at')])       # step means the new plan here
        self.assertIn('a review of your plan is due', rejected(game, {k: v for k, v in fill(body).items() if k != 'attempt_note'}))
        game.send(fill(body, note=plan_note(spent_on='wandered', showed='a wall', idea='idea B', steps=['x', 'y'], needs=30), step=2))
        told = game.body()['evidence']['attempts']
        self.assertEqual(told['earlier'][0]['spent_on'], 'first attempt')           # the ended attempt's own note stands
        self.assertEqual(told['plan']['idea'], 'idea B')
        self.assertEqual([s['actions'] for s in told['plan']['steps']], [0, 1])
        self.assertEqual(told['plan']['actions_since_written'], 1)
        self.assertEqual(told['plan']['earlier_plans_of_this_attempt'],
                         [{'idea': 'idea A', 'steps': 3, 'steps_done': 0, 'actions': 9, 'spent_on': 'wandered', 'showed': 'a wall'}])
        game.turn(step=1)
        game.die(step=1)
        told = game.body()['evidence']['attempts']
        self.assertEqual(told['earlier'][1]['plans_it_followed'], [
            {'idea': 'idea A', 'steps': 3, 'steps_done': 0, 'actions': 9, 'spent_on': 'wandered', 'showed': 'a wall'},
            {'idea': 'idea B', 'steps': 2, 'steps_done': 0, 'actions': 3}])
        self.assertEqual(told['earlier'][1]['actions'], 12)

    def test_untried_from_the_third_attempt(self):
        game = Game()
        game.first_attempt_over()
        body = game.body()
        self.assertNotIn('untried', body['output_contract']['attempt_note'])        # one attempt has ended
        self.assertNotIn('actions_never_used_here', body['evidence']['attempts'])
        game.send(fill(body, action=6))
        game.die()
        body = game.body()                                                          # two have
        self.assertIn('untried', body['output_contract']['attempt_note'])
        ask = [t for t in body['procedure'] if t.startswith('2 attempts at this level have ended without completing it')]
        self.assertEqual(len(ask), 1)
        told = body['evidence']['attempts']
        self.assertEqual(told['actions_never_used_here'], [2, 3])                   # 1 and 6 were sent on this level
        self.assertIn('never_acted_on', told)
        reply = fill(body)
        del reply['attempt_note']['untried']
        self.assertIn('attempt_note also needs untried', rejected(game, reply))
        del reply['attempt_note']
        self.assertIn('{spent_on, showed, idea, same_idea, steps, needs, order, untried}', rejected(game, reply))
        game.send(fill(body))
        self.assertEqual(game.body()['evidence']['attempts']['plan']['untried'], 'u')

    def test_a_restart_note_needs_untried_once_it_would_be_the_second_ended_attempt(self):
        game = Game()
        game.first_attempt_over()
        body = game.body()                                  # first turn of attempt 2: a restart is refused, and said first
        self.assertEqual(rejected(game, fill(body, action=0)), 'restart refused: no action has been taken on this attempt yet')
        self.assertFalse(any('If you restart now' in t for t in body['procedure']))
        game.send(fill(body))
        body = game.body()
        self.assertIn('untried (200)', body['output_contract']['attempt_note'])
        self.assertTrue(body['procedure'][-1].endswith('or test directly the rule your idea rests on.'))
        self.assertIn('If you restart now, 2 attempts at this level will have ended', body['procedure'][-1])
        self.assertIn('actions_never_used_here', body['evidence']['attempts'])
        self.assertIn('attempt_note also needs untried', rejected(game, fill(body, action=0)))
        game.send(fill(body, action=0, note=plan_note(untried='click the corner')))
        told = game.body()['evidence']['attempts']
        self.assertEqual(told['earlier'][1]['ended'], 'your restart: new_way')
        self.assertEqual(told['plan']['untried'], 'click the corner')

    def test_a_restart_on_a_review_turn_is_asked_for_what_it_is_checked_for(self):
        game = Game()
        game.first_attempt_over()
        game.turn(step=1)
        for _ in range(8):
            game.turn(step=0)
        body = game.body()
        self.assertTrue([t for t in body['procedure'] if t.startswith('A review of your plan is due')])
        self.assertTrue(body['output_contract']['attempt_note']['untried'].startswith('only if this reply restarts the level'))
        self.assertIsNone(rejected(game, fill(body)))                               # the review itself needs no untried
        self.assertIsNone(rejected(game, fill(body, action=0, note=plan_note(untried='u'))))
        self.assertIn('also needs untried', rejected(game, fill(body, action=0, note=plan_note())))

    def test_rests_on_is_counted_when_the_attempt_ends_and_shown_from_two(self):
        game = Game()
        body = game.body()
        reply = fill(body)
        reply['rule_notes'] = [{'rule': 'a rule', 'replaces': 0}, {'rule': 'another', 'replaces': 0}]
        game.send(reply)
        game.die()
        body = game.body()
        self.assertIn('rests_on', body['output_contract']['attempt_note'])
        self.assertIsNone(rejected(game, fill(body, note=plan_note(rests_on=99))))  # no such rule: counted as none, never sent back
        note = plan_note()
        self.assertIsNone(rejected(game, fill(body, note=note)))                    # left out: the same
        game.send(fill(body, note=plan_note(rests_on=2)))
        self.assertEqual(game.body()['evidence']['attempts']['plan']['rests_on'], 2)
        game.die()
        body = game.body()
        self.assertNotIn('rules_relied_on', body['evidence']['attempts'])           # one attempt rested on rule 2
        game.send(fill(body, note=plan_note(rests_on=2, untried='u')))
        game.die()
        body = game.body()
        self.assertEqual(body['evidence']['attempts']['rules_relied_on'], [{'rule': 2, 'attempts_that_rested_on_it_and_ended': 2}])
        self.assertEqual(sum(t.startswith('evidence.attempts.rules_relied_on lists rules') for t in body['procedure']), 1)
        game.send(fill(body, note=plan_note(rests_on=2, untried='u')))
        body = game.body()
        self.assertEqual(body['evidence']['attempts']['plan']['rests_on'], 2)
        reply = fill(body)
        reply['rule_notes'] = [{'rule': 'rule 2 written anew', 'replaces': 2}]
        game.send(reply)
        told = game.body()['evidence']['attempts']
        self.assertNotIn('rules_relied_on', told)                                   # a rule written anew starts with no record
        self.assertNotIn('rests_on', told['plan'])                                  # and the plan no longer rests on what it was

    def test_a_completed_level_leaves_nothing_behind(self):
        game = Game()
        game.first_attempt_over()
        game.turn(note=plan_note(rests_on=0), step=1)
        game.die(step=1)
        game.turn(note=plan_note(untried='u', same_idea=True), step=1)
        self.assertIn('plan', game.body()['evidence']['attempts'])
        game.turn(level_up=True, step=1)
        policy = game.policy
        self.assertEqual((policy.plan, policy.plan_log, policy.idea_ended, policy.rule_relied, policy.attempts, policy.acted_looks),
                         (None, [], 0, {}, [], set()))
        body = game.body()
        self.assertNotIn('attempts', body['evidence'])
        self.assertNotIn('step', body['output_contract'])
        game.turn()
        game.die()                                          # the new level's first ended attempt: the count begins again
        body = game.body()
        self.assertNotIn('untried', body['output_contract']['attempt_note'])
        self.assertEqual(body['evidence']['attempts']['this_attempt'], 2)

    def test_never_acted_on_survives_a_board_that_changes_all_at_once(self):
        game = Game()
        game.turn(action=6)                                 # a click on the thing at x2-3, y2-3
        letter = [look['look'] for look in game.body()['evidence']['things']['looks']
                  if any(item['at'] == [2, 2, 3, 3] for item in look['instances'])][0]
        flash = np.full((16, 16), 9, dtype=np.uint8)        # the fatal action redraws the whole board: the ledger forgets its marks
        game.turn(result='GAME_OVER', frames=(flash,))
        game.reset()
        game.turn()
        game.die()
        body = game.body()                                  # two attempts have ended: the lists are shown
        never = body['evidence']['attempts']['never_acted_on']
        self.assertTrue(never)
        self.assertNotIn(letter, [kind['look'] for kind in never])
        self.assertIn([8, 8, 9, 9], [kind['at'] for kind in never])                 # the thing nothing was done at
        marked = [look for look in body['evidence']['things']['looks'] if look['look'] == letter]
        self.assertTrue(all(item.get('untouched') for look in marked for item in look['instances']))    # the ledger itself has forgotten

    def test_actions_the_controller_sends_are_not_held_against_the_plan(self):
        game = Game()
        game.first_attempt_over()
        game.turn(step=1)
        for _ in range(8):
            game.step(ActionDecision(1, {}, source='controller_plan'),
                      {'action': {'action_id': 1, 'action_data': {}}, 'hypotheses': list(game.policy.hypotheses)})
        body = game.body()
        shown = body['evidence']['attempts']['plan']
        self.assertEqual((shown['actions_on_no_step'], shown['actions_since_written']), (0, 9))
        self.assertNotIn('actions_in_a_row_not_on_the_earliest_step_not_done', shown)
        self.assertFalse([t for t in body['procedure'] if t.startswith('A review')])

    def test_a_run_taken_up_in_the_middle_of_an_attempt_is_asked_for_a_plan(self):
        game = Game(config(late_switches_from=6))
        for _ in range(2):
            game.turn()
        game.die()                                          # actions 1-3 and the reset: nothing of the layer acts yet
        game.turn()
        body = game.turn()                                  # action 6 is chosen on a request that still has no layer
        self.assertNotIn('attempts', body['evidence'])
        body = game.body()
        ask = [t for t in body['procedure'] if t.startswith('This attempt has no plan yet')]
        self.assertEqual(len(ask), 1)
        self.assertIn('you have been following in this attempt', ask[0])
        self.assertNotIn('the plan it replaces', ask[0])
        game.send(fill(body))
        self.assertEqual(game.body()['evidence']['attempts']['plan']['actions_since_written'], 1)

    def test_a_lost_reply_on_a_plan_turn_says_the_plan_may_be_rough(self):
        game = Game(config(time_guard=True))
        game.first_attempt_over()
        self.assertTrue(game.body(lost=1)['previous_reply_lost'].endswith(P.LOST_PLAN_NOTE))
        game.turn(step=1)
        self.assertNotIn(P.LOST_PLAN_NOTE, game.body(lost=1)['previous_reply_lost'])

    def test_the_state_is_rebuilt_from_the_replies_alone(self):
        game = Game()
        game.first_attempt_over()
        game.turn(note=plan_note(rests_on=0), step=1)
        reviewed = False
        for step in (1, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0):
            body = game.body()
            if any(t.startswith('A review of your plan is due') for t in body['procedure']):
                game.send(fill(body, note=plan_note(idea='idea B', same_idea=False), step=1))       # the review
                reviewed = True
                break
            game.send(fill(body, step=step))
        self.assertTrue(reviewed)
        self.assertEqual(game.body()['evidence']['attempts']['plan']['idea'], 'idea B')
        game.turn(step=1, step_done=1)
        game.die(step=2)
        game.turn(note=plan_note(untried='u', same_idea=True), step=1)
        game.turn(action=0, note=plan_note(untried='v'))
        game.turn(action=6, step=1)
        self.assertEqual(game.policy.request(game.now), game.policy.request(game.now))      # asking twice changes nothing
        again = Game()
        for reply, result, level_up in game.replies:
            if reply is None:
                again.reset()
            else:
                again.send(reply, result, level_up)
        self.assertEqual(again.policy.request(again.now), game.policy.request(game.now))
        for name in ('plan', 'plan_log', 'acted_looks', 'idea_ended', 'rule_relied'):
            self.assertEqual(getattr(again.policy, name), getattr(game.policy, name), name)

    def test_a_click_that_redraws_the_whole_board_still_counts_as_acting_on_the_thing(self):
        game = Game()
        letter = [look['look'] for look in game.body()['evidence']['things']['looks']
                  if any(item['at'] == [2, 2, 3, 3] for item in look['instances'])][0]
        flash = np.full((16, 16), 9, dtype=np.uint8)
        game.turn(action=6, frames=(flash, board(1)))       # the click itself changes most of the board, then the usual board
        game.die()
        game.turn()
        game.die()
        never = game.body()['evidence']['attempts']['never_acted_on']
        self.assertNotIn(letter, [kind['look'] for kind in never])
        self.assertIn([8, 8, 9, 9], [kind['at'] for kind in never])

    def test_attempts_that_ended_on_the_same_idea_are_counted(self):
        game = Game()
        game.first_attempt_over()
        game.turn(note=plan_note(same_idea=True), step=1)               # attempt 1 followed this idea and ended
        self.assertEqual(game.body()['evidence']['attempts']['plan']['attempts_that_followed_this_idea_and_ended'], 1)
        game.die(step=1)
        game.turn(note=plan_note(same_idea=True, untried='u'), step=1)  # so did attempt 2
        self.assertEqual(game.body()['evidence']['attempts']['plan']['attempts_that_followed_this_idea_and_ended'], 2)
        for _ in range(8):
            game.turn(step=0)
        game.turn(note=plan_note(idea='another', same_idea=False), step=1)      # a review with a new idea: none has ended on it
        self.assertNotIn('attempts_that_followed_this_idea_and_ended', game.body()['evidence']['attempts']['plan'])
        game.die(step=1)
        game.turn(note=plan_note(idea='another', same_idea=True, untried='u'), step=1)
        self.assertEqual(game.body()['evidence']['attempts']['plan']['attempts_that_followed_this_idea_and_ended'], 1)

    def test_only_the_last_three_plans_of_an_attempt_are_shown(self):
        game = Game()
        game.first_attempt_over()
        game.turn(note=plan_note(idea='plan 1'), step=1)
        for n in range(2, 7):                               # five reviews: each after eight actions off the plan
            for _ in range(8):
                game.turn(step=0)
            game.turn(note=plan_note(idea='plan %d' % n), step=1)
        shown = game.body()['evidence']['attempts']['plan']
        self.assertEqual([item['idea'] for item in shown['earlier_plans_of_this_attempt']], ['plan 3', 'plan 4', 'plan 5'])
        self.assertEqual(shown['earlier_plans_not_shown'], 2)
        self.assertEqual([item['actions'] for item in shown['earlier_plans_of_this_attempt']], [9, 9, 9])
        game.die(step=1)
        ended = game.body()['evidence']['attempts']['earlier'][1]
        self.assertEqual([item['idea'] for item in ended['plans_it_followed']], ['plan 4', 'plan 5', 'plan 6'])
        self.assertEqual(ended['earlier_plans_not_shown'], 3)
        self.assertEqual(ended['actions'], 5 * 9 + 2)

    def test_a_plan_outside_its_bounds_is_sent_back_and_an_unasked_untried_is_dropped(self):
        game = Game()
        game.first_attempt_over()
        body = game.body()
        for bad in ({'steps': ['only one']}, {'steps': ['s'] * 7}, {'steps': ['x' * 121, 'y']}, {'needs': 0}, {'needs': 1000},
                    {'needs': '10'}, {'same_idea': 'yes'}, {'idea': ''}, {'order': 'x' * 201}):
            self.assertIn('attempt_note needs spent_on, showed, idea, order', rejected(game, fill(body, note=plan_note(**bad))), bad)
        self.assertIsNone(rejected(game, fill(body, note=plan_note(steps=['a', 'b'], needs=1))))
        self.assertIsNone(rejected(game, fill(body, note=plan_note(steps=['s'] * 6, needs=999))))
        game.send(fill(body, note=plan_note(untried='not asked for yet')))      # one attempt has ended: untried is not due
        self.assertNotIn('untried', game.body()['evidence']['attempts']['plan'])

    def test_a_reply_as_the_contract_asks_fits_the_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest('jsonschema is not installed')
        schema = P.response_schema(config().stage, config())
        game = Game()
        game.first_attempt_over()
        bodies = [game.body()]
        game.turn(step=1)
        bodies.append(game.body())
        for _ in range(8):
            game.turn(step=0)
        bodies.append(game.body())                          # a review
        game.die()
        bodies.append(game.body())                          # untried is due
        for body in bodies:
            jsonschema.validate(fill(body), schema)
        jsonschema.validate(fill(bodies[1], action=0, note=plan_note(untried='u', rests_on=0)), schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(fill(bodies[1], step=7), schema)                # the schema itself keeps step within the most steps

    def test_with_the_two_switches_off_the_note_is_the_old_one(self):
        game = Game(config(attempt_plan=False, attempt_untried=False))
        game.first_attempt_over()
        body = game.body()
        self.assertEqual(set(body['output_contract']['attempt_note']), {'spent_on', 'showed', 'next'})
        self.assertNotIn('step', body['output_contract'])
        game.send({**fill(body), 'attempt_note': {'spent_on': 's', 'showed': 'n', 'next': 'x'}})
        for _ in range(70):
            body = game.turn()
            self.assertIsInstance(body['output_contract']['attempt_note'], str)
            self.assertNotIn('plan', body['evidence']['attempts'])

    def test_the_switches_need_each_other(self):
        with self.assertRaises(ValueError):
            config(attempts=False, attempts_restart=False)
        with self.assertRaises(ValueError):
            config(attempt_plan=False)
        config(attempt_untried=False)


if __name__ == '__main__':
    unittest.main()
