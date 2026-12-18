"""Fresh-memory, sequential controller. No launch or inference at import time."""
import hashlib
import json
import os
from pathlib import Path
import time
from contextlib import contextmanager

from agent.action import ActionDecision
from agent.framework_adapter import PreDispatchFailure
from .backends import DEADLINE, BudgetExceeded
from .transport import TransportFailure
from .policy import CYCLE_IDLE, FINAL_CHOICE_SCHEMA, Policy, lower_effort, observation_value
from . import recovery, resume


@contextmanager
def _commit_acknowledgement():
    """Keep a returned observation's event and counters coherent across real POSIX interrupts."""
    import signal
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM}) if hasattr(signal, 'pthread_sigmask') else None
    try:
        yield
    finally:
        if previous is not None:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)


class Evidence:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        os.chmod(self.folder, 0o700)
        self.path = self.folder / 'events.jsonl'
        self.stream = self.path.open('x', encoding='utf-8')
        os.chmod(self.path, 0o600)
        self.previous = '0' * 64
        self.sequence = 0

    def write(self, kind, **value):
        if {'sequence', 'previous_sha256', 'sha256'} & value.keys():
            raise ValueError('event payload uses a reserved chain field')
        self.sequence += 1
        body = {'sequence': self.sequence, 'previous_sha256': self.previous, 'kind': kind, **value}
        raw = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False)
        self.previous = hashlib.sha256(raw.encode()).hexdigest()
        self.stream.write(json.dumps({**body, 'sha256': self.previous}, separators=(',', ':'), allow_nan=False) + '\n')
        self.stream.flush()
        os.fsync(self.stream.fileno())

    def close(self):
        self.stream.close()


def fresh_look(config, backend, policy, evidence, game, index, before):
    """One fresh look (config.fresh_look_floor): the list of actions the model wrote, or an empty list when the
    call failed, was refused or held no usable list; play then goes on as it would have without the look. The
    call is sent once. An account that cannot serve further calls still ends the attempt, as on any turn."""
    request = policy.fresh_request(before)
    backend.budget.check()
    evidence.write('fresh_look_entered', game_id=game, action_index=index, look=policy.fresh_looks + 1, request=request)
    try:
        result = backend.complete(request, schema=json.dumps(policy.fresh_schema(), separators=(',', ':')),
                                  timeout=config.fresh_look_seconds)
        evidence.write('fresh_look_returned', game_id=game, content=result.content, metadata=backend.last_record,
                       elapsed_seconds=result.elapsed_seconds)
        value = policy.fresh_parse(result.content)
    except (BudgetExceeded, PermissionError):
        raise
    except Exception as exc:
        evidence.write('fresh_look_passed_over', game_id=game, action_index=index, error_type=type(exc).__name__,
                       error=str(exc)[:500], backend_record=backend.last_record)
        value = None
    policy.fresh_taken(value)
    return list(value['plan']) if value else []


def final_choice(config, backend, policy, evidence, game, observation, fatal, remaining, sleep):
    """A loss with no playable turn left still gets a note. Never dispatch from this call."""
    options = ({'schema': json.dumps(FINAL_CHOICE_SCHEMA, separators=(',', ':'))}
               if config.backend == 'claude_code' else {})
    rejection = None
    for attempt in range(1 + config.model_retries_per_action):
        if remaining() <= 0:
            raise TimeoutError('study deadline before final game_over_choice')
        backend.budget.check()
        request = policy.final_choice_request(observation, fatal, rejection)
        evidence.write('model_entered', game_id=game, action_index=len(policy.history), attempt=attempt,
                       purpose='game_over_choice', request=request)
        try:
            result = backend.complete(request, **options)
            evidence.write('model_returned', game_id=game, content=result.content, metadata=backend.last_record,
                           purpose='game_over_choice', elapsed_seconds=result.elapsed_seconds)
            choice = policy.parse_final_choice(result.content)
        except (ValueError, TransportFailure) as exc:
            if attempt == config.model_retries_per_action:
                raise
            evidence.write('model_failed_retrying', game_id=game, action_index=len(policy.history), attempt=attempt,
                           error_type=type(exc).__name__, error=str(exc)[:500], backend_record=backend.last_record)
            if isinstance(exc, TransportFailure):
                sleep(max(0, min(config.model_retry_backoff_seconds, remaining())))
            else:
                rejection = str(exc)
        else:
            evidence.write('game_over_choice', game_id=game, after=fatal, final=True, **choice)
            return


