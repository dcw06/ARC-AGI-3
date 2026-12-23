"""Assemble V8 in isolation, using the original November caps and layered control."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from research.level_brief_v1.evidence_v3.prepare import BASE, CAPS, POLICY, unpack


def build(*, with_history=False, cycles=False, delegation=None, cap=None, compact=False):
    if delegation not in (None, 'shadow', 'execute'):
        raise ValueError('Unknown delegation mode')
    if cap is not None and (not delegation or type(cap) is not int or not 2 <= cap <= 10):
        raise ValueError('A delegation build accepts a cap from 2 to 10')
    if compact and delegation != 'execute':
        raise ValueError('Compact history requires execution')
    cache = ROOT / '.cache/alternatives'
    cache.mkdir(parents=True, exist_ok=True)
    arm = 'evidence-v8-cycles' if cycles else 'evidence-v8'
    options = {}
    if delegation:
        options['delegation'] = dict(mode=delegation, cap=cap or 3, compact=compact)
        arm += f'-{delegation}-{cap or 3}' + ('-compact' if compact else '')
    tree = Path(tempfile.mkdtemp(dir=cache, prefix=arm + '-'))
    unpack(tree)
    # unpack() substitutes December's extended allowances. Undo that for both arms.
    (tree / CAPS).write_bytes(subprocess.check_output(['git', 'show', f'{BASE}:{CAPS}'], cwd=ROOT))
    if with_history:
        for path in ('.cache/claude_arc_runs', 'reports/level_brief_v1/data'):
            link = tree / path
            link.parent.mkdir(exist_ok=True, parents=True)
            link.symlink_to(ROOT / path, target_is_directory=True)
    for name in ('v8.py', 'recall.py'):
        shutil.copyfile(HERE / name, tree / POLICY / name)
    patches = ['variant.patch']
    if cycles:
        shutil.copyfile(HERE / 'cycles.py', tree / POLICY / 'cycles.py')
        patches.append('cycles.patch')
    if delegation:
        shutil.copyfile(HERE / 'delegation.py', tree / POLICY / 'delegation.py')
        patches.append('delegation.patch')
    for patch in patches:
        subprocess.run(['git', 'apply', '--whitespace=error', str(HERE / patch)],
                       cwd=tree, check=True, env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(cache)})
    files = [p for p in sorted((tree / 'research').rglob('*.py'))]
    files.extend([tree / CAPS, tree / 'config/claude_arc_v1.opus55_competition.json'])
    hashes = {str(p.relative_to(tree)): sha256(p.read_bytes()).hexdigest() for p in files}
    (tree / 'build.json').write_text(json.dumps(dict(base=BASE, arm=arm, files=hashes, **options), indent=2) + '\n')
    return tree


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--cycles', action='store_true', help='Add evidence from repeated partial cycles')
    cli.add_argument('--delegation', choices=('shadow', 'execute'), help='Verify proposed steps or also execute them')
    cli.add_argument('--cap', type=int, help='Maximum plan length including the chosen input (default 3)')
    cli.add_argument('--compact', action='store_true', help='Trim redundant history grids after verified execution')
    cli.add_argument('--with-history', action='store_true', help='Link the two saved runs for prefix trials')
    print(build(**vars(cli.parse_args())))
