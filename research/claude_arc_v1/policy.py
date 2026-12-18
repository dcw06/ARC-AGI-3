"""Same text-grid policy for either backend; no teacher rules or solutions."""
import json
import math
from agent.action import ActionDecision, serialize_action
from .config import STAGES, strict_json
from .recovery import REPLAY_NOTE, RESET_ALLOWED, CounterMask
from .things import HEX, Inventory
from .planner import MECHANICS_KEPT, MOVES_PER_PIECE, PLAN_STEPS, RELIABLE_HELD, Bars, Planner

SYSTEM = (
    'You control an unfamiliar ARC game. Infer its goal and mechanics only from supplied observations. '
    'Choose exactly one currently legal action. Do not assume action names imply effects. '
    'Only ACTION6 takes x,y integer coordinates from 0 to 63. Other actions take empty action_data. '
    'Never reset (action 0). Return one JSON object matching output_contract, no Markdown. '
    'Changes, counters and visual resemblance do not by themselves establish progress, object identity or causality.'
)
PREDICATES = ('any_frame_changed', 'final_frame_changed', 'level_increased')
HEX_NOTE = (' Grids are text. final_frame lists rows from y=0 (top) downward; each row reads "yy|" then the '
            'row\'s cells as hexadecimal colours (0-f) in groups of 8 separated by spaces, so the cell at column x is '
            'character x%8 of group x//8 (both counted from 0). ACTION6 clicks cell (x, y). changed_cells lists '
            'runs [x_first, x_last, y, before, after] of cells your action changed, with colours in the same hex digits.')
CHANGED_RUN_LIMIT = 64
HEX = '0123456789abcdef'


RESET_NOTE = (' After GAME_OVER the controller itself restarts the current level (RESET, shown in history as '
              'action 0); it counts as an action, and your notes are kept.')
LESSONS_NOTE = ('evidence.game_over_lessons are the lessons you wrote after earlier GAME_OVERs in this game. The '
                'controller keeps them for you; they are not part of your hypotheses list and are never dropped.')
LESSON_ASK = ('Your last attempt ended in GAME_OVER at %s. In game_over_lesson, write what it teaches for the rest of '
              'this game. rule: what causes a game over, as a general rule about the objects involved. applies_when: '
              'how to tell, on any board, before acting, that an action would end the same way. Write both so they '
              'hold anywhere in this game, not only at the place where it happened; do not describe a route.')
CHECK_NOTE = ('In lesson_check, test the action you chose against every game_over_lesson: name any lesson that could '
              'apply and say what on the current board shows this action will not end the same way.')
LESSON_LIMIT = 6
CHOICE_LENGTH = 400
CHOICE_ASK = (
    'After the GAME_OVER at %s, could you do something differently on another attempt at this level? '
    'Write game_over_choice. If you see a useful alternative, set can_change to true and name the specific '
    'change in reason. Otherwise set it to false and explain why. Decide whether to change your approach '
    'or retry the same one, and say why in light of what happened. You may retry even if you see an alternative.')
CHOICE_CONTRACT = {'can_change': 'true or false', 'choice': 'change or retry',
                   'reason': 'the alternative, if any, and why you chose this approach, at most %d characters' % CHOICE_LENGTH}
CHOICE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': list(CHOICE_CONTRACT),
                 'properties': {'can_change': {'type': 'boolean'}, 'choice': {'enum': ['change', 'retry']},
                                'reason': {'type': 'string', 'minLength': 1, 'maxLength': CHOICE_LENGTH}}}
FINAL_CHOICE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['game_over_choice'],
                       'properties': {'game_over_choice': CHOICE_SCHEMA}}


def check_game_over_choice(choice):
    if (not isinstance(choice, dict) or choice.keys() != CHOICE_CONTRACT.keys()
            or type(choice['can_change']) is not bool or choice['choice'] not in ('change', 'retry')
            or not isinstance(choice['reason'], str) or not choice['reason'].strip() or len(choice['reason']) > CHOICE_LENGTH):
        raise ValueError('write game_over_choice with can_change (true or false), choice (change or retry) '
                         'and a nonblank reason (at most %d characters)' % CHOICE_LENGTH)
    if not choice['can_change'] and choice['choice'] == 'change':
        raise ValueError('game_over_choice: choose retry when can_change is false')


REFLECTION_INTERVAL = 30
REFLECTION_ASK = (
    'You have spent %d actions on this level. Have you made meaningful progress in the last %d actions? '
    'Is there something you could do differently that might improve your chances of solving this level? '
    'In progress_reflection, decide whether to continue your current approach or change it, and briefly explain why.')
REFLECTION_CONTRACT = {'progress': 'true or false', 'choice': 'continue or change',
                       'reason': 'what you learned, any alternative and why you chose this approach, at most %d characters'
                                 % CHOICE_LENGTH}
REFLECTION_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': list(REFLECTION_CONTRACT),
                     'properties': {'progress': {'type': 'boolean'}, 'choice': {'enum': ['continue', 'change']},
                                    'reason': {'type': 'string', 'minLength': 1, 'maxLength': CHOICE_LENGTH}}}


def check_progress_reflection(note):
    if (not isinstance(note, dict) or note.keys() != REFLECTION_CONTRACT.keys()
            or type(note['progress']) is not bool or note['choice'] not in ('continue', 'change')
            or not isinstance(note['reason'], str) or not note['reason'].strip() or len(note['reason']) > CHOICE_LENGTH):
        raise ValueError('write progress_reflection with progress (true or false), choice (continue or change) '
                         'and a nonblank reason (at most %d characters)' % CHOICE_LENGTH)


IDLE_LIMIT = 6
IDLE_NOTE = ('evidence.no_effect_lessons are the explanations you wrote after earlier actions that changed nothing '
             'in this game, each with its number. The controller keeps them for you; they are not part of your '
             'hypotheses list. At most %d are kept: beyond that, a new lesson that replaces none drops the oldest.'
             % IDLE_LIMIT)
IDLE_CASE_NOTE = ('evidence.no_effect_case keeps an action of yours that left the board as it was (cells the '
                  'controller reads as a step counter aside), with that board and the actions you have taken since. '
                  'in_between says, for each such action, what the frames returned before the last one showed: an '
                  'action can do something on the way and still end on the same board, and that is often why. The '
                  'case stays there until you have explained it.')
IDLE_WAIT = ('No explanation of %s is wanted yet. From your next turn on, write it as soon as what you have seen is '
             'enough to tell why it left the board as it was. You decide when; it must be written once you have taken '
             '%d more action%s at the latest.')
IDLE_MAY = ('You may explain %s now%s. If that is enough to tell why it left the board as it was, write '
            'no_effect_lesson. If it is not, leave no_effect_lesson out and play on; it must be written once you have '
            'taken %d more action%s at the latest.')
IDLE_ASK = 'Explain now why %s left the board as it was%s: write no_effect_lesson.'
IDLE_FORMAT = ('no_effect_lesson has three parts. rule: the rule or mechanic of this game that explains why the action '
               'left the board as it was, stated generally about the objects, colours or positions involved. applies_when: '
               'how to tell, on any board, before acting, that an action would again leave the board as it is. Write both so they hold '
               'anywhere in this game, not only at this place. replaces: if one of your earlier no_effect_lessons '
               'already covers this case, or this case shows it wrong, give its number and write the corrected, more '
               'general lesson in its place; otherwise 0.')
IDLE_COMBINE = ', combining it with what your %d action%s since then showed (%s)'
THINGS_NOTE = ('evidence.things lists what is on the board apart from the large ground regions. The controller finds it '
               'from the cells alone and knows nothing about the game. Things are grouped by look: the same shape and '
               'colours, however turned or mirrored. Each instance has its box [x_first, y_first, x_last, y_last] and the '
               'last action at which its own cells changed (changed_at) or cells right beside it changed '
               '(beside_change_at); untouched means neither has happened on this level. does is your own note about that '
               'look. Things with one look are the same kind of object: what one of them did, the others most likely do '
               'as well. An untouched thing is one you know nothing about yet.')
ALIKE_NOTE = ('evidence.things.alike lists shapes that occur more than once on the board in another colour, another size, or '
              'turned or mirrored; differ_in says how the copies differ. The controller finds them from the cells alone. '
              'When one thing has to match another for something to work, every way the two differ is a candidate for '
              'what still has to be made equal. A difference that something on the board could change, an untouched '
              'thing for instance, is worth removing before you try. A difference that nothing on the board can change '
              'cannot be what is required.')
THING_NOTE_ASK = ('thing_note is optional. Write it when you have just seen what a look does: look is its letter, does is '
                  'what happens when you act on such a thing or reach it, said generally ("nothing" if it does nothing). '
                  'It replaces your earlier note for that look and is kept for the whole game, on later levels too. '
                  'Leave it out otherwise.')
THING_CHECK_ASK = ('In thing_check say which thing your action is aimed at. If a thing has the same look as one whose effect '
                   'you have seen, say whether using it would serve the goal here. If you do not yet know how to complete '
                   'the level and things are still untouched, say which one you will reach next, or why not.')
IDLE_CHECK_NOTE = ('In lesson_check, test the action you chose against every no_effect_lesson: name any lesson that '
                   'could apply and say what on the current board shows this action will change the board.')
BOTH_CHECK_NOTE = ('In lesson_check, test the action you chose against every game_over_lesson and every '
                   'no_effect_lesson: name any lesson that could apply and say what on the current board shows this '
                   'action will change the board and will not end the game.')
RULE_LIMIT = 12
RULES_NOTE = ('evidence.rules are the rules of this game that you have recorded as confirmed, each with its number. '
              'The controller keeps them for the whole game, on later levels too; they are not part of your hypotheses '
              'list and are never dropped. rule_notes is optional unless asked for: add an item when an observation has just confirmed '
              'how something works (what an action does, what a kind of thing does, what completes a level) and '
              'evidence.rules does not say it yet, or says it wrongly. rule: the rule, said generally so that it holds '
              'on other boards and other levels, at most 300 characters. replaces: the number of the rule this one '
              'corrects or covers, or 0 to add it. A rule is confirmed only as far as what you have seen requires: when '
              'a looser rule fits everything seen as well as a stricter one, record the looser one. At most %d rules '
              'are kept; once the list is full a new rule has to replace one.' % RULE_LIMIT)
# Nothing here names a game, a thing or a colour: the brief is about how a level differs from the ones before it.
BRIEF_OPEN = 'This is your first turn on level %d. Before you choose an action, write level_brief and rule_notes. '
# The board that completed a level is otherwise never shown: the last frame returned is already the next level.
BRIEF_WON_SHOWN = ('won_by: what made level %d complete. evidence.completed_level shows its last board, the last frame '
                   'the game returned before it showed this level, which you were not shown at the time, and how it '
                   'differs from the board you took your last action on. Read the rule you were working with against it. ')
BRIEF_WON_UNSEEN = ('won_by: what made level %d complete. The game returned no frame of that level after your last '
                    'action, so go by the boards you saw. ')
BRIEF_LEAST = ('State the least that is shown to be required. If a looser rule, one that more boards would satisfy, fits '
               'everything you have seen as well as the rule you were working with, the looser one is what the level '
               'confirmed, and the stricter one is still only a hypothesis. ')
BRIEF_REST = ('rule_notes: record what the levels so far have confirmed and evidence.rules does not yet say, or says more '
              'strictly than was shown (an empty list if nothing is missing). different: what differs here from the levels '
              'you have completed: things that were not there '
              'before, things that are as before except in some respect (such as colour, size, number or the way they '
              'are turned), and any part of what this level asks for that your rules cannot yet produce. why: what each '
              'difference is for. A level is '
              'made to be completed, and what it adds to the earlier ones is there because completing it depends on it. '
              'Tell two cases apart. A difference that nothing you can do would change cannot be one you are required to '
              'remove: take the two things as equal in that respect and go on. A new thing, or a difference that '
              'something on the board can change, is most likely what the part your rules cannot yet produce depends '
              'on, and what it does may change how the rest has to be done. first: the cheapest way to find out what '
              'such a thing does, which you will take before you spend actions on what the earlier levels already '
              'taught you; "nothing new" if the level differs in no such way.')
BRIEF_NOTE = ('evidence.level_brief is what you wrote on your first turn of this level; the controller keeps it for you. '
              'What it names under first comes before the routine of earlier levels. Act on the least that your rules '
              'and your brief require: do not pass up something that satisfies them for the sake of a stricter reading '
              'that nothing you have seen requires. If acting on the looser reading fails, that failure is the '
              'observation that requires more: tighten the rule then. When an observation settles what a '
              'difference is for, record it in rule_notes; when it shows the brief wrong, write level_brief again '
              '(won_by, different, why, first) to replace it. Otherwise leave level_brief out.')
BRIEF_LIMITS = {'won_by': 400, 'different': 600, 'why': 600, 'first': 300}
# Attempts (config.attempts; research/attempts_v1). Nothing here names a game, a thing or a colour: the counts are
# the controller's own count of the agent's actions, and the notes are the agent's.
ATTEMPT_LIMITS = {'spent_on': 200, 'showed': 200, 'next': 300}
ATTEMPT_NOTES_SHOWN = 6
ATTEMPTS_NOTE = (
    'evidence.attempts is the controller\'s count of your attempts at this level. An attempt ends at a GAME_OVER%s, '
    'and the level then begins again from its first board. this_attempt is the attempt you are in and actions_so_far '
    'the actions it has taken. earlier lists every attempt that has ended: the actions it took, how it ended, and '
    'what you wrote about it then (spent_on, showed, next; the notes of the newest %d attempts are shown). '
    'completed_levels gives, for each level you have completed, the actions of the attempt that completed it and '
    'which attempt at that level it was (was_attempt). The controller counts actions and knows nothing else about '
    'the game. Read two things from it. If two or more attempts, here or on earlier levels, ended in GAME_OVER after '
    'about the same number of actions whatever you did in them, an attempt most likely cannot take more actions '
    'than that unless something on the board extends it: everything the level still needs then has to fit into what '
    'is left of this attempt, so spend its actions on what the level cannot be completed without, and do not repeat '
    'a test whose result an earlier attempt already showed. And next is what you began this attempt to do: if you '
    'find you are doing again what an earlier attempt did, go back to what you wrote there.')
ATTEMPT_ASK = (
    'Attempt %d at this level has just ended (%s) after %d action%s. Before you choose an action, write attempt_note '
    'about that attempt as a whole; the controller keeps it in evidence.attempts while you are on this level. '
    'spent_on: what most of its actions went into. showed: what it established that you did not know when it began, '
    '"nothing new" if nothing. next: what you will do in the attempt beginning now that no earlier attempt at this '
    'level did, and why that should end differently; if an earlier note in evidence.attempts already said the same, '
    'say what kept you from it.')
# In place of LESSON_ASK once lessons exist: the attempt has its own note, so a game over that a lesson already
# explains need not take another place in the list.
LESSON_ASK_OPTIONAL = (
    'Your last attempt ended in GAME_OVER at %s. game_over_lesson is optional on this turn: write it only if this '
    'GAME_OVER teaches something that no lesson in evidence.game_over_lessons says yet (rule: what causes a game '
    'over, as a general rule about the objects involved; applies_when: how to tell, on any board, before acting, '
    'that an action would end the same way; both so that they hold anywhere in this game, and no route). If a '
    'lesson there already explains it, leave game_over_lesson out; what the attempt has to teach goes into '
    'attempt_note.')
# The agent's own restart (config.attempts_restart): the two cases the user set on 2026-12-10.
RESTART_ALLOWED = ('Do not reset (action 0), except to restart the current level in one of the two cases the '
                   'procedure names. ')
RESTART_CASES = ('no_way_left', 'new_way')
RESTART_REASON = 400
RESTART_NOTE = (
    'You may restart this level yourself in two cases only. To do it, choose action 0 with empty action_data and '
    'write restart and attempt_note in the same reply. A restart puts the level back on its first board and ends '
    'the attempt; it counts as one action, and every action needed to get back to where you are now counts again. '
    'Case "no_way_left": you are certain that no sequence of actions from the current board can complete the level, '
    'because something the level cannot be completed without is gone or can no longer be used, and nothing on the '
    'board can bring it back. Not seeing how to go on is not this case: then look for what you have not tried or '
    'not used yet. Case "new_way": you have worked out a way to complete the level that differs from everything '
    'tried in this attempt and the earlier ones, you can name its steps, and it cannot be carried out from the '
    'current board. A guess is not this case: test it from where you are. In restart.reason say what on the board '
    'makes you certain (no_way_left) or what on the board keeps the new way from being carried out from here '
    '(new_way). attempt_note then describes the attempt you are ending (spent_on, showed) and what the next one '
    'will do (next). A restart is refused before your first action of an attempt. In every other situation play '
    'on and leave %s out.')
NOTE_WITH_RESTART = 'only together with a restart: spent_on (at most %d characters), showed (%d), next (%d)'
# The plan of an attempt (config.attempt_plan, config.attempt_untried; research/attempts_v1/plan_runs.py). In the first
# run of the attempts layer the levels left unsolved were lost on an idea: the agent did not act on what its own note
# said, kept one idea until the step bar ended the attempt, had no record of the attempt beyond the board and the last
# few actions, and took the nearest sub-goal first. So the note's free text "next" becomes a plan in steps, each reply
# says which step its action serves, the controller counts that beside the plan and asks for the plan again while the
# attempt runs, and after two ended attempts the next plan has to begin with something not tried yet. Nothing here
# names a game, a thing or a colour. The numbers were fixed on 2026-12-11, before any run with the switches, from the
# attempts that completed a level in the two whole-game runs of the layered harness (333 attempts over 25 games; the
# median takes 30 actions, 36 to 38% are over within 20 and 80 to 85% within 60):
#   REVIEW_FLOOR     a plan is not asked for again before this many actions, whatever it said it needed
#   REVIEW_CEILING   and after this many at the latest: an attempt still on one plan then is in the slowest fifth
#   OFF_PLAN_RUN     a quarter of the median attempt: so many actions in a row off the earliest open step ask for it too
#   UNTRIED_AFTER    ended attempts at a level from which a plan must begin with something untried
#   RELIED_SHOWN     ended attempts that rested on one rule from which the rule is shown as relied on by failures
PLAN_TEXT = {'spent_on': 200, 'showed': 200, 'idea': 200, 'order': 200}
PLAN_STEPS_FEWEST, PLAN_STEPS_MOST, PLAN_STEP_LENGTH, PLAN_NEEDS_MOST = 2, 6, 120, 999
REVIEW_FLOOR, REVIEW_CEILING, OFF_PLAN_RUN = 20, 60, 8
UNTRIED_AFTER, UNTRIED_LENGTH, NEVER_SHOWN, RELIED_SHOWN, PLANS_SHOWN = 2, 200, 8, 2, 3
PLAN_FIELDS = 'spent_on, showed, idea, same_idea, steps, needs, order'
ATTEMPTS_NOTE_PLAN = (
    'evidence.attempts is the controller\'s count of your attempts at this level. An attempt ends at a GAME_OVER%s, '
    'and the level then begins again from its first board. this_attempt is the attempt you are in and actions_so_far '
    'the actions it has taken. earlier lists every attempt that has ended: the actions it took, how it ended, what '
    'you wrote about it then (spent_on, showed) and, under plans_it_followed, each plan it followed in turn: its '
    'idea, how many of its steps you had marked done, the actions it ran for, and what you wrote when you replaced it '
    '(the notes of the newest %d attempts are shown, with the last %d plans of each). completed_levels gives, for each '
    'level you have completed, the actions of the attempt that completed it and which attempt at that level it was '
    '(was_attempt). The controller counts actions and knows nothing else about the game. If two or more attempts, '
    'here or on earlier levels, ended in GAME_OVER after about the same number of actions whatever you did in them, '
    'an attempt most likely cannot take more actions than that unless something on the board extends it: everything '
    'the level still needs then has to fit into what is left of this attempt.')
# What the plan block shows (on every turn with a plan), and how a reply uses it (on turns that write no new plan).
PLAN_TALLY_NOTE = (
    'evidence.attempts.plan is the plan you wrote for this attempt, with the controller\'s count beside it: for every '
    'step the actions you said served it and whether you have marked it done, actions_on_no_step, and '
    'actions_since_written beside needs, your own figure for the whole plan.%s earlier_plans_of_this_attempt lists the '
    'plans this one replaced, as under plans_it_followed. If attempts_that_followed_this_idea_and_ended is 2 or more, '
    'it is the idea that is in question, not how well it was carried out.')
RESTS_SHOWN = ' rests_on is the rule you said the idea depends on most.'
PLAN_STEP_NOTE = (
    'You wrote the plan looking at the attempt as a whole; a single board can pull you away from it. In step give the '
    'number of the plan step your action serves, or 0 if it serves none. In step_done give the number of a step whose '
    'result is visible on the board now; leave step_done out otherwise. Take the steps in their order: an action that '
    'serves a later step, or none, while an earlier step is not done needs a reason you can point to on the board. '
    'The controller asks for the plan again when the actions it said it needed are used up (not before %d actions, '
    'and after %d at the latest), when every step is marked done and the level is not completed, or when %d actions '
    'of yours in a row have not served the earliest step that is not done.')
# What a plan holds; said wherever one can be written, because every request is read on its own. %s: what same_idea compares with.
PLAN_FIELDS_TEXT = (
    'idea: the way of completing the level that the plan follows, in one sentence. same_idea: true if that is the '
    'idea %s, false if it is a different one. steps: %d to %d steps in the order you will take them, each ending in '
    'something you can see on the board. needs: how many actions the whole plan should take; count them. order: why '
    'the steps come in this order: what on the board could undo a step once it is done, or leave too few actions for '
    'a later step, and how this order avoids it.')
SAME_AS_ENDED, SAME_AS_REPLACED, SAME_AS_SO_FAR = ('the attempt that just ended was following', 'of the plan it replaces',
                                                   'you have been following in this attempt')
RESTS_ASK = (' rests_on: the number of the rule in evidence.rules that the idea depends on most, 0 if it depends on '
             'none.')
