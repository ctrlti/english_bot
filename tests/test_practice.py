import random
from datetime import date

import pytest

from app import bot, srs, ui
from app.db import Database
from app.trainer import Trainer, set_setting
from tests.test_bot_flow import Harness
from tests.test_trainer import FakeAI

DAY = date(2026, 12, 9)


@pytest.fixture
def db():
    d = Database(":memory:")
    for rank, (w, t) in enumerate([("abandon", "бросать"), ("achieve", "достигать"),
                                   ("adapt", "адаптироваться"), ("afford", "позволить себе")]):
        d.upsert_base_word(w, rank, translation=t, pos="verb")
    return d


@pytest.mark.asyncio
async def test_practice_does_not_change_the_schedule(db):
    t = Trainer(db, FakeAI(), random.Random(1))
    a, b = db.find_word("abandon"), db.find_word("achieve")
    answered = srs.grade(srs.new_card(a.id, DAY), True, DAY)   # learned and answered today
    db.save_card(answered)
    db.save_card(srs.new_card(b.id, DAY))                       # started, never asked
    s = t.start_practice(DAY)
    assert sorted(i["w"] for i in s["queue"]) == [a.id, b.id]
    before = {i: db.get_card(i) for i in (a.id, b.id)}
    while (ex := await t.next(DAY)) is not None:
        assert ex.practice and not ex.counted
        answer = ex.word.translation if ex.kind == "choice_en_ru" else ex.word.word
        wrong = next(i for i, o in enumerate(ex.options) if o != answer)
        right = ex.options.index(answer)
        await t.answer_choice(wrong if ex.word.id == b.id and t.session()["wrong"] == 0 else right, DAY)
    assert {i: db.get_card(i) for i in (a.id, b.id)} == before
    assert t.session()["wrong"] == 1 and t.session()["correct"] == 2  # the miss was asked again


def test_no_practice_without_words_started_today(db):
    t = Trainer(db, FakeAI(), random.Random(1))
    assert t.start_practice(DAY) is None


@pytest.mark.asyncio
async def test_evening_offers_a_review_when_nothing_is_due():
    h = Harness()
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    await h.text("бросать")  # the session ends, nothing is due any more today
    h.ctx.bot_data["config"] = h.ctx.bot_data["config"].__class__(
        **{**h.ctx.bot_data["config"].__dict__, "owner_id": 1})
    await bot.evening_reminder(h.ctx)
    assert h.last() == "Evening review of the 1 words you started today."
    await h.press("practice")
    assert h.sent[-2][0].startswith("Evening review: 1 words.")
    assert "Choose the English word" in h.last() and "(repeat)" not in h.last()
    await h.text("abandon")
    assert h.last().startswith("Evening review done.")
    n = len(h.sent)
    await bot.evening_reminder(h.ctx)  # once a day
    assert len(h.sent) == n


@pytest.mark.asyncio
async def test_nothing_left_offers_the_review():
    h = Harness()
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    await h.text("бросать")
    await h.text(ui.LEARN)
    assert h.last() == "Nothing left for today."
    assert h.buttons() == ["practice"]
