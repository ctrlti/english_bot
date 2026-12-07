import random
from datetime import date

import pytest

from app.db import Database
from app.trainer import MAX_SKIPPED, Trainer, set_setting

DAY = date(2026, 12, 7)


class DownAI:
    enabled = True

    def __init__(self):
        self.calls = 0

    async def word_info(self, word):
        self.calls += 1
        return None


@pytest.mark.asyncio
async def test_words_are_skipped_without_losing_their_place_when_the_ai_is_down():
    db = Database(":memory:")
    for rank in range(20):
        db.upsert_base_word(f"word{rank}", rank)
    set_setting(db, "new_per_day", 2)
    ai = DownAI()
    t = Trainer(db, ai, random.Random(1))
    t.start(DAY)
    assert await t.next(DAY) is None
    assert ai.calls == 2 + MAX_SKIPPED
    assert db.find_word("word0").rank == 0
    assert [w.word for w in db.next_new_words(2)] == ["word0", "word1"]
