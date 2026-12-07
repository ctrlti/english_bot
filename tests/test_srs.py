from datetime import date, timedelta

from app import srs

DAY = date(2026, 12, 7)


def answer(card, correct, day):
    return srs.grade(card, correct, day)


def test_correct_answers_grow_the_interval():
    c = srs.new_card(1, DAY)
    c = answer(c, True, DAY)
    assert (c.interval, c.due) == (1, DAY + timedelta(days=1))
    c = answer(c, True, c.due)
    assert c.interval == 3
    c = answer(c, True, c.due)
    assert c.interval == 8   # 3 * 2.5 rounded
    c = answer(c, True, c.due)
    assert c.interval == 20


def test_only_first_answer_of_the_day_counts():
    c = answer(srs.new_card(1, DAY), True, DAY)
    again = answer(c, True, DAY)
    assert again == c
    wrong_later = answer(c, False, DAY)
    assert wrong_later == c


def test_two_sessions_a_day_do_not_skip_steps():
    c = srs.new_card(1, DAY)
    for _ in range(3):
        c = answer(c, True, DAY)
    assert c.interval == 1 and c.reps == 1


def test_mistake_brings_word_back_tomorrow_without_starting_over():
    c = srs.new_card(1, DAY)
    c = c.__class__(**{**c.__dict__, "reps": 5, "interval": 30, "stage": 3, "last_reviewed": DAY})
    day = DAY + timedelta(days=30)
    c = answer(c, False, day)
    assert c.due == day + timedelta(days=1)
    assert c.interval == 9
    assert c.ease == 2.3
    assert c.stage == 2
    c = answer(c, True, c.due)
    assert c.interval == round(9 * 2.3)


def test_ease_has_a_floor():
    c = srs.new_card(1, DAY)
    for i in range(10):
        c = answer(c, False, DAY + timedelta(days=i))
    assert c.ease == srs.MIN_EASE
    assert c.interval == 1


def test_exercises_get_harder():
    c = srs.new_card(1, DAY)
    seen = [srs.pick_exercise(c)]
    for i in range(3):
        c = answer(c, True, DAY + timedelta(days=100 * i))
        seen.append(srs.pick_exercise(c))
    assert seen[:3] == ["choice_en_ru", "choice_ru_en", "type_en_ru"]
    assert seen[3] in ("type_ru_en", "type_en_ru")
