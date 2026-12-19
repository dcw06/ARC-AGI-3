"""Small, observation-only comparisons for editable rules.

Only acknowledged trials enter this memory. A shared input suffix and matching
pixels are reasons to compare cases, never proof of identity or causation.
"""
from collections import deque
from dataclasses import dataclass, field
from math import gcd

import numpy as np

from research.claude_arc_v1.things import look_of, regions
from .alternatives import crop, lost_patches
from .interactions import unique


def suffix(first, second):
    """Keep order. A single shared last click does not identify two different sequences."""
    length = 0
    for a, b in zip(reversed(first), reversed(second)):
        if a != b:
            break
        length += 1
    if length == 0 or (length == 1 and max(len(first), len(second)) > 1):
        return ()
    return first[-length:]


def gap(a, b):
    """Number of intervening cells on the most separated axis, zero at contact."""
    return max(0, b[0]-a[2]-1, a[0]-b[2]-1, b[1]-a[3]-1, a[1]-b[3]-1)


@dataclass
class Effect:
    n: int
    keys: tuple
    start: tuple
    end: tuple
    target: tuple
    patch: np.ndarray
    result: np.ndarray
    related: deque = field(default_factory=lambda: deque(maxlen=4))

    def link(self, trial):
        """Link another example of the same edit, even without a visible path."""
        if not suffix(self.keys, trial.keys):
            return
        at = unique(trial.before, self.patch)
        if at and np.array_equal(crop(trial.after, at), self.result):
            self.related.append((trial.n, at))

    def facts(self, board, evidence, since, last, window):
        here = unique(board, self.patch)
        observed = [self.n, *(n for n, _ in self.related)]
        refs = {f't{n}' for n in observed}
        fresh = max(observed) > max(since, last-window)
        cited = any(refs.intersection(r.get('basis', ())) for r in evidence.get('rules', ()))
        recalled = evidence.get('interaction', {}).get('observed') in refs
        if not (here or recalled or (fresh and (cited or last in observed))):
            return None
        result = dict(observed=f't{self.n}', inputs=self.keys, transient_start=self.start,
                      transient_end=self.end, changed_region=self.target,
                      gap_before=gap(self.start, self.target), start_pixels_restored=True)
        if here:
            result['matching_region_now'] = here
        if self.related:
            result['same_edit'] = [dict(observed=f't{n}', at=box) for n, box in self.related]
        return result


def effect(trial, previous=()):
    """Retain only a separated origin and a unique edit next to the last transient."""
    if not trial.path:
        return None
    a, b = trial.before, trial.after
    start, end = trial.path
    if not np.array_equal(crop(a, start), crop(b, start)):
        return None
    hits = list(lost_patches(a, b, end))
    if len(hits) != 1:
        return None
    box, patch, _ = hits[0]
    if not gap(start, box) or unique(a, patch) != box:
        return None
    event = Effect(trial.n, trial.keys, start, end, box, patch, crop(b, box).copy())
    # A new path should not hide the earlier examples of this exact edit.
    for old in reversed(previous):
        if (old.keys == event.keys and np.array_equal(old.patch, patch)
                and np.array_equal(old.result, event.result)):
            event.related.extend(sorted([*old.related, (old.n, old.target)]))
            break
    return event


def family(patch):
    """Remove only exact integer magnification. Keep colors and relative geometry."""
    scale = gcd(*patch.shape)
    for axis in (0, 1):
        changes = np.any(np.diff(patch, axis=axis) != 0, axis=1-axis)
        for i in np.flatnonzero(changes):
            scale = gcd(scale, int(i)+1)
    return look_of(patch[::scale, ::scale])


def boxes(mask):
    for cells in regions(mask, same_colour=False, mask=mask):
        ys, xs = zip(*cells)
        box = min(xs), min(ys), max(xs), max(ys)
        if len(cells) == crop(mask, box).size:
            yield box


def locate(board, colors, shape):
    """Match one whole isolated appearance. Never match a subwindow of a larger one."""
    found = None
    for box in boxes(np.isin(board, colors)):
        if family(crop(board, box)) == shape:
            if found is not None:
                return None
            found = box
    return found


def dimensions(box):
    return (box[2]-box[0]+1, box[3]-box[1]+1)


def size(box):
    return sorted(dimensions(box))


@dataclass(frozen=True)
class Transfer:
    n: int
    keys: tuple
    origin: tuple
    destination: tuple
    colors: tuple
    shape: str

    def displacement(self):
        return (self.destination[0]-self.origin[0], self.destination[1]-self.origin[1])

    def facts(self):
        return dict(observed=f't{self.n}', before=self.origin, size=dimensions(self.origin),
                    after=self.destination)


def transfer(trial):
    """A patch lost in one region appeared intact in another on the same action."""
    a, b = trial.before, trial.after
    mask = a != b
    if not mask.any() or mask.sum() > a.size // 4:
        return None
    # Exact before/after correspondence first. Only cross-trial grouping allows
    # rotations, reflections and scale. Decline swaps and multiple candidate pairs.
    starts, ends = {}, {}
    for box in boxes(mask):
        x, y, u, v = box
        for frame, index in ((a, starts), (b, ends)):
            patch = crop(frame, box)
            if patch.size <= 1:
                continue
            # On a plain field the vacated and newly covered floor also match.
            # A uniform area continuous with its entire border is not a second
            # isolated moving object. Two real candidates still veto the match.
            area = frame[max(0, y-1):v+2, max(0, x-1):u+2]
            if np.all(area == patch[0, 0]):
                continue
            index.setdefault((patch.shape, patch.tobytes()), []).append(box)
    pairs = starts.keys() & ends.keys()
    if len(pairs) != 1:
        return None
    signature, = pairs
    if len(starts[signature]) != 1 or len(ends[signature]) != 1:
        return None
    origin, dest = starts[signature][0], ends[signature][0]
    patch = crop(a, origin)
    colors = tuple(map(int, np.unique(patch)))
    shape = family(patch)
    if locate(a, colors, shape) == origin and locate(b, colors, shape) == dest:
        return Transfer(trial.n, trial.keys, origin, dest, colors, shape)


