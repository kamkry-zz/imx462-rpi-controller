"""Logging configuration.

Every record is handled once, by the root logger: its console handler (the
systemd journal) and the OpenTelemetry handler that exports over OTLP.

Uvicorn by default gives ``uvicorn`` and ``uvicorn.access`` their own console
handlers and stops propagation. Propagation is needed for the OTLP export, so
the own handlers must go: otherwise one request is written to the journal three
times (``uvicorn.access``, ``uvicorn`` and root).

The console also drops access records of successful requests. Clients poll the
API all day, and that alone filled the size-capped journal within hours. The
records are still exported over OTLP.
"""

from __future__ import annotations

import copy
import logging

from uvicorn.config import LOGGING_CONFIG

ACCESS_LOGGER = "uvicorn.access"


def uvicorn_log_config() -> dict:
    """Return uvicorn's logging config with all records left to the root logger."""
    config = copy.deepcopy(LOGGING_CONFIG)
    for logger in ("uvicorn", "uvicorn.error", ACCESS_LOGGER):
        entry = config.setdefault("loggers", {}).setdefault(logger, {})
        entry["handlers"] = []
        entry["propagate"] = True
    return config


def drop_successful_access(record: logging.LogRecord) -> bool:
    """Console filter: False for access records with a status below 400."""
    if record.name != ACCESS_LOGGER:
        return True
    # uvicorn's args: (client, method, path, http_version, status_code)
    args = record.args
    if not isinstance(args, tuple) or not args or not isinstance(args[-1], int):
        return True
    return args[-1] >= 400


def configure_console(level: int) -> None:
    """Set up the root logger's console handler."""
    handler = logging.StreamHandler()
    handler.addFilter(drop_successful_access)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[handler],
    )
