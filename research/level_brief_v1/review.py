"""Cross-check interpretations against observed transitions within a single game."""
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from research.claude_arc_v1.things import look_of, regions
from .alternatives import crop, move, moving_effect, pixels
from .experiments import wording
from .interactions import Trial, context


def measured(trial):
    """No claim, ID, predicted cause or reward is an input to this summary."""
    a, b = trial.before, trial.after
    result = dict(after=f't{trial.n}', input=trial.keys[-1])
    if trial.path:
        start, end = trial.path
        origin = context(a, start)
        result.update(transient_start_end=[start, end], origin_before=origin,
                      origin_after=pixels(crop(b, origin['area'])))
    changed = a != b
    result['changed_pixels'] = int(changed.sum())
    if 0 < result['changed_pixels'] <= a.size // 8:
        edits = []
        for cells in regions(a, same_colour=False, mask=changed):
            ys, xs = zip(*cells)
            box = min(xs), min(ys), max(xs), max(ys)
            if crop(a, box).size <= 64:
                edits.append(dict(at=box, before=pixels(crop(a, box)), after=pixels(crop(b, box))))
        if edits:
            result['sample_changes'] = edits[:6]
    return result


def recall(history, ref):
    """Reconstruct a late citation from the original observation, never from a note."""
    n = int(ref[1:])
    row = history[n-1]
    key = move(row['action'])
    if key == 0 or row['observed']['level_increased'] or row['after']['state'] != 'NOT_FINISHED':
        return dict(after=ref, input=key, state=row['after']['state'],
                    level_increased=row['observed']['level_increased'])
    a = np.asarray(row['before']['frames'][-1], np.uint8)
    frames = [np.asarray(f, np.uint8) for f in row['after']['frames']]
    if a.shape != frames[-1].shape:
        return dict(after=ref, input=key, shape_changed=True)
    # Use the original gesture mask, including the earlier clicks of the
    # same sequence. Older single-click histories have no gesture metadata.
    clicks = row.get('gesture', [key])
    path = moving_effect(a, frames, clicks) if isinstance(key, tuple) else []
    return measured(Trial(n, a, frames[-1], (key,), None, (path[0], path[-1]) if path else ()))


@dataclass
class Note:
    claim: str
    basis: tuple
    written: int
    # A write just after an event is a reason to check, never a citation.
    nearby: tuple = ()
    reviews: set = field(default_factory=set)
    previous: dict | None = None


@dataclass
class Review:
    source: str
    contrary: tuple
    reason: str
    targets: set
    original: str
    links: set
    observations: tuple
    across_reset: bool
    updated: int
    earlier: tuple = ()


def entries(evidence):
    """Stable addresses, including lessons whose list positions change."""
    for r in evidence.get('rules', ()):
        yield f"rule:{r['number']}", r
    for look in evidence.get('things', {}).get('looks', ()):
        if 'does' in look:
            yield 'thing:' + look['look'], look
    if evidence.get('level_brief'):
        yield 'brief', evidence['level_brief']
    for store, prefix in (('game_over_lessons', 'loss:'), ('no_effect_lessons', 'idle:')):
        for lesson in evidence.get(store, ()):
            yield prefix + lesson['after'], lesson
    for h in evidence.get('hypotheses', ()):
        yield 'hypothesis:' + h['id'], h
    if evidence.get('open_test'):
        yield 'test', evidence['open_test']


