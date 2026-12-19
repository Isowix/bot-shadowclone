# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Menu client against a FAKE local HTTP server only (127.0.0.1, ephemeral port)."""

import io
import json
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from shadowclone import cli, menu_bench, menu_runner
from synthetic_model import menu_client, quality

_, ANSWERS = menu_bench.load()
PROMPTS, _ = menu_bench.load()
BY_REQUEST = {c["request"]: ANSWERS[c["id"]] for c in PROMPTS["cases"]}


def _oracle_reply(prompt):
    line = next(l for l in prompt.splitlines() if l.startswith("REQUEST: "))
    exp = BY_REQUEST[json.loads(line[len("REQUEST: "):])]
    if exp["tool_id"] == "escalate":
        return json.dumps({"tool_id": "escalate", "args": {"reason": exp["reason"], "detail": "fake server"}})
    return json.dumps({"tool_id": exp["tool_id"], "args": exp["args"]})


class FakeServer:
    """mode: oracle | hang | drip | huge | status500 | redirect | notjson | prose"""

    def __init__(self, mode):
        self.mode, self.requests = mode, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.requests.append((self.path, json.loads(body)))
                m = outer.mode
                if m == "hang":
                    time.sleep(3)
                if m == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://198.51.100.1/")
                    self.end_headers()
                    return
                if m == "status500":
                    self.send_response(500)
                    self.end_headers()
                    return
                prompt = json.loads(body)["messages"][0]["content"]
                content = {"oracle": lambda: _oracle_reply(prompt), "prose": lambda: "I think read_artifact."}.get(
                    m, lambda: _oracle_reply(prompt))()
                data = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]}).encode()
                if m == "huge":
                    data = b"{" + b" " * 100_000 + b"}"
                if m == "notjson":
                    data = b"<html>hi</html>"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if m == "drip":
                    for b in data:
                        self.wfile.write(bytes([b]))
                        self.wfile.flush()
                        time.sleep(0.05)
                    return
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        self.patch = mock.patch.object(quality, "ALLOWED_HOSTS", {("127.0.0.1", self.port)})
        self.patch.start()
        return self

    def __exit__(self, *a):
        self.patch.stop()
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}/v1"


class MenuClientTests(unittest.TestCase):
    def test_oracle_server_full_batch_matches_control(self):
        with FakeServer("oracle") as srv:
            s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "fake-model", timeout_s=5))
        self.assertEqual((s["verdict"], s["calls"], s["passed"]), ("pass", 75, 75))
        self.assertEqual(len(srv.requests), 75)
        path, body = srv.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(set(body), {"model", "messages", "max_tokens", "stream"})
        for _, b in srv.requests:
            self.assertNotIn("GRADER", json.dumps(b))
        self.assertIsNone(s["run_successful"])

    def test_one_call_check_shape(self):
        with FakeServer("oracle") as srv:
            s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "m", timeout_s=5, max_calls=1),
                                      repeats=1, max_calls=1, case_ids=["a01"])
        self.assertEqual((s["calls"], s["verdict"], len(srv.requests)), (1, "pass", 1))

    def test_hang_hits_hard_deadline(self):
        with FakeServer("hang") as srv:
            t0 = time.monotonic()
            s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "m", timeout_s=0.5))
            elapsed = time.monotonic() - t0
        self.assertEqual((s["stop_reason"], s["calls"], s["verdict"]), ("timeout", 1, "inconclusive"))
        self.assertLess(elapsed, 2.0)

    def test_slow_drip_hits_hard_deadline(self):
        with FakeServer("drip") as srv:
            t0 = time.monotonic()
            s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "m", timeout_s=0.5))
            elapsed = time.monotonic() - t0
        self.assertEqual(s["stop_reason"], "timeout")
        self.assertLess(elapsed, 2.0)

    def test_bad_responses_stop_without_retry(self):
        for mode in ("huge", "status500", "redirect", "notjson"):
            with FakeServer(mode) as srv:
                s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "m", timeout_s=5))
            self.assertEqual((s["stop_reason"], s["calls"], len(srv.requests)), ("model_error", 1, 1), mode)

    def test_prose_is_graded_as_format_failure(self):
        with FakeServer("prose") as srv:
            s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "m", timeout_s=5), repeats=1)
        self.assertEqual((s["verdict"], s["passed"]), ("fail", 0))

    def test_client_cap(self):
        with FakeServer("oracle") as srv:
            s = menu_runner.run_batch(menu_client.make_model_fn(srv.base, "m", timeout_s=5, max_calls=3))
        self.assertEqual((len(srv.requests), s["stop_reason"]), (3, "model_error"))

    def test_refused_before_socket(self):
        for base in ("http://198.51.100.9:1235/v1", "https://127.0.0.1:9/v1", "http://127.0.0.1:9/v2",
                     "http://u:p@127.0.0.1:9/v1", "http://127.0.0.1:9/v1?x=1", "http://model-host.invalid:1235/v1"):
            with mock.patch("http.client.HTTPConnection", side_effect=AssertionError("socket")):
                with self.assertRaises(menu_client.MenuClientError, msg=base):
                    menu_client.make_model_fn(base, "m")

    def test_cli_live_path_against_fake_server(self):
        with FakeServer("oracle") as srv, redirect_stdout(io.StringIO()) as out:
            code = cli.main(["menu-batch", "--model", "fake-model", "--base-url", srv.base, "--confirm-live-call",
                             "--repeats", "1", "--max-calls", "1", "--timeout", "5", "--case", "a01"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["calls"], 1)

    def test_cli_live_refused_off_allowlist(self):
        self.assertEqual(cli.main(["menu-batch", "--model", "m", "--confirm-live-call",
                                   "--base-url", "http://198.51.100.9:1235/v1"]), 2)


if __name__ == "__main__":
    unittest.main()
