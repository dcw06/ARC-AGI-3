"""Scripted model for isolated V8 tests. The player build excludes this fixture."""
import json

from agent.e1_policy import CompletionResult
from research.level_brief_v1.whole_games import Budget
from tests.test_claude_arc_v1_attempt_plan import fill


class Script:
    last_record = {'outcome': 'script'}

    def __init__(self, cfg, actions):
        self.config, self.budget = cfg, Budget(cfg)
        self.actions = iter(actions)
        self.turns = []

    def complete(self, request):
        self.budget.settle(self.budget.reserve(), 0, 0)
        body = json.loads(request['messages'][1]['content'])
        self.turns.append(body)
        key = next(self.actions)
        reply = fill(body, 6 if isinstance(key, tuple) else key)
        if isinstance(key, tuple):
            reply['action']['action_data'] = dict(x=key[0], y=key[1])
        return CompletionResult(json.dumps(reply), 0, 0, 0)