def contrast(examples):
    """Find a repeated input with different extents and different endpoints."""
    for i in reversed(range(len(examples))):
        right = examples[i]
        for left in reversed(examples[:i]):
            if left.shape != right.shape or size(left.origin) == size(right.origin):
                continue
            if not gap(left.destination, right.destination) or left.displacement() == right.displacement():
                continue
            common = suffix(left.keys, right.keys)
            if common:
                yield right, common


class Cases:
    def __init__(self, window):
        self.effects = deque(maxlen=window)
        self.transfers = deque(maxlen=window)
        self.resizes = deque(maxlen=window)
        self.repeats = deque(maxlen=window)
        self.since_level = 0
        self.last = 0

    def observe(self, n, recent, advanced, state, frame_count, reset):
        self.last = n
        if advanced:
            # Destination coordinates are meaningful only within the same level.
            # A distant edit can transfer by matching the affected patch again.
            self.transfers.clear()
            self.resizes.clear()
            self.repeats.clear()
            self.since_level = n
        if advanced or reset or state != 'NOT_FINISHED' or not recent or recent[-1].n != n:
            return
        t = recent[-1]
        if len(t.keys) > self.effects.maxlen:
            return
        candidate = effect(t, self.effects)
        for entry in self.effects:
            entry.link(t)
        if candidate:
            self.effects.append(candidate)
        # Avoid treating ordinary sequences of directional steps as transfers.
        if frame_count < 2 and not isinstance(t.keys[-1], tuple):
            return
        # Preserve witnessed changes in a known appearance, without presuming
        # they can be repeated in reverse or in a different surrounding area.
        for colors, shape in dict.fromkeys((x.colors, x.shape) for x in self.transfers):
            a = locate(t.before, colors, shape)
            if a:
                b = locate(t.after, colors, shape)
                if b and size(a) != size(b) and not gap(a, b):
                    self.resizes.append((shape, dict(observed=f't{n}', inputs=t.keys, before=a, after=b)))
        if item := transfer(t):
            self.transfers.append(item)
        else:
            for example, keys in contrast(list(self.transfers)):
                if suffix(t.keys, keys) != keys:
                    continue
                box = locate(t.before, example.colors, example.shape)
                if (box and np.array_equal(crop(t.before, box), crop(t.after, box))
                        and locate(t.after, example.colors, example.shape) == box):
                    self.repeats.append((t.n, keys, example.shape, box))
                    break

    def alternatives(self, board):
        examples = list(self.transfers)
        for example, keys in contrast(examples):
            current = locate(board, example.colors, example.shape)
            if current:
                break
        else:
            return None
        rows = [x for x in examples if x.shape == example.shape and suffix(x.keys, keys) == keys]
        same_size = [f't{x.n}' for x in rows if size(x.origin) == size(current)]
        result = dict(shared_input_suffix=keys, cases=[x.facts() for x in rows],
                      current=dict(at=current, size=dimensions(current), same_size=same_size))
        repeated = [dict(observed=f't{n}', at=box) for n, seq, shape, box in self.repeats
                    if seq == keys and shape == example.shape]
        if repeated:
            result['same_pixels_at_end'] = repeated[-2:]
        changes = [x for shape, x in self.resizes if shape == example.shape]
        if changes:
            result['observed_resizes'] = changes[-2:]
        return result

    def prompt(self, body, board):
        ev = body['evidence']
        guide = []
        cases = {}
        for event in reversed(self.effects):
            facts = event.facts(board, ev, self.since_level, self.last, self.effects.maxlen)
            if facts:
                cases['separated_change'] = facts
                guide.append(
                    'The transient began apart from the changed region. The start pixels ended unchanged. '
                    'Distinguish transient motion from lasting displacement. Check the observed gap before '
                    'requiring contact. For identical outcomes compare starting conditions.')
                break
        if examples := self.alternatives(board):
            cases['different_destinations'] = examples
            guide.append(
                'The same input suffix ended with a patch reappearing at different sites. Compare the '
                'current dimensions, position and surroundings. If the intended endpoint was only seen '
                'with another size, check what would have to change first. Other conditions may differ. '
                'A resize need not be reversible here.')
        if cases:
            ev['rule_cases'] = cases
            # Recompute these links from current citations on every request.
            # Never carry an annotation over to a repurposed rule number.
            for name, case in cases.items():
                refs = {x['observed'] for group in ('cases', 'same_edit', 'observed_resizes', 'same_pixels_at_end')
                        for x in case.get(group, ())}
                if 'observed' in case:
                    refs.add(case['observed'])
                for rule in ev.get('rules', ()):
                    if refs.intersection(rule.get('basis', ())):
                        rule.setdefault('check_cases', []).append(name)
            contract = body['output_contract']
            if 'thing_check' in contract:
                contract['thing_check'] += (' For a relevant rule case, state which setup matches. '
                                            'If expecting a different outcome, identify what changed.')
            body['procedure'].append(
                'Use evidence.rule_cases to check interpretations, especially rules marked check_cases. '
                + ' '.join(guide) +
                ' When relying on a case in thing_check or a rule, name the matching setup and address '
                'any contrary result. Preserve the measured input and effect when revising the cause. '
                'Boxes are inclusive [left,top,right,bottom].')
