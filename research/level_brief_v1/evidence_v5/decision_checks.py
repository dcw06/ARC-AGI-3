"""Retrieve relevant exceptions and compare earlier choices before a decision.

Only observe mutates memory. A visual match, a shared input prefix and a
citation link each warrant comparison, never an automatic action or veto.
"""
from collections import defaultdict, deque
from dataclasses import dataclass

import numpy as np

from research.claude_arc_v1.planner import Bars
from .alternatives import bounds


@dataclass
class Visit:
    n: int
    attempt: int
    before: np.ndarray
    key: object
    after: np.ndarray
    state: str
    previous: tuple


class Visits:
    """One level's observed transitions. A learned bar can be invalidated later."""

    def __init__(self, window):
        self.window = window
        self.bars = Bars()
        self.strips = set()
        self.mask = None
        self.steps = []
        self.index = defaultdict(list)
        self.attempt = 0
        self.last = None

    def view(self, board):
        return board[~self.mask].tobytes() if self.mask is not None else board.tobytes()

    def outcome(self, step):
        return step.state, self.view(step.after)

    def update_mask(self, a, b):
        self.bars.update(a, b)
        # A bar can start filling in a different colour after saturation.
        # Keep an observed strip only while its two regions share one frontier.
        # Restrict candidates to long perimeter lines, away from board interiors.
        old = self.strips
        self.strips = set()
        mask = np.zeros(a.shape, bool)
        h, w = a.shape
        for x,y,u,v in old.union(map(tuple, self.bars.boxes())):
            if y == v:
                length, dim, edge = u-x+1, w, min(y,h-1-y)/h
            else:
                length, dim, edge = v-y+1, h, min(x,w-1-x)/w
            if length*2 < dim or edge >= 1/16:
                continue
            region = np.s_[y:v+1,x:u+1]
            before, after = a[region].ravel(), b[region].ravel()
            if any(np.count_nonzero(row[1:] != row[:-1]) > 1 for row in (before,after)):
                continue
            if (before[0] != before[-1] and after[0] != after[-1]
                    and (before[0],before[-1]) != (after[0],after[-1])):
                continue
            self.strips.add((x,y,u,v))
            mask[region] = True
        if mask.sum() * 8 > mask.size:
            mask[:] = False
        if not np.array_equal(mask, self.mask):
            self.mask = mask
            self.index.clear()
            for item in self.steps:
                self.index[self.view(item.before)].append(item)

    def observe(self, n, key, a, b, state, previous):
        self.last = None
        if key == 0:
            self.bars.restart()
            self.attempt += 1
            return
        if a.ndim != 2 or a.shape != b.shape or not a.size:
            return
        if self.steps and self.steps[-1].before.shape != a.shape:
            self.__init__(self.window)
        if state == 'NOT_FINISHED':
            self.update_mask(a,b)
        item = Visit(n, self.attempt, a.copy(), key, b.copy(), state, previous)
        self.index[self.view(a)].append(item)
        self.steps.append(item)
        self.last = item

    def matching(self, board):
        if not self.steps or board.shape != self.steps[-1].before.shape:
            return ()
        return self.index.get(self.view(board), ())

    def describe(self, board, matches, previous):
        """Report outcomes and context rather than labelling a repeat as wasted."""
        result = {}
        if self.last:
            last = self.last
            earlier = self.matching(last.before)
            old = next((v for v in reversed(earlier) if v.n < last.n and v.key == last.key), None)
            if old:
                same = self.outcome(old) == self.outcome(last)
                result['last_input_again'] = dict(
                    prior=f't{old.n}', latest=f't{last.n}', same_visible_end=same,
                    identical_start=bool(np.array_equal(old.before, last.before)),
                    across_reset=old.attempt != last.attempt, prior_context=old.previous,
                    latest_context=last.previous)
        choices = {}
        for item in reversed(matches):
            group = choices.setdefault(item.key, {})
            group.setdefault(self.outcome(item), item)
        # One ordinary return is weak evidence. Show a previous loss, reset,
        # multiple visits or a repeated transition, including a different outcome.
        if not result and len(matches) < 2 and all(
                v.attempt == self.attempt and v.state == 'NOT_FINISHED'
                and self.steps[-1].n - v.n < self.window for v in matches):
            return None
        if matches:
            result.update(visits=len(matches), recent_inputs=previous)
            groups = sorted(choices.values(), key=lambda g: len(g)>1, reverse=True)
            examples = []
            for group in groups[:2]:
                for v in list(group.values())[:2]:
                    diff = v.before != v.after
                    if self.mask is not None:
                        diff &= ~self.mask
                    examples.append(dict(at=f't{v.n}', input=v.key, prior_inputs=v.previous,
                                         identical_start=bool(np.array_equal(v.before, board)),
                                         across_reset=v.attempt != self.attempt, end=v.state,
                                         changed_cells=int(diff.sum()), changed_box=bounds(diff)))
            result['earlier_choices'] = examples
            if any(len(g)>1 for g in groups):
                result['same_input_different_ends'] = True
        if self.mask is not None and self.mask.any():
            result['possible_meter_cells_ignored'] = int(self.mask.sum())
        return result


