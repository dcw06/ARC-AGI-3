"""Recall observed interactions when their subjects return, within one game.

The model can nominate past transitions by citing them. Only the boards, actions
and transition IDs determine the facts retained. A nomination is never proof of
what caused the change, or whether the same result would be desirable again.
"""
from collections import deque
from dataclasses import dataclass, field
import json

import numpy as np

from research.claude_arc_v1.things import regions
from research.level_brief_v1.alternatives import AlternativePolicy, bounds, crop, inside, move, moving_effect, pixels


def unique(board, patch):
    """Require one exact match. Use a sparse anchor to avoid materializing all windows."""
    h, w = patch.shape
    if h > board.shape[0] or w > board.shape[1]:
        return None
    values, counts = np.unique(patch, return_counts=True)
    anchor = values[counts.argmin()]
    if len(values) == 1 and np.count_nonzero(board == anchor) != patch.size:
        return None
    y, x = np.argwhere(patch == anchor)[0]
    windows = np.lib.stride_tricks.sliding_window_view(board, patch.shape)
    ys, xs = np.nonzero(windows[:, :, y, x] == anchor)
    matches, = np.nonzero((windows[ys, xs] == patch).all(axis=(1, 2)))
    if len(matches) == 1:
        i = matches[0]
        return int(xs[i]), int(ys[i]), int(xs[i])+w-1, int(ys[i])+h-1


def context(board, box):
    """Raw pixels retain facing, neighboring objects and spacing, including at an edge."""
    x, y, u, v = box
    pad = max(u-x, v-y) + 1
    area = max(0, x-pad), max(0, y-pad), min(board.shape[1]-1, u+pad), min(board.shape[0]-1, v+pad)
    return dict(at=box, area=area, pixels=pixels(crop(board, area)))


def side(subject, neighbor):
    """Relative side for boxes sharing an edge. Exclude overlaps and diagonal contact."""
    x, y, u, v = subject
    i, j, p, q = neighbor
    if max(y, j) <= min(v, q):
        if p+1 == x:
            return 'left'
        if u+1 == i:
            return 'right'
    if max(x, i) <= min(u, p):
        if q+1 == y:
            return 'above'
        if v+1 == j:
            return 'below'


def arrived_neighbor(previous, board, subject):
    """Bind a distinctive neighbor only if it actually moved into contact."""
    changed = board != previous
    # Ignore colors also present on the unchanged background.
    moving = changed & ~np.isin(board, board[~changed])
    crop(moving, subject)[:] = False
    candidates = []
    for cells in regions(board, same_colour=False, mask=moving):
        ys, xs = zip(*cells)
        box = min(xs), min(ys), max(xs), max(ys)
        patch = crop(board, box)
        if not side(subject, box) or patch.size != len(cells) or len(np.unique(patch)) < 2:
            continue
        old = unique(previous, patch)
        if old and old != box and unique(board, patch) == box:
            candidates.append(box)
    if len(candidates) == 1:
        return candidates[0]


def differences(before, now):
    """Compare the overlapping neighborhoods in coordinates relative to the subject."""
    def offsets(scene):
        x, y = scene['at'][:2]
        left, top = scene['area'][:2]
        return {(i+left-x, j+top-y): c for j, row in enumerate(scene['pixels'])
                for i, c in enumerate(row)}

    old, new = offsets(before), offsets(now)
    changed = [p for p in old if p in new and old[p] != new[p]]
    result = {}
    if changed:
        xs, ys = zip(*changed)
        result['different_pixels_relative_to_subject'] = (min(xs), min(ys), max(xs), max(ys))
    if before['at'] != now['at']:
        result['subject_moved'] = True
    if before.get('preceding_input') != now.get('preceding_input'):
        result['preceding_inputs'] = [before.get('preceding_input'), now.get('preceding_input')]
    if before.get('motion_start_end') != now.get('motion_start_end'):
        result['visible_motion_differs'] = True
    return result


