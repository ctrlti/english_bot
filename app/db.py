"""SQLite storage. Schema changes go to MIGRATIONS; PRAGMA user_version tracks what has run."""

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

MIGRATIONS = [
    """
    CREATE TABLE words (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        word TEXT NOT NULL UNIQUE,
        translation TEXT,               -- NULL until the word is enriched
        alternatives TEXT NOT NULL DEFAULT '[]',  -- other accepted Russian answers, JSON list
        example TEXT,
        example_ru TEXT,
        transcription TEXT,
        pos TEXT,
        rank INTEGER NOT NULL DEFAULT 100000,      -- lower comes first
        source TEXT NOT NULL DEFAULT 'base',       -- base | custom
        created_at TEXT NOT NULL
    );

    -- A card exists once the word has been shown to the user.
    CREATE TABLE cards (
        word_id INTEGER PRIMARY KEY REFERENCES words(id) ON DELETE CASCADE,
        state TEXT NOT NULL,            -- learning | known (skipped as already known)
        stage INTEGER NOT NULL DEFAULT 0,
        ease REAL NOT NULL DEFAULT 2.5,
        interval INTEGER NOT NULL DEFAULT 0,
        due TEXT NOT NULL,
        reps INTEGER NOT NULL DEFAULT 0,
        lapses INTEGER NOT NULL DEFAULT 0,
        last_reviewed TEXT,
        introduced_on TEXT NOT NULL
    );
    CREATE INDEX cards_due ON cards(state, due);

    CREATE TABLE reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        word_id INTEGER NOT NULL REFERENCES words(id) ON DELETE CASCADE,
        at TEXT NOT NULL,
        day TEXT NOT NULL,
        exercise TEXT NOT NULL,
        answer TEXT,
        correct INTEGER NOT NULL,
        counted INTEGER NOT NULL        -- 1 if it moved the schedule (first answer of the day)
    );
    CREATE INDEX reviews_day ON reviews(day);

    -- AI verdicts for typed answers, so the same answer is never asked twice.
    CREATE TABLE verdicts (
        word_id INTEGER NOT NULL REFERENCES words(id) ON DELETE CASCADE,
        direction TEXT NOT NULL,
        answer TEXT NOT NULL,
        correct INTEGER NOT NULL,
        PRIMARY KEY (word_id, direction, answer)
    );

    CREATE TABLE kv (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # a memory hint for words that keep being missed, written by the AI once
    "ALTER TABLE words ADD COLUMN hint TEXT;",
]

HARD_LAPSES = 4  # a word missed on this many days counts as hard


@dataclass
class Word:
    id: int
    word: str
    translation: str | None
    alternatives: list[str] = field(default_factory=list)
    example: str | None = None
    example_ru: str | None = None
    transcription: str | None = None
    pos: str | None = None
    rank: int = 100000
    source: str = "base"
    hint: str | None = None


@dataclass
class Card:
    word_id: int
    state: str
    stage: int
    ease: float
    interval: int
    due: date
    reps: int
    lapses: int
    last_reviewed: date | None
    introduced_on: date


def _word(row: sqlite3.Row) -> Word:
    return Word(
        id=row["id"], word=row["word"], translation=row["translation"],
        alternatives=json.loads(row["alternatives"]), example=row["example"],
        example_ru=row["example_ru"], transcription=row["transcription"], pos=row["pos"],
        rank=row["rank"], source=row["source"], hint=row["hint"],
    )


def _card(row: sqlite3.Row) -> Card:
    return Card(
        word_id=row["word_id"], state=row["state"], stage=row["stage"], ease=row["ease"],
        interval=row["interval"], due=date.fromisoformat(row["due"]), reps=row["reps"],
        lapses=row["lapses"],
        last_reviewed=date.fromisoformat(row["last_reviewed"]) if row["last_reviewed"] else None,
        introduced_on=date.fromisoformat(row["introduced_on"]),
    )


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self):
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
            with self.conn:
                self.conn.executescript(script)
                self.conn.execute(f"PRAGMA user_version = {i}")


    def upsert_base_word(self, word: str, rank: int, **fields: Any):
        """Insert a word from the base list; keep existing data, only fill empty fields."""
        word = word.strip().lower()
        existing = self.find_word(word)
        if existing is None:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO words (word, rank, source, created_at) VALUES (?, ?, 'base', ?)",
                    (word, rank, datetime.now().isoformat(timespec="seconds")),
                )
            existing = self.find_word(word)
        elif existing.source == "base" and rank < existing.rank:
            with self.conn:
                self.conn.execute("UPDATE words SET rank = ? WHERE id = ?", (rank, existing.id))
        empty = {k: v for k, v in fields.items() if v and not getattr(existing, k)}
        if empty:
            self.update_word(existing.id, **empty)

    def add_custom_word(self, word: str, translation: str, **fields: Any) -> Word:
        word = word.strip().lower()
        existing = self.find_word(word)
        if existing:
            self.update_word(existing.id, translation=translation, **fields)
            return self.get_word(existing.id)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO words (word, translation, rank, source, created_at) VALUES (?, ?, 0, 'custom', ?)",
                (word, translation, datetime.now().isoformat(timespec="seconds")),
            )
        if fields:
            self.update_word(cur.lastrowid, **fields)
        return self.get_word(cur.lastrowid)

    def update_word(self, word_id: int, **fields: Any):
        if "alternatives" in fields:
            fields["alternatives"] = json.dumps(fields["alternatives"], ensure_ascii=False)
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.conn:
            self.conn.execute(f"UPDATE words SET {cols} WHERE id = ?", (*fields.values(), word_id))

    def delete_word(self, word_id: int):
        with self.conn:
            self.conn.execute("DELETE FROM words WHERE id = ?", (word_id,))

    def get_word(self, word_id: int) -> Word | None:
        row = self.conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
        return _word(row) if row else None

    def find_word(self, word: str) -> Word | None:
        row = self.conn.execute("SELECT * FROM words WHERE word = ?", (word.strip().lower(),)).fetchone()
        return _word(row) if row else None

    def next_new_words(self, limit: int, exclude: set[int] = frozenset(),
                       translated_only: bool = False) -> list[Word]:
        """Words never shown yet: custom first, then the base list in order."""
        rows = self.conn.execute(
            f"""SELECT w.* FROM words w LEFT JOIN cards c ON c.word_id = w.id
               WHERE c.word_id IS NULL {"AND w.translation IS NOT NULL" if translated_only else ""}
               ORDER BY w.source = 'custom' DESC, w.rank, w.id
               LIMIT ?""",
            (limit + len(exclude),),
        ).fetchall()
        return [w for w in map(_word, rows) if w.id not in exclude][:limit]

    def words_missing_details(self, limit: int) -> list[Word]:
        """Translated words without a part of speech, e.g. from the old hand-made list."""
        rows = self.conn.execute(
            "SELECT * FROM words WHERE translation IS NOT NULL AND pos IS NULL ORDER BY rank LIMIT ?",
            (limit,),
        ).fetchall()
        return [_word(r) for r in rows]

    def new_words_left(self, translated_only: bool = False) -> int:
        cond = "AND w.translation IS NOT NULL" if translated_only else ""
        return self.conn.execute(
            f"SELECT COUNT(*) FROM words w LEFT JOIN cards c ON c.word_id = w.id WHERE c.word_id IS NULL {cond}"
        ).fetchone()[0]

    def random_translations(self, exclude_id: int, pos: str | None, n: int) -> list[str]:
        """Russian translations of other words, preferring the same part of speech."""
        rows = self.conn.execute(
            """SELECT translation FROM words
               WHERE id != ? AND translation IS NOT NULL
               ORDER BY (pos IS ? ) DESC, RANDOM() LIMIT ?""",
            (exclude_id, pos, n * 3),
        ).fetchall()
        return [r[0] for r in rows]

    def random_words(self, exclude_id: int, pos: str | None, n: int) -> list[str]:
        rows = self.conn.execute(
            """SELECT word FROM words WHERE id != ? AND translation IS NOT NULL
               ORDER BY (pos IS ?) DESC, RANDOM() LIMIT ?""",
            (exclude_id, pos, n * 3),
        ).fetchall()
        return [r[0] for r in rows]

    def word_known(self, word: str) -> bool:
        return self.conn.execute("SELECT 1 FROM words WHERE word = ?", (word.lower(),)).fetchone() is not None


    def get_card(self, word_id: int) -> Card | None:
        row = self.conn.execute("SELECT * FROM cards WHERE word_id = ?", (word_id,)).fetchone()
        return _card(row) if row else None

    def save_card(self, c: Card):
        with self.conn:
            self.conn.execute(
                """INSERT INTO cards (word_id, state, stage, ease, interval, due, reps, lapses,
                                      last_reviewed, introduced_on)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(word_id) DO UPDATE SET
                     state = excluded.state, stage = excluded.stage, ease = excluded.ease,
                     interval = excluded.interval, due = excluded.due, reps = excluded.reps,
                     lapses = excluded.lapses, last_reviewed = excluded.last_reviewed""",
                (c.word_id, c.state, c.stage, c.ease, c.interval, c.due.isoformat(), c.reps,
                 c.lapses, c.last_reviewed.isoformat() if c.last_reviewed else None,
                 c.introduced_on.isoformat()),
            )

    def delete_card(self, word_id: int):
        with self.conn:
            self.conn.execute("DELETE FROM cards WHERE word_id = ?", (word_id,))

    def due_word_ids(self, today: date, limit: int) -> list[int]:
        rows = self.conn.execute(
            """SELECT word_id FROM cards WHERE state = 'learning' AND due <= ?
               ORDER BY due, interval, RANDOM() LIMIT ?""",
            (today.isoformat(), limit),
        ).fetchall()
        return [r[0] for r in rows]

    def due_count(self, today: date) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM cards WHERE state = 'learning' AND due <= ?", (today.isoformat(),)
        ).fetchone()[0]

    def started_on(self, day: date) -> list[int]:
        """Words started on that day and still being learned."""
        rows = self.conn.execute(
            "SELECT word_id FROM cards WHERE introduced_on = ? AND state = 'learning'", (day.isoformat(),)
        ).fetchall()
        return [r[0] for r in rows]

    def introduced_today(self, today: date) -> int:
        """Words started today. Words marked as known do not use up the daily limit."""
        return self.conn.execute(
            "SELECT COUNT(*) FROM cards WHERE introduced_on = ? AND state = 'learning'",
            (today.isoformat(),),
        ).fetchone()[0]


    def log_review(self, word_id: int, today: date, exercise: str, answer: str | None,
                   correct: bool, counted: bool) -> int:
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO reviews (word_id, at, day, exercise, answer, correct, counted)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (word_id, datetime.now().isoformat(timespec="seconds"), today.isoformat(),
                 exercise, answer, int(correct), int(counted)),
            )
        return cur.lastrowid

    def mark_review_correct(self, review_id: int):
        with self.conn:
            self.conn.execute("UPDATE reviews SET correct = 1 WHERE id = ?", (review_id,))

    def get_verdict(self, word_id: int, direction: str, answer: str) -> bool | None:
        row = self.conn.execute(
            "SELECT correct FROM verdicts WHERE word_id = ? AND direction = ? AND answer = ?",
            (word_id, direction, answer),
        ).fetchone()
        return bool(row[0]) if row else None

    def set_verdict(self, word_id: int, direction: str, answer: str, correct: bool):
        with self.conn:
            self.conn.execute(
                """INSERT INTO verdicts (word_id, direction, answer, correct) VALUES (?, ?, ?, ?)
                   ON CONFLICT DO UPDATE SET correct = excluded.correct""",
                (word_id, direction, answer, int(correct)),
            )


    def stats(self, today: date) -> dict:
        q = lambda sql, *a: self.conn.execute(sql, a).fetchone()[0]  # noqa: E731
        week_ago = date.fromordinal(today.toordinal() - 6).isoformat()
        week = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(correct), 0) FROM reviews WHERE counted = 1 AND day >= ?",
            (week_ago,),
        ).fetchone()
        days = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT day FROM reviews ORDER BY day DESC").fetchall()]
        return {
            "learning": q("SELECT COUNT(*) FROM cards WHERE state = 'learning' AND interval < 21"),
            "mature": q("SELECT COUNT(*) FROM cards WHERE state = 'learning' AND interval >= 21"),
            "known": q("SELECT COUNT(*) FROM cards WHERE state = 'known'"),
            "due": self.due_count(today),
            "new_left": self.new_words_left(),
            "today_answers": q("SELECT COUNT(*) FROM reviews WHERE day = ?", today.isoformat()),
            "week_total": week[0],
            "week_correct": week[1],
            "streak": _streak(days, today),
            "hard": q("SELECT COUNT(*) FROM cards WHERE state = 'learning' AND lapses >= ?", HARD_LAPSES),
        }

    def hard_words(self, limit: int = 30) -> list[tuple[Word, Card]]:
        rows = self.conn.execute(
            """SELECT w.*, c.lapses AS c_lapses FROM words w JOIN cards c ON c.word_id = w.id
               WHERE c.state = 'learning' AND c.lapses >= ?
               ORDER BY c.lapses DESC, w.word LIMIT ?""",
            (HARD_LAPSES, limit),
        ).fetchall()
        return [(_word(r), self.get_card(r["id"])) for r in rows]

    def week_summary(self, today: date) -> dict:
        """The last 7 days, today included."""
        start = date.fromordinal(today.toordinal() - 6).isoformat()
        q = lambda sql, *a: self.conn.execute(sql, a).fetchone()[0]  # noqa: E731
        answers, correct = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(correct), 0) FROM reviews WHERE counted = 1 AND day >= ?",
            (start,),
        ).fetchone()
        days = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT day FROM reviews ORDER BY day DESC").fetchall()]
        return {
            "days_active": q("SELECT COUNT(DISTINCT day) FROM reviews WHERE day >= ?", start),
            "answers": answers,
            "correct": correct,
            "new": q("SELECT COUNT(*) FROM cards WHERE state = 'learning' AND introduced_on >= ?", start),
            "learning": q("SELECT COUNT(*) FROM cards WHERE state = 'learning' AND interval < 21"),
            "mature": q("SELECT COUNT(*) FROM cards WHERE state = 'learning' AND interval >= 21"),
            "streak": _streak(days, today),
            "hard": [w.word for w, _ in self.hard_words(5)],
        }


    def get(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key: str, value: Any):
        with self.conn:
            if value is None:
                self.conn.execute("DELETE FROM kv WHERE key = ?", (key,))
            else:
                self.conn.execute(
                    "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)),
                )


def _streak(days_desc: list[str], today: date) -> int:
    """Consecutive days with at least one answer, ending today or yesterday."""
    streak = 0
    expected = today.toordinal()
    for d in days_desc:
        o = date.fromisoformat(d).toordinal()
        if streak == 0 and o == expected - 1:
            expected -= 1  # nothing yet today, the streak may still continue from yesterday
        if o != expected:
            break
        streak += 1
        expected -= 1
    return streak
