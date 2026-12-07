"""
Prometheus Metrics for KSeF Monitor

Exposes monitoring metrics on HTTP endpoint /metrics (default port 8000)
"""

import logging
import threading
from datetime import datetime
from typing import Optional

from prometheus_client import Gauge, Counter, Histogram, start_http_server

logger = logging.getLogger(__name__)


class PrometheusMetrics:
    """
    Prometheus metrics manager for KSeF Monitor

    Metrics exposed:
    - ksef_last_check_timestamp: Unix timestamp of last KSeF API check
    - ksef_new_invoices_total: Total count of new invoices by subject_type (counter with labels)
    - ksef_monitor_up: Health check gauge - 1 if monitor is running, 0 otherwise
    - ksef_auth_failures_total: Total number of KSeF API authentication failures counter with status_code label
    - ksef_api_requests_total: Total KSeF API requests (v0.4) counter with endpoint and status_code labels
    - ksef_api_response_time_seconds: Histogram of KSeF API response times in seconds per endpoint
    - ksef_api_rate_limit_waits_total: Counter tracking rate limiter wait events before request execution
    - ksef_api_rate_limit_remaining: Gauge showing remaining API calls available in current window
    - ksef_artifacts_pending_total: Number of artifacts pending download grouped by type label
    - ksef_rest_api_requests_total: Total REST API requests counter with endpoint and method labels
    - ksef_token_valid_until_timestamp_seconds: Expiry (unix time) of the configured KSeF token; NaN when unknown
    """

    def __init__(self, port: int = 8000, bind_address: str = '127.0.0.1'):
        """
        Initialize Prometheus metrics

        Args:
            port: HTTP server port for /metrics endpoint (default: 8000)
            bind_address: Network interface to bind (default: '127.0.0.1',
                          set to '0.0.0.0' in docker-compose for container access)
        """
        self.port = port
        self.bind_address = bind_address
        self._server_started = False

        # Metric: Last check timestamp (gauge - can go up and down)
        self.last_check_timestamp = Gauge(
            'ksef_last_check_timestamp',
            'Unix timestamp of last KSeF API check',
            unit='seconds'
        )

        # Metric: New invoices count by subject type (counter - only goes up)
        self.new_invoices_total = Counter(
            'ksef_new_invoices_total',
            'Total number of new invoices found',
            labelnames=['subject_type']
        )

        # Metric: Monitor health (1 = running, 0 = stopped)
        self.monitor_up = Gauge(
            'ksef_monitor_up',
            'KSeF Monitor health status (1 = running, 0 = stopped)'
        )

        # Metric: Authentication failures (counter)
        self.auth_failures_total = Counter(
            'ksef_auth_failures_total',
            'Total number of KSeF API authentication failures',
            labelnames=['status_code']
        )

        # Metric: KSeF API requests (v0.4)
        self.api_requests_total = Counter(
            'ksef_api_requests_total',
            'Total KSeF API requests',
            labelnames=['endpoint', 'status_code']
        )

        # Metric: API response time (v0.4)
        self.api_response_time = Histogram(
            'ksef_api_response_time_seconds',
            'KSeF API response time',
            labelnames=['endpoint'],
            buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
        )

        # Metric: Rate limiter waits (v0.4)
        self.rate_limit_waits_total = Counter(
            'ksef_api_rate_limit_waits_total',
            'Total times rate limiter had to wait before request',
        )

        # Metric: Rate limiter remaining (v0.4)
        self.rate_limit_remaining = Gauge(
            'ksef_api_rate_limit_remaining',
            'Remaining API calls in rate limiter window',
            labelnames=['window'],
        )

        # Metric: Pending artifacts (v0.4)
        self.artifacts_pending = Gauge(
            'ksef_artifacts_pending_total',
            'Number of artifacts pending download',
            labelnames=['type'],
        )

        # Metric: REST API requests (v0.4)
        self.rest_api_requests_total = Counter(
            'ksef_rest_api_requests_total',
            'Total REST API requests',
            labelnames=['endpoint', 'method'],
        )

        # Metric: KSeF token expiry (validTo of the configured token; NaN = unknown)
        self.token_valid_until = Gauge(
            'ksef_token_valid_until_timestamp',
            'Unix timestamp when the configured KSeF token expires (NaN = unknown)',
            unit='seconds'
        )
        self.token_valid_until.set(float('nan'))

        # Initialize as running
        self.monitor_up.set(1)

    def start_server(self):
        """
        Start Prometheus HTTP server in background thread

        Exposes /metrics endpoint on configured port
        """
        if self._server_started:
            logger.warning(f"Prometheus server already running on port {self.port}")
            return

        try:
            # Start HTTP server in daemon thread
            start_http_server(self.port, addr=self.bind_address)
            self._server_started = True
            logger.info(f"✓ Prometheus metrics server started on {self.bind_address}:{self.port}")
            logger.info(f"  Metrics endpoint: http://localhost:{self.port}/metrics")
        except OSError as e:
            logger.error(f"Failed to start Prometheus server on port {self.port}: {e}")
            logger.warning("Continuing without Prometheus metrics")

    def update_last_check(self, timestamp: Optional[datetime] = None):
        """
        Update last check timestamp metric

        Args:
            timestamp: Datetime of last check (defaults to now)
        """
        if timestamp is None:
            timestamp = datetime.now()

        # Convert to Unix timestamp (seconds since epoch)
        unix_timestamp = timestamp.timestamp()
        self.last_check_timestamp.set(unix_timestamp)
        logger.debug(f"Prometheus: Updated last_check_timestamp to {unix_timestamp}")

    def increment_new_invoices(self, subject_type: str, count: int = 1):
        """
        Increment new invoices counter for subject type

        Args:
            subject_type: Invoice subject type (Subject1, Subject2, etc.)
            count: Number of invoices to add (default: 1)
        """
        if count > 0:
            self.new_invoices_total.labels(subject_type=subject_type).inc(count)
            logger.debug(f"Prometheus: Incremented new_invoices_total[{subject_type}] by {count}")

    def increment_auth_failures(self, status_code: int = 0):
        """
        Increment authentication failure counter.

        Args:
            status_code: HTTP status code (401, 403, etc.)
        """
        self.auth_failures_total.labels(status_code=str(status_code)).inc()
        logger.debug(f"Prometheus: Incremented auth_failures_total[{status_code}]")

    def set_token_valid_until(self, valid_until: Optional[datetime]) -> None:
        """Set the KSeF token expiry gauge; None (unknown) sets NaN instead of a stale value."""
        self.token_valid_until.set(valid_until.timestamp() if valid_until else float('nan'))

    def set_monitor_up(self, is_up: bool):
        """
        Update monitor health status

        Args:
            is_up: True if monitor is running, False if stopped
        """
        self.monitor_up.set(1 if is_up else 0)
        status = "running" if is_up else "stopped"
        logger.debug(f"Prometheus: Monitor status set to {status}")

    def shutdown(self):
        """
        Mark monitor as stopped
        """
        self.set_monitor_up(False)
        logger.info("Prometheus: Metrics marked as stopped")