@dataclass
class Trial:
    n: int
    before: np.ndarray
    after: np.ndarray
    keys: tuple
    prior: object
    path: tuple

    def setup(self, box):
        facts = context(self.before, box)
        if self.prior is not None:
            facts['preceding_input'] = self.prior
        if self.path:
            facts['motion_start_end'] = self.path
            facts['origin'] = context(self.before, self.path[0])
        return facts


@dataclass
class Interaction:
    source: Trial
    box: tuple
    normal: np.ndarray | None
    elsewhere: tuple | None
    claim: dict
    neighbor: tuple | None
    misses: deque = field(default_factory=lambda: deque(maxlen=2))
    shown: set = field(default_factory=set)

    @property
    def patch(self):
        return crop(self.source.before, self.box)

    def match(self, board):
        active = unique(board, self.patch)
        ordinary = unique(board, self.normal) if self.normal is not None else None
        # The two appearances must not point to different subjects.
        if active and ordinary:
            return None
        return active or ordinary

    def retried(self, trial, box):
        keys = self.source.keys
        if len(keys) == 1 and isinstance(keys[0], tuple) and inside(keys[0], self.box):
            # Click on a subject follows the subject. Remote controls remain
            # anchored to their own locations.
            x, y = keys[0]
            keys = ((x + box[0] - self.box[0], y + box[1] - self.box[1]),)
        return trial.keys[-len(keys):] == keys

    def nearby(self, board, box):
        if self.neighbor is None:
            return None
        patch = crop(self.source.before, self.neighbor)
        candidates = {unique(board, np.rot90(patch, angle)) for angle in range(4)} - {None}
        if len(candidates) == 1:
            at = candidates.pop()
            if side(box, at):
                return at

    def facts(self, trigger, board, box):
        t = self.source
        result = dict(reason=trigger, observed=f't{t.n}', earlier_hypothesis=self.claim.copy(), inputs=t.keys,
                      setup=t.setup(self.box), changed_to=pixels(crop(t.after, self.box)),
                      now=context(board, box))
        if self.normal is not None:
            result['appearance_before_contact'] = pixels(self.normal)
        if self.neighbor:
            result['neighbor_then'] = context(t.before, self.neighbor)
            nearby = self.nearby(board, box)
            if nearby:
                result['neighbor_now'] = context(board, nearby)
        if self.elsewhere:
            result['same_color_disappeared_elsewhere'] = self.elsewhere
        if self.misses:
            result['unchanged_after_same_inputs'] = [f't{m.n}' for m, _ in self.misses]
            trial, target = self.misses[-1]
            result['last_unsuccessful_setup'] = trial.setup(target)
            result['differences'] = differences(result['setup'], result['last_unsuccessful_setup'])
        return result


def subjects(trial, previous):
    """Find a localized, distinctive edit. Exclude displaced sprites, counters and control flashes."""
    a, b = trial.before, trial.after
    changed = a != b
    if not changed.any() or changed.sum() > a.size // 8:
        return
    for cells in regions(a, same_colour=False, mask=changed):
        ys, xs = zip(*cells)
        box = min(xs), min(ys), max(xs), max(ys)
        patch = crop(a, box)
        if min(patch.shape) < 2 or max(patch.shape) > min(a.shape) // 4:
            continue
        # A multi-click gesture can reset the controls it used.
        if len(trial.keys) > 1 and any(inside(p, box) for p in trial.keys):
            continue
        lost = np.setdiff1d(patch, b)
        direct = isinstance(trial.keys[-1], tuple) and inside(trial.keys[-1], box)
        if not lost.size and not direct:
            continue
        if unique(a, patch) != box or unique(b, patch) is not None:
            continue
        # Border changes alone often represent selection or a moving object
        # being released by another actor. Require an actual replacement.
        if np.any(patch == crop(b, box)):
            continue
        normal = None
        if previous:
            prior = previous[-1].before
            old = crop(prior, box)
            # A highlight can make the same subject look different at contact.
            # Bind the two only if they overlap, share a disappearing color and
            # the earlier appearance was unique and seen on multiple boards.
            if (not np.array_equal(old, patch) and np.any((old == patch) & np.isin(old, lost))
                    and unique(prior, old) == box and any(unique(p.before, old) for p in previous[:-1])):
                normal = old.copy()
        if not direct and normal is None:
            # Require independent evidence of a remote interaction.
            if (not previous or not np.array_equal(crop(previous[-1].before, box), patch)
                    or len(np.unique(patch)) == 1 or not (trial.path or len(trial.keys) > 1)):
                continue
        remote = np.isin(a, lost)
        crop(remote, box)[:] = False
        yield box, normal, bounds(remote)