def reference(n):
    return f't{n}'


def citations(hypotheses):
    return {(h['id'], 't'+ref[1:]) for h in hypotheses if h['status']=='tentative'
            for ref in h['evidence_ids'] if ref != 'o0'}


class Checks:
    """Small in-game report and draft queues, separate from accepted rules."""

    def __init__(self, window):
        self.reports = deque(maxlen=window)
        self.drafts = deque(maxlen=window)
        self.visits = Visits(window)
        self.previous = ()
        self.prefixes = {}
        self.durations = {}
        self.boundary = None
        self.level = 1

    def observe(self, n, key, before, after, advanced, edits, original, withheld, rules, hypotheses=()):
        self.level = after.levels_completed + 1
        prior_level = before.levels_completed + 1
        ref = reference(n)
        c = edits.get('challenge')
        # Direct rule challenges and verified experiment exceptions already
        # travel with the rule version in Record. Preserve indirect reports too.
        if (c and original and not withheld and not c['target'].startswith('rule:')
                and c['after'] not in original.basis + original.nearby):
            self.reports.append(dict(reported_at=ref, level=prior_level, target=c['target'],
                                     earlier_claim=original.claim, basis=original.basis,
                                     after=c['after'], difference=c['difference']))
        saved = {r['rule'] for r in rules}
        for p in edits.get('deferred_rules', ()):
            # A new cited observation blocked by capacity is a draft. A
            # replacement that failed evidence checks never enters this queue.
            if not p['replaces'] and p.get('basis') and p['rule'] not in saved:
                fields = {k:p[k] for k in ('rule','basis','conditions','explanation') if k in p}
                self.drafts.append(dict(proposed_at=ref, level=prior_level, **fields))
        accepted = [set(refs) for name,refs in edits.get('basis',{}).items()
                    if name.startswith('rule_notes.')]
        self.drafts = deque((p for p in self.drafts if p['rule'] not in saved
                             and not any(set(p['basis']) <= refs for refs in accepted)),
                            maxlen=self.drafts.maxlen)

        self.boundary = 'level change' if advanced else 'reset' if key == 0 else None
        # An unchanged citation alone warrants one reminder per history window.
        # An independent return to the view or a repeated input can trigger sooner.
        if self.boundary:
            self.durations.clear()
        self.durations = {pair:self.durations.get(pair,0)+1 for pair in citations(hypotheses)}
        if advanced:
            self.visits = Visits(self.visits.window)
        else:
            self.visits.observe(n, key, before.latest_frame, after.latest_frame,
                                after.state.name, self.previous)
        if self.boundary or after.state.name != 'NOT_FINISHED':
            self.previous = ()
            return
        # Two distinct, ordered location-specific inputs can identify a
        # repeated gesture. Never infer this from a pair of ordinary steps.
        if isinstance(key, tuple) and self.gesture():
            self.prefixes[ref] = self.previous
        self.previous = (*self.previous, key)[-2:]

    def gesture(self):
        return (len(self.previous)==2 and self.previous[0]!=self.previous[1]
                and all(isinstance(x, tuple) for x in self.previous))

    def prompt(self, body, board):
        ev = body['evidence']
        rules = ev.get('rules', [])
        contract = body['output_contract']
        if rules and 'thing_check' in contract:
            contract['thing_check'] += (
                ' If using a rule, name it, check its required starting condition here and predict the '
                'effect. If unsure, say what this action tests.')
        active = {pair[1] for pair in citations(ev.get('hypotheses', ()))
                  if (self.durations.get(pair,1)-1) % self.visits.window == 0}
        if event := ev.get('interaction', {}).get('observed'):
            active.add(event)
        matches = self.visits.matching(board)
        earlier = {reference(v.n) for v in matches}
        repeated = self.gesture()

        def triggers(refs):
            cues = []
            if earlier.intersection(refs):
                cues.append('similar start')
            if repeated and any(self.prefixes.get(t)==self.previous for t in refs):
                cues.append('same preceding clicks')
            if active.intersection(refs):
                cues.append('shared citation')
            return cues

        def rank(cues):
            return ('similar start' in cues, 'same preceding clicks' in cues, 'shared citation' in cues)

        check = {}
        if visits := self.visits.describe(board, matches, self.previous):
            check['visits'] = visits
        linked = []
        for r in rules:
            refs = r.get('basis', ())
            if cues := triggers(refs):
                matched = [t for t in refs if triggers([t])]
                latest = max(int(t[1:]) for t in matched)
                linked.append((rank(cues), latest, dict(rule=r['number'], reason=cues, observed=matched)))
        if linked:
            check['compare_rules'] = [row[2] for row in sorted(linked, key=lambda row: row[:2], reverse=True)[:3]]

        # Recompute links by explicit citations, never by a reused slot or ID.
        # A dispute of one claim does not refute other claims citing that event.
        available = []
        for p in reversed(self.reports):
            if any(x['reason']==p['difference'] for x in ev.get('review', ())):
                continue
            related = [r for r in rules if set(p['basis']).intersection(r.get('basis', ()))]
            # A recurring result is more relevant than an event cited only
            # by the old hypothesis. Dormant rules alone cannot trigger recall.
            direct = triggers([p['after']])
            cues = direct or triggers(p['basis'])
            if not cues:
                continue
            available.append(((rank(direct),rank(cues)),p,related,cues))
        if available:
            _, report, related, cues = max(available, key=lambda row: row[0])
            check['reported_difference'] = dict(report, reason=cues)
            for r in related:
                r['related_report'] = report['reported_at']

        pending = {p['rule'] for p in ev.get('unsaved_rule_proposals', ())}
        candidates = []
        for p in reversed(self.drafts):
            if p['rule'] in pending:
                continue
            cues = triggers(p['basis'])
            if not cues and self.boundary and p['level'] in (self.level, self.level-1):
                cues = [self.boundary]
            if cues:
                candidates.append((rank(cues),dict(p, reason=cues)))
        if candidates:
            check['unsaved_observation'] = max(candidates, key=lambda row: row[0])[1]
        if not check:
            return
        ev['decision_check'] = check
        instructions = []
        if linked or 'reported_difference' in check or 'unsaved_observation' in check:
            instructions.append(
                'Compare relevant prior setups with the current one. A shared citation or input is only '
                'a lead. Reports concern the quoted claim, not every linked rule. Unsaved drafts are '
                'unverified. Recheck locations on a new level.')
        if 'visits' in check:
            instructions.append(
                'A similar view can hide different timing, recording or undo history. A suspected meter '
                'may matter. For a repeat, identify changed context, deliberate retracing or the uncertainty '
                'being tested. If none applies, consider a different test.')
        body['procedure'].append('Use evidence.decision_check when relevant. '+' '.join(instructions))
