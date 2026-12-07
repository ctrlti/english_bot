"""Loads the word lists on start when they have changed."""

import hashlib
import logging
from pathlib import Path

from app.db import Database

log = logging.getLogger(__name__)

DATA = Path(__file__).resolve().parent.parent / "data"
SPOKEN_EVERY = 4  # every 4th new word is a phrase or phrasal verb


def read_list(name: str) -> list[str]:
    out, seen = [], set()
    for line in (DATA / name).read_text(encoding="utf-8").splitlines():
        w = line.strip().lower()
        if w and not w.startswith("#") and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def ordered_words() -> list[tuple[str, dict]]:
    """(word, known fields) in the order new words are shown."""
    from data.legacy_words import WORDS as LEGACY

    general = [(w, {}) for w in read_list("words_general.txt")]
    seen = {w for w, _ in general}
    general += [(w.lower(), {"translation": t, "example": e}) for w, t, e in LEGACY if w.lower() not in seen]
    legacy = {w.lower(): {"translation": t, "example": e} for w, t, e in LEGACY}
    general = [(w, legacy.get(w, f)) for w, f in general]
    spoken = [(w, {}) for w in read_list("words_spoken.txt") if w not in seen]

    out = []
    while general or spoken:
        out.extend(general[:SPOKEN_EVERY - 1])
        general = general[SPOKEN_EVERY - 1:]
        if spoken:
            out.append(spoken.pop(0))
    return out


def seed(db: Database):
    words = ordered_words()
    digest = hashlib.sha1(repr(words).encode()).hexdigest()
    if db.get("seed_digest") == digest:
        return
    for rank, (w, fields) in enumerate(words, start=1):
        db.upsert_base_word(w, rank, **fields)
    db.set("seed_digest", digest)
    log.info("base word list loaded: %d words", len(words))
