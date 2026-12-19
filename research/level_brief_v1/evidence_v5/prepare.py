"""Assemble the opt-in rule and repetition checks on top of the isolated V4 build."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from research.level_brief_v1.evidence_v4 import prepare as previous
from research.level_brief_v1.evidence_v3.prepare import BASE, POLICY


def build(*, with_history=False):
    tree = previous.build(with_history=with_history)
    dest = tree.with_name(tree.name.replace('evidence-v4-', 'evidence-v5-'))
    tree.rename(dest)
    subprocess.run(['git', 'apply', '--whitespace=error', str(HERE/'variant.patch')],
                   cwd=dest, check=True, env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(dest.parent)})
    policy = dest / POLICY
    shutil.copyfile(HERE/'decision_checks.py', policy/'decision_checks.py')
    files = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(policy.glob('*.py'))}
    (dest/'build.json').write_text(json.dumps(dict(base=BASE, files=files), indent=2)+'\n')
    return dest


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-history', action='store_true')
    print(build(**vars(parser.parse_args())))
