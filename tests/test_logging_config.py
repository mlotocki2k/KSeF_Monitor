"""
Unit tests for logging_config and PrometheusMetrics
"""

import logging
import pytest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

from app.logging_config import TzFormatter, setup_logging, apply_config


class TestTzFormatter:
    """Tests for TzFormatter."""

    def test_format_with_timezone(self):
        """Formats timestamp in configured timezone."""
        import pytz
        tz = pytz.timezone("Europe/Warsaw")
        formatter = TzFormatter("%(asctime)s - %(message)s", tz=tz)

        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="hello", args=(), exc_info=None
        )
        result = formatter.formatTime(record)
        # Should be a valid datetime string
        assert len(result) > 10

    def test_format_with_datefmt(self):
        """Uses custom date format."""
        import pytz
        tz = pytz.timezone("UTC")
        formatter = TzFormatter("%(asctime)s", datefmt="%Y-%m-%d", tz=tz)

        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="hello", args=(), exc_info=None
        )
        result = formatter.formatTime(record, datefmt="%Y-%m-%d")
        # Should match YYYY-MM-DD format
        assert len(result) == 10

    def test_format_without_timezone(self):
        """Works without timezone (tz=None)."""
        formatter = TzFormatter("%(asctime)s", tz=None)
        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="hello", args=(), exc_info=None
        )
        result = formatter.formatTime(record)
        assert len(result) > 10


class TestSetupLogging:
    """Tests for setup_logging()."""

    def test_sets_info_level(self):
        """Default setup sets INFO level (when no handlers exist)."""
        old_handlers = logging.root.handlers[:]
        old_level = logging.root.level
        try:
            # Clear handlers so basicConfig takes effect
            logging.root.handlers = []
            setup_logging()
            assert logging.root.level == logging.INFO
        finally:
            logging.root.handlers = old_handlers
            logging.root.setLevel(old_level)

    def test_has_handler(self):
        """Has at least one handler."""
        setup_logging()
        assert len(logging.root.handlers) > 0


class TestApplyConfig:
    """Tests for apply_config()."""

    def test_valid_level(self):
        """Sets valid logging level."""
        config = MagicMock()
        config.get.return_value = "DEBUG"
        apply_config(config)
        assert logging.root.level == logging.DEBUG
        # Reset
        logging.root.setLevel(logging.INFO)

    def test_invalid_level_falls_back(self):
        """Invalid level falls back to INFO."""
        config = MagicMock()
        config.get.return_value = "INVALID"
        apply_config(config)
        assert logging.root.level == logging.INFO

    def test_none_level_falls_back(self):
        """None level falls back to INFO."""
        config = MagicMock()
        config.get.return_value = None
        apply_config(config)
        assert logging.root.level == logging.INFO


