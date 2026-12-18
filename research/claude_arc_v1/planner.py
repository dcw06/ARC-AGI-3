"""Checkable movement rules, short plans made from them, and step bars (config.plan_ahead, config.revisit_bars).

The agent writes how a piece moves in a form the controller can check ("mechanic"): the colours the piece is drawn
in, one of its cells, the colours it may move onto, and for each action the shift it makes. The controller follows
the piece through every board of the level, checks each move against every earlier action where it applies, and
shows how often its prediction came true. Once the moves a route needs have held and never failed, the agent may
name a cell and the controller searches the shortest sequence of those moves that brings the piece onto it, sends
it one action at a time, and stops the moment the board is not what the moves say.

A step bar is a line of cells that change once each, in order, as actions are taken: a counter, a timer, a budget.
`Bars` finds one also when it never ticks alone (the estimate of recovery.CounterMask needs that), so that boards
which differ only in a bar count as one board, and so that a route can be compared with what the bar has left.

Nothing here knows a game. A piece, its colours, its moves and its target are whatever the agent says they are.
"""
from collections import deque

import numpy as np

MECHANICS_KEPT = 3        # pieces whose moves are kept
MOVES_PER_PIECE = 6
PIECE_CELLS = 400         # a connected group larger than this is not followed as a piece
RELIABLE_HELD = 3         # a move may be planned with once it has held this often on the level and never failed
PLAN_STEPS = 8            # most actions of a route sent before the agent's next turn
SEARCH_LIMIT = 4096       # positions a route search may visit
FAILURES_SHOWN = 3
BAR_CELLS, BAR_TICKS = 4, 3     # a bar: this many cells in a line changed once each, at this many different actions


def colours_of(text):
    """'9c' -> {9, 12}; None when it is not a string of hex digits."""
    try:
        return frozenset(int(c, 16) for c in text) if text else None
    except (TypeError, ValueError):
        return None


def groups(frame, colours):
    """The connected groups (4-neighbour) of cells whose colour is in `colours`, as frozensets of (x, y)."""
    frame = np.asarray(frame)
    mask = np.isin(frame, list(colours))
    seen = np.zeros(mask.shape, dtype=bool)
    out = []
    height, width = mask.shape
    for y, x in zip(*np.nonzero(mask)):
        if seen[y, x]:
            continue
        seen[y, x] = True
        queue, cells = deque([(int(x), int(y))]), []
        while queue:
            cx, cy = queue.popleft()
            cells.append((cx, cy))
            for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                if 0 <= nx < width and 0 <= ny < height and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((nx, ny))
        out.append(frozenset(cells))
    return out


def group_at(frame, colours, at):
    """The group of `colours` that holds the cell `at`, or None."""
    for cells in groups(frame, colours):
        if tuple(at) in cells:
            return cells if len(cells) <= PIECE_CELLS else None
    return None


def corner(cells):
    return min(x for x, _ in cells), min(y for _, y in cells)


def shape(cells):
    x0, y0 = corner(cells)
    return frozenset((x - x0, y - y0) for x, y in cells)


def box(cells):
    xs, ys = [x for x, _ in cells], [y for _, y in cells]
    return [min(xs), min(ys), max(xs), max(ys)]


def shifted(cells, by):
    return frozenset((x + by[0], y + by[1]) for x, y in cells)


def follow(cells, colours, frame):
    """Where the piece `cells` is on `frame`: the group of the same shape nearest to where it was, or None when no
    group has that shape (it changed shape, merged with something of its colours, or is gone)."""
    if cells is None:
        return None
    want, (x0, y0) = shape(cells), corner(cells)
    best = None
    for group in groups(frame, colours):
        if len(group) == len(cells) and shape(group) == want:
            gx, gy = corner(group)
            distance = abs(gx - x0) + abs(gy - y0)
            if best is None or distance < best[0]:
                best = (distance, group)
    return best[1] if best else None


def predicted(cells, by, onto, frame):
    """Where a move says the piece is after it: shifted when every cell it would enter is on the board and of a
    colour in `onto`, where it was otherwise. Returns (cells, moved)."""
    frame = np.asarray(frame)
    height, width = frame.shape
    target = shifted(cells, by)
    for x, y in target - cells:
        if not (0 <= x < width and 0 <= y < height) or int(frame[y, x]) not in onto:
            return cells, False
    return target, True


