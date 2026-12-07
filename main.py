import logging

from app.bot import build_app
from app.config import load_config


def main():
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every poll, with the token in the URL
    cfg = load_config()
    build_app(cfg).run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
