import asyncio
import random
from datetime import date

import pytest

from app import srs
from app.db import Database
from app.trainer import Trainer, set_setting

DAY = date(2026, 12, 8)


class SlowAI:
    enabled = True

    def __init__(self):
        self.info_calls = []

    async def word_info(self, word):
        self.info_calls.append(word)
        await asyncio.sleep(0.05)
        return {"word": word, "translation": f"перевод-{word}", "alternatives": [], "pos": "noun"}

    async def word_details(self, items):
        pos = {"available": "adjective", "benefit": "noun", "career": "noun",
               "approach": "noun", "evidence": "noun", "involve": "verb"}
        return {w: {"word": w, "pos": pos[w], "transcription": "x"} for w, _ in items if w in pos}


@pytest.fixture
def db():
    d = Database(":memory:")
    for rank, (w, t) in enumerate([("available", "доступный"), ("benefit", "польза"), ("career", "карьера"),
                                   ("approach", "подход"), ("evidence", "доказательство"),
                                   ("involve", "вовлекать"), ("mystery", "тайна")]):
        d.upsert_base_word(w, rank, translation=t)
    return d


@pytest.mark.asyncio
async def test_backfill_adds_part_of_speech_and_marks_the_rest(db):
    t = Trainer(db, SlowAI(), random.Random(1))
    assert await t.backfill_details(batch=3) == 6
    assert db.find_word("benefit").pos == "noun"
    assert db.find_word("mystery").pos == "other"  # not returned: not asked again
    assert db.words_missing_details(10) == []


@pytest.mark.asyncio
async def test_choices_use_the_same_part_of_speech(db):
    t = Trainer(db, SlowAI(), random.Random(1))
    await t.backfill_details()
    w = db.find_word("benefit")
    ex = t._exercise(w, srs.new_card(w.id, DAY), DAY)
    assert sorted(ex.options) == sorted(["польза", "карьера", "подход", "доказательство"])


@pytest.mark.asyncio
async def test_prefetch_looks_up_next_words_once(db):
    for rank, w in enumerate(["alpha", "beta", "gamma"], start=100):
        db.upsert_base_word(w, rank)
    db.conn.execute("UPDATE words SET rank = rank + 1000 WHERE translation IS NOT NULL")
    set_setting(db, "new_per_day", 3)
    ai = SlowAI()
    t = Trainer(db, ai, random.Random(1))
    t.start(DAY)
    t.prefetch(count=2)
    first = await t.next(DAY)  # waits for the running lookup instead of starting another
    await asyncio.sleep(0.1)
    assert first.word == "alpha"
    assert sorted(ai.info_calls) == ["alpha", "beta"]
    assert db.find_word("beta").translation == "перевод-beta"
