"""Keep queries and provider responses out of stdio logs."""

import logging


def configure_logging() -> None:
    for name in ("httpx", "httpcore", "mcp", "google"):
        logging.getLogger(name).setLevel(logging.WARNING)
