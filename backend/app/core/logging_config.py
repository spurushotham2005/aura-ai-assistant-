"""Structured logging setup with automatic API-key redaction for AURA AI."""

from __future__ import annotations

import logging

from app.core.exceptions import sanitize_error_message


class SecretRedactingFilter(logging.Filter):
    """Ensure API keys or bearer tokens are redacted from all log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = sanitize_error_message(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    sanitize_error_message(arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: sanitize_error_message(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure the root 'aura' logger cleanly once."""
    logger = logging.getLogger("aura")
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )
        handler.addFilter(SecretRedactingFilter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger
