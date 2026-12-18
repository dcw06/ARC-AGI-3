"""Level-local tests. Only acknowledged actions can change the record."""
from collections import deque
import re
import unicodedata

import numpy as np

from .alternatives import bounds, crop, move, pixels, view


def plan_schema():
    coord = dict(type='integer', minimum=0, maximum=63)
    key = dict(anyOf=[dict(type='integer', enum=[1, 2, 3, 4, 5, 7]),
                      dict(type='array', minItems=2, maxItems=2, items=coord)])
    cell = dict(type='array', minItems=3, maxItems=3, items=coord)
    return dict(type='array', minItems=2, maxItems=8, items=dict(
        type='object', additionalProperties=False, required=['start', 'inputs'], properties=dict(
            start=dict(type='array', minItems=1, maxItems=8, items=cell),
            inputs=dict(type='array', minItems=1, maxItems=32, items=key))))


def valid_point(value, length):
    return (isinstance(value, list) and len(value) == length
            and all(type(v) is int and 0 <= v < 64 for v in value))


def validate_plans(plans, count):
    if not isinstance(plans, list) or len(plans) != count:
        raise ValueError('Give one plan for each case')
    previous = []
    for plan in plans:
        if not isinstance(plan, dict) or set(plan) != {'start', 'inputs'}:
            raise ValueError('Each plan needs start and inputs')
        cells, keys = plan['start'], plan['inputs']
        if (not isinstance(cells, list) or not 1 <= len(cells) <= 8
                or not all(valid_point(c, 3) and c[2] < 16 for c in cells)):
            raise ValueError('Use 1-8 starting cells [x, y, color] with colors 0-15')
        setup = {(x, y): color for x, y, color in cells}
        if len(setup) != len(cells):
            raise ValueError('A starting cell can appear only once per plan')
        if (not isinstance(keys, list) or not 1 <= len(keys) <= 32
                or not all((type(k) is int and k in (1, 2, 3, 4, 5, 7)) or valid_point(k, 2)
                           for k in keys)):
            raise ValueError('Use 1-32 ordered action numbers or [x, y] clicks')
        for old_keys, old_setup in previous:
            if old_keys == keys and not any(setup[p] != old_setup[p] for p in setup.keys() & old_setup.keys()):
                raise ValueError('Identical inputs require a different value at a shared starting cell')
        previous.append((keys, setup))


def check_plan(plan, history, floor, end):
    """Match a contiguous trial ending at the citation, never the proposed next move."""
    if history is None or len(history) < end:
        return dict(reason='missing action history')
    keys = plan['inputs']
    start = end - len(keys)
    actual = [move(row['action']) for row in history[max(floor, start):end]]
    actual = [list(key) if isinstance(key, tuple) else key for key in actual]
    if start < floor or actual != keys:
        return dict(reason='input sequence mismatch', observed_inputs=actual)
    frame = np.asarray(history[start]['before']['frames'][-1])
    for x, y, color in plan['start']:
        seen = int(frame[y, x]) if frame.ndim == 2 and y < frame.shape[0] and x < frame.shape[1] else None
        if seen != color:
            return dict(reason='starting cell mismatch', at=[x, y], observed=seen, expected=color)
    return None


def text(value, limit=160):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def wording(statement):
    """Ignore cosmetic edits without losing signs, operators or word boundaries."""
    normalized = unicodedata.normalize('NFKC', statement).casefold()
    return tuple(re.findall(r'\w+|!=|[+*/=<>%≠≤≥^-]', normalized)) or (normalized.strip(),)


def still_in_progress(report):
    """An outcome referring to a transition after its evidence is still pending."""
    if report.get('status') == 'in_progress':
        return True
    result = report['result'].strip()
    if re.match(r'(?i)^in[ _-]progress\b', result):
        return True
    end = int(report['after'][1:])
    return any(int(ref) > end for ref in re.findall(r'(?i)\bt([0-9]+)\b', result))