class InteractionMemory:
    """Bounded recent transitions and confirmed observations. Nothing persists between games."""

    def __init__(self, window):
        self.window = max(2, window)
        self.recent = deque(maxlen=self.window)
        self.saved = deque(maxlen=self.window)
        self.cue = None
        self.examined = set()

    def remember(self, answer, board):
        # A reply is written *before* its action. It cannot confirm its own outcome.
        supported = {}
        for h in answer.get('hypotheses', ()):
            if h['status'] == 'supported_locally':
                for ref in h['evidence_ids']:
                    supported.setdefault(ref, dict(id=h['id'], statement=h['statement']))
            elif h['status'] == 'contradicted':
                for item in self.saved:
                    if item.claim['id'] == h['id'] and item.claim['statement'] == h['statement']:
                        item.claim['later_disputed'] = True
        # A directly cited rule or object note can nominate an observed change
        # even when the temporary hypothesis list is empty.
        basis = answer.get('learning', {}).get('basis', {})
        for i, note in enumerate(answer.get('rule_notes', ())):
            for ref in basis.get(f'rule_notes.{i}', ()):
                supported.setdefault(ref, dict(id='rule_note', statement=note['rule']))
        if 'thing_note' in answer:
            note = answer['thing_note']
            for ref in basis.get('thing_note', ()):
                supported.setdefault(ref, dict(id='thing:' + note['look'], statement=note['does']))
        history = list(self.recent)
        for i, trial in enumerate(history):
            cited = supported.get(f't{trial.n}') or supported.get(f'o{trial.n}')
            if not cited or trial.n in self.examined:
                continue
            self.examined.add(trial.n)
            for box, normal, remote in subjects(trial, history[:i]):
                patch = crop(trial.before, box)
                # A different object can immediately move into the vacated
                # space. Check whether the subject returned, not the floor.
                vanished = np.setdiff1d(patch, trial.after)
                later = [p.after for p in history[i+1:]] + [board]
                if vanished.size:
                    returned = any(np.isin(scene, vanished).any() for scene in later)
                else:
                    returned = any(not np.array_equal(crop(scene, box), crop(trial.after, box)) for scene in later)
                if returned:
                    continue
                for old in list(self.saved):
                    if trial.keys == old.source.keys and np.array_equal(old.patch, patch):
                        self.saved.remove(old)
                neighbor = arrived_neighbor(history[i-1].before, trial.before, box) if i else None
                self.saved.append(Interaction(trial, box, normal, remote, cited, neighbor))

    def observe(self, n, a, action, frames, state, advanced, answer):
        self.cue = None
        b, key = frames[-1], move(action)
        if key != 0 and (advanced or state != 'NOT_FINISHED') and a.ndim == 2:
            # The reply can nominate an earlier change even on a losing turn.
            # A terminal screen or a new level is not part of that comparison.
            self.remember(answer, a)
        if a.ndim != 2 or b.ndim != 2 or not b.size or (a.shape != b.shape and not advanced and key != 0):
            self.recent.clear()
            self.examined.clear()
            return
        if advanced or key == 0:
            self.recent.clear()
            self.examined.clear()
            for item in self.saved:
                item.shown.clear()
                if advanced:
                    item.misses.clear()
            if state == 'NOT_FINISHED':
                self.recall(b, boundary='level' if advanced else 'reset')
            return
        if state != 'NOT_FINISHED':
            return
        self.remember(answer, b)
        keys, prior = [key], None
        for p in reversed(self.recent):
            prev = p.keys[-1]
            if not isinstance(key, tuple) or not isinstance(prev, tuple) or p.path or prev in keys:
                prior = prev
                break
            keys.insert(0, prev)
        path = moving_effect(a, frames, keys) if isinstance(key, tuple) else []
        trial = Trial(n, a.copy(), b.copy(), tuple(keys), prior, (path[0], path[-1]) if path else ())
        self.recent.append(trial)
        self.examined.discard(n-self.window)
        self.recall(b, trial=trial)

    def recall(self, board, *, trial=None, boundary=None):
        for item in reversed(self.saved):
            if trial and item.misses:
                before = item.match(trial.before)
                if (before and item.retried(trial, before)
                        and np.array_equal(crop(board, before), crop(item.source.after, item.box))):
                    # A reproduced outcome ends the streak even if the model
                    # never writes another hypothesis about it.
                    item.misses.clear()
            box = item.match(board)
            if not box:
                continue
            trigger = boundary
            position = None
            active = np.array_equal(crop(board, box), item.patch)
            if trial:
                gesture = item.source.keys
                if (active and item.retried(trial, box) and item.match(trial.before) == box
                        and np.array_equal(crop(trial.before, box), item.patch)):
                    item.misses.append((trial, box))
                    if len(item.misses) == 2:
                        trigger = 'conflict'
                elif (active and len(item.misses) == 2 and len(gesture) > 1
                      and trial.keys[-(len(gesture)-1):] == gesture[:-1]):
                    # Review before the next commit even if the active list of
                    # hypotheses has already dropped the contradiction.
                    trigger = 'recheck'
                elif active and item.normal is not None and not np.array_equal(crop(trial.before, box), item.patch):
                    trigger = 'contact'
                elif (neighbor := item.nearby(board, box)):
                    trigger = 'adjacent'
                    position = side(box, neighbor)
                elif item.match(trial.before) is None:
                    trigger = 'returned'
            if trigger and (trigger, position) not in item.shown and self.cue is None:
                item.shown.add((trigger, position))
                self.cue = item.facts(trigger, board, box)


