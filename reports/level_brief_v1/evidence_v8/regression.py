"""Check the original controller and its switches in an isolated V8 build."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'research/level_brief_v1/evidence_v8'))
from prepare import build


def main():
    portable = '--portable' in sys.argv
    tree = build(cycles='--cycles' in sys.argv, delegation='execute' if '--execute' in sys.argv else None)
    sys.path[:0] = [str(tree), str(ROOT)]
    from research.claude_arc_v1 import policy
    if not Path(policy.__file__).is_relative_to(tree):
        raise RuntimeError('Expected the isolated controller')
    suites = [
        'tests.test_claude_arc_v1_recovery',
        'tests.test_claude_arc_v1_attempt_plan',
    ]
    if not portable:
        # These additional local suites also require the separate choice experiment.
        suites.extend(['tests.test_claude_arc_v1_game_over_choice',
                       'tests.test_claude_arc_v1_progress_reflection'])
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromNames(suites))
    if not result.wasSuccessful() or any(
            not portable or 'November 6 run' not in reason for _, reason in result.skipped):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
