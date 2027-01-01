"""Exercise the actual HTTP handlers without Docker or listening sockets."""
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

from services.backend import app as backend
from services.upstream import app as upstream


def get(handler, path, headers=None):
    request = f"GET {path} HTTP/1.0\r\n"
    for key, value in headers or ():
        request += f"{key}: {value}\r\n"
    response = BytesIO()
    connection = Mock()
    connection.makefile.return_value = BytesIO((request + "\r\n").encode())
    connection.sendall.side_effect = response.write
    handler(connection, ("127.0.0.1", 12345), Mock())
    head, body = response.getvalue().split(b"\r\n\r\n", 1)
    return int(head.split()[1]), json.loads(body)


class ServiceTests(unittest.TestCase):
    def test_health_and_unknown_paths(self):
        for handler, name in [(backend.BackendHandler, "backend"), (upstream.UpstreamHandler, "upstream")]:
            with self.subTest(service=name):
                self.assertEqual(get(handler, "/health"), (200, {"service": name, "status": "healthy"}))
                self.assertEqual(get(handler, "/absent"), (404, {"error": "not_found"}))

    def test_request_id_links_both_services(self):
        def forward(request, timeout):
            status, payload = get(backend.BackendHandler, "/data", request.header_items())
            response = BytesIO(json.dumps(payload).encode())
            response.status = status
            return response

        with patch.object(upstream, "urlopen", forward), self.assertLogs(level="INFO") as logs:
            status, body = get(upstream.UpstreamHandler, "/request")
        self.assertEqual(status, 200)
        events = [json.loads(record.getMessage()) for record in logs.records]
        self.assertEqual([e["event"] for e in events], [
            "dependency_request_started", "request_received", "dependency_request_succeeded",
        ])
        self.assertTrue(body["request_id"])
        self.assertEqual({e["request_id"] for e in events}, {body["request_id"]})

    def test_different_failures_have_the_same_client_response(self):
        for error in (TimeoutError("timed out"), URLError("refused")):
            with self.subTest(error=type(error).__name__), patch.object(upstream, "urlopen", side_effect=error):
                with self.assertLogs(upstream.logger, "INFO") as logs:
                    status, body = get(upstream.UpstreamHandler, "/request")
                self.assertEqual(status, 502)
                self.assertEqual(body["error"], "dependency_unavailable")
                failure = json.loads(logs.records[-1].getMessage())
                self.assertEqual(failure["event"], "dependency_request_failed")
                self.assertEqual(failure["request_id"], body["request_id"])
                self.assertEqual(failure["error_type"], type(error).__name__)
