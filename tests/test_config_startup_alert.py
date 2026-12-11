"""Tests for startup configuration error alerts."""

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


class TestSendConfigErrorAlert:
    """Tests for persisted, throttled startup error notifications."""

    def test_sends_alert_and_persists_hash_and_timestamp(self, tmp_path, minimal_config):
        from app.startup_alert import (
            ALERT_STATE_FILE,
            MAX_ERROR_CHARS,
            send_config_error_alert,
        )

        error = "A" * MAX_ERROR_CHARS + "B" * 20
        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                minimal_config, error, state_dir=tmp_path, now=1234.5
            ) is True

        manager.assert_called_once_with(minimal_config)
        manager.return_value.send_notification.assert_called_once()
        kwargs = manager.return_value.send_notification.call_args.kwargs
        assert kwargs["title"] == "KSeF Monitor failed to start"
        assert kwargs["priority"] == 1
        assert error[:MAX_ERROR_CHARS] in kwargs["message"]
        assert error[MAX_ERROR_CHARS:] not in kwargs["message"]
        assert "config.json" in kwargs["message"]
        assert "restart" in kwargs["message"].lower()

        state = json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
        assert state == {
            "hash": hashlib.sha256(error.encode("utf-8")).hexdigest(),
            "sent_at": 1234.5,
            "delivered": True,
        }

    @pytest.mark.parametrize(
        ("config", "error", "expected_message_text", "forbidden_text"),
        [
            (
                {"ksef": {"auth_method": "SuperSecret123"}},
                "Invalid ksef.auth_method: 'SuperSecret123'",
                "Invalid ksef.auth_method: '***'",
                "SuperSecret123",
            ),
            (
                {"schedule": {"mode": "every5min"}},
                "Invalid schedule mode: 'every5min'",
                "Invalid schedule mode: '***'",
                "every5min",
            ),
            (
                {"schedule": {"mode": "minutes", "interval": 0}},
                "Field 'schedule.interval' must be a positive number for mode 'minutes'",
                "Field 'schedule.interval' must be a positive number for mode '***'",
                "minutes",
            ),
            (
                {},
                "Missing required field: ksef.token",
                "Missing required field: ksef.token",
                None,
            ),
        ],
    )
    def test_redacts_sensitive_values_but_hashes_original_error(
        self,
        tmp_path,
        config,
        error,
        expected_message_text,
        forbidden_text,
    ):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                config, error, state_dir=tmp_path, now=1000
            ) is True

        message = manager.return_value.send_notification.call_args.kwargs["message"]
        assert expected_message_text in message
        if forbidden_text is not None:
            assert forbidden_text not in message

        state = json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
        assert state["hash"] == hashlib.sha256(error.encode("utf-8")).hexdigest()

    def test_redacts_nested_list_values_longest_first(self, tmp_path):
        from app.startup_alert import send_config_error_alert

        config = {"notifications": {"secrets": ["abc123", "abc123456"]}}
        error = "Notification authentication failed for abc123456"

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                config, error, state_dir=tmp_path, now=1000
            ) is True

        message = manager.return_value.send_notification.call_args.kwargs["message"]
        assert "Notification authentication failed for ***" in message
        assert "abc123" not in message
        assert "abc123456" not in message

    @pytest.mark.parametrize(
        ("value", "error", "forbidden_text"),
        [
            (
                "top'secret",
                "Invalid ksef.auth_method: 'top'secret'",
                "secret",
            ),
            (
                "top\nsecret",
                "Invalid ksef.auth_method: 'top\nsecret'",
                "top\nsecret",
            ),
        ],
    )
    def test_redacts_config_values_containing_apostrophes_or_newlines(
        self, tmp_path, value, error, forbidden_text
    ):
        from app.startup_alert import send_config_error_alert

        config = {"ksef": {"auth_method": value}}
        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                config, error, state_dir=tmp_path, now=1000
            ) is True

        message = manager.return_value.send_notification.call_args.kwargs["message"]
        assert value not in message
        assert forbidden_text not in message

    def test_redacts_quoted_segments_across_newlines_without_config_match(self, tmp_path):
        from app.startup_alert import send_config_error_alert

        error = "Invalid hour in 'ab\ncd'"
        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert({}, error, state_dir=tmp_path, now=1000) is True

        message = manager.return_value.send_notification.call_args.kwargs["message"]
        assert "Invalid hour in '***'" in message
        assert "ab\ncd" not in message

    def test_claimed_state_is_undelivered_while_notification_is_sent(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        error = "broken config"
        observed_states = []

        def send_notification(**kwargs):
            observed_states.append(
                json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
            )
            return True

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.side_effect = send_notification

            assert send_config_error_alert(
                minimal_config, error, state_dir=tmp_path, now=1000
            ) is True

        assert observed_states == [
            {
                "hash": hashlib.sha256(error.encode("utf-8")).hexdigest(),
                "sent_at": 1000,
                "delivered": False,
            }
        ]
        assert json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))[
            "delivered"
        ] is True

    def test_successful_send_returns_true_when_delivered_state_rewrite_fails(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        original_write_text = Path.write_text
        write_count = 0

        def write_text_then_fail_on_second_call(path, *args, **kwargs):
            nonlocal write_count
            write_count += 1
            if write_count == 2:
                raise OSError("denied")
            return original_write_text(path, *args, **kwargs)

        with (
            patch("app.startup_alert.NotificationManager") as manager,
            patch.object(
                Path,
                "write_text",
                autospec=True,
                side_effect=write_text_then_fail_on_second_call,
            ),
        ):
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1000
            ) is True

        manager.return_value.send_notification.assert_called_once()
        state = json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
        assert state["delivered"] is False

    def test_same_error_is_throttled_within_24_hours(self, tmp_path, minimal_config):
        from app.startup_alert import send_config_error_alert

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1000
            ) is True
            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1001
            ) is False

        assert manager.return_value.send_notification.call_count == 1

    def test_same_error_is_resent_after_24_hours(self, tmp_path, minimal_config):
        from app.startup_alert import ALERT_INTERVAL_SECONDS, send_config_error_alert

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1000
            ) is True
            assert send_config_error_alert(
                minimal_config,
                "broken config",
                state_dir=tmp_path,
                now=1000 + ALERT_INTERVAL_SECONDS,
            ) is True

        assert manager.return_value.send_notification.call_count == 2

    def test_different_error_is_resent_immediately(self, tmp_path, minimal_config):
        from app.startup_alert import send_config_error_alert

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                minimal_config, "first error", state_dir=tmp_path, now=1000
            ) is True
            assert send_config_error_alert(
                minimal_config, "second error", state_dir=tmp_path, now=1001
            ) is True

        assert manager.return_value.send_notification.call_count == 2

    def test_corrupt_state_file_does_not_prevent_sending(self, tmp_path, minimal_config):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        (tmp_path / ALERT_STATE_FILE).write_text("{not json", encoding="utf-8")
        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1000
            ) is True

        manager.return_value.send_notification.assert_called_once()

    def test_nonexistent_state_dir_does_not_send_or_construct_manager(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import send_config_error_alert

        with patch("app.startup_alert.NotificationManager") as manager:
            assert send_config_error_alert(
                minimal_config,
                "broken config",
                state_dir=tmp_path / "missing",
                now=1000,
            ) is False

        manager.assert_not_called()

    def test_unwritable_state_file_does_not_send_or_construct_manager(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import send_config_error_alert

        with (
            patch("app.startup_alert.NotificationManager") as manager,
            patch("app.startup_alert.Path.write_text", side_effect=OSError("denied")),
        ):
            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1000
            ) is False

        manager.assert_not_called()

    def test_failed_send_keeps_claimed_state_file_as_undelivered(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        error = "broken config"
        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = False

            assert send_config_error_alert(
                minimal_config, error, state_dir=tmp_path, now=1000
            ) is False

        state = json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
        assert state == {
            "hash": hashlib.sha256(error.encode("utf-8")).hexdigest(),
            "sent_at": 1000,
            "delivered": False,
        }

    def test_send_exception_returns_false_and_keeps_state_undelivered(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        error = "broken config"
        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.side_effect = RuntimeError("offline")

            assert send_config_error_alert(
                minimal_config, error, state_dir=tmp_path, now=1000
            ) is False

        state = json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
        assert state == {
            "hash": hashlib.sha256(error.encode("utf-8")).hexdigest(),
            "sent_at": 1000,
            "delivered": False,
        }

    def test_failed_delivery_retries_after_retry_interval(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import RETRY_INTERVAL_SECONDS, send_config_error_alert

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.side_effect = [False, True]

            assert send_config_error_alert(
                minimal_config, "broken config", state_dir=tmp_path, now=1000
            ) is False
            assert send_config_error_alert(
                minimal_config,
                "broken config",
                state_dir=tmp_path,
                now=1000 + RETRY_INTERVAL_SECONDS - 1,
            ) is False
            assert send_config_error_alert(
                minimal_config,
                "broken config",
                state_dir=tmp_path,
                now=1000 + RETRY_INTERVAL_SECONDS,
            ) is True

        assert manager.return_value.send_notification.call_count == 2

    def test_legacy_state_without_delivered_key_is_throttled_for_24_hours(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import (
            ALERT_STATE_FILE,
            RETRY_INTERVAL_SECONDS,
            send_config_error_alert,
        )

        error = "broken config"
        (tmp_path / ALERT_STATE_FILE).write_text(
            json.dumps(
                {
                    "hash": hashlib.sha256(error.encode("utf-8")).hexdigest(),
                    "sent_at": 1000,
                }
            ),
            encoding="utf-8",
        )

        with patch("app.startup_alert.NotificationManager") as manager:
            assert send_config_error_alert(
                minimal_config,
                error,
                state_dir=tmp_path,
                now=1000 + RETRY_INTERVAL_SECONDS,
            ) is False

        manager.assert_not_called()

    def test_notification_manager_constructor_exception_keeps_state_undelivered(
        self, tmp_path, minimal_config
    ):
        from app.startup_alert import ALERT_STATE_FILE, send_config_error_alert

        error = "broken config"
        with patch(
            "app.startup_alert.NotificationManager",
            side_effect=RuntimeError("offline"),
        ):
            assert send_config_error_alert(
                minimal_config, error, state_dir=tmp_path, now=1000
            ) is False

        state = json.loads((tmp_path / ALERT_STATE_FILE).read_text(encoding="utf-8"))
        assert state == {
            "hash": hashlib.sha256(error.encode("utf-8")).hexdigest(),
            "sent_at": 1000,
            "delivered": False,
        }


    def test_preserves_safe_quoted_segments_unless_matching_config_value(self, tmp_path):
        from app.startup_alert import send_config_error_alert

        config = {"ksef": {"auth_method": "a.b"}}

        with patch("app.startup_alert.NotificationManager") as manager:
            manager.return_value.send_notification.return_value = True

            assert send_config_error_alert(
                config,
                "Invalid ksef.auth_method: 'a.b'",
                state_dir=tmp_path,
                now=1000,
            ) is True
            assert send_config_error_alert(
                config,
                "Field 'schedule.time' is wrong",
                state_dir=tmp_path,
                now=1001,
            ) is True

        messages = [
            call.kwargs["message"]
            for call in manager.return_value.send_notification.call_args_list
        ]
        assert "Invalid ksef.auth_method: '***'" in messages[0]
        assert "'a.b'" not in messages[0]
        assert "Field 'schedule.time' is wrong" in messages[1]


class TestConfigManagerStartupAlertIntegration:
    """Tests for ConfigManager's validation-failure alert integration."""

    def _load_with_config(self, config_file, config, alert_state_dir, alert):
        with (
            patch("app.config_manager.SecretsManager") as secrets_manager,
            patch("app.config_manager.send_config_error_alert", alert),
        ):
            secrets_manager.return_value.load_config_with_secrets.return_value = config
            from app.config_manager import ConfigManager

            return ConfigManager(config_file, alert_state_dir=alert_state_dir)

    def test_config_without_monitoring_loads_with_timezone_default(
        self, config_file, minimal_config, tmp_path
    ):
        del minimal_config["monitoring"]

        with patch("app.config_manager.SecretsManager") as secrets_manager:
            secrets_manager.return_value.load_config_with_secrets.return_value = minimal_config
            from app.config_manager import ConfigManager

            config_manager = ConfigManager(config_file, alert_state_dir=tmp_path)

        assert config_manager.config["monitoring"]["timezone"] == "Europe/Warsaw"

    def test_config_without_schedule_or_monitoring_still_exits(
        self, config_file, minimal_config, tmp_path
    ):
        del minimal_config["schedule"]
        del minimal_config["monitoring"]

        with patch("app.config_manager.SecretsManager") as secrets_manager:
            secrets_manager.return_value.load_config_with_secrets.return_value = minimal_config
            from app.config_manager import ConfigManager

            with pytest.raises(SystemExit):
                ConfigManager(config_file, alert_state_dir=tmp_path)

    def test_validation_failure_with_valid_notifications_sends_alert_once(
        self, config_file, minimal_config, tmp_path
    ):
        minimal_config["ksef"]["token"] = ""
        alert = MagicMock()

        with pytest.raises(SystemExit):
            self._load_with_config(config_file, minimal_config, tmp_path, alert)

        alert.assert_called_once()
        config, error, state_dir = alert.call_args.args
        assert config is minimal_config
        assert isinstance(error, str)
        assert error
        assert state_dir == tmp_path

    def test_missing_notifications_does_not_send_alert(
        self, config_file, minimal_config, tmp_path
    ):
        minimal_config["ksef"]["token"] = ""
        del minimal_config["notifications"]
        alert = MagicMock()

        with pytest.raises(SystemExit):
            self._load_with_config(config_file, minimal_config, tmp_path, alert)

        alert.assert_not_called()

    def test_invalid_notifications_does_not_send_alert(
        self, config_file, minimal_config, tmp_path
    ):
        minimal_config["ksef"]["token"] = ""
        minimal_config["notifications"] = {
            "channels": ["ios_push"],
            "ios_push": {"enabled": True, "worker_url": "http://example.com"},
        }
        alert = MagicMock()

        with pytest.raises(SystemExit):
            self._load_with_config(config_file, minimal_config, tmp_path, alert)

        alert.assert_not_called()

    def test_alert_exception_does_not_prevent_system_exit(
        self, config_file, minimal_config, tmp_path
    ):
        minimal_config["ksef"]["token"] = ""
        alert = MagicMock(side_effect=RuntimeError("alert failed"))

        with pytest.raises(SystemExit):
            self._load_with_config(config_file, minimal_config, tmp_path, alert)

        alert.assert_called_once()

    def test_json_decode_error_does_not_send_alert(self, config_file, tmp_path):
        alert = MagicMock()

        with (
            patch("app.config_manager.SecretsManager") as secrets_manager,
            patch("app.config_manager.send_config_error_alert", alert),
        ):
            secrets_manager.return_value.load_config_with_secrets.side_effect = (
                json.JSONDecodeError("invalid", "{}", 0)
            )
            from app.config_manager import ConfigManager

            with pytest.raises(SystemExit):
                ConfigManager(config_file, alert_state_dir=tmp_path)

        alert.assert_not_called()

    def test_successful_load_does_not_send_alert(
        self, config_file, minimal_config, tmp_path
    ):
        alert = MagicMock()

        config_manager = self._load_with_config(
            config_file, minimal_config, tmp_path, alert
        )

        assert config_manager.config is minimal_config
        alert.assert_not_called()
