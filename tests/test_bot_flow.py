"""Drives the Telegram handlers with fake updates and records what the bot sends."""

import random
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from telegram import Chat, Message, Update

from app import bot, ui
from app.config import Config
from app.db import Database
from app.trainer import Trainer, set_setting
from tests.test_trainer import FakeAI

TZ = ZoneInfo("Europe/Warsaw")


class Harness:
    def __init__(self, ai=None):
        self.db = Database(":memory:")
        for rank, (w, t) in enumerate([("abandon", "бросать"), ("achieve", "достигать"),
                                       ("adapt", "адаптироваться"), ("afford", "позволить себе"),
                                       ("argue", "спорить")]):
            self.db.upsert_base_word(w, rank, translation=t, pos="verb", example=f"I {w}.")
        self.sent: list[tuple[str, object]] = []
        self.ai = ai or FakeAI()
        cfg = Config("t", 1, "key", "m", ":memory:", TZ)
        b = SimpleNamespace(send_message=AsyncMock(side_effect=self._send),
                            edit_message_reply_markup=AsyncMock())
        data = {"db": self.db, "trainer": Trainer(self.db, self.ai, random.Random(3)), "config": cfg}
        app = SimpleNamespace(job_queue=MagicMock(jobs=lambda: []), bot_data=data)
        self.ctx = SimpleNamespace(bot=b, application=app, bot_data=data)
        self.edited: list[str] = []

    async def _send(self, chat_id, text, reply_markup=None):
        self.sent.append((text, reply_markup))
        return SimpleNamespace(message_id=len(self.sent))

    def _chat(self):
        async def send(t, reply_markup=None):
            await self._send(1, t, reply_markup)
        return SimpleNamespace(id=1, send_message=send, send_action=AsyncMock())

    async def text(self, t: str):
        async def reply(x, reply_markup=None):
            await self._send(1, x, reply_markup)
        msg = SimpleNamespace(text=t, reply_text=reply)
        upd = SimpleNamespace(message=msg, callback_query=None, effective_chat=self._chat(),
                              effective_user=SimpleNamespace(id=1))
        await bot.on_text(upd, self.ctx)

    async def press(self, data: str, message_id: int | None = None):
        last_text = self.sent[-1][0] if self.sent else ""
        q = SimpleNamespace(
            data=data, answer=AsyncMock(),
            message=SimpleNamespace(text_html=last_text, message_id=message_id),
            edit_message_reply_markup=AsyncMock(),
            edit_message_text=self._edit,
        )
        upd = SimpleNamespace(message=None, callback_query=q, effective_chat=self._chat(),
                              effective_user=SimpleNamespace(id=1))
        await bot.on_button(upd, self.ctx)

    async def _edit(self, t, reply_markup=None):
        self.edited.append(t)

    def last(self) -> str:
        return self.sent[-1][0]

    def keys(self) -> list[str]:
        kb = self.sent[-1][1]
        return [b.text if hasattr(b, "text") else b for row in kb.keyboard for b in row]

    def buttons(self) -> list[str]:
        kb = self.sent[-1][1]
        return [b.callback_data for row in kb.inline_keyboard for b in row] if kb and hasattr(kb, "inline_keyboard") else []


@pytest.mark.asyncio
async def test_full_session():
    h = Harness()
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    assert h.sent[0][0] == "1 new."
    assert "abandon" in h.last() and h.keys() == [ui.LEARN_IT, ui.KNOW_IT, ui.FINISH]

    await h.text(ui.LEARN_IT)
    assert "Choose the translation" in h.last()
    assert "бросать" in h.keys() and ui.DONT_KNOW in h.keys()
    await h.text("бросать")
    # feedback, then the end of the session in its own message, with the main keyboard back
    assert h.sent[-2][0].startswith("Correct\n<b>abandon</b>")
    assert h.last().startswith("Done.")
    assert h.keys() == [ui.LEARN, ui.ADD, ui.PROGRESS, ui.SETTINGS]
    assert h.ctx.bot_data["trainer"].session() is None


@pytest.mark.asyncio
async def test_wrong_choice_is_repeated_and_finish_ends_the_session():
    h = Harness()
    set_setting(h.db, "new_per_day", 2)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    await h.text(ui.KNOW_IT)  # achieve is skipped, adapt comes instead
    assert "adapt" in h.last()
    await h.text(ui.LEARN_IT)
    assert "<b>abandon</b>\nChoose the translation" in h.last()
    await h.text(ui.DONT_KNOW)
    assert h.sent[-2][0].startswith("Answer\n<b>abandon</b>")  # no answer is not a wrong one
    await h.text(ui.FINISH)
    assert h.last().startswith("Done.")
    assert h.ctx.bot_data["trainer"].session() is None


@pytest.mark.asyncio
async def test_typed_answer_and_i_was_right():
    h = Harness(FakeAI(verdict=False))
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    # force a typing exercise for this word
    trainer = h.ctx.bot_data["trainer"]
    s = trainer.session()
    s["current"].update(kind="type_en_ru", options=[])
    h.db.set("session", s)

    await h.text("покинуть")
    wrong_text, wrong_kb = h.sent[-2]
    assert wrong_text.startswith("Wrong")
    ovr = wrong_kb.inline_keyboard[0][0].callback_data
    assert ovr.startswith("ovr:")
    assert "abandon" in h.last()  # asked again in the session
    await h.press(ovr)
    assert "Counted as correct" in h.edited[-1]
    assert "покинуть" in h.db.find_word("abandon").alternatives


@pytest.mark.asyncio
async def test_add_word_by_typing_it():
    h = Harness()
    await h.text("serendipity")
    assert "serendipity" in h.last() and "add:save" in h.buttons()
    await h.press("add:save")
    assert h.last().startswith("Added")
    w = h.db.find_word("serendipity")
    assert w.source == "custom" and h.db.get_card(w.id) is not None


@pytest.mark.asyncio
async def test_existing_word_shows_its_card():
    h = Harness()
    await h.text("achieve")
    assert "not learned yet" in h.last()


@pytest.mark.asyncio
async def test_settings_change():
    h = Harness()
    await h.text(ui.SETTINGS)
    await h.press("set:new:15")
    assert "New words per day: 15" in h.edited[-1]
    await h.press("set:time:off")
    assert "Morning reminder: off" in h.edited[-1]


@pytest.mark.asyncio
async def test_a_button_of_an_old_keyboard_is_not_taken_as_an_answer():
    h = Harness()
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    assert "Choose the translation" in h.last()
    await h.text(ui.LEARN_IT)  # left over from the card keyboard
    assert h.sent[-2][0] == "Here is the current word."
    assert "Choose the translation" in h.last()
    assert h.db.get_card(h.db.find_word("abandon").id).lapses == 0


@pytest.mark.asyncio
async def test_after_an_error_the_current_item_is_shown_again():
    h = Harness()
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    upd = Update(1, message=Message(1, datetime.now(), Chat(1, "private")))
    h.ctx.error = RuntimeError("timed out")
    await bot.on_error(upd, h.ctx)
    assert h.sent[-2][0] == "Something went wrong. Here is the current word."
    assert "Choose the translation" in h.last()


@pytest.mark.asyncio
async def test_new_word_counter_and_what_is_left_after_finish():
    h = Harness()
    set_setting(h.db, "new_per_day", 3)
    await h.text(ui.LEARN)
    assert h.last().startswith("New word 1 of 3")
    await h.text(ui.LEARN_IT)
    assert h.last().startswith("New word 2 of 3")
    await h.text(ui.KNOW_IT)  # known words are not counted
    assert h.last().startswith("New word 2 of 3")
    await h.text(ui.FINISH)
    assert "Left for today: 1 to review, 2 new. Press Learn to continue." in h.last()


@pytest.mark.asyncio
async def test_a_wrong_option_is_called_wrong():
    h = Harness()
    set_setting(h.db, "new_per_day", 1)
    await h.text(ui.LEARN)
    await h.text(ui.LEARN_IT)
    wrong = next(k for k in h.keys()[:4] if k != "бросать")
    await h.text(wrong)
    assert h.sent[-2][0].split(chr(10))[0] == "Wrong"
