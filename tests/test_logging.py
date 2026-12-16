from __future__ import annotations

import logging
import logging.config

import pytest

from imx462_controller.logging import (
    configure_console,
    drop_successful_access,
    uvicorn_log_config,
)

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
ACCESS_FORMAT = '%s - "%s %s HTTP/%s" %d'


class _Collector(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def clean_logging():
    """Restore the logging state that the test changes."""
    loggers = [logging.getLogger(name) for name in ("", *UVICORN_LOGGERS)]
    saved = [(lg, lg.handlers[:], lg.level, lg.propagate) for lg in loggers]
    yield
    for lg, handlers, level, propagate in saved:
        lg.handlers, lg.propagate = handlers, propagate
        lg.setLevel(level)


def _access(status):
    logging.getLogger("uvicorn.access").info(
        ACCESS_FORMAT, "10.0.0.1:1", "GET", "/api/x", "1.1", status
    )


def test_uvicorn_loggers_propagate_without_own_handlers():
    loggers = uvicorn_log_config()["loggers"]
    for name in UVICORN_LOGGERS:
        assert loggers[name]["propagate"] is True
        assert loggers[name]["handlers"] == []


def test_console_gets_failures_once_and_export_gets_everything(clean_logging, capfd):
    logging.getLogger().handlers = []  # pytest's own; basicConfig skips a root with handlers
    configure_console(logging.INFO)
    export = _Collector()  # stands in for the OTLP handler on the root logger
    logging.getLogger().addHandler(export)
    logging.config.dictConfig(uvicorn_log_config())

    _access(200)
    _access(404)
    _access(503)
    logging.getLogger("uvicorn.error").info("Started server process")

    out, err = capfd.readouterr()
    lines = (out + err).splitlines()
    assert len(lines) == 3
    assert lines[0].endswith(" 404")
    assert lines[1].endswith(" 503")
    assert lines[2].endswith("Started server process")
    assert [r.getMessage()[-3:] for r in export.records[:3]] == ["200", "404", "503"]
    assert len(export.records) == 4


@pytest.mark.parametrize("args", [None, (), ("unexpected",)])
def test_unknown_access_record_is_kept(args):
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "x", args, None)
    assert drop_successful_access(record) is True
