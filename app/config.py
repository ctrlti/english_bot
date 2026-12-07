import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    telegram_token: str
    owner_id: int
    gemini_api_key: str | None
    gemini_model: str
    db_path: str
    tz: ZoneInfo


def load_config() -> Config:
    # .env.local holds the test bot settings on a dev machine; ENV_FILE picks another file
    load_dotenv(os.getenv("ENV_FILE") or (".env.local" if os.path.exists(".env.local") else ".env"))
    token = os.getenv("TELEGRAM_TOKEN")
    owner = os.getenv("OWNER_ID")
    if not token or not owner:
        raise SystemExit("TELEGRAM_TOKEN and OWNER_ID must be set (see .env.example)")
    return Config(
        telegram_token=token,
        owner_id=int(owner),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        db_path=os.getenv("DB_PATH", "data/english.db"),
        tz=ZoneInfo(os.getenv("TZ_NAME", "Europe/Warsaw")),
    )