class Bars:
    """Lines of cells that change once each, in order, as actions are taken (see the module text). Kept for a level;
    an attempt's counts begin again at a restart, the bars found stay."""

    def __init__(self):
        self.level()

    def level(self):
        self.count = self.first = self.was = self.now = None
        self.clock = 0
        self.segments = []                  # {'axis', 'line', 'lo', 'hi', 'full', 'spent'}
        self.barred = set()                 # (axis, line) whose bar turned out to be a thing: never a bar again

    def restart(self):
        if self.count is not None:
            self.count[:] = 0
            self.first[:] = 0

    def update(self, before, after):
        """Learn from one ordinary action (not a restart; the game went on before and after it)."""
        before, after = np.asarray(before), np.asarray(after)
        if before.ndim != 2 or before.shape != after.shape:
            return
        if self.count is None or self.count.shape != before.shape:
            self.count = np.zeros(before.shape, dtype=np.int32)
            self.first = np.zeros(before.shape, dtype=np.int32)
            self.was = np.zeros(before.shape, dtype=np.int16)
            self.now = np.zeros(before.shape, dtype=np.int16)
            self.segments = []
        diff = before != after
        if not diff.any():
            return
        self.clock += 1
        for s in list(self.segments):
            where = (slice(s['line'], s['line'] + 1), slice(s['lo'], s['hi'] + 1)) if s['axis'] == 0 else \
                (slice(s['lo'], s['hi'] + 1), slice(s['line'], s['line'] + 1))
            changed = diff[where]
            if not changed.any():
                continue
            refilled = changed & (before[where] == s['spent']) & (after[where] == s['full'])
            ticked = changed & (before[where] == s['full']) & (after[where] == s['spent']) & (self.count[where] == 0)
            if (changed & ~refilled & ~ticked).any():
                # cells of the line took another colour, or were spent twice in one attempt: a thing, not a bar
                self.barred.add((s['axis'], s['line']))
                self.segments.remove(s)
                continue
            if refilled.any():
                # a refill, of any size (recorded play has small ones): those cells can be used again, and are not
                # counted as a change of this attempt. A line of one colour that grows and shrinks is kept as a bar
                # too: the two cannot be told apart from the boards
                self.count[where][refilled] = 0
                diff = diff.copy()
                diff[where] &= ~refilled
        self.count[diff] += 1
        new = diff & (self.count == 1)
        self.first[new] = self.clock
        self.was[new] = before[new]
        self.now[new] = after[new]
        self._find(after)

    def _find(self, frame):
        once = self.count == 1
        for axis in (0, 1):
            cells, first, was, now, board = ((once, self.first, self.was, self.now, frame) if axis == 0 else
                                             (once.T, self.first.T, self.was.T, self.now.T, frame.T))
            for line in range(cells.shape[0]):
                if (axis, line) in self.barred or any(s['axis'] == axis and s['line'] == line for s in self.segments):
                    continue
                n = cells.shape[1]
                i = 0
                while i < n:
                    if not cells[line, i]:
                        i += 1
                        continue
                    j = i
                    while (j + 1 < n and cells[line, j + 1] and was[line, j + 1] == was[line, i]
                           and now[line, j + 1] == now[line, i]):
                        j += 1
                    times = first[line, i:j + 1]
                    steps = np.diff(times)
                    if (j - i + 1 >= BAR_CELLS and len(set(times.tolist())) >= BAR_TICKS
                            and ((steps >= 0).all() or (steps <= 0).all())):
                        full, spent = int(was[line, i]), int(now[line, i])
                        lo, hi = i, j
                        while lo > 0 and self._of_the_bar(axis, line, lo - 1, int(board[line, lo - 1]), full, spent):
                            lo -= 1
                        while hi + 1 < n and self._of_the_bar(axis, line, hi + 1, int(board[line, hi + 1]), full, spent):
                            hi += 1
                        self.segments.append({'axis': axis, 'line': line, 'lo': lo, 'hi': hi, 'full': full, 'spent': spent})
                    i = j + 1

    def _of_the_bar(self, axis, line, other, colour, full, spent):
        """A cell next to a run of ticks belongs to the bar when it is unspent and has not changed in this attempt
        (a tick still to come) or is spent and changed once (a tick seen): the spent colour alone may be the
        background's."""
        count = int(self.count[line, other] if axis == 0 else self.count[other, line])
        return (colour == full and count == 0) or (colour == spent and count == 1)

    def mask(self, shape_):
        mask = np.zeros(shape_, dtype=bool)
        for s in self.segments:
            if s['axis'] == 0 and s['line'] < shape_[0]:
                mask[s['line'], s['lo']:s['hi'] + 1] = True
            elif s['axis'] == 1 and s['line'] < shape_[1]:
                mask[s['lo']:s['hi'] + 1, s['line']] = True
        return mask

    def left(self, frame):
        """Cells of the bars still of their unspent colour on `frame`, or None when no bar is known."""
        frame = np.asarray(frame)
        if not self.segments or frame.ndim != 2:
            return None
        total = 0
        for s in self.segments:
            cells = frame[s['line'], s['lo']:s['hi'] + 1] if s['axis'] == 0 else frame[s['lo']:s['hi'] + 1, s['line']]
            total += int((cells == s['full']).sum())
        return total

    def boxes(self):
        return [[s['lo'], s['line'], s['hi'], s['line']] if s['axis'] == 0 else [s['line'], s['lo'], s['line'], s['hi']]
                for s in self.segments]


