"""Telegram handlers and reminders. The learning logic is in trainer.py."""

import logging
import re
from datetime import date, datetime, time

import httpx
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.request import HTTPXRequest
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler,
                          CommandHandler, ContextTypes, Defaults, MessageHandler, TypeHandler,
                          filters)

from app import ui
from app.ai import AI
from app.config import Config
from app.db import Database
from app.seed import seed
from app.trainer import Exercise, Trainer, get_settings, set_setting

log = logging.getLogger(__name__)

EVENING = time(20, 0)
WEEKLY = time(19, 0)  # on Sundays
LOOKS_ENGLISH = re.compile(r"^[A-Za-z][A-Za-z '\-]{0,60}$")


def deps(ctx: ContextTypes.DEFAULT_TYPE) -> tuple[Database, Trainer, Config]:
    d = ctx.bot_data
    return d["db"], d["trainer"], d["config"]


def today(ctx) -> date:
    return datetime.now(ctx.bot_data["config"].tz).date()


async def send_next(ctx, chat_id: int, note: str | None = None):
    """Send the next item of the session, after an optional note in its own message."""
    db, trainer, _ = deps(ctx)
    if note:
        await ctx.bot.send_message(chat_id, note)
    item = await trainer.next(today(ctx))
    if item is None:
        s = trainer.stop()
        if s:
            await ctx.bot.send_message(chat_id, summary(ctx, s), reply_markup=ui.MAIN_KEYBOARD)
        return
    if isinstance(item, Exercise):
        text, kb = ui.exercise(item)
    else:
        limit = get_settings(db)["new_per_day"]
        n = min(db.introduced_today(today(ctx)) + 1, max(limit, 1))
        text, kb = f"New word {n} of {limit}\n\n" + ui.word_card(item), ui.INTRO_KEYBOARD
    await ctx.bot.send_message(chat_id, text, reply_markup=kb)
    trainer.prefetch()


def summary(ctx, s: dict) -> str:
    db, trainer, _ = deps(ctx)
    day = today(ctx)
    due_tomorrow = db.due_count(date.fromordinal(day.toordinal() + 1))
    return ui.session_summary(s, due_tomorrow, *trainer.available(day))


async def after_answer(ctx, chat_id: int, result):
    text, kb = ui.result(result)
    await ctx.bot.send_message(chat_id, text, reply_markup=kb)
    await send_next(ctx, chat_id)


async def drop_buttons(update: Update, new_text: str | None = None):
    q = update.callback_query
    try:
        if new_text is None:
            await q.edit_message_reply_markup(None)
        else:
            await q.edit_message_text(new_text)
    except BadRequest:
        pass  # message too old or unchanged


async def cmd_start(update: Update, ctx):
    db, _, _ = deps(ctx)
    db.set("input", None)
    await update.message.reply_text(ui.WELCOME, reply_markup=ui.MAIN_KEYBOARD)


async def resend_current(ctx, chat_id: int, note: str):
    """Show the unanswered item again, as a new message with its keyboard."""
    db, trainer, _ = deps(ctx)
    s = trainer.session()
    if s and s["current"]:
        s["queue"].insert(0, {"w": s["current"]["w"], "t": s["current"]["t"]})
        s["current"] = None
        db.set("session", s)
    await send_next(ctx, chat_id, note=note)


async def learn(update: Update, ctx):
    db, trainer, _ = deps(ctx)
    db.set("input", None)
    chat_id = update.effective_chat.id
    s = trainer.session()
    if s and s.get("day") == today(ctx).isoformat() and (s["queue"] or s["current"]):
        return await resend_current(ctx, chat_id, "Continuing.")
    due, new = trainer.available(today(ctx))
    if not due and not new:
        trainer.stop()
        kb = ui.PRACTICE_BTN if db.started_on(today(ctx)) else None
        await ctx.bot.send_message(chat_id, "Nothing left for today.", reply_markup=kb)
        return
    trainer.start(today(ctx))
    await ctx.bot.send_message(chat_id, ui.counts(due, new).capitalize() + ".")
    await send_next(ctx, chat_id)


async def progress(update: Update, ctx):
    db, _, _ = deps(ctx)
    st = db.stats(today(ctx))
    await update.effective_chat.send_message(ui.progress(st), reply_markup=ui.progress_keyboard(st))


async def settings(update: Update, ctx):
    db, _, _ = deps(ctx)
    text, kb = ui.settings(get_settings(db))
    await update.effective_chat.send_message(text, reply_markup=kb)


