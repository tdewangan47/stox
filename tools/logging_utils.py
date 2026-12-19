"""
Rotating file logging utilities for Stox background services and servers.
Provides bounded, UTF-8 rotating file handlers and a stream proxy for windowless
(pythonw.exe) execution where sys.stdout / sys.stderr may be None.
"""

import logging
from logging.handlers import RotatingFileHandler
import os
import sys
from typing import Optional


DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 5 MiB
DEFAULT_BACKUP_COUNT = 3


def setup_rotating_logger(
    name: str,
    log_path: str,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    level: int = logging.INFO,
) -> logging.Logger:
    """
    Create or retrieve a named logger configured with a UTF-8 RotatingFileHandler.
    Idempotent: calling this multiple times with the same name and log_path will
    not attach duplicate handlers.
    """
    abs_path = os.path.abspath(log_path)
    parent_dir = os.path.dirname(abs_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(level)

    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler):
            existing = os.path.abspath(getattr(handler, "baseFilename", ""))
            if existing == abs_path:
                return logger

    handler = RotatingFileHandler(
        abs_path,
        maxBytes=max(1, int(max_bytes)),
        backupCount=max(0, int(backup_count)),
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    logger.propagate = False
    return logger


class RotatingStreamProxy:
    """
    File-like stream proxy backed by a RotatingFileHandler.
    Safe drop-in replacement for sys.stdout / sys.stderr when running under
    pythonw.exe (where standard streams are None), preventing unbounded log growth.
    """

    encoding = "utf-8"

    def __init__(
        self,
        log_path: str,
        max_bytes: int = DEFAULT_MAX_BYTES,
        backup_count: int = DEFAULT_BACKUP_COUNT,
        logger_name: Optional[str] = None,
    ) -> None:
        abs_path = os.path.abspath(log_path)
        parent_dir = os.path.dirname(abs_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        self._handler = RotatingFileHandler(
            abs_path,
            maxBytes=max(1, int(max_bytes)),
            backupCount=max(0, int(backup_count)),
            encoding="utf-8",
        )
        self._handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger_name = logger_name or "stox.stream"
        self._buffer = ""

    def write(self, message: str) -> int:
        if not message:
            return 0
        text = str(message)
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._emit_line(line)
        return len(text)

    def _emit_line(self, line: str) -> None:
        record = logging.LogRecord(
            name=self._logger_name,
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg=line,
            args=(),
            exc_info=None,
        )
        self._handler.emit(record)

    def flush(self) -> None:
        if self._buffer:
            self._emit_line(self._buffer)
            self._buffer = ""
        self._handler.flush()

    def isatty(self) -> bool:
        return False

    def close(self) -> None:
        try:
            self.flush()
        finally:
            self._handler.close()


def redirect_null_streams_to_rotating_log(
    log_path: str,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
) -> Optional[RotatingStreamProxy]:
    """
    If sys.stdout or sys.stderr is None (e.g. pythonw.exe on Windows), redirect
    the missing stream(s) to a bounded RotatingStreamProxy and return it.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return None
    proxy = RotatingStreamProxy(
        log_path=log_path,
        max_bytes=max_bytes,
        backup_count=backup_count,
    )
    if sys.stdout is None:
        sys.stdout = proxy  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = proxy  # type: ignore[assignment]
    return proxy
