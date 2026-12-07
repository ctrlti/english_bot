import pytest

from app.checker import check, normalize, variants


@pytest.mark.parametrize("answer,expected", [
    ("бросить", "бросать, покидать"),
    ("Приемлемое", "приемлемый"),
    ("достичь", "достигать"),
    ("позволять себе", "позволить себе"),
    ("признавать", "признавать"),
    ("ёлка", "елка"),
    ("оценивать", "оценивать (ситуацию)"),
    ("точный, верный", "точный"),
])
def test_russian_forms_are_correct(answer, expected):
    assert check(answer, [expected], "ru").result == "correct"


@pytest.mark.parametrize("answer,expected", [
    ("прдполагать", "предполагать"),
    ("анализирвоать", "анализировать"),
])
def test_russian_typos(answer, expected):
    assert check(answer, [expected], "ru").result == "typo"


@pytest.mark.parametrize("answer,expected", [
    ("кот", "кит"),  # no typo allowance for short words
    ("покинуть", "бросать"),
])
def test_unrelated_answers_go_to_ai(answer, expected):
    assert check(answer, [expected], "ru").result == "unsure"


@pytest.mark.parametrize("answer,expected", [
    ("предлагать", "предполагать"),
    ("стоять", "стоить"),
    ("привыкать", "привлекать"),
])
def test_russian_different_words_are_not_auto_accepted(answer, expected):
    assert check(answer, [expected], "ru").result in ("typo", "unsure")


@pytest.mark.parametrize("answer", ["", "не знаю", "?", "-"])
def test_dont_know_is_wrong(answer):
    assert check(answer, ["бросать"], "ru").result == "wrong"


def test_alternatives_are_accepted():
    assert check("ценить", ["быть благодарным", "ценить"], "ru").ok


@pytest.mark.parametrize("answer,expected", [
    ("achieve", "achieve"),
    ("to achieve", "achieve"),
    ("achieved", "achieve"),
    ("stopping", "stop"),
    ("studies", "study"),
    ("give up", "give up"),
    ("Give  up!", "give up"),
])
def test_english_correct(answer, expected):
    assert check(answer, [expected], "en").result == "correct"


def test_english_typo():
    assert check("acheive", ["achieve"], "en").result == "typo"


def test_english_other_dictionary_word_is_not_a_typo():
    words = {"effect"}
    assert check("effect", ["affect"], "en", lambda w: w in words).result == "unsure"
    assert check("efect", ["affect"], "en", lambda w: w in words).result != "correct"


def test_normalize_and_variants():
    assert normalize("  To Abandon ", "en") == "abandon"
    assert variants(["бросать, покидать; оставлять/забрасывать"], "ru") == [
        "бросать", "покидать", "оставлять", "забрасывать"]