async def add_prompt(update: Update, ctx):
    db, _, _ = deps(ctx)
    db.set("input", {"mode": "add"})
    await update.message.reply_text("Send an English word or phrase.")


async def stop(update: Update, ctx):
    db, trainer, _ = deps(ctx)
    s = trainer.stop()
    if update.callback_query:
        await drop_buttons(update)
    if s:
        await update.effective_chat.send_message(summary(ctx, s), reply_markup=ui.MAIN_KEYBOARD)
    else:
        await update.effective_chat.send_message("No session is running.", reply_markup=ui.MAIN_KEYBOARD)


async def on_text(update: Update, ctx):
    db, trainer, _ = deps(ctx)
    text = update.message.text.strip()
    chat_id = update.effective_chat.id
    day = today(ctx)
    cur = trainer.current()

    # bottom keyboard of the session
    if text == ui.FINISH:
        return await stop(update, ctx)
    if cur and cur["t"] == "intro" and text in (ui.LEARN_IT, ui.KNOW_IT):
        if text == ui.LEARN_IT:
            trainer.learn_new(cur["w"], day)
        else:
            trainer.mark_known(cur["w"], day)
        return await send_next(ctx, chat_id)
    if cur and cur["t"] == "ex" and text == ui.HINT:
        return await update.message.reply_text(ui.hint(db.get_word(cur["w"]).word))
    if cur and cur["t"] == "ex" and text == ui.DONT_KNOW:
        if cur["kind"].startswith("choice"):
            result = await trainer.answer_choice(None, day)
        else:
            result = await trainer.answer_text("", day)
        return await after_answer(ctx, chat_id, result)
    if text in (ui.LEARN_IT, ui.KNOW_IT, ui.HINT, ui.DONT_KNOW):
        # a button of an older keyboard, e.g. after an error: never take it as an answer
        if cur:
            return await resend_current(ctx, chat_id, "Here is the current word.")
        return await update.message.reply_text("No session is running.", reply_markup=ui.MAIN_KEYBOARD)

    menu = {ui.LEARN: learn, ui.ADD: add_prompt, ui.PROGRESS: progress, ui.SETTINGS: settings}
    if text in menu:
        return await menu[text](update, ctx)

    mode = db.get("input")
    if mode:
        db.set("input", None)
        if mode["mode"] == "add":
            return await lookup(update, ctx, text)
        if mode["mode"] == "custom_tr":
            return await save_pending(update, ctx, translation=text)
        if mode["mode"] == "edit_tr":
            db.update_word(mode["w"], translation=text, alternatives=[])
            w = db.get_word(mode["w"])
            await update.message.reply_text(f"Saved: <b>{ui.esc(w.word)}</b> - {ui.esc(text)}")
            return

    if cur and cur["t"] == "ex":
        if text in cur.get("options", []):
            result = await trainer.answer_choice(cur["options"].index(text), day)
        else:
            # the check may wait for the AI for several seconds
            await update.effective_chat.send_action("typing")
            result = await trainer.answer_text(text, day)
        return await after_answer(ctx, chat_id, result)
    if cur and cur["t"] == "intro":
        await update.message.reply_text(f"Choose {ui.LEARN_IT} or {ui.KNOW_IT}.", reply_markup=ui.INTRO_KEYBOARD)
        return
    if LOOKS_ENGLISH.match(text):
        return await lookup(update, ctx, text)
    await update.message.reply_text("Send an English word to add it.",
                                     reply_markup=ui.MAIN_KEYBOARD)


async def lookup(update: Update, ctx, text: str):
    db, trainer, _ = deps(ctx)
    word = db.find_word(text)
    if word and word.translation:
        msg, kb = ui.lookup_card(word, db.get_card(word.id))
        return await update.message.reply_text(msg, reply_markup=kb)
    await update.effective_chat.send_action("typing")
    info = await trainer.ai.word_info(text)
    if info:
        info["word"] = info["word"].strip().lower()
        existing = db.find_word(info["word"])
        if existing and existing.translation:  # spelling fixed to a word we already have
            msg, kb = ui.lookup_card(existing, db.get_card(existing.id))
            return await update.message.reply_text(msg, reply_markup=kb)
        db.set("pending_add", info)
        msg, kb = ui.pending_card(info)
        return await update.message.reply_text(msg, reply_markup=kb)
    db.set("pending_add", {"word": text.lower()})
    db.set("input", {"mode": "custom_tr"})
    await update.message.reply_text(f"No translation found for <b>{ui.esc(text)}</b>. Send your own.")


