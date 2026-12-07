import logging
import os
from logging.handlers import RotatingFileHandler

from app.bot import build_app
from app.config import load_config


def setup_logging():
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    # docker logs start over when the container is recreated; this file stays in the volume
    if path := os.getenv("LOG_FILE"):
        handlers.append(RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO,
                        handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every poll, with the token in the URL
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def main():
    setup_logging()
    cfg = load_config()
    build_app(cfg).run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