class Experiment:
    """One explicit comparison at a time, independent of the rolling hypothesis list."""

    def __init__(self, history=None):
        self.history = history
        self.open = self.closed = None
        self.since = 0
        self.trial_floor = self.loss_floor = 0
        self.tentative = {}
        self.retired = deque(maxlen=8)
        self.refuted = deque(maxlen=16)

    def track(self, hypotheses, n):
        """Keep the first wording while an ID is tentative, even through rewrites.

        Retiring the ID cannot tell us whether its original test was performed.
        These are candidates for review only, never automatically opened tests.
        """
        current = {h['id']: h['statement'] for h in hypotheses if h['status'] == 'tentative'}
        verdicts = {h['id']: h for h in hypotheses if h['status'] != 'tentative'}
        settled = set(self.refuted) | {wording(h['statement']) for h in verdicts.values()}
        # A later decision can settle a claim after its ID has already disappeared.
        if settled:
            self.retired = deque((entry for entry in self.retired
                                  if wording(entry[2]['statement']) not in settled), maxlen=self.retired.maxlen)
        for key in list(self.tentative):
            if key not in current or wording(self.tentative[key][1]) in settled:
                start, statement = self.tentative.pop(key)
                if n-start >= 2 and wording(statement) not in settled:
                    earlier = dict(written_at=f'o{start-1}', statement=statement)
                    if key in verdicts:
                        # An ID can have been narrowed to just one subtest.
                        h = verdicts[key]
                        earlier['later_version'] = dict(status=h['status'], statement=h['statement'],
                                                        evidence_ids=h['evidence_ids'][-4:])
                    self.retired.append((n-start, n, earlier))
        for key, statement in current.items():
            if wording(statement) not in settled:
                self.tentative.setdefault(key, (n, statement))

    def validate(self, edit, n):
        if not isinstance(edit, dict):
            raise ValueError('test must be an object')
        if self.open is None:
            if (set(edit) - {'plans'} != {'fixed', 'cases', 'expect'} or not text(edit['fixed']) or not text(edit['expect'])
                    or not isinstance(edit['cases'], list) or not 2 <= len(edit['cases']) <= 8
                    or not all(text(c, 80) for c in edit['cases'])
                    or len({c.strip() for c in edit['cases']}) != len(edit['cases'])):
                raise ValueError('Open a test with fixed, expect and 2-8 distinct cases, or omit test')
            if 'plans' in edit:
                validate_plans(edit['plans'], len(edit['cases']))
            return
        if set(edit) == {'stop'} and text(edit['stop']):
            return
        if (set(edit) - {'status'} != {'case', 'after', 'result'}
                or edit.get('status', 'completed') not in ('in_progress', 'completed')
                or not text(edit['result']) or not text(edit['after'])
                or type(edit['case']) is not int or edit['case'] not in self.open['remaining']):
            raise ValueError('Report one remaining case with after and result, give a stop reason, or omit test')
        if edit['after'] == self.open.get('pending_loss'):
            return
        if edit['after'] not in {f't{i}' for i in range(self.since + 1, n + 1)}:
            raise ValueError(f'Use an observed transition after t{self.since} for this test')

    def observe(self, edit, n, reset, advanced, hypotheses, *, lost=False):
        if advanced:
            self.refuted.clear()
        elif not reset:
            # A controller reset does not invalidate negative evidence.
            for h in hypotheses:
                if h['status'] == 'contradicted':
                    claim = wording(h['statement'])
                    if claim not in self.refuted:
                        self.refuted.append(claim)
        if advanced or reset or edit or self.open:
            self.tentative.clear()
            self.retired.clear()
        else:
            self.track(hypotheses, n)
        # The controller resets without a decision. Carry a closure over that
        # transition so the next playable prompt can show the report.
        if not reset:
            self.closed = None
        if edit:
            if self.open is None:
                self.since = self.trial_floor = n - 1
                self.open = dict(edit, opened=f'o{n-1}', results=[], completed=False,
                                 remaining=list(range(1, len(edit['cases'])+1)))
            elif 'stop' in edit:
                self.closed, self.open = dict(self.open, **edit), None
            else:
                end = int(edit['after'][1:])
                loss = edit['after'] == self.open.get('pending_loss')
                plans = self.open.get('plans')
                mismatch = None
                pending = still_in_progress(edit)
                if plans and not pending:
                    mismatch = check_plan(plans[edit['case']-1], self.history,
                                          self.loss_floor if loss else self.trial_floor, end)
                if mismatch:
                    self.open['progress'] = dict(edit, status='unverified', mismatch=mismatch)
                elif pending:
                    self.open['progress'] = dict(edit, status='in_progress')
                else:
                    self.open.pop('progress', None)
                    self.open['remaining'].remove(edit['case'])
                    self.trial_floor = max(self.trial_floor, end)
                    # Preserve older free-text reports for review without certifying coverage.
                    if plans:
                        evidence = dict(edit, setup_and_inputs_matched=True,
                                        started=f"o{end-len(plans[edit['case']-1]['inputs'])}")
                    else:
                        evidence = dict(edit, status='unverified', setup_and_inputs_matched=False)
                    self.open['results'].append(evidence)
                self.open.pop('pending_loss', None)
                self.since = max(self.since, end)
                if not self.open['remaining']:
                    if plans:
                        self.open['completed'] = True
                    else:
                        self.open['stop'] = 'No declared plans. These reports do not establish experimental coverage.'
                    self.closed, self.open = self.open, None
        if advanced:
            self.open = self.closed = None
        elif lost and self.open:
            self.loss_floor = self.trial_floor
            self.open['pending_loss'] = f't{n}'
        elif reset and self.open:
            self.open.pop('progress', None)
            self.open['reset_at'] = f't{n}'
            self.since = self.trial_floor = n

    def prompt(self, body, n):
        evidence, contract = body['evidence'], body['output_contract']
        if self.closed:
            evidence['last_test'] = self.closed
            body['procedure'].append(
                'completed means the declared starting cells and inputs were observed for every case. '
                'Conclusions are interpretations. Unverified reports do not establish coverage.')
        if self.open:
            evidence['open_test'] = dict(self.open, actions_since_report=n-self.since,
                                         actions_since_open=n-int(self.open['opened'][1:]))
            contract['test'] = ('Optional. Report one remaining case with {case: 1-based number, after: tN, '
                                'status: in_progress or completed, result: text}, '
                                'or {stop: specific reason to abandon}. Text <=160 chars.')
            body['procedure'].append(
                'Use in_progress or omit test until the outcome is visible. A proposed move has no result yet. '
                'Complete the case using a later observation than any progress report. '
                'A mismatch leaves the case open. Re-establish the declared setup or stop the test. '
                'Keep the fixed conditions while varying one case. Report only observed results since opening, '
                'last report or reset. Re-establish the setup after a reset. Finish remaining cases when useful '
                'or stop early for evidence, cost, risk or infeasibility. Distinguish unavailable cases from '
                'tested failures. A failed case need not refute the whole idea.')
            if 'pending_loss' in self.open:
                body['procedure'].append(
                    'The pending_loss ended the previous attempt. If it tested a case, report that one '
                    'transition once before reporting a new case. A reset itself is never a test result.')
        else:
            if self.retired and 'variations' in evidence and not self.closed:
                _, _, earlier = max(self.retired, key=lambda entry: entry[:2])
                evidence['earlier_tentative'] = earlier
                body['procedure'].append(
                    'A previously tentative claim was dropped or reclassified. Check which parts, if any, '
                    'still need testing. Respect any later_version and its evidence. Do not retry a '
                    'refuted case just because another part of the original comparison remains open.')
            contract['test'] = ('Optional. Give {fixed, cases, expect, plans}. fixed and expect <=160 chars. '
                                'cases are 2-8 distinct strings <=80 each. One plan per case in order. '
                                'Each plan has start (1-8 [x,y,color] cells, colors 0-15) and inputs '
                                '(1-32 consecutive action numbers or [x,y] clicks ending at the outcome).')
            body['procedure'].append(
                'Declare observable starting conditions before each sequence. With identical inputs, vary '
                'a shared starting cell. Tests without plans are unverified notes only. '
                'When a hypothesis needs several trials, open a test. State what to hold fixed, what to vary and '
                'what result would distinguish the explanations. The test survives changes to hypotheses.')


