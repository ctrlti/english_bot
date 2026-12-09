# English bot

Private Telegram bot for learning English words with spaced repetition. It answers only its owner.

Python 3.14, python-telegram-bot 22, SQLite, Gemini for translations and answer checks.

## How it works

Bottom keyboard: **Learn**, **Add word**, **Progress**, **Settings**.

**Learn** starts a session: words due for review, then today's new words (one new word after every 3 reviews). An unfinished session survives a restart.

- A new word comes as a card with transcription, translation and example. **Learn it** adds it, **I know it** skips it for good and shows another one. The card says which new word of the day it is (`New word 3 of 10`); known words do not count. Finishing early lists what is left for today.
- During a session the bottom keyboard holds the answer options and **Hint**, **Don't know**, **Finish**; feedback on an answer comes as its own message, then the next word.
- Exercises get harder as a word is learned:
  1. choose the Russian translation from 4 buttons
  2. choose the English word from 4 buttons
  3. type the Russian translation
  4. type the English word, with a **Hint** (first letter and length). Learned words are mostly asked this way.
- A wrong answer shows the right one, and the word comes back 3 items later in the same session.

### Schedule

- Only the first answer of a day moves a word. Repeats after a mistake and second sessions are practice.
- Correct: next review in 1 day, then 3 days, then the interval times ease (2.5 at first): 8, 20, 50 days and so on.
- Wrong: back tomorrow, the interval shrinks to 30% and ease drops by 0.2 (not below 1.3), so a forgotten word does not start from zero.
- A word with an interval of 21+ days counts as learned on the progress screen. It is still reviewed, rarely.

### Answer checks

Without AI:
- case, `ё`/`е`, punctuation, `to` and articles in English, explanations in brackets are ignored
- any listed translation is accepted, also several typed with commas
- other forms of the same word: `бросить` for `бросать`, `приемлемое` for `приемлемый`, `achieved` for `achieve`
- `не знаю`, `-`, `?` or **Don't know** is a wrong answer

Otherwise Gemini decides (synonyms, `покинуть` for `бросать`). A close spelling (`прдполагать`) also goes to Gemini, because it can be another word (`стоять` for `стоить`); without Gemini it passes as a typo. Verdicts are cached per word and answer.

**I was right** under a wrong typed answer counts it as correct and adds the answer to the word's accepted translations.

### Words

- `data/words_general.txt`: about 600 common B1-B2 words. `data/words_spoken.txt`: about 165 phrasal verbs, set phrases and idioms. Every 4th new word is from the spoken list.
- `data/legacy_words.py`: the 189 words of the first version, with translations.
- The lists hold only words. Translation, transcription and example come from Gemini and are stored. The next new words of a session are looked up in advance, so their cards come without waiting. On start the bot fills in the part of speech and transcription of words that lack them (the old list), so the wrong options of a choice are the same part of speech as the answer. After editing the lists, restart the bot: new words are added, progress is kept.
- **Add word**, or just send an English word: the bot shows a card with **Save**, **Own translation** and **Cancel**. A word that is already in the base shows its status with **Learn now** or **Start over**, **Edit translation** and **Delete**.

### Hard words

A word missed on 4 or more days is hard. After a miss on a hard word the feedback adds a way to remember it: the phrases it is typically used in, the difference from a word it is easy to confuse it with, and a new example. Word origins are left out on purpose: the AI often gets them wrong. Gemini writes it once and it is stored. **Progress** shows how many hard words there are, and **Hard words** lists them with their hints.

### Weekly summary

On Sundays at 19:00 the bot sends the week: days with practice, answers and accuracy, new words, learning and learned words, streak and the hardest words. Nothing is sent after a week without practice.

### Evening review

At 20:00, when no reviews are left for the day, the bot offers to go through the words started today once more (**Review today's words**, also under *Nothing left for today*). It is practice: the answers do not change when the words come back. Offered once a day.

### Reminders

**Settings**: new words per day (0 to 20, default 10), morning reminder time or off, evening reminder at 20:00 if reviews are left. Time zone: Europe/Warsaw.

## Configuration

`.env` (see `.env.example`):

```
TELEGRAM_TOKEN=token from @BotFather
OWNER_ID=your Telegram user id
GEMINI_API_KEY=Google AI Studio key
```

Optional: `GEMINI_MODEL` (default `gemini-2.5-flash`), `TZ_NAME`, `DB_PATH`.

## Local development

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # Linux: .venv/bin/python
.venv/Scripts/python -m pytest -q
```

To run the bot locally, use a separate test bot from @BotFather and put its settings in `.env.local` (not in git). It is read instead of `.env` when present:

```
TELEGRAM_TOKEN=test bot token
OWNER_ID=your Telegram user id
GEMINI_API_KEY=...
DB_PATH=data/test.db
```

```bash
.venv/Scripts/python main.py
```

Never run it with the production token: two instances polling one bot take each other's updates.

## Deployment

The bot runs in Docker on the same VPS as nexus-core, as a separate container with its SQLite file in the `english_data` volume. It only makes outbound requests.

`.github/workflows/deploy.yml` runs the tests on every push. On `master` it connects to the server, clones the repository into `~/english_bot` the first time, pulls the code, writes `.env` from the GitHub secrets and rebuilds the container. Nothing has to be set up on the server by hand.

GitHub secrets:

- `SERVER_IP`, `SERVER_USER`, `SSH_PRIVATE_KEY`: the same as in nexus-core
- `TELEGRAM_TOKEN`, `OWNER_ID`, `GEMINI_API_KEY`: the bot settings

Logs: `docker logs english-bot` starts over when a deploy recreates the container. The bot also writes `bot.log` (up to 4 files of 1 MB) next to the database in the volume:

```bash
docker exec english-bot tail -n 100 /var/lib/english-bot/bot.log
```

## Backups

`scripts/backup-db.sh` copies the database to `~/backups/english_<date>.db.gz` and keeps 14 days. Cron:

```
40 2 * * * /home/ubuntu/english_bot/scripts/backup-db.sh >> /home/ubuntu/backups/english-backup.log 2>&1
```

Restore:

```bash
docker compose stop
gunzip -c ~/backups/english_<date>.db.gz > /tmp/english.db
docker cp /tmp/english.db english-bot:/var/lib/english-bot/english.db
docker compose start
```

## Project structure

```
main.py            entry point
app/config.py      settings from .env
app/db.py          SQLite schema, migrations and queries
app/srs.py         review schedule and exercise choice
app/checker.py     answer checks without AI
app/ai.py          Gemini client
app/trainer.py     learning session, independent of Telegram
app/ui.py          texts and keyboards
app/bot.py         Telegram handlers and reminders
app/seed.py        loads the word lists
tests/             unit tests and a handler flow test
```