def evaluate(config, backend, adapter, evidence, *, now=time.monotonic, started_at=None, sleep=time.sleep,
             on_scorecard=None):
    if config.time_guard:
        # Before anything is opened: a request sent again after a lost reply names its effort to the backend.
        import inspect
        if 'effort' not in inspect.signature(backend.complete).parameters:
            raise ValueError('time_guard needs a backend whose complete() takes effort')
    start, rows, problems = now() if started_at is None else started_at, [], []
    card, close_result, selected = None, None, []
    def remaining():
        return config.run_seconds - config.cleanup_seconds - (now() - start)
    evidence.write('configuration', config=config.public())
    try:
        inventory = adapter.list_game_ids()
        if len(set(inventory)) != len(inventory) or not inventory:
            raise ValueError('invalid live game inventory')
        selected = list(inventory) if config.mode == 'competition' else []
        if config.mode == 'online':
            for requested in config.games:
                matches = [g for g in inventory if g == requested or g.split('-', 1)[0] == requested]
                if len(matches) != 1:
                    raise ValueError('requested game missing or ambiguous: ' + requested)
                if matches[0] in selected:
                    raise ValueError('duplicate resolved game')
                selected.append(matches[0])
        if remaining() <= 0:
            raise TimeoutError('study deadline before scorecard creation')
        evidence.write('inventory', games=list(inventory), selected=selected,
                       scoring_scope='all_available_environments' if config.mode == 'competition' else 'development')
        resumed = {}
        if config.resume_actions:
            # Read before any scorecard exists: a saved run that cannot be repeated must not open one.
            resumed = resume.load(config.resume_events, selected, config.resume_actions, config)
            evidence.write('resume_source', events_sha256=resume.file_sha256(config.resume_events),
                           actions_per_game=config.resume_actions)
        evidence.write('scorecard_open_entered')
        card = adapter.open_scorecard(tags=['claude-arc-v1', config.stage, config.mode])
        evidence.write('scorecard_open_acknowledged', card_id=card)
        if on_scorecard is not None:
            try:
                on_scorecard('https://arcprize.org/scorecards/' + card)
            except Exception:
                pass  # a display problem must never affect the run
        games_without_actions = 0
        for game in selected:
            if remaining() <= 0:
                problems.append('study_deadline')
                break
            backend.budget.check()  # do not consume a new environment when no model call can be admitted
            policy = Policy(config)  # deliberately fresh for each independent game
            row = {'game_id': game, 'actions_acknowledged': 0, 'actions_uncertain': 0,
                   'levels_completed': None, 'stop_reason': 'action_cap', 'same_action_unchanged_final_repeats': 0,
                   'prediction_scored': 0, 'prediction_correct': 0, 'prediction_abstained_or_unobservable': 0,
                   'final_state': None, 'last_dispatch_status': 'not_attempted'}
            # Register the attempted game before any operation that can be interrupted.
            # The same row is updated in place, never appended only on the success path.
            rows.append(row)
            client = None
            previous_action = None
            dispatch_pending = False
            model_stage = False
            replied = False
            try:
                evidence.write('make_entered', game_id=game)
                client = adapter.bootstrap(game)
                initial = client.observation.levels_completed
                row['levels_completed'] = 0
                row['final_state'] = client.observation.state.name
                evidence.write('initial_observation', game_id=game, observation=observation_value(client.observation))
                resets_used = 0
                if config.resets_per_game:
                    row['level_resets'] = 0
                # Recovery study state; all of it stays empty in the control.
                tracker = recovery.Tracker(client.observation.latest_frame) if config.recovery_on else None
                saved, replay = [], []
                listed = []     # what is left of the list a fresh look wrote (fresh_look)
                idle = 0        # actions of that list in a row that left the board as it was (fresh_look_cycles)
                if game in resumed:
                    if client.observation.canonical_hash != resumed[game]['initial_sha256']:
                        raise resume.Diverged('the first board differs from the saved run')
                    saved = list(resumed[game]['actions'])
                if tracker is not None or saved:
                    row.update(model_resets=0, recovery_checks=0, replayed_actions=0, resumed_actions=0)
                for index in range(config.max_actions_per_game):
                    state = client.observation.state.name
                    if state == 'WIN' or (state == 'GAME_OVER' and resets_used >= config.resets_per_game):
                        row['stop_reason'] = state.lower()
                        break
                    if remaining() <= 0:
                        row['stop_reason'] = 'study_deadline'
                        break
                    if config.stop_after_levels and row['levels_completed'] >= config.stop_after_levels:
                        row['stop_reason'] = 'level_target'
                        break
                    before = client.observation
                    expected = context = None   # saved observation hash to check; recovery facts for this turn
                    chosen_by_model = True
                    if config.fresh_look_on and state == 'NOT_FINISHED':
                        if not listed and policy.fresh_due(before):
                            listed, idle = fresh_look(config, backend, policy, evidence, game, index, before), 0
                        # a RESET with nothing done since the level began or restarted would restart the whole
                        # game; the board is already the one the level begins on, so it is left out
                        had = bool(listed)
                        while listed and listed[0]['action_id'] == 0 and policy.untouched():
                            listed.pop(0)
                        if had and not listed and config.fresh_look_cycles:
                            # nothing was left of the list but that restart: it ends here, and what follows a
                            # list is counted from here (left unrecorded, the look kept no ending, and the
                            # request of the next look could not be built)
                            nothing = 'what was left of it was a restart of a level that had only just begun'
                            evidence.write('fresh_look_list_ended', game_id=game, action_index=index, actions_left=0,
                                           why=nothing)
                            policy.fresh_list_over(nothing)
                        if listed and listed[0]['action_id'] and listed[0]['action_id'] not in before.available_actions:
                            evidence.write('fresh_look_list_ended', game_id=game, action_index=index, actions_left=len(listed),
                                           why='ACTION%d is not offered' % listed[0]['action_id'])
                            if config.fresh_look_cycles:
                                policy.fresh_list_over('its next action, ACTION%d, was not offered' % listed[0]['action_id'])
                            listed = []
                    if config.plan_ahead and policy.planner.queue and policy.plan_next(before) is None:
                        # the route's next action cannot be sent from this board: it ends here, and the agent has a turn
                        evidence.write('route_ended', game_id=game, action_index=index,
                                       sent=policy.planner.plan.get('sent'), why=policy.planner.plan.get('ended'))
                    if saved:
                        # Repeat a saved action: no model call; the saved reply rebuilds the notes.
                        item = saved.pop(0)
                        decision = ActionDecision(item['action']['action_id'], dict(item['action']['action_data']),
                                                  source='controller_resume')
                        chosen_by_model = item['answer'] is not None
                        answer = item['answer'] or {'action': item['action'], 'hypotheses': list(policy.hypotheses)}
                        expected = item['after_sha256']
                        if decision.action_id == 0 and state == 'GAME_OVER':
                            resets_used += 1
                            row['level_resets'] = resets_used
                        row['resumed_actions'] += 1
                    elif state == 'GAME_OVER':
                        # Controller-issued level reset: no model call; the model's notes are carried forward.
                        resets_used += 1
                        row['level_resets'] = resets_used
                        decision = ActionDecision(0, {}, source='controller_level_reset')
                        answer = {'action': {'action_id': 0, 'action_data': {}}, 'hypotheses': list(policy.hypotheses)}
                        chosen_by_model = False
                    elif replay:
                        # Repeat the next action of the ended attempt: no model call.
                        action, expected = replay.pop(0)
                        decision = ActionDecision(action['action_id'], dict(action['action_data']),
                                                  source='controller_replay')
                        answer = {'action': action, 'hypotheses': list(policy.hypotheses)}
                        chosen_by_model = False
                        row['replayed_actions'] += 1
                    elif listed:
                        # The next action of the list a fresh look wrote: no model call.
                        action = listed.pop(0)
                        decision = ActionDecision(action['action_id'], dict(action['action_data']),
                                                  source='controller_fresh_look')
                        answer = {'action': action, 'hypotheses': list(policy.hypotheses)}
                        chosen_by_model = False
                        evidence.write('fresh_look_step', game_id=game, action_index=index, actions_left=len(listed))
                    elif config.plan_ahead and policy.plan_next(before) is not None:
                        # The next action of a route the agent asked for (planner.py): no model call.
                        decision = ActionDecision(policy.plan_next(before), {}, source='controller_plan')
                        answer = {'action': {'action_id': decision.action_id, 'action_data': {}},
                                  'hypotheses': list(policy.hypotheses)}
                        chosen_by_model = False
                        evidence.write('route_step', game_id=game, action_index=index,
                                       actions_left=len(policy.planner.queue) - 1)
                    else:
                        decision, answer = None, None
                        if tracker is not None:
                            left = config.max_actions_per_game - index   # actions that can still be sent, this one included
                            baseline = recovery.baseline_for(config, game, tracker.level)
                            reasons = tracker.due(config, baseline)
                            context = {'check': recovery.check_block(tracker, reasons, config) if reasons else None,
                                       'offer': tracker.offer(left - 1 if config.recovery_pricing else None)
                                       if config.replay_after_reset else None,
                                       'may_reset': bool(tracker.attempt), 'baseline': baseline,
                                       'reset_pays_back': recovery.can_pay_back(left, baseline)}
                    request = policy.request(before, recovery=context) if decision is None else None
                    model_stage = decision is None
                    route_before = policy.planner.plan if config.plan_ahead else None
                    lost = 0        # replies to this turn's request that were lost to the time limit (time_guard)
                    refused = None  # why the last reply of this turn was sent back, kept for a request rebuilt later
                    for attempt in range(1 + config.model_retries_per_action if model_stage else 0):
                        if attempt and remaining() <= 0:
                            raise TimeoutError('study deadline during model retry')
                        backend.budget.check()
                        evidence.write('model_entered', game_id=game, action_index=index, request=request,
                                       **({'attempt': attempt} if config.model_retries_per_action else {}),
                                       **({'effort': lower_effort(config.effort, lost)} if lost else {}))
                        replied = False
                        try:
                            # (after a lost reply the request is sent again one step of effort lower each time)
                            result = (backend.complete(request, effort=lower_effort(config.effort, lost)) if lost
                                      else backend.complete(request))
                            evidence.write('model_returned', game_id=game, content=result.content,
                                           metadata=backend.last_record, elapsed_seconds=result.elapsed_seconds)
                            replied = True
                            if config.time_guard:
                                policy.reply_took(result.elapsed_seconds)
                            decision, answer = policy.parse(result.content, before, recovery=context)
                            break
                        except Exception as exc:
                            # No game action has been sent for this request, so another request is safe.
                            if attempt == config.model_retries_per_action or isinstance(exc, (BudgetExceeded, PermissionError)):
                                raise
                            evidence.write('model_failed_retrying', game_id=game, action_index=index, attempt=attempt,
                                           error_type=type(exc).__name__, error=str(exc)[:500],
                                           backend_record=backend.last_record)
                            if isinstance(exc, TransportFailure):
                                # No reply (CLI error, timeout, network): wait, then resend the same request.
                                sleep(max(0, min(config.model_retry_backoff_seconds, remaining())))
                                if config.time_guard and policy.late() and str(exc).startswith(DEADLINE):
                                    # Lost to the time limit: the same request would most likely be lost again, so
                                    # the next one says what happened and is sent with less effort.
                                    lost += 1
                                    request = policy.request(before, recovery=context, lost=lost,
                                                             **({'rejection': refused} if refused else {}))
                            elif replied:
                                # A received but rejected reply: tell the model why, so the retry can correct it.
                                refused = '%s: %s' % (type(exc).__name__, exc)
                                request = policy.request(before, rejection=refused,
                                                         recovery=context, **({'lost': lost} if lost else {}))
                    model_stage = False
                    if config.game_over_choice and 'game_over_choice' in answer:
                        evidence.write('game_over_choice', game_id=game, after=policy.lesson_due(),
                                       final=False, **answer['game_over_choice'])
                    if config.progress_reflection and 'progress_reflection' in answer:
                        evidence.write('progress_reflection', game_id=game, after=f't{index}',
                                       level=before.levels_completed + 1, actions_on_level=policy.reflection_due(),
                                       **answer['progress_reflection'])
                    if config.plan_ahead and policy.planner.plan is not route_before:
                        # the reply asked for a route: what was found, and whether its first action is sent now
                        evidence.write('route_asked', game_id=game, action_index=index,
                                       sent=decision.source == 'controller_plan',
                                       route={k: v for k, v in policy.planner.plan.items() if k != 'mechanic_object'})
                    if context is not None:
                        if context['check']:
                            tracker.checked(context['check']['why'], answer['recovery'], context['baseline'])
                            row['recovery_checks'] += 1
                            evidence.write('recovery_check', game_id=game, action_index=index,
                                           facts=context['check'], answer=answer['recovery'])
                        if answer.get('replay'):
                            # The controller repeats the ended attempt's opening; the model's own action is not sent.
                            queue = [(item['action'], item['after_sha256'])
                                     for item in tracker.ended_attempt[:answer['replay']]]
                            evidence.write('replay_entered', game_id=game, action_index=index, actions=len(queue),
                                           model_action_not_sent=answer['action'])
                            (action, expected), replay = queue[0], queue[1:]
                            decision = ActionDecision(action['action_id'], dict(action['action_data']),
                                                      source='controller_replay')
                            chosen_by_model = False
                            # The model's prediction was about its own action, which is not sent.
                            answer = {k: v for k, v in answer.items() if k != 'prediction'}
                            row['replayed_actions'] += 1
                        if decision.action_id == 0 and not tracker.attempt:
                            # Never reachable through the policy; a second lock on the whole-game restart.
                            raise ValueError('reset before the first action of an attempt')
                    if remaining() <= 0:
                        raise TimeoutError('no action after study cutoff')
                    dispatch_pending = True
                    evidence.write('dispatch_entered', game_id=game, action_index=index,
                                   action={'action_id': decision.action_id, 'action_data': dict(decision.action_data)})
                    try:
                        after = adapter.dispatch(client, decision)
                    except PreDispatchFailure:
                        # Proven pre-transport rejection is not an uncertain executed input.
                        dispatch_pending = False
                        row['last_dispatch_status'] = 'not_sent'
                        evidence.write('dispatch_not_sent', game_id=game, action_index=index)
                        raise
                    transition = policy.observe(before, decision, after, answer)
                    with _commit_acknowledgement():
                        evidence.write('transition', game_id=game, **transition)
                        row['actions_acknowledged'] += 1
                        row['last_dispatch_status'] = 'acknowledged'
                        row['levels_completed'] = after.levels_completed - initial
                        row['final_state'] = after.state.name
                        if previous_action == transition['action'] and transition['observed']['final_frame_changed'] is False:
                            row['same_action_unchanged_final_repeats'] += 1
                        previous_action = transition['action']
                        for check in transition['prediction_checks'].values():
                            if check['correct'] is None:
                                row['prediction_abstained_or_unobservable'] += 1
                            else:
                                row['prediction_scored'] += 1
                                row['prediction_correct'] += check['correct']
                        dispatch_pending = False
                    if tracker is not None:
                        facts = tracker.record(transition['transition_id'], decision, before, after,
                                               by_model=chosen_by_model,
                                               notes=policy.hypotheses if policy.rank >= 2 else None)
                        evidence.write('recovery_state', game_id=game, action_index=index, source=decision.source, **facts)
                        if decision.action_id == 0 and decision.source == 'api_evaluation':
                            row['model_resets'] += 1
                        if decision.action_id == 0 and after.levels_completed != before.levels_completed:
                            # A reset must restart the level only. Do not play on in a restarted game.
                            raise recovery.WholeGameReset('a reset changed the number of completed levels')
                    if decision.source == 'agent_restart':
                        # The agent's own restart (two cases only; policy.parse has checked what it wrote).
                        row['model_restarts'] = row.get('model_restarts', 0) + 1
                        evidence.write('attempt_restart', game_id=game, action_index=index,
                                       restart=answer.get('restart'), attempt_note=answer.get('attempt_note'))
                        if after.levels_completed != before.levels_completed:
                            # A restart must restart the level only. Do not play on in a restarted game.
                            raise recovery.WholeGameReset('a restart changed the number of completed levels')
                    if decision.source == 'controller_plan' and not policy.planner.queue:
                        evidence.write('route_ended', game_id=game, action_index=index,
                                       sent=policy.planner.plan.get('sent'), why=policy.planner.plan.get('ended'))
                    if decision.source == 'controller_fresh_look':
                        if after.levels_completed < before.levels_completed:
                            raise recovery.WholeGameReset('an action of a fresh look\'s list lowered the number of completed levels')
                        completed, ended = after.levels_completed > before.levels_completed, None
                        if completed or not listed:
                            ended = 'the level was completed' if completed else 'every action of the list was sent'
                        elif config.fresh_look_cycles:
                            # a list is written for the board its own actions leave: it ends where that fails
                            idle = idle + 1 if policy.unchanged[-1] else 0
                            if after.state.name == 'GAME_OVER':
                                ended = 'a GAME_OVER'
                            elif idle >= CYCLE_IDLE:
                                ended = '%d of its actions in a row left the board as it was' % CYCLE_IDLE
                        if ended:
                            evidence.write('fresh_look_list_ended', game_id=game, action_index=index, actions_left=len(listed),
                                           why=ended)
                            if config.fresh_look_cycles:
                                policy.fresh_list_over(ended, completed)
                            listed = []
                    if expected is not None and after.canonical_hash != expected:
                        if decision.source == 'controller_resume':
                            # The matched start is the point of a resume: do not play on from a different position.
                            raise resume.Diverged('resume differed from the saved run at action %d' % (index + 1))
                        evidence.write('replay_diverged', game_id=game, action_index=index, actions_dropped=len(replay))
                        replay = []
                    if row['levels_completed'] < 0:
                        raise ValueError('level counter decreased')
                    # A terminal result on the final permitted action still takes precedence over action_cap.
                    # GAME_OVER continues only when a level reset remains and an action remains to send it.
                    if row['final_state'] == 'WIN' or (row['final_state'] == 'GAME_OVER' and (
                            resets_used >= config.resets_per_game or index == config.max_actions_per_game - 1)):
                        row['stop_reason'] = row['final_state'].lower()
                        break
                if config.game_over_choice and policy.late() and len(policy.history) > config.resume_actions:
                    # The last allowed action may itself lose, or it may be the automatic reset after a loss.
                    fatal = (policy.history[-1]['transition_id'] if row['final_state'] == 'GAME_OVER'
                             else policy.lesson_due())
                    if fatal:
                        model_stage = True
                        final_choice(config, backend, policy, evidence, game, client.observation, fatal, remaining, sleep)
                        model_stage = False
            except BaseException as exc:
                if dispatch_pending:
                    row['actions_uncertain'] += 1
                    row['last_dispatch_status'] = 'outcome_unknown'
                    # final_state and levels_completed remain the last acknowledged observation;
                    # an adapter mutating its client before interruption is not a returned observation.
                row['stop_reason'] = type(exc).__name__
                problems.append(game + ': ' + type(exc).__name__)
                evidence.write('game_failed', game_id=game, error_type=type(exc).__name__, error=str(exc)[:500],
                               dispatch_unresolved=dispatch_pending, backend_record=backend.last_record)
                # With next_game, only an unusable reply ends just this game. An infrastructure failure
                # (TransportFailure: usage limit, login, network, CLI) would fail every later game too, so it stops
                # the attempt instead of initializing and discarding the remaining environments.
                if isinstance(exc, (resume.Diverged, recovery.WholeGameReset)) and not dispatch_pending:
                    continue   # this game cannot be used; the others are unaffected
                if (config.on_model_failure == 'next_game' and model_stage and not dispatch_pending
                        and isinstance(exc, Exception)
                        and not isinstance(exc, (BudgetExceeded, PermissionError, TimeoutError, TransportFailure))):
                    games_without_actions = games_without_actions + 1 if row['actions_acknowledged'] == 0 else 0
                    if games_without_actions < 3:
                        continue
                    problems.append('stopped: three consecutive games ended before any action')
                # Otherwise unknown model billing, invalid output or uncertain game execution stops the entire attempt.
                break
            finally:
                if client is not None:
                    adapter.finalize_client(client)
            games_without_actions = 0  # reached only by a game that ended without failing
    except BaseException as exc:
        problems.append('controller: ' + type(exc).__name__)
    finally:
        # Closing is attempted once, even after failure/interruption. Never open a replacement scorecard.
        adapter._evaluation_cleanup = True
        if card is not None:
            try:
                evidence.write('scorecard_close_entered', card_id=card)
            except BaseException as exc:
                problems.append('close_intent_log: ' + type(exc).__name__)
            try:
                close_result = adapter.close_scorecard()
            except BaseException as exc:
                problems.append('scorecard_close: ' + type(exc).__name__)
            else:
                try:
                    evidence.write('scorecard_close_acknowledged', result=close_result)
                except BaseException as exc:
                    problems.append('close_result_log: ' + type(exc).__name__)
    summary = {'schema': 'claude_arc_v1', 'report_revision': 2, 'mode': config.mode, 'stage': config.stage, 'backend': config.backend,
        'model': config.model, 'exposure': config.exposure, 'games': rows, 'problems': problems,
        'scorecard_id': card, 'scorecard_url': 'https://arcprize.org/scorecards/' + card if card else None,
        'official_scorecard': close_result, 'budget': backend.budget.report(), 'elapsed_seconds': now() - start,
        'selected_games': selected, 'games_not_started': [g for g in selected if g not in {r['game_id'] for r in rows}],
        'full_lifecycle_complete': False, 'engine_replay_verified': False,
        'interpretation': 'exposed development unless a separately reviewed evaluation/exposure ledger establishes otherwise'}
    evidence.write('summary', summary=summary)
    # The receipt cannot mark complete before the event file is finalized.
    evidence.close()
    elapsed = now() - start
    summary['elapsed_seconds'] = elapsed
    summary['full_lifecycle_complete'] = not problems and card is not None and close_result is not None and elapsed <= config.run_seconds
    raw = (json.dumps(summary, sort_keys=True, indent=2, allow_nan=False) + '\n').encode()
    temporary = evidence.folder / 'summary.json.partial'
    with temporary.open('xb') as stream:
        os.chmod(temporary, 0o600)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    # Reject late finalization; do not publish a successful receipt after the limit.
    if now() - start > config.run_seconds:
        summary['full_lifecycle_complete'] = False
        temporary.unlink()
        (evidence.folder / 'failed-finalization.json').write_text(json.dumps({'error': 'finalization_deadline'}))
        return summary
    os.replace(temporary, evidence.folder / 'summary.json')
    if now() - start > config.run_seconds:
        summary['full_lifecycle_complete'] = False
        (evidence.folder / 'summary.json').unlink()
        (evidence.folder / 'failed-finalization.json').write_text(json.dumps({'error': 'finalization_deadline'}))
    return summary