class Planner:
    """The boards of the current level, the agent's mechanics checked against them, and the plan being sent."""

    def __init__(self, bars):
        self.bars = bars            # the policy's (it learns them; see Policy.observe)
        self.mechanics = []         # {'colours', 'onto', 'moves': [{'action', 'shift'}], 'written_at', 'cells': {board index: cells or None}}
        self.boards, self.steps = [], []   # boards of the level; steps[i] = (action id, transition id, checkable) from board i to i + 1
        self.queue = []             # the actions of the route still to send
        self.plan = None            # the plan being sent or the last one, as the agent is told about it
        self.told_on = None         # the turn on which the agent is shown how self.plan went (that turn only)

    # ---- the level's boards --------------------------------------------------------------------------------------
    def record(self, before, action_id, after, tid, ordinary, level_increased):
        """One action of the game. `ordinary`: not a restart, and the game went on before and after it."""
        if level_increased:
            self.boards, self.steps = [], []
            for mechanic in self.mechanics:
                mechanic['cells'] = {}      # anchored again on the new level's first board (see anchor)
            return
        after = np.asarray(after)
        if after.ndim != 2 or np.asarray(before).shape != after.shape:
            return
        if not self.boards:
            self.boards.append(np.array(before))
        self.boards.append(np.array(after))
        self.steps.append((action_id, tid, bool(ordinary)))
        last = len(self.boards) - 1
        for mechanic in self.mechanics:
            mechanic['cells'][last] = follow(mechanic['cells'].get(last - 1), mechanic['colours'], after)

    def anchor(self, frame):
        """On a level's first board a mechanic kept from the level before is tied to the one group of its shape."""
        for mechanic in self.mechanics:
            if mechanic['cells'] or mechanic.get('shape') is None:
                continue
            same = [g for g in groups(frame, mechanic['colours']) if shape(g) == mechanic['shape']]
            mechanic['cells'] = {len(self.boards) - 1 if self.boards else 0: same[0] if len(same) == 1 else None}

    def current(self, frame):
        """The index of the board in front of the agent (the boards list is empty until the level's first action)."""
        if not self.boards:
            self.boards.append(np.array(frame))
        return len(self.boards) - 1

    # ---- mechanics -----------------------------------------------------------------------------------------------
    def read(self, value, frame, actions):
        """Validate a mechanic as the agent wrote it; returns the stored form or raises ValueError."""
        frame = np.asarray(frame)
        if not isinstance(value, dict) or set(value) != {'piece', 'onto', 'moves', 'replaces'}:
            raise ValueError('mechanic needs piece, onto, moves and replaces')
        piece = value['piece']
        if not isinstance(piece, dict) or set(piece) != {'colours', 'at'}:
            raise ValueError('mechanic.piece needs colours and at')
        colours, onto = colours_of(piece['colours']), colours_of(value['onto'])
        if not colours or not onto or colours & onto:
            raise ValueError('mechanic: piece.colours and onto are hex digits of colours, and no colour is in both')
        at = piece['at']
        if (not isinstance(at, list) or len(at) != 2 or any(type(n) is not int for n in at) or frame.ndim != 2
                or not (0 <= at[0] < frame.shape[1] and 0 <= at[1] < frame.shape[0])):
            raise ValueError('mechanic.piece.at must be [x, y], a cell on the board')
        cells = group_at(frame, colours, at)
        if cells is None:
            raise ValueError('mechanic.piece.at [%d, %d] is not a cell of a piece drawn in colours "%s" (that cell is '
                             'colour %x), or the connected group there is larger than %d cells'
                             % (at[0], at[1], piece['colours'], int(frame[at[1], at[0]]) & 15, PIECE_CELLS))
        moves = value['moves']
        if not isinstance(moves, list) or not 1 <= len(moves) <= MOVES_PER_PIECE:
            raise ValueError('mechanic.moves must list 1 to %d moves' % MOVES_PER_PIECE)
        seen = set()
        for move in moves:
            if (not isinstance(move, dict) or set(move) != {'action', 'shift'} or type(move['action']) is not int
                    or move['action'] not in actions or move['action'] in (0, 6) or move['action'] in seen
                    or not isinstance(move['shift'], list) or len(move['shift']) != 2
                    or any(type(n) is not int or abs(n) > 32 for n in move['shift']) or move['shift'] == [0, 0]):
                raise ValueError('each move needs action (one of the offered actions other than ACTION6, each once) and '
                                 'shift [dx, dy], whole cells, not [0, 0]')
            seen.add(move['action'])
        replaces = value['replaces']
        if type(replaces) is not int or not 0 <= replaces <= len(self.mechanics):
            raise ValueError('mechanic.replaces must be 0 or the number of a mechanic in evidence.mechanics')
        if not replaces and len(self.mechanics) >= MECHANICS_KEPT:
            raise ValueError('at most %d mechanics are kept: set replaces' % MECHANICS_KEPT)
        return {'colours': colours, 'onto': onto, 'colours_text': piece['colours'], 'onto_text': value['onto'],
                'moves': [{'action': m['action'], 'shift': list(m['shift'])} for m in moves],
                'shape': shape(cells), 'anchor': cells, 'replaces': replaces}

    def write(self, item, frame, where):
        """Keep a mechanic read on the current board, and follow its piece back through the level's boards."""
        index = self.current(frame)
        cells = {index: item.pop('anchor')}
        for i in range(index - 1, -1, -1):
            cells[i] = follow(cells[i + 1], item['colours'], self.boards[i])
            if cells[i] is None:
                break
        replaces = item.pop('replaces')
        item.update(cells=cells, written_at=where)
        if replaces:
            self.mechanics[replaces - 1] = item
        else:
            self.mechanics.append(item)

    def checked(self, mechanic):
        """Every move of a mechanic against every action of the level where it applies. Returns the rows shown to the
        agent and the actions that moved the piece with no move written for them."""
        rows = {m['action']: {'action': m['action'], 'shift': m['shift'], 'applied': 0, 'held': 0, 'held_with_a_shift': 0,
                              'failed': 0, 'failures': []} for m in mechanic['moves']}
        other = []
        for i, (action, tid, ordinary) in enumerate(self.steps):
            was, now = mechanic['cells'].get(i), mechanic['cells'].get(i + 1)
            if not ordinary or was is None or i + 1 not in mechanic['cells']:
                continue
            if action not in rows:
                if now is not None and now != was:
                    (x0, y0), (x1, y1) = corner(was), corner(now)
                    other.append({'transition_id': tid, 'action': action, 'piece_shifted': [x1 - x0, y1 - y0]})
                continue
            row = rows[action]
            if now is None:
                # the piece could not be followed past this action: neither held nor failed
                row['piece_not_followed_after'] = tid
                continue
            want, moved = predicted(was, row['shift'], mechanic['onto'], self.boards[i])
            row['applied'] += 1
            if now == want:
                row['held'] += 1
                row['held_with_a_shift'] += moved
                continue
            row['failed'] += 1
            if now == was:
                happened = 'the piece stayed where it was'
            else:
                (x0, y0), (x1, y1) = corner(was), corner(now)
                happened = 'the piece shifted by [%d, %d]' % (x1 - x0, y1 - y0)
            row['failures'].append({'transition_id': tid, 'piece_was_at': box(was),
                                    'predicted': 'shift by [%d, %d]' % tuple(row['shift']) if moved
                                    else 'stay: a cell it would enter was not of a colour in onto',
                                    'happened': happened})
        for row in rows.values():
            row['failures'] = row['failures'][-FAILURES_SHOWN:]
            row['reliable'] = row['held_with_a_shift'] >= RELIABLE_HELD and not row['failed']
            if not row['failures']:
                del row['failures']
        return list(rows.values()), other[-FAILURES_SHOWN:]

    def shown(self, frame):
        """evidence.mechanics: each mechanic with where its piece is now and how its moves have done."""
        index = self.current(frame)
        self.anchor(frame)
        out = []
        for number, mechanic in enumerate(self.mechanics, 1):
            cells = mechanic['cells'].get(index)
            moves, other = self.checked(mechanic)
            item = {'number': number, 'piece': {'colours': mechanic['colours_text'],
                                               'box_now': box(cells) if cells else 'not followed: write the mechanic again with piece.at',
                                               'cells': len(mechanic['shape'])},
                    'onto': mechanic['onto_text'], 'moves': moves, 'written_at': mechanic['written_at']}
            if other:
                item['piece_moved_with_no_move_written'] = other
            out.append(item)
        return out

    # ---- plans ---------------------------------------------------------------------------------------------------
    def route(self, mechanic, frame, to):
        """The shortest sequence of the mechanic's reliable moves that brings the piece onto the cell `to`, the
        board taken as it is now. Returns (actions, reached, positions visited): when the cell cannot be reached the
        route leads to the position nearest to it, and is empty when that is where the piece already is."""
        frame = np.asarray(frame)
        index = self.current(frame)
        start = mechanic['cells'].get(index)
        moves = [row for row in self.checked(mechanic)[0] if row['reliable']]
        if start is None or not moves:
            return [], False, 0
        free = np.array(frame)
        for x, y in start:
            free[y, x] = min(mechanic['onto'])      # what the piece leaves behind is taken as open
        tx, ty = to

        def distance(cells):
            return min(abs(x - tx) + abs(y - ty) for x, y in cells)
        seen = {corner(start): []}
        queue = deque([start])
        best = (distance(start), 0, [])
        while queue and len(seen) < SEARCH_LIMIT:
            cells = queue.popleft()
            path = seen[corner(cells)]
            for row in moves:
                target, moved = predicted(cells, row['shift'], mechanic['onto'], free)
                if not moved or corner(target) in seen:
                    continue
                seen[corner(target)] = path + [row['action']]
                d = distance(target)
                if d == 0:
                    return seen[corner(target)], True, len(seen)
                if (d, len(path) + 1) < best[:2]:
                    best = (d, len(path) + 1, seen[corner(target)])
                queue.append(target)
        return best[2], False, len(seen)

    def begin(self, asked, frame, where):
        """A plan the agent asked for on the current board. Sets the queue when a route is to be sent; returns the
        first action of it, or None when nothing of it is sent (self.plan then says why)."""
        mechanic = self.mechanics[asked['mechanic'] - 1]
        actions, reached, visited = self.route(mechanic, frame, asked['to'])
        index = self.current(frame)
        cells = mechanic['cells'].get(index)
        plan = {'asked_at': where, 'mechanic': asked['mechanic'], 'to': list(asked['to']), 'send': asked['send']}
        self.plan, self.told_on, self.queue = plan, None, []
        if cells is None:
            plan['not_sent'] = 'the piece of that mechanic is not followed on this board'
            return None
        if not any(row['reliable'] for row in self.checked(mechanic)[0]):
            plan['not_sent'] = ('no move of that mechanic is reliable yet: a move needs to have shifted the piece as '
                                'written %d times on this level and never failed' % RELIABLE_HELD)
            return None
        plan.update(route=['ACTION%d' % a for a in actions], route_length=len(actions),
                    reaches_the_cell=reached, positions_searched=visited)
        if not reached:
            plan['note'] = ('the reliable moves do not bring the piece onto that cell on the board as it is; the route '
                            'leads to the position nearest to it they do reach')
        left, cost = self.bars.left(frame), self.bar_cost(actions)
        if left is not None and cost is not None:
            plan.update(bar_cells_left=left, bar_cells_the_route_would_use=cost)
        if not actions:
            plan['not_sent'] = 'the piece is already as near to that cell as the reliable moves bring it'
            return None
        if not asked['send']:
            plan['not_sent'] = 'send was false: this is the route only'
            return None
        if left is not None and cost is not None and cost > left and not asked.get('although_bar_short'):
            plan['not_sent'] = ('the step bar would run out before the route ends; to send it all the same, ask again '
                                'with although_bar_short true')
            return None
        self.queue = list(actions[:PLAN_STEPS])
        plan.update(sent=0, mechanic_object=mechanic)
        return self.queue[0]

    def stepped(self, before, after, tid, state, level_increased, ignore=None):
        """After an action of the queue was sent (and recorded): keep going only while the board is what the moves
        say. `ignore`: cells left out when asking whether anything else changed (the step counter)."""
        plan, mechanic = self.plan, self.plan['mechanic_object']
        action = self.queue.pop(0)
        plan['sent'] += 1
        ended = None
        if level_increased:
            ended = 'the level was completed'
        elif state != 'NOT_FINISHED':
            ended = 'a %s' % state
        else:
            before, after = np.asarray(before), np.asarray(after)
            index = len(self.boards) - 1
            was, now = mechanic['cells'].get(index - 1), mechanic['cells'].get(index)
            shift = next(m['shift'] for m in mechanic['moves'] if m['action'] == action)
            want = predicted(was, shift, mechanic['onto'], before)[0] if was else None
            if now is None or now != want:
                ended = ('%s (ACTION%d) did not move the piece as its move says: %s' % (
                    tid, action, 'the piece changed shape or was gone' if now is None else
                    'it stayed where it was' if now == was else 'it is at %s' % box(now)))
            else:
                other = before != after
                other &= ~self.bars.mask(other.shape)
                if ignore is not None and ignore.shape == other.shape:
                    other &= ~ignore
                for x, y in was | now:
                    other[y, x] = False
                if other.any():
                    ys, xs = np.nonzero(other)
                    ended = ('%s (ACTION%d) moved the piece as its move says, and %d other cells changed, in the box %s'
                             % (tid, action, int(len(xs)), [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]))
                elif not self.queue:
                    ended = ('every action of the route was sent' if plan['sent'] == plan['route_length'] else
                             'the first %d actions of the route were sent: ask again to go on' % PLAN_STEPS)
        if ended:
            plan['ended'] = ended
            self.queue = []
        return ended

    def report(self, turn):
        """evidence.plan: the last plan, shown on the agent's first turn after it ended or was not sent (the same
        on every request of that turn, so that a reply sent back meets the request it answered)."""
        if self.plan is None or self.queue:
            return None
        if self.told_on is None:
            self.told_on = turn
        if self.told_on != turn:
            return None
        return {k: v for k, v in self.plan.items() if k != 'mechanic_object'}

    # ---- the step bars -------------------------------------------------------------------------------------------
    def bar_use(self):
        """action id -> [actions of it on this level that changed the board outside the bars, bar cells those spent],
        read from the level's boards with the bars as they are known now. A refill is not a use."""
        used = {}
        if not self.boards or not self.bars.segments:
            return used
        mask = self.bars.mask(self.boards[0].shape)
        for i, (action, _, ordinary) in enumerate(self.steps):
            if not ordinary or self.boards[i].shape != mask.shape:
                continue
            before, after = self.boards[i], self.boards[i + 1]
            if ((before != after) & ~mask).any():
                row = used.setdefault(action, [0, 0])
                row[0] += 1
                for s in self.bars.segments:
                    where = (s['line'], slice(s['lo'], s['hi'] + 1)) if s['axis'] == 0 else (slice(s['lo'], s['hi'] + 1), s['line'])
                    row[1] += int(((before[where] == s['full']) & (after[where] == s['spent'])).sum())
        return used

    def bar_cost(self, actions):
        """Bar cells a list of action ids is expected to use, or None when no bar is known or one of the actions has
        not yet been seen to change the board."""
        used, total = self.bar_use(), 0.0
        if not self.bars.segments:
            return None
        for action in actions:
            if action not in used:
                return None
            total += used[action][1] / used[action][0]
        return int(np.ceil(total))

    def bars_shown(self, frame):
        """evidence.step_bars, or None when no bar is known."""
        if not self.bars.segments:
            return None
        return {'boxes': self.bars.boxes(), 'cells_left': self.bars.left(frame),
                'cells_used_per_action_that_changed_the_board': {
                    'ACTION%d' % a: round(row[1] / row[0], 1) for a, row in sorted(self.bar_use().items())}}
