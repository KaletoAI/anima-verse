"""Zentrales Logging fuer die gesamte Anwendung.

Verwendung in jedem Modul:
    from app.core.log import get_logger
    logger = get_logger("module_name")
    logger.info("Nachricht")
    logger.debug("Detail")
    logger.error("Fehler: %s", err)

Log-Level via Umgebungsvariable LOG_LEVEL (default: INFO).
"""
import logging
import os
import threading
import time
from typing import Dict

_configured = False
#: ``swallowed``: how long one place stays quiet after its WARNING, and place -> monotonic time of that WARNING.
SWALLOWED_EVERY_S = 3600.0
_swallowed: Dict[str, float] = {}
_swallowed_lock = threading.Lock()


def _configure_once():
    global _configured
    if _configured:
        return
    _configured = True
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    # force=True ueberschreibt eventuell von uvicorn bereits am Root-Logger
    # angehaengte Handler. Ohne force ist basicConfig ein No-Op, wenn schon
    # Handler existieren — und uvicorn ist VOR uns dran.
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        force=True)
    # uvicorn-Logger an unser Root-Format/Level binden — sonst behalten sie
    # ihre eigenen Handler ("INFO: ... GET /..." ohne Zeit/Name) und ignorieren
    # LOG_LEVEL komplett.
    for _name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        _lg = logging.getLogger(_name)
        _lg.handlers = []
        _lg.propagate = True
        _lg.setLevel(level)
    # Externe Libraries leiser stellen
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)


def swallowed(logger: logging.Logger, key: str) -> None:
    """Leave a trace of the exception being handled, in a handler that goes on with a normal value.

    One WARNING with the traceback per ``key`` and hour, DEBUG for the rest: these handlers sit in polls and loops.
    ``key`` names the place (``module.function``, plus what it read) — never a character or an id, so that a broken
    database does not warn once per character."""
    now = time.monotonic()
    with _swallowed_lock:
        last = _swallowed.get(key)
        due = last is None or now - last >= SWALLOWED_EVERY_S
        if due:
            _swallowed[key] = now
    if due:
        logger.warning("%s failed and goes on with its normal value (repeats within the hour: DEBUG)", key, exc_info=True)
    else:
        logger.debug("%s failed again", key, exc_info=True)


def get_logger(name: str) -> logging.Logger:
    """Gibt einen konfigurierten Logger zurueck."""
    _configure_once()
    return logging.getLogger(name)
