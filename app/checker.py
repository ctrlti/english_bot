"""Answer check without AI.

correct: an accepted translation, also in another form (бросить/бросать, achieved/achieve)
typo:    one or two letters off; may be another word (стоять/стоить), so the AI decides
wrong:   empty or "не знаю"
unsure:  no match, the AI decides
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

DONT_KNOW = {"", "-", "?", "не знаю", "незнаю", "хз", "idk", "pass", "dont know", "don't know"}

_PARENS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_SPLIT = re.compile(r"[,;/]|\bили\b|\bor\b")
_NON_WORD = re.compile(r"[^\w\s'-]")
_EN_PREFIX = re.compile(r"^(to|a|an|the)\s+")


@dataclass(frozen=True)
class Verdict:
    result: str            # correct | typo | wrong | unsure
    matched: str | None = None

    @property
    def ok(self) -> bool:
        return self.result in ("correct", "typo")


def normalize(text: str, lang: str) -> str:
    text = text.lower().replace("ё", "е")
    text = _PARENS.sub(" ", text)
    text = _NON_WORD.sub(" ", text)
    text = " ".join(text.split())
    if lang == "en":
        text = _EN_PREFIX.sub("", text)
    return text


def variants(expected: list[str], lang: str) -> list[str]:
    """Split "бросать, покидать (кого-то)" into separate normalized answers."""
    out = []
    for item in expected:
        if not item:
            continue
        for part in _SPLIT.split(item):
            norm = normalize(part, lang)
            if norm and norm not in out:
                out.append(norm)
    return out


def check(answer: str, expected: list[str], lang: str,
          is_other_word: Callable[[str], bool] = lambda _: False) -> Verdict:
    """lang is the answer's language. is_other_word keeps "effect" from passing as a typo of "affect"."""
    raw = normalize(answer, lang)
    if raw in DONT_KNOW:
        return Verdict("wrong")
    options = variants(expected, lang)
    given = [p for p in variants([answer], lang)] or [raw]

    for g in given:
        for v in options:
            if g == v or _same_word(g, v, lang):
                return Verdict("correct", v)
    for g in given:
        if lang == "en" and is_other_word(g):
            continue
        for v in options:
            if _is_typo(g, v):
                return Verdict("typo", v)
    return Verdict("unsure")


def _same_word(a: str, b: str, lang: str) -> bool:
    """Same word in a different form. Multi-word answers are compared word by word."""
    wa, wb = a.split(), b.split()
    if len(wa) != len(wb):
        return False
    same = _same_ru if lang == "ru" else _same_en
    return all(x == y or same(x, y) for x, y in zip(wa, wb))


def _same_ru(a: str, b: str) -> bool:
    # shared stem of 4+ letters, differing only in the last 3 letters
    if abs(len(a) - len(b)) > 4:
        return False
    p = _common_prefix(a, b)
    return p >= 4 and p >= min(len(a), len(b)) - 3


def _same_en(a: str, b: str) -> bool:
    return a in _en_forms(b) or b in _en_forms(a)


def _en_forms(w: str) -> set[str]:
    forms = {w + "s", w + "es", w + "ed", w + "d", w + "ing", w + "ly"}
    if w.endswith("e"):
        forms.add(w[:-1] + "ing")
    if w.endswith("y"):
        forms |= {w[:-1] + "ies", w[:-1] + "ied", w[:-1] + "ily"}
    if len(w) >= 3 and w[-1] not in "aeiouwy" and w[-2] in "aeiou" and w[-3] not in "aeiou":
        forms |= {w + w[-1] + "ed", w + w[-1] + "ing"}  # stop -> stopped, stopping
    return forms


def _common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _is_typo(a: str, b: str) -> bool:
    n = min(len(a), len(b))
    if n < 4:
        return False
    allowed = 1 if n < 8 else 2
    return _distance(a, b, allowed) <= allowed


def _distance(a: str, b: str, limit: int) -> int:
    """Edit distance counting a swap of two neighbouring letters as one edit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]
