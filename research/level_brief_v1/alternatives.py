"""Recall neglected alternatives from this game's observations, without consulting a solver.

The memory consumes acknowledged transitions only. It cannot see a game ID, a
budget, unplayed moves, other runs or even the model's claims about progress.
The policy attaches a short-lived cue to an otherwise ordinary layered turn.
"""
from collections import defaultdict, deque
from dataclasses import dataclass, field
import json
from math import gcd

import numpy as np

from research.claude_arc_v1.policy import Policy
from research.claude_arc_v1.things import regions


def bounds(mask):
    y, x = np.nonzero(mask)
    if len(y):
        return (int(x.min()), int(y.min()), int(x.max()), int(y.max()))


def crop(a, box):
    x, y, u, v = box
    return a[y:v+1, x:u+1]


def center(box):
    x, y, u, v = box
    return ((x + u) // 2, (y + v) // 2)


def inside(point, box):
    x, y, u, v = box
    return x <= point[0] <= u and y <= point[1] <= v


def pixels(a):
    return [''.join(format(int(c), 'x') for c in row) for row in a]


def move(action):
    if action['action_id'] == 6:
        d = action['action_data']
        return (d['x'], d['y'])
    return action['action_id']


def inner(a, box):
    x, y, u, v = box
    return x > 0 and y > 0 and u < a.shape[1]-1 and v < a.shape[0]-1


def around(box):
    x, y, u, v = box
    return x-1, y-1, u+1, v+1


def view(a):
    """Ignore only simple edge bars in view comparisons, never the board sent to the model."""
    result = a.copy()
    for oriented, out in ((a, result), (a[::-1], result[::-1]), (a.T, result.T), (a.T[::-1], result.T[::-1])):
        strip = oriented[0]
        if np.count_nonzero(strip[1:] != strip[:-1]) <= 1:
            width = 1
            while width < len(oriented) // 16 and np.array_equal(strip, oriented[width]):
                width += 1
            out[:width] = 0
    return result


def layout(boxes):
    """Relative locations of equal-size components, invariant to translation and uniform scale."""
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    points = [(x-x0, y-y0) for x, y, _, _ in boxes]
    unit = gcd(*(v for p in points for v in p))
    return tuple(sorted((x // unit, y // unit) for x, y in points))


def untested_layout(a, clicks, edits):
    """Seek an unclicked set within an edited field matching a separate visible reference.

    Require two distinct edited positions, a reversal and a geometric match.
    Animation alone never counts as a direct test. A filled cell may be as
    interactive as an empty one.
    """
    shapes = defaultdict(list)
    for cells in regions(a):
        if len(cells) < 2 or len(cells) > a.size // 8:
            continue
        ys, xs = zip(*cells)
        box = min(xs), min(ys), max(xs), max(ys)
        block = crop(a, box)
        if inner(a, box) and block.size == len(cells):
            shapes[int(block[0, 0]), block.shape].append(box)
    matches = defaultdict(list)
    for (color, size), boxes in shapes.items():
        if 3 <= len(boxes) <= 16:
            matches[layout(boxes)].append((color, size, boxes))
    for paired in matches.values():
        for color, size, boxes in paired:
            if any(inside(p, b) for p in clicks for b in boxes):
                continue
            xs, ys = zip(*(center(b) for b in boxes))
            field = min(xs), min(ys), max(xs), max(ys)
            changed = [p for p, (box, _) in edits.items()
                       if inside(p, field) and crop(a, box).shape == size]
            if len(changed) < 2:
                continue
            for other, _, ref in paired:
                if other == color or any(inside(center(b), field) for b in ref):
                    continue
                return boxes, dict(example_color=format(other, 'x'), example=[center(b) for b in ref],
                                   unclicked_color=format(color, 'x'), corresponding=[center(b) for b in boxes],
                                   edited_elsewhere=changed)


def moving_effect(a, frames, clicks):
    """Bounding boxes of a travelling transient, excluding the input area and lasting edits."""
    if len(frames) < 3 or any(f.shape != a.shape for f in frames):
        return []
    xs, ys = zip(*clicks)
    stable = a == frames[-1]
    # Mask an animated control cluster. A path must move away from that cluster.
    pad = max(1, min(a.shape) // 16)
    stable[max(0, min(ys)-pad):max(ys)+pad+1, max(0, min(xs)-pad):max(xs)+pad+1] = False
    path = []
    for mid in frames[:-1]:
        box = bounds((a != mid) & stable)
        if box:
            if crop(a, box).size > a.size // 8:
                return []
            if not path or box != path[-1]:
                path.append(box)
    return path if len(path) >= 3 and center(path[0]) != center(path[-1]) else []


def near(first, second):
    x, y, u, v = first
    i, j, p, q = second
    return max(i-u, j-v, x-p, y-q) <= 1


def locate(a, patch):
    """Only retrieve a patch when its full appearance has one unambiguous match."""
    h, w = patch.shape
    if h > a.shape[0] or w > a.shape[1]:
        return None
    windows = np.lib.stride_tricks.sliding_window_view(a, patch.shape)
    y, x = np.nonzero(np.all(windows == patch, axis=(-2, -1)))
    if len(y) == 1:
        return (int(x[0]), int(y[0]), int(x[0])+w-1, int(y[0])+h-1)


def lost_patches(a, b, endpoint):
    """Distinctive regions changed next to the last transient when a color disappeared."""
    for cells in regions(a, same_colour=False, mask=a != b):
        ys, xs = zip(*cells)
        box = min(xs), min(ys), max(xs), max(ys)
        patch = crop(a, box)
        if (not inner(a, box) or patch.size > a.size // 16 or not near(endpoint, box)
                or len(np.unique(patch)) < 2):
            continue
        missing = np.setdiff1d(patch, b)
        if missing.size:
            # Other places that lost the same color need not be the place to aim.
            elsewhere = np.isin(a, missing)
            crop(elsewhere, box)[:] = False
            yield box, patch.copy(), bounds(elsewhere)


@dataclass
class Cue:
    kind: str
    facts: dict
    until: int
    boxes: list = field(default_factory=list)
    reconsidered: bool = False
    reminded: bool = False


GUIDANCE = {
    'layout': (
        'Two groups have the same relative positions. Changes in an animation do not count as clicks. '
        'Test the exact example on the corresponding cells, including ones already marked, without extras. '
        'Check the result after each click. Undo extraneous selections first if reversible.'),
    'effect': (
        'The same inputs had different effects. Trace the intermediate frames from start to end. '
        'The earlier effect ended next to a patch that changed. Its exact appearance is here again. '
        'Test aligning the source with that patch and facing it before using the controls again. '
        'Distinguish what triggered the change from what else changed at a distance.'),
    'return': (
        'The view at the return matched an earlier one ignoring possible edge counters. The recorded inputs took '
        'a distinct region out of sight. '
        'Visibility alone cannot show it was lost. Before leaving again, test interacting with it here. '
        'If a selection reveals a new destination, check that option before moving on.'),
    'reset': (
        'A moving color disappeared after this local interaction and stayed absent until the attempt ended. '
        'It is visible again. Was that useful? If it removed interference, reproduce the setup early, '
        'allowing for a different location. Infer the relative positions and what changed just before it.'),
}
COMMON = (' Treat this as a hypothesis. Keep the test in mind until you see a distinguishing outcome. '
          'In thing_check if present, explain the change you are testing, or give concrete evidence '
          'for keeping your plan. Coordinates are [x,y], boxes are inclusive [left,top,right,bottom]. '
          'Inputs are action numbers or click coordinates.')


class Alternatives:
    """One rolling window of recent evidence plus sparse memories of exceptional transitions."""

    def __init__(self, window):
        self.window = max(2, window)
        self.effects = deque(maxlen=self.window)  # the only cross-level store
        self.new_level()

    def new_level(self):
        self.used = set()
        self.visits = deque(maxlen=self.window * 2)
        self.reset_attempt()

    def reset_attempt(self):
        self.recent = deque(maxlen=self.window)
        self.clicks, self.edits, self.losses = set(), {}, {}
        self.cue = self.reminder = None

    def offer(self, kind, facts, n, duration=None, boxes=None):
        if kind not in self.used and not self.cue:
            self.used.add(kind)
            self.cue = Cue(kind, facts, n + (duration or self.window), boxes or [])

    def observe(self, n, a, action, frames, state, advanced):
        """n is the number of acknowledged actions in this game, including this action."""
        b = frames[-1]
        if advanced or a.ndim != 2 or b.shape != a.shape or not b.size:
            self.new_level()
            return
        key = move(action)
        if key == 0:
            self.on_reset(n, b)
            return
        if state != 'NOT_FINISHED':
            self.cue = None
            return
        if self.cue and n >= self.cue.until:
            if not self.cue.reminded and self.cue.kind in ('effect', 'reset'):
                self.reminder = self.cue
            self.cue = None
        if self.visits:
            at, _, route = self.visits[-1]
            if n == at + len(route) + 1 and len(route) < self.window:
                route.append((key, set(np.unique(b))))
        if isinstance(key, tuple):
            self.clicks.add(key)
            self.edit(n, a, b, key)
            if len(frames) > 1:
                self.compare(n, a, frames, key)
        self.track_loss(n, a, b, key)
        self.recent.append((n, a.copy(), key))
        if np.count_nonzero(a != b) >= a.size / 4:
            self.clicks.clear()
            self.edits.clear()
            if self.cue and self.cue.kind == 'layout':
                self.cue = None
            self.arrive(n, b)
        self.refresh(n, b)

    def edit(self, n, a, b, key):
        if 'layout' in self.used:
            return
        x, y = key
        if not (0 <= x < a.shape[1] and 0 <= y < a.shape[0]) or a[y, x] == b[y, x]:
            return
        # Separate the clicked component from unrelated changes such as a ticking counter.
        diff = a != b
        if diff.sum() > a.size // 16:
            return
        cells = next(group for group in regions(a, same_colour=False, mask=diff) if (y, x) in group)
        ys, xs = zip(*cells)
        box = min(xs), min(ys), max(xs), max(ys)
        if len(cells) < 2 or crop(a, box).size != len(cells) or not inner(a, box):
            return
        if not np.all(crop(a, box) == a[y, x]) or not np.all(crop(b, box) == b[y, x]):
            return
        p = center(box)
        old = self.edits.setdefault(p, (box, int(a[y, x])))
        if len(self.edits) >= 2 and old == (box, int(b[y, x])):
            match = untested_layout(b, self.clicks, self.edits)
            if match:
                boxes, facts = match
                self.offer('layout', facts, n, self.window + len(boxes), boxes)

    def compare(self, n, a, frames, key):
        sequence = [key]
        for _, _, previous in reversed(self.recent):
            if not isinstance(previous, tuple):
                break
            sequence.insert(0, previous)
        if len(sequence) < 2 or sequence[-1] == sequence[-2]:
            return
        path = moving_effect(a, frames, sequence)
        if not path:
            return
        b = frames[-1]
        for prev, inputs, trace, box, patch, elsewhere in reversed(self.effects):
            if sequence[-len(inputs):] != inputs:
                continue
            at = locate(b, patch)
            if at and not near(path[-1], at):
                self.offer('effect', dict(earlier=f't{prev}', clicks=inputs, earlier_path=trace,
                                         changed_at=box, same_color_lost_elsewhere=elsewhere,
                                         appearance=pixels(patch), now_at=at,
                                         latest=f't{n}', latest_path=[path[0], path[-1]]), n)
                break
        # Only store a click sequence that ended in an observed, localized change.
        for box, patch, elsewhere in lost_patches(a, b, path[-1]):
            self.effects.append((n, sequence, [path[0], path[-1]], box, patch, elsewhere))

    def track_loss(self, n, a, b, key):
        if 'reset' in self.used:
            return
        for color in list(self.losses):
            if np.any(b == color):
                del self.losses[color]
        if len(self.recent) < self.window or np.count_nonzero(a != b) > a.size // 8:
            return
        for c in np.setdiff1d(a, b):
            box = bounds(a == c)
            if not inner(a, box) or crop(a, box).size > a.size // 16:
                continue
            past = [bounds(old == c) for _, old, _ in self.recent]
            if None in past or len({center(p) for p in past}) < 2:
                continue
            x, y, u, v = box
            # Keep the contact and its immediate surroundings, even if other notes are overwritten.
            pad = min(5, max(u-x+1, v-y+1) * 2)
            area = max(0, x-pad), max(0, y-pad), min(a.shape[1]-1, u+pad), min(a.shape[0]-1, v+pad)
            self.losses[int(c)] = (n, dict(at=f't{n}', color=format(c, 'x'), box=box,
                                           contact=pixels(crop(a, around(box))),
                                           previous_action=self.recent[-1][2], action=key, area=area,
                                           before=pixels(crop(a, area)), after=pixels(crop(b, area))))

    def on_reset(self, n, board):
        losses = self.losses
        self.reset_attempt()
        for c, (when, event) in reversed(losses.items()):
            # Do not count the terminal frame or the RESET as playable observations.
            if n-when-2 >= self.window and np.any(board == c):
                self.offer('reset', dict(event, absent_for=n-when-2, visible_now=bounds(board == c)), n)
                break

    def arrive(self, n, b):
        """Record a decision after a large view change and inspect the earlier departure on return."""
        if 'return' not in self.used:
            for at, prior, route in self.visits:
                if (len(route) < 2 or n-at <= self.window or not np.array_equal(view(prior), view(b))):
                    continue
                for color in sorted(set(np.unique(prior)) - route[-1][1]):
                    box = bounds(prior == color)
                    if (not inner(prior, box) or crop(prior, box).size > prior.size // 16
                            or any(isinstance(k, tuple) and inside(k, box) for k, _ in route)):
                        continue
                    self.offer('return', dict(earlier=f'o{at}', returned_at=f'o{n}', then=[k for k, _ in route],
                                             color=format(color, 'x'), left_view=box), n, 2)
                    break
        self.visits.append((n, b.copy(), []))

    def refresh(self, n, b):
        # The approach can outlast the history window. Reopen the evidence for
        # one decision if the earlier interaction becomes available again.
        if self.reminder:
            item = self.reminder
            facts = item.facts
            if item.kind == 'effect':
                prefix = facts['clicks'][:-1]
                ready = [key for _, _, key in self.recent][-len(prefix):] == prefix
                if pixels(crop(b, facts['now_at'])) != facts['appearance']:
                    self.reminder = None
            else:
                current = bounds(b == int(facts['color'], 16))
                if not current:
                    self.reminder = None
                ready = current and inner(b, current) and pixels(crop(b, around(current))) == facts['contact']
            if self.reminder and ready and not self.cue:
                self.cue, self.reminder = item, None
                item.reminded, item.until = True, n+1
        if not self.cue:
            return
        facts = self.cue.facts
        if self.cue.kind == 'layout':
            facts['remaining'] = [center(box) for box in self.cue.boxes
                                  if not any(inside(click, box) for click in self.clicks)]
            facts['still_changed'] = [p for p in facts['edited_elsewhere']
                                      if int(b[p[1], p[0]]) != self.edits[p][1]]
            if not facts['remaining']:
                self.cue = None
        elif self.cue.kind == 'effect':
            if pixels(crop(b, facts['now_at'])) != facts['appearance']:
                self.cue = None
        elif self.cue.kind == 'reset':
            facts['visible_now'] = bounds(b == int(facts['color'], 16))
            if not facts['visible_now']:
                self.cue = None


class AlternativePolicy(Policy):
    """Reconsider at most one repeated proposal per cue, within the existing retry budget."""

    def __init__(self, config, budget=None):
        super().__init__(config)
        self.alternatives = Alternatives(config.history_limit)
        self.budget = budget
        self.first_call = None

    def observe(self, before, decision, after, answer):
        row = super().observe(before, decision, after, answer)
        self.alternatives.observe(len(self.history), before.latest_frame, row['action'], after.frames,
                                  after.state.name, row['observed']['level_increased'])
        return row

    def request(self, observation, rejection=None, recovery=None, **kwargs):
        request = super().request(observation, rejection, recovery, **kwargs)
        cue = self.alternatives.cue
        self.first_call = None
        if not cue or observation.state.name != 'NOT_FINISHED':
            return request
        message = request['messages'][1]
        body = json.loads(message['content'])
        body['evidence']['alternative'] = dict(kind=cue.kind, **cue.facts)
        if cue.reminded:
            body['evidence']['alternative']['setup_seen_again'] = True
        body['procedure'].append(GUIDANCE[cue.kind] + COMMON)
        if (self.budget and self.config.model_retries_per_action and not rejection
                and not cue.reconsidered and cue.kind != 'reset' and self.looks_shown):
            self.first_call = self.budget.calls + 1
            body['procedure'].append(
                'If deliberately repeating an earlier input from the same view, start thing_check '
                'with KEEP and explain what makes the repeat useful.')
        message['content'] = json.dumps(body, separators=(',', ':'), allow_nan=False)
        return request

    def parse(self, text, observation, recovery=None):
        decision, answer = super().parse(text, observation, recovery)
        cue = self.alternatives.cue
        # A timeout can reuse the request without calling request() again. Never
        # spend a second retry or the last available model call on reconsideration.
        if (cue and not cue.reconsidered and self.first_call is not None
                and self.budget.calls == self.first_call < self.config.max_model_calls
                and not answer.get('thing_check', '').lstrip().upper().startswith('KEEP ')):
            conflict = self.repeated(observation.latest_frame, answer['action'])
            if conflict:
                cue.reconsidered = True
                raise ValueError(f'This input repeats {conflict} from a matching view, ignoring possible edge '
                                 'counters. No action was sent. Check evidence.alternative before proceeding. '
                                 'Test a different setup or explain why repeating is useful in thing_check.')
        return decision, answer

    def repeated(self, board, action):
        """Do not interrupt clearing extra selections or navigating toward a different target."""
        cue = self.alternatives.cue
        key = move(action)
        if cue.kind == 'layout':
            if cue.facts['still_changed'] or (isinstance(key, tuple) and any(inside(key, b) for b in cue.boxes)):
                return None
        if cue.kind == 'effect' and key != cue.facts['clicks'][-1]:
            return None
        if cue.kind == 'return' and key != cue.facts['then'][0]:
            return None
        now = view(board)
        for row in reversed(self.history):
            if row['observed']['level_increased']:
                break
            if row['action'] == action and np.array_equal(now, view(np.asarray(row['before']['frames'][-1]))):
                return row['transition_id']
        return None
