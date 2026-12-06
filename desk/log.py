import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    # Filings contain characters like non-breaking hyphens; the Windows console default
    # (cp1252) cannot print them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # httpx logs full request lines at INFO; our client logs what matters.
    logging.getLogger("httpx").setLevel(logging.WARNING)
