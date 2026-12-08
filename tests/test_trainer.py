import random
from datetime import date, timedelta

import pytest

from app import srs
from app.db import Database, Word
from app.trainer import Exercise, Trainer, set_setting

DAY = date(2026, 12, 7)


class FakeAI:
    enabled = True

    def __init__(self, verdict=None):
        self.verdict = verdict
        self.judged = 0

    async def word_info(self, word):
        return {"word": word, "translation": f"перевод-{word}", "alternatives": [],
                "pos": "noun", "example": f"An example with {word}.", "example_ru": "Пример."}

    async def judge(self, *args):
        self.judged += 1
        return self.verdict

    hints = 0

    async def memory_hint(self, english, russian):
        self.hints += 1
        return f"remember {english}"


@pytest.fixture
def db():
    d = Database(":memory:")
    base = [("abandon", "бросать"), ("achieve", "достигать"), ("adapt", "адаптироваться"),
            ("afford", "позволить себе"), ("argue", "спорить"), ("assume", "предполагать")]
    for rank, (w, t) in enumerate(base):
        d.upsert_base_word(w, rank, translation=t, pos="verb")
    d.upsert_base_word("bare", 99)  # no translation yet
    return d


def trainer(db, ai=None):
    return Trainer(db, ai or FakeAI(), random.Random(1))


async def drain_intro(t, item):
    assert isinstance(item, Word)
    t.learn_new(item.id, DAY)


@pytest.mark.asyncio
async def test_new_words_are_introduced_then_asked(db):
    set_setting(db, "new_per_day", 2)
    t = trainer(db)
    t.start(DAY)
    first = await t.next(DAY)
    assert isinstance(first, Word) and first.word == "abandon"
    t.learn_new(first.id, DAY)
    item = await t.next(DAY)
    assert isinstance(item, Word) and item.word == "achieve"
    t.learn_new(item.id, DAY)
    ex = await t.next(DAY)
    assert isinstance(ex, Exercise) and ex.kind == "choice_en_ru"
    assert len(ex.options) == 4 and ex.word.translation in ex.options


@pytest.mark.asyncio
async def test_wrong_answer_repeats_in_session_but_counts_once(db):
    set_setting(db, "new_per_day", 1)
    t = trainer(db)
    t.start(DAY)
    w = await t.next(DAY)
    t.learn_new(w.id, DAY)
    ex = await t.next(DAY)
    wrong = next(i for i, o in enumerate(ex.options) if o != ex.word.translation)
    r = await t.answer_choice(wrong, DAY)
    assert not r.correct
    card = db.get_card(w.id)
    assert card.lapses == 1 and card.due == DAY + timedelta(days=1)

    again = await t.next(DAY)
    assert again.word.id == w.id and not again.counted
    await t.answer_choice(again.options.index(again.word.translation), DAY)
    assert db.get_card(w.id) == card  # the repeat did not move the schedule
    assert await t.next(DAY) is None


@pytest.mark.asyncio
async def test_due_words_come_back(db):
    t = trainer(db)
    w = db.find_word("argue")
    db.save_card(srs.grade(srs.new_card(w.id, DAY), True, DAY))
    set_setting(db, "new_per_day", 0)
    t.start(DAY + timedelta(days=1))
    ex = await t.next(DAY + timedelta(days=1))
    assert ex.word.word == "argue" and ex.counted


@pytest.mark.asyncio
async def test_missing_translation_is_filled_by_ai(db):
    t = trainer(db)
    w = await t.ensure_info(db.find_word("bare"))
    assert w.translation == "перевод-bare"


@pytest.mark.asyncio
async def test_typed_answer_in_other_form_is_accepted_without_ai(db):
    ai = FakeAI(verdict=False)
    t = trainer(db, ai)
    w = db.find_word("abandon")
    card = srs.new_card(w.id, DAY)
    card.stage = 2  # typing EN -> RU
    db.save_card(card)
    set_setting(db, "new_per_day", 0)
    t.start(DAY)
    ex = await t.next(DAY)
    assert ex.kind == "type_en_ru"
    r = await t.answer_text("бросить", DAY)
    assert r.correct and ai.judged == 0


@pytest.mark.asyncio
async def test_i_was_right_undoes_the_mistake_and_remembers_the_answer(db):
    ai = FakeAI(verdict=False)
    t = trainer(db, ai)
    w = db.find_word("abandon")
    card = srs.new_card(w.id, DAY)
    card.stage = 2
    db.save_card(card)
    set_setting(db, "new_per_day", 0)
    t.start(DAY)
    await t.next(DAY)
    r = await t.answer_text("оставить", DAY)
    assert not r.correct and r.can_override
    t.override(r.review_id, DAY)
    c = db.get_card(w.id)
    assert c.lapses == 0 and c.reps == 1
    assert "оставить" in db.get_word(w.id).alternatives
    assert await t.next(DAY) is None  # the repeat was removed
    # the same answer later is accepted without asking the AI
    assert await t.judge(db.get_word(w.id), "type_en_ru", "оставить") == "correct"


@pytest.mark.asyncio
async def test_new_words_are_asked_in_the_order_they_were_learned(db):
    set_setting(db, "new_per_day", 6)
    t = trainer(db)
    t.start(DAY)
    learned, asked = [], []
    while (item := await t.next(DAY)) is not None:
        if isinstance(item, Word):
            learned.append(item.word)
            t.learn_new(item.id, DAY)
        else:
            asked.append(item.word.word)
            await t.answer_choice(item.options.index(item.word.translation), DAY)
    assert asked == learned


@pytest.mark.asyncio
async def test_known_words_do_not_use_up_the_daily_limit(db):
    set_setting(db, "new_per_day", 2)
    t = trainer(db)
    t.start(DAY)
    w = await t.next(DAY)
    t.mark_known(w.id, DAY)
    w = await t.next(DAY)
    t.learn_new(w.id, DAY)
    t.stop()
    # a second session the same day still has one new word left
    due, new = t.available(DAY)
    assert new == 1 and due == 1  # the learned word was not asked yet
