"""Check saved trajectories offline or run one isolated variant of the original layered harness.

    python -m research.level_brief_v1.alternative_runs check
    python -m research.level_brief_v1.alternative_runs play GAME --send

Fresh games use the public game IDs in the checked-in baseline and local game
files. Checking or restoring recorded play also requires the corresponding
scorecard replay manifests and local events.jsonl files.

For a paired experiment use --card 1 (or 2) --level N --actions K. Both
arms restore the history up to the first cue on that level. Use --from-opening
to play the entire level with K fresh actions including resets. Add
--through-level M to share that allowance across levels N through M, without
restoring any additional moves between levels. Add --control
for the unmodified policy. Only play --send can call a model.
"""
import argparse
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
import hashlib
import json
from pathlib import Path
import time

import numpy as np

from research.claude_arc_v1 import audit, policy, run
from research.level_brief_v1 import alternatives, experiments, interactions, learning, review, whole_games as W


def card(number):
    suffix = '' if number == 1 else '_second_run'
    record = json.loads((W.REPORT / 'data' / f'scorecard_replay_manifest{suffix}.json').read_text())
    if not record['every_action_matched']:
        raise ValueError('Expected a verified full replay')
    return record['expected']


def events(source):
    with (W.ROOT / source / 'events.jsonl').open('rb') as stream:
        for line in stream:
            yield json.loads(line)


def scan(row, stop_level=None):
    """Evaluate cues before each decision. Only dispatched replies may nominate prior observations."""
    memory = None
    answer = {}
    n = start = completed = 0
    cues = []
    current = recalled = None
    for event in events(row['source']):
        kind = event['kind']
        if kind == 'configuration':
            memory = alternatives.Alternatives(event['config']['history_limit'])
            observations = interactions.InteractionMemory(memory.window)
        if kind == 'model_returned':
            # A retry replaces the preceding proposal. Only read the last
            # reply when its corresponding action was acknowledged.
            answer = event['content']
        if kind == 'model_entered' and observations.cue and recalled is not observations.cue:
            recalled = observations.cue
            level = completed + 1
            cues.append(dict(level=level, move=n-start+1, after=n, kind='interaction', facts=recalled))
            if stop_level == level:
                return cues
        if kind == 'model_entered' and memory.cue and current is not memory.cue:
            current = memory.cue
            level = completed + 1
            cues.append(dict(level=level, move=n-start+1, after=n, kind=current.kind,
                             facts=current.facts.copy()))
            if stop_level == level:
                return cues
        if kind != 'transition':
            continue
        n += 1
        a, b = event['before'], event['after']
        if event['transition_id'] != f't{n}' or event['game_id'] != row['game']:
            raise ValueError('Mismatched trajectory')
        advanced = b['levels_completed'] > a['levels_completed']
        if advanced:
            start = n
            completed = b['levels_completed']
            if stop_level and completed >= stop_level:
                break
        step_args = (n, np.asarray(a['frames'][-1], dtype=np.uint8), event['action'],
                     [np.asarray(f, dtype=np.uint8) for f in b['frames']], b['state'], advanced)
        memory.observe(*step_args)
        observations.observe(*step_args, json.loads(answer) if answer and event['action']['action_id'] else {})
        answer = {}
        if n == row['actions']:
            break
    if stop_level:
        raise ValueError('No decision with an alternative on this level')
    if n != row['actions'] or completed != row['levels_completed']:
        raise ValueError('Truncated or inconsistent trajectory')
    return cues


def check():
    for number in (1, 2):
        levels = clears = actions = affected = affected_clears = 0
        for row in card(number):
            cues = scan(row)
            hits = {c['level'] for c in cues}
            if hits:
                print(json.dumps(dict(card=number, game=row['game'], cues=cues)), flush=True)
            affected += len(hits)
            affected_clears += sum(i <= row['levels_completed'] for i in hits)
            levels += sum(v > 0 for v in row['level_actions'])
            clears += row['levels_completed']
            actions += row['actions']
        print(json.dumps(dict(card=number, actions=actions, levels=levels, clears=clears,
                              affected=affected, affected_clears=affected_clears)), flush=True)


