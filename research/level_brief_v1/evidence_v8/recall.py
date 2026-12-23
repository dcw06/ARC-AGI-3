"""Decision evidence from confirmed moves only. No game or score lookup."""
from collections import defaultdict, deque
from dataclasses import dataclass

import numpy as np

from research.claude_arc_v1.things import regions


def board_key(board):
    # Shape matters even when two boards have the same bytes. Never mask cells.
    return board.shape, board.dtype.str, board.tobytes()


def delta(before, after):
    if before.shape != after.shape or before.ndim != 2:
        return dict(shape_changed=True)
    y, x = np.nonzero(before != after)
    result = dict(cells=len(x))
    if len(x):
        result['box'] = [int(x.min()), int(y.min()), int(x.max()), int(y.max())]
    return result


@dataclass
class Move:
    n: int
    attempt: int
    key: object
    previous: object
    state: str
    end: tuple
    facts: dict

    def show(self):
        return dict(at=f't{self.n}', attempt=self.attempt, input=self.key, preceded_by=self.previous,
                    state=self.state, **self.facts)


class Recall:
    """One level of raw visits. The only cross-level handoff is a short summary."""
    def __init__(self, window):
        self.window = window
        self._level()

    def _level(self):
        self.index = defaultdict(list)
        self.moves = {}
        self.attempt = 1
        self.clicked = set()
        self.boundary = None
        self._start()

    def _start(self):
        self.recent = deque(maxlen=self.window)
        self.cited = None
        self.conflict = None
        self.unresolved = {}
        self.last_update = 0
        self.count = 0
        self.last_review = -self.window

    def _claims(self, answer):
        # An accepted reply predates its input. Only earlier observations from
        # this attempt can nominate an example. A citation never proves cause.
        waiting = {}
        if answer.get('rule_notes') or answer.get('thing_note') or answer.get('level_brief'):
            self.last_update = self.count
        for h in answer.get('hypotheses', ()):
            if h['status'] == 'tentative':
                claim = (h['id'], h['statement'], frozenset(h['evidence_ids']))
                waiting[claim] = self.unresolved.get(claim, self.count)
            if h['status'] != 'supported_locally':
                continue
            for ref in h['evidence_ids']:
                m = self.moves.get(int(ref[1:]))
                if (m and m.attempt == self.attempt and m.state == 'NOT_FINISHED'
                        and (self.cited is None or m.n > self.cited.n)):
                    self.cited = m
                    self.last_update = self.count
        self.unresolved = waiting

    def _summary(self, kind):
        row = dict(kind=kind, actions=self.count)
        if self.recent:
            row['last'] = self.recent[-1].show()
        if self.cited:
            row['previously_cited_example'] = self.cited.show()
        return row

    def observe(self, n, before, decision, after, answer):
        if decision.action_id == 0:
            self.boundary = self._summary('reset')
            self.attempt += 1
            self._start()
            return
        self.boundary = None
        self.conflict = None
        self._claims(answer)
        a, b = before.latest_frame, after.latest_frame
        key = decision.action_id
        if key == 6:
            key = (decision.action_data['x'], decision.action_data['y'])
            self.clicked.add(key)
        facts = dict(raw_change=delta(a, b))
        if len(after.frames) > 1:
            # Report the first actual departure even if the animation reverts.
            first = next((f for f in after.frames[:-1] if not np.array_equal(f, a)), None)
            if first is not None:
                facts['first_intermediate_change'] = delta(a, first)
        if answer.get('thing_check'):
            facts['reported_aim'] = answer['thing_check']
        previous = self.recent[-1].key if self.recent else None
        advanced = after.levels_completed > before.levels_completed
        m = Move(n, self.attempt, key, previous, 'level completed' if advanced else after.state.name,
                 board_key(b), facts)
        self.count += 1
        self.recent.append(m)
        if advanced:
            summary = self._summary('level completed')
            # The last frame can belong to the next level.
            summary['last'].pop('raw_change')
            self._level()
            self.boundary = summary
            return
        # Different endings from identical visible starts are evidence of
        # ambiguity, even if the agent has just spent a turn retracing a route.
        visits = self.index[board_key(a)]
        prior = next((v for v in reversed(visits) if v.key == key), None)
        if prior and (prior.end != m.end or prior.state != m.state):
            self.conflict = dict(kind='different outcomes', earlier=prior.show(), latest=m.show())
        visits.append(m)
        self.moves[n] = m

    def review(self, board):
        if self.boundary:
            return self.boundary
        if self.conflict:
            return self.conflict
        visits = self.index.get(board_key(board), ())
        # Do not declare a fatal action impossible. Include a surviving
        # counterexample whenever one exists for the same board and input.
        loss = next((m for m in reversed(visits) if m.state == 'GAME_OVER'), None)
        if loss:
            other = next((m for m in reversed(visits) if m.key == loss.key
                          and m.state == 'NOT_FINISHED'), None)
            return dict(kind='previous loss', loss=loss.show(), survived=other.show() if other else None)
        if self.count - self.last_review < self.window:
            return None
        if visits and (len(visits) > 1 or visits[-1].attempt != self.attempt
                       or visits[-1].n < self.recent[0].n):
            latest = visits[-1]
            choices = [latest.show()]
            different = next((v for v in reversed(visits) if v.key != latest.key or v.end != latest.end), None)
            if different:
                choices.append(different.show())
            return dict(kind='return', visits=len(visits), earlier_choices=choices)
        # An old tentative claim can outlive the observations that prompted it.
        # Ask once as it leaves history, only if no fresh support or new note
        # arrived in the meantime. Duration alone says nothing about progress.
        if self.count - self.last_update > self.window:
            for (name, _, _), first in self.unresolved.items():
                if self.count - first == self.window + 1:
                    return dict(kind='reconsider', unchanged_hypothesis=name,
                                window_start=self.recent[0].show())
        return None

    def coverage(self, things, board):
        """Clicks are facts about locations, not about object identity or effects."""
        boxes = [item['at'] for look in things.get('looks', ()) for item in look['instances']]
        unseen = []
        for box in boxes:
            x, y, u, v = box
            if not any(x <= i <= u and y <= j <= v for i, j in self.clicked):
                unseen.append(box)
        # Give omitted regions a second representation without assuming an
        # object size, a background colour or that a region is interactive.
        free = np.ones(board.shape, bool)
        for x, y, u, v in boxes:
            free[y:v+1, x:u+1] = False
        outside = []
        for cells in sorted(regions(board, mask=free), key=len, reverse=True):
            ys, xs = zip(*cells)
            outside.append(dict(box=[min(xs), min(ys), max(xs), max(ys)], cells=len(cells)))
            if len(outside) == self.window:
                break
        return dict(distinct_click_locations=len(self.clicked), listed_boxes=len(boxes),
                    never_clicked_in_box=len(unseen), examples=unseen[:self.window],
                    unlisted_regions_may_be_background=outside)
