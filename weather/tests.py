import io
import logging
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIClient


class WeatherCredentialTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.key = "weather-test-secret-123"

    def response(self, data):
        response = Mock(status_code=200)
        response.json.return_value = data
        return response

    @patch("weather.views.config", return_value="weather-test-secret-123")
    @patch("weather.views.requests.get")
    def test_success_and_cache_do_not_log_key(self, get, config):
        get.side_effect = [
            self.response({"name": "Lahore", "coord": {"lat": 31, "lon": 74}}),
            self.response({"list": []}),
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            response = self.client.get('/api/weather/?city=Lahore')
            cached = self.client.get('/api/weather/?city=Lahore')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, cached.data)
        self.assertEqual(response.data['location'], 'Lahore')
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].kwargs['params']['appid'], self.key)
        self.assertNotIn(self.key, output.getvalue())
        self.assertNotIn(self.key, str(response.data))

    @patch("weather.views.config", return_value="weather-test-secret-123")
    @patch("weather.views.requests.get")
    def test_errors_never_return_or_log_credential_urls(self, get, config):
        url = f'https://api.openweathermap.org/data/2.5/weather?appid={self.key}'
        get.side_effect = requests.exceptions.HTTPError(f'401 Client Error for url: {url}')
        output = io.StringIO()
        with redirect_stdout(output), self.assertLogs('django.request', level='ERROR') as logs:
            response = self.client.get('/api/weather/?city=Lahore')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data['error'], 'Weather service unavailable')
        self.assertNotIn(self.key, str(response.data))
        self.assertNotIn(url, str(response.data))
        self.assertNotIn(self.key, output.getvalue())
        self.assertNotIn(self.key, str(logs.output))
        self.assertNotIn(url, str(logs.output))

    @patch("weather.views.config", return_value="weather-test-secret-123")
    @patch("weather.views.requests.get")
    def test_forecast_failure_does_not_expose_credentials(self, get, config):
        url = f'https://api.openweathermap.org/data/2.5/forecast?appid={self.key}'
        get.side_effect = [
            self.response({"coord": {"lat": 31, "lon": 74}}),
            requests.exceptions.ConnectionError(f'Failed request: {url}'),
        ]
        response = self.client.get('/api/weather/?latitude=31&longitude=74')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(self.key, str(response.data))
        self.assertNotIn(url, str(response.data))

    def test_http_debug_and_retry_logs_redact_request_targets(self):
        url = f'/data/2.5/weather?q=Lahore&appid={self.key}'
        for name in ('urllib3.connectionpool', 'urllib3.util.retry', 'urllib3.poolmanager'):
            with self.subTest(logger=name), self.assertLogs(name, level='DEBUG') as captured:
                logging.getLogger(name).debug('Request target: %s', url)
            self.assertNotIn(self.key, str(captured.output))
            self.assertNotIn(url, str(captured.output))
