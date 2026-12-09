"""Learning session. Stored in kv "session", so it survives a restart.

Queue items: {"w": word_id, "t": "intro" | "ex"}.
"""

import asyncio
import logging
import random
from dataclasses import dataclass, field, asdict
from datetime import date

from app import srs
from app.ai import AI
from app.checker import Verdict, check
from app.db import HARD_LAPSES, Card, Database, Word

log = logging.getLogger(__name__)

DEFAULT_SETTINGS = {"new_per_day": 10, "remind_at": "09:00", "evening": True}
MAX_REVIEWS_PER_SESSION = 80
REPEAT_GAP = 3          # a missed word comes back after this many other items
NEW_EVERY = 3           # one new word after this many reviews
MAX_SKIPPED = 3         # new words without a translation to skip per session


def get_settings(db: Database) -> dict:
    return {**DEFAULT_SETTINGS, **db.get("settings", {})}


def set_setting(db: Database, key: str, value):
    s = db.get("settings", {})
    s[key] = value
    db.set("settings", s)


@dataclass
class Exercise:
    word: Word
    kind: str                      # one of srs.EXERCISES
    prompt: str                    # what the user sees
    options: list[str] = field(default_factory=list)   # for choice exercises
    counted: bool = True           # False when it is a same-day repeat
    practice: bool = False         # evening review of today's words


@dataclass
class Result:
    word: Word
    correct: bool
    verdict: str                   # correct | typo | wrong | ai_yes | ai_no | choice
    expected: str                  # the answer to show
    review_id: int | None = None
    can_override: bool = False
    hint: str | None = None        # memory hint, shown for hard words
    gave_up: bool = False          # Don't know: no answer rather than a wrong one


