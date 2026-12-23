"""Prospective action forecasts on archived plays. No API or simulator calls.

Only the first archived choice and the history preceding it can nominate a plan.
Following choices are labels for scoring. A disagreement hands the recorded
choice back to the ordinary first-action path. No alternative action is played.
"""
from collections import Counter
import csv
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
CAPS = (2, 3, 5, 7, 10)
LIMIT = max(CAPS)
PLAYING = 'NOT_FINISHED'


def board(frame):
    a = np.asarray(frame, dtype=np.uint8)
    return a.shape, a.tobytes()


def menu(obs):
    return tuple(sorted(obs['available_actions']))


def action(value):
    return value['action_id'], json.dumps(value['action_data'], sort_keys=True)


@dataclass(frozen=True)
class Step:
    start: tuple  # final visible frame and available actions
    key: tuple    # input including coordinates
    end: tuple
    motion: tuple  # intermediate boards in order
    status: str = PLAYING


def patch(step):
    """Observed edit in coordinates relative to its top left cell, including old values."""
    (shape, a), (other, b) = step.start[0], step.end[0]
    if (shape != other or a == b or step.motion or step.status != PLAYING
            or step.start[1] != step.end[1]):
        return None
    left, right = (np.frombuffer(f, np.uint8).reshape(shape) for f in (a, b))
    y, x = np.nonzero(left != right)
    pos = np.array([y.min(), x.min()])
    return pos, np.stack([y-pos[0], x-pos[1], left[y, x], right[y, x]])


def translate(previous, start, key):
    """Repeat a moving edit seen twice. Forecast all steps up front."""
    if len(previous) < 2 or key[0] == 6 or key[0] not in start[1]:
        return ()
    a, b = previous[-2:]
    if a.key != key or b.key != key or a.end != b.start or b.end != start:
        return ()
    p, q = patch(a), patch(b)
    if not p or not q or not np.array_equal(p[1], q[1]):
        return ()
    shift = q[0] - p[0]
    if not shift.any():
        return ()
    dy, dx, old, new = q[1]
    (shape, raw), actions = start
    grid = np.frombuffer(raw, np.uint8).reshape(shape).copy()
    plan = []
    for i in range(1, LIMIT+1):
        top, left = q[0] + shift*i
        y, x = top+dy, left+dx
        if (top < 0 or left < 0 or y.max() >= shape[0] or x.max() >= shape[1]
                or not np.array_equal(grid[y, x], old)):
            break
        grid[y, x] = new
        end = (board(grid), actions)
        plan.append(Step(start, key, end, ()))
        start = end
    return tuple(plan) if len(plan) > 1 else ()


class History:
    """Recorded suffix from a prior matching state in this level, including earlier attempts."""
    def __init__(self):
        self.log = []
        self.latest = {}
        self.conflicts = set()
        self.prior = Counter()
        self.attempt = []
        self.streak = 0

    def replay(self, start, key):
        ix = self.latest.get((start, key))
        if ix is None:
            return ()
        seen, plan = {start}, []
        for step in self.log[ix:ix+LIMIT]:
            if (step.status != PLAYING or step.end in seen or step.key[0] not in step.start[1]
                    or (step.start, step.key) in self.conflicts):
                break
            seen.add(step.end)
            plan.append(step)
        return tuple(plan) if len(plan) > 1 else ()

    def remember(self, step, counts):
        if step.key[0]:
            address = (step.start, step.key)
            if address in self.latest:
                old = self.log[self.latest[address]]
                counts['revisited_input'] += 1
                if address not in self.conflicts:
                    for n in (1, 2, 3, 5, 10):
                        if self.prior[address] >= n:
                            counts[f'consistent_{n}'] += 1
                            counts[f'broken_{n}'] += int(step != old)
                if step != old:
                    self.conflicts.add(address)
                    counts['different_observation'] += 1
                if step.end != old.end or step.status != old.status:
                    counts['different_ending'] += 1
            self.latest[address] = len(self.log)
            self.prior[address] += 1
        self.log.append(step)
        if step.status == PLAYING:
            same = self.attempt and self.attempt[-1].key == step.key
            self.streak = self.streak+1 if same else 1
            self.attempt.append(step)
        else:
            self.attempt.clear()
            self.streak = 0


class Forecast:
    def __init__(self, cap):
        self.cap = cap
        self.pending = ()
        self.c = Counter()

    def choose(self, start, key, proposals):
        # At this point the forecast for a follow-up is already frozen. The
        # historical player supplies a label, never permission to continue.
        if self.pending:
            assert start == self.pending[0].start
            if self.pending[0].key == key:
                return 'follow'
            self.c['disagree'] += 1
            self.pending = ()
        if proposals:
            self.pending = proposals[:self.cap]
            self.c['offers'] += 1
            return 'first'
        return None

    def observe(self, kind, step, tokens, update):
        if not kind:
            return
        expected, *tail = self.pending
        assert expected.start == step.start and expected.key == step.key
        if kind == 'follow':
            self.c['same'] += 1
            self.c['reply_tokens'] += tokens
            self.c['memory_edits'] += int(update)
        if step != expected:
            self.c[kind+'_surprise'] += 1
            self.pending = ()
        else:
            self.pending = tuple(tail)
            if not tail:
                self.c['finished'] += 1