GUIDE = (
    'evidence.interaction records an observed change. Its earlier_hypothesis is a fallible interpretation '
    'that cited the event. Compare its setup with now. '
    'Use the local pixels to check nearby objects, position, facing and any change just before contact. '
    'Distinguish the subject of the interaction from other changes at a distance. '
    'If useful, recreate the conditions at the new location. Account for this option in any level brief. '
    'Boxes are inclusive [left,top,right,bottom]. Inputs are action numbers or [x,y] clicks.'
)
RECONCILE = (
    ' The same inputs repeatedly left the matching subject unchanged. Treat any unconditional explanation '
    'as disputed. Compare the original and last unsuccessful setups, including direction and motion. '
    'Differences are measured from the top left of the matched subject. '
    'Identify a difference in thing_check if requested, then test it. If a stored rule overstates the '
    'evidence, qualify it with rule_notes using its existing number in replaces.'
)


class InteractionPolicy(AlternativePolicy):
    def __init__(self, config, budget=None):
        super().__init__(config, budget)
        self.interactions = InteractionMemory(config.history_limit)

    def observe(self, before, decision, after, answer):
        row = super().observe(before, decision, after, answer)
        self.interactions.observe(len(self.history), before.latest_frame, row['action'], after.frames,
                                  after.state.name, row['observed']['level_increased'], answer)
        return row

    def request(self, observation, rejection=None, recovery=None, **kwargs):
        request = super().request(observation, rejection, recovery, **kwargs)
        facts = self.interactions.cue
        if facts and observation.state.name == 'NOT_FINISHED':
            message = request['messages'][1]
            body = json.loads(message['content'])
            evidence = body['evidence']
            evidence['interaction'] = dict(facts)
            guide = GUIDE
            if len(facts.get('unchanged_after_same_inputs', ())) >= 2:
                # Temporal association is a reason to review a rule, not to overwrite it.
                related = [r['number'] for r in evidence.get('rules', ())
                           if r['recorded_at'] == 'o' + facts['observed'][1:]]
                if related:
                    evidence['interaction']['rules_written_just_after'] = related
                guide += RECONCILE
            body['procedure'].append(guide)
            message['content'] = json.dumps(body, separators=(',', ':'), allow_nan=False)
        return request