PLAN_ASK = (
    'Attempt %d at this level has just ended (%s) after %d action%s. Before you choose an action, write attempt_note; '
    'the controller keeps it in evidence.attempts while you are on this level. spent_on: what most of that attempt\'s '
    'actions went into. showed: what it established that you did not know when it began, "nothing new" if nothing. '
    'Then the plan of the attempt beginning now. %s%s In step give the step of this new plan that your action on this '
    'turn serves.')
REVIEW_ASK = (
    'A review of your plan is due: %s. Before you choose an action, write attempt_note again. spent_on and showed are '
    'now about the part of this attempt since the plan in evidence.attempts.plan was written. Then the plan from the '
    'current board on, which takes its place. %s%s If the plan still holds, write the steps that remain and what they '
    'now need. If your actions left the plan, decide which was right, the plan or the actions, and write the plan you '
    'will follow from here. On this turn step means the step of the plan you write now that your action serves, and '
    'step_done is not used.')
REVIEW_ASK_NO_PLAN = (
    'This attempt has no plan yet. Before you choose an action, write attempt_note. spent_on and showed are about '
    'this attempt so far. Then the plan from the current board on. %s%s In step give the step of this plan that your '
    'action on this turn serves.')
# After UNTRIED_AFTER ended attempts. %s: where the request lists what was never tried.
UNTRIED_ASK = (
    '%d attempts at this level have ended without completing it. Whatever plan you write now, its first step must be '
    'a test of something you have not done on this level yet, and untried names it. Choose one: %s, or test directly '
    'the rule your idea rests on. Take the one most likely to matter. In untried say what you will do and what result '
    'would change the plan. If nothing is listed and no rule is left untested, write "nothing left untried" and why.')
UNTRIED_THINGS = ('act on a kind of thing that no action of yours has touched (evidence.attempts.never_acted_on lists '
                  'the kinds of thing on this board at or beside none of which anything has happened in any attempt '
                  'at this level, each with where one of them is), use an action you have not used on this level '
                  '(actions_never_used_here)')
UNTRIED_ACTIONS = 'use an action you have not used on this level (evidence.attempts.actions_never_used_here)'
UNTRIED_WITH_RESTART = (
    ' If you restart now, %d attempts at this level will have ended without completing it, so the note written with '
    'the restart also needs untried: a test of something you have not done on this level yet, which the plan of the '
    'next attempt begins with, and the result that would change the plan. Choose one: %s, or test directly the rule '
    'your idea rests on.')
RELIED_NOTE = (
    'evidence.attempts.rules_relied_on lists rules that the plans of attempts at this level rested on when they ended '
    'without completing it, with how many such attempts. A rule recorded on an earlier level may not hold on this '
    'one, and a rule can be wrong in what it leaves out. Do not build the next plan on a rule listed there as it '
    'stands: test it on this level, then write it anew in rule_notes (replaces: its number), corrected where the test '
    'showed it wrong and as it was where the test showed it right, which also takes it off this list; or plan '
    'without it.')
REVIEW_NO_PLAN = 'this attempt has no plan yet'
REVIEW_ALL_DONE = 'every step is marked done and the level is not completed'
REVIEW_OFF_PLAN = 'your last %d actions did not serve step %d, the earliest step that is not done'
REVIEW_USED_UP = 'it has run for %d actions, you gave the whole plan %d, and the level is not completed'
REVIEW_LONG = 'it has run for %d actions, the longest a plan stands before it is looked at again (you gave it %d)'
NOTE_WITH_RESTART_PLAN = (
    'only together with a restart: spent_on (at most %d characters), showed (%d), then the plan of the next attempt: '
    'idea (its way of completing the level, one sentence, %d), same_idea (true if that is the idea of the attempt '
    'you are ending), steps (%d to %d in the order you will take them, each ending in something visible on the board, '
    'each at most %d characters), needs (the actions the whole plan should take, a whole number), order (why this '
    'order: what could undo a step or leave too few actions for a later one, %d)')
NEXT_IN_RESTART_NOTE = 'and what the next one will do (next)'
PLAN_IN_RESTART_NOTE = 'and gives the plan of the next one (idea, same_idea, steps, needs, order)'
# (time_guard) after a reply lost on a turn that asks for a plan: the plan is still required, and may be rough
LOST_PLAN_NOTE = (' The plan is still required on this turn: write the steps you already have in mind, however '
                  'rough; it is looked at again at the next review.')
# Time guard (config.time_guard). A reply that takes longer than the time limit is lost with everything in it.
SLOW_SHARE = 0.75
SLOW_NOTE = (
    'Your last reply took %d of the %d seconds a reply may take. A reply that is not finished within that time is '
    'lost with everything in it, and the turn has to be answered again. When a question cannot be settled by '
    'thinking it through in that time, choose the action whose result settles it.')
LOST_NOTE = (
    'A reply of yours to this turn did not arrive within the %d seconds a reply may take, so it was lost%s. Answer '
    'now from what you already know. Do not work out the whole level: choose one action whose result you can use, '
    'and if you cannot decide, the cheapest test of what you are least sure of. Every field this request asks for '
    'is still required; keep what you write in them short.')
# Conclusions held against what was tested (config.restart_tested, config.plan_budget; 2026-12-12). In the test of the
# attempt plan the agent treated its picture of a level as complete: it restarted as "no way left" from the part of a
# level it had on screen, and it spent a limited budget on a route whose cost it had not worked out. So a restart for
# "no way left" is held once, before it is made, against the controller's own record of what was tried on the level,
# and a plan says what the attempt can still take and is looked at again when half of that is used. Nothing here
# names a game, a thing or a colour, and no number is new: a review at half of the agent's figure keeps to
# REVIEW_FLOOR like every other review.
# (Three earlier forms of the first were dropped before any run with the model, on the logs of the two finished tests,
# the local game and an independent review. One asked only about the board in front of the agent: it let through the
# restart it was written for. One accepted a restart once the last few actions had tried every action: followed to
# the letter it was satisfied after three actions on the spot. One let nothing but the record decide: on the saved
# trials it would not have accepted one "no way left" outside a game of clicks, because the board in front of the
# agent nearly always has an action never taken from it; it took the case away while the request still offered it,
# and a reply sent back three times on one turn ends the game. So the record is put to the agent once, and the agent
# decides.)
TESTED_NOTE = (
    ' The first time you send a no_way_left restart on a turn, the controller holds it against its own record of '
    'this level: for every board, the actions taken from it in any attempt and the board each led to (a click is '
    'followed as a move but does not count as an action tried). If an action the game offers was never taken from '
    'the current board, or from a board your earlier moves led to from here, the restart is sent back and names the '
    'nearest such board. You then decide on the same turn: play on and try it, or send the restart again and say in '
    'restart.reason why it cannot lead to anything new.')
TESTED_MARK = 'restart sent back once:'
TESTED_BACK_HERE = (
    TESTED_MARK + ' "no way left" covers all that can be reached. By the controller\'s record you never tried %s '
    'from this board. If %s could show something new, play on and try it. If still certain, send the restart again '
    'now and say in restart.reason why %s.')
TESTED_BACK_NEAR = (
    TESTED_MARK + ' "no way left" covers all that can be reached. By the controller\'s record, from this board %s '
    '(%s you made before; %s may not lead there again) led to a board where you never tried %s. If that could show '
    'something new, play on and try it. If still certain, send the restart again now and say in restart.reason why '
    'not.')
TESTED_PATH_SHOWN = PLAN_STEPS_MOST     # a way there of more moves than this is counted, not written out (no new number: as many as a plan has steps)
LEFT_ASK = (
    ' left: how many more actions the attempt this plan is for can take (the next attempt, if this reply restarts '
    'the level), as far as the board or the length of earlier attempts (evidence.attempts) tells you; 0 if nothing '
    'tells you. If needs is more than left, the plan cannot be finished as written: say in order how it deals with '
    'that, or write a shorter one.')
LEFT_SHOWN = (' left_when_written is your own figure for the actions the attempt could still take when you wrote the '
              'plan, and left_by_that_figure is the same figure less the actions taken since.')
LEFT_REVIEW_NOTE = ' Where the plan gave left, it also asks when half of those actions are used (not before %d actions).'
LEFT_IN_RESTART_NOTE = (', left (the actions the next attempt can take as far as you can tell, a whole number from 0 '
                        'to %d, 0 if nothing tells you)')
REVIEW_HALF = ('it has used %d of the %d actions you said the attempt had left when you wrote it: check that what '
               'remains of the plan fits what remains of the attempt')
REVIEW_OVER = ('it has run for %d actions and you said the attempt had %d left when you wrote it: that figure was too '
               'low, give a new one')
assert NEXT_IN_RESTART_NOTE in RESTART_NOTE
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')


def plan_contract(rests=False, untried=False, budget=False):
    """What attempt_note holds with attempt_plan, as the output contract says it."""
    note = {**{name: 'at most %d characters' % n for name, n in PLAN_TEXT.items() if name != 'order'},
            'same_idea': 'true|false',
            'steps': ['%d to %d steps in order, each at most %d characters' % (PLAN_STEPS_FEWEST, PLAN_STEPS_MOST, PLAN_STEP_LENGTH)],
            'needs': 'whole number of actions, 1 to %d' % PLAN_NEEDS_MOST,
            **({'left': 'whole number of actions, 0 to %d; 0 if nothing tells you' % PLAN_NEEDS_MOST} if budget else {}),
            'order': 'at most %d characters' % PLAN_TEXT['order']}
    if rests:
        note['rests_on'] = 'number of a rule in evidence.rules, or 0'
    if untried:
        note['untried'] = 'at most %d characters' % UNTRIED_LENGTH
    return note


def lower_effort(effort, steps):
    """The effort `steps` below `effort`, never below the lowest (time_guard: one step for each reply lost on a turn)."""
    return EFFORTS[max(0, EFFORTS.index(effort) - steps)]


def brief_ask(level, board_shown):
    """The request for a brief on the first turn of a level, with or without the board that completed the last one."""
    return (BRIEF_OPEN % level + (BRIEF_WON_SHOWN if board_shown else BRIEF_WON_UNSEEN) % (level - 1)
            + BRIEF_LEAST + BRIEF_REST)


NEW_NOTE = ('In evidence.things a look marked new was on no earlier level of this game. The controller compares looks '
            'from the cells alone: a known thing in another colour or shape is marked new as well, so the mark is a '
            'pointer, not a finding.')
# The benchmark's own rule (ARC-AGI-3 scoring methodology), with nothing about how to play.
OBJECTIVE = (' Scoring: only completed levels score. A completed level scores (H / A) squared, capped at 1.15, '
             'where A is the number of actions you used on that level and H is the number a person needed when '
             'playing it for the first time. Every action you send counts in A, including one that changes nothing.')
GAME_OVER_NOTE = ('evidence.game_overs keeps every earlier action on this level that ended in GAME_OVER, with the '
                  'board before it and the board it produced. It stays available as evidence however long ago it '
                  'happened: cite its transition_id.')

# Memory redesign (research/memory_redesign_v1). Nothing below names a game, a thing or a colour.
BETWEEN_SAMPLES, BETWEEN_RUNS = 4, 16
BETWEEN_WHOLE_SHARE = 1 / 8     # more of the board than this unlike both boards in one frame: an effect across the board
BETWEEN_NOTE = ('An action can return several frames, and you are sent only the last one. Where the frames before it '
                'showed something that neither the board the action was taken on nor the board it ended on shows, the '
                'history entry has seen_in_between (kept for your %%d most recent actions). frames_returned is how many '
                'frames came back. steady lists the cells that looked the same in every frame before the last. passing '
                'gives up to %d of the frames that showed something else, in order (frames are numbered from 1), each '
                'with its cells that differed from both boards, the steady ones aside. Cells are runs '
                '[x_first, x_last, y, colour]; where there are too many to list you are given how many cells, their '
                'colours and their box [x_first, y_first, x_last, y_last] instead. across_the_board means that more than '
                'an eighth of the board differed for a moment (a flash, or the whole view changing); nothing is listed '
                'then. A thing that moves further than its own size also shows here on its way: that is the same thing '
                'in transit. What these frames showed is an observation like any other: it can show what an action did '
                'when the final board alone says nothing changed.' % BETWEEN_SAMPLES)
NOTE_LIMIT, NOTE_LENGTH = 12, 240
NOTES_NOTE = ('evidence.level_notes are your notes about this level, each with its number. The controller keeps them '
              'until the level is completed, through a GAME_OVER and restart as well. They are not part of your '
              'hypotheses list, which you rewrite every turn and which is for what you are working out right now. Put '
              'here what you would otherwise have to find out twice: where a thing or a place is that the board no '
              'longer shows, said so that you can find it again; what a thing or a place on this level turned out to '
              'do; what you tried that did not work, and why; how far a plan of several steps has got. level_notes is '
              'optional: add an item when you have '
              'learned such a fact and evidence.level_notes does not hold it yet, or holds it wrongly. note: at most '
              '%d characters. open: true for a question you have not settled yet, false for a fact; when an observation '
              'settles an open note, replace it with what you found. replaces: the number of the note this one corrects '
              'or covers, or 0 to add it. At most %d notes are kept; once the list is full a new note has to replace '
              'one. What holds on other levels too belongs in rule_notes, not here.' % (NOTE_LENGTH, NOTE_LIMIT))
PAST_NOTES_NOTE = ('evidence.notes_of_completed_level are your notes from the level you have just completed, shown this '
                   'once and without numbers: they can no longer be replaced. Whatever in them will hold on later levels '
                   'belongs in rule_notes now.')
ROOMY_RULE_LIMIT, ROOMY_LESSON_LIMIT = 20, 8
RULES_NOTE_ROOMY = RULES_NOTE.replace('At most %d rules' % RULE_LIMIT, 'At most %d rules' % ROOMY_RULE_LIMIT)
assert RULES_NOTE_ROOMY != RULES_NOTE
RULES_FULL_NOTE = ('evidence.rules is full (%d rules). A rule_notes item now has to replace a rule: set replaces to the '
                   'number of the rule it corrects or covers. Two rules that say nearly the same thing can be written as '
                   'one to make room. A fact about one level only belongs in level_notes instead.')
RULES_FULL_NOTE_PLAIN = RULES_FULL_NOTE.replace(' A fact about one level only belongs in level_notes instead.', '')
assert RULES_FULL_NOTE_PLAIN != RULES_FULL_NOTE
LESSONS_NOTE_TIDY = ('evidence.game_over_lessons are the lessons you wrote after earlier GAME_OVERs in this game, each with '
                     'its number and with game_overs, the number of game overs it stands for. The controller keeps them for '
                     'you; they are not part of your hypotheses list. At most %d are kept.' % ROOMY_LESSON_LIMIT)
LESSON_MERGE_NOTE = ('If this GAME_OVER has the same cause as one of your game_over_lessons, do not write a second lesson '
                     'for it: set game_over_lesson.replaces to that lesson\'s number and write the lesson again, corrected '
                     'by what this game over adds; game_overs then counts how often it has happened. A lesson that did not '
                     'keep you from the same game over is worth rewording so that it can be checked before acting: which '
                     'action, in which situation, ends the game. If the cause is a new one, set replaces to 0. Once the '
                     'list is full, a lesson added with replaces 0 pushes out the lesson that was written longest ago.')
STABLE_TURNS = 3
SEEK_NOTE = ('evidence.unknowns is what you have not accounted for yet on this level. looks_without_note: the looks on '
             'the board that you have written no note for (a look that appeared after the level began is listed once it '
             'has been there on %d of your turns, and cells the controller reads as a step counter are left out). '
             'changed_by_your_last_action: those among them that your last action changed or, when it changed anything, '
             'clicked. open_notes: the numbers of your open level notes. Then how many actions have been taken on this '
             'level, and how many since you last recorded anything (a rule, a note on a look, a level note, a lesson or '
             'a new brief). Completing a level usually depends on something in that list. Every turn, before you choose, '
             'ask whether your last action showed something that your rules and notes did not lead you to expect. If it '
             'did, write it down now: as a rule or a note if you can say what it is, as an open level note if you cannot '
             'yet. Unless you already know actions that complete the level, choose the action that finds out most '
             'cheaply what one unknown does. An unknown is settled by an observation, not by its resemblance to '
             'something you know. When a look named in changed_by_your_last_action did something you can describe, '
             'write thing_note for it in this reply.' % STABLE_TURNS)
SEEK_CHECK_ASK = ('In thing_check say which thing your action is aimed at, and either which unknown it tests or which '
                  'rule or note makes you expect it to bring the level closer to completion. If a thing has the same '
                  'look as one whose effect you have seen, say whether using it would serve the goal here.')

# Fresh look (research/logic_test_v1). The turn is the input "whole_level_no_notes" of the solve test of
# 2026-11-30, word for word: research/logic_test_v1/fresh_look_runs.py checks that the requests built here equal
# the requests that test sent. Nothing below names a game, a thing or a colour.
FRESH_LONGEST = 200             # most actions in one list
FRESH_HISTORY = 300             # most actions of the level shown; the test showed whole levels of up to 279
FRESH_SYSTEM = (('Choose exactly one currently legal action.',
                 'This turn you do not choose one action: you write the whole list of actions, in order, that '
                 'completes the current level from the current board.'),
                ('Never reset (action 0).',
                 'Action 0 (RESET) restarts the current level and counts as an action; you may use it in the list.'))
FRESH_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['why', 'plan'], 'properties': {
    'why': {'type': 'string', 'minLength': 1, 'maxLength': 1500},
    'plan': {'type': 'array', 'minItems': 1, 'maxItems': FRESH_LONGEST, 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['action_id', 'action_data'], 'properties': {
            'action_id': {'type': 'integer', 'minimum': 0, 'maximum': 7},
            'action_data': {'type': 'object', 'additionalProperties': False, 'properties': {
                'x': {'type': 'integer', 'minimum': 0, 'maximum': 63},
                'y': {'type': 'integer', 'minimum': 0, 'maximum': 63}}}}}}}}
FRESH_CONTRACT = {'why': 'at most 1,500 characters: how this level is completed as you now understand it, and how the '
                         'list does it',
                  'plan': [{'action_id': 'integer from 0 to 7, legal when its turn comes',
                            'action_data': 'x,y for ACTION6; otherwise {}'}]}
# what the agent wrote itself (left out of the turn) and what the controller builds (kept)
FRESH_OWN_NOTES = ('hypotheses', 'no_effect_lessons', 'game_over_lessons', 'rules', 'level_brief')
FRESH_KEPT = ('current', 'history', 'history_omitted', 'things', 'completed_level', 'no_effect_case')
FRESH_WHOLE = ('evidence.history holds every action taken on this level so far, in order (t%d to t%d), each '
               'with the cells it changed. An action 0 in it is a restart of the level. evidence.level_start '
               'is the board the level began on, before t%d. The actions of earlier levels are left out.')
FRESH_PART = ('evidence.history holds the last %d actions taken on this level, in order (t%d to t%d), each with the '
              'cells it changed; the level has taken %d so far. An action 0 in it is a restart of the level. '
              'evidence.level_start is the board the level began on, before t%d. The actions of earlier levels are '
              'left out.')
FRESH_THINGS = ('evidence.things lists what is on the board apart from the large ground regions. The controller '
                'finds it from the cells alone and knows nothing about the game. Things are grouped by look: '
                'the same shape and colours, however turned or mirrored. Each instance has its box [x_first, '
                'y_first, x_last, y_last] and the last action at which its own cells changed (changed_at) or '
                'cells right beside it changed (beside_change_at); untouched means neither has happened on '
                'this level.')
FRESH_CASE = ('evidence.no_effect_case keeps an action of yours that left the board as it was (cells the '
              'controller reads as a step counter aside), with that board and the actions you have taken '
              'since. in_between says, for each such action, what the frames returned before the last one '
              'showed: an action can do something on the way and still end on the same board.')
FRESH_WON = 'evidence.completed_level is the last board of the level before this one, kept by the controller.'
FRESH_ASK = (
    'Write plan: the actions that complete this level, in order, starting from evidence.current. They are '
    'carried out one after another on the game exactly as written. You get no turn in between and see no board '
    'in between, so each action has to be right for the board the actions before it leave.',
    'The list stops counting as soon as the level is completed; actions after that are ignored. If a GAME_OVER '
    'happens while the list runs, the controller restarts the level (one action) and goes on with your next '
    'action from the board the level began on.',
    'At most %d actions. An action has to be one the game offers when its turn comes (evidence.current lists '
    'the ones offered now), or 0.' % FRESH_LONGEST,
    'In why, say first how the level is completed as you now understand it, then how the list does it.')
# How the turn's statement is kept afterwards: as the agent's one note, which it rewrites on its next own turn.
FRESH_KEPT_AS = 'Written at o%d after reading every action of this level again without my earlier notes: '

# The fresh look in cycles (config.fresh_look_cycles), 2026-11-30. Written after the first runs from the stuck
# positions (research/logic_test_v1/cycle_runs.py): one look often came close and the normal turns after it did
# not finish, a level's board had sometimes been used up, and things on the board had never been tried. Once a
# level has brought its first look the agent stays in such turns until the level is completed. Nothing below
# names a game, a thing, a colour or what an action does.
CYCLE_LONGEST = 40              # most actions in one list
CYCLE_IDLE = 3                  # this many listed actions in a row that leave the board as it was end the list
CYCLE_UNTRIED = 8               # most entries in untried
CYCLE_SYSTEM = (('Choose exactly one currently legal action.',
                 'This turn you do not choose one action: you write a list of actions, in order, which the '
                 'controller then carries out for you.'),
                FRESH_SYSTEM[1])
CYCLE_SCHEMA = {'type': 'object', 'additionalProperties': False,
                'required': ['why', 'untried', 'idea', 'start', 'plan'], 'properties': {
                    'why': {'type': 'string', 'minLength': 1, 'maxLength': 1500},
                    'untried': {'type': 'array', 'maxItems': CYCLE_UNTRIED,
                                'items': {'type': 'string', 'minLength': 1, 'maxLength': 200}},
                    'idea': {'type': 'string', 'minLength': 1, 'maxLength': 300},
                    'start': {'type': 'string', 'enum': ['restart', 'continue']},
                    'plan': {**FRESH_SCHEMA['properties']['plan'], 'maxItems': CYCLE_LONGEST}}}
