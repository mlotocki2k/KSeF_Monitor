"""
Configuration Manager for KSeF Monitor
Handles loading and validation of JSON configuration with secrets support
"""

import json
import os
import re
import secrets
import sys
import logging
from pathlib import Path
from typing import Dict, Any, Optional

# Handle imports for both package and direct execution
try:
    from .secrets_manager import SecretsManager
    from .startup_alert import send_config_error_alert
except ImportError:
    from app.secrets_manager import SecretsManager
    from app.startup_alert import send_config_error_alert

# Optional timezone support
try:
    import pytz
    PYTZ_AVAILABLE = True
except ImportError:
    PYTZ_AVAILABLE = False

logger = logging.getLogger(__name__)


class ConfigManager:
    """Manages application configuration from JSON file with secrets support"""
    
    def __init__(self, config_path: str = "/data/config.json", alert_state_dir: str = "/data"):
        """
        Initialize configuration manager

        Args:
            config_path: Path to configuration JSON file
            alert_state_dir: Directory for the config error alert throttle state
        """
        self.config_path = Path(config_path)
        self.alert_state_dir = alert_state_dir
        self.secrets_manager = SecretsManager(config_path)
        self.config = self.load_config()
    
    def load_config(self) -> Dict[str, Any]:
        """
        Load configuration from JSON file with secrets injection
        
        Returns:
            Configuration dictionary
            
        Raises:
            SystemExit: If configuration file is missing or invalid
        """
        if not self.config_path.exists():
            logger.error(f"Configuration file not found: {self.config_path}")
            logger.error("Please create config.json file. See config.example.json for template.")
            sys.exit(1)
        
        try:
            # Load config with secrets injected from environment/Docker secrets
            config = self.secrets_manager.load_config_with_secrets()
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in config file: {e}")
            sys.exit(1)
        except Exception as e:
            logger.error(f"Failed to load config: {e}")
            sys.exit(1)

        try:
            # Migrate legacy config format if needed
            config = self._migrate_legacy_config(config)

            # Validate required fields (including secrets)
            self._validate_config(config)

            logger.info("Configuration loaded successfully")
            return config

        except Exception as e:
            logger.error(f"Failed to load config: {e}")
            self._alert_config_error(config, str(e))
            sys.exit(1)

    def _alert_config_error(self, config: Any, error: str):
        """Best-effort alert through the configured channels before exiting.

        Only when the notifications section itself passes validation (e.g. no
        plain-http ios_push worker URL); never raises.
        """
        try:
            notifications = config.get("notifications") if isinstance(config, dict) else None
            if not isinstance(notifications, dict):
                return
            self._validate_notifications(notifications)
        except Exception as e:
            logger.warning(f"Config error alert skipped — notifications config invalid: {e}")
            return
        try:
            send_config_error_alert(config, error, self.alert_state_dir)
        except Exception as e:
            logger.error(f"Config error alert failed: {e}")

    def _migrate_legacy_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Migrate legacy configuration format to new multi-channel notifications format

        Args:
            config: Configuration dictionary

        Returns:
            Migrated configuration dictionary
        """
        # Check if we have old-style pushover config at root level without notifications section
        if "pushover" in config and "notifications" not in config:
            logger.warning("=" * 70)
            logger.warning("Detected legacy Pushover-only configuration format")
            logger.warning("Automatically migrating to new multi-channel notifications format")
            logger.warning("Please update your config.json to use the 'notifications' section")
            logger.warning("See examples/config.example.json for the new format")
            logger.warning("=" * 70)

            # Migrate to new format
            config["notifications"] = {
                "channels": ["pushover"],
                "message_priority": config.get("monitoring", {}).get("message_priority", 0),
                "test_notification": config.get("monitoring", {}).get("test_notification", False),
                "pushover": config["pushover"]
            }

            # Remove message_priority and test_notification from monitoring (now in notifications)
            if "monitoring" in config:
                config["monitoring"].pop("message_priority", None)
                config["monitoring"].pop("test_notification", None)

        return config

    def _validate_config(self, config: Dict[str, Any]):
        """
        Validate configuration has required fields

        Args:
            config: Configuration dictionary to validate

        Raises:
            ValueError: If required fields are missing
        """
        required_fields = {
            "ksef": ["environment", "nip"],
        }
        # Optional — every key in it has a default (issue #82)
        config.setdefault("monitoring", {})

        for section, fields in required_fields.items():
            if section not in config:
                raise ValueError(f"Missing required section: {section}")
            for field in fields:
                if field not in config[section]:
                    raise ValueError(f"Missing required field: {section}.{field}")
                if not config[section][field]:
                    raise ValueError(f"Empty value for required field: {section}.{field}")

        # Metoda uwierzytelniania decyduje, czy wymagany jest token czy certyfikat
        ksef_cfg = config["ksef"]
        auth_method = (ksef_cfg.get("auth_method") or "token").lower()
        if auth_method not in ("token", "certificate"):
            raise ValueError(
                f"Invalid ksef.auth_method: '{auth_method}'. Valid values: token, certificate"
            )
        if auth_method == "certificate":
            certificate = ksef_cfg.get("certificate")
            if not isinstance(certificate, dict) or "path" not in certificate:
                raise ValueError("Missing required field: ksef.certificate.path")
            if not certificate["path"]:
                raise ValueError("Empty value for required field: ksef.certificate.path")
        else:
            if "token" not in ksef_cfg:
                raise ValueError("Missing required field: ksef.token")
            if not ksef_cfg["token"]:
                raise ValueError("Empty value for required field: ksef.token")

        # Validate schedule section (if present, otherwise fallback to deprecated check_interval)
        if "schedule" in config:
            self._validate_schedule(config["schedule"])
        elif "check_interval" not in config.get("monitoring", {}):
            raise ValueError("Missing schedule configuration. Either 'schedule' section or deprecated 'monitoring.check_interval' is required.")

        # Validate notifications section (optional but recommended)
        if "notifications" in config:
            self._validate_notifications(config["notifications"])
        else:
            logger.warning("No 'notifications' section found - notifications disabled")

        # Validate timezone (optional, defaults to Europe/Warsaw)
        self._validate_timezone(config)

        # Monitoring values used in every cycle — a wrong type must stop the
        # start, not raise in each cycle while the container looks healthy
        self._validate_monitoring(config)

        # Set database defaults
        self._apply_database_defaults(config)

        # Set storage defaults
        self._apply_storage_defaults(config)

        # Set rate limit defaults
        self._apply_rate_limit_defaults(config)

        # Set API defaults
        self._apply_api_defaults(config)

        # Set initial load defaults
        self._apply_initial_load_defaults(config)

    _SUBJECT_TYPES = ("Subject1", "Subject2", "Subject3", "SubjectAuthorized")

    @staticmethod
    def _is_positive_number(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0

    def _validate_monitoring(self, config: Dict[str, Any]):
        """Validate monitoring.subject_types / subject_poll_intervals / artifact_batch_size."""
        monitoring = config.get("monitoring")
        if not isinstance(monitoring, dict):
            return

        subject_types = monitoring.get("subject_types")
        if subject_types is not None:
            if isinstance(subject_types, str):
                # a single value — iterating the string would query "S", "u", …
                subject_types = monitoring["subject_types"] = [subject_types]
            if subject_types == []:
                subject_types = None  # empty list = default (as before)
            elif (not isinstance(subject_types, list)
                    or any(st not in self._SUBJECT_TYPES for st in subject_types)):
                raise ValueError(
                    f"monitoring.subject_types must be a non-empty list of "
                    f"{', '.join(self._SUBJECT_TYPES)}"
                )

        intervals = monitoring.get("subject_poll_intervals")
        if intervals is not None:
            # 0 / null = poll every cycle (unchanged meaning)
            if not isinstance(intervals, dict) or any(
                k not in self._SUBJECT_TYPES
                or not (v is None or v == 0 or self._is_positive_number(v))
                for k, v in intervals.items()
            ):
                raise ValueError(
                    "monitoring.subject_poll_intervals must map subject types to "
                    "positive numbers of seconds"
                )

        batch = monitoring.get("artifact_batch_size")
        if batch is not None:
            if isinstance(batch, float) and batch.is_integer():
                batch = monitoring["artifact_batch_size"] = int(batch)  # JSON 50.0
            if not (isinstance(batch, int) and not isinstance(batch, bool) and batch > 0):
                raise ValueError("monitoring.artifact_batch_size must be a positive integer")

    def _validate_schedule(self, schedule: Dict[str, Any]):
        """
        Validate schedule configuration based on mode

        Args:
            schedule: Schedule configuration dictionary

        Raises:
            ValueError: If schedule configuration is invalid
        """
        if "mode" not in schedule:
            raise ValueError("Missing required field: schedule.mode")

        mode = schedule.get("mode", "").lower()

        # Validate interval-based modes (simple, minutes, hourly)
        if mode in ["simple", "minutes", "hourly"]:
            if "interval" not in schedule:
                raise ValueError(f"Missing required field 'interval' for schedule mode '{mode}'")
            if not isinstance(schedule["interval"], (int, float)) or schedule["interval"] <= 0:
                raise ValueError(f"Field 'schedule.interval' must be a positive number for mode '{mode}'")

        # Validate time-based modes (daily, weekly)
        elif mode in ["daily", "weekly"]:
            if "time" not in schedule:
                raise ValueError(f"Missing required field 'time' for schedule mode '{mode}'")

            # Validate time format (can be string or list of strings)
            time_config = schedule["time"]
            if isinstance(time_config, str):
                self._validate_time_format(time_config)
            elif isinstance(time_config, list):
                if not time_config:
                    raise ValueError("Field 'schedule.time' cannot be an empty list")
                for time_str in time_config:
                    if not isinstance(time_str, str):
                        raise ValueError("All items in 'schedule.time' list must be strings")
                    self._validate_time_format(time_str)
            else:
                raise ValueError("Field 'schedule.time' must be a string or list of strings")

            # Additional validation for weekly mode
            if mode == "weekly":
                if "days" not in schedule:
                    raise ValueError("Missing required field 'days' for schedule mode 'weekly'")
                if not isinstance(schedule["days"], list) or not schedule["days"]:
                    raise ValueError("Field 'schedule.days' must be a non-empty list")

        elif mode:
            raise ValueError(f"Invalid schedule mode: '{mode}'. Valid modes: simple, minutes, hourly, daily, weekly")
        else:
            raise ValueError("Field 'schedule.mode' cannot be empty")

    def _validate_time_format(self, time_str: str):
        """
        Validate time string is in HH:MM format

        Args:
            time_str: Time string to validate

        Raises:
            ValueError: If time format is invalid
        """
        try:
            parts = time_str.split(":")
            if len(parts) != 2:
                raise ValueError(f"Invalid time format '{time_str}'. Expected HH:MM")

            hour = int(parts[0])
            minute = int(parts[1])

            if not (0 <= hour < 24):
                raise ValueError(f"Invalid hour in '{time_str}'. Hour must be 0-23")
            if not (0 <= minute < 60):
                raise ValueError(f"Invalid minute in '{time_str}'. Minute must be 0-59")
        except ValueError as e:
            if "invalid literal" in str(e):
                raise ValueError(f"Invalid time format '{time_str}'. Expected HH:MM with numeric values")
            raise

    def _validate_notifications(self, notifications: Dict[str, Any]):
        """
        Validate notifications configuration

        Args:
            notifications: Notifications configuration dictionary

        Raises:
            ValueError: If notifications configuration is invalid
        """
        channels = notifications.get("channels", [])

        if not isinstance(channels, list):
            raise ValueError("Field 'notifications.channels' must be a list")

        if not channels:
            logger.warning("No notification channels enabled in config - notifications disabled")
            return

        # Validate each enabled channel using data-driven rules
        for channel in channels:
            if channel not in self._CHANNEL_VALIDATORS:
                logger.warning(f"Unknown notification channel: '{channel}' - skipping")
                continue

            if channel in notifications:
                self._validate_channel(channel, notifications[channel])

        # Validate optional templates_dir
        templates_dir = notifications.get("templates_dir")
        if templates_dir:
            from pathlib import Path
            if not Path(templates_dir).is_dir():
                logger.warning(
                    f"Custom templates directory not found: {templates_dir}. "
                    f"Built-in defaults will be used."
                )

    # Data-driven channel validation rules
    _CHANNEL_VALIDATORS = {
        "pushover": {"required_warn": ["user_key", "api_token"]},
        # Webhook URLs are credentials — plain http exposes them on the wire
        "discord":  {"required_warn": ["webhook_url"], "https_warn": ["webhook_url"]},
        "slack":    {"required_warn": ["webhook_url"], "https_warn": ["webhook_url"]},
        "email":    {"required_warn": ["smtp_server", "username", "password",
                                        "from_address", "to_addresses"],
                     "list_fields": ["to_addresses"]},
        "webhook":  {"required_warn": ["url"],
                     "enum_fields": {"method": ["GET", "POST", "PUT"]},
                     "https_warn": ["url"]},
        # X-Instance-Key header is sent to the worker on every push
        "ios_push": {"required_warn": ["worker_url"], "https_required": ["worker_url"]},
    }

    @staticmethod
    def _is_non_public_host(url: Optional[str]) -> bool:
        """True when the URL's host resolves only to private/CGNAT addresses."""
        import ipaddress
        import socket
        from urllib.parse import urlparse
        try:
            host = urlparse(url or "").hostname
            if not host:
                return False
            infos = socket.getaddrinfo(host, None)
            return bool(infos) and all(
                not ipaddress.ip_address(info[4][0]).is_global for info in infos
            )
        except (ValueError, OSError):
            return False

    @staticmethod
    def _is_https_or_loopback(url: str) -> bool:
        from urllib.parse import urlparse
        try:
            parsed = urlparse(url)
        except ValueError:
            return False
        if parsed.scheme == "https":
            return True
        return parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")

    def _validate_channel(self, channel_name: str, channel_config: Dict[str, Any]):
        """Validate a notification channel config against its rules."""
        rules = self._CHANNEL_VALIDATORS.get(channel_name, {})

        # Check required fields (warn if missing)
        for field in rules.get("required_warn", []):
            if not channel_config.get(field):
                logger.warning(f"{channel_name.capitalize()} enabled but '{field}' not configured")

        # URL scheme: secrets travel in the URL or headers
        for field in rules.get("https_required", []):
            val = channel_config.get(field)
            if val and not self._is_https_or_loopback(val):
                raise ValueError(f"Field '{channel_name}.{field}' must be an https:// URL")
        for field in rules.get("https_warn", []):
            val = channel_config.get(field)
            # A LAN receiver allowed via allow_private_network (#64) is fine over http
            if channel_config.get("allow_private_network") and self._is_non_public_host(val):
                continue
            if val and not self._is_https_or_loopback(val):
                logger.warning(
                    f"{channel_name.capitalize()} '{field}' is not https:// — "
                    f"the URL and payload are sent unencrypted"
                )

        # Email: credentials must not go over an unencrypted SMTP session
        if (channel_name == "email" and channel_config.get("username")
                and channel_config.get("use_tls") is False):
            logger.warning(
                "Email: use_tls=false with SMTP login — the password is sent unencrypted"
            )

        # Check list fields
        for field in rules.get("list_fields", []):
            val = channel_config.get(field)
            if val and not isinstance(val, list):
                raise ValueError(f"Field '{channel_name}.{field}' must be a list")

        # Check enum fields
        for field, valid_values in rules.get("enum_fields", {}).items():
            val = channel_config.get(field, valid_values[0] if valid_values else "").upper()
            if val not in valid_values:
                raise ValueError(
                    f"Invalid {channel_name} {field}: '{val}'. "
                    f"Valid values: {', '.join(valid_values)}"
                )

    def _validate_timezone(self, config: Dict[str, Any]):
        """
        Validate timezone configuration and set default if not provided

        Args:
            config: Configuration dictionary

        Raises:
            ValueError: If timezone is invalid
        """
        # Get timezone from monitoring section or root level
        timezone = config.get("monitoring", {}).get("timezone") or config.get("timezone")

        if not timezone:
            # Set default timezone
            default_tz = "Europe/Warsaw"
            if "monitoring" not in config:
                config["monitoring"] = {}
            config["monitoring"]["timezone"] = default_tz
            logger.info(f"No timezone configured, using default: {default_tz}")
            return

        # Validate timezone if pytz is available
        if PYTZ_AVAILABLE:
            try:
                pytz.timezone(timezone)
                logger.info(f"Timezone configured: {timezone}")
            except pytz.exceptions.UnknownTimeZoneError:
                logger.warning(f"Invalid timezone '{timezone}', falling back to 'Europe/Warsaw'")
                logger.warning(f"Valid timezones: https://en.wikipedia.org/wiki/List_of_tz_database_time_zones")
                config["monitoring"]["timezone"] = "Europe/Warsaw"
        else:
            # pytz not available, accept timezone but warn
            logger.warning("pytz not installed - timezone validation disabled")
            logger.warning("Install pytz for timezone support: pip install pytz")
            logger.info(f"Using configured timezone without validation: {timezone}")

    def _apply_database_defaults(self, config: Dict[str, Any]):
        """Apply defaults for database section."""
        db = config.setdefault("database", {})
        db.setdefault("enabled", True)
        db.setdefault("path", "/data/invoices.db")
        logger.info(f"Database: enabled={db['enabled']}, path={db['path']}")

    def _apply_storage_defaults(self, config: Dict[str, Any]):
        """Apply defaults for storage section (save_xml, save_pdf, output_dir)."""
        storage = config.setdefault("storage", {})
        if "save_xml" not in storage:
            storage["save_xml"] = False
        if "save_pdf" not in storage:
            storage["save_pdf"] = False
        if "output_dir" not in storage:
            storage["output_dir"] = "/data/invoices"

        # Validate file_exists_strategy
        valid_strategies = ("skip", "rename", "overwrite")
        strategy = storage.setdefault("file_exists_strategy", "skip")
        if strategy not in valid_strategies:
            logger.warning(
                f"Invalid file_exists_strategy '{strategy}' - "
                f"allowed values: {', '.join(valid_strategies)}. Falling back to 'skip'."
            )
            storage["file_exists_strategy"] = "skip"

        # Validate and default folder_structure
        storage.setdefault("folder_structure", "")
        folder_structure = storage["folder_structure"]
        if folder_structure:
            # Only allow known placeholders: {year}, {month}, {day}, {type}
            stripped = re.sub(r'\{(year|month|day|type)\}', '', folder_structure)
            if '{' in stripped or '}' in stripped:
                logger.warning(
                    f"Invalid folder_structure '{folder_structure}' - "
                    f"only {{year}}, {{month}}, {{day}}, {{type}} placeholders allowed. "
                    f"Falling back to flat directory."
                )
                storage["folder_structure"] = ""
            else:
                logger.info(f"Storage folder structure: {folder_structure}")

        # Validate and default file_name_pattern
        default_fnp = "{type}_{date}_{invoice_number}"
        storage.setdefault("file_name_pattern", default_fnp)
        file_name_pattern = storage["file_name_pattern"]
        if file_name_pattern:
            allowed_fnp = r'\{(ksef|ksef_short|invoice_number|date|type|seller_nip|buyer_nip)\}'
            stripped_fnp = re.sub(allowed_fnp, '', file_name_pattern)
            if '{' in stripped_fnp or '}' in stripped_fnp:
                logger.warning(
                    f"Invalid file_name_pattern '{file_name_pattern}' - "
                    f"only {{ksef}}, {{ksef_short}}, {{invoice_number}}, {{date}}, {{type}}, "
                    f"{{seller_nip}}, {{buyer_nip}} placeholders allowed. "
                    f"Falling back to default."
                )
                storage["file_name_pattern"] = default_fnp
            else:
                logger.info(f"Storage file name pattern: {file_name_pattern}")

        # Validate optional pdf_templates_dir
        pdf_templates_dir = storage.get("pdf_templates_dir")
        if pdf_templates_dir:
            if not Path(pdf_templates_dir).is_dir():
                logger.warning(
                    f"Custom PDF templates directory not found: {pdf_templates_dir}. "
                    f"Built-in default template will be used."
                )

        # Optional CIRFMF ksef-pdf-generator microservice URL.
        # If set, PDF generation tries this service first before local rendering.
        # Example: "http://ksef-pdf-generator:8080"
        pdf_ksef_generator_url = storage.get("pdf_ksef_generator_url")
        if pdf_ksef_generator_url:
            logger.info(f"CIRFMF PDF generator URL configured: {pdf_ksef_generator_url}")

        logger.info(f"Storage: save_xml={storage['save_xml']}, save_pdf={storage['save_pdf']}, output_dir={storage['output_dir']}")

    def _apply_rate_limit_defaults(self, config: Dict[str, Any]):
        """Apply defaults for KSeF API rate limiting (ksef.rate_limit section)."""
        ksef = config.setdefault("ksef", {})
        rl = ksef.setdefault("rate_limit", {})

        defaults = {"per_second": 10, "per_minute": 30, "per_hour": 120}
        for key, default_val in defaults.items():
            val = rl.setdefault(key, default_val)
            if not isinstance(val, int) or val <= 0:
                logger.warning(
                    f"Invalid rate_limit.{key}={val!r}, falling back to {default_val}"
                )
                rl[key] = default_val

        logger.info(
            f"Rate limits: {rl['per_second']}/s, {rl['per_minute']}/min, {rl['per_hour']}/h"
        )

    def _apply_api_defaults(self, config: Dict[str, Any]):
        """Apply defaults for REST API section."""
        api = config.setdefault("api", {})
        api.setdefault("enabled", False)
        api.setdefault("port", 8080)
        api.setdefault("bind_address", "127.0.0.1")
        api.setdefault("auth_token", "")

        # Docs: auto-disable in production (R-02 / F-02)
        ksef_env = config.get("ksef", {}).get("environment", "")
        if ksef_env == "prod":
            api.setdefault("docs_enabled", False)
        else:
            api.setdefault("docs_enabled", True)

        # Rate limiting defaults
        rate_limit = api.setdefault("rate_limit", {})
        rate_limit.setdefault("enabled", True)
        rate_limit.setdefault("default", "60/minute")
        rate_limit.setdefault("trigger", "2/minute")
        rate_limit.setdefault("initial_load_start", "1/hour")
        rate_limit.setdefault("push_regenerate", "5/hour")
        rate_limit.setdefault("push_reset", "1/hour")
        rate_limit.setdefault("invoice_download", "30/minute")

        # Auto-generate auth token if API enabled without one (F-01 security fix)
        if api["enabled"] and not api["auth_token"]:
            generated_token = secrets.token_urlsafe(48)
            api["auth_token"] = generated_token
            # Marker for main.py: auto-gen means fresh install — skip bootstrap admin
            # and let /ui/setup wizard create the first user instead.
            api["_auth_token_auto_generated"] = True
            # Write full token to file so user can retrieve it without it appearing in logs
            token_file = Path("/data/api_token.txt")
            try:
                # Created 0600 from the start (no umask window), never via a symlink
                fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(generated_token + "\n")
                token_file.chmod(0o600)
                token_file_msg = f"Full token saved to: {token_file}"
            except Exception:
                token_file_msg = "Could not save token to file — set api.auth_token in config.json"
            logger.warning("=" * 60)
            logger.warning("API enabled without auth_token — auto-generated:")
            logger.warning("  %s... (first 8 chars)", generated_token[:8])
            logger.warning(token_file_msg)
            logger.warning(
                "Set api.auth_token in config.json or "
                "API_AUTH_TOKEN env var for a persistent token."
            )
            logger.warning("=" * 60)

        api.setdefault("ui_enabled", True)
        api.setdefault("ui_public", False)
        if api["ui_public"] and api["auth_token"]:
            logger.warning(
                "api.ui_public=true bypasses auth for /ui/* — only safe when "
                "port is bound to 127.0.0.1 or a trusted reverse proxy enforces "
                "authentication. Set to false for production."
            )

        if api["enabled"] and api["bind_address"] not in ("127.0.0.1", "::1", "localhost") \
                and not api.get("forwarded_allow_ips"):
            logger.warning(
                "API bound to %s without api.forwarded_allow_ips — behind a reverse "
                "proxy every client shares the proxy's IP, so one client can trip the "
                "rate limits and the Bearer lockout for all. Set it to the proxy's IP.",
                api["bind_address"],
            )

        if api["enabled"]:
            logger.info(
                f"API: enabled on {api['bind_address']}:{api['port']}, "
                f"auth={'enabled' if api['auth_token'] else 'DISABLED (open access)'}"
            )

    def _apply_initial_load_defaults(self, config: Dict[str, Any]):
        """Apply defaults for initial_load section."""
        il = config.setdefault("initial_load", {})
        il.setdefault("enabled", False)
        il.setdefault("start_date", "")
        il.setdefault("subject_types", ["Subject1", "Subject2"])
        il.setdefault("date_type", "Invoicing")

        if il["enabled"]:
            if not il["start_date"]:
                logger.warning("initial_load.enabled=true but start_date not set — initial load disabled")
                il["enabled"] = False
            else:
                # Validate date format
                from datetime import datetime as _dt
                try:
                    _dt.fromisoformat(il["start_date"])
                except ValueError:
                    logger.warning(
                        "initial_load.start_date '%s' is not a valid ISO date — initial load disabled",
                        il["start_date"],
                    )
                    il["enabled"] = False

            valid_types = {"Subject1", "Subject2", "Subject3", "SubjectAuthorized"}
            invalid = set(il["subject_types"]) - valid_types
            if invalid:
                logger.warning(
                    "initial_load.subject_types contains unknown values: %s — will be ignored",
                    invalid,
                )

        if il["enabled"]:
            logger.info(
                "Initial load: enabled, start_date=%s, subject_types=%s, date_type=%s",
                il["start_date"], il["subject_types"], il["date_type"],
            )

    _SENTINEL = object()

    def get(self, *keys, default=_SENTINEL) -> Optional[Any]:
        """
        Get configuration value using dot notation

        Args:
            *keys: Keys to traverse in configuration dictionary
            default: Value to return if key is not found (default: None)

        Returns:
            Configuration value, or default if not found

        Example:
            config.get("ksef", "environment")  # Returns "test"
            config.get("prometheus", "enabled", default=True)
        """
        # Filter out non-string args passed as positional (backwards compat)
        str_keys = []
        fallback = self._SENTINEL
        for k in keys:
            if isinstance(k, str):
                str_keys.append(k)
            else:
                fallback = k

        if default is not self._SENTINEL:
            fallback = default

        value = self.config
        for key in str_keys:
            if not isinstance(value, dict):
                return fallback if fallback is not self._SENTINEL else None
            value = value.get(key)
            if value is None:
                return fallback if fallback is not self._SENTINEL else None
        return value
    
    def get_timezone(self) -> str:
        """
        Get configured timezone

        Returns:
            Timezone string (e.g., "Europe/Warsaw")
        """
        return self.get("monitoring", "timezone") or "Europe/Warsaw"

    def get_timezone_object(self):
        """
        Get timezone as pytz timezone object

        Returns:
            pytz timezone object or None if pytz not available

        Raises:
            ImportError: If pytz is not installed
        """
        if not PYTZ_AVAILABLE:
            raise ImportError("pytz is required for timezone support. Install with: pip install pytz")

        tz_name = self.get_timezone()
        return pytz.timezone(tz_name)

    def reload(self):
        """Reload configuration from file"""
        self.config = self.load_config()
        logger.info("Configuration reloaded")
