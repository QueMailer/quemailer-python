# Run: python -m unittest discover -s tests
# Exercises the client against a real local HTTP server, not mocks, so the
# urllib transport (headers, timeouts, redirects, non-JSON bodies) is tested.
from __future__ import annotations

import json
import pickle
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import quemailer._client as client_mod
from quemailer import Address, QueMailer, QueMailerError

STATE: dict = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep test output quiet
        pass

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        STATE["path"] = self.path
        STATE["headers"] = {k.lower(): v for k, v in self.headers.items()}
        STATE["body"] = json.loads(raw) if raw else None

    def _send(self, status, body=None, raw=None, headers=None):
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        payload = raw if raw is not None else json.dumps(body or {}).encode()
        self.wfile.write(payload)

    def do_POST(self):
        self._record()
        if self.path == "/v1/messages":
            self._send(200, {"message_id": "m1"})
        elif self.path == "/v1/messages/batch":
            self._send(
                207,
                {
                    "results": [
                        {"status": "success", "message_id": "m1"},
                        {
                            "status": "error",
                            "status_code": 422,
                            "error_type": "validation_error",
                            "message": "Domain x not found",
                        },
                    ]
                },
            )
        elif self.path == "/slow":
            time.sleep(1.0)
            self._send(200, {"message_id": "late"})
        elif self.path == "/ratelimited":
            self._send(429, raw=b"<html>429 Too Many Requests</html>", headers={"Retry-After": "5"})
        elif self.path == "/redirect":
            STATE["redirect_src_hit"] = True
            self._send(301, headers={"Location": "/redirected"})
        elif self.path == "/redirected":
            STATE["redirect_target_hit"] = True
            self._send(200, {"message_id": "should-not-happen"})
        elif self.path == "/err":
            self._send(
                422,
                {"status_code": 422, "message": "Validation failed", "errors": {"subject": "required"}},
                headers={"X-Request-Id": "req-9"},
            )
        else:
            self._send(404, {"message": "not found"})

    def do_GET(self):
        self._record()
        if self.path.startswith("/v1/messages/"):
            self._send(
                200,
                {
                    "messageId": "m1",
                    "from": "a@b.com",
                    "subject": "s",
                    "recipientCount": 2,
                    "acceptedAt": "2026-12-30T00:00:00Z",
                    "recipients": [
                        {"recipientId": "r1", "address": "c@d.com", "field": "to", "status": "sent"},
                        {"recipientId": "r2", "address": "e@f.com", "field": "cc", "status": "failed", "failureReason": "bounce"},
                    ],
                    "meta": {"spam_recipients": ["x@spam.com"]},
                },
            )
        else:
            self._send(404, {"message": "not found"})


def setUpModule():
    global SERVER, BASE
    SERVER = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()
    BASE = f"http://127.0.0.1:{SERVER.server_address[1]}"
    client_mod._BASE_URL = BASE


def tearDownModule():
    SERVER.shutdown()