class Variations:
    """Discover repeatedly edited small regions, even without a model-written test.

    Count seen combinations of just those regions. A cursor, a counter or a
    change elsewhere need not imply another option has actually been tried.
    """
    def __init__(self):
        self.boards = deque(maxlen=128)
        self.regions = {}
        self.streak = None
        self.cue = None

    def observe(self, n, before, key, after):
        self.cue = None
        if before.ndim != 2 or before.shape != after.shape or not before.size:
            self.__init__()
            return
        a, b = view(before), view(after)
        box = bounds(a != b)
        if not self.boards:
            self.boards.append((n-1, a))
        self.boards.append((n, b))
        if np.count_nonzero(a != b) > a.size // 2:
            self.__init__()
            return
        if not box or crop(a, box).size > min(100, a.size // 8):
            self.streak = None
            return
        # A repeated local edit at a fixed site, with three distinct values.
        # Exclude ordinary translations that change a different box each time.
        patch = tuple(pixels(crop(b, box)))
        old = tuple(pixels(crop(a, box)))
        if not self.streak or self.streak[:2] != (box, key):
            self.streak = (box, key, {old: n-1})
        seen = self.streak[2]
        if len(seen) < 12:
            seen.setdefault(patch, n)
        if len(seen) >= 3 and box not in self.regions and len(self.regions) < 12:
            x, y, u, v = box
            if not any(i <= u and x <= p and j <= v and y <= q for i, j, p, q in self.regions):
                self.regions[box] = {}
        if box in self.regions:
            options = self.regions[box]
            for value, first in seen.items():
                if len(options) < 12:
                    options.setdefault(value, first)
        if not self.regions:
            return

        def values(board):
            return tuple(tuple(pixels(crop(board, area))) for area in self.regions)

        now = values(b)
        prior = [values(board) for _, board in list(self.boards)[:-1]]
        if now not in prior or any(value not in choices for value, choices in zip(now, self.regions.values())):
            return
        # Only prompt on returning to a combination after an actual edit.
        if values(a) == now:
            return
        counts = []
        room = 2100 // len(self.regions)
        for i, (area, options) in enumerate(self.regions.items()):
            tried = {row[i] for row in prior if row[:i] == now[:i] and row[i+1:] == now[i+1:]}
            tried.add(now[i])
            untested = [(v, first) for v, first in options.items() if v not in tried]
            item = dict(box=area, seen=len(options), unseen_in_combination=len(untested))
            if untested:
                limit = max(1, room // (len(untested[0][0]) * (len(untested[0][0][0])+1) + 10))
                item['examples'] = {f'o{first}': '/'.join(v) for v, first in untested[:limit]}
            counts.append(item)
        self.cue = dict(repeated_combination=counts, since=f'o{self.boards[0][0]}')

    def prompt(self, body):
        if self.cue:
            body['evidence']['variations'] = self.cue
            body['procedure'].append(
                'These small regions have shown this combination before, ignoring simple edge bars. Counts '
                'compare only the listed boxes since the stated board. Other conditions may differ. Check the '
                'examples (pixel rows separated by /), including orientation. Consider holding the others fixed and varying a neglected '
                'region before discarding the broader hypothesis. Observed options need not be exhaustive.')
