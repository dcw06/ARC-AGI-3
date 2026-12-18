"""Checks for the preserved layered policy. All evidence comes from past observations."""
import numpy as np
from .experiments import wording
from .review import recall


LIMIT = 16


def extend_schema(notes, ref):
    notes['maxItems'] = LIMIT
    fields = notes['items']['properties']
    fields['replaces']['maximum'] = LIMIT
    pair = dict(type='array', minItems=2, maxItems=2, items=dict(type='integer', minimum=0, maximum=15))
    fields['comparison'] = dict(
        type='object', additionalProperties=False, required=['earlier', 'later', 'at', 'prior', 'current'],
        properties=dict(earlier=ref, later=ref, prior=pair, current=pair,
                        at=dict(type='array', minItems=2, maxItems=2,
                                items=dict(type='integer', minimum=0, maximum=63))))


def colors(history, ref, x, y):
    row = history[int(ref[1:])-1]
    pair = []
    for phase in ('before', 'after'):
        frame = np.asarray(row[phase]['frames'][-1])
        if frame.ndim != 2 or y >= frame.shape[0] or x >= frame.shape[1]:
            return None
        pair.append(int(frame[y, x]))
    return pair


def compare(history, old, refs, check):
    """An exact observation can support a revision. It cannot prove a causal explanation."""
    if check is None:
        return dict(reason='Compare an original citation with a later observation before revising.')
    if not isinstance(check, dict) or set(check) != {'earlier', 'later', 'at', 'prior', 'current'}:
        raise ValueError('comparison needs earlier, later, at, prior and current')
    for key, limit in (('at', 64), ('prior', 16), ('current', 16)):
        pair = check[key]
        if (not isinstance(pair, list) or len(pair) != 2
                or not all(type(value) is int and 0 <= value < limit for value in pair)):
            raise ValueError(f'comparison.{key} needs two integers from 0 to {limit-1}')
    a, b = check['earlier'], check['later']
    if (a not in old or a not in refs or b not in refs or b in old or int(a[1:]) >= int(b[1:])):
        return dict(reason='Cite both the original observation and a distinct later observation in basis.')
    prior, current = (colors(history, ref, *check['at']) for ref in (a, b))
    if prior is None or current is None:
        return dict(reason='The cell is outside one of the cited frames.')
    if (prior, current) != (check['prior'], check['current']):
        return dict(reason='The saved observations disagree with the proposed comparison.',
                    observed=dict(earlier=a, later=b, at=check['at'], prior=prior, current=current))
    if prior == current:
        return dict(reason='The cited cell behaved identically in both observations. Compare a distinguishing cell.')
    return None


def prepare(notes, citations, record, room):
    """Stage edits on a parsed draft. Commit only after the controller acknowledges an action."""
    if not isinstance(notes, list) or len(notes) > LIMIT:
        raise ValueError(f'rule_notes must contain at most {LIMIT} items')
    existing = LIMIT - room
    kept, pending, replaced, checked = [], [], set(), {}
    # Filter notes and move their citations together. Other stores retain their original keys.
    bases = [citations.pop(f'rule_notes.{i}', []) for i in range(len(notes))]
    for item, refs in zip(notes, bases):
        if (not isinstance(item, dict) or set(item) - {'comparison'} != {'rule', 'replaces'}
                or type(item['replaces']) is not int or not 0 <= item['replaces'] <= existing
                or not isinstance(item['rule'], str) or not item['rule'].strip()
                or len(item['rule']) > 300):
            raise ValueError('Use rule text up to 300 characters and an existing rule number or 0')
        number = item['replaces']
        if number and number in replaced:
            raise ValueError(f'Two edits replace rule {number}')
        replaced.add(number)
        old = record.notes.get(f'rule:{number}')
        failure = None
        if number == 0:
            if 'comparison' in item:
                raise ValueError('Use comparison only when replacing an existing rule')
            if not room:
                failure = dict(reason='All rule slots are in use.')
            else:
                room -= 1
        elif old and wording(item['rule']) == wording(old.claim):
            # Cosmetic edits cannot erase citations or turn a challenge into support.
            if old.reviews or set(refs).issubset(old.basis):
                continue
            refs = list(dict.fromkeys([*old.basis, *refs]))[-4:]
            item.pop('comparison', None)
        elif 'comparison' in item or (old and len(old.basis) >= 2):
            check = item.pop('comparison', None)
            failure = compare(record.history, old.basis if old else (), refs, check)
            if not failure:
                checked[str(number)] = check
        if failure:
            pending.append(dict(**item, basis=refs, **failure))
            continue
        if refs:
            citations[f'rule_notes.{len(kept)}'] = refs
        kept.append(item)
    notes[:] = kept
    return pending, checked


def prompt(body, room, pending, history):
    slot = body['output_contract']['rule_notes'][0]
    slot['replaces'] = (f'Existing rule number or 0 to add. Available slots {room}.'
                        if room else f'Full. Replace an existing rule (1–{LIMIT}) or submit [].')
    rules = body['evidence']['rules']
    protected = [r['number'] for r in rules if len(r.get('basis', ())) >= 2]
    if protected:
        slot['comparison'] = ('Required to revise a protected rule. Cite earlier and later in basis. '
                              'Give {earlier: original tN, later: new tN, at: [x,y], prior: [before,after], '
                              'current: [before,after]} with colors 0-15 at that same cell in each transition.')
        body['evidence']['protected_rules'] = protected
        body['procedure'].append(
            'Check the distinguishing cell against both observations. Keep the established result intact '
            'when only its proposed cause or a particular setup failed. If uncertain, use challenge or '
            'a tentative hypothesis. A matching cell alone does not prove the explanation.')
    if pending:
        body['evidence']['unsaved_rule_proposals'] = pending
        # Surface the older evidence too. The normal recently_cited window
        # contains only the two newest accepted citations.
        for p in reversed(pending):
            if p['proposed_at'] != len(history) or not p['replaces']:
                continue
            old = rules[p['replaces']-1].get('basis', ())
            if old:
                shared = next((ref for ref in old if ref in p['basis']), old[-1])
                refs = dict.fromkeys([shared, *p['basis']])
                body['evidence']['revision_evidence'] = dict(
                    rule_number=p['replaces'], observations=[recall(history, t) for t in refs])
                break
        body['procedure'].append(
            'These proposals were not saved. Treat them as unverified. Consolidate related findings '
            'when supported, keeping unrelated rules. Omit an edit if you lack a reliable comparison.')