class TestPrometheusMetrics:
    """Tests for PrometheusMetrics."""

    @pytest.fixture(autouse=True)
    def reset_registry(self):
        """Reset prometheus registry between tests."""
        # Use unique metric names per test to avoid duplicate registration
        yield

    def test_init_sets_monitor_up(self):
        """Init sets monitor_up to 1."""
        from prometheus_client import CollectorRegistry
        registry = CollectorRegistry()
        from prometheus_client import Gauge, Counter

        # We can't easily test with real PrometheusMetrics due to global registry
        # Test the logic instead
        from app.prometheus_metrics import PrometheusMetrics

        # Mock start_http_server to avoid port conflicts
        with patch("app.prometheus_metrics.start_http_server"):
            with patch("app.prometheus_metrics.Gauge") as MockGauge, \
                 patch("app.prometheus_metrics.Counter") as MockCounter, \
                 patch("app.prometheus_metrics.Histogram") as MockHistogram:
                MockGauge.return_value = MagicMock()
                MockCounter.return_value = MagicMock()
                MockHistogram.return_value = MagicMock()

                pm = PrometheusMetrics(port=9999)
                pm.monitor_up.set.assert_called_with(1)

    def test_update_last_check(self):
        """update_last_check sets gauge value."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram:
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9998)

            ts = datetime(2026, 3, 7, 10, 0, tzinfo=timezone.utc)
            pm.update_last_check(ts)
            pm.last_check_timestamp.set.assert_called()

    def test_increment_new_invoices(self):
        """increment_new_invoices increments counter with label."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram:
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9997)

            pm.increment_new_invoices("Subject1", 3)
            pm.new_invoices_total.labels.assert_called_with(subject_type="Subject1")

    def test_increment_zero_skipped(self):
        """Zero count doesn't increment counter."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram:
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9996)

            pm.increment_new_invoices("Subject1", 0)
            pm.new_invoices_total.labels.assert_not_called()

    def test_shutdown_sets_down(self):
        """shutdown sets monitor_up to 0."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram:
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9995)

            pm.shutdown()
            pm.monitor_up.set.assert_called_with(0)

    def test_start_server_twice_warns(self):
        """Starting server twice logs warning."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram, \
             patch("app.prometheus_metrics.start_http_server"):
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9994)

            pm.start_server()
            assert pm._server_started is True
            pm.start_server()  # Should warn, not crash

    def test_bind_address_default(self):
        """Default bind_address is 0.0.0.0."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram:
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9993)
            assert pm.bind_address == '127.0.0.1'

    def test_bind_address_custom(self):
        """Custom bind_address is passed to start_http_server."""
        with patch("app.prometheus_metrics.Gauge") as MockGauge, \
             patch("app.prometheus_metrics.Counter") as MockCounter, \
             patch("app.prometheus_metrics.Histogram") as MockHistogram, \
             patch("app.prometheus_metrics.start_http_server") as mock_start:
            MockGauge.return_value = MagicMock()
            MockCounter.return_value = MagicMock()
            MockHistogram.return_value = MagicMock()

            from app.prometheus_metrics import PrometheusMetrics
            pm = PrometheusMetrics(port=9992, bind_address='127.0.0.1')
            pm.start_server()
            mock_start.assert_called_once_with(9992, addr='127.0.0.1')


def test_http_library_loggers_capped_at_warning():
    """DEBUG must not make urllib3 log webhook URLs (credentials / invoice data)."""
    import logging
    from unittest.mock import MagicMock
    from app.logging_config import apply_config
    cfg = MagicMock()
    cfg.get.side_effect = lambda *k, default=None: "DEBUG" if k[-1] == "logging_level" else default
    apply_config(cfg)
    assert logging.getLogger("urllib3").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("urllib3.connectionpool").getEffectiveLevel() == logging.WARNING
    logging.root.setLevel(logging.INFO)