CYCLE_CONTRACT = {'why': 'at most 1,500 characters: how this level is completed as you now understand it, what you '
                         'are unsure of, and how the list follows from that',
                  'untried': ['at most %d short strings: what has never been tried on this level, each named by its '
                              'position; [] if nothing is left' % CYCLE_UNTRIED],
                  'idea': 'at most 300 characters: the one idea this list tests or carries out',
                  'start': 'restart or continue',
                  'plan': FRESH_CONTRACT['plan']}
CYCLE_USED = ('evidence.actions_used counts, for each action the game offers now or that was sent on this level, how '
              'often it was sent on this level and how often it left the board as it was (cells the controller reads '
              'as a step counter aside); for ACTION6 also how many different cells were clicked.')
CYCLE_EARLIER = ('evidence.earlier_looks lists the turns like this one you already had on this level: the idea each '
                 'list tested, where it started, the actions it took (their t-numbers in evidence.history) and how it '
                 'ended. None of them completed the level.')
CYCLE_IDEA = 'idea: the one idea this list tests or carries out, in a sentence.'
CYCLE_NOT_AGAIN = (' An idea in evidence.earlier_looks did not complete the level: do not test it again unless you '
                   'say what is different this time.')
CYCLE_ASK_FIRST = (
    'This level has taken far more actions than it should have, so what has been tried so far is not what '
    'completes it. Read the whole history before you plan: what each action did, from the board the level began on.',
    'untried: go through evidence.things and the actions the game offers, and list what has never been tried on '
    'this level: a kind of thing that no action has changed, moved or been used on or right beside; an action '
    'never used on or beside a kind of thing; a part of the board never entered or clicked. Name each by its '
    'position. At most %d, the ones most likely to matter first; an empty list if nothing is left. Do not rule a '
    'thing out because of what it looks like: only the recorded effect of an action shows what a thing does.'
    % CYCLE_UNTRIED,
    'If the history shows how the level is completed, write the list that completes it. If it does not, do not '
    'write another variant of what has already failed: write a short list that tries what is untried, the most '
    'promising first, so that its result shows something new.')
CYCLE_ASK_LAST = (
    'start: where the list begins. "restart": the controller first restarts the level (one action) and your list '
    'starts on evidence.level_start. "continue": the list starts on evidence.current. Choose "restart" unless you '
    'are sure that the level can still be completed from the current board and that your list does it: after this '
    'many actions the board may have lost something the level needs (moves, energy or time used up, pieces moved '
    'or gone), and evidence.level_start is the board whose behaviour the history shows from its first action.',
    'plan: the actions, in order. They are carried out one after another on the game exactly as written. You get '
    'no turn in between and see no board in between, so each action has to be right for the board the actions '
    'before it leave. At most %d actions. An action has to be one the game offers when its turn comes '
    '(evidence.current lists the ones offered now), or 0.' % CYCLE_LONGEST,
    'The list ends when the level is completed, when a GAME_OVER happens (the controller then restarts the '
    'level), when its next action is not offered, or when %d of its actions in a row leave the board as it was. '
    'If the level is not completed then, you get a turn like this one again, with everything the list did added '
    'to the history. So a list that tests one thing well is worth more than a long one.' % CYCLE_IDLE,
    'In why, say first how the level is completed as you now understand it and what you are unsure of, then how '
    'the list follows from that.')

# The cycles with turns of the agent's own in between (config.fresh_look_own_turns), 2026-12-01. Written after
# the cycles were played from all sixteen positions (research/logic_test_v1/cycle_runs.py). Staying in looks kept
# the agent from what it had written down on earlier levels of the game, which a look does not see; and where a
# level's history already showed how it is completed, asking first for what is untried cost actions. So the
# first look a level gets asks what the first fresh look asked, a list ends as the cycles' lists end, and normal
# turns with the agent's own notes follow every list. Nothing below names a game, a thing, a colour or what an
# action does.
TURNS_ENDS = ('The list ends when the level is completed, when a GAME_OVER happens (the controller then restarts '
              'the level), when its next action is not offered, or when %d of its actions in a row leave the board '
              'as it was. If the level is not completed then, normal turns follow, one action each.' % CYCLE_IDLE)
TURNS_ASK = (FRESH_ASK[0], TURNS_ENDS, FRESH_ASK[2], FRESH_ASK[3])
TURNS_WAS = ('If the level is not completed then, you get a turn like this one again, with everything the list did '
             'added to the history.')
TURNS_NOW = ('If the level is not completed then, normal turns follow, one action each, and after %d actions a turn '
             'like this one comes again, with everything done since added to the history.')
TURNS_IDEA = 300                # characters of the first look's statement that later looks are shown as its idea


# Expectation checks (config.expect_checks): before every action the agent says what the action will change and
# where; the controller compares the box with the board that results. A belief the agent acts on becomes a test
# it can fail, and a failure is put in front of it with what there is to compare.
EXPECT_LENGTH, REVIEW_LENGTH = 200, 400
EXPECT_NOTE = ('expect: before your action is sent, say what it will change. change names the difference you expect on '
               'the board; where is the smallest box [x0, y0, x1, y1] of cells in which that difference will show, or '
               'null if you expect no cell to change; rule is the number of the rule in evidence.rules the expectation '
               'rests on, or 0 if it rests on none. After the action the controller compares the box with the board '
               'that results (the step counter aside) and tells you on your next turn if the expectation did not come '
               'true. An expectation is a test of what you believe: state it so that it would fail if the belief were wrong.')
EXPECT_RULES_NOTE = ('A rule in evidence.rules with "expectations" has been relied on: held and failed count the '
                     'expectations resting on it that came true and that did not. A rule whose expectations fail is '
                     'wrong or incomplete: replace it in rule_notes once you know what is missing.')
EXPECT_FAILED_NOTE = ('evidence.expectation_failed: your last action did not do what you expected. It gives your '
                      'expectation, the cells that did change, how many expectations in a row have failed, and, where '
                      'there is one, the last action of the same kind whose expectation came true, with the board it '
                      'was taken on. Before you repeat that kind of action, compare that board with the current one and '
                      'find the condition that held then and does not hold now: where the acting piece is, which way it '
                      'faces, its size or state, what is selected, what lies between it and its target, the order of the '
                      'inputs. In expect_review say which condition you think it is and what you will do to check it.')
# Revisit notes (config.revisit_notes): the controller says when the board in front of the agent is one it has
# been on before on this level, what it chose from it then and where that led, and how long no action has
# reached a board new to the level.
REVISIT_FLOOR = 3       # shown from the third time on a board
LOOP_WINDOW = 20        # or when this many actions in a row have reached no board new to the level
REVISIT_SHOWN = 8       # most actions listed
PLAN_LENGTH = 400
REVISIT_NOTE = ('evidence.seen_before: you have been on this exact board before on this level (the step counter aside), '
                'or your recent actions have reached no board you had not already seen on it. It lists how often you '
                'have been here, the actions you chose from here and where each led, and how many actions have passed '
                'since one reached a new board. Choosing again an action that led back here or to a board you already '
                'know repeats what has been tried, unless something the board does not show has changed since (a hidden '
                'state, a timer, the order of earlier inputs): if you think so, say what. Otherwise the explanation of '
                'the level behind those choices has been tested and has not completed it. In change_of_plan say what '
                'different explanation you are testing now and how this action tests it.')

# The first planner (config.plan_ahead; planner.py), 2026-12-03. Written after the first experiment of the two
# switches above: there the check of an expectation passed whenever any cell in its box changed, and every board
# looked new while a step bar ticked. Here what is checked is a statement of the agent's own that the controller
# can work out cell by cell, on every earlier action it applies to. Nothing below names a game, a thing, a colour
# or what an action does.
MECHANIC_NOTE = (
    'mechanic (optional): how one piece moves, written so that the controller can check it. piece.colours are the hex '
    'digits of the colours the piece is drawn in and piece.at is [x, y], one of its cells on the current board: the '
    'controller follows the connected group of those colours from there, by its shape. onto are the colours of cells '
    'the piece can move onto. Each move says that the action shifts the whole piece by [dx, dy] cells when every cell '
    'it would enter is of a colour in onto, and leaves it where it is otherwise. evidence.mechanics lists the mechanics '
    'kept (at most %d), where each piece is now, and for each move how it did on every earlier action of this level '
    'where the piece could be followed: applied, held, held_with_a_shift, failed, and the last failures with where the '
    'piece was and what happened instead. A move that failed is wrong or incomplete: write the mechanic again '
    '(replaces: its number) with the shift or onto corrected; it is then checked afresh against the same earlier '
    'actions. A piece that changes shape or size is no longer followed: write a mechanic for the piece as it is now. '
    'Write a mechanic only for something whose movement you have seen.')
ROUTE_NOTE = (
    'route (optional): {mechanic, to: [x, y], send}. A move is reliable once it has shifted its piece as written %d '
    'times on this level and has never failed. The controller searches the shortest sequence of the mechanic\'s '
    'reliable moves that brings the piece onto the cell to, the rest of the board taken as it is now. With send false '
    'nothing of it is sent: your own action is sent, and on your next turn evidence.route gives the route, its length '
    'and, where a step bar is known, the bar cells it would use and those left. With send true the route is sent in '
    'place of your action, one action at a time and at most %d before your next turn; after each the controller checks '
    'that the piece is where the move says and that no other cell changed (step bars aside), and stops the moment '
    'either is not so; evidence.route then says how far it got and what differed. If no move is reliable, if the '
    'piece is already as near as the moves bring it, or if a step bar would run out before the route ends, nothing of '
    'it is sent and your own action is sent (although_bar_short: true sends it all the same). A cell the moves cannot '
    'enter is approached as near as they reach: the step into it is yours to take.')
ROUTE_SHOWN_NOTE = 'evidence.route: what became of the route you last asked for.'
BARS_NOTE = ('evidence.step_bars: lines of cells the controller has seen change once each, in order, as actions were '
             'taken (a counter, a timer or a budget), with the cells still unspent and the bar cells each kind of '
             'action has used on this level. It is an estimate from the boards, not a rule of the game.')


def shown_cells(frame, mask):
    """Cells of `frame` under `mask` as runs [x_first, x_last, y, colour], or a count and a box when there are many."""
    import numpy as np
    ys, xs = np.nonzero(mask)
    runs = []
    for y, x in zip(ys.tolist(), xs.tolist()):
        value = int(frame[y, x])
        colour = HEX[value] if 0 <= value < 16 else str(value)
        if runs and runs[-1][2] == y and runs[-1][1] == x - 1 and runs[-1][3] == colour:
            runs[-1][1] = x
        else:
            runs.append([x, x, y, colour])
    if len(runs) > BETWEEN_RUNS:
        return {'cells': int(len(xs)), 'colours': ''.join(sorted({run[3] for run in runs})),
                'box': [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]}
    return runs


def frames_between(before, frames, ignore=None):
    """What the frames before the last one showed that neither the board the action was taken on nor the final
    board shows, or None when they showed nothing of the kind. The model is otherwise never sent those frames.

    steady: the cells that held one colour, different from both boards, in every frame before the last.
    passing: up to BETWEEN_SAMPLES of the frames that showed something else, spread evenly from the first to the
    last, each with its other cells that differed from both boards.
    across_the_board: in some frame more than BETWEEN_WHOLE_SHARE of the board differed from both boards (a
    flash, the view moving). Nothing is listed then: such an effect says little cell by cell, and a game may
    draw it differently each time, which a run continued from its saved replies could not repeat.
    ignore: cells to leave out (the step counter). Frames of another shape than the board are passed over."""
    import numpy as np
    base, last = np.asarray(before), np.asarray(frames[-1])
    if base.ndim != 2 or base.shape != last.shape:
        return None
    seen = []                                  # (frame number from 1, the frame, its cells unlike both boards)
    for number, frame in enumerate(frames[:-1], 1):
        frame = np.asarray(frame)
        if frame.shape != base.shape:
            continue
        only = (frame != base) & (frame != last)
        if ignore is not None and ignore.shape == only.shape:
            only &= ~ignore
        seen.append((number, frame, only))
    if not any(only.any() for _, _, only in seen):
        return None
    value = {'frames_returned': len(frames)}
    if max(int(only.sum()) for _, _, only in seen) > base.size * BETWEEN_WHOLE_SHARE:
        value['across_the_board'] = True
        return value
    steady = seen[0][2].copy()
    for _, frame, only in seen[1:]:
        steady &= only & (frame == seen[0][1])
    if steady.any():
        value['steady'] = shown_cells(seen[0][1], steady)
    moving = [(number, frame, only & ~steady) for number, frame, only in seen if (only & ~steady).any()]
    if moving:
        picks = sorted({round(k * (len(moving) - 1) / (BETWEEN_SAMPLES - 1)) for k in range(BETWEEN_SAMPLES)})
        value['passing'] = [{'frame': moving[k][0], 'cells': shown_cells(moving[k][1], moving[k][2])} for k in picks]
    return value


def system_prompt(config, restart=False):
    """restart: the agent's own restart is allowed in this request (attempts_restart, once the switch acts)."""
    base = SYSTEM.replace('Never reset (action 0). ', RESET_ALLOWED) if config.model_may_reset else SYSTEM
    if restart:
        base = SYSTEM.replace('Never reset (action 0). ', RESTART_ALLOWED)
    return (base + (HEX_NOTE if config.grid_encoding == 'hex_rows' else '')
            + (RESET_NOTE if config.resets_per_game else '')
            + (REPLAY_NOTE if config.replay_after_reset else '')
            + (OBJECTIVE if config.state_objective else ''))


def hex_rows(frame):
    import numpy as np
    frame = np.asarray(frame)
    if frame.ndim != 2 or frame.size == 0 or frame.min() < 0 or frame.max() > 15:
        return None
    rows = []
    for y, row in enumerate(frame):
        text = ''.join(HEX[int(v)] for v in row)
        # Row label and groups of 8: counting columns in an unbroken 64-character run drifted in the smoke run.
        rows.append('%02d|' % y + ' '.join(text[i:i + 8] for i in range(0, len(text), 8)))
    return rows


def prompt_observation(observation, encoding):
    """What the model reads. Evidence keeps observation_value; this only changes the prompt text."""
    if encoding == 'json':
        return observation_value(observation)
    rows = hex_rows(observation.latest_frame)
    if rows is None:  # outside the 16-colour palette: fall back to the exact integer form
        return observation_value(observation)
    return {'game_id': observation.game_id, 'state': observation.state.name,
            'levels_completed': observation.levels_completed, 'win_levels': observation.win_levels,
            'available_actions': list(observation.available_actions), 'full_reset': observation.full_reset,
            'intermediate_frames_omitted': len(observation.frames) - 1, 'final_frame': rows}


def changed_cells(before, after):
    import numpy as np
    old, new = np.asarray(before), np.asarray(after)
    if old.shape != new.shape:
        return {'shape_changed': True}
    ys, xs = np.nonzero(old != new)
    if not len(xs):
        return []
    # Same-row runs of cells with one (before, after) colour pair; a moved sprite is a few runs, not dozens of cells.
    runs = []
    for y, x in zip(ys.tolist(), xs.tolist()):
        pair = (HEX[int(old[y, x]) & 15] if old[y, x] < 16 else str(int(old[y, x])),
                HEX[int(new[y, x]) & 15] if new[y, x] < 16 else str(int(new[y, x])))
        if runs and runs[-1][2] == y and runs[-1][1] == x - 1 and (runs[-1][3], runs[-1][4]) == pair:
            runs[-1][1] = x
        else:
            runs.append([x, x, y, pair[0], pair[1]])
    if len(runs) > CHANGED_RUN_LIMIT:
        return {'cells': int(len(xs)), 'runs': len(runs), 'listed': False,
                'bounding_box': {'x_first': int(xs.min()), 'x_last': int(xs.max()),
                                 'y_first': int(ys.min()), 'y_last': int(ys.max())}}
    return runs


def compact_transition(transition, before, after, observation_ids=False):
    shown = prompt_observation(after, 'hex_rows')
    if observation_ids:
        shown = {'observation_id': 'o' + transition['transition_id'][1:], **shown}
    return {'transition_id': transition['transition_id'], 'action': transition['action'],
            'observed': transition['observed'], 'prediction_checks': transition['prediction_checks'],
            'changed_cells': changed_cells(before.latest_frame, after.latest_frame), 'after': shown}


def describe_citable(allowed):
    """Short form of the citable IDs for an error message, e.g. 't1-t40, o0-o40'."""
    def span(prefix):
        numbers = sorted(int(r[1:]) for r in allowed if r[:1] == prefix and r[1:].isdigit())
        if not numbers:
            return None
        if numbers == list(range(numbers[0], numbers[-1] + 1)) and len(numbers) > 2:
            return '%s%d-%s%d' % (prefix, numbers[0], prefix, numbers[-1])
        return ', '.join(prefix + str(k) for k in numbers[-20:])
    other = sorted(r for r in allowed if not (r[:1] in 'to' and r[1:].isdigit()))
    return ', '.join(p for p in (span('t'), span('o')) if p) + (', ' + ', '.join(other[:10]) if other else '') or 'none'


def response_schema(stage, config=None):
    """JSON Schema for structured output. Policy.parse still applies every semantic check.

    With the recovery switches off (or no config) this is the schema of the control. The recovery fields
    are optional here because one schema serves the whole run; parse requires them exactly when asked for.
    """
    rank = STAGES.index(stage)
    lowest = 0 if config is not None and (config.model_may_reset or config.attempts_restart) else 1
    properties = {'action': {'type': 'object', 'additionalProperties': False, 'required': ['action_id', 'action_data'],
        'properties': {'action_id': {'type': 'integer', 'minimum': lowest, 'maximum': 7},
                       'action_data': {'type': 'object', 'additionalProperties': False,
                                       'properties': {'x': {'type': 'integer', 'minimum': 0, 'maximum': 63},
                                                      'y': {'type': 'integer', 'minimum': 0, 'maximum': 63}}}}}}
    if rank >= 2:
        properties['hypotheses'] = {'type': 'array', 'maxItems': 8, 'items': {'type': 'object',
            'additionalProperties': False, 'required': ['id', 'statement', 'status', 'evidence_ids'],
            'properties': {'id': {'type': 'string', 'minLength': 1, 'maxLength': 64},
                           'statement': {'type': 'string', 'minLength': 1, 'maxLength': 1000},
                           'status': {'enum': ['tentative', 'supported_locally', 'contradicted']},
                           'evidence_ids': {'type': 'array', 'items': {'type': 'string'}}}}}
    if rank >= 3:
        properties['experiment'] = {'type': 'string', 'maxLength': 1000}
    if rank >= 4:
        properties['prediction'] = {'type': 'object', 'additionalProperties': False, 'required': list(PREDICATES),
                                    'properties': {p: {'type': ['boolean', 'null']} for p in PREDICATES}}
    if rank >= 5:
        properties['plan'] = {'type': 'array', 'maxItems': 4, 'items': {'type': 'string', 'maxLength': 500}}
    required = list(properties)
    if config is not None and (config.stall_window or config.stall_level_ratio):
        properties['recovery'] = {'type': 'object', 'additionalProperties': False, 'required': ['choice', 'reason'],
                                  'properties': {'choice': {'enum': ['continue', 'reset']},
                                                 'reason': {'type': 'string', 'maxLength': 1000}}}
    if config is not None and config.replay_after_reset:
        properties['replay'] = {'type': 'integer', 'minimum': 0}
    if config is not None and config.game_over_lessons:
        text = {'type': 'string', 'minLength': 1, 'maxLength': 600}
        properties['game_over_lesson'] = {'type': 'object', 'additionalProperties': False,
                                          'required': ['rule', 'applies_when'],
                                          'properties': {'rule': text, 'applies_when': text}}
        if config.tidy_stores:
            properties['game_over_lesson']['properties']['replaces'] = {'type': 'integer', 'minimum': 0}
        if config.game_over_choice:
            properties['game_over_choice'] = CHOICE_SCHEMA
        if config.lesson_check:
            properties['lesson_check'] = text
    if config is not None and config.progress_reflection:
        properties['progress_reflection'] = REFLECTION_SCHEMA
    if config is not None and config.no_effect_lessons:
        text = {'type': 'string', 'minLength': 1, 'maxLength': 600}
        if config.lesson_check:
            properties.setdefault('lesson_check', text)
        properties['no_effect_lesson'] = {'type': 'object', 'additionalProperties': False,
                                          'required': ['rule', 'applies_when', 'replaces'],
                                          'properties': {'rule': text, 'applies_when': text,
                                                         'replaces': {'type': 'integer', 'minimum': 0}}}
    if config is not None and config.object_ledger:
        properties['thing_check'] = {'type': 'string', 'minLength': 1, 'maxLength': 400}
        properties['thing_note'] = {'type': 'object', 'additionalProperties': False, 'required': ['look', 'does'],
                                    'properties': {'look': {'type': 'string', 'minLength': 1, 'maxLength': 3},
                                                   'does': {'type': 'string', 'minLength': 1, 'maxLength': 300}}}
    if config is not None and config.level_brief:
        short = {'type': 'string', 'minLength': 1, 'maxLength': 300}
        properties['level_brief'] = {'type': 'object', 'additionalProperties': False, 'required': list(BRIEF_LIMITS),
                                     'properties': {name: {'type': 'string', 'minLength': 1, 'maxLength': n}
                                                    for name, n in BRIEF_LIMITS.items()}}
        properties['rule_notes'] = {'type': 'array', 'maxItems': ROOMY_RULE_LIMIT if config.tidy_stores else RULE_LIMIT, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['rule', 'replaces'],
            'properties': {'rule': short, 'replaces': {'type': 'integer', 'minimum': 0}}}}
    if config is not None and config.level_notes:
        properties['level_notes'] = {'type': 'array', 'maxItems': NOTE_LIMIT, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['note', 'replaces'],
            'properties': {'note': {'type': 'string', 'minLength': 1, 'maxLength': NOTE_LENGTH},
                           'open': {'type': 'boolean'}, 'replaces': {'type': 'integer', 'minimum': 0}}}}
    if config is not None and config.expect_checks:
        properties['expect'] = {'type': 'object', 'additionalProperties': False, 'required': ['change', 'where', 'rule'],
                                'properties': {'change': {'type': 'string', 'minLength': 1, 'maxLength': EXPECT_LENGTH},
                                               'where': {'type': ['array', 'null'], 'minItems': 4, 'maxItems': 4,
                                                         'items': {'type': 'integer', 'minimum': 0, 'maximum': 63}},
                                               'rule': {'type': 'integer', 'minimum': 0}}}
        properties['expect_review'] = {'type': 'string', 'minLength': 1, 'maxLength': REVIEW_LENGTH}
    if config is not None and config.revisit_notes:
        properties['change_of_plan'] = {'type': 'string', 'minLength': 1, 'maxLength': PLAN_LENGTH}
    if config is not None and config.plan_ahead:
        cell = {'type': 'array', 'minItems': 2, 'maxItems': 2, 'items': {'type': 'integer', 'minimum': 0, 'maximum': 63}}
        digits = {'type': 'string', 'minLength': 1, 'maxLength': 16}
        properties['mechanic'] = {
            'type': 'object', 'additionalProperties': False, 'required': ['piece', 'onto', 'moves', 'replaces'],
            'properties': {'piece': {'type': 'object', 'additionalProperties': False, 'required': ['colours', 'at'],
                                     'properties': {'colours': digits, 'at': cell}},
                           'onto': digits,
                           'moves': {'type': 'array', 'minItems': 1, 'maxItems': MOVES_PER_PIECE, 'items': {
                               'type': 'object', 'additionalProperties': False, 'required': ['action', 'shift'],
                               'properties': {'action': {'type': 'integer', 'minimum': 1, 'maximum': 7},
                                              'shift': {'type': 'array', 'minItems': 2, 'maxItems': 2,
                                                        'items': {'type': 'integer', 'minimum': -32, 'maximum': 32}}}}},
                           'replaces': {'type': 'integer', 'minimum': 0}}}
        properties['route'] = {'type': 'object', 'additionalProperties': False, 'required': ['mechanic', 'to', 'send'],
                               'properties': {'mechanic': {'type': 'integer', 'minimum': 1}, 'to': cell,
                                              'send': {'type': 'boolean'}, 'although_bar_short': {'type': 'boolean'}}}
    if config is not None and config.attempts:
        properties['attempt_note'] = {'type': 'object', 'additionalProperties': False, 'required': list(ATTEMPT_LIMITS),
                                      'properties': {name: {'type': 'string', 'minLength': 1, 'maxLength': n}
                                                     for name, n in ATTEMPT_LIMITS.items()}}
        if config.attempt_plan:
            # (the plan in place of "next"; rests_on and untried are asked for with attempt_untried, and parse says when)
            properties['attempt_note'] = {
                'type': 'object', 'additionalProperties': False,
                'required': list(PLAN_TEXT) + ['same_idea', 'steps', 'needs'] + (['left'] if config.plan_budget else []),
                'properties': {**{name: {'type': 'string', 'minLength': 1, 'maxLength': n} for name, n in PLAN_TEXT.items()},
                               'same_idea': {'type': 'boolean'},
                               'steps': {'type': 'array', 'minItems': PLAN_STEPS_FEWEST, 'maxItems': PLAN_STEPS_MOST,
                                         'items': {'type': 'string', 'minLength': 1, 'maxLength': PLAN_STEP_LENGTH}},
                               'needs': {'type': 'integer', 'minimum': 1, 'maximum': PLAN_NEEDS_MOST},
                               **({'left': {'type': 'integer', 'minimum': 0, 'maximum': PLAN_NEEDS_MOST}}
                                  if config.plan_budget else {}),
                               'rests_on': {'type': 'integer', 'minimum': 0},
                               'untried': {'type': 'string', 'minLength': 1, 'maxLength': UNTRIED_LENGTH}}}
            properties['step'] = {'type': 'integer', 'minimum': 0, 'maximum': PLAN_STEPS_MOST}
            properties['step_done'] = {'type': 'integer', 'minimum': 0, 'maximum': PLAN_STEPS_MOST}
        if config.attempts_restart:
            properties['restart'] = {'type': 'object', 'additionalProperties': False, 'required': ['case', 'reason'],
                                     'properties': {'case': {'enum': list(RESTART_CASES)},
                                                    'reason': {'type': 'string', 'minLength': 1, 'maxLength': RESTART_REASON}}}
    return {'type': 'object', 'additionalProperties': False, 'required': required, 'properties': properties}