class Record:
    """Keep evidence separate from editable notes. Warnings belong to versions, not slots."""

    def __init__(self, history):
        self.history = history
        self.notes = {}
        self.reviews = deque(maxlen=8)
        self.written = set()
        self.last_motion = None

    def flag(self, source, contrary, reason, targets, original, linked=(), *, streak=False):
        if not source:
            return
        links = set(linked) | {source}
        targets = set(targets)
        old = next((r for r in self.reviews if r.source == source), None)
        prior = ()
        if old:
            links.update(old.links)
            targets.update(old.targets)
            prior = old.earlier + old.contrary
        # One event can be reinterpreted but it cannot be both sides of a
        # replication. Keep earlier failures separate from the latest streak.
        compare = tuple(dict.fromkeys(t for t in contrary if t not in links))
        if not streak:
            compare = tuple(dict.fromkeys(t for t in prior + compare if t not in links))[-4:]
        earlier = tuple(t for t in prior if t not in links and t not in compare)[:4]
        refs = (source,) if source.startswith('t') and source[1:].isdigit() else ()
        observations = tuple(recall(self.history, ref) for ref in refs + compare[-1:])
        times = [int(t[1:]) for t in compare]
        across_reset = len(times) > 1 and any(move(r['action']) == 0
                                              for r in self.history[min(times):max(times)-1])
        review = Review(source, compare, reason, targets, original, links, observations,
                        across_reset, len(self.history), earlier)
        if old:
            if (compare, links, targets) == (old.contrary, old.links, old.targets):
                return
            self.reviews.remove(old)
        self.reviews.append(review)
        for key, note in self.notes.items():
            note.reviews.intersection_update(r.source for r in self.reviews)
            if key in review.targets or review.links.intersection(note.basis + note.nearby):
                note.reviews.add(source)

    def write(self, key, claim, basis=(), nearby=None):
        old = self.notes.get(key)
        same = old is not None and wording(old.claim) == wording(claim)
        # Hypothesis IDs can be repurposed. Do not inherit an unrelated version.
        if key.startswith('hypothesis:') and not same:
            old = None
        if old and key.startswith('rule:') and not same and basis:
            # A numbered rule slot can be reused. Disjoint, explicit citations
            # start a new version chain. An uncited rewrite earns no such reset.
            related = set(old.basis + old.nearby)
            for review in self.reviews:
                if review.source in old.reviews:
                    related.update(review.links, review.contrary, review.earlier)
            if related.isdisjoint(basis):
                old = None
        written = old.written if same else len(self.history) - 1
        note = Note(claim, tuple(basis), written, (nearby,) if nearby and not basis else ())
        if basis and not key.startswith('hypothesis:'):
            self.written.update(basis)
        if old:
            if same and not basis:
                note.basis = old.basis
            # Keep a single fallback. Successive uncited edits cannot bury a cited version.
            note.previous = old.previous
            if not same and (old.basis or not old.previous):
                note.previous = dict(claim=old.claim, basis=old.basis)
            note.nearby = tuple(dict.fromkeys(old.nearby + old.basis + note.nearby))[-4:]
            if not same and not old.reviews and not key.startswith('hypothesis:'):
                # An edit that revisits an old observation in light of a new
                # one may invalidate other advice based on the same event.
                # Reusing a full rule slot for unrelated evidence is harmless.
                shared = [t for t in old.basis if t in note.basis]
                new = [t for t in note.basis if t not in old.basis]
                if shared and new:
                    self.flag(shared[-1], new, 'a related interpretation was revised', [], old.claim, shared)
        for review in self.reviews:
            ref = review.source
            if (review.links.intersection(note.basis + note.nearby)
                    or key in review.targets or (old and ref in old.reviews)):
                # A rewrite alone cannot settle a disagreement. A scoped revision
                # comparing both sides releases only this version of this note.
                counterexamples = set(review.contrary + review.earlier)
                prior = review.links.intersection(note.basis)
                if '@o' in ref:
                    # An opening guess has no event to cite. Require an independent
                    # observation alongside the challenge to ground a correction.
                    prior = set(note.basis) - counterexamples
                compared = prior and counterexamples.intersection(note.basis)
                if old and not same and compared:
                    review.targets.discard(key)
                elif not (same and old.basis == note.basis and ref not in old.reviews):
                    note.reviews.add(ref)
        self.notes[key] = note

    def learn(self, policy, answer, n, advanced):
        """The reply was chosen on o(n-1). Never attach t(n) to a claim in it."""
        self.written.clear()
        edits = answer.get('learning', {})
        basis = edits.get('basis', {})
        nearby = f't{n-1}' if n > 1 else None
        if 'challenge' in edits:
            challenge = edits['challenge']
            key = challenge['target']
            old = self.notes[key]
            refs = old.basis or old.nearby
            source = refs[-1] if refs else f'{key}@o{old.written}'
            self.flag(source, [challenge['after']], challenge['difference'], [], old.claim, refs)
            old.reviews.add(source)
        for h in answer.get('hypotheses', ()):
            key = 'hypothesis:' + h['id']
            old = self.notes.get(key)
            refs = tuple(dict.fromkeys('t' + t[1:] for t in h['evidence_ids'] if t != 'o0'))
            if h['status'] == 'contradicted':
                # The temporary list may have dropped the original claim long
                # before the model finds the counterexample.
                previous = old.basis if old and wording(old.claim) == wording(h['statement']) else ()
                if not previous:
                    previous = tuple(f't{item.source.n}' for item in policy.interactions.saved
                                     if item.claim['id'] == h['id'] and item.claim['statement'] == h['statement'])
                contrary = [t for t in refs if t not in previous]
                if previous and contrary:
                    self.flag(previous[-1], contrary, 'model disputed its earlier claim', [], h['statement'], previous)
            self.write(key, h['statement'], refs)
        active = {'hypothesis:' + h['id'] for h in policy.hypotheses}
        for store, prefix in ((policy.lessons, 'loss:'), (policy.idle, 'idle:')):
            for item in store:
                key = prefix + item['after']
                active.add(key)
                if key not in self.notes:
                    name = 'game_over_lesson' if prefix == 'loss:' else 'no_effect_lesson'
                    self.write(key, item['rule'] + ' ' + item['applies_when'],
                               basis.get(name, ()), item['after'])
        for key in list(self.notes):
            if key.startswith(('hypothesis:', 'loss:', 'idle:')) and key not in active:
                del self.notes[key]
        notes = answer.get('rule_notes', ())
        added = len(policy.rules) - sum(not r['replaces'] for r in notes)
        for i, r in enumerate(notes):
            if not r['replaces']:
                added += 1
            self.write(f"rule:{r['replaces'] or added}", r['rule'], basis.get(f'rule_notes.{i}', ()), nearby)
        if 'thing_note' in answer:
            thing = answer['thing_note']
            self.write('thing:' + thing['look'], thing['does'], basis.get('thing_note', ()), nearby)
        if 'level_brief' in answer:
            self.write('brief', ' '.join(answer['level_brief'][k] for k in ('won_by', 'different', 'why', 'first')),
                       basis.get('level_brief', ()), nearby)
        if not policy.experiment.open:
            self.notes.pop('test', None)
        elif 'fixed' in edits.get('test', {}):
            self.write('test', edits['test']['fixed'], basis.get('test', ()), nearby)
        if advanced:
            self.notes.pop('brief', None)

    def observe(self, policy, n):
        memory = policy.interactions
        self.last_motion = None
        if memory.recent and memory.recent[-1].n == n:
            trial = memory.recent[-1]
            if len(trial.keys) > 1 and len(self.history[-1]['after']['frames']) >= 3:
                self.history[-1]['gesture'] = trial.keys
            if trial.path:
                self.last_motion = measured(trial)
        # A cue is rate limited. Check the underlying trials even on a
        # suppressed cue or when another interaction was shown instead.
        for item in memory.saved:
            source = f't{item.source.n}'
            if len(item.misses) == 2 and item.misses[-1][0].n == n:
                letter = policy.inventory.names.get(look_of(item.patch.astype(np.uint8) + 1))
                targets = ['thing:' + letter] if letter else []
                self.flag(source, [f't{t.n}' for t, _ in item.misses],
                          'same inputs twice left the matched patch unchanged', targets, item.claim['statement'],
                          streak=True)

    def prompt(self, evidence):
        active = {r.source for r in self.reviews}
        recalled = evidence.get('interaction', {}).get('observed')
        visible = {r.source for r in self.reviews if recalled in r.links}
        for key, item in entries(evidence):
            note = self.notes.get(key)
            if not note:
                continue
            if not key.startswith('hypothesis:'):
                item['basis'] = note.basis
                if not note.basis:
                    item['provisional'] = True
                if note.previous and (note.reviews or (not note.basis and note.previous['basis'])):
                    item['prior_version'] = note.previous
            if pending := sorted(note.reviews & active):
                item['review'] = pending
                visible.update(pending)
        if self.last_motion:
            evidence['measured'] = self.last_motion
        if self.written:
            evidence['recently_cited'] = [recall(self.history, t) for t in
                                          sorted(self.written, key=lambda t: int(t[1:]), reverse=True)[:2]]
        if not visible:
            return
        reviews = [r for r in reversed(self.reviews) if r.source in visible]
        # Every marker stays interpretable, including those outside the two
        # detailed slots. Do not consume a reminder on a rejected proposal.
        evidence['review_index'] = {
            r.source: dict(compare=r.contrary, **({'earlier': r.earlier} if r.earlier else {}),
                           **({'reinterpretation_only': True} if not r.contrary else {}))
            for r in reviews}
        n = len(self.history)
        fresh = any(r.updated == n for r in reviews)
        returned = any(recalled in r.links for r in reviews)
        if not (fresh or returned):
            return
        reviews.sort(key=lambda r: (recalled in r.links, r.updated), reverse=True)
        evidence['review'] = [
            dict(source=r.source, compare=r.contrary, reason=r.reason, earlier_claim=r.original[:300],
                 includes_recalled_interaction=recalled in r.links,
                 reset_between_misses=r.across_reset, observations=r.observations)
            for r in reviews[:2]]