def usage(event):
    u = event['metadata']['usage']
    return sum(u.get(k, 0) or 0 for k in (
        'input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens'))


def audit(row, digest):
    h = History()
    counts = Counter()
    trials = {(name, cap): Forecast(cap) for name in ('replay', 'translate', 'either') for cap in CAPS}
    file_hash = sha256()
    prev = last = previous_hypotheses = None
    with (ROOT / row['source'] / 'events.jsonl').open('rb') as log:
        for line in log:
            file_hash.update(line)
            if b'"kind":"model_returned"' in line:
                last = json.loads(line)
                counts['replies'] += 1
                counts['tokens'] += usage(last)
            if b'"kind":"transition"' not in line:
                continue
            e = json.loads(line)
            counts['actions'] += 1
            assert e['game_id'] == row['game'] and e['transition_id'] == 't%d' % counts['actions']
            before = e['before']
            assert prev is None or before['observation_sha256'] == prev
            key = action(e['action'])
            start = board(before['frames'][-1]), menu(before)
            if key[0]:
                assert before['state'] == PLAYING and key[0] in start[1]
                response = json.loads(last['content']) if isinstance(last['content'], str) else last['content']
                assert response['action'] == e['action']
                counts['decisions'] += 1
                if h.streak:
                    for k in (1, 2, 3, 5, 7, 9):
                        if h.streak >= k:
                            counts[f'after_{k}'] += 1
                            counts[f'repeat_{k}'] += int(key == h.attempt[-1].key)
                updates = any(response.get(k) for k in ('rule_notes', 'thing_note', 'level_brief',
                                                        'no_effect_lesson', 'game_over_lesson'))
                replay = h.replay(start, key)
                shift = translate(h.attempt, start, key)
                options = {'replay': replay, 'translate': shift, 'either': replay or shift}
                chosen = {t: f.choose(start, key, options[t[0]]) for t, f in trials.items()}
            else:
                assert not any(f.pending for f in trials.values())

            # Only now reveal the result of the chosen input.
            after = e['after']
            prev = after['observation_sha256']
            end = board(after['frames'][-1]), menu(after)
            motion = tuple(board(a) for a in after['frames'][:-1])
            advance = after['levels_completed'] > before['levels_completed']
            status = 'reset' if not key[0] else ('clear' if advance else after['state'])
            s = Step(start, key, end, motion, status)
            if key[0]:
                if start[0] == end[0] and status == PLAYING:
                    counts['same_final'] += 1
                    counts['motion_then_return'] += int(any(b != start[0] for b in motion))
                for t, f in trials.items():
                    f.observe(chosen[t], s, usage(last), updates)
                # Descriptive labels only. Neither outcome enters the proposal or matching logic.
                if chosen['either', 10] == 'follow':
                    if before['levels_completed'] >= row['levels_completed']:
                        counts['matched_on_uncleared'] += 1
                    if response.get('hypotheses') != previous_hypotheses:
                        counts['matched_hypothesis_change'] += 1
                previous_hypotheses = response.get('hypotheses')
            h.remember(s, counts)
            if advance:
                h = History()
            last = None
            # The earlier cycles audit hashes the prefix through the last scored transition.
            if counts['actions'] == row['actions']:
                break
    assert counts['actions'] == row['actions'] and file_hash.hexdigest() == digest
    for (name, cap), f in trials.items():
        prefix = f'{name}_{cap}_'
        assert f.c['offers'] == (sum(f.c[k] for k in ('finished', 'disagree', 'first_surprise',
                                                     'follow_surprise')) + bool(f.pending))
        counts.update({prefix+k: v for k, v in f.c.items()})
        counts[prefix+'truncated'] = int(bool(f.pending))
    return counts


def main():
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    cards = json.loads((HERE.parent/'cycles/comparison.json').read_text())['cards']
    summary, rows = {}, []
    for i, card in enumerate(cards, 1):
        manifest = json.loads((HERE.parents[1]/'data'/card['source']).read_text())
        assert manifest['every_action_matched'] and len(manifest['expected']) == 25
        total = Counter()
        for row in manifest['expected']:
            stats = audit(row, card['digests'][row['game']])
            rows.append(dict(card=i, game=row['game'][:4], **stats))
            total.update(stats)
        assert total['decisions'] == card['totals']['decisions']
        summary[card['source']] = total
        print(i, total['decisions'], total['either_10_same'], total['either_10_disagree'], flush=True)
    fields = ['card', 'game', 'decisions', 'replies', 'tokens', 'same_final', 'motion_then_return',
              'revisited_input', 'different_ending', 'replay_10_same', 'translate_10_same',
              'either_10_offers', 'either_10_same', 'either_10_disagree', 'either_10_first_surprise',
              'either_10_follow_surprise', 'either_10_finished', 'either_10_reply_tokens',
              'either_10_memory_edits', 'matched_hypothesis_change', 'matched_on_uncleared']
    with (HERE/'by_game.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fields, restval=0, extrasaction='ignore', lineterminator='\n')
        w.writeheader()
        w.writerows(rows)
    summary['all'] = dict(sum(summary.values(), Counter()))
    (HERE/'results.json').write_text(json.dumps(summary, indent=2)+'\n')


if __name__ == '__main__':
    main()