def step(event):
    after = event['after']
    return (event['action'], after['state'], after['levels_completed'], after['available_actions'],
            after['win_levels'], after['full_reset'], len(after['frames']), after['frames'][-1])


def prefix(source, count):
    """Only read replies belonging to the restored prefix, excluding the decision being tested."""
    replies, steps = [], []
    if count:
        for event in events(source):
            if event['kind'] == 'model_entered':
                request = event['request']
            elif event['kind'] == 'model_returned':
                replies.append((request, event['content'], event['metadata'], event.get('elapsed_seconds')))
            elif event['kind'] == 'transition':
                steps.append(step(event))
                if len(steps) == count:
                    break
        if len(steps) != count:
            raise ValueError('Missing prefix')
    return replies, steps


def opening(row, level):
    if not 1 <= level <= min(len(row['level_actions']), row['levels_completed'] + 1):
        raise ValueError('Level was never reached on this card')
    return dict(opening_level=level, after=sum(row['level_actions'][:level-1]))


class Trial(W.Continued):
    """Before going live verify every saved request, action and playable board."""

    def __init__(self, config, row, dest, cue, control, real):
        self.cue, self.dest, self.control = cue, dest, control
        replies, self.steps = prefix(row['source'], cue['after']) if cue else ([], [])
        if cue and 'opening_level' in cue:
            level = cue['opening_level']
            completed = [s[2] for s in self.steps]
            if level == 1:
                if completed:
                    raise ValueError('The first level must start from a fresh game')
            elif not completed or completed[-1] != level-1 or level-1 in completed[:-1]:
                raise ValueError('Prefix does not end at the requested level opening')
        super().__init__(config, replies, real)
        self.verified = not cue

    def complete(self, request, **kwargs):
        if not self.saved and not self.verified:
            if [step(e) for e in events(self.dest) if e['kind'] == 'transition'] != self.steps:
                raise W.NotTheSameRequest('Mismatch in restored actions or playable boards')
            body = json.loads(request['messages'][1]['content'])
            evidence = body['evidence']
            if self.control:
                matches = not {'alternative', 'interaction'}.intersection(evidence)
            elif self.cue.get('kind') == 'interaction':
                actual = dict(evidence.get('interaction', {}))
                actual.pop('rules_written_just_after', None)
                matches = actual == json.loads(json.dumps(self.cue['facts']))
            else:
                expected = None if 'opening_level' in self.cue else dict(kind=self.cue['kind'], **self.cue['facts'])
                matches = evidence.get('alternative') == json.loads(json.dumps(expected))
            if not matches:
                raise W.NotTheSameRequest('Unexpected evidence on first fresh turn')
            self.verified = True
        return super().complete(request, **kwargs)


@contextmanager
def variant(budget, restore=0):
    """Use in a dedicated runner process, like the other isolated policy experiments."""
    original = run.Policy
    if original is not alternatives.Policy:
        raise RuntimeError('Start with the original layered policy')

    # ClaudeCodeBackend looks up this factory on construction. Continuations
    # construct it lazily, only after verifying the saved requests and boards.
    # Scope both the policy and its schema to the dedicated variant run.
    original_schema = policy.response_schema

    def scoped_schema(stage, config=None):
        if config is budget.config and stage == config.stage:
            return learning.reply_schema(config)
        return original_schema(stage, config)

    class RestoredPolicy(learning.LearningPolicy):
        @property
        def rule_limit(self):
            if len(self.history) < restore:
                return original.rule_limit.fget(self)
            return super().rule_limit

        def parse(self, *args, **kwargs):
            # Scored prefixes used the base contract. Preserve their exact rule
            # numbering and edits while recording the outcomes for new play.
            if len(self.history) < restore:
                return original.parse(self, *args, **kwargs)
            return super().parse(*args, **kwargs)

        def request(self, *args, **kwargs):
            # Keep learning from the entire prefix, but reproduce the scored
            # requests even when an earlier level would also have had a cue.
            if len(self.history) < restore:
                return original.request(self, *args, **kwargs)
            return super().request(*args, **kwargs)

    try:
        run.Policy = partial(RestoredPolicy, budget=budget)
        policy.response_schema = scoped_schema
        yield
    finally:
        policy.response_schema = original_schema
        run.Policy = original


