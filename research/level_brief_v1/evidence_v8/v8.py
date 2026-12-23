"""V8: the original four layers with bounded, observation-based feedback."""
from collections import deque
import json

import numpy as np

from research.claude_arc_v1 import policy as base
from .recall import Recall, delta


QUESTIONS = {
    'level completed': 'Which setup and order worked? Which conditions still need testing here?',
    'reset': 'What worked before the loss, and which condition will you change this time?',
    'previous loss': 'What changed since that loss? Check surviving examples and the cost before repeating it.',
    'different outcomes': 'The same visible start and input had different endings. Which context could explain this?',
    'return': 'What does revisiting this view achieve? Keep useful retracing or test a different assumption.',
    'reconsider': 'Does this unchanged hypothesis matter to the goal? If so, what cheap test could disprove it?',
}

# Replace the original assumptions where they occur, keeping the same answer contract.
GUIDANCE = {
    base.THINGS_NOTE: (
        'things is a partial list of visual groups. Similar shapes may have different roles, orientations '
        'or surroundings. Large or touching items can be missing or merged. Check the raw board. '
        'changed_at and beside_change_at can reflect animation. A mark does not prove a direct test.'),
    base.THING_CHECK_ASK: (
        'In thing_check give your intended effect and its required setup. If using an earlier rule, '
        'check the actual position, orientation and context. Otherwise say what this tests.'),
    base.RULES_NOTE: (
        'The numbered rules are your interpretations. Keep observed outcomes separate from possible causes. '
        'Include the setup and conditions. Add rule_notes with replaces=0, or correct an existing number. '
        'When full, consolidate explicitly. Excess additions are deferred, never applied automatically.'),
    base.BRIEF_NOTE: (
        'Recheck the level_brief against what actually happened. Revise it if the evidence contradicts '
        'the objective, its prerequisites or your route. A new feature may be irrelevant.'),
    base.IDLE_NOTE: 'no_effect_lessons are provisional explanations. Check that the same conditions apply.',
    base.IDLE_CASE_NOTE: (
        'no_effect_case flags a possible return after excluding suspected counter cells. '
        'Use the raw changes below. Even equal final frames can hide motion or a change of state.'),
    base.IDLE_FORMAT: (
        'For no_effect_lesson give the observed result and tentative explanation in rule, the tested setup '
        'in applies_when and a lesson number to replace or 0. Say when the cause is unknown.'),
    base.LESSONS_NOTE: 'game_over_lessons are recent interpretations of losses. A past loss may depend on timing.',
    base.CHECK_NOTE: 'In lesson_check compare the setup with relevant losses and any exceptions.',
    base.BOTH_CHECK_NOTE: 'In lesson_check compare relevant lessons against the current conditions and exceptions.',
    base.IDLE_CHECK_NOTE: 'In lesson_check compare this setup with earlier apparently ineffective actions.',
}


def guidance(line):
    if line in GUIDANCE:
        return GUIDANCE[line]
    if line.endswith(base.BRIEF_REST):
        return line[:-len(base.BRIEF_REST)] + (
            'Record supported rule_notes, including the setup. In different compare what changed. '
            'In why separate possible relevance from evidence. New features may be incidental. '
            'In first give a cheap test that distinguishes explanations or use the supported plan.')
    if line.startswith('Your last attempt ended in GAME_OVER'):
        return line.split('. ', 1)[0] + (
            '. In game_over_lesson give the observed loss and a tentative cause in rule, '
            'and its scope in applies_when. Retain useful partial successes.')
    if line.startswith('Explain now why '):
        return 'Explain now what the flagged action showed in no_effect_lesson. Correct any mistaken counter inference.'
    if line.startswith('No explanation of '):
        return 'Wait until the next turn to explain this observation. The controller will tell you when it is due.'
    if line.startswith('You may explain '):
        return 'You may report no_effect_lesson now if you have enough evidence. Otherwise wait for the due turn.'
    return line


class Player(base.Policy):
    def __init__(self, config):
        super().__init__(config)
        self.recall = Recall(config.history_limit)
        self.pending = deque(maxlen=config.history_limit)

    @property
    def defer_overflow(self):
        # The original parser still checks each item and replacement slot.
        return self.late()

    def ignored_changes(self):
        # A guessed counter is only a reason to ask about a transition.
        # Don't erase its actual effects from the object ledger.
        return None if self.late() else super().ignored_changes()

    def _case(self, case):
        ids = [case['transition_id'], *case.pop('of_those_also_changed_nothing')]
        case['raw_changes'] = {}
        for ref in ids:
            event = self.history[int(ref[1:]) - 1]
            a, b = (np.asarray(event[side]['frames'][-1]) for side in ('before', 'after'))
            case['raw_changes'][ref] = delta(a, b)
            if ref == ids[0] and not np.array_equal(a, b):
                # The original shortcut "same as current" need not be true.
                case['board'] = self.idle_case['board']
        case['intermediate_excluding_suspected_counter'] = case.pop('in_between')

    def request(self, observation, *args, **kwargs):
        request = super().request(observation, *args, **kwargs)
        if not self.late():
            return request
        message = request['messages'][1]
        body = json.loads(message['content'])
        ev = body['evidence']
        for frame in [ev['current'], *(row[s] for row in ev.get('history', ())
                                      for s in ('before', 'after') if s in row)]:
            frame.pop('game_id', None)
            frame.pop('observation_sha256', None)
        body['procedure'] = [guidance(line) for line in body['procedure']]
        memory = ev['memory'] = dict(free_rule_slots=self.rule_limit - len(self.rules))
        if self.pending:
            memory['unverified_draft'] = self.pending[-1]
        if 'no_effect_case' in ev:
            self._case(ev['no_effect_case'])
            if 'no_effect_lesson' in body['output_contract']:
                body['output_contract']['no_effect_lesson']['rule'] = 'observed effect and possible cause, up to 600 characters'
        if observation.state.name == 'NOT_FINISHED':
            review = self.recall.review(observation.latest_frame)
            if review:
                memory['review'] = dict(review, question=QUESTIONS[review['kind']])
                if 6 in observation.available_actions and review['kind'] != 'level completed':
                    memory['clicks_this_level'] = self.recall.coverage(ev.get('things', {}), observation.latest_frame)
                body['procedure'].append(
                    'Consider memory.review before acting. Earlier aims and citations are fallible. '
                    'The question needs no separate reply. Keep deliberate repeats when useful.')
        message['content'] = json.dumps(body, separators=(',', ':'), allow_nan=False)
        return request

    def observe(self, before, decision, after, answer):
        n = len(self.history) + 1
        active = self.late()
        excess = []
        if active and 'rule_notes' in answer:
            free = self.rule_limit - len(self.rules)
            keep = []
            for note in answer['rule_notes']:
                if note['replaces'] or free:
                    keep.append(note)
                    if not note['replaces']:
                        free -= 1
                else:
                    excess.append(note['rule'])
            answer = dict(answer, rule_notes=keep)
        event = super().observe(before, decision, after, answer)
        # A rejected or timed-out proposal cannot modify this memory or spend a cue.
        mem = self.recall
        if active and decision.action_id and mem.review(before.latest_frame):
            mem.last_review = mem.count
        mem.observe(n, before, decision, after, answer)
        stored = {r['rule'] for r in self.rules}
        for text in excess:
            self.pending.append(dict(text=text, proposed_at=f'o{n-1}', level=before.levels_completed + 1))
        self.pending = deque((p for p in self.pending if p['text'] not in stored
                              and n - int(p['proposed_at'][1:]) <= self.config.history_limit),
                             maxlen=self.pending.maxlen)
        return event
