"""Texts and keyboards. Messages are HTML, so user text goes through esc()."""

from html import escape

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup, ReplyKeyboardMarkup

from app.db import HARD_LAPSES, Card, Word
from app.trainer import Exercise, Result

LEARN, ADD, PROGRESS, SETTINGS = "Learn", "Add word", "Progress", "Settings"
LEARN_IT, KNOW_IT, HINT, DONT_KNOW, FINISH = "Learn it", "I know it", "Hint", "Don't know", "Finish"

MAIN_KEYBOARD = ReplyKeyboardMarkup([[LEARN, ADD], [PROGRESS, SETTINGS]], resize_keyboard=True)

NEW_PER_DAY_CHOICES = [0, 5, 10, 15, 20]
REMIND_CHOICES = ["07:00", "08:00", "09:00", "10:00", "12:00", "18:00", "20:00", "off"]


def esc(s: str | None) -> str:
    return escape(s or "")


def inline(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[B(text, callback_data=data) for text, data in row] for row in rows])


START_BTN = inline([("Start", "learn")])
PRACTICE_BTN = inline([("Review today's words", "practice")])

WELCOME = (
    "<b>Learn</b>: words due for review and today's new words.\n"
    "<b>Add word</b>: or just send an English word.\n"
    "<b>Progress</b>: learned words and streak.\n"
    "<b>Settings</b>: new words per day and reminders.\n\n"
    "A word comes back after 1, 3, 8, 20 days and so on. "
    "A missed word comes back tomorrow and once more in the same session."
)


def word_card(w: Word) -> str:
    head = f"<b>{esc(w.word)}</b>"
    if w.transcription:
        head += f"  [{esc(w.transcription)}]"
    if w.pos:
        head += f"  <i>{esc(w.pos)}</i>"
    lines = [head, esc(w.translation)]
    if w.alternatives:
        lines.append(f"<i>also: {esc(', '.join(w.alternatives))}</i>")
    if w.example:
        lines += ["", f"<i>{esc(w.example)}</i>"]
        if w.example_ru:
            lines.append(esc(w.example_ru))
    return "\n".join(lines)


def keyboard(rows: list[list[str]], placeholder: str | None = None) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True,
                               input_field_placeholder=placeholder)


INTRO_KEYBOARD = keyboard([[LEARN_IT, KNOW_IT], [FINISH]])

TASKS = {
    "choice_en_ru": "Choose the translation",
    "choice_ru_en": "Choose the English word",
    "type_en_ru": "Type the translation",
    "type_ru_en": "Type the English word",
}


def exercise(ex: Exercise) -> tuple[str, ReplyKeyboardMarkup]:
    text = f"<b>{esc(ex.prompt)}</b>\n{TASKS[ex.kind]}"
    if not ex.counted and not ex.practice:
        text += " (repeat)"
    if ex.options:
        # two columns unless an option is too long to fit half the width
        per_row = 2 if max(map(len, ex.options)) <= 18 else 1
        rows = [ex.options[i:i + per_row] for i in range(0, len(ex.options), per_row)]
        rows.append([DONT_KNOW, FINISH])
        return text, keyboard(rows)
    bottom = [HINT, DONT_KNOW, FINISH] if ex.kind == "type_ru_en" else [DONT_KNOW, FINISH]
    return text, keyboard([bottom], TASKS[ex.kind])


def hint(word: str) -> str:
    shown = " ".join(c if i == 0 or c in " -" else "_" for i, c in enumerate(word))
    return f"<code>{esc(shown)}</code>  {len(word.replace(' ', ''))} letters"


def result(r: Result) -> tuple[str, InlineKeyboardMarkup | None]:
    w = r.word
    pair = f"<b>{esc(w.word)}</b> - {esc(w.translation)}"
    if r.verdict == "typo":
        text = f"Correct, spelled <b>{esc(r.expected)}</b>\n{pair}"
    elif r.correct:
        text = f"Correct\n{pair}"
    else:
        text = f"{'Answer' if r.gave_up else 'Wrong'}\n{pair}"
        if w.example:
            text += f"\n<i>{esc(w.example)}</i>"
    if r.hint:
        text += "\n\n<b>Hard word.</b> " + esc(r.hint)
    kb = inline([("I was right", f"ovr:{r.review_id}")]) if r.can_override else None
    return text, kb


def counts(due: int, new: int) -> str:
    return ", ".join(p for p in (f"{due} to review" if due else "", f"{new} new" if new else "") if p)


def session_summary(s: dict, due_tomorrow: int, due_now: int = 0, new_left: int = 0) -> str:
    total = s["correct"] + s["wrong"]
    lines = ["Evening review done." if s.get("practice") else "Done."]
    if total:
        lines.append(f"Correct {s['correct']} of {total} ({round(s['correct'] / total * 100)}%)")
    if s.get("new"):
        lines.append(f"New words: {s['new']}")
    if due_now or new_left:
        # finished early: say what is still waiting today
        lines.append(f"Left for today: {counts(due_now, new_left)}. Press Learn to continue.")
    elif due_tomorrow:
        lines.append(f"Tomorrow: {due_tomorrow} to review")
    return "\n".join(lines)


def progress_keyboard(st: dict) -> InlineKeyboardMarkup:
    row = [("Start", "learn")]
    if st["hard"]:
        row.append(("Hard words", "hard"))
    return inline(row)


def hard_words(items: list) -> str:
    if not items:
        return "No hard words. A word becomes hard after it is missed on " + str(HARD_LAPSES) + " days."
    lines = ["<b>Hard words</b>"]
    for w, card in items:
        lines.append(f"\n<b>{esc(w.word)}</b> - {esc(w.translation)}  (missed {card.lapses} times)")
        if w.hint:
            lines.append(f"<i>{esc(w.hint)}</i>")
    return "\n".join(lines)


def week_summary(w: dict) -> str:
    acc = f"{round(w['correct'] / w['answers'] * 100)}%" if w["answers"] else "-"
    lines = [
        "<b>Week</b>",
        "",
        f"Days with practice: {w['days_active']} of 7",
        f"Answers: {w['answers']}, correct: {acc}",
        f"New words started: {w['new']}",
        f"Learning: {w['learning']}, learned: {w['mature']}",
        f"Streak: {w['streak']} day{'' if w['streak'] == 1 else 's'}",
    ]
    if w["hard"]:
        lines.append("Hardest: " + ", ".join(esc(x) for x in w["hard"]))
    return "\n".join(lines)


def progress(st: dict) -> str:
    acc = f"{round(st['week_correct'] / st['week_total'] * 100)}% of {st['week_total']}" \
        if st["week_total"] else "-"
    return (
        "<b>Progress</b>\n\n"
        f"Learning: {st['learning']}\n"
        f"Learned (interval 21+ days): {st['mature']}\n"
        f"Known before: {st['known']}\n"
        f"New words left: {st['new_left']}\n\n"
        f"Due now: {st['due']}\n"
        f"Answers today: {st['today_answers']}\n"
        f"Accuracy, 7 days: {acc}\n"
        f"Streak: {st['streak']} day{'' if st['streak'] == 1 else 's'}\n"
        f"Hard words (missed on {HARD_LAPSES}+ days): {st['hard']}"
    )


def settings(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "<b>Settings</b>\n\n"
        f"New words per day: {s['new_per_day']}\n"
        f"Morning reminder: {s['remind_at']}\n"
        f"Evening at 20:00, reviews left or a review of today's words: {'on' if s['evening'] else 'off'}"
    )
    mark = lambda cur, v: f"[{v}]" if cur == v else str(v)  # noqa: E731
    new_row = [(mark(s["new_per_day"], n), f"set:new:{n}") for n in NEW_PER_DAY_CHOICES]
    times = [(mark(s["remind_at"], t), f"set:time:{t}") for t in REMIND_CHOICES]
    kb = inline(
        [("New per day", "noop")], new_row,
        [("Morning reminder", "noop")], times[:4], times[4:],
        [(f"Evening reminder: {'on' if s['evening'] else 'off'}", "set:evening")],
    )
    return text, kb


def lookup_card(w: Word, card: Card | None) -> tuple[str, InlineKeyboardMarkup]:
    if card is None:
        status = "not learned yet"
    elif card.state == "known":
        status = "marked as known"
    else:
        status = f"learning, next review {card.due.strftime('%d.%m')}, interval {card.interval} days"
    text = word_card(w) + f"\n\n<i>{status}</i>"
    learn = ("Learn now", f"w:learn:{w.id}") if card is None or card.state == "known" \
        else ("Start over", f"w:reset:{w.id}")
    kb = inline([learn], [("Edit translation", f"w:edit:{w.id}"), ("Delete", f"w:del:{w.id}")])
    return text, kb


def pending_card(info: dict) -> tuple[str, InlineKeyboardMarkup]:
    w = Word(id=0, word=info["word"], translation=info["translation"],
             alternatives=info.get("alternatives") or [], example=info.get("example"),
             example_ru=info.get("example_ru"), transcription=info.get("transcription"),
             pos=info.get("pos"))
    kb = inline([("Save", "add:save"), ("Own translation", "add:edit")], [("Cancel", "add:cancel")])
    return word_card(w), kb
