import random
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app import srs, ui
from app.db import HARD_LAPSES, Database
from app.trainer import Trainer, set_setting
from tests.test_trainer import FakeAI

DAY = date(2026, 12, 13)  # a Sunday


@pytest.fixture
def db():
    d = Database(":memory:")
    for rank, (w, t) in enumerate([("abandon", "бросать"), ("achieve", "достигать"),
                                   ("adapt", "адаптироваться"), ("afford", "позволить себе")]):
        d.upsert_base_word(w, rank, translation=t, pos="verb")
    set_setting(d, "new_per_day", 0)
    return d


async def miss(t, today):
    t.start(today)
    ex = await t.next(today)
    wrong = next(i for i, o in enumerate(ex.options) if o != ex.word.translation)
    r = await t.answer_choice(wrong, today)
    t.stop()
    return r


@pytest.mark.asyncio
async def test_a_hard_word_gets_a_hint_once(db):
    ai = FakeAI()
    t = Trainer(db, ai, random.Random(1))
    w = db.find_word("abandon")
    db.save_card(replace(srs.new_card(w.id, DAY), lapses=HARD_LAPSES - 1, last_reviewed=DAY - timedelta(1)))

    r = await miss(t, DAY)
    assert r.hint == "remember abandon"
    assert "Hard word." in ui.result(r)[0]
    db.save_card(replace(db.get_card(w.id), due=DAY + timedelta(1), stage=0))
    r = await miss(t, DAY + timedelta(1))
    assert r.hint == "remember abandon" and ai.hints == 1  # stored, not asked again


@pytest.mark.asyncio
async def test_no_hint_for_a_word_missed_a_few_times(db):
    ai = FakeAI()
    t = Trainer(db, ai, random.Random(1))
    w = db.find_word("abandon")
    db.save_card(srs.new_card(w.id, DAY))
    r = await miss(t, DAY)
    assert r.hint is None and ai.hints == 0


def test_progress_and_hard_list(db):
    w = db.find_word("adapt")
    db.save_card(replace(srs.new_card(w.id, DAY), lapses=5))
    db.update_word(w.id, hint="adapt - адаптер")
    st = db.stats(DAY)
    assert st["hard"] == 1
    assert "Hard words (missed on 4+ days): 1" in ui.progress(st)
    assert [b.text for b in ui.progress_keyboard(st).inline_keyboard[0]] == ["Start", "Hard words"]
    text = ui.hard_words(db.hard_words())
    assert "<b>adapt</b> - адаптироваться  (missed 5 times)" in text and "адаптер" in text


def test_week_summary(db):
    a, b = db.find_word("abandon"), db.find_word("achieve")
    db.save_card(srs.new_card(a.id, DAY - timedelta(2)))
    db.save_card(srs.new_card(b.id, DAY - timedelta(10)))  # started before this week
    db.log_review(a.id, DAY - timedelta(2), "choice_en_ru", "x", True, True)
    db.log_review(a.id, DAY, "choice_en_ru", "x", False, True)
    db.log_review(a.id, DAY, "choice_en_ru", "x", True, False)  # a repeat, not counted
    w = db.week_summary(DAY)
    assert (w["days_active"], w["answers"], w["correct"], w["new"]) == (2, 2, 1, 1)
    text = ui.week_summary(w)
    assert "Days with practice: 2 of 7" in text and "correct: 50%" in text
