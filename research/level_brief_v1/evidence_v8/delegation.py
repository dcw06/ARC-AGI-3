"""Optional bounded V8 plans. All learned examples come from this player's acknowledged observations."""
from collections import defaultdict
from dataclasses import dataclass
import json

import numpy as np

from agent.action import ActionDecision
from . import v8
from .recall import delta

LOCAL = 'controller_delegate'
MODES = ('explore', 'investigate', 'execute', 'reconsider')


def schema(cfg, cap):
    result = v8.base.response_schema(cfg.stage, cfg)
    def obj(fields, optional=()):
        return dict(type='object', additionalProperties=False, properties=fields,
                    required=[k for k in fields if k not in optional])
    offset = dict(type='integer', minimum=-63, maximum=63)
    coord = dict(type='integer', minimum=0, maximum=63)
    step = obj(dict(t=dict(type='integer', minimum=1), dx=offset, dy=offset))
    result['properties']['delegate'] = obj(dict(
        mode=dict(enum=list(MODES)), intent=dict(type='string', minLength=1, maxLength=200),
        steps=dict(type='array', minItems=2, maxItems=cap, items=step),
        checkpoint=obj(dict(x=coord, y=coord, value=dict(type='integer', minimum=0, maximum=15))),
        expect_clear=dict(type='boolean')), ('expect_clear',))
    return json.dumps(result, separators=(',', ':'))


def require(condition, why):
    if not condition:
        raise ValueError(why)


def image(frame):
    a = np.asarray(frame)
    return a.shape, a.dtype.str, a.tobytes()


def array(key):
    shape, dtype, data = key
    return np.frombuffer(data, dtype=dtype).reshape(shape)


def state(obs):
    return image(obs.latest_frame), tuple(sorted(obs.available_actions)), obs.levels_completed


def key(decision):
    return (decision.action_id, *(decision.action_data[k] for k in ('x', 'y') if k in decision.action_data))


def action(k):
    return dict(action_id=k[0], action_data=dict(zip(('x', 'y'), k[1:])))


def reached(frame, goal):
    x, y = goal['x'], goal['y']
    return bool(y < frame.shape[0] and x < frame.shape[1] and frame[y, x] == goal['value'])


@dataclass(frozen=True)
class Step:
    start: tuple
    input: tuple
    end: tuple
    motion: tuple
    example: int

    @property
    def address(self):
        return self.start, self.input

    @property
    def effect(self):
        return self.end, self.motion


def edit(step):
    """Translation is allowed only for fully observed single-frame edits."""
    if step.motion:
        return None
    a, b = array(step.start[0]), array(step.end[0])
    y, x = np.nonzero(a != b)
    left, top = int(x.min()), int(y.min())
    relative = (step.input[1]-left, step.input[2]-top) if step.input[0] == 6 else ()
    signature = (step.input[0], relative, step.start[1], (y-top).tobytes(), (x-left).tobytes(),
                 a[y, x].tobytes(), b[y, x].tobytes())
    return signature, (left, top)