async def save_pending(update: Update, ctx, translation: str | None = None):
    db, trainer, _ = deps(ctx)
    info = db.get("pending_add")
    if not info:
        return await update.effective_chat.send_message("Nothing to save. Send the word again.")
    db.set("pending_add", None)
    tr = translation or info["translation"]
    fields = {k: info.get(k) for k in ("example", "example_ru", "transcription", "pos") if info.get(k)}
    if not translation:
        fields["alternatives"] = info.get("alternatives") or []
    w = db.add_custom_word(info["word"], tr, **fields)
    trainer.queue_added(w.id, today(ctx))
    await update.effective_chat.send_message(f"Added: <b>{ui.esc(w.word)}</b> - {ui.esc(tr)}")


async def on_button(update: Update, ctx):
    db, trainer, _ = deps(ctx)
    q = update.callback_query
    data = q.data
    chat_id = update.effective_chat.id
    day = today(ctx)
    await q.answer()

    if data == "learn":
        await drop_buttons(update)
        return await learn(update, ctx)
    if data == "stop":
        return await stop(update, ctx)
    if data == "noop":
        return
    if data == "practice":
        await drop_buttons(update)
        return await start_practice(ctx, chat_id)
    if data == "hard":
        return await ctx.bot.send_message(chat_id, ui.hard_words(db.hard_words()))
    if data.startswith("ovr:"):
        w = trainer.override(int(data[4:]), day)
        if w is None:
            await drop_buttons(update)
            return
        await drop_buttons(update, q.message.text_html + "\n\n<i>Counted as correct. The answer is saved.</i>")
        return

    if data.startswith("add:"):
        action = data[4:]
        await drop_buttons(update)
        if action == "save":
            return await save_pending(update, ctx)
        if action == "edit":
            db.set("input", {"mode": "custom_tr"})
            return await ctx.bot.send_message(chat_id, "Send your translation.")
        db.set("pending_add", None)
        return await ctx.bot.send_message(chat_id, "Cancelled.")

    if data.startswith("w:"):
        _, action, wid = data.split(":")
        wid = int(wid)
        w = db.get_word(wid)
        if w is None:
            return await drop_buttons(update)
        await drop_buttons(update)
        if action == "learn" or action == "reset":
            db.delete_card(wid)
            trainer.queue_added(wid, day)
            return await ctx.bot.send_message(chat_id, f"<b>{ui.esc(w.word)}</b> starts over.")
        if action == "edit":
            db.set("input", {"mode": "edit_tr", "w": wid})
            return await ctx.bot.send_message(chat_id, f"New translation for <b>{ui.esc(w.word)}</b>:")
        if action == "del":
            db.delete_word(wid)
            return await ctx.bot.send_message(chat_id, f"Deleted: <b>{ui.esc(w.word)}</b>")

    if data.startswith("set:"):
        parts = data.split(":", 2)
        if parts[1] == "new":
            set_setting(db, "new_per_day", int(parts[2]))
        elif parts[1] == "time":
            set_setting(db, "remind_at", parts[2])
        elif parts[1] == "evening":
            set_setting(db, "evening", not get_settings(db)["evening"])
        schedule_reminders(ctx.application)
        text, kb = ui.settings(get_settings(db))
        try:
            await q.edit_message_text(text, reply_markup=kb)
        except BadRequest:
            pass
        return

    await drop_buttons(update)  # buttons of an older version of the bot


async def morning_reminder(ctx):
    db, trainer, cfg = deps(ctx)
    due, new = trainer.available(today(ctx))
    if due or new:
        await ctx.bot.send_message(cfg.owner_id, f"Today: {ui.counts(due, new)}.", reply_markup=ui.START_BTN)


async def evening_reminder(ctx):
    """Reviews still due, or else a review of the words started today."""
    db, trainer, cfg = deps(ctx)
    day = today(ctx)
    due = db.due_count(day)
    if due:
        await ctx.bot.send_message(cfg.owner_id, f"{due} words left to review today.", reply_markup=ui.START_BTN)
        return
    started = len(db.started_on(day))
    if started and not trainer.session() and db.get("practiced") != day.isoformat():
        await ctx.bot.send_message(cfg.owner_id, f"Evening review of the {started} words you started today.",
                                   reply_markup=ui.PRACTICE_BTN)


