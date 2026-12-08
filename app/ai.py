"""Gemini client: word data and answer verdicts."""

import asyncio
import json
import logging

import httpx

log = logging.getLogger(__name__)

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class AI:
    def __init__(self, api_key: str | None, model: str):
        self.api_key = api_key
        self.model = model
        self.client = httpx.AsyncClient(timeout=25)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def _ask_json(self, prompt: str, max_tokens: int = 1024):
        if not self.api_key:
            return None
        config = {
            "temperature": 0.2,
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
        }
        if "2.5" in self.model:
            # thinking tokens count against maxOutputTokens and can leave the reply empty
            config["thinkingConfig"] = {"thinkingBudget": 0}
        body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": config}
        for attempt in range(3):
            try:
                resp = await self.client.post(URL.format(model=self.model),
                                              headers={"x-goog-api-key": self.api_key}, json=body)
            except httpx.HTTPError as e:
                log.warning("Gemini request failed: %r", e)
                return None
            # overloaded or rate limited: these usually pass within seconds
            if resp.status_code not in (429, 500, 503) or attempt == 2:
                break
            await asyncio.sleep(1 + attempt * 2)
        if resp.status_code != 200:
            log.warning("Gemini HTTP %s: %s", resp.status_code, resp.text[:300])
            return None
        data = resp.json()
        try:
            cand = data["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"])
            return json.loads(text)
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            log.warning("Gemini reply unusable (%r): %s", e, json.dumps(data)[:500])
            return None

    async def word_info(self, word: str) -> dict | None:
        """Translation and example for an English word or phrase. None if it fails."""
        data = await self._ask_json(f"""You build flashcards for a Russian speaker at B1-B2 level.
English word or phrase: "{word}"

Return JSON:
{{
  "word": "the word in dictionary form, spelling fixed if it was misspelled",
  "translation": "the most common Russian translation, 1-3 words",
  "alternatives": ["other correct Russian translations, up to 4"],
  "pos": "noun | verb | adjective | adverb | phrasal verb | idiom | phrase | other",
  "transcription": "IPA, British, without slashes",
  "example": "a natural everyday English sentence with this word, max 12 words",
  "example_ru": "Russian translation of the example"
}}
If the input is not English, put null in every field.""")
        if not data or not data.get("translation") or not data.get("word"):
            return None
        alts = data.get("alternatives") or []
        data["alternatives"] = [a for a in alts if isinstance(a, str) and a][:4]
        return data

    async def judge(self, english: str, russian: str, direction: str, answer: str) -> bool | None:
        """Is the learner's answer acceptable? None if the AI is not available."""
        if direction == "en_ru":
            task = (f'The learner saw the English word "{english}" and typed a Russian translation: "{answer}".\n'
                    f'Reference translations: "{russian}".')
        else:
            task = (f'The learner saw the Russian "{russian}" and had to type the English word "{english}". '
                    f'They typed: "{answer}".')
        data = await self._ask_json(f"""You check answers in a vocabulary trainer.
{task}

Accept: synonyms and other translations with the same meaning, other grammatical forms
(tense, aspect, number, gender, case), small spelling mistakes.
Reject: a different meaning, a different word that only looks similar, a much broader or narrower word.

Return JSON: {{"correct": true or false}}""", max_tokens=64)
        if not data or not isinstance(data.get("correct"), bool):
            return None
        return data["correct"]

    async def memory_hint(self, english: str, russian: str) -> str | None:
        """A short way to remember a word the learner keeps missing, in Russian."""
        data = await self._ask_json(f"""A Russian speaker keeps forgetting the English "{english}" ({russian}).
Give one short way to remember it, in Russian, at most 2 sentences. Prefer, in this order:
a real word root or a related word they already know (Russian or international, e.g.
allocate - "локация": распределить по местам), a contrast with a similar English word they
may confuse it with, and only then a sound association if it is natural. No made-up stories.
Then one new simple example sentence in English.

Return JSON: {{"hint": "...", "example": "..."}}""", max_tokens=256)
        if not data or not isinstance(data.get("hint"), str) or not data["hint"].strip():
            return None
        hint = data["hint"].replace("**", "").strip()  # markdown would show as is
        if isinstance(data.get("example"), str) and data["example"].strip():
            hint += "\n" + data["example"].strip()
        return hint
