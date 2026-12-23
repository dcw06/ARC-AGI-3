"""Evidence of repeated movement on parts of a changing board."""
from collections import deque

import numpy as np

from .recall import Recall, board_key, delta


QUESTION = (
    'The same inputs repeated a spatial pattern twice. The boards differ. '
    'Is the remaining change progress, a cost, or unrelated? Keep useful repeats.'
)


def returns_to_value(values):
    """Whether a cell leaves a colour and later returns to it."""
    for i in range(2, len(values)):
        changed = values[i] != values[i-1]
        if np.any(changed & np.any(values[:i-1] == values[i], axis=0)):
            return True
    return False


def repeated_changes(steps, board):
    """Find the shortest repeated input sequence with two matching visual cycles.

    Each entry stores the input and its starting board. Include the current
    board so the final phase of the second cycle must match too.
    """
    steps = list(steps)
    keys = [key for _, key, _ in steps]
    # A nonconstant cell cannot return in a single before/after pair.
    for p in range(2, len(steps) // 2 + 1):
        if keys[-2*p:-p] != keys[-p:]:
            continue
        pair = steps[-2*p:]
        frames = [a for _, _, a in pair] + [board]
        if any(a.shape != board.shape or a.dtype != board.dtype for a in frames):
            break
        x = np.stack(frames)
        changes = np.count_nonzero(x[1:] != x[:-1], axis=0)
        # Two equal laps on some cells. A nonconstant pattern must redistribute
        # its colours across positions. A blinking light alone is insufficient.
        residual = np.any(x[:p+1] != x[p:], axis=0)
        moving = ~residual & (changes > 0)
        if not moving.any() or not residual.any():
            continue
        hist = np.sort(x[:p, moving], axis=1)
        if np.any(hist[1:] != hist[0]):
            continue
        # Other cells may change several times in one direction, as long as
        # none revisits an earlier value. Never hide their net changes.
        ambiguous = residual & (changes > 1)
        if ambiguous.any() and returns_to_value(x[:, ambiguous]):
            continue
        # A directly targeted change may be the point of the sequence.
        clicks = (k for k in keys[-p:] if isinstance(k, tuple))
        h, w = board.shape
        if any(not (0 <= u < w and 0 <= v < h) or residual[v, u] for u, v in clicks):
            continue
        return dict(kind='partial cycle', inputs=keys[-p:],
                    first_start=f't{pair[0][0]}', second_start=f't{pair[p][0]}',
                    through=f't{pair[-1][0]}', repeating_cells=int(moving.sum()),
                    first_net_change=delta(x[0], x[p]), second_net_change=delta(x[p], x[-1]))
    return None


class CycleRecall(Recall):
    """Add a lower-priority question. Leave exact evidence and its cadence intact."""

    def _start(self):
        super()._start()
        self.steps = deque(maxlen=2 * self.window)
        self.last_cycle = -self.window

    def observe(self, n, before, decision, after, answer):
        super().observe(n, before, decision, after, answer)
        # The parent clears attempt state on a reset or level boundary.
        if decision.action_id and n in self.moves and after.state.name == 'NOT_FINISHED':
            self.steps.append((n, self.moves[n].key, before.latest_frame.copy()))
        else:
            self.steps.clear()

    def review(self, board):
        original = super().review(board)
        if original:
            return original
        if self.count - max(self.last_cycle, self.last_review) < self.window:
            return None
        if board_key(board) in self.index:
            return None
        return repeated_changes(self.steps, board)

    def acknowledge(self, board):
        # A new question can never postpone a reminder the original V8 would
        # have shown. Only run this on the accepted action, never on requests.
        review = self.review(board)
        if review:
            if review['kind'] == 'partial cycle':
                self.last_cycle = self.count
            else:
                self.last_review = self.count