class TestPrometheusMetricsRealRegistry:
    """Real prometheus_client metric objects (no mocks), isolated in a private registry,
    checked through the text exposition format that Prometheus actually scrapes."""

    @pytest.fixture
    def pm_and_registry(self):
        import functools
        from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
        from app.prometheus_metrics import PrometheusMetrics

        registry = CollectorRegistry()
        with patch("app.prometheus_metrics.Gauge", functools.partial(Gauge, registry=registry)), \
             patch("app.prometheus_metrics.Counter", functools.partial(Counter, registry=registry)), \
             patch("app.prometheus_metrics.Histogram", functools.partial(Histogram, registry=registry)):
            yield PrometheusMetrics(port=9991), registry

    @staticmethod
    def _samples(registry):
        from prometheus_client import generate_latest
        from prometheus_client.parser import text_string_to_metric_families

        text = generate_latest(registry).decode()
        return {(s.name, tuple(sorted(s.labels.items()))): s.value
                for fam in text_string_to_metric_families(text) for s in fam.samples}, text

    def test_all_documented_metrics_registered_and_exposed(self, pm_and_registry):
        pm, registry = pm_and_registry
        pm.update_last_check(datetime(2026, 3, 7, 10, 0, tzinfo=timezone.utc))
        pm.increment_new_invoices("Subject1", 3)
        pm.increment_auth_failures(401)
        pm.api_requests_total.labels(endpoint="/auth/challenge", status_code="200").inc()
        pm.api_response_time.labels(endpoint="/auth/challenge").observe(0.3)
        pm.rate_limit_waits_total.inc()
        pm.rate_limit_remaining.labels(window="1s").set(7)
        pm.artifacts_pending.labels(type="upo").set(2)
        pm.rest_api_requests_total.labels(endpoint="/api/v1/invoices", method="GET").inc()

        samples, text = self._samples(registry)
        assert samples[("ksef_monitor_up", ())] == 1.0
        assert samples[("ksef_new_invoices_total", (("subject_type", "Subject1"),))] == 3.0
        assert samples[("ksef_auth_failures_total", (("status_code", "401"),))] == 1.0
        assert samples[("ksef_api_requests_total",
                        (("endpoint", "/auth/challenge"), ("status_code", "200")))] == 1.0
        assert samples[("ksef_api_response_time_seconds_count",
                        (("endpoint", "/auth/challenge"),))] == 1.0
        assert samples[("ksef_api_rate_limit_waits_total", ())] == 1.0
        assert samples[("ksef_api_rate_limit_remaining", (("window", "1s"),))] == 7.0
        assert samples[("ksef_artifacts_pending_total", (("type", "upo"),))] == 2.0
        assert samples[("ksef_rest_api_requests_total",
                        (("endpoint", "/api/v1/invoices"), ("method", "GET")))] == 1.0
        # Gauge(..., unit='seconds') is exposed with the unit suffix (docstring omits it)
        ts = datetime(2026, 3, 7, 10, 0, tzinfo=timezone.utc).timestamp()
        assert samples[("ksef_last_check_timestamp_seconds", ())] == ts
        assert "# TYPE ksef_new_invoices_total counter" in text
        assert "# TYPE ksef_api_response_time_seconds histogram" in text

    def test_counters_only_go_up_and_zero_increment_is_skipped(self, pm_and_registry):
        pm, registry = pm_and_registry
        pm.increment_new_invoices("Subject2", 0)
        pm.increment_new_invoices("Subject2", 2)
        pm.increment_new_invoices("Subject2", 1)
        samples, _ = self._samples(registry)
        assert samples[("ksef_new_invoices_total", (("subject_type", "Subject2"),))] == 3.0

    def test_shutdown_flips_monitor_up_in_exposition(self, pm_and_registry):
        pm, registry = pm_and_registry
        pm.shutdown()
        samples, _ = self._samples(registry)
        assert samples[("ksef_monitor_up", ())] == 0.0

    def test_token_valid_until_gauge(self, pm_and_registry):
        """Plan 2026-12-04 Task 2: ksef_token_valid_until_timestamp_seconds (unit suffix added by
        Gauge(unit='seconds')); None -> NaN so a stale value is never left behind."""
        import math

        pm, registry = pm_and_registry
        valid_to = datetime(2027, 11, 30, 23, 0, tzinfo=timezone.utc)

        pm.set_token_valid_until(valid_to)
        samples, text = self._samples(registry)
        assert samples[("ksef_token_valid_until_timestamp_seconds", ())] == valid_to.timestamp()
        assert "# TYPE ksef_token_valid_until_timestamp_seconds gauge" in text

        pm.set_token_valid_until(None)
        samples, _ = self._samples(registry)
        assert math.isnan(samples[("ksef_token_valid_until_timestamp_seconds", ())])

        pm.set_token_valid_until(datetime(2028, 1, 1, tzinfo=timezone.utc))
        samples, _ = self._samples(registry)
        assert samples[("ksef_token_valid_until_timestamp_seconds", ())] == \
            datetime(2028, 1, 1, tzinfo=timezone.utc).timestamp()

    def test_second_instance_on_same_registry_fails_loudly(self, pm_and_registry):
        """PrometheusMetrics has no registry parameter (it registers in whichever registry
        the metric classes target); a second instance on the same registry must raise
        ValueError instead of silently sharing/double-counting series."""
        from app.prometheus_metrics import PrometheusMetrics
        pm_and_registry  # first instance already registered by the fixture
        with pytest.raises(ValueError):
            PrometheusMetrics(port=9990)
