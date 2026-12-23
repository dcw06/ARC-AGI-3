"""Replay the two November archives as fixed inputs. No model, engine or network."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
from arcengine import GameState

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'research/level_brief_v1/evidence_v8'))
from prepare import build


def replay(job, *, cycles=False, shadow=False):
    tree, card, row = job
    sys.path[:0] = [str(tree), str(ROOT)]
    from agent.action import ActionDecision
    from agent.state import Observation
    from research.level_brief_v1 import v8, whole_games as W
    from research.level_brief_v1.recall import Recall

    assert W.ROOT == tree and Path(v8.__file__).is_relative_to(tree)
    game = row['game']
    cfg = replace(W.settings(game, W.CAPS[game[:4]]), time_guard=True)
    if shadow:
        from research.level_brief_v1.delegation import Player
        agent = Player(cfg, mode='shadow')
    else:
        agent = v8.Player(cfg)
    if cycles:
        original = Recall(cfg.history_limit)
    levels = defaultdict(Counter)
    digest = sha256()
    rejected = []
    old = reply = last = None
    with (ROOT / row['source'] / 'events.jsonl').open('rb') as f:
        for line in f:
            digest.update(line)
            if b'"kind":"model_entered"' in line:
                old = json.loads(line)['request']['messages'][1]['content']
                reply = None
            elif b'"kind":"model_returned"' in line:
                reply = json.loads(line)['content']
            elif b'"kind":"model_failed_retrying"' in line:
                error = json.loads(line)['error']
                if error.startswith('at most 12 rules are kept'):
                    assert reply
                    rejected.append(reply)
            elif b'"kind":"transition"' in line:
                event = json.loads(line)
                i = len(agent.history)
                assert event['game_id'] == game and event['transition_id'] == f't{i+1}'
                before, after = [
                    Observation(o['game_id'], tuple(np.asarray(b, np.uint8) for b in o['frames']),
                                GameState[o['state']], o['levels_completed'], o['win_levels'],
                                'audit', tuple(o['available_actions']), o['full_reset'])
                    for o in (event['before'], event['after'])]
                assert before.canonical_hash == event['before']['observation_sha256']
                assert last is None or before.canonical_hash == last
                last = after.canonical_hash
                assert last == event['after']['observation_sha256']
                level = before.levels_completed + 1
                counts = levels[level]
                counts['actions'] += 1
                review = None
                if event['action']['action_id'] == 0:
                    assert not rejected
                    decision = ActionDecision(0, {}, source='controller_level_reset')
                    answer = dict(action=event['action'], hypotheses=list(agent.hypotheses))
                    counts['resets'] += 1
                else:
                    assert reply and old
                    request = agent.request(before)
                    msg = request['messages'][1]['content']
                    assert sum(len(m['content']) for m in request['messages']) // 2 <= cfg.max_input_tokens
                    ev = json.loads(msg)['evidence']
                    if shadow:
                        assert agent.followup(before) is None and agent.plan is None
                        counts['suggestions'] += int('possible_sequence' in ev)
                    assert ev['rules'] == json.loads(old)['evidence']['rules']
                    assert len(ev['rules']) <= 12
                    for frame in [ev['current'], *(r[s] for r in ev['history'] for s in ('before','after') if s in r)]:
                        assert 'game_id' not in frame and 'observation_sha256' not in frame
                    counts['decisions'] += 1
                    counts['old_chars'] += len(old)
                    counts['new_chars'] += len(msg)
                    if review := ev['memory'].get('review'):
                        counts[review['kind']] += 1
                        if review['kind'] != 'level completed':
                            counts['checks'] += 1
                            if not counts['first_check']:
                                counts['first_check'] = counts['actions']
                        for v in review.values():
                            if isinstance(v, dict) and 'at' in v:
                                assert 1 <= int(v['at'][1:]) <= i
                    # Test each refusal separately. Never commit a counterfactual answer.
                    for text in rejected:
                        counts['capacity_refusals'] += 1
                        try:
                            alt, _ = agent.parse(text, before)
                        except ValueError:
                            counts['still_invalid'] += 1
                        else:
                            counts['accepted_in_isolation'] += 1
                            counts['different_input'] += int((alt.action_id, dict(alt.action_data)) !=
                                (event['action']['action_id'], event['action']['action_data']))
                    rejected.clear()
                    decision, answer = agent.parse(reply, before)
                if cycles:
                    if decision.action_id:
                        earlier = original.review(before.latest_frame)
                        if earlier:
                            expected = dict(earlier, question=v8.QUESTIONS[earlier['kind']])
                            assert review == json.loads(json.dumps(expected))
                            original.last_review = original.count
                            counts['preserved_reviews'] += 1
                        elif review:
                            assert review['kind'] == 'partial cycle'
                            assert review['through'] == f't{i}'
                            if not counts['first_cycle_decision']:
                                counts['first_cycle_decision'] = counts['decisions']
                    original.observe(i+1, before, decision, after, answer)
                actual = agent.observe(before, decision, after, answer)
                assert event['action'] == actual['action'] and event['transition_id'] == actual['transition_id']
                old = reply = None
                if len(agent.history) == row['actions']:
                    break
    assert len(agent.history) == row['actions'] and after.levels_completed == row['levels_completed']
    assert all(c['actions'] == row['level_actions'][l-1] for l,c in levels.items())
    rows = [dict(card=card, game=game[:4], level=l, cleared=l <= row['levels_completed'], **c)
            for l,c in levels.items()]
    return dict(game=game, digest=digest.hexdigest(), levels=rows)


def main():
    if not __debug__:
        raise RuntimeError('Verification requires assertions')
    from functools import partial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cycles', action='store_true', help='Verify the extension alongside V8')
    parser.add_argument('--shadow', action='store_true', help='Check single-action compatibility in a delegation build')
    args = parser.parse_args()
    cycles = args.cycles
    tree = build(cycles=cycles, delegation='shadow' if args.shadow else None)
    output = HERE / 'cycles' if cycles else HERE
    if args.shadow:
        output = HERE / 'delegation' / ('shadow-cycles' if cycles else 'shadow')
        output.mkdir(parents=True, exist_ok=True)
    if cycles:
        archived = json.loads((HERE / 'results.json').read_bytes())
        output.mkdir(exist_ok=True)
    result = dict(build=json.loads((tree / 'build.json').read_bytes()), cards=[])
    all_rows = []
    with ProcessPoolExecutor(max_workers=3) as pool:
        for card, suffix in enumerate(('', '_second_run'), 1):
            source = HERE.parent / 'data' / f'scorecard_replay_manifest{suffix}.json'
            manifest = json.loads(source.read_bytes())
            assert manifest['every_action_matched'] and len(manifest['expected']) == 25
            jobs = [(tree, card, r) for r in sorted(manifest['expected'], key=lambda r: -r['actions'])]
            games = []
            for game in pool.map(partial(replay, cycles=cycles, shadow=args.shadow), jobs):
                games.append(game)
                print(card, game['game'], len(game['levels']), flush=True)
            rows = [r for g in games for r in g['levels']]
            all_rows.extend(rows)
            metrics = set().union(*(r.keys() for r in rows)) - {'game','card','level','cleared','first_check'}
            counts = {k: sum(r.get(k, 0) for r in rows) for k in sorted(metrics)}
            counts['cleared'] = sum(r['cleared'] for r in rows)
            counts['unfinished'] = len(rows) - counts['cleared']
            if cycles:
                old = archived['cards'][card-1]
                assert {g['game']: g['digest'] for g in games} == {g['game']: g['digest'] for g in old['runs']}
                for k in ('actions', 'decisions', 'capacity_refusals', 'accepted_in_isolation',
                          'different_input', 'level completed', 'reconsider', 'previous loss',
                          'reset', 'return', 'different outcomes'):
                    assert counts.get(k, 0) == old['totals'].get(k, 0), k
                assert counts['preserved_reviews'] == old['totals']['checks'] + old['totals']['level completed']
                assert counts['checks'] == old['totals']['checks'] + counts.get('partial cycle', 0)
                counts.pop('first_cycle_decision', None)
            for cleared, name in [(True,'cleared'),(False,'unfinished')]:
                counts[name+'_with_checks'] = sum(bool(r.get('checks')) for r in rows if r['cleared']==cleared)
            result['cards'].append(dict(source=source.name, scorecard=manifest['scorecard_url'],
                                        totals=counts, runs=games))
            print(counts, flush=True)
    columns = ['card','game','level','cleared','actions','resets','decisions','checks','first_check']
    columns += sorted(set().union(*(r.keys() for r in all_rows))-set(columns))
    with (output / 'levels.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns, restval=0, lineterminator='\n')
        writer.writeheader()
        writer.writerows(all_rows)
    (output / 'results.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