class Examples:
    """Evidence scoped to one attempt. A contradictory observation disqualifies its source."""
    def __init__(self):
        self.steps = {}
        self.outcomes = {}
        self.by_start = defaultdict(list)
        self.shapes = defaultdict(dict)
        self.blocked = set()
        self.failed = set()

    def record(self, step):
        old = self.outcomes.get(step.address)
        if old is not None and old != step.effect:
            self.blocked.add(step.address)
        self.outcomes[step.address] = step.effect
        if step.start[0] == step.end[0] or step.start[1:] != step.end[1:] or step.start[0][:2] != step.end[0][:2]:
            return
        self.steps[step.example] = step
        self.by_start[step.start].append(step.example)
        patch = edit(step)
        if patch:
            self.shapes[patch[0]][step.example] = patch[1]

    def support(self, signature):
        return {pos for t, pos in self.shapes[signature].items() if self.steps[t].address not in self.blocked}

    def predict(self, start, ref):
        require(type(ref) is dict and set(ref) == {'t', 'dx', 'dy'} and
                all(type(k) is int for k in ref.values()), 'invalid step')
        example = self.steps.get(ref['t'])
        dx, dy = ref['dx'], ref['dy']
        require(example and example.address not in self.blocked, 'missing or disputed example')
        require(start[1:] == example.start[1:] and start[0][:2] == example.start[0][:2] and
                example.input[0] in start[1], 'different context')
        if example.start == start and dx == dy == 0:
            return example
        patch = edit(example)
        require(patch and len(self.support(patch[0])) >= 2, 'need matching effects at distinct locations')
        a, b = array(example.start[0]), array(example.end[0])
        out = array(start[0]).copy()
        h, w = out.shape
        require(-w < dx < w and -h < dy < h and abs(dx) <= 63 and abs(dy) <= 63, 'invalid offset')
        y, x = np.nonzero(a != b)
        u, v = x + dx, y + dy
        require(u.min() >= 0 and v.min() >= 0 and u.max() < w and v.max() < h, 'outside board')
        require(np.array_equal(out[v, u], a[y, x]), 'required cells changed')
        out[v, u] = b[y, x]
        k = example.input
        if k[0] == 6:
            k = (6, k[1]+dx, k[2]+dy)
            require(0 <= k[1] < min(w, 64) and 0 <= k[2] < min(h, 64), 'invalid click')
        s = Step(start, k, (image(out), *start[1:]), (), ref['t'])
        require(s.address not in self.blocked and self.outcomes.get(s.address, s.effect) == s.effect,
                'conflicting evidence')
        return s

    def forecast(self, start, refs):
        path, seen = [], {start}
        for ref in refs:
            s = self.predict(start, ref)
            require(s.end not in seen, 'returns to an earlier state')
            seen.add(s.end)
            path.append(s)
            start = s.end
        return tuple(path)

    def suggest(self, start, n, cap):
        """Show one possible sequence. An example alone never authorizes dispatch."""
        candidates = []
        if self.by_start.get(start):
            t = self.by_start[start][-1]
            candidates.append([dict(t=i, dx=0, dy=0) for i in range(t, min(n+1, t+cap))])
        if n in self.steps and n-1 in self.steps and self.steps[n].end == start:
            a, b = (edit(self.steps[i]) for i in (n-1, n))
            if a and b and a[0] == b[0]:
                dx, dy = (right-left for left, right in zip(a[1], b[1]))
                candidates.append([dict(t=n, dx=dx*i, dy=dy*i) for i in range(1, cap+1)])
        for refs in candidates:
            path, seen = [], {start}
            for ref in refs:
                try:
                    s = self.predict(path[-1].end if path else start, ref)
                except ValueError:
                    break
                if s.end in seen:
                    break
                seen.add(s.end)
                path.append(s)
            if len(path) >= 2:
                # A suggested checkpoint must first hold on the final move.
                final = array(path[-1].end[0])
                changed = np.logical_and.reduce([final != array(s.start[0]) for s in path])
                if not changed.any():
                    continue
                y, x = map(int, np.argwhere(changed)[0])
                goal = dict(x=x, y=y, value=int(final[y, x]))
                if Plan(n+1, dict(checkpoint=goal), tuple(path)).identity in self.failed:
                    continue
                return dict(steps=refs[:len(path)], inputs=[list(s.input) for s in path],
                            example_final_cell=goal)


@dataclass
class Plan:
    first: int
    request: dict
    path: tuple
    done: int = 0

    @property
    def checkpoint(self):
        return self.request['checkpoint']

    @property
    def identity(self):
        return (self.path[0].start, tuple(s.input for s in self.path),
                tuple(self.checkpoint[k] for k in ('x', 'y', 'value')))