def observation_value(observation):
    return {'game_id': observation.game_id, 'frames': [f.tolist() for f in observation.frames], 'state': observation.state.name,
            'levels_completed': observation.levels_completed, 'available_actions': list(observation.available_actions),
            'win_levels': observation.win_levels, 'full_reset': observation.full_reset,
            'observation_sha256': observation.canonical_hash}


class Policy:
    def __init__(self, config):
        self.config = config
        self.history, self.hypotheses = [], []
        self.compact = []  # prompt-only renderings, aligned with history
        self.lessons = []  # game-over lessons, kept for the whole game (memory fix; empty in the control)
        self.last_choice = None         # the most recent game-over choice on this level
        self.last_reflection = None     # shown only at the next progress check on this level
        self.idle = []     # no-effect lessons, kept for the whole game (empty unless no_effect_lessons)
        self.idle_case = None           # the action that changed nothing and still has to be explained, or None
        self.counter = CounterMask()    # which cells are a step counter, learned as play goes on
        self.inventory = Inventory()    # the things on the board and what has happened at each (object_ledger)
        self.thing_notes = {}           # look letter -> the agent's note of what that look does, for the whole game
        self.looks_shown = set()        # the look letters in the request now being answered
        self.rules = []                 # rules the agent recorded as confirmed, for the whole game (level_brief)
        self.brief = None               # the agent's brief for the level it was written on (level_brief)
        self.won = None                 # the last board of the level completed last, as the game returned it (level_brief)
        self.notes = []                 # the agent's notes about the current level (level_notes)
        self.past_notes = None          # its notes from the level completed last, shown once on the next level's first turn
        self.level_actions = 0          # actions taken on the current level, resets included (seek_unknowns)
        self.quiet_actions = 0          # ... of those, the ones since the agent last recorded anything
        self.look_turns = {}            # look letter -> [turn first listed on this level, turns listed, last such turn]
        self.level_turn = None          # the turn of the first request built on this level
        self.last_effect = False        # whether the last action changed any cell in any frame, step counter aside
        self.level_counts = []          # the actions each completed level of this game took, restarts included
        self.roomy = False              # whether a level of this game has run long yet (memory_when_long)
        self.level_began = 0            # how many actions had been taken when the current level began
        self.fresh_looks = 0            # fresh looks made or passed over on the current level (fresh_look)
        self.fresh_next = None          # actions on the level that bring the next look (fresh_look_cycles)
        self.fresh_log = []             # the looks made on the current level: idea, start, actions, how it ended
        self.fresh_refused = 0          # looks in a row on the level that failed or were refused (fresh_look_own_turns)
        self.unchanged = []             # per action of the game: it left the board as it was (fresh_look_cycles)
        self.expect_failed = None       # the last action's expectation, when it did not come true (expect_checks)
        self.expect_run = 0             # expectations in a row that did not come true
        self.expect_held = {}           # action id -> the last expectation on this level that came true with it
        self.rule_marks = {}            # rule number -> {'held', 'failed'}: expectations that rested on the rule
        self.trail = []                 # the boards of the current level in order, each with the action taken from it (revisit_notes)
        self.bars = Bars()              # step bars of the current level, found also when they never tick alone (plan_ahead, revisit_bars)
        self.planner = Planner(self.bars)   # the agent's mechanics, checked on the level's boards, and the route being sent (plan_ahead)
        self.attempts = []              # the current level's attempts that have ended: number, actions, how, the agent's note (attempts)
        self.attempt_actions = 0        # actions taken in the current attempt; the reset that began it is not one of them
        self.levels_done = []           # per completed level: the actions of the attempt that completed it, and which attempt that was
        self.slow = None                # how long the last reply took, when that was most of the time limit (time_guard)
        self.plan = None                # the plan of the current attempt with the controller's count beside it (attempt_plan)
        self.plan_log = []              # the plans of the current attempt that a review replaced, and what became of each
        self.acted_looks = set()        # the looks at or beside which something has happened on this level, in any attempt (attempt_untried)
        self.idea_ended = 0             # attempts at this level that followed the current plan's idea and ended
        self.rule_relied = {}           # rule number -> attempts at this level that ended while their plan rested on it (attempt_untried)
        self.taken = []                 # (board, action, board it led to or None) for every action of the level but resets, all attempts (restart_tested)
        self.told_untried = False       # a reply to the turn now being answered was sent back with what the record shows untried (restart_tested)

    @property
    def rule_limit(self):
        return ROOMY_RULE_LIMIT if self.tidy() else RULE_LIMIT

    @property
    def lesson_limit(self):
        return ROOMY_LESSON_LIMIT if self.tidy() else LESSON_LIMIT

    def long_level(self):
        """Whether the current level has taken more actions than any earlier level of this game took, restarts
        included. Never on the first level: there is nothing to compare it with. The measure is the agent's own
        play in this game and holds no number that could be set to suit a game."""
        return bool(self.level_counts) and self.level_actions > max(self.level_counts)

    def memory_on(self):
        """Whether level_notes, seek_unknowns and frames_in_between act on this turn. With memory_when_long they
        act only while the level runs long (so from that turn until the level is completed)."""
        return not self.config.memory_when_long or self.long_level()

    def tidy(self):
        """Whether tidy_stores acts on this turn. With memory_when_long it acts from the first turn on which a level
        ran long, for the rest of the game: a list that has grown cannot be cut back."""
        return self.config.tidy_stores and (not self.config.memory_when_long or self.roomy)

    def between_kept(self):
        """How many of the newest history entries keep seen_in_between: as many as keep their board."""
        return self.config.history_board_limit or self.config.history_limit

    def fresh_need(self, observation):
        """How many actions on the current level bring a fresh look, and each further one: the larger of
        fresh_look_floor and fresh_look_ratio times the level's human count, the floor alone where no count is
        known. 0 when the switch is off."""
        c = self.config
        if not c.fresh_look_floor:
            return 0
        values = c.level_baselines.get(observation.game_id.split('-')[0]) if c.level_baselines else None
        level = observation.levels_completed
        human = values[level] if values and 0 <= level < len(values) else None
        if not human or not c.fresh_look_ratio:
            return c.fresh_look_floor
        return max(c.fresh_look_floor, math.ceil(c.fresh_look_ratio * human))

    def fresh_due(self, observation):
        """Whether this turn is a fresh look: the level has taken the number of actions that brings one, counted
        again from each look made or passed over. Restarts of the level count as actions."""
        need = self.fresh_need(observation)
        if self.config.fresh_look_cycles and self.fresh_next is not None:
            # after the first look of a level: when the last list ended, or history_limit actions after a look
            # that was passed over
            return (bool(need) and observation.state.name == 'NOT_FINISHED'
                    and len(self.history) - self.level_began >= self.fresh_next)
        return (bool(need) and observation.state.name == 'NOT_FINISHED'
                and len(self.history) - self.level_began >= need * (self.fresh_looks + 1))

    def fresh_first(self):
        """With fresh_look_own_turns: whether the look asked now is the level's first, which asks what the first
        fresh look asked. It stays the first until a look has been made on the level, so one that failed or was
        refused is asked again in the same form."""
        return bool(self.config.fresh_look_own_turns) and not self.fresh_log

    def fresh_cycle(self):
        """Whether the look asked now is the cycles' look (untried, idea, start) and not the first fresh look's."""
        return bool(self.config.fresh_look_cycles) and not self.fresh_first()

    def untouched(self):
        """Whether no action has been taken since the current level began or was last restarted. A RESET sent
        then would restart the whole game, not the level."""
        return len(self.history) == self.level_began or self.history[-1]['action']['action_id'] == 0

    def fresh_request(self, observation):
        """The request of a fresh look. It is this turn's usual request with three changes: the level's whole
        history in place of the last few actions (older entries without their board, which changed_cells stands
        for), the board the level began on, and none of what the agent wrote itself. The agent is asked for the
        whole list of actions that completes the level."""
        import numpy as np
        cycles, own = self.fresh_cycle(), self.config.fresh_look_own_turns
        base = self.request(observation)
        system = base['messages'][0]['content']
        for was, now in CYCLE_SYSTEM if cycles else FRESH_SYSTEM:
            if system.count(was) != 1:
                raise ValueError('the system text is not the one a fresh look was written for')
            system = system.replace(was, now)
        evidence = json.loads(base['messages'][1]['content'])['evidence']
        unknown = sorted(set(evidence) - set(FRESH_OWN_NOTES) - set(FRESH_KEPT))
        if unknown:
            raise ValueError('a fresh look does not know these parts of the request: ' + ', '.join(unknown))
        start, upto = self.level_began, len(self.history)
        first = max(start, upto - FRESH_HISTORY)
        recent = {entry['transition_id']: entry for entry in evidence['history']}
        whole = []
        for number in range(first + 1, upto + 1):
            entry = recent.get('t%d' % number)
            if entry is None:
                entry = self.compact[number - 1]
                entry = {**entry, 'after': {k: v for k, v in entry['after'].items() if k != 'final_frame'}}
            whole.append(entry)
        if start:
            board = self.history[start - 1]['after']['frames'][-1]
        else:
            board = self.history[0]['before']['frames'][-1] if self.history else observation.latest_frame
        board = np.asarray(board, dtype=np.uint8)
        wide = {**evidence, 'history': whole, 'history_omitted': first,
                'level_start': {'observation_id': 'o%d' % start, 'final_frame': hex_rows(board) or board.tolist()}}
        shown = {key: value for key, value in wide.items() if key not in FRESH_OWN_NOTES}
        if 'things' in shown:
            shown['things'] = {**shown['things'], 'looks': [{k: v for k, v in look.items() if k != 'does'}
                                                            for look in shown['things'].get('looks', [])]}
        lines = ['evidence.current is the board now (observation o%d).' % upto,
                 FRESH_WHOLE % (start + 1, upto, start + 1) if first == start
                 else FRESH_PART % (upto - first, first + 1, upto, upto - start, start + 1)]
        for key, line in (('things', FRESH_THINGS), ('no_effect_case', FRESH_CASE), ('completed_level', FRESH_WON)):
            if key in shown:
                lines.append(line)
        if cycles:
            shown['actions_used'] = self.actions_used(observation)
            lines.append(CYCLE_USED)
            if self.fresh_log:
                shown['earlier_looks'] = [{k: look[k] for k in ('look', 'idea', 'start', 'actions', 'ended')}
                                          for look in self.fresh_log]
                lines.append(CYCLE_EARLIER)
            last = CYCLE_ASK_LAST
            if own:
                # what follows a list is no longer the next look at once
                if sum(line.count(TURNS_WAS) for line in last) != 1:
                    raise ValueError('the text of the cycles is not the one the turns in between were written for')
                last = tuple(line.replace(TURNS_WAS, TURNS_NOW % own) for line in last)
            lines += CYCLE_ASK_FIRST + (CYCLE_IDEA + (CYCLE_NOT_AGAIN if self.fresh_log else ''),) + last
        else:
            lines += TURNS_ASK if own else FRESH_ASK
        body = {'evidence': shown, 'output_contract': CYCLE_CONTRACT if cycles else FRESH_CONTRACT, 'procedure': lines}
        return {'model': base['model'], 'max_tokens': base['max_tokens'], 'messages': [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': json.dumps(body, separators=(',', ':'), allow_nan=False)}]}

    def actions_used(self, observation):
        """For each action offered now or sent on this level: how often it was sent on the level and how often it
        left the board as it was; for clicks also how many different cells."""
        used, cells = {}, set()
        for number in range(self.level_began, len(self.history)):
            action = self.history[number]['action']
            if action['action_id'] == 0:
                used.setdefault('RESET', {'sent': 0})['sent'] += 1
                continue
            row = used.setdefault('ACTION%d' % action['action_id'], {'sent': 0, 'left_the_board_as_it_was': 0})
            row['sent'] += 1
            row['left_the_board_as_it_was'] += int(number < len(self.unchanged) and self.unchanged[number])
            if action['action_id'] == 6:
                cells.add((action['action_data'].get('x'), action['action_data'].get('y')))
        for action in observation.available_actions:
            if int(action):
                used.setdefault('ACTION%d' % int(action), {'sent': 0, 'left_the_board_as_it_was': 0})
        if 'ACTION6' in used:
            used['ACTION6']['different_cells_clicked'] = len(cells)
        return dict(sorted(used.items()))

    def fresh_schema(self):
        return CYCLE_SCHEMA if self.fresh_cycle() else FRESH_SCHEMA

    def fresh_parse(self, text):
        """The reply of a fresh look as {'why', 'plan'}; raises ValueError when it holds no usable list. In
        cycles also 'idea', 'untried' and 'start'; a list that starts with a restart has the RESET put first."""
        cycles = self.fresh_cycle()
        longest = CYCLE_LONGEST if cycles else FRESH_LONGEST
        value = strict_json(text)
        plan = value.get('plan') if isinstance(value, dict) else None
        if not isinstance(plan, list) or not plan:
            raise ValueError('no list of actions')
        if len(plan) > longest:
            raise ValueError('more than %d actions' % longest)
        steps = []
        for step in plan:
            data = step.get('action_data') if isinstance(step, dict) else None
            if (not isinstance(step, dict) or type(step.get('action_id')) is not int or not 0 <= step['action_id'] <= 7
                    or not isinstance(data, dict)):
                raise ValueError('an action is not written as asked')
            if step['action_id'] == 6 and not all(type(data.get(k)) is int and 0 <= data[k] <= 63 for k in ('x', 'y')):
                raise ValueError('a click without x and y from 0 to 63')
            steps.append({'action_id': step['action_id'],
                          'action_data': {'x': data['x'], 'y': data['y']} if step['action_id'] == 6 else {}})
        why = value.get('why')
        if not cycles:
            return {'why': why if isinstance(why, str) else '', 'plan': steps}
        idea, untried, start = value.get('idea'), value.get('untried'), value.get('start')
        if start not in ('restart', 'continue'):
            raise ValueError('start is neither restart nor continue')
        if not isinstance(idea, str) or not idea.strip():
            raise ValueError('no idea')
        if not isinstance(untried, list) or any(not isinstance(item, str) for item in untried):
            raise ValueError('untried is not a list of strings')
        if start == 'restart' and steps[0]['action_id'] != 0:
            steps.insert(0, {'action_id': 0, 'action_data': {}})
        return {'why': why if isinstance(why, str) else '', 'idea': idea.strip()[:300],
                'untried': untried[:CYCLE_UNTRIED], 'start': start, 'plan': steps}

    def fresh_list_over(self, why, completed=False):
        """In cycles: the list of the last look has ended. What it did is kept for the next look, which is due
        at once unless the level was completed (its looks are then forgotten with the level)."""
        if completed or not self.fresh_log or 'first' not in self.fresh_log[-1]:
            return
        entry = self.fresh_log[-1]
        first, last = entry.pop('first'), len(self.history)
        entry.update(actions='t%d to t%d' % (first, last) if last >= first else 'none', ended=why)
        # (with fresh_look_own_turns the agent first plays that many actions in turns of its own)
        self.fresh_next = len(self.history) - self.level_began + self.config.fresh_look_own_turns

    def fresh_taken(self, value=None):
        """Count a fresh look on this level, made (value is its parsed reply) or passed over (None). After one
        that was made, what the agent wrote in it is its one note, which it rewrites on its next own turn; its
        rules, lessons and brief stay as they were and it may correct them as on any turn."""
        self.fresh_looks += 1
        own = self.config.fresh_look_own_turns
        if self.config.fresh_look_cycles and value is None:
            # normal turns go on for as many actions as a normal turn is shown, then the next look is asked
            wait = self.config.history_limit or 8
            if own:
                # ... and for twice as many after each further one in a row, never more than after a list
                self.fresh_refused += 1
                wait = min(own, wait << min(self.fresh_refused - 1, 16))
            self.fresh_next = len(self.history) - self.level_began + wait
        elif self.config.fresh_look_cycles:
            self.fresh_next = None      # set when its list ends
            self.fresh_refused = 0
            # (the level's first look with fresh_look_own_turns names no idea, and says where it starts only
            # by whether its list begins with a restart)
            idea = value['idea'] if 'idea' in value else (value['why'].strip()[:TURNS_IDEA] or 'not stated')
            start = value.get('start') or ('restart' if value['plan'][0]['action_id'] == 0 else 'continue')
            self.fresh_log.append({'look': len(self.fresh_log) + 1, 'idea': idea, 'start': start,
                                   'first': len(self.history) + 1})
        if value is not None and self.rank >= 2:
            self.hypotheses = [{'id': 'fresh_look', 'statement': FRESH_KEPT_AS % len(self.history) + value['why'],
                                'status': 'tentative', 'evidence_ids': []}]

    def count_looks(self, listing):
        """Note which looks this turn's request lists. Building the request of one turn twice counts once."""
        turn = len(self.history)
        if self.level_turn is None:
            self.level_turn = turn
        for look in listing['looks']:
            seen = self.look_turns.setdefault(look['look'], [turn, 0, None])
            if seen[2] != turn:
                seen[1], seen[2] = seen[1] + 1, turn

    def unknowns(self, listing, shape=None):
        """What the agent has not accounted for yet on this level (seek_unknowns): see SEEK_NOTE.

        A look that turns up after the level began is often a moment's shape (two things touching, a bar one
        cell shorter), gone a turn later; it is listed once it has been there on STABLE_TURNS turns."""
        last, mask = 't%d' % len(self.history), self.counter.mask

        def stays(look):
            first, turns, _ = self.look_turns.get(look['look'], (None, 0, None))
            return first == self.level_turn or turns >= STABLE_TURNS

        def counter(look):
            if mask is None or mask.shape != shape or look.get('more_instances'):
                return False
            return all(mask[y0:y1 + 1, x0:x1 + 1].all() for x0, y0, x1, y1 in (item['at'] for item in look['instances']))
        without = [look for look in (listing or {}).get('looks', ())
                   if 'does' not in look and stays(look) and not counter(look)]
        without.sort(key=lambda look: not look.get('new'))         # looks that were on no earlier level first
        value = {}
        if without:
            value['looks_without_note'] = [look['look'] for look in without]
            changed = [look['look'] for look in without if self.last_effect
                       and any(instance.get('changed_at') == last for instance in look['instances'])]
            if changed:
                value['changed_by_your_last_action'] = changed
        opened = [number for number, note in enumerate(self.notes, 1) if note['open']]
        if opened:
            value['open_notes'] = opened
        value['actions_on_this_level'] = self.level_actions
        value['actions_since_you_last_recorded_something'] = self.quiet_actions
        return value

    @property
    def rank(self):
        return STAGES.index(self.config.stage)

    def brief_state(self, observation):
        """(a brief may be written, one must be written) on this turn.

        There is nothing to compare the first level with, so it has no brief. On every later level the brief
        is due on the agent's first turn there and may be replaced on any later turn."""
        if not self.config.level_brief or observation.levels_completed < 1:
            return False, False
        return True, self.brief is None or self.brief['level'] != observation.levels_completed + 1

    def idle_state(self):
        """(may explain now, must explain now) for the open no-effect case.

        With no_effect_wait 0 the explanation is due on the next turn. Otherwise the agent decides: it may
        write it once at least one further action of its own has followed, and must once no_effect_wait have."""
        case = self.idle_case
        if not case or not self.config.no_effect_lessons:
            return False, False
        limit, taken = self.config.no_effect_wait, len(case['since'])
        return (True, True) if not limit else (taken >= 1, taken >= limit)

    def attempt_note_due(self):
        """The attempt that has just ended and has no note of the agent's yet, on the first turn after it (the reset
        is the last thing that happened); otherwise None. A restart of the agent's own carries its note with it."""
        if not self.attempts or self.attempt_actions or self.attempts[-1]['note'] is not None or not self.history:
            return None
        return self.attempts[-1] if self.history[-1]['action']['action_id'] == 0 else None

    def lesson_optional(self):
        """With the attempts layer, a further game-over lesson is the agent's choice once lessons exist: the attempt
        has its own note. Not with tidy_stores, where a lesson of the same cause replaces the earlier one and counts
        its game overs."""
        return bool(self.config.attempts and self.late() and self.lessons and not self.tidy())

    def may_restart(self, observation):
        """Whether the agent's own restart can be sent from this board (attempts_restart). Never before the first
        action of an attempt: the board is then the level's first one, and a RESET there restarts the whole game."""
        return bool(self.config.attempts_restart and self.late() and self.attempt_actions
                    and observation.state.name == 'NOT_FINISHED')

    def attempts_shown(self):
        """evidence.attempts: the controller's counts, with the agent's notes of the newest attempts."""
        first_note = len(self.attempts) - ATTEMPT_NOTES_SHOWN
        if self.config.attempt_plan:
            # of an ended attempt: what it went into and showed, and the plans it followed (not the one its note began)
            earlier = [{'attempt': item['attempt'], 'actions': item['actions'], 'ended': item['ended'],
                        **({k: item['note'][k] for k in ('spent_on', 'showed') if k in item['note']}
                           if item['note'] and n >= first_note else {}),
                        **({'plans_it_followed': item['plans'][-PLANS_SHOWN:]} if item.get('plans') and n >= first_note else {}),
                        **({'earlier_plans_not_shown': len(item['plans']) - PLANS_SHOWN}
                           if n >= first_note and len(item.get('plans') or ()) > PLANS_SHOWN else {})}
                       for n, item in enumerate(self.attempts)]
        else:
            earlier = [{'attempt': item['attempt'], 'actions': item['actions'], 'ended': item['ended'],
                        **(item['note'] if item['note'] and n >= first_note else {})}
                       for n, item in enumerate(self.attempts)]
        shown = {'this_attempt': len(self.attempts) + 1, 'actions_so_far': self.attempt_actions, 'earlier': earlier}
        if self.levels_done:
            shown['completed_levels'] = [dict(item) for item in self.levels_done]
        if self.config.attempt_plan and self.plan is not None:
            shown['plan'] = self.plan_shown()
        return shown

    def plan_closed(self, upto, review=None):
        """What is kept of the current plan when it ends: by a review (with what the agent then wrote about the
        stretch it covered) or with the attempt. upto: the actions the attempt had taken when the plan ended."""
        plan = self.plan
        return {'idea': plan['idea'], 'steps': len(plan['steps']), 'steps_done': sum(plan['done']),
                'actions': upto - plan['written_at'],
                **({'spent_on': review['spent_on'], 'showed': review['showed']} if review else {})}

    def plan_shown(self):
        """evidence.attempts.plan: the plan as the agent wrote it, and what the controller counted since."""
        plan = self.plan
        shown = {'idea': plan['idea'],
                 'steps': [{'step': n, 'what': text, 'actions': plan['served'][n - 1],
                            **({'done': True} if plan['done'][n - 1] else {})} for n, text in enumerate(plan['steps'], 1)],
                 'needs': plan['needs'], 'actions_since_written': self.attempt_actions - plan['written_at'],
                 'actions_on_no_step': plan['none'], 'order': plan['order']}
        if plan['off_run']:
            shown['actions_in_a_row_not_on_the_earliest_step_not_done'] = plan['off_run']
        if plan['rests_on']:
            shown['rests_on'] = plan['rests_on']
        if self.config.plan_budget and plan.get('left'):
            shown['left_when_written'] = plan['left']
            shown['left_by_that_figure'] = max(plan['left'] - shown['actions_since_written'], 0)
        if self.plan_log:
            shown['earlier_plans_of_this_attempt'] = self.plan_log[-PLANS_SHOWN:]
            if len(self.plan_log) > PLANS_SHOWN:
                shown['earlier_plans_not_shown'] = len(self.plan_log) - PLANS_SHOWN
        if self.idea_ended:
            shown['attempts_that_followed_this_idea_and_ended'] = self.idea_ended
        if plan.get('untried'):
            shown['untried'] = plan['untried']
        return shown

    def review_due(self):
        """Why the plan is asked for again on this turn (attempt_plan), or None. Never on the first turn of an attempt:
        the note of the attempt that ended is due there and carries the plan."""
        if not (self.config.attempt_plan and self.late()) or not self.attempts or not self.attempt_actions:
            return None
        plan = self.plan
        if plan is None:                # an attempt taken up from replies written without the switch
            return REVIEW_NO_PLAN
        used = self.attempt_actions - plan['written_at']
        if used <= 0:
            return None
        if all(plan['done']):
            return REVIEW_ALL_DONE
        if plan['off_run'] >= OFF_PLAN_RUN:
            return REVIEW_OFF_PLAN % (plan['off_run'], plan['done'].index(False) + 1)
        if used >= min(max(plan['needs'], REVIEW_FLOOR), REVIEW_CEILING):
            return (REVIEW_USED_UP if used >= plan['needs'] else REVIEW_LONG) % (used, plan['needs'])
        left = plan.get('left') or 0
        if self.config.plan_budget and left and used >= max(-(-left // 2), REVIEW_FLOOR):
            # half of what the agent said the attempt had left is used (a plan that gave itself more than that is
            # still running): looked at while there is room to change it, not before a plan is ever looked at again
            return (REVIEW_OVER if used >= left else REVIEW_HALF) % (used, left)
        return None

    def untried_due(self, restart=False):
        """Whether a note written now has to name something untried (attempt_untried): once UNTRIED_AFTER attempts at
        the level have ended. A note written with a restart counts the attempt that the restart ends."""
        return bool(self.config.attempt_untried and self.late()
                    and len(self.attempts) + (1 if restart else 0) >= UNTRIED_AFTER)

    def rests_asked(self):
        """Whether a plan names the rule it rests on: with attempt_untried, once there are rules to name."""
        return bool(self.config.attempt_untried and self.config.level_brief and self.rules)

    def untried_lists(self, observation):
        """What has not been tried on this level, as far as the controller can count it. never_acted_on: the kinds of
        thing (looks) on this board at or beside none of which anything has happened in any attempt at the level;
        kept by the policy itself, because the object ledger forgets its marks when most of the board changes at
        once, as it can at a GAME_OVER. Only with the object ledger, and every thing on the board is counted, also
        those the ledger's own list leaves out. actions_never_used_here: the actions offered now that were never
        sent on this level."""
        shown = {}
        if self.config.object_ledger:
            kinds = {}
            for row in self.inventory.rows(observation.latest_frame):
                if row['look'] in self.acted_looks or row['changed_at'] or row['beside_change_at']:
                    continue
                kind = kinds.setdefault(row['letter'], {'look': row['letter'], 'cells': row['cells'],
                                                        'colours': ''.join(HEX[c] if c < 16 else '?' for c in row['colours']),
                                                        'at': list(row['box']), 'instances': 0})
                kind['instances'] += 1
            ordered = sorted(kinds.values(), key=lambda kind: (kind['instances'], kind['cells'], kind['look']))
            shown['never_acted_on'] = [{k: v for k, v in kind.items() if k != 'cells'} for kind in ordered[:NEVER_SHOWN]]
            if len(ordered) > NEVER_SHOWN:
                shown['more_never_acted_on'] = len(ordered) - NEVER_SHOWN
        used = {self.history[n]['action']['action_id'] for n in range(self.level_began, len(self.history))}
        shown['actions_never_used_here'] = sorted(int(a) for a in observation.available_actions if int(a) and int(a) not in used)
        return shown

    def nearest_untried(self, observation):
        """What a "no way left" is held against (restart_tested): the nearest board, reached from this one along
        moves the agent has made before on the level, from which an action the game offers now (clicks and the
        reset aside) was never taken. Returns (the moves that led there, the actions never taken there), or None
        when there is no such board or the game offers no such action. A move is followed only where the board it
        led to was still in play; of two moves recorded between the same two boards the first is the one named.
        Boards are compared with the step counter aside, as far as it is known now; the search takes the boards
        nearest first and, among equally near ones, in the order they were recorded. The record is of boards as
        they look: where two boards look alike and behave differently, a move may not lead again where it led."""
        import numpy as np
        from collections import deque
        offered = sorted({int(a) for a in observation.available_actions} - {0, 6})
        frame = np.asarray(observation.latest_frame)
        if not offered or frame.ndim != 2:
            return None
        tried, leads = {}, {}
        for board, action, after in self.taken:
            key = self.counter.key(board)
            if action['action_id'] != 6:
                tried.setdefault(key, set()).add(action['action_id'])
            if after is not None:
                onward = self.counter.key(after)
                if onward != key:
                    leads.setdefault(key, {}).setdefault(onward, action)     # the first move recorded from one to the other
        here = self.counter.key(frame)
        queue, met = deque([(here, [])]), {here}
        while queue:
            key, moves = queue.popleft()
            untried = [action for action in offered if action not in tried.get(key, ())]
            if untried:
                return moves, untried
            for onward, action in leads.get(key, {}).items():
                if onward not in met:
                    met.add(onward)
                    queue.append((onward, moves + [action]))
        return None

    def reply_took(self, seconds):
        """Called by the controller with the time each reply took (time_guard): kept for the next request when it
        was most of the limit, so that the agent learns of the limit before a reply is lost to it."""
        limit = self.config.request_timeout_seconds
        self.slow = seconds if self.config.time_guard and seconds is not None and seconds >= SLOW_SHARE * limit else None

    def request(self, observation, rejection=None, recovery=None, lost=0):
        """recovery (recovery study only): {'check': facts or None, 'offer': ended attempt or None, ...}.
        lost (time_guard only): how many replies to this turn's request have been lost to the time limit."""
        contract = {'action': {'action_id': 'one legal integer from 1 to 7', 'action_data': 'x,y for ACTION6; otherwise {}'}}
        if self.config.restart_tested:
            # Kept for parse, as looks_shown is: a "no way left" is held against the record once on a turn. A request
            # that carries no rejection opens a turn; one that carries the record's word, or any later rejection on
            # the same turn, leaves the agent told.
            if not rejection:
                self.told_untried = False
            elif str(rejection).split(': ', 1)[-1].startswith(TESTED_MARK):     # (the kind of error stands before it)
                self.told_untried = True
        if self.config.model_may_reset:
            contract['action']['action_id'] = 'one legal integer from 1 to 7, or 0 to reset the level'
        instructions = []
        listed = None                   # the things listing of this request, when there is one
        active, tidy = self.memory_on(), self.tidy()        # differ from the switches only with memory_when_long
        encoding = self.config.grid_encoding
        evidence = {'current': prompt_observation(observation, encoding)}
        if self.config.observation_evidence_ids:
            evidence['current'] = {'observation_id': 'o%d' % len(self.history), **evidence['current']}
        if encoding == 'hex_rows' and evidence['current'].get('final_frame') is None:
            encoding = 'json'  # keep current and history in one representation
        if self.rank >= 1:
            shown = self.compact if encoding == 'hex_rows' else self.history
            evidence['history'] = shown[-self.config.history_limit:]
            evidence['history_omitted'] = max(0, len(self.history) - self.config.history_limit)
            if encoding == 'hex_rows':
                evidence['history'] = self.trim_boards(evidence['history'])
            if self.config.frames_in_between:
                # like the boards, what the frames in between showed stays with the newest entries only
                keep, shown = self.between_kept() if active else 0, evidence['history']
                evidence['history'] = [
                    entry if age < keep or 'seen_in_between' not in entry
                    else {k: v for k, v in entry.items() if k != 'seen_in_between'}
                    for age, entry in zip(range(len(shown) - 1, -1, -1), shown)]
                if any('seen_in_between' in entry for entry in evidence['history']):
                    instructions.append(BETWEEN_NOTE % keep)
        if self.rank >= 2:
            evidence['hypotheses'] = self.hypotheses
            cite = 'supplied transition or observation ID' if self.config.observation_evidence_ids else 'supplied transition ID'
            contract['hypotheses'] = [{'id': 'short ID', 'statement': 'testable claim',
                'status': 'tentative|supported_locally|contradicted', 'evidence_ids': [cite]}]
            instructions.append('Keep competing hypotheses; tie each claim to available evidence. An empty list is allowed.')
            if self.config.observation_evidence_ids:
                instructions.append('evidence_ids may cite any transition so far (t1..t%d) or observed board (o0 is the '
                                    'initial board, oN the board after tN; o%d is the current board), including ones no '
                                    'longer shown. A status other than tentative needs at least one such ID.'
                                    % (len(self.history), len(self.history)))
        if self.rank >= 3:
            contract['experiment'] = 'brief distinguishing purpose for this action, or empty string'
            instructions.append('When useful, choose an action whose possible outcomes distinguish surviving explanations.')
        if self.rank >= 4:
            contract['prediction'] = {p: 'boolean or null when unknown' for p in PREDICATES}
            instructions.append('Record prospective observable predictions; previous prediction checks are in history.')
        if self.rank >= 5:
            contract['plan'] = ['up to four short prospective steps; only the first action is executed now']
            instructions.append('Use supported local relationships to pursue the inferred goal; revise after contradictory feedback.')
        if self.config.game_over_lessons:
            if self.lessons:
                # (a lesson written before the lists became roomy stands for the one game over it was written after)
                evidence['game_over_lessons'] = ([{'number': n, **item, **({} if 'game_overs' in item else {'game_overs': 1})}
                                                  for n, item in enumerate(self.lessons, 1)] if tidy else self.lessons)
                instructions.append(LESSONS_NOTE_TIDY if tidy else LESSONS_NOTE)
            due = self.lesson_due()
            if due:
                contract['game_over_lesson'] = {'rule': 'general rule, at most 600 characters',
                                                'applies_when': 'how to recognise it elsewhere, at most 600 characters'}
                instructions.append((LESSON_ASK_OPTIONAL if self.lesson_optional() else LESSON_ASK) % due)
                if self.config.game_over_choice and self.late():
                    contract['game_over_choice'] = CHOICE_CONTRACT
                    instructions.append(CHOICE_ASK % due)
                if tidy and self.lessons:
                    contract['game_over_lesson']['replaces'] = (
                        'the list is full: the number of the lesson this one replaces (0 pushes out the lesson written longest ago)'
                        if len(self.lessons) >= self.lesson_limit else
                        'number of the earlier lesson this game over falls under, or 0')
                    instructions.append(LESSON_MERGE_NOTE)
            if self.last_choice:
                evidence['last_game_over_choice'] = self.last_choice
            if self.config.lesson_check and self.lessons and not (self.config.no_effect_lessons and self.idle):
                contract['lesson_check'] = 'one or two sentences, at most 600 characters'
                instructions.append(CHECK_NOTE)
        spent = self.reflection_due()
        if spent:
            if self.last_reflection:
                evidence['last_progress_reflection'] = self.last_reflection
            contract['progress_reflection'] = REFLECTION_CONTRACT
            instructions.append(REFLECTION_ASK % (spent, REFLECTION_INTERVAL))
        if self.config.no_effect_lessons:
            if self.idle:
                evidence['no_effect_lessons'] = [{'number': n, **item} for n, item in enumerate(self.idle, 1)]
                instructions.append(IDLE_NOTE)
            case = self.idle_case
            if case:
                since, limit = case['since'], self.config.no_effect_wait
                may, must = self.idle_state()
                evidence['no_effect_case'] = {
                    'transition_id': case['transition_id'], 'action': case['action'],
                    # with no action since, the board is the one already shown as current
                    'board': case['board'] if since else 'same as evidence.current.final_frame',
                    'actions_since': since, 'of_those_also_changed_nothing': case['nothing'],
                    'in_between': case['in_between']}
                instructions.append(IDLE_CASE_NOTE)
                plural = lambda n: '' if n == 1 else 's'
                if may:
                    contract['no_effect_lesson'] = {'rule': 'general rule, at most 600 characters',
                                                    'applies_when': 'how to recognise it before acting, at most 600 characters',
                                                    'replaces': 'number of the earlier lesson this one replaces, or 0'}
                    combine = IDLE_COMBINE % (len(since), plural(len(since)), ', '.join(since)) if since else ''
                    left = limit - len(since)
                    instructions.append(IDLE_ASK % (case['transition_id'], combine) if must else
                                        IDLE_MAY % (case['transition_id'], combine, left, plural(left)))
                    instructions.append(IDLE_FORMAT)
                else:
                    instructions.append(IDLE_WAIT % (case['transition_id'], limit, plural(limit)))
            if self.config.lesson_check and self.idle:
                contract['lesson_check'] = 'one or two sentences, at most 600 characters'
                instructions.append(BOTH_CHECK_NOTE if self.lessons else IDLE_CHECK_NOTE)
        if self.config.object_ledger:
            listing = self.inventory.listing(observation.latest_frame, self.thing_notes, mark_new=self.config.level_brief)
            listed = listing
            self.looks_shown = {look['look'] for look in listing['looks']}
            if self.looks_shown:
                evidence['things'] = listing
                contract['thing_check'] = 'one or two sentences, at most 400 characters'
                contract['thing_note'] = {'look': 'the letter of a look in evidence.things',
                                          'does': 'what that kind of thing does, at most 300 characters'}
                instructions.extend((THINGS_NOTE, THING_NOTE_ASK,
                                     SEEK_CHECK_ASK if self.config.seek_unknowns and active else THING_CHECK_ASK))
                if self.config.pattern_relations:
                    alike = self.inventory.alike(observation.latest_frame)
                    if alike:
                        listing['alike'] = alike
                        instructions.append(ALIKE_NOTE)
                if any(look.get('new') for look in listing['looks']) or listing.get('new_looks_not_listed'):
                    instructions.append(NEW_NOTE)
        if self.config.level_brief:
            # always there, empty at first: the instructions refer to it by name
            evidence['rules'] = [{'number': n, **item} for n, item in enumerate(self.rules, 1)]
            contract['rule_notes'] = [{'rule': 'one confirmed rule, at most 300 characters',
                                       'replaces': 'number of the rule it replaces, or 0 to add it'}]
            instructions.append(RULES_NOTE_ROOMY if tidy else RULES_NOTE)
            if tidy and len(self.rules) >= self.rule_limit:
                contract['rule_notes'][0]['replaces'] = 'the list is full: the number of the rule it replaces'
                instructions.append((RULES_FULL_NOTE if self.config.level_notes and active else RULES_FULL_NOTE_PLAIN)
                                    % self.rule_limit)
            elif tidy:
                contract['rule_notes'][0]['replaces'] = ('number of the rule it replaces, or 0 to add it (%d more can be added)'
                                                         % (self.rule_limit - len(self.rules)))
            may, must = self.brief_state(observation)
            if must:
                won = self.won if self.won and self.won['level'] == observation.levels_completed else None
                if won:
                    evidence['completed_level'] = {k: v for k, v in won.items() if v is not None}
                contract['level_brief'] = {name: 'at most %d characters' % n for name, n in BRIEF_LIMITS.items()}
                instructions.append(brief_ask(observation.levels_completed + 1, bool(won and won['board'])))
            elif may:
                evidence['level_brief'] = self.brief
                instructions.append(BRIEF_NOTE)
            if self.config.level_notes and active:
                # always there, empty at first: the instructions refer to it by name
                evidence['level_notes'] = [{'number': n, **item} for n, item in enumerate(self.notes, 1)]
                contract['level_notes'] = [{
                    'note': 'one fact or open question about this level, at most %d characters' % NOTE_LENGTH,
                    'open': 'true for a question not settled yet, false for a fact',
                    'replaces': ('the list is full: the number of the note it replaces' if len(self.notes) >= NOTE_LIMIT
                                 else 'number of the note it replaces, or 0 to add it (%d more can be added)'
                                 % (NOTE_LIMIT - len(self.notes)))}]
                instructions.append(NOTES_NOTE)
            if self.config.level_notes:
                # (with memory_when_long the notes of a level that ran long are still handed over on the next level's
                # first turn, where no new note is asked for yet)
                past = self.past_notes
                if must and past and past['level'] == observation.levels_completed and past['notes']:
                    evidence['notes_of_completed_level'] = past['notes']
                    instructions.append(PAST_NOTES_NOTE)
        if self.config.expect_checks and self.late():
            contract['expect'] = {'change': 'what will be different on the board after this action, at most %d characters' % EXPECT_LENGTH,
                                  'where': '[x0, y0, x1, y1], the smallest box of cells in which that will show, or null if no cell will change',
                                  'rule': 'number of the rule in evidence.rules this rests on, or 0'}
            instructions.append(EXPECT_NOTE)
            if self.rule_marks and 'rules' in evidence:
                evidence['rules'] = [{**item, 'expectations': dict(self.rule_marks[item['number']])}
                                     if item['number'] in self.rule_marks else item for item in evidence['rules']]
                instructions.append(EXPECT_RULES_NOTE)
            if self.expect_failed is not None:
                evidence['expectation_failed'] = self.expect_failed
                contract['expect_review'] = 'at most %d characters' % REVIEW_LENGTH
                instructions.append(EXPECT_FAILED_NOTE)
        if self.config.revisit_notes and self.late():
            seen = self.revisit(observation)
            if seen is not None:
                evidence['seen_before'] = seen
                contract['change_of_plan'] = 'at most %d characters' % PLAN_LENGTH
                instructions.append(REVISIT_NOTE)
        if self.config.plan_ahead and self.late():
            import numpy as np
            frame = np.asarray(observation.latest_frame)
            if frame.ndim == 2:
                # always there, empty at first: the instructions refer to it by name
                evidence['mechanics'] = self.planner.shown(frame)
                contract['mechanic'] = {'piece': {'colours': 'hex digits of its colours', 'at': '[x, y], one of its cells now'},
                                        'onto': 'hex digits of the colours it can move onto',
                                        'moves': [{'action': 'action id', 'shift': '[dx, dy] cells'}],
                                        'replaces': 'number of the mechanic it replaces, or 0 to add it'}
                contract['route'] = {'mechanic': 'number in evidence.mechanics', 'to': '[x, y]', 'send': 'true or false'}
                instructions.extend((MECHANIC_NOTE % MECHANICS_KEPT, ROUTE_NOTE % (RELIABLE_HELD, PLAN_STEPS)))
                bars = self.planner.bars_shown(frame)
                if bars:
                    evidence['step_bars'] = bars
                    instructions.append(BARS_NOTE)
                told = self.planner.report(len(self.history))
                if told:
                    evidence['route'] = told
                    instructions.append(ROUTE_SHOWN_NOTE)
        if self.config.seek_unknowns:
            import numpy as np
            if self.looks_shown:
                self.count_looks(listed)      # also while the list is not shown, so that it is right once it is
            if active:
                evidence['unknowns'] = self.unknowns(listed if self.looks_shown else None, np.asarray(observation.latest_frame).shape)
                instructions.append(SEEK_NOTE)
        if self.config.pin_game_overs:
            pinned = self.game_overs(observation.levels_completed)
            if pinned:
                evidence['game_overs'] = pinned
                instructions.append(GAME_OVER_NOTE)
        if recovery and recovery.get('check'):
            evidence['recovery_check'] = recovery['check']
            contract['recovery'] = {'choice': 'continue|reset', 'reason': 'the observation that decides it'}
            instructions.append('A recovery check is due: read evidence.recovery_check and answer in recovery.')
        if recovery and recovery.get('offer'):
            evidence['replay_offer'] = recovery['offer']
            contract['replay'] = 'whole number from 0 to %d' % recovery['offer']['largest_replay']
            instructions.append('You have just been reset: read evidence.replay_offer and set replay.')
        restarting = bool(self.config.attempts_restart and self.late())
        plan_turn = False       # whether this request asks for a plan (attempt_plan)
        if self.config.attempts and self.late():
            # Nothing before a level's first ended attempt (unless the agent may restart: that is said on every turn).
            note = {name: 'at most %d characters' % n for name, n in ATTEMPT_LIMITS.items()}
            planning = self.config.attempt_plan
            if self.attempts:
                evidence['attempts'] = self.attempts_shown()
                own = ' or at a restart of your own' if restarting else ''
                instructions.append(ATTEMPTS_NOTE_PLAN % (own, ATTEMPT_NOTES_SHOWN, PLANS_SHOWN) if planning
                                    else ATTEMPTS_NOTE % (own, ATTEMPT_NOTES_SHOWN))
            ended = self.attempt_note_due()
            review = self.review_due() if planning and not ended else None
            if planning:
                # The plan in place of "next": shown with the controller's count, asked for when an attempt has ended
                # and again while it runs; with attempt_untried also what has not been tried and what failed plans rested on.
                rests, budget = self.rests_asked(), self.config.plan_budget
                rest_text = (RESTS_ASK if rests else '') + (LEFT_ASK if budget else '')
                untried_now = bool(ended) and self.untried_due()
                # (a restart is possible only after an action of the attempt; its note then needs untried as well)
                untried_restart = bool(restarting and not ended and self.attempt_actions and self.untried_due(restart=True))
                relied = sorted((rule, count) for rule, count in self.rule_relied.items() if count >= RELIED_SHOWN)
                if self.plan is not None:
                    figure = bool(budget and self.plan.get('left'))       # (a plan that gave 0 shows and brings nothing)
                    instructions.append(PLAN_TALLY_NOTE % ((RESTS_SHOWN if self.config.attempt_untried else '')
                                                           + (LEFT_SHOWN if figure else '')))
                    if not review:      # (on a review turn step means the plan being written: REVIEW_ASK says so)
                        instructions.append(PLAN_STEP_NOTE % (REVIEW_FLOOR, REVIEW_CEILING, OFF_PLAN_RUN)
                                            + (LEFT_REVIEW_NOTE % REVIEW_FLOOR if figure else ''))
                if relied and self.attempts:
                    evidence['attempts']['rules_relied_on'] = [{'rule': rule, 'attempts_that_rested_on_it_and_ended': count}
                                                               for rule, count in relied]
                    instructions.append(RELIED_NOTE)
                lists = self.untried_lists(observation) if (untried_now or untried_restart) and self.attempts else None
                if lists is not None:   # shown wherever a note that needs untried can be written
                    evidence['attempts'].update(lists)
                where = UNTRIED_THINGS if lists is not None and 'never_acted_on' in lists else UNTRIED_ACTIONS
                if ended:
                    plan_turn = True
                    contract['attempt_note'] = plan_contract(rests, untried_now, budget)
                    instructions.append(PLAN_ASK % (
                        ended['attempt'], ended['ended'], ended['actions'], '' if ended['actions'] == 1 else 's',
                        PLAN_FIELDS_TEXT % (SAME_AS_ENDED, PLAN_STEPS_FEWEST, PLAN_STEPS_MOST), rest_text))
                    if untried_now:
                        instructions.append(UNTRIED_ASK % (len(self.attempts), where))
                elif review:
                    plan_turn = True
                    contract['attempt_note'] = plan_contract(rests, budget=budget)
                    if untried_restart:
                        contract['attempt_note']['untried'] = ('only if this reply restarts the level: at most %d characters'
                                                               % UNTRIED_LENGTH)
                    instructions.append(
                        REVIEW_ASK_NO_PLAN % (PLAN_FIELDS_TEXT % (SAME_AS_SO_FAR, PLAN_STEPS_FEWEST, PLAN_STEPS_MOST), rest_text)
                        if self.plan is None else
                        REVIEW_ASK % (review, PLAN_FIELDS_TEXT % (SAME_AS_REPLACED, PLAN_STEPS_FEWEST, PLAN_STEPS_MOST), rest_text))
                if self.plan is not None or ended or review:
                    contract['step'] = 'the number of the plan step your action serves, 0 if it serves none'
                if self.plan is not None and not (ended or review):
                    contract['step_done'] = 'only when the result of a step is visible on the board now: its number'
            elif ended:
                contract['attempt_note'] = note
                instructions.append(ATTEMPT_ASK % (ended['attempt'], ended['ended'], ended['actions'],
                                                   '' if ended['actions'] == 1 else 's'))
            if restarting:
                contract['action']['action_id'] = ('one legal integer from 1 to 7, or 0 to restart the level in one of '
                                                   'the two cases the procedure names')
                contract['restart'] = {'case': '|'.join(RESTART_CASES),
                                       'reason': 'what on the board decides it, at most %d characters' % RESTART_REASON}
                # (attempt_note is asked for on this turn when an attempt has just ended; otherwise it goes with a restart only)
                if planning:
                    contract.setdefault('attempt_note', NOTE_WITH_RESTART_PLAN % (
                        PLAN_TEXT['spent_on'], PLAN_TEXT['showed'], PLAN_TEXT['idea'], PLAN_STEPS_FEWEST, PLAN_STEPS_MOST,
                        PLAN_STEP_LENGTH, PLAN_TEXT['order'])
                        + (LEFT_IN_RESTART_NOTE % PLAN_NEEDS_MOST if budget else '')
                        + (', rests_on (the number of the rule in evidence.rules that the idea depends on most, or 0)' if rests else '')
                        + (', untried (%d)' % UNTRIED_LENGTH if untried_restart else ''))
                    instructions.append((RESTART_NOTE % ('restart' if ended or review else 'restart and attempt_note'))
                                        .replace(NEXT_IN_RESTART_NOTE, PLAN_IN_RESTART_NOTE.replace('needs, order', 'needs, left, order')
                                                 if budget else PLAN_IN_RESTART_NOTE)
                                        + (TESTED_NOTE if self.config.restart_tested else '')
                                        + (UNTRIED_WITH_RESTART % (len(self.attempts) + 1, where) if untried_restart else ''))
                else:
                    contract.setdefault('attempt_note', NOTE_WITH_RESTART % tuple(ATTEMPT_LIMITS.values()))
                    instructions.append(RESTART_NOTE % ('restart' if ended else 'restart and attempt_note')
                                        + (TESTED_NOTE if self.config.restart_tested else ''))
        payload = {'evidence': evidence, 'output_contract': contract, 'procedure': instructions}
        if rejection:
            # Only on a retry after the controller rejected a reply; no game action was sent in between.
            payload['previous_reply_rejected'] = str(rejection)[:500]
        if self.config.time_guard and self.late():
            limit = self.config.request_timeout_seconds
            if lost:
                payload['previous_reply_lost'] = LOST_NOTE % (limit, '' if lost == 1 else ' (%d replies to this turn have now been lost that way)' % lost)
                if plan_turn:
                    payload['previous_reply_lost'] += LOST_PLAN_NOTE
            elif self.slow is not None:
                payload['time_limit'] = SLOW_NOTE % (self.slow, limit)
        return {'model': self.config.model, 'messages': [{'role': 'system', 'content': system_prompt(self.config, restarting)},
                {'role': 'user', 'content': json.dumps(payload, separators=(',', ':'), allow_nan=False)}],
                'max_tokens': self.config.max_output_tokens}

    def late(self):
        """Whether expect_checks and revisit_notes act yet (config.late_switches_from): a run that takes a saved
        game up first repeats it request for request, without them, and they begin where the new actions do."""
        return len(self.history) >= self.config.late_switches_from

    def revisit(self, observation):
        """What there is to say about the board in front of the agent having been seen before on this level, or
        None when nothing is due. Read from the trail each time, with the step counter as it is known now: the
        counter is learned as play goes on, so a key taken earlier could be out of date."""
        import numpy as np
        trail = self.trail
        if len(trail) < 2 or not np.array_equal(trail[-1]['frame'], observation.latest_frame):
            return None
        keys = [self.board_key(item['frame']) for item in trail]
        first = {}
        for n, key in enumerate(keys):
            first.setdefault(key, n)
        now, last = keys[-1], len(keys) - 1
        earlier = [n for n in range(last) if keys[n] == now]
        since_new = last - max(n for n, key in enumerate(keys) if first[key] == n)
        if len(earlier) < REVISIT_FLOOR - 1 and since_new < LOOP_WINDOW:
            return None
        chosen = {}
        for n in earlier:
            if 'action' not in trail[n]:
                continue
            row = chosen.setdefault(json.dumps(trail[n]['action'], sort_keys=True), {'action': trail[n]['action'], 'times': 0})
            row['times'] += 1
            row['last'] = trail[n]['by']
            row['led'] = ('back to this board' if keys[n + 1] == now else 'to a board that was new then'
                          if first[keys[n + 1]] == n + 1 else 'to a board already seen')
        rows = sorted(chosen.values(), key=lambda row: int(row['last'][1:]))[-REVISIT_SHOWN:]
        return {'times_here_before': len(earlier), **({'first': trail[earlier[0]]['id'], 'last': trail[earlier[-1]]['id']} if earlier else {}),
                'actions_chosen_from_here': rows, 'boards_seen_on_this_level': len(first),
                'actions_on_this_level': last, 'actions_since_a_new_board': since_new}

    def board_key(self, frame):
        """A board for the revisit notes: the step counter aside, and with revisit_bars the step bars as well."""
        if self.config.revisit_bars and self.bars.segments:
            import numpy as np
            frame = np.array(frame)
            mask = self.bars.mask(frame.shape)
            if frame.ndim == 2 and mask.shape == frame.shape:
                frame[mask] = 0
        return self.counter.key(frame)

    def in_between(self, before, after):
        """What an action showed on the way to a board equal to the one it started from: the changes in the
        returned frame that differed most from that board (step-counter cells aside). The model is otherwise
        never shown the frames before the last one."""
        import numpy as np
        base, mask = np.asarray(before.latest_frame), self.counter.mask
        peak, most = None, 0
        for frame in after.frames[:-1]:
            frame = np.asarray(frame)
            if frame.shape != base.shape:
                continue
            differs = frame != base
            if mask is not None and mask.shape == differs.shape:
                differs = differs & ~mask
            if int(differs.sum()) > most:
                peak, most = frame, int(differs.sum())
        if peak is None:
            return 'no frame in between differed from the board'
        return {'frames_returned': len(after.frames), 'cells_that_differed': most,
                'changes_in_that_frame': changed_cells(base, peak)}

    def reflection_due(self):
        """Return the elapsed level actions for a pending review, or zero.

        A controller RESET can cross a checkpoint before the next model turn. Keep the original
        multiples of 30 and consume a review only when the corresponding action is observed.
        """
        if not self.config.progress_reflection:
            return 0
        spent = len(self.history) - self.level_began
        checkpoint = spent - spent % REFLECTION_INTERVAL
        if not checkpoint or self.level_began + checkpoint < self.config.late_switches_from:
            return 0
        if self.last_reflection and self.last_reflection['actions_on_level'] >= checkpoint:
            return 0
        return spent

    def lesson_due(self):
        """The fatal transition's id when the last thing that happened is the reset after a GAME_OVER
        for which no lesson has been written yet; otherwise None."""
        if len(self.history) < 2:
            return None
        reset, fatal = self.history[-1], self.history[-2]
        if reset['action']['action_id'] != 0 or reset['before']['state'] != 'GAME_OVER':
            return None
        if any(lesson['after'] == fatal['transition_id'] for lesson in self.lessons):
            return None
        return fatal['transition_id']

    def final_choice_request(self, observation, fatal, rejection=None):
        """Only when no post-reset action remains. Use the same evidence without asking for a move."""
        request = self.request(observation)
        messages = request['messages']
        messages[0]['content'] = ('Review the last GAME_OVER using only the supplied evidence. Play has ended. '
                                  'Return one JSON object matching output_contract, without an action or Markdown.'
                                  + (HEX_NOTE if self.config.grid_encoding == 'hex_rows' else ''))
        body = {'evidence': json.loads(messages[1]['content'])['evidence'],
                'output_contract': {'game_over_choice': CHOICE_CONTRACT}, 'procedure': [CHOICE_ASK % fatal]}
        body['evidence'].pop('last_progress_reflection', None)
        if rejection:
            body['previous_reply_rejected'] = str(rejection)[:500]
        messages[1]['content'] = json.dumps(body, separators=(',', ':'), allow_nan=False)
        return request

    @staticmethod
    def parse_final_choice(text):
        value = strict_json(text)
        if not isinstance(value, dict) or set(value) != {'game_over_choice'}:
            raise ValueError('play has ended: return only game_over_choice')
        check_game_over_choice(value['game_over_choice'])
        return value['game_over_choice']

    def game_overs(self, level):
        """The current level's most recent actions that ended in GAME_OVER, as evidence that never scrolls away."""
        import numpy as np

        def board(value):
            frame = np.asarray(value['frames'][-1])
            return hex_rows(frame) or frame.tolist()
        records = []
        for index, transition in enumerate(self.history):
            before, after = transition['before'], transition['after']
            if after['state'] != 'GAME_OVER' or before['levels_completed'] != level:
                continue
            records.append({'transition_id': transition['transition_id'], 'action': transition['action'],
                            'frames_returned': len(after['frames']),
                            'before': {'observation_id': 'o%d' % index, 'final_frame': board(before)},
                            'after': {'observation_id': 'o%d' % (index + 1), 'state': 'GAME_OVER',
                                      'final_frame': board(after)}})
        return records[-self.config.pin_game_overs:]

    def trim_boards(self, history):
        """Prompt-only: drop boards the model already has or that are older than history_board_limit entries."""
        limit, trimmed = self.config.history_board_limit, []
        for age, entry in zip(range(len(history) - 1, -1, -1), history):
            if not isinstance(entry['after'].get('final_frame'), list):
                trimmed.append(entry)
                continue
            if age == 0:  # the newest transition's result is the current board: never send it twice
                note = 'same as evidence.current.final_frame'
            elif limit and age >= limit:
                note = 'omitted (older than the %d newest entries); see changed_cells' % limit
            else:
                trimmed.append(entry)
                continue
            trimmed.append({**entry, 'after': {**entry['after'], 'final_frame': note}})
        return trimmed

    def parse(self, text, observation, recovery=None):
        value = strict_json(text)
        check = bool(recovery and recovery.get('check'))
        offer = recovery.get('offer') if recovery else None
        due = self.lesson_due() if self.config.game_over_lessons else None
        may_explain, must_explain = self.idle_state()
        checking = bool(self.config.lesson_check and (self.lessons or self.idle))
        attempting = bool(self.config.attempts and self.late())
        # with the attempts layer, a further lesson is the agent's choice once lessons exist (the attempt has its own note)
        optional_lesson = bool(due and self.lesson_optional())
        choosing = bool(due and self.config.game_over_choice and self.late())
        reflecting = self.reflection_due()
        if reflecting:
            check_progress_reflection(value.get('progress_reflection') if isinstance(value, dict) else None)
        elif self.config.progress_reflection and isinstance(value, dict):
            value.pop('progress_reflection', None)
        if isinstance(value, dict) and self.config.game_over_lessons:
            if not due or (optional_lesson and value.get('game_over_lesson') is None):
                value.pop('game_over_lesson', None)
            elif 'game_over_lesson' not in value:
                raise ValueError('your last attempt ended in GAME_OVER: write game_over_lesson {rule, applies_when}')
            if choosing:
                check_game_over_choice(value.get('game_over_choice'))
            elif self.config.game_over_choice:
                value.pop('game_over_choice', None)
            if not checking:
                value.pop('lesson_check', None)
            elif 'lesson_check' not in value:
                raise ValueError('lesson_check is required while game_over_lessons exist' if not self.config.no_effect_lessons
                                 else 'lesson_check is required while lessons exist')
        lessoning = bool(due) and isinstance(value, dict) and 'game_over_lesson' in value
        wants_restart = (isinstance(value, dict) and isinstance(value.get('action'), dict)
                         and value['action'].get('action_id') == 0 and bool(self.config.attempts_restart and self.late()))
        with_plan = bool(attempting and self.config.attempt_plan)
        # (with attempt_plan the note is also due while an attempt runs, when the controller asks for the plan again)
        review = self.review_due() if with_plan and self.attempt_note_due() is None else None
        note_due = attempting and (self.attempt_note_due() is not None or review is not None)
        if with_plan and wants_restart and not self.may_restart(observation):
            # (said first: a reply sent back for what its note lacks would only be refused on the next try)
            raise ValueError('restart refused: no action has been taken on this attempt yet')
        if (wants_restart and self.config.restart_tested and not self.told_untried and self.may_restart(observation)
                and isinstance(value.get('restart'), dict) and value['restart'].get('case') == 'no_way_left'):
            # Held once against the controller's own record, before anything else of the reply is looked at (a reply
            # sent back for what its note lacks would be sent back for this on the next try). Sent again on the same
            # turn, the restart is the agent's to make.
            found = self.nearest_untried(observation)
            if found:
                moves, untried = found
                names = ' and '.join('ACTION%d' % a for a in untried) if len(untried) < 3 else (
                    ', '.join('ACTION%d' % a for a in untried[:-1]) + ' and ACTION%d' % untried[-1])
                if not moves:
                    one = len(untried) == 1
                    raise ValueError(TESTED_BACK_HERE % (names, 'it' if one else 'one of them',
                                                         'it cannot' if one else 'none of them can'))
                # (a way of up to TESTED_PATH_SHOWN moves is written out; a longer one is only counted)
                way = ('%d moves' % len(moves) if len(moves) > TESTED_PATH_SHOWN else
                       ', '.join('ACTION%d' % m['action_id'] if m['action_id'] != 6 else
                                 'click (%d,%d)' % (m['action_data']['x'], m['action_data']['y']) for m in moves))
                one = len(moves) == 1
                raise ValueError(TESTED_BACK_NEAR % (way, 'a move' if one else 'moves' if len(moves) <= TESTED_PATH_SHOWN else 'all',
                                                     'it' if one else 'they', names))
        # untried: with the note of an ended attempt or of a restart, once enough attempts have ended; never at a review
        need_untried = with_plan and (self.untried_due(restart=True) if wants_restart
                                      else review is None and self.attempt_note_due() is not None and self.untried_due())
        # (every field a note needs is named at once: each reply sent back uses up one of the turn's few tries)
        budget = bool(with_plan and self.config.plan_budget)
        note_fields = ((PLAN_FIELDS.replace('needs, order', 'needs, left, order') if budget else PLAN_FIELDS)
                       + (', untried' if need_untried else '')) if with_plan else 'spent_on, showed, next'
        if isinstance(value, dict) and self.config.attempts:
            if wants_restart:
                missing = [name for name in ('restart', 'attempt_note') if name not in value]
                if missing:
                    raise ValueError('a restart (action 0) needs restart {case, reason} and attempt_note {%s} in the same '
                                     'reply; missing: %s' % (note_fields, ', '.join(missing)))
            else:
                if value.get('restart') is not None and self.config.attempts_restart and self.late():
                    raise ValueError('restart is written but the action is not 0: to restart the level choose action 0, '
                                     'otherwise leave restart out')
                value.pop('restart', None)
                if not note_due:
                    value.pop('attempt_note', None)       # allowed by the run's one schema, asked for when an attempt ended
                elif 'attempt_note' not in value:
                    if review is not None:
                        raise ValueError('a review of your plan is due (%s): write attempt_note {%s}' % (review, note_fields))
                    ended = self.attempt_note_due()
                    raise ValueError('attempt %d at this level has just ended: write attempt_note {%s}'
                                     % (ended['attempt'], note_fields))
        noting_attempt = isinstance(value, dict) and self.config.attempts and 'attempt_note' in value
        if isinstance(value, dict) and self.config.attempt_plan:
            # step and step_done never send a reply back: a step that is missing or names no step counts as 0 (the
            # action serves none), and a step_done that names no step is dropped. On a turn that writes a plan, step is
            # read against that plan and nothing of it can be done yet.
            written = value['attempt_note'].get('steps') if noting_attempt and isinstance(value['attempt_note'], dict) else None
            count = len(written) if isinstance(written, list) else len(self.plan['steps']) if self.plan is not None else 0
            if not with_plan or wants_restart or not (noting_attempt or self.plan is not None):
                value.pop('step', None)
                value.pop('step_done', None)
            else:
                if type(value.get('step')) is not int or not 0 <= value['step'] <= count:
                    value['step'] = 0
                if noting_attempt or type(value.get('step_done')) is not int or not 1 <= value['step_done'] <= count:
                    value.pop('step_done', None)
        stepping = isinstance(value, dict) and self.config.attempt_plan and 'step' in value
        if isinstance(value, dict) and self.config.no_effect_lessons:
            if not may_explain or (not must_explain and value.get('no_effect_lesson') is None):
                value.pop('no_effect_lesson', None)       # not asked for, or "not yet" while the choice is the agent's
            elif 'no_effect_lesson' not in value:
                raise ValueError('your action %s changed nothing and must be explained now: write no_effect_lesson '
                                 '{rule, applies_when, replaces}' % self.idle_case['transition_id'])
            if not checking:
                value.pop('lesson_check', None)
            elif 'lesson_check' not in value:
                raise ValueError('lesson_check is required while lessons exist')
        explaining = isinstance(value, dict) and may_explain and 'no_effect_lesson' in value
        looks = self.looks_shown if self.config.object_ledger else set()
        if isinstance(value, dict) and self.config.object_ledger:
            if not looks or value.get('thing_note') is None:
                value.pop('thing_note', None)             # optional, and meaningless with nothing listed
            if not looks:
                value.pop('thing_check', None)
            elif 'thing_check' not in value:
                raise ValueError('thing_check is required: say which thing in evidence.things your action is aimed at')
        noting = isinstance(value, dict) and bool(looks) and 'thing_note' in value
        may_brief, must_brief = self.brief_state(observation)
        if isinstance(value, dict) and self.config.level_brief:
            if must_brief:
                missing = [name for name in ('level_brief', 'rule_notes') if name not in value]
                if missing:     # both named at once: every reply sent back uses up one of this turn's few retries
                    raise ValueError('this is your first turn on level %d: write level_brief {won_by, different, why, first} '
                                     'and rule_notes (an empty list if evidence.rules lacks nothing); missing: %s'
                                     % (observation.levels_completed + 1, ', '.join(missing)))
            else:
                if not may_brief or value.get('level_brief') is None:
                    value.pop('level_brief', None)        # no earlier level to compare with, or nothing to replace
                if not value.get('rule_notes'):
                    value.pop('rule_notes', None)         # optional, and an empty list records nothing
        briefing = isinstance(value, dict) and self.config.level_brief and 'level_brief' in value
        ruling = isinstance(value, dict) and self.config.level_brief and 'rule_notes' in value
        if isinstance(value, dict) and self.config.level_notes and not (self.memory_on() and value.get('level_notes')):
            # optional, and an empty list records nothing; with memory_when_long it is not asked for until the level
            # runs long, and the run's one schema still allows it
            value.pop('level_notes', None)
        jotting = isinstance(value, dict) and self.config.level_notes and 'level_notes' in value
        if isinstance(value, dict):
            # One schema serves the whole run, so a reply may carry a recovery field nobody asked for this
            # turn. It is dropped, not rejected. In the control the schema has no such field.
            if not check and (self.config.stall_window or self.config.stall_level_ratio):
                value.pop('recovery', None)
            if not offer and self.config.replay_after_reset and value.get('replay') == 0:
                value.pop('replay')
            if check and 'recovery' not in value:
                raise ValueError('a recovery check is due: answer it in recovery {choice, reason}')
            if offer and 'replay' not in value:
                raise ValueError('a replay offer is present: set replay (0 for none)')
            if not offer and 'replay' in value and self.config.replay_after_reset:
                raise ValueError('replay is only available on the turn after a reset, when replay_offer is present')
        expecting = self.config.expect_checks and self.late()
        reviewing = expecting and self.expect_failed is not None
        if isinstance(value, dict) and expecting:
            if 'expect' not in value:
                raise ValueError('expect is required: {change, where, rule}')
            if not reviewing:
                value.pop('expect_review', None)          # allowed by the run's one schema, asked for after a failure
            elif 'expect_review' not in value:
                raise ValueError('your last expectation did not come true: write expect_review')
        replanning = self.config.revisit_notes and self.late() and self.revisit(observation) is not None
        if isinstance(value, dict) and self.config.revisit_notes:
            if not replanning:
                value.pop('change_of_plan', None)
            elif 'change_of_plan' not in value:
                raise ValueError('evidence.seen_before is shown: write change_of_plan')
        planning = bool(self.config.plan_ahead and self.late())
        if isinstance(value, dict) and self.config.plan_ahead and not planning:
            value.pop('mechanic', None)                   # allowed by the run's one schema, read only once the switch acts
            value.pop('route', None)
        if wants_restart and planning and value.get('route') is not None:
            # (a route is sent in place of the agent's own action: the restart would not be made)
            raise ValueError('a restart cannot be combined with a route: leave route out')
        expected = {'action'} | ({'hypotheses'} if self.rank >= 2 else set())
        expected |= ({'mechanic', 'route'} & set(value)) if planning and isinstance(value, dict) else set()
        expected |= ({'expect'} if expecting else set()) | ({'expect_review'} if reviewing else set())
        expected |= {'change_of_plan'} if replanning else set()
        expected |= ({'recovery'} if check else set()) | ({'replay'} if offer else set())
        expected |= ({'game_over_lesson'} if lessoning else set()) | ({'lesson_check'} if checking else set())
        expected |= {'game_over_choice'} if choosing else set()
        expected |= {'progress_reflection'} if reflecting else set()
        expected |= ({'attempt_note'} if noting_attempt else set()) | ({'restart'} if wants_restart else set())
        expected |= ({'step'} | ({'step_done'} & set(value))) if stepping else set()
        expected |= {'no_effect_lesson'} if explaining else set()
        expected |= ({'thing_check'} if looks else set()) | ({'thing_note'} if noting else set())
        expected |= ({'level_brief'} if briefing else set()) | ({'rule_notes'} if ruling else set())
        expected |= {'level_notes'} if jotting else set()
        expected |= {'experiment'} if self.rank >= 3 else set()
        expected |= {'prediction'} if self.rank >= 4 else set()
        expected |= {'plan'} if self.rank >= 5 else set()
        if not isinstance(value, dict) or set(value) != expected:
            raise ValueError('response does not match stage contract; no repair or fallback')
        action = value['action']
        if expecting:
            import numpy as np
            stated, shape = value['expect'], np.asarray(observation.latest_frame).shape
            if (not isinstance(stated, dict) or set(stated) != {'change', 'where', 'rule'} or not isinstance(stated['change'], str)
                    or not 1 <= len(stated['change']) <= EXPECT_LENGTH):
                raise ValueError('expect needs change (1 to %d characters), where and rule' % EXPECT_LENGTH)
            box = stated['where']
            if box is not None and (not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box)
                                    or len(shape) != 2 or not 0 <= box[0] <= box[2] < shape[1] or not 0 <= box[1] <= box[3] < shape[0]):
                raise ValueError('expect.where must be null or [x0, y0, x1, y1] with x0 <= x1 and y0 <= y1 inside the board')
            if type(stated['rule']) is not int or not 0 <= stated['rule'] <= len(self.rules):
                raise ValueError('expect.rule must be 0 or the number of a rule in evidence.rules (1 to %d)' % len(self.rules))
            if reviewing and (not isinstance(value['expect_review'], str) or not 1 <= len(value['expect_review']) <= REVIEW_LENGTH):
                raise ValueError('expect_review must be 1 to %d characters' % REVIEW_LENGTH)
        if replanning and (not isinstance(value['change_of_plan'], str) or not 1 <= len(value['change_of_plan']) <= PLAN_LENGTH):
            raise ValueError('change_of_plan must be 1 to %d characters' % PLAN_LENGTH)
        if noting_attempt and with_plan:
            note = value['attempt_note']
            rests = self.rests_asked()
            if isinstance(note, dict):
                if not need_untried:
                    note.pop('untried', None)             # allowed by the run's one schema, asked for when it is due
                if not rests:
                    note.pop('rests_on', None)
                elif type(note.get('rests_on')) is not int or not 0 <= note['rests_on'] <= len(self.rules):
                    note['rests_on'] = 0                  # no rule named, or a number that is no rule: it rests on none
            wanted = (set(PLAN_TEXT) | {'same_idea', 'steps', 'needs'} | ({'untried'} if need_untried else set())
                      | ({'rests_on'} if rests else set()) | ({'left'} if budget else set()))
            if isinstance(note, dict) and need_untried and 'untried' not in note:
                raise ValueError('%d attempts at this level have ended (this one counted): attempt_note also needs untried, '
                                 'the test of something not done on this level yet that the next plan begins with (1 to %d '
                                 'characters)' % (len(self.attempts) + (1 if wants_restart else 0), UNTRIED_LENGTH))
            if (not isinstance(note, dict) or set(note) != wanted
                    or any(not isinstance(note[k], str) or not 1 <= len(note[k]) <= n for k, n in PLAN_TEXT.items())
                    or type(note['same_idea']) is not bool or not isinstance(note['steps'], list)
                    or not PLAN_STEPS_FEWEST <= len(note['steps']) <= PLAN_STEPS_MOST
                    or any(not isinstance(text, str) or not 1 <= len(text) <= PLAN_STEP_LENGTH for text in note['steps'])
                    or type(note['needs']) is not int or not 1 <= note['needs'] <= PLAN_NEEDS_MOST
                    or (budget and (type(note['left']) is not int or not 0 <= note['left'] <= PLAN_NEEDS_MOST))
                    or (need_untried and (not isinstance(note['untried'], str) or not 1 <= len(note['untried']) <= UNTRIED_LENGTH))):
                raise ValueError('attempt_note needs %s (1 to %d characters each), same_idea (true or false), steps (%d to %d, '
                                 'each 1 to %d characters) and needs (a whole number from 1 to %d)%s%s' % (
                                     ', '.join(PLAN_TEXT), max(PLAN_TEXT.values()), PLAN_STEPS_FEWEST, PLAN_STEPS_MOST,
                                     PLAN_STEP_LENGTH, PLAN_NEEDS_MOST,
                                     ', left (a whole number from 0 to %d, 0 if nothing tells you)' % PLAN_NEEDS_MOST if budget else '',
                                     ', and untried (1 to %d characters)' % UNTRIED_LENGTH if need_untried else ''))
        elif noting_attempt:
            note = value['attempt_note']
            if (not isinstance(note, dict) or set(note) != set(ATTEMPT_LIMITS)
                    or any(not isinstance(note[k], str) or not 1 <= len(note[k]) <= n for k, n in ATTEMPT_LIMITS.items())):
                raise ValueError('attempt_note needs %s' % ', '.join('%s (1 to %d characters)' % item for item in ATTEMPT_LIMITS.items()))
        if wants_restart:
            stated = value['restart']
            if (not isinstance(stated, dict) or set(stated) != {'case', 'reason'} or stated['case'] not in RESTART_CASES
                    or not isinstance(stated['reason'], str) or not 1 <= len(stated['reason']) <= RESTART_REASON):
                raise ValueError('restart needs case ("%s") and reason (1 to %d characters)' % ('" or "'.join(RESTART_CASES), RESTART_REASON))
        if lessoning and self.tidy():
            lesson = value['game_over_lesson']
            if (not isinstance(lesson, dict) or set(lesson) - {'replaces'} != {'rule', 'applies_when'}
                    or any(not isinstance(lesson[k], str) or not 1 <= len(lesson[k]) <= 600 for k in ('rule', 'applies_when'))):
                raise ValueError('game_over_lesson needs rule and applies_when, each 1 to 600 characters')
            replaces = lesson.get('replaces', 0)
            if type(replaces) is not int or not 0 <= replaces <= len(self.lessons):
                raise ValueError('game_over_lesson.replaces must be 0 or the number of an existing lesson (1 to %d)'
                                 % len(self.lessons))
        elif lessoning:
            lesson = value['game_over_lesson']
            if self.config.memory_when_long and isinstance(lesson, dict):
                lesson.pop('replaces', None)              # allowed by the run's one schema, asked for only once roomy
            if (not isinstance(lesson, dict) or set(lesson) != {'rule', 'applies_when'}
                    or any(not isinstance(v, str) or not 1 <= len(v) <= 600 for v in lesson.values())):
                raise ValueError('game_over_lesson needs rule and applies_when, each 1 to 600 characters')
        if checking and (not isinstance(value['lesson_check'], str) or not 1 <= len(value['lesson_check']) <= 600):
            raise ValueError('lesson_check must be 1 to 600 characters')
        if looks and (not isinstance(value['thing_check'], str) or not 1 <= len(value['thing_check']) <= 400):
            raise ValueError('thing_check must be 1 to 400 characters')
        if noting:
            note = value['thing_note']
            if (not isinstance(note, dict) or set(note) != {'look', 'does'} or not isinstance(note['does'], str)
                    or not 1 <= len(note['does']) <= 300):
                raise ValueError('thing_note needs look and does (1 to 300 characters)')
            if note['look'] not in looks:
                raise ValueError('thing_note.look must be the letter of a look in evidence.things: %s'
                                 % ', '.join(sorted(looks, key=lambda s: (len(s), s))))
        if briefing:
            brief = value['level_brief']
            if (not isinstance(brief, dict) or set(brief) != set(BRIEF_LIMITS)
                    or any(not isinstance(brief[k], str) or not 1 <= len(brief[k]) <= n for k, n in BRIEF_LIMITS.items())):
                raise ValueError('level_brief needs %s' % ', '.join('%s (1 to %d characters)' % item for item in BRIEF_LIMITS.items()))
        if ruling:
            notes, replaced = value['rule_notes'], set()
            if not isinstance(notes, list) or len(notes) > self.rule_limit:
                raise ValueError('rule_notes must be a list of at most %d items' % self.rule_limit)
            for note in notes:
                if (not isinstance(note, dict) or set(note) != {'rule', 'replaces'} or not isinstance(note['rule'], str)
                        or not 1 <= len(note['rule']) <= 300 or type(note['replaces']) is not int
                        or not 0 <= note['replaces'] <= len(self.rules)):
                    raise ValueError('each rule_notes item needs rule (1 to 300 characters) and replaces (0 to add it, or '
                                     'the number of a rule in evidence.rules, of which there are %d)' % len(self.rules))
                if note['replaces'] and note['replaces'] in replaced:
                    raise ValueError('two rule_notes items replace rule %d' % note['replaces'])
                replaced.add(note['replaces'])
            if len(self.rules) + sum(not note['replaces'] for note in notes) > self.rule_limit:
                raise ValueError('at most %d rules are kept and %d are recorded: a new rule has to replace one '
                                 '(set replaces to its number)' % (self.rule_limit, len(self.rules)))
        if jotting:
            notes, replaced = value['level_notes'], set()
            if not isinstance(notes, list) or len(notes) > NOTE_LIMIT:
                raise ValueError('level_notes must be a list of at most %d items' % NOTE_LIMIT)
            for note in notes:
                if (not isinstance(note, dict) or set(note) - {'open'} != {'note', 'replaces'}
                        or not isinstance(note['note'], str) or not 1 <= len(note['note']) <= NOTE_LENGTH
                        or type(note.get('open', False)) is not bool or type(note['replaces']) is not int
                        or not 0 <= note['replaces'] <= len(self.notes)):
                    raise ValueError('each level_notes item needs note (1 to %d characters), open (true or false) and '
                                     'replaces (0 to add it, or the number of a note in evidence.level_notes, of which '
                                     'there are %d)' % (NOTE_LENGTH, len(self.notes)))
                if note['replaces'] and note['replaces'] in replaced:
                    raise ValueError('two level_notes items replace note %d' % note['replaces'])
                replaced.add(note['replaces'])
            if len(self.notes) + sum(not note['replaces'] for note in notes) > NOTE_LIMIT:
                raise ValueError('at most %d level notes are kept and %d are recorded: a new note has to replace one '
                                 '(set replaces to its number)' % (NOTE_LIMIT, len(self.notes)))
        if explaining:
            lesson = value['no_effect_lesson']
            if (not isinstance(lesson, dict) or set(lesson) != {'rule', 'applies_when', 'replaces'}
                    or any(not isinstance(lesson[k], str) or not 1 <= len(lesson[k]) <= 600 for k in ('rule', 'applies_when'))):
                raise ValueError('no_effect_lesson needs rule and applies_when, each 1 to 600 characters, and replaces')
            if type(lesson['replaces']) is not int or not 0 <= lesson['replaces'] <= len(self.idle):
                raise ValueError('no_effect_lesson.replaces must be 0 or the number of an existing lesson (1 to %d)'
                                 % len(self.idle))
        lowest = 0 if self.config.model_may_reset or (self.config.attempts_restart and self.late()) else 1
        if (not isinstance(action, dict) or set(action) != {'action_id', 'action_data'}
                or type(action['action_id']) is not int or not lowest <= action['action_id'] <= 7
                or not isinstance(action['action_data'], dict)):
            raise ValueError('invalid action shape/type')
        data = action['action_data']
        resetting = action['action_id'] == 0
        if resetting:
            if data:
                raise ValueError('a reset takes empty action_data')
            if self.config.attempts_restart:
                if not self.may_restart(observation):
                    raise ValueError('restart refused: no action has been taken on this attempt yet')
            elif not recovery or not recovery.get('may_reset'):
                raise ValueError('reset refused: no action has been taken on this attempt yet')
            if self.config.recovery_pricing and not recovery['reset_pays_back']:
                raise ValueError('reset refused: too few actions remain for a new attempt')
        if check:
            answer = value['recovery']
            if (not isinstance(answer, dict) or set(answer) != {'choice', 'reason'}
                    or answer['choice'] not in ('continue', 'reset')
                    or not isinstance(answer['reason'], str) or len(answer['reason']) > 1000):
                raise ValueError('recovery needs choice "continue" or "reset" and a reason of at most 1000 characters')
            if (answer['choice'] == 'reset') != resetting:
                raise ValueError('recovery.choice and the action disagree: a reset is action 0')
        if offer:
            count = value['replay']
            if type(count) is not int or not 0 <= count <= offer['largest_replay']:
                raise ValueError('replay must be a whole number from 0 to %d' % offer['largest_replay'])
        if action['action_id'] == 6 and (set(data) != {'x', 'y'} or any(type(data[k]) is not int for k in data)):
            raise ValueError('click needs strictly integer x,y')
        # (the agent's own restart is told apart by its source, so that the game lets a reset through from a live board)
        decision = ActionDecision(action['action_id'], data,
                                  source='agent_restart' if resetting and self.config.attempts_restart else 'api_evaluation')
        serialize_action(decision, game_id=observation.game_id, guid=observation.guid,
                         legal_actions=observation.available_actions, allow_level_reset=resetting)
        if self.rank >= 2:
            hypotheses = value['hypotheses']
            allowed = {h['transition_id'] for h in self.history[-self.config.history_limit:]}
            if self.config.observation_evidence_ids:
                # Every recorded transition and board is citable: each one is in the evidence log, so provenance holds.
                n = len(self.history)
                allowed |= {'t%d' % k for k in range(1, n + 1)} | {'o%d' % k for k in range(n + 1)}
            # Previously stored claims retain explicit provenance even when raw records have left the prompt.
            allowed |= {r for h in self.hypotheses for r in h['evidence_ids']}
            if not isinstance(hypotheses, list) or len(hypotheses) > 8:
                raise ValueError('at most eight hypotheses')
            ids = set()
            for h in hypotheses:
                if not isinstance(h, dict) or set(h) != {'id', 'statement', 'status', 'evidence_ids'}:
                    raise ValueError('invalid hypothesis shape')
                # Specific reasons: the retry receives this text and can only fix what it names.
                if not isinstance(h['id'], str) or not 1 <= len(h['id']) <= 64:
                    raise ValueError('hypothesis id must be a string of 1-64 characters')
                if h['id'] in ids:
                    raise ValueError('duplicate hypothesis id %r' % h['id'])
                if not isinstance(h['statement'], str) or not 1 <= len(h['statement']) <= 1000:
                    raise ValueError('hypothesis %r statement must be 1-1000 characters' % h['id'])
                if h['status'] not in ('tentative', 'supported_locally', 'contradicted'):
                    raise ValueError('hypothesis %r has an unknown status' % h['id'])
                if not isinstance(h['evidence_ids'], list) or any(not isinstance(r, str) for r in h['evidence_ids']):
                    raise ValueError('hypothesis %r evidence_ids must be a list of strings' % h['id'])
                if len(set(h['evidence_ids'])) != len(h['evidence_ids']):
                    raise ValueError('hypothesis %r repeats an evidence id' % h['id'])
                unavailable = sorted(set(h['evidence_ids']) - allowed)
                if unavailable:
                    raise ValueError('hypothesis %r cites unavailable evidence %s; citable: %s' % (
                        h['id'], unavailable, describe_citable(allowed)))
                if h['status'] != 'tentative' and not h['evidence_ids']:
                    raise ValueError('asserted hypothesis status needs evidence')
                ids.add(h['id'])
        if self.rank >= 3 and (not isinstance(value['experiment'], str) or len(value['experiment']) > 1000):
            raise ValueError('invalid experiment statement')
        if self.rank >= 4 and (not isinstance(value['prediction'], dict) or set(value['prediction']) != set(PREDICATES)
                or any(v is not None and type(v) is not bool for v in value['prediction'].values())):
            raise ValueError('invalid prediction')
        if self.rank >= 5 and (not isinstance(value['plan'], list) or len(value['plan']) > 4
                or any(not isinstance(s, str) or len(s) > 500 for s in value['plan'])):
            raise ValueError('invalid bounded plan')
        if planning:
            # Last of all: from here nothing sends the reply back, so what is kept and queued belongs to a reply that stands.
            import numpy as np
            frame = np.asarray(observation.latest_frame)
            written = self.planner.read(value['mechanic'], frame, observation.available_actions) if 'mechanic' in value else None
            asked = value.get('route')
            if asked is not None:
                count = len(self.planner.mechanics) + (1 if written is not None and not written['replaces'] else 0)
                if (not isinstance(asked, dict) or not {'mechanic', 'to', 'send'} <= set(asked) <= {'mechanic', 'to', 'send', 'although_bar_short'}
                        or type(asked['mechanic']) is not int or not 1 <= asked['mechanic'] <= count
                        or not isinstance(asked['to'], list) or len(asked['to']) != 2 or any(type(n) is not int for n in asked['to'])
                        or frame.ndim != 2 or not (0 <= asked['to'][0] < frame.shape[1] and 0 <= asked['to'][1] < frame.shape[0])
                        or type(asked['send']) is not bool or type(asked.get('although_bar_short', False)) is not bool):
                    raise ValueError('route needs mechanic (a number in evidence.mechanics, or of the mechanic written in this '
                                     'reply), to [x, y] on the board, and send true or false')
            where = 'o%d' % len(self.history)
            if written is not None:
                self.planner.write(written, frame, where)
            if asked is not None:
                first = self.planner.begin(asked, frame, where)
                if first is not None:
                    # the route is sent in place of the agent's own action; what it expected of that action is not checked
                    decision = ActionDecision(first, {}, source='controller_plan')
                    value = {k: v for k, v in value.items() if k not in ('expect', 'prediction')}
        return decision, value

    def plan_next(self, observation):
        """The next action of the route being sent, or None. An action that is no longer offered ends the route."""
        queue = self.planner.queue
        if not queue:
            return None
        if observation.state.name != 'NOT_FINISHED' or queue[0] not in observation.available_actions:
            self.planner.plan['ended'] = ('the game was not going on' if observation.state.name != 'NOT_FINISHED'
                                          else 'ACTION%d was no longer offered' % queue[0])
            self.planner.queue = []
            return None
        return queue[0]

    def observe(self, before, decision, after, answer):
        import numpy as np
        same_size = all(f.shape == before.latest_frame.shape for f in after.frames)
        facts = {p: None for p in PREDICATES}
        if same_size:
            facts['any_frame_changed'] = any(not np.array_equal(before.latest_frame, f) for f in after.frames)
            facts['final_frame_changed'] = not np.array_equal(before.latest_frame, after.latest_frame)
        facts['level_increased'] = after.levels_completed > before.levels_completed
        checks = {p: {'predicted': answer.get('prediction', {}).get(p), 'observed': facts[p],
                      'correct': (answer.get('prediction', {}).get(p) == facts[p])
                      if facts[p] is not None and answer.get('prediction', {}).get(p) is not None else None}
                  for p in PREDICATES} if self.rank >= 4 else {}
        transition = {'transition_id': 't' + str(len(self.history) + 1),
            'before': observation_value(before), 'action': {'action_id': decision.action_id, 'action_data': dict(decision.action_data)},
            'dispatch': 'acknowledged', 'after': observation_value(after), 'observed': facts,
            'prediction_checks': checks}
        if self.config.game_over_choice:
            if facts['level_increased']:
                self.last_choice = None
            elif 'game_over_choice' in answer:
                self.last_choice = {'after': self.lesson_due(), **answer['game_over_choice']}
        if self.config.progress_reflection:
            if facts['level_increased']:
                self.last_reflection = None
            elif 'progress_reflection' in answer:
                self.last_reflection = {'actions_on_level': len(self.history) - self.level_began,
                                        **answer['progress_reflection']}
        if 'game_over_lesson' in answer and self.tidy():
            # As below, but a lesson may take the place of an earlier one with the same cause and counts its game overs.
            fatal, lesson = self.lesson_due(), answer['game_over_lesson']
            item = {'after': fatal, 'level': before.levels_completed + 1, 'rule': lesson['rule'],
                    'applies_when': lesson['applies_when'], 'game_overs': 1}
            replaces = lesson.get('replaces', 0)
            if replaces:
                # the rewritten lesson goes to the end, so the list stays in the order its lessons were last written
                item['game_overs'] = self.lessons[replaces - 1].get('game_overs', 1) + 1
                self.lessons = self.lessons[:replaces - 1] + self.lessons[replaces:] + [item]
            else:
                self.lessons = (self.lessons + [item])[-self.lesson_limit:]
        elif 'game_over_lesson' in answer:
            # Written on the turn after the reset that followed a GAME_OVER; kept for the rest of the game.
            fatal = self.lesson_due()
            self.lessons = (self.lessons + [{'after': fatal, 'level': before.levels_completed + 1,
                                             **answer['game_over_lesson']}])[-LESSON_LIMIT:]
        if self.config.no_effect_lessons:
            tid = transition['transition_id']
            if 'no_effect_lesson' in answer:
                # Written once enough actions have followed the one that changed nothing; kept for the rest of
                # the game. A lesson that replaces an earlier one takes its place, so the list stays short.
                lesson = answer['no_effect_lesson']
                item = {'after': self.idle_case['transition_id'], 'through': 't%d' % len(self.history),
                        'level': before.levels_completed + 1, 'rule': lesson['rule'], 'applies_when': lesson['applies_when']}
                if lesson['replaces']:
                    self.idle = self.idle[:lesson['replaces'] - 1] + [item] + self.idle[lesson['replaces']:]
                else:
                    self.idle = (self.idle + [item])[-IDLE_LIMIT:]
                self.idle_case = None
            if self.idle_case is not None and decision.action_id != 0:
                self.idle_case['since'].append(tid)     # one of the agent's own actions that follow it
            nothing = False
            if decision.action_id == 0 or facts['level_increased']:
                self.counter.restart()      # a new attempt: the counter may run again from its start
            elif before.state.name == 'NOT_FINISHED' and after.state.name == 'NOT_FINISHED':
                self.counter.update(before.latest_frame, after.latest_frame)
                nothing = self.counter.key(before.latest_frame) == self.counter.key(after.latest_frame)
            if nothing and self.idle_case is None and decision.source != 'controller_resume':
                # (a saved action repeated when a run is resumed teaches the counter but opens no case: the
                # agent has no turn there in which it could explain it)
                frame = np.asarray(before.latest_frame)
                self.idle_case = {'transition_id': tid, 'action': transition['action'],
                                  'board': hex_rows(frame) or frame.tolist(), 'since': [], 'nothing': [],
                                  'in_between': {tid: self.in_between(before, after)}}
            elif nothing and self.idle_case is not None:
                self.idle_case['nothing'].append(tid)     # a further one while the case is open: explained together
                self.idle_case['in_between'][tid] = self.in_between(before, after)
        if self.config.object_ledger:
            if not self.config.no_effect_lessons:     # otherwise the step counter was learned just above
                if decision.action_id == 0 or facts['level_increased']:
                    self.counter.restart()
                elif before.state.name == 'NOT_FINISHED' and after.state.name == 'NOT_FINISHED':
                    self.counter.update(before.latest_frame, after.latest_frame)
            if 'thing_note' in answer:
                self.thing_notes[answer['thing_note']['look']] = answer['thing_note']['does']
            if facts['level_increased']:
                self.inventory.next_level()           # a new board: nothing has happened at its things yet
            elif decision.action_id != 0:
                data = decision.action_data
                if self.config.attempt_untried and decision.action_id == 6 and np.asarray(before.latest_frame).ndim == 2:
                    # The kind of thing under a click counts as acted on whatever the click did: the ledger does not
                    # mark it when the action changes most of the board at once. (The things of this board were found
                    # when its request was built; finding them again changes nothing.)
                    for thing in self.inventory.find(before.latest_frame):
                        x0, y0, x1, y1 = thing['box']
                        if x0 <= data['x'] <= x1 and y0 <= data['y'] <= y1:
                            self.acted_looks.add(thing['look'])
                self.inventory.observe(before.latest_frame, after.frames, transition['transition_id'],
                                       click=(data['x'], data['y']) if decision.action_id == 6 else None,
                                       ignore=self.counter.mask)
            if self.config.attempt_untried:
                # The looks something has happened at or beside on this level, kept here for all its attempts: the
                # ledger's own marks are forgotten when most of the board changes at once.
                if facts['level_increased']:
                    self.acted_looks = set()
                else:
                    self.acted_looks.update(key[0] for marks in (self.inventory.changed, self.inventory.beside) for key in marks)
        if self.config.level_brief:
            # Both were written on the board this action was chosen on, and are kept outside the eight notes.
            level, where = before.levels_completed + 1, 'o%d' % len(self.history)
            for note in answer.get('rule_notes', ()):
                item = {'rule': note['rule'], 'level': level, 'recorded_at': where}
                if note['replaces']:
                    self.rules[note['replaces'] - 1] = item
                else:
                    self.rules.append(item)
            if 'level_brief' in answer:
                self.brief = {'level': level, 'written_at': where, **answer['level_brief']}
            if facts['level_increased']:
                # The last frame before the game showed the next level. Kept until the next brief is written; it is
                # also set while saved actions are repeated, so a resumed run starts with it.
                earlier = [f for f in after.frames[:-1] if f.shape == before.latest_frame.shape]
                last = np.asarray(earlier[-1]) if earlier else None
                self.won = {'level': level, 'completed_by': transition['transition_id'],
                            'frames_returned': len(after.frames),
                            'board': None if last is None else hex_rows(last) or last.tolist(),
                            'differs_from_board_before': None if last is None else changed_cells(before.latest_frame, last)}
        # (a note written while an attempt runs is a review of its plan: it belongs to no ended attempt. Asked before
        # the counts below move: this action is not in the history yet, so the answer is the one parse had.)
        reviewed = bool(self.config.attempt_plan and 'attempt_note' in answer and decision.action_id != 0
                        and self.attempt_note_due() is None)
        if self.config.attempts:
            # Counted on every action, also while a saved game is repeated, so that a run taken up later starts right.
            if facts['level_increased']:
                self.levels_done.append({'level': before.levels_completed + 1, 'actions': self.attempt_actions + 1,
                                         'was_attempt': len(self.attempts) + 1})
                self.attempts, self.attempt_actions = [], 0
            elif decision.action_id == 0:
                # the controller's reset after a GAME_OVER, or the agent's own restart from a board still in play
                own = before.state.name != 'GAME_OVER'
                self.attempts.append({'attempt': len(self.attempts) + 1, 'actions': self.attempt_actions,
                                      'ended': ('your restart: ' + answer['restart']['case'] if own and 'restart' in answer
                                                else 'your restart' if own else 'GAME_OVER'),
                                      'last_action': self.history[-1]['transition_id'] if self.history else None,
                                      'note': None})
                self.attempt_actions = 0
            else:
                self.attempt_actions += 1
            if 'attempt_note' in answer and self.attempts and not reviewed:
                # written on the first turn after the attempt ended, or with the restart that ended it
                self.attempts[-1]['note'] = dict(answer['attempt_note'])
        if self.config.attempts and self.config.attempt_plan:
            # The plan and the controller's count beside it, rebuilt from the replies alone like the counts above.
            for rule in answer.get('rule_notes', ()):
                if rule['replaces']:                  # a rule written anew starts with no record against it
                    self.rule_relied.pop(rule['replaces'], None)
                    if self.plan is not None and self.plan['rests_on'] == rule['replaces']:
                        self.plan['rests_on'] = 0
            note = answer.get('attempt_note')
            if facts['level_increased']:
                self.plan, self.plan_log, self.idea_ended, self.rule_relied = None, [], 0, {}
            else:
                if decision.action_id == 0:
                    # the attempt that has just ended (appended above) keeps the plans it followed and what became of each
                    if self.plan is not None:
                        self.attempts[-1]['plans'] = self.plan_log + [self.plan_closed(self.attempts[-1]['actions'])]
                        if self.plan['rests_on']:
                            self.rule_relied[self.plan['rests_on']] = self.rule_relied.get(self.plan['rests_on'], 0) + 1
                    self.plan, self.plan_log = None, []
                if isinstance(note, dict) and 'steps' in note:
                    if not reviewed:                  # the plan of a new attempt: did the attempt that ended follow its idea?
                        self.idea_ended = self.idea_ended + 1 if note['same_idea'] else 0
                    else:
                        if self.plan is not None:     # the plan this review replaces, with what the review says of its stretch
                            self.plan_log.append(self.plan_closed(self.attempt_actions - 1, review=note))
                        if not note['same_idea']:
                            self.idea_ended = 0       # a new idea in the middle of an attempt: no attempt has ended on it
                    # written on the board this action was chosen on: the action is the first one under it
                    self.plan = {'idea': note['idea'], 'steps': list(note['steps']), 'needs': note['needs'],
                                 'left': note.get('left') or 0,
                                 'order': note['order'], 'rests_on': note.get('rests_on') or 0, 'untried': note.get('untried'),
                                 'written_at': self.attempt_actions - (1 if decision.action_id != 0 else 0),
                                 'served': [0] * len(note['steps']), 'done': [False] * len(note['steps']),
                                 'none': 0, 'off_run': 0}
                if decision.action_id != 0 and self.plan is not None and 'step' in answer:
                    # (only a reply of the agent's carries a step: an action the controller sends itself is not held
                    # against the plan)
                    plan, step, done = self.plan, answer.get('step', 0), answer.get('step_done')
                    if type(done) is int and 1 <= done <= len(plan['steps']):
                        plan['done'][done - 1] = True
                    if type(step) is int and 1 <= step <= len(plan['steps']):
                        plan['served'][step - 1] += 1
                    else:
                        plan['none'] += 1
                    # in order: did this action serve the earliest step that is not done (as it stands after step_done)?
                    earliest = plan['done'].index(False) + 1 if not all(plan['done']) else None
                    plan['off_run'] = 0 if earliest is None or step == earliest else plan['off_run'] + 1
        if self.config.restart_tested:
            # Every action with the board it was taken from and the board it led to, for all the attempts at the
            # level. A click is kept as a move that can be followed, not as something "tried from a board": it has
            # too many places. Where the action ended the attempt or the board changed its size, no board is kept
            # for where it led. Counted on every action, also while a saved game is repeated.
            if facts['level_increased']:
                self.taken = []
            elif decision.action_id != 0 and before.state.name == 'NOT_FINISHED' and np.asarray(before.latest_frame).ndim == 2:
                lasting = (after.state.name == 'NOT_FINISHED'
                           and np.asarray(after.latest_frame).shape == np.asarray(before.latest_frame).shape)
                self.taken.append((np.array(before.latest_frame), transition['action'],
                                   np.array(after.latest_frame) if lasting else None))
        if self.config.level_notes:
            # Written on the board this action was chosen on; kept until the level is completed.
            where = 'o%d' % len(self.history)
            for note in answer.get('level_notes', ()):
                item = {'note': note['note'], 'open': note.get('open', False), 'written_at': where}
                if note['replaces']:
                    self.notes[note['replaces'] - 1] = item
                else:
                    self.notes.append(item)
            if facts['level_increased']:
                self.past_notes, self.notes = {'level': before.levels_completed + 1, 'notes': self.notes}, []
        if self.config.seek_unknowns:
            recorded = any(answer.get(name) for name in ('thing_note', 'rule_notes', 'level_notes', 'game_over_lesson',
                                                         'no_effect_lesson', 'level_brief'))
            if facts['level_increased']:
                self.level_counts.append(self.level_actions + 1)
                self.level_actions = self.quiet_actions = 0
                self.look_turns, self.level_turn = {}, None
            else:
                self.level_actions += 1
                self.quiet_actions = 0 if recorded else self.quiet_actions + 1
            self.roomy = self.roomy or self.long_level()
            effect = np.zeros(before.latest_frame.shape, dtype=bool)
            for frame in after.frames:
                if frame.shape == effect.shape:
                    effect |= frame != before.latest_frame
            if self.counter.mask is not None and self.counter.mask.shape == effect.shape:
                effect &= ~self.counter.mask
            self.last_effect = bool(effect.any())
        if self.config.fresh_look_cycles:
            self.unchanged.append(bool(
                decision.action_id != 0 and not facts['level_increased']
                and before.state.name == 'NOT_FINISHED' and after.state.name == 'NOT_FINISHED'
                and self.counter.key(before.latest_frame) == self.counter.key(after.latest_frame)))
        if self.config.expect_checks:
            self.expect_failed = None
            stated, tid = answer.get('expect'), transition['transition_id']
            for note in answer.get('rule_notes', ()):
                if note['replaces']:
                    self.rule_marks.pop(note['replaces'], None)     # a rule written anew starts with no record
            if facts['level_increased']:
                self.expect_held, self.expect_run = {}, 0          # the boards of a completed level compare with nothing
            elif stated is not None and same_size and before.latest_frame.ndim == 2:
                changed = np.asarray(before.latest_frame) != np.asarray(after.latest_frame)
                if self.counter.mask is not None and self.counter.mask.shape == changed.shape:
                    changed &= ~self.counter.mask
                box = stated['where']
                held = bool(changed[box[1]:box[3] + 1, box[0]:box[2] + 1].any()) if box is not None else not changed.any()
                self.expect_run = 0 if held else self.expect_run + 1
                if stated['rule']:
                    self.rule_marks.setdefault(stated['rule'], {'held': 0, 'failed': 0})['held' if held else 'failed'] += 1
                frame = np.asarray(before.latest_frame)
                if held:
                    self.expect_held[decision.action_id] = {'transition_id': tid, 'expected': stated['change'], 'where': box,
                                                            'board_before': hex_rows(frame) or frame.tolist()}
                elif after.state.name == 'NOT_FINISHED':
                    ys, xs = np.nonzero(changed)
                    self.expect_failed = {
                        'transition_id': tid, 'action': transition['action'], 'expected': stated['change'], 'where': box,
                        'rule': stated['rule'],
                        'cells_that_changed': {'count': int(len(xs)), 'box': [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]}
                        if len(xs) else 'none',
                        'failed_in_a_row': self.expect_run,
                        'last_time_it_held': self.expect_held.get(decision.action_id)}
        if self.config.plan_ahead or self.config.revisit_bars:
            ordinary = (decision.action_id != 0 and not facts['level_increased'] and same_size
                        and before.state.name == 'NOT_FINISHED' and after.state.name == 'NOT_FINISHED')
            if facts['level_increased']:
                self.bars.level()
            elif decision.action_id == 0:
                self.bars.restart()
            elif ordinary:
                self.bars.update(before.latest_frame, after.latest_frame)
            if self.config.plan_ahead:
                tid = transition['transition_id']
                sending = decision.source == 'controller_plan'
                self.planner.record(before.latest_frame, decision.action_id, after.latest_frame, tid, ordinary,
                                    facts['level_increased'])
                if sending:
                    self.planner.stepped(before.latest_frame, after.latest_frame, tid, after.state.name,
                                         facts['level_increased'], ignore=self.counter.mask)
        if self.config.revisit_notes:
            if facts['level_increased']:
                self.trail = []
            elif same_size and (not self.trail or self.trail[-1]['frame'].shape == np.asarray(after.latest_frame).shape):
                if not self.trail:
                    self.trail.append({'frame': np.array(before.latest_frame), 'id': 'o%d' % len(self.history)})
                if decision.action_id != 0:         # a restart is not a choice made from the board
                    self.trail[-1].update(action=transition['action'], by=transition['transition_id'])
                self.trail.append({'frame': np.array(after.latest_frame), 'id': 'o%d' % (len(self.history) + 1)})
        self.history.append(transition)
        if facts['level_increased']:
            self.level_began, self.fresh_looks = len(self.history), 0
            self.fresh_next, self.fresh_log, self.fresh_refused = None, [], 0
        if self.config.grid_encoding == 'hex_rows':
            entry = compact_transition(transition, before, after, self.config.observation_evidence_ids)
            if self.config.frames_in_between and len(after.frames) > 1 and not facts['level_increased']:
                # (a level's last frames are shown on the next level's first turn: evidence.completed_level)
                seen = frames_between(before.latest_frame, after.frames, self.counter.mask)
                if seen:
                    entry['seen_in_between'] = seen
            self.compact.append(entry)
        if self.rank >= 2:
            self.hypotheses = answer['hypotheses']
            if facts['level_increased'] and self.config.clear_hypotheses_on_level:
                # Do not carry layout-specific coordinates/claims to the next level automatically.
                self.hypotheses = []
        return transition
