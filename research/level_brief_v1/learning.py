"""Experiment continuity and evidence review for the updated layered runner."""
import json

from research.claude_arc_v1.config import strict_json
from research.claude_arc_v1.policy import RULES_NOTE, response_schema
from .alternatives import move
from .experiments import Experiment, Variations, text, plan_schema
from . import rule_checks
from .interactions import InteractionPolicy
from .review import Record

STORES = ('thing_note', 'level_brief', 'game_over_lesson', 'no_effect_lesson')
BASIS = 'Optional list of 1-4 earlier tN observations supporting this interpretation'
GUIDE = (
    'Keep observed changes separate from proposed causes. measured summarizes actual frames. '
    'Rules, notes, lessons, briefs and hypotheses are interpretations. basis lists model citations, '
    'not proof. Treat provisional entries as unverified. Cite direct observations, include setup and scope, '
    'and keep untested explanations tentative. You may also add basis to a level_brief or new test. '
    'A hypothesis ID must keep the same meaning. '
    'If new evidence challenges a stored claim, use challenge and qualify any affected notes. '
    'A review marker means the advice remains disputed. review_index lists the observations to compare.'
)
REVIEW = (
    'Entries marked review may conflict. Shared timing or observations suggest a comparison only. '
    'Compare the earlier outcome with the later one, including motion, orientation and neighbors. '
    'Preserve what actually worked. Misses across resets or different setups are weaker evidence. '
    'Do not follow disputed advice without checking it. '
    'Correct each affected interpretation separately, citing distinct observations from both sides in basis. '
    'If an entry cannot be rewritten now, disregard its disputed explanation.'
)


def reply_schema(config):
    """Extend only the variant's structured reply. Old replies remain valid."""
    result = response_schema(config.stage, config)
    props = result['properties']
    short = dict(type='string', minLength=1, maxLength=160)
    ref = dict(type='string', minLength=2, maxLength=16)
    basis = dict(type='array', minItems=1, maxItems=4, items=ref)
    props['rule_notes']['items']['properties']['basis'] = basis
    rule_checks.extend_schema(props['rule_notes'], ref)
    for name in STORES:
        if name in props:
            props[name]['properties']['basis'] = basis
    props['test'] = dict(type='object', additionalProperties=False, properties=dict(
        fixed=short, expect=short, basis=basis, plans=plan_schema(),
        cases=dict(type='array', minItems=2, maxItems=8, items=dict(type='string', minLength=1, maxLength=80)),
        case=dict(type='integer', minimum=1, maximum=8), after=ref, result=short, stop=short,
        status=dict(type='string', enum=['in_progress', 'completed'])))
    props['challenge'] = dict(type='object', additionalProperties=False,
                              required=['target', 'after', 'difference'],
                              properties=dict(target=short, after=ref, difference=short))
    return result


def schema(config):
    return json.dumps(reply_schema(config), separators=(',', ':'))


def annotated(value):
    for name in (*STORES, 'test'):
        if isinstance(value.get(name), dict):
            yield name, value[name]
    if isinstance(value.get('rule_notes'), list):
        for i, item in enumerate(value['rule_notes']):
            if isinstance(item, dict):
                yield f'rule_notes.{i}', item


