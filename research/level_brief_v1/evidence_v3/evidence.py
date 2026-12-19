"""Observations and player interpretations for the isolated 16-rule policy."""
from dataclasses import dataclass

import numpy as np

from .alternatives import bounds, move


def timeline(row):
    """Consecutive frame changes, including effects that disappear by the last frame.

    Frame 0 is the board before the action. Each step is relative to its immediate
    predecessor even if some steps are omitted. Never assign object identities.
    """
    frames = row['after']['frames']
    if len(frames) < 2 or move(row['action']) == 0:
        return None
    start = np.asarray(row['before']['frames'][-1])
    out = dict(after=row['transition_id'], frames=len(frames))
    # The final board following advancement belongs to the next level.
    if row['observed']['level_increased']:
        frames = frames[:-1]
        out['excluded_next_level'] = True
    previous = start
    changes = []
    for i, raw in enumerate(frames, 1):
        current = np.asarray(raw)
        if previous.ndim != 2 or previous.shape != current.shape:
            changes.append((i, None, current))
        elif not np.array_equal(previous, current):
            changes.append((i, previous, current))
        previous = current
    if not changes:
        return None
    out['changed_frames'] = len(changes)
    out['returned_to_start'] = bool(np.array_equal(start, previous))
    # A presentation limit, independent of the board, palette, action or game.
    if len(changes) > 8:
        indices = np.linspace(0, len(changes)-1, 8, dtype=int)
        changes = [changes[j] for j in indices]
        out['sampled'] = True
    steps = out['steps'] = []
    for i, a, b in changes:
        if a is None:
            steps.append(dict(frame=i, new_shape=b.shape))
            continue
        mask = a != b
        step = dict(frame=i, cells=int(mask.sum()), box=bounds(mask))
        # Preserve tied groups together or omit them together. Never prefer
        # a particular color or spatial direction.
        pairs, counts = np.unique(np.stack([a[mask], b[mask]], axis=1), axis=0, return_counts=True)
        keep = np.ones(len(counts), dtype=bool)
        if len(counts) > 3:
            keep = counts > np.sort(counts)[-4]
            step['other_cells'] = int(counts[~keep].sum())
        if keep.any():
            step['changes'] = [[int(old), int(new), int(n), bounds((a == old) & (b == new))]
                               for (old, new), n in zip(pairs[keep], counts[keep])]
        steps.append(step)
    return out


def show_timeline(body, history):
    if not history:
        return
    row = history[-1]
    if move(row['action']) == 0 and len(history) > 1 and history[-2]['after']['state'] == 'GAME_OVER':
        row = history[-2]
    if trace := timeline(row):
        body['evidence']['frame_changes'] = trace
        body['procedure'].append(
            'frame_changes compares each frame with its immediate predecessor, starting at the prior board. '
            'changes lists [old color,new color,count,box]. Boxes enclose changed cells and can include gaps. '
            'Check the earliest departure from your prediction before explaining the final board.')


@dataclass(frozen=True)
class ExceptionReport:
    """A player-reported exception to one version, distinct from a verified measurement."""
    after: str
    difference: str
    version: int


def challenge(note, after, difference):
    if after in note.basis or after in note.nearby:
        return  # A reinterpretation of the original example is not a replication.
    reports = [r for r in note.exceptions if (r.version, r.after) != (note.written, after)]
    reports.append(ExceptionReport(after, difference, note.written))
    note.exceptions = tuple(reports)


def show_rule(item, note, history):
    item.update(note.details)
    if note.comparison:
        item['measured_cell'] = note.comparison
    if not note.exceptions:
        return
    # Retain all references in the record. Keep the prompt bounded even
    # when the general review queue has evicted the corresponding flag.
    recent = note.exceptions[-2:]
    item['reported_exceptions'] = [
        dict(after=r.after, input=move(history[int(r.after[1:])-1]['action']),
             difference=r.difference, against=f'o{r.version}',
             earlier_version=r.version != note.written) for r in recent]
    if len(note.exceptions) > len(recent):
        item['older_reports'] = len(note.exceptions)-len(recent)


def outcome(edit, *, mismatch=None, pending=False, matched=False):
    """Only a verified setup and sequence can carry a prediction verdict."""
    report = dict(edit)
    proposed = report.pop('verdict', None)
    if mismatch:
        report.update(status='unverified', execution='mismatch', mismatch=mismatch)
    elif pending:
        report.update(status='in_progress', execution='pending')
    elif not matched:
        report.update(status='unverified', execution='unknown', setup_and_inputs_matched=False)
    else:
        report.update(execution='matched', setup_and_inputs_matched=True,
                      verdict=proposed or 'inconclusive')
    return report
