#!/usr/bin/env python3
"""ADR-0032：整批分析的流式传输。假模型是本机回环上的 SSE 服务，夹具全部合成。"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))

import analysis_stream as stream  # noqa: E402


class FakeModel:
    """steps: ("data", obj|str) | ("comment", text) | ("sleep", seconds)；status 非 200 时直接返回错误。"""

    def __init__(self, steps=(), status=200, body=""):
        self.steps, self.status, self.body, self.requests = list(steps), status, body, []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                owner.requests.append(json.loads(self.rfile.read(length)))
                if owner.status != 200:
                    self.send_response(owner.status)
                    self.end_headers()
                    self.wfile.write(owner.body.encode())
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for kind, value in owner.steps:
                        if kind == "sleep":
                            time.sleep(value)
                        elif kind == "raw":
                            self.wfile.write(value.encode())
                        elif kind == "comment":
                            self.wfile.write(f": {value}\n\n".encode())
                        else:
                            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                            self.wfile.write(f"data: {text}\n\n".encode())
                        self.wfile.flush()
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def delta(content="", reasoning="", finish=None):
    d = {}
    if content:
        d["content"] = content
    if reasoning:
        d["reasoning_content"] = reasoning
    return {"choices": [{"delta": d, "finish_reason": finish}]}


class StreamTransportTest(unittest.TestCase):
    def run_stream(self, model, idle=5, cancel=None, protocol="openai"):
        self.addCleanup(model.close)
        return stream.stream_text(protocol, model.endpoint, {"Content-Type": "application/json"},
                                  {"stream": True}, idle_seconds=idle, cancel=cancel)

    def fails(self, model, cause, **kwargs):
        with self.assertRaises(stream.AnalysisFailure) as caught:
            self.run_stream(model, **kwargs)
        self.assertEqual(caught.exception.cause, cause)
        return caught.exception.reason

    def test_answer_is_assembled(self):
        model = FakeModel([("data", delta("{\"a\":")), ("data", delta("1}", finish="stop")), ("data", "[DONE]")])
        self.assertEqual(self.run_stream(model), '{"a":1}')

    def test_http_error(self):
        reason = self.fails(FakeModel(status=401), stream.HTTP)
        self.assertIn("401", reason)

    def test_provider_error_message(self):
        reason = self.fails(FakeModel([("data", {"error": {"message": "quota exceeded"}})]), stream.PROVIDER)
        self.assertIn("quota exceeded", reason)

    def test_truncated_by_length(self):
        self.fails(FakeModel([("data", delta("{\"a\"")), ("data", delta(finish="length"))]), stream.TRUNCATED)

    def test_filtered(self):
        self.fails(FakeModel([("data", delta(finish="content_filter"))]), stream.FILTERED)

    def test_empty_answer(self):
        self.fails(FakeModel([("data", delta(finish="stop")), ("data", "[DONE]")]), stream.EMPTY)

    def test_connection_refused(self):
        model = FakeModel()
        endpoint = model.endpoint
        model.close()
        with self.assertRaises(stream.AnalysisFailure) as caught:
            stream.stream_text("openai", endpoint, {}, {}, idle_seconds=3)
        self.assertEqual(caught.exception.cause, stream.CONNECTION)

    def test_silence_hits_idle_window(self):
        started = time.monotonic()
        self.fails(FakeModel([("data", delta("x")), ("sleep", 5)]), stream.IDLE, idle=0.4)
        self.assertLess(time.monotonic() - started, 3)

    def test_keepalive_comments_do_not_count_as_activity(self):
        steps = [("comment", "ping"), ("sleep", 0.15)] * 8
        self.fails(FakeModel(steps), stream.IDLE, idle=0.4)

    def test_reasoning_tokens_beyond_idle_window_keep_it_alive(self):
        steps = [("data", delta(reasoning="想")), ("sleep", 0.1)] * 10
        steps += [("data", delta("{}", finish="stop")), ("data", "[DONE]")]
        self.assertEqual(self.run_stream(FakeModel(steps), idle=0.3), "{}")

    def test_cancel_stops_promptly(self):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        started = time.monotonic()
        self.fails(FakeModel([("data", delta("x")), ("sleep", 10)]), stream.CANCELLED, idle=60, cancel=cancel)
        self.assertLess(time.monotonic() - started, 3)

    def test_stream_cut_off_before_the_end_is_a_connection_failure_not_a_bad_answer(self):
        reason = self.fails(FakeModel([("data", delta("{" + chr(34) + "proposals" + chr(34) + ": ["))]), stream.CONNECTION)
        self.assertIn("断开", reason)

    def test_endpoint_that_ignores_stream_and_returns_one_body_still_works(self):
        body = json.dumps({"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})
        self.assertEqual(self.run_stream(FakeModel([("raw", body)])), "{}")

    def test_error_body_returned_with_http_200_is_a_provider_error(self):
        body = json.dumps({"error": {"message": "额度不足"}})
        self.fails(FakeModel([("raw", body)]), stream.PROVIDER)

    def test_claude_stream(self):
        steps = [("data", {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "嗯"}}),
                 ("data", {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "{}"}}),
                 ("data", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
                 ("data", {"type": "message_stop"})]
        self.assertEqual(self.run_stream(FakeModel(steps), protocol="claude"), "{}")
        self.fails(FakeModel([("data", {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}})]),
                   stream.TRUNCATED, protocol="claude")

    def test_gemini_stream(self):
        ok = {"candidates": [{"content": {"parts": [{"text": "想", "thought": True}, {"text": "{}"}]},
                              "finishReason": "STOP"}]}
        self.assertEqual(self.run_stream(FakeModel([("data", ok)]), protocol="gemini"), "{}")
        self.fails(FakeModel([("data", {"candidates": [{"finishReason": "SAFETY"}]})]),
                   stream.FILTERED, protocol="gemini")


if __name__ == "__main__":
    unittest.main()
