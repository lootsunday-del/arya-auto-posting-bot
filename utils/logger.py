import logging


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    # HTTP client request logging includes URLs that can contain provider secrets.
    for name in ("httpx", "httpcore", "aiohttp", "aiogram.event"):
        logging.getLogger(name).setLevel(logging.WARNING)
