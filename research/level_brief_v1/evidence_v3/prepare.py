"""Build the opt-in harness in a new directory from the recorded 16-rule checkout."""
from hashlib import sha256
from pathlib import Path
import argparse
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = '04fad64b77874fb8b4be7400ce74eda937c7a2c0'
POLICY = Path('research/level_brief_v1')
CAPS = Path('reports/baseline_continue_v1/action_caps_human.json')
RESULTS = Path('reports/level_brief_v1/local_16rules_20261217/results.json')


def unpack(dest):
    # Only the runner uses the cap file. No solutions or replay steps go to the player.
    files = [str(POLICY), 'research/claude_arc_v1', 'research/action_waste_v1',
             'config/claude_arc_v1.opus55_competition.json', str(CAPS),
             'reports/baseline_continue_v1/data/scorecard_replay_manifest_3.json']
    raw = subprocess.check_output(['git', 'archive', BASE, *files], cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(dest, filter='data')
    results = json.loads(subprocess.check_output(['git', 'show', f'{BASE}:{RESULTS}'], cwd=ROOT))
    limits = {g['game'].split('-')[0]: g['action_cap'] for g in results['games']}
    config = json.loads((dest / CAPS).read_bytes())
    for game in config['games']:
        game['action_cap'] = limits[game['game']]
    (dest / CAPS).write_text(json.dumps(config, indent=2)+'\n')
    for relative in ('agent', 'reports/runs', 'environment_files', '.cache/local_games'):
        link = dest / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(ROOT / relative, target_is_directory=True)


def build(*, with_history=False):
    cache = ROOT / '.cache/alternatives'
    cache.mkdir(parents=True, exist_ok=True)
    tree = Path(tempfile.mkdtemp(dir=cache, prefix='evidence-v3-'))
    unpack(tree)
    if with_history:
        for path in ('.cache/claude_arc_runs', 'reports/level_brief_v1/data'):
            link = tree / path
            link.parent.mkdir(exist_ok=True, parents=True)
            link.symlink_to(ROOT / path, target_is_directory=True)
    subprocess.run(['git', 'apply', '--whitespace=error', str(HERE / 'variant.patch')],
                   check=True, cwd=tree, env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(cache)})
    shutil.copyfile(HERE / 'evidence.py', tree / POLICY / 'evidence.py')
    summary = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted((tree / POLICY).glob('*.py'))}
    (tree / 'build.json').write_text(json.dumps(dict(base=BASE, files=summary), indent=2)+'\n')
    return tree


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--with-history', action='store_true', help='Link local logs for restored-prefix checks')
    print(build(with_history=cli.parse_args().with_history))
