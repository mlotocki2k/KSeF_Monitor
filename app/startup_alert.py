"""
Startup alert for configuration errors.

A config error stops the monitor before the notification channels exist, and
`restart: unless-stopped` hides it in a restart loop. When the configuration
was readable, this sends one alert through the configured channels: the same
error is repeated after 24 hours, a failed delivery is retried after 1 hour
(state kept in the data directory).
"""

import hashlib
import json
import logging
import re
import time
from pathlib import Path

from app.notifiers import NotificationManager

logger = logging.getLogger(__name__)

ALERT_STATE_FILE = ".config_error_alert.json"
ALERT_INTERVAL_SECONDS = 24 * 3600
RETRY_INTERVAL_SECONDS = 3600
MAX_ERROR_CHARS = 500

_QUOTED = re.compile(r"'([^']*?)'")
_KEY_PATH = re.compile(r"[a-z_]+(\.[a-z_]+)*")
_MIN_VALUE_LEN = 6


def _string_values(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _string_values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _string_values(value)


def _redact(error: str, config) -> str:
    """Mask config values in the error text; keep quoted key names ('schedule.time').

    Config values first (they may contain quotes or newlines), then any other
    quoted segment that is not a lowercase key path.
    """
    all_values = set(_string_values(config))
    for value in sorted((v for v in all_values if len(v) >= _MIN_VALUE_LEN),
                        key=len, reverse=True):
        error = error.replace(value, "***")
    return _QUOTED.sub(
        lambda m: (m.group(0)
                   if _KEY_PATH.fullmatch(m.group(1)) and m.group(1) not in all_values
                   else "'***'"),
        error,
    )


def send_config_error_alert(config: dict, error: str, state_dir="/data", now=None) -> bool:
    """Send a throttled "failed to start" alert. Never raises.

    Returns True when at least one channel delivered the alert.
    """
    try:
        now = time.time() if now is None else now
        error_hash = hashlib.sha256(error.encode("utf-8")).hexdigest()
        state_file = Path(state_dir) / ALERT_STATE_FILE

        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            window = (ALERT_INTERVAL_SECONDS if state.get("delivered", True)
                      else RETRY_INTERVAL_SECONDS)
            if (state.get("hash") == error_hash
                    and now - float(state.get("sent_at", 0)) < window):
                logger.info("Config error alert for this error already handled — skipping")
                return False
        except (OSError, ValueError, TypeError, AttributeError):
            pass  # no or unreadable state — send

        def write_state(delivered: bool):
            state_file.write_text(
                json.dumps({"hash": error_hash, "sent_at": now, "delivered": delivered}),
                encoding="utf-8",
            )

        # Claim first: without a writable state every restart would alert again.
        # Undelivered until a channel confirms — a failed send retries after
        # RETRY_INTERVAL_SECONDS, not on every restart.
        try:
            write_state(False)
        except OSError as e:
            logger.warning(f"Config error alert not sent — cannot write {state_file}: {e}")
            return False

        message = (
            f"Configuration error: {_redact(error, config)[:MAX_ERROR_CHARS]}\n"
            "The monitor is not running. Fix config.json and restart the container."
        )
        sent = False
        try:
            sent = NotificationManager(config).send_notification(
                title="KSeF Monitor failed to start", message=message, priority=1
            )
        except Exception as e:
            logger.error(f"Config error alert failed: {e}")

        if sent:
            try:
                write_state(True)
            except OSError:
                pass  # worst case: one repeat after RETRY_INTERVAL_SECONDS
        return bool(sent)
    except Exception as e:
        logger.error(f"Config error alert failed: {e}")
        return False
