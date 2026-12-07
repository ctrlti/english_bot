"""Review schedule and exercise choice.

Only the first answer of a day changes the schedule. Correct: 1 day, 3 days, then
interval * ease. Wrong: back tomorrow, interval down to 30%, ease down by 0.2.
"""

import random
from dataclasses import replace
from datetime import date, timedelta

from app.db import Card

MIN_EASE = 1.3
MAX_EASE = 3.0
MATURE_DAYS = 21
MAX_STAGE = 3

EXERCISES = ["choice_en_ru", "choice_ru_en", "type_en_ru", "type_ru_en"]


def new_card(word_id: int, today: date) -> Card:
    return Card(word_id=word_id, state="learning", stage=0, ease=2.5, interval=0, due=today,
                reps=0, lapses=0, last_reviewed=None, introduced_on=today)


def known_card(word_id: int, today: date) -> Card:
    return replace(new_card(word_id, today), state="known")


def counts_today(card: Card, today: date) -> bool:
    return card.last_reviewed != today


def grade(card: Card, correct: bool, today: date) -> Card:
    """Card after an answer. Later answers on the same day change nothing."""
    if not counts_today(card, today):
        return card
    if correct:
        reps = card.reps + 1
        if reps == 1:
            interval = 1
        elif reps == 2:
            interval = 3
        else:
            interval = max(card.interval + 1, round(card.interval * card.ease))
        return replace(card, reps=reps, interval=interval, due=today + timedelta(days=interval),
                       stage=min(card.stage + 1, MAX_STAGE), last_reviewed=today)
    return replace(
        card,
        lapses=card.lapses + 1,
        ease=max(MIN_EASE, round(card.ease - 0.2, 2)),
        interval=max(1, round(card.interval * 0.3)),
        due=today + timedelta(days=1),
        stage=max(0, card.stage - 1),
        last_reviewed=today,
    )


def pick_exercise(card: Card, rng: random.Random = random) -> str:
    if card.stage < MAX_STAGE:
        return EXERCISES[card.stage]
    # mostly English recall for learned words
    return "type_ru_en" if rng.random() < 0.7 else "type_en_ru"


def is_mature(card: Card) -> bool:
    return card.interval >= MATURE_DAYS
