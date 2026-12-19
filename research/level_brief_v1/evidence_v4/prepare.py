"""Assemble the opt-in case comparison policy on top of the isolated V3 build."""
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
from research.level_brief_v1.evidence_v3 import prepare as previous


def build(*, with_history=False):
    tree = previous.build(with_history=with_history)
    dest = tree.with_name(tree.name.replace('evidence-v3-', 'evidence-v4-'))
    tree.rename(dest)
    subprocess.run(['git', 'apply', '--whitespace=error', str(HERE/'variant.patch')],
                   cwd=dest, check=True, env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(dest.parent)})
    policy = dest / previous.POLICY
    shutil.copyfile(HERE/'rule_cases.py', policy/'rule_cases.py')
    files = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(policy.glob('*.py'))}
    (dest/'build.json').write_text(json.dumps(dict(base=previous.BASE, files=files), indent=2)+'\n')
    return dest


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-history', action='store_true')
    print(build(**vars(parser.parse_args())))
