"""Summarize fresh actions, calls and proposed plans in one V8 trial per folder."""
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path


def summarize(events):
    counts, stops, declines = Counter(), Counter(), Counter()
    n = restored = 0
    arm, settings = None, None
    for e in events:
        kind = e['kind']
        if kind == 'delegation_settings':
            settings = {k: e[k] for k in ('mode', 'cap', 'compact')}
        elif kind == 'source_bindings':
            arm, restored = e['arm'], e['restored']
        elif kind == 'transition':
            n += 1
            if n <= restored:
                continue
            if not e['action']['action_id']:
                counts['resets'] += 1
                continue
            d = e.get('delegation', {})
            counts['moves'] += 1
            counts['clears'] += int(e['observed']['level_increased'])
            counts['local_moves'] += int(d.get('local', False))
            counts['accepted'] += int(d.get('accepted', False))
            if d.get('declined'):
                declines[d['declined']] += 1
            if d.get('stop'):
                stops[d['stop']] += 1
            if d.get('first', n) < n:
                counts['followups_checked'] += 1
                counts['same_input'] += int(d['stop'] != 'different decision')
                counts['same_input_and_effect'] += int(d['mechanical'] == 'matched')
            counts['missing_consequences'] += int(d.get('strategic') == 'expected clear absent')
        elif n >= restored:
            if kind == 'model_entered':
                counts['calls'] += 1
                if e.get('attempt', 0):
                    counts['retries'] += 1
                else:
                    body = json.loads(e['request']['messages'][1]['content'])
                    counts['suggestions'] += int('possible_sequence' in body['evidence'])
            elif kind == 'model_returned':
                counts['replies'] += 1
                u = (e.get('metadata') or {}).get('usage')
                if u:
                    counts['reported_tokens'] += sum(u.get(k) or 0 for k in (
                        'input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens'))
                else:
                    counts['unmetered_replies'] += 1
    if arm is None:
        raise ValueError('Expected a V8 trial with source bindings')
    counts['calls_without_reply'] = counts['calls'] - counts['replies']
    counts['truncated_plans'] = counts['accepted'] - sum(stops.values())
    return dict(arm=arm, settings=settings, restored=restored, fresh=dict(counts),
                moves_per_call=round(counts['moves']/counts['calls'], 3) if counts['calls'] else None,
                declined=dict(declines), stops=dict(stops))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('folders', nargs='+', type=Path)
    for folder in parser.parse_args().folders:
        with (folder/'events.jsonl').open() as stream:
            print(json.dumps(dict(run=folder.name, **summarize(map(json.loads, stream))), indent=2))