def compile_plan(memory, start, selected, proposal, cap, first):
    fields = {'intent', 'mode', 'steps', 'checkpoint'}
    require(type(proposal) is dict and fields <= set(proposal) <= fields | {'expect_clear'},
            'invalid delegation fields')
    goal, steps, intent = (proposal[k] for k in ('checkpoint', 'steps', 'intent'))
    require(type(intent) is str and intent.strip() and len(intent) <= 200 and proposal['mode'] in MODES and
            type(proposal.get('expect_clear', False)) is bool, 'invalid intent')
    require(type(steps) is list and 2 <= len(steps) <= cap, 'outside plan length limit')
    h, w = start[0][0]
    require(type(goal) is dict and set(goal) == {'x', 'y', 'value'} and
            all(type(i) is int for i in goal.values()) and 0 <= goal['x'] < min(w, 64)
            and 0 <= goal['y'] < min(h, 64) and 0 <= goal['value'] <= 15, 'invalid checkpoint')
    path = memory.forecast(start, steps)
    require(path[0].input == selected, 'first action disagrees')
    require(not any(reached(array(s.start[0]), goal) for s in path)
            and reached(array(path[-1].end[0]), goal), 'checkpoint must first hold at plan end')
    plan = Plan(first, proposal, path)
    require(plan.identity not in memory.failed, 'repeated failed checkpoint')
    return plan


