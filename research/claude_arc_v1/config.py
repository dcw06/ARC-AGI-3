"""Credential-free settings. Reading settings never creates a client or a game."""
from dataclasses import asdict, dataclass, field
import json
import math
from urllib.parse import urlsplit

STAGES = ('baseline', 'history', 'hypotheses', 'experiments', 'world_model', 'planning')


def strict_json(raw):
    def constant(value):
        raise ValueError('non-finite JSON')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = value
        return result
    def finite(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError('non-finite JSON number')
        return value
    return json.loads(raw, parse_constant=constant, parse_float=finite, object_pairs_hook=pairs)


@dataclass(frozen=True)
class Config:
    live_enabled: bool = False
    backend: str = 'anthropic'
    model: str = 'claude-opus-5'
    stage: str = 'baseline'
    mode: str = 'online'
    games: tuple = ('ls20',)
    max_actions_per_game: int = 96
    max_model_calls: int = 96
    max_output_tokens: int = 2048
    max_input_tokens: int = 32768
    request_timeout_seconds: float = 120
    run_seconds: float = 1800
    cleanup_seconds: float = 30
    spend_limit_usd: float = 0
    input_usd_per_million: float = 5
    output_usd_per_million: float = 25
    anthropic_version: str = '2023-06-01'
    thinking: str = 'adaptive'
    effort: str = 'medium'
    local_model_url: str = 'http://127.0.0.1:8000'
    arc_base_url: str = 'https://three.arcprize.org'
    history_limit: int = 6
    exposure: str = 'exposed_development'
    # Subscription path: the Claude Code CLI in print mode (no tools, settings or API key).
    claude_cli: str = 'claude'
    # Prompt rendering only; recorded evidence always keeps the full integer frames.
    grid_encoding: str = 'json'
    # Defaults preserve the original stop-everything behaviour.
    on_model_failure: str = 'stop_attempt'
    model_retries_per_action: int = 0
    # Wait before resending after a no-reply failure (CLI error, timeout, network); counts toward the idle guard.
    model_retry_backoff_seconds: float = 0
    clear_hypotheses_on_level: bool = True
    # Controller-issued level RESETs after GAME_OVER (each counts as an action); 0 ends the game at GAME_OVER.
    resets_per_game: int = 0
    # Let hypotheses cite observed boards (o0 = initial board, oN = board after tN), not only transitions.
    observation_evidence_ids: bool = False
    # hex_rows history: only the N newest entries carry a full board (older ones keep action, changes and effects).
    # 0 keeps every shown board. Boards dominate prompt size, and so subscription usage.
    history_board_limit: int = 0
    # Memory fix (research/memory_fix_v1): keep this many of the current level's most recent actions that
    # ended in GAME_OVER in every later request, each with the board before it and the board it produced.
    # They otherwise leave the input after history_limit actions. 0 is off: requests are the control's.
    pin_game_overs: int = 0
    # On the turn after a GAME_OVER the model must write a lesson: the general rule that explains the game
    # over and how to recognise the same danger elsewhere. Lessons are kept by the controller, outside the
    # eight rewritable notes, and shown in every later request of the game.
    game_over_lessons: bool = False
    # At each GAME_OVER, separately from the general lesson, say whether another approach is available
    # and choose between changing and retrying. Keep the latest choice on this level. If play ends before
    # another decision, ask for the choice alone within the same model budget.
    game_over_choice: bool = False
    # Review progress every 30 actions on the same level, in the next ordinary action reply.
    progress_reflection: bool = False
    # While lessons exist, every reply must check its chosen action against them.
    lesson_check: bool = False
    # Recovery study (research/recovery_v1). Everything below is off by default: requests and control flow
    # are then exactly those of the November 6 control.
    # The model may send RESET (action 0) from a live position, after at least one action on the attempt.
    model_may_reset: bool = False
    # Recovery check after this many consecutive model actions with no new board on the attempt; 0 is off.
    stall_window: int = 0
    # ... and only if the notes kept the same claims and statuses over those actions.
    stall_same_notes: bool = False
    # Recovery check when actions on the level reach this multiple of its human baseline; 0 is off.
    stall_level_ratio: float = 0
    # ... but never before this many actions on the level, so a level with a tiny baseline is not flagged at once.
    stall_level_floor: int = 0
    # Public per-level human baselines by game prefix, e.g. {"bp35": [21, 48, ...]}; used by stall_level_ratio.
    level_baselines: dict = field(default_factory=dict)
    # Refuse a reset that leaves too few actions for a new attempt (recovery.can_pay_back), and say in a
    # recovery check what a reset gives up. The action budget itself is never shown.
    recovery_pricing: bool = False
    # On the turn after a reset, offer to repeat the first N actions of the ended attempt, each one checked.
    replay_after_reset: bool = False
    # Start each game by repeating the first resume_actions actions of a saved run (no model calls), then play on.
    resume_events: str = ''
    resume_actions: int = 0
    # End a game once this many of its levels are completed; 0 plays on as before.
    stop_after_levels: int = 0
    # No-effect lessons (research/action_waste_v1): after an action that left the board as it was
    # (step-counter cells aside, by the controller's live estimate), the model must write why: a general
    # rule and how to recognise the case before acting. It may replace an earlier lesson with a better one.
    # The controller keeps the lessons outside the eight notes and shows them in every later request of the
    # game. With lesson_check, every reply must test its action against them.
    no_effect_lessons: bool = False
    # The model decides when it has seen enough to write that lesson: from one further action of its own on,
    # and after this many at the latest, so it can combine what they show. The action and its board stay in
    # the request until then. 0 asks on the very next turn.
    no_effect_wait: int = 0
    # Object ledger (research/object_ledger_v1): every request lists the things on the board, found by the
    # controller from the cells alone and grouped by look, with what has happened at each one on this level.
    # The model may note what a look does (kept for the whole game, shown beside every thing of that look)
    # and must say, each turn, which thing its action is aimed at and whether a twin of a known thing or an
    # untouched thing would serve better.
    object_ledger: bool = False
    # With the object ledger: also list shapes that occur more than once on the board in another colour,
    # size or turn (found from the cells alone), and say how the copies differ. For games where one thing
    # has to be made to match another.
    pattern_relations: bool = False
    # Level brief (research/level_brief_v1). Two things the controller keeps outside the eight notes. Rules:
    # what the model has recorded as confirmed about the game, numbered, kept for the whole game, added to
    # or corrected on any turn. Brief: on its first turn on every level after the first, the model must
    # write what differs here from the levels it has completed, what each difference is for, and what it
    # will do first to find out; the brief stays in every request of that level and may be replaced. With
    # the object ledger, a look that was on no earlier level is marked new in the listing.
    level_brief: bool = False
    # Action economy (research/action_waste_v1): tell the model the benchmark's scoring rule, so it knows
    # that every action costs, including one that changes nothing. Off: the prompt is the control's, which
    # never mentions cost. The human number itself is not shown.
    state_objective: bool = False
    # Memory redesign (research/memory_redesign_v1). Four switches, all off by default: requests are then
    # exactly those of the layered harness as evaluated on 2026-11-23.
    # Frames in between: an action can return several frames and the model is sent only the last. With this
    # on, a history entry also says what the frames before the last showed that neither the board the action
    # was taken on nor the board it ended on shows (something that appears, moves and is gone again). Kept on
    # as many of the newest entries as keep their board; an effect across the board is only named, not listed.
    frames_in_between: bool = False
    # Level notes: a numbered list of the model's notes about the current level, kept by the controller
    # until the level is completed (through a GAME_OVER and restart too) and outside the eight hypotheses,
    # which are rewritten every turn. For where things are that the board no longer shows, what was tried,
    # and open questions. On the first turn of the next level the notes are shown once more, then dropped.
    level_notes: bool = False
    # Tidy stores: the rule list holds 20 rules instead of 12, and the request says when it is full (in the
    # evaluated runs every one of the 461 replies sent back had tried to add a rule to a full list). A
    # game-over lesson may replace an earlier lesson with the same cause, which then counts its game overs,
    # and eight lessons are kept instead of six (a ninth with nothing to replace pushes out the one written
    # longest ago).
    tidy_stores: bool = False
    # Seek unknowns: every request lists what the model has not accounted for yet (looks on the board with
    # no note of its own that have stayed for a few turns, its open level notes, actions on the level and
    # since it last recorded anything),
    # and thing_check must say which unknown the action tests or which rule makes it expect progress.
    seek_unknowns: bool = False
    # The four switches above act only on a level that runs long: from the turn on which the current level has
    # taken more actions than any earlier level of the game took, until that level is completed. tidy_stores then
    # stays on for the rest of the game (a list that has grown cannot be cut back). Before that turn, and on every
    # level that does not run long, the requests are those of the harness without the four switches.
    memory_when_long: bool = False
    # Fresh look (research/logic_test_v1). Off while fresh_look_floor is 0: requests are then exactly those of
    # the harness without it. On a level that has taken many actions, the model gets one turn of another kind:
    # it is shown every action of the level with its effect and the board the level began on, none of its own
    # notes, and writes the whole list of actions that completes the level. The controller plays the list with
    # no model call in between, then normal turns go on, with what the model wrote in that turn as its notes
    # for now. The turn comes when the actions on the level reach the larger of fresh_look_floor and
    # fresh_look_ratio times the level's human count (level_baselines; the floor alone where no count is
    # known), and again each time the level has taken that many more. One call, sent once, with
    # fresh_look_seconds to answer; a call that fails or is refused is passed over and play goes on as before.
    fresh_look_floor: int = 0
    fresh_look_ratio: float = 0
    fresh_look_seconds: int = 780
    # The fresh look in cycles (2026-11-30, after the first runs from the stuck positions). Off by default: the
    # fresh look is then exactly the one above. On, once a level has brought its first fresh look, the agent stays
    # in such turns until the level is completed: it says what has never been tried on the level and where its
    # list starts (the board the level began on unless it is sure of the current one), writes a short list, and
    # when the list ends without completing the level it gets the next such turn at once, told which ideas the
    # earlier ones tested. A list also ends at a GAME_OVER and when its actions stop changing the board. After a
    # turn that fails or is refused, normal turns go on for history_limit actions, then the next one is asked.
    fresh_look_cycles: bool = False
    # The cycles with turns of the agent's own in between (2026-12-01, after the cycles were played from all
    # sixteen positions). 0, the default: the cycles are exactly those above. Above 0 (needs fresh_look_cycles):
    # the first look a level gets asks what the first fresh look asked (the list that completes the level from
    # the current board; none of the cycles' questions), and every look after one that was made is the cycles'
    # look. Every list ends as the cycles' lists end. When a list ends without completing the level, the agent
    # plays this many actions in normal turns, with its own notes and what the look wrote, before the next look.
    # After a look that fails or is refused the same look is asked again after history_limit actions, then after
    # twice as many each time, never more than this many.
    fresh_look_own_turns: int = 0
    # Expectation checks and revisit notes (2026-12-02, the plan the user adopted that day). Both off by default:
    # requests are then exactly those of the layered harness.
    # expect_checks: with every action the agent says what it will change on the board and in which box of cells,
    # and which recorded rule that rests on; the controller checks the box on the board that results. An
    # expectation that fails is shown on the next turn with the cells that did change and the last action of the
    # same kind whose expectation came true, and each rule carries the count of expectations that held and failed.
    # revisit_notes: from the third time on a board of the level (step counter aside), or after 20 actions that
    # reached no board new to the level, the agent is shown how often it has been there, what it chose from there
    # and where that led, and is asked what different explanation it is testing now.
    expect_checks: bool = False
    revisit_notes: bool = False
    # The two act only once this many actions of the game have been taken (0: from the start). A run that takes a
    # saved game of the layered harness up at some action repeats it request for request until there.
    late_switches_from: int = 0
    # A first planner and the step bars (2026-12-03, after the first experiment of the two switches above; planner.py).
    # Both off by default: requests are then exactly those of the layered harness.
    # plan_ahead: the agent may write how a piece moves in a form the controller can check ("mechanic": the piece's
    # colours and one of its cells, the colours it may move onto, the shift each action makes). The controller
    # follows the piece through the level's boards, checks every move against every earlier action where it
    # applies and shows how often it held. Once moves have held and never failed the agent may name a cell: the
    # controller searches the shortest route with those moves and sends it one action at a time, stopping the
    # moment the board is not what the moves say. Step bars found by planner.Bars are shown, and a route that
    # would outrun them is not sent unless the agent says so.
    # revisit_bars: revisit notes also leave out the step bars planner.Bars finds (a bar that never ticks alone is
    # not found by the layered harness's own estimate, and every board then looks new).
    plan_ahead: bool = False
    revisit_bars: bool = False
    # Attempts (research/attempts_v1, 2026-12-10; the layer the user chose after their own recorded play). The three
    # switches below are off by default: requests and control flow are then exactly those of the layered harness.
    # attempts: an attempt at a level ends at a GAME_OVER (or, with attempts_restart, at a restart the agent chose).
    # The controller counts the actions of every attempt. From a level's first ended attempt on, each request of that
    # level shows evidence.attempts: which attempt this is, how many actions it has taken, and for every earlier
    # attempt on the level how many actions it took, how it ended and what the agent wrote about it. On the first
    # turn after an attempt ended the agent must write attempt_note: what the attempt's actions went into, what it
    # showed, and what the next attempt will do that no earlier one did. While game-over lessons exist, a further
    # game_over_lesson is optional on that turn, so a game over that a lesson already explains takes no new place in
    # the list. Before a level's first ended attempt nothing is added to a request.
    attempts: bool = False
    # attempts_restart (needs attempts): the agent may restart the level itself with action 0, in two cases only,
    # and must name the case in the same reply (restart {case, reason}, with attempt_note). "no_way_left": it is
    # certain that no sequence of actions from the current board can complete the level. "new_way": it has worked
    # out a way to complete the level that differs from everything tried so far and cannot be carried out from
    # the current board. Refused before the first action of an attempt (that would restart the whole game). The
    # permission is stated in every request, so with this on no request is the layered harness's any more.
    attempts_restart: bool = False
    # time_guard: a reply that does not arrive within request_timeout_seconds is lost, and until now the same
    # request was sent again unchanged (in the scored run nine of nine such repeats on one turn were lost as well,
    # and the game ended there). With this on: after a reply that took most of the limit, the next request says how
    # long it took and what the limit is; and after a reply lost to the limit, the request is sent again with a note
    # that says so and asks for a decision from what is already known, one step of effort lower each time. Every
    # other failure is handled as before.
    time_guard: bool = False
    # The plan of an attempt (research/attempts_v1/plan_runs.py, 2026-12-11; after the first run of the attempts
    # layer, where the levels left unsolved were lost on an idea the agent did not act on or did not leave). Both
    # switches are off by default, act only from a level's first ended attempt on, and name no game, thing or colour.
    # attempt_plan (needs attempts): the note that ends an attempt carries the plan of the next one in place of the
    # free text "next": the idea in one sentence, two to six steps in order, the actions the whole plan should take,
    # and why the steps come in that order. From then on every reply says which step its action serves (step) and may
    # mark a step done (step_done); the controller shows the plan with its own count beside it, and asks for the plan
    # again while the attempt is still running: when the actions the plan said it needed are used up (bounded by
    # policy.REVIEW_FLOOR and REVIEW_CEILING), when every step is marked done and the level is not completed, or
    # when policy.OFF_PLAN_RUN actions in a row did not serve the earliest step that is not done.
    attempt_plan: bool = False
    # attempt_untried (needs attempt_plan): from the third attempt at a level on (two have ended), the plan's first
    # step must be a test of something not done on the level yet, named in attempt_note.untried. A note written with
    # the agent's own restart counts the attempt that the restart ends. Wherever such a note can be written (the
    # first turn after an ended attempt, and with the restart every later turn of an attempt once one has ended) the
    # request lists the kinds of thing at or beside none of which anything has happened in any attempt at the level,
    # and the actions never used on it. A plan also names the recorded rule its idea rests on most (rests_on), the
    # controller counts the attempts that ended while their plan rested on a rule, and shows a rule with two or more
    # as relied on by attempts that failed, until the rule is written anew.
    attempt_untried: bool = False
    # Conclusions held against what was tested (2026-12-12; after the test of the attempt plan, stamp 20261211T194952Z,
    # read with the user: on the levels left unsolved the agent treated its picture of the level as complete. It
    # restarted as "no way left" from the part of a level that was on screen, and it spent a limited budget on a
    # route whose cost it had not worked out). Both switches are off by default and name no game, thing or colour.
    # restart_tested (needs attempts_restart, and no_effect_lessons or object_ledger, which learn the step counter):
    # a restart of the agent's own in the case "no_way_left" is held once, before it is made, against the
    # controller's record of the level: for every board, the actions taken from it in any attempt (clicks and the
    # reset aside) and the board each led to. Boards are compared as they look, with the step counter left aside as
    # far as the controller has learned it. From the board in front of the agent the controller looks along moves
    # already made, nearest first, for a board with an action on offer that was never taken from it. If there is one,
    # the reply is sent back and says which (the moves that led there, the actions not tried); the agent then decides
    # on the same turn: it plays on, or sends the restart again, which is then made (so a turn needs a second reply:
    # model_retries_per_action of 1 or more). If there is none, or the game offers no action but the click, the
    # restart is made at once. Of boards equally near, the one recorded first is named; of two moves recorded between
    # the same two boards, the first. A reply sent back for anything else on the same turn leaves the agent told.
    # The case "new_way" is not changed.
    restart_tested: bool = False
    # plan_budget (needs attempt_plan): a plan also says how many actions the attempt can still take as far as the
    # agent can tell (left; 0 if nothing tells it). The controller shows that figure counted down beside the plan,
    # and asks for the plan again when half of it is used and the plan's own figure is not used up yet (not before
    # policy.REVIEW_FLOOR actions, like every review), so that a plan that needs more than half of what is left is
    # looked at while there is still room to change it.
    plan_budget: bool = False

    @property
    def fresh_look_on(self):
        return bool(self.fresh_look_floor)

    @property
    def recovery_on(self):
        return bool(self.model_may_reset or self.stall_window or self.stall_level_ratio
                    or self.recovery_pricing or self.replay_after_reset)

    def __post_init__(self):
        if type(self.pin_game_overs) is not int or not 0 <= self.pin_game_overs <= 5:
            raise ValueError('pin_game_overs must be an integer from 0 to 5')
        if type(self.game_over_lessons) is not bool or type(self.lesson_check) is not bool:
            raise ValueError('game_over_lessons and lesson_check must be boolean')
        if type(self.game_over_choice) is not bool or (self.game_over_choice and not self.game_over_lessons):
            raise ValueError('game_over_choice must be boolean and needs game_over_lessons')
        if type(self.progress_reflection) is not bool:
            raise ValueError('progress_reflection must be boolean')
        if type(self.no_effect_lessons) is not bool or type(self.object_ledger) is not bool:
            raise ValueError('no_effect_lessons and object_ledger must be boolean')
        if type(self.pattern_relations) is not bool or (self.pattern_relations and not self.object_ledger):
            raise ValueError('pattern_relations must be boolean and needs object_ledger')
        if type(self.level_brief) is not bool:
            raise ValueError('level_brief must be boolean')
        if type(self.no_effect_wait) is not int or not 0 <= self.no_effect_wait <= 5:
            raise ValueError('no_effect_wait must be an integer from 0 to 5')
        if self.no_effect_wait and not self.no_effect_lessons:
            raise ValueError('no_effect_wait needs no_effect_lessons')
        if self.lesson_check and not (self.game_over_lessons or self.no_effect_lessons):
            raise ValueError('lesson_check needs game_over_lessons or no_effect_lessons')
        if type(self.state_objective) is not bool:
            raise ValueError('state_objective must be boolean')
        if any(type(getattr(self, name)) is not bool for name in
               ('frames_in_between', 'level_notes', 'tidy_stores', 'seek_unknowns')):
            raise ValueError('frames_in_between, level_notes, tidy_stores and seek_unknowns must be boolean')
        if (self.level_notes or self.tidy_stores) and not self.level_brief:
            raise ValueError('level_notes and tidy_stores need level_brief')
        if self.seek_unknowns and not (self.object_ledger and self.level_notes):
            raise ValueError('seek_unknowns needs object_ledger and level_notes')
        if type(self.memory_when_long) is not bool:
            raise ValueError('memory_when_long must be boolean')
        if self.memory_when_long and not (self.frames_in_between and self.level_notes and self.tidy_stores and self.seek_unknowns):
            raise ValueError('memory_when_long needs frames_in_between, level_notes, tidy_stores and seek_unknowns')
        if (type(self.fresh_look_floor) is not int or not 0 <= self.fresh_look_floor <= 10000
                or type(self.fresh_look_ratio) not in (int, float) or not 0 <= self.fresh_look_ratio <= 10
                or type(self.fresh_look_seconds) is not int or not 1 <= self.fresh_look_seconds < 840):
            # (one call, sent once: it has to end inside the scorecard's 15 minutes without activity)
            raise ValueError('fresh_look_floor must be an integer from 0 to 10000, fresh_look_ratio a number from 0 '
                             'to 10 and fresh_look_seconds an integer from 1 to 839')
        if self.fresh_look_ratio and not self.fresh_look_floor:
            raise ValueError('fresh_look_ratio needs fresh_look_floor')
        if type(self.fresh_look_cycles) is not bool or (self.fresh_look_cycles and not self.fresh_look_floor):
            raise ValueError('fresh_look_cycles must be boolean and needs fresh_look_floor')
        if (type(self.fresh_look_own_turns) is not int or not 0 <= self.fresh_look_own_turns <= 1000
                or (self.fresh_look_own_turns and not self.fresh_look_cycles)):
            raise ValueError('fresh_look_own_turns must be an integer from 0 to 1000 and needs fresh_look_cycles')
        if type(self.expect_checks) is not bool or type(self.revisit_notes) is not bool:
            raise ValueError('expect_checks and revisit_notes must be boolean')
        if type(self.plan_ahead) is not bool or type(self.revisit_bars) is not bool:
            raise ValueError('plan_ahead and revisit_bars must be boolean')
        if any(type(getattr(self, name)) is not bool for name in ('attempts', 'attempts_restart', 'time_guard')):
            raise ValueError('attempts, attempts_restart and time_guard must be boolean')
        if self.attempts_restart and (not self.attempts or self.model_may_reset):
            raise ValueError('attempts_restart needs attempts and cannot be used with model_may_reset')
        if type(self.attempt_plan) is not bool or type(self.attempt_untried) is not bool:
            raise ValueError('attempt_plan and attempt_untried must be boolean')
        if self.attempt_plan and not self.attempts:
            raise ValueError('attempt_plan needs attempts')
        if self.attempt_untried and not self.attempt_plan:
            raise ValueError('attempt_untried needs attempt_plan')
        if type(self.restart_tested) is not bool or type(self.plan_budget) is not bool:
            raise ValueError('restart_tested and plan_budget must be boolean')
        if self.restart_tested and not self.attempts_restart:
            raise ValueError('restart_tested needs attempts_restart')
        if self.restart_tested and not (self.no_effect_lessons or self.object_ledger):
            raise ValueError('restart_tested needs no_effect_lessons or object_ledger (they learn the step counter)')
        if self.restart_tested and type(self.model_retries_per_action) is int and self.model_retries_per_action < 1:
            raise ValueError('restart_tested needs model_retries_per_action of 1 or more (the second look needs a second reply)')
        if self.plan_budget and not self.attempt_plan:
            raise ValueError('plan_budget needs attempt_plan')
        if self.time_guard and self.backend != 'claude_code':
            raise ValueError('time_guard needs backend claude_code (a reply lost to the time limit is recognised there only)')
        if (type(self.late_switches_from) is not int or self.late_switches_from < 0
                or (self.late_switches_from and not (self.expect_checks or self.revisit_notes or self.plan_ahead
                                                     or self.attempts or self.time_guard or self.game_over_choice
                                                     or self.progress_reflection))):
            raise ValueError('late_switches_from must be a nonnegative integer and needs expect_checks, revisit_notes, '
                             'plan_ahead, attempts, time_guard, game_over_choice or progress_reflection')
        if self.plan_ahead and self.grid_encoding != 'hex_rows':
            raise ValueError('plan_ahead needs grid_encoding hex_rows (a mechanic names colours by their hex digits)')
        if self.revisit_bars and not self.revisit_notes:
            raise ValueError('revisit_bars needs revisit_notes')
        if self.expect_checks and not (self.level_brief and self.grid_encoding == 'hex_rows'):
            raise ValueError('expect_checks needs level_brief (the rules an expectation rests on) and grid_encoding hex_rows')
        if self.revisit_notes and not (self.no_effect_lessons or self.object_ledger):
            raise ValueError('revisit_notes needs no_effect_lessons or object_ledger (they learn the step counter)')
        if self.fresh_look_floor:
            # the turn is built from the request of the layered harness as it was tested; nothing else was
            unfit = [name for name in ('model_may_reset', 'stall_window', 'stall_level_ratio', 'recovery_pricing',
                                       'replay_after_reset', 'pin_game_overs', 'frames_in_between', 'level_notes',
                                       'tidy_stores', 'seek_unknowns', 'memory_when_long', 'resume_actions',
                                       'expect_checks', 'revisit_notes', 'plan_ahead', 'revisit_bars',
                                       'attempts', 'attempts_restart', 'time_guard', 'attempt_plan', 'attempt_untried',
                                       'restart_tested', 'plan_budget', 'game_over_choice', 'progress_reflection')
                     if getattr(self, name)]
            if unfit:
                raise ValueError('fresh_look cannot be used with: ' + ', '.join(unfit))
            if (self.grid_encoding != 'hex_rows' or self.stage in ('baseline', 'history') or not self.resets_per_game
                    or not self.observation_evidence_ids):
                raise ValueError('fresh_look needs grid_encoding hex_rows, a stage with hypotheses, '
                                 'observation_evidence_ids and resets_per_game')
        if self.frames_in_between and (self.grid_encoding != 'hex_rows' or self.stage == 'baseline'):
            # the summary is attached to the history entries of the hex_rows prompt; elsewhere it would do nothing
            raise ValueError('frames_in_between needs grid_encoding hex_rows and a stage that sends history')
        if any(type(getattr(self, name)) is not bool for name in
               ('model_may_reset', 'stall_same_notes', 'recovery_pricing', 'replay_after_reset')):
            raise ValueError('recovery switches must be boolean')
        if type(self.stall_window) is not int or not 0 <= self.stall_window <= 1000:
            raise ValueError('stall_window must be an integer from 0 to 1000')
        if type(self.stall_level_ratio) not in (int, float) or not 0 <= self.stall_level_ratio <= 5:
            raise ValueError('stall_level_ratio must be a number from 0 to 5')
        if type(self.stall_level_floor) is not int or not 0 <= self.stall_level_floor <= 1000:
            raise ValueError('stall_level_floor must be an integer from 0 to 1000')
        if self.stall_level_floor and not self.stall_level_ratio:
            raise ValueError('stall_level_floor needs stall_level_ratio')
        if (not isinstance(self.level_baselines, dict) or any(
                not isinstance(k, str) or not isinstance(v, (list, tuple)) or not v
                or any(type(n) is not int or n < 1 for n in v) for k, v in self.level_baselines.items())):
            raise ValueError('level_baselines must map a game prefix to positive integers')
        if (self.stall_window or self.stall_level_ratio or self.recovery_pricing) and not self.model_may_reset:
            raise ValueError('recovery checks and pricing need model_may_reset')
        if self.stall_same_notes and not self.stall_window:
            raise ValueError('stall_same_notes needs stall_window')
        if self.stall_level_ratio and not self.level_baselines:
            raise ValueError('stall_level_ratio needs level_baselines')
        if type(self.resume_actions) is not int or self.resume_actions < 0 or not isinstance(self.resume_events, str):
            raise ValueError('resume_actions must be a nonnegative integer and resume_events a path')
        if bool(self.resume_actions) != bool(self.resume_events):
            raise ValueError('resume_events and resume_actions go together')
        if type(self.stop_after_levels) is not int or not 0 <= self.stop_after_levels <= 100:
            raise ValueError('stop_after_levels must be an integer from 0 to 100')
        if any(type(getattr(self, name)) is not bool for name in
               ('live_enabled', 'clear_hypotheses_on_level', 'observation_evidence_ids')):
            raise ValueError('live_enabled, clear_hypotheses_on_level and observation_evidence_ids must be boolean')
        if self.backend not in ('anthropic', 'local_openai', 'claude_code') or self.stage not in STAGES:
            raise ValueError('unknown backend or stage')
        if self.grid_encoding not in ('json', 'hex_rows') or self.on_model_failure not in ('stop_attempt', 'next_game'):
            raise ValueError('unknown grid encoding or model-failure policy')
        if type(self.model_retries_per_action) is not int or not 0 <= self.model_retries_per_action <= 3:
            raise ValueError('model_retries_per_action must be an integer from 0 to 3')
        if type(self.resets_per_game) is not int or not 0 <= self.resets_per_game <= 50:
            raise ValueError('resets_per_game must be an integer from 0 to 50')
        if type(self.history_board_limit) is not int or self.history_board_limit < 0:
            raise ValueError('history_board_limit must be a nonnegative integer')
        if not isinstance(self.claude_cli, str) or not self.claude_cli or '\n' in self.claude_cli:
            raise ValueError('claude_cli must name an executable')
        if self.mode not in ('online', 'competition') or self.exposure not in ('exposed_development', 'reserved_evaluation'):
            raise ValueError('unknown mode or exposure classification')
        if not isinstance(self.model, str) or not self.model or not isinstance(self.anthropic_version, str):
            raise ValueError('explicit model and API version required')
        if self.thinking not in ('adaptive', 'disabled') or self.effort not in ('low', 'medium', 'high', 'xhigh', 'max'):
            raise ValueError('unsupported thinking/effort configuration')
        if not isinstance(self.games, (list, tuple)) or any(not isinstance(g, str) or not g for g in self.games):
            raise ValueError('games must be game IDs')
        object.__setattr__(self, 'games', tuple(self.games))
        if len(set(self.games)) != len(self.games):
            raise ValueError('duplicate games')
        if self.mode == 'online' and not self.games:
            raise ValueError('online mode needs an explicit game list')
        if self.mode == 'competition' and self.games:
            raise ValueError('competition uses the entire live inventory: games must be empty')
        for name in ('max_actions_per_game', 'max_model_calls', 'max_output_tokens', 'max_input_tokens', 'history_limit'):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(name + ' must be a positive integer')
        for name in ('request_timeout_seconds', 'run_seconds', 'cleanup_seconds', 'spend_limit_usd',
                     'input_usd_per_million', 'output_usd_per_million', 'model_retry_backoff_seconds'):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(name + ' must be finite and nonnegative')
        if self.request_timeout_seconds <= 0 or self.cleanup_seconds <= 0 or self.run_seconds <= self.cleanup_seconds:
            raise ValueError('invalid lifecycle limits')
        # ARC scorecards auto-close after 15 minutes without activity; keep the longest model wait under 14.
        if (self.request_timeout_seconds * (1 + self.model_retries_per_action)
                + self.model_retry_backoff_seconds * self.model_retries_per_action) >= 840:
            raise ValueError('model wait could exceed the 15-minute scorecard inactivity window')
        if self.backend == 'anthropic' and min(self.input_usd_per_million, self.output_usd_per_million) <= 0:
            raise ValueError('Anthropic prices must be positive; confirm current rates before execution')
        arc = urlsplit(self.arc_base_url)
        if (arc.scheme != 'https' or arc.hostname not in ('three.arcprize.org', 'arcprize.org')
                or arc.port not in (None, 443) or arc.username or arc.password or arc.path not in ('', '/')
                or arc.query or arc.fragment):
            raise ValueError('ARC URL must be an official HTTPS origin')
        local = urlsplit(self.local_model_url)
        if (local.scheme != 'http' or local.hostname not in ('127.0.0.1', 'localhost', '::1')
                or local.username or local.password or local.query or local.fragment or local.path not in ('', '/', '/v1')):
            raise ValueError('local model must use a loopback HTTP endpoint')

    @classmethod
    def load(cls, path):
        from pathlib import Path
        value = strict_json(Path(path).read_bytes())
        if not isinstance(value, dict):
            raise ValueError('configuration must be an object')
        return cls(**value)

    def public(self):
        return asdict(self)
