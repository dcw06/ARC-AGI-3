"""Compare reminder timing on fixed histories. No new model decisions or scores."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'research/level_brief_v1/evidence_v8'))
from prepare import build

SOURCES = ('', '_second_run', '_16rules_wa30_win_20261218', '_v5_snapshot_20261220')


def load_observation(o):
    # Both memories take the last frames and use the others for motion summaries.
    frames = [np.asarray(a, np.uint8) for a in o['frames']]
    return SimpleNamespace(latest_frame=frames[-1], frames=frames, levels_completed=o['levels_completed'],
                           state=SimpleNamespace(name=o['state']))


def compare(card, row, window):
    from research.level_brief_v1.cycles import CycleRecall
    from research.level_brief_v1.recall import Recall
    original, variant = Recall(window), CycleRecall(window)
    levels = defaultdict(Counter)
    digest = sha256()
    previous = answer = None
    n = 0
    with (ROOT / row['source'] / 'events.jsonl').open('rb') as stream:
        for line in stream:
            digest.update(line)
            if b'"kind":"model_returned"' in line:
                # Only decode the final answer. Earlier retries can be malformed.
                answer = json.loads(line)['content']
            if b'"kind":"transition"' not in line:
                continue
            e = json.loads(line)
            n += 1
            assert e['game_id'] == row['game'] and e['transition_id'] == f't{n}'
            assert previous is None or previous == e['before']['observation_sha256']
            previous = e['after']['observation_sha256']
            a, b = (load_observation(e[k]) for k in ('before', 'after'))
            action = SimpleNamespace(**e['action'])
            c = levels[a.levels_completed+1]
            c['actions'] += 1
            proposal = {}
            if action.action_id:
                proposal = json.loads(answer) if isinstance(answer, str) else answer
                assert proposal['action'] == e['action']
                c['decisions'] += 1
                old = original.review(a.latest_frame)
                new = variant.review(a.latest_frame)
                if old:
                    assert new == old
                    original.last_review = original.count
                    if old['kind'] != 'level completed':
                        c['original'] += 1
                        c.setdefault('first_original', c['decisions'])
                elif new:
                    assert new['kind'] == 'partial cycle'
                    c['added'] += 1
                    c.setdefault('first_added', c['decisions'])
                variant.acknowledge(a.latest_frame)
            for memory in (original, variant):
                memory.observe(n, a, action, b, proposal)
            answer = None
            if n == row['actions']:
                break
    assert n == row['actions'] and b.levels_completed == row['levels_completed']
    assert all(c['actions'] == row['level_actions'][l-1] for l, c in levels.items())
    return digest.hexdigest(), [dict(card=card, game=row['game'][:4], level=l,
                                    cleared=l <= row['levels_completed'], **c) for l, c in levels.items()]


def report(rows):
    per_game = defaultdict(Counter)
    for r in rows:
        per_game[r['game']].update({k: r.get(k, 0) for k in ('decisions', 'original', 'added')})
    totals = sum(per_game.values(), Counter())
    totals['games_with_additions'] = sum(c['added'] > 0 for c in per_game.values())
    totals['levels_with_additions'] = sum('first_added' in r for r in rows)
    totals['levels_newly_reached'] = sum('first_added' in r and not r.get('original') for r in rows)
    for label, cleared in [('cleared', True), ('unfinished', False)]:
        # Same exposure for both categories. These are descriptive associations.
        eligible = [r for r in rows if r['cleared'] == cleared and r['decisions'] >= 100]
        totals[label + '_first_100'] = dict(
            levels=len(eligible), original=sum(r.get('first_original', 101) <= 100 for r in eligible),
            variant=sum(min(r.get('first_original', 101), r.get('first_added', 101)) <= 100 for r in eligible))
    return totals


def main():
    if not __debug__:
        raise RuntimeError('Audit requires assertions')
    tree = build(cycles=True)
    sys.path.insert(0, str(tree))
    from research.level_brief_v1 import whole_games as W
    manifest = (tree / 'build.json').read_bytes()
    verified = json.loads((HERE / 'results.json').read_bytes())
    assert W.ROOT == tree and json.loads(manifest) == verified['build']
    rows, cards = [], []
    for card, suffix in enumerate(SOURCES, 1):
        source = HERE.parents[1] / 'data' / f'scorecard_replay_manifest{suffix}.json'
        plan = json.loads(source.read_bytes())
        assert plan['every_action_matched'] and len(plan['expected']) == 25
        digests, group = {}, []
        for row in plan['expected']:
            digest, levels = compare(card, row, W.settings(row['game'], row['actions']).history_limit)
            digests[row['game']] = digest
            group.extend(levels)
        totals = report(group)
        if card <= 2:
            full = verified['cards'][card-1]
            assert digests == {g['game']: g['digest'] for g in full['runs']}
            assert totals['original'] + totals['added'] == full['totals']['checks']
            assert totals['added'] == full['totals'].get('partial cycle', 0)
        rows.extend(group)
        cards.append(dict(source=source.name, digests=digests, totals=totals))
        print(card, totals, flush=True)
    fields = ['card', 'game', 'level', 'cleared', 'actions', 'decisions',
              'original', 'added', 'first_original', 'first_added']
    with (HERE / 'comparison.csv').open('w', newline='') as out:
        writer = csv.DictWriter(out, fields, restval=0, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    result = dict(build_sha256=sha256(manifest).hexdigest(), cards=cards, combined=report(rows))
    (HERE / 'comparison.json').write_text(json.dumps(result, indent=2) + '\n')
    print(result['combined'])


if __name__ == '__main__':
    main()