class Trainer:
    def __init__(self, db: Database, ai: AI, rng: random.Random | None = None):
        self.db = db
        self.ai = ai
        self.rng = rng or random.Random()
        self._fetching: dict[int, asyncio.Task] = {}  # word id -> running AI lookup

    def session(self) -> dict | None:
        return self.db.get("session")

    def _save(self, s: dict | None):
        self.db.set("session", s)

    def stop(self) -> dict | None:
        s = self.session()
        self._save(None)
        return s

    def available(self, today: date) -> tuple[int, int]:
        """(words due for review, new words left for today)"""
        new_today = max(0, get_settings(self.db)["new_per_day"] - self.db.introduced_today(today))
        left = self.db.new_words_left(translated_only=not self.ai.enabled)
        return self.db.due_count(today), min(new_today, left)

    def start(self, today: date) -> dict:
        due = self.db.due_word_ids(today, MAX_REVIEWS_PER_SESSION)
        _, new_n = self.available(today)
        new = [w.id for w in self.db.next_new_words(new_n, translated_only=not self.ai.enabled)]
        reviews = [{"w": i, "t": "ex"} for i in due]
        self.rng.shuffle(reviews)
        queue: list[dict] = []
        while reviews or new:
            queue.extend(reviews[:NEW_EVERY])
            reviews = reviews[NEW_EVERY:]
            if new:
                queue.append({"w": new.pop(0), "t": "intro"})
        s = {"day": today.isoformat(), "queue": queue, "current": None,
             "correct": 0, "wrong": 0, "new": 0, "last": None}
        self._save(s)
        return s


    async def next(self, today: date) -> Word | Exercise | None:
        """The next intro card (Word) or Exercise; None when the session is over."""
        s = self.session()
        if not s:
            return None
        while s["queue"]:
            item = s["queue"].pop(0)
            word = self.db.get_word(item["w"])
            if word is None:
                continue
            if item["t"] == "intro":
                card = self.db.get_card(word.id)
                if card is not None:
                    continue  # already introduced (e.g. added by hand meanwhile)
                word = await self.ensure_info(word)
                if word is None:
                    # no translation now: take another new word, but stop trying if the AI is down
                    skipped = s.setdefault("skipped", [])
                    skipped.append(item["w"])
                    if len(skipped) <= MAX_SKIPPED:
                        repl = self.db.next_new_words(
                            1, exclude=self._queued_ids(s) | set(skipped),
                            translated_only=not self.ai.enabled)
                        if repl:
                            s["queue"].insert(0, {"w": repl[0].id, "t": "intro"})
                    continue
                s["current"] = {"w": word.id, "t": "intro"}
                self._save(s)
                return word
            card = self.db.get_card(word.id)
            if card is None or card.state != "learning" or not word.translation:
                continue
            ex = self._exercise(word, card, today)
            ex.practice = bool(s.get("practice"))
            s["current"] = {"w": word.id, "t": "ex", "kind": ex.kind, "options": ex.options}
            self._save(s)
            return ex
        s["current"] = None
        self._save(s)
        return None

    @staticmethod
    def _queued_ids(s: dict) -> set[int]:
        return {i["w"] for i in s["queue"]}

    async def ensure_info(self, word: Word) -> Word | None:
        """Fill translation and example of a base word on first use."""
        if word.translation:
            return word
        task = self._fetching.get(word.id)
        if task is None:
            task = asyncio.ensure_future(self._fetch_info(word))
            self._fetching[word.id] = task
            task.add_done_callback(lambda _: self._fetching.pop(word.id, None))
        return await asyncio.shield(task)

    def prefetch(self, count: int = 2):
        """Start looking up the next new words of the session, so their cards come at once."""
        s = self.session()
        if not s:
            return
        upcoming = [i["w"] for i in s["queue"] if i["t"] == "intro"][:count]
        for word_id in upcoming:
            word = self.db.get_word(word_id)
            if word and not word.translation and word_id not in self._fetching:
                task = asyncio.ensure_future(self._fetch_info(word))
                self._fetching[word_id] = task
                task.add_done_callback(lambda _, i=word_id: self._fetching.pop(i, None))

    async def backfill_details(self, batch: int = 10, pause: float = 30) -> int:
        """Add part of speech and transcription to translated words that lack them."""
        done = failures = 0
        while self.ai.enabled:
            words = self.db.words_missing_details(batch)
            if not words:
                break
            found = await self.ai.word_details([(w.word, w.translation) for w in words])
            if found is None:
                failures += 1
                if failures >= 3:
                    log.warning("could not fill word details, will retry on next start")
                    break
                await asyncio.sleep(pause)
                continue
            for w in words:
                d = found.get(w.word)
                if d:
                    self.db.update_word(w.id, pos=d["pos"], transcription=w.transcription or d.get("transcription"))
                    done += 1
                else:
                    self.db.update_word(w.id, pos="other")  # do not ask for it again and again
        return done

    async def _fetch_info(self, word: Word) -> Word | None:
        info = await self.ai.word_info(word.word)
        if not info:
            log.info("no data for %r, skipping it for now", word.word)
            return None
        self.db.update_word(
            word.id, translation=info["translation"], alternatives=info["alternatives"],
            example=info.get("example"), example_ru=info.get("example_ru"),
            transcription=info.get("transcription"), pos=info.get("pos"),
        )
        return self.db.get_word(word.id)

    def _exercise(self, word: Word, card: Card, today: date) -> Exercise:
        kind = srs.pick_exercise(card, self.rng)
        counted = srs.counts_today(card, today) and not self._practice()
        if kind == "choice_en_ru":
            return Exercise(word, kind, word.word, self._options(
                word.translation, self.db.random_translations(word.id, word.pos, 3), "ru"), counted)
        if kind == "choice_ru_en":
            return Exercise(word, kind, word.translation, self._options(
                word.word, self.db.random_words(word.id, word.pos, 3), "en"), counted)
        if kind == "type_en_ru":
            return Exercise(word, kind, word.word, counted=counted)
        return Exercise(word, kind, word.translation, counted=counted)

    def _options(self, right: str, pool: list[str], lang: str) -> list[str]:
        """The right answer and 3 others that do not mean the same."""
        opts = [right]
        for p in pool:
            if len(opts) == 4:
                break
            if not any(check(p, [o], lang).result == "correct" for o in opts):
                opts.append(p)
        self.rng.shuffle(opts)
        return opts

    def learn_new(self, word_id: int, today: date):
        """Start learning a new word and ask it a few items later."""
        if self.db.get_card(word_id) is None:
            self.db.save_card(srs.new_card(word_id, today))
        s = self.session()
        if s:
            s["new"] += 1
            _ask_later(s["queue"], word_id)
            s["current"] = None
            self._save(s)

    def _practice(self) -> bool:
        s = self.session()
        return bool(s and s.get("practice"))

    def start_practice(self, today: date) -> dict | None:
        """Evening review of the words started today. It does not move them in the schedule."""
        ids = self.db.started_on(today)
        if not ids:
            return None
        self.rng.shuffle(ids)
        s = {"day": today.isoformat(), "queue": [{"w": i, "t": "ex"} for i in ids], "current": None,
             "correct": 0, "wrong": 0, "new": 0, "last": None, "practice": True}
        self._save(s)
        return s

    def queue_added(self, word_id: int, today: date):
        """Start learning a word added by hand, also in the running session."""
        if self.db.get_card(word_id) is None:
            self.db.save_card(srs.new_card(word_id, today))
        s = self.session()
        if s and not any(i["w"] == word_id and i["t"] == "ex" for i in s["queue"]):
            _ask_later(s["queue"], word_id)
            self._save(s)

    def mark_known(self, word_id: int, today: date):
        self.db.save_card(srs.known_card(word_id, today))
        s = self.session()
        if s:
            s["current"] = None
            # replace it so today's number of new words stays the same
            repl = self.db.next_new_words(1, exclude=self._queued_ids(s) | {word_id},
                                          translated_only=not self.ai.enabled)
            if repl:
                s["queue"].insert(0, {"w": repl[0].id, "t": "intro"})
            self._save(s)

    def current(self) -> dict | None:
        s = self.session()
        return s["current"] if s else None

    async def answer_choice(self, idx: int | None, today: date) -> Result | None:
        cur = self.current()
        if not cur or cur["t"] != "ex" or not cur["kind"].startswith("choice"):
            return None
        word = self.db.get_word(cur["w"])
        right = word.translation if cur["kind"] == "choice_en_ru" else word.word
        given = cur["options"][idx] if idx is not None and 0 <= idx < len(cur["options"]) else None
        correct = given == right
        r = self._record(word, cur["kind"], given, correct, "choice" if correct else "wrong",
                         right, today, can_override=False)
        return await self._add_hint(r)

    async def answer_text(self, text: str, today: date) -> Result | None:
        cur = self.current()
        if not cur or cur["t"] != "ex":
            return None
        word = self.db.get_word(cur["w"])
        kind = cur["kind"]
        if kind.startswith("choice"):
            # typed instead of tapped
            kind = "type_en_ru" if kind == "choice_en_ru" else "type_ru_en"
        verdict = await self.judge(word, kind, text)
        expected = word.translation if kind == "type_en_ru" else word.word
        correct = verdict in ("correct", "typo", "ai_yes")
        r = self._record(word, kind, text, correct, verdict, expected, today,
                         can_override=not correct and verdict != "wrong")
        return await self._add_hint(r)

    async def _add_hint(self, r: Result) -> Result:
        """After a miss on a hard word, show a way to remember it (asked from the AI once)."""
        if r.correct:
            return r
        card = self.db.get_card(r.word.id)
        if card.lapses < HARD_LAPSES:
            return r
        if not r.word.hint:
            hint = await self.ai.memory_hint(r.word.word, r.word.translation)
            if hint:
                self.db.update_word(r.word.id, hint=hint)
                r.word.hint = hint
        r.hint = r.word.hint
        return r

    async def judge(self, word: Word, kind: str, text: str) -> str:
        direction = "en_ru" if kind == "type_en_ru" else "ru_en"
        if direction == "en_ru":
            v: Verdict = check(text, [word.translation, *word.alternatives], "ru")
        else:
            v = check(text, [word.word], "en", lambda w: w != word.word and self.db.word_known(w))
        if v.result in ("correct", "wrong"):
            return v.result
        key = " ".join(text.lower().split())
        cached = self.db.get_verdict(word.id, direction, key)
        if cached is not None:
            return "ai_yes" if cached else "ai_no"
        ai = await self.ai.judge(word.word, ", ".join([word.translation, *word.alternatives]),
                                 direction, text)
        if ai is None:
            # without AI only a close spelling passes
            return "typo" if v.result == "typo" else "ai_no"
        self.db.set_verdict(word.id, direction, key, ai)
        if ai and v.result == "typo":
            return "typo"
        return "ai_yes" if ai else "ai_no"

    def _record(self, word: Word, kind: str, given: str | None, correct: bool, verdict: str,
                expected: str, today: date, can_override: bool) -> Result:
        s = self.session()
        card = self.db.get_card(word.id)
        # the evening review is practice: the schedule stays as the day's answers left it
        counted = srs.counts_today(card, today) and not s.get("practice")
        if counted:
            self.db.save_card(srs.grade(card, correct, today))
        review_id = self.db.log_review(word.id, today, kind, given, correct, counted)
        s["correct" if correct else "wrong"] += 1
        if not correct:
            _ask_later(s["queue"], word.id)
        s["current"] = None
        s["last"] = {"review_id": review_id, "w": word.id, "kind": kind, "answer": given,
                     "counted": counted, "card_before": _card_json(card)}
        self._save(s)
        # "wrong" from a typed answer means "не знаю"/empty; a choice has no option then
        gave_up = not correct and (given is None or (kind.startswith("type") and verdict == "wrong"))
        return Result(word, correct, verdict, expected, review_id, can_override, gave_up=gave_up)

    def override(self, review_id: int, today: date) -> Word | None:
        """Count the last wrong answer as correct and accept it from now on."""
        s = self.session()
        last = s and s.get("last")
        if not last or last["review_id"] != review_id:
            return None
        word = self.db.get_word(last["w"])
        before = _card_from_json(last["card_before"])
        self.db.save_card(srs.grade(before, True, today) if last["counted"] else before)
        self.db.mark_review_correct(review_id)
        direction = "en_ru" if last["kind"] == "type_en_ru" else "ru_en"
        answer = " ".join((last["answer"] or "").lower().split())
        if answer:
            self.db.set_verdict(word.id, direction, answer, True)
            if direction == "en_ru" and answer not in word.alternatives:
                self.db.update_word(word.id, alternatives=[*word.alternatives, last["answer"].strip()])
        # drop the repeat that the wrong answer queued
        for i, item in enumerate(s["queue"]):
            if item["w"] == word.id and item["t"] == "ex":
                del s["queue"][i]
                break
        s["wrong"] -= 1
        s["correct"] += 1
        s["last"] = None
        self._save(s)
        return word


def _ask_later(queue: list[dict], word_id: int):
    """Queue an exercise a few items ahead, behind the ones queued the same way before it."""
    i = min(REPEAT_GAP, len(queue))
    while i < len(queue) and queue[i].get("later"):
        i += 1
    queue.insert(i, {"w": word_id, "t": "ex", "later": True})


def _card_json(c: Card) -> dict:
    d = asdict(c)
    for k in ("due", "last_reviewed", "introduced_on"):
        d[k] = d[k].isoformat() if d[k] else None
    return d


def _card_from_json(d: dict) -> Card:
    d = dict(d)
    for k in ("due", "last_reviewed", "introduced_on"):
        d[k] = date.fromisoformat(d[k]) if d[k] else None
    return Card(**d)