def play(args):
    fresh = not args.level or (args.from_opening and args.level == 1)
    rows = json.loads(W.BASELINE.read_text())['expected'] if fresh else card(args.card)
    matches = [r for r in rows if args.game in (r['game'], r['game'].split('-')[0])]
    if len(matches) != 1:
        raise ValueError('Expected one public game')
    row, cue = matches[0], None
    game = row['game']
    cap = W.CAPS[game.split('-')[0]]
    if args.from_opening:
        cue = opening(row, args.level)
    elif args.level:
        cue = scan(row, args.level)[-1]
    start = cue['after'] if cue else 0
    if args.from_opening and args.actions:
        cap = start + args.actions
    elif args.actions:
        cap = min(cap, start + args.actions)
    last = getattr(args, 'through_level', None) or args.level
    if last and last > len(row['level_actions']):
        raise ValueError('Requested final level is outside this game')
    cfg = replace(W.settings(game, cap), stop_after_levels=last or 0)
    arm = 'control' if args.control else 'alternatives'
    span = str(args.level) if last == args.level else f'{args.level}-{last}'
    suffix = f'-L{span}-opening' if args.from_opening else ''
    name = f'{arm}-{game.split("-")[0]}{suffix}-{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}'
    folder = W.L.RUNS / name
    budget = W.Budget(cfg)
    with nullcontext() if args.control else variant(budget, start):
        model = W.ClaudeCodeBackend(cfg, budget)
        backend = Trial(cfg, row, folder, cue, args.control, model)
        evidence = run.Evidence(folder)
        files = (Path(__file__), Path(alternatives.__file__), Path(interactions.__file__),
                 Path(experiments.__file__), Path(learning.__file__), Path(review.__file__),
                 Path(learning.rule_checks.__file__))
        hashes = {**W.code_hashes(), **{str(p.relative_to(W.ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in files}}
        evidence.write('source_bindings', arm=arm, restored=start, source=row['source'] if start else None,
                       card=args.card, level=args.level, through_level=last,
                       from_opening=args.from_opening, action_allowance=cap-start,
                       code_sha256=hashes)
        print(json.dumps(dict(run=name, restored=start, action_allowance=cap-start)), flush=True)
        result = run.evaluate(cfg, backend, W.L.LocalGame(game), evidence)
    audit.audit(folder)
    print(json.dumps(dict(run=name, restored=start, games=result['games'], problems=result['problems'])))
    if result['problems'] or not backend.verified:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('check')
    p = commands.add_parser('play')
    p.add_argument('game')
    p.add_argument('--card', type=int, default=1, choices=(1, 2))
    p.add_argument('--control', action='store_true')
    p.add_argument('--level', type=int)
    p.add_argument('--through-level', type=int,
                   help='Last level in a continuous trial sharing one --actions allowance.')
    p.add_argument('--actions', type=int)
    p.add_argument('--from-opening', action='store_true',
                   help='Restore only prior levels. Count --actions from the first move on --level.')
    p.add_argument('--send', action='store_true', required=True)
    args = parser.parse_args()
    if args.command == 'check':
        check()
    else:
        if any(v is not None and v < 1 for v in (args.actions, args.level)):
            parser.error('Level and actions must be positive')
        if args.from_opening and not (args.level and args.actions):
            parser.error('--from-opening requires --level and --actions')
        if args.through_level is not None and (not args.from_opening or args.through_level < args.level):
            parser.error('--through-level requires --from-opening and must be at least --level')
        play(args)


if __name__ == '__main__':
    main()