class Player(v8.Player):
    def __init__(self, config, *, mode, cap=3, compact=False):
        super().__init__(config)
        require(mode in ('shadow', 'execute') and type(cap) is int and 2 <= cap <= 10, 'invalid plan settings')
        require(not compact or mode == 'execute', 'compact history requires execution')
        self.mode, self.cap, self.compact_history = mode, cap, compact
        self.examples = Examples()
        self.plan = self.report = None

    def request(self, observation, *args, **kwargs):
        req = super().request(observation, *args, **kwargs)
        if not self.late() or observation.state.name != 'NOT_FINISHED':
            return req
        msg = req['messages'][1]
        body = json.loads(msg['content'])
        ev = body['evidence']
        if self.report:
            ev['last_delegation'] = self.report
            if self.compact_history and self.report['stop'] == 'checkpoint' and not ev['memory'].get('review'):
                for row in ev.get('history', []):
                    if (int(row['transition_id'][1:]) >= self.report['first'] and
                            isinstance(row['after'].get('final_frame'), list)):
                        row['after']['final_frame'] = 'verified step, see changed_cells and current board'
        if self.plan is None:
            offer = self.examples.suggest(state(observation), len(self.history), self.cap)
            if offer:
                ev['possible_sequence'] = offer
            body['output_contract']['delegate'] = (
                f'Optional, omit for one action. Authorize 2–{self.cap} steps including your action. '
                'Give mode (explore/investigate/execute/reconsider), intent and steps [{t,dx,dy}]. '
                'Reuse input and observed changes of transition t (integer this attempt), offset in cells '
                '(also offsets a click). Exact replay or a translated edit seen at two locations only. '
                'Give checkpoint {x,y,value} first reached on the last step, decimal palette value. '
                'Set expect_clear true only if that should clear this level.')
            body['procedure'].append(
                'Consider a sequence only when its effects and purpose are clear. Check any suggestion yourself. '
                'Keep unknown interactions to one move. Stop on any surprise. Recheck the objective if a '
                'predicted consequence was absent.')
        msg['content'] = json.dumps(body, separators=(',', ':'), allow_nan=False)
        return req

    def parse(self, text, observation, recovery=None):
        if not self.late():
            return super().parse(text, observation, recovery)
        raw = v8.base.strict_json(text)
        if not isinstance(raw, dict) or 'delegate' not in raw:
            return super().parse(text, observation, recovery)
        # The independent first decision must pass the unmodified V8 parser.
        proposal = raw.pop('delegate')
        decision, reply = super().parse(json.dumps(raw), observation, recovery)
        return decision, dict(reply, delegate=proposal)

    def barrier(self, obs):
        if obs.state.name != 'NOT_FINISHED' or obs.full_reset:
            return 'boundary'
        if self.recall.review(obs.latest_frame):
            return 'review'
        if self.idle_state()[1] or self.lesson_due() or self.brief_state(obs)[1]:
            return 'lesson due'
        if len(self.history) >= self.config.max_actions_per_game:
            return 'budget'
        s = self.plan.path[self.plan.done]
        if state(obs) != s.start or s.input[0] not in obs.available_actions:
            return 'prerequisite changed'
        if s.address in self.examples.blocked:
            return 'disputed'
        if reached(obs.latest_frame, self.plan.checkpoint):
            return 'checkpoint'
        return None

    def followup(self, obs):
        """Run before a model request. Only observe() advances the plan."""
        if not self.plan:
            return None
        reason = self.barrier(obs)
        if reason:
            self.report = dict(first=self.plan.first, stop=reason, done=self.plan.done)
            self.plan = None
            return None
        if self.mode == 'shadow':
            return None
        k = self.plan.path[self.plan.done].input
        a = action(k)
        return (ActionDecision(k[0], a['action_data'], source=LOCAL),
                dict(action=a, hypotheses=list(self.hypotheses)))

    def verify(self, actual, after, boundary):
        p = self.plan
        expect = p.path[p.done]
        cleared = after.levels_completed > actual.start[2] or after.state.name == 'WIN'
        report = dict(first=p.first, mode=p.request['mode'], intent=p.request['intent'],
                      done=p.done, length=len(p.path), example=expect.example, checkpoint=p.checkpoint,
                      expected=action(expect.input), strategic='untested', tactical='pending')
        if actual.input != expect.input:
            return dict(report, stop='different decision', mechanical='untested')
        p.done += 1
        report['done'] = p.done
        if boundary:
            return dict(report, stop=boundary, mechanical='unobservable', tactical='unobservable',
                        strategic='cleared' if cleared else 'untested')
        hit = reached(after.latest_frame, p.checkpoint)
        last = p.done == len(p.path)
        if hit:
            report['tactical'] = 'reached'
            if p.request.get('expect_clear'):
                report['strategic'] = 'expected clear absent'
                self.examples.failed.add(p.identity)
        elif last:
            report['tactical'] = 'missed'
            self.examples.failed.add(p.identity)
        if actual.effect != expect.effect or actual.start != expect.start:
            self.examples.blocked.add(actual.address)
            return dict(report, mechanical='mismatch', stop='unexpected observation',
                        difference=delta(array(expect.end[0]), after.latest_frame),
                        motion_changed=actual.motion != expect.motion,
                        actions_changed=actual.end[1] != expect.end[1])
        report['mechanical'] = 'matched'
        if hit:
            reason = 'missing consequence' if p.request.get('expect_clear') else 'checkpoint'
        elif last:
            reason = 'checkpoint missed'
        else:
            reason = self.barrier(after)
        return dict(report, stop=reason)

    def observe(self, before, decision, after, answer):
        active = self.late()
        start = state(before)
        n = len(self.history)+1
        info = dict(local=decision.source == LOCAL)
        if active and decision.action_id and decision.source != 'controller_resume' and 'delegate' in answer:
            try:
                require(self.plan is None, 'earlier forecast pending')
                self.plan = compile_plan(self.examples, start, key(decision), answer['delegate'], self.cap, n)
                info['accepted'] = True
            except ValueError as exc:
                info['declined'] = str(exc)
        # No per-step model notes on a local action. The original observation, ledger,
        # history and review hooks still run once for every acknowledged transition.
        event = super().observe(before, decision, after, {k:v for k,v in answer.items() if k != 'delegate'})
        if not active:
            return event
        actual = Step(start, key(decision), state(after), tuple(image(f) for f in after.frames[:-1]), n)
        boundary = None
        if not decision.action_id or decision.source == 'controller_resume' or after.full_reset:
            boundary = 'reset or restore'
        elif after.levels_completed != before.levels_completed:
            boundary = 'level change'
        elif after.state.name != 'NOT_FINISHED':
            boundary = after.state.name
        if self.plan:
            result = self.verify(actual, after, boundary)
            info.update(result)
            self.report = result if result['stop'] else None
            if self.report:
                self.plan = None
        elif decision.action_id:
            self.report = dict(stop=info['declined']) if 'declined' in info else None
        if boundary:
            self.examples = Examples()
            self.plan = None
        else:
            self.examples.record(actual)
        event['delegation'] = info
        return event