class LearningPolicy(InteractionPolicy):
    rule_limit = rule_checks.LIMIT

    def __init__(self, config, budget=None):
        super().__init__(config, budget)
        self.experiment = Experiment(self.history)
        self.deferred_rules = []
        self.variations = Variations()
        self.record = Record(self.history)

    def request(self, observation, rejection=None, recovery=None, **kwargs):
        request = super().request(observation, rejection, recovery, **kwargs)
        if observation.state.name != 'NOT_FINISHED':
            return request
        message = request['messages'][1]
        body = json.loads(message['content'])
        contract = body['output_contract']
        for name, item in annotated(contract):
            if name != 'level_brief':  # leave the four required sections intact
                item['basis'] = BASIS
        if 'rule_notes' in contract:
            contract['rule_notes'][0]['rule'] = 'observed relationship and its conditions, <=300 characters'
        contract['challenge'] = ('Optional {target, after: tN, difference: <=160 chars}. Target rule:N, thing:LOOK, '
                                 'hypothesis:ID, brief, test, loss:tN or idle:tN (lesson after).')
        instructions = body['procedure']
        if RULES_NOTE in instructions:
            instructions[instructions.index(RULES_NOTE)] = (
                'evidence.rules persists across levels. Use rule_notes to record or qualify observed relationships. '
                f'Up to {self.rule_limit} rules. Use replaces to correct an existing rule by number. '
                'Omit rule_notes when nothing changed unless required on level entry.')
        instructions.append(GUIDE)
        self.variations.prompt(body)
        self.experiment.prompt(body, len(self.history))
        self.record.prompt(body['evidence'])
        if 'rule_notes' in contract:
            rule_checks.prompt(body, self.rule_limit-len(self.rules), self.deferred_rules, self.history)
        if 'review' in body['evidence']:
            instructions.append(REVIEW)
        message['content'] = json.dumps(body, separators=(',', ':'), allow_nan=False)
        return request

    def parse(self, raw, observation, recovery=None):
        value = strict_json(raw)
        if not isinstance(value, dict):
            return super().parse(raw, observation, recovery)
        edits, citations = {}, {}
        n = len(self.history)
        valid = {f't{i}' for i in range(1, n+1)}
        for name, item in annotated(value):
            if 'basis' in item:
                refs = item.pop('basis')
                if (not isinstance(refs, list) or not 1 <= len(refs) <= 4
                        or not all(isinstance(r, str) and r in valid for r in refs) or len(set(refs)) != len(refs)):
                    raise ValueError('basis needs 1-4 different observed transition IDs before this action')
                citations[name] = refs
        if 'rule_notes' in value:
            pending, checked = rule_checks.prepare(value['rule_notes'], citations, self.record,
                                                   self.rule_limit-len(self.rules))
            if pending:
                edits['deferred_rules'] = pending
            if checked:
                edits['comparisons'] = checked
        if citations:
            edits['basis'] = citations
        if 'test' in value:
            test = value.pop('test')
            self.experiment.validate(test, n)
            if 'test' in citations and 'fixed' not in test:
                raise ValueError('Use basis only when opening a test. Report case results with after.')
            edits['test'] = test
        if 'challenge' in value:
            c = value.pop('challenge')
            if (not isinstance(c, dict) or set(c) != {'target', 'after', 'difference'}
                    or not all(text(v) for v in c.values()) or c['target'] not in self.record.notes
                    or c['after'] not in valid):
                raise ValueError('challenge needs an existing target, observed tN and a short difference')
            edits['challenge'] = c
        decision, answer = super().parse(json.dumps(value), observation, recovery)
        if edits:
            answer['learning'] = edits
        return decision, answer

    def observe(self, before, decision, after, answer):
        row = super().observe(before, decision, after, answer)
        n, key = len(self.history), move(row['action'])
        advanced = row['observed']['level_increased']
        self.experiment.observe(answer.get('learning', {}).get('test'), n, key == 0, advanced,
                                answer.get('hypotheses', ()), lost=after.state.name == 'GAME_OVER')
        if advanced or key == 0 or after.state.name != 'NOT_FINISHED':
            self.variations = Variations()
        else:
            self.variations.observe(n, before.latest_frame, key, after.latest_frame)
        self.record.learn(self, answer, n, advanced)
        self.record.observe(self, n)
        # Bound unsaved suggestions and expire them once superseded. Never promote one automatically.
        changed = {r['replaces'] for r in answer.get('rule_notes', ()) if r['replaces']}
        saved = {r['rule'] for r in self.rules}
        pending = [p for p in self.deferred_rules
                   if n-p['proposed_at'] < 4 and p['replaces'] not in changed and p['rule'] not in saved]
        pending.extend(dict(p, proposed_at=n) for p in answer.get('learning', {}).get('deferred_rules', ()))
        self.deferred_rules = pending[-3:]
        return row