class TestClient(unittest.TestCase):
    def setUp(self):
        STATE.clear()
        self.qm = QueMailer("qm_abc_def")

    def test_constructor_rejects_blank_key(self):
        with self.assertRaises(QueMailerError) as cm:
            QueMailer("   ")
        self.assertEqual(cm.exception.status_code, 401)

    def test_constructor_strips_trailing_newline(self):
        qm = QueMailer("qm_abc_def\n")
        res = qm.send(from_address="a@b.com", to="c@d.com", subject="s", text="t")
        self.assertEqual(res.message_id, "m1")
        self.assertEqual(STATE["headers"]["authorization"], "Bearer qm_abc_def")

    def test_send_payload_and_headers(self):
        res = self.qm.send(from_address="a@b.com", to=["c@d.com"], subject="s", text="t")
        self.assertEqual(res.message_id, "m1")
        self.assertEqual(STATE["path"], "/v1/messages")
        h = STATE["headers"]
        self.assertEqual(h["authorization"], "Bearer qm_abc_def")
        self.assertEqual(h["accept"], "application/json")
        self.assertTrue(h["user-agent"].startswith("quemailer-python/"))
        self.assertNotIn("idempotency-key", h)  # single sends are never deduplicated

    def test_bare_string_to_is_wrapped(self):
        self.qm.send(from_address="a@b.com", to="c@d.com", subject="s", text="t")
        self.assertEqual(STATE["body"]["to"], ["c@d.com"])  # not ["c","@","d",...]

    def test_address_object_and_bytes_attachment(self):
        self.qm.send(
            from_address=Address("a@b.com", "A"),
            to=[Address("c@d.com")],
            subject="s",
            html="<p>h</p>",
            attachments=[{"type": "text/plain", "name": "x.txt", "content": b"hello"}],
        )
        self.assertEqual(STATE["body"]["from"], {"email": "a@b.com", "name": "A"})
        self.assertEqual(STATE["body"]["attachments"][0]["content"], "aGVsbG8=")

    def test_client_side_validation_before_request(self):
        with self.assertRaises(QueMailerError) as cm:
            self.qm.send(from_address="a@b.com", to=["c@d.com"], subject="", text="t")
        self.assertTrue(cm.exception.is_validation_error)
        self.assertEqual(cm.exception.status_code, 422)
        self.assertNotIn("path", STATE)  # no request was made

    def test_batch_results_and_idempotency_key(self):
        res = self.qm.batch(
            [
                {"from": "a@b.com", "to": ["c@d.com"], "subject": "s", "text": "t"},
                {"from_address": "a@x.com", "to": ["e@f.com"], "subject": "s", "text": "t"},
            ],
            idempotency_key="batch-1",
        )
        self.assertEqual(STATE["path"], "/v1/messages/batch")
        self.assertEqual(STATE["headers"]["idempotency-key"], "batch-1")
        self.assertEqual(len(STATE["body"]["emails"]), 2)
        self.assertEqual(STATE["body"]["emails"][1]["from"], "a@x.com")  # alias normalized
        self.assertEqual(len(res.results), 2)
        self.assertEqual(res.results[0].status, "success")
        self.assertEqual(res.results[1].status, "error")
        self.assertEqual(res.results[1].status_code, 422)

    def test_batch_empty_rejected(self):
        with self.assertRaises(QueMailerError):
            self.qm.batch([])

    def test_bad_idempotency_key_rejected(self):
        with self.assertRaises(QueMailerError):
            self.qm.batch([{"from": "a@b.com", "to": ["c@d.com"], "subject": "s", "text": "t"}], idempotency_key="has space")

    def test_error_response_maps_fields(self):
        client_mod._BASE_URL = BASE  # ensure
        with self.assertRaises(QueMailerError) as cm:
            # point at /err via a path that returns 422
            self.qm._request("POST", "/err", {"x": 1})
        e = cm.exception
        self.assertEqual(e.status_code, 422)
        self.assertEqual(e.error_type, "validation_error")
        self.assertEqual(e.message, "Validation failed")
        self.assertEqual(e.request_id, "req-9")
        self.assertEqual(e.errors["subject"], "required")
        self.assertTrue(e.is_validation_error)

    def test_non_json_429_surfaces_status_and_retry_after(self):
        with self.assertRaises(QueMailerError) as cm:
            self.qm._request("POST", "/ratelimited", {})
        e = cm.exception
        self.assertEqual(e.status_code, 429)
        self.assertTrue(e.is_rate_limit_error)
        self.assertEqual(e.retry_after, 5)

    def test_timeout_is_408(self):
        qm = QueMailer("qm_abc_def", timeout=0.2)
        with self.assertRaises(QueMailerError) as cm:
            qm._request("POST", "/slow", {})
        self.assertEqual(cm.exception.status_code, 408)

    def test_redirect_is_not_followed(self):
        with self.assertRaises(QueMailerError) as cm:
            self.qm._request("POST", "/redirect", {})
        self.assertEqual(cm.exception.status_code, 301)
        self.assertTrue(STATE.get("redirect_src_hit"))
        self.assertFalse(STATE.get("redirect_target_hit"))  # auth never forwarded

    def test_error_pickle_round_trip(self):
        e = QueMailerError("boom", 422, {"a": "b"}, "validation_error", "req-1", 5)
        back = pickle.loads(pickle.dumps(e))
        self.assertEqual(back.message, "boom")
        self.assertEqual(back.status_code, 422)
        self.assertEqual(back.error_type, "validation_error")
        self.assertEqual(back.errors, {"a": "b"})
        self.assertEqual(back.retry_after, 5)
        self.assertTrue(back.is_validation_error)

    def test_get_message_parses_camelcase(self):
        st = self.qm.get_message("m1")
        self.assertEqual(STATE["path"], "/v1/messages/m1")
        self.assertEqual(st.message_id, "m1")
        self.assertEqual(st.from_address, "a@b.com")
        self.assertEqual(st.recipient_count, 2)
        self.assertEqual(st.accepted_at, "2026-12-30T00:00:00Z")
        self.assertEqual(st.recipients[1].failure_reason, "bounce")
        self.assertEqual(st.recipients[1].field, "cc")
        self.assertEqual(st.spam_recipients, ["x@spam.com"])

    def test_get_message_url_encodes_id(self):
        self.qm.get_message("a/b c")
        self.assertEqual(STATE["path"], "/v1/messages/a%2Fb%20c")

    def test_repr_hides_key(self):
        self.assertNotIn("qm_abc_def", repr(self.qm))


if __name__ == "__main__":
    unittest.main()