async def start_practice(ctx, chat_id: int):
    db, trainer, _ = deps(ctx)
    day = today(ctx)
    s = trainer.session()
    if s and (s["queue"] or s["current"]):
        return await resend_current(ctx, chat_id, "Finish the current session first.")
    s = trainer.start_practice(day)
    if not s:
        return await ctx.bot.send_message(chat_id, "No words were started today.")
    db.set("practiced", day.isoformat())
    await ctx.bot.send_message(chat_id, f"Evening review: {len(s['queue'])} words. It does not change when they come back.")
    await send_next(ctx, chat_id)


async def weekly_summary(ctx):
    db, _, cfg = deps(ctx)
    w = db.week_summary(today(ctx))
    if w["answers"] or w["new"]:
        await ctx.bot.send_message(cfg.owner_id, ui.week_summary(w))


def schedule_reminders(app: Application):
    db, cfg = app.bot_data["db"], app.bot_data["config"]
    jq = app.job_queue
    for job in jq.jobs():
        if job.name in ("morning", "evening", "weekly"):
            job.schedule_removal()
    s = get_settings(db)
    if s["remind_at"] != "off":
        h, m = map(int, s["remind_at"].split(":"))
        jq.run_daily(morning_reminder, time(h, m, tzinfo=cfg.tz), name="morning")
    if s["evening"]:
        jq.run_daily(evening_reminder, EVENING.replace(tzinfo=cfg.tz), name="evening")
    jq.run_daily(weekly_summary, WEEKLY.replace(tzinfo=cfg.tz), days=(0,), name="weekly")


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    log.exception("error while handling an update", exc_info=ctx.error)
    if not (isinstance(update, Update) and update.effective_chat):
        return
    chat_id = update.effective_chat.id
    try:
        if ctx.bot_data["trainer"].session():
            # the session may have moved on without the user seeing it: show where it is now
            await resend_current(ctx, chat_id, "Something went wrong. Here is the current word.")
        else:
            await ctx.bot.send_message(chat_id, "Something went wrong. The error is logged.")
    except Exception:  # noqa: BLE001
        log.exception("could not report the error")


def telegram_request(pool_size: int) -> HTTPXRequest:
    """Longer timeouts than the 5 s defaults, and retries when the connection itself fails.

    httpx retries only connect errors, so a message is never sent twice.
    """
    transport = httpx.AsyncHTTPTransport(
        retries=3, limits=httpx.Limits(max_connections=pool_size, max_keepalive_connections=pool_size))
    return HTTPXRequest(connection_pool_size=pool_size, connect_timeout=15, read_timeout=20,
                        write_timeout=20, pool_timeout=10, httpx_kwargs={"transport": transport})


def build_app(cfg: Config) -> Application:
    db = Database(cfg.db_path)
    seed(db)
    ai = AI(cfg.gemini_api_key, cfg.gemini_model)
    if not ai.enabled:
        log.warning("GEMINI_API_KEY is not set: only words with a translation, no AI checks")

    async def post_init(app: Application):
        schedule_reminders(app)

        async def backfill():
            n = await app.bot_data["trainer"].backfill_details()
            if n:
                log.info("added part of speech and transcription to %d words", n)
        app.create_task(backfill())
        await app.bot.set_my_commands([
            ("learn", "learn words"), ("progress", "progress"),
            ("settings", "settings"), ("stop", "finish the session"), ("start", "help"),
        ])

    app = (Application.builder().token(cfg.telegram_token)
           .request(telegram_request(pool_size=8)).get_updates_request(telegram_request(pool_size=1))
           .defaults(Defaults(parse_mode=ParseMode.HTML, tzinfo=cfg.tz))
           .post_init(post_init).build())
    app.bot_data.update(db=db, trainer=Trainer(db, ai), config=cfg)

    async def owner_only(update: Update, ctx):
        user = update.effective_user
        if user is None or user.id != cfg.owner_id:
            log.info("ignored update from %s", user.id if user else None)
            raise ApplicationHandlerStop

    # private bot: drop updates from anyone but the owner
    app.add_handler(TypeHandler(Update, owner_only), group=-1)
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("learn", learn))
    app.add_handler(CommandHandler("progress", progress))
    app.add_handler(CommandHandler("settings", settings))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CommandHandler("add", add_prompt))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)
    return app

